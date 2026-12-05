import re
from statistics import median
from typing import Any, Dict, List, Optional, Tuple

from bson import ObjectId

from app.api.v1._live import LOC_SP_THAT
from app.core.f29 import constants
from app.core.f29.constants import LABELS, MIN_CATEGORY_SAMPLE, desc_words, review_score
from app.core.f29.score import search_cache
from app.core.f29.score.price import category_of, price_sub
from app.core.f29.score.scoring import DESC_INFO, normalize_image
from app.core.f29.score.text_rules import has_material, material_conflict, mentions


DEFAULT_DIMS = {"length": 10, "width": 10, "height": 10}
DEFAULT_WEIGHT_G = 500
CARE = re.compile(r"\b(?:giặt|bảo quản|care|wash)\b", re.IGNORECASE)

SIZE_KEYWORDS = [
    r"\bsize\b", r"\bkích thước\b", r"\bkích cỡ\b", r"\bbảng size\b", r"\bsố đo\b",
    r"\bchiều dài\b", r"\bchiều rộng\b", r"\bvòng ngực\b", r"\bvòng eo\b", r"\bfit\b",
    r"\boversize\b", r"\bfreesize\b", r"\bfree size\b", r"\b\d+\s*(?:cm|kg)\b",
    r"\b(?:xs|s|m|l|xl|xxl|2xl|3xl)\b"
]


def median_of(values: List[float]) -> float:
    return median(values) if values else 0


def image_urls(product: Dict[str, Any]) -> List[str]:
    raw = product.get("images")
    urls = [raw] if isinstance(raw, str) else raw if isinstance(raw, list) else []
    return [u for u in urls if isinstance(u, str) and u.strip()]


def image_count(product: Dict[str, Any]) -> int:
    return len({normalize_image(u) for u in image_urls(product)} - {""})


CATALOG_FIELDS = dict.fromkeys(("images", "description", "tags", "tag_ids", "categories", "category_ids"), 1)


def catalog(live_db) -> List[Dict[str, Any]]:
    return search_cache.per_db(live_db, "f29_catalog",
                               lambda: list(live_db["products"].find(LOC_SP_THAT, CATALOG_FIELDS)))


def _first(p: Dict[str, Any], key: str) -> Any:
    v = p.get(key)
    return v[0] if isinstance(v, list) and v else None


def _peers(live_db, product: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], bool]:
    category = category_of(product)
    everyone = [p for p in catalog(live_db) if p["_id"] != product.get("_id")]
    if category is not None:
        peers = [p for p in everyone if _first(p, "categories") == category]
        cat_id = ObjectId(category) if ObjectId.is_valid(category) else category
        peers = peers or [p for p in everyone if _first(p, "category_ids") == cat_id]
        if len(peers) >= MIN_CATEGORY_SAMPLE:
            return peers, True
    return everyone, False


def peer_medians(live_db, product: Dict[str, Any]) -> Tuple[float, float, bool]:
    peers, in_category = _peers(live_db, product)
    return (median_of([image_count(p) for p in peers]),
            median_of([desc_words(p.get("description")) for p in peers]), in_category)


def has_size(product: Dict[str, Any], text: str) -> bool:
    dims, weight = product.get("dimensions_cm"), product.get("weight_g")
    if isinstance(dims, dict) and dims and dims != DEFAULT_DIMS:
        return True
    if weight and weight != DEFAULT_WEIGHT_G:
        return True
    return any(re.search(p, text, re.IGNORECASE) for p in SIZE_KEYWORDS)


def _row(key: str, state: str, sub: Optional[float], method: str, reason: str,
         evidence: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    counted, weight = sub is not None, constants.load()["weights"][key]
    return {"key": key, "label": LABELS[key], "weight": weight, "state": state,
            "points": round(weight * sub / 100, 1) if counted else 0.0,
            "sub_score": round(sub, 1) if counted else None,
            "method": method, "reason": reason, "evidence": evidence or {}}


def imperfect_count(images: List[Dict[str, Any]]) -> int:
    count = 0
    for img in images:
        if img.get("duplicate") or not img.get("issues"):
            continue
        ai = img.get("ai") or {}
        if ai.get("verdict") == "duplicate":
            continue
        if ai.get("verdict") == "mismatch" and ai.get("counted"):
            continue
        count += 1
    return count


def image_row(analysis: Dict[str, Any], median_images: float, in_category: bool = False) -> Dict[str, Any]:
    state, useful = analysis["state"], analysis["useful"]
    if state == "seller_missing":
        return _row("image", state, 0.0, "heuristic", "Chưa có ảnh")
    unanalyzed = analysis.get("unanalyzed", 0)
    images = analysis.get("images", [])
    imperfect = imperfect_count(images)
    evidence = {"useful": useful, "imperfect": imperfect, "unanalyzed": unanalyzed, "images": images,
                "siglip": analysis.get("method") == "ml_unvalidated"}
    if state == "technical_failure":
        return _row("image", state, None, "heuristic", "Không tải được ảnh, tạm không tính mục này", evidence)
    target = max(median_images, 1)
    if useful == 0 and imperfect > 0:
        reason = f"0/{len(images)} ảnh đạt chuẩn ({imperfect} ảnh lỗi chất lượng, tính điểm một phần)"
        sub = min(30.0, max(15.0, (0.35 * imperfect / target) * 100))
    else:
        reason = f"Có {useful} ảnh đạt"
        sub = min(1, useful / target) * 100
    if unanalyzed:
        reason += f" ({unanalyzed} ảnh chưa phân tích được, tạm tính theo đường dẫn)"
    evidence.update(target=target, median=median_images, in_category=in_category)
    return _row("image", "scored", sub, "heuristic", reason, evidence)


def description_row(product: Dict[str, Any], median_words: float, in_category: bool = False) -> Dict[str, Any]:
    raw = product.get("description")
    text = raw.strip() if isinstance(raw, str) else ""
    if not text:
        return _row("description", "seller_missing", 0.0, "rule", "Chưa có mô tả",
                    {"median_words": median_words, "in_category": in_category})
    checks = {
        "words": desc_words(text) >= median_words,
        "size": has_size(product, text),
        "material": has_material(product) and material_conflict(product) is None,
        "not_title": text.lower() != str(product.get("title") or "").strip().lower(),
    }
    passed = sum(checks[k] for k in DESC_INFO)
    evidence = {"checks": checks, "median_words": median_words, "in_category": in_category,
                "words": desc_words(text), "care": bool(CARE.search(text))}
    return _row("description", "scored", passed / len(DESC_INFO) * 100, "rule",
                f"Có {passed}/{len(DESC_INFO)} thông tin: kích thước, chất liệu, không chép tên", evidence)


TOP_OPP_TAGS = 5


def tags_row(
    approved: int,
    queries: List[Dict[str, Any]],
    method: str,
    opportunities: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    has_tag = 100.0 if approved >= 1 else 0.0
    top_opps = (opportunities or [])[:TOP_OPP_TAGS]

    if top_opps:
        weights = [max(1.0, float(o.get("keyword_score") or o.get("onsite_searches") or 1.0)) for o in top_opps]
        total_w = sum(weights)
        tagged_opps = sum(1 for o in top_opps if o.get("already_tagged"))
        covered_opps = sum(1 for o in top_opps if o.get("already_tagged") or o.get("covered"))
        achieved_w = sum(
            w * (1.0 if o.get("already_tagged") else 0.5 if o.get("covered") else 0.0)
            for o, w in zip(top_opps, weights)
        )
        share = achieved_w * 100.0 / total_w if total_w > 0 else None
        sub = 0.0 if approved == 0 else (has_tag if share is None else 0.5 * has_tag + 0.5 * share)
        if approved == 0:
            reason = f"Chưa gắn tag · Có {len(top_opps)} từ khóa cơ hội gợi ý"
        else:
            reason = f"{approved} tag · Đã gắn {tagged_opps}/{len(top_opps)} từ khóa cơ hội"
        return _row("tags", "scored", sub, method, reason, {
            "approved": approved,
            "coverage": None if share is None else round(share, 1),
            "matched_opportunities": tagged_opps,
            "covered_opportunities": covered_opps,
            "total_opportunities": len(top_opps),
        })

    total = sum(q["searches"] for q in queries)
    share = sum(q["searches"] for q in queries if q["covered"]) * 100 / total if total else None
    sub = has_tag if share is None else 0.5 * has_tag + 0.5 * share
    reason = f"{approved} tag" if approved else "Chưa gắn tag"
    return _row("tags", "scored", sub, method, reason,
                {"approved": approved, "coverage": None if share is None else round(share, 1)})


def review_row(n_good: int, n: int, p0: float, m: float) -> Dict[str, Any]:
    if n == 0:
        ev = {"good": 0, "total": 0, "p0": p0, "m": m}
        if p0 <= 0:
            return _row("review", "not_applicable", None, "rule", "Sàn chưa có đánh giá nào nên chưa tính mục này", ev)
        return _row("review", "scored", review_score(0, 0, p0, m), "rule",
                    f"Chưa có đánh giá, tạm tính bằng tỉ lệ đánh giá tốt chung của sàn ({p0 * 100:.0f}%)", ev)
    return _row("review", "scored", review_score(n_good, n, p0, m), "rule",
                f"{n_good}/{n} đánh giá tốt", {"good": n_good, "total": n, "p0": p0, "m": m})


def price_reason(pct: float, n: int, factor: float = 1.0) -> str:
    if pct < 0.5:
        text = f"Rẻ nhất trong {n} sản phẩm cùng loại"
    elif pct > 99.5:
        text = f"Đắt nhất trong {n} sản phẩm cùng loại"
    elif pct < 50:
        text = f"Rẻ hơn {100 - pct:.0f}% trong {n} sản phẩm cùng loại"
    else:
        text = f"Đắt hơn {pct:.0f}% trong {n} sản phẩm cùng loại"
    if factor != 1.0:
        text += ", đã quy đổi theo chất liệu"
    return text


def price_row(pos: Dict[str, Any], reasons=()) -> Dict[str, Any]:
    state = pos["state"]
    if state == "seller_missing":
        return _row("price", state, 0.0, "rule", "Chưa có giá bán")
    if state == "not_applicable":
        return _row("price", state, None, "rule", "Chưa đủ sản phẩm cùng loại để so giá", {"peers": pos["n"]})
    evidence = {k: pos[k] for k in ("pct", "n", "factor", "confidence", "p10", "p90")} | {"reasons": list(reasons)}
    return _row("price", "scored", price_sub(pos["pct"], reasons, pos["confidence"]), "rule",
                price_reason(pos["pct"], pos["n"], pos["factor"]), evidence)


REASONS = {
    "process": ("làm tay", "thủ công", "handmade", "chạm khắc", "chạm tay", "khắc tay", "đan tay", "thêu tay",
                "vẽ tay", "dệt tay", "nung thủ công"),
    "origin": ("làng nghề", "bát tràng", "vạn phúc", "chu đậu", "phù lãng", "bàu trúc", "kim bồng", "nghệ nhân",
               "xuất xứ"),
    "warranty": ("bảo hành", "chứng nhận", "kiểm định", "ocop"),
}
MEASURE = re.compile(r"\b\d+(?:[.,]\d+)?\s*(?:mm|cm|m|g|kg|ml|l)\b", re.IGNORECASE)


def _text(product: Dict[str, Any], duplicate: bool) -> str:
    parts = [product.get("title")] + ([] if duplicate else [product.get("description")])
    return " ".join(p for p in parts if isinstance(p, str))


def price_reasons(product: Dict[str, Any], duplicate: bool = False) -> List[str]:
    text = _text(product, duplicate)
    found = [k for k, terms in REASONS.items() if mentions(text, terms)]
    if has_size(product, "") or MEASURE.search(text):
        found.append("size")
    return found
