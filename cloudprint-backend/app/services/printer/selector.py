"""
CloudPrint Backend — 公開材質目錄、機台閒置狀態與自動派工選機服務

職責：
1. 從已註冊機台 (`printer_registry`)、訂單佇列 (`order_store`) 與背景遙測快取 (`TelemetryBroadcaster`)
   聚合出對外公開的 `printers`、`materials`（按材質／顏色去重、不揭露機台廠牌型號）與 `fleet_status`（閒置／忙碌／排隊數）。
2. 當前台僅傳入 `material_key`（不指定機台）時，依「啟用狀態 → 成型尺寸相容 → 閒置優先 → 排隊最少 → 體積貼合優先」
   自動挑選最佳目標機台、3MF 設定檔與耗材槽位。
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

from app.services.orders.store import order_store
from app.services.printer.moonraker import PrinterState
from app.services.printer.registry import printer_registry
from app.services.slicing.profiles import SlicerProfileError, ThreeMFProfile, load_3mf_profile


def _clean_filament_name(raw: str) -> str:
    """移除線材名稱後綴 `@機型`（例如 `Wellshow PETG Matte @Ender-3 V3 KE` -> `Wellshow PETG Matte`）。"""
    text = str(raw or "").strip()
    if not text:
        return ""
    return re.sub(r"\s*@.*$", "", text).strip()


def _normalize_color_hex(raw: str) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    s = text.lstrip("#").upper()
    if len(s) == 8:
        s = s[:6]
    if len(s) == 6 and all(ch in "0123456789ABCDEF" for ch in s):
        return f"#{s}"
    return text


def _format_material_label(
    *,
    custom_label: str = "",
    site_label: str = "",
    filament_type: str = "",
    filament_name: str = "",
) -> str:
    if custom_label.strip():
        return custom_label.strip()
    if site_label.strip():
        return site_label.strip()
    cleaned_name = _clean_filament_name(filament_name)
    f_type = filament_type.strip()
    if cleaned_name:
        if f_type and not cleaned_name.lower().startswith(f_type.lower()):
            return f"{f_type} · {cleaned_name}"
        return cleaned_name
    return f_type or "標準線材"


def _volume_dict(bv: tuple[float, float, float] | None) -> dict[str, float] | None:
    if not bv:
        return None
    x, y, z = float(bv[0]), float(bv[1]), float(bv[2])
    if x > 0 and y > 0 and z > 0:
        return {"x": x, "y": y, "z": z}
    return None


def _volume_area_score(bv: dict[str, float] | None) -> float:
    if not bv:
        return float("inf")
    return float(bv["x"]) * float(bv["y"]) * float(bv["z"])


def _fits_volume(dims: tuple[float, float, float], bv: dict[str, float] | None) -> bool:
    if not bv:
        return True
    return (
        dims[0] <= float(bv["x"]) + 1e-6
        and dims[1] <= float(bv["y"]) + 1e-6
        and dims[2] <= float(bv["z"]) + 1e-6
    )


def _candidate_rank_key(cand: dict[str, Any]) -> tuple[int, int, int, float, int]:
    """排序優先順序：1. 閒置優先  2. 排隊最少  3. 已放行下一單自動開印優先  4. 成型體積貼合優先  5. 預設機台優先。"""
    pid = str(cand.get("printer_id") or "").strip()
    drv = printer_registry.get(pid) if pid else None
    is_armed = bool(drv is not None and drv.config.auto_dispatch_next)
    return (
        0 if cand.get("is_idle") else 1,
        int(cand.get("queue_count") or 0),
        0 if is_armed else 1,
        _volume_area_score(cand.get("build_volume")),
        0 if cand.get("is_default") else 1,
    )


def _compute_printer_load_map() -> tuple[dict[str, int], dict[str, int]]:
    """統計各列印機目前排隊中 (queued) 與列印中 (printing) 的訂單數。"""
    queue_counts: dict[str, int] = {}
    printing_counts: dict[str, int] = {}
    for order in order_store.list_all(limit=None):
        st = str(order.get("status") or "")
        if st not in ("queued", "printing"):
            continue
        assigned = printer_registry.resolve_for_order(order)
        if not assigned:
            continue
        pid = assigned.printer_id
        if st == "queued":
            queue_counts[pid] = queue_counts.get(pid, 0) + 1
        elif st == "printing":
            printing_counts[pid] = printing_counts.get(pid, 0) + 1
    return queue_counts, printing_counts


def build_public_fleet_catalog(
    site_cfg: dict[str, Any],
    default_prof: ThreeMFProfile | None,
    *,
    profile_loader: Any = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, int]]:
    """
    建立公開商店所需的 `(public_printers, materials, fleet_status)`。
    - `public_printers`：保留完整向下相容欄位並附帶 `is_idle` / `queue_count`。
    - `materials`：依材質＋顏色去重之公開選項清單，不含機台名稱或內部連線資訊。
    - `fleet_status`：全站啟用機台數、閒置數、忙碌數與排隊訂單數摘要。
    """
    load_profile = profile_loader or load_3mf_profile
    all_printers = printer_registry.list_printers(include_disabled=True)
    enabled_printers = [d for d in all_printers if d.config.enabled]
    queue_counts, printing_counts = _compute_printer_load_map()

    public_printers: list[dict[str, Any]] = []
    material_groups: dict[str, dict[str, Any]] = {}
    material_order: list[str] = []

    idle_total = 0
    queued_total = 0

    for drv in all_printers:
        resolved_prof = None
        for cand_pid in drv.config.profile_ids:
            try:
                resolved_prof = load_profile(cand_pid)
                break
            except SlicerProfileError:
                continue
        if resolved_prof is None:
            resolved_prof = default_prof

        mat_label = (drv.config.material_label or "").strip()
        if not mat_label and len(enabled_printers) == 1:
            mat_label = str(site_cfg.get("material_display_name") or "").strip()

        opts = drv.config.driver_options or {}
        raw_slots = list(resolved_prof.filament_slots) if resolved_prof else []
        public_slots: list[dict[str, Any]] = []
        for s in raw_slots:
            idx = int(s.get("slot", 0))
            is_hidden = str(opts.get(f"slot_hidden_{idx}", "")).strip().lower() in ("1", "true", "yes", "on")
            if is_hidden:
                continue
            custom_name = str(opts.get(f"slot_label_{idx}", "")).strip()
            public_slots.append({
                "slot": idx,
                "label": s.get("label") or f"A{idx + 1}",
                "display_name": custom_name,
                "filament_type": s.get("filament_type") or "",
                "filament_name": s.get("filament_name") or "",
                "filament_color": s.get("filament_color") or "",
                "nozzle_target": s.get("nozzle_target"),
                "bed_target": s.get("bed_target"),
            })
        if not public_slots and raw_slots:
            s0 = raw_slots[0]
            public_slots.append({
                "slot": int(s0.get("slot", 0)),
                "label": s0.get("label") or "A1",
                "display_name": str(opts.get(f"slot_label_{s0.get('slot', 0)}", "")).strip(),
                "filament_type": s0.get("filament_type") or "",
                "filament_name": s0.get("filament_name") or "",
                "filament_color": s0.get("filament_color") or "",
                "nozzle_target": s0.get("nozzle_target"),
                "bed_target": s0.get("bed_target"),
            })

        q_count = queue_counts.get(drv.printer_id, 0)
        p_count = printing_counts.get(drv.printer_id, 0)
        latest_t = printer_registry.get_broadcaster(drv.printer_id).latest_telemetry
        hw_busy = bool(
            latest_t is not None
            and latest_t.is_connected
            and latest_t.state in (PrinterState.PRINTING, PrinterState.PAUSED)
        )
        is_busy = p_count > 0 or hw_busy
        is_idle = bool(drv.config.enabled and (not is_busy) and q_count == 0)

        if drv.config.enabled:
            queued_total += q_count
            if is_idle:
                idle_total += 1

        bv_dict = _volume_dict(resolved_prof.build_volume) if resolved_prof else None
        public_printers.append({
            "id": drv.printer_id,
            "name": drv.name,
            "driver": drv.driver_type,
            "enabled": bool(drv.config.enabled),
            "is_default": drv.config.is_default,
            "is_idle": is_idle,
            "queue_count": q_count,
            "profile_id": resolved_prof.profile_id if resolved_prof else None,
            "config_hash": resolved_prof.config_hash if resolved_prof else None,
            "material_label": mat_label,
            "filament_type": resolved_prof.filament_type if resolved_prof else "",
            "filament_name": resolved_prof.filament_name if resolved_prof else "",
            "filament_color": resolved_prof.filament_color if resolved_prof else "",
            "filament_slots": public_slots,
            "layer_height": resolved_prof.layer_height if resolved_prof else None,
            "infill_density": resolved_prof.infill_density if resolved_prof else "",
            "nozzle_diameter": resolved_prof.nozzle_diameter if resolved_prof else None,
            "nozzle_target": resolved_prof.nozzle_target if resolved_prof else None,
            "bed_target": resolved_prof.bed_target if resolved_prof else None,
            "build_volume": bv_dict,
        })

        # 僅納入已啟用且有可用切片設定檔之機台到公開材質目錄
        if not drv.config.enabled or resolved_prof is None:
            continue

        entries_to_register: list[tuple[str, str, str, int | None]] = []
        if len(public_slots) > 1:
            for s in public_slots:
                s_label = _format_material_label(
                    custom_label=s["display_name"],
                    filament_type=s["filament_type"],
                    filament_name=s["filament_name"],
                )
                entries_to_register.append((
                    s_label,
                    str(s["filament_type"] or resolved_prof.filament_type or "").strip(),
                    _normalize_color_hex(s["filament_color"] or resolved_prof.filament_color),
                    int(s["slot"]),
                ))
        else:
            single_slot = public_slots[0] if public_slots else None
            use_site_fallback = (
                len(enabled_printers) <= 1
                or drv.config.is_default
                or (default_prof is not None and resolved_prof.profile_id == default_prof.profile_id)
            )
            single_label = _format_material_label(
                custom_label=(single_slot["display_name"] if single_slot and single_slot["display_name"] else mat_label),
                site_label=str(site_cfg.get("material_display_name") or "").strip() if use_site_fallback else "",
                filament_type=(single_slot["filament_type"] if single_slot else "") or resolved_prof.filament_type,
                filament_name=(single_slot["filament_name"] if single_slot else "") or resolved_prof.filament_name,
            )
            single_color = _normalize_color_hex(
                (single_slot["filament_color"] if single_slot else "") or resolved_prof.filament_color
            )
            single_type = str(
                (single_slot["filament_type"] if single_slot else "") or resolved_prof.filament_type or ""
            ).strip()
            slot_val = int(single_slot["slot"]) if (single_slot is not None and len(raw_slots) > 1) else None
            entries_to_register.append((single_label, single_type, single_color, slot_val))

        for label, f_type, color, slot_val in entries_to_register:
            sig = f"{label.strip().lower()}|{f_type.strip().lower()}|{color.upper()}"
            mat_key = f"mat_{hashlib.sha256(sig.encode('utf-8')).hexdigest()[:8]}"
            candidate = {
                "printer_id": drv.printer_id,
                "profile_id": resolved_prof.profile_id,
                "config_hash": resolved_prof.config_hash,
                "filament_slot": slot_val,
                "build_volume": bv_dict,
                "layer_height": resolved_prof.layer_height,
                "infill_density": resolved_prof.infill_density,
                "is_idle": is_idle,
                "queue_count": q_count,
                "is_default": drv.config.is_default,
            }
            if mat_key not in material_groups:
                material_groups[mat_key] = {
                    "key": mat_key,
                    "label": label,
                    "filament_type": f_type,
                    "color": color,
                    "candidates": [candidate],
                }
                material_order.append(mat_key)
            else:
                material_groups[mat_key]["candidates"].append(candidate)

    # 若尚未註冊任何列印機但有全域啟用 .3mf，仍產出一筆預設材質供前台顯示
    if not all_printers and default_prof is not None:
        bv_dict = _volume_dict(default_prof.build_volume)
        label = _format_material_label(
            site_label=str(site_cfg.get("material_display_name") or "").strip(),
            filament_type=default_prof.filament_type,
            filament_name=default_prof.filament_name,
        )
        color = _normalize_color_hex(default_prof.filament_color)
        f_type = str(default_prof.filament_type or "").strip()
        sig = f"{label.strip().lower()}|{f_type.lower()}|{color.upper()}"
        mat_key = f"mat_{hashlib.sha256(sig.encode('utf-8')).hexdigest()[:8]}"
        material_groups[mat_key] = {
            "key": mat_key,
            "label": label,
            "filament_type": f_type,
            "color": color,
            "candidates": [{
                "printer_id": "",
                "profile_id": default_prof.profile_id,
                "config_hash": default_prof.config_hash,
                "filament_slot": None,
                "build_volume": bv_dict,
                "layer_height": default_prof.layer_height,
                "infill_density": default_prof.infill_density,
                "is_idle": True,
                "queue_count": 0,
                "is_default": True,
            }],
        }
        material_order.append(mat_key)

    materials: list[dict[str, Any]] = []
    for key in material_order:
        grp = material_groups[key]
        cands = sorted(grp["candidates"], key=_candidate_rank_key)
        # 取候選機台中最大成型範圍（優先以最大體積機台之實際熱床尺寸表示）
        valid_bvs = [c["build_volume"] for c in cands if c.get("build_volume")]
        max_bv = max(valid_bvs, key=_volume_area_score) if valid_bvs else None
        unique_printers = {c["printer_id"] for c in cands if c.get("printer_id")}
        idle_printers = {c["printer_id"] for c in cands if c.get("printer_id") and c.get("is_idle")}
        materials.append({
            "key": grp["key"],
            "label": grp["label"],
            "filament_type": grp["filament_type"],
            "color": grp["color"],
            "max_build_volume": max_bv,
            "idle_count": len(idle_printers) if unique_printers else (1 if any(c.get("is_idle") for c in cands) else 0),
            "printer_count": len(unique_printers) if unique_printers else len(cands),
            "candidates": cands,
        })

    total_enabled = len(enabled_printers)
    fleet_status = {
        "total_enabled": total_enabled,
        "idle_count": idle_total,
        "busy_count": max(0, total_enabled - idle_total),
        "queued_orders": queued_total,
    }
    return public_printers, materials, fleet_status


def find_material_entry(
    material_key: str,
    *,
    site_cfg: dict[str, Any],
    default_prof: ThreeMFProfile | None,
    profile_loader: Any = None,
) -> dict[str, Any] | None:
    clean_key = (material_key or "").strip()
    if not clean_key:
        return None
    _, materials, _ = build_public_fleet_catalog(
        site_cfg,
        default_prof,
        profile_loader=profile_loader,
    )
    return next((m for m in materials if m["key"] == clean_key), None)


def select_candidate_for_material(
    material_entry: dict[str, Any],
    *,
    dims: tuple[float, float, float] | None = None,
) -> tuple[dict[str, Any] | None, tuple[float, float, float] | None]:
    """
    從已解析的材質項目中挑選最佳候選機台。
    - 若提供 `dims`：僅保留熱床尺寸裝得下的候選機台，依 `(not is_idle, queue_count, volume, not is_default)` 排序取最優者。
    - 若全部候選機台皆裝不下 `dims`：回傳 `(None, largest_build_volume)` 供呼叫端產出準確縮放建議。
    """
    cands: list[dict[str, Any]] = list(material_entry.get("candidates") or [])
    if not cands:
        return None, None

    if dims is None:
        return sorted(cands, key=_candidate_rank_key)[0], None

    fitting = [c for c in cands if _fits_volume(dims, c.get("build_volume"))]
    if fitting:
        return sorted(fitting, key=_candidate_rank_key)[0], None

    # 無任何機台裝得下：找出對該模型最寬鬆（max_scale 最大）的熱床作為超限提示基準
    def _fit_ratio(cand: dict[str, Any]) -> float:
        bv = cand.get("build_volume")
        if not bv:
            return 0.0
        ratios = [
            float(bv[axis]) / d
            for axis, d in zip(("x", "y", "z"), dims)
            if d > 0
        ]
        return min(ratios) if ratios else 0.0

    best_oversize = max(cands, key=_fit_ratio)
    bv = best_oversize.get("build_volume")
    largest_tuple = (float(bv["x"]), float(bv["y"]), float(bv["z"])) if bv else None
    return None, largest_tuple
