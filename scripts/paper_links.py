"""Public landing pages, preprint mirrors and bounded PDF downloads."""
from __future__ import annotations

import re
from difflib import SequenceMatcher
from html.parser import HTMLParser

from scripts.common import normalize_title


class CitationPDFParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.metadata = {}

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "meta" and values.get("name") in {"citation_title", "citation_pdf_url"}:
            self.metadata[values["name"]] = values.get("content", "")


def download_pdf(session, url: str) -> bytes:
    with session.get(url, timeout=(10, 35), stream=True) as response:
        response.raise_for_status()
        content = bytearray()
        for chunk in response.iter_content(65536):
            content.extend(chunk)
            if len(content) > 35 * 1024 * 1024:
                raise ValueError("PDF exceeds 35 MiB limit")
    if not bytes(content).lstrip().startswith(b"%PDF"):
        raise ValueError("Response is not a PDF")
    return bytes(content)


def public_mirror_pdf(session, paper: dict, config: dict) -> str:
    """Discover a legitimate public copy; verify the paper id and title first."""
    identifier = (paper.get("identifiers") or {}).get("eprint", "")
    base = config.get("sources", {}).get("eprint_public_mirror", "").rstrip("/")
    if not base or not re.fullmatch(r"\d{4}/\d+", identifier):
        return ""
    response = session.get(f"{base}/{identifier}", timeout=25)
    response.raise_for_status()
    parser = CitationPDFParser()
    parser.feed(response.text)
    meta = parser.metadata
    similarity = SequenceMatcher(None, normalize_title(paper["title"]), normalize_title(meta.get("citation_title", ""))).ratio()
    expected_url = f"{base}/{identifier}.pdf"
    return expected_url if similarity >= .88 and meta.get("citation_pdf_url") == expected_url else ""


def landing_pdf(session, paper: dict) -> str:
    url = paper.get("url", "")
    if not url.startswith("https://"):
        return ""
    response = session.get(url, timeout=(10, 25))
    response.raise_for_status()
    parser = CitationPDFParser()
    parser.feed(response.text)
    meta = parser.metadata
    similarity = SequenceMatcher(None, normalize_title(paper["title"]), normalize_title(meta.get("citation_title", ""))).ratio()
    link = meta.get("citation_pdf_url", "")
    return link if similarity >= .88 and link.startswith("https://") else ""
