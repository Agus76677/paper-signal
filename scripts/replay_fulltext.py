"""Rebuild only the backfill DOI failures of a specific run from its own catalog and log."""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.common import load_config, write_json_atomic
from scripts.fetch_papers import filter_and_score
from scripts.retry_fulltext_sources import read_cohort


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run")
    parser.add_argument("--log", type=Path)
    parser.add_argument("--commit")
    parser.add_argument("--output", type=Path, default=Path("work/candidates.json"))
    a = parser.parse_args()
    if not a.run.isdigit():
        parser.error("Expected a numeric Actions run ID")
    log = a.log or Path("work") / ("replay-" + a.run + ".log")
    if not a.log:
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("wb") as out:
            subprocess.run(["gh", "run", "view", a.run, "--log"], stdout=out, check=True)
    commit = a.commit or subprocess.check_output(["gh", "run", "view", a.run, "--json", "headSha", "-q", ".headSha"], text=True).strip()
    cohort = read_cohort(log, commit, a.run)
    config = load_config()
    papers = []
    for entry in cohort["papers"]:
        paper = {k: v for k, v in entry.items() if not k.startswith("original_")}
        if filter_and_score(paper, config):
            paper["reading_track"] = "backfill"
            papers.append(paper)
    if not papers:
        raise ValueError("No identifiable backfill failure in this run")
    write_json_atomic(a.output, {"source_run": a.run, "source_commit": commit, "replay": True,
                                 "count": len(papers), "papers": papers})
    print(f"Recovered {len(papers)} candidates from run {a.run} at {commit[:12]}")


if __name__ == "__main__":
    main()
