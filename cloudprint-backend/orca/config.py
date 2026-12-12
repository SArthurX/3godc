"""
OrcaSlicer Microservice Configuration & Strength Presets
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import re

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)-7s | %(message)s")
logger = logging.getLogger("orca-service")

JOB_ID_RE = re.compile(r"^[0-9a-f]{12}$")
PROFILE_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")

MAX_SLICE_UPLOAD_BYTES = 50 * 1024 * 1024  # 50MB
MAX_SLICE_FILES = 20
MAX_UNCOMPRESSED_3MF_SIZE = 100 * 1024 * 1024  # 100MB
MAX_PROFILE_UPLOAD_BYTES = 25 * 1024 * 1024  # 25MB
MAX_PROFILE_UNCOMPRESSED_BYTES = 64 * 1024 * 1024  # 64MB
MAX_PROJECT_CONFIG_BYTES = 2 * 1024 * 1024  # 2MB
MAX_PROFILE_ZIP_ENTRIES = 500
SLICE_TIMEOUT_SEC = 180.0

# 受控強度預設檔白名單（僅允許安全覆寫外牆層數與稀疏填充密度，絕不接受任意 JSON 注入）
STRENGTH_PRESETS: dict[str, dict[str, str]] = {
    "standard": {},  # 日常擺飾：沿用 3MF 設定檔預設值
    "durable": {"wall_loops": "3", "sparse_infill_density": "25%"},  # 加強耐用
    "strong": {"wall_loops": "4", "sparse_infill_density": "40%"},  # 高強度結構
}


@dataclass
class OrcaConfig:
    custom_profiles_dir: Path
    synced_profiles_dir: Path
    active_profile: str
    orca_bin: str
    jobs_dir: Path
    api_key: str
    max_concurrent_slices: int
    enable_docs: bool

    @property
    def custom_active_config_file(self) -> Path:
        return self.custom_profiles_dir / "active.json"

    @property
    def synced_active_config_file(self) -> Path:
        return self.synced_profiles_dir / "active.json"

    @classmethod
    def from_env(cls) -> OrcaConfig:
        jobs_dir = Path(os.getenv("JOBS_DIR", "/tmp/orca_jobs"))
        jobs_dir.mkdir(parents=True, exist_ok=True)
        return cls(
            custom_profiles_dir=Path(os.getenv("ORCA_CUSTOM_PROFILES_DIR", "/app/data/profiles")),
            synced_profiles_dir=Path(os.getenv("ORCA_SYNCED_PROFILES_DIR", "/app/synced_profiles")),
            active_profile=os.getenv("ORCA_ACTIVE_PROFILE", "").strip(),
            orca_bin=os.getenv("ORCA_BIN", "/usr/local/bin/orca-slicer"),
            jobs_dir=jobs_dir,
            api_key=os.getenv("ORCA_API_KEY", "").strip(),
            max_concurrent_slices=max(1, int(os.getenv("MAX_CONCURRENT_SLICES", "1"))),
            enable_docs=os.getenv("ENABLE_DOCS", "").lower() == "true",
        )


config = OrcaConfig.from_env()


def normalize_strength(strength: str | None) -> str:
    key = (strength or "standard").strip().lower()
    return key if key in STRENGTH_PRESETS else "standard"


def apply_strength_overrides(cli_settings_json: bytes, strength: str) -> bytes:
    overrides = STRENGTH_PRESETS.get(normalize_strength(strength))
    if not overrides:
        return cli_settings_json
    cfg = json.loads(cli_settings_json.decode("utf-8"))
    cfg.update(overrides)
    return json.dumps(cfg, ensure_ascii=False).encode("utf-8")
