"""
CloudPrint Backend — OrcaSlicer CLI 切片引擎服務

此模組負責：
1. 呼叫 OrcaSlicer CLI 執行切片
2. 解析 .gcode 尾部註解提取克重與列印時間
3. 根據計價公式計算報價
4. Mock Mode 用於開發/測試環境

OrcaSlicer CLI 指令格式：
    /path/to/OrcaSlicer \\
        --datadir "/path/to/orca/data" \\
        --slice 0 \\
        --load-settings "machine.json;process.json" \\
        --load-filaments "filament.json" \\
        --outputdir "/path/to/output" \\
        input.stl
"""

import asyncio
import logging
import math
import re
import secrets
import shutil
from dataclasses import dataclass
from pathlib import Path

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

import hashlib
import json


def compute_slicer_config_hash() -> str:
    """計算當前使用的 OrcaSlicer 機台、工藝、線材設定檔指紋 (8 碼)。
    只要更換線材或修改任何切片參數，雜湊即自動更新，杜絕快取誤用舊 G-code。
    """
    paths: list[Path] = []
    if settings.orca_settings_paths:
        for p in settings.orca_settings_paths.split(";"):
            if p.strip():
                paths.append(Path(p.strip()))
    if settings.orca_filament_path:
        paths.append(Path(settings.orca_filament_path.strip()))

    if not paths:
        base_dir = (
            Path(__file__).parent.parent.parent
            / "orca"
            / "datadir"
            / "user"
            / "28c5aa3a-2211-45f8-af3e-d834a2596f84"
            / "_local"
            / "b6dd285b-9afe-4b14-a3e7-2108cae243c1"
        )
        for candidate in [
            base_dir / "machine" / "Creality Ender-3 V3 KE.json",
            base_dir / "process" / "0.20mm Standard @Ender-3 V3 KE.json",
            base_dir / "filament" / "Wellshow PETG Matte @Ender-3 V3 KE.json",
        ]:
            if candidate.exists():
                paths.append(candidate)

    h = hashlib.sha256()
    for p in paths:
        if p.exists():
            try:
                with open(p, "rb") as f:
                    data = json.load(f)
                canonical = json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")
                h.update(canonical)
            except Exception:
                h.update(p.name.encode("utf-8"))
        else:
            h.update(p.name.encode("utf-8"))

    return h.hexdigest()[:8] or "d8596cf2"


# ── 自訂例外 ──────────────────────────────────────


class SlicerError(Exception):
    """切片引擎基礎例外。"""

    pass


class SliceTimeoutError(SlicerError):
    """切片超時（超過 SLICE_TIMEOUT_SEC 秒）。"""

    pass


class SliceFailedError(SlicerError):
    """OrcaSlicer 回傳非零結束碼。"""

    def __init__(self, message: str, stderr: str = ""):
        super().__init__(message)
        self.stderr = stderr


class GcodeParseError(SlicerError):
    """無法從 .gcode 檔解析必要資訊。"""

    pass


# ── 切片結果資料結構 ──────────────────────────────


@dataclass
class SliceResult:
    """OrcaSlicer 切片結果。"""

    weight_g: float  # 耗材克重
    print_time_sec: int  # 預估列印秒數
    print_time_human: str  # 人類可讀時間
    gcode_path: Path | None  # 生成的 gcode 路徑
    remote_job_id: str | None = None  # 遠端切片伺服器 job_id（供雲端邊緣同步）
    nozzle_target: float = 205.0  # 噴嘴準備/目標溫度（°C）
    bed_target: float = 60.0  # 熱床準備/目標溫度（°C）


# ── Gcode 解析 ────────────────────────────────────

# OrcaSlicer 在 gcode 尾部寫入的註解格式：
#   ; filament used [g] = 23.45
#   ; estimated printing time (normal mode) = 1h 30m 15s
WEIGHT_PATTERN = re.compile(
    r";\s*filament used \[g\]\s*=\s*(?P<weight>\d+(\.\d+)?)"
)
TIME_PATTERN = re.compile(
    r";\s*estimated printing time \(normal mode\)\s*=\s*(?P<time>.+)"
)


def parse_time_string(time_str: str) -> int:
    """將 OrcaSlicer 的時間字串轉為秒數。

    支援格式：
        "1h 30m 15s"  → 5415
        "45m 30s"     → 2730
        "30s"         → 30
        "2h 15m"      → 8100
        "1d 2h 30m"   → 95400

    Args:
        time_str: OrcaSlicer 輸出的時間字串。

    Returns:
        總秒數。
    """
    total_seconds = 0
    parts = {
        "d": r"(\d+)\s*d",
        "h": r"(\d+)\s*h",
        "m": r"(\d+)\s*m",
        "s": r"(\d+)\s*s",
    }
    for unit, pattern in parts.items():
        match = re.search(pattern, time_str)
        if match:
            value = int(match.group(1))
            if unit == "d":
                total_seconds += value * 86400
            elif unit == "h":
                total_seconds += value * 3600
            elif unit == "m":
                total_seconds += value * 60
            elif unit == "s":
                total_seconds += value

    return total_seconds


def format_time_human(seconds: int) -> str:
    """將秒數轉為人類可讀的中文格式。

    Examples:
        5415  → "1 小時 30 分鐘"
        120   → "2 分鐘"
        95400 → "1 天 2 小時 30 分鐘"
    """
    if seconds <= 0:
        return "少於 1 分鐘"

    days = seconds // 86400
    hours = (seconds % 86400) // 3600
    minutes = (seconds % 3600) // 60

    parts = []
    if days > 0:
        parts.append(f"{days} 天")
    if hours > 0:
        parts.append(f"{hours} 小時")
    if minutes > 0:
        parts.append(f"{minutes} 分鐘")

    return " ".join(parts) if parts else "少於 1 分鐘"


def parse_gcode_temperatures(gcode_path: Path) -> tuple[float, float]:
    """從 G-code 檔案開頭的準備指令與結尾註解中解析噴嘴與熱床目標溫度。

    OrcaSlicer 與通用 3D 列印 G-code 通常在前 300 行（啟動 G-code 區塊）執行：
    - M140 S... / M190 S... (熱床升溫/等待)
    - M104 S... / M109 S... (噴嘴升溫/等待)
    並在最後的配置註解區塊寫入 first_layer_temperature 與 first_layer_bed_temperature。

    Args:
        gcode_path: .gcode 檔案路徑。

    Returns:
        (nozzle_target, bed_target) 浮點數元組（°C），預設 (205.0, 60.0)。
    """
    bed_temp: float | None = None
    nozzle_temp: float | None = None

    try:
        # 1. 讀取開頭 300 行（準備指令區塊）
        with open(gcode_path, "r", encoding="utf-8", errors="ignore") as f:
            head_lines = [f.readline() for _ in range(300)]
        head_text = "".join(head_lines)

        # 熱床溫度：M190（等待）優先，次為 M140
        m190 = re.findall(r"M190\s+S(\d+(?:\.\d+)?)", head_text, re.IGNORECASE)
        m140 = re.findall(r"M140\s+S(\d+(?:\.\d+)?)", head_text, re.IGNORECASE)
        if m190:
            bed_temp = float(m190[-1])
        elif m140:
            bed_temp = float(m140[-1])

        # 噴嘴溫度：M109（等待）優先，次為 M104（排除 140~150°C 探針防漏膠低溫）
        m109 = re.findall(r"M109\s+S(\d+(?:\.\d+)?)", head_text, re.IGNORECASE)
        m104 = re.findall(r"M104\s+S(\d+(?:\.\d+)?)", head_text, re.IGNORECASE)
        if m109:
            nozzle_temp = float(m109[-1])
        elif m104:
            valid_m104 = [float(s) for s in m104 if float(s) >= 160.0]
            if valid_m104:
                nozzle_temp = valid_m104[-1]
            else:
                nozzle_temp = float(m104[-1])

        # 搜尋 Klipper 啟動巨集語法（例如 START_PRINT BED_TEMP=60 EXTRUDER_TEMP=205）
        if not bed_temp:
            macro_bed = re.search(r"(?:BED_TEMP|BED)=(\d+(?:\.\d+)?)", head_text, re.IGNORECASE)
            if macro_bed:
                bed_temp = float(macro_bed.group(1))

        if not nozzle_temp:
            macro_ext = re.search(r"(?:EXTRUDER_TEMP|EXTRUDER|NOZZLE)=(\d+(?:\.\d+)?)", head_text, re.IGNORECASE)
            if macro_ext:
                nozzle_temp = float(macro_ext.group(1))

        # 2. 若開頭未找到，嘗試從 G-code 結尾配置區塊讀取註解
        if not bed_temp or not nozzle_temp:
            file_size = gcode_path.stat().st_size
            read_size = min(file_size, 65536)
            with open(gcode_path, "r", encoding="utf-8", errors="ignore") as f:
                if file_size > read_size:
                    f.seek(file_size - read_size)
                tail = f.read()

            if not bed_temp:
                bed_match = re.search(
                    r";\s*(?:first_layer_bed_temperature|bed_temperature)\s*=\s*(\d+(?:\.\d+)?)",
                    tail,
                    re.IGNORECASE,
                )
                if bed_match:
                    bed_temp = float(bed_match.group(1))

            if not nozzle_temp:
                nozzle_match = re.search(
                    r";\s*(?:first_layer_temperature|nozzle_temperature)\s*=\s*(\d+(?:\.\d+)?)",
                    tail,
                    re.IGNORECASE,
                )
                if nozzle_match:
                    nozzle_temp = float(nozzle_match.group(1))

    except Exception as e:
        logger.warning(f"⚠️ 解析 G-code 目標溫度時發生非致命異常: {e}，使用預設值")

    return (
        nozzle_temp if nozzle_temp and nozzle_temp > 0 else 205.0,
        bed_temp if bed_temp and bed_temp > 0 else 60.0,
    )


def parse_gcode_metadata(gcode_path: Path) -> tuple[float, int]:
    """從 gcode 檔案尾部解析克重與列印時間。

    OrcaSlicer 將 metadata 寫在 gcode 檔案的最後幾行，
    因此只需讀取尾部即可。

    Args:
        gcode_path: .gcode 檔案路徑。

    Returns:
        (weight_g, print_time_sec) 元組。

    Raises:
        GcodeParseError: 無法解析必要欄位時。
    """
    try:
        # 只讀取最後 5KB，metadata 通常在這範圍內
        file_size = gcode_path.stat().st_size
        read_size = min(file_size, 5 * 1024)

        with open(gcode_path, "r", encoding="utf-8", errors="ignore") as f:
            if file_size > read_size:
                f.seek(file_size - read_size)
            tail = f.read()
    except OSError as e:
        raise GcodeParseError(f"無法讀取 gcode 檔案: {e}")

    # 提取克重
    weight_match = WEIGHT_PATTERN.search(tail)
    if not weight_match:
        raise GcodeParseError(
            "無法從 gcode 解析耗材克重 (filament used [g])。"
            "可能 OrcaSlicer 輸出格式已變更。"
        )
    weight_g = float(weight_match.group("weight"))

    # 提取列印時間
    time_match = TIME_PATTERN.search(tail)
    if not time_match:
        raise GcodeParseError(
            "無法從 gcode 解析預估列印時間 (estimated printing time)。"
            "可能 OrcaSlicer 輸出格式已變更。"
        )
    time_str = time_match.group("time").strip()
    print_time_sec = parse_time_string(time_str)

    if print_time_sec == 0:
        raise GcodeParseError(
            f"解析的列印時間為 0 秒，原始字串: '{time_str}'。"
            "時間格式可能不符合預期。"
        )

    return weight_g, print_time_sec


# ── 計價引擎 ──────────────────────────────────────


def calculate_price(weight_g: float) -> tuple[int, int, int]:
    """根據克重計算報價。

    計費公式：
        材料費 = max(最低起印費, 克重 × 每克單價)
        總價   = 材料費 + 運費

    計價參數定義於 .env，方便未來調整商業模型：
        PRICE_PER_GRAM  = 每克單價（預設 3 元）
        MIN_PRINT_FEE   = 最低起印費（預設 80 元）
        SHIPPING_FEE    = 運費（預設 60 元）

    Args:
        weight_g: 模型耗材克重。

    Returns:
        (material_cost, shipping_cost, total_price) 元組，皆為新台幣整數。
    """
    raw_material = weight_g * settings.price_per_gram
    material_cost = max(settings.min_print_fee, math.ceil(raw_material))
    shipping_cost = settings.shipping_fee
    total_price = material_cost + shipping_cost

    return material_cost, shipping_cost, total_price


# ── 切片服務主體 ──────────────────────────────────


class SlicerService:
    """OrcaSlicer CLI 切片服務。

    使用方式：
        service = SlicerService()
        result = await service.estimate(stl_path)
    """

    def __init__(self) -> None:
        self._cache: dict[str, SliceResult] = {}
        # 限制本機同時並行執行的 OrcaSlicer 密集計算上限為 2 個行程
        # 避免 CPU/RAM 100% 導致樹莓派 Klipper 步進計時器斷訊 ("Timer too close")
        self._real_slice_semaphore = asyncio.Semaphore(2)
        # 限制遠端 Cloud Run 同時呼叫並行上限為 5（保護遠端帳單與防護請求風暴）
        self._remote_slice_semaphore = asyncio.Semaphore(5)

    def get_cached(self, job_id: str) -> SliceResult | None:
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
                nozzle_target, bed_target = parse_gcode_temperatures(local_gcode)
                if weight_g > 0 and time_sec > 0:
                    logger.info(f"⚡ 切片磁碟快取命中: {local_gcode.name} ({weight_g}g, {time_sec}s, 噴嘴{nozzle_target}°C, 熱床{bed_target}°C)")
                    result = SliceResult(
                        weight_g=weight_g,
                        print_time_sec=time_sec,
                        print_time_human=format_time_human(time_sec),
                        gcode_path=local_gcode,
                        nozzle_target=nozzle_target,
                        bed_target=bed_target,
                    )
                    self._cache[job_id] = result
                    return result
            except Exception as e:
                logger.warning(f"解析既有 G-code 快取失敗: {e}")

        return None

    async def estimate(self, stl_path: Path, orientation: str = "original") -> SliceResult:
        """執行切片並回傳結果。

        如果 MOCK_SLICER=true，回傳模擬數據。
        支援記憶體快取、磁碟快取與 R2 雲端邊緣快取，避免重複切片。

        Args:
            stl_path: 上傳的 STL 檔案路徑（其 stem 為 deterministic job_id）。
            orientation: 擺放策略 (original | ground_largest | algorithm_best)。

        Returns:
            SliceResult 包含克重、時間與 gcode 路徑。

        Raises:
            SliceTimeoutError: 切片超時。
            SliceFailedError: OrcaSlicer 回傳錯誤。
            GcodeParseError: 無法解析 gcode 結果。
        """
        job_id = stl_path.stem

        # 1 & 2. 檢查記憶體與本地磁碟快取
        cached = self.get_cached(job_id)
        if cached:
            return cached

        # 3. 檢查 Cloudflare R2 雲端儲存是否已有此 job_id 的 G-code
        if settings.r2_public_domain:
            try:
                r2_url = f"{settings.r2_public_domain.rstrip('/')}/gcodes/{job_id}.gcode"
                async with httpx.AsyncClient(timeout=5.0) as client:
                    r2_resp = await client.get(r2_url)
                    if r2_resp.status_code == 200 and len(r2_resp.content) > 0:
                        local_gcode = settings.gcode_path / f"{job_id}.gcode"
                        settings.gcode_path.mkdir(parents=True, exist_ok=True)
                        local_gcode.write_bytes(r2_resp.content)
                        weight_g, time_sec = parse_gcode_metadata(local_gcode)
                        nozzle_target, bed_target = parse_gcode_temperatures(local_gcode)
                        if weight_g > 0 and time_sec > 0:
                            logger.info(f"⚡ 切片 R2 快取命中: {local_gcode.name} ({weight_g}g, {time_sec}s, 噴嘴{nozzle_target}°C, 熱床{bed_target}°C)")
                            result = SliceResult(
                                weight_g=weight_g,
                                print_time_sec=time_sec,
                                print_time_human=format_time_human(time_sec),
                                gcode_path=local_gcode,
                                nozzle_target=nozzle_target,
                                bed_target=bed_target,
                            )
                            self._cache[job_id] = result
                            return result
            except Exception as e:
                logger.debug(f"R2 快取檢查略過: {e}")

        if settings.mock_slicer:
            result = self._mock_result()
        elif settings.remote_slicer_url:
            result = await self._run_remote_slice(stl_path, orientation=orientation)
        else:
            result = await self._run_real_slice(stl_path, orientation=orientation)

        self._cache[job_id] = result
        return result

    def _mock_result(self) -> SliceResult:
        """Mock Mode — 回傳模擬切片結果，供開發測試。"""
        logger.info("🔧 Mock Mode: 回傳模擬切片數據")
        mock_gcode = settings.gcode_path / "mock_model.gcode"
        try:
            if not mock_gcode.exists():
                mock_gcode.parent.mkdir(parents=True, exist_ok=True)
                mock_gcode.write_text(
                    "; Mock G-code for CloudPrint local testing\n"
                    "; filament used [g] = 42.5\n"
                    "; estimated printing time (normal mode) = 2h 0m 0s\n"
                    "M140 S60\n"
                    "M104 S205\n"
                    "M190 S60\n"
                    "M109 S205\n"
                )
        except Exception as e:
            logger.warning(f"建立 mock gcode 失敗: {e}")

        return SliceResult(
            weight_g=42.5,
            print_time_sec=7200,
            print_time_human=format_time_human(7200),
            gcode_path=mock_gcode if mock_gcode.exists() else None,
            nozzle_target=205.0,
            bed_target=60.0,
        )

    async def _run_remote_slice(self, stl_path: Path, orientation: str = "original") -> SliceResult:
        """呼叫遠端 OrcaSlicer 雲端微服務執行切片（透過 Semaphore 限制並行防刷）。"""
        async with self._remote_slice_semaphore:
            logger.info(f"🌐 呼叫遠端切片伺服器: {settings.remote_slicer_url} (擺放策略: {orientation})")
            auth_headers = {}
            if settings.orca_api_key:
                auth_headers["Authorization"] = f"Bearer {settings.orca_api_key}"

            try:
                async with httpx.AsyncClient(timeout=float(settings.slice_timeout_sec)) as client:
                    with open(stl_path, "rb") as f:
                        files = {"file": (stl_path.name, f, "application/octet-stream")}
                        data = {"orientation": orientation}
                        resp = await client.post(
                            settings.remote_slicer_url,
                            files=files,
                            data=data,
                            headers=auth_headers,
                        )

                    if resp.status_code == 504:
                        raise SliceTimeoutError(f"遠端切片逾時（超過 {settings.slice_timeout_sec} 秒）")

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
                    nozzle_target = float(data.get("nozzle_target", 205.0))
                    bed_target = float(data.get("bed_target", 60.0))

                    # 下載遠端切片產出的 G-code 到本地 gcodes/ 目錄（供「切片預覽」與「Moonraker 列印」使用）
                    local_gcode = settings.gcode_path / f"{stl_path.stem}.gcode"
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
                                # 若本地成功存儲 G-code，進行本地溫度解析確認
                                parsed_nozzle, parsed_bed = parse_gcode_temperatures(local_gcode)
                                if parsed_nozzle > 0:
                                    nozzle_target = parsed_nozzle
                                if parsed_bed > 0:
                                    bed_target = parsed_bed
                                logger.info(f"💾 已從雲端下載 G-code: {local_gcode.name} ({len(gcode_resp.content)/1024:.1f} KB, 噴嘴{nozzle_target}°C, 熱床{bed_target}°C)")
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
                raise SliceTimeoutError(f"遠端切片逾時（超過 {settings.slice_timeout_sec} 秒）")
            except httpx.RequestError as e:
                raise SliceFailedError(f"無法連線至遠端切片伺服器: {e}")

    async def _run_real_slice(self, stl_path: Path, orientation: str = "original") -> SliceResult:
        """呼叫真實 OrcaSlicer CLI 執行切片（透過 Semaphore 限制並行上限以防止 CPU 耗盡）。"""
        async with self._real_slice_semaphore:
            # 確保正式 gcode 儲存目錄存在
            settings.gcode_path.mkdir(parents=True, exist_ok=True)

            # 建立每個切片任務獨立專屬的臨時輸出目錄，杜絕並發切片時 plate_1.gcode 覆寫或互換
            job_temp_dir = settings.gcode_path / f"tmp_{stl_path.stem}_{secrets.token_hex(4)}"
            job_temp_dir.mkdir(parents=True, exist_ok=True)

            # 組裝 CLI 指令
            cmd = self._build_command(stl_path, job_temp_dir, orientation=orientation)
            logger.info(f"🔧 執行 OrcaSlicer: {' '.join(cmd)}")

            try:
                process = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )

                stdout, stderr = await asyncio.wait_for(
                    process.communicate(),
                    timeout=settings.slice_timeout_sec,
                )

            except asyncio.TimeoutError:
                # 超時時強制終止子程序
                try:
                    process.kill()
                    await process.wait()
                except ProcessLookupError:
                    pass
                shutil.rmtree(job_temp_dir, ignore_errors=True)
                raise SliceTimeoutError(
                    f"切片超時：超過 {settings.slice_timeout_sec} 秒。"
                    "模型可能過於複雜，請嘗試簡化後重新上傳。"
                )
            except FileNotFoundError:
                shutil.rmtree(job_temp_dir, ignore_errors=True)
                raise SliceFailedError(
                    f"找不到 OrcaSlicer 執行檔: {settings.orca_slicer_path}。"
                    "請確認 ORCA_SLICER_PATH 環境變數設定正確。"
                )

            # 檢查結束碼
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

            # 在該任務的專屬目錄中找到產出的 gcode 檔案
            raw_gcode = self._find_gcode(job_temp_dir, stl_path)

            # 移動並命名為正式的 {stem}.gcode，放置於正式目錄中
            final_gcode = settings.gcode_path / f"{stl_path.stem}.gcode"
            shutil.move(str(raw_gcode), str(final_gcode))

            # 清理該任務的臨時切片目錄
            shutil.rmtree(job_temp_dir, ignore_errors=True)

            # 解析 gcode metadata 與目標溫度
            weight_g, print_time_sec = parse_gcode_metadata(final_gcode)
            nozzle_target, bed_target = parse_gcode_temperatures(final_gcode)

            logger.info(
                f"✅ 切片完成: {weight_g}g, {format_time_human(print_time_sec)}, 噴嘴{nozzle_target}°C, 熱床{bed_target}°C, 檔案: {final_gcode.name}"
            )

            return SliceResult(
                weight_g=weight_g,
                print_time_sec=print_time_sec,
                print_time_human=format_time_human(print_time_sec),
                gcode_path=final_gcode,
                nozzle_target=nozzle_target,
                bed_target=bed_target,
            )

    def _build_command(self, stl_path: Path, output_dir: Path, orientation: str = "original") -> list[str]:
        """組裝 OrcaSlicer CLI 指令。

        指令格式：
            /path/to/OrcaSlicer \\
                --datadir "/path/to/orca/data" \\
                --slice 0 \\
                --load-settings "machine.json;process.json" \\
                --load-filaments "filament.json" \\
                --outputdir "/path/to/output" \\
                input.stl
        """
        cmd = [settings.orca_slicer_path]

        # --datadir（選填，有設定才加）
        if settings.orca_slicer_datadir:
            cmd.extend(["--datadir", settings.orca_slicer_datadir])

        # --slice 0（切第一個物件）
        cmd.extend(["--slice", "0"])
        cmd.extend(["--curr-bed-type", "High Temp Plate"])
        cmd.append("--enable-support")

        # 擺放策略：
        # - algorithm_best: --orient 1 (OrcaSlicer 自動演算法)
        # - ground_largest: --ground-largest-face (最大平整面貼床)
        # - original: --orient 0 (保留模型原始設計方向)
        if orientation == "algorithm_best":
            cmd.extend(["--orient", "1"])
        elif orientation == "ground_largest":
            cmd.append("--ground-largest-face")
        else:
            cmd.extend(["--orient", "0"])

        cmd.append("--ensure-on-bed")

        # --load-settings（機器 + 列印設定，分號串接）
        if settings.orca_settings_paths:
            cmd.extend(["--load-settings", settings.orca_settings_paths])

        # --load-filaments（線材設定）
        if settings.orca_filament_path:
            cmd.extend(["--load-filaments", settings.orca_filament_path])

        # --outputdir
        cmd.extend(["--outputdir", str(output_dir.resolve())])
        
        # 輸入 STL 檔案（放最後）
        cmd.append(str(stl_path.resolve()))

        return cmd

    def _find_gcode(self, output_dir: Path, stl_path: Path) -> Path:
        """在輸出目錄中找到切片生成的 gcode 檔案。

        OrcaSlicer 會根據輸入檔名自動產生 .gcode，
        檔名可能與 STL 檔名相同但副檔名不同。
        """
        stem = stl_path.stem

        # 優先尋找完全匹配的檔名
        exact_match = output_dir / f"{stem}.gcode"
        if exact_match.exists():
            return exact_match

        # OrcaSlicer CLI 的預設輸出檔名
        plate_default = output_dir / "plate_1.gcode"
        if plate_default.exists():
            return plate_default

        # 不再「猜測」：不做模糊比對、也不退而求其次取目錄中最新檔，
        # 否則併發切片時可能拿到他人的 G-code，算出別人的價格。
        raise GcodeParseError(
            f"切片完成但找不到 gcode 檔案。"
            f"已搜尋目錄: {output_dir}"
        )


# 全域 singleton
slicer_service = SlicerService()
