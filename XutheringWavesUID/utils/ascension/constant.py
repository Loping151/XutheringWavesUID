import math
import struct
from typing import Union
from decimal import Decimal

fixed_name = [
    "暴击提升",
    "暴击伤害提升",
    "生命提升",
    "防御提升",
    "攻击提升",
    "共鸣效率提升",
    "治疗效果加成提升",
    "冷凝伤害加成提升",
    "衍射伤害加成提升",
    "导电伤害加成提升",
    "热熔伤害加成提升",
    "气动伤害加成提升",
    "湮灭伤害加成提升",
    "全属性伤害加成提升",
    "普攻伤害加成提升",
    "重击伤害加成提升",
    "共鸣技能伤害加成提升",
    "共鸣解放伤害加成提升",
]


def _single(value):
    return struct.unpack("<f", struct.pack("<f", value))[0]


def weapon_ratio(ratio):
    """武器副属性成长先取整到万分值"""
    return math.floor(_single(ratio * 10000)) * 1e-4


def node_percent(points):
    """技能树百分比按单精度取整到万分值, 返回百分数"""
    return int(_single(_single(points / 100) * 10000)) / 100


def sum_percentages(*args):
    total = sum((Decimal(str(v).strip().rstrip("%")) for v in args), Decimal(0))
    return format(total.normalize(), "f") + "%"


def display_percent(value):
    return f"{math.floor(round(value * 1000, 9)) / 10:.1f}%"


def sum_numbers(*args):
    total = 0.0
    for arg in args:
        try:
            num = float(arg)
            total += num
        except ValueError:
            return f"输入的字符串 '{arg}' 必须是可转换为数字的形式"
    return f"{total}"


def percent_to_float(value: Union[str, float]) -> float:
    if isinstance(value, str):
        return float(value.rstrip("%")) * 0.01
    return value
