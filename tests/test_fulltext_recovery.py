import tempfile
import unittest
from pathlib import Path

import fitz

from scripts.recover_fulltexts import private_path, save_verified, validate_pdf
from scripts.build_site import build_site
from scripts.private_library import PRIVATE_ROOT, require_private_output


class PrivateFulltextTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.paper = {"title": "A Unified Hardware Accelerator", "authors": ["Alice Zhang", "Bob Liu"],
                      "identifiers": {"doi": "10.1234/target"}}

    def tearDown(self):
        self.temp.cleanup()

    def pdf(self, text):
        path = self.root / "candidate.pdf"
        with fitz.open() as doc:
            doc.new_page().insert_textbox(fitz.Rect(40, 40, 560, 750), text)
            doc.save(path)
        return path

    def test_reject_html_disguised_as_pdf(self):
        path = self.root / "login.pdf"
        path.write_text("<html>Sign in to library</html>")
        with self.assertRaisesRegex(ValueError, "not_pdf"):
            validate_pdf(path, self.paper)

    def test_reject_target_appearing_only_in_references(self):
        path = self.pdf("Unrelated Research\nAlice Zhang, Bob Liu\nAbstract\nReferences\nA Unified Hardware Accelerator")
        with self.assertRaisesRegex(ValueError, "identity_mismatch"):
            validate_pdf(path, self.paper)

    def test_reject_conflicting_front_page_doi(self):
        path = self.pdf("A Unified Hardware Accelerator\nAlice Zhang, Bob Liu\nDOI: 10.1234/wrong\nAbstract")
        with self.assertRaisesRegex(ValueError, "different article DOI"):
            validate_pdf(path, self.paper)

    def test_preprint_without_later_doi_keeps_honest_identity_and_hash(self):
        path = self.pdf("A Unified Hardware Accelerator\nAlice Zhang, Bob Liu\nAbstract")
        lib = self.root / "private-library"
        receipt = save_verified(path, self.paper, {"version": "preprint"}, lib)
        self.assertTrue(path.exists())  # Never remove a user's imported original.
        self.assertTrue(Path(receipt["pdf_path"]).is_file())
        self.assertFalse(receipt["verification"]["doi_printed_on_front_pages"])
        self.assertEqual(receipt["verification"]["pages"], 1)
        self.assertEqual(receipt["visibility"], "private")

    def test_refuse_output_outside_private_library(self):
        with self.assertRaisesRegex(ValueError, "private library"):
            private_path(self.root / "docs/paper.pdf", self.root / "private-library")

    def test_private_card_cannot_enter_public_build(self):
        import json
        web = self.root / "web"
        data = self.root / "data"
        web.mkdir()
        data.mkdir()
        (web / "index.html").write_text("preview")
        (data / "latest.json").write_text(json.dumps({"papers": [{"visibility": "private"}]}))
        output = self.root / "docs"
        with self.assertRaisesRegex(ValueError, "refusing public output"):
            build_site(web, data, output)
        self.assertFalse(output.exists())

    def test_private_root_is_enforced_even_without_visibility_marker(self):
        with self.assertRaisesRegex(ValueError, "refusing public output"):
            require_private_output({}, self.root / "docs", PRIVATE_ROOT / "preview/data.json")
        require_private_output({"visibility": "private"}, PRIVATE_ROOT / "preview")


if __name__ == "__main__":
    unittest.main()
