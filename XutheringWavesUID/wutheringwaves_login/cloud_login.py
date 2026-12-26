from __future__ import annotations

import json
import threading
from typing import Any, Dict, Optional


from gsuid_core.bot import Bot
from gsuid_core.logger import logger
from gsuid_core.models import Event

from ..utils.database.models import WavesBind
from ..utils.database.waves_gacha_cloud import WavesGachaCloud
from ..utils.download_utils import import_after_build_copy
from ..utils.util import get_hide_uid_pref, hide_uid
from ..utils.waves_api import waves_api
from ..wutheringwaves_config import PREFIX
import sys
from core_kuro.api import config, cloud_login_entry as cloud_login_entry

GAME_TITLE = "[鸣潮]"
LOGIN_FLOW = "cloud"

_CLOUD_API_MODULE = None
_CLOUD_API_IMPORT_LOCK = threading.RLock()


def _get_cloud_api_module():
    global _CLOUD_API_MODULE
    if _CLOUD_API_MODULE is None:
        with _CLOUD_API_IMPORT_LOCK:
            if _CLOUD_API_MODULE is None:
                _CLOUD_API_MODULE = import_after_build_copy(
                    "..utils.waves_build.cloud_api",
                    package=__package__,
                )
    return _CLOUD_API_MODULE


def _cloud_api():
    return _get_cloud_api_module().cloud_api


# ===== 复用续期（DB 薄封装，请求链在 cloud_api）=================
async def select_cloud_record(
    user_id: str, bot_id: str, uid: str
) -> Optional[WavesGachaCloud]:
    """自己没有有效记录时，改用同 uid 最近一份有效的。"""
    own = await WavesGachaCloud.select_record(user_id, bot_id, uid)
    if own and own.is_valid:
        return own
    latest = await WavesGachaCloud.select_latest_valid_by_uid(uid)
    if latest and await waves_api.get_self_waves_ck(uid, user_id, bot_id):
        return latest
    return own


async def fetch_cloud_record_id(
    user_id: str, bot_id: str, uid: str
) -> Optional[str]:
    """复用已存登录信息取 recordId。失效才标记无效；网络等临时失败保留记录。"""
    record = await WavesGachaCloud.select_record(user_id, bot_id, uid)
    if not record or not record.is_valid or not record.login_info:
        return None
    try:
        info: Dict[str, Any] = json.loads(record.login_info)
    except Exception:
        await WavesGachaCloud.mark_invalid(user_id, bot_id, uid)
        return None

    record_id, new_info, status = await _cloud_api().refresh_record_id(info)
    if status == "ok":
        if new_info is not None:
            await WavesGachaCloud.update_login_info(
                user_id, bot_id, uid, json.dumps(new_info, ensure_ascii=False)
            )
        else:
            await WavesGachaCloud.update_last_used(user_id, bot_id, uid)
        return record_id
    if status == "invalid":
        await WavesGachaCloud.mark_invalid(user_id, bot_id, uid)
    else:
        logger.warning(f"[鸣潮·云登录] recordId 续期临时失败 uid={uid}，保留记录")
    return None


# ===== 存表 + 绑定 + 拉抽卡 =====================================
async def _persist_and_bind(
    user_id: str,
    bot_id: str,
    group_id: Optional[str],
    uid: str,
    login_info: Dict[str, Any],
) -> None:
    await WavesGachaCloud.upsert(
        user_id, bot_id, uid, json.dumps(login_info, ensure_ascii=False)
    )
    res = await WavesBind.insert_waves_uid(user_id, bot_id, uid, group_id, lenth_limit=9)
    if res in (0, -2):
        await WavesBind.switch_uid_by_game(user_id, bot_id, uid)


# ===== 登录成功 → 入库后尝试更新一次抽卡记录 ===================
async def _login_then_update(bot: Bot, ev: Event, uid: str, record_id: str):
    at_sender = True if ev.group_id else False
    user_pref = await get_hide_uid_pref(uid, ev.user_id, ev.bot_id)

    await bot.send(
        (" " if at_sender else "")
        + f"{GAME_TITLE} 云登录成功，已记录 UID{hide_uid(uid, user_pref)}\n"
        + f"正在尝试更新抽卡记录！以后更新可使用【{PREFIX}更新抽卡记录】",
        at_sender=at_sender,
    )
    from ..wutheringwaves_gachalog import pull_cloud_gacha

    await pull_cloud_gacha(bot, ev, uid, record_id)


config.cloud = sys.modules[__name__]
