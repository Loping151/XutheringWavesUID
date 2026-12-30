from typing import Any, Dict, List, Tuple, Union, Optional

from msgspec import json as msgjson

from gsuid_core.logger import logger

from .model import EchoModel
from ..name_convert import is_resource_id
from ..resource.RESOURCE_PATH import MAP_DETAIL_PATH

MAP_PATH = MAP_DETAIL_PATH / "echo"
ECHO_COST = {0: 1, 1: 3, 2: 4, 3: 4}  # intensityCode -> cost
echo_id_data = {}
_data_loaded = False


def read_echo_json_files(directory):
    global echo_id_data
    files = directory.rglob("*.json")

    for file in files:
        try:
            with open(file, "r", encoding="utf-8") as f:
                data = msgjson.decode(f.read())
                file_name = file.name.split(".")[0]
                echo_id_data[file_name] = data
        except Exception as e:
            logger.exception(f"[鸣潮·声骸升级] read_echo_json_files load fail decoding {file}", e)


def ensure_data_loaded(force: bool = False):
    """确保声骸数据已加载

    Args:
        force: 如果为 True，强制重新加载所有数据，即使已经加载过
    """
    global _data_loaded
    if (_data_loaded and not force) or not MAP_PATH.exists():
        return
    read_echo_json_files(MAP_PATH)
    _data_loaded = True


def get_echo_model(echo_id: Union[int, str]) -> Optional[EchoModel]:
    ensure_data_loaded()
    if str(echo_id) not in echo_id_data:
        return None
    return EchoModel(**echo_id_data[str(echo_id)])


def get_echo_list() -> List[Dict[str, Any]]:
    """能装配的声骸, 新的在前; 异相是皮肤, 面板上是原本的声骸, 不列入"""
    ensure_data_loaded()
    echoes = [d for i, d in echo_id_data.items() if is_resource_id(i) and not d["name"].startswith("异相·")]
    return sorted(echoes, key=lambda x: (len(str(x["id"])), -x["id"]))


def get_sonata_echoes(sonata_name: str, cost: int) -> List[Tuple[int, str]]:
    """该套装该 cost 的声骸 [(id, 名字)], 新的在前"""
    return [
        (d["id"], d["name"])
        for d in get_echo_list()
        if ECHO_COST[d["intensityCode"]] == cost and any(g["name"] == sonata_name for g in d["group"].values())
    ]


def split_same_echo(phantoms: List[Any], changed: int = 5) -> None:
    """同套同名只算一件: 与前 changed 格(刚换过套装的)重复的, 后一只换成该套未用到的(同 cost 优先), 首位不动"""
    keys = [(ep.phantomProp.phantomId, ep.fetterDetail.name) if ep and ep.phantomProp else None for ep in phantoms]
    for j, ep in enumerate(phantoms):
        if keys[j] is None or keys[j] not in keys[: min(j, changed)]:
            continue
        used = {other.phantomProp.name for other in phantoms if other and other.phantomProp}
        costs = sorted((4, 3, 1), key=lambda cost: abs(cost - ep.cost))
        new = next((e for cost in costs for e in get_sonata_echoes(keys[j][1], cost) if e[1] not in used), None)
        if new:
            ep.phantomProp.phantomId, ep.phantomProp.name = new
            keys[j] = (new[0], keys[j][1])
