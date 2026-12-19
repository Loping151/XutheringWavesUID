from typing import Any, Dict, Type, TypeVar

from sqlmodel import Field, select
from sqlalchemy.ext.asyncio import AsyncSession

from gsuid_core.logger import logger
from gsuid_core.webconsole.mount_app import PageSchema, GsAdminModel, site
from gsuid_core.utils.database.startup import exec_list
from gsuid_core.utils.database.base_models import (
    BaseIDModel,
    with_session,
)

from ._session import with_read_session
from .waves_gacha_cloud import WavesGachaCloud
from .waves_custom_weight import WavesCustomWeight, WavesGroupWeight, ensure_tables as _ensure_custom_weight_tables

from gsuid_core.server import on_core_start

from core_kuro.api import (WavesBind, WavesUser, WavesStaminaRecord, WavesUserSdk, WavesSubscribe, WavesUserActivity, auto_add_missing_columns)

__all__ = ["WavesBind", "WavesUser", "WavesStaminaRecord", "WavesUserSdk", "WavesSubscribe", "WavesUserActivity", "WavesLangSettings", "WavesCustomWeight", "WavesGroupWeight", "WavesGachaCloud"]

exec_list.extend([
        'CREATE TABLE IF NOT EXISTS "WavesGachaCloud" (id INTEGER NOT NULL, bot_id VARCHAR NOT NULL, user_id VARCHAR NOT NULL, uid VARCHAR NOT NULL, login_info VARCHAR NOT NULL, is_valid BOOLEAN NOT NULL, created_time INTEGER, last_used_time INTEGER, PRIMARY KEY (id))',
        'CREATE INDEX IF NOT EXISTS "ix_WavesGachaCloud_uid" ON "WavesGachaCloud" (uid)',
])

T_WavesLangSettings = TypeVar("T_WavesLangSettings", bound="WavesLangSettings")


class WavesLangSettings(BaseIDModel, table=True):
    """用户语言设置表"""

    __tablename__ = "WavesLangSettings"
    __table_args__: Dict[str, Any] = {"extend_existing": True}

    user_id: str = Field(default="", title="账号", unique=True)
    lang: str = Field(default="", title="语言设置")

    @classmethod
    @with_read_session
    async def get_lang(
        cls: Type[T_WavesLangSettings],
        session: AsyncSession,
        user_id: str,
    ) -> str:
        """获取用户语言设置，默认返回空字符串（即 chs）"""
        result = await session.execute(
            select(cls).where(cls.user_id == user_id)
        )
        record = result.scalars().first()
        return record.lang if record else ""

    @classmethod
    @with_session
    async def set_lang(
        cls: Type[T_WavesLangSettings],
        session: AsyncSession,
        user_id: str,
        lang: str,
    ) -> None:
        """设置用户语言"""
        result = await session.execute(
            select(cls).where(cls.user_id == user_id)
        )
        record = result.scalars().first()
        if record:
            record.lang = lang
        else:
            session.add(cls(user_id=user_id, lang=lang))


@site.register_admin
class WavesGachaCloudAdmin(GsAdminModel):
    pk_name = "id"
    page_schema = PageSchema(
        label="鸣潮云登录",
        icon="fa fa-cloud",
    )  # type: ignore

    model = WavesGachaCloud


@on_core_start
async def _waves_auto_migrate():
    try:
        await _ensure_custom_weight_tables()
    except Exception as e:
        logger.warning(f"[鸣潮·补列] 自定义权重表创建失败: {e}")
    await auto_add_missing_columns(__name__, log_prefix="[鸣潮·补列]")
