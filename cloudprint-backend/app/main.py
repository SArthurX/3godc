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

from fastapi import FastAPI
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



# ── FastAPI App ───────────────────────────────────
app = FastAPI(
    title="CloudPrint 3D 列印自動化平台",
    description=(
        "無人化 3D 列印服務平台 API。"
        "上傳 STL 模型檔，自動切片、計價、排程列印。"
    ),
    version="0.1.0-mvp",
    lifespan=lifespan,
)

# ── CORS（MVP 階段允許所有來源）────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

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
