import threading
import time

from app.core.f29.score import price

TTL_SECONDS = 600
_cache: dict = {}
_lock = threading.Lock()


def db_key(db):
    return getattr(db, "name", None) or id(db)


def _cached(key: tuple, build):
    now = time.monotonic()
    hit = _cache.get(key)
    if hit and now - hit[0] < TTL_SECONDS:
        return hit[1]
    value = build()
    with _lock:
        _cache[key] = (now, value)
    return value


def db_scope(db, name: str):
    client = getattr(db, "client", None)
    return None if client is None else (name, id(client), getattr(db, "name", None))


def per_db(db, name: str, build):
    key = db_scope(db, name)
    return build() if key is None else _cached(key, build)


def update(key, change) -> None:
    if key is None:
        return
    with _lock:
        hit = _cache.get(key)
        if hit:
            _cache[key] = (hit[0], change(hit[1]))


def clear() -> None:
    with _lock:
        _cache.clear()


def category_queries(live_db, category, since) -> list:
    groups = _cached(("category", db_key(live_db)), lambda: price.query_groups(live_db, since))
    return price.pick_category(groups, category)


def zero_result_queries(live_db, product, since) -> list:
    groups = _cached(("zero", db_key(live_db)), lambda: price.zero_result_groups(live_db, since))
    return price.pick_zero_result(groups, product)
