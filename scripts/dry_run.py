#!/usr/bin/env python3
"""Generate a populated local preview without network, API cost, or seen-state writes."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.common import ROOT, beijing_date, iso_utc, read_json, write_json_atomic  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serve", action="store_true", help="Start a local HTTP server after building")
    parser.add_argument("--port", type=int, default=8000)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    preview_root = (ROOT / "work" / "preview").resolve()
    work_root = (ROOT / "work").resolve()
    if work_root not in preview_root.parents:
        raise RuntimeError("Refusing to clean a preview path outside work/")
    if preview_root.exists():
        shutil.rmtree(preview_root)
    data_dir = preview_root / "data"
    docs_dir = preview_root / "docs"
    data_dir.mkdir(parents=True)

    fixture = read_json(ROOT / "tests" / "fixtures" / "mock_candidates.json", None)
    if not isinstance(fixture, dict):
        raise RuntimeError("Mock fixture is missing or invalid")
    current = datetime.now(timezone.utc)
    issue_date = beijing_date(current)
    fixture["fetched_at"] = iso_utc(current)
    for paper in fixture["papers"]:
        paper["published_date"] = issue_date
        paper["published_at"] = f"{issue_date}T00:00:00Z"
    # Offline fixtures deliberately have no illustrations. Real-paper previews
    # must use enrich_papers.py; never manufacture a diagram as paper content.
    for paper in fixture["papers"]:
        paper["figure"] = {"status": "unavailable", "reason": "离线语法样例不含论文图片；真实图表请查看实际日报。"}
        paper["fulltext_status"] = "unavailable"
    candidates = preview_root / "candidates.json"
    write_json_atomic(candidates, fixture)

    commands = [
        [
            sys.executable,
            str(ROOT / "scripts" / "rank_papers.py"),
            "--input",
            str(candidates),
            "--data-dir",
            str(data_dir),
            "--seen",
            str(ROOT / "data" / "seen_papers.json"),
            "--date",
            issue_date,
            "--mock",
            "--no-update-seen",
        ],
        [
            sys.executable,
            str(ROOT / "scripts" / "build_site.py"),
            "--web-dir",
            str(ROOT / "web"),
            "--data-dir",
            str(data_dir),
            "--output-dir",
            str(docs_dir),
        ],
        [
            sys.executable,
            str(ROOT / "scripts" / "notify_wechat.py"),
            "--data",
            str(data_dir / "latest.json"),
            "--config",
            str(ROOT / "config.yaml"),
            "--dry-run",
        ],
    ]
    for command in commands:
        subprocess.run(command, cwd=ROOT, check=True)

    print(f"\nPreview ready: {docs_dir}")
    print(f"Open with: {sys.executable} -m http.server {args.port} --directory \"{docs_dir}\"")
    print("seen_papers.json was not modified.")
    if args.serve:
        subprocess.run(
            [sys.executable, "-m", "http.server", str(args.port), "--directory", str(docs_dir)],
            cwd=ROOT,
            check=True,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
