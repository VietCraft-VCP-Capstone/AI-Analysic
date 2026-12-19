import copy
import math
from typing import Any, Dict, List

from app.core.f29.score import scoring
from app.core.f29.score.tags_gain import projected_sub

CHANGE_OF = {"image:coverage": {"images_add": 1}, "image:replace": {"images_add": 1}, "info:words": {"words_add": None}, "info:size": {"add_size": True},
             "info:material": {"add_material": True}, "info:not_title": {"fix_not_title": True},
             "info:tags": {"tags_fill": True}}
DESC_FLAGS = {"size": "add_size", "material": "add_material", "not_title": "fix_not_title"}


def change_of(rec: Dict[str, Any], desc: Dict[str, Any]) -> Dict[str, Any]:
    change = dict(CHANGE_OF[rec["id"]])
    if "words_add" in change:
        ev = desc["evidence"]
        change["words_add"] = min(1000, math.ceil(ev["median_words"] - ev["words"]))
    return change


def _image(row: Dict[str, Any], add: int) -> None:
    ev = row["evidence"]
    if add > 0 and "peers" in ev:
        row["sub_score"] = scoring.new_sub(row, ev.get("useful", 0) + add)


def _description(row: Dict[str, Any], changes: Dict[str, Any]) -> None:
    ev, words_add = row["evidence"], changes.get("words_add", 0)
    words = ev.get("words", 0)
    length = scoring.new_sub(row, words + words_add) if words_add > 0 and "peers" in ev else ev.get("length_sub", 0.0)
    checks = {**ev.get("checks", {}), **{k: True for k, flag in DESC_FLAGS.items() if changes.get(flag)}}
    info = sum(bool(checks.get(k)) for k in scoring.DESC_INFO) / len(scoring.DESC_INFO) * 100
    row["sub_score"] = 0.5 * length + 0.5 * info


def _touched(changes: Dict[str, Any]) -> Dict[str, bool]:
    return {"image": changes.get("images_add", 0) > 0,
            "description": changes.get("words_add", 0) > 0 or any(changes.get(f) for f in DESC_FLAGS.values()),
            "tags": bool(changes.get("tags_fill"))}


LIFTABLE = ("image", "description")


def _skip(row: Dict[str, Any], touched: Dict[str, bool]) -> bool:
    open_row = row["state"] == "scored" or (row["state"] == "seller_missing" and row["key"] in LIFTABLE)
    return not open_row or not touched.get(row["key"])


def simulate(result: Dict[str, Any], changes: Dict[str, Any]) -> Dict[str, Any]:
    rows: List[Dict[str, Any]] = copy.deepcopy(result["factors"])
    touched = _touched(changes)
    for row in rows:
        if _skip(row, touched):
            continue
        if row["key"] == "image":
            _image(row, changes["images_add"])
        elif row["key"] == "description":
            _description(row, changes)
        else:
            row["sub_score"] = projected_sub(row, result.get("tag_opportunities"))
    score, _ = scoring.score(rows)
    return {"score": score, "status": scoring.status_from_score(score), "delta": round(score - result["score"], 1),
            "estimate": [], "factors": [{"key": r["key"], "sub_score": r["sub_score"]} for r in rows]}
