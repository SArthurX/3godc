"""
CloudPrint Backend — G-code 安全檢查工具
防止惡意注入破壞性指令（如 M112 急停、M81 切斷電源、M28 覆寫檔案）或極端危險溫度。
"""

import re
from pathlib import Path

# 禁止的危險指令（含標準 RepRap 與 Klipper 特有擴充巨集）
_DANGEROUS_COMMANDS = {
    "M112": "緊急強制停止 (Emergency Stop)",
    "M81": "切斷機台主電源 (Power Off)",
    "M28": "開始寫入/覆寫 SD 卡檔案 (Begin Write to SD)",
    "M29": "停止寫入 SD 卡檔案",
    "M30": "刪除 SD 卡檔案 (Delete SD File)",
    "M999": "重啟/重置韌體 (Restart / Firmware Reset)",
    "FIRMWARE_RESTART": "Klipper 韌體強制重置",
    "RESTART": "Klipper 服務強制重啟",
    "SAVE_CONFIG": "Klipper 寫入覆寫主機設定檔",
    "SHUTDOWN": "主機關機指令",
    "RUN_SHELL_COMMAND": "Klipper 擴充 Shell 執行指令",
}

# 溫度上限限制
MAX_EXTRUDER_TEMP = 300.0  # 噴嘴最高 300°C
MAX_BED_TEMP = 115.0       # 熱床最高 115°C

_M104_RE = re.compile(r"(?:^|[ \t])M10[49][ \t]*S([0-9.]+)", re.IGNORECASE)
_M140_RE = re.compile(r"(?:^|[ \t])M1[49]0[ \t]*S([0-9.]+)", re.IGNORECASE)
_SET_HEATER_RE = re.compile(r"(?:^|[ \t])SET_HEATER_TEMPERATURE[ \t]+[^;]*TARGET=([0-9.]+)", re.IGNORECASE)


def scan_gcode_safety(gcode_path: Path) -> tuple[bool, str]:
    """
    掃描 G-code 檔案內容，檢測是否包含危險指令或超出物理限制的溫度。
    回傳 (is_safe, error_message)。
    """
    if not gcode_path.exists():
        return False, "G-code 檔案不存在"

    try:
        with open(gcode_path, "r", encoding="utf-8", errors="ignore") as f:
            for line_no, raw_line in enumerate(f, start=1):
                # 移除註解與首尾空白
                line = raw_line.split(";", 1)[0].strip()
                if not line:
                    continue

                # 移除行號前綴 (如 N10 M112) 與行尾校驗和 (如 *71)
                line_clean = re.sub(r"^\s*N\d+\s*", "", line, flags=re.IGNORECASE)
                line_clean = re.sub(r"\*\d+\s*$", "", line_clean).strip()
                if not line_clean:
                    continue

                # 檢查指令代碼（比對該行所有指令語彙，杜絕前綴或組合繞過）
                parts = line_clean.split()
                for token in parts:
                    tok_cmd = token.upper()
                    if tok_cmd in _DANGEROUS_COMMANDS:
                        return False, f"第 {line_no} 行包含受禁止的危險指令 '{tok_cmd}': {_DANGEROUS_COMMANDS[tok_cmd]}"

                # 檢查噴嘴目標溫度 (M104 / M109，相容無空白格式如 M104S400)
                m_nozzle = _M104_RE.search(line_clean)
                if m_nozzle:
                    temp = float(m_nozzle.group(1))
                    if temp > MAX_EXTRUDER_TEMP:
                        return False, f"第 {line_no} 行噴嘴溫度 {temp}°C 超過安全上限 ({MAX_EXTRUDER_TEMP}°C)"

                # 檢查熱床目標溫度 (M140 / M190，相容無空白格式如 M190S200)
                m_bed = _M140_RE.search(line_clean)
                if m_bed:
                    temp = float(m_bed.group(1))
                    if temp > MAX_BED_TEMP:
                        return False, f"第 {line_no} 行熱床溫度 {temp}°C 超過安全上限 ({MAX_BED_TEMP}°C)"

                # 檢查 Klipper 特有 SET_HEATER_TEMPERATURE 指令
                m_klipper_heater = _SET_HEATER_RE.search(line_clean)
                if m_klipper_heater:
                    temp = float(m_klipper_heater.group(1))
                    if temp > MAX_EXTRUDER_TEMP:
                        return False, f"第 {line_no} 行 SET_HEATER_TEMPERATURE 溫度 {temp}°C 超過安全上限 ({MAX_EXTRUDER_TEMP}°C)"

        return True, ""
    except Exception as e:
        return False, f"掃描 G-code 檔案時發生錯誤: {e}"
