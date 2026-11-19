#!/usr/bin/env python3
"""
CloudPrint — .env.example → .env 欄位與版面同步工具（零額外依賴，僅用 Python 標準庫）

功能：
1. 以 `.env.example` 為最新結構與註解範本，將既有 `.env` 中已填入的真實設定值完整套用進去。
2. 完整保留含 `=`、JSON（如 PARTNER_APPS_JSON）、空白與引號的原始值；絕不遺失既有設定。
3. 若 `.env.example` 內有被註解的選填鍵（如 `# ENVIRONMENT=development`），而 `.env` 已啟用該鍵，
   會自動取消註解並填入真實值（同時不誤傷純範例說明行如 `#   SMTP_HOST=...`）。
4. `.env` 中存在但 `.env.example` 已移除的舊欄位（如 `MOONRAKER_HOST`）預設集中保留於檔尾
   `舊版或自訂欄位` 區塊提醒檢視；加上 `--prune` 即可直接清掉舊欄位。
5. 寫入前自動建立 `.bak` 備份並套用 `0600` 權限；完全冪等且終端摘要永不印出機密數值。

使用方式（於 cloudprint-backend/ 目錄下）：
    python3 scripts/sync_env.py               # 同步 .env（若 .env.mailer 存在亦一併同步）
    python3 scripts/sync_env.py --dry-run     # 只預覽新增／保留／舊欄位鍵名，不改寫檔案
    python3 scripts/sync_env.py --prune       # 同步並移除 .env.example 中已不存在的舊欄位
    python3 scripts/sync_env.py --example mailer/.env.mailer.example --target .env.mailer
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import os
from pathlib import Path
import re
import secrets
import shutil
import sys

_ACTIVE_KV_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")
_COMMENTED_KV_RE = re.compile(r"^\s*#\s*([A-Z][A-Z0-9_]*)\s*=(.*)$")
_EXTRA_HEADER = "# ── [sync_env] 舊版或自訂欄位（.env.example 已無此項，確認無用可刪除或執行 --prune）──"


@dataclass
class SyncReport:
    target: Path
    example: Path
    changed: bool
    created: bool
    kept_keys: list[str]
    added_keys: list[str]
    uncommented_keys: list[str]
    extra_keys: list[str]
    pruned_keys: list[str]


def parse_active_env_values(text: str) -> dict[str, str]:
    """解析 .env 內所有啟用中的 KEY=RAW_VALUE（保留原始等號右側內容，同名以後者為準）。"""
    values: dict[str, str] = {}
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        m = _ACTIVE_KV_RE.match(raw_line)
        if not m:
            continue
        key, raw_val = m.group(1), m.group(2)
        values[key] = raw_val
    return values


def render_synced_env(
    example_text: str,
    existing_text: str,
    *,
    prune: bool = False,
) -> tuple[str, list[str], list[str], list[str], list[str], list[str]]:
    """
    依 example_text 排版融合 existing_text 的設定值。
    回傳: (new_text, kept_keys, added_keys, uncommented_keys, extra_keys, pruned_keys)
    """
    existing_vals = parse_active_env_values(existing_text)
    example_lines = example_text.splitlines()

    # Pass 1：收集 .env.example 中所有「非註解」的正式鍵，避免誤把說明註解當成選填鍵取消註解
    active_example_keys: set[str] = set()
    for line in example_lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        m = _ACTIVE_KV_RE.match(line)
        if m:
            active_example_keys.add(m.group(1))

    out_lines: list[str] = []
    consumed_keys: set[str] = set()
    kept_keys: list[str] = []
    added_keys: list[str] = []
    uncommented_keys: list[str] = []

    for line in example_lines:
        stripped = line.strip()
        if not stripped:
            out_lines.append("")
            continue

        if stripped.startswith("#"):
            cm = _COMMENTED_KV_RE.match(line)
            if cm:
                ckey = cm.group(1)
                if (
                    ckey not in active_example_keys
                    and ckey not in consumed_keys
                    and ckey in existing_vals
                ):
                    out_lines.append(f"{ckey}={existing_vals[ckey]}")
                    consumed_keys.add(ckey)
                    uncommented_keys.append(ckey)
                    continue
            out_lines.append(line)
            continue

        am = _ACTIVE_KV_RE.match(line)
        if not am:
            out_lines.append(line)
            continue

        key, default_raw = am.group(1), am.group(2)
        consumed_keys.add(key)
        if key in existing_vals:
            out_lines.append(f"{key}={existing_vals[key]}")
            kept_keys.append(key)
        else:
            out_lines.append(f"{key}={default_raw}")
            added_keys.append(key)

    # 處理 .env 中有、但 .env.example 已不存在的舊版／自訂欄位
    leftover_keys = [k for k in existing_vals.keys() if k not in consumed_keys]
    extra_keys: list[str] = []
    pruned_keys: list[str] = []

    if leftover_keys:
        if prune:
            pruned_keys = leftover_keys
        else:
            extra_keys = leftover_keys
            while out_lines and out_lines[-1] == "":
                out_lines.pop()
            out_lines.extend(["", _EXTRA_HEADER])
            for k in leftover_keys:
                out_lines.append(f"{k}={existing_vals[k]}")

    new_text = "\n".join(out_lines).rstrip("\n") + "\n"
    return new_text, kept_keys, added_keys, uncommented_keys, extra_keys, pruned_keys


def sync_env_file(
    example_path: Path,
    target_path: Path,
    *,
    dry_run: bool = False,
    prune: bool = False,
    backup: bool = True,
) -> SyncReport:
    if not example_path.is_file():
        raise FileNotFoundError(f"找不到範本檔案: {example_path}")

    example_text = example_path.read_text(encoding="utf-8")
    existed = target_path.is_file()
    existing_text = target_path.read_text(encoding="utf-8") if existed else ""

    new_text, kept, added, uncommented, extra, pruned = render_synced_env(
        example_text,
        existing_text,
        prune=prune,
    )
    changed = (not existed) or (new_text != existing_text)

    if changed and not dry_run:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        if existed and backup:
            backup_path = target_path.with_name(f"{target_path.name}.bak")
            shutil.copy2(target_path, backup_path)
            try:
                os.chmod(backup_path, 0o600)
            except OSError:
                pass

        tmp_path = target_path.with_name(f".{target_path.name}.tmp.{secrets.token_hex(4)}")
        try:
            tmp_path.write_text(new_text, encoding="utf-8")
            try:
                os.chmod(tmp_path, 0o600)
            except OSError:
                pass
            os.replace(tmp_path, target_path)
        finally:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)

    return SyncReport(
        target=target_path,
        example=example_path,
        changed=changed,
        created=not existed,
        kept_keys=kept,
        added_keys=added,
        uncommented_keys=uncommented,
        extra_keys=extra,
        pruned_keys=pruned,
    )


def _print_report(report: SyncReport, *, dry_run: bool) -> None:
    prefix = "[DRY-RUN] " if dry_run else ""
    if not report.changed:
        print(f"✓ {prefix}{report.target} 已與 {report.example.name} 同步，無需變更。")
        return

    action = "將建立" if report.created else "已更新"
    if dry_run:
        action = "將建立" if report.created else "將更新"
    print(f"🔄 {prefix}{action} {report.target}（依 {report.example}）")
    print(f"   • 保留既有值：{len(report.kept_keys)} 個欄位")
    if report.uncommented_keys:
        print(f"   • 沿用已啟用選填欄：{', '.join(report.uncommented_keys)}")
    if report.added_keys:
        print(f"   • 新增欄位 ({len(report.added_keys)})：{', '.join(report.added_keys)}")
    if report.extra_keys:
        print(
            f"   • ⚠️ 舊版／自訂欄位已移至檔尾保留 ({len(report.extra_keys)})：{', '.join(report.extra_keys)}"
            "（確認不需要可加上 --prune 清除）"
        )
    if report.pruned_keys:
        print(f"   • 🧹 已清除舊版欄位 ({len(report.pruned_keys)})：{', '.join(report.pruned_keys)}")


def main(argv: list[str] | None = None) -> int:
    backend_root = Path(__file__).resolve().parent.parent

    parser = argparse.ArgumentParser(
        description="將 .env.example 的最新欄位與註解排版同步至 .env，並完整保留既有設定值。"
    )
    parser.add_argument("--example", type=Path, help="指定範本檔路徑（例：.env.example）")
    parser.add_argument("--target", type=Path, help="指定目標檔路徑（例：.env）")
    parser.add_argument("--dry-run", action="store_true", help="只預覽變更鍵名，不實際寫入檔案")
    parser.add_argument("--prune", action="store_true", help="移除 .env.example 中已不存在的舊欄位")
    parser.add_argument("--no-backup", action="store_true", help="更新前不產生 .bak 備份檔")
    args = parser.parse_args(argv)

    pairs: list[tuple[Path, Path]] = []
    if args.example or args.target:
        if not (args.example and args.target):
            parser.error("--example 與 --target 必須成對指定")
        pairs.append((args.example, args.target))
    else:
        pairs.append((backend_root / ".env.example", backend_root / ".env"))
        mailer_example = backend_root / "mailer" / ".env.mailer.example"
        mailer_target = backend_root / ".env.mailer"
        if mailer_example.is_file() and mailer_target.is_file():
            pairs.append((mailer_example, mailer_target))

    for ex, tg in pairs:
        try:
            report = sync_env_file(
                ex,
                tg,
                dry_run=args.dry_run,
                prune=args.prune,
                backup=not args.no_backup,
            )
            _print_report(report, dry_run=args.dry_run)
        except Exception as e:
            print(f"❌ 同步失敗 ({tg}): {e}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
