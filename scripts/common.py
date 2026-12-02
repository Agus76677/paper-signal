from __future__ import annotations

import hashlib
import html
import json
import os
import re
import tempfile
import time
import unicodedata
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Iterable

import requests
import yaml


ROOT = Path(__file__).resolve().parents[1]
BEIJING = timezone(timedelta(hours=8), name="Asia/Shanghai")
SPACE_RE = re.compile(r"\s+")
TAG_RE = re.compile(r"<[^>]+>")


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    config_path = Path(path) if path else ROOT / "config.yaml"
    with config_path.open("r", encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def read_json(path: str | Path, default: Any = None) -> Any:
    try:
        with Path(path).open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError:
        return default


def write_json_atomic(path: str | Path, payload: Any) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent)
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(temporary, target)
    except Exception:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def clean_text(value: Any) -> str:
    if value is None:
        return ""
    return SPACE_RE.sub(" ", html.unescape(str(value))).strip()


def html_to_text(value: Any) -> str:
    return clean_text(TAG_RE.sub(" ", html.unescape(str(value or ""))))


def normalize_title(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", clean_text(value)).casefold()
    normalized = re.sub(r"[^\w\u3400-\u9fff]+", " ", normalized, flags=re.UNICODE)
    return SPACE_RE.sub(" ", normalized).strip()


def title_hash(value: str) -> str:
    return hashlib.sha256(normalize_title(value).encode("utf-8")).hexdigest()[:24]


def normalize_doi(value: str | None) -> str:
    doi = clean_text(value).casefold()
    doi = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", doi)
    return doi.rstrip(" .")


def parse_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    text = clean_text(value)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = parsedate_to_datetime(text)
        except (TypeError, ValueError, OverflowError):
            try:
                parsed = datetime.combine(date.fromisoformat(text), datetime.min.time())
            except ValueError:
                return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def iso_utc(value: datetime | None) -> str:
    if value is None:
        return ""
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def beijing_date(value: datetime | None = None) -> str:
    return (value or now_utc()).astimezone(BEIJING).date().isoformat()


def compact_identifier(value: str | None) -> str:
    return clean_text(value).rstrip("/").rsplit("/", 1)[-1]


def paper_keys(paper: dict[str, Any]) -> list[str]:
    keys: set[str] = {f"title:{title_hash(paper.get('title', ''))}"}
    identifiers = paper.get("identifiers") or {}
    if identifiers.get("arxiv"):
        keys.add(f"arxiv:{identifiers['arxiv'].casefold()}")
    if identifiers.get("eprint"):
        keys.add(f"eprint:{identifiers['eprint'].casefold()}")
    if identifiers.get("doi"):
        keys.add(f"doi:{normalize_doi(identifiers['doi'])}")
    if identifiers.get("openalex"):
        keys.add(f"openalex:{compact_identifier(identifiers['openalex']).casefold()}")
    return sorted(key for key in keys if not key.endswith(":"))


def canonical_key(paper: dict[str, Any]) -> str:
    order = ("doi:", "arxiv:", "eprint:", "openalex:", "title:")
    keys = paper_keys(paper)
    for prefix in order:
        for key in keys:
            if key.startswith(prefix):
                return key
    return f"title:{title_hash(paper.get('title', ''))}"


def seen_key_set(seen_payload: dict[str, Any]) -> set[str]:
    output: set[str] = set()
    for key, record in (seen_payload.get("papers") or {}).items():
        output.add(key)
        output.update(record.get("keys") or [])
    return output


def reconstruct_abstract(inverted_index: dict[str, list[int]] | None) -> str:
    if not inverted_index:
        return ""
    positioned: list[tuple[int, str]] = []
    for word, positions in inverted_index.items():
        for position in positions or []:
            positioned.append((int(position), word))
    positioned.sort(key=lambda item: item[0])
    return clean_text(" ".join(word for _, word in positioned))


def make_session(config: dict[str, Any]) -> requests.Session:
    session = requests.Session()
    if os.getenv("PAPER_SIGNAL_DIRECT_NETWORK") == "1":
        session.trust_env = False
    session.headers.update(
        {
            "User-Agent": config["project"]["user_agent"],
            "Accept": "application/json, application/atom+xml, application/rss+xml, text/xml;q=0.9, */*;q=0.8",
        }
    )
    return session


def safe_error(error: Exception) -> str:
    message = str(error)
    for name, value in os.environ.items():
        if value and any(marker in name for marker in ("KEY", "TOKEN", "MAILTO")):
            message = message.replace(value, "[redacted]")
    return re.sub(r"(api_key|mailto|token)=[^&\s]+", r"\1=[redacted]", message, flags=re.I)


def get_with_retry(session: requests.Session, url: str, **kwargs: Any) -> requests.Response:
    for attempt in range(3):
        response = session.get(url, **kwargs)
        if response.status_code not in (429, 500, 502, 503, 504) or attempt == 2:
            response.raise_for_status()
            return response
        retry_after = response.headers.get("Retry-After", "")
        delay = min(20, int(retry_after)) if retry_after.isdigit() else 3 * (attempt + 1)
        time.sleep(delay)
    raise RuntimeError("Request retry budget exhausted")


def chunks(items: list[Any], size: int) -> Iterable[list[Any]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


def make_bibtex(paper: dict[str, Any]) -> str:
    authors = paper.get("authors") or []
    year = str(paper.get("published_date") or "")[:4] or "unknown"
    first = re.sub(r"\W+", "", (authors[0].split()[-1] if authors else "paper"))
    key = f"{first}{year}{title_hash(paper.get('title', ''))[:6]}"
    entry_type = "article" if paper.get("venue") not in {"arXiv", "IACR ePrint"} else "misc"
    fields = [
        f"  title = {{{paper.get('title', '')}}}",
        f"  author = {{{' and '.join(authors)}}}",
        f"  year = {{{year}}}",
        f"  howpublished = {{{paper.get('venue') or paper.get('source', '')}}}",
        f"  url = {{{paper.get('url') or paper.get('pdf_url', '')}}}",
    ]
    identifiers = paper.get("identifiers") or {}
    if identifiers.get("doi"):
        fields.append(f"  doi = {{{normalize_doi(identifiers['doi'])}}}")
    return f"@{entry_type}{{{key},\n" + ",\n".join(fields) + "\n}"
