import re
import json
from pathlib import Path
from functools import lru_cache
from typing import Dict, List, Literal, Optional, Set, Tuple, TypedDict

from gsuid_core.logger import logger

from ..resource.RESOURCE_PATH import CARD_I18N_PATH, LOCALIZATION_PATH

Locale = Literal["cht", "en", "jp", "kr"]

_enabled = False

# 标点无关匹配：去标点后的 key -> 原始 key
_CJK_PUNCT_RE = re.compile(r'[，。！？；：、"“”‘’（）【】《》…—·～‧\s]')
_stripped_index: Dict[str, str] = {}

# 词条里的 {} 代表一段数字，可带百分号和乘加式，如 30%、10%*3、0+1
_NUM = r"\d+(?:\.\d+)?%?"
_TOKEN_RE = re.compile(rf"{_NUM}(?:\s*[*×+=]\s*{_NUM})*|.", re.S)
_CJK_RE = re.compile(r"[一-鿿]")
# 单字词条只在独立出现时算数，这些量词、虚词除外
_INLINE = "层点秒次级链阶段时后的或和且"
_heads: Set[str] = set()
_max_tokens = 1
# 句式词条「施放{s}时」拆成 (开头, 结尾, 词条)，{s} 是另行翻译的内容
_frames: List[Tuple[str, str, "LocaleEntry"]] = []

_WORD_END_RE = re.compile(r"[0-9A-Za-z가-힣%)\]!?\"'.,:]$")
_WORD_START_RE = re.compile(r"[0-9A-Za-z가-힣(\[\"]|\+\d")
_PUNCT = {
    "en": {"，": ", ", "。": ".", "：": ": ", "、": ", ", "；": "; ", "（": " (", "）": ")", "【": "[", "】": "]", "·": ": "},
    "kr": {"，": ", ", "。": ".", "：": ": ", "、": ", ", "；": "; ", "（": " (", "）": ")", "【": "[", "】": "]", "·": " · "},
    "jp": {"，": "、", "·": "・"},
}


def _strip_punct(s: str) -> str:
    return _CJK_PUNCT_RE.sub('', s)


class LocaleEntry(TypedDict, total=False):
    cht: str
    en: str
    jp: str
    kr: str


def _pick(entry: LocaleEntry, locale: str) -> Optional[str]:
    """目标语言没有译文时：繁体保留简体原文，其余退回英文"""
    if locale == "cht" or locale in entry:
        return entry.get(locale)
    return entry.get("en")


LOCALIZATION: Dict[str, LocaleEntry] = {}


def _rebuild_index() -> None:
    global _heads, _max_tokens
    _stripped_index.clear()
    _frames.clear()
    tokens = []
    for k, entry in LOCALIZATION.items():
        if "{s}" in k:
            head, tail = k.split("{s}", 1)
            _frames.append((head, tail, entry))
            continue
        stripped = _strip_punct(k)
        _stripped_index.setdefault(stripped, k)
        tokens += [re.findall(r"\{\}|.", x, re.S) for x in (k, stripped) if x]
    _frames.sort(key=lambda x: (-len(x[0]), -len(x[1])))
    _heads = {x[0] for x in tokens}
    _max_tokens = max(map(len, tokens), default=1)
    _translate_parts.cache_clear()


def _register(entries: Dict[str, LocaleEntry]) -> None:
    if _enabled:
        LOCALIZATION.update(entries)


def _load_json(path: Path) -> None:
    try:
        LOCALIZATION.update(json.loads(path.read_text(encoding="utf-8")))
    except Exception:
        logger.exception(f"[鸣潮·本地化] 加载 {path.name} 失败")


def _load_i18n_json() -> None:
    """从 LOCALIZATION_PATH 加载所有 i18n JSON 文件"""
    if not LOCALIZATION_PATH.exists():
        return
    for f in LOCALIZATION_PATH.glob("*.json"):
        _load_json(f)


def init_localization() -> None:
    """根据配置决定是否加载本地化字典，应在插件启动时调用"""
    global _enabled

    from ...wutheringwaves_config.wutheringwaves_config import WutheringWavesConfig
    _enabled = WutheringWavesConfig.get_config("EnableLocalization").data

    if _enabled:
        logger.info("[鸣潮·本地化] 已启用，开始加载翻译字典...")
        _load_i18n_json()
        # 导入各功能模块的翻译，触发注册
        from . import stamina  # noqa: F401
        from . import charinfo  # noqa: F401
        from . import stats  # noqa: F401
        # 手写词条放最后，重名时以手写为准
        if CARD_I18N_PATH.exists():
            _load_json(CARD_I18N_PATH)
        _rebuild_index()
        logger.info(f"[鸣潮·本地化] 加载完成，共 {len(LOCALIZATION)} 条翻译")
    else:
        LOCALIZATION.clear()
        _rebuild_index()
        logger.info("[鸣潮·本地化] 未启用，跳过加载")


def _find(text: str, locale: str) -> Optional[str]:
    entry = LOCALIZATION.get(text)
    if entry is None:
        orig_key = _stripped_index.get(text)
        entry = LOCALIZATION[orig_key] if orig_key else None
    return _pick(entry, locale) if entry else None


def _match_part(tokens: List[str], start: int, end: int, prev: str, locale: str) -> Optional[str]:
    """tokens[start:end] 整段命中词条时返回译文，prev 是紧邻在前、还没有译文的字"""
    part = tokens[start:end]
    text = "".join(part)
    numbers = [x for x in part if x[0].isdigit()]
    found, filled = _find(text, locale), False
    if found is None and numbers:
        found, filled = _find("".join("{}" if x[0].isdigit() else x for x in part), locale), True
    if found is None:
        return None
    hanzi = _CJK_RE.findall(text)
    if len(hanzi) == 1 and hanzi[0] not in _INLINE:
        if any(_CJK_RE.match(x) for x in (prev, *tokens[end:end + 1])):
            return None
    return found.format(*numbers) if filled else found


def _split_parts(text: str, locale: str) -> List[Tuple[str, Optional[str]]]:
    """从左到右按最长词条切开，返回 [(原文, 译文)]，没有词条的逐字列出"""
    tokens = _TOKEN_RE.findall(text)
    parts, i = [], 0
    while i < len(tokens):
        found, end = None, i + 1
        prev = parts[-1][0] if parts and parts[-1][1] is None else ""
        if tokens[i][0] in _heads or tokens[i][0].isdigit():
            for end in range(min(len(tokens), i + _max_tokens), i, -1):
                found = _match_part(tokens, i, end, prev, locale)
                if found is not None:
                    break
        parts.append(("".join(tokens[i:end]), found))
        i = end
    return parts


def _match_frame(parts: List[Tuple[str, Optional[str]]], start: int, locale: str) -> Optional[Tuple[str, int]]:
    """从 parts[start] 起命中句式时返回 (译文, 结束位置)"""
    ends, text = {}, ""
    for i in range(start, len(parts)):
        if parts[i][0] in "，。；,;":
            break
        text += parts[i][0]
        ends[len(text)] = i + 1
    for head, tail, entry in _frames:
        value = _pick(entry, locale)
        if value is None or len(head) not in ends or not text.startswith(head):
            continue
        for size, i in ends.items():
            if size <= len(head):
                continue
            end = size + len(tail) if tail else len(text)
            if end in ends and text.startswith(tail, size):
                stop = i if tail else ends[end]
                return value.replace("{s}", _join_parts(parts[ends[len(head)]:stop], locale)), ends[end]
    return None


def _join_parts(parts: List[Tuple[str, Optional[str]]], locale: str) -> str:
    punct = _PUNCT.get(locale, {})
    result, last_done, i = "", False, 0
    while i < len(parts):
        src, part = parts[i]
        end = i + 1
        frame = _match_frame(parts, i, locale)
        if frame:
            part, end = frame
        done = part is not None
        if part is None:
            part = punct.get(src, src)
            if src in "，、," and result.endswith((":", "、", ",")) or src == " " and result.endswith(("、", " ")):
                part = ""
        if locale in ("en", "kr") and (done or last_done) and _WORD_END_RE.search(result) and _WORD_START_RE.match(part):
            result += " "
        result, last_done, i = result + part, done, end
    return result


@lru_cache(maxsize=4096)
def _translate_parts(text: str, locale: str) -> str:
    parts = _split_parts(text, locale)
    result = _join_parts(parts, locale)
    return result.rstrip(":、") if parts and _CJK_RE.match(parts[-1][0][-1]) else result


def t(text: str, locale: Optional[str], partial: bool = False) -> str:
    """将中文字符串转为目标语言的字符串。

    本地化未启用、locale 为空或 None 时原样返回。
    若字典中无对应条目，也原样返回；有条目但缺目标语言时，繁体原样返回，其余用英文。

    匹配时会同时尝试 key 的原版和去标点版，以忽略中文标点差异。
    partial=True 时，整句没有词条就逐段替换；词条里的 {} 可匹配任意数字。
    """
    if not _enabled or not locale or locale == "chs":
        return text
    if not partial:
        entry = LOCALIZATION.get(text)
        if entry is None:
            orig_key = _stripped_index.get(_strip_punct(text))
            if orig_key:
                entry = LOCALIZATION[orig_key]
        if entry is None:
            return text
        replacement = _pick(entry, locale)
        return replacement if replacement else text
    return _translate_parts(text, locale)
