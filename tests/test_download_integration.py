import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import fitz

from scripts.common import load_config
from scripts.configure_harvester import NAME, normalize_connection
from scripts.fulltext_queue import review_pending, write_queue
from scripts.institutional_fulltext import browser_status, publisher_version
from scripts.library_worker import pdf_experiments, verified_receipt
from scripts.public_fulltext import PublicFulltexts, shareable_url
from scripts.recover_fulltexts import save_verified


class DownloadIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.paper = {"id": "doi:10.1234/test", "title": "A Hardware Accelerator",
                      "authors": ["Alice Zhang", "Bo Ma"], "identifiers": {"doi": "10.1234/test"},
                      "url": "", "pdf_url": "", "abstract": ""}
        with fitz.open() as doc:
            page = doc.new_page()
            page.insert_textbox(fitz.Rect(24, 50, 550, 650), "A Hardware Accelerator\nAlice Zhang, Bo Ma\n"
                                "Abstract\nClocked at 125 MHz on Artix-7.\nThis is the author's version.")
            self.pdf = doc.tobytes()

    def resolver(self, config=None):
        r = PublicFulltexts(config or load_config(), self.root / "cache", self.root / "state")
        self.addCleanup(r.close)
        return r

    def test_no_primary_link_still_tries_alternate_and_reuses_verified_bytes(self):
        self.paper["pdf_candidates"] = ["https://example.org/manuscript.pdf"]
        with patch("scripts.public_fulltext.download_pdf", return_value=self.pdf) as download:
            resolver = self.resolver()
            p, source, _ = resolver.resolve(self.paper)
            self.assertEqual(source["pages"], 1)
            self.assertTrue(p.is_file())
            self.assertEqual(resolver.resolve(self.paper)[1], source)
            self.assertEqual(download.call_count, 1)

    def test_failure_falls_through_to_installed_doi_client_and_validates(self):
        def from_doi(client, *, doi, destination, overwrite):
            self.assertEqual(doi, "10.1234/test")
            client._session.last_pdf_url = "https://example.org/accepted.pdf"
            client._session.locations[client._session.last_pdf_url] = "accepted_manuscript"
            destination.write_bytes(self.pdf)
        config = load_config()
        config["sources"]["openalex_mailto"] = "reader@example.org"
        with patch("auto_paper_download.clients.OpenAlexClient.download_pdf", new=from_doi):
            p, source, failures = self.resolver(config).resolve(self.paper)
        self.assertEqual(source["version"], "accepted_manuscript")
        self.assertEqual(source["route"], "OpenAlex")
        self.assertEqual(p.read_bytes(), self.pdf)
        self.assertEqual(failures, [])

    def test_a_changed_pinned_copy_is_not_used_or_published(self):
        config = load_config()
        config["fulltext"].update(doi_budget_seconds=0, public_copies={"10.1234/test": {
            "url": "https://example.org/paper.pdf", "version": "accepted_manuscript", "sha256": "0"*64}})
        with patch("scripts.public_fulltext.download_pdf", return_value=self.pdf):
            p, source, reasons = self.resolver(config).resolve(self.paper)
        self.assertIsNone(p)
        self.assertIn("verified_repository=identity_mismatch", reasons)

    def test_public_urls_and_manifest_exclude_secrets_and_private_records(self):
        self.assertFalse(shareable_url("https://example.org/paper.pdf?sig=abc"))
        self.assertFalse(shareable_url("https://user:pw@example.org/"))
        self.assertTrue(shareable_url("https://ieeexplore.ieee.org/stamp/stamp.jsp?arnumber=123"))
        f = self.root / "queue.json"
        issue = {"date": "2026-12-03", "generated_at": "2026-12-03T00:00:00Z", "papers": []}
        write_queue(f, [{**self.paper, "evidence": [{"secret": "not copied"}]}], [], issue)
        self.assertNotIn("not copied", f.read_text())
        with self.assertRaises(ValueError):
            write_queue(f, [{**self.paper, "visibility": "private"}], [], issue)

    def test_real_chrome_success_required_to_unlock_pilot(self):
        file = self.root / "source.pdf"
        file.write_bytes(self.pdf)
        library = self.root / "library"
        source = {"route": "identified_public_pdf", "version": "preprint"}
        save_verified(file, self.paper, source, library)
        self.assertIsNone(verified_receipt(library, self.paper, institution_only=True))
        r = save_verified(file, self.paper, {**source, "route": "institution_chrome"}, library)
        self.assertIsNotNone(verified_receipt(library, self.paper, institution_only=True))
        Path(r["pdf_path"]).write_bytes(b"broken")
        self.assertIsNone(verified_receipt(library, self.paper, institution_only=True))
        self.assertEqual(publisher_version(file, "10.1234/test")[0], "accepted_manuscript")

    def test_measurements_must_match_the_actual_local_version(self):
        e = {"evidence": [{"id": "p2-0", "page": 2, "text": "Our implementation runs at 125 MHz on Artix-7."}]}
        review = {"experiments": [{"value": "500 MHz", "evidence_quote": "Different version at 500 MHz on Artix-7."}]}
        res = pdf_experiments(review, e)
        self.assertEqual([(r["page"], r["value"]) for r in res], [(2, "125 MHz")])

    def test_deferred_review_sends_only_public_abstract_and_does_not_repeat(self):
        f = self.root / "queue.json"
        p = {**self.paper, "reading_track": "backfill", "evidence": [{"text": "do not transmit"}]}
        f.write_text(json.dumps({"candidates": [p]}))
        with patch("scripts.rank_papers.rank_all", return_value=([{**p, "stars": 1}], {})) as rank:
            review_pending(f)
            review_pending(f)
            self.assertEqual(rank.call_count, 1)
            self.assertNotIn("evidence", rank.call_args.args[0][0])
            self.assertEqual(json.loads(f.read_bytes())["candidates"][0]["review_basis"], "public_abstract")
        f.write_text(json.dumps({"candidates": [dict(p, visibility="private")]}))
        with self.assertRaisesRegex(ValueError, "publicly sourced"):
            review_pending(f)

    def test_preprint_without_doi_can_be_permanently_archived(self):
        paper = {**self.paper, "identifiers": {"eprint": "2026/4"}}
        pdf = self.root / "no-doi.pdf"
        pdf.write_bytes(self.pdf)
        library = self.root / "library"
        r = save_verified(pdf, paper, {"route": "direct", "version": "preprint"}, library)
        self.assertEqual(r["verification"]["doi_relation"], "no DOI supplied")
        self.assertEqual(verified_receipt(library, paper)["pdf_path"], r["pdf_path"])

    def test_repair_assignment_is_idempotent_and_status_distinguishes_auth(self):
        f = self.root / ".env"
        fake = "x"*43
        f.write_text(f"{NAME}={NAME}={fake}\nKEEP=unchanged\n")
        self.assertTrue(normalize_connection(f))
        self.assertFalse(normalize_connection(f))
        self.assertEqual(f.read_text(), f"{NAME}={fake}\nKEEP=unchanged\n")
        self.assertEqual(browser_status("could not attach to Chrome"), "extension_not_connected")
        self.assertEqual(browser_status("HTTP 403 text/html (not a PDF)"), "publisher_denied_access")


if __name__ == "__main__":
    unittest.main()
