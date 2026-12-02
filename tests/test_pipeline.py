from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from scripts.build_site import build_site
from scripts.common import canonical_key, load_config, reconstruct_abstract
from scripts.fetch_papers import filter_and_score, merge_papers
from scripts.notify_wechat import compose_message
from scripts.rank_papers import _parse_json_text, persist_issue, rank_all


ROOT = Path(__file__).resolve().parents[1]


class PipelineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = load_config(ROOT / "config.yaml")

    def test_reconstruct_openalex_abstract(self) -> None:
        inverted = {"world": [1], "hello": [0], "again": [2]}
        self.assertEqual(reconstruct_abstract(inverted), "hello world again")

    def test_llm_json_parser_accepts_fenced_object(self) -> None:
        parsed = _parse_json_text('```json\n{"papers": []}\n```')
        self.assertEqual(parsed, {"papers": []})

    def test_wide_hardware_source_requires_privacy_anchor(self) -> None:
        generic = {
            "title": "A Fast FPGA Accelerator for Image Classification",
            "abstract": "A generic systolic array accelerator.",
            "source": "arxiv",
            "venue": "arXiv",
            "categories": ["cs.AR"],
            "identifiers": {"arxiv": "0000.00001"},
        }
        private = {
            **generic,
            "title": "A Fast FPGA Accelerator for CKKS Homomorphic Encryption",
            "identifiers": {"arxiv": "0000.00002"},
        }
        self.assertFalse(filter_and_score(generic, self.config))
        self.assertTrue(filter_and_score(private, self.config))

    def test_title_hash_merges_cross_source_duplicates(self) -> None:
        first = {"title": "Conflict-Free NTT for ML-KEM", "source": "arxiv", "abstract": "short", "identifiers": {"arxiv": "1"}}
        second = {"title": "Conflict-Free NTT for ML-KEM", "source": "openalex", "abstract": "longer abstract", "identifiers": {"doi": "10.1/mock"}}
        merged = merge_papers([first, second])
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["identifiers"]["doi"], "10.1/mock")

    def test_mock_rank_top_ten_and_static_build(self) -> None:
        fixture = json.loads((ROOT / "tests" / "fixtures" / "mock_candidates.json").read_text(encoding="utf-8"))
        for paper in fixture["papers"]:
            paper["id"] = canonical_key(paper)
        ranked, meta = rank_all(fixture["papers"], self.config, mock=True)
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            data = temp / "data"
            seen = temp / "seen.json"
            issue = persist_issue(
                ranked,
                self.config,
                data,
                seen,
                "2026-12-02",
                "2026-12-02T00:00:00Z",
                meta,
                update_seen=False,
            )
            self.assertEqual(issue["count"], 10)
            self.assertEqual(issue["papers"][0]["stars"], 3)
            self.assertFalse(seen.exists())
            output = temp / "docs"
            result = build_site(ROOT / "web", data, output)
            self.assertEqual(result["latest_count"], 10)
            self.assertTrue((output / "index.html").exists())
            self.assertTrue((output / "data" / "index.json").exists())
            title, body = compose_message(issue, "https://example.test/")
            self.assertIn("出金×1", title)
            self.assertIn("https://example.test/", body)


if __name__ == "__main__":
    unittest.main()
