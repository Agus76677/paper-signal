#!/usr/bin/env python3
"""Fetch, normalize, filter, and de-duplicate fresh paper metadata."""

from __future__ import annotations

import argparse
import logging
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.common import (  # noqa: E402
    canonical_key,
    clean_text,
    get_with_retry,
    compact_identifier,
    html_to_text,
    iso_utc,
    load_config,
    make_bibtex,
    make_session,
    normalize_doi,
    now_utc,
    paper_keys,
    parse_datetime,
    read_json,
    reconstruct_abstract,
    seen_key_set,
    safe_error,
    write_json_atomic,
)


LOGGER = logging.getLogger("paper-signal.fetch")
ATOM = "{http://www.w3.org/2005/Atom}"
ARXIV = "{http://arxiv.org/schemas/atom}"
DC = "{http://purl.org/dc/elements/1.1/}"
CONTENT = "{http://purl.org/rss/1.0/modules/content/}"


def _first_text(element: ET.Element, paths: list[str]) -> str:
    for path in paths:
        found = element.find(path)
        if found is not None and clean_text(found.text):
            return clean_text(found.text)
    return ""


def _first_local_text(element: ET.Element, names: list[str]) -> str:
    wanted = set(names)
    for child in list(element):
        local_name = child.tag.rsplit("}", 1)[-1]
        if local_name in wanted and clean_text(child.text):
            return clean_text(child.text)
    return ""


def _within(value: datetime | None, cutoff: datetime, current: datetime) -> bool:
    return bool(value and cutoff <= value <= current)


class CitationDateParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.date = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "meta" and values.get("name") == "citation_date":
            self.date = values.get("content") or ""


def _extract_eprint_id(link: str) -> str:
    match = re.search(r"eprint\.iacr\.org/(\d{4}/\d+)", link)
    return match.group(1) if match else ""


def fetch_iacr(
    session: requests.Session, config: dict[str, Any], current: datetime
) -> list[dict[str, Any]]:
    timeout = config["project"]["request_timeout_seconds"]
    response = session.get(config["sources"]["iacr_rss"], timeout=timeout)
    response.raise_for_status()
    root = ET.fromstring(response.content)
    cutoff = current - timedelta(hours=config["windows"]["preprint_hours"])
    papers: list[dict[str, Any]] = []
    items = [node for node in root.iter() if node.tag.rsplit("}", 1)[-1] == "item"]
    for item in items:
        title = _first_local_text(item, ["title"])
        link = _first_local_text(item, ["link", "guid"])
        published = parse_datetime(_first_text(item, ["pubDate", f"{DC}date"]))
        if published is None:
            published = parse_datetime(_first_local_text(item, ["pubDate", "date"]))
        if not title or not _within(published, cutoff, current):
            continue
        eprint_id = _extract_eprint_id(link)
        authors = [
            clean_text(node.text)
            for node in item.findall(f"{DC}creator") + item.findall("author")
            if clean_text(node.text)
        ]
        raw_description = _first_text(item, ["description", f"{CONTENT}encoded", f"{DC}description"])
        if not raw_description:
            raw_description = _first_local_text(item, ["description", "encoded"])
        abstract = html_to_text(raw_description)
        paper = {
            "title": title,
            "authors": authors,
            "abstract": abstract,
            "published_at": iso_utc(published),
            "published_date": published.date().isoformat() if published else "",
            "source": "iacr",
            "venue": "IACR ePrint",
            "url": link,
            "pdf_url": f"https://eprint.iacr.org/{eprint_id}.pdf" if eprint_id else "",
            "identifiers": {"eprint": eprint_id},
            "categories": ["cryptography"],
        }
        paper["bibtex"] = make_bibtex(paper)
        papers.append(paper)
    return papers


def fetch_arxiv(
    session: requests.Session, config: dict[str, Any], current: datetime
) -> list[dict[str, Any]]:
    categories = config["sources"]["arxiv_categories"]
    params = {
        "search_query": "(" + " OR ".join(f"cat:{category}" for category in categories) + ")",
        "start": 0,
        "max_results": config["sources"]["arxiv_max_results"],
        "sortBy": "submittedDate",
        "sortOrder": "descending",
    }
    timeout = config["project"]["request_timeout_seconds"]
    fallback = False
    try:
        response = get_with_retry(session, config["sources"]["arxiv_api"], params=params, timeout=timeout)
    except requests.RequestException:
        # The official announcement feed is an alternate public endpoint.
        # Only v1/new entries qualify, and their original date is rechecked below.
        fallback = True
        LOGGER.warning("arXiv search API unavailable; trying official Atom feed with original-date verification")
        response = get_with_retry(session, "https://rss.arxiv.org/atom/" + "+".join(categories), timeout=timeout)
    root = ET.fromstring(response.content)
    cutoff = current - timedelta(hours=config["windows"]["preprint_hours"])
    papers: list[dict[str, Any]] = []
    for entry in root.findall(f"{ATOM}entry"):
        published = parse_datetime(_first_text(entry, [f"{ATOM}published"]))
        if not _within(published, cutoff, current):
            continue
        identifier_url = _first_text(entry, [f"{ATOM}id"])
        arxiv_id = re.sub(r"v\d+$", "", identifier_url.replace("oai:arXiv.org:", "").split("/abs/")[-1])
        if fallback and (_first_text(entry, [f"{ARXIV}announce_type"]) != "new" or not identifier_url.endswith("v1")):
            continue
        links = {node.attrib.get("rel", ""): node.attrib.get("href", "") for node in entry.findall(f"{ATOM}link")}
        pdf_url = next(
            (
                node.attrib.get("href", "")
                for node in entry.findall(f"{ATOM}link")
                if node.attrib.get("type") == "application/pdf" or node.attrib.get("title") == "pdf"
            ),
            "",
        )
        categories_found = [node.attrib.get("term", "") for node in entry.findall(f"{ATOM}category")]
        doi = _first_text(entry, [f"{ARXIV}doi"])
        paper = {
            "title": _first_text(entry, [f"{ATOM}title"]),
            "authors": [
                _first_text(author, [f"{ATOM}name"])
                for author in entry.findall(f"{ATOM}author")
                if _first_text(author, [f"{ATOM}name"])
            ] or [clean_text(node.text) for node in entry.findall(f"{DC}creator") if clean_text(node.text)],
            "abstract": re.sub(r"^arXiv:.*?Abstract:\s*", "", _first_text(entry, [f"{ATOM}summary"])),
            "published_at": iso_utc(published),
            "published_date": published.date().isoformat() if published else "",
            "updated_at": iso_utc(parse_datetime(_first_text(entry, [f"{ATOM}updated"]))),
            "source": "arxiv",
            "venue": "arXiv",
            "url": f"https://arxiv.org/abs/{arxiv_id}",
            "pdf_url": pdf_url or f"https://arxiv.org/pdf/{arxiv_id}",
            "identifiers": {"arxiv": arxiv_id, "doi": normalize_doi(doi)},
            "categories": categories_found,
        }
        if fallback:
            if not filter_and_score(paper, config):
                continue
            time.sleep(3)
            try:
                original = get_with_retry(session, paper["url"], timeout=timeout)
                parser = CitationDateParser()
                parser.feed(original.text)
                original_date = parse_datetime(parser.date.replace("/", "-"))
            except requests.RequestException:
                LOGGER.warning("arXiv original date unavailable for %s; skipping", arxiv_id)
                continue
            if not _within(original_date, cutoff, current):
                continue
            paper["published_at"] = iso_utc(original_date)
            paper["published_date"] = original_date.date().isoformat()
            paper["date_precision"] = "day"
            paper["metadata_endpoint"] = "official-atom-and-abstract"
        paper["bibtex"] = make_bibtex(paper)
        if paper["title"]:
            papers.append(paper)
    return papers


def fetch_tches(
    session: requests.Session, config: dict[str, Any], current: datetime
) -> list[dict[str, Any]]:
    timeout = config["project"]["request_timeout_seconds"]
    response = session.get(config["sources"]["tches_atom"], timeout=timeout)
    response.raise_for_status()
    root = ET.fromstring(response.content)
    cutoff = current - timedelta(days=config["windows"]["venue_days"])
    papers: list[dict[str, Any]] = []
    for entry in root.findall(f"{ATOM}entry"):
        published = parse_datetime(
            _first_text(entry, [f"{ATOM}published", f"{ATOM}updated"])
        )
        if not _within(published, cutoff, current):
            continue
        links = entry.findall(f"{ATOM}link")
        alternate = next(
            (node.attrib.get("href", "") for node in links if node.attrib.get("rel", "alternate") == "alternate"),
            "",
        )
        pdf_url = next(
            (
                node.attrib.get("href", "")
                for node in links
                if node.attrib.get("type") == "application/pdf"
            ),
            "",
        )
        entry_id = _first_text(entry, [f"{ATOM}id"])
        doi_match = re.search(r"10\.46586/tches\.[^\s/]+(?:\.[^\s/]+)*", f"{entry_id} {alternate}", re.I)
        paper = {
            "title": _first_text(entry, [f"{ATOM}title"]),
            "authors": [
                _first_text(author, [f"{ATOM}name"])
                for author in entry.findall(f"{ATOM}author")
                if _first_text(author, [f"{ATOM}name"])
            ],
            "abstract": html_to_text(
                _first_text(entry, [f"{ATOM}summary", f"{ATOM}content"])
            ),
            "published_at": iso_utc(published),
            "published_date": published.date().isoformat() if published else "",
            "source": "tches",
            "venue": "TCHES",
            "url": alternate or entry_id,
            "pdf_url": pdf_url,
            "identifiers": {"doi": normalize_doi(doi_match.group(0) if doi_match else "")},
            "categories": ["cryptographic hardware"],
        }
        paper["bibtex"] = make_bibtex(paper)
        if paper["title"]:
            papers.append(paper)
    return papers


def _normalize_venue(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", clean_text(value).casefold()).strip()


def _alias_matches(candidate: str, alias: str) -> bool:
    haystack = _normalize_venue(candidate)
    needle = _normalize_venue(alias)
    if not needle:
        return False
    return bool(re.search(rf"(?<![a-z0-9]){re.escape(needle)}(?![a-z0-9])", haystack))


def match_venue(work: dict[str, Any], config: dict[str, Any]) -> dict[str, Any] | None:
    source_names: list[str] = []
    primary = (work.get("primary_location") or {}).get("source") or {}
    if primary.get("display_name"):
        source_names.append(primary["display_name"])
    for location in work.get("locations") or []:
        source = (location or {}).get("source") or {}
        if source.get("display_name"):
            source_names.append(source["display_name"])
    host_venue = (work.get("host_venue") or {}).get("display_name")
    if host_venue:
        source_names.append(host_venue)
    for venue in config["venues"]:
        aliases = [venue["name"], *(venue.get("aliases") or [])]
        if any(_alias_matches(source_name, alias) for source_name in source_names for alias in aliases):
            return venue
    return None


def fetch_openalex(
    session: requests.Session, config: dict[str, Any], current: datetime
) -> list[dict[str, Any]]:
    timeout = config["project"]["request_timeout_seconds"]
    cutoff_date = (current - timedelta(days=config["windows"]["venue_days"])).date().isoformat()
    today = current.date().isoformat()
    mailto = os.getenv("OPENALEX_MAILTO") or config["sources"].get("openalex_mailto", "")
    api_key = os.getenv("OPENALEX_API_KEY", "")
    papers: list[dict[str, Any]] = []
    seen_openalex: set[str] = set()
    select = ",".join(
        [
            "id",
            "doi",
            "display_name",
            "authorships",
            "abstract_inverted_index",
            "publication_date",
            "publication_date_precision",
            "primary_location",
            "best_oa_location",
            "locations",
            "ids",
            "type",
        ]
    )
    query_failures = 0
    for query in config["sources"]["openalex_queries"]:
        params: dict[str, Any] = {
            "search": query,
            "filter": f"from_publication_date:{cutoff_date},to_publication_date:{today}",
            "per-page": config["sources"]["openalex_per_page"],
            "select": select,
        }
        if config["sources"].get("openalex_sort", "publication_date:desc"):
            params["sort"] = config["sources"].get("openalex_sort", "publication_date:desc")
        if mailto:
            params["mailto"] = mailto
        if api_key:
            params["api_key"] = api_key
        time.sleep(1)
        try:
            response = get_with_retry(session, config["sources"]["openalex_api"], params=params, timeout=timeout)
        except requests.RequestException as exc:
            query_failures += 1
            LOGGER.warning("OpenAlex query unavailable: %s", safe_error(exc))
            continue
        for work in response.json().get("results") or []:
            openalex_id = compact_identifier(work.get("id"))
            if not openalex_id or openalex_id in seen_openalex:
                continue
            seen_openalex.add(openalex_id)
            venue = match_venue(work, config)
            if not venue:
                continue
            published = parse_datetime(work.get("publication_date"))
            cutoff = current - timedelta(days=config["windows"]["venue_days"])
            if not _within(published, cutoff, current):
                continue
            primary = work.get("primary_location") or {}
            best_oa = work.get("best_oa_location") or {}
            identifiers = work.get("ids") or {}
            locations = [primary, best_oa] + (work.get("locations") or [])
            all_links = " ".join(str(loc.get("landing_page_url") or "") + " " + str(loc.get("pdf_url") or "") for loc in locations)
            arxiv_match = re.search(r"arxiv\.org/(?:abs|pdf)/(\d{4}\.\d{4,5})", all_links)
            eprint_match = re.search(r"eprint\.iacr\.org/(\d{4}/\d+)", all_links)
            doi = normalize_doi(work.get("doi") or identifiers.get("doi"))
            url = (
                best_oa.get("landing_page_url")
                or primary.get("landing_page_url")
                or (f"https://doi.org/{quote(doi, safe='/')}" if doi else work.get("id", ""))
            )
            paper = {
                "title": clean_text(work.get("display_name")),
                "authors": [
                    clean_text((authorship.get("author") or {}).get("display_name"))
                    for authorship in work.get("authorships") or []
                    if clean_text((authorship.get("author") or {}).get("display_name"))
                ],
                "abstract": reconstruct_abstract(work.get("abstract_inverted_index")),
                "published_at": iso_utc(published),
                "published_date": published.date().isoformat() if published else "",
                "date_precision": work.get("publication_date_precision") or "",
                "source": "openalex",
                "venue": venue["name"],
                "url": url,
                "pdf_url": best_oa.get("pdf_url") or primary.get("pdf_url") or "",
                "pdf_candidates": list(dict.fromkeys(loc.get("pdf_url") for loc in locations if str(loc.get("pdf_url") or "").startswith("https://"))),
                "identifiers": {
                    "openalex": openalex_id,
                    "doi": doi,
                    "arxiv": arxiv_match.group(1) if arxiv_match else compact_identifier(identifiers.get("arxiv")) if identifiers.get("arxiv") else "",
                    "eprint": eprint_match.group(1) if eprint_match else "",
                },
                "categories": [clean_text(work.get("type"))],
                "venue_priority": int(venue.get("priority", 0)),
                "security_focused_venue": bool(venue.get("security_focused")),
            }
            paper["bibtex"] = make_bibtex(paper)
            if paper["title"]:
                papers.append(paper)
    if query_failures:
        warnings = getattr(session, "source_warnings", {})
        warnings["OpenAlex"] = f"{query_failures} query group(s) failed; successful results retained"
        session.source_warnings = warnings
    if query_failures == len(config["sources"]["openalex_queries"]):
        raise RuntimeError("All OpenAlex query groups failed")
    return papers


def _keyword_hit(text: str, keyword: str) -> bool:
    folded_text = text.casefold()
    folded_keyword = clean_text(keyword).casefold()
    if not folded_keyword:
        return False
    if re.fullmatch(r"[a-z0-9]+", folded_keyword) and len(folded_keyword) <= 5:
        return bool(
            re.search(
                rf"(?<![a-z0-9]){re.escape(folded_keyword)}(?![a-z0-9])",
                folded_text,
            )
        )
    return folded_keyword in folded_text


def _hits(text: str, keywords: list[str]) -> list[str]:
    return [keyword for keyword in keywords if _keyword_hit(text, keyword)]


def venue_metadata(name: str, config: dict[str, Any]) -> dict[str, Any]:
    return next((venue for venue in config["venues"] if venue["name"] == name), {})


def filter_and_score(paper: dict[str, Any], config: dict[str, Any]) -> bool:
    title = paper.get("title", "")
    combined = " ".join([title, paper.get("abstract", ""), paper.get("venue", "")])
    domain_hits = _hits(combined, config["keywords"]["domain"])
    if not domain_hits:
        return False
    anchor_hits = _hits(combined, config["keywords"]["privacy_anchors"])
    categories = set(paper.get("categories") or [])
    wide_arxiv = paper.get("source") == "arxiv" and "cs.CR" not in categories
    venue = venue_metadata(paper.get("venue", ""), config)
    wide_openalex = paper.get("source") == "openalex" and not venue.get("security_focused", False)
    if (wide_arxiv or wide_openalex) and not anchor_hits:
        return False
    focus = config.get("selection", {})
    # Ambiguous names such as Falcon/MAYO/lattice need cryptographic context,
    # even when arXiv happens to classify the record as cs.CR.
    context = " ".join([title, paper.get("abstract", "")])
    pqc_hits = _hits(context, focus.get("pqc_keywords", []))
    fhe_hits = _hits(context, focus.get("fhe_keywords", []))
    crypto_context = bool(re.search(r"cryptograph|cryptanal|digital signature|lattice.based signature|key.encapsulation|post.quantum|\bLWE\b|\bSIS\b|\bKEM\b|lattice.based|\bML.KEM\b|\bML.DSA\b", context, re.I))
    if paper.get("source") in {"iacr", "tches"} and pqc_hits:
        crypto_context = True
    hardware_hits = _hits(context, focus.get("hardware_keywords", []))
    specific_pqc = [hit for hit in pqc_hits if hit.casefold() not in {"post-quantum", "post quantum", "pqc"}]
    # Merely calling signature-free consensus or a general AI essay
    # 'post-quantum' does not make it a PQC algorithms/hardware contribution.
    if pqc_hits and not specific_pqc and not hardware_hits:
        pqc_hits = []
    if pqc_hits and focus.get("require_pqc_title_or_hardware", True) and not hardware_hits and not _hits(title, focus.get("pqc_keywords", [])):
        pqc_hits = []
    if focus and not (fhe_hits or (pqc_hits and crypto_context)):
        return False
    paper["topic"] = "pqc" if pqc_hits and crypto_context else "fhe" if fhe_hits else "other"
    paper["hardware_focus"] = bool(hardware_hits)
    title_hits = _hits(title, config["keywords"]["domain"])
    venue_priority = int(paper.get("venue_priority") or venue.get("priority", 0))
    paper["matched_keywords"] = domain_hits
    paper["relevance_score"] = min(
        100,
        18 + len(domain_hits) * 7 + len(anchor_hits) * 4 + len(title_hits) * 9 + venue_priority // 10,
    )
    paper["venue_priority"] = venue_priority
    paper["keys"] = paper_keys(paper)
    paper["id"] = canonical_key(paper)
    return True


def _richness(paper: dict[str, Any]) -> tuple[int, int, int]:
    source_rank = {"tches": 5, "openalex": 4, "iacr": 3, "arxiv": 2}.get(paper.get("source"), 0)
    return (source_rank, len(paper.get("abstract", "")), len(paper.get("authors") or []))


def _merge_two(first: dict[str, Any], second: dict[str, Any]) -> dict[str, Any]:
    primary, secondary = (first, second) if _richness(first) >= _richness(second) else (second, first)
    combined = dict(primary)
    for field in ("abstract", "authors", "url", "pdf_url", "bibtex", "published_at", "published_date"):
        if not combined.get(field) and secondary.get(field):
            combined[field] = secondary[field]
    identifiers = {}
    for source in (secondary.get("identifiers") or {}, primary.get("identifiers") or {}):
        identifiers.update({key: value for key, value in source.items() if value})
    combined["identifiers"] = identifiers
    combined["categories"] = sorted(set((primary.get("categories") or []) + (secondary.get("categories") or [])))
    return combined


def merge_papers(papers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: list[dict[str, Any]] = []
    for paper in papers:
        keys = set(paper_keys(paper))
        matches = [index for index, group in enumerate(groups) if keys & group["keys"]]
        if not matches:
            groups.append({"paper": paper, "keys": keys})
            continue
        target = matches[0]
        combined = _merge_two(groups[target]["paper"], paper)
        combined_keys = groups[target]["keys"] | keys | set(paper_keys(combined))
        for index in reversed(matches[1:]):
            combined = _merge_two(combined, groups[index]["paper"])
            combined_keys |= groups[index]["keys"] | set(paper_keys(combined))
            del groups[index]
        groups[target] = {"paper": combined, "keys": combined_keys}
    return [group["paper"] for group in groups]


def cache_is_fresh(paper: dict, config: dict, current: datetime) -> bool:
    window = timedelta(hours=config["windows"]["preprint_hours"]) if paper.get("source") in {"iacr", "arxiv"} else timedelta(days=config["windows"]["venue_days"])
    return _within(parse_datetime(paper.get("published_at")), current - window, current)


def candidate_metadata(paper: dict) -> dict:
    fields = {"title", "authors", "abstract", "published_at", "published_date", "date_precision", "source", "venue", "url", "pdf_url", "pdf_candidates", "identifiers", "categories", "venue_priority", "security_focused_venue", "bibtex"}
    return {key: value for key, value in paper.items() if key in fields}


def run_fetch(config: dict[str, Any], current: datetime, seen_path: Path, refresh_date: str = "", cache_path: Path | None = None) -> dict[str, Any]:
    session = make_session(config)
    source_functions = [
        ("IACR ePrint", fetch_iacr),
        ("arXiv", fetch_arxiv),
        ("TCHES", fetch_tches),
        ("OpenAlex", fetch_openalex),
    ]
    all_papers: list[dict[str, Any]] = []
    source_counts: dict[str, int] = {}
    errors: dict[str, str] = {}
    for name, function in source_functions:
        try:
            fetched = function(session, config, current)
            source_counts[name] = len(fetched)
            all_papers.extend(fetched)
            LOGGER.info("%s: %d records inside its strict time window", name, len(fetched))
        except (requests.RequestException, ET.ParseError, ValueError, KeyError, RuntimeError) as exc:
            errors[name] = f"{type(exc).__name__}: {safe_error(exc)}"
            LOGGER.warning("%s failed: %s", name, errors[name])
    if len(errors) == len(source_functions):
        raise RuntimeError("All paper sources failed; refusing to publish a misleading empty issue")

    # RSS feeds rotate, so a same-day editorial refresh must not lose a paper
    # fetched an hour earlier. Cache only source metadata, recheck the ORIGINAL
    # publication timestamp on EVERY run, and still apply seen deduplication.
    cached = read_json(cache_path, {"papers": []}).get("papers", []) if cache_path else []
    cached = [candidate_metadata(p) for p in cached if cache_is_fresh(p, config, current)]
    merged = merge_papers(all_papers + cached)
    relevant = [paper for paper in merged if filter_and_score(paper, config)]
    if cache_path:
        write_json_atomic(cache_path, {"schema_version": 1, "updated_at": iso_utc(current), "papers": [candidate_metadata(p) for p in relevant]})
    seen_payload = read_json(seen_path, {"papers": {}}) or {"papers": {}}
    if refresh_date:
        # Explicit same-day editorial refresh only. Earlier issues stay deduped.
        seen_payload = {"papers": {key: value for key, value in seen_payload["papers"].items()
                                   if value.get("reviewed_date") != refresh_date}}
    old_keys = seen_key_set(seen_payload)
    fresh = [paper for paper in relevant if not (set(paper["keys"]) & old_keys)]
    fresh.sort(key=lambda paper: (paper.get("published_at", ""), paper.get("relevance_score", 0)), reverse=True)
    for paper in fresh:
        paper["reading_track"] = "fresh"
    backfill = []
    if config.get("backfill", {}).get("enabled", False):
        # Stage reserve candidates even when keyword matches exceed ten: the
        # stricter LLM/evidence gate may reject some of the recent candidates.
        from scripts.backfill_papers import get_backfill
        backfill = get_backfill(session, config, current, old_keys, fresh, seen_path.parent / "backfill_catalog.json")
    return {
        "schema_version": 1,
        "fetched_at": iso_utc(current),
        "source_counts": source_counts,
        "source_errors": errors,
        "source_warnings": getattr(session, "source_warnings", {}),
        "raw_count": len(all_papers),
        "cached_count": len(cached),
        "deduplicated_count": len(merged),
        "relevant_count": len(relevant),
        "seen_filtered_count": len(relevant) - len(fresh),
        "fresh_count": len(fresh),
        "backfill_count": len(backfill),
        "count": len(fresh) + len(backfill),
        "papers": fresh + backfill,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--seen", default="data/seen_papers.json")
    parser.add_argument("--output", default="work/candidates.json")
    parser.add_argument("--cache", default="data/candidate_cache.json", help="Recent source metadata only; original age limits and seen rules still apply")
    parser.add_argument("--now", help="Override current time with an ISO-8601 timestamp")
    parser.add_argument("--refresh-today", action="store_true", help="Reconsider today's records, preserving the strict age window and all earlier deduplication")
    parser.add_argument("--verbose", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s %(message)s",
    )
    config = load_config(args.config)
    current = parse_datetime(args.now) if args.now else now_utc()
    if current is None:
        raise SystemExit("--now must be a valid ISO-8601 timestamp")
    from scripts.common import beijing_date
    payload = run_fetch(config, current, Path(args.seen), beijing_date(current) if args.refresh_today else "", Path(args.cache))
    write_json_atomic(args.output, payload)
    LOGGER.info(
        "Candidate pool: %d total papers (%d recent, %d backfill, %d already seen)",
        payload["count"],
        payload["fresh_count"],
        payload["backfill_count"],
        payload["seen_filtered_count"],
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
