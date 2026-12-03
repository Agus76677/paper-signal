"""Prevent private full-text derivatives from entering public output trees."""
from __future__ import annotations
import os
from pathlib import Path

PRIVATE_ROOT = Path(os.getenv("PAPER_SIGNAL_PRIVATE_LIBRARY", Path(__file__).resolve().parents[1] / "private-library")).resolve()


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def require_private_output(payload: dict, output: Path, source: Path | None = None) -> None:
    private = payload.get("visibility") == "private" or any(
        p.get("visibility") == "private" for p in payload.get("papers", [])
    )
    if source is not None and _inside(source, PRIVATE_ROOT):
        private = True
    if private and not _inside(output, PRIVATE_ROOT):
        raise ValueError("Private full-text material must stay in private-library; refusing public output")
