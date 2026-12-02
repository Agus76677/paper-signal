from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from scripts.build_site import build_site
from scripts.common import canonical_key, load_config, reconstruct_abstract
from scripts.fetch_papers import CitationDateParser, _within, cache_is_fresh, filter_and_score, merge_papers
from scripts.notify_wechat import compose_message
from scripts.rank_papers import _parse_json_text, _validate_batch, persist_issue, rank_all
from scripts.rank_papers import _mock_result, select_papers, validate_experiments
from scripts.enrich_papers import extract_evidence, extract_figure, landing_pdf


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

    def test_original_date_and_strict_window(self) -> None:
        parser = CitationDateParser()
        parser.feed('<meta content="2026/12/01" name="citation_date">')
        self.assertEqual(parser.date, "2026/12/01")
        current = datetime(2026, 12, 2, tzinfo=timezone.utc)
        cutoff = current - timedelta(hours=72)
        self.assertTrue(_within(cutoff, cutoff, current))
        self.assertFalse(_within(cutoff - timedelta(seconds=1), cutoff, current))
        self.assertFalse(_within(current + timedelta(seconds=1), cutoff, current))
        self.assertTrue(cache_is_fresh({"source": "iacr", "published_at": cutoff.isoformat()}, self.config, current))
        self.assertFalse(cache_is_fresh({"source": "iacr", "published_at": (cutoff - timedelta(seconds=1)).isoformat()}, self.config, current))

    def test_gold_requires_evidence(self) -> None:
        row = {"id": "test", "stars": 3, "title_zh": "测试", "tags": ["PQC", "FPGA"], "summary": "测试"}
        with self.assertRaises(ValueError):
            _validate_batch({"papers": [row]}, [{"id": "test"}])

    def test_error_output_redacts_credentials(self) -> None:
        from scripts.common import safe_error
        with patch.dict("os.environ", {"SERVERCHAN_KEY": "secret-test-key"}):
            message = safe_error(RuntimeError("url /secret-test-key.send?api_key=another-secret&mailto=a%40b.test"))
        self.assertNotIn("secret-test-key", message)
        self.assertNotIn("another-secret", message)
        self.assertNotIn("a%40b.test", message)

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
            self.assertEqual(issue["count"], 7)  # five zero-star noise records are reviewed, not pushed
            self.assertEqual(issue["papers"][0]["stars"], 3)
            self.assertFalse(seen.exists())
            output = temp / "docs"
            result = build_site(ROOT / "web", data, output)
            self.assertEqual(result["latest_count"], 7)
            self.assertTrue((output / "index.html").exists())
            self.assertTrue((output / "data" / "index.json").exists())
            title, body = compose_message(issue, "https://example.test/")
            self.assertIn("出金×1", title)
            self.assertIn("https://example.test/", body)

    def test_selection_pqc_majority_and_hardware_tiebreak(self) -> None:
        papers = [{"id": str(i), "title": str(i), "stars": 2, "focus": "pqc_theory"} for i in range(12)]
        papers += [{"id": "hw", "title": "hw", "stars": 2, "focus": "pqc_hardware"}]
        papers += [{"id": "f" + str(i), "title": "f", "stars": 3, "focus": "fhe_hardware"} for i in range(5)]
        selected = select_papers(papers, self.config)
        self.assertEqual(len(selected), 10)
        self.assertEqual(sum(p["focus"].startswith("fhe_") for p in selected), 2)
        self.assertEqual(selected[2]["id"], "hw")
        self.assertEqual(select_papers([papers[-1]], self.config), [])
        self.assertEqual(select_papers([{**papers[0], "focus": "other"}], self.config), [])

    def test_falcon_ransomware_is_not_post_quantum(self) -> None:
        paper = {"title": "Falcon: A Cross-Stack Ransomware Detector", "abstract": "Static binary signatures and hardware performance counters detect malware.", "source": "arxiv", "categories": ["cs.CR"]}
        self.assertFalse(filter_and_score(paper, self.config))
        background = {"title": "An AI Security Research Agenda", "abstract": "Lattice signatures in post-quantum cryptography motivate broad AI threat modeling.", "source": "arxiv", "categories": ["cs.CR"]}
        self.assertFalse(filter_and_score(background, self.config))
        consensus = {"title": "Signature-Free Consensus", "abstract": "A consensus protocol secure in post-quantum settings using no digital signatures.", "source": "arxiv", "categories": ["cs.CR"]}
        self.assertFalse(filter_and_score(consensus, self.config))

    def test_zero_star_overlong_summary_does_not_block_issue(self) -> None:
        paper = {"id": "noise", "title": "噪音测试", "mock_stars": 0}
        row = _mock_result(paper)
        row["summary"] = "仅是背景相关的噪音。" + "本工作不属于研究主线。" * 20
        validated = _validate_batch({"papers": [row]}, [paper])
        self.assertEqual(validated["noise"]["summary"], "仅是背景相关的噪音。")

    def test_experiment_requires_exact_quote_page_and_numbers(self) -> None:
        paper = {"evidence": [{"id": "p3-0", "page": 3, "text": "Our FPGA reaches 200 MHz and uses 1024 LUTs with ML-KEM-768."}]}
        row = {"metric": "频率", "value": "200 MHz", "baseline": "", "conditions": "FPGA", "evidence_id": "p3-0", "evidence_quote": "Our FPGA reaches 200 MHz and uses 1024 LUTs with ML-KEM-768."}
        valid, rejected = validate_experiments([row], paper)
        self.assertEqual(valid[0]["page"], 3)
        self.assertEqual(rejected, 0)
        for replacement in ({"value": "900 MHz"}, {"value": "24 LUTs"}, {"evidence_id": "p8-0"}, {"evidence_quote": "Our FPGA reaches 900 MHz with no cost."}):
            self.assertEqual(validate_experiments([{**row, **replacement}], paper), ([], 1))
        math_paper = {"abstract": r"Our FPGA reports a speedup of $4.80\times$ over the baseline in the evalua-\ntion.".replace(r"\n", "\n")}
        math_row = {**row, "value": "4.80×", "evidence_id": "abstract", "evidence_quote": "Our FPGA reports a speedup of 4.80× over the baseline in the evaluation."}
        self.assertEqual(len(validate_experiments([math_row], math_paper)[0]), 1)

    def test_real_pdf_rendering_and_evidence_extraction(self) -> None:
        import fitz
        with tempfile.TemporaryDirectory() as directory:
            with fitz.open() as doc:
                page = doc.new_page()
                page.draw_rect(fitz.Rect(50, 120, 520, 260), color=(0, 0, 0))
                page.insert_text((55, 150), "TEST FIXTURE ONLY - FPGA 200 MHz / 1024 LUTs")
                page.insert_text((50, 290), "Figure 1: FPGA hardware architecture and performance.")
                evidence = extract_evidence(doc)
                self.assertTrue(any("200 MHz" in item["text"] for item in evidence))
                target = Path(directory) / "figure.jpg"
                figure = extract_figure(doc, target)
                self.assertEqual(figure["status"], "available")
                self.assertEqual(figure["page"], 1)
                self.assertGreater(target.stat().st_size, 1000)

    def test_centered_caption_below_table_preserves_all_columns(self) -> None:
        import fitz
        with tempfile.TemporaryDirectory() as directory:
            with fitz.open() as doc:
                page = doc.new_page(width=612, height=792)
                for y in (80, 105, 240):
                    page.draw_line((80, y), (532, y), color=(0, 0, 0))
                page.insert_text((85, 98), "Metric                       FPGA                   Baseline")
                page.insert_text((85, 140), "Frequency                    200 MHz                100 MHz")
                page.insert_text((200, 265), "Table 1: Test-only results.")
                figure = extract_figure(doc, Path(directory) / "table.jpg")
                self.assertGreater(figure["width"], 800)
                self.assertLess(figure["height"], 500)

    def test_landing_pdf_requires_matching_title(self) -> None:
        session = Mock()
        session.get.return_value.text = '<meta name="citation_title" content="NTT on FPGA"><meta name="citation_pdf_url" content="https://publisher.test/paper.pdf">'
        paper = {"title": "NTT on FPGA", "url": "https://publisher.test/article"}
        self.assertEqual(landing_pdf(session, paper), "https://publisher.test/paper.pdf")
        self.assertEqual(landing_pdf(session, {**paper, "title": "A different paper"}), "")


if __name__ == "__main__":
    unittest.main()
