import json
from functools import cache

from app.core.f29.checks.category import LABELS, TRAINED, VC_NAME, is_trained, label, members
from app.core.f29.paths import MODELS as MODELS_DIR

SOURCES = {
    "b1_type/v1": ("Loại sản phẩm", "Huấn luyện trên {n} sản phẩm Tiki và Amazon Handmade"),
    "b2_material/v1": ("Chất liệu", "Huấn luyện trên {n} sản phẩm Tiki"),
    "i_dupes/v1": ("Ảnh trùng lặp", "Kiểm chứng trên {n} ảnh sao chép từ VietCraft"),
    "image_match/v1": ("Ảnh khớp với tên", "Hiệu chỉnh trên {n} sản phẩm Tiki có ảnh và tên"),
}
NO_IMAGE = "Chưa đọc được ảnh nên chưa có kết quả"
NO_PHOTO = "Sản phẩm chưa có ảnh nên chưa kiểm mục này"
ERROR = "Chưa kiểm được do lỗi hệ thống, hệ thống sẽ tự thử lại"
NOT_CHECKED = "Danh mục của sản phẩm này không cần kiểm loại hàng"
NA_SHORT = "Chưa áp dụng"
NO_IMAGE_SHORT = "Chưa đọc được ảnh"
ERROR_SHORT = "Lỗi, sẽ thử lại"
MATCH_SCOPE = ("Nhóm hàng này nằm ngoài phạm vi AI đã học (thời trang, đồ gia dụng, thể thao), "
               "nên AI chưa kiểm mục này")


def _num(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def _pct(x: float, digits: int = 0) -> str:
    return f"{x * 100:.{digits}f}".replace(".", ",")


def _facts(name: str, m: dict) -> tuple[int, str]:
    if name == "b1_type/v1":
        r = m["reject"]["test"]
        return sum(m["rows"].values()), (f"Đúng {_pct(r['acc_answered'])}% khi đưa kết luận, "
                                         f"bỏ qua {_pct(r['rate'])}% trường hợp không đủ chắc chắn")
    if name == "b2_material/v1":
        t = m["test"]["A"]
        return sum(m["rows"].values()), (f"Điểm F1 {_pct(t['model']['macro_f1'])}%, cách dò từ khoá chỉ đạt "
                                         f"{_pct(t['baseline_current']['macro_f1'])}%")
    if name == "image_match/v1":
        t = m["test"]["other_group"]
        note = "" if m["mode"] == "live" else (f", cao hơn mức cho phép {_pct(m['gate']['false_alarm_max'])}% "
                                               "nên hiện chỉ là gợi ý")
        return m["rows"]["total"], (f"Phát hiện {_pct(t['catch'], 1)}% ảnh sai loại hàng, "
                                    f"báo nhầm {_pct(t['false_alarm'], 1)}%{note}")
    return m["n_B_copies"], f"Tỉ lệ báo nhầm {_pct(m['fpr_warn_B'], 2)}%"


@cache
def models() -> dict:
    out = {}
    for name, (title, basis) in SOURCES.items():
        path = MODELS_DIR / name / "metrics.json"
        if path.exists():
            n, metric = _facts(name, json.loads(path.read_text("utf-8")))
            out[name] = {"title": title, "trained_on": basis.format(n=_num(n)), "metric": metric}
    return out


def type_name(code: str | None) -> str:
    return VC_NAME.get(code or "", label(code))


def material_name(cls: str) -> str:
    return LABELS["materials"].get(cls, cls.replace("_", " "))


def learned() -> str:
    return ", ".join(sorted({label(t) for t in TRAINED}))


def not_learned(code: str | None) -> str:
    return f"AI chưa được học nhận diện {type_name(code)} nên chưa kiểm tra mục này. AI mới học: {learned()}"


def _check(checks: list, cid: str):
    return next((c for c in checks if c.get("id") == cid and c.get("mode") != "shadow"), None)


def _error(checks: list, name: str) -> bool:
    return any(c.get("id") in (f"{name}:error", "checks:error") for c in checks)


def _b1(checks: list, image: dict):
    if _error(checks, "describe"):
        return ERROR, ERROR_SHORT, "na", None
    c = _check(checks, "description_category:top3")
    if c is None:
        return NOT_CHECKED, NA_SHORT, "na", None
    ev = c.get("evidence") or {}
    if c["severity"] == "na":
        if "top3" not in ev and ev.get("category"):
            return (f"Danh mục {ev['category']} chưa được quy đổi sang loại hàng nên chưa kiểm được",
                    NA_SHORT, "na", None)
        return NO_IMAGE, NO_IMAGE_SHORT, "na", None
    if not is_trained(ev.get("declared")):
        return not_learned(ev.get("declared")), NA_SHORT, "na", None
    code, p = ev["top3"][0]
    seen, declared = type_name(code), ev.get("category") or type_name(ev["declared"])
    if c["severity"] == "pass" and code in members(ev["declared"]):
        return f"Ảnh và tên phù hợp với danh mục {declared}", seen, "pass", p
    if c["severity"] == "pass":
        return (f"Sản phẩm gần với {seen} nhất, danh mục {declared} vẫn nằm trong các khả năng AI đưa ra",
                f"Gần với {seen}", "info", None)
    return (f"Ảnh và tên giống {seen} hơn danh mục đang chọn ({declared}). "
            "Nên kiểm tra lại danh mục"), f"Giống {seen} hơn", c["severity"], p


def _b2(checks: list, image: dict):
    if _error(checks, "describe"):
        return ERROR, ERROR_SHORT, "na", None
    conflict = _check(checks, "description_material:conflict")
    if conflict and conflict["severity"] == "warn":
        return conflict["action"], "Chất liệu không khớp", "warn", None
    c = _check(checks, "description_material:missing")
    if c is None:
        return None
    if c["severity"] == "pass":
        return "Tên hoặc mô tả đã ghi chất liệu", "Đã ghi", "pass", None
    suggest = (c.get("evidence") or {}).get("suggest") or []
    if not suggest:
        return "Tên và mô tả chưa ghi chất liệu, mục Mô tả đang thiếu tiêu chí này", "Chưa ghi", "info", None
    found = " hoặc ".join(f"{material_name(k)} ({_pct(p)}%)" for k, p in suggest[:2])
    return (f"Tên và mô tả chưa ghi chất liệu. Theo tên và mô tả, có thể là {found}",
            f"Có thể là {material_name(suggest[0][0])}", "info", suggest[0][1])


def _flagged(checks: list, prefix: str) -> str:
    idx = sorted(int(c["id"].split(":")[1]) + 1 for c in checks
                 if str(c.get("id", "")).startswith(prefix) and c["id"][len(prefix):].isdigit()
                 and c["severity"] == "warn" and c.get("mode") != "shadow")
    return ", ".join(map(str, idx))


def _image_checked(checks: list) -> int:
    return sum(1 for c in checks if str(c.get("id", "")).startswith("image_match:")
               and c["id"].split(":")[1].isdigit() and c["severity"] != "na")


def _dupes(checks: list, image: dict):
    if _error(checks, "duplicates"):
        return ERROR, ERROR_SHORT, "na", None
    if image.get("state") == "seller_missing":
        return NO_PHOTO, NA_SHORT, "na", None
    idx = _flagged(checks, "duplicate_same_shop:")
    if idx:
        return (f"Ảnh {idx} đã dùng cho sản phẩm khác của shop nên không được tính điểm",
                f"Ảnh {idx} bị trùng", "warn", None)
    if image.get("state") != "scored":
        return NO_IMAGE, NO_IMAGE_SHORT, "na", None
    return "Không ảnh nào trùng với sản phẩm khác trong shop", "Không có", "pass", None


def _match(checks: list, image: dict):
    if _error(checks, "image_match"):
        return ERROR, ERROR_SHORT, "na", None
    if image.get("state") == "seller_missing":
        return NO_PHOTO, NA_SHORT, "na", None
    if _check(checks, "image_match:scope"):
        return MATCH_SCOPE, NA_SHORT, "na", None
    checked = _image_checked(checks)
    if not checked:
        return NO_IMAGE, NO_IMAGE_SHORT, "na", None
    idx = _flagged(checks, "image_match:")
    if idx:
        return f"Ảnh {idx} có thể không đúng sản phẩm trong tên", f"Ảnh {idx} có thể sai", "warn", None
    total = len((image.get("evidence") or {}).get("images") or [])
    if total and checked < total:
        return f"Đã kiểm {checked}/{total} ảnh, các ảnh đã kiểm đều phù hợp với tên", "Khớp phần đã kiểm", "pass", None
    return "Tất cả ảnh đều phù hợp với tên sản phẩm", "Tất cả khớp", "pass", None


READERS = (("b1_type/v1", _b1), ("b2_material/v1", _b2), ("i_dupes/v1", _dupes),
           ("image_match/v1", _match))


def build(checks: list, factors: list) -> list[dict]:
    image = next((f for f in factors if f.get("key") == "image"), {})
    out = []
    for name, read in READERS:
        found = read(checks, image) if name in models() else None
        if found:
            finding, short, status, confidence = found
            out.append({"model": name, **models()[name], "finding": finding, "short": short,
                        "status": status, "confidence": confidence})
    return out
