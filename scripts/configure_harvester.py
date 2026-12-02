"""Normalize a shell assignment pasted into the local extension-token field."""
from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = "PLAYWRIGHT_MCP_EXTENSION_TOKEN"


def normalize_connection(path: Path) -> bool:
    raw = path.read_text(encoding="utf-8")
    pattern = rf"(?m)^({NAME}=)[\"']?(?:export )?{NAME}=[\"']?([A-Za-z0-9_-]{{43}})[\"']*[ \t]*$"
    fixed, count = re.subn(pattern, r"\1\2", raw)
    if not count:
        return False
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as f:
        f.write(fixed)
        name = f.name
    try:
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)
    return True


if __name__ == "__main__":
    changed = normalize_connection(ROOT / "private-library/tool-config/.env")
    print("Local connection format corrected." if changed else "Local connection format unchanged.")
