import math
import statistics

from app.core.f28.diagnosis import num_vi
from app.core.f29.constants import desc_words
from app.core.f29.score.factors import has_size, image_count
from app.core.f29.score.scoring import allowed_tags

TOP_SHARE = 0.25
MIN_TOP = 5
MIN_GAP = 2
MIN_RATIO = 1.5
MIN_SIZE_GAP = 0.25
EPS = 1e-9
NUMERIC = {"images": "ảnh", "words": "từ mô tả", "tags": "tag"}
BY_RATIO = {"words"}
PREFIX = "Nhóm bán chạy trong {scope} có trung vị"


def features(p: dict) -> dict:
    desc = str(p.get("description") or "")
    return {"images": image_count(p), "words": desc_words(desc), "has_size": has_size(p, desc),
            "tags": len(allowed_tags(p))}


def split(peers: dict, funnel: dict, min_views: int) -> tuple[list[dict], list[dict]]:
    rows = [(funnel[k]["carts"] / funnel[k]["views"], features(p)) for k, p in peers.items()
            if k in funnel and funnel[k]["views"] >= min_views]
    rows.sort(key=lambda r: -r[0])
    n_top = math.ceil(len(rows) * TOP_SHARE)
    if n_top < MIN_TOP:
        return [], []
    return [f for _, f in rows[:n_top]], [f for _, f in rows[n_top:]]


def _median(rows: list[dict], key: str) -> float:
    return statistics.median(r[key] for r in rows)


def _ahead(key: str, top: float, other: float) -> bool:
    if key in BY_RATIO:
        return top > other and top >= MIN_RATIO * other
    return top - other >= MIN_GAP


def _share(rows: list[dict]) -> float:
    return sum(r["has_size"] for r in rows) / len(rows)


def differences(me: dict, top: list[dict], rest: list[dict], scope: str = "hàng cùng loại") -> list[dict]:
    out = []
    for key, unit in NUMERIC.items():
        t = _median(top, key)
        if _ahead(key, t, _median(rest, key)) and _ahead(key, t, me[key]):
            out.append({"key": key, "mine": me[key], "top_median": t,
                        "text": f"{PREFIX.format(scope=scope)} {num_vi(t)} {unit}, bạn có {me[key]}"})
    share = _share(top)
    if share - _share(rest) >= MIN_SIZE_GAP - EPS and not me["has_size"]:
        out.append({"key": "has_size", "mine": False, "top_median": round(share * 100),
                    "text": f"{round(share * 100)}% nhóm bán chạy có ghi kích thước, bạn chưa có"})
    return out
