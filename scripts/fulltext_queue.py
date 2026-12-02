"""Public, per-issue handoff from Actions to the private library worker."""
from __future__ import annotations

from pathlib import Path

from scripts.common import write_json_atomic


def write_queue(path: Path, candidates: list, ranked: list, issue: dict) -> None:
    if issue.get("visibility") == "private" or any(p.get("visibility") == "private" for p in candidates + ranked + issue["papers"]):
        raise ValueError("Private records cannot enter a public workflow artifact")
    reviews = {p["id"]: p for p in ranked}
    # Only public bibliographic data, validated review fields and sanitized provenance.
    catalog_fields = ("id", "keys", "title", "authors", "identifiers", "url", "pdf_url", "published_at", "published_date",
                      "venue", "venue_priority", "source", "topic", "reading_track", "relevance_score", "hardware_focus",
                      "bibtex", "abstract", "fulltext_status", "fulltext_provenance", "fulltext_failures", "pdf_sha256")
    review_fields = ("stars", "summary", "title_zh", "tags", "highlight", "pain_point", "innovation", "metrics",
                     "gold_reason", "focus", "hardware_note", "experiment_status", "experiments", "artifacts")
    rows = []
    for paper in candidates:
        row = {k: paper[k] for k in catalog_fields if k in paper}
        review = reviews.get(paper["id"])
        if review is not None:
            row["review"] = {k: review[k] for k in review_fields if k in review}
            row["figure_notes"] = {f["id"]: f["explanation"] for f in review.get("figures", [])
                                   if f.get("id") and f.get("explanation")}
            row["review_basis"] = "public_fulltext" if paper.get("fulltext_status") == "available" else "public_abstract"
        rows.append(row)
    write_json_atomic(path, {"schema_version": 1, "date": issue["date"], "generated_at": issue["generated_at"],
                             "public_issue": issue, "candidates": rows})
