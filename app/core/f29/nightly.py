from datetime import datetime, timedelta, timezone
from typing import Optional

from app.core.f29 import constants

LOCK_ID = "lock_f29_nightly_rescan"
HEARTBEAT_SECONDS = 600
BATCH = 25
STALE_AFTER = timedelta(hours=26)
RUNS = "scheduler_runs"


def _utc(ts: Optional[datetime]) -> Optional[datetime]:
    if ts is None:
        return None
    return ts.replace(tzinfo=timezone.utc) if ts.tzinfo is None else ts


def _state(s) -> dict:
    return s.db_live()[s.STATE_COLLECTION].find_one({"_id": s.STATE_ID_NIGHTLY}) or {}


def _save_state(s, **data) -> None:
    s.db_live()[s.STATE_COLLECTION].update_one({"_id": s.STATE_ID_NIGHTLY},
                                               {"$set": {**data, "updated_at": datetime.now(timezone.utc)}},
                                               upsert=True)


def due(s, db) -> bool:
    if s.needs_full_rescan(db):
        return True
    st = _state(s)
    now = datetime.now(timezone.utc)
    if st.get("status") in ("running", "paused"):
        beat = _utc(st.get("heartbeat"))
        return beat is None or now - beat > timedelta(seconds=HEARTBEAT_SECONDS)
    finished = _utc(st.get("finished_at"))
    return finished is not None and now - finished > STALE_AFTER


def _ages(ids: list) -> dict:
    coll = constants.store_db()["listing_health_scores"]
    return {d["product_id"]: _utc(d.get("computed_at"))
            for d in coll.find({"product_id": {"$in": ids}}, {"product_id": 1, "computed_at": 1})}


def _stale(ids: list, started: datetime) -> list:
    ages = _ages(ids)
    stale = [i for i in ids if ages.get(i) is None or ages[i] < started]
    return sorted(stale, key=lambda i: ages.get(i) or datetime.min.replace(tzinfo=timezone.utc))


def _batches(queue: list, started: datetime):
    for k in range(0, len(queue), BATCH):
        batch = _stale(queue[k:k + BATCH], started)
        if batch:
            yield batch


def _finish(s, started: datetime, status: str, n_ok: int, failed: list, reason: str = "") -> None:
    now = datetime.now(timezone.utc)
    data = {"status": status, "heartbeat": now, "n_ok": n_ok, "n_failed": len(failed), "reason": reason}
    if status == "finished":
        data |= {"finished_at": now, "model_version": s.MODEL_VERSION, "stamp": s.stamp()}
        s._set_last_scan_time(s.STATE_ID_MINUTE_SCAN, started, failed)
    _save_state(s, **data)
    s.db_live()[RUNS].insert_one({"job": "f29_nightly", "started_at": started, "ended_at": now, "status": status,
                                  "n_ok": n_ok, "n_failed": len(failed), "reason": reason})


def run(s) -> int:
    token = s._acquire_lock(LOCK_ID, HEARTBEAT_SECONDS)
    if not token:
        print("[f29_nightly] Lock dang ban, bo qua luot nay.", flush=True)
        return 0
    st, now = _state(s), datetime.now(timezone.utc)
    resume = st.get("status") in ("running", "paused") and st.get("run_started_at") is not None
    started = _utc(st["run_started_at"]) if resume else now
    n_ok, failed = 0, []
    try:
        _save_state(s, status="running", run_started_at=started, heartbeat=now, reason="")
        ids = [p["_id"] for p in s.db_live()["products"].find(s.LOC_SP_THAT, {"_id": 1})]
        s._prune_image_index(ids)
        calc = s.HealthScoreCalculator()
        for batch in _batches(_stale(ids, started), started):
            ok, stopped, fail = s._recalculate_and_save(batch, calc)
            n_ok, failed = n_ok + ok, failed + fail
            if stopped:
                _finish(s, started, "paused", n_ok, failed, "Thieu cau hinh trong so, se thu lai")
                return n_ok
            s._renew_lock(LOCK_ID, token, HEARTBEAT_SECONDS)
            _save_state(s, heartbeat=datetime.now(timezone.utc), n_ok=n_ok, n_failed=len(failed))
        _finish(s, started, "finished", n_ok, failed)
        return n_ok
    except Exception as e:  # noqa: BLE001
        print(f"[f29_nightly] Tam dung: {type(e).__name__}: {e}", flush=True)
        try:
            _finish(s, started, "paused", n_ok, failed, f"{type(e).__name__}: {e}"[:200])
        except Exception:  # noqa: BLE001
            pass
        return n_ok
    finally:
        s._release_lock(LOCK_ID, token)
