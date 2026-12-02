"""Public, per-issue handoff from Actions to the private library worker."""
from __future__ import annotations

import argparse
from pathlib import Path

from scripts.common import load_config, read_json, write_json_atomic

REVIEW_FIELDS = ("stars", "summary", "title_zh", "tags", "highlight", "pain_point", "innovation", "metrics",
                 "gold_reason", "focus", "hardware_note", "experiment_status", "experiments", "artifacts")

def write_queue(path: Path, candidates: list, ranked: list, issue: dict) -> None:
    if issue.get("visibility") == "private" or any(p.get("visibility") == "private" for p in candidates + ranked + issue["papers"]):
        raise ValueError("Private records cannot enter a public workflow artifact")
    reviews = {p["id"]: p for p in ranked}
    # Only public bibliographic data, validated review fields and sanitized provenance.
    catalog_fields = ("id", "keys", "title", "authors", "identifiers", "url", "pdf_url", "published_at", "published_date",
                      "venue", "venue_priority", "source", "topic", "reading_track", "relevance_score", "hardware_focus",
                      "bibtex", "abstract", "fulltext_status", "fulltext_provenance", "fulltext_failures", "pdf_sha256")
    rows = []
    for paper in candidates:
        row = {k: paper[k] for k in catalog_fields if k in paper}
        review = reviews.get(paper["id"])
        if review is not None:
            row["review"] = {k: review[k] for k in REVIEW_FIELDS if k in review}
            row["figure_notes"] = {f["id"]: f["explanation"] for f in review.get("figures", [])
                                   if f.get("id") and f.get("explanation")}
            row["review_basis"] = "public_fulltext" if paper.get("fulltext_status") == "available" else "public_abstract"
        rows.append(row)
    write_json_atomic(path, {"schema_version": 1, "date": issue["date"], "generated_at": issue["generated_at"],
                             "public_issue": issue, "candidates": rows})


def review_pending(queue_path):
    from scripts.rank_papers import rank_all
    data = read_json(queue_path)
    candidates = data["candidates"]
    if data.get("visibility") == "private" or any(p.get("visibility") == "private" for p in candidates):
        raise ValueError("This review accepts only publicly sourced abstracts")
    pending = [p for p in candidates if not p.get("review") and p.get("reading_track") == "backfill"
               and p.get("fulltext_status") != "available"]
    if not pending:
        return
    # Only the public manifest is passed to the model. Publishing the morning issue
    # does not wait for these extra reviews of still-unavailable papers.
    try:
        public_fields = ("id", "title", "venue", "abstract", "published_date", "topic", "reading_track", "relevance_score")
        inputs = [{k: p[k] for k in public_fields if k in p} for p in pending]
        ranked, _ = rank_all(inputs, load_config())
    except RuntimeError:
        print("Pending abstracts could not be rated; the download manifest is still available.")
        return
    by_id = {p["id"]: p for p in ranked}
    for p in pending:
        if p["id"] in by_id:
            r = by_id[p["id"]]
            p["review"] = {k: r[k] for k in REVIEW_FIELDS if k in r}
            p["review_basis"] = "public_abstract"
    write_json_atomic(queue_path, data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("queue", type=Path)
    review_pending(parser.parse_args().queue)
