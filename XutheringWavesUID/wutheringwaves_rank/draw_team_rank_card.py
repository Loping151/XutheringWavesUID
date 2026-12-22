import time
import asyncio
from typing import Dict, List, Tuple, Union, Optional

import httpx
from PIL import Image, ImageDraw

from gsuid_core.bot import Bot
from gsuid_core.logger import logger
from gsuid_core.models import Event
from gsuid_core.utils.image.convert import convert_img

from .rank_avatar import get_avatar
from ._permissions import get_group_uids
from .rank_badge import draw_rank_badge, paste_chain_badge, draw_bot_name_badge
from .pagination import RANK_PAGE_SIZE
from .draw_all_rank_card import TEXT_PATH, TITLE_II, logo_img, char_mask2
from ..utils.util import hide_uid, get_version, build_uid_masker
from ..utils.image import (
    RED,
    GREY,
    SPECIAL_GOLD,
    WEAPON_RESONLEVEL_COLOR,
    add_footer,
    crop_center_img,
    get_square_avatar,
    get_square_weapon,
    get_custom_waves_bg,
    get_role_pile_default,
)
from ..utils.imagetool import get_weapon_icon_bg
from ..utils.pile_offset import place_rank_pile, read_rank_offset
from ..utils.api.wwapi import (
    GET_TEAM_RANK_URL,
    TeamRankChar,
    TeamRankItem,
    TeamRankDetail,
    TeamRankResponse,
)
from ..utils.ascension.weapon import get_weapon_model
from ..utils.name_convert import alias_to_char_name, char_name_to_char_id, easy_id_to_name
from ..utils.rank_cond import RankCond
from ..utils.damage.abstract import TeamDetailRegister
from ..utils.database.models import WavesBind
from ..wutheringwaves_config import WutheringWavesConfig, PREFIX
from ..utils.fonts.waves_fonts import (
    fit_text,
    waves_font_14,
    waves_font_16,
    waves_font_18,
    waves_font_20,
    waves_font_24,
    waves_font_28,
    waves_font_30,
    waves_font_34,
    waves_font_44,
)
from ..utils.resource.constant import SPECIAL_CHAR_NAME, randomize_special_char_id


async def get_team_rank(item: TeamRankItem) -> Optional[TeamRankResponse]:
    WavesToken = WutheringWavesConfig.get_config("WavesToken").data

    if not WavesToken:
        return

    async with httpx.AsyncClient() as client:
        try:
            res = await client.post(
                GET_TEAM_RANK_URL,
                json=item.model_dump(),
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {WavesToken}",
                },
                timeout=httpx.Timeout(10),
            )
            if res.status_code == 200:
                return TeamRankResponse.model_validate(res.json())
            else:
                logger.warning(f"[鸣潮·队伍排行] 获取远端排行失败: {res.status_code} - {res.text}")
        except Exception as e:
            logger.exception(f"[鸣潮·队伍排行] 获取远端排行失败: {e}")


def team_boards() -> Dict[int, List[Tuple[int, ...]]]:
    """{主C id: [队友id, ...]}, 顺序即队伍序号"""
    return {int(char_id): [t["mates"] for t in teams] for char_id, teams in TeamDetailRegister._id_cls_map.items()}


def team_names(char_id: str) -> str:
    teams = TeamDetailRegister.find_class(char_id) or []
    return "\n".join(f"{i}. {t['title']}" for i, t in enumerate(teams, 1))


def _team_id(mates) -> int:
    team_id = 0
    for mate in sorted(mates):
        team_id = team_id * 10000 + mate
    return team_id


async def _member_block(member: TeamRankChar) -> Image.Image:
    """头像(链标在右下角), 右侧小武器(谐振标在右下角)与声骸分数"""
    block = Image.new("RGBA", (146, 76), color=(255, 255, 255, 0))
    avatar = await get_square_avatar(randomize_special_char_id(member.char_id))
    avatar = avatar.resize((72, 72), Image.Resampling.LANCZOS)
    paste_chain_badge(avatar, member.chain, 22)
    block.alpha_composite(avatar, (0, 2))

    model = get_weapon_model(member.weapon_id)
    weapon = get_weapon_icon_bg(model.starLevel if model else 5, TEXT_PATH).convert("RGBA")
    weapon.alpha_composite(crop_center_img(await get_square_weapon(member.weapon_id), 110, 110), (10, 20))
    weapon = weapon.crop(weapon.getbbox()).resize((44, 44), Image.Resampling.LANCZOS)
    block.alpha_composite(weapon, (78, 2))

    draw = ImageDraw.Draw(block)
    # 亮底(5阶)压暗以保证白字清晰
    rc = WEAPON_RESONLEVEL_COLOR[member.reson]
    if 0.299 * rc[0] + 0.587 * rc[1] + 0.114 * rc[2] > 135:
        rc = tuple(int(c * 0.6) for c in rc)
    draw.rounded_rectangle([102, 31, 132, 48], radius=4, fill=rc + (int(0.9 * 255),))
    draw.text((117, 40), f"{member.reson}阶", "white", waves_font_14, "mm")
    if member.phantom_score > 0:
        draw.text((78, 63), f"{int(member.phantom_score * 100) / 100:.2f}", "white", waves_font_18, "lm")
    return block


async def draw_team_rank_card(
    bot: Bot,
    ev: Event,
    char: str,
    team_index: int,
    pages: int,
    cond: RankCond = RankCond(),
    mate_conds: Optional[Dict[int, RankCond]] = None,
    total: bool = True,
) -> Union[str, bytes]:
    self_uid = ""
    try:
        self_uid = await WavesBind.get_uid_by_game(ev.user_id, ev.bot_id) or ""
    except Exception:
        pass
    char_id = char_name_to_char_id(char)
    if not char_id:
        return "未找到指定角色, 请检查输入是否正确！"
    char_name = alias_to_char_name(char)

    teams = TeamDetailRegister.find_class(char_id)
    if not teams:
        return f"[鸣潮] 角色【{char_name}】暂无队伍排行"
    names = team_names(char_id)
    command = f"{PREFIX}{char_name}队伍{'总' if total else ''}排行"
    if team_index > len(teams):
        return f"[鸣潮] 角色【{char_name}】的队伍排行:\n{names}\n翻页请加空格, 如 {command}1 2"
    team = teams[team_index - 1]
    damage_name = team["title"].rsplit("/", 1)[-1]
    mate_conds = mate_conds or {}
    label = " ".join(
        ([cond.label] if cond.active else []) + [f"{easy_id_to_name(str(m))}{c.label}" for m, c in mate_conds.items()]
    )

    group_uids = None if total else await get_group_uids(ev)
    if not total and not group_uids:
        return f"[鸣潮] 群【{ev.group_id}】暂无面板数据\n请【{PREFIX}登录】并【{PREFIX}刷新面板】后再使用"

    start_time = time.time()
    mates = [mate_conds.get(mate, RankCond()) for mate in sorted(team["mates"])]
    item = TeamRankItem(
        char_id=int(char_id),
        team_id=_team_id(team["mates"]),
        page=pages,
        page_num=RANK_PAGE_SIZE,
        waves_id=self_uid,
        version=get_version(dynamic=True, waves_id=self_uid, char_id=char_id, rank_type="队伍", pages=pages),
        **cond.params(),
        mate_chains=[c.chain for c in mates],
        mate_signature_resons=[c.signature_reson for c in mates],
        waves_ids=group_uids,
    )
    resp = await get_team_rank(item)
    if not resp:
        return "获取排行失败"
    if resp.message and not resp.data:
        return resp.message
    if not resp.data or not resp.data.list:
        if label:
            return f"[鸣潮] {team['title']} 暂无{label}的排行数据"
        return f"[鸣潮] {team['title']} 暂无排行数据\n{names}" if len(teams) > 1 else "暂无排行数据"
    details = list(resp.data.list)
    self_rank = resp.data.self_rank
    if self_rank and all(d.waves_id != self_rank.waves_id for d in details):
        details.append(self_rank)

    title_h = 500
    bar_star_h = 110
    text_bar_h = 180
    h = title_h + len(details) * bar_star_h + text_bar_h + 80
    card_img = get_custom_waves_bg(1300, h, "bg3")

    text_bar_img = Image.new("RGBA", (1300, text_bar_h), color=(0, 0, 0, 0))
    text_bar_draw = ImageDraw.Draw(text_bar_img)
    text_bar_draw.rounded_rectangle([20, 20, 1280, text_bar_h - 15], radius=8, fill=(36, 36, 41, 230))
    text_bar_draw.rectangle([20, 20, 1280, 26], fill=(203, 161, 95))

    text_bar_draw.text((40, 60), "上榜条件", GREY, waves_font_28, "lm")
    text_bar_draw.text((185, 50), "1. 登录用户&刷新角色面板", SPECIAL_GOLD, waves_font_20, "lm")
    text_bar_draw.text((185, 85), "2. 队友已上传面板", SPECIAL_GOLD, waves_font_20, "lm")
    if len(teams) > 1:
        others = " ".join(f"{i}.{t['title'].rsplit('/', 1)[0]}" for i, t in enumerate(teams, 1))
        others_font, others_text = fit_text(
            text_bar_draw, f"{command}N: {others}", 1050, (waves_font_20, waves_font_18, waves_font_16)
        )
        text_bar_draw.text((185, 120), others_text, SPECIAL_GOLD, others_font, "lm")
    text_bar_draw.text((1260, 50), f"当前队伍: {team['title']}", SPECIAL_GOLD, waves_font_20, "rm")
    if label:
        text_bar_draw.text((1260, 85), f"当前筛选: {label}", SPECIAL_GOLD, waves_font_20, "rm")
    text_bar_draw.text(
        (1260, text_bar_h - 30),
        "排行标准：角色在该队伍下的期望伤害，队友按其已上传的面板",
        SPECIAL_GOLD,
        waves_font_16,
        "rm",
    )
    card_img.alpha_composite(text_bar_img, (0, title_h))

    bar = Image.open(TEXT_PATH / "bar1.png")
    avatars = await asyncio.gather(*(get_avatar(rank.user_id, rank.sender_avatar) for rank in details))
    mask_uid = None if total else await build_uid_masker([(d.waves_id, d.user_id) for d in details], ev.bot_id)

    for index, (rank, role_avatar) in enumerate(zip(details, avatars)):
        rank: TeamRankDetail
        bar_bg = bar.copy()
        bar_star_draw = ImageDraw.Draw(bar_bg)
        bar_bg.paste(role_avatar, (100, 0), role_avatar)
        for member, x in zip([rank.main, *rank.mates], (562, 730, 890)):
            bar_bg.alpha_composite(await _member_block(member), (x, 17))
        bar_star_draw.line([(714, 28), (714, 82)], fill=GREY, width=1)

        bar_star_draw.text((1150, 45), f"{rank.damage:,}", SPECIAL_GOLD, waves_font_34, "mm")
        bar_star_draw.text((1150, 75), damage_name, "white", waves_font_16, "mm")

        draw_rank_badge(bar_bg, rank.rank)

        name_font, name_text = fit_text(
            bar_star_draw,
            str(rank.kuro_name),
            330,
            (waves_font_24, waves_font_20, waves_font_18, waves_font_16, waves_font_14),
        )
        bar_star_draw.text((210, 40), name_text, "white", name_font, "lm")

        uid_color = RED if self_uid and self_uid == rank.waves_id else "white"
        if mask_uid:
            _uid_text = mask_uid(rank.waves_id, rank.user_id)
        else:
            _uid_text = hide_uid(rank.waves_id, user_pref="on" if rank.hide_uid else "")
        bar_star_draw.text((210, 77), _uid_text, uid_color, waves_font_18, "lm")

        if rank.alias_name:
            draw_bot_name_badge(bar_bg, rank.background or "", rank.alias_name, (336, 57))

        card_img.paste(bar_bg, (0, title_h + text_bar_h + index * bar_star_h), bar_bg)

    avg_damage = sum(d.damage for d in resp.data.list) / len(resp.data.list)

    title = TITLE_II.copy()
    title_draw = ImageDraw.Draw(title)
    title.alpha_composite(logo_img.copy(), dest=(350, 65))

    title_draw.text((580, 335), f"{resp.data.total}", "white", waves_font_44, "mm")
    title_draw.text((580, 375), "上榜人数", SPECIAL_GOLD, waves_font_20, "mm")
    title_draw.text((805, 335), f"{avg_damage:,.0f}", "white", waves_font_44, "mm")
    title_draw.text((805, 375), "平均伤害", SPECIAL_GOLD, waves_font_20, "mm")

    if char_id in SPECIAL_CHAR_NAME:
        char_name = SPECIAL_CHAR_NAME[char_id]
    title_name = f"{char_name}队伍{'总' if total else '群'}排行"
    title_draw.text((540, 265), title_name, "black", waves_font_30, "lm")
    time_str = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
    title_draw.text((470, 205), f"{time_str}", GREY, waves_font_20, "lm")

    info_block = Image.new("RGBA", (100, 30), color=(255, 255, 255, 0))
    info_block_draw = ImageDraw.Draw(info_block)
    info_block_draw.rounded_rectangle([0, 0, 100, 30], radius=6, fill=(0, 79, 152, int(0.9 * 255)))
    info_block_draw.text((50, 15), f"v{get_version()}", "white", waves_font_24, "mm")
    title.alpha_composite(info_block, (540 + 31 * len(title_name), 255))

    img_temp = Image.new("RGBA", char_mask2.size)
    img_temp.alpha_composite(title, (-300, 0))
    pile, pile_path = await get_role_pile_default(char_id, custom=True)
    pile, pos = place_rank_pile(pile, (600, -120), read_rank_offset(pile_path))
    img_temp.alpha_composite(pile, pos)

    img_temp2 = Image.new("RGBA", char_mask2.size)
    img_temp2.paste(img_temp, (0, 0), char_mask2.copy())

    card_img.alpha_composite(img_temp2, (0, 0))
    card_img = add_footer(card_img)
    card_img = await convert_img(card_img)

    logger.info(f"[鸣潮·队伍排行] {char_name}-{team['title']} 耗时: {time.time() - start_time:.2f}s")
    return card_img
