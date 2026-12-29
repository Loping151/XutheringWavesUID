from typing import Any, Dict, List, Tuple, Union, Optional

from msgspec import json as msgjson

from gsuid_core.logger import logger

from .model import EchoModel
from ..resource.RESOURCE_PATH import MAP_DETAIL_PATH

MAP_PATH = MAP_DETAIL_PATH / "echo"
ECHO_COST = {0: 1, 1: 3, 2: 4, 3: 4}  # intensityCode -> cost
echo_id_data = {}
sonata_echoes: Dict[Tuple[str, int], List[Tuple[int, str]]] = {}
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
    global _data_loaded, sonata_echoes
    if (_data_loaded and not force) or not MAP_PATH.exists():
        return
    read_echo_json_files(MAP_PATH)
    sonata_echoes = _group_by_sonata()
    _data_loaded = True


def get_echo_model(echo_id: Union[int, str]) -> Optional[EchoModel]:
    ensure_data_loaded()
    if str(echo_id) not in echo_id_data:
        return None
    return EchoModel(**echo_id_data[str(echo_id)])


def is_equippable(echo_id: Union[int, str], name: str) -> bool:
    """异相是皮肤, 6030xxx 是团子, 都不会出现在角色面板上"""
    return not name.startswith("异相·") and not str(echo_id).startswith("6030")


def _group_by_sonata() -> Dict[Tuple[str, int], List[Tuple[int, str]]]:
    result: Dict[Tuple[str, int], List[Tuple[int, str]]] = {}
    seen = set()
    for data in sorted(echo_id_data.values(), key=lambda x: (len(str(x["id"])), -x["id"])):
        if data["name"] in seen or not is_equippable(data["id"], data["name"]):
            continue
        seen.add(data["name"])
        for group in data["group"].values():
            result.setdefault((group["name"], ECHO_COST[data["intensityCode"]]), []).append((data["id"], data["name"]))
    return result


def get_sonata_echoes(sonata_name: str, cost: int) -> List[Tuple[int, str]]:
    """该套装该 cost 的声骸 [(id, 名字)], 新的在前; 两个 id 同名的只留一个"""
    ensure_data_loaded()
    return sonata_echoes.get((sonata_name, cost), [])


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
