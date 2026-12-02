"""Resolve an issue candidate to one verified public PDF using the harvester's OA clients."""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import requests

from scripts.common import canonical_key, iso_utc, normalize_title, now_utc, read_json, write_json_atomic
from scripts.paper_links import download_pdf, landing_pdf, public_mirror_pdf
from scripts.pdf_identity import validate_pdf

VERSIONS = {"submittedVersion": "preprint", "acceptedVersion": "accepted_manuscript",
            "publishedVersion": "version_of_record", "am": "accepted_manuscript", "vor": "version_of_record"}
MAX_BYTES = 35 * 1024 * 1024


def shareable_url(url: str) -> bool:
    """Only expose stable source URLs. Signed redirects and contact parameters stay private."""
    p = urlsplit(url)
    return bool(p.scheme == "https" and p.hostname and not p.username and not p.password
                and all(k.lower() in {"id", "articleid", "arnumber", "tp", "download", "version", "sequence",
                                      "isallowed", "filename"} for k, _ in parse_qsl(p.query)))


def basic_source(url: str, route: str, paper: dict) -> dict:
    doi = paper.get("identifiers", {}).get("doi", "")
    public = url if shareable_url(url) else ("https://doi.org/" + doi if doi else paper.get("url", ""))
    host = urlsplit(url).hostname
    preprint = host in {"eprint.iacr.org", "arxiv.org", "export.arxiv.org", "opencryptology.org"}
    return {"route": route, "url": public if shareable_url(public) else "",
            "version": "preprint" if preprint else "unknown", "record": public if preprint else ""}


def failure_code(exc: Exception) -> str:
    from auto_paper_download.ratelimit import LimitReached
    if isinstance(exc, LimitReached):
        return "cooldown_or_limit"
    if isinstance(exc, (requests.Timeout, TimeoutError)):
        return "timeout"
    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        return f"http_{exc.response.status_code}"
    msg = str(exc)
    if re.search(r"identity_mismatch|hash_mismatch", msg):
        return "identity_mismatch"
    status = re.search(r"\b(401|403|404|405|429|5\d\d)\b", msg)
    if status:
        return "http_" + status[1]
    if isinstance(exc, requests.RequestException):
        return "network_error"
    if "not a PDF" in msg or "not_pdf" in msg:
        return "not_pdf"
    return "no_verified_copy"


class SourceSession(requests.Session):
    """Capture which location/version supplied the selected bytes, without logging API secrets."""
    def __init__(self, config, ledger):
        super().__init__()
        from auto_paper_download.ratelimit import install
        self.headers["User-Agent"] = config["project"]["user_agent"]
        self.trust_env = os.getenv("PAPER_SIGNAL_DIRECT_NETWORK") != "1"
        self.locations = {}
        self.alternates = []
        self.last_pdf_url = ""
        self.hooks["response"].append(self.observe)
        install(ledger, [self], channel="oa")

    def request(self, method, url, **kwargs):
        # Limit each publisher request including those made by the upstream clients.
        kwargs["timeout"] = (5, 12)
        if urlsplit(url).hostname == "api.openalex.org" and os.getenv("OPENALEX_API_KEY"):
            kwargs["params"] = dict(kwargs.get("params") or {}, api_key=os.environ["OPENALEX_API_KEY"])
        return super().request(method, url, **kwargs)

    def observe(self, response, *args, **kwargs):
        if not response.ok:
            return
        host = urlsplit(response.url).hostname
        if host in {"api.openalex.org", "api.unpaywall.org", "api.crossref.org"}:
            if "json" not in response.headers.get("Content-Type", ""):
                return
            try:
                data = response.json()
            except ValueError:
                return
            if not isinstance(data, dict):
                return
            for location in (data.get("locations") or []) + (data.get("oa_locations") or []):
                if isinstance(location, dict):
                    url = location.get("pdf_url") or location.get("url_for_pdf")
                    version = VERSIONS.get(location.get("version"), "unknown")
                    self.locations[url] = version
                    if location.get("is_oa") or host == "api.unpaywall.org":
                        landing = location.get("landing_page_url") or location.get("url_for_landing_page") or ""
                        if (url and shareable_url(url)) or (landing and shareable_url(landing)):
                            self.alternates.append((url or "", landing, version))
            for entry in (data.get("message") or {}).get("link", []) if host == "api.crossref.org" else []:
                self.locations[entry.get("URL")] = VERSIONS.get(entry.get("content-version"), "unknown")
        elif response.request.method == "GET" and not response.is_redirect:
            self.last_pdf_url = response.url
            if int(response.headers.get("Content-Length") or 0) > MAX_BYTES:
                response.close()
                raise ValueError("PDF exceeds 35 MiB limit")
            original = response.iter_content

            def bounded(*args, **kwargs):
                size = 0
                for chunk in original(*args, **kwargs):
                    size += len(chunk)
                    if size > MAX_BYTES:
                        response.close()
                        raise ValueError("PDF exceeds 35 MiB limit")
                    yield chunk
            response.iter_content = bounded


class PublicFulltexts:
    def __init__(self, config: dict, cache: Path, state: Path, ledger_path: Path | None = None):
        from auto_paper_download.ratelimit import Ledger
        self.config, self.cache, self.state = config, cache, state
        self.options = config.get("fulltext", {})
        self.ledger = Ledger(ledger_path or Path(os.getenv("AUTO_PAPER_LEDGER") or state / "limits.sqlite"))
        self.session = SourceSession(config, self.ledger)
        self.cache.mkdir(parents=True, exist_ok=True)
        self.budget = float(self.options.get("doi_budget_seconds", 100))

    def close(self):
        self.session.close()
        self.ledger.db.close()

    def sources(self, paper, known, reasons):
        visited = set()
        for url in [paper.get("pdf_url"), *(paper.get("pdf_candidates") or []), known.get("url")]:
            if url and shareable_url(url) and url not in visited:
                visited.add(url)
                if url == known.get("url"):
                    yield {**known, "route": "verified_repository"}
                else:
                    yield basic_source(url, "direct", paper)
        for label, lookup in [("preprint_mirror", lambda: public_mirror_pdf(self.session, paper, self.config)),
                              ("landing_metadata", lambda: landing_pdf(self.session, paper))]:
            try:
                url = lookup()
                if url and shareable_url(url) and url not in visited:
                    visited.add(url)
                    yield basic_source(url, label, paper)
            except (requests.RequestException, RuntimeError, ValueError) as exc:
                reasons.append(label + "=" + failure_code(exc))

    def repository_sources(self, paper, doi):
        for pdf, record, version in self.session.alternates[:6]:
            if not pdf and shareable_url(record):
                try:
                    pdf = landing_pdf(self.session, {**paper, "url": record})
                except (requests.RequestException, RuntimeError, ValueError):
                    continue
            if pdf and shareable_url(pdf):
                yield {"url": pdf, "record": record if shareable_url(record) else "https://doi.org/" + doi,
                       "version": version, "route": "oa_repository"}
        # A separate, exact-DOI lookup can identify a public preprint or author's copy.
        response = self.session.get("https://api.semanticscholar.org/graph/v1/paper/DOI:" + doi,
                                    params={"fields": "title,externalIds,openAccessPdf"})
        response.raise_for_status()
        result = response.json()
        oa = result.get("openAccessPdf") or {}
        url = oa.get("url", "")
        if (isinstance(url, str) and shareable_url(url) and
                str((result.get("externalIds") or {}).get("DOI", "")).lower() == doi and
                normalize_title(result.get("title", "")) == normalize_title(paper["title"])):
            yield basic_source(url, "Semantic Scholar", paper)

    def resolve(self, paper: dict):
        """Return (verified cache path, source, failures). A miss is retried on a later run."""
        from auto_paper_download.clients import OpenAlexClient, UnpaywallClient, CrossrefClient
        from auto_paper_download.ratelimit import LimitReached
        doi = paper.get("identifiers", {}).get("doi", "").lower()
        known = self.options.get("public_copies", {}).get(doi, {})
        signature = json.dumps(["oa-locations-v2", canonical_key(paper), paper["title"], paper.get("authors"), paper.get("url"),
                                paper.get("pdf_url"), paper.get("pdf_candidates"), known], sort_keys=True)
        key = hashlib.sha256(signature.encode()).hexdigest()
        cached = self.cache / (key + ".pdf")
        previous = read_json(cached.with_suffix(".json"), {})
        if cached.exists() and previous and hashlib.sha256(cached.read_bytes()).hexdigest() == previous.get("sha256"):
            return cached, previous, []
        negative = self.state / "misses" / (key + ".json")
        miss = read_json(negative, {})
        if miss.get("retry_at", 0) > time.time():
            return None, {}, miss["reasons"]
        reasons = []
        try:
            reservation = self.ledger.acquire("oa")
        except LimitReached as exc:
            return None, {}, [failure_code(exc)]
        source = None
        try:
            with tempfile.TemporaryDirectory(dir=self.cache) as tmp:
                staging = Path(tmp) / "candidate.pdf"

                def accept(candidate):
                    checks = validate_pdf(staging, paper)
                    if candidate.get("sha256") and candidate["sha256"] != checks["sha256"]:
                        raise ValueError("hash_mismatch: pinned repository version changed")
                    record = {**candidate, "sha256": checks["sha256"], "pages": checks["pages"],
                              "downloaded_at": iso_utc(now_utc())}
                    staging.replace(cached)
                    write_json_atomic(cached.with_suffix(".json"), record)
                    return record

                for candidate in self.sources(paper, known, reasons):
                    try:
                        staging.write_bytes(download_pdf(self.session, candidate["url"]))
                        source = accept(candidate)
                        break
                    except (requests.RequestException, ValueError, RuntimeError, OSError) as exc:
                        reasons.append(candidate["route"] + "=" + failure_code(exc))
                contact = os.getenv("OPENALEX_MAILTO") or self.config.get("sources", {}).get("openalex_mailto")
                if doi and not source and contact and self.budget > 0:
                    start = time.monotonic()
                    self.session.alternates.clear()
                    visited = set()
                    try:
                        for cls, arg in [(OpenAlexClient, "mailto"), (UnpaywallClient, "email"), (CrossrefClient, "mailto")]:
                            if time.monotonic() - start >= self.budget:
                                reasons.append("doi_budget_deferred")
                                break
                            session = self.session
                            session.locations.clear()
                            session.last_pdf_url = ""
                            try:
                                client = cls(**{arg: contact}, session=session)
                                client.download_pdf(doi=doi, destination=staging, overwrite=True)
                                candidate = basic_source(session.last_pdf_url, cls.__name__.removesuffix("Client"), paper)
                                if session.last_pdf_url in session.locations:
                                    candidate.update(version=session.locations[session.last_pdf_url], record="https://doi.org/" + doi)
                                source = accept(candidate)
                                break
                            except (requests.RequestException, ValueError, RuntimeError, OSError) as exc:
                                reasons.append(cls.__name__.removesuffix("Client") + "=" + failure_code(exc))
                            if self.session.last_pdf_url:
                                visited.add(self.session.last_pdf_url)
                        if not source and time.monotonic() - start < self.budget:
                            try:
                                for alternative in self.repository_sources(paper, doi):
                                    if time.monotonic() - start >= self.budget:
                                        reasons.append("doi_budget_deferred")
                                        break
                                    if alternative["url"] in visited:
                                        continue
                                    visited.add(alternative["url"])
                                    try:
                                        staging.write_bytes(download_pdf(self.session, alternative["url"]))
                                        source = accept(alternative)
                                        break
                                    except (requests.RequestException, RuntimeError, ValueError, OSError) as exc:
                                        reasons.append(alternative["route"] + "=" + failure_code(exc))
                            except (requests.RequestException, RuntimeError, ValueError, OSError) as exc:
                                reasons.append("repository_lookup=" + failure_code(exc))
                    finally:
                        self.budget -= time.monotonic() - start
                elif doi and not source:
                    reasons.append("doi_budget_deferred" if contact else "contact_missing")
        finally:
            self.ledger.record("oa", None, doi, "ok" if source else "fail", note=(source or {}).get("route", ""),
                               reservation=reservation)
        if source:
            negative.unlink(missing_ok=True)
            return cached, source, []
        reasons = reasons or ["no_public_location"]
        if "doi_budget_deferred" not in reasons and "contact_missing" not in reasons:
            hours = self.options.get("retry_after_hours", 24)
            if any("timeout" in r or "network_error" in r for r in reasons):
                hours = min(hours, 1)
            write_json_atomic(negative, {"retry_at": time.time() + 3600 * hours, "reasons": reasons})
        return None, {}, reasons
