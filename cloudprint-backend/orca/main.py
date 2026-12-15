"""
OrcaSlicer Cloud Slicing Microservice — FastAPI Entrypoint
---------------------------------------------------------
獨立的無頭 OrcaSlicer 切片 API，提供健康檢查、3MF 設定檔同步管理、
模型安全切片與 G-code 下載端點。

模組分工：
  - orca.config   : 環境設定、大小上限、強度預設檔
  - orca.auth     : Bearer Token 認證
  - orca.threemf  : 3MF ZIP 安全驗證與 Binary STL 幾何萃取
  - orca.gcode    : G-code 尾部克重／時間解析與格式化
  - orca.profiles : 3MF 切片設定檔解析、快取與原子讀寫
  - orca.slicer   : OrcaSlicer CLI 組裝、子程序執行與任務清理
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import json
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse, StreamingResponse

from .auth import verify_orca_auth
from .config import MAX_PROFILE_UPLOAD_BYTES, config, logger
from .log_stream import (
    install_log_stream_handler,
    log_broadcaster,
    matches_log_filter,
    parse_level_floor,
)
from .profiles import (
    delete_profile_files,
    list_profiles_summary,
    load_3mf_profile,
    save_uploaded_profile,
    validate_profile_id,
)
from .slicer import SliceResponse, execute_slice_job, resolve_job_gcode

install_log_stream_handler()


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    install_log_stream_handler()
    logger.info("🔪 OrcaSlicer Microservice 啟動就緒")
    yield


app = FastAPI(
    title="OrcaSlicer Cloud Service",
    version="1.0.0",
    lifespan=_lifespan,
    docs_url="/docs" if config.enable_docs else None,
    redoc_url=None,
    openapi_url="/openapi.json" if config.enable_docs else None,
)


@app.get("/")
def root():
    return {
        "status": "ok",
        "service": "OrcaSlicer Cloud Microservice",
        "health": "/health",
    }


@app.get("/health")
def health():
    orca_bin_exists = Path(config.orca_bin).exists()
    try:
        prof = load_3mf_profile()
        return {
            "status": "ok",
            "configured": True,
            "active_profile_id": prof["profile_id"],
            "config_hash": prof["config_hash"],
            "profile_3mf": prof["filename"],
            "filament": prof["filament"],
            "machine": prof["machine"],
            "process": prof["process"],
            "orca_bin_exists": orca_bin_exists,
            "profiles": {
                "profile_3mf": True,
                "machine": True,
                "process": True,
                "filament": True,
            },
        }
    except (ValueError, FileNotFoundError):
        # 尚未透過 /admin 上傳並啟用 3MF 設定檔屬全新安裝之正常狀態，服務本身仍可接受 /profiles 上傳同步
        return {
            "status": "ok",
            "configured": False,
            "active_profile_id": None,
            "config_hash": None,
            "profile_3mf": None,
            "filament": None,
            "machine": None,
            "process": None,
            "orca_bin_exists": orca_bin_exists,
            "profiles": {
                "profile_3mf": False,
                "machine": False,
                "process": False,
                "filament": False,
            },
        }
    except Exception as e:
        logger.warning(f"健康檢查讀取 3MF 設定檔失敗: {e}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="切片設定檔格式異常",
        )


@app.get("/config-hash", dependencies=[Depends(verify_orca_auth)])
def get_config_hash(profile_id: str | None = None):
    try:
        prof = load_3mf_profile(profile_id)
    except Exception as e:
        logger.warning(f"讀取 3MF 設定檔雜湊失敗: {e}")
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="找不到或無法解析指定的切片設定檔",
        )
    return {
        "profile_id": prof["profile_id"],
        "config_hash": prof["config_hash"],
        "profile_3mf": prof["filename"],
        "filament": prof["filament"],
        "machine": prof["machine"],
        "process": prof["process"],
    }


@app.get("/profiles", dependencies=[Depends(verify_orca_auth)])
def list_profiles():
    return list_profiles_summary()


@app.post("/profiles", dependencies=[Depends(verify_orca_auth)])
async def upload_profile(
    file: UploadFile = File(..., description="欲同步儲存的 .3mf 設定檔"),
    profile_id: str | None = Form(None, description="指定設定檔代號"),
):
    raw_name = file.filename or "profile.3mf"
    candidate_id = (profile_id or "").strip() or Path(raw_name).stem
    try:
        clean_id = validate_profile_id(candidate_id)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(e))

    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_PROFILE_UPLOAD_BYTES:
            chunks.clear()
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail="3MF 設定檔超過 25MB 大小上限",
            )
        chunks.append(chunk)
    raw_bytes = b"".join(chunks)
    chunks.clear()

    try:
        return save_uploaded_profile(clean_id, raw_bytes)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(e))
    except OSError as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@app.delete("/profiles/{profile_id}", dependencies=[Depends(verify_orca_auth)])
def delete_profile(profile_id: str):
    try:
        clean_id = validate_profile_id(profile_id)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(e))

    try:
        deleted = delete_profile_files(clean_id)
    except OSError as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))
    return {"success": True, "profile_id": clean_id, "deleted": deleted}


@app.post("/slice", response_model=SliceResponse, dependencies=[Depends(verify_orca_auth)])
async def slice_model(
    file: list[UploadFile] | None = File(None, description="STL 或 3MF 模型檔案（單檔或多檔 ≤ 50MB）"),
    files: list[UploadFile] | None = File(None, description="多模型同盤列印 STL 或 3MF 檔案清單（≤ 50MB）"),
    scale: float = Form(100.0, description="縮放百分比 (1.0 - 1000.0)"),
    orientation: str = Form("original", description="擺放策略: original | ground_largest | algorithm_best"),
    strength: str = Form("standard", description="強度預設檔: standard | durable | strong"),
    ensure_on_bed: bool = Form(True, description="確保模型底部貼齊熱床 Z=0"),
    enable_support: bool = Form(True, description="啟用自動支撐"),
    profile_id: str | None = Form(None, description="指定使用的 3MF 設定檔 ID（未傳則讀取 active profile；未設定則報錯）"),
    filament_slot: int | None = Form(None, ge=0, le=15, description="多槽 3MF 指定使用的單色耗材槽位 (0-based)"),
    preserve_3mf: bool = Form(
        False,
        description="受信任內部呼叫專用：為 True 且上傳 .3mf 時跳過 STL 展平以保留多色分件與 Extruder 槽位對應",
    ),
):
    upload_list = [u for u in ((file or []) + (files or [])) if u is not None]
    return await execute_slice_job(
        upload_list=upload_list,
        scale=scale,
        orientation=orientation,
        strength=strength,
        ensure_on_bed=ensure_on_bed,
        enable_support=enable_support,
        profile_id=profile_id,
        filament_slot=filament_slot,
        preserve_3mf=preserve_3mf,
    )


@app.get("/download/{job_id}", dependencies=[Depends(verify_orca_auth)])
def download_gcode(job_id: str):
    target = resolve_job_gcode(job_id)
    return FileResponse(target, filename=target.name, media_type="text/plain")


@app.get("/logs", dependencies=[Depends(verify_orca_auth)])
def get_logs(
    limit: int = Query(default=200, ge=1, le=800),
    level: str = Query(default="ALL", max_length=16),
    q: str = Query(default="", max_length=120),
):
    return {
        "success": True,
        "service": "orca",
        "entries": log_broadcaster.snapshot(limit=limit, level=level, query=q),
        **log_broadcaster.stats(),
    }


@app.get("/logs/stream", dependencies=[Depends(verify_orca_auth)])
async def stream_logs(
    tail: int = Query(default=100, ge=0, le=800),
    level: str = Query(default="ALL", max_length=16),
    q: str = Query(default="", max_length=120),
):
    min_levelno = parse_level_floor(level)
    initial_entries = log_broadcaster.snapshot(limit=tail, level=level, query=q) if tail > 0 else []
    try:
        sub_id, queue = log_broadcaster.subscribe()
    except RuntimeError as e:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(e))

    async def event_generator():
        try:
            init_payload = {"service": "orca", "entries": initial_entries, **log_broadcaster.stats()}
            yield f"event: init\ndata: {json.dumps(init_payload, ensure_ascii=False)}\n\n"
            last_id = initial_entries[-1]["id"] if initial_entries else 0
            while True:
                try:
                    entry = await asyncio.wait_for(queue.get(), timeout=20.0)
                    if entry["id"] <= last_id:
                        continue
                    last_id = entry["id"]
                    if matches_log_filter(entry, min_levelno=min_levelno, query=q):
                        yield f"event: log\ndata: {json.dumps(entry, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            log_broadcaster.unsubscribe(sub_id)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/logs/clear", dependencies=[Depends(verify_orca_auth)])
def clear_logs():
    cleared = log_broadcaster.clear()
    logger.info(f"🧹 已清空 Orca 即時日誌緩衝區（清除 {cleared} 筆）")
    return {"success": True, "service": "orca", "cleared": cleared}
