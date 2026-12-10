import logging
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT_DIR = Path(__file__).resolve().parents[3]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from fastapi import APIRouter

from app.api.v1._live import db_live, la_shop_live, san_pham_live
from app.api.v1._mart import db
from app.api.v1._template import CurrentShop, build_meta, ok
from app.core import calendar_vn
from app.core.category_groups import GROUP_LABELS, detect_shop_group
from app.core.redis_cache import cache_get_json, cache_set_json
from app.core.shop_lead_time import load_shop_lead_time
from app.core.keyword_match import build_product_index
from app.core.seasonal_intel import keyword_shop_coverage, summarize_industry_orders
from app.services.f38.f38_campaigns import (
    attach_expected_orders,
    build_all_campaigns,
    build_milestone_actions,
    tao_khuyen_nghi_hanh_dong as _tao_khuyen_nghi_hanh_dong,
)
from app.services.f38.f38_constants import (
    CATEGORY_OCCASION_BLUEPRINTS,
    CAT_LABELS,
    CAT_OCCASION_KEYWORDS,
    EXTERNAL_FRESHNESS_DAYS,
    VALID_ORDER_FILTER,
    LUI_SAN_XUAT,
    MART,
    TZ_VN,
    VC_ORDER_WINDOW_DAYS,
    cutoff_utc_dt as _cutoff_utc_dt,
)
from app.services.f38.f38_funnel_and_metrics import (
    build_route_risks,
    build_scorecard_metrics as _build_scorecard_metrics,
)
from app.core.cost_basis import cost_basis_label, load_cost_model
from app.core.market_freshness import load_market_freshness
from app.core.seasonal_uplift import load_platform_order_times, market_uplift_for_camp
from app.services.f38.f38_keywords import _load_f42_listings
from app.services.f38.f38_keywords import tinh_opportunity_keywords as _tinh_opportunity_keywords
from app.services.f38.f38_market_ideas import (
    build_market_blueprints,
    build_potential_profiles,
    build_ready_and_pod_ideas,
    fetch_external_market_catalog,
)
from app.services.f38.f38_readiness import (
    analyze_product_seasonal_readiness,
    load_and_audit_shop_products,
)
from app.services.f38.f38_story_blueprint import build_idea_draft_blueprint, build_story_and_playbooks
from app.services.f38.f38_traits_and_scale import (
    ap_dung_so_sanh as _ap_dung_so_sanh,
    build_occasion_traits,
    fmt_trait as _fmt_trait,
    loi_khuyen_trait as _loi_khuyen_trait,
)
from app.services.f38.f38_trends_stl import (
    lay_chuoi_trend_cho_tu_khoa as _lay_chuoi_trend_cho_tu_khoa,
    lay_don_hang_lich_su as _lay_don_hang_lich_su,
    load_vietcraft_real_sold_map as _load_vietcraft_real_sold_map,
    tinh_stl_don_gian as _tinh_stl_don_gian,
    tinh_stl_that as _tinh_stl_that,
    tra_cuu_trend as _tra_cuu_trend,
)

router = APIRouter()
log = logging.getLogger("f38_seasonal")


def _category_lookup() -> Dict[str, tuple]:
    """{category_id: (slug, name)} của danh mục thật trên sàn (cache 1 giờ)."""
    cached = cache_get_json("seasonal:categories:v1")
    if isinstance(cached, dict):
        return {k: tuple(v) for k, v in cached.items()}
    try:
        cats = {str(c["_id"]): (c.get("slug") or "", c.get("name") or "")
                for c in db_live()["categories"].find({}, {"slug": 1, "name": 1})}
    except Exception as exc:
        log.warning("seasonal: categories lookup failed: %s", exc)
        return {}
    cache_set_json("seasonal:categories:v1", {k: list(v) for k, v in cats.items()}, ttl_seconds=3600)
    return cats


def _detect_shop_category(shop_id: str, explicit_slug: Optional[str]) -> Dict[str, Any]:
    """Nhóm ngành của shop: seller chọn → dùng; không thì theo danh mục thật của sản phẩm (app.core.category_groups)."""
    if explicit_slug and explicit_slug in GROUP_LABELS and explicit_slug != "tong-hop":
        return {"slug": explicit_slug, "name": GROUP_LABELS[explicit_slug], "source": "seller_selected", "share_pct": None}
    if not la_shop_live(shop_id):
        return {"slug": "tong-hop", "name": GROUP_LABELS["tong-hop"], "source": "none", "share_pct": None}
    products = san_pham_live(shop_id) or []
    has_cat_ids = any(p.get("category_ids") for p in products)
    return detect_shop_group(products, _category_lookup() if has_cat_ids else {})


def _compute_platform_order_rates(shop_id: str, cat_slug: Optional[str], camp_id: str) -> Dict[str, Any]:
    """Đo tỷ lệ mua combo và dùng voucher từ đơn hàng hoàn tất thật (không nhân hệ số giả lập)."""
    cache_key = f"seasonal:orders_rates:{shop_id}:{cat_slug or 'all'}:{camp_id}:v2"
    cached = cache_get_json(cache_key)
    if isinstance(cached, dict):
        return cached

    query: Dict[str, Any] = {
        **VALID_ORDER_FILTER,
        "seed_ref": {"$exists": False},
    }
    if la_shop_live(shop_id):
        query["shop_id"] = shop_id
    try:
        live_orders = list(
            db_live()["orders"]
            .find(query, {"items": 1, "coupon_code": 1, "discount_amount": 1})
            .sort("created_at", -1)
            .limit(500)
        )
    except Exception as exc:
        log.warning("orders query failed for seasonal rates: %s", exc)
        return {"raw_combo_rate": None, "raw_voucher_rate": None, "sample_n": 0}

    n = len(live_orders)
    if n < 10:
        return {"raw_combo_rate": None, "raw_voucher_rate": None, "sample_n": n}

    orders_with_multi_items = sum(1 for o in live_orders if len(o.get("items") or []) >= 2)
    orders_with_voucher = sum(
        1 for o in live_orders if o.get("coupon_code") or float(o.get("discount_amount") or 0) > 0
    )
    rates = {
        "raw_combo_rate": round((orders_with_multi_items / n) * 100.0, 1),
        "raw_voucher_rate": round((orders_with_voucher / n) * 100.0, 1),
        "sample_n": n,
    }
    cache_set_json(cache_key, rates, ttl_seconds=1800)
    return rates


@router.get("/api/analytics/forecast/seasonal", tags=["F38 · Kế hoạch cao điểm & Lịch ra hàng"])
def seasonal(
    shop_id: str = CurrentShop,
    categoryId: Optional[str] = None,
    category_slug: Optional[str] = None,
    campaign_id: Optional[str] = None,
    campaignId: Optional[str] = None,
    keyword: Optional[str] = None,
):
    # Cache theo dấu vân tay dữ liệu shop: shop đổi sản phẩm/đơn/tag thì tính lại ngay (xem app/core/response_cache.py)
    from app.core.response_cache import cached_response

    params = {"categoryId": categoryId, "category_slug": category_slug, "campaign_id": campaign_id,
              "campaignId": campaignId, "keyword": keyword}
    body = cached_response("seasonal", shop_id, params, _seasonal_compute)
    _prefetch_other_campaigns(shop_id, params, body)
    return body


def _prefetch_other_campaigns(shop_id: str, params: Dict[str, Any], body: Any) -> None:
    """Seller hay bấm sang dịp khác: tính sẵn ở nền các dịp còn lại để lần bấm sau trả ngay."""
    try:
        from app.core.response_cache import prefetch

        data = (body or {}).get("data") or {}
        current = (data.get("active_campaign") or {}).get("id")
        ids = [c.get("id") for c in (data.get("all_campaigns") or []) if c.get("id") and c.get("id") != current]
        prefetch("seasonal", shop_id, [{**params, "campaign_id": cid, "campaignId": None} for cid in ids[:25]])
    except Exception as exc:  # noqa: BLE001
        log.warning("seasonal: không xếp được lịch tính sẵn: %s", type(exc).__name__)


def _seasonal_compute(
    shop_id: str,
    categoryId: Optional[str] = None,
    category_slug: Optional[str] = None,
    campaign_id: Optional[str] = None,
    campaignId: Optional[str] = None,
    keyword: Optional[str] = None,
):
    # 1. Xác định ngày hiện tại (giờ VN), ngành hàng shop và danh sách đối thủ tham chiếu
    hom_nay = datetime.now(TZ_VN).date()
    seller_category = _detect_shop_category(shop_id, category_slug or categoryId)
    cat_slug = seller_category["slug"]
    target_camp_id = campaign_id or campaignId

    all_competitors = cache_get_json("seasonal:all_competitors:v1")
    if not isinstance(all_competitors, list):
        all_competitors = list(
            db()["mart_competitor"].find({}, {"_id": 0, "shop_name": 1, "price_vnd": 1, "category_id": 1}).limit(100)
        )
        cache_set_json("seasonal:all_competitors:v1", all_competitors, ttl_seconds=1800)

    # 2. Lịch toàn bộ dịp mua sắm trong năm & chọn chiến dịch đang xem
    # Lead time đo từ đơn đã giao của shop (p90 + dự phòng); thiếu mẫu thì dùng mặc định của từng dịp
    shop_lead = load_shop_lead_time(shop_id)
    shop_lead_days = shop_lead.get("lead_days") if shop_lead else None
    all_campaigns, active_camp = build_all_campaigns(hom_nay, cat_slug, target_camp_id, shop_lead_days=shop_lead_days)
    primary_kw = active_camp["search_keywords"][0] if active_camp["search_keywords"] else "quà tặng"
    trend_series = _lay_chuoi_trend_cho_tu_khoa(primary_kw)
    stl = _tinh_stl_that(trend_series, chu_ky=52)

    ev_info = next(e for e in calendar_vn.SHOPPING_EVENTS if e["key"] == active_camp["id"])
    ev_win = calendar_vn.calculate_occasion_window(ev_info, hom_nay, shop_lead_days=shop_lead_days) or {
        "event_date": hom_nay.isoformat(),
        "cut_off_date": (hom_nay + timedelta(days=21)).isoformat(),
    }
    target_ev_d = date.fromisoformat(ev_win["event_date"])
    cut_off_d = date.fromisoformat(ev_win["cut_off_date"])

    event_dates_by_year: Dict[int, date] = calendar_vn.event_dates_by_year(ev_info, range(2021, hom_nay.year + 2))
    past_ev = {y: d for y, d in event_dates_by_year.items() if d < hom_nay}

    # 3. Đơn hàng lịch sử của shop & tổng hợp đơn toàn sàn (cache Redis 30 phút)
    lw_tmp = active_camp.get("launch_window") or {}
    ind_win_days = (
        max(7, (date.fromisoformat(lw_tmp["peak_date"]) - date.fromisoformat(lw_tmp["start"])).days)
        if (lw_tmp.get("peak_date") and lw_tmp.get("start"))
        else 30
    )
    ind_sum_key = f"seasonal:ind_summary:v1:{active_camp['id']}:{ind_win_days}:{hom_nay.isoformat()}"
    ind_summary = cache_get_json(ind_sum_key)
    if isinstance(ind_summary, dict) and "ind" in ind_summary and "shop_vals" in ind_summary:
        shop_orders_hist, industry_orders_hist = _lay_don_hang_lich_su(shop_id, include_industry=False)
    else:
        shop_orders_hist, industry_orders_hist = _lay_don_hang_lich_su(shop_id, include_industry=True)
        ind_summary = summarize_industry_orders(industry_orders_hist, past_ev, ind_win_days, hom_nay)
        cache_set_json(ind_sum_key, ind_summary, ttl_seconds=1800)

    measured_sample_size = int((ind_summary.get("ind") or {}).get("n_orders") or len(industry_orders_hist))
    measured_cycles = len(past_ev)

    # 4. Sản phẩm thị trường đa sàn & Hồ sơ Tiềm năng 5 lớp
    raw_ext_ready, raw_ext_pod = fetch_external_market_catalog(cat_slug, active_camp, hom_nay)
    # Giá vốn: đo từ dòng hàng trong đơn của shop, thiếu thì toàn sàn, sau cùng mới ước tính (dùng chung với BE)
    cost_model = load_cost_model(shop_id, hom_nay)
    real_blueprints = build_market_blueprints(
        raw_ext_ready, cat_slug, active_camp, primary_kw,
        market_listings=_load_f42_listings(hom_nay, _cutoff_utc_dt(hom_nay, EXTERNAL_FRESHNESS_DAYS)),
        cost_model=cost_model,
    )
    potential_profiles = build_potential_profiles(
        real_blueprints, raw_ext_ready, event_dates_by_year, target_ev_d, cut_off_d, hom_nay
    )

    # 5. 6 Trục Đặc Điểm Mua Sắm, Radar biểu đồ & Độ lớn toàn ngành đa sàn
    traits_bundle = build_occasion_traits(
        shop_id=shop_id,
        cat_slug=cat_slug,
        active_camp=active_camp,
        ev_info=ev_info,
        target_ev_d=target_ev_d,
        hom_nay=hom_nay,
        primary_kw=primary_kw,
        stl=stl,
        all_competitors=all_competitors,
        shop_orders_hist=shop_orders_hist,
        ind_summary=ind_summary,
        past_ev=past_ev,
        ind_win_days=ind_win_days,
        compute_rates_fn=_compute_platform_order_rates,
    )
    occasion_traits = traits_bundle["occasion_traits"]
    traits_cmp = traits_bundle["traits_cmp"]
    ind_scale = traits_bundle["ind_scale"]
    method_meta = traits_bundle["method_meta"]
    uplift_res = traits_bundle["uplift_res"]
    orders_growth_pct = traits_bundle["orders_growth_pct"]
    spending_growth_pct = traits_bundle["spending_growth_pct"]
    baseline_spending = traits_bundle["baseline_spending"]
    occasion_spending = traits_bundle["occasion_spending"]
    lead_time_days = traits_bundle["lead_time_days"]
    early_order_days = traits_bundle["early_order_days"]
    peak_clump_pct = traits_bundle["peak_clump_pct"]
    ind_combo_blend = traits_bundle["ind_combo_blend"]
    ind_voucher_blend = traits_bundle["ind_voucher_blend"]
    campaign_radar = traits_bundle["campaign_radar"]

    active_camp["occasion_traits"] = occasion_traits
    active_camp["radar"] = campaign_radar
    active_camp["milestone_actions"] = build_milestone_actions(active_camp, cat_slug)

    # 6. Ý tưởng hàng sẵn, phôi POD & cụm sản phẩm cơ hội
    ready_ideas, pod_blanks, opportunity_clusters = build_ready_and_pod_ideas(
        real_blueprints, raw_ext_pod, potential_profiles, traits_cmp, active_camp, hom_nay
    )

    events_payload: List[Dict[str, Any]] = []
    for idx, kw in enumerate(active_camp["search_keywords"][:5]):
        kw_pts = _lay_chuoi_trend_cho_tu_khoa(kw)
        recent_vals = [p[1] for p in kw_pts[-8:]]
        ev_item: Dict[str, Any] = {
            "name": kw,
            "peak_week_of_year": target_ev_d.isocalendar()[1],
            # mức quan tâm 8 tuần gần nhất (0–1); không có chuỗi thì để trống thay vì giả 0.4
            "amplitude": round((sum(recent_vals) / len(recent_vals)) / 100.0, 2) if recent_vals else None,
            "launch_window": active_camp["launch_window"],
        }
        if idx == 0:
            # Chỉ từ khóa chính mang danh sách ý tưởng/phôi (bảng điều khiển seller đọc events[0]); tránh lặp 5 lần
            ev_item["ready_to_ship_ideas"] = ready_ideas
            ev_item["pod_blanks"] = pod_blanks
        events_payload.append(ev_item)

    # 7. Sản phẩm thật của shop & độ sẵn sàng đón dịp
    shop_products, matching_shop_products = load_and_audit_shop_products(shop_id, active_camp, spending_growth_pct, hom_nay=hom_nay)
    product_index = build_product_index(shop_products)
    for idea in ready_ideas:
        idea["shop_coverage"] = keyword_shop_coverage(
            idea.get("keyword") or idea["title"], shop_products, index=product_index
        )

    # 8. Dự kiến đơn từng dịp, kế hoạch áp dụng, báo cáo thành quả & câu chuyện 4 chương
    # Đơn dự kiến = mức ngày thường × mức tăng đo từ dữ liệu bán thật (đơn shop/toàn sàn các mùa trước, tốc độ bán Tiki)
    attach_expected_orders(
        all_campaigns, shop_orders_hist, hom_nay,
        platform_orders=load_platform_order_times(hom_nay),
        market_uplift=lambda camp, st, ev: market_uplift_for_camp(camp, st, ev, hom_nay),
    )
    impact, apply_playbooks, story = build_story_and_playbooks(
        active_camp=active_camp,
        cat_slug=cat_slug,
        ready_ideas=ready_ideas,
        potential_profiles=potential_profiles,
        occasion_traits=occasion_traits,
        shop_orders_hist=shop_orders_hist,
        event_dates_by_year=event_dates_by_year,
        target_ev_d=target_ev_d,
        cut_off_d=cut_off_d,
        lead_time_days=lead_time_days,
        hom_nay=hom_nay,
        uplift_res=uplift_res,
    )

    # 9. Rủi ro vận chuyển tuyến, độ tin cậy mô hình, Từ khóa hot & Phễu chuyển đổi
    route_risks = build_route_risks(active_camp, target_ev_d, hom_nay)
    scorecard_metrics = _build_scorecard_metrics(method_meta, hom_nay)
    opportunity_keywords = _tinh_opportunity_keywords(
        active_camp=active_camp,
        cat_slug=cat_slug,
        hom_nay=hom_nay,
        measured_sample_size=measured_sample_size,
        orders_growth_pct=orders_growth_pct,
        stl=stl,
        shop_products=shop_products,
        past_event_dates=sorted(past_ev.values()),
    )
    # Phễu, kênh bán và động cơ mua do backend tính từ đơn/sự kiện thật của shop (một nguồn duy nhất)

    # 10. Bản phác thảo định lượng (Data-Grounded Blueprint) để scope chặt cho LLM
    idea_draft_blueprint = build_idea_draft_blueprint(
        cat_slug=cat_slug,
        active_camp=active_camp,
        shop_products=shop_products,
        shop_orders_hist=shop_orders_hist,
        raw_ext_ready=raw_ext_ready,
        real_blueprints=real_blueprints,
        ind_scale=ind_scale,
        method_meta=method_meta,
        uplift_res=uplift_res,
        orders_growth_pct=orders_growth_pct,
        spending_growth_pct=spending_growth_pct,
        early_order_days=early_order_days,
        peak_clump_pct=peak_clump_pct,
        ind_combo_blend=ind_combo_blend,
        ind_voucher_blend=ind_voucher_blend,
        opportunity_keywords=opportunity_keywords,
    )

    meta = build_meta(
        scope="platform",
        scope_id=active_camp["id"],
        collection=MART,
        mode="derived",
        sample_size=len(trend_series),
        confidence="high" if len(trend_series) >= 100 else "medium",
    )

    return ok(
        {
            "idea_draft_blueprint": idea_draft_blueprint,
            "all_campaigns": all_campaigns,
            "active_campaign": active_camp,
            "occasion_traits": occasion_traits,
            "selected_category_slug": cat_slug,
            "seller_category": seller_category,
            "keyword": active_camp["name"],
            "primary_keyword": primary_kw,
            "decomposition": stl,
            "amplitude": round(sum(stl["seasonal"][:10]) / 10, 2) if stl["seasonal"] else 0.5,
            "n_points": len(trend_series),
            "sample_size_n": measured_sample_size,
            "measured_cycles": measured_cycles,
            "route_risks": route_risks,
            "shop_lead_time": shop_lead,
            # % tăng LƯỢT TÌM KIẾM của dịp (Google Trends), không phải % tăng đơn
            "search_uplift_pct": traits_bundle.get("search_uplift_pct"),
            "scorecard_metrics": scorecard_metrics,
            "opportunity_keywords": opportunity_keywords,
            # Mỗi nguồn thị trường được thu đến ngày nào; trang hiện cảnh báo khi nguồn cũ
            "data_freshness": load_market_freshness(hom_nay),
            "cost_model": {**cost_model, "basis": cost_basis_label(cost_model)},
            "events": events_payload,
            "potential_profiles": potential_profiles,
            "campaign_radar": campaign_radar,
            "ready_to_ship_ideas": ready_ideas,
            "pod_blanks": pod_blanks,
            "opportunity_clusters": opportunity_clusters,
            # Mô tả chỉ dùng để so khớp từ khóa, không gửi về trình duyệt
            "shop_products": [{k: v for k, v in p.items() if k != "description"} for p in shop_products],
            "matching_shop_products": [
                {k: v for k, v in p.items() if k != "description"} for p in matching_shop_products
            ],
            "story": story,
            "apply_playbooks": apply_playbooks,
            "impact": impact,
            "industry_compare": traits_cmp["_meta"],
            "forecast_method_info": {
                "method": method_meta.get("method", "seasonal_naive_conformal"),
                "method_display_name": (
                    "Seasonal-Naive Conformal (Hiệu chuẩn lỗi thực nghiệm)"
                    if method_meta.get("method") == "seasonal_naive_conformal"
                    else "Deep Learning TFT + Lunar-Attention (5-Seed Ensemble)"
                ),
                "validated_deep_model": method_meta.get("validated_deep_model", False),
                "empirical_coverage_pct": scorecard_metrics[0]["actualRatePct"],
                "improvement_pct": scorecard_metrics[1]["actualRatePct"],
                "uplift_p10": uplift_res.get("uplift_p10") if uplift_res else None,
                "uplift_p50": uplift_res.get("uplift_p50") if uplift_res else None,
                "uplift_p90": uplift_res.get("uplift_p90") if uplift_res else None,
            },
            "method": f"Thống kê mô tả từ {measured_sample_size:,} đơn hàng thật + Lịch quốc gia calendar_vn + Kiểm chứng 5 lớp",
            "limitation": "Không có dữ liệu nào đảm bảo chắc chắn sản phẩm sẽ bán chạy. Seller cần tự kiểm tra bằng chứng và bắt đầu từ bước Thử nhỏ.",
        },
        meta,
    )


# Cho luồng nền của response_cache làm mới trước các tổ hợp shop/tham số vừa xem (kể cả sau khi khởi động lại)
from app.core.response_cache import register as _register_response_cache  # noqa: E402

_register_response_cache("seasonal", _seasonal_compute)
