"""
CloudPrint Backend — POST /api/v1/slice-estimate

接收前端上傳的 .stl 檔案，呼叫 OrcaSlicer CLI 切片，
回傳克重、列印時間與報價。
"""

import asyncio
import hashlib
import logging
import re
import secrets
import uuid
from pathlib import Path

from fastapi import APIRouter, Form, Header, HTTPException, UploadFile, File, Request, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
import tempfile

from app.config import settings
from app.schemas.slice import SliceEstimateResponse, SliceErrorResponse
from app.services.stl_utils import StlParseError, scale_stl, stl_dimensions
from app.services.threemf_utils import ThreeMFParseError, extract_stl_from_3mf
from app.services.slicer import (
    slicer_service,
    profile_manager,
    load_3mf_profile,
    calculate_price,
    SlicerProfileError,
    SliceTimeoutError,
    SliceFailedError,
    GcodeParseError,
)

logger = logging.getLogger(__name__)

router = APIRouter()

# 預設成型體積 fallback (mm)，實際檢查時優先讀取選用之 3MF 設定檔內嵌尺寸
BUILD_VOLUME = (220.0, 220.0, 240.0)


def _require_admin(authorization: str | None) -> None:
    """驗證管理員 Bearer Token（用於切換預設 3MF、上傳與刪除設定檔）。"""
    if not settings.admin_token:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="伺服器尚未設定 ADMIN_TOKEN，無法執行設定檔管理操作。",
        )
    if not authorization:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="需要管理員授權憑證 (Authorization: Bearer <token>)",
        )
    parts = authorization.strip().split()
    if len(parts) != 2 or parts[0].lower() != "bearer" or not secrets.compare_digest(parts[1], settings.admin_token):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="管理員授權憑證無效。",
        )


def _oversize_error(
    dims: tuple[float, float, float],
    limits: tuple[float, float, float] = BUILD_VOLUME,
) -> HTTPException:
    """組出可供前端顯示與提供縮放建議的超限錯誤。"""
    ratios = [limit / d for d, limit in zip(dims, limits) if d > 0]
    max_scale = int(min(ratios) * 100)  # 無條件捨去，確保縮放後不超限
    over = [
        f"{axis} 軸 {d:.1f}mm（上限 {limit:.0f}mm）"
        for axis, d, limit in zip("XYZ", dims, limits)
        if d > limit
    ]
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail={
            "error": "MODEL_OVERSIZE",
            "detail": "模型超出成型範圍：" + "、".join(over) + f"。可縮放至 {max_scale}% 以內。",
            "dimensions": {"x": round(dims[0], 1), "y": round(dims[1], 1), "z": round(dims[2], 1)},
            "limits": {"x": limits[0], "y": limits[1], "z": limits[2]},
            "max_scale_percent": max(max_scale, 1),
        },
    )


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
    request: Request,
    file: UploadFile = File(..., description="STL 3D 模型檔案（≤ 50MB）"),
    scale: float = Form(100, ge=1, le=1000, description="等比例縮放百分比"),
    orientation: str = Form("original", description="擺放策略: original | ground_largest | algorithm_best"),
    profile_id: str | None = Form(None, description="指定使用的 3MF 設定檔代號（未傳則使用明確設定之 active profile；未設定則報錯）"),
):
    """上傳 STL 檔案，執行 OrcaSlicer 切片試算。

    流程：
    0. 檢查 Content-Length 標頭
    1. 驗證檔案副檔名為 .stl 或 .3mf
    2. 分塊流式驗證檔案大小 ≤ 50MB 並防範記憶體重複複製
    3. 儲存至臨時目錄
    4. 呼叫 OrcaSlicer CLI 切片
    5. 解析 gcode，計算報價
    6. 回傳 SliceEstimateResponse
    """
    # ── 0. 檢查 Content-Length 標頭 ────────────
    cl_header = request.headers.get("content-length")
    if cl_header and cl_header.isdigit():
        if int(cl_header) > settings.max_upload_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail={
                    "error": "FILE_TOO_LARGE",
                    "detail": f"檔案大小超過上限 {settings.max_upload_size_mb}MB。",
                },
            )

    # ── 1. 驗證副檔名 ──────────────────────────
    filename = file.filename or "unknown"
    lower_name = filename.lower()
    if not lower_name.endswith((".stl", ".3mf")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "INVALID_FILE_TYPE",
                "detail": f"僅接受 .stl 或 .3mf 檔案，收到: {filename}",
            },
        )

    # ── 2. 分塊流式讀取並驗證檔案大小（防止惡意大檔案造成記憶體溢出 OOM）────
    chunk_size = 1024 * 1024  # 1MB chunk
    max_bytes = settings.max_upload_bytes
    total_bytes = 0
    spooled = tempfile.SpooledTemporaryFile(max_size=10 * 1024 * 1024)

    try:
        while True:
            chunk = await file.read(chunk_size)
            if not chunk:
                break
            total_bytes += len(chunk)
            if total_bytes > max_bytes:
                spooled.close()
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail={
                        "error": "FILE_TOO_LARGE",
                        "detail": (
                            f"檔案大小超過上限 {settings.max_upload_size_mb}MB。"
                        ),
                    },
                )
            spooled.write(chunk)
    except HTTPException:
        spooled.close()
        raise
    except Exception as e:
        spooled.close()
        logger.error(f"讀取上傳檔案失敗: {e}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "FILE_READ_ERROR",
                "detail": "無法讀取上傳檔案，請確認檔案未損毀。",
            },
        )

    if total_bytes == 0:
        spooled.close()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "EMPTY_FILE",
                "detail": "上傳的檔案為空，請重新選擇檔案。",
            },
        )

    spooled.seek(0)
    content = spooled.read()
    spooled.close()

    # ── 2.1 如果是 .3mf，萃取為純幾何 Binary STL ─────
    if lower_name.endswith(".3mf") and content.startswith(b"PK\x03\x04"):
        try:
            content = await asyncio.to_thread(extract_stl_from_3mf, content)
        except ThreeMFParseError as e:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={"error": "INVALID_3MF", "detail": f"3MF 格式錯誤或無法解析: {e}"},
            )

    # ── 2.2 嚴格取得 3MF 設定檔（未指定且無預設 active profile 時立即報錯，絕不猜測）────
    try:
        profile = load_3mf_profile(profile_id)
    except SlicerProfileError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"error": e.code, "detail": str(e)},
        )

    build_limits = profile.build_volume

    # ── 2.5 解析尺寸、套用縮放、檢查成型範圍 ─────
    try:
        if scale != 100:
            content = await asyncio.to_thread(scale_stl, content, scale / 100)
        dims = await asyncio.to_thread(stl_dimensions, content)
    except StlParseError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": "INVALID_STL", "detail": str(e)},
        )
    if any(d > limit for d, limit in zip(dims, build_limits)):
        raise _oversize_error(dims, build_limits)

    # ── 3. 計算內容特徵雜湊（Content-addressed deterministic ID） ────────────────
    # 結合原始幾何雜湊、縮放比例、擺放策略與 3MF 設定指紋，產生命定性 job_id (12 碼十六進位)
    if orientation not in ("original", "ground_largest", "algorithm_best"):
        orientation = "original"

    content_hash = hashlib.sha256(content).hexdigest()[:16]
    config_hash = profile.config_hash
    job_id = hashlib.sha256(f"{content_hash}_{round(scale, 2)}_{orientation}_{config_hash}".encode()).hexdigest()[:12]
    safe_name = f"{job_id}.stl"
    stl_path = settings.upload_path / safe_name

    upload_dir = settings.upload_path
    upload_dir.mkdir(parents=True, exist_ok=True)

    try:
        if not stl_path.exists():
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
        result = await slicer_service.estimate(
            stl_path,
            orientation=orientation,
            profile_id=profile.profile_id,
        )
    except SlicerProfileError as e:
        _cleanup_file(stl_path)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"error": e.code, "detail": str(e)},
        )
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
        if "No object is fully inside the print volume" in (e.stderr or ""):
            raise _oversize_error(dims, build_limits)
        # 過濾本機路徑與伺服器除錯細節，回傳安全的提示訊息
        safe_msg = "切片處理失敗，請確認 3D 模型網格是否合法且完整。"
        err_text = (str(e) + " " + (e.stderr or "")).lower()
        if "empty" in err_text:
            safe_msg = "模型網格為空或無效幾何體。"
        elif "support" in err_text:
            safe_msg = "支撐結構生成失敗，請調整模型擺放角度或尺寸。"
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "error": "SLICE_FAILED",
                "detail": safe_msg,
            },
        )
    except GcodeParseError as e:
        logger.error(f"❌ Gcode 解析失敗: {e}")
        _cleanup_file(stl_path)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "error": "GCODE_PARSE_ERROR",
                "detail": "切片完成但輸出檔案格式解析異常，請稍後重試。",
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
        nozzle_target=result.nozzle_target,
        bed_target=result.bed_target,
        material_cost=material_cost,
        shipping_cost=shipping_cost,
        total_price=total_price,
        is_mock=settings.mock_slicer,
        warnings=[],
        job_id=job_id,
        remote_job_id=result.remote_job_id,
        stl_filename=filename,
        gcode_filename=gcode_filename,
        orientation=orientation,
    )


def _cleanup_file(path: Path) -> None:
    """靜默清理暫存檔案。"""
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


_JOB_ID_RE = re.compile(r"^[0-9a-f]{12}$")


@router.get(
    "/gcode/{job_id}",
    summary="下載切片產生的 G-code（供預覽）",
    responses={404: {"description": "找不到 G-code"}},
)
async def get_gcode(job_id: str):
    """以 job_id 取得後端切片產物。不接受檔名，找不到就回 404，絕不猜測。"""
    if not _JOB_ID_RE.fullmatch(job_id):
        raise HTTPException(status_code=404, detail="G-code not found")
    path = settings.gcode_path / f"{job_id}.gcode"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="G-code not found")
    return FileResponse(path, media_type="text/plain")


# ── 3MF 切片設定檔管理 API（供多機台/多線材小後台使用）──────


class SetActiveProfileRequest(BaseModel):
    profile_id: str = Field(..., min_length=1, max_length=64, description="要設為預設啟用的 3MF 設定檔 ID")


@router.get(
    "/slicer/profiles",
    summary="列出所有 3MF 切片設定檔與當前啟用項目",
    tags=["切片設定管理"],
)
async def list_slicer_profiles():
    """回傳 profiles/ 目錄下所有已安裝的 .3mf 設定檔清單與當前明確指定的 active_profile_id。"""
    active_id, profiles = profile_manager.list_profiles()
    return {
        "active_profile_id": active_id,
        "profiles": [p.to_dict(active_id=active_id) for p in profiles],
    }


@router.put(
    "/slicer/profiles/active",
    summary="切換預設啟用的 3MF 切片設定檔",
    tags=["切片設定管理"],
)
async def set_active_slicer_profile(
    req: SetActiveProfileRequest,
    authorization: str | None = Header(None),
):
    """指定當前預設使用的 3MF 設定檔（寫入 profiles/active.json，立即生效免重啟）。"""
    _require_admin(authorization)
    try:
        prof = profile_manager.set_active_profile_id(req.profile_id)
        return {
            "success": True,
            "active_profile_id": prof.profile_id,
            "profile": prof.to_dict(active_id=prof.profile_id),
        }
    except SlicerProfileError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"error": e.code, "detail": str(e)},
        )


@router.post(
    "/slicer/profiles",
    summary="上傳新增或覆蓋 3MF 切片設定檔",
    tags=["切片設定管理"],
)
async def upload_slicer_profile(
    file: UploadFile = File(..., description="由 OrcaSlicer 匯出的 .3mf 專案設定檔"),
    profile_id: str | None = Form(None, description="自訂設定檔 ID（未傳則取上傳檔名 stem）"),
    set_active: bool = Form(False, description="上傳後是否立即設為預設啟用的設定檔"),
    authorization: str | None = Header(None),
):
    """上傳 .3mf 切片設定檔，驗證內含合法 Metadata/project_settings.config 後存入 profiles/。"""
    _require_admin(authorization)
    raw = await file.read(10 * 1024 * 1024 + 1)
    if len(raw) > 10 * 1024 * 1024:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="3MF 設定檔大小不可超過 10MB。",
        )
    target_id = (profile_id or "").strip() or Path(file.filename or "").stem
    try:
        prof = profile_manager.save_profile(raw, target_id, set_active=set_active)
        active_id = profile_manager.get_active_profile_id()
        return {
            "success": True,
            "active_profile_id": active_id,
            "profile": prof.to_dict(active_id=active_id),
        }
    except SlicerProfileError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"error": e.code, "detail": str(e)},
        )


@router.delete(
    "/slicer/profiles/{profile_id}",
    summary="刪除指定的 3MF 切片設定檔",
    tags=["切片設定管理"],
)
async def delete_slicer_profile(
    profile_id: str,
    authorization: str | None = Header(None),
):
    """刪除指定的 .3mf 設定檔（禁止刪除當前啟用中的設定檔）。"""
    _require_admin(authorization)
    try:
        profile_manager.delete_profile(profile_id)
        active_id, profiles = profile_manager.list_profiles()
        return {
            "success": True,
            "deleted_profile_id": profile_id,
            "active_profile_id": active_id,
            "profiles": [p.to_dict(active_id=active_id) for p in profiles],
        }
    except SlicerProfileError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"error": e.code, "detail": str(e)},
        )
