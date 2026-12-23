import json
import random
import string
from pathlib import Path
from typing import Any, Dict, List, Tuple, Union, Literal, Optional, AbstractSet

from gsuid_core.logger import logger

from core_kuro.api import KuroApi
from ..util import timed_async_cache
from ..constants import WAVES_GAME_ID
from ..error_reply import WAVES_CODE_999
from ..database.models import WavesBind, WavesUser
from ..resource.RESOURCE_PATH import CACHE_PATH
from ...wutheringwaves_config import WutheringWavesConfig
from .request_util import (
    KURO_VERSION,
    KuroApiResp,
    get_base_header,
    get_community_header,
)

from .api import (
    BBS_LIST,
    ANN_LIST_URL,
    BASE_DATA_URL,
    GACHA_LOG_URL,
    MINE_V2_URL,
    ROLE_DATA_URL,
    WEEK_LIST_URL,
    WIKI_HOME_URL,
    WIKI_TREE_URL,
    MONTH_LIST_URL,
    ANN_CONTENT_URL,
    BATCH_ROLE_COST,
    DATA_REVIEW_URL,
    OWNED_ROLE_INFO,
    PERIOD_LIST_URL,
    ROLE_DETAIL_URL,
    SLASH_INDEX_URL,
    TOWER_INDEX_URL,
    WIKI_DETAIL_URL,
    EXPLORE_DATA_URL,
    ONLINE_LIST_ROLE,
    SLASH_DETAIL_URL,
    TOWER_DETAIL_URL,
    MATRIX_INDEX_URL,
    MATRIX_DETAIL_URL,
    VERSION_LIST_URL,
    SKIN_DATA_URL,
    MOTOR_DATA_URL,
    CALABASH_DATA_URL,
    GACHA_NET_LOG_URL,
    MORE_ACTIVITY_URL,
    CHALLENGE_DATA_URL,
    ONLINE_LIST_WEAPON,
    ONLINE_LIST_PHANTOM,
    ROLE_CULTIVATE_STATUS,
    SIGNIN_TASK_LIST_URL,
    SIGNIN_SURFACE_URL,
    WIKI_ENTRY_DETAIL_URL,
    CALCULATOR_REFRESH_DATA_URL,
)


def generate_random_jwt_token() -> str:
    chars = string.ascii_letters + string.digits
    payload = "".join(random.choice(chars) for _ in range(58))
    signature = "".join(random.choice(chars) for _ in range(43))
    return f"eyJhbGciOiJIUzI1NiJ9.{payload}.{signature}"


def _raise_if_cached(resp: KuroApiResp, path: Path):
    """网络故障且有缓存时抛出，由调用方返回缓存"""
    if resp.code == WAVES_CODE_999 and path.is_file():
        raise ConnectionError(resp.msg)


class WavesApi(KuroApi):
    ssl_verify = True
    ann_map = {}
    ann_list_data = []
    event_type = {"2": "资讯", "3": "公告", "1": "活动"}

    entry_detail_map = {}

    async def get_ck_result(self, uid, user_id, bot_id, peek: bool = False) -> tuple[bool, Optional[str]]:
        try:
            if peek:
                return False, await self.get_peek_ck(uid, user_id, bot_id)
            ck = await self.get_self_waves_ck(uid, user_id, bot_id)
            if ck:
                return True, ck
            ck = await self.get_waves_random_cookie(uid, user_id)
            return False, ck
        except Exception:
            # 兜底
            return False, generate_random_jwt_token()

    async def check_self_login(
        self, uid: str, user_id: str, bot_id: str
    ) -> Tuple[Optional[str], Optional[str]]:
        """检查 self CK 并透传错误。

        Returns: (cookie, error_msg)
          (cookie, None)    成功 (含维护中静默继续用旧 ck)
          (None, error)     ck 失效 / 网络异常 / 异常, 上层透传 error 给用户
          (None, None)      未绑定 cookie, 上层报 WAVES_CODE_102
        """
        try:
            waves_user = await WavesUser.select_waves_user(uid, user_id, bot_id, game_id=WAVES_GAME_ID)
            if not waves_user or not waves_user.cookie:
                return None, None
            if self.is_net(uid):
                return None, None  # 国际服走 launcher SDK 链路, 不走 self ck
            if waves_user.status == "无效":
                return None, "登录已过期，请重新登录"

            data = await self.login_log(uid, waves_user.cookie)
            if not data.success:
                await data.mark_cookie_invalid(uid, waves_user.cookie)
                return None, data.throw_msg() or "登录已过期"

            data = await self.refresh_data(uid, waves_user.cookie)
            if not data.success:
                if data.is_server_maintenance:
                    logger.warning(f"[鸣潮·API] 维护中 uid={uid}")
                    return None, data.throw_msg() or "服务器维护中，请稍后再试"
                if data.is_bat_token_invalid:
                    refreshed = await self.refresh_bat_token(waves_user)
                    if refreshed:
                        await WavesUser.update_last_used_time(uid, user_id, bot_id, game_id=WAVES_GAME_ID)
                        return refreshed.cookie, None
                    # bat 失效且 refresh 也失败: 原 cookie 可能仍有效, 不 mark_invalid
                    return None, "登录态过期，请重新登录"
                await data.mark_cookie_invalid(uid, waves_user.cookie)
                return None, data.throw_msg() or "登录已过期"

            await WavesUser.update_last_used_time(uid, user_id, bot_id, game_id=WAVES_GAME_ID)
            return waves_user.cookie, None
        except Exception as e:
            logger.exception(f"[鸣潮·登录检查] uid={uid}: {e}")
            return None, "网络异常，请稍后重试"


    async def get_peek_ck(self, target_uid: str, user_id: str, bot_id: str) -> Optional[str]:
        """以他人视角查 target: 优先请求者当前账号 token, 否则公共池; target 名下的 token 一律不用"""
        target_cks = await WavesUser.get_cookies_by_uid(target_uid)
        self_uid = await WavesBind.get_uid_by_game(user_id, bot_id)
        if self_uid and self_uid != target_uid:
            ck = await self.get_self_waves_ck(self_uid, user_id, bot_id)
            if ck and ck not in target_cks:
                return ck
        return await self.get_waves_random_cookie(target_uid, user_id, exclude_cks=target_cks)

    async def get_waves_random_cookie(
        self, uid: str, user_id: str, exclude_cks: AbstractSet[str] = frozenset()
    ) -> Optional[str]:
        if WutheringWavesConfig.get_config("WavesOnlySelfCk").data:
            return None

        # 公共 ck 随机抽一个可用的; login_log 失败不计次, refresh 最多深探 5 个 (耗配额)
        deep_probe = 0
        for user in await WavesUser.get_random_waves_users(50, exclude_cks):
            if self.is_net(user.uid):
                # 国际服账号 cookie 是 launcher auto_token，作为 kurobbs JWT 用必失败
                continue
            if not await WavesUser.cookie_validate(user.uid):
                continue

            data = await self.login_log(user.uid, user.cookie)
            if not data.success:
                await data.mark_cookie_invalid(user.uid, user.cookie)
                continue

            if deep_probe >= 5:
                break
            deep_probe += 1

            data = await self.refresh_data(user.uid, user.cookie)
            if not data.success and data.is_bat_token_invalid:
                # bat 失效但 login 仍有效: 续 bat 后重探, 不算 cookie 失效
                await self.refresh_bat_token(user)
                data = await self.refresh_data(user.uid, user.cookie)
            if not data.success:
                # 维护 / 续 bat 后仍失败: cookie 未必失效, 不标失效
                if not (data.is_server_maintenance or data.is_bat_token_invalid):
                    await data.mark_cookie_invalid(user.uid, user.cookie)
                continue

            return user.cookie

    async def get_base_info(self, roleId: str, token: str, serverId: Optional[str] = None):
        header = await get_base_header()
        used_headers = await self.get_used_headers(cookie=token, uid=roleId)
        header.update(used_headers)

        data = {
            "gameId": WAVES_GAME_ID,
            "serverId": self.get_server_id(roleId, serverId),
            "roleId": roleId,
        }
        if WutheringWavesConfig.get_config("CacheEverything").data:
            try:
                info = await self._waves_request(BASE_DATA_URL, "POST", header, data=data)
                base_info_path = CACHE_PATH / "base_info"
                _raise_if_cached(info, base_info_path / f"{roleId}.json")
                base_info_path.mkdir(parents=True, exist_ok=True)
                with open(base_info_path / f"{roleId}.json", "w", encoding="utf-8") as f:
                    f.write(json.dumps(info.model_dump(), ensure_ascii=False, indent=4))
            except Exception as e:
                logger.error(f"[鸣潮·API] 获取基础信息失败，返回缓存数据 {e}")
                with open(CACHE_PATH / "base_info" / f"{roleId}.json", "r", encoding="utf-8") as f:
                    info = json.load(f)
                info = KuroApiResp(**info)
        else:
            info = await self._waves_request(BASE_DATA_URL, "POST", header, data=data)
        return info

    async def is_hidden_to_guest(self, roleId: str, token: str) -> bool:
        info = await self.get_base_info(roleId, token)
        return info.success and isinstance(info.data, dict) and info.data.get("showToGuest") is False

    async def get_sign_in_init(
        self, roleId: str, token: str, gameId: int = WAVES_GAME_ID, serverId: Optional[str] = None
    ):
        """签到日历 initSignInV2"""
        header = await get_base_header()
        used_headers = await self.get_used_headers(
            cookie=token, uid=roleId, needToken=True, game_id=gameId
        )
        header.update(used_headers)
        header["devcode"] = ""
        data = {
            "gameId": gameId,
            "serverId": serverId or self.get_server_id(roleId),
            "roleId": roleId,
        }
        return await self._waves_request(SIGNIN_TASK_LIST_URL, "POST", header, data=data)

    async def get_sign_in_surface(self, token: str, gameId: int = WAVES_GAME_ID):
        """签到皮肤资源 signIn/surface"""
        header = await get_base_header()
        header["token"] = token
        data = {"gameId": gameId}
        return await self._waves_request(SIGNIN_SURFACE_URL, "POST", header, data=data)

    async def get_role_info(self, roleId: str, token: str, serverId: Optional[str] = None):
        header = await get_base_header()
        used_headers = await self.get_used_headers(cookie=token, uid=roleId)
        header.update(used_headers)

        data = {
            "gameId": WAVES_GAME_ID,
            "serverId": self.get_server_id(roleId, serverId),
            "roleId": roleId,
        }
        if WutheringWavesConfig.get_config("CacheEverything").data:
            try:
                role_info = await self._waves_request(ROLE_DATA_URL, "POST", header, data=data)
                role_info_path = CACHE_PATH / "role_info"
                _raise_if_cached(role_info, role_info_path / f"{roleId}.json")
                role_info_path.mkdir(parents=True, exist_ok=True)
                with open(role_info_path / f"{roleId}.json", "w", encoding="utf-8") as f:
                    f.write(json.dumps(role_info.model_dump(), ensure_ascii=False, indent=4))
            except Exception as e:
                logger.error(f"[鸣潮·API] 获取基础信息失败，返回缓存数据 {e}")
                with open(CACHE_PATH / "role_info" / f"{roleId}.json", "r", encoding="utf-8") as f:
                    role_info = json.load(f)
                role_info = KuroApiResp(**role_info)
        else:
            role_info = await self._waves_request(ROLE_DATA_URL, "POST", header, data=data)
        return role_info

    async def get_tree(self):
        header = await get_community_header()
        header.update({"wiki_type": "9"})
        data = {"devcode": ""}
        return await self._waves_request(WIKI_TREE_URL, "POST", header, data=data)

    async def get_wiki(self, catalogueId: str):
        header = await get_community_header()
        header.update({"wiki_type": "9"})
        data = {"catalogueId": catalogueId, "limit": 1000}
        return await self._waves_request(WIKI_DETAIL_URL, "POST", header, data=data)

    async def get_role_detail_info(self, charId: str, roleId: str, token: str, serverId: Optional[str] = None):
        header = await get_base_header()
        used_headers = await self.get_used_headers(cookie=token, uid=roleId)
        header.update(used_headers)

        data = {
            "gameId": WAVES_GAME_ID,
            "serverId": self.get_server_id(roleId, serverId),
            "roleId": roleId,
            "channelId": "19",
            "countryCode": "1",
            "id": charId,
        }
        if WutheringWavesConfig.get_config("CacheEverything").data:
            try:
                role_detail = await self._waves_request(ROLE_DETAIL_URL, "POST", header, data=data)
                role_detail_path = CACHE_PATH / "role_detail"
                _raise_if_cached(role_detail, role_detail_path / f"{roleId}_{charId}.json")
                role_detail_path.mkdir(parents=True, exist_ok=True)
                with open(role_detail_path / f"{roleId}_{charId}.json", "w", encoding="utf-8") as f:
                    f.write(json.dumps(role_detail.model_dump(), ensure_ascii=False, indent=4))
            except Exception as e:
                logger.error(f"[鸣潮·API] 获取角色详情失败，返回缓存数据 {e}")
                with open(CACHE_PATH / "role_detail" / f"{roleId}_{charId}.json", "r", encoding="utf-8") as f:
                    role_detail = json.load(f)
                role_detail = KuroApiResp(**role_detail)
        else:
            role_detail = await self._waves_request(ROLE_DETAIL_URL, "POST", header, data=data)
        return role_detail

    async def get_calabash_data(self, roleId: str, token: str, serverId: Optional[str] = None):
        """数据坞"""
        header = await get_base_header()
        used_headers = await self.get_used_headers(cookie=token, uid=roleId)
        header.update(used_headers)

        data = {
            "gameId": WAVES_GAME_ID,
            "serverId": self.get_server_id(roleId, serverId),
            "roleId": roleId,
        }
        if WutheringWavesConfig.get_config("CacheEverything").data:
            try:
                calabash_data = await self._waves_request(CALABASH_DATA_URL, "POST", header, data=data)
                calabash_data_path = CACHE_PATH / "calabash_data"
                _raise_if_cached(calabash_data, calabash_data_path / f"{roleId}.json")
                calabash_data_path.mkdir(parents=True, exist_ok=True)
                with open(calabash_data_path / f"{roleId}.json", "w", encoding="utf-8") as f:
                    f.write(json.dumps(calabash_data.model_dump(), ensure_ascii=False, indent=4))
            except Exception as e:
                logger.error(f"[鸣潮·API] 获取数据坞失败，返回缓存数据 {e}")
                with open(CACHE_PATH / "calabash_data" / f"{roleId}.json", "r", encoding="utf-8") as f:
                    calabash_data = json.load(f)
                calabash_data = KuroApiResp(**calabash_data)
        else:
            calabash_data = await self._waves_request(CALABASH_DATA_URL, "POST", header, data=data)
        return calabash_data

    async def get_skin_data(self, roleId: str, token: str, serverId: Optional[str] = None):
        """服饰"""
        header = await get_base_header()
        used_headers = await self.get_used_headers(cookie=token, uid=roleId)
        header.update(used_headers)

        data = {
            "gameId": WAVES_GAME_ID,
            "serverId": self.get_server_id(roleId, serverId),
            "roleId": roleId,
        }
        if WutheringWavesConfig.get_config("CacheEverything").data:
            try:
                skin_data = await self._waves_request(SKIN_DATA_URL, "POST", header, data=data)
                skin_data_path = CACHE_PATH / "skin_data"
                _raise_if_cached(skin_data, skin_data_path / f"{roleId}.json")
                skin_data_path.mkdir(parents=True, exist_ok=True)
                with open(skin_data_path / f"{roleId}.json", "w", encoding="utf-8") as f:
                    f.write(json.dumps(skin_data.model_dump(), ensure_ascii=False, indent=4))
            except Exception as e:
                logger.error(f"[鸣潮·API] 获取服饰失败，返回缓存数据 {e}")
                with open(CACHE_PATH / "skin_data" / f"{roleId}.json", "r", encoding="utf-8") as f:
                    skin_data = json.load(f)
                skin_data = KuroApiResp(**skin_data)
        else:
            skin_data = await self._waves_request(SKIN_DATA_URL, "POST", header, data=data)
        return skin_data

    async def get_motor_data(self, roleId: str, token: str, serverId: Optional[str] = None):
        """科考摩托"""
        header = await get_base_header()
        used_headers = await self.get_used_headers(cookie=token, uid=roleId)
        header.update(used_headers)

        data = {
            "gameId": WAVES_GAME_ID,
            "serverId": self.get_server_id(roleId, serverId),
            "roleId": roleId,
        }
        if WutheringWavesConfig.get_config("CacheEverything").data:
            try:
                motor_data = await self._waves_request(MOTOR_DATA_URL, "POST", header, data=data)
                motor_data_path = CACHE_PATH / "motor_data"
                _raise_if_cached(motor_data, motor_data_path / f"{roleId}.json")
                motor_data_path.mkdir(parents=True, exist_ok=True)
                with open(motor_data_path / f"{roleId}.json", "w", encoding="utf-8") as f:
                    f.write(json.dumps(motor_data.model_dump(), ensure_ascii=False, indent=4))
            except Exception as e:
                logger.error(f"[鸣潮·API] 获取摩托失败，返回缓存数据 {e}")
                with open(CACHE_PATH / "motor_data" / f"{roleId}.json", "r", encoding="utf-8") as f:
                    motor_data = json.load(f)
                motor_data = KuroApiResp(**motor_data)
        else:
            motor_data = await self._waves_request(MOTOR_DATA_URL, "POST", header, data=data)
        return motor_data

    async def get_explore_data(
        self,
        roleId: str,
        token: str,
        serverId: Optional[str] = None,
        countryCode: str = "1",
    ):
        """探索度"""
        header = await get_base_header()
        used_headers = await self.get_used_headers(cookie=token, uid=roleId)
        header.update(used_headers)

        data = {
            "gameId": WAVES_GAME_ID,
            "serverId": self.get_server_id(roleId, serverId),
            "roleId": roleId,
            "countryCode": countryCode,
        }
        if WutheringWavesConfig.get_config("CacheEverything").data:
            try:
                explore_data = await self._waves_request(EXPLORE_DATA_URL, "POST", header, data=data)
                explore_data_path = CACHE_PATH / "explore_data"
                _raise_if_cached(explore_data, explore_data_path / f"{roleId}.json")
                explore_data_path.mkdir(parents=True, exist_ok=True)
                with open(explore_data_path / f"{roleId}.json", "w", encoding="utf-8") as f:
                    f.write(json.dumps(explore_data.model_dump(), ensure_ascii=False, indent=4))
            except Exception as e:
                logger.error(f"[鸣潮·API] 获取探索度失败，返回缓存数据 {e}")
                with open(CACHE_PATH / "explore_data" / f"{roleId}.json", "r", encoding="utf-8") as f:
                    explore_data = json.load(f)
                explore_data = KuroApiResp(**explore_data)
        else:
            explore_data = await self._waves_request(EXPLORE_DATA_URL, "POST", header, data=data)
        return explore_data

    async def get_challenge_data(self, roleId: str, token: str, serverId: Optional[str] = None):
        """全息"""
        header = await get_base_header()
        used_headers = await self.get_used_headers(cookie=token, uid=roleId)
        header.update(used_headers)

        data = {
            "gameId": WAVES_GAME_ID,
            "serverId": self.get_server_id(roleId, serverId),
            "roleId": roleId,
        }
        if WutheringWavesConfig.get_config("CacheEverything").data:
            try:
                challenge_data = await self._waves_request(CHALLENGE_DATA_URL, "POST", header, data=data)
                challenge_data_path = CACHE_PATH / "challenge_data"
                _raise_if_cached(challenge_data, challenge_data_path / f"{roleId}.json")
                challenge_data_path.mkdir(parents=True, exist_ok=True)
                with open(challenge_data_path / f"{roleId}.json", "w", encoding="utf-8") as f:
                    f.write(json.dumps(challenge_data.model_dump(), ensure_ascii=False, indent=4))
            except Exception as e:
                logger.error(f"[鸣潮·API] 获取全息数据失败，返回缓存数据 {e}")
                with open(CACHE_PATH / "challenge_data" / f"{roleId}.json", "r", encoding="utf-8") as f:
                    challenge_data = json.load(f)
                challenge_data = KuroApiResp(**challenge_data)
        else:
            challenge_data = await self._waves_request(CHALLENGE_DATA_URL, "POST", header, data=data)
        return challenge_data

    async def get_abyss_data(self, roleId: str, token: str, serverId: Optional[str] = None):
        """深渊"""
        header = await get_base_header()
        used_headers = await self.get_used_headers(cookie=token, uid=roleId)
        header.update(used_headers)
        data = {
            "gameId": WAVES_GAME_ID,
            "serverId": self.get_server_id(roleId, serverId),
            "roleId": roleId,
        }
        if WutheringWavesConfig.get_config("CacheEverything").data:
            try:
                abyss_data = await self._waves_request(TOWER_DETAIL_URL, "POST", header, data=data)
                abyss_data_path = CACHE_PATH / "abyss_data"
                _raise_if_cached(abyss_data, abyss_data_path / f"{roleId}.json")
                abyss_data_path.mkdir(parents=True, exist_ok=True)
                with open(abyss_data_path / f"{roleId}.json", "w", encoding="utf-8") as f:
                    f.write(json.dumps(abyss_data.model_dump(), ensure_ascii=False, indent=4))
            except Exception as e:
                logger.error(f"[鸣潮·API] 获取深渊数据失败，返回缓存数据 {e}")
                with open(CACHE_PATH / "abyss_data" / f"{roleId}.json", "r", encoding="utf-8") as f:
                    abyss_data = json.load(f)
                abyss_data = KuroApiResp(**abyss_data)
        else:
            abyss_data = await self._waves_request(TOWER_DETAIL_URL, "POST", header, data=data)
        return abyss_data

    async def get_abyss_index(self, roleId: str, token: str, serverId: Optional[str] = None):
        """深渊"""
        header = await get_base_header()
        used_headers = await self.get_used_headers(cookie=token, uid=roleId)
        header.update(used_headers)

        data = {
            "gameId": WAVES_GAME_ID,
            "serverId": self.get_server_id(roleId, serverId),
            "roleId": roleId,
        }
        if WutheringWavesConfig.get_config("CacheEverything").data:
            try:
                abyss_index = await self._waves_request(TOWER_INDEX_URL, "POST", header, data=data)
                abyss_index_path = CACHE_PATH / "abyss_index"
                _raise_if_cached(abyss_index, abyss_index_path / f"{roleId}.json")
                abyss_index_path.mkdir(parents=True, exist_ok=True)
                with open(abyss_index_path / f"{roleId}.json", "w", encoding="utf-8") as f:
                    f.write(json.dumps(abyss_index.model_dump(), ensure_ascii=False, indent=4))
            except Exception as e:
                logger.error(f"[鸣潮·API] 获取深渊索引失败，返回缓存数据 {e}")
                with open(CACHE_PATH / "abyss_index" / f"{roleId}.json", "r", encoding="utf-8") as f:
                    abyss_index = json.load(f)
                abyss_index = KuroApiResp(**abyss_index)
        else:
            abyss_index = await self._waves_request(TOWER_INDEX_URL, "POST", header, data=data)
        return abyss_index

    async def get_slash_index(self, roleId: str, token: str, serverId: Optional[str] = None):
        """冥海"""
        header = await get_base_header()
        used_headers = await self.get_used_headers(cookie=token, uid=roleId)
        header.update(used_headers)

        data = {
            "gameId": WAVES_GAME_ID,
            "serverId": self.get_server_id(roleId, serverId),
            "roleId": roleId,
        }
        if WutheringWavesConfig.get_config("CacheEverything").data:
            try:
                slash_index = await self._waves_request(SLASH_INDEX_URL, "POST", header, data=data)
                slash_index_path = CACHE_PATH / "slash_index"
                _raise_if_cached(slash_index, slash_index_path / f"{roleId}.json")
                slash_index_path.mkdir(parents=True, exist_ok=True)
                with open(slash_index_path / f"{roleId}.json", "w", encoding="utf-8") as f:
                    f.write(json.dumps(slash_index.model_dump(), ensure_ascii=False, indent=4))
            except Exception as e:
                logger.error(f"[鸣潮·API] 获取冥海索引失败，返回缓存数据 {e}")
                with open(CACHE_PATH / "slash_index" / f"{roleId}.json", "r", encoding="utf-8") as f:
                    slash_index = json.load(f)
                slash_index = KuroApiResp(**slash_index)
        else:
            slash_index = await self._waves_request(SLASH_INDEX_URL, "POST", header, data=data)
        return slash_index

    async def get_slash_detail(self, roleId: str, token: str, serverId: Optional[str] = None):
        """冥海"""
        header = await get_base_header()
        used_headers = await self.get_used_headers(cookie=token, uid=roleId)
        header.update(used_headers)

        data = {
            "gameId": WAVES_GAME_ID,
            "serverId": self.get_server_id(roleId, serverId),
            "roleId": roleId,
        }
        if WutheringWavesConfig.get_config("CacheEverything").data:
            try:
                slash_detail = await self._waves_request(SLASH_DETAIL_URL, "POST", header, data=data)
                slash_detail_path = CACHE_PATH / "slash_detail"
                _raise_if_cached(slash_detail, slash_detail_path / f"{roleId}.json")
                slash_detail_path.mkdir(parents=True, exist_ok=True)
                with open(slash_detail_path / f"{roleId}.json", "w", encoding="utf-8") as f:
                    f.write(json.dumps(slash_detail.model_dump(), ensure_ascii=False, indent=4))
            except Exception as e:
                logger.error(f"[鸣潮·API] 获取冥海详情失败，返回缓存数据 {e}")
                with open(CACHE_PATH / "slash_detail" / f"{roleId}.json", "r", encoding="utf-8") as f:
                    slash_detail = json.load(f)
                slash_detail = KuroApiResp(**slash_detail)
        else:
            slash_detail = await self._waves_request(SLASH_DETAIL_URL, "POST", header, data=data)
        return slash_detail

    async def get_matrix_index(self, roleId: str, token: str, serverId: Optional[str] = None):
        """终焉矩阵 (公开)"""
        header = await get_base_header()
        used_headers = await self.get_used_headers(cookie=token, uid=roleId)
        header.update(used_headers)

        data = {
            "gameId": WAVES_GAME_ID,
            "serverId": self.get_server_id(roleId, serverId),
            "roleId": roleId,
        }
        if WutheringWavesConfig.get_config("CacheEverything").data:
            try:
                matrix_index = await self._waves_request(MATRIX_INDEX_URL, "POST", header, data=data)
                matrix_index_path = CACHE_PATH / "matrix_index"
                _raise_if_cached(matrix_index, matrix_index_path / f"{roleId}.json")
                matrix_index_path.mkdir(parents=True, exist_ok=True)
                with open(matrix_index_path / f"{roleId}.json", "w", encoding="utf-8") as f:
                    f.write(json.dumps(matrix_index.model_dump(), ensure_ascii=False, indent=4))
            except Exception as e:
                logger.error(f"[鸣潮·API] 获取矩阵索引失败，返回缓存数据 {e}")
                with open(CACHE_PATH / "matrix_index" / f"{roleId}.json", "r", encoding="utf-8") as f:
                    matrix_index = json.load(f)
                matrix_index = KuroApiResp(**matrix_index)
        else:
            matrix_index = await self._waves_request(MATRIX_INDEX_URL, "POST", header, data=data)
        return matrix_index

    async def get_matrix_detail(self, roleId: str, token: str, serverId: Optional[str] = None):
        """终焉矩阵 (详情)"""
        header = await get_base_header()
        used_headers = await self.get_used_headers(cookie=token, uid=roleId)
        header.update(used_headers)

        data = {
            "gameId": WAVES_GAME_ID,
            "serverId": self.get_server_id(roleId, serverId),
            "roleId": roleId,
        }
        if WutheringWavesConfig.get_config("CacheEverything").data:
            try:
                matrix_detail = await self._waves_request(MATRIX_DETAIL_URL, "POST", header, data=data)
                matrix_detail_path = CACHE_PATH / "matrix_detail"
                _raise_if_cached(matrix_detail, matrix_detail_path / f"{roleId}.json")
                matrix_detail_path.mkdir(parents=True, exist_ok=True)
                with open(matrix_detail_path / f"{roleId}.json", "w", encoding="utf-8") as f:
                    f.write(json.dumps(matrix_detail.model_dump(), ensure_ascii=False, indent=4))
            except Exception as e:
                logger.error(f"[鸣潮·API] 获取矩阵详情失败，返回缓存数据 {e}")
                with open(CACHE_PATH / "matrix_detail" / f"{roleId}.json", "r", encoding="utf-8") as f:
                    matrix_detail = json.load(f)
                matrix_detail = KuroApiResp(**matrix_detail)
        else:
            matrix_detail = await self._waves_request(MATRIX_DETAIL_URL, "POST", header, data=data)
        return matrix_detail

    async def get_more_activity(self, roleId: str, token: str, serverId: Optional[str] = None):
        """浸梦海床+激斗！向着荣耀之丘"""
        header = await get_base_header()
        used_headers = await self.get_used_headers(cookie=token, uid=roleId)
        header.update(used_headers)

        data = {
            "gameId": WAVES_GAME_ID,
            "serverId": self.get_server_id(roleId, serverId),
            "roleId": roleId,
        }
        return await self._waves_request(MORE_ACTIVITY_URL, "POST", header, data=data)


    async def calculator_refresh_data(
        self,
        roleId: str,
        token: str,
        serverId: Optional[str] = None,
    ):
        header = await get_base_header()
        used_headers = await self.get_used_headers(cookie=token, uid=roleId, needToken=True)
        header.update(used_headers)

        data = {
            "serverId": self.get_server_id(roleId, serverId),
            "roleId": roleId,
        }
        return await self._waves_request(CALCULATOR_REFRESH_DATA_URL, "POST", header, data=data)

    @timed_async_cache(
        86400,
        lambda x: x.success and isinstance(x.data, (dict, list)),
        key=lambda self, token: "online_list_role",
    )
    async def get_online_list_role(self, token: str):
        """所有的角色列表"""
        header = await get_base_header()
        header.update({"token": token})
        data = {}
        return await self._waves_request(ONLINE_LIST_ROLE, "POST", header, data=data)

    @timed_async_cache(
        86400,
        lambda x: x.success and isinstance(x.data, (dict, list)),
        key=lambda self, token: "online_list_weapon",
    )
    async def get_online_list_weapon(self, token: str):
        """所有的武器列表"""
        header = await get_base_header()
        header.update({"token": token})
        data = {}
        return await self._waves_request(ONLINE_LIST_WEAPON, "POST", header, data=data)

    @timed_async_cache(
        86400,
        lambda x: x.success and isinstance(x.data, (dict, list)),
        key=lambda self, token: "online_list_phantom",
    )
    async def get_online_list_phantom(self, token: str):
        """所有的声骸列表"""
        header = await get_base_header()
        header.update({"token": token})
        data = {}
        return await self._waves_request(ONLINE_LIST_PHANTOM, "POST", header, data=data)

    async def get_owned_role_info(
        self,
        roleId: str,
        token: str,
        userId: Optional[str] = None,
        serverId: Optional[str] = None,
    ):
        """已拥有角色信息（包含等级）"""
        header = await get_base_header()
        used_headers = await self.get_used_headers(cookie=token, uid=roleId, needToken=True)
        header.update(used_headers)
        data = {
            "serverId": self.get_server_id(roleId, serverId),
            "roleId": roleId,
        }
        if userId:
            data["userId"] = userId
        return await self._waves_request(OWNED_ROLE_INFO, "POST", header, data=data)

    async def get_develop_role_cultivate_status(
        self,
        roleId: str,
        token: str,
        char_ids: List[str],
        serverId: Optional[str] = None,
    ):
        """角色培养状态"""
        header = await get_base_header()
        used_headers = await self.get_used_headers(cookie=token, uid=roleId, needToken=True)
        header.update(used_headers)
        data = {
            "serverId": self.get_server_id(roleId, serverId),
            "roleId": roleId,
            "ids": ",".join(char_ids),
        }
        return await self._waves_request(ROLE_CULTIVATE_STATUS, "POST", header, data=data)

    async def get_batch_role_cost(
        self,
        roleId: str,
        token: str,
        content: List[Any],
        serverId: Optional[str] = None,
    ):
        """角色培养成本"""
        header = await get_base_header()
        used_headers = await self.get_used_headers(cookie=token, uid=roleId, needToken=True)
        header.update(used_headers)
        data = {
            "serverId": self.get_server_id(roleId, serverId),
            "roleId": roleId,
            "content": json.dumps(content),
        }
        return await self._waves_request(BATCH_ROLE_COST, "POST", header, data=data)

    async def get_period_list(
        self,
        roleId: str,
        token: str,
    ):
        """资源简报列表"""
        header = await get_base_header()
        used_headers = await self.get_used_headers(cookie=token, uid=roleId, needToken=True)
        header.update(used_headers)
        return await self._waves_request(PERIOD_LIST_URL, "GET", header)

    async def get_period_detail(
        self,
        type: Literal["month", "week", "version"],
        period: Union[str, int],
        roleId: str,
        token: str,
        serverId: Optional[str] = None,
    ):
        """资源简报详情"""
        header = await get_base_header()
        used_headers = await self.get_used_headers(cookie=token, uid=roleId, needToken=True)
        header.update(used_headers)
        data = {
            "serverId": self.get_server_id(roleId, serverId),
            "roleId": roleId,
            "period": period,
        }
        if type == "month":
            url = MONTH_LIST_URL
        elif type == "week":
            url = WEEK_LIST_URL
        elif type == "version":
            url = VERSION_LIST_URL
        return await self._waves_request(url, "POST", header, data=data)

    async def get_gacha_log(
        self,
        cardPoolType: str,
        recordId: str,
        roleId: str,
        serverId: Optional[str] = None,
    ):
        """抽卡记录"""
        header = {"Content-Type": "application/json;charset=UTF-8"}
        data = {
            "playerId": roleId,
            "cardPoolType": cardPoolType,
            "serverId": self.get_server_id(roleId, serverId),
            "languageCode": "zh-Hans",
            "recordId": recordId,
        }
        url = GACHA_NET_LOG_URL if self.is_net(roleId) else GACHA_LOG_URL
        return await self._waves_request(url, "POST", header, json_data=data)

    async def get_ann_list_by_type(self, eventType: str = "", pageSize: Optional[int] = None):
        """获取公告列表"""
        data: Dict[str, Any] = {"gameId": WAVES_GAME_ID}
        if eventType:
            data.update({"eventType": eventType})
        if pageSize:
            data.update({"pageSize": pageSize})
        headers = await get_community_header()
        return await self._waves_request(ANN_LIST_URL, "POST", headers, data=data)

    async def get_ann_detail(self, post_id: str):
        """获取公告详情"""
        if post_id in self.ann_map:
            return self.ann_map[post_id]

        headers = await get_community_header()
        headers.update({"token": "", "devcode": ""})
        data = {"isOnlyPublisher": 1, "postId": post_id, "showOrderType": 2}
        res = await self._waves_request(ANN_CONTENT_URL, "POST", headers, data=data)
        if res.success:
            raw_data = res.model_dump()
            if "headCodeUrl" in raw_data["data"]:
                raw_data["data"]["postDetail"]["headCodeUrl"] = raw_data["data"]["headCodeUrl"]
            self.ann_map[post_id] = raw_data["data"]["postDetail"]
            return raw_data["data"]["postDetail"]
        return {}

    async def get_ann_list(self, is_cache: bool = False):
        """获取公告列表"""
        if is_cache and self.ann_list_data:
            return self.ann_list_data

        self.ann_list_data = []
        for _event in self.event_type.keys():
            res = await self.get_ann_list_by_type(eventType=_event, pageSize=9)
            if res.success:
                raw_data = res.model_dump()
                value = [{**x, "id": int(x["id"])} for x in raw_data["data"]["list"]]
                self.ann_list_data.extend(value)

        bbs_sub = WutheringWavesConfig.get_config("WavesAnnBBSSub").data
        for bbs_id in bbs_sub:
            res = await self.get_bbs_list(bbs_id, pageIndex=1, pageSize=9)
            if not res.success:
                continue
            raw_data = res.model_dump()
            value = [{**x, "id": int(x["postId"])} for x in raw_data["data"]["postList"]]
            self.ann_list_data.extend(value)

        res = await self.get_bbs_list("10011001", pageIndex=1, pageSize=20)
        if res.success:
            raw_data = res.model_dump()
            post_list = [x for x in raw_data["data"]["postList"] if x.get("gameId") == WAVES_GAME_ID]
            post_list.sort(key=lambda x: x.get("showTime", 0), reverse=True)
            value = [{**x, "id": int(x["postId"]), "eventType": 4} for x in post_list[:9]]
            self.ann_list_data.extend(value)

        return self.ann_list_data

    async def get_bbs_list(
        self,
        otherUserId: Union[int, str],
        pageIndex: int = 1,
        pageSize: int = 10,
    ):
        """获取BBS列表"""
        headers = await get_community_header()
        headers.update({"token": "", "devCode": ""})
        data = {
            "searchType": 1,
            "type": 2,
            "otherUserId": otherUserId,
            "pageIndex": pageIndex,
            "pageSize": pageSize,
        }
        res = await self._waves_request(BBS_LIST, "POST", headers, data=data)
        return res

    async def get_user_mine_v2(self, token: str):
        """获取用户信息（库洛币等）"""
        headers = await get_base_header()
        headers.update({"token": token})
        data = {}
        res = await self._waves_request(MINE_V2_URL, "POST", headers, data=data)
        return res

    async def get_data_review(self, token: str):
        """获取签到数据回顾"""
        headers = await get_base_header()
        headers.update({"token": token, "version": KURO_VERSION})
        return await self._waves_request(DATA_REVIEW_URL, "GET", headers)

    async def get_wiki_home(self):
        """获取wiki首页"""
        headers = await get_community_header()
        headers.update({"wiki_type": "9"})
        res = await self._waves_request(WIKI_HOME_URL, "POST", headers)
        if res.success:
            return res.model_dump()
        return {}

    async def get_entry_detail(self, entry_id: str):
        """获取entry详情"""
        if entry_id in self.entry_detail_map:
            return self.entry_detail_map[entry_id]

        headers = await get_community_header()
        headers.update({"wiki_type": "9"})
        data = {"id": entry_id}
        res = await self._waves_request(WIKI_ENTRY_DETAIL_URL, "POST", headers, data=data)
        if res.success:
            raw_data = res.model_dump()
            self.entry_detail_map[entry_id] = raw_data
            return raw_data
        return {}
