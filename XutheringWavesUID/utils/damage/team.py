from typing import Any, Dict, List, Optional
from functools import partial
from dataclasses import field, dataclass

from ..api.model import RoleDetailData
from ..resource.constant import SPECIAL_CHAR, SPECIAL_CHAR_INT
from .utils import Hack_Shifting_Role_Ids
from .abstract import WavesCharRegister, TeamDetailRegister


@dataclass
class Teammate:
    """编队队友的真实数据, 经 attr.mates 传给队友 _do_buff, 覆盖其默认假设"""

    char_id: int
    chain: int = 0
    reson: int = 1
    weapon_id: int = 0
    sonata: str = ""  # 完整套装名
    echo_id: int = 0  # 主位声骸
    # 最终面板: energy_regen / atk / life / def / crit_rate / crit_dmg / heal_bonus
    stats: Dict[str, float] = field(default_factory=dict)


def has_echo(role_detail: RoleDetailData) -> bool:
    phantom = role_detail.phantomData
    return bool(phantom and phantom.equipPhantomList and any(p and p.phantomProp for p in phantom.equipPhantomList))


def build_teammate(role_detail: RoleDetailData) -> Teammate:
    """box 里的角色面板 → Teammate; 没装声骸时 stats 为空, 队友按默认面板结算"""
    weapon = role_detail.weaponData
    mate = Teammate(
        char_id=role_detail.role.roleId,
        chain=role_detail.get_chain_num(),
        reson=weapon.resonLevel or 1,
        weapon_id=weapon.weapon.weaponId,
    )
    if not has_echo(role_detail):
        return mate

    from ..calc import WuWaCalc

    calc = WuWaCalc(role_detail)
    calc.phantom_pre = calc.prepare_phantom()
    calc.phantom_card = calc.enhance_summation_phantom_value(calc.phantom_pre)
    card = calc.enhance_summation_card_value(calc.phantom_card)
    attr = calc.card_sort_map_to_attribute(card)
    # 同排行上传: 一件套只算骇破角色, 多个完整套装取件数多的
    full = [
        p
        for p in card.get("ph_detail", [])
        if p.get("isFull") and (p.get("ph_num") != 1 or mate.char_id in Hack_Shifting_Role_Ids)
    ]
    mate.sonata = max(full, key=lambda p: p["ph_num"])["ph_name"] if full else ""
    mate.echo_id = card.get("echo_id") or 0
    mate.stats = {
        "energy_regen": attr.energy_regen,
        "atk": attr.effect_attack,
        "life": attr.effect_life,
        "def": attr.effect_def,
        "crit_rate": attr.crit_rate,
        "crit_dmg": attr.crit_dmg,
        "heal_bonus": card["heal_bonus"],
    }
    return mate


def find_mate(box: Dict[str, Any], char_id: int) -> Optional[RoleDetailData]:
    """box {roleId: 面板} 里找队友, 漂泊者男女任一形态都算"""
    for cid in SPECIAL_CHAR.get(str(char_id), [str(char_id)]):
        role = box.get(cid)
        if role is not None:
            return role if isinstance(role, RoleDetailData) else RoleDetailData(**role)
    return None


def _run_team(func, mates: Dict[int, Teammate], attr, role: RoleDetailData):
    attr.mates = mates
    return func(attr, role)


def team_damage_detail(
    char_id, box: Dict[str, Any], built: Optional[Dict[int, Optional[Teammate]]] = None, hidden: bool = True
) -> List[dict]:
    """主C team_detail 里队友都在 box 中且装了声骸的队伍, 条目同 damage_detail 格式, 队友按真实数据结算

    built: 同一个 box 内跨主C 复用已算好的队友
    hidden: 是否带上只用于队伍排行、不在面板显示的队伍
    """
    entries = []
    built = {} if built is None else built
    for team in TeamDetailRegister.find_class(str(char_id)) or []:
        if team.get("hidden") and not hidden:
            continue
        mates = {}
        for mate_id in team["mates"]:
            if not any(WavesCharRegister.find_class(i) for i in SPECIAL_CHAR_INT.get(mate_id, [mate_id])):
                raise RuntimeError(f"队友 {mate_id} 的计算模块未加载")
            if mate_id not in built:
                role = find_mate(box, mate_id)
                built[mate_id] = build_teammate(role) if role is not None and has_echo(role) else None
            if built[mate_id] is None:
                break
            mates[mate_id] = built[mate_id]
        else:
            entries.append(
                {
                    "title": f"持有{team['title']}",
                    "mates": sorted(team["mates"]),
                    "func": partial(_run_team, team["func"], mates),
                }
            )
    return entries
