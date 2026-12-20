import os
import sys
from pathlib import Path
from typing import Any

# Thêm thư mục gốc vào sys.path để cho phép chạy trực tiếp `python app/main.py`
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from app.config import settings
from app.api.v1._template import che_do_xac_thuc
from app.api.v1.analytics_routes import gan_vao as gan_analytics
from app.api.v1.cccd_ocr import router as cccd_ocr_router
from app.api.v1.f42_smart_suggestion import router as smart_suggestion_router
from app.api.v1.f30_internal import router as f30_internal_router
from app.api.v1.llm_internal import router as llm_internal_router
from app.api.v1.vision_segment import router as vision_segment_router

@asynccontextmanager
async def lifespan(app: FastAPI):
    """In lúc khởi động: hôm nay mấy tính năng đã chạy thật, mấy cái còn là khung.

    Dùng lifespan chứ không phải @app.on_event: starlette 1.6 đã bỏ on_event.
    """
    def ra(*d):
        print(*d, flush=True)

    that = sorted(f for f, v in TRANG_THAI_F.items() if v == "that")
    khung = sorted(f for f, v in TRANG_THAI_F.items() if v == "khung")

    ra("=" * 72)
    ra(f"  VietCraft AI Analytics  ·  {len(that)}/{len(TRANG_THAI_F)} tinh nang co code that")
    if khung:
        ra(f"  Con la khung (tra 503): {', '.join(khung)}")

    ra("-" * 72)
    try:
        from pymongo import MongoClient

        from app.core.writer import MART_SCHEMA
        cl = MongoClient(settings.MONGO_URI, serverSelectionTimeoutMS=3000)
        rong = [t for t in MART_SCHEMA if cl[settings.MONGO_DB_SEED][t].estimated_document_count() == 0]
        cl.close()
        if rong:
            ra(f"  [!] {len(rong)}/{len(MART_SCHEMA)} bang mart CON RONG: {', '.join(sorted(rong))}")
            ra("      Endpoint doc cac bang do se tra 503 mart_not_ready.")
            ra("      Khac phuc:  python -m app.core.build_marts --all")
        else:
            ra(f"  [OK] Ca {len(MART_SCHEMA)} bang mart deu co du lieu. Goi API la ra so.")
    except Exception as e:
        ra(f"  [?] Chua kiem duoc mart: {type(e).__name__}. Kiem MONGODB_URI trong app/.env.")
        ra("      API van khoi dong, nhung se tra 503 neu khong noi duoc MongoDB.")

    che_do = che_do_xac_thuc()
    ra("-" * 72)
    if che_do:
        ra(f"  [!!] XAC THUC DANG {che_do}")
        ra("       Chi dung khi dang viet tinh nang. TAT truoc khi deploy hay demo.")
    else:
        ra("  [OK] Xac thuc DANG BAT. Moi endpoint tra 401 neu khong co token.")
        ra("       Chua co SPEC-04 (JWT) thi chay thu bang: DEV_SHOP_ID=shp_00017")
    if os.getenv("AI_GATEWAY_SECRET", "").strip():
        ra("  [OK] Gateway BE san: BAT (AI_GATEWAY_SECRET). BE goi kem X-Shop-Id da xac thuc.")
    else:
        ra("  [!]  Gateway BE san: TAT. Dat AI_GATEWAY_SECRET giong ben BE de san goi duoc.")
    try:
        from app.core.f29.shared import embedder
        if embedder.available():
            ra(f"  [OK] F29: model SigLIP san sang o {embedder.MODEL_DIR}")
        else:
            ra(f"  [!!] F29: THIEU model SigLIP o {embedder.MODEL_DIR} (LI_MODEL_DIR).")
            ra("       Cac check anh cua F29 tam tat. Tai: python -m scripts.siglip.fetch_models")
    except Exception as e:
        ra(f"  [!] Listing Intel: khong kiem duoc model ONNX: {type(e).__name__}")
    ra("  Swagger:  <dia chi uvicorn in o tren> + /docs")

    try:
        from app.services.f42.comparable_pricing import ComparableIndex
        if ComparableIndex.get() is not None:
            ra("  [OK] F42 comparable index (TF-IDF): da fit san (warm-up), request dau khong con cham.")

            def warm_f42_snapshots():
                # Nạp sẵn giá thị trường + sản phẩm sàn (Atlas chậm: 20–50s) để request đầu không phải chờ
                try:
                    from app.services.f42.orchestrator import _get_data_db, _get_live_db
                    idx = ComparableIndex.get()
                    idx.refresh_market(_get_data_db())
                    idx.refresh_live(_get_live_db())
                    print("  [OK] F42: da nap san gia thi truong + san pham san (nen).", flush=True)
                except Exception as e:  # noqa: BLE001
                    print(f"  [!] F42 nap san that bai: {type(e).__name__}: {e}", flush=True)

            import threading as _th
            _th.Thread(target=warm_f42_snapshots, daemon=True, name="f42-warm").start()
        else:
            ra("  [!] F42: thieu tiki23/tiki26.parquet, goi y gia se dung tam gia cao trong MongoDB.")
    except Exception as e:
        ra(f"  [!] F42 comparable index khong warm-up duoc: {type(e).__name__}: {e}")

    def warm_f29():
        try:
            from PIL import Image

            from app.core.f29.checks import category, describe
            from app.core.f29.shared import embedder
            from app.core.trends import trend_store
            trend_store.weekly_series()
            embedder.embed_texts(["warm"])
            embedder.embed_images([Image.new("RGB", (32, 32))])
            category._model()
            describe._model()
            ra("  [OK] F29: da warm-up SigLIP, B1, B2 va du lieu xu huong.")
        except Exception as e:
            ra(f"  [!] F29 warm-up loi: {type(e).__name__}: {e}")

    import threading
    threading.Thread(target=warm_f29, daemon=True).start()

    def warm_cccd_ocr():
        try:
            from app.services.cccd_ocr_service import warm_up
            warm_up()
            ra("  [OK] OCR CCCD: da nap san model.")
        except Exception as e:
            ra(f"  [!] OCR CCCD warm-up loi: {type(e).__name__}: {e}")

    threading.Thread(target=warm_cccd_ocr, daemon=True).start()

    try:
        from app.core.response_cache import start_refresher
        if start_refresher():
            ra("  [OK] Response cache: Redis san sang, luong lam moi truoc (Seasonal) da bat.")
        else:
            ra("  [!] Response cache: KHONG co Redis (REDIS_URL) -> chi cache trong tien trinh.")
    except Exception as e:
        ra(f"  [!] Response cache KHONG bat duoc: {type(e).__name__}: {e}")

    if settings.ENABLE_INPROCESS_SCHEDULER:
        try:
            from app.core.f29.scheduler import start_scheduler
            start_scheduler()
            ra("  [OK] F29 scheduler: da bat (in-process).")
        except Exception as e:
            ra(f"  [!] F29 scheduler KHONG bat duoc: {type(e).__name__}: {e}")
        try:
            from app.core.seasonal_dl_scheduler import start as start_seasonal_scheduler
            start_seasonal_scheduler()
            ra("  [OK] Seasonal DL scheduler: da kiem tra (in-process).")
        except Exception as e:
            ra(f"  [!] Seasonal DL scheduler KHONG bat duoc: {type(e).__name__}: {e}")
    else:
        ra("  [-] F29 scheduler: TAT trong tien trinh web (chay bang worker rieng).")
    ra("=" * 72)

    yield

    try:
        from app.core.f29.scheduler import stop_scheduler
        stop_scheduler()
    except Exception:
        pass
    try:
        from app.core.seasonal_dl_scheduler import stop as stop_seasonal_scheduler
        stop_seasonal_scheduler()
    except Exception:
        pass


app = FastAPI(
    lifespan=lifespan,
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    openapi_url=f"{settings.API_V1_STR}/openapi.json"
)

CORS_ORIGINS = [o.strip() for o in os.getenv(
    "CORS_ORIGINS",
    "http://localhost:3000,http://localhost:5173,http://localhost:4174",
).split(",") if o.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.exception_handler(HTTPException)
async def _loi_theo_hop_dong(request: Request, exc: HTTPException):
    body = exc.detail if isinstance(exc.detail, dict) else {"error": str(exc.detail)}
    return JSONResponse(status_code=exc.status_code, content=body, headers=exc.headers)


@app.exception_handler(RequestValidationError)
async def _tham_so_sai(request: Request, exc: RequestValidationError):
    """422 của FastAPI -> 400 invalid_param như hợp đồng đã ghi."""
    loi = exc.errors()[0] if exc.errors() else {}
    truong = ".".join(str(x) for x in loi.get("loc", [])[1:]) or "unknown"
    return JSONResponse(status_code=400,
                        content={"error": "invalid_param", "field": truong})


@app.exception_handler(Exception)
async def _loi_khong_ngo(request: Request, exc: Exception):
    """Không để lọt nội dung lỗi gốc của Python ra ngoài (hợp đồng mục 1).

    Vẫn in đầy đủ vào log của server để còn gỡ được.
    """
    import traceback
    traceback.print_exc()
    return JSONResponse(status_code=500, content={"error": "internal_error"})


# Health endpoint
@app.get("/health")
def read_health():
    return {"status": "ok", "service": "ai-analytics"}


@app.get("/ready")
def read_ready():
    from datetime import datetime, timezone

    from app.api.v1._live import db_live
    from app.api.v1._mart import db

    try:
        db_live().command("ping")
    except Exception as e:
        return JSONResponse(
            status_code=503,
            content={"status": "not_ready", "reason": "mongo_unreachable", "detail": str(e)[:200]},
        )

    try:
        mart_db = db()
        co_mart = (
            mart_db["mart_listing_quality"].count_documents({}, limit=1) > 0
            or mart_db["listing_health"].count_documents({}, limit=1) > 0
        )
    except Exception:
        co_mart = False

    if not co_mart:
        return JSONResponse(status_code=503, content={"status": "not_ready", "reason": "mart_empty"})

    body: dict[str, Any] = {"status": "ok"}

    try:
        from app.core.f29.constants import store_db
        latest = store_db()["listing_health_scores"].find_one({}, sort=[("computed_at", -1)])
        if latest and latest.get("computed_at"):
            raw = latest["computed_at"]
            computed_at = None
            if isinstance(raw, str):
                computed_at = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            elif isinstance(raw, datetime):
                computed_at = raw if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
            if computed_at is not None:
                gio_tre = (datetime.now(timezone.utc) - computed_at).total_seconds() / 3600.0
                if gio_tre > 26:
                    body["status"] = "stale"
                    body["last_run_hours_ago"] = round(gio_tre, 1)
    except Exception:
        pass

    return JSONResponse(status_code=200, content=body)


TRANG_THAI_F = gan_analytics(app)

# Include routes
app.include_router(cccd_ocr_router, prefix=f"{settings.API_V1_STR}/ocr/cccd", tags=["CCCD OCR & Verification"])
app.include_router(smart_suggestion_router)
app.include_router(f30_internal_router)
app.include_router(llm_internal_router)
app.include_router(vision_segment_router)



if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=settings.PORT)
