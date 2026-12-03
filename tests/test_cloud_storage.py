import tempfile
import unittest
from pathlib import Path

from scripts.cloud_storage import inventory, safe_local_path, syncable_path


class CloudStorageSafetyTests(unittest.TestCase):
    def test_sync_excludes_authentication_and_browser_state(self):
        for path in (
            "tool-config/.env",
            "tool-config/browser/profile/Cookies",
            "browser/session.json",
            "tool-config/PLAYWRIGHT_MCP_EXTENSION_TOKEN.key",
            "tool-config/PLAYWRIGHT_MCP_EXTENSION_TOKEN",
            "tool-config/settings.json",
            "tool-config/ledger.sqlite-wal",
            "unrelated/private.json",
            "worker.lock",
        ):
            with self.subTest(path=path):
                self.assertFalse(syncable_path(path))

    def test_private_evidence_and_pdf_objects_remain_syncable(self):
        self.assertTrue(syncable_path("papers/doi/" + "a" * 64 + ".pdf"))
        self.assertTrue(syncable_path("receipts/doi/" + "b" * 64 + ".json"))
        self.assertTrue(syncable_path("daily/site/data/latest.json"))
        self.assertTrue(syncable_path("tool-config/ledger.sqlite"))
        self.assertTrue(syncable_path("tool-config/oa-state/misses/item.json"))

    def test_r2_object_keys_cannot_escape_private_library(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "private-library"
            self.assertEqual(safe_local_path("daily/site/data/latest.json", root),
                             root / "daily/site/data/latest.json")
            with self.assertRaises(ValueError):
                safe_local_path("../../outside.txt", root)

    def test_inventory_counts_only_allowlisted_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paper = root / "papers" / "doi" / ("a" * 64 + ".pdf")
            paper.parent.mkdir(parents=True)
            paper.write_bytes(b"private pdf")
            config = root / "tool-config" / ".env"
            config.parent.mkdir(parents=True)
            config.write_text("secret", encoding="utf-8")

            self.assertEqual(inventory(root), (1, len(b"private pdf")))


if __name__ == "__main__":
    unittest.main()
