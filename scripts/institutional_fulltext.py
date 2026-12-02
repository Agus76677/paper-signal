"""Private publisher/TDM and opt-in Chrome access using the installed paper-download tool."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from urllib.parse import urlsplit
from urllib.parse import quote

from auto_paper_download.downloader import download_from_dois, load_env_file
from auto_paper_download.ratelimit import Ledger
from auto_paper_download.real_browser import RealBrowser

from scripts.common import iso_utc, now_utc, write_json_atomic
from scripts.configure_harvester import normalize_connection
from scripts.public_fulltext import shareable_url
from scripts.recover_fulltexts import save_verified

PILOT = "10.1109/tcad.2026.3710868"


def identifier(paper):
    doi = (paper.get("identifiers", {}).get("doi") or "").lower()
    if not re.fullmatch(r"10\.\d{4,9}/[a-z0-9._;()/:-]+", doi) or ".." in doi:
        raise ValueError("Invalid DOI")
    return doi


class LibraryChrome(RealBrowser):
    """Use the upstream extension protocol. On Windows, pass JS arguments directly to Node."""
    def _run(self, *args, timeout=90):
        if args and args[0] == "goto" and getattr(self, "publisher_landing", None):
            args = ("goto", self.publisher_landing)
        cli = Path(self.cli or "")
        if os.name != "nt" or cli.suffix.lower() != ".cmd":
            return super()._run(*args, timeout=timeout)
        entry = cli.parent.parent / "@playwright/cli/playwright-cli.js"
        node = shutil.which("node")
        if not node or not entry.is_file():
            raise RuntimeError("project Playwright CLI not installed")
        proc = subprocess.run([node, str(entry), "-s=" + self.session, *args], env=self._env(),
                              capture_output=True, encoding="utf-8", errors="replace", timeout=timeout)
        # Never log CLI output: a successful response contains the full PDF.
        return proc.stdout + proc.stderr


def publisher_landing(doi, ledger):
    """Use the deposited canonical publisher page. An authenticated resource portal may use its own host."""
    import requests
    from auto_paper_download.ratelimit import install
    with requests.Session() as session:
        install(ledger, [session], channel="oa")
        try:
            reply = session.get("https://api.crossref.org/works/" + quote(doi, safe="/"),
                                params={"mailto": os.getenv("CROSSREF_MAILTO", "")}, timeout=(5, 12))
            reply.raise_for_status()
            work = reply.json()["message"]
            url = work.get("resource", {}).get("primary", {}).get("URL", "")
            if work["DOI"].lower() == doi and shareable_url(url):
                return url
        except (requests.RequestException, ValueError, KeyError, RuntimeError):
            pass
    return "https://doi.org/" + doi


def publisher_version(pdf, doi):
    import fitz
    with fitz.open(pdf) as doc:
        text = " ".join(doc[0].get_text().split()).casefold().replace("’", "'")
    if ("author's version" in text or "author accepted manuscript" in text or
            ("accepted for publication" in text and "not been fully edited" in text)):
        return "accepted_manuscript", "The first page identifies the accepted author's version."
    if "version of record" in text or (doi.lower() in text and "date of publication" in text
            and re.search(r"ieee transactions on [a-z ,:]+, vol\.\s*\d+, no\.\s*\d+", text)):
        return "version_of_record", "Publisher copy identifies the version of record or the journal issue, date and article DOI on page 1."
    return "unknown", "Publisher supplied the file without an unambiguous version marker on page 1."


def setup(library):
    config = library / "tool-config"
    os.environ["AUTO_PAPER_HOME"] = str(config)
    if (config / ".env").exists():
        normalize_connection(config / ".env")
        load_env_file(config / ".env")
    return Ledger(config / "ledger.sqlite")


def browser_status(reason: str) -> str:
    s = reason.lower()
    if "could not attach" in s or "did not connect" in s:
        return "extension_not_connected"
    if "captcha" in s or "challenge" in s:
        return "publisher_challenge"
    if "auth_redirect" in s or "not logged in" in s:
        return "institution_login_required"
    if "cooldown" in s or "cap reached" in s:
        return "cooldown_or_limit"
    if "http 401" in s or "http 403" in s:
        return "publisher_denied_access"
    if "not a pdf" in s or "no pdf link" in s:
        return "no_pdf_in_publisher_page"
    if "token not set" in s or "cli not found" in s:
        return "extension_not_configured"
    return "browser_unavailable"


def check_cooldown(doi, paper, ledger):
    hosts = {urlsplit(paper.get("url", "")).hostname, urlsplit(paper.get("pdf_url", "")).hostname,
             {"10.1109": "ieeexplore.ieee.org", "10.23919": "ieeexplore.ieee.org",
              "10.1145": "dl.acm.org"}.get(doi.split("/")[0]), "browser:" + doi.split("/")[0]}
    return any(ledger.cooling(h) for h in hosts if h)


def acquire_private(paper, library, ledger, allow_browser):
    doi = identifier(paper)
    slug = doi.replace("/", "_")
    base = library / "imports"
    stamp = now_utc().strftime("%Y%m%dT%H%M%S%fZ")
    receipt_path = library / "receipts" / slug / "downloads" / (stamp + ".json")
    outcome = {"doi": doi, "at": iso_utc(now_utc()), "status": "no_private_route", "route": "none"}

    def accept(path, route, url):
        official = "https://doi.org/" + doi
        version, evidence = publisher_version(path, doi)
        src = {"route": route, "url": url if url and shareable_url(url) else official,
               "record": official, "version": version, "version_evidence": evidence,
               "downloaded_at": iso_utc(now_utc())}
        result = save_verified(path, paper, src, library)
        outcome.update(status="verified", route=route, sha256=result["verification"]["sha256"])
        return result

    try:
        if check_cooldown(doi, paper, ledger):
            outcome["status"] = "cooldown_or_limit"
            return None, outcome
        from auto_paper_download.downloader import classify_publisher
        publisher = (classify_publisher(doi) or "").casefold()
        keys = {"wiley": "WILEY_TDM_TOKEN", "springer": "SPRINGER_API_KEY", "elsevier": "ELSEVIER_API_KEY"}
        if any(k in publisher and os.getenv(key) for k, key in keys.items()):
            outcome["route"] = "authorized_api"
            # A new directory avoids assigning new provenance to an old file.
            folder = base / "api" / stamp
            stream = download_from_dois(dois=[doi], output_dir=folder, load_env=False, ledger=ledger)
            for path in stream:
                if path.suffix == ".pdf" and path.parent.name == path.stem:
                    return accept(path, "authorized_api", ""), outcome
        if not allow_browser:
            return None, outcome
        outcome["route"] = "institution_chrome"
        browser = LibraryChrome(session="paper-signal-library", ledger=ledger)
        browser.publisher_landing = publisher_landing(doi, ledger)
        ready, why = browser.available()
        if not ready:
            outcome["status"] = browser_status(why)
            return None, outcome
        try:
            result = browser.download(doi, base / "institution" / slug / stamp)
            if result.status == "ok" and result.saved_path:
                return accept(result.saved_path, "institution_chrome", result.url), outcome
            outcome["status"] = ("cooldown_or_limit" if result.status == "rate_limited"
                                 else browser_status(result.reason or result.status))
            if result.http is not None:
                outcome["http_status"] = result.http
        finally:
            browser.detach()
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        outcome["status"] = "identity_or_pdf_invalid" if isinstance(exc, ValueError) else browser_status(str(exc))
    finally:
        outcome["finished_at"] = iso_utc(now_utc())
        outcome["retry_after"] = time.time() + 86400
        write_json_atomic(receipt_path, outcome)
    return None, outcome
