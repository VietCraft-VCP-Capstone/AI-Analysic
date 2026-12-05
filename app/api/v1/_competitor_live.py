import re
import sys
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median
from typing import Any, Dict, Iterable, List, Optional, Tuple

ROOT_DIR = Path(__file__).resolve().parents[3]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from bson import ObjectId

from app.api.v1 import _live
from app.api.v1._materials import chuan_hoa, tap_chuan
from app.api.v1._competitor_ai import NGUONG_GIONG, diem_de_doa, may_giong, tang_dot_bien, thu_tu_de_doa
from app.api.v1._live import LOC_DON_THAT, LOC_SP_THAT, _so, la_shop_live
from app.api.v1._mart import db
from app.api.v1._template import build_meta, mart_not_ready, meta_from_record, not_found, ok
from app.config import settings
from app.core.f29.constants import K_BAYESIAN_SHRINKAGE

MART = "mart_competitor"
MODEL = "competitor-live-1.0"
CUA_SO_BAN_NGAY = 90
CUA_SO_MOI_NGAY = 7
K_CO_NGOT = K_BAYESIAN_SHRINKAGE   # = F29; Olist: K 20–100 sai như nhau, sao thô (K = 0) sai hơn 66%
DA_GIAO = "DELIVERED"
DANG_BAN = {"status": "PUBLISHED", "is_hidden": {"$ne": True}}   # = PUBLIC_QUERY của BE
SO_CANH_BAO_TOI_DA = 50
GIO_VN = timedelta(hours=7)
CUA_SO_CHAT_NGAY = 90
TOI_THIEU_LUOT_HOI = 6                 # khoảng tin cậy 95% của trung vị cần ≥ 6 mẫu (1 − 2·0,5⁶ = 96,9%; 5 mẫu chỉ 93,75%)
CHO_QUA_HAN = timedelta(hours=24)      # mốc 24 giờ như Contact Response Time của Amazon; chưa quá mốc thì chưa tính là bỏ lỡ


def db_live():
    return _live.db_live()      # gọi qua module để test vá `_live.db_live` thì F32–F36 cũng đọc DB giả


def _bay_gio() -> datetime:
    return datetime.now(timezone.utc)


def _ma(x: Any) -> Optional[str]:
    return str(x) if x is not None else None


def _utc(x: Any) -> Optional[datetime]:
    """datetime / chuỗi ISO -> datetime UTC (pymongo trả datetime không kèm múi giờ)."""
    if isinstance(x, str):
        try:
            x = datetime.fromisoformat(x.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(x, datetime):
        return None
    return (x if x.tzinfo else x.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def _iso(x: Any) -> Optional[str]:
    d = _utc(x)
    return d.replace(microsecond=0).isoformat().replace("+00:00", "Z") if d else None


def lam_slug(chu: Any) -> str:
    """'Áo cặp đôi' -> 'ao-cap-doi', dùng khi sản phẩm có tên tag/danh mục mà thiếu id."""
    s = unicodedata.normalize("NFD", str(chu or "").lower().replace("đ", "d"))
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def _danh_muc(ma_dm: Optional[str], theo_ma: Dict[str, dict]) -> Tuple[Optional[dict], Optional[dict]]:
    """(cấp 1, lá) của một danh mục. Leo tối đa 5 bậc để dữ liệu hỏng không lặp vô hạn."""
    la = theo_ma.get(ma_dm) if ma_dm else None
    if la is None:
        return None, None
    goc = la
    for _ in range(5):
        cha = theo_ma.get(_ma(goc.get("parent_id")))
        if cha is None:
            break
        goc = cha
    return goc, la


def _khoa_dm(dm: dict) -> str:
    return dm.get("slug") or _ma(dm["_id"])


def _cl(m: Any) -> str:
    """Chất liệu do người bán gõ tay: gọn khoảng trắng, chữ thường, tối đa 40 ký tự như BE."""
    return " ".join(str(m or "").split()).lower()[:40]


def tra_loi_chat(conversations: Iterable[dict], messages: Iterable[dict], shops: Iterable[dict],
                 now: Any) -> Dict[str, Dict[str, Any]]:
    """Mỗi shop: trung vị số giây từ lúc khách bắt đầu chờ tới tin trả lời đầu tiên của chủ shop, và % lượt hỏi
    được trả lời, kèm số giây từng lượt để kiểm định. Chỉ tính tin 90 ngày gần nhất; shop dưới 6 lượt hỏi không có."""
    now = _utc(now)
    tu = now - timedelta(days=CUA_SO_CHAT_NGAY)
    shops = list(shops)
    theo_ma = {_ma(s["_id"]): s for s in shops}
    theo_chu = {_ma(s.get("owner_id")): s for s in shops if s.get("owner_id") is not None}
    shop_cua: Dict[Any, dict] = {}
    for c in conversations:
        # Hội thoại thuộc shop theo shop_id; bản ghi thiếu shop_id thì theo người tham gia là chủ shop.
        s = theo_ma.get(_ma(c.get("shop_id"))) or next(
            (theo_chu[_ma(p)] for p in c.get("participants") or [] if _ma(p) in theo_chu), None)
        if s is not None:
            shop_cua[c.get("conversation_id")] = s
    tin: Dict[Any, List[Tuple[datetime, Optional[str]]]] = defaultdict(list)
    for m in messages:
        luc = _utc(m.get("created_at"))
        if m.get("conversation_id") in shop_cua and luc is not None and tu <= luc <= now:
            tin[m["conversation_id"]].append((luc, _ma(m.get("sender_id"))))
    giay: Dict[str, List[float]] = defaultdict(list)
    bo_lo: Counter = Counter()
    for ma_ht, ds in tin.items():
        s = shop_cua[ma_ht]
        sid, chu, cho = _ma(s["_id"]), _ma(s.get("owner_id")), None
        for luc, nguoi in sorted(ds, key=lambda x: x[0]):
            if nguoi != chu and cho is None:
                cho = luc
            elif nguoi == chu and cho is not None:
                giay[sid].append((luc - cho).total_seconds())
                cho = None
        if cho is not None and now - cho >= CHO_QUA_HAN:
            bo_lo[sid] += 1
    ra: Dict[str, Dict[str, Any]] = {}
    for sid in set(giay) | set(bo_lo):
        n = len(giay[sid]) + bo_lo[sid]
        if n >= TOI_THIEU_LUOT_HOI:
            ra[sid] = {"seconds": median(giay[sid]) if giay[sid] else None, "reply_rate": round(100 * len(giay[sid]) / n),
                       "samples": sorted(giay[sid])}
    return ra


def tinh_dong_doi_thu(products: Iterable[dict], variants: Iterable[dict], orders: Iterable[dict],
                      reviews: Iterable[dict], wishlists: Iterable[dict], shops: Iterable[dict],
                      categories: Iterable[dict], tags: Iterable[dict],
                      now: Any, conversations: Iterable[dict] = (),
                      messages: Iterable[dict] = ()) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    """Mỗi sản phẩm đang bán một dòng, cùng cột với `mart_competitor`; thiếu giá hoặc danh mục thì bỏ."""
    now = _utc(now)
    tu = now - timedelta(days=CUA_SO_BAN_NGAY)
    bo_qua: Counter = Counter()
    products = list(products)
    shop_theo_ma = {_ma(s["_id"]): s for s in shops}
    chat = tra_loi_chat(conversations, messages, shop_theo_ma.values(), now)
    chu_cua_sp = {_ma(p.get("_id")): _ma(shop_theo_ma.get(_ma(p.get("shop_id")), {}).get("owner_id")) for p in products}

    gia: Dict[str, float] = {}
    gia_cl: Dict[str, Dict[str, float]] = {}      # sản phẩm -> chất liệu của biến thể -> giá rẻ nhất của chất liệu đó
    for v in variants:
        p, pid = _so(v.get("retail_price")), _ma(v.get("product_id"))
        if v.get("is_active") is not False and pid and p and p > 0:
            gia[pid] = min(p, gia.get(pid, p))
            if _cl(v.get("material")):
                g = gia_cl.setdefault(pid, {})
                g[_cl(v["material"])] = min(p, g.get(_cl(v["material"]), p))

    so_cai: Counter = Counter()
    doanh_thu: Counter = Counter()
    don: Dict[str, set] = defaultdict(set)
    for o in orders:
        tao = _utc(o.get("created_at"))
        if (o.get("order_status") != DA_GIAO or o.get("is_simulated") is True
                or tao is None or not tu <= tao <= now):
            bo_qua["don_khong_tinh"] += 1
            continue
        nguoi_mua = _ma(o.get("buyer_id"))
        for it in o.get("items") or []:
            pid, sl = _ma(it.get("product_id")), int(it.get("quantity") or 0)
            if nguoi_mua and nguoi_mua == chu_cua_sp.get(pid):
                bo_qua["chu_shop_tu_mua"] += 1      # tự mua hàng mình không được tính để leo top
                continue
            if pid and sl > 0:
                so_cai[pid] += sl
                doanh_thu[pid] += sl * (_so(it.get("retail_price")) or 0)
                don[pid].add(_ma(o.get("_id")))

    n_dg: Counter = Counter()
    tong_sao: Counter = Counter()
    for r in reviews:
        sao, pid = _so(r.get("rating")), _ma(r.get("product_id"))
        if pid and sao is not None:
            n_dg[pid] += 1
            tong_sao[pid] += sao

    yeu_thich: Counter = Counter(pid for w in wishlists for pid in {_ma(x) for x in w.get("product_ids") or []})
    dm_theo_ma = {_ma(c["_id"]): c for c in categories}
    tag_theo_ma = {_ma(t["_id"]): t for t in tags}

    dong: List[Dict[str, Any]] = []
    for p in products:
        if p.get("status") != "PUBLISHED" or p.get("is_hidden") is True:
            bo_qua["khong_dang_ban"] += 1
            continue
        pid, sid = _ma(p.get("_id")), _ma(p.get("shop_id"))
        if not sid:
            bo_qua["thieu_shop"] += 1
            continue
        if pid not in gia:
            bo_qua["thieu_gia"] += 1
            continue

        goc, la = _danh_muc(_ma((p.get("category_ids") or [None])[0]), dm_theo_ma)
        if goc is not None:
            ma_dm, ten_dm, ma_loai, ten_loai = _khoa_dm(goc), goc.get("name"), _khoa_dm(la), la.get("name")
        elif p.get("categories") and lam_slug(p["categories"][0]):
            ten_dm = ten_loai = str(p["categories"][0])
            ma_dm = ma_loai = lam_slug(ten_dm)
        else:
            bo_qua["thieu_danh_muc"] += 1
            continue

        tag = {tag_theo_ma[_ma(t)].get("slug") for t in p.get("tag_ids") or [] if _ma(t) in tag_theo_ma} - {None}
        if not tag:
            tag = {lam_slug(t) for t in p.get("tags") or []} - {""}

        cl_sp = {_cl(m) for m in p.get("materials") or []} - {""}
        cl_bt = gia_cl.get(pid, {})
        if cl_sp:
            # Chất liệu người bán ghi khi đăng là chuẩn; biến thể chỉ giữ chất liệu khớp với nó để lấy giá riêng,
            # tránh chất liệu mặc định của phôi (BE tự điền "Cotton" khi phôi không ghi) chen vào.
            chuan_sp = tap_chuan(cl_sp)
            cl_bt = {m: g for m, g in cl_bt.items() if set(chuan_hoa(m)) & chuan_sp}
        cl = sorted(cl_sp | set(cl_bt))
        shop = shop_theo_ma.get(sid) or {}
        tl = chat.get(sid) or {}
        dong.append({
            "listing_id": pid,      # = product_id: FE mở thẳng trang sức khoẻ sản phẩm (F27–F29)
            "product_id": pid,
            "shop_id": sid,
            "shop_name": shop.get("shop_name"),
            "category_id": ma_dm,
            "category_name": ten_dm,
            "product_type_id": ma_loai,
            "product_type_name": ten_loai,
            "title": p.get("title"),
            "price_vnd": int(round(gia[pid])),
            "est_sales_90d": int(so_cai[pid]),
            "orders_90d": len(don.get(pid, ())),
            "revenue_90d_vnd": int(round(doanh_thu[pid])),
            "favorite_count": int(yeu_thich[pid]),
            "tags": sorted(tag),
            # Chất liệu ghi ở sản phẩm và ở biến thể đang bán; trống là người bán chưa ghi.
            "materials": cl,
            # Biến thể có chất liệu thì lấy giá của chính biến thể đó; chất liệu chỉ ghi ở sản phẩm thì lấy giá sản phẩm.
            "material_prices": [{"material": m, "price_vnd": int(round(cl_bt.get(m, gia[pid])))} for m in cl],
            "created_at": _iso(p.get("created_at")),
            # Đo từ tin nhắn chat; average_response_time_seconds của shop là số tĩnh, BE không cập nhật nên không dùng.
            "shop_response_seconds": tl.get("seconds"),
            "shop_reply_rate": tl.get("reply_rate"),
            "shop_response_samples": tl.get("samples") or [],    # để tô màu bằng kiểm định Mann–Whitney (F32)
            "computed_at": _iso(now),
            "model_version": MODEL,
        })

    # Co ngót đánh giá về trung bình danh mục cấp 1; 0 đánh giá thì null, không lấy 5.0 mặc định.
    tong_dm: Counter = Counter()
    n_dm: Counter = Counter()
    for r in dong:
        tong_dm[r["category_id"]] += tong_sao[r["product_id"]]
        n_dm[r["category_id"]] += n_dg[r["product_id"]]
    for r in dong:
        n = n_dg[r["product_id"]]
        r["n_reviews"] = int(n)
        r["rating_sum"] = float(tong_sao[r["product_id"]])     # để hiện sao thật của shop, không co ngót
        r["rating_shrunk"] = (round((tong_sao[r["product_id"]] + tong_dm[r["category_id"]] / n_dm[r["category_id"]]
                                     * K_CO_NGOT) / (n + K_CO_NGOT), 2) if n else None)

    theo_dm: Dict[str, List[dict]] = defaultdict(list)
    for r in dong:
        theo_dm[r["category_id"]].append(r)
    for nhom in theo_dm.values():
        nhom.sort(key=lambda r: (-r["est_sales_90d"], -r["n_reviews"], r["listing_id"]))   # BR-188: hoà thì theo số đánh giá
        for i, r in enumerate(nhom, 1):
            r["rank_in_cat"], r["n_in_cat"] = i, len(nhom)

    return dong, dict(bo_qua)


def tinh_canh_bao(dong: Iterable[dict], shops: Iterable[dict], followers: Iterable[dict],
                  now: Any, cua_so_ngay: int = CUA_SO_MOI_NGAY) -> List[Dict[str, Any]]:
    """F36: sản phẩm đăng trong `cua_so_ngay` ngày của shop đang được theo dõi, trùng tag hoặc danh mục (BR-203)."""
    now = _utc(now)
    moc = now - timedelta(days=cua_so_ngay)

    shop_cua_chu = {_ma(s.get("owner_id")): _ma(s["_id"]) for s in shops if s.get("owner_id") is not None}
    theo_doi: Dict[str, set] = defaultdict(set)
    for f in followers:
        bi = _ma(f.get("shop_id"))
        for u in f.get("buyer_ids") or []:
            w = shop_cua_chu.get(_ma(u))
            if w and bi and w != bi:
                theo_doi[w].add(bi)

    tag_ngach: Dict[str, set] = defaultdict(set)
    loai_ngach: Dict[str, set] = defaultdict(set)
    sp_theo_shop: Dict[str, List[dict]] = defaultdict(list)
    for r in dong:
        sp_theo_shop[r["shop_id"]].append(r)
        tag_ngach[r["shop_id"]].update(r.get("tags") or [])
        loai_ngach[r["shop_id"]].add(r.get("product_type_id"))

    canh_bao: List[Dict[str, Any]] = []
    for w in sorted(theo_doi):
        for bi in sorted(theo_doi[w]):
            for r in sp_theo_shop.get(bi, []):
                dang_luc = _utc(r.get("created_at"))
                if dang_luc is None or not moc <= dang_luc <= now:
                    continue
                trung = sorted(set(r.get("tags") or []) & tag_ngach[w])
                # So ngách ở danh mục lá: bán cốc thì không bị báo mọi đồ "Nhà cửa" của đối thủ.
                loai = r.get("product_type_id") if r.get("product_type_id") in loai_ngach[w] else None
                if not trung and loai is None:
                    continue
                canh_bao.append({
                    "watcher_shop_id": w,
                    "shop_id": bi,
                    "shop_name": r.get("shop_name"),
                    "listing_id": r["listing_id"],
                    "product_id": r.get("product_id"),
                    "title": r.get("title"),
                    "listed_at": _iso(dang_luc),
                    "detected_at": _iso(now),
                    "in_my_niche": True,
                    "matched_tags": trung,
                    "matched_category": r.get("category_id") if loai else None,
                    "category_name": r.get("category_name") if loai else None,
                    "matched_type": loai,
                    "type_name": r.get("product_type_name") if loai else None,
                    "est_sales_90d": r.get("est_sales_90d") or 0,
                })
    return canh_bao


def _doc_nguon(live, now: datetime) -> Dict[str, List[dict]]:
    products = list(live["products"].find({**DANG_BAN, **LOC_SP_THAT}, {
        "shop_id": 1, "title": 1, "status": 1, "is_hidden": 1, "category_ids": 1, "categories": 1,
        "tag_ids": 1, "tags": 1, "materials": 1, "created_at": 1}))
    ma_sp = [p["_id"] for p in products]
    return {
        "products": products,
        "variants": list(live["product_variants"].find(
            {"product_id": {"$in": ma_sp}}, {"product_id": 1, "retail_price": 1, "is_active": 1, "material": 1})),
        "orders": list(live["orders"].find(
            {**LOC_DON_THAT, "order_status": DA_GIAO, "created_at": {"$gte": now - timedelta(days=CUA_SO_BAN_NGAY)}},
            {"order_status": 1, "is_simulated": 1, "created_at": 1, "buyer_id": 1,
             "items.product_id": 1, "items.quantity": 1, "items.retail_price": 1})),
        "reviews": list(live["reviews"].find({"product_id": {"$in": ma_sp}}, {"product_id": 1, "rating": 1})),
        "wishlists": list(live["wishlists"].find({}, {"product_ids": 1})),
        "shops": list(live["shops"].find({}, {"shop_name": 1, "owner_id": 1})),
        # Chỉ đọc người gửi và thời điểm, không đọc nội dung tin nhắn.
        "conversations": list(live["chat_conversations"].find({}, {"conversation_id": 1, "shop_id": 1, "participants": 1})),
        "messages": list(live["chat_messages"].find(
            {"created_at": {"$gte": now - timedelta(days=CUA_SO_CHAT_NGAY)}},
            {"conversation_id": 1, "sender_id": 1, "created_at": 1})),
        "categories": list(live["categories"].find({}, {"name": 1, "slug": 1, "parent_id": 1})),
        "tags": list(live["tags"].find({}, {"name": 1, "slug": 1})),
    }


def mo_ta_live(ids: Iterable[str]) -> Dict[str, str]:
    oid = [ObjectId(i) for i in ids if ObjectId.is_valid(i)]
    return {str(p["_id"]): p.get("description") or "" for p in db_live()["products"].find({"_id": {"$in": oid}}, {"description": 1})}


_QUET: Dict[str, Any] = {"khoa": None, "dong": []}


def dong_live(now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """BR-187: quét sàn mỗi ngày một lần (theo ngày giờ VN); `computed_at` của dòng là giờ quét, không phải giờ mở trang."""
    # shortcut: kết quả quét nằm trong RAM của tiến trình (nhóm không cho thêm collection); khởi động lại thì quét lại.
    now = now or _bay_gio()
    khoa = ((_utc(now) + GIO_VN).date(), db_live, _live.db_live)   # đổi nguồn DB (test vá) thì quét lại
    if _QUET["khoa"] != khoa:
        _QUET.update(khoa=khoa, dong=tinh_dong_doi_thu(**_doc_nguon(db_live(), now), now=now)[0])
    return [dict(r) for r in _QUET["dong"]]


class _Bang(list):
    """Dòng tính tại chỗ, trả lời đúng hai lệnh F32–F34 gọi trên bảng mart (lọc bằng ==)."""

    def find(self, loc, _chieu=None):
        return [r for r in self if all(r.get(k) == v for k, v in loc.items())]

    def distinct(self, truong, loc):
        return list({r.get(truong) for r in self.find(loc)})


def nguon_doi_thu(shop_id: str) -> Dict[str, Any]:
    """Shop thật so với shop thật (tính từ DB sàn), shop mồi đọc `mart_competitor`. Hai miền không trộn."""
    if la_shop_live(shop_id):
        return {"live": True, "bang": _Bang(dong_live()), "collection": "products",
                "mode": "live", "database": settings.MONGO_DB_LIVE}
    coll = db()[MART]
    if coll.estimated_document_count() == 0:
        mart_not_ready(MART)
    return {"live": False, "bang": coll, "collection": MART, "mode": "seed_demo", "database": settings.MONGO_DB_SEED}


def danh_muc_cua_toi(coll, shop_id: str) -> Tuple[List[str], Optional[str], Dict[str, Optional[str]]]:
    """(danh mục shop có hàng, danh mục chính = nơi có nhiều sản phẩm nhất, tên danh mục)."""
    dem: Counter = Counter()
    ten: Dict[str, Optional[str]] = {}
    for r in coll.find({"shop_id": shop_id}, {"_id": 0, "category_id": 1, "category_name": 1}):
        dem[r["category_id"]] += 1
        ten[r["category_id"]] = r.get("category_name")
    return sorted(dem), (min(dem, key=lambda c: (-dem[c], c)) if dem else None), ten


def loai_cua_toi(coll, shop_id: str) -> Dict[str, List[str]]:
    """Danh mục -> loại hàng (danh mục lá) shop đang bán, nhiều sản phẩm trước; bỏ loại trùng với chính danh mục."""
    dem: Dict[str, Counter] = defaultdict(Counter)
    for r in coll.find({"shop_id": shop_id}, {"_id": 0, "category_id": 1, "product_type_id": 1, "product_type_name": 1}):
        if r.get("product_type_name") and r.get("product_type_id") != r.get("category_id"):
            dem[r["category_id"]][r["product_type_name"]] += 1
    return {c: [t for t, _ in n.most_common()] for c, n in dem.items()}


def meta_doi_thu(ng: Dict[str, Any], record: Dict[str, Any], *, scope: str, scope_id: str,
                 sample_size: int) -> Dict[str, Any]:
    return meta_from_record(record, scope=scope, scope_id=scope_id, collection=ng["collection"],
                            database=ng["database"], mode=ng["mode"],
                            attributed_to_live_shop=ng["live"], identity_linked=ng["live"],
                            sample_size=sample_size)


def ten_tag_live(slugs: Iterable[str]) -> Dict[str, str]:
    slugs = sorted({s for s in slugs if s})
    if not slugs:
        return {}
    return {t["slug"]: t.get("name") or t["slug"]
            for t in db_live()["tags"].find({"slug": {"$in": slugs}}, {"_id": 0, "slug": 1, "name": 1})}


def tuan_ban_theo_shop(shop_ids: List[Any], now: datetime, so_tuan: int = 8) -> Dict[str, List[int]]:
    """Số sản phẩm đã giao theo tuần (cũ -> mới) của từng shop, dùng để phát hiện đối thủ tăng tốc."""
    tuan = {str(s): [0] * so_tuan for s in shop_ids}
    if not tuan:
        return tuan
    chu = {str(s["_id"]): _ma(s.get("owner_id"))
           for s in db_live()["shops"].find({"_id": {"$in": list(shop_ids)}}, {"owner_id": 1})}
    for o in db_live()["orders"].find(
            {**LOC_DON_THAT, "shop_id": {"$in": list(shop_ids)}, "order_status": DA_GIAO,
             "created_at": {"$gte": now - timedelta(weeks=so_tuan)}},
            {"shop_id": 1, "buyer_id": 1, "created_at": 1, "items.quantity": 1}):
        if o.get("buyer_id") is not None and _ma(o["buyer_id"]) == chu.get(str(o.get("shop_id"))):
            continue        # chủ shop tự mua không phải tăng tốc thật
        tao = _utc(o.get("created_at"))
        k = so_tuan - 1 - (now - tao).days // 7 if tao else -1
        if 0 <= k < so_tuan and str(o.get("shop_id")) in tuan:
            tuan[str(o["shop_id"])][k] += sum(int(it.get("quantity") or 0) for it in o.get("items") or [])
    return tuan


def tuan_ban_trong_dm(dong_dm: List[dict], now: datetime, so_tuan: int = 8) -> Dict[str, List[int]]:
    """Như tuan_ban_theo_shop nhưng chỉ đếm sản phẩm thuộc danh mục đang xem, để so thị phần trong danh mục."""
    sp_shop = {r["listing_id"]: r["shop_id"] for r in dong_dm}
    tuan = {sid: [0] * so_tuan for sid in set(sp_shop.values())}
    ma_shop = [ObjectId(s) for s in tuan if ObjectId.is_valid(s)]
    if not ma_shop:
        return tuan
    chu = {str(s["_id"]): _ma(s.get("owner_id")) for s in db_live()["shops"].find({"_id": {"$in": ma_shop}}, {"owner_id": 1})}
    for o in db_live()["orders"].find(
            {**LOC_DON_THAT, "shop_id": {"$in": ma_shop}, "order_status": DA_GIAO,
             "created_at": {"$gte": now - timedelta(weeks=so_tuan)}},
            {"buyer_id": 1, "created_at": 1, "items.product_id": 1, "items.quantity": 1}):
        tao = _utc(o.get("created_at"))
        k = so_tuan - 1 - (now - tao).days // 7 if tao else -1
        if not 0 <= k < so_tuan:
            continue
        for it in o.get("items") or []:
            sid = sp_shop.get(_ma(it.get("product_id")))
            if sid and _ma(o.get("buyer_id")) != chu.get(sid):      # chủ shop tự mua không tính
                tuan[sid][k] += int(it.get("quantity") or 0)
    return tuan


def _danh_muc_chinh(dong_shop: List[dict]) -> Optional[str]:
    dem = Counter(r["category_name"] for r in dong_shop if r.get("category_name"))
    return dem.most_common(1)[0][0] if dem else None


def theo_doi_live(shop_id: str, gioi_han: int) -> Dict[str, Any]:
    """F36 · GET cho shop thật. Danh sách theo dõi là follow của sàn (BE ghi); cảnh báo tính tại chỗ."""
    live = db_live()
    shop = live["shops"].find_one({"_id": ObjectId(shop_id)}, {"owner_id": 1})
    if shop is None:
        not_found("shop")

    chu = shop.get("owner_id")
    followers = [] if chu is None else [
        f for f in live["shop_followers"].find({"buyer_ids": chu}, {"shop_id": 1, "buyer_ids": 1})
        if f.get("shop_id") is not None and str(f["shop_id"]) != shop_id]
    ma = [str(f["shop_id"]) for f in followers]
    ten = {str(s["_id"]): s.get("shop_name")
           for s in live["shops"].find({"_id": {"$in": [f["shop_id"] for f in followers]}}, {"shop_name": 1})}

    now = _bay_gio()
    dong = dong_live(now)
    quet_luc = dong[0]["computed_at"] if dong else _iso(now)
    sp_theo_shop: Dict[str, List[dict]] = defaultdict(list)
    for r in dong:
        sp_theo_shop[r["shop_id"]].append(r)
    tag_toi = sorted({t for r in dong if r["shop_id"] == shop_id for t in r["tags"]})
    may = may_giong(dong, mo_ta_live, ten_tag_live)
    # Chỉ trùng từ khoá (khác loại hàng) thì AI phải thấy giống một phần với một mẫu của tôi: từ chung như "sang trọng" không kéo sticker vào.
    def cung_ngach(a: dict) -> bool:
        return a["matched_type"] is not None or may.giong_nhat(a["listing_id"], shop_id) >= NGUONG_GIONG
    canh_bao = [a for a in tinh_canh_bao(dong, [{"_id": shop_id, "owner_id": chu}], followers, now) if cung_ngach(a)]
    # AI: chấm mức cạnh tranh, mức cao lên đầu; cùng mức thì giống hơn trước, rồi mới đăng trước.
    for a in canh_bao:
        a["threat"] = diem_de_doa(may, a["listing_id"], shop_id)
    canh_bao.sort(key=lambda a: a["listed_at"] or "", reverse=True)
    canh_bao.sort(key=lambda a: thu_tu_de_doa(a["threat"]))
    tuan = tuan_ban_theo_shop([f["shop_id"] for f in followers], now)
    tang_toc = [{**x, "shop_name": ten.get(x["shop_id"]), "weeks": tuan.get(x["shop_id"])} for x in tang_dot_bien(tuan)]

    # Dòng thời gian 8 tuần: mọi sản phẩm mới của shop đang theo dõi; hàng cùng ngách thì kèm mức cạnh tranh.
    moc8 = now - timedelta(weeks=8)
    ngach8 = {a["listing_id"]: a for a in tinh_canh_bao(dong, [{"_id": shop_id, "owner_id": chu}], followers, now, cua_so_ngay=56)
              if cung_ngach(a)}
    theo_ma = {r["listing_id"]: r for r in dong}

    def ra_mat(m: str) -> List[Dict[str, Any]]:
        out = []
        for r in sp_theo_shop[m]:
            luc = _utc(r.get("created_at"))
            if luc is None or luc < moc8:
                continue
            th = diem_de_doa(may, r["listing_id"], shop_id) if r["listing_id"] in ngach8 else None
            khop = theo_ma.get((th or {}).get("matched_product_id"))
            out.append({"listing_id": r["listing_id"], "title": r.get("title"), "listed_at": _iso(luc),
                        "product_type_name": r.get("product_type_name"), "price_vnd": r["price_vnd"],
                        "in_my_niche": r["listing_id"] in ngach8, "threat": th,
                        # Từ khoá của shop mình mà sản phẩm này trùng: nói được vì sao nó thuộc ngách khi mình chưa bán loại đó.
                        "matched_tags": ngach8[r["listing_id"]]["matched_tags"] if r["listing_id"] in ngach8 else [],
                        "matched_price_vnd": khop["price_vnd"] if khop else None})
        return sorted(out, key=lambda x: x["listed_at"])

    return ok({
        "tracked": [{
            "shop_id": m,
            "shop_name": ten.get(m),
            "added_at": None,           # follow của sàn không lưu lúc bắt đầu theo dõi
            "listings_total": len(sp_theo_shop[m]),
            "category_name": _danh_muc_chinh(sp_theo_shop[m]),
            "last_new_listing_at": max((r["created_at"] for r in sp_theo_shop[m] if r.get("created_at")), default=None),
            "weekly_sales": tuan.get(m) or [0] * 8,
            "launches": ra_mat(m),
        } for m in ma],
        "slots_used": len(ma),
        "slots_limit": gioi_han,
        "alerts": canh_bao[:SO_CANH_BAO_TOI_DA],
        "alerts_total": len(canh_bao),
        "surging": tang_toc,
        "my_niche_tags": tag_toi,
        "tag_names": ten_tag_live(tag_toi + [t for a in canh_bao for t in a["matched_tags"]]),
        "alerts_computed_at": quet_luc,
        "limitation": (f"Sàn được quét mỗi ngày một lần; cảnh báo là sản phẩm đối thủ đăng trong {CUA_SO_MOI_NGAY} "
                       "ngày gần nhất. Bỏ theo dõi một shop thì không nhận cảnh báo mới của shop đó, "
                       "cảnh báo đã gửi vào mục Thông báo vẫn giữ."),
    }, build_meta(model_version=MODEL, scope="shop", scope_id=shop_id, computed_at=quet_luc,
                  database=settings.MONGO_DB_LIVE, collection="shop_followers", mode="live",
                  attributed_to_live_shop=True, identity_linked=True, sample_size=len(ma)))
