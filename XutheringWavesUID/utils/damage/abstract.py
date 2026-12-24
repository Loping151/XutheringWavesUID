import sys
import types
from typing import TYPE_CHECKING, Dict, List, Tuple, Union, Optional

from gsuid_core.logger import logger

from .damage import DamageAttribute
from .utils import (
    SONATA_THORNS,
    SONATA_MOONLIT,
    SONATA_MOTTLED,
    SONATA_MIDNIGHT,
    SONATA_SNOWFALL,
    SONATA_REFLECTION,
)
from ..resource.constant import NAME_ALIAS, SPECIAL_CHAR_INT
from ..ascension.weapon import WavesWeaponResult, get_weapon_detail

if TYPE_CHECKING:
    from .team import Teammate

# 只给下一位登场角色的套装与主位声骸
NEXT_ROLE_SONATAS = (
    SONATA_MOONLIT,
    SONATA_SNOWFALL,
    SONATA_MOTTLED,
    SONATA_REFLECTION,
    SONATA_MIDNIGHT,
    SONATA_THORNS,
)
NEXT_ROLE_ECHOS = (6000052, 6000195, 6000198, 6000200, 6000224, 6000244)

# 跨命名空间共享: 锚定到 sys.modules 防止 abstract.py 在新命名空间重 exec 时
# 五个 Register 子类拿到全新空 dict。
_STATE_KEY = "__waves_register_state__"
_state = sys.modules.get(_STATE_KEY)
if _state is None:
    _state = types.SimpleNamespace(maps={})
    sys.modules[_STATE_KEY] = _state  # type: ignore[assignment]
_REGISTRY = _state.maps


def _shared_map(cls_name):
    return _REGISTRY.setdefault(cls_name, {})


class WavesRegister(object):
    _id_cls_map = _shared_map("WavesRegister")

    @classmethod
    def find_class(cls, _id):
        return cls._id_cls_map.get(_id)

    @classmethod
    def register_class(cls, _id, _clz):
        if _clz is None:
            return
        if isinstance(_clz, (list, dict)) and not _clz:
            return
        cls._id_cls_map[_id] = _clz


class WavesWeaponRegister(WavesRegister):
    _id_cls_map = _shared_map("WavesWeaponRegister")


class WavesEchoRegister(WavesRegister):
    _id_cls_map = _shared_map("WavesEchoRegister")


class WavesCharRegister(WavesRegister):
    _id_cls_map = _shared_map("WavesCharRegister")


class DamageDetailRegister(WavesRegister):
    _id_cls_map = _shared_map("DamageDetailRegister")


class DamageRankRegister(WavesRegister):
    _id_cls_map = _shared_map("DamageRankRegister")


class ScoreDetailRegister(WavesRegister):
    _id_cls_map = _shared_map("ScoreDetailRegister")


class TeamDetailRegister(WavesRegister):
    _id_cls_map = _shared_map("TeamDetailRegister")


class WeaponAbstract(object):
    id = None
    type = None
    name = None
    # 只含队伍段的钩子: 装在队友身上时, 队友做了同名动作就触发 (do_team)
    team_hooks: Tuple[str, ...] = ()
    # 队友的武器作用到当前角色 (drive_weapon), 「自身」段不生效
    from_mate = False

    def __init__(
        self,
        weapon_id: Union[str, int],
        weapon_level: int,
        weapon_breach: Union[int, None] = None,
        weapon_reson_level: int = 1,
    ):
        weapon_detail: WavesWeaponResult = get_weapon_detail(weapon_id, weapon_level, weapon_breach, weapon_reson_level)
        self.weapon_id = weapon_id
        self.weapon_level = weapon_level
        self.weapon_breach = weapon_breach
        self.weapon_reson_level = weapon_reson_level
        self.weapon_detail: WavesWeaponResult = weapon_detail

    def do_action(
        self,
        func_list: Union[List[str], str],
        attr: DamageAttribute,
        isGroup: bool = False,
    ):
        if isinstance(func_list, str):
            func_list = [func_list]
        func_list = list(func_list)

        if isGroup:
            func_list.append("cast_variation")

        if attr.env_spectro:
            func_list.append("env_spectro")

        if attr.env_aero_erosion:
            func_list.append("env_aero_erosion")

        if attr.env_havoc_bane:
            func_list.append("env_havoc_bane")

        if attr.env_fusion_burst:
            func_list.append("env_fusion_burst")

        if attr.env_glacio_chafe:
            func_list.append("env_glacio_chafe")

        if attr.env_tune_rupture:
            func_list.append("env_tune_rupture")

        if attr.env_tune_strain:
            func_list.append("env_tune_strain")

        if getattr(attr, "env_tune_concord", False):
            func_list.append("env_tune_concord")

        if attr.env_tune_shifting():
            func_list.append("env_tune_shifting")

        if attr.env_unison:
            func_list.append("env_unison")

        if attr.trigger_shield or getattr(attr, "shield_stack_override", None):
            func_list.append("trigger_shield")

        func_list.append("cast_phantom")

        func_list = [x for i, x in enumerate(func_list) if func_list.index(x) == i]

        for func_name in func_list:
            method = getattr(self, func_name, None)
            if callable(method):
                if method(attr, isGroup):
                    return

    def do_team(self, attr: DamageAttribute, triggers: Tuple[str, ...], isGroup: bool = False):
        """作为队友的武器, 只跑持有者会触发的队伍段钩子"""
        for name in self.team_hooks:
            if name in triggers:
                getattr(self, name)(attr, isGroup)

    def get_title(self):
        return f"{self.name}-{self.weapon_detail.get_resonLevel_name()}"

    def param(self, param):
        return self.weapon_detail.param[param][min(self.weapon_reson_level, len(self.weapon_detail.param[param])) - 1]

    def buff(self, attr: DamageAttribute, isGroup: bool = False):
        """buff"""
        pass

    def damage(self, attr: DamageAttribute, isGroup: bool = False):
        """造成伤害"""
        pass

    def cast_attack(self, attr: DamageAttribute, isGroup: bool = False):
        """施放普攻"""
        pass

    def cast_hit(self, attr: DamageAttribute, isGroup: bool = False):
        """施放重击"""
        pass

    def cast_skill(self, attr: DamageAttribute, isGroup: bool = False):
        """施放共鸣技能"""
        pass

    def cast_liberation(self, attr: DamageAttribute, isGroup: bool = False):
        """施放共鸣解放"""
        pass

    def cast_phantom(self, attr: DamageAttribute, isGroup: bool = False):
        """施放声骸技能"""
        pass

    def cast_dodge_counter(self, attr: DamageAttribute, isGroup: bool = False):
        """施放闪避反击"""
        pass

    def cast_variation(self, attr: DamageAttribute, isGroup: bool = False):
        """施放变奏技能"""
        pass

    def cast_tunebreak(self, attr: DamageAttribute, isGroup: bool = False):
        """施放谐度破坏技"""
        pass

    def cast_fusion_burst(self, attr: DamageAttribute, isGroup: bool = False):
        """施加聚爆效应"""
        pass

    def cast_tune_strain(self, attr: DamageAttribute, isGroup: bool = False):
        """施加集谐·偏移"""
        pass

    def skill_create_healing(self, attr: DamageAttribute, isGroup: bool = False):
        """共鸣技能造成治疗"""
        pass

    def hit_create_healing(self, attr: DamageAttribute, isGroup: bool = False):
        """重击造成治疗"""
        pass

    def cast_unison(self, attr: DamageAttribute, isGroup: bool = False):
        """获得同奏"""
        pass

    def cast_concerto(self, attr: DamageAttribute, isGroup: bool = False):
        """消耗协奏能量"""
        pass

    def env_unison(self, attr: DamageAttribute, isGroup: bool = False):
        """同奏"""
        pass

    def env_spectro(self, attr: DamageAttribute, isGroup: bool = False):
        """光噪效应"""
        pass

    def env_aero_erosion(self, attr: DamageAttribute, isGroup: bool = False):
        """风蚀效应"""
        pass

    def env_havoc_bane(self, attr: DamageAttribute, isGroup: bool = False):
        """虚湮效应"""
        pass

    def env_fusion_burst(self, attr: DamageAttribute, isGroup: bool = False):
        """聚爆效应"""
        pass

    def env_glacio_chafe(self, attr: DamageAttribute, isGroup: bool = False):
        """霜渐效应"""
        pass

    def env_tune_shifting(self, attr: DamageAttribute, isGroup: bool = False):
        """具有偏移"""
        pass
    
    def env_tune_rupture(self, attr: DamageAttribute, isGroup: bool = False):
        """震谐·偏移"""
        pass
    
    def env_tune_strain(self, attr: DamageAttribute, isGroup: bool = False):
        """集谐·偏移"""
        pass

    def env_tune_concord(self, attr: DamageAttribute, isGroup: bool = False):
        """恒谐·偏移"""
        pass

    def cast_hp_cost(self, attr: DamageAttribute, isGroup: bool = False):
        """扣除自身生命"""
        pass

    def trigger_shield(self, attr: DamageAttribute, isGroup: bool = False):
        """触发护盾"""
        pass

    def cast_healing(self, attr: DamageAttribute, isGroup: bool = False):
        """施放治疗"""
        pass

    def cast_extension(self, attr: DamageAttribute, isGroup: bool = False):
        """施放延奏技能"""
        pass


class EchoAbstract(object):
    name = None
    id = None
    cost = None

    def do_echo(self, attr: DamageAttribute, isGroup: bool = False):
        self.damage(attr, isGroup)

    def damage(self, attr: DamageAttribute, isGroup: bool = False):
        """造成伤害"""
        pass

    def do_equipment_first(self, role_id: int):
        """首位装备"""
        return {}

    def team(self, attr: DamageAttribute, title: str):
        """作为主位声骸时给当前角色的队伍效果(队友装备、或自身效果里的队伍部分)"""
        pass


class CharAbstract(object):
    name = None
    id: Optional[int] = None
    starLevel = None
    # 上线版本, 如 "4.0"; 4.0 起的角色默认按 3 档防御的敌人算
    version = ""
    # 没有队友真实数据时 stat() 的取值, 须与改造前写死的效果等价
    default_stats: Dict[str, float] = {}
    # 在队伍里会做的动作; 真实数据装的不是默认武器时, 按它触发该武器的 team_hooks
    team_triggers: Tuple[str, ...] = ()
    # 固定配置(没有真实数据)假定的套装与主位声骸; 随环境变化的覆盖 default_gear
    default_sonata = ""
    default_echo = 0
    # 延奏是否接给当前角色 (attr.outro_from 指定的队友, 没指定都算); 不是则只给下一位登场角色的效果都不算
    outro = True
    mate: Optional["Teammate"] = None

    def do_buff(
        self,
        attr: DamageAttribute,
        chain: int = 0,
        resonLevel: int = 1,
        isGroup: bool = True,
    ):
        """
        获得buff

        :param attr: 人物伤害属性
        :param chain: 命座
        :param resonLevel: 武器谐振
        :param isGroup: 是否组队

        attr.mates 有该角色的真实数据时, 链/谐振/面板/武器/套装/主位声骸都按真实数据, 传入的 chain/resonLevel 不用;
        否则按 chain/resonLevel 与类里的 default_* 假定。套装与主位声骸的队伍效果统一在 _do_gear 结算, _do_buff 只写角色自身的
        """
        mates = getattr(attr, "mates", None) or {}
        self.mate = next((mates[i] for i in SPECIAL_CHAR_INT.get(self.id, [self.id]) if i in mates), None)
        if self.mate:
            chain, resonLevel = self.mate.chain, self.mate.reson
        outro_from = getattr(attr, "outro_from", None)
        self.outro = outro_from is None or outro_from in SPECIAL_CHAR_INT.get(self.id, [self.id])
        attr.add_teammate(self.id)
        self._weapon_driven = False
        self._do_buff(attr, chain, resonLevel, isGroup)
        if self.mate and not self._weapon_driven:
            # 没驱动默认武器的角色, 真实武器的队伍段照样按 team_triggers 触发
            self._drive_team(attr, resonLevel, isGroup)
        self._do_gear(attr)

    def default_gear(self, attr: DamageAttribute) -> Tuple[str, int]:
        """固定配置的 (套装, 主位声骸id)"""
        return self.default_sonata, self.default_echo

    def _do_gear(self, attr: DamageAttribute):
        sonata, echo_id = (self.mate.sonata, self.mate.echo_id) if self.mate else self.default_gear(attr)
        name = NAME_ALIAS.get(self.name, self.name)
        # 已生效的同名套装/声骸不叠加
        applied = attr.__dict__.setdefault("team_gear", set())
        if sonata and sonata not in applied and (self.outro or sonata not in NEXT_ROLE_SONATAS):
            try:
                from ..map.waves_build.damage import team_sonata
            except ImportError:
                pass
            else:
                er = self.mate.stats.get("energy_regen", 0) if self.mate else self.default_stats.get("energy_regen", 0)
                count = len(attr.effect)
                team_sonata(attr, sonata, f"{name}-合鸣效果-{sonata}", er, self.id)
                if len(attr.effect) > count:
                    applied.add(sonata)
        if echo_id in applied or (echo_id in NEXT_ROLE_ECHOS and not self.outro):
            return
        echo_clz = WavesEchoRegister.find_class(echo_id) if echo_id else None
        if echo_clz:
            echo_clz().team(attr, f"{name}-声骸技能-{echo_clz.name}")
            applied.add(echo_id)

    def stat(self, key: str) -> float:
        """队友面板数值: 真实数据优先, 否则 default_stats"""
        if self.mate and key in self.mate.stats:
            return self.mate.stats[key]
        return self.default_stats[key]

    def _drive_team(self, attr: DamageAttribute, resonLevel: int, isGroup: bool):
        weapon_clz = WavesWeaponRegister.find_class(self.mate.weapon_id)
        if weapon_clz:
            w = weapon_clz(self.mate.weapon_id, 90, 6, resonLevel)
            w.from_mate = True
            triggers = self.team_triggers if self.outro else tuple(t for t in self.team_triggers if t != "cast_extension")
            w.do_team(attr, triggers, isGroup)

    def drive_weapon(
        self,
        attr: DamageAttribute,
        weapon_id: int,
        actions: Union[List[str], str],
        resonLevel: int,
        isGroup: bool,
        direct: bool = False,
    ):
        """驱动武器的队伍段: 默认武器按 actions 派发(direct 时直接调这些钩子); 真实数据装的是别的武器时只跑它的 team_hooks"""
        self._weapon_driven = True
        if self.mate and self.mate.weapon_id and self.mate.weapon_id != weapon_id:
            self._drive_team(attr, resonLevel, isGroup)
            return
        weapon_clz = WavesWeaponRegister.find_class(weapon_id)
        if not weapon_clz:
            return
        w = weapon_clz(weapon_id, 90, 6, resonLevel)
        w.from_mate = True
        if not direct:
            w.do_action(actions, attr, isGroup)
            return
        for action in [actions] if isinstance(actions, str) else actions:
            method = getattr(w, action, None)
            if callable(method):
                method(attr, isGroup)

    def _do_buff(
        self,
        attr: DamageAttribute,
        chain: int = 0,
        resonLevel: int = 1,
        isGroup: bool = True,
    ):
        """
        获得buff

        :param attr: 人物伤害属性
        :param chain: 命座
        :param resonLevel: 武器谐振
        :param isGroup: 是否组队

        """
        pass
