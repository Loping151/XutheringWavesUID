import gzip
import json
import asyncio
from typing import Union

import httpx

from gsuid_core.models import Event
from gsuid_core.logger import logger
from gsuid_core.utils.image.convert import convert_img

from ..utils.util import hide_uid, get_hide_uid_pref
from ..utils.image import img_to_b64, pil_to_b64, get_event_avatar
from ..utils.imagetool import draw_pic_with_ring
from ..utils.api.wwapi import ASSEMBLY_URL
from .draw_assembly_pil import stand, image_path, compose_assembly
from ..utils.player_store import read_player_json
from ..utils.render_utils import PLAYWRIGHT_AVAILABLE, render_html, get_footer_b64
from ..wutheringwaves_config import PREFIX, WutheringWavesConfig
from ..wutheringwaves_charinfo import base_info_cache
from ..utils.resource.RESOURCE_PATH import PLAYER_PATH, waves_templates
from ..utils.resource.download_file import get_phantom_img


async def get_assembly(uid: str, raws: list) -> Union[str, dict]:
    token = WutheringWavesConfig.get_config("WavesToken").data
    body = await asyncio.to_thread(lambda: gzip.compress(json.dumps(raws, ensure_ascii=False).encode()))
    async with httpx.AsyncClient() as client:
        try:
            res = await client.post(
                ASSEMBLY_URL,
                params={"waves_id": uid},
                content=body,
                headers={
                    "Content-Type": "application/json",
                    "Content-Encoding": "gzip",
                    "Authorization": f"Bearer {token}",
                },
                timeout=httpx.Timeout(60, connect=10),
            )
            reply = res.json()
            if res.status_code == 200:
                return reply["data"]
            logger.warning(f"[鸣潮·声骸优化] 获取失败: {res.status_code} - {res.text}")
            if res.status_code == 429:
                return f"[鸣潮] {reply['message']}"
        except Exception as e:
            logger.exception(f"[鸣潮·声骸优化] 获取失败: {e}")
    return "[鸣潮] 声骸优化计算失败，请稍后再试"


def _build_context(page: dict, user: dict) -> dict:
    art, sets = {}, {}
    heads = {r["id"] for r in (*page["free"], *page["new"], *page["idle"], *(r for _, rows in page["keep"] for r in rows))}
    rows = [r for g in page["groups"] for r in g["rows"]]
    for r in rows:
        heads.add(r["id"])
        art[f"p{r['id']}"] = img_to_b64(image_path("pile", r["id"]), quality=80, bake=True)
        for i in r["items"]:
            art[f"e{i['id']}"] = img_to_b64(image_path("echo", i["id"]), quality=80, bake=True, cover_size=(180, 180))
            sets.setdefault(i["sonata"], len(sets))
            if i["from"]:
                heads.add(i["from"]["id"])
    for k in heads:
        art[f"h{k}"] = img_to_b64(image_path("head", k), quality=80, bake=True, cover_size=(160, 160))
    for name, k in sets.items():
        art[f"s{k}"] = img_to_b64(image_path("set", name), quality=80, bake=True, cover_size=(76, 76))
    return {
        "page": page,
        "user": user,
        "art": art,
        "sets": sets,
        "fields": {r["id"]: r["tone"]["field"] for r in rows},
        "stand": stand(page["lineup"]),
        "footer": get_footer_b64(footer_type="white") or "",
    }


async def draw_assembly_img(ev: Event, uid: str, user_id: str) -> Union[str, bytes]:
    if not WutheringWavesConfig.get_config("WavesToken").data:
        return "[鸣潮] 未配置 WavesToken（总排行 token），请先在配置中填写"
    info, _, _ = await base_info_cache.load_account_context(uid, user_id, ev.bot_id)
    if isinstance(info, str):
        return info
    raws = await read_player_json(PLAYER_PATH / uid / "rawData.json")
    if not raws:
        return f"[鸣潮] 未找到角色信息，请先使用[{PREFIX}刷新面板]进行刷新！"

    page = await get_assembly(uid, raws)
    if isinstance(page, str):
        return page
    if not page["groups"]:
        return "[鸣潮] 当前声骸无需调整，可将备选声骸装备至非主力角色，参与建议生成"

    icons = {
        p["phantomProp"]["phantomId"]: p["phantomProp"].get("iconUrl", "")
        for r in raws
        for p in (r.get("phantomData") or {}).get("equipPhantomList") or []
        if p and p.get("phantomProp")
    }
    await asyncio.gather(
        *(get_phantom_img(k, icons.get(k, "")) for k in {i["id"] for g in page["groups"] for r in g["rows"] for i in r["items"]})
    )
    user = {
        "name": info.name[:10],
        "uid": hide_uid(info.id, user_pref=await get_hide_uid_pref(uid, user_id, ev.bot_id)),
        "level": info.level if info.is_full else 0,
        "world": info.worldLevel if info.is_full else 0,
    }

    if PLAYWRIGHT_AVAILABLE and WutheringWavesConfig.get_config("UseHtmlRender").data:
        try:
            user["avatar"] = await asyncio.to_thread(pil_to_b64, await get_event_avatar(ev), quality=75)
            context = await asyncio.to_thread(_build_context, page, user)
            img_bytes = await render_html(waves_templates, "assembly.html", context)
            if img_bytes:
                return img_bytes
            logger.warning("[鸣潮·声骸优化] Playwright 渲染返回空, 正在回退到 PIL 渲染")
        except Exception as e:
            logger.exception(f"[鸣潮·声骸优化] HTML渲染失败: {e}")
    avatar, ring = await draw_pic_with_ring(ev)
    return await convert_img(await compose_assembly(page, avatar, ring, user))
