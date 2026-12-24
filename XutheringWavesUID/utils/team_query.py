"""队伍参数解析: 三个角色名/别名, 或首字缩写 (如 爱达千); 每名角色前或后可带筛选 (如 6爱0达0千、65爱01达0千)。"""

import re
from dataclasses import dataclass
from itertools import combinations, product
from typing import Set, Dict, List, Tuple, Union, Iterator, Optional

from .name_convert import (
    get_all_char_id,
    ensure_data_loaded,
    char_id_to_char_name,
    char_name_to_char_id,
    alias_to_char_name_optional,
)
from .rank_cond import COND_PATTERN, RankCond, parse_rank_cond
from .ascension.char import get_char_model
from .damage.abstract import TeamDetailRegister
from .resource.constant import SPECIAL_CHAR_INITIAL, SPECIAL_CHAR_RANK_MAP

TEAM_SIZE = 3

TEAM_SEP = r"[\s,，、/|+＋&-]"
_SEP = re.compile(rf"{TEAM_SEP}+")
_MEMBER_COND = re.compile(rf"({COND_PATTERN}|(?<!\d)[0-6](?!\d))")
_FORMAT_HINT = f"请输入{TEAM_SIZE}个角色名，或{TEAM_SIZE}字首字缩写（如：爱达千、6爱达千）"
_NOT_FOUND_HINT = "未找到指定角色，请检查输入！"

_initial_index: Dict[str, List[int]] = {}
_initial_index_size = 0


def _get_initial_index() -> Dict[str, List[int]]:
    """首字 -> 角色 id 列表; 漂泊者归一到主 id 并收录雷/风/光/暗, 排除非四位数字的自定义角色。"""
    global _initial_index, _initial_index_size
    ensure_data_loaded()
    all_char_id = get_all_char_id()
    if _initial_index_size != len(all_char_id):
        index: Dict[str, List[int]] = {}
        for char_id in all_char_id:
            if not (char_id.isdigit() and len(char_id) == 4):
                continue
            name = char_id_to_char_name(char_id)
            if not name:
                continue
            mapped_id = _main_id(char_id)
            # 秧秧·玄翎 秧/玄、陆·赫斯 陆/赫 都收; 漂泊者的属性字走 SPECIAL_CHAR_INITIAL
            parts = [name] if char_id in SPECIAL_CHAR_RANK_MAP else name.split("·")
            for part in parts:
                char_ids = index.setdefault(part[0], [])
                if mapped_id not in char_ids:
                    char_ids.append(mapped_id)
        for initial, rover_id in SPECIAL_CHAR_INITIAL.items():
            char_ids = index.setdefault(initial, [])
            if rover_id not in char_ids:
                char_ids.append(rover_id)
        for char_ids in index.values():
            char_ids.sort()
        _initial_index = index
        _initial_index_size = len(all_char_id)
    return _initial_index


def _main_id(char_id: Union[int, str]) -> int:
    """漂泊者归一到主 id"""
    return int(SPECIAL_CHAR_RANK_MAP.get(str(char_id), char_id))


def team_boards() -> Dict[int, List[Tuple[int, ...]]]:
    """{主C id: [队友id, ...]}, 顺序即队伍序号"""
    return {int(char_id): [t["mates"] for t in teams] for char_id, teams in TeamDetailRegister._id_cls_map.items()}


def _pick_team(candidates: List[List[int]]) -> List[int]:
    """各字候选里选彼此距离最近的一组: 正好是一支已有队伍 > 角色间距离之和 > id 后两位之差。

    两名角色的距离: 不同属性 +1, 没在任何已有队伍里同队 +2
    """
    teams = {
        frozenset(map(_main_id, (main, *mates))) for main, board in team_boards().items() for mates in board
    }
    partners = {pair for team in teams for pair in combinations(sorted(team), 2)}
    models = {char_id: get_char_model(char_id) for ids in candidates for char_id in ids}

    def distance(team: Tuple[int, ...]) -> Tuple[bool, int, int, Tuple[int, ...]]:
        ids = sorted(map(_main_id, team))
        total = gap = 0
        for a, b in combinations(team, 2):
            model_a, model_b = models[a], models[b]
            same_attr = bool(model_a and model_b and model_a.attributeId == model_b.attributeId)
            total += (not same_attr) + 2 * (tuple(sorted((_main_id(a), _main_id(b)))) not in partners)
            gap += abs(a % 100 - b % 100)
        return frozenset(ids) not in teams, total, gap, team

    picks = list(product(*candidates))
    return list(min([team for team in picks if len(set(team)) == len(team)] or picks, key=distance))


def _token_candidates(token: str) -> List[int]:
    """单字按首字取候选, 其余走别名解析"""
    if len(token) == 1:
        return list(_get_initial_index().get(token, []))

    char_name = alias_to_char_name_optional(token)
    char_id = char_name_to_char_id(char_name) if char_name else None
    if not (char_id and char_id.isdigit()):
        return []
    return [int(char_id)]


def _resolve_tokens(tokens: List[str]) -> Tuple[List[int], Optional[str]]:
    candidates = []
    for token in tokens:
        matched = _token_candidates(token)
        if not matched:
            return [], _NOT_FOUND_HINT
        candidates.append(matched)

    return _pick_team(candidates), None


def split_team_and_page(text: Optional[str]) -> Tuple[str, Optional[str]]:
    """从队伍参数里摘出首/尾的页码, 返回 (队伍文本, 页码)。"""
    tokens = [t for t in _SEP.split((text or "").strip()) if t]
    page = None
    if tokens and tokens[-1].isdigit():
        page = tokens.pop()
    elif tokens and tokens[0].isdigit():
        page = tokens.pop(0)
    return " ".join(tokens), page


@dataclass
class _Run:
    """一段连写的角色名, 及其首名/末名带的筛选"""

    text: str
    first: str = ""
    last: str = ""


def _attach(items: List[Union[str, _Run]]) -> Optional[Tuple[List[_Run], str]]:
    """把筛选(str)归到相邻的角色名, 返回 (角色段, 末尾单独的筛选)。筛选都在名后时归前一名, 否则归后一名。"""
    conds = [i for i, item in enumerate(items) if isinstance(item, str)]
    tail, after = "", False
    if conds and conds[-1] == len(items) - 1:
        after = conds[0] != 0 and len(conds) > 1
        if not after:
            tail = items[conds.pop()]
    for i in conds:
        run = items[i - 1 if after else i + 1]
        if isinstance(run, str) or (run.last if after else run.first):
            return None
        if after:
            run.last = items[i]
        else:
            run.first = items[i]
    return [item for item in items if isinstance(item, _Run)], tail


def _split_runs(text: str) -> Optional[Tuple[List[_Run], str]]:
    chunks = [t for t in _SEP.split(text) if t]
    items: List[Union[str, _Run]] = []
    for chunk in chunks:
        if len(chunk) > 1 and _token_candidates(chunk):
            items.append(_Run(chunk))
            continue
        parts = [
            part if i % 2 else _Run(part) for i, part in enumerate(_MEMBER_COND.split(chunk)) if part
        ]
        if len(chunks) > 1 and len(parts) > 1:
            attached = _attach(parts)
            if not attached or not attached[0] or (attached[1] and attached[0][-1].last):
                return None
            parts, tail = attached
            parts[-1].last = parts[-1].last or tail
        items += parts
    attached = _attach(items)
    if not attached or not attached[0] or (attached[1] and not re.fullmatch(COND_PATTERN, attached[1])):
        return None
    return attached


def _split_names(text: str, count: int) -> Iterator[List[str]]:
    if count == 1:
        yield [text]
        return
    for end in range(1, len(text) - count + 2):
        if _token_candidates(text[:end]):
            for rest in _split_names(text[end:], count - 1):
                yield [text[:end], *rest]


def _members(runs: List[_Run]) -> Iterator[Tuple[List[str], List[RankCond], bool]]:
    """拆成三名角色的各种读法: (角色写法, 各自的筛选, 是否三段写法或首字缩写)"""
    spelled = len(runs) == TEAM_SIZE or sum(len(run.text) for run in runs) == TEAM_SIZE
    for counts in product(range(1, TEAM_SIZE + 1), repeat=len(runs)):
        if sum(counts) != TEAM_SIZE:
            continue
        for parts in product(*(_split_names(run.text, n) for run, n in zip(runs, counts))):
            names, conds = [], []
            for run, part in zip(runs, parts):
                tokens = [""] * len(part)
                tokens[0] = run.first
                if run.last:
                    if tokens[-1]:
                        return
                    tokens[-1] = run.last
                names += part
                conds += [RankCond(int(c)) if len(c) == 1 else parse_rank_cond(c) for c in tokens]
            yield names, conds, spelled


def _find_board(
    candidates: List[Set[int]], boards: Dict[int, List[Tuple[int, ...]]]
) -> Optional[Tuple[int, int, List[int]]]:
    """返回 (主C, 队伍序号, 三名角色 id 按写的顺序); 几个主C 都有这队时取写在最前的"""
    for i, ids in enumerate(candidates):
        first, second = candidates[:i] + candidates[i + 1 :]
        for main in sorted(ids):
            for index, mates in enumerate(boards.get(main, [])):
                a, b = map(_main_id, mates)
                if a in first and b in second:
                    order = list(mates)
                elif b in first and a in second:
                    order = list(mates[::-1])
                else:
                    continue
                order.insert(i, main)
                return main, index, order
    return None


def match_team(text: str, boards: Dict[int, List[Tuple[int, ...]]]) -> Optional[Tuple[int, int, Dict[int, RankCond]]]:
    """在 {主C: [队友, ...]} 里找三人相同的队伍, 不分先后, 返回 (主C, 序号, {角色: 筛选})。

    首字对应多个角色时以有的队伍为准; 末尾单独的筛选归主C。
    不是队伍写法返回 None; 是队伍但没有对应的榜时序号为 -1, 主C 取写在最前的有榜角色(没有则 0)。
    """
    split = _split_runs((text or "").strip())
    if not split or len(split[0]) > TEAM_SIZE:
        return None
    runs, tail = split
    if len(runs) == 1 and _token_candidates(runs[0].text):
        return None

    miss = None
    for names, conds, spelled in _members(runs):
        candidates = [{_main_id(i) for i in _token_candidates(name)} for name in names]
        if not all(candidates):
            continue
        hit = _find_board(candidates, boards)
        if hit:
            main, index, order = hit
            limits = dict(zip(order, conds))
            if tail and not limits[main].active:
                limits[main] = parse_rank_cond(tail)
            return main, index, {char_id: cond for char_id, cond in limits.items() if cond.active}
        if spelled and miss is None:
            miss = next((i for i in _pick_team([sorted(ids) for ids in candidates]) if i in boards), 0), -1, {}
    return miss


def parse_matrix_team(text: str) -> Tuple[List[int], List[Optional[int]], Optional[str]]:
    """返回 (char_ids, 各角色共鸣链筛选, 错误提示); 均为空表示未传队伍参数, 链为 None 表示不限。"""
    text = (text or "").strip()
    if not text:
        return [], [], None

    split = _split_runs(text)
    if not split or split[1] or len(split[0]) > TEAM_SIZE:
        return [], [], _FORMAT_HINT
    if len(split[0]) == 1 and _token_candidates(split[0][0].text):
        return [], [], _FORMAT_HINT
    member = next((m for m in _members(split[0]) if m[2]), None)
    if not member:
        return [], [], _FORMAT_HINT
    names, conds, _ = member
    if any(cond.signature_reson is not None for cond in conds):
        return [], [], "矩阵排行只能按共鸣链筛选（如：6爱0达0千）"
    char_ids, err = _resolve_tokens(names)
    if err:
        return [], [], _FORMAT_HINT if all(len(name) == 1 for name in names) else err

    if len(set(char_ids)) != TEAM_SIZE:
        return [], [], "队伍中出现重复角色"
    return char_ids, [cond.chain for cond in conds], None
