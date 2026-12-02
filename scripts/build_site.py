#!/usr/bin/env python3
"""Build the dependency-free static card feed from web/ and data/."""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.common import read_json, write_json_atomic  # noqa: E402
from scripts.private_library import require_private_output


def build_site(web_dir: Path, data_dir: Path, output_dir: Path) -> dict:
    if not (web_dir / "index.html").exists():
        raise FileNotFoundError(f"Missing web entrypoint: {web_dir / 'index.html'}")
    # Validate all privacy markers before copying even the first static asset.
    for source in [data_dir / "latest.json", *sorted((data_dir / "archive").glob("????-??-??.json"))]:
        payload = read_json(source, {})
        if isinstance(payload, dict):
            require_private_output(payload, output_dir, source)
    output_dir.mkdir(parents=True, exist_ok=True)
    for source in web_dir.rglob("*"):
        if not source.is_file():
            continue
        relative = source.relative_to(web_dir)
        target = output_dir / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)

    archive_source = data_dir / "archive"
    archive_target = output_dir / "data" / "archive"
    archive_target.mkdir(parents=True, exist_ok=True)
    issues: list[dict] = []
    for source in sorted(archive_source.glob("????-??-??.json"), reverse=True):
        payload = read_json(source, None)
        if not isinstance(payload, dict):
            raise ValueError(f"Invalid archive JSON: {source}")
        shutil.copy2(source, archive_target / source.name)
        issues.append(
            {
                "date": payload.get("date") or source.stem,
                "count": int(payload.get("count", 0)),
                "distribution": payload.get("distribution") or {"0": 0, "1": 0, "2": 0, "3": 0},
                "path": f"data/archive/{source.name}",
            }
        )

    latest = read_json(data_dir / "latest.json", None)
    if (data_dir / "assets").exists():
        shutil.copytree(data_dir / "assets", output_dir / "assets", dirs_exist_ok=True)
    if not isinstance(latest, dict):
        raise ValueError(f"Invalid latest JSON: {data_dir / 'latest.json'}")
    write_json_atomic(output_dir / "data" / "latest.json", latest)
    write_json_atomic(
        output_dir / "data" / "index.json",
        {
            "schema_version": 1,
            "latest_date": latest.get("date"),
            "issues": issues,
        },
    )
    (output_dir / ".nojekyll").touch()
    return {"issues": len(issues), "latest_count": int(latest.get("count", 0))}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--web-dir", default="web")
    parser.add_argument("--data-dir", default="data")
    parser.add_argument("--output-dir", default="docs")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    result = build_site(Path(args.web_dir), Path(args.data_dir), Path(args.output_dir))
    print(f"Built static site: {result['issues']} archive issue(s), {result['latest_count']} current card(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
