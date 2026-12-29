from typing import List, Tuple, Optional

from pydantic import Field, BaseModel

# 敌人防御档位 → 1级防御; 4.0 前的敌人都是 2 档
ENEMY_DEF_LEVELS = {1: 0, 2: 800, 3: 1600}
ENEMY_DEF_NAMES = {0: "一档", 800: "二档", 1600: "三档"}


class EnemyDetailData(BaseModel):
    enemy_resistance: int = Field(default=10)  # 怪物抗性
    enemy_level: int = Field(default=90)  # 怪物等级
    enemy_base_def: Optional[int] = Field(default=None)  # 怪物1级防御, 不填按角色上线版本取
    env_buffs: List[Tuple[str, float, str, str]] = Field(default_factory=list)  # 环境增益, 见 damage/env_buff.py
