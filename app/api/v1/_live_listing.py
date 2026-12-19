import os
import statistics
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Dict

from app.api.v1._live import LOC_SP_THAT, db_live
from app.api.v1._live_data import (
    bat_dau, cac_ngay, chuoi_ngay, dac_diem, danh_muc, dem_view_theo_ngay, oid, san_pham_that, tong_pheu,
)
from app.api.v1._template import build_meta, forbidden, insufficient, insufficient_with, not_found
from app.core.build_marts import _phan_tram, chi_so_pheu
from app.core.f28.comparison import nearby_ids, pick_peers
from app.core.f28.diagnosis import diagnose, tips
from app.core.f28.market import assess, below_threshold, capped
from app.core.f28.peer_profile import differences, features, split
from app.core.f29.score.price import group_of

CUA_SO_PHEU = 30
CHE_DO_SU_KIEN = os.getenv("F28_EVENT_MODE", "seed_demo")


def tuoi_ngay(p: Dict[str, Any]) -> int:
    tao = p.get("created_at")
    if not isinstance(tao, datetime):
        return 10_000
    tao = tao if tao.tzinfo else tao.replace(tzinfo=timezone.utc)
    return max(0, (datetime.now(timezone.utc) - tao).days)


def san_pham_cua_shop(pid: str, shop_id: str) -> Dict[str, Any]:
    p = db_live()["products"].find_one({"_id": oid(pid), **LOC_SP_THAT},
                                       {"shop_id": 1, "title": 1, "categories": 1, "created_at": 1})
    if p is None:
        not_found("listing")
    if str(p.get("shop_id")) != shop_id:
        forbidden()
    return p


def _meta(pid: str, n: int, unlock=None):
    return build_meta(model_version="live-read-1.0", scope="listing", scope_id=pid,
                      database="vietcraft", collection="product_events", mode="live",
                      attributed_to_live_shop=True, sample_size=n,
                      confidence="high" if n >= 100 else "medium" if n >= 30 else "low", unlock=unlock)


def comparison(p: Dict[str, Any], pid: str):
    tu = bat_dau(cac_ngay(CUA_SO_PHEU)[0])
    everyone = [q for q in san_pham_that() if str(q["_id"]) != pid]
    tong = tong_pheu(nearby_ids(p, everyone) | {pid}, tu)
    level, chosen = pick_peers(p, everyone, tong)
    if level == "all":
        tong = tong_pheu({str(q["_id"]) for q in everyone} | {pid}, tu)
    return level, chosen, tong


def timeseries_live(pid: str, shop_id: str, so_ngay: int):
    p = san_pham_cua_shop(pid, shop_id)
    ngay = cac_ngay(so_ngay)
    theo_ngay = chuoi_ngay([pid], ngay)
    chuoi = [{"date": d, **theo_ngay[d]} for d in ngay]
    meta = _meta(pid, sum(c["views"] for c in chuoi))
    if not any(c["views"] or c["orders"] for c in chuoi):
        return insufficient(f"Sản phẩm chưa có lượt xem hay đơn nào trong {so_ngay} ngày qua.", meta)

    level, chosen, _ = comparison(p, pid)
    ban = [str(q["_id"]) for q in chosen]
    dem = dem_view_theo_ngay(ban, bat_dau(ngay[0]))
    ban = [b for b in ban if any(dem[(b, d)] for d in ngay)]
    trung_vi = [{"date": d, "views": round(statistics.median(dem[(b, d)] for b in ban), 1)}
                for d in ngay] if ban else []
    return {"title": p.get("title"), "category_id": danh_muc(p), "from": ngay[0], "to": ngay[-1],
            "series": chuoi, "category_median": trung_vi, "scope_level": level,
            "scope_label": scope_label(level, p)}, meta


def _peer_diffs(pid: str, cung: Dict[str, Any], tong: Dict[str, Any], market: Dict[str, Any]):
    if market["state"] != "low_conversion" or market["weak_step"] != "view_to_cart":
        return [], 0
    ids = [q for q in cung if tong[q]["views"] >= market["min_views"]]
    docs = dac_diem([pid, *ids])
    top, rest = split({q: docs[q] for q in ids if q in docs}, tong, market["min_views"])
    if not top or pid not in docs:
        return [], 0
    return differences(features(docs[pid]), top, rest, market["scope_label"]), len(top)


def health_later(health_of, pid: str) -> Future:
    pool = ThreadPoolExecutor(max_workers=1)
    future = pool.submit(health_of, pid)
    pool.shutdown(wait=False)
    return future


def health_now(future: Future):
    try:
        return future.result()
    except Exception as e:
        print(f"[f28] health {type(e).__name__}: {e}", flush=True)
        return None


GROUP_LABEL = {"fashion": "Thời trang", "sport": "Thể thao", "bags": "Túi xách", "shoes": "Giày dép",
               "accessories": "Phụ kiện", "home": "Nhà cửa"}


def scope_label(level: str, product: Dict[str, Any]) -> str:
    if level == "category":
        return f"danh mục {danh_muc(product)}" if danh_muc(product) else "nhóm so sánh"
    if level == "group":
        return f"nhóm {GROUP_LABEL.get(group_of(danh_muc(product)), 'hàng cùng loại')}"
    return "toàn sàn"


def _pheu(r: Dict[str, Any], moc) -> Dict[str, Any]:
    carts, orders = capped(r["views"], r["carts"], r["orders"])
    return {**chi_so_pheu(r["views"], carts, orders, moc), "cart_to_order_pct": _phan_tram(min(r["orders"], carts), carts)}


def conversion_live(pid: str, shop_id: str, health_of=lambda pid: None):
    p = san_pham_cua_shop(pid, shop_id)
    health = health_later(health_of, pid)
    ngay = cac_ngay(CUA_SO_PHEU)
    level, chosen, tong = comparison(p, pid)
    cung = {str(q["_id"]): q for q in chosen}
    r = tong[pid]
    peers = [{**tong[q], "age_days": tuoi_ngay(cung[q])} for q in cung]
    market = {**assess({**r, "age_days": tuoi_ngay(p)}, peers, CUA_SO_PHEU),
              "scope_level": level, "scope_label": scope_label(level, p)}
    moc = _phan_tram(market["category"]["v2o"] or 0, 1) if market["category"]["v2o"] is not None else None
    meta = _meta(pid, int(r["views"]), {"requirement": f"lượt xem/listing, {CUA_SO_PHEU} ngày",
                                         "unit": "lượt xem", "current": int(r["views"]),
                                         "target": market["min_views"]})
    diffs, top_n = _peer_diffs(pid, cung, tong, market)
    diagnosis = diagnose(market, health_now(health), diffs)
    payload = {
        "mode": CHE_DO_SU_KIEN,
        "market": market,
        "diagnosis": diagnosis,
        "listing_id": pid,
        "title": p.get("title"),
        "funnel": {"views": int(r["views"]), "carts": int(r["carts"]), "orders": int(r["orders"])},
        **_pheu(r, moc),
        "tips": tips(market, diagnosis, top_n),
        "weakest_step": market["weak_step"],
        "category_id": danh_muc(p),
        "window": {"from": ngay[0], "to": ngay[-1]},
    }
    if below_threshold(market):
        views = int(r["views"])
        return insufficient_with(payload, f"Sản phẩm có {views} lượt xem trong {CUA_SO_PHEU} ngày, "
                                          f"cần khoảng {market['min_views']} để kết luận", meta)
    return payload, meta
