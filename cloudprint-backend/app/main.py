"""
CloudPrint Backend — FastAPI 應用程式入口

啟動指令：
    uvicorn app.main:app --reload --port 8000

API 文件：
    http://localhost:8000/docs   (Swagger UI)
    http://localhost:8000/redoc  (ReDoc)
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

from app.config import settings
from app.api.v1.router import router as v1_router

# ── Logging 設定 ──────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


# ── Lifespan（啟動/關閉事件）─────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI):
    """應用程式生命週期管理。"""
    from app.services.moonraker import moonraker

    # Startup
    settings.upload_path.mkdir(parents=True, exist_ok=True)
    settings.gcode_path.mkdir(parents=True, exist_ok=True)

    logger.info("🚀 CloudPrint Backend 啟動")
    logger.info(f"   📂 上傳目錄: {settings.upload_path.resolve()}")
    logger.info(f"   📂 Gcode 目錄: {settings.gcode_path.resolve()}")
    logger.info(f"   🔧 Mock Slicer: {settings.mock_slicer}")
    if not settings.mock_slicer:
        logger.info(f"   🔧 OrcaSlicer: {settings.orca_slicer_path}")
    logger.info(
        f"   💰 計價: {settings.price_per_gram}元/g, "
        f"最低{settings.min_print_fee}元, "
        f"運費{settings.shipping_fee}元"
    )
    logger.info(f"   🖨️  Moonraker: {settings.moonraker_host}")
    logger.info(f"   📷 攝影機: {settings.webcam_stream_url}")

    yield

    # Shutdown
    await moonraker.close()
    logger.info("👋 CloudPrint Backend 關閉")



import secrets

# ── FastAPI App ───────────────────────────────────
_is_dev = settings.environment == "development" or settings.enable_docs

app = FastAPI(
    title="CloudPrint 3D 列印自動化平台",
    description=(
        "無人化 3D 列印服務平台 API。"
        "上傳 STL 模型檔，自動切片、計價、排程列印。"
    ),
    version="0.1.0-mvp",
    lifespan=lifespan,
    docs_url="/docs" if _is_dev else None,
    redoc_url=None,
    openapi_url="/openapi.json" if _is_dev else None,
)

# ── CORS 白名單 ──────────────────────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins_list,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-CloudPrint-Client"],
)

# ── 安全防禦：自訂標頭與認證驗證（防範跨站簡單請求直接攻擊）───────
@app.middleware("http")
async def verify_custom_header(request: Request, call_next):
    """
    對所有修改狀態的 HTTP 方法 (POST/PUT/DELETE/PATCH) 要求自訂標頭或合法管理員 Authorization。
    瀏覽器發送自訂標頭時強制發起 OPTIONS Preflight，被 CORS 攔截後請求根本無法送達後端。
    """
    if request.method in ("POST", "PUT", "DELETE", "PATCH"):
        if request.url.path.startswith("/api/"):
            client_header = request.headers.get("x-cloudprint-client")
            auth_header = request.headers.get("authorization")

            is_valid_admin = False
            if auth_header and settings.admin_token:
                parts = auth_header.strip().split()
                if len(parts) == 2 and parts[0].lower() == "bearer":
                    is_valid_admin = secrets.compare_digest(parts[1], settings.admin_token)

            if client_header != "1" and not is_valid_admin:
                return Response(
                    status_code=status.HTTP_403_FORBIDDEN,
                    content='{"error":"FORBIDDEN","detail":"缺少有效的客戶端安全標頭 (X-CloudPrint-Client) 或授權憑證。"}',
                    media_type="application/json",
                )
    return await call_next(request)

# ── 壓縮（G-code 預覽檔較大）
app.add_middleware(GZipMiddleware, minimum_size=1024)

# ── 掛載路由 ──────────────────────────────────────
app.include_router(v1_router)


# ── 健康檢查 ──────────────────────────────────────
@app.get("/health", tags=["系統"])
async def health_check():
    """伺服器健康檢查。"""
    return {
        "status": "ok",
        "service": "cloudprint-backend",
        "mock_slicer": settings.mock_slicer,
    }
