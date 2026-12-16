from typing import Any, Dict, List, Mapping, Tuple

from app.core.f29.score.peers import MIN_PEERS
from app.core.f29.score.price import category_of, product_group

LEVELS = (("category", category_of), ("group", product_group))


def same_level(product: Dict[str, Any], everyone: List[Dict[str, Any]], key) -> List[Dict[str, Any]]:
    mine = key(product)
    return [p for p in everyone if mine is not None and key(p) == mine]


def _orders(peers: List[Dict[str, Any]], totals: Mapping[str, Dict[str, Any]]) -> float:
    return sum((totals.get(str(p["_id"])) or {}).get("orders", 0) for p in peers)


def pick_peers(product: Dict[str, Any], everyone: List[Dict[str, Any]],
               totals: Mapping[str, Dict[str, Any]]) -> Tuple[str, List[Dict[str, Any]]]:
    for level, key in LEVELS:
        same = same_level(product, everyone, key)
        if len(same) >= MIN_PEERS and _orders(same, totals) > 0:
            return level, same
    return "all", everyone


def nearby_ids(product: Dict[str, Any], everyone: List[Dict[str, Any]]) -> set:
    return {str(p["_id"]) for _, key in LEVELS for p in same_level(product, everyone, key)}
