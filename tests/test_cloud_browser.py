import unittest
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from scripts.cloud_browser import CHALLENGE_RE, MFA_RE, allowed_auth_host
from scripts.institutional_fulltext import acquire_private


class CloudBrowserSafetyTests(unittest.TestCase):
    def test_only_explicit_auth_domain_and_its_subdomains_are_allowed(self):
        self.assertTrue(allowed_auth_host("sso.nudt.edu.cn", "nudt.edu.cn"))
        self.assertTrue(allowed_auth_host("nudt.edu.cn", "nudt.edu.cn"))
        self.assertFalse(allowed_auth_host("nudt.edu.cn.attacker.invalid", "nudt.edu.cn"))
        self.assertFalse(allowed_auth_host("login.chaoxing.com", "nudt.edu.cn"))

    def test_additional_auth_domain_requires_explicit_allowlist_entry(self):
        self.assertTrue(allowed_auth_host("passport.example.edu", "nudt.edu.cn,example.edu"))
        self.assertFalse(allowed_auth_host("passport.example.edu", "nudt.edu.cn"))

    def test_browser_challenge_and_mfa_are_recognized(self):
        self.assertRegex("Please verify you are human", CHALLENGE_RE)
        self.assertRegex("人机验证", CHALLENGE_RE)
        self.assertRegex("Enter verification code", MFA_RE)
        self.assertRegex("动态口令", MFA_RE)

    def test_cloud_browser_receives_publisher_landing_before_browser_is_created(self):
        paper = {"identifiers": {"doi": "10.1234/cloud-test"}}
        with tempfile.TemporaryDirectory() as directory:
            library = Path(directory)
            pdf = library / "publisher.pdf"
            pdf.write_bytes(b"%PDF-test")
            cloud_browser = SimpleNamespace(download=Mock(return_value=SimpleNamespace(
                status="ok", saved_path=pdf, reason="", http=200)))
            with patch.dict("os.environ", {"PAPER_SIGNAL_BROWSER_MODE": "cloud"}), \
                 patch("scripts.institutional_fulltext.site_cooldown", return_value=0), \
                 patch("scripts.institutional_fulltext.publisher_record",
                       return_value=("https://publisher.example/article", "")), \
                 patch("scripts.cloud_browser.CloudLibraryBrowser", return_value=cloud_browser), \
                 patch("scripts.institutional_fulltext.publisher_version",
                       return_value=("version_of_record", "verified")), \
                 patch("scripts.institutional_fulltext.save_verified",
                       return_value={"verification": {"sha256": "a" * 64}}):
                receipt, outcome = acquire_private(paper, library, object(), allow_browser=True)

        self.assertIsNotNone(receipt)
        self.assertEqual(outcome["route"], "institution_cloud_browser")
        cloud_browser.download.assert_called_once()
        self.assertEqual(cloud_browser.download.call_args.kwargs["publisher_landing"],
                         "https://publisher.example/article")


if __name__ == "__main__":
    unittest.main()
