#!/usr/bin/env python3
"""Restore failed candidates from an exact run, then try the installed OA/TDM CLI.

Manual only, no notifications, no browser automation, no public output.
All network/download rate limits remain enforced by the upstream ledger.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import runpy
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parents[1]
LIBRARY = ROOT / "private-library"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts.common import write_json_atomic
from scripts.recover_fulltexts import private_path


def read_cohort(log: Path, commit: str, run: str) -> dict:
    if not re.fullmatch(r"[0-9a-f]{40}", commit) or not run.isdigit():
        raise ValueError("Require a full Git commit hash and numeric GitHub run ID")
    text = log.read_text(encoding="utf-8-sig")
    dois = list(dict.fromkeys(re.findall(r"Enriched doi:(\S+): PDF=unavailable", text)))
    catalog_bytes = subprocess.check_output(["git", "show", f"{commit}:data/backfill_catalog.json"], cwd=ROOT)
    catalog = json.loads(catalog_bytes)["papers"]
    papers = []
    for doi in dois:
        matches = [p for p in catalog if p.get("identifiers", {}).get("doi", "").lower() == doi.lower()]
        if len(matches) != 1:
            raise ValueError(f"Cannot unambiguously restore {doi} from the specified commit")
        p = dict(matches[0], id="doi:" + doi)
        warnings = [line.split("WARNING ", 1)[1] for line in text.splitlines()
                    if "WARNING PDF unavailable for doi:" + doi + ":" in line]
        p["original_failure"] = "; ".join(warnings) if warnings else "日志仅记录 PDF=unavailable；无更细异常，不能据此认定无机构订阅权限"
        p["original_log_lines"] = [i for i, line in enumerate(text.splitlines(), 1)
            if "doi:" + doi + ":" in line and ("PDF=unavailable" in line or "WARNING PDF unavailable" in line)]
        papers.append(p)
    return {"source_run": int(run), "source_commit": commit,
              "log_sha256": hashlib.sha256(log.read_bytes()).hexdigest(),
              "catalog_sha256": hashlib.sha256(catalog_bytes).hexdigest(), "papers": papers}


def restore(log: Path, commit: str, run: str) -> dict:
    result = read_cohort(log, commit, run)
    target = LIBRARY / "receipts/cohort.json"
    if target.exists() and json.loads(target.read_text(encoding="utf-8")) != result:
        raise ValueError("Existing cohort differs; preserve it and inspect the run selection before replacement")
    write_json_atomic(target, result)
    return result


def safe_url(url: str) -> str:
    parts = urlsplit(url)
    # Preserve source-identifying query values, never auth tokens/contacts.
    allowed = {"id", "arnumber", "version", "download", "articleNumber"}
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query) if k in allowed])
    return urlunsplit((parts.scheme, parts.hostname or "", parts.path, query, ""))


def worker(doi: str, destination: Path) -> None:
    import requests
    destination = private_path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    os.environ["AUTO_PAPER_HOME"] = str(LIBRARY / "tool-config")
    # Never attach to an authenticated browser from this worker.
    original_send = requests.Session.send

    def send(self, request, **kwargs):
        record = {"at": datetime.now(timezone.utc).isoformat(), "requested_url": safe_url(request.url)}
        try:
            response = original_send(self, request, **kwargs)
            record.update(url=safe_url(response.url), status=response.status_code,
                          content_type=response.headers.get("Content-Type", ""))
            host = urlsplit(response.url).hostname
            if host in {"api.openalex.org", "api.unpaywall.org", "api.crossref.org"} and response.status_code == 200:
                try:
                    sequence = len(list(destination.glob("metadata-*.json")))
                    write_json_atomic(destination / f"metadata-{host}-{sequence:03d}.json", response.json())
                except (ValueError, requests.RequestException):
                    pass
            return response
        except Exception as exc:
            record["error"] = type(exc).__name__
            raise
        finally:
            with (destination / "http.jsonl").open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record) + "\n")

    requests.Session.send = send
    sys.argv = ["auto-paper-download", "get", doi, "-o", str(LIBRARY / "imports"),
                "--ledger", str(LIBRARY / "tool-config/ledger.sqlite"), "--json"]
    runpy.run_module("auto_paper_download", run_name="__main__")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--restore-log", type=Path)
    parser.add_argument("--source-commit")
    parser.add_argument("--source-run")
    parser.add_argument("--doi", action="append", help="Retry one or more already restored DOIs; omit to list")
    parser.add_argument("--all", action="store_true", help="Sequentially try the restored cohort")
    parser.add_argument("--retry", action="store_true", help="Explicit new attempt; still honors ledger cooldown/caps")
    parser.add_argument("--direct-network", action="store_true", help="Ignore machine HTTP proxy for public API requests")
    parser.add_argument("--worker", help=argparse.SUPPRESS)
    parser.add_argument("--receipt-dir", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        worker(args.worker, args.receipt_dir)
        return
    if args.restore_log:
        if not args.source_commit or not args.source_run:
            parser.error("Restoring requires --source-commit and --source-run")
        cohort = restore(args.restore_log, args.source_commit, args.source_run)
    else:
        cohort = json.loads((LIBRARY / "receipts/cohort.json").read_text(encoding="utf-8"))
    targets = {p["identifiers"]["doi"].lower(): p for p in cohort["papers"]}
    requested = list(targets) if args.all else [x.lower() for x in args.doi or []]
    if any(doi not in targets for doi in requested):
        parser.error("Only explicitly restored failed candidates can be retried")
    if not requested:
        for doi, p in targets.items():
            print(doi, p["title"])
        return
    for doi in dict.fromkeys(requested):
        folder = LIBRARY / "receipts" / doi.replace("/", "_")
        previous = [folder / "cli-result.json", *folder.glob("attempts/*/cli-result.json")]
        completed = []
        for path in previous:
            if path.exists():
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                    if data.get("requested") == 1:
                        completed.append(path)
                except ValueError:
                    pass
        if completed and not args.retry:
            print(f"Already attempted {doi}; inspect receipt or use --retry after cooldown")
            continue
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        destination = folder / "attempts" / stamp
        destination.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ, PYTHONUTF8="1", AUTO_PAPER_HOME=str(LIBRARY / "tool-config"), NOTIFICATIONS_ENABLED="false")
        if args.direct_network:
            env["NO_PROXY"] = "*"
        with (destination / "cli-result.json").open("w", encoding="utf-8") as out, (destination / "cli-stderr.log").open("w", encoding="utf-8") as err:
            proc = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--worker", doi,
                                   "--receipt-dir", str(destination)], stdout=out, stderr=err, env=env, cwd=ROOT)
        write_json_atomic(destination / "process.json", {"returncode": proc.returncode, "doi": doi})
        print(f"Completed source lookup for {doi}; PDF identity verification is still required")


if __name__ == "__main__":
    main()
