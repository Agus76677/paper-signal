"""Sync public Actions manifests, retain verified PDFs and build the user's private card feed."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from urllib.parse import urljoin

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts.build_site import build_site
from scripts.common import iso_utc, load_config, now_utc, read_json, write_json_atomic
from scripts.enrich_papers import normalized_evidence
from scripts.institutional_fulltext import PILOT, acquire_private, identifier, setup
from scripts.public_fulltext import PublicFulltexts
from scripts.rank_papers import persist_issue, validate_experiments
from scripts.recover_fulltexts import LIBRARY, enrich_private, private_path, save_verified


@contextmanager
def single_worker(path):
    """OS releases this lock on crash, including when a scheduled job is interrupted."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as f:
        f.seek(0)
        if os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                yield False
                return
        else:
            import fcntl
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                yield False
                return
        yield True


def manifest(path):
    if path.stat().st_size > 16 * 1024**2:
        raise ValueError("Oversized workflow manifest")
    m = read_json(path)
    if m.get("schema_version") != 1 or not isinstance(m.get("candidates"), list) or len(m["candidates"]) > 500:
        raise ValueError("Invalid public candidate manifest")
    if date.fromisoformat(m["date"]).isoformat() != m["date"] or m["public_issue"]["date"] != m["date"]:
        raise ValueError("Invalid issue date")
    return m


def sync_manifests(queue_dir, repo):
    # A failed fetch leaves previous work usable. A retry never mutates the Git checkout.
    def gh(*args):
        return subprocess.check_output(["gh", *args], encoding="utf-8", stderr=subprocess.DEVNULL, timeout=90)
    branch = gh("repo", "view", repo, "--json", "defaultBranchRef", "-q", ".defaultBranchRef.name").strip()
    data = json.loads(gh("api", f"repos/{repo}/actions/artifacts?name=paper-signal-fulltext&per_page=100"))
    for a in reversed(data["artifacts"]):
        run = a.get("workflow_run") or {}
        if a["expired"] or a["name"] != "paper-signal-fulltext" or run.get("head_branch") != branch:
            continue
        if run.get("head_repository_id") != run.get("repository_id") or int(a["size_in_bytes"]) > 16 * 1024**2:
            continue
        dest = queue_dir / f'{int(a["id"])}.json'
        if dest.exists():
            continue
        with tempfile.TemporaryDirectory(dir=queue_dir) as tmp:
            gh("run", "download", str(int(run["id"])), "-R", repo, "-n", a["name"], "-D", tmp)
            data = manifest(Path(tmp) / "fulltext-queue.json")
            write_json_atomic(dest, data)


def verified_receipt(library, paper, desired="", institution_only=False):
    doi = identifier(paper)
    folder = library / "receipts" / doi.replace("/", "_")
    receipts = []
    for p in folder.glob("*.json"):
        if not re.fullmatch("[a-f0-9]{64}", p.stem):
            continue
        r = read_json(p)
        if institution_only and r["source"]["route"] != "institution_chrome":
            continue
        verified = r["verification"]
        path = private_path(Path(r["pdf_path"]), library)
        if verified.get("all_pages_parsed") and path.is_file() and verified.get("sha256") == p.stem:
            receipts.append(r)
    for r in sorted(receipts, key=lambda v: (v["verification"]["sha256"] == desired, v["verified_at"]), reverse=True):
        if hashlib.sha256(Path(r["pdf_path"]).read_bytes()).hexdigest() == r["verification"]["sha256"]:
            return r
    return None


def latest_attempt(library, doi):
    paths = sorted((library / "receipts" / doi.replace("/", "_") / "downloads").glob("*.json"))
    return read_json(paths[-1]) if paths else {}


def pdf_experiments(review, enriched):
    """Match public measurements against the acquired version; also keep verifiable PDF measurements."""
    evidence = [e for e in enriched["evidence"] if e["page"]]
    rows = []
    for row in review.get("experiments", []):
        quote = normalized_evidence(row.get("evidence_quote", ""))
        match = next((e for e in evidence if quote and quote in normalized_evidence(e["text"])), None)
        if match:
            rows.append({**row, "evidence_id": match["id"]})
    if not rows:
        units = re.compile(r"\b\d+(?:\.\d+)?\s*(?:MHz|GHz|LUTs?|DSPs?|BRAMs?|cycles|µs|μs|ms|mW)\b", re.I)
        for e in evidence:
            for sentence in re.split(r"(?<=[.!?])\s+", normalized_evidence(e["text"])):
                metric = units.search(sentence)
                if metric and 30 <= len(sentence) <= 300 and not re.search(r"\[\d+\]|et al\.", sentence):
                    rows.append({"metric": "原文报告值", "value": metric[0], "conditions": sentence,
                                 "baseline": "", "evidence_quote": sentence, "evidence_id": e["id"]})
                    break
            if len(rows) >= 3:
                break
    return validate_experiments(rows, enriched)[0]


def make_private_card(paper, receipt, library, data_dir):
    digest = receipt["verification"]["sha256"]
    doi = identifier(paper)
    evidence_path = library / "preview" / (doi.replace("/", "_") + ".json")
    e = read_json(evidence_path, {})
    if e.get("pdf_sha256") != digest or not all((library / "preview" / f["path"]).is_file()
            for f in e.get("figures", []) if f.get("status") == "available"):
        e = enrich_private(receipt, library)
    review = paper.get("review")
    if not review:
        return None
    same = digest == paper.get("pdf_sha256") and paper.get("review_basis") == "public_fulltext"
    figs = []
    for figure in e["figures"]:
        fig = {k: v for k, v in figure.items() if k != "context"}
        if fig.get("status") == "available":
            name = Path(fig["path"]).name
            src = private_path(library / "preview/assets/papers" / name, library)
            dest = data_dir / "assets/papers" / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            if not dest.exists():
                shutil.copy2(src, dest)
            note = paper.get("figure_notes", {}).get(fig["id"]) if same else None
            fig["explanation"] = note or fig.get("caption", "")
        figs.append(fig)
    results = review.get("experiments", []) if same else pdf_experiments(review, e)
    artifacts = review.get("artifacts", []) if same else [
        {k: item[k] for k in ("url", "accessible", "checked_at", "license", "found_on_page") if k in item}
        for item in e.get("code_evidence", [])]
    paper_fields = {k: v for k, v in paper.items() if k not in {"review", "figure_notes", "fulltext_failures"}}
    return {**paper_fields, **review, "visibility": "private", "fulltext_status": "available",
            "review_basis": "public_fulltext" if same else paper.get("review_basis", "public_abstract"),
            "pdf_url": "pdf/" + digest + ".pdf", "pdf_sha256": digest, "pdf_pages": receipt["verification"]["pages"],
            "fulltext_provenance": receipt["source"], "figures": figs, "figure": figs[0], "experiments": results,
            "experiment_status": "reported" if results else "not_reported", "artifacts": artifacts}


def run(args):
    config = load_config()
    library = LIBRARY
    base = library / ("replay" if args.replay else "daily")
    queue_dir = base / "queues"
    queue_dir.mkdir(parents=True, exist_ok=True)
    repo = args.repo
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        raise ValueError("Expected GitHub owner/repository")
    if args.manifest:
        m = manifest(args.manifest)
        if bool(m["public_issue"].get("source_meta", {}).get("replay")) != args.replay:
            raise ValueError("Replay manifests must use --replay and daily manifests must use the daily library")
        write_json_atomic(queue_dir / (m["date"] + ".json"), m)
    elif not args.replay:
        try:
            sync_manifests(queue_dir, repo)
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            print("GitHub queue sync deferred:", type(exc).__name__, file=sys.stderr)
            if not list(queue_dir.glob("*.json")):
                return 2
    latest_by_date = {}
    for p in queue_dir.glob("*.json"):
        m = manifest(p)
        if m["generated_at"] >= latest_by_date.get(m["date"], {}).get("generated_at", ""):
            latest_by_date[m["date"]] = m
    if not latest_by_date:
        print("Waiting for the next daily Actions manifest.")
        return 0
    ledger = setup(library)
    resolver = PublicFulltexts(config, library / "imports/public-cache", library / "tool-config/oa-state", ledger.path)
    outcomes = read_json(base / "status.json", {}).get("papers", {})
    pilot = verified_receipt(library, {"identifiers": {"doi": PILOT}}, institution_only=True)
    due = args.retry_pilot
    attempted = 0
    site = "https://" + repo.split("/")[0].lower() + ".github.io/" + repo.split("/")[1] + "/"
    data_dir = base / "data"
    seen_local = set()
    try:
        for day, m in sorted(latest_by_date.items()):
            is_recent = day in sorted(latest_by_date)[-14:]
            pool = {}
            for item in m["public_issue"]["papers"]:
                # Figures of an official issue can be opened before the local download finishes.
                item = dict(item)
                for f in item.get("figures", []):
                    if f.get("path"):
                        f["path"] = urljoin(site, f["path"])
                if item.get("figures"):
                    item["figure"] = item["figures"][0]
                if not args.replay or not item.get("identifiers", {}).get("doi"):
                    pool[item["id"]] = item
            for p in sorted(m["candidates"], key=lambda x: x.get("identifiers", {}).get("doi") != PILOT):
                if not p.get("identifiers", {}).get("doi"):
                    continue
                doi = identifier(p)
                receipt = verified_receipt(library, p, p.get("pdf_sha256", ""))
                public = p.get("fulltext_status") == "available"
                attempt = latest_attempt(library, doi)
                if (not receipt and public and is_recent and outcomes.get(doi, {}).get("public_retry_after", 0) < time.time()):
                    pdf, source, failures = resolver.resolve(p)
                    if pdf:
                        receipt = save_verified(pdf, p, source, library)
                    else:
                        outcomes[doi] = {"status": "public_copy_pending", "reasons": failures,
                                         "public_retry_after": time.time() + 3600}
                can_browse = args.institution and (pilot is not None or doi == PILOT)
                if (not receipt and is_recent and not public and attempted < args.batch
                        and (can_browse or args.tdm)
                        and (time.time() >= attempt.get("retry_after", 0) or (due and doi == PILOT))):
                    receipt, attempt = acquire_private(p, library, ledger, can_browse)
                    if doi == PILOT:
                        due = False
                    if attempt["route"] != "none":
                        attempted += 1
                    if receipt and doi == PILOT and receipt["source"]["route"] == "institution_chrome":
                        pilot = receipt
                if receipt:
                    card = make_private_card(p, receipt, library, data_dir)
                    if card and doi not in seen_local:
                        pool[p["id"]] = card
                    outcomes[doi] = {"status": "verified", "route": receipt["source"]["route"],
                                     "sha256": receipt["verification"]["sha256"], "reviewed": bool(card)}
                elif attempt.get("status") and attempt["status"] != "no_private_route":
                    outcomes[doi] = attempt
                else:
                    outcomes.setdefault(doi, {"status": "waiting_for_pilot" if not pilot else "queued"})
            issue = persist_issue(list(pool.values()), config, data_dir, base / "seen.json", day,
                                  m["generated_at"], m["public_issue"]["ranking"], False,
                                  source_meta={"local_library": True, "replay": args.replay})
            public_ids = {p["id"] for p in m["public_issue"]["papers"]}
            seen_local.update(p["identifiers"]["doi"] for p in issue["papers"] if p["id"] not in public_ids)
            for selected in issue["papers"]:
                doi = (selected.get("identifiers") or {}).get("doi")
                if doi in outcomes:
                    outcomes[doi]["selected_date"] = day
        build_site(ROOT / "web", data_dir, base / "site")
        write_json_atomic(base / "status.json", {"updated_at": iso_utc(now_utc()), "institution_pilot_verified": bool(pilot),
                                              "papers": outcomes, "latest_date": max(latest_by_date)})
    finally:
        ledger.db.close()
        resolver.close()
    print("Private feed:", len(latest_by_date), "issue(s);", sum(v["status"] == "verified" for v in outcomes.values()),
          "verified DOI(s); institutional pilot", "verified" if pilot else "pending")
    return 0


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo", default="Agus76677/paper-signal")
    p.add_argument("--manifest", type=Path)
    p.add_argument("--replay", action="store_true", help="Build a separate private preview")
    p.add_argument("--institution", action="store_true", help="Use the opted-in Chrome extension")
    p.add_argument("--tdm", action="store_true", help="Try configured publisher API grants")
    p.add_argument("--retry-pilot", action="store_true", help="Retry the pilot after a login/config repair; ledger still applies")
    p.add_argument("--batch", type=int, default=3)
    args = p.parse_args()
    with single_worker(LIBRARY / "tool-config/worker.lock") as acquired:
        return run(args) if acquired else 0


if __name__ == "__main__":
    raise SystemExit(main())
