"""
CloudPrint Backend — 列印機驅動抽象層 (PrinterDriver / PrinterCapabilities / PrinterConfig)

設計原則：
1. 每台實體或人工履約列印機皆為系統一等公民（以 printer_id 識別），透過 Capabilities 宣告能力，
   取代散落各處的 `if not is_klipper` 負向特例判斷。
2. 機台 IP / Webcam URL 等非機密連線參數集中存於 `data/runtime_config.json`，可於管理後台動態 CRUD，
   降低 `.env` 臃腫程度；個別機台憑證支援共用 `.env` 或本機唯寫遮罩儲存（API 永不回傳明文）。
3. 內建 SSRF URL 安全防護：僅允許 http/https，阻擋雲端 Metadata (169.254.0.0/16)、link-local、
   未指定位址與內嵌帳密，同時正常支援內網 LAN / Tailscale / 樹莓派本機與 Cloudflare Tunnel HTTPS。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
import ipaddress
from pathlib import Path
import re
from typing import Any
from urllib.parse import urlparse

from app.services.printer.moonraker import PrinterTelemetry

PRINTER_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,31}$")
VALID_PRINTER_DRIVERS = ("moonraker", "bambu_bridge", "manual")
VALID_ARTIFACT_FORMATS = ("gcode", "3mf")

# 雲端 Metadata / 非法連線目標主機名稱黑名單（防 SSRF 探測 OCI/AWS/GCP Metadata）
_BLOCKED_HOSTNAMES = frozenset({
    "metadata.google.internal",
    "metadata.goog",
    "metadata",
    "instance-data",
    "169.254.169.254",
})

# driver_options 中屬敏感機密之鍵名（寫入時保留/覆寫，輸出 API 一律遮罩）
SENSITIVE_DRIVER_OPTION_KEYS = frozenset({"access_code", "password", "token", "secret", "api_key"})


def sanitize_printer_id(raw: str) -> str:
    """驗證並正規化機台唯一代號（僅允許小寫英數、底線、連字號，2~32 碼）。"""
    clean = str(raw or "").strip().lower()
    if not PRINTER_ID_RE.fullmatch(clean):
        raise ValueError(
            f"無效的機台代號: {raw!r}（須為 2~32 碼小寫英數字開頭，僅允許小寫英數、底線與連字號）"
        )
    return clean


def validate_printer_url(raw_url: str | None, *, field_label: str = "URL", allow_empty: bool = True) -> str:
    """
    驗證管理員於後台輸入之列印機／攝影機網址，防範 SSRF 與非法協定注入。

    允許：
    - 區域網路 IP（192.168.x.x / 10.x.x.x / 172.16-31.x.x / Tailscale 100.64.x.x）
    - 本機樹莓派直連（127.0.0.1 / localhost，適用於 backend 與 Moonraker 同機部署）
    - Cloudflare Tunnel 或內部 DNS 之 http(s):// 網域

    阻擋：
    - 非 http/https 協定（file://, gopher://, ftp:// 等）
    - URL 內嵌帳密（user:pass@host）與控制字元
    - 雲端 Metadata / Link-Local 位址（169.254.0.0/16, fe80::/10, fd00:ec2::254）與 0.0.0.0 / ::
    """
    clean = str(raw_url or "").strip()
    if not clean:
        if allow_empty:
            return ""
        raise ValueError(f"{field_label} 不可為空")

    if any(ord(ch) < 32 or ch.isspace() for ch in clean):
        raise ValueError(f"{field_label} 包含非法空白或控制字元")

    if len(clean) > 512:
        raise ValueError(f"{field_label} 長度不可超過 512 字元")

    parsed = urlparse(clean)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise ValueError(f"{field_label} 僅支援 http:// 或 https:// 協定")

    if parsed.username or parsed.password:
        raise ValueError(f"{field_label} 不可在網址中內嵌帳號或密碼，請改用認證欄位設定")

    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        raise ValueError(f"{field_label} 缺少有效的主機位址或網域")

    if hostname in _BLOCKED_HOSTNAMES:
        raise ValueError(f"{field_label} 目標位址 ({hostname}) 基於安全考量禁止存取")

    # 檢驗 IP 字面值（阻擋 Link-Local / Cloud Metadata / 未指定位址 / Multicast）
    try:
        ip_obj = ipaddress.ip_address(hostname)
    except ValueError:
        ip_obj = None

    if ip_obj is not None:
        if ip_obj.is_link_local or ip_obj.is_unspecified or ip_obj.is_multicast:
            raise ValueError(f"{field_label} 目標 IP ({hostname}) 屬受限網路區段（link-local/metadata），已拒絕")
        if isinstance(ip_obj, ipaddress.IPv6Address) and str(ip_obj).lower().startswith("fd00:ec2::"):
            raise ValueError(f"{field_label} 目標 IP ({hostname}) 屬雲端 Metadata 位址，已拒絕")

    return clean.rstrip("/") if field_label == "host" else clean


def _normalize_str_list(raw: Any, *, max_items: int = 32, max_len: int = 64, lower: bool = False) -> list[str]:
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        val = str(item or "").strip()
        if lower:
            val = val.lower()
        if not val or len(val) > max_len or val in seen:
            continue
        seen.add(val)
        out.append(val)
        if len(out) >= max_items:
            break
    return out


def _normalize_driver_options(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, str] = {}
    for k, v in raw.items():
        key = str(k or "").strip().lower()[:48]
        if not key or not re.fullmatch(r"[a-z0-9_-]{1,48}", key):
            continue
        val = str(v or "").strip()[:256]
        if val:
            out[key] = val
    return out


@dataclass(frozen=True)
class PrinterCapabilities:
    """列印機能力宣告（驅動層向上回報，供調度器、背景輪詢、通知服務與前端 UI 統一依據）。"""

    supports_remote_dispatch: bool = False
    supports_telemetry: bool = False
    supports_camera: bool = False
    supports_timelapse: bool = False
    supports_pause_resume: bool = False
    supports_cancel: bool = False
    supports_emergency_stop: bool = False
    supports_firmware_restart: bool = False
    supports_manual_status: bool = True
    artifact_format: str = "gcode"
    max_colors: int = 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "supports_remote_dispatch": self.supports_remote_dispatch,
            "supports_telemetry": self.supports_telemetry,
            "supports_camera": self.supports_camera,
            "supports_timelapse": self.supports_timelapse,
            "supports_pause_resume": self.supports_pause_resume,
            "supports_cancel": self.supports_cancel,
            "supports_emergency_stop": self.supports_emergency_stop,
            "supports_firmware_restart": self.supports_firmware_restart,
            "supports_manual_status": self.supports_manual_status,
            "artifact_format": self.artifact_format,
            "max_colors": self.max_colors,
        }


@dataclass
class PrinterConfig:
    """持久化於 data/runtime_config.json 的單一列印機組態。"""

    id: str
    name: str
    driver: str = "moonraker"
    enabled: bool = True
    is_default: bool = False
    artifact_format: str = "gcode"
    max_colors: int = 1
    material_label: str = ""
    profile_ids: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)

    # 連線與攝影機
    host: str = ""
    timeout_sec: float = 10.0
    webcam_stream_url: str = ""
    webcam_snapshot_url: str = ""
    camera_flip_vertical: bool = True
    camera_mirror_horizontal: bool = False
    timelapse_enabled: bool = True
    auto_dispatch_next: bool = False

    # 認證設定（寫入唯寫，API 輸出永不回傳明文）
    use_global_auth: bool = True
    api_key: str = ""
    cf_access_client_id: str = ""
    cf_access_client_secret: str = ""

    # 未來驅動擴充欄位（例如 bambu_lan 的 serial / access_code）
    driver_options: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> PrinterConfig:
        pid = sanitize_printer_id(str(raw.get("id") or ""))
        name = str(raw.get("name") or pid).strip()[:80] or pid
        driver = str(raw.get("driver") or "moonraker").strip().lower()
        if driver not in VALID_PRINTER_DRIVERS:
            raise ValueError(f"不支援的列印機驅動類型: {driver!r}（目前支援: {', '.join(VALID_PRINTER_DRIVERS)}）")

        default_fmt = "3mf" if driver == "manual" else "gcode"
        artifact_format = str(raw.get("artifact_format") or default_fmt).strip().lower()
        if artifact_format not in VALID_ARTIFACT_FORMATS:
            artifact_format = default_fmt

        try:
            max_colors = max(1, min(16, int(raw.get("max_colors", 1))))
        except (TypeError, ValueError):
            max_colors = 1

        try:
            timeout_sec = max(2.0, min(60.0, float(raw.get("timeout_sec", 10.0))))
        except (TypeError, ValueError):
            timeout_sec = 10.0

        host = validate_printer_url(raw.get("host"), field_label="host", allow_empty=True)
        webcam_stream_url = validate_printer_url(
            raw.get("webcam_stream_url"), field_label="webcam_stream_url", allow_empty=True
        )
        webcam_snapshot_url = validate_printer_url(
            raw.get("webcam_snapshot_url"), field_label="webcam_snapshot_url", allow_empty=True
        )

        return cls(
            id=pid,
            name=name,
            driver=driver,
            enabled=bool(raw.get("enabled", True)),
            is_default=bool(raw.get("is_default", False)),
            artifact_format=artifact_format,
            max_colors=max_colors,
            material_label=str(raw.get("material_label") or "").strip()[:80],
            profile_ids=_normalize_str_list(raw.get("profile_ids"), max_items=32, max_len=64, lower=False),
            tags=_normalize_str_list(raw.get("tags"), max_items=16, max_len=32, lower=True),
            host=host,
            timeout_sec=timeout_sec,
            webcam_stream_url=webcam_stream_url,
            webcam_snapshot_url=webcam_snapshot_url,
            camera_flip_vertical=bool(raw.get("camera_flip_vertical", True)),
            camera_mirror_horizontal=bool(raw.get("camera_mirror_horizontal", False)),
            timelapse_enabled=bool(raw.get("timelapse_enabled", driver in ("moonraker", "bambu_bridge"))),
            auto_dispatch_next=bool(raw.get("auto_dispatch_next", False)),
            use_global_auth=bool(raw.get("use_global_auth", True)),
            api_key=str(raw.get("api_key") or "").strip()[:256],
            cf_access_client_id=str(raw.get("cf_access_client_id") or "").strip()[:256],
            cf_access_client_secret=str(raw.get("cf_access_client_secret") or "").strip()[:256],
            driver_options=_normalize_driver_options(raw.get("driver_options")),
        )

    def to_storage_dict(self) -> dict[str, Any]:
        """序列化供本地 runtime_config.json 儲存（含機密欄位）。"""
        return {
            "id": self.id,
            "name": self.name,
            "driver": self.driver,
            "enabled": self.enabled,
            "is_default": self.is_default,
            "artifact_format": self.artifact_format,
            "max_colors": self.max_colors,
            "material_label": self.material_label,
            "profile_ids": list(self.profile_ids),
            "tags": list(self.tags),
            "host": self.host,
            "timeout_sec": self.timeout_sec,
            "webcam_stream_url": self.webcam_stream_url,
            "webcam_snapshot_url": self.webcam_snapshot_url,
            "camera_flip_vertical": self.camera_flip_vertical,
            "camera_mirror_horizontal": self.camera_mirror_horizontal,
            "timelapse_enabled": self.timelapse_enabled,
            "auto_dispatch_next": self.auto_dispatch_next,
            "use_global_auth": self.use_global_auth,
            "api_key": self.api_key,
            "cf_access_client_id": self.cf_access_client_id,
            "cf_access_client_secret": self.cf_access_client_secret,
            "driver_options": dict(self.driver_options),
        }

    def to_admin_dict(self, *, capabilities: PrinterCapabilities | None = None) -> dict[str, Any]:
        """序列化供管理後台檢視（所有機密憑證一律以布林旗標遮罩，永不回傳明文）。"""
        safe_opts = {
            k: v for k, v in self.driver_options.items() if k not in SENSITIVE_DRIVER_OPTION_KEYS
        }
        has_driver_secret = any(
            bool(self.driver_options.get(k)) for k in SENSITIVE_DRIVER_OPTION_KEYS
        )
        out: dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "driver": self.driver,
            "enabled": self.enabled,
            "is_default": self.is_default,
            "artifact_format": self.artifact_format,
            "max_colors": self.max_colors,
            "material_label": self.material_label,
            "profile_ids": list(self.profile_ids),
            "tags": list(self.tags),
            "host": self.host,
            "timeout_sec": self.timeout_sec,
            "webcam_stream_url": self.webcam_stream_url,
            "webcam_snapshot_url": self.webcam_snapshot_url,
            "camera_flip_vertical": self.camera_flip_vertical,
            "camera_mirror_horizontal": self.camera_mirror_horizontal,
            "timelapse_enabled": self.timelapse_enabled,
            "auto_dispatch_next": self.auto_dispatch_next,
            "use_global_auth": self.use_global_auth,
            "has_api_key": bool(self.api_key),
            "has_cf_access": bool(self.cf_access_client_id and self.cf_access_client_secret),
            "has_driver_secret": has_driver_secret,
            "driver_options": safe_opts,
        }
        if capabilities is not None:
            out["capabilities"] = capabilities.to_dict()
        return out

    def to_public_dict(self, *, capabilities: PrinterCapabilities | None = None) -> dict[str, Any]:
        """序列化供公開頁或訂單去識別化使用（絕不包含內網 IP、Webcam URL 或任何憑證）。"""
        out: dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "driver": self.driver,
            "artifact_format": self.artifact_format,
            "max_colors": self.max_colors,
            "material_label": self.material_label,
            "is_default": self.is_default,
        }
        if capabilities is not None:
            out["capabilities"] = capabilities.to_dict()
        return out


class PrinterDriver(ABC):
    """列印機統一驅動抽象介面（Klipper/Moonraker、手動履約、未來 Bambu LAN 皆實作此介面）。"""

    def __init__(self, config: PrinterConfig) -> None:
        self._config = config

    @property
    def config(self) -> PrinterConfig:
        return self._config

    @property
    def printer_id(self) -> str:
        return self._config.id

    @property
    def name(self) -> str:
        return self._config.name

    @property
    def driver_type(self) -> str:
        return self._config.driver

    @property
    @abstractmethod
    def capabilities(self) -> PrinterCapabilities:
        """宣告此台機台支援之操作與感測能力。"""

    @abstractmethod
    async def get_telemetry(self) -> PrinterTelemetry:
        """查詢機台即時遙測狀態。"""

    @abstractmethod
    async def test_connection(self) -> dict[str, Any]:
        """測試機台連線並回傳診斷結果（供後台設定測試按鈕使用）。"""

    async def dispatch_artifact(self, artifact_path: Path, *, order: dict[str, Any]) -> bool:
        """將切片檔案推送至機台並開始列印（不支援遠端派工之驅動回傳 False）。"""
        return False

    async def delete_remote_artifact(self, filename: str) -> bool:
        """清理機台端暫存的切片檔（無需清理者回傳 True）。"""
        return True

    async def pause_print(self) -> bool:
        return False

    async def resume_print(self) -> bool:
        return False

    async def cancel_print(self) -> bool:
        return False

    async def firmware_restart(self) -> bool:
        return False

    async def emergency_stop(self) -> bool:
        return False

    async def list_timelapse_files(self) -> list[dict[str, Any]] | None:
        """列出機台端縮時影片清單；不支援縮時攝影之機台回傳 None。"""
        return None

    async def download_timelapse(
        self,
        remote_path: str,
        dest_path: Path,
        *,
        max_bytes: int = 100 * 1024 * 1024,
    ) -> bool:
        return False

    async def delete_timelapse(self, remote_path: str) -> bool:
        return False

    async def get_snapshot_bytes(self) -> bytes | None:
        return None

    def get_camera_stream_config(self) -> tuple[str, dict[str, str]] | None:
        """若支援 MJPEG 即時攝影機串流，回傳 (stream_url, http_headers)，否則回傳 None。"""
        return None

    async def close(self) -> None:
        """釋放連線池資源。"""
        return None


def build_printer_auth_headers(config: PrinterConfig) -> dict[str, str]:
    """依機台設定決定使用 .env 全域憑證，或本機設定檔中的單機專屬憑證。"""
    from app.config import settings

    if config.use_global_auth:
        return settings.cf_access_headers
    headers: dict[str, str] = {}
    if config.cf_access_client_id and config.cf_access_client_secret:
        headers["CF-Access-Client-Id"] = config.cf_access_client_id
        headers["CF-Access-Client-Secret"] = config.cf_access_client_secret
    if config.api_key:
        headers["X-Api-Key"] = config.api_key
    return headers


