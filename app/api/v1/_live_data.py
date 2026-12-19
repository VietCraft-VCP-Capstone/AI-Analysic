import threading
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional

from bson import ObjectId

from app.api.v1._live import LOC_DON_THAT, LOC_SP_THAT, _so, db_live

GIO_VN = timezone(timedelta(hours=7))
DON_HOP_LE = {**LOC_DON_THAT, "order_status": {"$ne": "CANCELLED"}}


def _tien_don(don: Dict[str, Any]) -> int:
    fb = don.get("financial_breakdown") or {}
    for khoa in ("subtotal", "total", "grand_total"):
        v = _so(fb.get(khoa))
        if v and v > 0:
            return int(v)
    tong = 0.0
    for it in don.get("items") or []:
        gia = _so(it.get("retail_price")) or 0
        tong += gia * int(it.get("quantity") or 1)
    return int(tong)


def oid(x: Any) -> Optional[ObjectId]:
    try:
        return ObjectId(x)
    except Exception:
        return None


def ngay_vn(d: Any) -> Optional[str]:
    if not isinstance(d, datetime):
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(GIO_VN).date().isoformat()


def cac_ngay(so_ngay: int, den: Optional[str] = None) -> List[str]:
    cuoi = datetime.fromisoformat(den).date() if den else datetime.now(GIO_VN).date()
    return [(cuoi - timedelta(days=i)).isoformat() for i in range(so_ngay - 1, -1, -1)]


def bat_dau(ngay: str) -> datetime:
    return datetime.fromisoformat(ngay).replace(tzinfo=GIO_VN).astimezone(timezone.utc)


CATALOG_TTL = 300
_CATALOG: Dict[str, Any] = {"at": None, "rows": []}
_CATALOG_LOCK = threading.Lock()


def clear_catalog() -> None:
    with _CATALOG_LOCK:
        _CATALOG.update(at=None, rows=[])


def san_pham_that() -> List[Dict[str, Any]]:
    with _CATALOG_LOCK:
        now = time.monotonic()
        if _CATALOG["at"] is None or now - _CATALOG["at"] >= CATALOG_TTL:
            rows = list(db_live()["products"].find(
                LOC_SP_THAT, {"shop_id": 1, "title": 1, "categories": 1, "tags": 1,
                              "average_rating": 1, "rating_count": 1, "created_at": 1}))
            _CATALOG.update(at=now, rows=rows)
        return list(_CATALOG["rows"])


def dac_diem(ids: Iterable[str]) -> Dict[str, Dict[str, Any]]:
    docs = db_live()["products"].find(
        {"_id": {"$in": [oid(i) for i in ids]}},
        {"title": 1, "images": 1, "description": 1, "tags": 1, "materials": 1, "dimensions_cm": 1, "weight_g": 1})
    return {str(d["_id"]): d for d in docs}


def danh_muc(p: Dict[str, Any]) -> Optional[str]:
    return (p.get("categories") or [None])[0]


def su_kien(ids: Iterable[Any], tu: datetime) -> List[Dict[str, Any]]:
    return list(db_live()["product_events"].find(
        {"product_id": {"$in": [oid(i) for i in ids]}, "created_at": {"$gte": tu}},
        {"product_id": 1, "event_type": 1, "created_at": 1}))


def dem_su_kien(ids: Iterable[Any], tu: datetime) -> Dict[str, Dict[str, int]]:
    rows = db_live()["product_events"].aggregate([
        {"$match": {"product_id": {"$in": [oid(i) for i in ids]}, "created_at": {"$gte": tu}}},
        {"$group": {"_id": {"p": "$product_id", "t": "$event_type"}, "n": {"$sum": 1}}}])
    out: Dict[str, Dict[str, int]] = defaultdict(lambda: {"views": 0, "carts": 0})
    for r in rows:
        out[str(r["_id"]["p"])]["views" if r["_id"]["t"] == "view" else "carts"] += r["n"]
    return out


def dem_view_theo_ngay(ids: Iterable[Any], tu: datetime) -> Counter:
    rows = db_live()["product_events"].aggregate([
        {"$match": {"product_id": {"$in": [oid(i) for i in ids]}, "created_at": {"$gte": tu}, "event_type": "view"}},
        {"$group": {"_id": {"p": "$product_id",
                            "d": {"$dateToString": {"format": "%Y-%m-%d", "date": "$created_at", "timezone": "+07:00"}}},
                    "n": {"$sum": 1}}}])
    return Counter({(str(r["_id"]["p"]), r["_id"]["d"]): r["n"] for r in rows})


def dem_don(ids: Iterable[Any], tu: datetime) -> Dict[str, int]:
    oids = [oid(i) for i in ids]
    rows = db_live()["orders"].aggregate([
        {"$match": {**DON_HOP_LE, "created_at": {"$gte": tu}, "items.product_id": {"$in": oids}}},
        {"$unwind": "$items"},
        {"$match": {"items.product_id": {"$in": oids}}},
        {"$group": {"_id": {"o": "$_id", "p": "$items.product_id"}}},
        {"$group": {"_id": "$_id.p", "n": {"$sum": 1}}}])
    return {str(r["_id"]): r["n"] for r in rows}


def tong_pheu(ids: Iterable[Any], tu: datetime) -> Dict[str, Dict[str, float]]:
    ids = {str(i) for i in ids}
    events, orders = dem_su_kien(ids, tu), dem_don(ids, tu)
    return defaultdict(lambda: {"views": 0, "carts": 0, "orders": 0},
                       {i: {**events.get(i, {"views": 0, "carts": 0}), "orders": orders.get(i, 0)} for i in ids})


def don_hang(tu: datetime, shop_id: Any = None, da_tra_tien: bool = False, san_pham=None) -> List[Dict[str, Any]]:
    loc: Dict[str, Any] = {**DON_HOP_LE, "created_at": {"$gte": tu}}
    if san_pham is not None:
        loc["items.product_id"] = {"$in": [oid(i) for i in san_pham]}
    if shop_id is not None:
        loc["shop_id"] = oid(shop_id)
    if da_tra_tien:
        loc["payment_status"] = "PAID"
    return list(db_live()["orders"].find(
        loc, {"shop_id": 1, "items": 1, "created_at": 1, "financial_breakdown": 1}))


def _dong_hang(don: Dict[str, Any], ids: set) -> List[Dict[str, Any]]:
    return [it for it in don.get("items") or [] if str(it.get("product_id")) in ids]




def chuoi_ngay(ids: Iterable[Any], ngay: List[str]) -> Dict[str, Dict[str, int]]:
    ids = {str(i) for i in ids}
    ra = {d: {"views": 0, "carts": 0, "orders": 0, "revenue_vnd": 0} for d in ngay}
    tu = bat_dau(ngay[0])
    for e in su_kien(ids, tu):
        d = ngay_vn(e.get("created_at"))
        if d in ra:
            ra[d]["views" if e["event_type"] == "view" else "carts"] += 1
    for don in don_hang(tu, san_pham=ids):
        dong, d = _dong_hang(don, ids), ngay_vn(don.get("created_at"))
        if dong and d in ra:
            ra[d]["orders"] += 1
            ra[d]["revenue_vnd"] += int(sum((_so(it.get("retail_price")) or 0) * int(it.get("quantity") or 1)
                                            for it in dong))
    return ra


def doanh_thu_ngay(shop_id: str, so_ngay_toi_da: int = 540):
    hom_qua = (datetime.now(GIO_VN).date() - timedelta(days=1)).isoformat()
    tien: Dict[str, int] = defaultdict(int)
    for d in don_hang(bat_dau(cac_ngay(so_ngay_toi_da, hom_qua)[0]), shop_id, da_tra_tien=True):
        ngay = ngay_vn(d.get("created_at"))
        if ngay and ngay <= hom_qua:
            tien[ngay] += _tien_don(d)
    if not tien:
        return [], []
    so_ngay = (datetime.fromisoformat(hom_qua) - datetime.fromisoformat(min(tien))).days + 1
    ngay = cac_ngay(so_ngay, hom_qua)
    return ngay, [float(tien.get(n, 0)) for n in ngay]
