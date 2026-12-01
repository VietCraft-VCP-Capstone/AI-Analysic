"""Gợi ý & chấm điểm Thẻ Tag / Từ khóa cơ hội cho từng sản phẩm (F29).

Dùng chung công thức chấm điểm và bộ so khớp của Kế hoạch Cao điểm (F38):
- 50% Sức cầu (lượt bán Tiki/VietCraft + lượt thích Etsy / 10)
- 50% Dư địa / Shop (tổng cầu / số gian hàng cạnh tranh)
- Nguồn ứng viên: Tìm kiếm VietCraft (30 ngày), sản phẩm cùng loại trên VietCraft,
  thị trường đa sàn (`external_market_products`), crawler giá F42 (`market_price_listing`),
  và Google Trends VN.
"""
from __future__ import annotations

import logging
import threading
import time
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Set, Tuple
from zoneinfo import ZoneInfo

from app.api.v1._live import LOC_SP_THAT
from app.core.category_groups import _guess_by_text, catalog_slugs_for, group_for_category
from app.core.f29.score import price
from app.core.f29.score.search_cache import db_key
from app.core.keyword_match import (_has_exact_tag, _match_where, build_product_index, keyword_shop_coverage,
                                    keyword_variants, tokens as km_tokens)
from app.core.seasonal_keyword_pool import MIN_TERM_LEN, f42_signals_for, normalize_kw, stable_id
from app.core.seasonal_opportunity import canonical_seller_key, dedupe_external_docs, score_opportunity_keywords

log = logging.getLogger("f29.tag_opportunities")

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
TTL_SECONDS = 600
DAY_SECONDS = 24 * 3600
MAX_KEYWORDS = 15
EXTERNAL_FRESHNESS_DAYS = 30

ORIGIN_LABELS: Dict[str, str] = {
    "onsite_search": "Khách VietCraft đang tìm",
    "zero_result": "Khách tìm chưa ra kết quả",
    "external_market": "Đang bán trên sàn khác",
    "market_crawl": "Đang theo dõi giá trên Tiki/Etsy",
    "trends_rising": "Truy vấn đang tăng trên Google",
    "peer_products": "Sản phẩm cùng loại đang gắn",
    "current_tag": "Thẻ sản phẩm đang gắn",
}

GENERIC_STOPWORDS: Set[str] = set(price.GENERIC) | {
    "quà", "tặng", "cho", "set", "bộ", "hộp", "mẫu", "sản", "phẩm", "mua", "dịp", "mùa",
    "loại", "hàng", "kiểu", "cỡ", "nhỏ", "lớn", "vừa", "tốt", "chất", "liệu", "độ",
}

_cache: Dict[tuple, Tuple[float, float, Any]] = {}
_last_good: Dict[tuple, Any] = {}
_lock = threading.Lock()


def clear() -> None:
    with _lock:
        _cache.clear()
        _last_good.clear()


def _cached(key: tuple, build, ttl: float = TTL_SECONDS, stable: Optional[tuple] = None, empty: Any = None):
    now = time.monotonic()
    hit = _cache.get(key)
    if hit and now - hit[0] < hit[1]:
        return hit[2]
    try:
        value = build()
    except Exception as exc:  # noqa: BLE001
        if stable is None:
            raise
        log.warning("f29 tag_opportunities %s unavailable, using last snapshot: %s", key[0], exc)
        value, ttl = _last_good.get(stable, empty), TTL_SECONDS
    else:
        if stable is not None:
            _last_good[stable] = value
    with _lock:
        for k in [k for k, (at, life, _) in _cache.items() if now - at >= life]:
            del _cache[k]
        _cache[key] = (now, ttl, value)
    return value


def _safe_mart_db():
    try:
        from app.api.v1._mart import db  # noqa: PLC0415
        return db()
    except Exception:
        return None


def _safe_data_db():
    try:
        from app.services.f42.orchestrator import _get_data_db  # noqa: PLC0415
        return _get_data_db()
    except Exception:
        return None


def _safe_tra_cuu_trend(tag: str):
    try:
        from app.services.f38.f38_trends_stl import tra_cuu_trend  # noqa: PLC0415
        return tra_cuu_trend(tag)
    except Exception:
        return None, None, "none"


def _core_tokens(product: Dict[str, Any]) -> Set[str]:
    cat = price.category_of(product) or ""
    raw = " ".join([product.get("title") or "", cat, *(t for t in (product.get("tags") or []) if isinstance(t, str))])
    return {t for t in km_tokens(raw) if len(t) >= 2 and t not in GENERIC_STOPWORDS}


def _group_slug(product: Dict[str, Any]) -> Optional[str]:
    cat = price.category_of(product)
    return group_for_category(None, cat) or _guess_by_text(product.get("title") or "")


def _load_external_docs(seed_db, cat_slugs: Tuple[str, ...], today: date) -> Tuple[List[Dict[str, Any]], bool]:
    if seed_db is None:
        return [], False

    def _fetch() -> Tuple[List[Dict[str, Any]], bool]:
        coll = seed_db["external_market_products"]
        proj = {
            "_id": 0, "external_id": 1, "platform": 1, "trend_keyword": 1, "sub_category": 1,
            "category_slug": 1, "title": 1, "tags": 1, "sold_count": 1, "num_favorers": 1,
            "views": 1, "review_count": 1, "price_vnd": 1, "seller_id": 1, "seller_name": 1,
            "listing_type": 1, "customizable": 1, "collected_at": 1,
        }
        cutoff = datetime.combine(today - timedelta(days=EXTERNAL_FRESHNESS_DAYS), datetime.min.time(), tzinfo=timezone.utc)
        base_q: Dict[str, Any] = {"is_active": True}
        if cat_slugs:
            base_q["category_slug"] = {"$in": list(cat_slugs)}
        docs = list(coll.find({**base_q, "collected_at": {"$gte": cutoff}}, proj)
                    .sort([("sold_count", -1), ("num_favorers", -1)]).limit(300))
        stale = False
        if not docs and cat_slugs:
            docs = list(coll.find({"is_active": True, "collected_at": {"$gte": cutoff}}, proj)
                        .sort([("sold_count", -1), ("num_favorers", -1)]).limit(300))
        if not docs:
            stale = True
            docs = list(coll.find(base_q, proj).sort([("sold_count", -1), ("num_favorers", -1)]).limit(300))
            if not docs and cat_slugs:
                docs = list(coll.find({"is_active": True}, proj).sort([("sold_count", -1), ("num_favorers", -1)]).limit(300))
        return dedupe_external_docs(docs), stale

    return _cached(("ext", db_key(seed_db), cat_slugs, today.isoformat()), _fetch, DAY_SECONDS,
                   ("ext", db_key(seed_db), cat_slugs), ([], False))


def _load_f42_listings(data_db, today: date) -> List[Dict[str, Any]]:
    if data_db is None:
        return []

    def _fetch() -> List[Dict[str, Any]]:
        cutoff = datetime.combine(today - timedelta(days=EXTERNAL_FRESHNESS_DAYS), datetime.min.time(), tzinfo=timezone.utc)
        rows = list(
            data_db["market_price_listing"]
            .find({"is_valid": True, "last_seen_at": {"$gte": cutoff}},
                  {"_id": 0, "external_id": 1, "source": 1, "keywords": 1, "title": 1,
                   "price": 1, "sold": 1, "review_count": 1})
            .limit(4000)
        )
        for r in rows:
            r["_kws"] = frozenset(normalize_kw(k) for k in r.get("keywords") or [])
            r["_title"] = normalize_kw(r.get("title") or "")
        return rows

    return _cached(("f42", db_key(data_db), today.isoformat()), _fetch, DAY_SECONDS, ("f42", db_key(data_db)), [])


def _load_rising_queries(data_db, today: date) -> List[str]:
    if data_db is None:
        return []

    def _fetch() -> List[str]:
        rows = data_db["trend_related"].find({"kind": "rising"}, {"_id": 0, "query": 1}).limit(500)
        return [str(r.get("query") or "") for r in rows if r.get("query")]

    return _cached(("rising", db_key(data_db), today.isoformat()), _fetch, DAY_SECONDS, ("rising", db_key(data_db)), [])


def _load_platform_prods(live_db) -> List[Dict[str, Any]]:
    if live_db is None:
        return []

    def _fetch() -> List[Dict[str, Any]]:
        try:
            proj = {"_id": 1, "title": 1, "tags": 1, "tag_ids": 1, "categories": 1,
                    "category_ids": 1, "shop_id": 1, "sold_count": 1, "price": 1, "retail_price": 1}
            rows = list(live_db["products"].find(LOC_SP_THAT, proj).limit(1500))
            out: List[Dict[str, Any]] = []
            for p in rows:
                tags = [t.strip() for t in (p.get("tags") or []) if isinstance(t, str) and t.strip()]
                out.append({
                    "pid": str(p.get("_id") or ""),
                    "title": p.get("title") or "",
                    "tags": tags,
                    "cat": price.category_of(p),
                    "group": price.product_group(p),
                    "shop_id": str(p.get("shop_id") or ""),
                    "sold_count": int(p.get("sold_count") or 0),
                    "price": int(p.get("price") or p.get("retail_price") or 0),
                    "search_text": f"{p.get('title') or ''} {' '.join(tags)}".lower(),
                    "title_toks": frozenset(km_tokens(p.get("title") or "")),
                })
            return out
        except Exception:  # noqa: BLE001
            return []

    return _cached(("plat_prods", db_key(live_db)), _fetch)


def _relevance(product: Dict[str, Any]):
    bare = {**product, "tags": []}
    index = build_product_index([bare])
    memo: Dict[str, bool] = {}

    def check(kw: str) -> bool:
        if kw not in memo:
            memo[kw] = 2 <= len(kw) <= 64 and keyword_shop_coverage(kw, [bare], index)["matching"] > 0
        return memo[kw]

    return check


def _f42_hit(tag: str, listing: Dict[str, Any]) -> bool:
    return tag in listing["_kws"] or (len(tag) >= MIN_TERM_LEN and tag in listing["_title"])


def _is_relevant_ext_doc(doc: Dict[str, Any], cat_slugs: Set[str], core: Set[str]) -> bool:
    doc_text = " ".join([
        str(doc.get("trend_keyword") or ""),
        str(doc.get("sub_category") or ""),
        str(doc.get("title") or ""),
        " ".join(t for t in (doc.get("tags") or []) if isinstance(t, str)),
    ])
    doc_toks = set(km_tokens(doc_text))
    if core and (doc_toks & core):
        return True
    if cat_slugs and str(doc.get("category_slug") or "") in cat_slugs and not core:
        return True
    return False


def _add_candidate(pool: Dict[str, Dict[str, Any]], tag: str, origin: str, *, limit: int = MAX_KEYWORDS) -> None:
    t = normalize_kw(tag)
    if len(t) < 2 or len(t) > 64:
        return
    if t in pool:
        if origin not in pool[t]["origins"]:
            pool[t]["origins"].append(origin)
        return
    if len(pool) < limit:
        pool[t] = {"tag": t, "origins": [origin]}


def _ext_stats(ext_docs: List[Dict[str, Any]]) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Set[str]]]:
    kw_stats: Dict[str, Dict[str, Any]] = {}
    seen_ext_ids: Dict[str, Set[str]] = {}
    for doc in ext_docs:
        candidates: List[str] = []
        tk = normalize_kw(doc.get("trend_keyword") or doc.get("sub_category") or "")
        if len(tk) >= 2:
            candidates.append(tk)
        for tg in (doc.get("tags") or [])[:6]:
            if isinstance(tg, str):
                nt = normalize_kw(tg)
                if len(nt) >= 2 and nt not in candidates:
                    candidates.append(nt)
        if not candidates:
            continue

        ext_id = str(doc.get("external_id") or "")
        plat = str(doc.get("platform") or "Tiki").strip()
        plat_low = plat.lower()
        pv = int(doc.get("price_vnd") or 0)
        s_key = canonical_seller_key(doc.get("seller_id"), doc.get("seller_name"), plat)
        ltype = (doc.get("listing_type") or "").lower()

        for raw_kw in candidates:
            seen_set = seen_ext_ids.setdefault(raw_kw, set())
            if ext_id and ext_id in seen_set:
                continue
            if ext_id:
                seen_set.add(ext_id)
            entry = kw_stats.setdefault(raw_kw, {
                "sold_sum": 0, "etsy_favorers": 0, "etsy_views": 0, "etsy_listings": 0,
                "prices": [], "sellers": set(), "platforms": set(), "platform_counts": {},
                "listing_count": 0, "customizable": False, "customizable_count": 0,
                "listing_type": "physical", "pod_count": 0,
            })
            entry["platforms"].add(plat)
            entry["platform_counts"][plat] = entry["platform_counts"].get(plat, 0) + 1
            if plat_low == "etsy":
                entry["etsy_favorers"] += int(doc.get("num_favorers") or doc.get("review_count") or 0)
                entry["etsy_views"] += int(doc.get("views") or 0)
                entry["etsy_listings"] += 1
            else:
                entry["sold_sum"] += int(doc.get("sold_count") or 0)
            if pv > 0:
                entry["prices"].append(pv)
            if s_key:
                entry["sellers"].add(s_key)
            entry["listing_count"] += 1
            if doc.get("customizable"):
                entry["customizable"] = True
                entry["customizable_count"] += 1
            if ltype in ("pod", "pod_blank", "custom"):
                entry["listing_type"] = "pod" if ltype == "pod_blank" else ltype
            if ltype in ("pod", "pod_blank") or plat_low == "printify":
                entry["pod_count"] += 1
    return kw_stats, seen_ext_ids


def build_tag_opportunities(
    live_db,
    product: Dict[str, Any],
    pending_names: FrozenSet[str] = frozenset(),
    search_queries: Optional[List[Dict[str, Any]]] = None,
    zero_result: Optional[List[Dict[str, Any]]] = None,
    *,
    seed_db: Any = None,
    data_db: Any = None,
    use_trends: bool = True,
    allow_external: bool = True,
) -> List[Dict[str, Any]]:
    """Tính danh sách Từ khóa & Thẻ Tag cơ hội cho sản phẩm, cùng công thức với Kế hoạch Cao điểm."""
    today = datetime.now(VN_TZ).date()
    core = _core_tokens(product)
    group = _group_slug(product)
    cat_slugs = tuple(catalog_slugs_for(group)) if group else ()
    cat_slug_set = set(cat_slugs)
    prod_cat = price.category_of(product)
    prod_group = price.product_group(product)
    my_pid = str(product.get("_id") or "")

    eff_seed_db = seed_db if seed_db is not None else (_safe_mart_db() if allow_external else None)
    eff_data_db = data_db if data_db is not None else (_safe_data_db() if allow_external else None)

    ext_docs_all, ext_data_stale = _load_external_docs(eff_seed_db, cat_slugs, today)
    ext_docs = [d for d in ext_docs_all if _is_relevant_ext_doc(d, cat_slug_set, core)]
    f42_listings = _load_f42_listings(eff_data_db, today)
    rising_queries = _load_rising_queries(eff_data_db, today)
    platform_prods = [p for p in _load_platform_prods(live_db) if p["pid"] != my_pid]

    kw_stats, seen_ext_ids = _ext_stats(ext_docs)

    # 1. Gom ứng viên từ khóa / tag liên quan đến sản phẩm
    pool: Dict[str, Dict[str, Any]] = {}
    onsite_map: Dict[str, int] = {}
    relevant = _relevance(product)

    def add(tag: str, origin: str) -> None:
        t = normalize_kw(tag)
        if t in pool or (len(pool) < MAX_KEYWORDS and relevant(t)):
            _add_candidate(pool, t, origin)

    for q in (search_queries or []):
        nk = normalize_kw(q.get("query") or "")
        if nk:
            onsite_map[nk] = max(onsite_map.get(nk, 0), int(q.get("searches") or 0))
            add(nk, "onsite_search")

    for z in (zero_result or []):
        nk = normalize_kw(z.get("query") or "")
        if nk:
            onsite_map[nk] = max(onsite_map.get(nk, 0), int(z.get("searches") or 0))
            add(nk, "zero_result")

    ext_ranked = sorted(
        kw_stats.items(),
        key=lambda kv: (kv[1]["sold_sum"] + kv[1]["etsy_favorers"] / 10.0, kv[1]["listing_count"]),
        reverse=True,
    )
    for kw, _ in ext_ranked:
        add(kw, "external_market")

    for rq in rising_queries:
        add(rq, "trends_rising")

    for ml in f42_listings:
        for k in ml.get("keywords") or []:
            add(str(k), "market_crawl")

    # Tag phổ biến từ sản phẩm cùng danh mục / nhóm hàng trên VietCraft
    peer_tag_counts: Counter = Counter()
    for pp in platform_prods:
        same_cat = bool(prod_cat and pp["cat"] == prod_cat)
        same_group = bool(prod_group and pp["group"] == prod_group)
        if not (same_cat or same_group or (core and (pp["title_toks"] & core))):
            continue
        weight = max(1, 1 + pp["sold_count"])
        for tg in pp["tags"]:
            nt = normalize_kw(tg)
            if len(nt) >= 2 and len(nt) <= 64:
                peer_tag_counts[nt] += weight
    for tg in [t for t, _ in peer_tag_counts.most_common() if relevant(t)][:10]:
        add(tg, "peer_products")

    # Đánh giá thêm các thẻ đang gắn trên sản phẩm nếu còn chỗ
    for tg in (product.get("tags") or []):
        if isinstance(tg, str) and tg.strip():
            add(tg, "current_tag")

    if not pool:
        return []

    # 2. Tổng hợp tín hiệu thô theo từng từ khóa ứng viên
    raw_rows: List[Dict[str, Any]] = []
    ext_texts = [(d, normalize_kw(f"{d.get('title') or ''} {' '.join(t for t in (d.get('tags') or []) if isinstance(t, str))}"))
                 for d in ext_docs]
    origins_by_tag: Dict[str, List[str]] = {}
    for idx, (tag, item) in enumerate(pool.items()):
        origins_by_tag[tag] = item["origins"]
        st = kw_stats.get(tag)
        if st is None and len(tag) >= 4 and ext_docs:
            # Khớp thêm theo tiêu đề listing thị trường cho từ khóa tìm kiếm / thẻ đang gắn chưa có trend_keyword riêng
            matched_docs = [d for d, text in ext_texts if tag in text]
            if matched_docs:
                extra_stats, extra_seen = _ext_stats([{**d, "trend_keyword": tag, "tags": []} for d in matched_docs])
                st = extra_stats.get(tag)
                if tag in extra_seen:
                    seen_ext_ids[tag] = extra_seen[tag]
        s_obj, matched_key, match_kind = _safe_tra_cuu_trend(tag) if use_trends else (None, None, "none")
        pts = [(d.strftime("%Y-%m-%d"), float(v)) for d, v in s_obj.items()] if s_obj is not None else []
        trend_vals = [float(p[1]) for p in pts[-52:] if len(p) >= 2] if pts else []

        all_sellers: Set[str] = set(st["sellers"]) if st else set()
        seen_pids = seen_ext_ids.get(tag, set())
        plat_sold = 0
        plat_hits = 0
        plat_prices: List[int] = []
        t_toks = [x for x in tag.split() if len(x) > 1]
        for pp in platform_prods:
            txt = pp["search_text"]
            if tag in txt or (t_toks and sum(1 for x in t_toks if x in txt) / len(t_toks) >= 0.75):
                s_key = canonical_seller_key(pp["shop_id"], None, "VietCraft")
                if s_key:
                    all_sellers.add(s_key)
                if f"vietcraft_{pp['pid']}" in seen_pids:
                    continue
                plat_hits += 1
                plat_sold += pp["sold_count"]
                if pp["price"] > 0:
                    plat_prices.append(pp["price"])

        f42_near = [ml for ml in f42_listings if _f42_hit(tag, ml)]
        f42 = f42_signals_for(tag, f42_near, skip_ids=seen_pids) if f42_near else {
            "tiki_hits": 0, "tiki_sold": 0, "etsy_hits": 0, "etsy_reviews": 0, "prices": []
        }
        n_obs = (st["listing_count"] if st else 0) + plat_hits + f42["etsy_hits"] + f42["tiki_hits"]
        sold_real = (int(st["sold_sum"]) if st else 0) + plat_sold + f42["tiki_sold"]
        etsy_favorers = (int(st["etsy_favorers"]) if st else 0) + f42["etsy_reviews"]
        etsy_listings = (int(st["etsy_listings"]) if st else 0) + f42["etsy_hits"]
        sellers_real = len(all_sellers)
        all_prices = (st["prices"] if st else []) + plat_prices + f42["prices"]
        avg_price = int(round(sum(all_prices) / len(all_prices), -3)) if all_prices else None

        plats_in_kw = set(st["platforms"]) if st else set()
        platform_counts: Dict[str, int] = dict(st["platform_counts"]) if st else {}
        if plat_hits > 0:
            plats_in_kw.add("VietCraft")
            platform_counts["VietCraft"] = platform_counts.get("VietCraft", 0) + plat_hits
        if f42["etsy_hits"] > 0:
            plats_in_kw.add("Etsy")
            platform_counts["Etsy"] = platform_counts.get("Etsy", 0) + f42["etsy_hits"]
        if f42["tiki_hits"] > 0:
            plats_in_kw.add("Tiki")
            platform_counts["Tiki"] = platform_counts.get("Tiki", 0) + f42["tiki_hits"]

        raw_rows.append({
            "idx": idx, "tag": tag, "sold_real": sold_real, "sellers_real": sellers_real,
            "etsy_favorers": etsy_favorers, "etsy_listings": etsy_listings, "n_obs": n_obs,
            "avg_price": avg_price,
            "l_type": st["listing_type"] if st else "physical",
            "custom": bool(st["customizable"]) if st else False,
            "platforms": sorted(plats_in_kw), "platform_counts": platform_counts,
            "pod_count": int(st["pod_count"]) if st else 0,
            "customizable_count": int(st["customizable_count"]) if st else 0,
            "trend_match": match_kind,
            "matched_key": matched_key if match_kind == "exact" else None,
            "trend_vals": trend_vals if match_kind == "exact" else [],
            "trend_points": pts if match_kind == "exact" else [],
            "plat_hits": plat_hits,
            "onsite_searches": onsite_map.get(tag, 0),
        })

    # 3. Chấm điểm thống nhất 50% Sức cầu + 50% Dư địa/Shop
    scored_list = score_opportunity_keywords(raw_rows, as_of=today)

    # 4. Đối chiếu trực tiếp với sản phẩm hiện tại (bộ so khớp của Kế hoạch Cao điểm)
    prod_item = build_product_index([product])[0]

    out: List[Dict[str, Any]] = []
    for row, sc in zip(raw_rows, scored_list):
        tag = row["tag"]
        onsite_searches = row["onsite_searches"]
        n_obs = row["n_obs"]
        sold_real = row["sold_real"]
        sellers_real = row["sellers_real"]
        etsy_favorers = row["etsy_favorers"]
        etsy_listings = row["etsy_listings"]
        match_kind = row["trend_match"]
        matched_key = row["matched_key"]
        score = sc["keyword_score"]
        trend_norm = sc["trend_index_norm"]
        trend_raw = sc["trend_index_raw"]
        has_exact_trend = match_kind == "exact" and trend_norm is not None

        # Chỉ giữ lại những từ khóa thực sự có tín hiệu (thị trường, tìm kiếm sàn, Trends, hoặc sản phẩm cùng loại)
        if n_obs == 0 and onsite_searches == 0 and not has_exact_trend:
            continue

        already_tagged = _has_exact_tag(tag, prod_item["tags_exact"])
        is_pending = already_tagged and tag in pending_names
        matched_by = None
        for variant, synonym in keyword_variants(tag):
            where = _match_where(variant, prod_item, allow_coverage=synonym is None)
            if where:
                matched_by = where if synonym is None else f"{where}, đồng nghĩa «{synonym}»"
                break
        covered = already_tagged or matched_by in ("thẻ", "tên", "tên + thẻ")

        if already_tagged:
            kw_action = {
                "type": "already_tagged",
                "label": "Đã gắn (Chờ duyệt)" if is_pending else "Đã gắn",
                "priority": "normal",
            }
        else:
            kw_action = {
                "type": "attach_tag",
                "label": "Gắn thẻ",
                "priority": "high" if ((score is not None and score >= 60) or onsite_searches > 0) else "normal",
            }

        if sold_real > 0:
            display_vol, volume_basis = sold_real, "listing_sales"
            vol_level = "high" if sold_real >= 500 else ("medium" if sold_real >= 100 else "low")
        elif etsy_favorers > 0:
            display_vol, volume_basis = etsy_favorers, "etsy_engagement"
            vol_level = "high" if etsy_favorers >= 200 else ("medium" if etsy_favorers >= 40 else "low")
        elif has_exact_trend and trend_norm is not None:
            display_vol, volume_basis = int(round(trend_norm)), "trends_index"
            vol_level = "high" if trend_norm >= 60 else ("medium" if trend_norm >= 30 else "low")
        else:
            display_vol, volume_basis = onsite_searches, "insufficient"
            vol_level = "high" if onsite_searches >= 10 else ("medium" if onsite_searches >= 3 else "low")

        comp_level = "low" if sellers_real <= 5 else ("medium" if sellers_real <= 15 else "high")
        if score is None:
            conf = "preliminary"
        elif sold_real >= 50 and n_obs >= 8 and not ext_data_stale:
            conf = "high"
        elif n_obs >= 3 or etsy_favorers >= 30:
            conf = "fair"
        else:
            conf = "preliminary"

        sources: List[str] = []
        if "Tiki" in row["platforms"]:
            sources.append("Tiki (listing hoạt động thu thập ≤ 30 ngày)")
        if "Etsy" in row["platforms"] or etsy_listings > 0:
            sources.append("Etsy Open API v3 (num_favorers, views, tags)")
        if "VietCraft" in row["platforms"] or row["plat_hits"] > 0:
            sources.append("VietCraft Live (sản phẩm cùng loại trên sàn)")
        if onsite_searches > 0:
            sources.append(f"Tìm kiếm trên VietCraft 30 ngày ({onsite_searches} lượt)")
        if has_exact_trend:
            sources.append("Google Trends Việt Nam (52 tuần đến hiện tại)")
        if not sources:
            sources.append("Tín hiệu tìm kiếm sản phẩm cùng danh mục")

        how_obtained = (
            f"Tổng hợp & khử trùng từ {n_obs} listing ({sellers_real} shop trên "
            f"{', '.join(row['platforms']) or 'đa sàn'}, {sold_real:,} lượt bán"
            f"{f', {etsy_favorers:,} thích Etsy' if etsy_favorers > 0 else ''})."
            if n_obs > 0
            else f"Đo từ {onsite_searches} lượt tìm kiếm trên VietCraft trong 30 ngày qua."
        )
        breakdown = sc["score_breakdown"]
        sps = sc["sales_per_shop"]
        sps_note = f", bình quân ~{sps:g} cầu/shop" if sps is not None else ""
        conf_reason = (
            f"Đo từ {n_obs} listing đã khử trùng ({sellers_real} shop duy nhất, sức cầu quy đổi {sc['effective_demand']:g}{sps_note})."
            if n_obs >= 1
            else f"Gợi ý từ tìm kiếm thực tế trên sàn ({onsite_searches} lượt)."
        )

        p_counts: Dict[str, int] = row["platform_counts"]
        pod_cnt = int(row["pod_count"])
        cust_cnt = int(row["customizable_count"])
        out.append({
            "id": stable_id("f29kw", prod_cat or "all", tag),
            "tag": tag,
            "origins": origins_by_tag.get(tag, []),
            "origin_labels": [ORIGIN_LABELS[o] for o in origins_by_tag.get(tag, []) if o in ORIGIN_LABELS],
            "volume": display_vol,
            "sold_count_real": sold_real,
            "etsy_favorers": etsy_favorers,
            "etsy_listings": etsy_listings,
            "effective_demand": sc["effective_demand"],
            "sales_per_shop": sps,
            "onsite_searches": onsite_searches,
            "trend_index": trend_norm,
            "trend_index_raw": trend_raw,
            "trend_stale_days": sc.get("trend_stale_days"),
            "volume_level": vol_level,
            "competition": sellers_real,
            "competition_level": comp_level,
            "keyword_score": score,
            "score_basis": sc["score_basis"],
            "score_breakdown": breakdown,
            "listing_type": row["l_type"],
            "customizable": row["custom"],
            "source_breakdown": {
                "total_listings": n_obs,
                "pod_count": pod_cnt,
                "pod_pct": round((pod_cnt / n_obs) * 100.0, 1) if n_obs > 0 else 0.0,
                "customizable_count": cust_cnt,
                "customizable_pct": round((cust_cnt / n_obs) * 100.0, 1) if n_obs > 0 else 0.0,
                "by_platform": [
                    {"platform": p, "count": c, "pct": round((c / n_obs) * 100.0, 1) if n_obs > 0 else 0.0}
                    for p, c in sorted(p_counts.items(), key=lambda x: (-x[1], x[0]))
                ],
            },
            "avg_price_vnd": row["avg_price"],
            "search_wow_pct": sc["search_wow_pct"],
            "trend_match": match_kind,
            "trend_series_used": matched_key,
            "volume_basis": volume_basis,
            "platforms": row["platforms"],
            "already_tagged": already_tagged,
            "is_pending": is_pending,
            "matched_by": matched_by,
            "covered": covered,
            "action": kw_action,
            "evidence": {
                "id": "ev_" + stable_id("f29kw", prod_cat or "all", tag),
                "definition": f"Điểm cơ hội cho thẻ tag '{tag}' theo công thức thống nhất: 50% Sức cầu + 50% Dư địa/Shop.",
                "sources": sources,
                "howObtained": how_obtained,
                "period": [f"Listing ≤ {EXTERNAL_FRESHNESS_DAYS}d · Tìm kiếm 30d", today.strftime("%Y-%m-%d")],
                "n": max(n_obs, onsite_searches),
                "formula": breakdown["formula_text"],
                "confidence": conf,
                "confidenceReason": conf_reason,
                "mayBeWrongBecause": [
                    "Quy đổi thống nhất: 1 lượt bán (Tiki/VietCraft) = 1 cầu; 10 lượt thích Etsy = 1 cầu.",
                    "Chỉ nên gắn thẻ tag thực sự đúng với chất liệu, kiểu dáng và công dụng của sản phẩm.",
                ],
                "updatedAt": today.strftime("%Y-%m-%d"),
            },
        })

    out.sort(
        key=lambda x: (
            x["keyword_score"] is not None,
            x["keyword_score"] if x["keyword_score"] is not None else -1,
            x["onsite_searches"],
            x["sold_count_real"],
            x["etsy_favorers"],
            x["competition"],
        ),
        reverse=True,
    )
    return out[:MAX_KEYWORDS]
