import re
from typing import Tuple
from unicodedata import numeric

from gsuid_core.sv import SV
from gsuid_core.bot import Bot
from gsuid_core.models import Event

from .draw_rank_card import draw_rank_img
from .draw_all_rank_card import draw_all_rank_card
from .draw_rank_list_card import draw_rank_list
from ..utils.resource.constant import SPECIAL_CHAR
from ..utils.custom_weight import find_cw, prepare_plan, using
from ..wutheringwaves_config import PREFIX, WutheringWavesConfig
from .draw_team_rank_card import draw_team_rank_card, team_names
from .draw_total_rank_card import draw_total_rank
from .draw_phantom_rank_card import draw_phantom_rank_img
from .draw_phantom_total_rank_card import draw_phantom_total_rank
from .pagination import normalize_rank_page
from ..utils.char_info_utils import PATTERN, ECHO_WORD
from ..utils import name_convert
from ..utils.fuzzy_match import fuzzy_suggest
from ..utils.name_resolve import resolve_char
from ..utils.name_convert import char_id_to_char_name, char_name_to_char_id
from ..utils.damage.modal import get_modal_key_by_name
from ..utils.rank_cond import COND_PATTERN, RankCond, parse_rank_cond, signature_hint, split_char_cond
from ..utils.team_query import TEAM_SEP, match_team, team_boards
from ..utils.util import use_longest_keyword

sv_waves_phantom_rank = SV("ww声骸排行", priority=2)
sv_waves_rank_list = SV("ww角色排行", priority=3)
sv_waves_rank_all_list = SV("ww角色总排行", priority=1)
sv_waves_rank_total_list = SV("ww练度总排行", priority=0)
sv_waves_rank_local_list = SV("ww练度排行", priority=0)
sv_waves_phantom_total_rank = SV("ww声骸总排行", priority=0)
sv_waves_team_rank = SV("ww队伍排行", priority=0)
sv_waves_team_total_rank = SV("ww队伍总排行", priority=0)

# 筛选与角色名用空格分开写: 65 爱 0 达 0 千
_SPACED_COND = r"[0-6][0-5]?[链命鏈]?"
_SPACED_TEAM = rf"{TEAM_SEP}+".join([rf"(?:{_SPACED_COND}{TEAM_SEP}+)?{PATTERN}"] * 3) + rf"(?:{TEAM_SEP}+{_SPACED_COND})?"
_TEAM_WORD = r"(?:(?:队伍|配队|组队|编队|小队|团队|阵容|队)(?:伤害)?|dw)"
_RANK_WORD = r"(?:排行榜|排行|排名|拍行|phb?|pm)"


def _rank_cond(ev: Event, char: str) -> Tuple[str, RankCond]:
    """筛选写在指令后(长离排行01)优先, 其次角色名后(长离01排行)。"""
    char, cond = split_char_cond(char)
    after = parse_rank_cond(ev.regex_dict.get("cond"))
    return char, after if after.active else cond


async def _send_team_rank(bot: Bot, ev: Event, text: str, total: bool) -> bool:
    """爱达千 / 爱弥斯 达妮娅 千咲 这类三人写法: 有对应队伍就出队伍排行; 不是队伍写法返回 False 走原指令"""
    if char_name_to_char_id(text):
        return False
    hit = match_team(text, team_boards())
    if hit is None:
        return False
    # 秧秧玄 这类漏字的角色名
    if hit[1] < 0 and fuzzy_suggest(split_char_cond(text)[0], name_convert.char_alias_data, top_n=1, min_score=0.85):
        return False

    char_id, index, conds = hit
    char = char_id_to_char_name(str(char_id)) if char_id else ""
    if not total and not ev.group_id:
        im = "请在群聊中使用"
    elif index < 0:
        im = "[鸣潮] 暂无该队伍的排行"
        if char_id:
            im += f"\n{char}已有的队伍：\n{team_names(str(char_id))}"
    else:
        # 三人写法已指明队伍, 紧跟的数字是页码
        pages = normalize_rank_page(ev.regex_dict.get("pages") or ev.regex_dict.get("team"))
        after = parse_rank_cond(ev.regex_dict.get("cond"))
        if after.active:
            conds[char_id] = after
        hints = (signature_hint(c, str(i), char_id_to_char_name(str(i)) or "") for i, c in conds.items())
        im = next(filter(None, hints), None) or await draw_team_rank_card(
            bot, ev, char, index + 1, pages, conds.pop(char_id, RankCond()), conds, total=total
        )
    await bot.send(im, bool(ev.group_id) and isinstance(im, str))
    return True


@sv_waves_rank_list.on_regex(
    rf"^(?!群?(?:角色)?持有率)(?P<char>{PATTERN}){_RANK_WORD}\s*(?P<cond>{COND_PATTERN})?\s*(?P<pages>\d+)?\s*(?P<cw>[cC][wW]_[0-9a-zA-Z]{{8}})?\s*$",
    block=True,
    to_ai="""查询本群某角色的排行（伤害或评分），仅群聊可用。

当用户在群里问「<角色>排行 / <角色>评分排行 / 群里谁<角色>最强」时调用。
text 必须是 "<角色名>排行<筛选?><页码?>" 或 "<角色名>评分排行<筛选?><页码?>"。
名字中含「评分」/「pf」/「练度」会走评分模式，否则走伤害模式。
筛选: 两位数字 = 共鸣链 + 专武谐振阶（没装专武记 0），如 01；或「0链」「六链」只按共鸣链。
筛选也可写在角色名后，如 "长离01排行"；单个数字是页码。

私聊会被拒绝。

Args:
    text: 例: "长离排行"、"椿评分排行2"、"长离排行01"、"长离0链排行"。
""",
)
async def send_rank_card(bot: Bot, ev: Event):
    if await _send_team_rank(bot, ev, ev.regex_dict.get("char").replace("本群", "").replace("群", "").replace("伤害", ""), total=False):
        return
    if not ev.group_id:
        return await bot.send("请在群聊中使用")

    char = ev.regex_dict.get("char").replace("平分", "评分")
    pages = normalize_rank_page(ev.regex_dict.get("pages"))

    rank_type = "伤害"
    if "综合" in char:
        rank_type = "综合评分"
    elif "评分" in char or "pf" in char or "练度" in char:
        rank_type = "评分"

    char = (
        char.replace("综合评分", "").replace("综合", "")
        .replace("伤害", "").replace("评分", "").replace("pf", "")
        .replace("练度", "").replace("本群", "").replace("群", "")
    )
    char, cond = _rank_cond(ev, char)

    if rank_type in ("伤害", "综合评分") and not WutheringWavesConfig.get_config("WavesToken").data:
        rank_type = "评分"

    res = None
    canonical_cmd = None
    if char:
        res = resolve_char(char)
        if not res.ok:
            return await bot.send(res.fail_msg())
        char = res.matched
        if rank_type == "评分":
            canonical_cmd = f"{PREFIX}{char}评分排行{cond.token}"
        elif rank_type == "综合评分":
            canonical_cmd = f"{PREFIX}{char}综合评分排行{cond.token}"
        else:
            canonical_cmd = f"{PREFIX}{char}排行{cond.token}"

    plan = None
    cid = char_name_to_char_id(char) if char else None
    if cid:
        hint = signature_hint(cond, cid, char)
        if hint:
            return await bot.send(hint)
        plan = await prepare_plan(bot, ev, SPECIAL_CHAR.get(cid, [cid]), explicit=find_cw(ev.regex_dict.get("cw") or ""), rank=True)
        if plan is None:
            return
    with using(plan):
        im = await draw_rank_img(bot, ev, char, rank_type, pages, cond)

    if isinstance(im, str):
        at_sender = True if ev.group_id else False
        await bot.send(res.with_tip(im, canonical_cmd) if res else im, at_sender)
    elif isinstance(im, bytes):
        await bot.send(res.wrap(im, canonical_cmd) if res else im)


@sv_waves_phantom_rank.on_regex(
    rf"^(?:本?群)?(?P<char>{PATTERN})?(?:(?:{ECHO_WORD})群?(?:排行榜|排行|排名)|sh(?:phb?|pm))\s*(?P<pages>\d+)?\s*$",
    block=True,
    to_ai="""查询本群某角色的单声骸分数排行，仅群聊可用。

当用户在群里问「<角色>声骸排行 / 群里谁<角色>声骸最强」时调用。
text 必须是 "<角色名>声骸排行<页码?>"。

私聊会被拒绝。

Args:
    text: 例: "长离声骸排行"、"椿声骸排行2"。
""",
)
async def send_phantom_rank_card(bot: Bot, ev: Event):
    if not ev.group_id:
        return await bot.send("请在群聊中使用")

    char = ev.regex_dict.get("char")
    pages = normalize_rank_page(ev.regex_dict.get("pages"))

    res = None
    canonical_cmd = None
    if char:
        res = resolve_char(char)
        if not res.ok:
            return await bot.send(res.fail_msg())
        char = res.matched
        canonical_cmd = f"{PREFIX}{char}声骸排行"

    cid = char_name_to_char_id(char) if char else None
    plan = await prepare_plan(bot, ev, SPECIAL_CHAR.get(cid, [cid]), rank=True) if cid else None
    with using(plan):
        im = await draw_phantom_rank_img(bot, ev, char, pages)

    if isinstance(im, str):
        at_sender = True if ev.group_id else False
        await bot.send(res.with_tip(im, canonical_cmd) if res else im, at_sender)
    elif isinstance(im, bytes):
        await bot.send(res.wrap(im, canonical_cmd) if res else im)


@sv_waves_rank_all_list.on_regex(
    rf"^(?P<char>{PATTERN})(?:总排行榜|总排行|总排名|zphb?|zpm)\s*(?P<cond>{COND_PATTERN})?\s*(?P<pages>\d+)?\s*(?P<modal>\S+)?$",
    block=True,
    to_ai="""查询全体某角色的排行（伤害或评分，跨群）。

当用户问「<角色>总排行 / 全体<角色>最强」时调用。
text 是 "<角色名>总排行<筛选?><页码?>"，页码 1-50（默认 1）。名字中含「评分」/「练度」走评分模式。
筛选: 两位数字 = 共鸣链 + 专武谐振阶（没装专武记 0），如 01；或「0链」「六链」只按共鸣链。
筛选也可写在角色名后，如 "长离01总排行"；单个数字是页码。

Args:
    text: 例: "长离总排行1" / "椿评分总排行" / "长离总排行01" / "长离0链总排行2"。
""",
)
async def send_all_rank_card(bot: Bot, ev: Event):
    if await _send_team_rank(bot, ev, ev.regex_dict.get("char").replace("伤害", ""), total=True):
        return
    char = ev.regex_dict.get("char").replace("平分", "评分")
    pages = normalize_rank_page(ev.regex_dict.get("pages"))

    rank_type = "伤害"
    if "综合" in char:
        rank_type = "综合评分"
    elif "评分" in char or "练度" in char:
        rank_type = "评分"
    char = char.replace("综合评分", "").replace("综合", "").replace("伤害", "").replace("评分", "").replace("练度", "")
    char, cond = _rank_cond(ev, char)

    res = None
    canonical_cmd = None
    if char:
        res = resolve_char(char)
        if not res.ok:
            return await bot.send(res.fail_msg())
        char = res.matched
        if rank_type == "评分":
            canonical_cmd = f"{PREFIX}{char}评分总排行{cond.token}"
        elif rank_type == "综合评分":
            canonical_cmd = f"{PREFIX}{char}综合评分总排行{cond.token}"
        else:
            canonical_cmd = f"{PREFIX}{char}总排行{cond.token}"

    cid = char_name_to_char_id(char) if char else None
    hint = signature_hint(cond, cid, char) if cid else None
    if hint:
        return await bot.send(hint)

    modal = ""
    modal_text = ev.regex_dict.get("modal")
    if modal_text and cid:
        modal = get_modal_key_by_name(int(cid), modal_text)
    im = await draw_all_rank_card(bot, ev, char, rank_type, pages, modal, cond=cond)

    if isinstance(im, str):
        at_sender = True if ev.group_id else False
        await bot.send(res.with_tip(im, canonical_cmd) if res else im, at_sender)
    elif isinstance(im, bytes):
        await bot.send(res.wrap(im, canonical_cmd) if res else im)


@sv_waves_rank_total_list.on_regex(
    r"^(?:练度总(?:排行榜|排行|排名|榜)|总练度(?:排行榜|排行|排名|榜)|ldz(?:phb?|pm))\s*(?P<pages>\d+)?\s*$",
    block=True,
    to_ai="""查询全体练度总排行（账号综合练度评分跨群）。

当用户问「练度总排行 / 全体练度最强」时调用。
text 是 "练度总排行<页码?>"，页码 1-50。

Args:
    text: 例: "练度总排行1" / "ldzph2"。
""",
)
async def send_total_rank_card(bot: Bot, ev: Event):
    pages = normalize_rank_page(ev.regex_dict.get("pages"))

    im = await draw_total_rank(bot, ev, pages)
    await bot.send(im)


@sv_waves_phantom_total_rank.on_regex(
    rf"^(?P<char>{PATTERN})?(?:(?:{ECHO_WORD})总(?:排行榜|排行|排名|榜)|shz(?:phb?|pm))\s*(?P<pages>\d+)?\s*$",
    block=True,
    to_ai="""查询全体某角色的单声骸分数排行（跨群）。

当用户问「<角色>声骸总排行 / 全体谁<角色>声骸最强」时调用。
text 是 "<角色名>声骸总排行<页码?>"，页码 1-50（默认 1）。

Args:
    text: 例: "卡提希娅声骸总排行" / "长离声骸总排行1" / "椿shzph2"。
""",
)
async def send_phantom_total_rank_card(bot: Bot, ev: Event):
    char = ev.regex_dict.get("char")
    pages = normalize_rank_page(ev.regex_dict.get("pages"))

    res = None
    canonical_cmd = None
    if char:
        res = resolve_char(char)
        if not res.ok:
            return await bot.send(res.fail_msg())
        char = res.matched
        canonical_cmd = f"{PREFIX}{char}声骸总排行"

    im = await draw_phantom_total_rank(bot, ev, char, pages)

    if isinstance(im, str):
        at_sender = True if ev.group_id else False
        await bot.send(res.with_tip(im, canonical_cmd) if res else im, at_sender)
    elif isinstance(im, bytes):
        await bot.send(res.wrap(im, canonical_cmd) if res else im)


_SEND_RANK_LIST_CARD_KEYWORDS = ("练度排行", "练度排行榜", "群练度排行", "群练度排行榜", "群总练度排行", "练度群排行", "练度群排行榜", "练度排名", "群练度排名", "练度群排名", "ldph", "ldpm", "ld排行", "ld排名")


@sv_waves_rank_local_list.on_command(
    _SEND_RANK_LIST_CARD_KEYWORDS,
    block=True,
    to_ai="""查询本群练度排行（按账号综合练度评分），仅群聊可用。

当用户在群里问「群里谁练度最高 / 练度排行」时调用。
text 可附评级筛选 a / s / ss，并可在末尾加页码，留空看第1页全部。

私聊会被拒绝。

Args:
    text: 例: "s"、"ss2"、"3"。
""",
)
async def send_rank_list_card(bot: Bot, ev: Event):
    use_longest_keyword(ev, _SEND_RANK_LIST_CARD_KEYWORDS)
    if not ev.group_id:
        return await bot.send("请在群聊中使用")

    plan = await prepare_plan(bot, ev, rank=True)
    with using(plan):
        im = await draw_rank_list(bot, ev)
    await bot.send(im)


def _team_patterns(total: bool) -> Tuple[str, ...]:
    """依次为: 角色在前(心2队排行 / 心队伍2排行 / 心队伍排行2), 三人分开写, 三人带筛选分开写, 角色在后或漏写"""
    head = r"^(?!.*(?:矩阵|距阵|终焉|单队)|群?jz)"
    middle = r"\s*(?P<middle>[1-9])?\s*"
    if total:
        rank = r"(?:总(?:排行榜|排行|排名|榜)|z(?:phb?|pm))"
        board = rf"(?:{_TEAM_WORD}{middle}{rank}|总{_TEAM_WORD}(?:{_RANK_WORD}|榜))"
    else:
        head += rf"(?!.*总{_TEAM_WORD})(?:本?群)?"
        rank = rf"群?(?<!总){_RANK_WORD}"
        board = rf"{_TEAM_WORD}{middle}(?:{rank}|群?榜)"
    before = r"(?:第?(?<!\d)(?P<before>[1-9一二三四五六七八九])\s*)?"
    team = r"(?P<team>[1-9](?!\d))?"
    tail = rf"\s*(?P<cond>{COND_PATTERN})?\s*(?P<pages>\d+)?\s*$"
    return (
        rf"{head}(?P<char>(?!{_TEAM_WORD}){PATTERN}?)\s*{before}{board}{team}{tail}",
        rf"{head}(?P<char>{PATTERN}(?:{TEAM_SEP}+{PATTERN}?){{2}})\s*(?:{board}|{rank}){tail}",
        rf"{head}(?P<char>{_SPACED_TEAM})\s*(?:{board}|{rank}){tail}",
        rf"{head}{board}\s*(?P<char>(?![\d\s]*$){PATTERN}?(?:{TEAM_SEP}+{PATTERN}?){{0,2}}?)?{team}{tail}",
    )


async def _team_rank_command(bot: Bot, ev: Event, total: bool):
    text = (ev.regex_dict.get("char") or "").replace("本群", "").replace("群", "")
    if not text:
        return await bot.send(f"[鸣潮] 请指定角色或队伍，如【{PREFIX}心队伍{'总' if total else ''}排行】")
    if await _send_team_rank(bot, ev, text, total):
        return
    if re.search(TEAM_SEP, text):
        return
    if not total and not ev.group_id:
        return await bot.send("请在群聊中使用")
    text, cond = _rank_cond(ev, text)
    res = resolve_char(text)
    if not res.ok:
        return await bot.send(res.fail_msg())
    char = res.matched
    hint = signature_hint(cond, char_name_to_char_id(char), char)
    if hint:
        return await bot.send(hint)
    team = int(numeric(next(filter(None, map(ev.regex_dict.get, ("team", "middle", "before"))), "1")))
    pages = normalize_rank_page(ev.regex_dict.get("pages"))

    canonical_cmd = f"{PREFIX}{char}队伍{'总' if total else ''}排行{team} {cond.token}".strip()
    im = await draw_team_rank_card(bot, ev, char, team, pages, cond, total=total)
    if isinstance(im, str):
        await bot.send(res.with_tip(im, canonical_cmd), True if ev.group_id else False)
    elif isinstance(im, bytes):
        await bot.send(res.wrap(im, canonical_cmd))


@sv_waves_team_rank.on_regex(
    _team_patterns(total=False),
    block=True,
    to_ai="""查询本群某角色带指定队伍的伤害排行，仅群聊可用。

当用户在群里问「<角色>队伍排行 / <角色>配队排行 / 群里谁<角色>配队伤害最高」时调用。私聊会被拒绝。
text 是 "<角色名>队伍排行<队伍序号?> <筛选?> <页码?>"，队伍序号默认 1；
也可直接写三名队员 "<三人首字>排行<筛选?><页码?>" 或 "<角色> <角色> <角色>排行<筛选?><页码?>"，顺序不限。
筛选: 两位数字 = 该角色的共鸣链 + 专武谐振阶（没装专武记 0），如 01；或「0链」只按共鸣链。
三人写法里每名角色前或后都可带筛选，如 "6爱0达0千排行"、"65爱01达0千排行"。

Args:
    text: 例: "心队伍排行" / "心队伍排行2" / "心队伍排行2 3" / "爱达千排行01" / "爱弥斯 达妮娅 千咲排行2"。
""",
)
async def send_team_rank_card(bot: Bot, ev: Event):
    await _team_rank_command(bot, ev, total=False)


@sv_waves_team_total_rank.on_regex(
    _team_patterns(total=True),
    block=True,
    to_ai="""查询全体某角色带指定队伍的伤害排行（跨群）。

当用户问「<角色>队伍总排行 / 全体<角色>配队最强」时调用。
text 是 "<角色名>队伍总排行<队伍序号?> <筛选?> <页码?>"，队伍序号默认 1，页码 1-50；
也可直接写三名队员 "<三人首字>总排行<筛选?><页码?>" 或 "<角色> <角色> <角色>总排行<筛选?><页码?>"，顺序不限。
筛选写法同本群的队伍排行。

Args:
    text: 例: "心队伍总排行" / "心队伍总排行2 3" / "爱达千总排行01" / "65爱0达0千总排行"。
""",
)
async def send_team_total_rank_card(bot: Bot, ev: Event):
    await _team_rank_command(bot, ev, total=True)
