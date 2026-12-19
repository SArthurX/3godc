"""
OrcaSlicer Subprocess Execution, Job Lifecycle & G-code Resolution
"""

from __future__ import annotations

import asyncio
import math
from pathlib import Path
import shutil
import time
import uuid

from fastapi import HTTPException, UploadFile, status
from pydantic import BaseModel

from .config import (
    JOB_ID_RE,
    MAX_SLICE_FILES,
    MAX_SLICE_UPLOAD_BYTES,
    SLICE_TIMEOUT_SEC,
    apply_strength_overrides,
    config,
    logger,
    normalize_strength,
)
from .gcode import format_time_human, parse_gcode_metadata
from .profiles import load_3mf_profile, select_filament_slot_in_cfg
from .threemf import extract_stl_from_3mf, validate_safe_3mf_zip

_slice_semaphore = asyncio.Semaphore(config.max_concurrent_slices)


class SliceResponse(BaseModel):
    job_id: str
    model_weight_g: float
    per_slot_weights_g: list[float] = []
    estimated_print_time_sec: int
    estimated_print_time_human: str
    gcode_filename: str
    profile_id: str = ""
    config_hash: str = "default"
    nozzle_target: float = 205.0
    bed_target: float = 60.0


def cleanup_old_jobs(max_age_sec: int = 1800) -> None:
    """清理超過 30 分鐘的臨時切片工作目錄，防止 /tmp 磁碟耗盡。"""
    now = time.time()
    try:
        if not config.jobs_dir.is_dir():
            return
        for item in config.jobs_dir.iterdir():
            if item.is_dir():
                try:
                    if now - item.stat().st_mtime > max_age_sec:
                        shutil.rmtree(item, ignore_errors=True)
                except Exception:
                    pass
    except Exception as e:
        logger.warning(f"清理過期工作目錄時發生錯誤: {e}")


def build_orca_command(
    *,
    isolated_datadir: Path,
    extracted_cfg_path: Path,
    output_dir: Path,
    input_paths: list[Path],
    curr_bed_type: str,
    scale: float,
    orientation: str,
    ensure_on_bed: bool,
    enable_support: bool,
    has_preserved_3mf: bool,
) -> list[str]:
    """組裝無頭 OrcaSlicer CLI 指令（不依賴外部 datadir）。"""
    cmd = [
        "xvfb-run",
        "-a",
        config.orca_bin,
        "--datadir",
        str(isolated_datadir.resolve()),
        "--slice",
        "0",
        "--curr-bed-type",
        curr_bed_type,
    ]

    if has_preserved_3mf:
        cmd.append("--allow-newer-file")

    if enable_support:
        cmd.append("--enable-support")

    if scale != 100.0:
        cmd.extend(["--scale", str(scale / 100.0)])

    # 擺放策略：
    # - algorithm_best: --orient 1 (自動計算最小支撐/最佳角度)
    # - ground_largest: --ground-largest-face (最大平整面貼床)
    # - original (預設): --orient 0 (保留模型原始設計方向)
    if orientation == "algorithm_best":
        cmd.extend(["--orient", "1"])
    elif orientation == "ground_largest":
        cmd.append("--ground-largest-face")
    else:
        cmd.extend(["--orient", "0"])

    if ensure_on_bed:
        cmd.append("--ensure-on-bed")

    # 多色保留 .3mf 時不可自動排盤 (--arrange 1)，避免破壞組合件 Assembly 相對座標與擦料塔位置
    # 停用 i3 機型預設的 --align-to-y-axis 與自由旋轉，避免排盤把規則方塊／支架依凸包對角線轉成斜角
    if not has_preserved_3mf:
        cmd.extend(["--arrange", "1", "--align-to-y-axis=0", "--allow-rotations=0"])

    cmd.extend(["--load-settings", str(extracted_cfg_path.resolve())])
    cmd.extend(["--outputdir", str(output_dir.resolve())])
    cmd.extend(str(p.resolve()) for p in input_paths)
    return cmd


def classify_orca_error(stdout_str: str, stderr_str: str) -> str:
    """過濾系統路徑與除錯堆疊，將 OrcaSlicer 錯誤轉為使用者友善訊息。"""
    combined = f"{stderr_str} {stdout_str}".lower()
    if "no object is fully inside the print volume" in combined:
        return "模型或同盤排列超出熱床成型範圍，請縮小比例或減少同盤模型數量。"
    if "empty" in combined:
        return "模型網格為空或無效幾何體。"
    if "support" in combined:
        return "支撐結構生成失敗，請調整模型擺放角度或尺寸。"
    return "切片處理失敗，請確認 3D 模型網格是否合法且完整。"


async def _prepare_input_files(
    work_dir: Path,
    upload_list: list[UploadFile],
    *,
    preserve_3mf: bool,
    job_id: str,
) -> list[Path]:
    total_bytes = 0
    input_paths: list[Path] = []

    for idx, up_file in enumerate(upload_list):
        filename = up_file.filename or f"model_{idx}.stl"
        ext = Path(filename).suffix.lower()
        if ext not in (".stl", ".3mf"):
            ext = ".stl"

        content_chunks: list[bytes] = []
        file_bytes = 0
        while True:
            chunk = await up_file.read(1024 * 1024)
            if not chunk:
                break
            file_bytes += len(chunk)
            total_bytes += len(chunk)
            if total_bytes > MAX_SLICE_UPLOAD_BYTES:
                content_chunks.clear()
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail="模型檔案總大小超過上限 50MB",
                )
            content_chunks.append(chunk)

        if file_bytes == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"上傳檔案 '{filename}' 為空",
            )

        raw_bytes = b"".join(content_chunks)
        content_chunks.clear()

        if ext == ".3mf":
            if preserve_3mf:
                try:
                    validate_safe_3mf_zip(raw_bytes, filename)
                except Exception as e:
                    logger.warning(f"[{job_id}] 多色 3MF 安全檢驗失敗 ({filename}): {e}")
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail=f"3MF 檔案 '{filename}' 安全驗證未通過: {e}",
                    )
            else:
                try:
                    raw_bytes = extract_stl_from_3mf(raw_bytes)
                    ext = ".stl"
                except Exception as e:
                    logger.warning(f"[{job_id}] 3MF 解析失敗 ({filename}): {e}")
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail=f"3MF 檔案 '{filename}' 解析失敗或格式不合法，請確認檔案包含有效 3D 幾何網格。",
                    )

        part_path = work_dir / (f"model{ext}" if len(upload_list) == 1 else f"model_{idx}{ext}")
        part_path.write_bytes(raw_bytes)
        input_paths.append(part_path)
        del raw_bytes

    return input_paths


async def execute_slice_job(
    *,
    upload_list: list[UploadFile],
    scale: float,
    orientation: str,
    strength: str,
    ensure_on_bed: bool,
    enable_support: bool,
    profile_id: str | None,
    filament_slot: int | None = None,
    preserve_3mf: bool,
) -> SliceResponse:
    cleanup_old_jobs(1800)

    if not upload_list:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="請至少上傳一個 STL 或 3MF 模型檔案",
        )
    if len(upload_list) > MAX_SLICE_FILES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"單次同盤列印最多支援 {MAX_SLICE_FILES} 件模型",
        )

    try:
        prof = load_3mf_profile(profile_id)
    except Exception as e:
        logger.warning(f"3MF 切片設定檔錯誤: {e}")
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="找不到或無法解析指定的 3MF 切片設定檔",
        )

    if not math.isfinite(scale) or scale < 1.0 or scale > 1000.0:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="縮放比例 scale 必須為介於 1.0% 至 1000.0% 之間的有效數值",
        )

    job_id = uuid.uuid4().hex[:12]
    work_dir = config.jobs_dir / job_id
    output_dir = work_dir / "output"
    output_dir.mkdir(parents=True, exist_ok=True)
    input_paths: list[Path] = []

    try:
        input_paths = await _prepare_input_files(
            work_dir,
            upload_list,
            preserve_3mf=preserve_3mf,
            job_id=job_id,
        )

        effective_strength = normalize_strength(strength)
        isolated_datadir = work_dir / "datadir"
        isolated_datadir.mkdir(parents=True, exist_ok=True)
        extracted_cfg_path = work_dir / "profile_settings.json"
        has_preserved_3mf = preserve_3mf and any(p.suffix.lower() == ".3mf" for p in input_paths)
        slot_nozzle_target = prof["nozzle_target"]
        slot_bed_target = prof["bed_target"]
        base_cfg_bytes = prof["cli_settings_json"]
        if filament_slot is not None and not has_preserved_3mf:
            try:
                base_cfg_bytes = select_filament_slot_in_cfg(base_cfg_bytes, filament_slot)
            except ValueError as e:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=str(e),
                )
            slots = prof.get("filament_slots") or []
            if 0 <= filament_slot < len(slots):
                slot_nozzle_target = slots[filament_slot].get("nozzle_target", slot_nozzle_target)
                slot_bed_target = slots[filament_slot].get("bed_target", slot_bed_target)
        extracted_cfg_path.write_bytes(
            apply_strength_overrides(base_cfg_bytes, effective_strength)
        )

        cmd = build_orca_command(
            isolated_datadir=isolated_datadir,
            extracted_cfg_path=extracted_cfg_path,
            output_dir=output_dir,
            input_paths=input_paths,
            curr_bed_type=prof["curr_bed_type"],
            scale=scale,
            orientation=orientation,
            ensure_on_bed=ensure_on_bed,
            enable_support=enable_support,
            has_preserved_3mf=has_preserved_3mf,
        )

        logger.info(
            f"[{job_id}] 執行切片 ({len(input_paths)} 件模型, strength={effective_strength}): {' '.join(cmd)}"
        )

        async with _slice_semaphore:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(work_dir.resolve()),
            )
            try:
                stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=SLICE_TIMEOUT_SEC)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
                raise HTTPException(
                    status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                    detail=f"切片逾時（超過 {int(SLICE_TIMEOUT_SEC)} 秒）",
                )

        stdout_str = stdout.decode("utf-8", errors="ignore").strip()
        stderr_str = stderr.decode("utf-8", errors="ignore").strip()

        if proc.returncode != 0:
            logger.error(f"[{job_id}] 切片失敗 (code {proc.returncode}):\nSTDOUT: {stdout_str}\nSTDERR: {stderr_str}")
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=classify_orca_error(stdout_str, stderr_str),
            )

        gcode_files = sorted(output_dir.glob("*.gcode"))
        if not gcode_files:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="切片完成但未產生 G-code 檔案",
            )
        if len(gcode_files) > 1:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="多個模型自動排盤後超出單一熱床範圍，無法於單盤內完成列印，請縮小比例或減少模型數量。",
            )

        target_gcode = gcode_files[0]
        weight_g, time_sec, per_slot_weights_g = parse_gcode_metadata(target_gcode)

        return SliceResponse(
            job_id=job_id,
            model_weight_g=weight_g,
            per_slot_weights_g=per_slot_weights_g,
            estimated_print_time_sec=time_sec,
            estimated_print_time_human=format_time_human(time_sec),
            gcode_filename=target_gcode.name,
            profile_id=prof["profile_id"],
            config_hash=prof["config_hash"],
            nozzle_target=slot_nozzle_target,
            bed_target=slot_bed_target,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"[{job_id}] 未預期錯誤: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="切片微服務發生內部錯誤，請稍後再試。",
        )
    finally:
        for p in input_paths:
            if p.exists():
                p.unlink(missing_ok=True)


def resolve_job_gcode(job_id: str) -> Path:
    if not JOB_ID_RE.fullmatch(job_id):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="無效的任務編號格式")
    jobs_root = config.jobs_dir.resolve()
    gcode_dir = (jobs_root / job_id / "output").resolve()
    if not gcode_dir.is_relative_to(jobs_root) or not gcode_dir.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="找不到該切片任務的輸出檔案")
    gcode_files = sorted(gcode_dir.glob("*.gcode"))
    if not gcode_files:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="該任務未找到 G-code")
    return gcode_files[0]
