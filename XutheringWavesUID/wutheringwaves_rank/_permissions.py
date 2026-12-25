"""rank 公共：token 限制配置 + 活跃用户过滤。

原本在 darw_rank_card / draw_rank_list_card / draw_gacha_rank_card 各复制一份。
"""
import time
from typing import Dict, List, Optional, Tuple

from sqlmodel import col, or_, null, select

from ..utils.database.models import WavesBind, WavesUser, WavesUserActivity
from ..utils.database._session import with_read_session
from core_kuro.api import KuroConfig
from ..wutheringwaves_config import WutheringWavesConfig


@with_read_session
async def _get_token_users_map(cls, session, group_id) -> Dict[Tuple[str, str], str]:
    members = select(WavesBind.user_id).where(col(WavesBind.group_id).contains(group_id))
    sql = select(cls.user_id, cls.uid, cls.cookie).where(
        col(cls.user_id).in_(members),
        or_(col(cls.status) == null(), col(cls.status) == ""),
        col(cls.cookie) != null(),
        col(cls.cookie) != "",
    )
    result = await session.execute(sql)
    return {(user_id, uid): cookie for user_id, uid, cookie in result.all()}


@with_read_session
async def _get_last_active_map(cls, session, user_ids) -> Dict[Tuple[str, str, str], Optional[int]]:
    sql = (
        select(cls.user_id, cls.bot_id, cls.bot_self_id, cls.last_active_time)
        .where(col(cls.user_id).in_(user_ids))
        .order_by(cls.id)
    )
    result = await session.execute(sql)
    last_active: Dict[Tuple[str, str, str], Optional[int]] = {}
    for user_id, bot_id, bot_self_id, last_active_time in result.all():
        last_active.setdefault((user_id, bot_id, bot_self_id or ""), last_active_time)
    return last_active


async def get_rank_token_condition(ev) -> Tuple[bool, Dict[Tuple[str, str], str]]:
    """检查排行的 token 权限配置。

    返回 (flag, wavesTokenUsersMap):
    - flag=True 表示当前群/全局开启了"登录后排行"，需用 wavesTokenUsersMap 过滤
    - wavesTokenUsersMap: (user_id, uid) -> cookie
    """
    tokenLimitFlag = False
    wavesTokenUsersMap: Dict[Tuple[str, str], str] = {}

    WavesRankNoLimitGroup = WutheringWavesConfig.get_config("WavesRankNoLimitGroup").data
    if ev.group_id and WavesRankNoLimitGroup and ev.group_id in WavesRankNoLimitGroup:
        return tokenLimitFlag, wavesTokenUsersMap

    WavesRankUseTokenGroup = WutheringWavesConfig.get_config("WavesRankUseTokenGroup").data
    RankUseToken = WutheringWavesConfig.get_config("RankUseToken").data
    if (ev.group_id and WavesRankUseTokenGroup and ev.group_id in WavesRankUseTokenGroup) or RankUseToken:
        wavesTokenUsersMap = await _get_token_users_map(WavesUser, ev.group_id)
        tokenLimitFlag = True

    return tokenLimitFlag, wavesTokenUsersMap


async def get_group_uids(ev) -> List[str]:
    """群成员绑定的全部特征码"""
    users = await WavesBind.get_group_all_uid(ev.group_id)
    return list(dict.fromkeys(uid for user in users or [] if user.uid for uid in user.uid.split("_")))


async def filter_active_group_users(
    users: List[WavesBind],
    bot_id: str,
    bot_self_id: Optional[str] = None,
) -> List[WavesBind]:
    """筛掉超过 ActiveUserDays 天没有活动记录的用户。"""
    active_days = KuroConfig.get_config("ActiveUserDays").data
    if not users or not active_days:
        return users

    self_id = bot_self_id or ""
    user_ids = {user.user_id for user in users if user.user_id}
    last_active = await _get_last_active_map(WavesUserActivity, user_ids)
    threshold_time = int(time.time()) - active_days * 24 * 60 * 60

    active_user_ids = set()
    for user in users:
        key = (user.user_id, user.bot_id or bot_id, self_id)
        if key not in last_active:
            key = (user.user_id, self_id, "")
        if (last_active.get(key) or 0) >= threshold_time:
            active_user_ids.add(user.user_id)
    return [user for user in users if user.user_id in active_user_ids]
