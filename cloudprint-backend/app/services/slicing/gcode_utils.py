"""
CloudPrint Backend — G-code 安全檢查工具
採用與 Klipper 相同的 G-code 切分規則與指令白名單，
防止惡意注入破壞性指令（如 M112 急停、M81 切斷電源、M28 覆寫檔案）或極端危險溫度。
"""

import math
import re
from pathlib import Path

# 禁止的危險指令（提供明確阻擋原因說明）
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

# 允許的 G-code 與 Klipper 巨集白名單
ALLOWED_COMMANDS = {
    "G0", "G1", "G2", "G3", "G4", "G10", "G11", "G20", "G21", "G28", "G29",
    "G90", "G91", "G92",
    "M18", "M73", "M82", "M83", "M84",
    "M104", "M105", "M106", "M107", "M109",
    "M114", "M115", "M117", "M118",
    "M140", "M190",
    "M201", "M203", "M204", "M205", "M220", "M221", "M400", "M420", "M900",
    "T0",
    "SET_VELOCITY_LIMIT",
    "SET_PRESSURE_ADVANCE",
    "SET_HEATER_TEMPERATURE",
    "EXCLUDE_OBJECT_DEFINE",
    "EXCLUDE_OBJECT_START",
    "EXCLUDE_OBJECT_END",
    "SET_GCODE_VARIABLE",
    "SET_GCODE_OFFSET",
    "BED_MESH_PROFILE",
    "BED_MESH_CALIBRATE",
    "BED_MESH_CLEAR",
    "PRINT_START",
    "PRINT_END",
    "START_PRINT",
    "END_PRINT",
    "TIMELAPSE_TAKE_FRAME",
    "HYPERLAPSE",
    "CX_PRINT_LEVELING_CALIBRATION",
    "CX_CLEAN_CALIBRATION_DATA",
}

# 溫度上限限制
MAX_EXTRUDER_TEMP = 300.0  # 噴嘴最高 300°C
MAX_BED_TEMP = 115.0       # 熱床最高 115°C

# 與 Klipper gcode.py 相同的切分規則
_ARGS_RE = re.compile(r"([A-Z_]+|[A-Z*])")


def _parse_gcode_line(raw_line: str) -> tuple[str, dict[str, str]]:
    """以 Klipper 相容規則解析單行 G-code，回傳 (指令名稱, 參數字典)。"""
    line = raw_line.split(";", 1)[0].strip().upper()
    if not line:
        return "", {}

    parts = _ARGS_RE.split(line)
    if parts[0].strip():
        return "MALFORMED_LINE", {}
    # 去掉行號前綴 (例如 N10 ...)
    if len(parts) >= 5 and parts[1] == "N":
        parts = ["", *parts[3:]]
    # 去掉行尾校驗和 (例如 *71)
    if len(parts) >= 3 and parts[-2] == "*":
        parts = parts[:-2]

    if len(parts) < 3:
        return "", {}

    cmd = parts[1] + parts[2].strip()
    # 擴充指令（例如 SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=250）
    if not (len(parts[1]) == 1 and parts[1] in ("G", "M", "T") and parts[2].strip()[:1].isdigit()):
        # 若去掉行號後還有前導空白，重組剩餘字串以空白分割
        reconstructed = "".join(parts[1:]).strip()
        word, _, rest = reconstructed.partition(" ")
        params: dict[str, str] = {}
        for token in rest.split():
            if "=" in token:
                k, v = token.split("=", 1)
                params[k.strip()] = v.strip()
        return word.strip(), params

    # 標準 G/M/T 指令，可能有緊接的參數如 M112S1 或 M104 T0 S400
    num_part = parts[2].strip()
    num_match = re.match(r"^(\d+(?:\.\d+)?)(.*)$", num_part)
    if num_match:
        cmd = f"{parts[1]}{num_match.group(1)}"

    params = {}
    for i in range(3, len(parts) - 1, 2):
        key = parts[i].strip()
        val = parts[i + 1].strip()
        params[key] = val

    return cmd, params


def _parse_temp(val_str: str) -> float | None:
    try:
        val = float(val_str)
        if not math.isfinite(val):
            return math.inf
        return val
    except (ValueError, TypeError):
        return None


def scan_gcode_safety(gcode_path: Path) -> tuple[bool, str]:
    """
    掃描 G-code 檔案內容，檢測是否包含非白名單/危險指令或超出物理限制的溫度。
    回傳 (is_safe, error_message)。
    """
    if not gcode_path.exists():
        return False, "G-code 檔案不存在"

    try:
        with open(gcode_path, "r", encoding="utf-8", errors="ignore") as f:
            for line_no, raw_line in enumerate(f, start=1):
                cmd, params = _parse_gcode_line(raw_line)
                if not cmd:
                    continue

                if cmd in _DANGEROUS_COMMANDS:
                    return (
                        False,
                        f"第 {line_no} 行包含受禁止的危險指令 '{cmd}': {_DANGEROUS_COMMANDS[cmd]}",
                    )

                if cmd not in ALLOWED_COMMANDS:
                    return (
                        False,
                        f"第 {line_no} 行包含未授權的指令 '{cmd}'",
                    )

                # 檢查噴嘴目標溫度 (M104 / M109，包含 S 與 R 參數，以及帶 T0 等附加參數的情況)
                if cmd in ("M104", "M109"):
                    for key in ("S", "R"):
                        if key in params:
                            temp = _parse_temp(params[key])
                            if temp is None or temp > MAX_EXTRUDER_TEMP:
                                return (
                                    False,
                                    f"第 {line_no} 行噴嘴溫度 {params[key]}°C 超過安全上限 ({MAX_EXTRUDER_TEMP}°C)",
                                )

                # 檢查熱床目標溫度 (M140 / M190，包含 S 與 R 參數)
                elif cmd in ("M140", "M190"):
                    for key in ("S", "R"):
                        if key in params:
                            temp = _parse_temp(params[key])
                            if temp is None or temp > MAX_BED_TEMP:
                                return (
                                    False,
                                    f"第 {line_no} 行熱床溫度 {params[key]}°C 超過安全上限 ({MAX_BED_TEMP}°C)",
                                )

                # 檢查 Klipper SET_HEATER_TEMPERATURE 指令（區分熱床與噴嘴）
                elif cmd == "SET_HEATER_TEMPERATURE":
                    target_str = params.get("TARGET")
                    if target_str is not None:
                        temp = _parse_temp(target_str)
                        heater = params.get("HEATER", "EXTRUDER").upper()
                        is_bed = "BED" in heater
                        limit = MAX_BED_TEMP if is_bed else MAX_EXTRUDER_TEMP
                        label = "熱床" if is_bed else "噴嘴"
                        if temp is None or temp > limit:
                            return (
                                False,
                                f"第 {line_no} 行 SET_HEATER_TEMPERATURE {label}溫度 {target_str}°C 超過安全上限 ({limit}°C)",
                            )

                # 檢查起始巨集可能攜帶的溫度參數
                elif cmd in ("PRINT_START", "START_PRINT"):
                    for k in ("EXTRUDER", "EXTRUDER_TEMP", "HOTEND", "HOTEND_TEMP"):
                        if k in params:
                            temp = _parse_temp(params[k])
                            if temp is None or temp > MAX_EXTRUDER_TEMP:
                                return (
                                    False,
                                    f"第 {line_no} 行 {cmd} 噴嘴溫度 {params[k]}°C 超過安全上限 ({MAX_EXTRUDER_TEMP}°C)",
                                )
                    for k in ("BED", "BED_TEMP"):
                        if k in params:
                            temp = _parse_temp(params[k])
                            if temp is None or temp > MAX_BED_TEMP:
                                return (
                                    False,
                                    f"第 {line_no} 行 {cmd} 熱床溫度 {params[k]}°C 超過安全上限 ({MAX_BED_TEMP}°C)",
                                )

        return True, ""
    except Exception as e:
        return False, f"掃描 G-code 檔案時發生錯誤: {e}"
