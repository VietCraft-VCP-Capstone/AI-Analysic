from typing import Any, Dict, List, Optional

from app.core.f29.score import factors


def suggested(opportunities: Optional[List[Dict[str, Any]]]) -> List[str]:
    return [o["tag"] for o in opportunities or [] if not o.get("already_tagged")][:factors.TOP_OPP_TAGS]


def _queries(coverage: Optional[float]) -> List[Dict[str, Any]]:
    if coverage is None:
        return []
    return [{"searches": coverage, "covered": True}, {"searches": 100.0 - coverage, "covered": False}]


def projected_sub(row: Dict[str, Any], opportunities: Optional[List[Dict[str, Any]]]) -> float:
    ev = row.get("evidence") or {}
    tags = set(suggested(opportunities))
    marked = [{**o, "already_tagged": True} if o.get("tag") in tags else o for o in opportunities or []]
    approved = int(ev.get("approved") or 0) + max(1, len(tags))
    return factors.tags_row(approved, _queries(ev.get("coverage")), row.get("method", "rule"), marked)["sub_score"]


def projected_gain(row: Dict[str, Any], opportunities: Optional[List[Dict[str, Any]]]) -> float:
    lift = projected_sub(row, opportunities) - float(row.get("sub_score") or 0.0)
    return max(0.0, round(float(row.get("weight") or 0.0) * lift / 100.0, 1))
