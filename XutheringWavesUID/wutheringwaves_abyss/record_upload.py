"""矩阵/冥海记录上传: 队伍角色面板缺失或过旧时, 先用本人登录刷新涉及角色再上传"""
import asyncio
from typing import Any, Dict, List, Set, Tuple

from gsuid_core.logger import logger
from gsuid_core.models import Event

from ..utils.char_info_utils import get_all_roleid_detail_info, get_rover_detail_map, lookup_chain_with_rover
from ..utils.queues.queues import push_item
from ..utils.refresh_char_detail import refresh_char, refresh_lock
from ..utils.resource.constant import SPECIAL_CHAR

_BG_TASKS: set = set()
_pending: Set[Tuple[str, str]] = set()
_refreshed: Dict[Tuple[str, str], int] = {}  # (uid, 队列) -> 已刷新过的总分


def _team_outdated(queue: str, score: int, chains: List[int]) -> bool:
    try:
        from ..utils.waves_build.upload_gateway import team_outdated
    except ImportError:
        return False
    return team_outdated(queue, score, chains)


async def _outdated_roles(uid: str, queue: str, teams: List[Tuple[List[int], int]]) -> Tuple[Set[int], Set[int]]:
    """返回 (需要刷新的角色, 其中必须刷新成功才能上传的角色)"""
    raw_map = await get_all_roleid_detail_info(uid) or {}
    rover_map = await get_rover_detail_map(uid)
    missing, required = set(), set()
    for char_ids, score in teams:
        if score <= 0:
            continue
        chains = []
        for char_id in char_ids:
            chain, _, hide = lookup_chain_with_rover(raw_map, rover_map, char_id)
            chains.append(chain)
            if hide if str(char_id) in SPECIAL_CHAR else str(char_id) not in raw_map:
                missing.add(char_id)
        if _team_outdated(queue, score, chains):
            required.update(char_ids)
    return missing | required, required


async def push_record(
    ev: Event, uid: str, user_id: str, ck: str, queue: str, item: Dict[str, Any], teams: List[Tuple[List[int], int]]
):
    key = (uid, queue)
    if key in _pending:
        return
    role_ids, required = await _outdated_roles(uid, queue, teams)
    if not role_ids or _refreshed.get(key) == item["score"]:
        push_item(queue, item)
        return

    async def _refresh_then_push():
        try:
            logger.info(f"[鸣潮·战绩上传] uid={uid} 有 {len(role_ids)} 个角色面板缺失或过旧, 刷新后再上传")
            failed = set()
            for role_id in role_ids:
                uploads: List[asyncio.Task] = []
                async with refresh_lock(uid, "single"):
                    await refresh_char(
                        ev, uid, user_id, ck=ck, is_self_ck=True, refresh_type=[str(role_id)], is_silent_diff=True,
                        uploads=uploads,
                    )
                # 面板入库后再传战绩
                if not uploads or not all(await asyncio.gather(*uploads)):
                    failed.add(role_id)
            if failed & required:
                logger.warning(f"[鸣潮·战绩上传] uid={uid} 角色刷新或上传失败, 本次不上传: {sorted(failed)}")
                return
            _refreshed[key] = item["score"]
            push_item(queue, item)
        except Exception as e:
            logger.warning(f"[鸣潮·战绩上传] uid={uid} 刷新后上传失败: {e}")
        finally:
            _pending.discard(key)

    _pending.add(key)
    task = asyncio.create_task(_refresh_then_push())
    _BG_TASKS.add(task)
    task.add_done_callback(_BG_TASKS.discard)
