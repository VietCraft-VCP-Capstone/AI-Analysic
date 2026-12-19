from typing import Any, Dict, List, Optional

from app.core.f29.score import scoring
from app.core.f29.constants import EFFORT
from app.core.f29.constants import review_score
from app.core.f29.score.price import group_of
from app.core.f29.score.tags_gain import projected_gain, suggested
from app.core.vn_format import num_vi


def make(kind: str, key: str, field: str, title: str, why: str, action: str, effort_key: str,
         gain: float, method: str, evidence: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    return {"id": f"{kind}:{key}", "kind": kind, "title": title, "why": why, "action": action,
            "field": field, "effort": EFFORT[effort_key], "gain_points": round(gain, 1),
            "method": method, "evidence": evidence or {}}


def factor(result: Dict[str, Any], key: str) -> Dict[str, Any]:
    return next(f for f in result["factors"] if f["key"] == key)


def num(value: float) -> str:
    return f"{value:,.0f}".replace(",", ".")


def scope(category: Optional[str], level: str) -> str:
    if level == "category" and category:
        return f"danh mục {category}"
    return "nhóm hàng" if level == "group" else "toàn sàn"


def _empty(desc: Dict[str, Any], category: Optional[str]) -> List[Dict[str, Any]]:
    ev = desc["evidence"]
    where = scope(category, ev["level"])
    why = (f"Chưa có mô tả, mặt bằng {where} là {num_vi(ev['median_words'])} từ. "
           "Mô tả đủ dài sẽ được cộng điểm")
    return [make("info", "empty", "description", "Chưa có mô tả", why,
                 "Viết mô tả đủ dài, có kích thước và chất liệu, không chép lại tên", "description",
                 scoring.gain(desc, ev["median_words"]), "rule", {"median_words": ev["median_words"]})]


def care_title(category: Optional[str]) -> str:
    if group_of(category) in ("fashion", "sport"):
        return "Thiếu hướng dẫn giặt và bảo quản"
    return "Thiếu hướng dẫn bảo quản"


def _share_why(ev: Dict[str, Any], key: str, label: str, where: str, fallback: str) -> str:
    return f"{ev[key]:.0f}% sản phẩm {where} có ghi {label}" if key in ev else fallback


def _share_evidence(ev: Dict[str, Any], key: str) -> Optional[Dict[str, Any]]:
    if key not in ev:
        return None
    return {"current_value": False, "target": ev[key], "unit": "share", "basis_n": ev.get("n_peers"), "level": ev.get("level", "all")}


def description_recs(desc: Dict[str, Any], blockers: List[Dict[str, str]],
                     category: Optional[str]) -> List[Dict[str, Any]]:
    if desc["state"] == "seller_missing":
        return _empty(desc, category)
    if desc["state"] != "scored":
        return []
    ev = desc["evidence"]
    checks = ev["checks"]
    where = scope(category, ev["level"])
    info = desc["weight"] * 50 / len(scoring.DESC_INFO) / 100
    recs = []
    if not checks["words"]:
        recs.append(make("info", "words", "description", "Mô tả quá ngắn",
                         f"Mô tả có {ev['words']} từ, mặt bằng {where} là {num_vi(ev['median_words'])} từ"
                         + (f" (so với {ev['n_peers']} sản phẩm)" if ev.get("n_peers") else ""),
                         "Viết thêm mô tả: chất liệu, công dụng, cách dùng", "description",
                         scoring.gain(desc, ev["median_words"]), "rule",
                         {"current_value": ev["words"], "target": ev["median_words"], "unit": "từ", "level": ev["level"]}))
    if not checks["not_title"]:
        recs.append(make("info", "not_title", "description", "Mô tả trùng tên",
                         "Mô tả đang giống hệt tên sản phẩm", "Viết mô tả riêng, không lặp lại tên sản phẩm",
                         "description", info, "rule"))
    if not checks["size"]:
        recs.append(make("info", "size", "description", "Thiếu kích thước thật",
                         _share_why(ev, "size_share", "kích thước", where,
                                    "Tên và mô tả chưa có kích thước, số đo hoặc bảng size"),
                         "Ghi kích thước (cm), số đo hoặc bảng size vào mô tả", "description", info, "rule",
                         _share_evidence(ev, "size_share")))
    if not checks["material"] and not any(b["field"] == "materials" for b in blockers):
        recs.append(make("info", "material", "description", "Thiếu chất liệu",
                         _share_why(ev, "material_share", "chất liệu", where, "Tên và mô tả chưa ghi chất liệu"),
                         "Ghi rõ chất liệu (ví dụ: cotton, len, gốm…) vào mô tả. Ô Chất liệu trong form không hiện cho khách",
                         "material", info, "rule", _share_evidence(ev, "material_share")))
    if not ev["care"]:
        recs.append(make("info", "care", "description", care_title(category),
                         "Mô tả chưa có hướng dẫn bảo quản",
                         "Ghi cách bảo quản, vệ sinh sản phẩm", "description", 0.0, "heuristic"))
    return recs


ISSUE_LABEL = {"blurry": "mờ", "too_dark": "tối", "too_bright": "quá sáng", "low_resolution": "độ phân giải thấp"}


def _parts(img: Dict[str, Any]) -> List[str]:
    ai = img.get("ai") or {}
    parts = ["trùng"] if img["duplicate"] else []
    parts += ["trùng ảnh sản phẩm khác của shop"] if ai.get("verdict") == "duplicate" and ai.get("counted") else []
    parts += [ISSUE_LABEL.get(code, code) for code in img.get("issues") or []]
    return parts


def _per_image(image: Dict[str, Any]) -> List[Dict[str, Any]]:
    ev = image["evidence"]
    bad = [(i, _parts(img), img) for i, img in enumerate(ev["images"], 1) if _parts(img)]
    if not bad:
        return []
    nums = ", ".join(str(i) for i, _, _ in bad)
    why = "; ".join(f"Ảnh số {i}: {', '.join(parts)}" for i, parts, _ in bad)
    return [make("image", "replace", "images", f"{len(bad)} ảnh cần thay hoặc kiểm tra", why,
                 f"Thay hoặc chụp lại ảnh số {nums}", "images", scoring.gain(image, ev["useful"] + 1),
                 "heuristic", {"index": [i for i, _, _ in bad], "issues": [img["issues"] for _, _, img in bad]})]


def _coverage(image: Dict[str, Any], category: Optional[str] = None) -> Dict[str, Any]:
    ev = image["evidence"]
    why = f"Bạn có {ev['useful']} ảnh đạt. Thêm ảnh chụp góc khác sẽ tăng điểm Ảnh"
    if ev.get("n_peers"):
        where = scope(category, ev["level"])
        why = (f"Bạn có {ev['useful']} ảnh đạt, trung vị {where} là {num_vi(ev['median'])} "
               f"(so với {ev['n_peers']} sản phẩm)")
    return make("image", "coverage", "images", "Thêm ảnh khác góc", why,
                "Chụp thêm ảnh khác góc của sản phẩm", "images", scoring.gain(image, ev["useful"] + 1), "heuristic",
                {"useful": ev["useful"], "median": ev["median"], "current_value": ev["useful"],
                 "target": ev["median"], "unit": "ảnh", "basis_n": ev.get("n_peers"), "level": ev.get("level", "all")})


def image_recs(image: Dict[str, Any], category: Optional[str] = None) -> List[Dict[str, Any]]:
    if image["state"] != "scored":
        return []
    recs = _per_image(image)
    if scoring.gain(image, image["evidence"]["useful"] + 1) >= 0.1:
        recs.append(_coverage(image, category))
    return recs


def review_recs(review: Dict[str, Any]) -> List[Dict[str, Any]]:
    ev = review["evidence"]
    if review["state"] == "not_applicable" and ev.get("total") == 0:
        return [make("info", "review", "review", "Thêm đánh giá tốt", "Chưa có đánh giá nào",
                     "Mời khách đã mua để lại đánh giá", "review", 0.0, "rule")]
    if review["state"] != "scored" or review["points"] >= review["weight"]:
        return []
    why = (f"Có {ev['good']}/{ev['total']} đánh giá tốt" if ev["total"] else "Chưa có đánh giá nào") + \
        ", mỗi đánh giá tốt thêm sẽ nâng điểm"
    gain = scoring.gain(review, review_score(ev["good"] + 1, ev["total"] + 1, ev["p0"], ev["m"]))
    if ev["total"] and gain < 0.1:
        return []
    return [make("info", "review", "review", "Thêm đánh giá tốt", why,
                 "Mời khách đã mua để lại đánh giá", "review", gain, "rule")]


def tag_recs(
    tags: Dict[str, Any],
    queries: List[Dict[str, Any]],
    opportunities: Optional[List[Dict[str, Any]]] = None,
    category: Optional[str] = None,
) -> List[Dict[str, Any]]:
    ev = tags["evidence"]
    remaining_gain = projected_gain(tags, opportunities)
    uncovered = [o for o in (opportunities or []) if not o.get("already_tagged")]
    median = ev.get("median_tags")
    tail = f" — trung vị {scope(category, ev.get('level', 'all'))} {num_vi(median)} tag" if median is not None else ""
    measure = {"current_value": ev["approved"], "target": median, "unit": "tag", "basis_n": ev.get("n_peers"),
               "level": ev.get("level", "all")}

    if not ev["approved"]:
        why = "Chưa gắn tag" + tail
        if uncovered:
            top_names = ", ".join(f'«{t}»' for t in suggested(uncovered))
            action = f"Gắn thẻ từ khóa cơ hội phù hợp với sản phẩm: {top_names}"
        else:
            action = "Gắn ít nhất 1 tag đúng với sản phẩm"
        return [make("info", "tags", "tags", "Gắn thẻ tag từ khóa cơ hội", why, action, "tags", remaining_gain, tags["method"],
                     {**measure, "suggested_tags": [o["tag"] for o in uncovered[:5]]})]

    if uncovered and remaining_gain >= 0.1:
        top_preview = ", ".join(
            f'«{o["tag"]}»' + (f' ({o["keyword_score"]}đ)' if o.get("keyword_score") is not None else "")
            for o in uncovered[:3]
        )
        why = f"Có {ev['approved']} tag; còn {len(uncovered)} từ khóa cơ hội chưa gắn: {top_preview}{tail}"
        action = "Bấm «Gắn thẻ» ở bảng Từ khóa & Thẻ Tag bên dưới cho các từ khóa đúng với sản phẩm"
        return [make("info", "tags", "tags", "Gắn thêm thẻ tag cơ hội", why, action, "tags",
                     remaining_gain, tags["method"], {**measure, "suggested_tags": [o["tag"] for o in uncovered[:5]]})]

    if remaining_gain >= 0.1 and not opportunities:
        why = f"Có {ev['approved']} tag, thêm tag đúng sản phẩm sẽ tăng điểm{tail}"
        action = "Chọn thêm tag có sẵn của sàn đúng với sản phẩm"
        return [make("info", "tags", "tags", "Thêm tag", why, action, "tags", remaining_gain, tags["method"], measure)]

    return []


TOP = 3
CAVEAT = "Chỉ thêm từ đúng với sản phẩm của bạn, thêm sai thì khách vào xem rồi thoát ra"


def _list(rows: List[Dict[str, Any]]) -> str:
    return ", ".join(f'"{r["query"]}" ({r["searches"]} lần)' for r in rows)


def search_recs(tags: Dict[str, Any], queries: List[Dict[str, Any]], zero_result: List[Dict[str, Any]],
                category: Optional[str]) -> List[Dict[str, Any]]:
    recs = []
    missing = [q for q in queries if not q["covered"]][:TOP]
    if missing:
        why = f"30 ngày qua khách hay tìm trong danh mục {category}: {_list(missing)}. Tên và tag của bạn chưa có các từ này"
        recs.append(make("search", "missing", "tags", "Thêm từ khách đang tìm", why, CAVEAT, "tags", 0.0,
                         tags["method"], {"queries": missing}))
    seen = {q["query"] for q in queries}
    zero = [z for z in zero_result if z["query"] not in seen][:TOP]
    if zero:
        why = f"30 ngày qua khách tìm {_list(zero)} nhưng sàn không có sản phẩm nào khớp"
        recs.append(make("search", "zero", "tags", "Từ khách tìm không ra kết quả", why, CAVEAT, "tags", 0.0, "rule",
                         {"queries": zero}))
    return recs
