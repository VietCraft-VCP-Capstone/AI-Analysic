from typing import Optional

from app.core.f28.market import MIN_AGE_DAYS
from app.core.f28.verdict import listing_ok, verdict
from app.core.f29.score.scoring import shown_points
from app.core.vn_format import num_vi

FIND_FIELDS = {"tags"}
LISTING_FIELDS = {"images", "description", "materials", "price", "title", "categories", "size", "material"}
FIELD_OF = {"images": "images", "words": "description", "has_size": "description", "tags": "tags"}
NOT_BAD = "Bán ít lúc này không phải tín hiệu xấu"
EARLY_GOOD = "Tín hiệu ban đầu tốt, cần thêm dữ liệu để chắc chắn"


def _ahead_so_far(market: dict) -> bool:
    rate, cat = market.get("rate"), (market.get("category") or {}).get("v2o")
    return bool(rate and cat and rate > cat)

HEADLINES = {
    "new": "Sản phẩm mới đăng, chưa đủ thời gian để đánh giá việc bán",
    "no_benchmark": "Danh mục chưa có đủ dữ liệu để so sánh",
    "low_data": "Chưa đủ lượt xem để kết luận bán tốt hay chưa",
    "low_exposure": "Ít khách nhìn thấy sản phẩm, đây là chuyện hiển thị chứ không phải sản phẩm kém",
    "low_conversion": "Khách đã xem đủ nhiều nhưng mua ít hơn hẳn hàng cùng loại",
    "normal": "Chưa thấy khác biệt rõ so với hàng cùng loại",
    "strong": "Tỉ lệ mua cao hơn hàng cùng loại",
    "opportunity": "Khách thấy là mua — cơ hội lớn nhất là tăng lượt xem",
}
LABELS = {"image": "Ảnh", "description": "Mô tả", "tags": "Tag", "review": "Đánh giá", "price": "Giá"}


def _recs(health: Optional[dict], fields: set) -> list[dict]:
    recs = [r for r in (health or {}).get("recommendations") or [] if r.get("field") in fields or r.get("kind") == "blocker"]
    return sorted(recs, key=lambda r: (r.get("kind") != "blocker", -(r.get("gain_points") or 0)))[:3]


def _weak_listing(health: Optional[dict]) -> bool:
    return listing_ok(health) is False


def _price_band(health: Optional[dict]) -> Optional[str]:
    row = next((f for f in (health or {}).get("factors") or [] if f.get("key") == "price"), None)
    ev = (row or {}).get("evidence") or {}
    if row and row.get("state") == "scored" and ev.get("p10") and ev.get("p90"):
        return f"{ev['p10']:,.0f}–{ev['p90']:,.0f}đ".replace(",", ".")
    return None


def _outside(price_band: Optional[str]) -> list[dict]:
    price = f"Giá phổ biến của hàng cùng loại là {price_band}" if price_band else "So giá với hàng cùng loại"
    return [{"title": "Xem lại giá", "why": price, "field": "price", "source": "f28"},
            {"title": "Xem lại phí ship và thời gian giao", "why": "Khách hay bỏ đơn khi phí ship cao hoặc giao lâu",
             "field": None, "source": "f28"},
            {"title": "Thêm đánh giá thật", "why": "Đánh giá tốt giúp khách mới yên tâm đặt hàng",
             "field": "review", "source": "f28"}]


def pct_vi(x: Optional[float]) -> str:
    if x is None:
        return "—"
    if x == 0:
        return "0%"
    return f"{x * 100:.{2 if x < 0.01 else 1}f}".replace(".", ",") + "%"


def cmp_vi(x: Optional[float]) -> str:
    return pct_vi(x) if x else "chưa có dữ liệu"


def _gain(r: dict, factors: list[dict]):
    g = r.get("gain_points")
    return shown_points(g, factors) if g is not None else None


def _as_actions(recs: list[dict], health: Optional[dict]) -> list[dict]:
    factors = (health or {}).get("factors") or []
    return [{"title": r.get("title"), "why": r.get("why"), "field": r.get("field"), "source": "f29",
             "gain_points": _gain(r, factors)} for r in recs]


def _ratio(k: float, n: float) -> Optional[float]:
    return k / n if n else None


def _fewer(m: dict) -> str:
    beaten = 100 - (m.get("exposure_pct") or 0)
    return "ít nhất trong nhóm so sánh" if beaten >= 95 else f"ít hơn {beaten:.0f}% sản phẩm cùng loại"


def _tip(m: dict) -> tuple[str, str]:
    state, cat, rate = m["state"], m.get("category") or {}, m.get("rate")
    v2o = cmp_vi(cat.get("v2o"))
    if state == "new":
        return (f"Sản phẩm mới đăng {m['age_days']} ngày (cần {MIN_AGE_DAYS} ngày để đánh giá); "
                f"tỉ lệ mua hiện {pct_vi(rate)}, hàng cùng loại {v2o}", "Hoàn thiện tin đăng trong lúc chờ")
    if state == "no_benchmark":
        peers = f" ({m['peers']} sản phẩm khác cùng loại)" if m.get("peers") else ""
        return (f"Danh mục chưa có đơn hàng nào để so sánh{peers}",
                f"Theo dõi tỉ lệ mua của chính sản phẩm: hiện {pct_vi(rate)}")
    if state == "low_data":
        return (f"Mới có {num_vi(m['views'])} lượt xem, cần khoảng {num_vi(m['min_views'])} để kết luận "
                f"(hàng cùng loại mua {v2o})", "Chờ thêm lượt xem; trong lúc đó hoàn thiện tin đăng")
    if state == "low_exposure":
        return (f"Lượt xem mỗi ngày ({num_vi(m['views_per_day'])}) {_fewer(m)}", "Thêm từ khoá khách hay tìm vào tên và tag")
    if state == "low_conversion" and m.get("weak_step") is None:
        return (f"Tỉ lệ mua {pct_vi(rate)}, thấp hơn rõ so với {v2o} của nhóm so sánh", "Xem lại ảnh đầu, mô tả và giá")
    if state == "low_conversion" and m.get("weak_step") == "cart_to_order":
        return (f"Chỉ {pct_vi(_ratio(min(m['orders'], m['carts']), m['carts']))} lượt bỏ giỏ thành đơn, "
                f"hàng cùng loại {cmp_vi(cat.get('c2o'))}", "Xem lại giá cuối và phí ship")
    if state == "low_conversion":
        return (f"Chỉ {pct_vi(_ratio(min(m['carts'], m['views']), m['views']))} người xem bỏ vào giỏ, "
                f"hàng cùng loại {cmp_vi(cat.get('v2c'))}", "Xem lại ảnh đầu, mô tả và giá")
    if state == "strong" and m.get("opportunity"):
        return (f"Tỉ lệ mua {pct_vi(rate)} cao hơn hàng cùng loại {v2o} nhưng lượt xem {_fewer(m)}",
                "Thêm từ khoá và tag để tăng lượt xem")
    if state == "strong":
        return (f"Tỉ lệ mua {pct_vi(rate)}, cao hơn hàng cùng loại {v2o}", "Tăng lượt xem để tận dụng tỉ lệ mua tốt")
    return (f"Tỉ lệ mua {pct_vi(rate)}, hàng cùng loại {v2o} — chênh lệch chưa đủ chắc để kết luận",
            "Giữ nguyên, ưu tiên việc tăng lượt xem")


def tips(market: dict, diagnosis: dict, top_n: int = 0) -> list[dict]:
    issue, action = _tip(market)
    where = f"trong {market['scope_label']}" if market.get("scope_label") else "cùng danh mục"
    basis = f"so với {market['peers']} sản phẩm {where}" if market.get("peers") else ""
    out = [{"issue": issue, "action": action, "basis": basis}]
    if diagnosis.get("peer_diffs"):
        out.append({"issue": diagnosis["peer_diffs"][0]["text"], "action": "Học theo nhóm bán chạy cùng loại",
                    "basis": f"so với {top_n} sản phẩm bán tốt nhất {where}"})
    return out


def _peer_actions(diffs: list[dict]) -> list[dict]:
    return [{"title": "Học theo nhóm bán chạy", "why": d["text"], "field": FIELD_OF[d["key"]], "source": "peers"}
            for d in diffs]


def diagnose(market: dict, health: Optional[dict], diffs: Optional[list[dict]] = None) -> dict:
    out = _cause(market, health)
    use = bool(diffs) and out["cause"] in ("listing", "not_listing") and market.get("weak_step") == "view_to_cart"
    return {**out, "actions": (_peer_actions(diffs) if use else []) + out["actions"],
            "peer_diffs": diffs if use else [], "strengths": _strengths(health),
            "verdict": verdict(market, health, out["cause"], out["headline"])}


def _strengths(health: Optional[dict]) -> list[str]:
    return [LABELS[f["key"]] for f in (health or {}).get("factors") or []
            if f.get("state") == "scored" and f.get("key") in LABELS and (f.get("sub_score") or 0) >= 80]


def _cause(market: dict, health: Optional[dict]) -> dict:
    state = market["state"]
    base = {"state": state, "headline": HEADLINES[state], "not_bad_signal": False, "cause": "none", "actions": []}
    if state == "no_benchmark":
        return {**base, "not_bad_signal": True, "actions": _as_actions(_recs(health, LISTING_FIELDS | FIND_FIELDS), health)}
    if state in ("new", "low_data"):
        note = EARLY_GOOD if _ahead_so_far(market) else ("Còn sớm để kết luận, chưa phải tín hiệu xấu" if state == "new" else NOT_BAD)
        return {**base, "not_bad_signal": True, "cause": "wait", "note": note,
                "actions": _as_actions(_recs(health, LISTING_FIELDS | FIND_FIELDS), health)}
    if state == "low_exposure":
        return {**base, "not_bad_signal": True, "cause": "visibility", "note": NOT_BAD,
                "actions": _as_actions(_recs(health, FIND_FIELDS), health)}
    if state == "low_conversion":
        if health is None:
            return {**base, "cause": "unknown", "actions": _outside(None)}
        if market.get("weak_step") == "cart_to_order" and market.get("weak_step_confident"):
            return {**base, "cause": "checkout", "actions": _outside(_price_band(health))[:2]}
        if _weak_listing(health):
            return {**base, "cause": "listing", "actions": _as_actions(_recs(health, LISTING_FIELDS), health)}
        return {**base, "cause": "not_listing", "actions": _outside(_price_band(health))}
    if market.get("opportunity"):
        return {**base, "headline": HEADLINES["opportunity"], "not_bad_signal": True, "cause": "opportunity",
                "actions": _as_actions(_recs(health, FIND_FIELDS), health)}
    return {**base, "not_bad_signal": True, "actions": _as_actions(_recs(health, LISTING_FIELDS), health)[:1]}
