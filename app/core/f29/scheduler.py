import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable, List, Optional, Tuple
from zoneinfo import ZoneInfo

ROOT_DIR = Path(__file__).resolve().parents[3]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from bson import ObjectId
from app.api.v1._live import db_live, LOC_SP_THAT
from app.core.f29.score.calculator import HealthScoreCalculator
from app.core.f29 import constants
from app.core.f29.constants import MODEL_VERSION
from app.core.f29.checks.duplicates import INDEX as IMAGE_INDEX
from app.core.f29.checks.run import stamp

STATE_COLLECTION = "scheduler_state"
LOCK_COLLECTION = "scheduler_locks"
STATE_ID_MINUTE_SCAN = "f29_minute_scan"
STATE_ID_NIGHTLY = "f29_nightly_rescan"
NIGHTLY_LOCK_SECONDS = 4 * 3600
WORKERS = 4

DEFAULT_LOOKBACK_MINUTES = 24 * 60
VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")


def _acquire_lock(lock_id: str, ttl_seconds: int = 120) -> bool:
    try:
        db = db_live()
        now = datetime.now(timezone.utc)
        db[LOCK_COLLECTION].update_one(
            {"_id": lock_id},
            {"$setOnInsert": {"locked_until": now - timedelta(seconds=1)}},
            upsert=True,
        )
        res = db[LOCK_COLLECTION].update_one(
            {"_id": lock_id, "locked_until": {"$lt": now}},
            {"$set": {"locked_until": now + timedelta(seconds=ttl_seconds)}},
        )
        return getattr(res, "modified_count", 0) > 0
    except Exception:
        return True


def _release_lock(lock_id: str) -> None:
    try:
        db = db_live()
        now = datetime.now(timezone.utc)
        db[LOCK_COLLECTION].update_one(
            {"_id": lock_id},
            {"$set": {"locked_until": now - timedelta(seconds=1)}},
        )
    except Exception:
        pass


def _get_last_scan_time(job_id: str, default_lookback_minutes: int = DEFAULT_LOOKBACK_MINUTES) -> datetime:
    db = db_live()
    doc = db[STATE_COLLECTION].find_one({"_id": job_id})
    if doc and doc.get("last_scan_time"):
        ts = doc["last_scan_time"]
        if isinstance(ts, datetime) and ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return ts
    return datetime.now(timezone.utc) - timedelta(minutes=default_lookback_minutes)


def _set_last_scan_time(job_id: str, ts: datetime, failed_ids: Optional[List[str]] = None, **extra) -> None:
    db = db_live()
    data = {"last_scan_time": ts, "updated_at": datetime.now(timezone.utc), **extra}
    if failed_ids is not None:
        data["failed_product_ids"] = failed_ids
    db[STATE_COLLECTION].update_one(
        {"_id": job_id},
        {"$set": data},
        upsert=True,
    )


def _score_and_save(calc: HealthScoreCalculator, pid) -> Optional[dict]:
    result = calc.calculate(str(pid))
    if result is not None and "error" not in result:
        calc.save(result)
    return result


def _recalculate_and_save(
    product_ids: Iterable, calculator: Optional[HealthScoreCalculator] = None
) -> Tuple[int, bool, List[str]]:
    calc = calculator or HealthScoreCalculator()
    n_ok = 0
    failed_ids: List[str] = []
    with ThreadPoolExecutor(WORKERS) as pool:
        futures = {pool.submit(_score_and_save, calc, pid): pid for pid in product_ids}
        for fut in as_completed(futures):
            pid = futures[fut]
            try:
                result = fut.result()
            except Exception as e:  # noqa: BLE001
                failed_ids.append(str(pid))
                print(f"[f29_scheduler] Loi cham diem product_id={pid}: "
                      f"{type(e).__name__}: {e}", flush=True)
                continue
            if result is not None and "error" in result:
                print(f"[f29_scheduler] Bo qua: {result['error']}", flush=True)
                pool.shutdown(wait=False, cancel_futures=True)
                return n_ok, True, failed_ids
            if result is not None:
                n_ok += 1
    print(f"[f29_scheduler] Quet hoan tat: {n_ok} thanh cong, {len(failed_ids)} loi", flush=True)
    return n_ok, False, failed_ids


def scan_changed_products() -> int:
    if needs_full_rescan(db_live()):
        return nightly_full_rescan()
    if not _acquire_lock("lock_f29_minute_scan", ttl_seconds=180):
        print("[f29_scheduler] Lock scan_changed dang ban, bo qua luot nay.", flush=True)
        return 0
    try:
        db = db_live()
        scan_started_at = datetime.now(timezone.utc)
        last_scan_time = _get_last_scan_time(STATE_ID_MINUTE_SCAN)

        state_doc = db[STATE_COLLECTION].find_one({"_id": STATE_ID_MINUTE_SCAN}) or {}
        retry_ids = [ObjectId(i) for i in state_doc.get("failed_product_ids", []) if ObjectId.is_valid(i)]

        changed_ids = {
            p["_id"] for p in db["products"].find(
                {**LOC_SP_THAT, "updated_at": {"$gt": last_scan_time}}, {"_id": 1}
            )
        } | set(retry_ids)

        changed_variant_product_ids = list({
            v["product_id"] for v in db["product_variants"].find(
                {"updated_at": {"$gt": last_scan_time}}, {"product_id": 1}
            )
        })
        changed_review_product_ids = {
            r["product_id"] for r in db["reviews"].find(
                {"updated_at": {"$gt": last_scan_time}}, {"product_id": 1}
            ) if r.get("product_id")
        }

        changed_tag_ids = [t["_id"] for t in db["tags"].find({"updated_at": {"$gt": last_scan_time}}, {"_id": 1})]
        if changed_tag_ids:
            changed_ids |= {
                p["_id"] for p in db["products"].find({**LOC_SP_THAT, "tag_ids": {"$in": changed_tag_ids}}, {"_id": 1})
            }

        related_ids = list(set(changed_variant_product_ids) | changed_review_product_ids)
        if related_ids:
            changed_ids |= {
                p["_id"] for p in db["products"].find(
                    {**LOC_SP_THAT, "_id": {"$in": related_ids}}, {"_id": 1}
                )
            }

        n_ok, stopped, failed_ids = _recalculate_and_save(changed_ids)
        if not stopped:
            _set_last_scan_time(STATE_ID_MINUTE_SCAN, scan_started_at, failed_ids)
        return n_ok
    finally:
        _release_lock("lock_f29_minute_scan")


def needs_full_rescan(db) -> bool:
    state = db[STATE_COLLECTION].find_one({"_id": STATE_ID_NIGHTLY}) or {}
    return state.get("model_version") != MODEL_VERSION or state.get("stamp") != stamp()


def _prune_image_index(live_ids: List) -> None:
    if not live_ids:
        return
    try:
        constants.store_db()[IMAGE_INDEX].delete_many({"product_id": {"$nin": [str(i) for i in live_ids]}})
    except Exception as e:  # noqa: BLE001
        print(f"[f29_scheduler] Khong don duoc chi muc anh: {type(e).__name__}: {e}", flush=True)


def nightly_full_rescan() -> int:
    if not _acquire_lock("lock_f29_nightly_rescan", ttl_seconds=NIGHTLY_LOCK_SECONDS):
        print("[f29_scheduler] Lock nightly_rescan dang ban, bo qua luot nay.", flush=True)
        return 0
    try:
        db = db_live()
        scan_started_at = datetime.now(timezone.utc)

        all_ids = [p["_id"] for p in db["products"].find(LOC_SP_THAT, {"_id": 1})]
        _prune_image_index(all_ids)
        n_ok, stopped, failed_ids = _recalculate_and_save(all_ids) if all_ids else (0, False, [])
        if not stopped:
            _set_last_scan_time(STATE_ID_NIGHTLY, scan_started_at, model_version=MODEL_VERSION, stamp=stamp())
            _set_last_scan_time(STATE_ID_MINUTE_SCAN, scan_started_at, failed_ids)
        return n_ok
    finally:
        _release_lock("lock_f29_nightly_rescan")


def market_price_crawl():
    """F42: cào giá thị trường (Tiki) — 6:00 và 18:00 giờ VN. Khoá để nhiều tiến trình không cào trùng."""
    if not _acquire_lock("lock_f42_market_crawl", ttl_seconds=3600):
        print("[f42_crawl] Lock dang ban, bo qua luot nay.", flush=True)
        return
    try:
        from app.services.f42.market_crawler import run_crawl
        from app.services.f42.orchestrator import _get_data_db

        db = _get_data_db()
        if db is None:
            print("[f42_crawl] Khong ket noi duoc MongoDB data, bo qua.", flush=True)
            return
        s = run_crawl(db)
        print(f"[f42_crawl] {s['status']}: {s['keywords']} tu khoa, {s['items']} tin "
              f"({s['valid_items']} hop le), luu {s['saved']}, loi {len(s['errors'])}", flush=True)
    except Exception as e:  # noqa: BLE001
        print(f"[f42_crawl] Loi: {type(e).__name__}: {e}", flush=True)
    finally:
        _release_lock("lock_f42_market_crawl")


def etsy_market_crawl():
    """F42: cào giá tham khảo Etsy (quy đổi VND) — cùng lịch 6:00/18:00 giờ VN với Tiki."""
    if not _acquire_lock("lock_f42_etsy_crawl", ttl_seconds=3600):
        print("[f42_etsy_crawl] Lock dang ban, bo qua luot nay.", flush=True)
        return
    try:
        from app.services.f42.etsy_crawler import run_crawl_etsy
        from app.services.f42.orchestrator import _get_data_db

        db = _get_data_db()
        if db is None:
            print("[f42_etsy_crawl] Khong ket noi duoc MongoDB data, bo qua.", flush=True)
            return
        s = run_crawl_etsy(db)
        print(f"[f42_etsy_crawl] {s['status']}: {s['keywords']} tu khoa, {s['items']} tin "
              f"({s['valid_items']} hop le), luu {s['saved']}, loi {len(s['errors'])}", flush=True)
    except Exception as e:  # noqa: BLE001
        print(f"[f42_etsy_crawl] Loi: {type(e).__name__}: {e}", flush=True)
    finally:
        _release_lock("lock_f42_etsy_crawl")


def warm_seasonal_market():
    """Seasonal: tính trước từ khóa và catalog theo ngành x dịp, nạp Redis (khóa để không chạy trùng)."""
    if not _acquire_lock("lock_seasonal_market_warm", ttl_seconds=3600):
        return
    try:
        from datetime import datetime as _dt

        from app.services.f38.f38_warm import warm_seasonal_market_cache

        n = warm_seasonal_market_cache(_dt.now(VN_TZ).date())
        print(f"[seasonal_warm] da tinh truoc {n} cap nganh x dip", flush=True)
    except Exception as e:  # noqa: BLE001
        print(f"[seasonal_warm] Loi: {type(e).__name__}: {e}", flush=True)
    finally:
        _release_lock("lock_seasonal_market_warm")


_scheduler = None


def start_scheduler():
    global _scheduler
    if _scheduler is not None:
        return _scheduler

    # pyrefly: ignore[missing-import]
    from apscheduler.schedulers.background import BackgroundScheduler
    # pyrefly: ignore[missing-import]
    from apscheduler.triggers.cron import CronTrigger

    scheduler = BackgroundScheduler(timezone=VN_TZ)
    scheduler.add_job(
        scan_changed_products,
        "interval",
        seconds=300,
        id="f29_scan_changed",
        max_instances=1,
        coalesce=True,
        next_run_time=datetime.now(timezone.utc),
    )
    scheduler.add_job(
        nightly_full_rescan,
        CronTrigger(hour=0, minute=0, timezone=VN_TZ),
        id="f29_nightly_rescan",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=3600,
    )
    scheduler.add_job(
        market_price_crawl,
        CronTrigger(hour="6,18", minute=0, timezone=VN_TZ),
        id="f42_market_crawl",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=3600,
    )
    scheduler.add_job(
        etsy_market_crawl,
        CronTrigger(hour="6,18", minute=10, timezone=VN_TZ),
        id="f42_etsy_crawl",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=3600,
    )
    try:
        if needs_full_rescan(db_live()):
            scheduler.add_job(
                nightly_full_rescan,
                id="f29_boot_rescan",
                next_run_time=datetime.now(timezone.utc),
                max_instances=1,
                coalesce=True,
            )
    except Exception as e:  # noqa: BLE001
        print(f"[f29_scheduler] Khong kiem tra duoc quet lai khi khoi dong: {type(e).__name__}: {e}", flush=True)
    try:
        from app.core.listing_intel.jobs import register
        register(scheduler)
    except Exception as e:  # noqa: BLE001
        print(f"[f29_scheduler] Khong dang ky duoc job Listing Intel: {type(e).__name__}: {e}", flush=True)
    # Catalog đa sàn do GitHub Actions thu (collect-market.yml); ở đây chỉ tính trước phần thị trường của Seasonal
    scheduler.add_job(
        warm_seasonal_market,
        CronTrigger(hour="5,11,17,23", minute=20, timezone=VN_TZ),
        id="seasonal_market_warm",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=3600,
    )
    scheduler.start()
    _scheduler = scheduler
    return scheduler


def stop_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None


def run_daemon() -> None:
    import signal
    import time
    print("Khoi dong F29 Scheduler daemon...", flush=True)
    sched = start_scheduler()
    stop_daemon = False
    def _stop_sig(s, f):
        nonlocal stop_daemon
        stop_daemon = True
    signal.signal(signal.SIGINT, _stop_sig)
    signal.signal(signal.SIGTERM, _stop_sig)
    print("F29 Scheduler dang chay. Nhan Ctrl+C de dung.", flush=True)
    while not stop_daemon:
        time.sleep(1)
    stop_scheduler()
    print("F29 Scheduler da dung an toan.", flush=True)


if __name__ == "__main__":
    if "--daemon" in sys.argv:
        run_daemon()
    else:
        print("Quét thay đổi (F29 BR-181)...", flush=True)
        n = scan_changed_products()
        print(f"Đã chấm lại {n} sản phẩm thay đổi.", flush=True)
