from typing import Optional

GROUP = {"strong": "good", "normal": "unclear", "low_exposure": "unseen", "low_conversion": "bad",
         "new": "wait", "low_data": "wait", "no_benchmark": "wait"}
TONE = {"good": "good", "unclear": "neutral", "wait": "neutral", "unseen": "warn", "bad": "bad"}
CONTENT_KEYS = ("image", "description", "tags", "price")

TABLE = {
    (True, "good"): ("Tin đăng tốt và đang bán ổn", "Giữ nguyên; muốn bán thêm thì tăng lượt xem bằng từ khoá và tag"),
    (True, "unclear"): ("Tin đăng tốt, bán hàng chưa khác biệt rõ so với hàng cùng loại", "Theo dõi thêm; tăng lượt xem để có kết luận chắc hơn"),
    (True, "wait"): ("Tin đăng đã tốt, đang chờ thêm dữ liệu bán hàng", "Chưa cần sửa gì, theo dõi thêm"),
    (True, "unseen"): ("Tin đăng tốt nhưng ít người thấy", "Ưu tiên từ khoá và tag để khách tìm thấy"),
    (True, "bad"): ("Khách xem nhiều nhưng ít mua; tin đăng đã đủ", "Xem lại giá, phí ship và đánh giá"),
    (False, "good"): ("Đang bán ổn dù tin đăng còn thiếu", "Sửa dần các việc bên dưới, không gấp"),
    (False, "unclear"): ("Bán hàng chưa khác biệt rõ so với hàng cùng loại", "Hoàn thiện tin đăng theo các việc bên dưới"),
    (False, "wait"): ("Chưa đủ dữ liệu bán hàng", "Trong lúc chờ, hoàn thiện tin đăng theo các việc bên dưới"),
    (False, "unseen"): ("Ít người thấy và tin đăng còn thiếu", "Gắn tag gợi ý trước, rồi sửa tin đăng"),
    (False, "bad"): ("Khách xem nhiều nhưng ít mua — tin đăng còn thiếu", "Sửa các việc bên dưới trước"),
}
OPPORTUNITY = ("Khách thấy là mua — tăng lượt xem là việc lợi nhất", "Gắn tag gợi ý và từ khoá khách hay tìm")
CHECKOUT = "Khách rớt ở bước đặt hàng: xem giá cuối và phí ship"


def listing_ok(health: Optional[dict]) -> Optional[bool]:
    if health is None:
        return None
    red = any(f.get("key") in CONTENT_KEYS and f.get("state") == "scored" and (f.get("sub_score") or 0) < 50
              for f in health.get("factors") or [])
    blocked = bool(health.get("blockers")) or any(r.get("kind") == "blocker" for r in health.get("recommendations") or [])
    return health.get("status") == "good" and not red and not blocked


def market_group(market: dict) -> str:
    return GROUP.get(market["state"], "wait")


def verdict(market: dict, health: Optional[dict], cause: str, headline: str = "") -> dict:
    group = market_group(market)
    tone = TONE[group]
    ok = listing_ok(health)
    if market.get("opportunity") and ok is not False:
        return {"tone": "good", "title": OPPORTUNITY[0], "advice": OPPORTUNITY[1], "listing_ok": ok}
    if ok is None:
        return {"tone": tone, "title": headline, "advice": "", "listing_ok": None}
    title, advice = TABLE[(ok, group)]
    if group == "bad" and cause == "checkout":
        advice = CHECKOUT
    return {"tone": tone, "title": title, "advice": advice, "listing_ok": ok}
