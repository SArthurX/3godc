"""
CloudPrint Backend — OrcaSlicer CLI / Cloud 切片執行服務

職責：
1. 管理記憶體、本地磁碟與 Cloudflare R2 三層切片快取
2. 協調 Mock 模式、遠端 Cloud OrcaSlicer 微服務或本機 OrcaSlicer CLI 子程序執行切片
3. 向下相容匯出 `slicer_profiles` 與 `gcode_metadata` 的公開符號
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
import secrets
import shutil

import httpx

from app.config import settings
from app.services.slicing.gcode_metadata import (
    TIME_PATTERN,
    WEIGHT_PATTERN,
    GcodeParseError,
    SliceResult,
    calculate_price,
    format_time_human,
    parse_gcode_metadata,
    parse_time_string,
)
from app.services.core.runtime_config import runtime_config
from app.services.slicing.profiles import (
    ProfileManager,
    SlicerError,
    SlicerProfileError,
    ThreeMFProfile,
    _parse_3mf_bytes,
    _parse_build_volume,
    compute_slicer_config_hash,
    load_3mf_profile,
    profile_manager,
    select_filament_slot_in_cfg,
)

logger = logging.getLogger(__name__)

# 受控強度預設檔白名單（對應 OrcaSlicer wall_loops 與 sparse_infill_density）
STRENGTH_PRESETS: dict[str, dict[str, str]] = {
    "standard": {},  # 日常擺飾：沿用 3MF 設定檔預設值
    "durable": {"wall_loops": "3", "sparse_infill_density": "25%"},  # 加強耐用
    "strong": {"wall_loops": "4", "sparse_infill_density": "40%"},  # 高強度結構
}

_MOCK_STRENGTH_MULTIPLIER: dict[str, float] = {
    "standard": 1.0,
    "durable": 1.25,
    "strong": 1.55,
}


def normalize_strength(strength: str | None) -> str:
    """正規化強度檔位，不在白名單內一律退回 standard。"""
    key = (strength or "standard").strip().lower()
    return key if key in STRENGTH_PRESETS else "standard"


def apply_strength_overrides(cli_settings_json: bytes, strength: str) -> bytes:
    """將白名單強度預設檔覆寫至 OrcaSlicer profile_settings.json。"""
    overrides = STRENGTH_PRESETS.get(normalize_strength(strength))
    if not overrides:
        return cli_settings_json
    cfg = json.loads(cli_settings_json.decode("utf-8"))
    cfg.update(overrides)
    return json.dumps(cfg, ensure_ascii=False).encode("utf-8")


class SliceTimeoutError(SlicerError):
    """切片超時（超過 SLICE_TIMEOUT_SEC 秒）。"""

    pass


class SliceFailedError(SlicerError):
    """OrcaSlicer 回傳非零結束碼。"""

    def __init__(self, message: str, stderr: str = ""):
        super().__init__(message)
        self.stderr = stderr


class SlicerService:
    """OrcaSlicer CLI / 遠端微服務切片引擎。"""

    def __init__(self) -> None:
        self._cache: dict[str, SliceResult] = {}
        # 限制本機同時並行執行的 OrcaSlicer 密集計算上限為 2 個行程
        # 避免 CPU/RAM 100% 導致樹莓派 Klipper 步進計時器斷訊 ("Timer too close")
        self._real_slice_semaphore = asyncio.Semaphore(2)
        # 限制遠端 Cloud Run 同時呼叫並行上限為 5（保護遠端帳單與防護請求風暴）
        self._remote_slice_semaphore = asyncio.Semaphore(5)

    def get_cached(
        self,
        job_id: str,
        profile_id: str | None = None,
        filament_slot: int | None = None,
    ) -> SliceResult | None:
        """檢查記憶體或本地磁碟是否已有切片結果。"""
        # 1. 記憶體快取
        if job_id in self._cache:
            res = self._cache[job_id]
            if res.gcode_path and res.gcode_path.is_file():
                return res

        # 2. 磁碟快取
        local_gcode = settings.gcode_path / f"{job_id}.gcode"
        if local_gcode.is_file() and local_gcode.stat().st_size > 0:
            try:
                weight_g, time_sec = parse_gcode_metadata(local_gcode)
                if weight_g > 0 and time_sec > 0:
                    nozzle_t: float | None = None
                    bed_t: float | None = None
                    try:
                        prof = load_3mf_profile(profile_id)
                        slot_meta = prof.get_slot(filament_slot)
                        nozzle_t, bed_t = slot_meta["nozzle_target"], slot_meta["bed_target"]
                    except SlicerProfileError:
                        pass
                    logger.info(f"⚡ 切片磁碟快取命中: {local_gcode.name} ({weight_g}g, {time_sec}s)")
                    result = SliceResult(
                        weight_g=weight_g,
                        print_time_sec=time_sec,
                        print_time_human=format_time_human(time_sec),
                        gcode_path=local_gcode,
                        nozzle_target=nozzle_t,
                        bed_target=bed_t,
                    )
                    self._cache[job_id] = result
                    return result
            except Exception as e:
                logger.warning(f"解析既有 G-code 快取失敗: {e}")

        return None

    async def estimate(
        self,
        stl_path: Path | list[Path],
        orientation: str = "original",
        profile_id: str | None = None,
        job_id: str | None = None,
        strength: str = "standard",
        filament_slot: int | None = None,
    ) -> SliceResult:
        """執行切片並回傳結果（支援單一模型或同盤多模型自動排列切片）。

        嚴格校驗 3MF 設定檔（若未指定 profile_id 且未設定 active profile，直接拋出 SlicerProfileError）。
        支援記憶體快取、磁碟快取與 R2 雲端邊緣快取，避免重複切片。
        """
        stl_paths = [stl_path] if isinstance(stl_path, Path) else list(stl_path)
        if not stl_paths:
            raise SliceFailedError("未提供任何 STL 檔案路徑")

        # 0. 嚴格取得並驗證 3MF 設定檔（未指定或不存在立即報錯，絕不盲猜）
        profile = load_3mf_profile(profile_id)
        slot_meta = profile.get_slot(filament_slot)
        effective_job_id = job_id or stl_paths[0].stem

        # 1 & 2. 檢查記憶體與本地磁碟快取
        cached = self.get_cached(effective_job_id, profile_id=profile.profile_id, filament_slot=filament_slot)
        if cached:
            return cached

        # 3. 檢查 Cloudflare R2 雲端儲存是否已有此 job_id 的 G-code
        if settings.r2_public_domain:
            try:
                r2_url = f"{settings.r2_public_domain.rstrip('/')}/gcodes/{effective_job_id}.gcode"
                async with httpx.AsyncClient(timeout=5.0) as client:
                    r2_resp = await client.get(r2_url)
                    if r2_resp.status_code == 200 and len(r2_resp.content) > 0:
                        local_gcode = settings.gcode_path / f"{effective_job_id}.gcode"
                        settings.gcode_path.mkdir(parents=True, exist_ok=True)
                        local_gcode.write_bytes(r2_resp.content)
                        weight_g, time_sec = parse_gcode_metadata(local_gcode)
                        if weight_g > 0 and time_sec > 0:
                            logger.info(f"⚡ 切片 R2 快取命中: {local_gcode.name} ({weight_g}g, {time_sec}s)")
                            result = SliceResult(
                                weight_g=weight_g,
                                print_time_sec=time_sec,
                                print_time_human=format_time_human(time_sec),
                                gcode_path=local_gcode,
                                nozzle_target=slot_meta["nozzle_target"],
                                bed_target=slot_meta["bed_target"],
                            )
                            self._cache[effective_job_id] = result
                            return result
            except Exception as e:
                logger.debug(f"R2 快取檢查略過: {e}")

        normalized_strength = normalize_strength(strength)
        if settings.mock_slicer:
            result = self._mock_result(
                job_id=effective_job_id,
                profile=profile,
                model_count=len(stl_paths),
                strength=normalized_strength,
                filament_slot=filament_slot,
            )
        elif settings.remote_slicer_url:
            result = await self._run_remote_slice(
                stl_paths,
                profile=profile,
                orientation=orientation,
                job_id=effective_job_id,
                strength=normalized_strength,
                filament_slot=filament_slot,
            )
        else:
            result = await self._run_real_slice(
                stl_paths,
                profile=profile,
                orientation=orientation,
                job_id=effective_job_id,
                strength=normalized_strength,
                filament_slot=filament_slot,
            )

        self._cache[effective_job_id] = result
        return result

    def _mock_result(
        self,
        job_id: str | None = None,
        profile: ThreeMFProfile | None = None,
        model_count: int = 1,
        strength: str = "standard",
        filament_slot: int | None = None,
    ) -> SliceResult:
        """Mock Mode — 回傳模擬切片結果，供開發測試。"""
        count = max(1, int(model_count))
        mult = _MOCK_STRENGTH_MULTIPLIER.get(normalize_strength(strength), 1.0)
        weight_g = round(42.5 * count * mult, 1)
        print_time_sec = int(round(7200 * count * mult))
        logger.info(
            f"🔧 Mock Mode: 回傳模擬切片數據 (模型數量: {count}, 強度: {strength}, 總重: {weight_g}g)"
        )
        filename = f"{job_id}.gcode" if job_id else "mock_model.gcode"
        mock_gcode = settings.gcode_path / filename
        slot_meta = profile.get_slot(filament_slot) if profile else None
        nozzle_t = slot_meta["nozzle_target"] if slot_meta else None
        bed_t = slot_meta["bed_target"] if slot_meta else None
        try:
            mock_gcode.parent.mkdir(parents=True, exist_ok=True)
            mock_gcode.write_text(
                "; Mock G-code for CloudPrint local testing (No-op: no movement, no heating)\n"
                f"; filament used [g] = {weight_g}\n"
                f"; estimated printing time (normal mode) = {2 * count}h 0m 0s\n"
                "M117 CloudPrint Mock Test\n"
                "M400\n"
                "M84\n"
            )
        except Exception as e:
            logger.warning(f"建立 mock gcode 失敗: {e}")

        return SliceResult(
            weight_g=weight_g,
            print_time_sec=print_time_sec,
            print_time_human=format_time_human(print_time_sec),
            gcode_path=mock_gcode if mock_gcode.exists() else None,
            nozzle_target=nozzle_t,
            bed_target=bed_t,
        )

    async def _run_remote_slice(
        self,
        stl_path: Path | list[Path],
        profile: ThreeMFProfile,
        orientation: str = "original",
        job_id: str | None = None,
        strength: str = "standard",
        filament_slot: int | None = None,
    ) -> SliceResult:
        """呼叫遠端 OrcaSlicer 雲端微服務執行切片（透過 Semaphore 限制並行防刷）。
        僅傳遞 profile_id，由遠端服務載入容器內建的受信任 .3mf 設定檔。
        """
        stl_paths = [stl_path] if isinstance(stl_path, Path) else list(stl_path)
        effective_job_id = job_id or stl_paths[0].stem
        normalized_strength = normalize_strength(strength)
        slot_meta = profile.get_slot(filament_slot)
        async with self._remote_slice_semaphore:
            logger.info(
                f"🌐 呼叫遠端切片伺服器: {settings.remote_slicer_url} "
                f"(設定檔: {profile.profile_id}, 槽位: {filament_slot}, 擺放策略: {orientation}, 強度: {normalized_strength}, 模型數: {len(stl_paths)})"
            )
            auth_headers = {}
            if settings.orca_api_key:
                auth_headers["Authorization"] = f"Bearer {settings.orca_api_key}"

            timeout_sec = float(runtime_config.get_operations()["slice_timeout_sec"])
            try:
                async with httpx.AsyncClient(timeout=timeout_sec) as client:
                    if len(stl_paths) == 1:
                        files_payload = [
                            ("file", (stl_paths[0].name, stl_paths[0].read_bytes(), "application/octet-stream"))
                        ]
                    else:
                        files_payload = [
                            ("files", (p.name, p.read_bytes(), "application/octet-stream"))
                            for p in stl_paths
                        ]
                    data = {
                        "orientation": orientation,
                        "strength": normalized_strength,
                        "profile_id": profile.profile_id,
                    }
                    if filament_slot is not None:
                        data["filament_slot"] = str(filament_slot)
                    resp = await client.post(
                        settings.remote_slicer_url,
                        files=files_payload,
                        data=data,
                        headers=auth_headers,
                    )

                    if resp.status_code == 504:
                        raise SliceTimeoutError(f"遠端切片逾時（超過 {int(timeout_sec)} 秒）")

                    if resp.status_code != 200:
                        err_detail = resp.text
                        try:
                            err_detail = resp.json().get("detail", err_detail)
                        except Exception:
                            pass
                        raise SliceFailedError(f"遠端切片失敗: {err_detail}", stderr=err_detail)

                    data = resp.json()
                    weight_g = float(data.get("model_weight_g", 0.0))
                    time_sec = int(data.get("estimated_print_time_sec", 0))
                    time_human = data.get("estimated_print_time_human") or format_time_human(time_sec)
                    nozzle_target = float(data.get("nozzle_target", slot_meta["nozzle_target"]))
                    bed_target = float(data.get("bed_target", slot_meta["bed_target"]))

                    # 下載遠端切片產出的 G-code 到本地 gcodes/ 目錄（供「切片預覽」與「Moonraker 列印」使用）
                    local_gcode = settings.gcode_path / f"{effective_job_id}.gcode"
                    remote_job_id = data.get("job_id")
                    if remote_job_id:
                        try:
                            base_url = settings.remote_slicer_url.rstrip("/")
                            if base_url.endswith("/slice"):
                                base_url = base_url[:-6]
                            download_url = f"{base_url}/download/{remote_job_id}"
                            gcode_resp = await client.get(download_url, headers=auth_headers)
                            if gcode_resp.status_code == 200:
                                settings.gcode_path.mkdir(parents=True, exist_ok=True)
                                local_gcode.write_bytes(gcode_resp.content)
                                logger.info(f"💾 已從雲端下載 G-code: {local_gcode.name} ({len(gcode_resp.content)/1024:.1f} KB)")
                            else:
                                logger.warning(f"⚠️ 下載遠端 G-code 失敗: HTTP {gcode_resp.status_code}")
                        except Exception as e:
                            logger.warning(f"⚠️ 下載遠端 G-code 失敗（不影響估價）: {e}")

                    return SliceResult(
                        weight_g=weight_g,
                        print_time_sec=time_sec,
                        print_time_human=time_human,
                        gcode_path=local_gcode if local_gcode.exists() else None,
                        remote_job_id=remote_job_id,
                        nozzle_target=nozzle_target,
                        bed_target=bed_target,
                    )
            except httpx.TimeoutException:
                raise SliceTimeoutError(f"遠端切片逾時（超過 {int(timeout_sec)} 秒）")
            except httpx.RequestError as e:
                raise SliceFailedError(f"無法連線至遠端切片伺服器: {e}")

    async def _run_real_slice(
        self,
        stl_path: Path | list[Path],
        profile: ThreeMFProfile,
        orientation: str = "original",
        job_id: str | None = None,
        strength: str = "standard",
        filament_slot: int | None = None,
    ) -> SliceResult:
        """呼叫真實 OrcaSlicer CLI 執行切片（透過 Semaphore 限制並行上限以防止 CPU 耗盡）。"""
        if not (settings.orca_slicer_path or "").strip():
            raise SliceFailedError(
                "尚未設定 ORCA_SLICER_PATH 或 REMOTE_SLICER_URL，無法執行切片。"
            )
        stl_paths = [stl_path] if isinstance(stl_path, Path) else list(stl_path)
        effective_job_id = job_id or stl_paths[0].stem
        normalized_strength = normalize_strength(strength)
        slot_meta = profile.get_slot(filament_slot)
        async with self._real_slice_semaphore:
            settings.gcode_path.mkdir(parents=True, exist_ok=True)

            # 建立每個切片任務獨立專屬的臨時輸出目錄，杜絕並發切片時 plate_1.gcode 覆寫或互換
            job_temp_dir = settings.gcode_path / f"tmp_{effective_job_id}_{secrets.token_hex(4)}"
            job_temp_dir.mkdir(parents=True, exist_ok=True)

            cmd = self._build_command(
                stl_paths,
                job_temp_dir,
                profile=profile,
                orientation=orientation,
                strength=normalized_strength,
                filament_slot=filament_slot,
            )
            logger.info(
                f"🔧 執行 OrcaSlicer (profile={profile.profile_id}, strength={normalized_strength}, count={len(stl_paths)}): {' '.join(cmd)}"
            )

            timeout_sec = float(runtime_config.get_operations()["slice_timeout_sec"])
            try:
                process = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    cwd=str(job_temp_dir.resolve()),
                )

                stdout, stderr = await asyncio.wait_for(
                    process.communicate(),
                    timeout=timeout_sec,
                )

            except asyncio.TimeoutError:
                try:
                    process.kill()
                    await process.wait()
                except ProcessLookupError:
                    pass
                shutil.rmtree(job_temp_dir, ignore_errors=True)
                raise SliceTimeoutError(
                    f"切片超時：超過 {int(timeout_sec)} 秒。"
                    "模型可能過於複雜，請嘗試簡化後重新上傳。"
                )
            except FileNotFoundError:
                shutil.rmtree(job_temp_dir, ignore_errors=True)
                raise SliceFailedError(
                    f"找不到 OrcaSlicer 執行檔: {settings.orca_slicer_path}。"
                    "請確認 ORCA_SLICER_PATH 環境變數設定正確。"
                )

            if process.returncode != 0:
                stderr_text = (
                    stderr.decode("utf-8", errors="replace").strip()
                    + "\n"
                    + stdout.decode("utf-8", errors="replace").strip()
                ).strip()
                logger.error(f"OrcaSlicer 錯誤 (exit={process.returncode}): {stderr_text}")
                shutil.rmtree(job_temp_dir, ignore_errors=True)
                raise SliceFailedError(
                    f"OrcaSlicer 切片失敗 (exit code: {process.returncode})。"
                    "STL 檔案可能損毀或包含不支援的幾何結構。",
                    stderr=stderr_text,
                )

            try:
                raw_gcode = self._find_gcode(job_temp_dir, stl_paths[0])
            except Exception:
                shutil.rmtree(job_temp_dir, ignore_errors=True)
                raise

            final_gcode = settings.gcode_path / f"{effective_job_id}.gcode"
            shutil.move(str(raw_gcode), str(final_gcode))
            shutil.rmtree(job_temp_dir, ignore_errors=True)

            weight_g, print_time_sec = parse_gcode_metadata(final_gcode)

            logger.info(
                f"✅ 切片完成: {weight_g}g, {format_time_human(print_time_sec)}, 檔案: {final_gcode.name}"
            )

            return SliceResult(
                weight_g=weight_g,
                print_time_sec=print_time_sec,
                print_time_human=format_time_human(print_time_sec),
                gcode_path=final_gcode,
                nozzle_target=slot_meta["nozzle_target"],
                bed_target=slot_meta["bed_target"],
            )

    def _build_command(
        self,
        stl_path: Path | list[Path],
        output_dir: Path,
        profile: ThreeMFProfile,
        orientation: str = "original",
        strength: str = "standard",
        filament_slot: int | None = None,
    ) -> list[str]:
        """組裝 OrcaSlicer CLI 指令（直接使用明確指定的 3MF 內嵌完整設定檔，並啟用 --arrange 1 自動排盤）。"""
        stl_paths = [stl_path] if isinstance(stl_path, Path) else list(stl_path)
        cmd = [settings.orca_slicer_path]

        isolated_datadir = output_dir / "datadir"
        isolated_datadir.mkdir(parents=True, exist_ok=True)
        cmd.extend(["--datadir", str(isolated_datadir.resolve())])

        cmd.extend(["--slice", "0"])
        cmd.extend(["--curr-bed-type", profile.curr_bed_type])
        cmd.append("--enable-support")

        if orientation == "algorithm_best":
            cmd.extend(["--orient", "1"])
        elif orientation == "ground_largest":
            cmd.append("--ground-largest-face")
        else:
            cmd.extend(["--orient", "0"])

        cmd.append("--ensure-on-bed")
        # 停用 i3 機型預設的 --align-to-y-axis 與自由旋轉，避免排盤把規則零件依凸包對角線轉成斜角
        cmd.extend(["--arrange", "1", "--align-to-y-axis=0", "--allow-rotations=0"])

        extracted_cfg_path = output_dir / "profile_settings.json"
        base_cfg_bytes = select_filament_slot_in_cfg(profile.cli_settings_json, filament_slot)
        extracted_cfg_path.write_bytes(
            apply_strength_overrides(base_cfg_bytes, strength)
        )
        cmd.extend(["--load-settings", str(extracted_cfg_path.resolve())])
        cmd.extend(["--outputdir", str(output_dir.resolve())])
        for p in stl_paths:
            cmd.append(str(p.resolve()))

        return cmd

    def _find_gcode(self, output_dir: Path, stl_path: Path) -> Path:
        """在輸出目錄中找到切片生成的 gcode 檔案（若自動排盤溢出至第 2 盤則拋出超限例外）。"""
        all_gcodes = sorted(output_dir.glob("*.gcode"))
        if len(all_gcodes) > 1:
            raise SliceFailedError(
                "多個模型自動排盤後超出單一熱床範圍",
                stderr="No object is fully inside the print volume (plate overflow)",
            )

        stem = stl_path.stem

        exact_match = output_dir / f"{stem}.gcode"
        if exact_match.exists():
            return exact_match

        plate_default = output_dir / "plate_1.gcode"
        if plate_default.exists():
            return plate_default

        if len(all_gcodes) == 1:
            return all_gcodes[0]

        raise GcodeParseError(
            f"切片完成但找不到 gcode 檔案。"
            f"已搜尋目錄: {output_dir}"
        )


slicer_service = SlicerService()

__all__ = [
    "GcodeParseError",
    "ProfileManager",
    "STRENGTH_PRESETS",
    "SliceFailedError",
    "SliceResult",
    "SliceTimeoutError",
    "SlicerError",
    "SlicerProfileError",
    "SlicerService",
    "TIME_PATTERN",
    "ThreeMFProfile",
    "WEIGHT_PATTERN",
    "_parse_3mf_bytes",
    "_parse_build_volume",
    "apply_strength_overrides",
    "calculate_price",
    "compute_slicer_config_hash",
    "format_time_human",
    "load_3mf_profile",
    "normalize_strength",
    "parse_gcode_metadata",
    "parse_time_string",
    "profile_manager",
    "slicer_service",
]
