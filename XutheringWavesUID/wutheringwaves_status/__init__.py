from sqlmodel import col, func, null, or_, select

from gsuid_core.status.plugin_status import register_status

from ..utils.image import get_ICON
from ..utils.database.models import WavesBind, WavesUser
from ..utils.database._session import with_read_session
from core_kuro.api import KuroConfig


@with_read_session
async def _count_rows(cls, session, *conditions) -> int:
    result = await session.execute(select(func.count()).select_from(cls).where(*conditions))
    return result.scalar_one()


async def get_user_num():
    return await _count_rows(
        WavesUser,
        or_(col(WavesUser.status) == null(), col(WavesUser.status) == ""),
        col(WavesUser.cookie) != "",
    )


async def get_add_num():
    # 仅统计鸣潮绑定行 (uid 非空); 战双 pgr 绑定不计入。
    return await _count_rows(WavesBind, col(WavesBind.uid) != "")


async def get_active_user_num():
    active_days = KuroConfig.get_config("ActiveUserDays").data
    count = await WavesUser.get_active_user_count(active_days)
    return count


register_status(
    get_ICON(),
    "XutheringWavesUID",
    {
        "绑定UID": get_add_num,
        "登录账号": get_user_num,
        "活跃账号数": get_active_user_num,
    },
)
