"""
F42 Smart Suggestion — điều phối 4 khối: danh mục, giá, tag, nội dung.

Nguyên tắc giá (spec F42): mọi mức giá phải có căn cứ dữ liệu thật.
  1. Sản phẩm tương đồng (kNN TF-IDF trên tập TMĐT + sản phẩm đang bán trên sàn)
  2. Sản phẩm có tên tương tự đang bán trên sàn VietCraft (giá thật từ product_variants)
  3. Phân vị giá cả danh mục trên sàn
  4. Cost-Plus từ giá vốn seller nhập
  5. Không gợi ý (nói rõ thiếu dữ liệu)
Gemini KHÔNG định giá; chỉ viết tiêu đề / mô tả / tag và mọi nội dung đều qua content_validator.
"""

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set
from pymongo import MongoClient

from app.config import settings
from app.services.f42 import config
from app.services.f42.ai_engine import MarketAIAdvisor
from app.services.f42.comparable_pricing import ComparableEstimate, ComparableIndex, _contains, _head_tokens, _prep, _type_head, item_key
from app.services.f42.content_validator import validate_content
from app.services.f42.context_resolver import ContextResolver
from app.services.f42.external_market import ExternalMarketProvider
from app.services.f42.link_check import dead_urls
from app.services.f42.llm_filter import off_type_titles
from app.services.f42.pricing_engine import (
    build_cost_analysis,
    compute_pricing,
    detect_material,
    fetch_prices_from_db,
    SOURCE_LABELS,
    sample_listings,
    pricing_from_comparables,
    round_price,
)
from app.services.f42.vi_text import clean_tokens, contains_phrase_lenient, strip_accents
from app.services.f42.schemas import (
    CategoryCandidate,
    CategoryResult,
    ComparableItem,
    ContentResult,
    DescriptionStructure,
    MetaResult,
    PriceRange,
    PricingResult,
    SpecItem,
    SuggestionRequest,
    TagItem,
    TagResult,
    TitleItem,
    UnifiedSuggestionResponse,
)
from app.services.f42.market_aggregator import MarketDataAggregator
from app.services.f42.market_crawler import fetch_on_demand, record_seller_query
from app.services.f42.etsy_crawler import fetch_etsy_on_demand
from app.services.f42.trend_signal import apply_demand, demand_signal
from app.services.f42.input_parser import ParsedInput, parse_seller_input, without_colors
from app.services.f42.tag_mining import fetch_tags_from_db
from app.services.f42.tag_curator import curate_tags, normalize_tag

TAG_SUGGEST_COUNT = 30  # không giới hạn thực tế: mọi thẻ đúng sản phẩm đều đưa ra, ưu tiên từ khóa hot rồi thẻ trong kho
from app.services.f42.title_builder import drop_filler, fill_titles, title_keywords

logger = logging.getLogger(__name__)

# Gọi Gemini song song với bước so giá (hai việc độc lập, Gemini mất ~4s)
_GEMINI_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="f42-gemini")
# Đọc dữ liệu / cào theo yêu cầu: các việc độc lập chạy song song thay vì nối tiếp
_IO_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="f42-io")

_client_live: Optional[MongoClient] = None
_cached_categories: List[Dict[str, Any]] = []
_cached_categories_ts: float = 0.0
_cached_banned: Set[str] = set()
_cached_banned_ts: float = 0.0
CACHE_TTL = 300.0  # 5 phút
DEFAULT_CATEGORY_NAME = "Sản phẩm"


def _get_mongo_client() -> Optional[MongoClient]:
    global _client_live
    if _client_live is None and settings.MONGO_URI:
        try:
            _client_live = MongoClient(settings.MONGO_URI, serverSelectionTimeoutMS=3000, maxPoolSize=5)
        except Exception as exc:
            logger.warning("f42.mongo_connect_failed", extra={"error": str(exc)})
    return _client_live


def _get_live_db():
    client = _get_mongo_client()
    if client:
        try:
            return client[settings.MONGO_DB_LIVE]
        except Exception:
            pass
    return None


def _get_data_db():
    client = _get_mongo_client()
    if client:
        try:
            return client[settings.MONGO_DB_DATA]
        except Exception:
            pass
    return None


def _get_categories(db_live) -> List[Dict[str, Any]]:
    global _cached_categories, _cached_categories_ts
    now = time.time()
    if _cached_categories and now - _cached_categories_ts < CACHE_TTL:
        return _cached_categories
    if db_live is not None:
        try:
            cats = list(db_live["categories"].find({"is_active": {"$ne": False}}, {"_id": 1, "name": 1}))
            if cats:
                _cached_categories = cats
                _cached_categories_ts = now
                return cats
        except Exception:
            pass
    return _cached_categories


def _get_banned_keywords(db_live) -> Set[str]:
    global _cached_banned, _cached_banned_ts
    now = time.time()
    if _cached_banned and now - _cached_banned_ts < CACHE_TTL:
        return _cached_banned
    if db_live is not None:
        try:
            banned = {
                str(x.get("keyword", "")).lower().strip()
                for x in db_live["banned_keywords"].find({}, {"keyword": 1})
                if x.get("keyword")
            }
            if banned:
                _cached_banned = banned
                _cached_banned_ts = now
                return banned
        except Exception:
            pass
    return _cached_banned


def _build_full_seo_description_text(desc_obj: Any) -> str:
    """Ghép bài mô tả cho FE. Chỉ gồm những gì đã có — không chèn cam kết/chính sách mặc định.
    Không lặp tên (đã có ô riêng) và không thêm mục hashtag (sàn có ô thẻ riêng)."""
    intro = getattr(desc_obj, "intro", "") or ""
    specs = getattr(desc_obj, "specs", []) or []
    highlights = getattr(desc_obj, "highlights", []) or []
    care_guide = getattr(desc_obj, "care_guide", None)
    styling_tips = getattr(desc_obj, "styling_tips", None)
    order_notes = getattr(desc_obj, "order_notes", None)

    sections: List[str] = []
    if intro:
        sections.append(f"Thông tin sản phẩm\n{intro}")
    if specs:
        sections.append("Thông số\n" + "\n".join(f"  • {s.label}: {s.value}" for s in specs))
    if highlights:
        sections.append("Điểm nổi bật\n" + "\n".join(f"  • {h}" for h in highlights))
    if care_guide:
        sections.append(f"Hướng dẫn bảo quản\n{care_guide}")
    if styling_tips:
        sections.append(f"Gợi ý phối đồ & sử dụng\n{styling_tips}")
    if order_notes:
        sections.append(f"Lưu ý khi đặt hàng\n{order_notes}")
    return "\n\n".join(sections).strip()


def _vote_category_from_comparables(
    est: Optional[ComparableEstimate], categories: List[Dict[str, Any]]
) -> Optional[CategoryResult]:
    """Khi tên danh mục không khớp tiêu đề, dùng danh mục của các sản phẩm tương đồng đang bán trên sàn."""
    if est is None or not est.category_votes:
        return None
    names = {str(c.get("_id")): c.get("name", "") for c in categories}
    votes = {cid: v for cid, v in est.category_votes.items() if cid in names}
    if not votes:
        return None
    total = sum(votes.values()) or 1.0
    ranked = sorted(votes.items(), key=lambda kv: kv[1], reverse=True)[:3]
    top_id, top_v = ranked[0]
    share = top_v / total
    if share < 0.5:
        return None
    return CategoryResult(
        resolved_id=top_id,
        resolved_name=names[top_id],
        source="comparables",
        candidates=[CategoryCandidate(id=cid, name=names[cid], score=round(v / total, 3)) for cid, v in ranked],
        needs_confirmation=share < 0.75,
    )


def _type_term(title: str, material: str = "") -> str:
    """Tên loại sản phẩm (giữ dấu) + chất liệu: "Váy đầm kiểu dáng đơn giản, màu be" -> "váy đầm"."""
    head = _type_head(_prep(title))
    words, i = [], 0
    for t in clean_tokens(title):
        if i < len(head) and _prep(t) == head[i]:
            words.append(t)
            i += 1
    if i < len(head) or not words:
        return ""
    if material and not contains_phrase_lenient(" ".join(words), material):
        words.append(material.lower())
    return " ".join(words)


def _resolve_pricing(
    comp_est: Optional[ComparableEstimate],
    internal_market: Dict[str, Any],
    category_id: Optional[str],
    db_live: Any,
    blank_cost: float,
    target_margin: Optional[float],
    material: Optional[str],
    has_model: bool = False,
    excluded: Optional[Set[str]] = None,
) -> PricingResult:
    """Một đường định giá duy nhất cho mọi nhánh (có hay không có Gemini)."""
    # 1. Sản phẩm tương đồng
    if comp_est is not None and comp_est.usable and comp_est.p50 > 0 and len(comp_est.comparables) >= 2:
        return pricing_from_comparables(comp_est, blank_cost=blank_cost, target_margin=target_margin)

    # Tên nêu mẫu cụ thể (OPPO Reno15 F, Vivobook 15) mà không có dữ liệu đúng mẫu: KHÔNG lấy giá "cùng tên
    # trên sàn"/"cả danh mục" — các bước đó gộp mọi hãng (OPPO bị định giá 29 triệu theo iPhone 17, 18 Pro Max)
    if has_model:
        return compute_pricing([], blank_cost=blank_cost, target_margin=target_margin)

    # 2. Sản phẩm cùng tên trên sàn VietCraft
    prices = internal_market.get("prices") or []
    if len(prices) >= config.MIN_SAMPLE_LOW:
        res = compute_pricing(prices, blank_cost=blank_cost, target_margin=target_margin)
        if res.method == "category_market":
            n = res.sample_size_after_outlier_filter
            res.method = "internal_similar"
            res.confidence = "medium" if n >= config.MIN_SAMPLE_HIGH else "low"
            res.mode = "market" if n >= config.MIN_SAMPLE_HIGH else "market_low_confidence"
            res.warnings = [w for w in res.warnings if "toàn bộ danh mục" not in w]
            if n < config.MIN_SAMPLE_HIGH:
                res.warnings.append("Có ít sản phẩm để so sánh, giá chỉ để tham khảo.")
            res.explanation = res.explanation.replace(
                "sản phẩm cùng danh mục trên sàn", "sản phẩm có tên tương tự đang bán trên sàn VietCraft"
            )
            res.source_label = f"{n} sản phẩm tương tự trên sàn VietCraft"
        return res

    # 3. Cả danh mục trên sàn → 4. Cost-Plus → 5. Không gợi ý (compute_pricing tự rẽ nhánh)
    cat_rows = fetch_prices_from_db(category_id, db_live, material) if category_id and db_live is not None else []
    if excluded:
        cat_rows = [r for r in cat_rows if item_key(r["title"]) not in excluded]
    res = compute_pricing([r["price"] for r in cat_rows], blank_cost=blank_cost, target_margin=target_margin)
    if res.method == "category_market" and res.market:
        res.comparables = sample_listings(cat_rows, res.market["p25"], res.market["p75"])
    return res


def _apply_quantity_and_condition(res: PricingResult, parsed: ParsedInput) -> None:
    """Combo N: giá thị trường tính cho 1 sản phẩm rồi nhân N. Hàng cũ: dữ liệu là hàng mới → cảnh báo."""
    if parsed.condition == "used":
        res.warnings.append(next(i for i in parsed.issues if i.startswith("Hàng đã qua sử dụng")))
    q = parsed.quantity
    if q <= 1 or res.suggested_price <= 0:
        return
    unit = res.suggested_price
    res.p25, res.p50, res.p75, res.p90 = (v * q for v in (res.p25, res.p50, res.p75, res.p90))
    res.price_points = [p * q for p in res.price_points]
    if res.market:
        res.market = {k: v * q for k, v in res.market.items()}
    res.suggested_price = unit * q
    res.suggested_range = PriceRange(low=res.suggested_range.low * q, high=res.suggested_range.high * q)
    res.explanation = (res.explanation or "") + (
        f" Đây là combo {q} sản phẩm: giá 1 sản phẩm khoảng {unit:,}đ × {q} = {unit * q:,}đ. "
        "Combo thường được giảm nhẹ so với mua lẻ để khuyến khích mua nhiều.").replace(",", ".")


def _apply_demand_signal(res: PricingResult, db_data: Any, title: str, blank_cost: float,
                         margin: Optional[float] = None) -> None:
    """Google Trends chỉ dịch giá đề xuất TRONG khoảng giá thị trường thật, không dùng cho Cost-Plus."""
    if res.method not in ("comparables", "internal_similar", "category_market") or res.suggested_price <= 0:
        return
    signal = demand_signal(db_data, title)
    if not signal:
        return
    out = apply_demand(res.p25, res.p50, res.p75, signal, round_price)
    price = out["price"]
    if blank_cost > 0:  # dịch xuống cũng không được thấp hơn giá cho biên lãi mong muốn
        m = config.DEFAULT_TARGET_MARGIN if margin is None else margin
        price = max(price, min(round_price(blank_cost * (1 + m)), res.p75))  # p75 < giá mục tiêu: đã dừng ở P75
    res.suggested_price = price
    res.explanation = (res.explanation or "") + out["note"]
    res.demand_signal = {**signal, "direction": out["direction"]}


_ENGINE_LABELS = {
    "comparables": "So với sản phẩm tương tự",
    "internal_similar": "Thống kê sản phẩm tương tự trên sàn VietCraft",
    "category_market": "Thống kê giá cả danh mục trên sàn",
    "cost_plus": "Ước tính theo giá vốn",
    "none": "Chưa đủ dữ liệu để gợi ý giá",
}

_GROWTH_LABELS = {
    "google_trends": "Google Trends",
    "google_suggest": "Gợi ý Google",
    "ai": "AI gợi ý",
    "detected": "Từ tên sản phẩm",
}


def _hot_title_keywords(comp_est: Optional[ComparableEstimate], query: str, category_name: str, keyword_data: Dict[str, Any],
                        title: str, seller_text: str, banned: Set[str]) -> List[str]:
    """Từ khóa đang hot để viết tên: Google (xu hướng + gợi ý tìm kiếm), bán chạy trên sàn, cụm hay dùng ở tin giống."""
    try:
        cands: List[str] = [*keyword_data.get("trend_keywords", [])[:5], *keyword_data.get("suggest_keywords", [])[:8]]
        cands += [it.get("keyword", "") for it in ExternalMarketProvider.get_lifted_keywords(category_name, query, top_n=12)]
        if comp_est is not None and comp_est.comparables:
            cands += [kw for kw, _, _ in ComparableIndex.mine_keywords(comp_est.comparables, query, top_n=8)]
        return title_keywords(cands, title, seller_text, banned)
    except Exception as exc:  # noqa: BLE001 — thiếu từ khóa hot thì viết tên như cũ
        logger.warning("f42.hot_keywords_failed: %s: %s", type(exc).__name__, exc)
        return []


def _dedup_key(tag: str) -> str:
    return strip_accents(tag).replace(" ", "")


class F42Orchestrator:
    """Bộ điều phối toàn diện cho F42 Smart Suggestion."""

    @classmethod
    def execute(
        cls,
        req: SuggestionRequest,
        db_live_override: Any = None
    ) -> UnifiedSuggestionResponse:
        start_time = time.time()
        db_live = None if db_live_override is False else (db_live_override if db_live_override is not None else _get_live_db())
        db_data = None if db_live_override is not None else _get_data_db()

        categories = _get_categories(db_live)
        banned = _get_banned_keywords(db_live)

        # Lọc tiêu đề seller gõ trước khi dùng: bỏ emoji/quảng cáo, chuẩn hoá cách viết, tách thuộc tính
        # (combo, hàng cũ, dung lượng, màu...) — chữ "giá rẻ, freeship" từng làm lệch kết quả so giá.
        parsed = parse_seller_input(req.get_title_or_keywords(), req.get_material())
        title_input = parsed.clean_title if parsed.raw_title else ""
        category_id_in = req.get_category_id()
        category_name_in = req.get_category_name()
        material_in = req.get_material()
        blank_cost = req.get_blank_cost()
        commission = req.get_commission_percent()
        # Giá phôi quy về giá NIÊM YẾT (khách trả): seller còn bị trừ phí sàn nên giá sàn phải cao hơn tương ứng
        list_cost = blank_cost * (1 + commission / 100)
        target_margin = req.get_target_margin()
        is_pod = (req.product_type or req.productType or "").strip().lower() == "pod"
        extra_attr = "; ".join(x for x in (
            req.extra_attributes or "",
            parsed.attribute_text(),
            "Sản phẩm in theo yêu cầu (POD), thiết kế riêng" if is_pod else "",
        ) if x)
        # Tiêu đề seller nhập = từ khóa cho lượt cào giá kế tiếp (lấp ngành hàng dữ liệu cũ còn thiếu)
        record_seller_query(db_data, title_input)

        # Tự điền chất liệu nếu seller để trống nhưng tiêu đề có nêu rõ
        effective_material = material_in or detect_material(title_input)

        # So giá theo 1 sản phẩm (bỏ "combo 2", "cũ 99%"), không chèn nhãn thuộc tính vào câu tìm kiếm
        combined_query = parsed.pricing_query
        if effective_material and not contains_phrase_lenient(combined_query, effective_material):
            combined_query = f"{combined_query} {effective_material}".strip()
        if req.extra_attributes:
            combined_query = f"{combined_query} {req.extra_attributes}".strip()
        seller_text = " ".join(x for x in (title_input, material_in, extra_attr, category_name_in or "") if x)

        # ---------------- Khối 0: dữ liệu ----------------
        trends_future = _IO_POOL.submit(
            MarketDataAggregator.fetch_google_trending_data,
            query=without_colors(title_input) or category_name_in or "", category_name=category_name_in or "", db_data=db_data
        )
        internal_market = MarketDataAggregator.fetch_internal_platform_data(
            title=title_input, category_name=category_name_in or "", db_live=db_live
        )
        # Google gợi ý không trả gì cho câu dài có màu ("quần dài ống rộng màu trắng và nâu"): tìm theo tên không màu
        keyword_data = trends_future.result()

        use_gemini = MarketAIAdvisor.is_gemini_available() and bool(title_input) and not req.pricing_only

        excluded = {item_key(t) for t in req.excluded_comparables if t.strip()}
        comp_est: Optional[ComparableEstimate] = None
        model_sig: List[str] = []
        try:
            index = ComparableIndex.get(db_data)
            if index is not None and combined_query and not req.description_only:
                index.refresh_live(db_live)
                index.refresh_market(db_data)
                dead = dead_urls if config.LINK_CHECK_ENABLED else None
                comp_est = index.estimate(combined_query, dead=dead)
                # Chưa có dữ liệu hoặc căn cứ yếu: cào Tiki ngay rồi tính lại. Tiêu đề nêu đúng mẫu
                # (iPhone 18 Pro Max) thì tìm theo tên mẫu — "điện thoại iphone..." Tiki trả cả Realme, Redmi.
                model_sig = index.model_signature(title_input)
                search_term = " ".join(model_sig) or without_colors(title_input)
                if not comp_est.usable or comp_est.confidence == "low":
                    crawl_started = datetime.now(timezone.utc) - timedelta(seconds=5)
                    # Tiêu đề dài ("váy đầm kiểu dáng đơn giản, màu be") Tiki/Etsy tìm ra ít: cào thêm theo tên loại
                    type_term = "" if model_sig else _type_term(title_input, effective_material)
                    jobs = [_IO_POOL.submit(fetch_on_demand, db_data, search_term),
                            _IO_POOL.submit(fetch_etsy_on_demand, db_data, type_term or search_term)]
                    if type_term and type_term != search_term:
                        jobs.append(_IO_POOL.submit(fetch_on_demand, db_data, type_term))
                    crawled = False
                    for job in jobs:   # đợi đủ cả ba; một nguồn lỗi không làm hỏng nguồn khác
                        try:
                            crawled = bool(job.result()) or crawled
                        except Exception as exc:  # noqa: BLE001
                            logger.warning("f42.on_demand_failed: %s: %s", type(exc).__name__, exc)
                    if crawled:
                        # Chỉ gộp các tin vừa cào (nạp lại toàn bộ qua Atlas từng mất 20–50s)
                        index.merge_market_since(db_data, crawl_started)
                        comp_est = index.estimate(combined_query, dead=dead)
                # Bỏ tin người bán bỏ chọn và tin AI thấy khác loại rồi tính lại trên phần còn lại
                judge = ((lambda titles: off_type_titles(parsed.pricing_query, titles))
                         if config.LLM_FILTER_ENABLED else None)
                if excluded or judge:
                    comp_est = index.estimate(combined_query, excluded=excluded, judge=judge, dead=dead)
                # Chữ màu làm loãng độ giống nên không ra giá: tính lại không kèm màu (có giá rồi thì giữ nguyên)
                plain = without_colors(combined_query)
                if not comp_est.usable and plain != combined_query:
                    retry = index.estimate(plain, excluded=excluded, judge=judge, dead=dead)
                    comp_est = retry if retry.usable else comp_est
        except Exception as exc:
            # In cả lý do ra console: chỉ ghi tên sự kiện thì không ai biết vì sao giá ra "chưa đủ dữ liệu"
            logger.warning("f42.comparables_failed: %s: %s", type(exc).__name__, exc, extra={"error": str(exc)})
        removed = excluded | (comp_est.removed if comp_est else set())
        if removed:
            internal_market = MarketDataAggregator.fetch_internal_platform_data(
                title=title_input, category_name=category_name_in or "", db_live=db_live, excluded=removed
            )
        detected_product = comp_est.detected_product if comp_est else None
        detected_brand = comp_est.detected_brand if comp_est else None

        # ---------------- Gemini (chỉ nội dung) ----------------
        hot = _hot_title_keywords(comp_est, combined_query, category_name_in or "", keyword_data, title_input,
                                  seller_text, banned)
        ai_data: Optional[Dict[str, Any]] = None
        ai_errors: List[str] = []
        if use_gemini:
            try:
                for attempt in range(2):  # mô tả bị lọc hết (nêu công dụng chưa ghi...) thì viết lại 1 lần
                    raw = MarketAIAdvisor.call_gemini_analysis(
                        title=title_input,
                        category_name=category_name_in or "",
                        material=material_in,
                        blank_cost=blank_cost,
                        extra_attributes=extra_attr,
                        internal_data_summary=internal_market.get("summary_text", ""),
                        google_trends_summary=keyword_data.get("summary_text", ""),
                        hot_keywords=hot,
                        write_description=not req.skip_description,
                    )
                    if not raw:
                        break
                    ai_data, ai_errors = validate_content(
                        raw, seller_text, banned, material_declared=bool(material_in)
                    )
                    if ai_errors:
                        logger.info("f42.content_validation", extra={"errors": ai_errors[:20]})
                    if req.skip_description or (ai_data.get("description") or {}).get("intro"):
                        break
                if ai_data:
                    if len(ai_data.get("titles") or []) < 2:
                        ai_data = None  # quá ít tiêu đề hợp lệ → dùng nội dung dự phòng
                    else:
                        ai_data["titles"] = fill_titles(
                            drop_filler(ai_data["titles"], seller_text), title_input, hot, seller_text, banned)
            except Exception as exc:
                logger.warning("f42.gemini_failed", extra={"error": str(exc)})
                ai_data = None

        # ---------------- Khối 1: danh mục ----------------
        try:
            category_res = ContextResolver(categories).resolve(
                category_id=category_id_in, category_name=category_name_in, user_title=title_input
            )
        except Exception:
            category_res = CategoryResult(
                resolved_id=category_id_in, resolved_name=category_name_in, source="fallback", needs_confirmation=True
            )
        if category_res.source != "seller_selected" and (category_res.resolved_id is None or category_res.needs_confirmation):
            voted = _vote_category_from_comparables(comp_est, categories)
            if voted is not None and (
                category_res.resolved_id is None or voted.resolved_id == category_res.resolved_id
                or not category_res.candidates or voted.candidates[0].score > category_res.candidates[0].score
            ):
                category_res = voted
        if category_res.resolved_id is None and ai_data and ai_data.get("detected_category"):
            # Chỉ là tên gợi ý, seller phải xác nhận
            category_res.resolved_name = str(ai_data["detected_category"])
            category_res.source = "llm_gemini"
            category_res.needs_confirmation = True

        effective_category_id = category_res.resolved_id
        effective_category_name: str = category_res.resolved_name or category_name_in or detected_product or ""

        # ---------------- Khối 2: giá ----------------
        try:
            pricing_res = _resolve_pricing(
                comp_est, internal_market, effective_category_id, db_live,
                list_cost, target_margin, effective_material or None, has_model=bool(model_sig), excluded=removed,
            )
        except Exception as exc:
            logger.warning("f42.pricing_failed", extra={"error": str(exc)})
            pricing_res = compute_pricing([], blank_cost=list_cost, target_margin=target_margin)
        pricing_res.detected_product = pricing_res.detected_product or detected_product
        pricing_res.detected_brand = pricing_res.detected_brand or detected_brand
        if comp_est and comp_est.ai_removed:
            pricing_res.explanation = (pricing_res.explanation or "") + f" Đã bỏ {comp_est.ai_removed} tin không cùng loại."
        _apply_demand_signal(pricing_res, db_data, title_input, list_cost, target_margin)
        _apply_quantity_and_condition(pricing_res, parsed)
        pricing_res.cost_analysis = build_cost_analysis(pricing_res, blank_cost, commission, target_margin, parsed.quantity)

        # ---------------- Khối 3: tag ----------------
        try:
            tag_res = fetch_tags_from_db(effective_category_id, db_live, banned)
        except Exception:
            tag_res = TagResult(items=[], basis="popular_tags_internal", sample_size=0)
        for item in tag_res.items:
            item.source = "vietcraft"
        # Thẻ trong kho chỉ dùng khi hợp sản phẩm: mọi chữ đều có trong tên/thông tin seller ghi hoặc là từ khóa hot
        # ("đầm dài" ok; "đầm cúp ngực" bỏ khi seller không ghi "cúp ngực")
        seller_words = set(_prep(seller_text).split())
        hot_keys = {_prep(k) for k in hot}
        tag_res.items = [it for it in tag_res.items
                         if _prep(normalize_tag(it.tag)) in hot_keys or set(_prep(normalize_tag(it.tag)).split()) <= seller_words]

        seen_tags = {_dedup_key(t.tag) for t in tag_res.items}

        def _add(items: List[TagItem], kw: str, **kw_args: Any) -> None:
            key = _dedup_key(kw)
            if kw and key and key not in seen_tags and kw.lower() not in banned:
                seen_tags.add(key)
                items.append(TagItem(tag=kw, **kw_args))

        front: List[TagItem] = []
        if ai_data:
            for t in ai_data.get("tags") or []:
                _add(front, t, score=1.0, freq=0, source="ai")
        try:
            if comp_est is not None and comp_est.comparables:
                for kw, score, freq in ComparableIndex.mine_keywords(comp_est.comparables, combined_query, top_n=6):
                    _add(front, kw, score=score, freq=freq, source="comparables")
        except Exception:
            pass
        back: List[TagItem] = []
        try:
            # Từ khoá bán chạy của CẢ nhóm ngành (vd "accessories" = phụ kiện thời trang) chỉ giữ khi nói
            # đúng loại sản phẩm — trước đây "Ốp lưng điện thoại" nhận thẻ "Tập Khăn", "Bdn01 54X54Cm".
            head = " ".join(_head_tokens(_prep(title_input or "")))
            for it in ExternalMarketProvider.get_lifted_keywords(effective_category_name, combined_query, top_n=12):
                kw = it.get("keyword", "")
                if head and _contains(_prep(kw), head):
                    _add(back, kw, score=float(it.get("lift", 1.0)), freq=int(it.get("freq", 0)), source="external_market")
        except Exception:
            pass
        for kw in keyword_data.get("trend_keywords", [])[:5]:
            _add(back, kw, score=1.0, freq=0, source="google_trends")
        for kw in keyword_data.get("suggest_keywords", [])[:5]:
            _add(back, kw, score=0.5, freq=0, source="google_suggest")
        detected_items = [TagItem(tag=t, score=1.0, freq=0, source="detected")
                          for t in (detected_product, effective_material) if t]
        hot_items = [TagItem(tag=k, score=1.0, freq=0, source="hot_trend") for k in hot]
        all_items = detected_items + hot_items + front + tag_res.items + back

        # Chỉ giữ thẻ ngắn, đúng sản phẩm seller đăng (bỏ cụm cắt dở, thẻ toàn sàn lạc loại, cụm Google dài)
        kept = curate_tags([it.tag for it in all_items], title_input, product=detected_product,
                           material=effective_material, brand=pricing_res.detected_brand, banned=banned,
                           max_tags=TAG_SUGGEST_COUNT)
        by_key = {}
        for it in all_items:
            by_key.setdefault(_prep(normalize_tag(it.tag)), it)
        tag_res.items = []
        for t in kept:
            it = by_key.get(_prep(t)) or TagItem(tag=t, score=1.0, freq=0, source="detected")
            it.tag = t
            tag_res.items.append(it)
        suggested_tags_list = list(kept)

        # ---------------- Khối 4: nội dung ----------------
        if ai_data:
            content_res = MarketAIAdvisor.build_content_result(ai_data, title_input=title_input, source="llm_gemini")
            if ai_errors:
                content_res.warnings.append(
                    f"Đã loại {len(ai_errors)} chi tiết được tự thêm mà bạn chưa khai báo (chất liệu, cam kết...)."
                )
        else:
            sem_res = MarketAIAdvisor.semantic_fallback_analysis(
                title=title_input or effective_category_name,
                category_name=effective_category_name,
                material=effective_material or "",
                blank_cost=blank_cost,
                extra_attributes=extra_attr,
            )
            sem_res["titles"] = fill_titles(sem_res.get("titles") or [], title_input, hot, seller_text, banned)
            content_res = MarketAIAdvisor.build_content_result(
                sem_res, title_input=title_input or effective_category_name, source="fallback"
            )

        elapsed_ms = int((time.time() - start_time) * 1000)
        meta_res = MetaResult(elapsed_ms=elapsed_ms, cache_hit=False)

        # ---------------- Tương thích FE ----------------
        suggested_titles_list: List[str] = [t.text for t in content_res.titles] or [title_input or effective_category_name]

        rec_price = pricing_res.suggested_price
        # Chỉ tính lợi nhuận khi có giá vốn thật — không tự đặt % lợi nhuận
        # Tiền lời thật = số seller nhận sau khi trừ phí sàn − giá phôi
        rec_markup = max(0, round(rec_price / (1 + commission / 100)) - int(blank_cost)) if (blank_cost > 0 and rec_price > 0) else 0

        # Bằng chứng: ưu tiên chính các sản phẩm làm căn cứ giá, sau đó là tham khảo
        merged_comps: List[ComparableItem] = list(pricing_res.comparables)
        seen_titles = {c.title for c in merged_comps}
        extra_comps: List[ComparableItem] = []
        if comp_est and comp_est.comparables:
            for c in comp_est.comparables:
                # Etsy không được dùng để tính giá thì cũng không bày làm minh chứng (giá quốc tế, lệch xa)
                if c.source == "etsy" and pricing_res.method != "comparables":
                    continue
                if c.title[:140] not in seen_titles:
                    seen_titles.add(c.title[:140])
                    extra_comps.append(ComparableItem(
                        title=c.title[:140], price=int(round(c.price)), similarity=round(c.similarity, 2),
                        source=SOURCE_LABELS.get(c.source, "Thị trường TMĐT"), sold=int(c.sold or 0), url=c.url,
                    ))
        # Tin "cùng tên trên sàn" chỉ khớp 2-3 chữ đầu ("điện thoại" = mọi hãng): chỉ hiện khi giá lấy từ chúng
        for ic in (internal_market.get("comparables") or []) if pricing_res.method == "internal_similar" else []:
            if ic["title"][:140] not in seen_titles:
                seen_titles.add(ic["title"][:140])
                extra_comps.append(ComparableItem(
                    title=ic["title"][:140], price=ic["price"], similarity=ic.get("similarity"),
                    source=ic.get("source", "Sàn VietCraft"), url=ic.get("url"),
                ))
        pricing_res.comparables = (merged_comps + extra_comps)[:6]

        sample_n = pricing_res.sample_size_after_outlier_filter  # SỐ MẪU THẬT làm căn cứ giá
        market_range = pricing_res.market or {}
        displayed_range = {
            "low": market_range.get("p25", pricing_res.suggested_range.low),
            "median": market_range.get("p50", pricing_res.p50 or rec_price),
            "high": market_range.get("p75", pricing_res.suggested_range.high),
            "premium": market_range.get("p90", pricing_res.p90 or pricing_res.suggested_range.high),
        }
        is_ai_live = bool(ai_data)
        ai_engine_status = {
            "is_ai_live": is_ai_live,
            "engine": pricing_res.method,
            "content_engine": "gemini" if is_ai_live else "fallback",
            "engine_label": _ENGINE_LABELS.get(pricing_res.method, "Chưa đủ dữ liệu"),
            "pricing_method": pricing_res.method,
            "source_label": pricing_res.source_label or "Chưa đủ dữ liệu",
            "market_sample_count": sample_n,
            "notice": (
                "" if is_ai_live
                else "Tên và mô tả đang ở dạng cơ bản, bạn hãy bổ sung chi tiết trước khi đăng."
            ),
        }

        pricing_insight_compat = {
            "recommended_price": rec_price,
            "recommended_markup": rec_markup,
            "price_range": displayed_range,
            "market_sample_count": sample_n,
            "summary": pricing_res.explanation,
            "method": pricing_res.method,
            "source_label": pricing_res.source_label or "Chưa đủ dữ liệu",
            "confidence": pricing_res.confidence,
            "warnings": pricing_res.warnings,
            "detected_product": pricing_res.detected_product,
            "detected_brand": pricing_res.detected_brand,
            "demand_signal": pricing_res.demand_signal,
            "comparables": [c.model_dump() for c in pricing_res.comparables],
            "price_points": pricing_res.price_points,
            "market_signals": keyword_data.get("search_signals", []),
            "cost_analysis": pricing_res.cost_analysis,
            "evidence_stats": {
                "sample_size": sample_n,
                "p25": displayed_range["low"],
                "p50": displayed_range["median"],
                "p75": displayed_range["high"],
                "p90": displayed_range["premium"],
                "blank_cost": int(blank_cost) if blank_cost > 0 else 0,
                "profit": rec_markup,
                "profit_margin_pct": round(rec_markup / rec_price * 100, 1) if rec_price > 0 and rec_markup > 0 else 0,
            },
            "ai_engine_status": ai_engine_status,
        }

        trending_keywords_compat = []
        for item in tag_res.items:
            src = getattr(item, "source", "internal")
            if src in _GROWTH_LABELS:
                growth = _GROWTH_LABELS[src]
            elif item.freq > 0:
                growth = f"{item.freq} sp"
            else:
                growth = ""
            trending_keywords_compat.append({
                "keyword": item.tag,
                "growth": growth,
                "demand_index": min(100.0, round(item.score * 10, 1)),
                "gap_score": min(100.0, round(item.score * 8, 1)),
                "is_hot": src == "google_trends",
                "tag_id": None,
                "source": src,
                "frequency": item.freq,
            })

        full_desc_text = _build_full_seo_description_text(content_res.description)

        return UnifiedSuggestionResponse(
            input_analysis=parsed.to_dict(),
            category=category_res,
            pricing=pricing_res,
            tags=tag_res,
            content=content_res,
            meta=meta_res,
            category_detected=category_res.resolved_name or effective_category_name or "",
            product_type=req.product_type or req.productType or "general",
            noun=detected_product or (title_input.split()[0].title() if title_input else "Sản Phẩm"),
            suggested_titles=suggested_titles_list,
            pricing_insight=pricing_insight_compat,
            trending_keywords=trending_keywords_compat,
            suggested_tags=suggested_tags_list[:10],
            seo_description=full_desc_text,
            detected_material=effective_material or None,
            detected_product=detected_product,
            detected_brand=pricing_res.detected_brand,
            ai_engine_status=ai_engine_status,
        )
