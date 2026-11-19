"""
CloudPrint Backend — 具體列印機驅動實作 (Moonraker / Manual / 未來 Bambu LAN 擴充點)

驅動分層：
- MoonrakerPrinterDriver: Klipper + Moonraker 網路自動化列印機（支援遙測、遠端派工、控制、鏡頭、縮時）
- ManualArtifactDriver: 手動下載履約型機台（如 Bambu Lab A1 Mini AMS 手動期、光固化機等；可選擇性掛載外接鏡頭）
- 未來擴充 `BambuLanPrinterDriver` (FTPS + MQTT) 只需實作同一組 PrinterDriver 介面並註冊至 build_printer_driver。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import httpx

from app.config import settings
from app.services.printer.base import PrinterCapabilities, PrinterConfig, PrinterDriver
from app.services.printer.moonraker import MoonrakerClient, PrinterState, PrinterTelemetry

logger = logging.getLogger(__name__)


def build_printer_auth_headers(config: PrinterConfig) -> dict[str, str]:
    """依機台設定決定使用 .env 全域憑證，或本機設定檔中的單機專屬憑證。"""
    if config.use_global_auth:
        return settings.cf_access_headers
    headers: dict[str, str] = {}
    if config.cf_access_client_id and config.cf_access_client_secret:
        headers["CF-Access-Client-Id"] = config.cf_access_client_id
        headers["CF-Access-Client-Secret"] = config.cf_access_client_secret
    if config.api_key:
        headers["X-Api-Key"] = config.api_key
    return headers


class MoonrakerPrinterDriver(PrinterDriver):
    """Klipper / Moonraker 網路型列印機驅動。"""

    def __init__(
        self,
        config: PrinterConfig,
        *,
        client: MoonrakerClient | None = None,
        owns_client: bool = True,
    ) -> None:
        super().__init__(config)
        self._owns_client = owns_client
        headers_override = None if config.use_global_auth else build_printer_auth_headers(config)
        if client is not None:
            client.reconfigure(
                base_url=config.host,
                timeout_sec=config.timeout_sec,
                webcam_stream_url=config.webcam_stream_url,
                webcam_snapshot_url=config.webcam_snapshot_url,
                headers_override=headers_override,
            )
            self._client = client
        else:
            self._client = MoonrakerClient(
                base_url=config.host,
                timeout_sec=config.timeout_sec,
                webcam_stream_url=config.webcam_stream_url,
                webcam_snapshot_url=config.webcam_snapshot_url,
                headers_override=headers_override,
            )

    @property
    def client(self) -> MoonrakerClient:
        return self._client

    @property
    def capabilities(self) -> PrinterCapabilities:
        has_cam = bool(
            (self._client.webcam_stream_url or "").strip()
            or (self._client.webcam_snapshot_url or "").strip()
        )
        return PrinterCapabilities(
            supports_remote_dispatch=True,
            supports_telemetry=True,
            supports_camera=has_cam,
            supports_timelapse=bool(self._config.timelapse_enabled and settings.timelapse_enabled),
            supports_pause_resume=True,
            supports_cancel=True,
            supports_emergency_stop=True,
            supports_firmware_restart=True,
            supports_manual_status=False,
            artifact_format=self._config.artifact_format or "gcode",
            max_colors=self._config.max_colors,
        )

    async def get_telemetry(self) -> PrinterTelemetry:
        return await self._client.get_telemetry()

    async def test_connection(self) -> dict[str, Any]:
        t = await self._client.get_telemetry()
        if t.is_connected:
            return {
                "connected": True,
                "state": t.state.value,
                "nozzle_temp": t.nozzle_temp,
                "bed_temp": t.bed_temp,
                "message": f"Moonraker 連線成功（狀態：{t.state.value}，噴嘴 {t.nozzle_temp}°C / 熱床 {t.bed_temp}°C）",
            }
        return {
            "connected": False,
            "state": t.state.value,
            "message": t.error_message or "無法連線至 Moonraker 主機，請檢查 IP、埠號與網路設定。",
        }

    async def dispatch_artifact(self, artifact_path: Path, *, order: dict[str, Any]) -> bool:
        uploaded = await self._client.upload_gcode(str(artifact_path), print_immediately=True)
        if uploaded:
            return True
        step1 = await self._client.upload_gcode(str(artifact_path), print_immediately=False)
        return await self._client.start_print(artifact_path.name) if step1 else False

    async def delete_remote_artifact(self, filename: str) -> bool:
        return await self._client.delete_gcode(filename)

    async def pause_print(self) -> bool:
        return await self._client.pause_print()

    async def resume_print(self) -> bool:
        return await self._client.resume_print()

    async def cancel_print(self) -> bool:
        return await self._client.cancel_print()

    async def firmware_restart(self) -> bool:
        return await self._client.firmware_restart()

    async def emergency_stop(self) -> bool:
        return await self._client.emergency_stop()

    async def list_timelapse_files(self) -> list[dict[str, Any]] | None:
        if not self.capabilities.supports_timelapse:
            return None
        return await self._client.list_timelapse_files()

    async def download_timelapse(
        self,
        remote_path: str,
        dest_path: Path,
        *,
        max_bytes: int = 100 * 1024 * 1024,
    ) -> bool:
        return await self._client.download_timelapse(remote_path, dest_path, max_bytes=max_bytes)

    async def delete_timelapse(self, remote_path: str) -> bool:
        return await self._client.delete_timelapse(remote_path)

    async def get_snapshot_bytes(self) -> bytes | None:
        return await self._client.get_snapshot_bytes()

    def get_camera_stream_config(self) -> tuple[str, dict[str, str]] | None:
        url = (self._client.webcam_stream_url or "").strip()
        if not url:
            return None
        return url, self._client.effective_headers

    async def close(self) -> None:
        if self._owns_client:
            await self._client.close()


class ManualArtifactDriver(PrinterDriver):
    """
    手動／匯出履約型列印機驅動（例如 Bambu Lab A1 Mini AMS 手動期、外包／工作坊機台）。

    特性：
    - 作為正式註冊於系統中的列印機，具備明確 printer_id 與綁定 Profile，不需任何「跳過」特例。
    - `supports_remote_dispatch=False`、`supports_telemetry=False`、`supports_manual_status=True`。
    - 若管理員有加裝外接 MJPEG 攝影機 URL，仍自動支援即時鏡頭與快照。
    """

    @property
    def capabilities(self) -> PrinterCapabilities:
        has_cam = bool(
            (self._config.webcam_stream_url or "").strip()
            or (self._config.webcam_snapshot_url or "").strip()
        )
        return PrinterCapabilities(
            supports_remote_dispatch=False,
            supports_telemetry=False,
            supports_camera=has_cam,
            supports_timelapse=False,
            supports_pause_resume=False,
            supports_cancel=False,
            supports_emergency_stop=False,
            supports_firmware_restart=False,
            supports_manual_status=True,
            artifact_format=self._config.artifact_format or "3mf",
            max_colors=self._config.max_colors,
        )

    async def get_telemetry(self) -> PrinterTelemetry:
        return PrinterTelemetry(
            state=PrinterState.STANDBY,
            is_connected=True,
        )

    async def test_connection(self) -> dict[str, Any]:
        snap_url = (self._config.webcam_snapshot_url or "").strip()
        if snap_url:
            img = await self.get_snapshot_bytes()
            if img:
                return {
                    "connected": True,
                    "state": "manual_ready",
                    "message": f"手動履約機台（{self.capabilities.artifact_format}）已就緒，外接攝影機快照測試成功。",
                }
            return {
                "connected": False,
                "state": "camera_unreachable",
                "message": "手動履約機台本身無需網路，但填寫的外接攝影機快照網址無法連線。",
            }
        return {
            "connected": True,
            "state": "manual_ready",
            "message": f"手動履約機台（{self.capabilities.artifact_format} · 最多 {self.capabilities.max_colors} 色）已就緒。",
        }

    async def get_snapshot_bytes(self) -> bytes | None:
        snap_url = (self._config.webcam_snapshot_url or "").strip()
        if not snap_url:
            return None
        try:
            headers = build_printer_auth_headers(self._config)
            async with httpx.AsyncClient(timeout=10.0, headers=headers) as client:
                resp = await client.get(snap_url)
                resp.raise_for_status()
                return resp.content
        except Exception as e:
            logger.warning(f"⚠️  手動機台 ({self.printer_id}) 外接快照取得失敗: {e}")
            return None

    def get_camera_stream_config(self) -> tuple[str, dict[str, str]] | None:
        url = (self._config.webcam_stream_url or "").strip()
        if not url:
            return None
        return url, build_printer_auth_headers(self._config)


def build_printer_driver(
    config: PrinterConfig,
    *,
    shared_moonraker: MoonrakerClient | None = None,
) -> PrinterDriver:
    """依驅動類型工廠建立具體 PrinterDriver 實例。"""
    driver_name = (config.driver or "moonraker").strip().lower()
    if driver_name == "moonraker":
        if shared_moonraker is not None:
            return MoonrakerPrinterDriver(config, client=shared_moonraker, owns_client=False)
        return MoonrakerPrinterDriver(config)
    if driver_name == "manual":
        return ManualArtifactDriver(config)
    raise ValueError(f"不支援的列印機驅動類型: {driver_name!r}")

