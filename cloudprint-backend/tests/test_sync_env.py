"""
CloudPrint Backend — scripts/sync_env.py 單元測試
驗證 .env.example → .env 同步保留既有值、不誤傷範例註解、舊欄位保留／--prune 清除與冪等性。
"""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from scripts import sync_env


SAMPLE_EXAMPLE = """# ── Core ──
PORT=8000
ADMIN_TOKEN=change_me

# ── Email / SMTP ──
# 範例：
#   SMTP_HOST=smtp.example.com
SMTP_HOST=
PARTNER_APPS_JSON=

# ── R2 ──
R2_ACCOUNT_ID=
R2_BUCKET_NAME=

# ── Dev Overrides ──
# ENVIRONMENT=development
# CONTAINER_PREFIX=dev-
"""

SAMPLE_EXISTING = """PORT=18000
ADMIN_TOKEN=super=secret==token
SMTP_HOST=smtp.email.ap-tokyo-1.oci.oraclecloud.com
PARTNER_APPS_JSON={"totrail":{"allowed_origin":"https://totrail.example.com"}}
ENVIRONMENT=development
MOONRAKER_HOST=http://192.168.0.156:7125
R2_BUCKET_NAME=
"""


class TestSyncEnvScript(unittest.TestCase):
    def test_sync_preserves_values_uncomments_optional_and_keeps_extras(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            ex = root / ".env.example"
            tg = root / ".env"
            ex.write_text(SAMPLE_EXAMPLE, encoding="utf-8")
            tg.write_text(SAMPLE_EXISTING, encoding="utf-8")

            # 1. dry-run 不修改原檔
            dry = sync_env.sync_env_file(ex, tg, dry_run=True)
            self.assertTrue(dry.changed)
            self.assertEqual(tg.read_text(encoding="utf-8"), SAMPLE_EXISTING)
            self.assertEqual(dry.added_keys, ["R2_ACCOUNT_ID"])
            self.assertEqual(dry.uncommented_keys, ["ENVIRONMENT"])
            self.assertEqual(dry.extra_keys, ["MOONRAKER_HOST"])

            # 2. 正式同步（產生 .env.bak 並保留所有既有值與舊欄位）
            rep = sync_env.sync_env_file(ex, tg, dry_run=False, prune=False, backup=True)
            self.assertTrue(rep.changed)
            self.assertTrue((root / ".env.bak").is_file())

            synced_text = tg.read_text(encoding="utf-8")
            self.assertIn("PORT=18000", synced_text)
            self.assertIn("ADMIN_TOKEN=super=secret==token", synced_text)
            self.assertIn('PARTNER_APPS_JSON={"totrail":{"allowed_origin":"https://totrail.example.com"}}', synced_text)
            # 範例註解行不應被誤改成活躍值
            self.assertIn("#   SMTP_HOST=smtp.example.com", synced_text)
            self.assertIn("SMTP_HOST=smtp.email.ap-tokyo-1.oci.oraclecloud.com", synced_text)
            # 顯式空值必須保留空值
            self.assertIn("R2_BUCKET_NAME=\n", synced_text)
            # 新欄位已補上
            self.assertIn("R2_ACCOUNT_ID=\n", synced_text)
            # 原本在 example 被註解的 ENVIRONMENT 因既有檔有啟用，自動取消註解；未啟用的 CONTAINER_PREFIX 維持註解
            self.assertIn("\nENVIRONMENT=development\n", synced_text)
            self.assertIn("# CONTAINER_PREFIX=dev-", synced_text)
            # 舊版欄位保留於檔尾區塊
            self.assertIn(sync_env._EXTRA_HEADER, synced_text)
            self.assertIn("MOONRAKER_HOST=http://192.168.0.156:7125", synced_text)

            # 3. 冪等驗證：再跑一次不應有任何變更
            rep2 = sync_env.sync_env_file(ex, tg, dry_run=False, prune=False, backup=True)
            self.assertFalse(rep2.changed)

            # 4. --prune 清除舊版欄位
            rep_prune = sync_env.sync_env_file(ex, tg, dry_run=False, prune=True, backup=True)
            self.assertTrue(rep_prune.changed)
            self.assertEqual(rep_prune.pruned_keys, ["MOONRAKER_HOST"])
            pruned_text = tg.read_text(encoding="utf-8")
            self.assertNotIn("MOONRAKER_HOST", pruned_text)
            self.assertNotIn(sync_env._EXTRA_HEADER, pruned_text)
            self.assertIn("ADMIN_TOKEN=super=secret==token", pruned_text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
