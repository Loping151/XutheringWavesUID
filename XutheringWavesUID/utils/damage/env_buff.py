"""环境增益: 「换环境 攻击30 重击加成40」的解析与结算, 只影响伤害计算"""

import re
from typing import Any, List, Tuple, Optional
from functools import partial

from .utils import hit_damage, skill_damage, attack_damage, phantom_damage, liberation_damage

ENV_TITLE = "环境增益"
EnvBuff = Tuple[str, float, str, str]  # (乘区, 数值, 限定属性, 限定伤害类型), 不限为空

_ELEMENTS = "冷凝|热熔|导电|气动|衍射|湮灭"
_EFFECTS = {"霜渐": "冷凝", "聚爆": "热熔", "电磁": "导电", "风蚀": "气动", "光噪": "衍射", "虚湮": "湮灭"}
_TYPES = (
    ("声骸技能|声骸", phantom_damage),
    ("共鸣技能|技能", skill_damage),
    ("共鸣解放|解放|大招", liberation_damage),
    ("普通攻击|普攻|平[aA]", attack_damage),
    ("重击", hit_damage),
)
_TYPE_NAMES = {
    attack_damage: "普攻",
    hit_damage: "重击",
    skill_damage: "技能",
    liberation_damage: "解放",
    phantom_damage: "声骸",
}
_UP, _DOWN = "提升|提高|增加", "降低|减少|下降"
_ZONES = (
    ("final_damage", r"伤害最终|最终伤害|最终|终伤"),
    ("dmg_deepen", r"加深"),
    ("easy_damage", r"易伤|受到的?伤害"),
    ("defense_ignore", r"(?:无视|忽视|穿透?)(?:目标)?防御?|防御(?:无视|忽视)"),
    ("defense_reduction", rf"(?:减少?|降低?)防御?|防御(?:{_DOWN})"),
    ("resist_down", rf"(?:减少?|降低?)抗性?|抗性?(?:{_DOWN})"),
    ("enemy_resistance", rf"(?:加|{_UP})抗性?|抗性?(?:{_UP})"),
    ("crit_dmg", r"暴击伤害|暴伤|爆伤"),
    ("crit_rate", r"暴击率?|暴率"),
    ("energy_regen", r"共鸣效率|共效|充能(?:效率)?"),
    ("dmg_bonus", r"伤害加成|加成|增伤|伤害(?:提升|提高|增加)|伤害"),
    ("atk_percent", r"大?攻击力?"),
)
_NAMES = {
    "atk_percent": "攻击",
    "crit_rate": "暴击",
    "crit_dmg": "暴伤",
    "energy_regen": "共鸣效率",
    "dmg_bonus": "加成",
    "dmg_deepen": "加深",
    "easy_damage": "易伤",
    "final_damage": "最终伤害",
    "enemy_resistance": "抗性",
    "defense_reduction": "减防",
    "defense_ignore": "无视防御",
    "effect_dmg_deepen": "效应加深",
    "effect_easy_damage": "效应最终伤害",
}
_LATE = ("dmg_bonus", "dmg_deepen", "easy_damage", "final_damage")  # 到结算时才知道这一行的伤害类型
_EFFECT_ZONES = {"dmg_deepen": "effect_dmg_deepen", "final_damage": "effect_easy_damage"}
_FILLER_RE = re.compile(rf"{_UP}|全属性|伤害|额外|目标|敌人|敌方|怪物?|角色|全队|队伍|所有|全部|全|造成|受到|的|加|力")

_NUM = r"([-+]?\d{1,4}(?:\.\d+)?)%?(?:[xX×*](\d{1,3})层?)?"
_WORD = r"([^\d\s%+\-.xX×*]+)"
_NUM_RE = re.compile(_NUM)
_NUM_FIRST_RE = re.compile(_NUM + _WORD)
_WORD_FIRST_RE = re.compile(_WORD + _NUM)
_ENEMY_RE = re.compile(r"级|抗|防|档")
_ENEMY_END_RE = re.compile(rf"(\d(?:级|档|抗性?(?!性|{_UP}|{_DOWN})))(?=[^\s\d])")


def _resolve(label: str) -> Optional[Tuple[str, str, str]]:
    """「重击伤害加深」→ (乘区, 限定属性, 限定类型); 认不全返回 None"""

    def take(pattern: str) -> str:
        nonlocal label
        m = re.search(pattern, label)
        if not m:
            return ""
        label = label[: m.start()] + label[m.end() :]
        return m.group()

    effect = take(rf"(?:{'|'.join(_EFFECTS)}|异常)(?:效应)?|效应")
    dtype = next((key for pattern, key in _TYPES if take(pattern)), "")
    elem = take(_ELEMENTS)
    zone = next((key for key, pattern in _ZONES if take(pattern)), "")
    if _FILLER_RE.sub("", label):
        return None
    if effect:
        if zone not in _EFFECT_ZONES or dtype or elem:
            return None
        return _EFFECT_ZONES[zone], _EFFECTS.get(effect[:2], ""), ""
    if not zone and (dtype or elem):
        zone = "dmg_bonus"
    if not zone or (dtype and zone not in _LATE) or (elem and zone not in (*_LATE, "resist_down", "enemy_resistance")):
        return None
    return zone, elem, dtype


def _tokens(text: str) -> List[str]:
    """按空格切开, 「攻击 30」「重击 加成40」这类分开写的并回一个"""
    out: List[str] = []
    for tok in _ENEMY_END_RE.sub(r"\1 ", text).split():
        last = out[-1] if out else ""
        word = _WORD_FIRST_RE.match(tok)
        if last and not re.search(r"\d", last):
            if _NUM_RE.fullmatch(tok) or not re.search(r"\d", tok) or (word and _resolve(last + word.group(1))):
                out[-1] += tok
                continue
        out.append(tok)
    return out


def take_env_buffs(text: str) -> Tuple[str, List[EnvBuff], List[str]]:
    """取走环境增益, 返回 (剩余文本, 增益, 认不出的词); 敌人等级/抗性/防御档位留在剩余文本里"""
    values = {}
    unknown: List[str] = []
    rest = []
    for tok in _tokens(text):
        num_first = _NUM_RE.match(tok)

        def pick(m: re.Match) -> str:
            num, times, word = m.groups() if num_first else (m.group(2), m.group(3), m.group(1))
            hit = _resolve(word)
            if hit is None:
                if not _ENEMY_RE.search(word):
                    unknown.append(word)
                return m.group()
            zone, elem, dtype = hit
            value = float(num) * int(times or 1) / 100
            if zone == "resist_down":
                zone, value = "enemy_resistance", -value
            values[(zone, elem, dtype)] = values.get((zone, elem, dtype), 0) + value
            return " "

        rest.append((_NUM_FIRST_RE if num_first else _WORD_FIRST_RE).sub(pick, tok))
    buffs = [(zone, round(value, 6), elem, dtype) for (zone, elem, dtype), value in values.items()]
    return " ".join(rest), buffs, unknown


def env_buff_text(buff: EnvBuff) -> str:
    zone, value, elem, dtype = buff
    name = _NAMES[zone]
    if zone.startswith("effect_"):
        elem = next((k for k, v in _EFFECTS.items() if v == elem), "异常")
    elif zone == "enemy_resistance":
        elem = f"敌人{elem}"
    elif zone in ("dmg_bonus", "dmg_deepen") and not (elem or dtype):
        elem = "伤害"
    sign = "" if zone.startswith("defense_") else "+"
    return f"{elem}{_TYPE_NAMES.get(dtype, '')}{name}{value * 100:{sign}g}%"


def _add(attr: Any, buff: EnvBuff) -> None:
    zone, value, *_ = buff
    if zone == "energy_regen":
        attr.add_energy_regen(value)
        attr.add_effect(ENV_TITLE, env_buff_text(buff))
    else:
        getattr(attr, f"add_{zone}")(value, ENV_TITLE, env_buff_text(buff))


def _settle_late(buffs: List[EnvBuff], attr: Any) -> None:
    response = attr.char_template == "temp_tunebreak"
    if response:
        attr._drop_effects("crit")
    if attr.char_attr is None:  # 治疗/护盾
        return
    final = 0.0
    names = []
    for buff in buffs:
        zone, value, elem, dtype = buff
        if (elem and elem != attr.char_attr) or (dtype and dtype != attr.char_damage):
            continue
        if zone == "final_damage":
            final += value
            names.append(env_buff_text(buff))
        elif not response or zone == "easy_damage":
            _add(attr, buff)
    if names:
        attr.add_final_damage(final, ENV_TITLE, " ".join(names))


def apply_env_buffs(attr: Any, buffs: List[EnvBuff]) -> None:
    """在面板属性建好之后、各行伤害计算之前调用"""
    if not buffs:
        return
    for buff in buffs:
        if buff[0] not in _LATE and (not buff[2] or buff[2] == attr.char_attr):
            _add(attr, buff)
    attr.add_final_buff(partial(_settle_late, [b for b in buffs if b[0] in _LATE]))
