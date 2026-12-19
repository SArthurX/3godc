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
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, Form, Header, HTTPException, UploadFile, File, Request, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
import tempfile

from app.config import settings
from app.schemas.slice import SliceEstimateResponse, SliceErrorResponse
from app.services.core.admin_auth import require_admin
from app.services.core.r2_storage import is_r2_upload_configured, upload_source_model_bytes
from app.services.core.runtime_config import runtime_config
from app.services.printer.registry import printer_registry
from app.services.printer.selector import find_material_entry, select_candidate_for_material
from app.services.slicing.stats import slice_stats
from app.services.slicing.stl_utils import StlParseError, scale_stl, stl_dimensions
from app.services.slicing.threemf_utils import ThreeMFParseError, extract_stl_from_3mf
from app.services.slicing.profiles import normalize_color_hex
from app.services.slicing.slicer import (
    slicer_service,
    profile_manager,
    load_3mf_profile,
    normalize_strength,
    calculate_price,
    SlicerProfileError,
    SliceTimeoutError,
    SliceFailedError,
    GcodeParseError,
)

logger = logging.getLogger(__name__)

router = APIRouter()

# 限制同一時間最多處理 1 個模型的記憶體解析與縮放，防止樹莓派 512MB RAM OOM
_parse_semaphore = asyncio.Semaphore(1)
_slice_ip_history: dict[str, list[float]] = {}
SOURCE_MODELS_DIR = Path("./data/source_models")
_r2_upload_tasks: set[asyncio.Task] = set()


def _write_source_model_file(raw_bytes: bytes, key: str) -> None:
    """以原子方式保存原始上傳模型檔案（若已存在相同內容雜湊則跳過）。"""
    SOURCE_MODELS_DIR.mkdir(parents=True, exist_ok=True)
    dest_path = SOURCE_MODELS_DIR / key
    if dest_path.is_file():
        return
    tmp_path = SOURCE_MODELS_DIR / f".{key}.{secrets.token_hex(4)}.tmp"
    try:
        tmp_path.write_bytes(raw_bytes)
        tmp_path.replace(dest_path)
    finally:
        tmp_path.unlink(missing_ok=True)


async def _upload_source_model_safe(raw_bytes: bytes, r2_key: str) -> None:
    try:
        await upload_source_model_bytes(raw_bytes, r2_key)
    except Exception as e:
        logger.warning(f"⚠️ 背景上傳原始模型至 R2 失敗 ({r2_key}): {e}")


def _check_slice_rate_limit(request: Request) -> None:
    client_ip = (
        request.headers.get("cf-connecting-ip")
        or (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
        or (request.client.host if request.client else "unknown")
    )
    now = time.monotonic()
    history = [ts for ts in _slice_ip_history.get(client_ip, []) if now - ts < 3600.0]
    min_hits = sum(1 for ts in history if now - ts < 60.0)
    if min_hits >= 5 or len(history) >= 15:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={
                "error": "RATE_LIMITED",
                "detail": "切片請求過於頻繁，請稍候再試。",
            },
        )
    if len(_slice_ip_history) > 1000 and client_ip not in _slice_ip_history:
        _slice_ip_history.pop(next(iter(_slice_ip_history)), None)
    history.append(now)
    _slice_ip_history[client_ip] = history


def _oversize_error(
    dims: tuple[float, float, float],
    limits: tuple[float, float, float],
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


def _resolve_target_profile(
    printer_id: str | None,
    profile_id: str | None,
):
    """安全解析本次切片請求對應之 3MF 設定檔與列印機 ID（僅允許啟用機台已綁定或目前預設設定檔）。"""
    clean_printer_id = (printer_id or "").strip().lower() or None
    clean_profile_id = (profile_id or "").strip() or None

    if clean_printer_id:
        drv = printer_registry.get(clean_printer_id)
        if not drv:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={
                    "error": "PRINTER_NOT_FOUND",
                    "detail": f"找不到指定的列印機: {clean_printer_id}",
                },
            )
        if not drv.config.enabled:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error": "PRINTER_DISABLED",
                    "detail": f"列印機「{drv.name}」目前已停用，無法進行切片試算。",
                },
            )

        if clean_profile_id:
            active_id = profile_manager.get_active_profile_id()
            allowed = (
                clean_profile_id in drv.config.profile_ids
                or (not drv.config.profile_ids and clean_profile_id == active_id)
            )
            if not allowed:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail={
                        "error": "PROFILE_NOT_ALLOWED",
                        "detail": f"設定檔 '{clean_profile_id}' 未綁定至列印機「{drv.name}」。",
                    },
                )
            return load_3mf_profile(clean_profile_id), drv.printer_id

        for cand_pid in drv.config.profile_ids:
            try:
                return load_3mf_profile(cand_pid), drv.printer_id
            except SlicerProfileError:
                continue
        return load_3mf_profile(None), drv.printer_id

    if clean_profile_id:
        active_id = profile_manager.get_active_profile_id()
        enabled_printers = printer_registry.list_printers()
        matched_printer = next(
            (d for d in enabled_printers if clean_profile_id in d.config.profile_ids),
            None,
        )
        if clean_profile_id != active_id and matched_printer is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error": "PROFILE_NOT_ALLOWED",
                    "detail": f"設定檔 '{clean_profile_id}' 未啟用或未綁定至任何可用列印機。",
                },
            )
        prof = load_3mf_profile(clean_profile_id)
        resolved_pid = matched_printer.printer_id if matched_printer else (printer_registry.get_default_id() or None)
        return prof, resolved_pid

    prof = load_3mf_profile(None)
    resolved_pid = printer_registry.resolve_printer_id_for_new_order(profile_id=prof.profile_id) or None
    return prof, resolved_pid


@router.post(
    "/slice-estimate",
    response_model=SliceEstimateResponse,
    summary="STL / 3MF 單檔或多檔自動排盤切片試算",
    description="上傳一或多個 .stl / .3mf 檔案，由 OrcaSlicer 自動排盤 (--arrange) 並回傳總克重、預估列印時間與報價。",
    responses={
        400: {"model": SliceErrorResponse, "description": "檔案格式錯誤"},
        413: {"model": SliceErrorResponse, "description": "檔案過大"},
        422: {"model": SliceErrorResponse, "description": "切片或解析失敗"},
        504: {"model": SliceErrorResponse, "description": "切片超時"},
    },
)
async def slice_estimate(
    request: Request,
    file: list[UploadFile] | None = File(None, description="STL/3MF 3D 模型檔案（相容單檔或多檔 ≤ 50MB）"),
    files: list[UploadFile] | None = File(None, description="多模型同盤列印 STL/3MF 檔案清單（≤ 50MB）"),
    scale: float = Form(100, ge=1, le=1000, description="等比例縮放百分比"),
    orientation: str = Form("original", description="擺放策略: original | ground_largest | algorithm_best"),
    strength: str = Form("standard", description="強度預設檔: standard | durable | strong"),
    printer_id: str | None = Form(None, description="目標列印機 ID（選填，多機台模式下指定）"),
    profile_id: str | None = Form(None, description="目標 3MF 設定檔 ID（選填，須為啟用機台已綁定或預設設定檔）"),
    filament_slot: int | None = Form(None, ge=0, le=15, description="多槽 3MF 指定使用的單色耗材槽位 (0-based)"),
    material_key: str | None = Form(None, max_length=32, description="公開材質／顏色代號（未指定機台時自動依尺寸與閒置負載派工）"),
):
    """上傳一或多個 STL/3MF 檔案，執行 OrcaSlicer 自動排盤切片試算。"""
    # ── 0. 檢查單 IP 切片速率限制與 Content-Length 標頭 ──
    _check_slice_rate_limit(request)
    ops_cfg = runtime_config.get_operations()
    max_mb = ops_cfg["max_upload_size_mb"]
    max_bytes = max_mb * 1024 * 1024
    cl_header = request.headers.get("content-length")
    if cl_header and cl_header.isdigit():
        if int(cl_header) > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail={
                    "error": "FILE_TOO_LARGE",
                    "detail": f"檔案總大小超過上限 {max_mb}MB。",
                },
            )

    upload_files = [u for u in ((file or []) + (files or [])) if u is not None]
    if not upload_files:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "EMPTY_FILE",
                "detail": "請至少選擇一個 .stl 或 .3mf 模型檔案。",
            },
        )
    if len(upload_files) > 20:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "error": "TOO_MANY_FILES",
                "detail": "單次同盤列印最多支援 20 件模型，請分批上傳。",
            },
        )

    # ── 1. 驗證副檔名並分塊流式讀取（防止惡意大檔案造成記憶體溢出 OOM）────
    chunk_size = 1024 * 1024  # 1MB chunk
    total_bytes = 0
    raw_items: list[tuple[str, bytes]] = []

    for up_file in upload_files:
        fname = up_file.filename or "unknown.stl"
        lower_name = fname.lower()
        if not lower_name.endswith((".stl", ".3mf")):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error": "INVALID_FILE_TYPE",
                    "detail": f"僅接受 .stl 或 .3mf 檔案，收到: {fname}",
                },
            )

        spooled = tempfile.SpooledTemporaryFile(max_size=10 * 1024 * 1024)
        file_bytes = 0
        try:
            while True:
                chunk = await up_file.read(chunk_size)
                if not chunk:
                    break
                file_bytes += len(chunk)
                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    spooled.close()
                    raise HTTPException(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        detail={
                            "error": "FILE_TOO_LARGE",
                            "detail": f"檔案總大小超過上限 {max_mb}MB。",
                        },
                    )
                spooled.write(chunk)
            if file_bytes == 0:
                spooled.close()
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail={
                        "error": "EMPTY_FILE",
                        "detail": f"上傳的檔案 '{fname}' 為空，請重新選擇檔案。",
                    },
                )
            spooled.seek(0)
            raw_items.append((fname, spooled.read()))
            spooled.close()
        except HTTPException:
            spooled.close()
            raise
        except Exception as e:
            spooled.close()
            logger.error(f"讀取上傳檔案失敗 ({fname}): {e}")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error": "FILE_READ_ERROR",
                    "detail": f"無法讀取上傳檔案 '{fname}'，請確認檔案未損毀。",
                },
            )

    # ── 2.2 解析目標設定檔：支援「材質優先自動派工 (material_key)」或既有明確指定 (printer_id/profile_id) ────
    clean_material_key = (material_key or "").strip()
    use_material_dispatch = bool(clean_material_key and not (printer_id or "").strip())
    material_entry: dict | None = None
    profile = None
    resolved_printer_id: str | None = None
    effective_filament_slot: int | None = filament_slot

    if use_material_dispatch:
        site_cfg = runtime_config.get_site()
        default_prof = None
        try:
            default_prof = load_3mf_profile(profile_manager.get_active_profile_id())
        except SlicerProfileError:
            pass
        material_entry = find_material_entry(
            clean_material_key,
            site_cfg=site_cfg,
            default_prof=default_prof,
            profile_loader=load_3mf_profile,
        )
        if not material_entry:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error": "MATERIAL_NOT_AVAILABLE",
                    "detail": "所選材質或顏色目前無啟用機台可提供，請改選其他材質。",
                },
            )
    else:
        try:
            profile, resolved_printer_id = _resolve_target_profile(printer_id, profile_id)
            if effective_filament_slot is not None:
                profile.get_slot(effective_filament_slot)
        except SlicerProfileError as e:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={"error": e.code, "detail": str(e)},
            )

    processed_models: list[tuple[str, str, bytes]] = []  # (part_hash, filename, stl_bytes)
    raw_archives: list[tuple[bytes, str, str, str]] = []  # (raw_bytes, key, r2_key, safe_filename)
    max_dims = (0.0, 0.0, 0.0)

    async with _parse_semaphore:
        for fname, raw_content in raw_items:
            content = raw_content
            lower_name = fname.lower()
            raw_hash = hashlib.sha256(raw_content).hexdigest()[:16]
            raw_ext = "3mf" if lower_name.endswith(".3mf") else "stl"
            raw_key = f"{raw_hash}.{raw_ext}"
            raw_r2_key = f"models/{raw_key}"
            safe_orig_name = Path(fname.replace("\\", "/")).name[:128] or f"model.{raw_ext}"

            # ── 2.1 如果是 .3mf，萃取為純幾何 Binary STL ─────
            if lower_name.endswith(".3mf") and content.startswith(b"PK\x03\x04"):
                try:
                    content = await asyncio.to_thread(extract_stl_from_3mf, content)
                except ThreeMFParseError as e:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail={"error": "INVALID_3MF", "detail": f"3MF 格式錯誤或無法解析 ({fname}): {e}"},
                    )

            # ── 2.5 解析尺寸、套用縮放、檢查單件成型範圍 ─────
            try:
                if scale != 100:
                    content = await asyncio.to_thread(scale_stl, content, scale / 100)
                dims = await asyncio.to_thread(stl_dimensions, content)
            except StlParseError as e:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail={"error": "INVALID_STL", "detail": f"{fname}: {e}"},
                )

            if profile is not None:
                if any(d > limit for d, limit in zip(dims, profile.build_volume)):
                    raise _oversize_error(dims, profile.build_volume)

            max_dims = (
                max(max_dims[0], dims[0]),
                max(max_dims[1], dims[1]),
                max(max_dims[2], dims[2]),
            )
            part_hash = hashlib.sha256(content).hexdigest()[:16]
            processed_models.append((part_hash, fname, content))
            raw_archives.append((raw_content, raw_key, raw_r2_key, safe_orig_name))

    if use_material_dispatch and material_entry is not None:
        chosen, largest_limits = select_candidate_for_material(material_entry, dims=max_dims)
        if chosen is None:
            fallback_limits = largest_limits or (220.0, 220.0, 240.0)
            raise _oversize_error(max_dims, fallback_limits)
        try:
            profile = load_3mf_profile(chosen["profile_id"])
            resolved_printer_id = chosen["printer_id"] or None
            effective_filament_slot = chosen["filament_slot"]
            if effective_filament_slot is not None:
                profile.get_slot(effective_filament_slot)
        except SlicerProfileError as e:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={"error": e.code, "detail": str(e)},
            )

    assert profile is not None
    build_limits = profile.build_volume

    source_models: list[dict[str, str]] = []
    for raw_bytes, raw_key, raw_r2_key, safe_orig_name in raw_archives:
        try:
            await asyncio.to_thread(_write_source_model_file, raw_bytes, raw_key)
        except OSError as e:
            logger.warning(f"⚠️ 保存原始模型檔案失敗 ({raw_key}): {e}")
        if is_r2_upload_configured():
            task = asyncio.create_task(_upload_source_model_safe(raw_bytes, raw_r2_key))
            _r2_upload_tasks.add(task)
            task.add_done_callback(_r2_upload_tasks.discard)
        source_models.append({"key": raw_key, "r2_key": raw_r2_key, "filename": safe_orig_name})

    raw_archives.clear()
    raw_items.clear()

    # ── 3. 計算內容特徵雜湊（Content-addressed deterministic ID） ────────────────
    # 結合原始幾何雜湊（多檔時依 part_hash 排序組合）、縮放比例、擺放策略與 3MF 設定指紋，產生命定性 job_id (12 碼十六進位)
    if orientation not in ("original", "ground_largest", "algorithm_best"):
        orientation = "original"
    strength = normalize_strength(strength)

    if len(processed_models) == 1:
        content_hash = processed_models[0][0]
    else:
        processed_models.sort(key=lambda item: item[0])
        combined_hashes = "_".join(item[0] for item in processed_models)
        content_hash = hashlib.sha256(combined_hashes.encode()).hexdigest()[:16]

    config_hash = profile.config_hash
    strength_suffix = "" if strength == "standard" else f"_{strength}"
    slot_suffix = "" if effective_filament_slot is None else f"_s{effective_filament_slot}"
    job_id = hashlib.sha256(
        f"{content_hash}_{round(scale, 2)}_{orientation}{strength_suffix}{slot_suffix}_{config_hash}".encode()
    ).hexdigest()[:12]

    upload_dir = settings.upload_path
    upload_dir.mkdir(parents=True, exist_ok=True)
    stl_paths: list[Path] = []

    try:
        if len(processed_models) == 1:
            single_path = upload_dir / f"{job_id}.stl"
            if not single_path.exists():
                single_path.write_bytes(processed_models[0][2])
                logger.info(f"📁 已儲存 STL: {single_path} ({len(processed_models[0][2]) / 1024:.1f}KB)")
            stl_paths.append(single_path)
        else:
            for idx, (_, _, stl_bytes) in enumerate(processed_models):
                part_path = upload_dir / f"{job_id}_{idx}.stl"
                if not part_path.exists():
                    part_path.write_bytes(stl_bytes)
                stl_paths.append(part_path)
            logger.info(f"📁 已儲存同盤多件 STL ({len(stl_paths)} 件): job_id={job_id}")
    except OSError as e:
        logger.error(f"儲存 STL 檔案失敗: {e}")
        for p in stl_paths:
            _cleanup_file(p)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "error": "FILE_SAVE_ERROR",
                "detail": "伺服器儲存檔案時發生錯誤，請稍後再試。",
            },
        )

    all_filenames = [ fname for _, fname, _ in processed_models ]
    if len(all_filenames) == 1:
        display_filename = all_filenames[0]
    elif len(all_filenames) == 2:
        display_filename = f"{all_filenames[0]} + {all_filenames[1]}"
    else:
        display_filename = f"{all_filenames[0]} 等 {len(all_filenames)} 件模型"

    # ── 4. 呼叫切片引擎 ──────────────────────────
    try:
        result = await slicer_service.estimate(
            stl_paths if len(stl_paths) > 1 else stl_paths[0],
            orientation=orientation,
            profile_id=profile.profile_id,
            job_id=job_id,
            strength=strength,
            filament_slot=effective_filament_slot,
        )
    except SlicerProfileError as e:
        for p in stl_paths:
            _cleanup_file(p)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"error": e.code, "detail": str(e)},
        )
    except SliceTimeoutError as e:
        logger.warning(f"⏱️ 切片超時: {e}")
        for p in stl_paths:
            _cleanup_file(p)
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail={
                "error": "SLICE_TIMEOUT",
                "detail": str(e),
            },
        )
    except SliceFailedError as e:
        logger.error(f"❌ 切片失敗: {e}")
        for p in stl_paths:
            _cleanup_file(p)
        err_combined = (str(e) + " " + (e.stderr or "")).lower()
        if "no object is fully inside the print volume" in err_combined or "plate overflow" in err_combined:
            if len(stl_paths) > 1:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail={
                        "error": "MODEL_OVERSIZE",
                        "detail": (
                            f"同盤 {len(stl_paths)} 件模型自動排列後超出單一熱床範圍 "
                            f"({int(build_limits[0])}×{int(build_limits[1])}mm)，請縮小比例或減少同盤模型數量。"
                        ),
                    },
                )
            raise _oversize_error(max_dims, build_limits)
        # 過濾本機路徑與伺服器除錯細節，回傳安全的提示訊息
        safe_msg = "切片處理失敗，請確認 3D 模型網格是否合法且完整。"
        if "empty" in err_combined:
            safe_msg = "模型網格為空或無效幾何體。"
        elif "support" in err_combined:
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
        for p in stl_paths:
            _cleanup_file(p)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "error": "GCODE_PARSE_ERROR",
                "detail": "切片完成但輸出檔案格式解析異常，請稍後重試。",
            },
        )
    except Exception as e:
        logger.exception(f"💥 未預期的切片錯誤: {e}")
        for p in stl_paths:
            _cleanup_file(p)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "error": "UNEXPECTED_ERROR",
                "detail": "切片過程發生未預期錯誤，請聯繫客服。",
            },
        )

    # ── 5. 計算報價 ──────────────────────────────
    material_cost, shipping_cost, total_price = calculate_price(result.weight_g, result.print_time_sec)

    # ── 6. 回傳結果 ──────────────────────────────
    gcode_filename = result.gcode_path.name if result.gcode_path else None
    resolved_filament_color = normalize_color_hex(
        profile.get_slot(effective_filament_slot).get("filament_color") or profile.filament_color
    )
    client_ip = (
        request.headers.get("cf-connecting-ip")
        or (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
        or (request.client.host if request.client else "unknown")
    )
    slice_stats.record(
        source="backend",
        status="ok",
        client_ip=client_ip,
        filename=display_filename,
        weight_g=round(result.weight_g, 2),
        print_time_sec=result.print_time_sec,
        total_price=total_price,
        material=str(profile.get_slot(effective_filament_slot).get("filament_type") or profile.filament_type or ""),
        printer_id=resolved_printer_id or "",
        job_id=job_id,
    )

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
        stl_filename=display_filename,
        gcode_filename=gcode_filename,
        orientation=orientation,
        strength=strength,
        profile_id=profile.profile_id,
        printer_id=resolved_printer_id,
        filament_slot=effective_filament_slot,
        filament_color=resolved_filament_color or None,
        source_models=source_models,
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


# ── 3MF 切片設定檔查詢 API（唯讀，統一以版本庫 profiles/ 與部署為唯一來源）──────


@router.get(
    "/slicer/profiles",
    summary="列出所有 3MF 切片設定檔與當前啟用項目（管理員唯讀）",
    tags=["切片設定管理"],
)
async def list_slicer_profiles(
    identity: str = Depends(require_admin),
):
    """回傳 profiles/ 目錄下所有已安裝的 .3mf 設定檔清單與當前明確指定的 active_profile_id。"""
    active_id, profiles = profile_manager.list_profiles()
    return {
        "active_profile_id": active_id,
        "profiles": [p.to_dict(active_id=active_id) for p in profiles],
    }


class InternalSliceStatRecordRequest(BaseModel):
    source: str = Field(default="edge_orca", max_length=32)
    status: str = Field(default="ok", max_length=16)
    client_ip: str | None = Field(default=None, max_length=64)
    visitor_hash: str | None = Field(default=None, max_length=16)
    filename: str = Field(default="", max_length=120)
    weight_g: float | None = Field(default=None, ge=0)
    print_time_sec: int | None = Field(default=None, ge=0)
    total_price: int | None = Field(default=None, ge=0)
    material: str = Field(default="", max_length=64)
    printer_id: str = Field(default="", max_length=32)
    job_id: str = Field(default="", max_length=16)


def _verify_internal_slice_stats_auth(authorization: str | None) -> bool:
    if not authorization:
        return False
    parts = authorization.strip().split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return False
    token_bytes = parts[1].encode("utf-8")
    for candidate in (settings.orca_api_key, settings.admin_token):
        clean = (candidate or "").strip()
        if clean and secrets.compare_digest(token_bytes, clean.encode("utf-8")):
            return True
    return False


@router.post(
    "/internal/slice-stats/record",
    summary="內部端點：接收 Cloudflare Worker 邊緣切片統計回報",
    include_in_schema=False,
)
async def record_internal_slice_stat(
    req: InternalSliceStatRecordRequest,
    authorization: str | None = Header(default=None),
):
    if not (settings.orca_api_key or settings.admin_token):
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Internal stats key not configured")
    if not _verify_internal_slice_stats_auth(authorization):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")

    slice_stats.record(
        source=req.source,
        status=req.status,
        client_ip=req.client_ip,
        visitor_hash=req.visitor_hash,
        filename=req.filename,
        weight_g=req.weight_g,
        print_time_sec=req.print_time_sec,
        total_price=req.total_price,
        material=req.material,
        printer_id=req.printer_id,
        job_id=req.job_id,
    )
    return {"success": True}
