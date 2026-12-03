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
from scripts.common import canonical_key, iso_utc, load_config, now_utc, read_json, write_json_atomic
from scripts.enrich_papers import normalized_evidence
from scripts.institutional_fulltext import PILOT, acquire_private, identifier, setup, site_cooldown
from scripts.public_fulltext import PublicFulltexts
from scripts.rank_papers import persist_issue, validate_experiments
from scripts.recover_fulltexts import LIBRARY, enrich_private, library_slug, private_path, save_verified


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


def sync_manifests(queue_dir, repo, replay=False):
    # A failed fetch leaves previous work usable. A retry never mutates the Git checkout.
    def gh(*args):
        return subprocess.check_output(["gh", *args], encoding="utf-8", stderr=subprocess.DEVNULL, timeout=90)
    branch = gh("repo", "view", repo, "--json", "defaultBranchRef", "-q", ".defaultBranchRef.name").strip()
    name = "paper-signal-replay" if replay else "paper-signal-fulltext"
    data = json.loads(gh("api", f"repos/{repo}/actions/artifacts?name={name}&per_page=100"))
    for a in reversed(data["artifacts"]):
        run = a.get("workflow_run") or {}
        if a["expired"] or a["name"] != name or run.get("head_branch") != branch:
            continue
        if run.get("head_repository_id") != run.get("repository_id") or int(a["size_in_bytes"]) > 16 * 1024**2:
            continue
        dest = queue_dir / f'{int(a["id"])}.json'
        if dest.exists():
            continue
        with tempfile.TemporaryDirectory(dir=queue_dir) as tmp:
            gh("run", "download", str(int(run["id"])), "-R", repo, "-n", a["name"], "-D", tmp)
            data = manifest(Path(tmp) / "fulltext-queue.json")
            if bool(data["public_issue"].get("source_meta", {}).get("replay")) != replay:
                raise ValueError("Wrong manifest type")
            write_json_atomic(dest, data)


def prepare_queue(args, queue_dir, repo):
    if args.manifest:
        m = manifest(args.manifest)
        if bool(m["public_issue"].get("source_meta", {}).get("replay")) != args.replay:
            raise ValueError("Replay manifests must use --replay and daily manifests must use the daily library")
        write_json_atomic(queue_dir / (m["date"] + ".json"), m)

    if not args.manifest or getattr(args, "sync_history", False):
        try:
            sync_manifests(queue_dir, repo, args.replay)
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            print("GitHub queue sync deferred:", type(exc).__name__, file=sys.stderr)
            if not list(queue_dir.glob("*.json")):
                return 2
    return 0


def verified_receipt(library, paper, desired="", institution_only=False):
    folder = library / "receipts" / library_slug(paper)
    receipts = []
    for p in folder.glob("*.json"):
        if not re.fullmatch("[a-f0-9]{64}", p.stem):
            continue
        r = read_json(p)
        if institution_only and r["source"]["route"] not in {"institution_chrome", "institution_cloud_browser"}:
            continue
        verified = r["verification"]
        path = private_path(Path(r["pdf_path"]), library)
        if (not desired or desired == p.stem) and verified.get("all_pages_parsed") and path.is_file() and verified.get("sha256") == p.stem:
            receipts.append(r)
    for r in sorted(receipts, key=lambda v: v["verified_at"], reverse=True):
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
                own_result = re.search(r"\b(?:our|we|this work|proposed (?:design|architecture|implementation))\b", sentence, re.I)
                if metric and own_result and 30 <= len(sentence) <= 300 and not re.search(r"\[\d+\]|et al\.", sentence):
                    rows.append({"metric": "原文报告值", "value": metric[0], "conditions": sentence,
                                 "baseline": "", "evidence_quote": sentence, "evidence_id": e["id"]})
                    break
            if len(rows) >= 3:
                break
    return validate_experiments(rows, enriched)[0]


def read_caption(figure):
    """A local reading guide based on named elements in this particular caption."""
    caption = " ".join(figure.get("caption", "").split())
    cues = [(r"butterfly|蝶形", "沿蝶形单元的输入与输出辨认系数走向，并与正文的变换模式对照。"),
            (r"memory|bank|BRAM|buffer", "从存储器或缓冲区开始追踪读写端口，结合图例辨认哪些访问可以并行。"),
            (r"pipeline|data.?flow|datapath", "按箭头追踪一级输出进入下一级的位置，留意计算与数据传送的先后关系。"),
            (r"controller|control unit|instruction", "区分指令或控制信号与实际操作数，沿图中连接找到受控的运算模块。"),
            (r"architecture|block diagram|overview", "先辨认输入、运算单元和输出，再对照各模块间的连接阅读整体架构。")]
    guide = next((v for k, v in cues if re.search(k, caption, re.I)), "")
    return " ".join(x for x in [guide, caption] if x)


def make_private_card(paper, receipt, library, data_dir):
    digest = receipt["verification"]["sha256"]
    evidence_path = library / "preview" / (library_slug(paper) + ".json")
    e = read_json(evidence_path, {})
    if e.get("pdf_sha256") != digest or e.get("fulltext_provenance", {}).get("version") != receipt["source"]["version"] or not all((library / "preview" / f["path"]).is_file()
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
            fig["explanation"] = note or read_caption(fig)
        figs.append(fig)
    results = review.get("experiments", []) if same else pdf_experiments(review, e)
    artifacts = review.get("artifacts", []) if same else [
        {k: item[k] for k in ("url", "accessible", "checked_at", "license", "found_on_page") if k in item}
        for item in e.get("code_evidence", [])]
    paper_fields = {k: v for k, v in paper.items() if k not in {"review", "figure_notes", "fulltext_failures"}}
    if paper.get("review_basis") == "public_fulltext" and not same:
        return None  # A review of another PDF version cannot be attached to these figures.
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
    if prepare_queue(args, queue_dir, repo):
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
                has_doi = bool(p.get("identifiers", {}).get("doi"))
                if not has_doi and p.get("fulltext_status") != "available":
                    continue
                doi = identifier(p) if has_doi else canonical_key(p)
                receipt = verified_receipt(library, p, p.get("pdf_sha256", ""))
                public = p.get("fulltext_status") == "available"
                attempt = latest_attempt(library, doi) if has_doi else {}
                retry_at = attempt.get("retry_after", 0)
                if attempt.get("status") == "cooldown_or_limit":
                    retry_at = site_cooldown(doi, p, ledger) or retry_at
                if (not receipt and is_recent and outcomes.get(doi, {}).get("public_retry_after", 0) < time.time()):
                    pdf, source, failures = resolver.resolve(p)
                    if pdf and (not public or source["sha256"] == p.get("pdf_sha256")):
                        upstream = p.get("fulltext_provenance") or {}
                        if source["version"] == "unknown" and upstream.get("sha256") == source["sha256"]:
                            source.update(version=upstream.get("version", "unknown"), record=upstream.get("record", ""))
                        receipt = save_verified(pdf, p, source, library)
                    else:
                        outcomes[doi] = {"status": "public_copy_pending", "reasons": failures or ["version_changed"],
                                         "public_retry_after": time.time() + 3600}
                can_browse = args.institution and (pilot is not None or doi == PILOT)
                if (has_doi and not receipt and is_recent and not public and attempted < args.batch
                        and (can_browse or args.tdm)
                        and (time.time() >= retry_at or (due and doi == PILOT))):
                    receipt, attempt = acquire_private(p, library, ledger, can_browse)
                    if doi == PILOT:
                        due = False
                    if attempt["route"] != "none":
                        attempted += 1
                    if receipt and doi == PILOT and receipt["source"]["route"] in {"institution_chrome", "institution_cloud_browser"}:
                        pilot = receipt
                if receipt:
                    card = make_private_card(p, receipt, library, data_dir)
                    if card and doi not in seen_local:
                        pool[p["id"]] = card
                    outcomes[doi] = {"status": "verified", "route": receipt["source"]["route"],
                                     "sha256": receipt["verification"]["sha256"], "reviewed": bool(card)}
                elif attempt.get("status") and attempt["status"] != "no_private_route":
                    outcomes[doi] = {**outcomes.get(doi, {}), **attempt}
                else:
                    outcomes.setdefault(doi, {"status": "waiting_for_pilot" if not pilot else "queued"})
            issue = persist_issue(list(pool.values()), config, data_dir, base / "seen.json", day,
                                  m["generated_at"], m["public_issue"]["ranking"], False,
                                  source_meta={"local_library": True, "replay": args.replay})
            public_ids = {p["id"] for p in m["public_issue"]["papers"]}
            seen_local.update(p.get("identifiers", {}).get("doi") or canonical_key(p) for p in issue["papers"] if p["id"] not in public_ids)
            for selected in issue["papers"]:
                doi = (selected.get("identifiers") or {}).get("doi")
                if doi in outcomes:
                    outcomes[doi]["selected_date"] = day
                    digest = outcomes[doi].get("sha256")
                    if digest:
                        path = library / "receipts" / library_slug(selected) / (digest + ".json")
                        if path.is_file():
                            receipt = read_json(path)
                            receipt["card_status"] = "selected_for_private_replay" if args.replay else "selected_for_private_daily"
                            receipt["card_issue"] = day
                            write_json_atomic(path, receipt)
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
    p.add_argument("--sync-history", action="store_true",
                   help="Also import retained full-text queue artifacts from GitHub Actions")
    p.add_argument("--replay", action="store_true", help="Build a separate private preview")
    p.add_argument("--institution", action="store_true", help="Use the opted-in Chrome extension")
    p.add_argument("--tdm", action="store_true", help="Try configured publisher API grants")
    p.add_argument("--retry-pilot", action="store_true", help="Retry the pilot after a login/config repair; ledger still applies")
    p.add_argument("--batch", type=int, default=3)
    args = p.parse_args()
    with single_worker(LIBRARY / "tool-config/worker.lock") as acquired:
        if not acquired:
            return 0
        result = run(args)
        if args.replay and result == 0 and (LIBRARY / "receipts/cohort.json").is_file():
            from scripts.report_fulltext_recovery import main as update_recovery_report
            update_recovery_report()
        return result


if __name__ == "__main__":
    raise SystemExit(main())
