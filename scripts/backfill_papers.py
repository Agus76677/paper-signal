"""Two-year, peer-reviewed hardware reading pool; never presented as new papers."""
from __future__ import annotations

import copy
import logging
import re
from datetime import datetime, timedelta
from pathlib import Path

from scripts.common import iso_utc, parse_datetime, read_json, write_json_atomic

LOGGER = logging.getLogger("paper-signal.backfill")
HARDWARE_TITLE = re.compile(r"\bFPGA\b|\bASIC\b|\bhardware\b|\bRTL\b|\baccelerator\b|\barchitecture\b|OpenTitan", re.I)


def years_ago(current: datetime, years: int = 2) -> datetime:
    try:
        return current.replace(year=current.year - years)
    except ValueError:
        return current.replace(year=current.year - years, day=28)


def backfill_eligible(paper: dict, config: dict, current: datetime) -> bool:
    date = parse_datetime(paper.get("published_at"))
    venues = {venue["name"] for venue in config["venues"]}
    title = paper.get("title", "")
    attack = re.search(r"\battacks?\b|\bkey recovery\b|side.channel in\b", title, re.I)
    architecture = re.search(r"\barchitecture\b|hardware implementation|hardware accelerator|FPGA accelerator|protected|resilient|countermeasure", title, re.I)
    return bool(date and years_ago(current, config.get("backfill", {}).get("years", 2)) <= date <= current
                and paper.get("venue") in venues and paper.get("hardware_focus")
                and HARDWARE_TITLE.search(title)
                and not (attack and not architecture))


def get_backfill(session, config: dict, current: datetime, old_keys: set, fresh: list,
                 catalog_path: Path = Path("data/backfill_catalog.json")) -> list[dict]:
    from scripts.fetch_papers import candidate_metadata, fetch_openalex, filter_and_score, merge_papers
    from scripts.common import paper_keys
    options = config.get("backfill", {})
    if not options.get("enabled", False):
        return []
    catalog = read_json(catalog_path, {"papers": []})
    cached = [p for p in catalog.get("papers", []) if filter_and_score(p, config) and backfill_eligible(p, config, current)]
    occupied = set(old_keys)
    for paper in fresh:
        occupied.update(paper_keys(paper))
    available = [p for p in cached if not set(paper_keys(p)) & occupied]
    last_search = parse_datetime(catalog.get("searched_at"))
    if len(available) < int(options.get("max_candidates", 24)) or not last_search or current - last_search > timedelta(days=7):
        expanded = copy.deepcopy(config)
        expanded["windows"]["venue_days"] = (current - years_ago(current, options.get("years", 2))).days + 1
        expanded["sources"]["openalex_sort"] = "" # relevance order, followed by local venue/field checks
        expanded["sources"]["openalex_queries"] = options.get("queries", ["Kyber hardware", "Dilithium hardware", "ML-KEM FPGA", "Falcon accelerator", "HQC hardware", "homomorphic encryption accelerator"])
        try:
            fetched = fetch_openalex(session, expanded, current)
            cached = [p for p in merge_papers(cached + fetched) if filter_and_score(p, config) and backfill_eligible(p, config, current)]
            write_json_atomic(catalog_path, {"schema_version": 1, "searched_at": iso_utc(current), "papers": [candidate_metadata(p) for p in cached]})
        except Exception as exc:
            from scripts.common import safe_error
            LOGGER.warning("Backfill search failed; using verified catalog: %s", safe_error(exc))
            warnings = getattr(session, "source_warnings", {})
            warnings["Backfill"] = "Two-year search unavailable; using cached eligible works"
            session.source_warnings = warnings
        available = [p for p in cached if not set(paper_keys(p)) & occupied]
    # Titles already passed the explicit hardware gate. Prefer accessible
    # full texts, then venue/relevance; the LLM confirms actual contributions.
    available.sort(key=lambda p: (bool(p.get("pdf_url")), p.get("venue_priority", 0), p.get("relevance_score", 0), p.get("published_at", "")), reverse=True)
    maximum = int(options.get("max_candidates", 24))
    pqc = [p for p in available if p.get("topic") == "pqc"]
    fhe = [p for p in available if p.get("topic") == "fhe"]
    # Keep the candidate budget PQC-heavy as well as the final reading issue.
    selected = pqc[:max(0, maximum - min(4, len(fhe)))] + fhe[:4]
    for paper in selected:
        paper["reading_track"] = "backfill"
        paper["backfill_reason"] = "近两年顶刊顶会硬件补读"
    LOGGER.info("Backfill: %d eligible unseen works, %d candidates", len(available), len(selected))
    return selected
