import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts import library_worker


class LibraryWorkerQueueTests(unittest.TestCase):
    def test_empty_day_syncs_retained_github_queue_artifacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            queue_dir = Path(tmp) / "queues"
            queue_dir.mkdir()
            args = SimpleNamespace(manifest=None, replay=False, sync_history=False)

            with patch.object(library_worker, "sync_manifests") as sync:
                result = library_worker.prepare_queue(args, queue_dir, "owner/repo")

            self.assertEqual(result, 0)
            sync.assert_called_once_with(queue_dir, "owner/repo", False)

    def test_current_manifest_can_also_import_retained_queue_artifacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "fulltext-queue.json"
            payload = {
                "schema_version": 1,
                "date": "2026-12-03",
                "generated_at": "2026-12-03T00:00:00Z",
                "public_issue": {
                    "date": "2026-12-03",
                    "source_meta": {"replay": False},
                },
                "candidates": [],
            }
            source.write_text(json.dumps(payload), encoding="utf-8")
            queue_dir = root / "queues"
            args = SimpleNamespace(manifest=source, replay=False, sync_history=True)

            with patch.object(library_worker, "sync_manifests") as sync:
                result = library_worker.prepare_queue(args, queue_dir, "owner/repo")

            self.assertEqual(result, 0)
            sync.assert_called_once_with(queue_dir, "owner/repo", False)
            self.assertEqual(json.loads((queue_dir / "2026-12-03.json").read_text(encoding="utf-8")), payload)


if __name__ == "__main__":
    unittest.main()
