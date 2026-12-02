"""Verify bibliographic identity before using a PDF as card evidence."""
from __future__ import annotations

import hashlib
import re
import unicodedata
from pathlib import Path

import fitz


def compact(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text).casefold() if c.isalnum())


def validate_pdf(path: Path, paper: dict) -> dict:
    raw = path.read_bytes()
    if b"%PDF-" not in raw[:1024]:
        raise ValueError("not_pdf: response is not a PDF (possibly a login page)")
    with fitz.open(path) as doc:
        if doc.needs_pass or not len(doc):
            raise ValueError("unreadable_pdf: encrypted or empty")
        # Parse every page, not just the front-page magic bytes.
        texts = [page.get_text() for page in doc]
        # Do not accept a target merely cited in a different paper's references.
        # Require its title and authors in the first-page front matter.
        heading = re.split(r"\bAbstract\b", texts[0], maxsplit=1, flags=re.I)[0][:3500]
        front = compact(heading)
        title = compact(paper["title"])
        if not title or title not in front:
            raise ValueError("identity_mismatch: target title not found in first-page front matter")
        authors = paper.get("authors", [])
        matched = [name for name in authors if compact(name.split()[-1]) in front]
        if not authors or len(matched) < min(2, len(authors)) or len(matched) / len(authors) < .5:
            raise ValueError("identity_mismatch: insufficient matching authors")
        doi = (paper.get("identifiers", {}).get("doi") or "").lower()
        printed_identifier = re.search(r"(?:Digital Object Identifier|\bdoi\s*:)\s*(10\.\d{4,9}/[^\s<>]+)", texts[0], re.I)
        if doi and printed_identifier and printed_identifier.group(1).rstrip(".,;").lower() != doi:
            raise ValueError("identity_mismatch: a different article DOI is printed on the first page")
        # A preprint may omit the later DOI; never pretend it was printed there.
        doi_in_pdf = bool(doi) and doi in "\n".join(texts[:2]).lower()
        return {"sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw),
                "pages": len(doc), "title_verified": True, "authors_matched": matched,
                "doi_printed_on_front_pages": doi_in_pdf,
                "doi_relation": "printed_in_pdf" if doi_in_pdf else ("same title/authors; DOI mapped from target catalog, not printed in PDF" if doi else "no DOI supplied"),
                "pdf_metadata": doc.metadata, "all_pages_parsed": True}
