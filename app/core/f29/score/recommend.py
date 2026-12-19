from typing import Any, Dict, List, Optional

from app.core.f29.score import text_rules
from app.core.f29.score.price import HIGH_PCT
from app.core.f29.score.rec_factors import factor, make, num
from app.core.f29.score.rec_factors import description_recs
from app.core.f29.score.rec_factors import image_recs
from app.core.f29.score.rec_factors import review_recs
from app.core.f29.score.rec_factors import search_recs, tag_recs
from app.core.f29.score.factors import image_count
from app.core.f29.score.scoring import is_active, shown_points, to_float
from app.core.f29.score.whatif import CHANGE_OF, change_of


def _vnd(amount: float) -> str:
    return f"{amount:,.0f}".replace(",", ".") + "đ"


def build_warnings(product: Dict[str, Any], variants: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    warnings: List[Dict[str, Any]] = []

    if image_count(product) == 0:
        warnings.append({
            "type": "warning",
            "field": "images",
            "message": "Chưa có ảnh nào — sản phẩm gần như không hiển thị được trên sàn.",
            "current_value": 0,
            "target": None,
            "impact": 0,
        })

    for v in filter(is_active, variants):
        retail = to_float(v.get("retail_price"))
        cost = to_float(v.get("base_cost"))
        if retail is not None and cost is not None and retail < cost:
            warnings.append({
                "type": "warning",
                "field": "variants.retail_price",
                "message": (
                    f"Giá bán ({_vnd(retail)}) thấp hơn giá vốn ({_vnd(cost)}) ở ít nhất "
                    "một biến thể — đang bán lỗ."
                ),
                "current_value": retail,
                "target": cost,
                "impact": 0,
            })
            break

    if product.get("moderation_status") == "REJECTED":
        ly_do = product.get("rejection_reason")
        warnings.append({
            "type": "warning",
            "field": "moderation_status",
            "message": ("Sản phẩm đang bị từ chối kiểm duyệt" +
                        (f": {ly_do}" if ly_do else ".")),
            "current_value": "REJECTED",
            "target": "APPROVED",
            "impact": 0,
        })

    return warnings


CODE = {"images": "image", "materials": "material"}


def _item(kind: str, r: Dict[str, Any], message: str, impact: float) -> Dict[str, Any]:
    ev = r["evidence"]
    return {"type": kind, "code": CODE.get(r["field"], r["field"]), "field": r["field"], "message": message,
            "current_value": ev.get("current_value"), "target": ev.get("target"), "impact": impact,
            "method": r["method"]}


def todos_of(recs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [_item("todo", r, r["action"], r["gain_points"]) for r in recs if r["kind"] != "blocker"]


def warnings_of(recs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [_item("warning", r, r["why"], 0) for r in recs if r["kind"] == "blocker"]


METHOD_RANK = {"rule": 0, "learned": 1, "heuristic": 1, "weak_supervision": 2, "ml_unvalidated": 3}
CHECK_EFFORT = {"print": "images", "image": "images", "duplicate": "images", "description": "description"}
BLOCKER_TITLES = {
    "title": "Tên có thông tin liên hệ hoặc chữ thừa",
    "materials": "Chất liệu không khớp tên",
    "moderation_status": "Bị từ chối kiểm duyệt",
    "images": "Chưa có ảnh",
    "variants.retail_price": "Giá bán thấp hơn giá vốn",
    "variants.stock": "Hết hàng",
}
BLOCKER_ACTIONS = {
    "title": "Sửa tên sản phẩm, bỏ chữ thừa và thông tin liên hệ",
    "materials": "Sửa ô Chất liệu cho khớp với tên",
    "moderation_status": "Sửa theo lý do từ chối rồi gửi duyệt lại",
    "images": "Thêm ít nhất 1 ảnh sản phẩm",
    "variants.retail_price": "Nâng giá bán cao hơn giá vốn",
    "variants.stock": "Nhập tồn kho cho ít nhất 1 biến thể đang bán",
}


def _title_target(title: str) -> Optional[str]:
    return next((h["target"] for h in text_rules.check(title) if h.get("target")), None)


def _blocker_recs(result: Dict[str, Any]) -> List[Dict[str, Any]]:
    target = _title_target(result["content_snapshot"]["title"])
    recs = []
    for b in result["blockers"]:
        field, action, evidence = b["field"], BLOCKER_ACTIONS.get(b["field"], "Sửa mục này"), {}
        if field == "title" and target:
            action, evidence = f"Đổi tên thành “{target}”", {"target": target}
        title = BLOCKER_TITLES.get(field, "Lỗi chặn")
        recs.append(make("blocker", field, field, title, b["message"], action, field, 0.0, "rule", evidence))
    return recs


def _price_recs(price: Dict[str, Any]) -> List[Dict[str, Any]]:
    weight = price["weight"]
    if price["state"] == "seller_missing":
        why = f"Chưa có giá bán (0/{weight} điểm). Nhập giá để được chấm mục này"
        return [make("price", "missing", "price", "Chưa có giá bán", why,
                     "Nhập giá bán cho biến thể đang bán", "price", weight, "rule")]
    if price["state"] != "scored":
        return []
    ev = price["evidence"]
    band = f"vùng phổ biến {num(ev['p10'])}–{num(ev['p90'])} đ của {ev['n']} sản phẩm tương đồng"
    lost = round(weight - price["points"], 1)
    if lost > 0:
        return [make("price", "price", "price", "Giá cao bất thường mà chưa có lý do",
                     f"Giá đắt hơn {ev['pct']:.0f}% sản phẩm tương đồng, {band}",
                     "Nếu giá cao vì làm tay, làng nghề hoặc nghệ nhân, ghi rõ trong mô tả "
                     "để khách hiểu và không bị trừ điểm",
                     "price", lost, "rule", ev)]
    if ev["pct"] > 50:
        return [make("info", "price_high", "price", "Giá cao hơn phần lớn sản phẩm tương đồng",
                     f"Giá đắt hơn {ev['pct']:.0f}% sản phẩm tương đồng, {band}",
                     "Không bị trừ điểm. Nếu giá cao vì làm tay hay chất liệu, ghi rõ để khách tin hơn",
                     "price", 0.0, "rule", ev)]
    if ev["pct"] < 100 - HIGH_PCT:
        return [make("info", "price_low", "price", "Giá thấp bất thường", f"Giá thấp hơn {band}",
                     "Kiểm tra lại giá có nhập nhầm không", "price", 0.0, "rule", ev)]
    return []


CHECK_FIELD = {"description_category": "categories", "description_material": "materials", "duplicate": "images",
               "image_match": "images"}
CHECK_FIX = {"categories": "Chọn lại danh mục cho đúng", "materials": "Sửa chất liệu cho khớp ở tên, mô tả và ô Chất liệu",
             "images": "Thay hoặc xoá ảnh này"}


def _check_field(c: Dict[str, Any]) -> str:
    return next((f for k, f in CHECK_FIELD.items() if c["id"].startswith(k)), c["pillar"])


def _check_recs(checks: List[Dict[str, Any]], blockers: List[Dict[str, str]]) -> List[Dict[str, Any]]:
    blocked = {b["field"] for b in blockers}
    recs, seen = [], set()
    for c in checks:
        if c.get("mode") != "live" or c.get("severity") not in ("block", "warn") or c["id"] in seen:
            continue
        field = _check_field(c)
        if field in blocked:
            continue
        seen.add(c["id"])
        suffix = c["id"].rsplit(":", 1)[-1]
        why = f"Ảnh {int(suffix) + 1}: {c['action']}" if suffix.isdigit() else c["action"]
        block = c["severity"] == "block"
        method = "rule" if c.get("model_version") == "rule" else "ml_unvalidated"
        recs.append(make("blocker" if block else "info", c["id"], field, "Chặn" if block else "Cảnh báo",
                         why, CHECK_FIX.get(field, "Sửa mục này"), CHECK_EFFORT[c["pillar"]], 0.0, method,
                         {"check": c["id"]}))
    return recs


def sort_recs(recs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return sorted(recs, key=lambda r: (r["kind"] != "blocker", -r["gain_points"] / r["effort"],
                                       "check" not in r.get("evidence", {}), METHOD_RANK[r["method"]]))


PRIMARY_SHOWN = 0.5


def mark_primary(recs: List[Dict[str, Any]], factors: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [{**r, "primary": r["kind"] == "blocker" or "check" in r.get("evidence", {})
             or shown_points(r["gain_points"], factors) >= PRIMARY_SHOWN} for r in recs]


def build(result: Dict[str, Any], image: Dict[str, Any], queries: List[Dict[str, Any]],
          zero_result: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    tags, desc = factor(result, "tags"), factor(result, "description")
    category = result["search"]["category"]
    opps = result.get("tag_opportunities") or []
    recs = [*_blocker_recs(result), *_check_recs(result.get("checks") or [], result["blockers"]), *tag_recs(tags, queries, opps, category),
            *search_recs(tags, queries, zero_result, category),
            *image_recs(image, category), *description_recs(desc, result["blockers"], category),
            *review_recs(factor(result, "review")), *_price_recs(factor(result, "price"))]
    recs = mark_primary(sort_recs(recs), result.get("factors") or [])
    return [{**r, "whatif": change_of(r, desc)} if r["id"] in CHANGE_OF else r for r in recs]
