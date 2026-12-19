"""Cache phản hồi cho endpoint AI nặng (đọc nhiều dữ liệu từ MongoDB Atlas), không làm sai nghiệp vụ.

Vì sao cần: Atlas trả dữ liệu chậm (đo được ~90 KB/s), một lượt Seasonal tính lại từ đầu mất 20s đến vài phút.

Cách giữ đúng nghiệp vụ:
- Mỗi bản cache gắn DẤU VÂN TAY dữ liệu của shop (đơn hàng, sản phẩm, biến thể, hồ sơ shop, cấu hình phí sàn).
  Seller vừa sửa sản phẩm / gắn tag / có đơn mới thì dấu vân tay đổi, bản cache bị bỏ qua và tính lại ngay.
- Phần dữ liệu thị trường dùng chung vốn đã được cache 30 phút–6 giờ ở các hàm bên dưới; bản cache phản hồi
  chỉ "tươi" FRESH_SECONDS, quá hạn thì vẫn trả bản cũ (cùng dấu vân tay) rồi tính lại ở nền (stale-while-revalidate).
- Không đọc được dấu vân tay (Atlas lỗi) thì KHÔNG dùng cache, tính trực tiếp như trước.

Một luồng nền làm mới trước các tổ hợp (shop, tham số) được xem trong RECENT_WINDOW_SECONDS gần nhất,
để dữ liệu dùng chung luôn nóng và lần mở trang tiếp theo trả ngay.
"""
from __future__ import annotations

import hashlib
import json
import logging
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any, Callable, Dict, Optional

from app.core.redis_cache import _get_client, cache_get_json, cache_set_json

log = logging.getLogger("response_cache")

FRESH_SECONDS = 15 * 60          # bản cache còn "tươi": trả luôn, không tính lại
STALE_MAX_SECONDS = 6 * 3600     # quá mốc này coi như hết hạn hẳn: tính lại đồng bộ
TTL_SECONDS = STALE_MAX_SECONDS + 600
RECENT_WINDOW_SECONDS = 6 * 3600     # chỉ làm mới trước các tổ hợp được xem trong 6 giờ gần nhất
REFRESH_INTERVAL_SECONDS = 5 * 60

_compute_fns: Dict[str, Callable[..., Any]] = {}
_inflight: Dict[str, threading.Lock] = {}
_inflight_guard = threading.Lock()
_bg_running: set = set()
_bg_guard = threading.Lock()
_refresher_started = False
_fp_pool = ThreadPoolExecutor(max_workers=5, thread_name_prefix="resp-fp")


# ── Dấu vân tay dữ liệu shop ────────────────────────────────────────────────
def _iso(v: Any) -> str:
    return v.isoformat() if isinstance(v, datetime) else str(v or "-")


def shop_fingerprint(shop_id: str) -> Optional[str]:
    """Băm (số lượng, updated_at mới nhất) của dữ liệu shop. Trả None nếu không đọc được -> không dùng cache."""
    from app.api.v1._live import db_live, la_shop_live

    if not la_shop_live(shop_id):
        return "demo:" + str(shop_id)
    try:
        from bson import ObjectId

        live = db_live()
        oid = ObjectId(shop_id)

        def products_and_variants() -> str:
            prods = list(live["products"].find({"shop_id": oid}, {"_id": 1, "updated_at": 1}))
            p_max = max((_iso(p.get("updated_at")) for p in prods), default="-")
            ids = [p["_id"] for p in prods]
            v_part = "-"
            if ids:
                agg = list(live["product_variants"].aggregate([
                    {"$match": {"product_id": {"$in": ids}}},
                    {"$group": {"_id": None, "n": {"$sum": 1}, "u": {"$max": "$updated_at"}}},
                ]))
                if agg:
                    v_part = f"{agg[0]['n']}@{_iso(agg[0]['u'])}"
            return f"p{len(prods)}@{p_max}|v{v_part}"

        def orders() -> str:
            agg = list(live["orders"].aggregate([
                {"$match": {"shop_id": oid}},
                {"$group": {"_id": None, "n": {"$sum": 1}, "u": {"$max": "$updated_at"}}},
            ]))
            return f"o{agg[0]['n']}@{_iso(agg[0]['u'])}" if agg else "o0"

        def shop_doc() -> str:
            d = live["shops"].find_one({"_id": oid}, {"updated_at": 1})
            return "s" + _iso((d or {}).get("updated_at"))

        def cost_cfg() -> str:
            d = live["platform_cost_configs"].find_one({}, {"updated_at": 1}, sort=[("updated_at", -1)])
            return "c" + _iso((d or {}).get("updated_at"))

        parts = [f.result(timeout=8) for f in [_fp_pool.submit(fn) for fn in (products_and_variants, orders, shop_doc, cost_cfg)]]
        return hashlib.sha1("|".join(parts).encode()).hexdigest()
    except Exception as exc:  # noqa: BLE001
        log.warning("response_cache: không đọc được dấu vân tay shop %s: %s", shop_id, type(exc).__name__)
        return None


# ── Cache phản hồi ─────────────────────────────────────────────────────────
def _key(name: str, shop_id: str, params: Dict[str, Any]) -> str:
    p = hashlib.sha1(json.dumps(params, sort_keys=True, default=str).encode()).hexdigest()[:16]
    return f"resp:{name}:v1:{shop_id}:{p}"


def _today_vn() -> str:
    from app.services.f38.f38_constants import TZ_VN  # noqa: PLC0415

    return datetime.now(TZ_VN).date().isoformat()


def _to_json(body: Any) -> Any:
    from fastapi.encoders import jsonable_encoder  # noqa: PLC0415

    return jsonable_encoder(body)


def _compute_and_store(name: str, key: str, shop_id: str, params: Dict[str, Any], fp: Optional[str]) -> Any:
    body = _to_json(_compute_fns[name](shop_id=shop_id, **params))
    if fp is not None:
        cache_set_json(key, {"fp": fp, "day": _today_vn(), "at": time.time(), "body": body}, ttl_seconds=TTL_SECONDS)
    return body


def _remember_recent(name: str, key: str, shop_id: str, params: Dict[str, Any]) -> None:
    cli = _get_client()
    if cli is None:
        return
    try:
        cli.hset(f"resp:recent:{name}", key, json.dumps({"shop_id": shop_id, "params": params, "t": time.time()}, default=str))
    except Exception:  # noqa: BLE001
        pass


def _refresh_in_background(name: str, key: str, shop_id: str, params: Dict[str, Any], fp: str) -> None:
    with _bg_guard:
        if key in _bg_running:
            return
        _bg_running.add(key)

    def run() -> None:
        try:
            _compute_and_store(name, key, shop_id, params, fp)
        except Exception as exc:  # noqa: BLE001
            log.warning("response_cache: làm mới nền %s lỗi: %s", key, type(exc).__name__)
        finally:
            with _bg_guard:
                _bg_running.discard(key)

    threading.Thread(target=run, daemon=True, name=f"resp-refresh-{name}").start()


def register(name: str, compute: Callable[..., Any]) -> None:
    """Đăng ký hàm tính để luồng nền làm mới được cả sau khi khởi động lại (trước request đầu tiên)."""
    _compute_fns[name] = compute


def cached_response(name: str, shop_id: str, params: Dict[str, Any], compute: Callable[..., Any]) -> Any:
    """Trả phản hồi của `compute(shop_id=..., **params)`, có cache theo dấu vân tay dữ liệu shop."""
    _compute_fns[name] = compute
    key = _key(name, shop_id, params)
    _remember_recent(name, key, shop_id, params)

    fp = shop_fingerprint(shop_id)
    if fp is None:
        return compute(shop_id=shop_id, **params)

    hit = cache_get_json(key)
    if isinstance(hit, dict) and hit.get("fp") == fp and "body" in hit:
        age = time.time() - float(hit.get("at") or 0)
        if age < FRESH_SECONDS and hit.get("day") == _today_vn():
            return hit["body"]
        if age < STALE_MAX_SECONDS:
            _refresh_in_background(name, key, shop_id, params, fp)
            return hit["body"]

    # Không có bản dùng được: tính đồng bộ, gộp các request trùng (single-flight)
    with _inflight_guard:
        lock = _inflight.setdefault(key, threading.Lock())
    with lock:
        hit = cache_get_json(key)
        if isinstance(hit, dict) and hit.get("fp") == fp and "body" in hit and time.time() - float(hit.get("at") or 0) < FRESH_SECONDS:
            return hit["body"]
        return _compute_and_store(name, key, shop_id, params, fp)


# ── Tính sẵn ở nền (ví dụ: các dịp khác của cùng shop) ─────────────────────────
PREFETCH_COOLDOWN_SECONDS = 30 * 60
PREFETCH_PAUSE_SECONDS = 2.0
_prefetch_q: "queue.Queue" = queue.Queue()
_prefetch_seen: Dict[str, float] = {}
_prefetch_guard = threading.Lock()
_prefetch_worker_started = False


def _prefetch_worker() -> None:
    fp_cache: Dict[str, tuple] = {}
    while True:
        name, shop_id, params = _prefetch_q.get()
        try:
            key = _key(name, shop_id, params)
            cached_fp = fp_cache.get(shop_id)
            if cached_fp and time.time() - cached_fp[0] < 120:
                fp = cached_fp[1]
            else:
                fp = shop_fingerprint(shop_id)
                fp_cache[shop_id] = (time.time(), fp)
            if fp is None:
                continue
            hit = cache_get_json(key)
            # Đã có bản dùng được (kể cả cũ: request sẽ trả ngay rồi làm mới nền) thì bỏ qua, tránh đốt CPU định kỳ
            if isinstance(hit, dict) and hit.get("fp") == fp and time.time() - float(hit.get("at") or 0) < STALE_MAX_SECONDS:
                continue
            _compute_and_store(name, key, shop_id, params, fp)
            time.sleep(PREFETCH_PAUSE_SECONDS)  # nhường CPU cho request của người dùng
        except Exception as exc:  # noqa: BLE001
            log.warning("response_cache: tính sẵn %s lỗi: %s", name, type(exc).__name__)
        finally:
            _prefetch_q.task_done()


def prefetch(name: str, shop_id: str, params_list: list) -> int:
    """Xếp hàng tính sẵn (tuần tự, 1 luồng) các tổ hợp tham số; mỗi shop tối đa 1 lượt / PREFETCH_COOLDOWN_SECONDS."""
    global _prefetch_worker_started
    if name not in _compute_fns or not params_list:
        return 0
    now = time.time()
    with _prefetch_guard:
        tag = f"{name}:{shop_id}"
        if now - _prefetch_seen.get(tag, 0) < PREFETCH_COOLDOWN_SECONDS:
            return 0
        _prefetch_seen[tag] = now
        if not _prefetch_worker_started:
            _prefetch_worker_started = True
            threading.Thread(target=_prefetch_worker, daemon=True, name="resp-prefetch").start()
    for params in params_list:
        _prefetch_q.put((name, shop_id, params))
    return len(params_list)


# ── Luồng nền làm mới trước ──────────────────────────────────────────────────
def _refresh_recent_once() -> int:
    cli = _get_client()
    if cli is None:
        return 0
    done = 0
    for name in list(_compute_fns):
        h = f"resp:recent:{name}"
        try:
            entries = cli.hgetall(h) or {}
        except Exception:  # noqa: BLE001
            continue
        for key, raw in entries.items():
            try:
                info = json.loads(raw)
            except Exception:  # noqa: BLE001
                cli.hdel(h, key)
                continue
            if time.time() - float(info.get("t") or 0) > RECENT_WINDOW_SECONDS:
                cli.hdel(h, key)
                continue
            hit = cache_get_json(key)
            age = time.time() - float((hit or {}).get("at") or 0) if isinstance(hit, dict) else 1e9
            if age < FRESH_SECONDS * 0.75 and isinstance(hit, dict) and hit.get("day") == _today_vn():
                continue
            fp = shop_fingerprint(info["shop_id"])
            if fp is None:
                continue
            try:
                _compute_and_store(name, key, info["shop_id"], info.get("params") or {}, fp)
                done += 1
            except Exception as exc:  # noqa: BLE001
                log.warning("response_cache: làm mới trước %s lỗi: %s", key, type(exc).__name__)
    return done


def _refresher_loop(first_delay: float) -> None:
    delay = first_delay
    while True:
        time.sleep(delay)
        delay = REFRESH_INTERVAL_SECONDS
        cli = _get_client()
        try:
            # Nhiều tiến trình cùng chạy thì chỉ một tiến trình làm mới mỗi lượt
            if cli is not None and not cli.set("lock:resp_refresher", "1", nx=True, ex=REFRESH_INTERVAL_SECONDS - 10):
                continue
            n = _refresh_recent_once()
            if n:
                print(f"[response_cache] lam moi truoc {n} phan hoi", flush=True)
        except Exception as exc:  # noqa: BLE001
            log.warning("response_cache: vòng làm mới lỗi: %s", type(exc).__name__)


def start_refresher(first_delay: float = 90.0) -> bool:
    """Gọi một lần lúc app khởi động (main.py). Không có Redis thì không bật (không có chỗ lưu danh sách)."""
    global _refresher_started
    with _bg_guard:
        if _refresher_started or _get_client() is None:
            return False
        _refresher_started = True
    threading.Thread(target=_refresher_loop, args=(first_delay,), daemon=True, name="resp-refresher").start()
    return True
