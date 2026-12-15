"""
bambu-bridge — 環境變數設定載入模組（純標準庫，低記憶體佔用）
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path


def _load_dotenv_if_present(env_path: Path | None = None) -> None:
    """輕量級 .env 載入器（不覆寫既有環境變數，避免額外依賴）。"""
    path = env_path or Path(".env")
    if not path.is_file():
        return
    try:
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            if key and key not in os.environ:
                os.environ[key] = val
    except OSError:
        pass


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


@dataclass(frozen=True)
class BridgeSettings:
    bambu_ip: str
    bambu_serial: str
    bambu_access_code: str
    bridge_api_key: str
    bridge_port: int
    bambu_mqtt_port: int
    bambu_ftp_port: int
    bambu_cam_port: int

    @property
    def is_configured(self) -> bool:
        return bool(self.bambu_ip and self.bambu_serial and self.bambu_access_code)


def load_settings() -> BridgeSettings:
    _load_dotenv_if_present()
    return BridgeSettings(
        bambu_ip=os.environ.get("BAMBU_IP", "").strip(),
        bambu_serial=os.environ.get("BAMBU_SERIAL", "").strip(),
        bambu_access_code=os.environ.get("BAMBU_ACCESS_CODE", "").strip(),
        bridge_api_key=os.environ.get("BRIDGE_API_KEY", "").strip(),
        bridge_port=_env_int("BRIDGE_PORT", 8090),
        bambu_mqtt_port=_env_int("BAMBU_MQTT_PORT", 8883),
        bambu_ftp_port=_env_int("BAMBU_FTP_PORT", 990),
        bambu_cam_port=_env_int("BAMBU_CAM_PORT", 6000),
    )


settings = load_settings()
