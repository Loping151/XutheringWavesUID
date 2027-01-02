import re
import json
import time
import asyncio
import contextlib
from typing import Set, Dict, List, Union, Optional

import aiofiles

from gsuid_core.logger import logger
from gsuid_core.models import Event

from .hint import error_reply
from .at_help import safe_sender_avatar
from .custom_weight import builtin_only, activate
from .util import get_hide_uid_pref, get_version, hide_uid, resolve_hide_uid
from .api.model import RoleList, AccountBaseInfo, OwnedRoleInfoResponse
from .waves_api import waves_api
from .damage.abstract import WavesCharRegister
from .resource.constant import SPECIAL_CHAR_INT_ALL, SPECIAL_CHAR_RANK_MAP
from .error_reply import WAVES_CODE_101, WAVES_CODE_102
from .queues.const import QUEUE_SCORE_RANK
from .queues.queues import run_item
from .expression_ctx import WavesCharRank, role_box, get_waves_char_rank, _compute_one_char_rank
from ..wutheringwaves_config import PREFIX, WutheringWavesConfig
from .resource.RESOURCE_PATH import PLAYER_PATH, CACHE_PATH
from .char_info_utils import get_all_roleid_detail_info_int
from .player_store import read_player_json, write_player_json, player_json_exists
from .char_state import load_state, record_refresh_batch, bump_single_refresh, mark_owned_checked
from .api.model import AccountBaseInfo as _AccountBaseInfo

_BG_TASKS: set = set()
_refresh_locks: dict[tuple[str, str], asyncio.Lock] = {}

# 单刷满 N 次 / 距上次校验超过 M 秒, 强制核对一次库街区持有角色列表
SINGLE_REFRESH_OWNED_CHECK_EVERY = 10
OWNED_CHECK_MAX_INTERVAL = 42 * 24 * 3600


@contextlib.asynccontextmanager
async def refresh_lock(uid: str, scope: str):
    lock = _refresh_locks.setdefault((uid, scope), asyncio.Lock())
    async with lock:
        yield


def schedule_silent_diff_refresh(
    ev: Event,
    uid: str,
    user_id: str,
    ck: str,
    is_self_ck: bool,
    is_self: bool,
    role_ids: List[int],
):
    """后台静默补全本地缺失角色面板, 走正常保存+上传链路"""

    async def _silent_refresh():
        try:
            async with refresh_lock(uid, "single"):
                await refresh_char(
                    ev, uid, user_id, ck=ck,
                    is_self_ck=is_self_ck,
                    refresh_type=[str(rid) for rid in role_ids],
                    is_self=is_self,
                    is_silent_diff=True,
                )
        except Exception as e:
            logger.warning(f"[鸣潮·角色状态] 静默补全刷新失败 uid={uid}: {e}")

    task = asyncio.create_task(_silent_refresh())
    _BG_TASKS.add(task)
    task.add_done_callback(_BG_TASKS.discard)


async def save_base_info_cache(uid: str, account_info: _AccountBaseInfo):
    """将账户基本信息（世界等级等）缓存到文件"""
    _dir = PLAYER_PATH / uid
    _dir.mkdir(parents=True, exist_ok=True)
    path = _dir / "baseInfo.json"
    try:
        async with aiofiles.open(path, "w", encoding="utf-8") as f:
            await f.write(account_info.model_dump_json())
    except Exception as e:
        logger.exception(f"[鸣潮·角色状态] save_base_info_cache failed {path}:", e)


async def load_base_info_cache(uid: str) -> Optional[_AccountBaseInfo]:
    """从缓存文件读取账户基本信息"""
    path = PLAYER_PATH / uid / "baseInfo.json"
    if not path.exists():
        return None
    try:
        async with aiofiles.open(path, "r", encoding="utf-8") as f:
            data = json.loads(await f.read())
        return _AccountBaseInfo.model_validate(data)
    except Exception as e:
        logger.exception(f"[鸣潮·角色状态] load_base_info_cache failed {path}:", e)
        return None


def is_use_global_semaphore() -> bool:
    return WutheringWavesConfig.get_config("UseGlobalSemaphore").data or False


def get_refresh_card_concurrency() -> int:
    return WutheringWavesConfig.get_config("RefreshCardConcurrency").data or 2


class SemaphoreManager:
    def __init__(self):
        self._last_config: int = get_refresh_card_concurrency()
        self._semaphore: asyncio.Semaphore = asyncio.Semaphore(value=self._last_config)
        self._semaphore_lock = asyncio.Lock()

    async def get_semaphore(self) -> asyncio.Semaphore:
        current_config = get_refresh_card_concurrency()

        if is_use_global_semaphore():
            return await self._get_semaphore(current_config)  # 全局模式
        else:
            return asyncio.Semaphore(value=current_config)  # 独立模式

    async def _get_semaphore(self, current_config: int) -> asyncio.Semaphore:
        if self._last_config != current_config:
            async with self._semaphore_lock:
                if self._last_config != current_config:
                    self._semaphore = asyncio.Semaphore(value=current_config)
                    self._last_config = current_config

        return self._semaphore


semaphore_manager = SemaphoreManager()


def remove_urls_from_data(data):
    url_pattern = re.compile(r'https?://[^\s"\'<>]+')

    if isinstance(data, dict):
        result = {}
        for key, value in data.items():
            if key == "description":
                result[key] = ""
            else:
                result[key] = remove_urls_from_data(value)
        return result
    elif isinstance(data, list):
        return [remove_urls_from_data(item) for item in data]
    elif isinstance(data, str):
        return url_pattern.sub('', data)
    else:
        return data


async def send_card(
    uid: str,
    user_id: str,
    save_data: List,
    is_self_ck: bool = False,
    token: Optional[str] = "",
    role_info: Optional[RoleList] = None,
    waves_data: Optional[List] = None,
    sender_avatar: str = "",
    bot_id: str = "",
    uploads: Optional[List[asyncio.Task]] = None,
):
    WavesToken = WutheringWavesConfig.get_config("WavesToken").data
    if not WavesToken:
        return

    if not (is_self_ck and token and save_data and role_info and waves_data and user_id):
        return
    # 单角色上传排行
    if len(waves_data) != 1 and len(role_info.roleList) != len(save_data):
        logger.warning(
            f"[鸣潮·角色状态] 角色数量不一致，role_info.roleNum:{len(role_info.roleList)} != save_data:{len(save_data)}"
        )
        return

    def _build_meta(rank, account_info, hide_uid_flag):
        meta = {
            "user_id": user_id,
            "waves_id": f"{account_info.id}",
            "kuro_name": account_info.name,
            "version": get_version(
                dynamic=True, user_id=user_id, waves_id=f"{account_info.id}", char_info=str(len(rank))
            ),
            "char_info": [r.to_rank_dict() for r in rank],
            "role_num": account_info.roleNum,
            "single_refresh": 1 if len(waves_data) == 1 else 0,
            "hide_uid": hide_uid_flag,
        }
        if sender_avatar:
            meta["sender_avatar"] = sender_avatar
        return meta

    # 全量刷新不算综合评分, 仅单角色刷新时算; 后台上传不阻塞出图, 返回是否已入库
    async def _upload_rank() -> bool:
        activate(None)
        try:
            account_info = await waves_api.get_base_info(uid, token=token)
            if not account_info.success or not account_info.data:
                return False
            account_info = AccountBaseInfo.model_validate(account_info.data)
            if len(waves_data) != 1 and account_info.roleNum != len(save_data):
                logger.warning(
                    f"[鸣潮·角色状态] 角色数量不一致，role_info.roleNum:{account_info.roleNum} != save_data:{len(save_data)}"
                )
                return False
            hide_uid_flag = await resolve_hide_uid(uid, user_id, bot_id)

            if len(waves_data) == 1:
                box = role_box(save_data)
                results = await asyncio.gather(
                    *(asyncio.to_thread(_compute_one_char_rank, rd, True, True, box) for rd in waves_data),
                    return_exceptions=True,
                )
                ranks = [r for r in results if isinstance(r, WavesCharRank)]
                errs = [r for r in results if isinstance(r, BaseException)]
                if errs:
                    logger.warning(f"[鸣潮·评分] 综合评分计算失败 uid={uid}: {errs[0]!r}")
            else:
                ranks = await get_waves_char_rank(uid, save_data, True, need_overall_score=False, with_teams=True)
            if ranks:
                return True in await run_item(QUEUE_SCORE_RANK, _build_meta(ranks, account_info, hide_uid_flag))
        except Exception as e:
            logger.warning(f"[鸣潮·评分] 排行上传失败 uid={uid}: {e}")
        return False

    task = asyncio.create_task(_upload_rank())
    _BG_TASKS.add(task)
    task.add_done_callback(_BG_TASKS.discard)
    if uploads is not None:
        uploads.append(task)


# 猜想看的角色: 声骸分 + 本版本新角色 + 有变化 + 最近看过, 总分够高且领先第二名够多才猜
GUESS_DEBUT = 60
GUESS_CHANGED = 60
GUESS_RECENT = (50, 20, 20, 20)
GUESS_JUST_VIEWED = 50
GUESS_FLOOR = 210
GUESS_LEAD = 60


def _debut_chars() -> Set[int]:
    """最新版本上线的角色"""
    versions = {
        char_id: tuple(int(v) for v in clz.version.split("."))
        for char_id, clz in WavesCharRegister._id_cls_map.items()
        if clz.version
    }
    latest = max(versions.values(), default=None)
    return {char_id for char_id, version in versions.items() if version == latest}


async def _guess_char(uid: str, waves_char_rank: List[WavesCharRank], refresh_update: Dict, refresh_prev: Dict):
    """全量刷新后猜用户想看的角色, 把握不够返回 None"""
    from ..wutheringwaves_rank.draw_rank_list_card import load_char_list_data

    old_scores = await load_char_list_data(uid) or {}
    chars = (await load_state(uid) or {}).get("chars", {})
    views = {char_id: rec["last_view_at"] for char_id, rec in chars.items() if rec.get("last_view_at")}
    recent = dict(zip(sorted(views, key=views.get, reverse=True), GUESS_RECENT))
    debut = _debut_chars()
    candidates = []
    for cr in waves_char_rank:
        if cr.roleId in SPECIAL_CHAR_INT_ALL or cr.roleId not in refresh_update:
            continue
        phantoms = (refresh_update[cr.roleId].get("phantomData") or {}).get("equipPhantomList") or []
        if sum(map(bool, phantoms)) < (1 if cr.roleId in debut else 5):
            continue
        char_id = str(cr.roleId)
        prev = refresh_prev.get(cr.roleId)
        weight = cr.score + recent.get(char_id, 0)
        if cr.roleId in debut:
            weight += GUESS_DEBUT
        if prev is None or cr.score != old_scores.get(char_id):
            weight += GUESS_CHANGED
        if time.time() - views.get(char_id, 0) < 3600:
            weight += GUESS_JUST_VIEWED
        candidates.append((weight, {"roleId": cr.roleId, "roleName": cr.roleName, "prev": prev}))
    candidates.sort(key=lambda c: c[0], reverse=True)
    if not candidates or candidates[0][0] < GUESS_FLOOR:
        return None
    if len(candidates) > 1 and candidates[0][0] - candidates[1][0] < GUESS_LEAD:
        return None
    return candidates[0][1]


async def save_card_info(
    uid: str,
    waves_data: List,
    waves_map: Optional[Dict] = None,
    user_id: str = "",
    is_self_ck: bool = False,
    token: str = "",
    role_info: Optional[RoleList] = None,
    sender_avatar: str = "",
    is_self: bool = True,
    bot_id: str = "",
    uploads: Optional[List[asyncio.Task]] = None,
):
    if len(waves_data) == 0:
        return
    _dir = PLAYER_PATH / uid
    _dir.mkdir(parents=True, exist_ok=True)
    path = _dir / "rawData.json"

    old_data = {}
    old = await read_player_json(path)
    rawdata_corrupt = old is None and player_json_exists(path)
    if old:
        try:
            old_data = {d["role"]["roleId"]: d for d in old}
        except Exception as e:
            logger.exception(f"[鸣潮·角色状态] save_card_info get failed {path}:", e)

    #
    refresh_update = {}
    refresh_unchanged = {}
    refresh_prev = {}
    for item in waves_data:
        role_id = item["role"]["roleId"]

        if role_id in SPECIAL_CHAR_INT_ALL:
            # 漂泊者预处理
            for piaobo_id in SPECIAL_CHAR_INT_ALL:
                old = old_data.get(piaobo_id)
                if not old:
                    continue
                if piaobo_id != role_id:
                    del old_data[piaobo_id]

        old = old_data.get(role_id)
        cleaned_item = remove_urls_from_data(item)
        if old != cleaned_item:
            refresh_update[role_id] = item
            refresh_prev[role_id] = old
        else:
            refresh_unchanged[role_id] = item

        old_data[role_id] = item

    save_data = list(old_data.values())

    if is_self:
        try:
            await record_refresh_batch(uid, refresh_update.keys(), refresh_unchanged.keys())
        except Exception as e:
            logger.warning(f"[鸣潮·角色状态] refresh 状态记录失败 uid={uid}: {e}")

    await send_card(uid, user_id, save_data, is_self_ck, token, role_info, waves_data, sender_avatar, bot_id, uploads)

    if rawdata_corrupt:
        logger.error(f"[鸣潮·角色状态] rawData 读取失败, 跳过保存以防覆盖 {path}")
    else:
        cleaned_data = remove_urls_from_data(save_data)
        try:
            await write_player_json(path, cleaned_data)
        except Exception as e:
            logger.exception(f"[鸣潮·角色状态] save_card_info save failed {path}:", e)

        # rover.json: 漂泊者各属性各存一份, 合并不删其它
        rover_items = [it for it in cleaned_data if it["role"]["roleId"] in SPECIAL_CHAR_INT_ALL]
        if rover_items:
            try:
                rover_path = _dir / "rover.json"
                rover_map = await read_player_json(rover_path)
                if rover_map is None and player_json_exists(rover_path):
                    logger.error(f"[鸣潮·角色状态] rover.json 读取失败, 跳过 rover 保存 {rover_path}")
                else:
                    rover_map = rover_map or {}
                    for it in rover_items:
                        rover_map[SPECIAL_CHAR_RANK_MAP[str(it["role"]["roleId"])]] = it
                    await write_player_json(rover_path, rover_map)
            except Exception as e:
                logger.exception("[鸣潮·角色状态] save rover.json failed:", e)

    # 保存charListData.json（角色评分缓存）—— 只算本次变更的角色, 未变更角色 score 不变
    with builtin_only():
        waves_char_rank = await get_waves_char_rank(uid, list(refresh_update.values()), True)

    guess_char = await _guess_char(uid, waves_char_rank or [], refresh_update, refresh_prev)

    await save_char_list_cache(uid, waves_char_rank)

    if waves_map:
        waves_map["refresh_update"] = refresh_update
        waves_map["refresh_unchanged"] = refresh_unchanged
        waves_map["guess_char"] = guess_char


async def save_char_list_cache(uid: str, waves_char_rank: Optional[List[WavesCharRank]]):
    """保存角色评分数据到charListData.json供练度排行使用

    只更新改动的角色，而不是重写整个文件。

    Args:
        uid: 用户uid
        waves_char_rank: WavesCharRank列表（只包含改动的角色）
    """
    if not waves_char_rank:
        return

    try:
        from ..wutheringwaves_rank.draw_rank_list_card import (
            load_char_list_data,
            save_char_list_data,
        )

        # 加载现有的角色评分数据
        existing_char_list_data = await load_char_list_data(uid)
        if existing_char_list_data is None:
            if (PLAYER_PATH / uid / "charListData.json").exists():
                logger.error(f"[鸣潮·角色状态] charListData 读取失败, 跳过保存防覆盖 uid={uid}")
                return
            existing_char_list_data = {}

        # 只更新改动的角色
        canons = set(SPECIAL_CHAR_RANK_MAP.values())
        refreshed_rover = None
        for char_rank in waves_char_rank:
            role_id_str = str(char_rank.roleId)
            mapped_id = SPECIAL_CHAR_RANK_MAP.get(role_id_str, role_id_str)
            existing_char_list_data[mapped_id] = char_rank.score
            if mapped_id in canons:
                refreshed_rover = mapped_id

        # 漂泊者只保留最近刷新的一个属性, 与 rawData 一致
        if refreshed_rover:
            for canon in canons:
                if canon != refreshed_rover:
                    existing_char_list_data.pop(canon, None)

        larger_special_ids = [k for k, v in SPECIAL_CHAR_RANK_MAP.items() if k != v]
        for large_id in larger_special_ids:
            if large_id in existing_char_list_data:
                del existing_char_list_data[large_id]

        # 保存更新后的数据
        if existing_char_list_data:
            await save_char_list_data(uid, existing_char_list_data)
    except Exception as e:
        logger.debug(f"[鸣潮·角色状态] 保存charListData.json失败 uid={uid}: {e}")


async def refresh_char(
    ev: Event,
    uid: str,
    user_id: str,
    ck: Optional[str] = None,  # type: ignore
    waves_map: Optional[Dict] = None,
    is_self_ck: bool = False,
    refresh_type: Union[str, List[str]] = "all",
    is_self: bool = True,
    is_silent_diff: bool = False,
    uploads: Optional[List[asyncio.Task]] = None,
) -> Union[str, List]:
    """uploads 收集本次的面板上传任务, 任务结果为是否已入库"""
    waves_datas = []
    if not ck:
        is_self_ck, ck = await waves_api.get_ck_result(uid, user_id, ev.bot_id)
    if not ck:
        return error_reply(WAVES_CODE_102)
    # 共鸣者信息
    requests = [waves_api.get_role_info(uid, ck)]
    if is_self_ck and isinstance(refresh_type, list) and len(refresh_type) == 1:
        requests.append(waves_api.get_role_detail_info(refresh_type[0], uid, ck))
    role_info, *prefetched = await asyncio.gather(*requests)
    if not role_info.success:
        return role_info.throw_msg()

    if isinstance(role_info.data, dict) and "roleList" not in role_info.data:
        user_pref = await get_hide_uid_pref(uid, user_id, ev.bot_id)
        return f"鸣潮特征码[{hide_uid(uid, user_pref)}]的角色数据未公开展示，请【{PREFIX}登录】或在库街区展示角色"

    try:
        role_info = RoleList.model_validate(role_info.data)
    except Exception as e:
        logger.exception(f"[鸣潮·角色状态] {uid} 角色信息解析失败", e)
        user_pref = await get_hide_uid_pref(uid, user_id, ev.bot_id)
        msg = f"鸣潮特征码[{hide_uid(uid, user_pref)}]获取数据失败\n1.是否注册过库街区\n2.库街区能否查询当前鸣潮特征码数据"
        return msg

    request_role_ids: List[int] = []
    if refresh_type != "all":
        if isinstance(refresh_type, list):
            request_role_ids = [int(r) for r in refresh_type if str(r).isdigit()]
        elif str(refresh_type).isdigit():
            request_role_ids = [int(refresh_type)]

    silent_diff_ids: List[int] = []
    if request_role_ids and not is_silent_diff:
        local_roles = await get_all_roleid_detail_info_int(uid)
        has_local_role = bool(local_roles and any(rid in local_roles for rid in request_role_ids))
        force_owned_check = False
        if has_local_role and is_self_ck:
            force_owned_check = await bump_single_refresh(
                uid, SINGLE_REFRESH_OWNED_CHECK_EVERY, OWNED_CHECK_MAX_INTERVAL
            )
        if is_self_ck and (not has_local_role or force_owned_check):
            owned_role_info = await waves_api.get_owned_role_info(uid, ck)
            if not owned_role_info.success or isinstance(owned_role_info.data, str):
                if not has_local_role:
                    return owned_role_info.throw_msg()
                logger.warning(f"[鸣潮·角色状态] 拥有角色列表获取失败, 跳过本次校验 uid={uid}")
            else:
                owned_role_info = OwnedRoleInfoResponse.model_validate(owned_role_info.data)
                owned_role_ids = {r.roleId for r in owned_role_info.roleInfoList}
                local_role_ids = set(local_roles) if local_roles else set()
                await mark_owned_checked(uid)
                silent_diff_ids = [
                    rid for rid in owned_role_ids
                    if rid not in local_role_ids
                    and rid not in request_role_ids
                    and rid not in SPECIAL_CHAR_INT_ALL
                ]
                if not has_local_role and not any(rid in owned_role_ids for rid in request_role_ids):
                    if silent_diff_ids:
                        schedule_silent_diff_refresh(
                            ev, uid, user_id, ck, is_self_ck, is_self, silent_diff_ids
                        )
                    return error_reply(code=-110, msg="未拥有该角色，无法刷新面板")

    semaphore = await semaphore_manager.get_semaphore()

    async def limited_get_role_detail_info(role_id, uid, ck):
        if prefetched:
            return prefetched[0]
        async with semaphore:
            return await waves_api.get_role_detail_info(role_id, uid, ck)

    if is_self_ck:
        tasks = [
            limited_get_role_detail_info(f"{r.roleId}", uid, ck)
            for r in role_info.roleList
            if refresh_type == "all" or (isinstance(refresh_type, list) and f"{r.roleId}" in refresh_type)
        ]
    else:
        if role_info.showRoleIdList:
            tasks = [
                limited_get_role_detail_info(f"{r}", uid, ck)
                for r in role_info.showRoleIdList
                if refresh_type == "all" or (isinstance(refresh_type, list) and f"{r}" in refresh_type)
            ]
        else:
            tasks = [
                limited_get_role_detail_info(f"{r.roleId}", uid, ck)
                for r in role_info.roleList
                if refresh_type == "all" or (isinstance(refresh_type, list) and f"{r.roleId}" in refresh_type)
            ]
    results = await asyncio.gather(*tasks)

    charId2chainNum: Dict[int, int] = {
        r.roleId: r.chainUnlockNum for r in role_info.roleList if isinstance(r.chainUnlockNum, int)
    }
    # 处理返回的数据
    for role_detail_info in results:
        if not role_detail_info.success:
            return error_reply(role_detail_info.code, role_detail_info.msg)
            #continue

        role_detail_info = role_detail_info.data
        if (
            not isinstance(role_detail_info, dict)
            or "role" not in role_detail_info
            or role_detail_info["role"] is None
            or "level" not in role_detail_info
            or role_detail_info["level"] is None
        ):
            continue
        if role_detail_info["phantomData"]["cost"] == 0:
            role_detail_info["phantomData"]["equipPhantomList"] = None
        try:
            # 扰我道心 难道谐振几阶还算不明白吗
            del role_detail_info["weaponData"]["weapon"]["effectDescription"]
        except Exception as _:
            pass

        # 修正共鸣链
        try:
            role_id = role_detail_info["role"]["roleId"]
            for i in role_detail_info["chainList"]:
                if i["order"] <= charId2chainNum[role_id]:
                    i["unlocked"] = True
                else:
                    i["unlocked"] = False
        except Exception as e:
            logger.exception(f"[鸣潮·角色状态] {uid} 共鸣链修正失败", e)

        # 修正合鸣效果
        try:
            if role_detail_info["phantomData"] and role_detail_info["phantomData"]["equipPhantomList"]:
                for i in role_detail_info["phantomData"]["equipPhantomList"]:
                    if not isinstance(i, dict):
                        continue
                    sonata_name = i.get("fetterDetail", {}).get("name", "")
                    if sonata_name == "雷曜日冕之冠":
                        i["fetterDetail"]["name"] = "荣斗铸锋之冠"  # type: ignore
        except Exception as e:
            logger.exception(f"[鸣潮·角色状态] {uid} 合鸣效果修正失败", e)

        # 下载共鸣模态图片
        try:
            skill_branch_list = role_detail_info.get("skillBranchList")
            if skill_branch_list:
                cache_dir = CACHE_PATH / "attribute_skill"
                cache_dir.mkdir(parents=True, exist_ok=True)
                for branch in skill_branch_list:
                    branch_name = branch.get("branchName", "")
                    pic_url = branch.get("pic", "")
                    if pic_url and branch_name:
                        save_name = f"{branch_name}.png"
                        if not (cache_dir / save_name).exists():
                            from gsuid_core.utils.download_resource.download_file import download
                            await download(pic_url, cache_dir, save_name, tag="[鸣潮]")
        except Exception as e:
            logger.exception(f"[鸣潮·角色状态] {uid} 共鸣模态图片下载失败", e)

        waves_datas.append(role_detail_info)

    sender_avatar = safe_sender_avatar(ev)

    await save_card_info(
        uid,
        waves_datas,
        waves_map,
        user_id,
        is_self_ck=is_self_ck,
        token=ck,
        role_info=role_info,
        sender_avatar=sender_avatar,
        is_self=is_self,
        bot_id=ev.bot_id,
        uploads=uploads,
    )

    if refresh_type == "all" and is_self_ck and waves_datas:
        await mark_owned_checked(uid)

    if silent_diff_ids and waves_datas:
        schedule_silent_diff_refresh(ev, uid, user_id, ck, is_self_ck, is_self, silent_diff_ids)

    if not waves_datas:
        if refresh_type == "all":
            return error_reply(WAVES_CODE_101)
        else:
            return error_reply(code=-110, msg="库街区暂未查询到角色数据，应为登录失效")

    return waves_datas
