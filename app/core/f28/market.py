from math import ceil, sqrt
from typing import Optional

Z = 1.645
MIN_AGE_DAYS = 14
MIN_EXPECTED_ORDERS = 3
MIN_VIEWS_FLOOR = 30
LOW_EXPOSURE_PCT = 25.0
OPPORTUNITY_PCT = 50.0


def wilson(k: float, n: float, z: float = Z) -> tuple[float, float]:
    if n <= 0:
        return 0.0, 1.0
    k = min(k, n)
    p = k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return max(0.0, centre - half), min(1.0, centre + half)


def _rate(k: float, n: float) -> Optional[float]:
    return k / n if n > 0 else None


def min_views(category_rate: Optional[float]) -> int:
    if not category_rate:
        return MIN_VIEWS_FLOOR
    return max(MIN_VIEWS_FLOOR, ceil(MIN_EXPECTED_ORDERS / category_rate))


def _percentile(value: float, others: list[float]) -> Optional[float]:
    if not others:
        return None
    below = sum(o < value for o in others) + 0.5 * sum(o == value for o in others)
    return round(100 * below / len(others), 1)


def _usable(rate: Optional[float]) -> bool:
    return bool(rate) and rate <= 1


def capped(views: float, carts: float, orders: float) -> tuple[float, float]:
    return min(carts, views), min(orders, views)


def _weak_step(me: dict, cat: dict) -> tuple[Optional[str], bool]:
    views, carts, orders = me["views"], me["carts"], me["orders"]
    steps = []
    if views > 0 and _usable(cat["v2c"]):
        steps.append(("view_to_cart", min(carts, views), views, cat["v2c"]))
    if carts > 0 and _usable(cat["c2o"]):
        steps.append(("cart_to_order", min(orders, carts), carts, cat["c2o"]))
    if not steps:
        return None, False
    name, k, n, rate = min(steps, key=lambda s: s[1] / s[2] / s[3])
    return name, wilson(k, n)[1] < rate


def below_threshold(m: dict) -> bool:
    return m["views"] < m["min_views"] and m["state"] != "strong"


def assess(me: dict, peers: list[dict], window_days: int) -> dict:
    views, carts, orders = me["views"], me["carts"], me["orders"]
    days = max(1, min(window_days, me["age_days"]))
    tot = {k: sum(p[k] for p in peers) for k in ("views", "carts", "orders")}
    cat = {"v2o": _rate(tot["orders"], tot["views"]), "v2c": _rate(tot["carts"], tot["views"]),
           "c2o": _rate(tot["orders"], tot["carts"])}
    daily = [p["views"] / max(1, min(window_days, p["age_days"])) for p in peers]
    exposure = _percentile(views / days, daily)
    need = min_views(cat["v2o"])
    orders_c = capped(views, carts, orders)[1]
    lo, hi = wilson(orders_c, views)
    out = {"views": views, "carts": carts, "orders": orders, "age_days": me["age_days"], "window_days": window_days,
           "views_per_day": round(views / days, 2), "exposure_pct": exposure, "min_views": need,
           "rate": _rate(orders_c, views), "rate_low": lo, "rate_high": hi, "category": cat, "peers": len(peers),
           "weak_step": None, "weak_step_confident": False, "opportunity": False}
    if cat["v2o"]:
        out["weak_step"], out["weak_step_confident"] = _weak_step(me, cat)
    if cat["v2o"] and lo > cat["v2o"] and views >= need:
        low = exposure is not None and exposure <= OPPORTUNITY_PCT
        return {**out, "state": "strong", "opportunity": low}
    if me["age_days"] < MIN_AGE_DAYS:
        return {**out, "state": "new"}
    if not cat["v2o"]:
        return {**out, "state": "no_benchmark"}
    if views < need:
        low = exposure is not None and exposure <= LOW_EXPOSURE_PCT
        return {**out, "state": "low_exposure" if low else "low_data"}
    if hi < cat["v2o"]:
        return {**out, "state": "low_conversion"}
    return {**out, "state": "normal"}
