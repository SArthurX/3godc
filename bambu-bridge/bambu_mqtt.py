"""
bambu-bridge — Bambu Lab LAN Mode MQTT 遙測與控制客戶端

連線協議：
- MQTTS (TLS 8883, 自簽憑證 ssl.CERT_NONE)
- 帳號：bblp / 密碼：BAMBU_ACCESS_CODE
- 訂閱：device/{serial}/report
- 發布：device/{serial}/request
"""

from __future__ import annotations

import json
import logging
import ssl
import threading
import time
from typing import Any

import paho.mqtt.client as mqtt

logger = logging.getLogger("bambu_bridge.mqtt")


# Bambu Lab `stg_cur` 預備／加熱／校準階段代碼（0 = 正式列印中；-1 / 255 = 閒置無階段）
BAMBU_PREP_STAGES = frozenset({
    1,   # Auto bed leveling (自動調平)
    2,   # Heatbed preheating (熱床預熱)
    3,   # Sweeping XY mech mode (振動校準)
    4,   # Changing filament (切換耗材)
    7,   # Heating hotend (噴嘴加熱)
    8,   # Calibrating extrusion (流量校準)
    9,   # Scanning bed surface (掃描熱床)
    11,  # Identifying build plate (辨識列印板)
    12,  # Calibrating Micro Lidar
    13,  # Homing toolhead (機頭歸位)
    14,  # Cleaning nozzle tip (清潔噴嘴)
    15,  # Checking extruder temperature (檢查噴嘴溫度)
    18,  # Calibrating Micro Lidar
    19,  # Calibrating extrusion flow (流量校準)
    22,  # Filament unloading (退料中)
    24,  # Filament loading (進料中)
    25,  # Calibrating motor noise (馬達降噪校準)
    29,  # Cooling chamber (降溫中)
    31,  # Motor noise showoff
})


# Bambu Lab 使用者主動取消任務時的常見 print_error 低 16 位代碼
# （例如 0x03008001 / 0x05008001 / 0x0300400C / 0x0500400C；部分韌體取消時則維持 0）
_BAMBU_USER_CANCEL_ERROR_LOW16 = frozenset({0x8001, 0x400C})


def is_bambu_user_cancel_error(print_error: int) -> bool:
    """判斷 Bambu `print_error` 是否屬於正常使用者取消（而非硬體故障）。"""
    if print_error == 0:
        return True
    return (print_error & 0xFFFF) in _BAMBU_USER_CANCEL_ERROR_LOW16


def map_gcode_state(
    raw_state: str,
    *,
    mc_percent: int = 0,
    stg_cur: int = -1,
    print_error: int = 0,
    cancelled_by_user: bool = False,
) -> str:
    """將 Bambu `gcode_state` 映射至 CloudPrint 統一列印機狀態機。"""
    st = (raw_state or "").strip().upper()
    if st == "RUNNING":
        return "printing"
    if st == "PAUSE":
        return "paused"
    if st == "FINISH":
        return "complete"
    if st == "FAILED":
        # Bambu 韌體無 CANCELLED 狀態，使用者下發 stop（溫和終止／急停）或於機身取消時皆會落入 FAILED，
        # 並停在 FAILED 直到手動按確認或下發下一筆 project_file；若屬使用者取消則映射為 cancelled，
        # 避免卡死在 error 導致無法調度下一筆訂單，同時保留真正非零硬體故障的 error 保護。
        if cancelled_by_user or is_bambu_user_cancel_error(print_error):
            return "cancelled"
        return "error"
    if st == "PREPARE":
        # Bambu 韌體以 stg_cur=-1 / 255 表示閒置無階段；僅在進入有效準備階段 (0 < stg_cur < 255)
        # 或已有進度時回報 printing（機台忙碌，防止重複派工與背景誤判），預熱與正式開印另由 is_preparing 區分。
        if mc_percent > 0 or (0 < stg_cur < 255):
            return "printing"
        return "standby"
    if st == "IDLE":
        return "standby"
    return "unknown"


def is_bambu_preparing(
    raw_state: str,
    *,
    stg_cur: int = -1,
    layer_num: int = 0,
    total_layer_num: int = 0,
    mc_percent: int = 0,
    nozzle_temp: float = 0.0,
    nozzle_target: float = 0.0,
    bed_temp: float = 0.0,
    bed_target: float = 0.0,
) -> bool:
    """判斷 Bambu 機台是否仍在開印前準備／歸位／預熱／調平階段（尚未正式開始列印第一層）。"""
    st = (raw_state or "").strip().upper()
    if st == "PREPARE":
        return True
    if st != "RUNNING":
        return False

    # 已進入第 1 層以上即視為正式列印中（不因中途微幅溫差或換料倒退回加熱階段）
    if layer_num >= 1:
        return False

    # 尚未開始第 1 層 (layer_num == 0)
    if stg_cur in BAMBU_PREP_STAGES:
        return True
    if stg_cur == 255 and mc_percent < 5:
        return True
    if total_layer_num > 0:
        return True
    if nozzle_target > 0 and nozzle_temp < nozzle_target - 5.0:
        return True
    if bed_target > 0 and bed_temp < bed_target - 3.0:
        return True
    if nozzle_target <= 0 and bed_target <= 0 and mc_percent < 5:
        return True
    return False


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _safe_int(val: Any, default: int = 0) -> int:
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return default


def _normalize_hex_color(raw: Any) -> str:
    """將 Bambu 8 碼 RGBA（如 E0B8CDFF）或 6 碼 RGB 轉為標準 #RRGGBB；無效回傳空字串。"""
    s = str(raw or "").strip().lstrip("#").upper()
    if len(s) == 8:
        s = s[:6]
    if len(s) == 6 and all(ch in "0123456789ABCDEF" for ch in s):
        return f"#{s}"
    return ""


def parse_ams_trays(raw_print: dict[str, Any]) -> tuple[list[dict[str, Any]], int | None]:
    """從 Bambu MQTT `print.ams` 區塊解析各 AMS / AMS Lite 槽位耗材與目前進料槽。"""
    ams_root = raw_print.get("ams")
    if not isinstance(ams_root, dict):
        return [], None

    raw_tray_now = ams_root.get("tray_now")
    tray_now: int | None = None
    if raw_tray_now is not None and str(raw_tray_now).strip() != "":
        parsed_now = _safe_int(raw_tray_now, -1)
        if 0 <= parsed_now <= 15 or parsed_now == 254:
            tray_now = parsed_now

    ams_units = ams_root.get("ams")
    if not isinstance(ams_units, list):
        return [], tray_now

    trays: list[dict[str, Any]] = []
    for unit_idx, unit in enumerate(ams_units):
        if not isinstance(unit, dict):
            continue
        ams_id = _safe_int(unit.get("id"), unit_idx)
        raw_trays = unit.get("tray")
        if not isinstance(raw_trays, list):
            continue
        unit_prefix = chr(65 + ams_id) if 0 <= ams_id < 26 else f"M{ams_id}"
        for tray_idx, tray in enumerate(raw_trays):
            if not isinstance(tray, dict):
                continue
            tray_id = _safe_int(tray.get("id"), tray_idx)
            slot = ams_id * 4 + tray_id
            material = str(tray.get("tray_type") or "").strip()
            sub_brand = str(tray.get("tray_sub_brands") or "").strip()
            color = _normalize_hex_color(tray.get("tray_color"))
            raw_remain = tray.get("remain")
            remain: int | None = None
            if raw_remain is not None and str(raw_remain).strip() != "":
                r_val = _safe_int(raw_remain, -1)
                if 0 <= r_val <= 100:
                    remain = r_val

            trays.append(
                {
                    "slot": slot,
                    "ams_id": ams_id,
                    "tray_id": tray_id,
                    "label": f"{unit_prefix}{tray_id + 1}",
                    "material": material,
                    "sub_brand": sub_brand,
                    "color": color,
                    "empty": not bool(material),
                    "active": tray_now == slot,
                    "remain": remain,
                }
            )

    trays.sort(key=lambda item: item["slot"])
    return trays, tray_now


class BambuMQTTClient:
    """線程安全之 Bambu Lab LAN MQTT 客戶端，維護即時增量合併後的遙測狀態。"""

    def __init__(
        self,
        *,
        host: str,
        serial: str,
        access_code: str,
        port: int = 8883,
    ) -> None:
        self._host = host.strip()
        self._serial = serial.strip()
        self._access_code = access_code.strip()
        self._port = int(port)

        self._lock = threading.Lock()
        self._seq = 1
        self._connected = False
        self._last_report_ts: float = 0.0
        self._print_started_ts: float | None = None
        self._last_mapped_state: str = "unknown"
        self._last_error: str = ""
        self._cancelled_by_user: bool = False
        self._raw_print: dict[str, Any] = {}
        self._client: mqtt.Client | None = None

    @property
    def report_topic(self) -> str:
        return f"device/{self._serial}/report"

    @property
    def request_topic(self) -> str:
        return f"device/{self._serial}/request"

    @property
    def is_connected(self) -> bool:
        with self._lock:
            return self._connected

    def _next_seq(self) -> str:
        with self._lock:
            seq = self._seq
            self._seq += 1
            return str(seq)

    def _build_client(self) -> mqtt.Client:
        client_id = f"cloudprint-bridge-{self._serial[-6:] if self._serial else 'anon'}"
        # 相容 paho-mqtt >= 2.0 (CallbackAPIVersion.VERSION2) 與舊版 fallback
        if hasattr(mqtt, "CallbackAPIVersion"):
            try:
                client = mqtt.Client(
                    callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
                    client_id=client_id,
                    protocol=mqtt.MQTTv311,
                )
                client.on_connect = self._on_connect_v2
                client.on_disconnect = self._on_disconnect_v2
                client.on_message = self._on_message
                return client
            except Exception:
                client = mqtt.Client(
                    callback_api_version=mqtt.CallbackAPIVersion.VERSION1,
                    client_id=client_id,
                    protocol=mqtt.MQTTv311,
                )
                client.on_connect = self._on_connect_v1
                client.on_disconnect = self._on_disconnect_v1
                client.on_message = self._on_message
                return client

        client = mqtt.Client(client_id=client_id, protocol=mqtt.MQTTv311)
        client.on_connect = self._on_connect_v1
        client.on_disconnect = self._on_disconnect_v1
        client.on_message = self._on_message
        return client

    def start(self) -> None:
        if not (self._host and self._serial and self._access_code):
            logger.warning("Bambu MQTT 未設定完整參數 (BAMBU_IP/BAMBU_SERIAL/BAMBU_ACCESS_CODE)，略過連線")
            return

        client = self._build_client()
        client.username_pw_set("bblp", self._access_code)

        ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ssl_ctx.check_hostname = False
        ssl_ctx.verify_mode = ssl.CERT_NONE
        client.tls_set_context(ssl_ctx)
        client.reconnect_delay_set(min_delay=2, max_delay=30)

        self._client = client
        try:
            client.connect_async(self._host, self._port, keepalive=30)
            client.loop_start()
            logger.info("Bambu MQTT 背景連線已啟動 (%s:%d, serial=%s)", self._host, self._port, self._serial)
        except Exception as exc:
            with self._lock:
                self._connected = False
                self._last_error = f"MQTT 啟動失敗: {exc}"
            logger.error("Bambu MQTT 啟動失敗: %s", exc)

    def stop(self) -> None:
        client = self._client
        self._client = None
        if client is not None:
            try:
                client.loop_stop()
                client.disconnect()
            except Exception:
                pass
        with self._lock:
            self._connected = False

    def _handle_connected(self, rc_ok: bool, rc_desc: Any) -> None:
        if rc_ok:
            with self._lock:
                self._connected = True
                self._last_error = ""
            logger.info("已連線至 Bambu MQTT (%s:%d)", self._host, self._port)
            if self._client is not None:
                self._client.subscribe(self.report_topic, qos=0)
            self.request_pushall()
        else:
            with self._lock:
                self._connected = False
                self._last_error = f"MQTT 連線遭拒 ({rc_desc})"
            logger.warning("Bambu MQTT 連線失敗: %s", rc_desc)

    def _on_connect_v2(self, client: Any, userdata: Any, flags: Any, reason_code: Any, properties: Any = None) -> None:
        is_ok = getattr(reason_code, "is_failure", None) is False or str(reason_code) in ("0", "Success")
        self._handle_connected(is_ok, reason_code)

    def _on_connect_v1(self, client: Any, userdata: Any, flags: Any, rc: int) -> None:
        self._handle_connected(rc == 0, rc)

    def _on_disconnect_v2(
        self, client: Any, userdata: Any, disconnect_flags: Any, reason_code: Any, properties: Any = None
    ) -> None:
        with self._lock:
            self._connected = False
        logger.warning("Bambu MQTT 已斷線 (reason=%s)，將自動重連", reason_code)

    def _on_disconnect_v1(self, client: Any, userdata: Any, rc: int) -> None:
        with self._lock:
            self._connected = False
        logger.warning("Bambu MQTT 已斷線 (rc=%s)，將自動重連", rc)

    def _on_message(self, client: Any, userdata: Any, msg: Any) -> None:
        try:
            payload = json.loads(msg.payload.decode("utf-8", errors="replace"))
        except Exception:
            return
        if not isinstance(payload, dict):
            return
        self.apply_report_payload(payload)

    def apply_report_payload(self, payload: dict[str, Any]) -> None:
        """合併來自 Bambu `device/{serial}/report` 的增量 JSON 負載。"""
        print_block = payload.get("print")
        if not isinstance(print_block, dict):
            return
        now = time.time()
        with self._lock:
            # 當機台從非列印狀態進入新任務的 PREPARE 時，先重置上一筆任務殘留的層數／進度／階段，
            # 避免增量封包尚未送出 layer_num=0 / mc_percent=0 前被舊數值誤判為已正式開印。
            incoming_state = str(print_block.get("gcode_state") or "").strip().upper()
            prev_state = str(self._raw_print.get("gcode_state") or "").strip().upper()
            if incoming_state == "PREPARE" and prev_state not in ("PREPARE", "RUNNING", "PAUSE"):
                self._raw_print["mc_percent"] = 0
                self._raw_print["layer_num"] = 0
                self._raw_print["total_layer_num"] = 0
                self._raw_print["stg_cur"] = -1

            # 進入閒置、完工，或從終態啟動新一輪任務時清除使用者取消標記（避免 stop 指令後尚在路上的 RUNNING 封包過早洗掉標記）
            if incoming_state in ("IDLE", "FINISH") or (
                incoming_state in ("PREPARE", "RUNNING") and prev_state in ("FAILED", "FINISH", "IDLE", "")
            ):
                self._cancelled_by_user = False

            # 僅針對非空狀態更新進行欄位合併（保留未被本封包覆蓋的既數值；ams 採巢狀合併避免局部封包洗掉槽位列表）
            for key, value in print_block.items():
                if value is None:
                    continue
                if key == "ams" and isinstance(value, dict) and isinstance(self._raw_print.get("ams"), dict):
                    merged_ams = dict(self._raw_print["ams"])
                    for ak, av in value.items():
                        if av is not None:
                            merged_ams[ak] = av
                    self._raw_print["ams"] = merged_ams
                else:
                    self._raw_print[key] = value
            self._last_report_ts = now

            mc_pct = _safe_int(self._raw_print.get("mc_percent"), 0)
            raw_stg = self._raw_print.get("stg_cur")
            stg_cur = _safe_int(raw_stg, -1) if raw_stg is not None else -1
            print_error = _safe_int(self._raw_print.get("print_error"), 0)
            mapped = map_gcode_state(
                str(self._raw_print.get("gcode_state") or ""),
                mc_percent=mc_pct,
                stg_cur=stg_cur,
                print_error=print_error,
                cancelled_by_user=self._cancelled_by_user,
            )
            if mapped == "printing" and self._last_mapped_state != "printing":
                self._print_started_ts = now
            elif mapped in ("standby", "complete", "cancelled", "error", "unknown"):
                self._print_started_ts = None
            self._last_mapped_state = mapped

    def get_telemetry(self) -> dict[str, Any]:
        """回傳標準化、線程安全的遙測字典。"""
        with self._lock:
            raw = dict(self._raw_print)
            connected = self._connected
            last_report_ts = self._last_report_ts
            started_ts = self._print_started_ts
            last_error = self._last_error
            cancelled_by_user = self._cancelled_by_user

        mc_percent = max(0, min(100, _safe_int(raw.get("mc_percent"), 0)))
        raw_stg = raw.get("stg_cur")
        stg_cur = _safe_int(raw_stg, -1) if raw_stg is not None else -1
        raw_gcode_state = str(raw.get("gcode_state") or "")
        print_error = _safe_int(raw.get("print_error"), 0)
        state = map_gcode_state(
            raw_gcode_state,
            mc_percent=mc_percent,
            stg_cur=stg_cur,
            print_error=print_error,
            cancelled_by_user=cancelled_by_user,
        )

        nozzle_temper = round(_safe_float(raw.get("nozzle_temper"), 0.0), 1)
        nozzle_target = round(_safe_float(raw.get("nozzle_target_temper"), 0.0), 1)
        bed_temper = round(_safe_float(raw.get("bed_temper"), 0.0), 1)
        bed_target = round(_safe_float(raw.get("bed_target_temper"), 0.0), 1)

        remaining_min = max(0, _safe_int(raw.get("mc_remaining_time"), 0))
        remaining_sec = remaining_min * 60

        subtask_name = str(raw.get("subtask_name") or "").strip()
        gcode_file = str(raw.get("gcode_file") or "").strip()
        filename = subtask_name or gcode_file

        layer_num = max(0, _safe_int(raw.get("layer_num"), 0))
        total_layer_num = max(0, _safe_int(raw.get("total_layer_num"), 0))
        is_preparing = (state == "printing") and is_bambu_preparing(
            raw_gcode_state,
            stg_cur=stg_cur,
            layer_num=layer_num,
            total_layer_num=total_layer_num,
            mc_percent=mc_percent,
            nozzle_temp=nozzle_temper,
            nozzle_target=nozzle_target,
            bed_temp=bed_temper,
            bed_target=bed_target,
        )

        print_duration_sec = 0
        if started_ts is not None and state in ("printing", "paused"):
            print_duration_sec = max(0, int(time.time() - started_ts))

        error_message = last_error
        if not error_message and print_error != 0 and state != "cancelled":
            error_message = f"Bambu print_error: 0x{print_error:08X}"

        ams_trays, ams_tray_now = parse_ams_trays(raw)

        return {
            "is_connected": connected,
            "state": state,
            "gcode_state": raw_gcode_state,
            "stg_cur": stg_cur,
            "is_preparing": is_preparing,
            "nozzle_temp": nozzle_temper,
            "nozzle_target": nozzle_target,
            "nozzle_temper": nozzle_temper,
            "nozzle_target_temper": nozzle_target,
            "bed_temp": bed_temper,
            "bed_target": bed_target,
            "bed_temper": bed_temper,
            "bed_target_temper": bed_target,
            "progress": mc_percent,
            "mc_percent": mc_percent,
            "filename": filename,
            "subtask_name": subtask_name,
            "gcode_file": gcode_file,
            "mc_remaining_time": remaining_min,
            "remaining_time_sec": remaining_sec,
            "print_duration_sec": print_duration_sec,
            "layer_num": layer_num,
            "total_layer_num": total_layer_num,
            "print_error": print_error,
            "error_message": error_message,
            "ams_trays": ams_trays,
            "ams_tray_now": ams_tray_now,
            "last_report_ts": last_report_ts,
        }

    def _publish(self, payload: dict[str, Any]) -> bool:
        client = self._client
        if client is None or not self.is_connected:
            logger.warning("Bambu MQTT 未連線，無法發送指令: %s", list(payload.keys()))
            return False
        raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
        info = client.publish(self.request_topic, raw, qos=0)
        ok = info.rc == mqtt.MQTT_ERR_SUCCESS
        if not ok:
            logger.error("Bambu MQTT 發布失敗 (rc=%s)", info.rc)
        return ok

    def request_pushall(self) -> bool:
        """要求印表機立即回報完整狀態（連線初期或手動刷新用）。"""
        return self._publish(
            {
                "pushing": {
                    "sequence_id": self._next_seq(),
                    "command": "pushall",
                    "version": 1,
                    "push_target": 1,
                }
            }
        )

    def start_print(
        self,
        remote_filename: str,
        subtask_name: str,
        *,
        use_ams: bool = False,
        ams_mapping: list[int] | None = None,
        bed_leveling: bool = False,
        flow_cali: bool = False,
        timelapse: bool = True,
        md5: str = "",
        plate_param: str = "Metadata/plate_1.gcode",
    ) -> bool:
        """發送 `project_file` 指令啟動 SD 卡上的 `.gcode.3mf` 列印任務。"""
        clean_file = remote_filename.lstrip("/")
        clean_subtask = (subtask_name or clean_file).strip()[:120]
        print_cmd: dict[str, Any] = {
            "sequence_id": self._next_seq(),
            "command": "project_file",
            "param": plate_param,
            "project_id": "0",
            "profile_id": "0",
            "task_id": "0",
            "subtask_id": "0",
            "subtask_name": clean_subtask,
            "file": "",
            "url": f"ftp:///{clean_file}",
            "md5": (md5 or "").strip().lower(),
            "timelapse": bool(timelapse),
            "bed_type": "auto",
            "bed_leveling": bool(bed_leveling),
            "bed_levelling": bool(bed_leveling),
            "flow_cali": bool(flow_cali),
            "vibration_cali": False,
            "layer_inspect": False,
            "use_ams": bool(use_ams),
        }
        if use_ams:
            cleaned_mapping = [
                int(x) for x in (ams_mapping if ams_mapping is not None else [0])
                if isinstance(x, (int, float)) and -1 <= int(x) <= 15
            ]
            print_cmd["ams_mapping"] = cleaned_mapping or [0]
        payload = {"print": print_cmd}
        ok = self._publish(payload)
        if ok:
            # 立即清除上一筆任務殘留的 FINISH / FAILED 終態，避免剛開印前幾秒 /telemetry 回傳舊完工狀態
            with self._lock:
                self._cancelled_by_user = False
                prev_st = str(self._raw_print.get("gcode_state") or "").strip().upper()
                if prev_st in ("FINISH", "FAILED", "IDLE", ""):
                    self._raw_print["gcode_state"] = "IDLE"
                    self._raw_print["mc_percent"] = 0
                    self._raw_print["layer_num"] = 0
                    self._raw_print["total_layer_num"] = 0
                    self._raw_print["stg_cur"] = -1
                    self._raw_print["print_error"] = 0
                    self._raw_print["subtask_name"] = clean_subtask
                    self._last_mapped_state = "standby"
                    self._print_started_ts = None
        return ok

    def pause_print(self) -> bool:
        return self._publish(
            {
                "print": {
                    "sequence_id": self._next_seq(),
                    "command": "pause",
                    "param": "",
                }
            }
        )

    def resume_print(self) -> bool:
        return self._publish(
            {
                "print": {
                    "sequence_id": self._next_seq(),
                    "command": "resume",
                    "param": "",
                }
            }
        )

    def stop_print(self) -> bool:
        ok = self._publish(
            {
                "print": {
                    "sequence_id": self._next_seq(),
                    "command": "stop",
                    "param": "",
                }
            }
        )
        if ok:
            with self._lock:
                self._cancelled_by_user = True
        return ok
