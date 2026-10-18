"""
CloudPrint Backend — POST /api/v1/slice-estimate

接收前端上傳的 .stl 檔案，呼叫 OrcaSlicer CLI 切片，
回傳克重、列印時間與報價。
"""

import logging
import uuid
from pathlib import Path

from fastapi import APIRouter, HTTPException, UploadFile, File, status

from app.config import settings
from app.schemas.slice import SliceEstimateResponse, SliceErrorResponse
from app.services.slicer import (
    slicer_service,
    calculate_price,
    SliceTimeoutError,
    SliceFailedError,
    GcodeParseError,
)

logger = logging.getLogger(__name__)

router = APIRouter()


@router.post(
    "/slice-estimate",
    response_model=SliceEstimateResponse,
    summary="STL 切片試算",
    description="上傳 .stl 檔案，自動切片並回傳克重、預估列印時間與報價。",
    responses={
        400: {"model": SliceErrorResponse, "description": "檔案格式錯誤"},
        413: {"model": SliceErrorResponse, "description": "檔案過大"},
        422: {"model": SliceErrorResponse, "description": "切片或解析失敗"},
        504: {"model": SliceErrorResponse, "description": "切片超時"},
    },
)
async def slice_estimate(
    file: UploadFile = File(..., description="STL 3D 模型檔案（≤ 50MB）"),
):
    """上傳 STL 檔案，執行 OrcaSlicer 切片試算。

    流程：
    1. 驗證檔案副檔名為 .stl
    2. 驗證檔案大小 ≤ 50MB
    3. 儲存至臨時目錄
    4. 呼叫 OrcaSlicer CLI 切片
    5. 解析 gcode，計算報價
    6. 回傳 SliceEstimateResponse
    """
    # ── 1. 驗證副檔名 ──────────────────────────
    filename = file.filename or "unknown"
    if not filename.lower().endswith(".stl"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "INVALID_FILE_TYPE",
                "detail": f"僅接受 .stl 檔案，收到: {filename}",
            },
        )

    # ── 2. 讀取並驗證檔案大小 ────────────────────
    try:
        content = await file.read()
    except Exception as e:
        logger.error(f"讀取上傳檔案失敗: {e}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "FILE_READ_ERROR",
                "detail": "無法讀取上傳檔案，請確認檔案未損毀。",
            },
        )

    if len(content) > settings.max_upload_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail={
                "error": "FILE_TOO_LARGE",
                "detail": (
                    f"檔案大小 {len(content) / 1024 / 1024:.1f}MB "
                    f"超過上限 {settings.max_upload_size_mb}MB。"
                ),
            },
        )

    if len(content) == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "EMPTY_FILE",
                "detail": "上傳的檔案為空，請重新選擇檔案。",
            },
        )

    # ── 3. 儲存到上傳目錄 ────────────────────────
    upload_dir = settings.upload_path
    upload_dir.mkdir(parents=True, exist_ok=True)

    # 使用 UUID 避免檔名衝突，保留原始檔名作為參考
    job_id = uuid.uuid4().hex[:12]
    safe_name = f"{job_id}.stl"
    stl_path = upload_dir / safe_name

    try:
        stl_path.write_bytes(content)
        logger.info(f"📁 已儲存 STL: {stl_path} ({len(content) / 1024:.1f}KB)")
    except OSError as e:
        logger.error(f"儲存 STL 檔案失敗: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "error": "FILE_SAVE_ERROR",
                "detail": "伺服器儲存檔案時發生錯誤，請稍後再試。",
            },
        )

    # ── 4. 呼叫切片引擎 ──────────────────────────
    try:
        result = await slicer_service.estimate(stl_path)
    except SliceTimeoutError as e:
        logger.warning(f"⏱️ 切片超時: {e}")
        _cleanup_file(stl_path)
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail={
                "error": "SLICE_TIMEOUT",
                "detail": str(e),
            },
        )
    except SliceFailedError as e:
        logger.error(f"❌ 切片失敗: {e}")
        _cleanup_file(stl_path)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "error": "SLICE_FAILED",
                "detail": str(e),
            },
        )
    except GcodeParseError as e:
        logger.error(f"❌ Gcode 解析失敗: {e}")
        _cleanup_file(stl_path)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "error": "GCODE_PARSE_ERROR",
                "detail": str(e),
            },
        )
    except Exception as e:
        logger.exception(f"💥 未預期的切片錯誤: {e}")
        _cleanup_file(stl_path)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "error": "UNEXPECTED_ERROR",
                "detail": "切片過程發生未預期錯誤，請聯繫客服。",
            },
        )

    # ── 5. 計算報價 ──────────────────────────────
    material_cost, shipping_cost, total_price = calculate_price(result.weight_g)

    # ── 6. 回傳結果 ──────────────────────────────
    gcode_filename = result.gcode_path.name if result.gcode_path else None

    return SliceEstimateResponse(
        model_weight_g=round(result.weight_g, 2),
        estimated_print_time_sec=result.print_time_sec,
        estimated_print_time_human=result.print_time_human,
        material_cost=material_cost,
        shipping_cost=shipping_cost,
        total_price=total_price,
        is_mock=settings.mock_slicer,
        warnings=[],
        job_id=job_id,
        stl_filename=filename,
        gcode_filename=gcode_filename,
    )


def _cleanup_file(path: Path) -> None:
    """靜默清理暫存檔案。"""
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass
