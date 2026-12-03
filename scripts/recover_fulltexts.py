#!/usr/bin/env python3
"""Manual private full-text recovery; intentionally not called by daily Actions.

The installed auto-paper-download CLI handles DOI discovery. This companion
validates/imports its PDFs or fetches an explicitly identified public PDF with
the same persistent rate-limit ledger, then reuses Paper Signal extraction.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import tempfile
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
LIBRARY = Path(os.getenv("PAPER_SIGNAL_PRIVATE_LIBRARY", ROOT / "private-library")).resolve()
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts.common import canonical_key, load_config, make_session, write_json_atomic
from scripts.pdf_identity import validate_pdf
from scripts.paper_links import download_pdf


def private_path(path: Path, library: Path = LIBRARY) -> Path:
    path = path.resolve()
    if not path.is_relative_to(library.resolve()):
        raise ValueError("Output must remain inside the private library")
    return path


def library_slug(paper: dict) -> str:
    key = canonical_key(paper)
    raw = key[4:] if key.startswith("doi:") else key
    return re.sub(r"[^a-zA-Z0-9._-]", "_", raw)


def save_verified(path: Path, paper: dict, source: dict, library: Path = LIBRARY) -> dict:
    checks = validate_pdf(path, paper)
    slug = library_slug(paper)
    dest = private_path(library / "papers" / slug / (checks["sha256"] + ".pdf"), library)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if path.resolve() != dest:
        if not dest.exists():
            with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as f:
                temporary = Path(f.name)
            try:
                shutil.copyfile(path, temporary)
                if hashlib.sha256(temporary.read_bytes()).hexdigest() != checks["sha256"]:
                    raise ValueError("PDF changed during import")
                os.replace(temporary, dest)
            finally:
                temporary.unlink(missing_ok=True)
        elif hashlib.sha256(dest.read_bytes()).hexdigest() != checks["sha256"]:
            raise ValueError("existing library file hash mismatch")
    receipt = {"schema_version": 1, "paper": paper, "source": source,
               "verification": checks, "pdf_path": str(dest),
               "verified_at": datetime.now(timezone.utc).isoformat(),
               "visibility": "private", "card_status": "pending_extraction"}
    out = private_path(library / "receipts" / slug / (checks["sha256"] + ".json"), library)
    write_json_atomic(out, receipt)
    return receipt


def enrich_private(receipt: dict, library: Path = LIBRARY) -> dict:
    if receipt.get("visibility") != "private":
        raise ValueError("Private source receipt required")
    path = private_path(Path(receipt["pdf_path"]), library)
    paper = receipt["paper"]
    checks = validate_pdf(path, paper)
    if checks["sha256"] != receipt["verification"]["sha256"]:
        raise ValueError("PDF changed since verification")
    config = load_config(ROOT / "config.yaml")
    assets = private_path(library / "preview/assets/papers", library)
    assets.mkdir(parents=True, exist_ok=True)
    from scripts.enrich_papers import extract_document
    source = {**receipt["source"], "sha256": checks["sha256"], "pages": checks["pages"]}
    enriched = extract_document(paper, path, source, config, library / "artifact-cache", assets)
    enriched.update(
                    visibility="private", ranking_status="pending_current_ranker",
                    notice="Images and evidence refer to this PDF version; not automatically published.")
    slug = library_slug(paper)
    write_json_atomic(library / "preview" / (slug + ".json"), enriched)
    receipt["card_status"] = "private_evidence_extracted_ranking_pending"
    write_json_atomic(library / "receipts" / slug / (checks["sha256"] + ".json"), receipt)
    return enriched


def fetch_public(paper: dict, url: str, version: str, version_evidence: str) -> dict:
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.username or parts.password:
        raise ValueError("An explicit public HTTPS PDF URL without credentials is required")
    from auto_paper_download.ratelimit import Ledger, install
    ledger = Ledger(LIBRARY / "tool-config/ledger.sqlite")
    session = make_session(load_config(ROOT / "config.yaml"))
    install(ledger, [session], channel=lambda: "oa")
    resolved = []
    session.hooks["response"].append(lambda response, *a, **kw: resolved.append(response.url))
    reservation = ledger.acquire("oa")
    source = {"route": "identified_public_pdf", "url": url, "version": version,
              "version_evidence": version_evidence,
              "downloaded_at": datetime.now(timezone.utc).isoformat()}
    slug = paper["identifiers"]["doi"].replace("/", "_")
    attempt = {"source": source}
    try:
        data = download_pdf(session, url)
        source["resolved_url"] = resolved[-1] if resolved else url
        staging = LIBRARY / "imports" / (hashlib.sha256(data).hexdigest() + ".pdf")
        staging.parent.mkdir(parents=True, exist_ok=True)
        if not staging.exists():
            staging.write_bytes(data)
        receipt = save_verified(staging, paper, source)
        ledger.record("oa", None, paper["identifiers"]["doi"], "ok", 200, len(data), url, reservation=reservation)
        attempt.update(status="verified", sha256=receipt["verification"]["sha256"])
        return receipt
    except Exception as exc:
        attempt.update(status="failed", reason=str(exc))
        ledger.record("oa", None, paper["identifiers"]["doi"], "fail", None, 0, type(exc).__name__, reservation=reservation)
        raise
    finally:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        write_json_atomic(LIBRARY / "receipts" / slug / ("public-attempt-" + stamp + ".json"), attempt)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--doi", required=True)
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--public-url")
    src.add_argument("--import-pdf", type=Path)
    parser.add_argument("--source-url", help="Actual source URL for a manually imported PDF")
    parser.add_argument("--version", required=True, choices=["preprint", "accepted_manuscript", "version_of_record", "unknown"])
    parser.add_argument("--version-evidence", required=True)
    parser.add_argument("--downloaded-at", help="Required for imports; ISO 8601 time from actual download")
    parser.add_argument("--enrich", action="store_true")
    args = parser.parse_args()
    cohort = json.loads((LIBRARY / "receipts/cohort.json").read_text(encoding="utf-8"))
    papers = [p for p in cohort["papers"] if p["identifiers"]["doi"].lower() == args.doi.lower()]
    if len(papers) != 1:
        parser.error("DOI must be one of the restored failed candidates")
    if args.public_url:
        receipt = fetch_public(papers[0], args.public_url, args.version, args.version_evidence)
    else:
        if not args.source_url or not args.downloaded_at:
            parser.error("Imports require --source-url and --downloaded-at")
        when = datetime.fromisoformat(args.downloaded_at.replace("Z", "+00:00"))
        if when.tzinfo is None:
            parser.error("--downloaded-at must contain a timezone")
        receipt = save_verified(args.import_pdf, papers[0], {
            "route": "manual_import", "url": args.source_url,
            "version": args.version, "version_evidence": args.version_evidence,
            "downloaded_at": when.isoformat()})
    if args.enrich:
        enrich_private(receipt)
    print(json.dumps({"pdf_path": receipt["pdf_path"], "verification": receipt["verification"],
                      "card_status": receipt["card_status"]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
