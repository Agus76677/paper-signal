#!/usr/bin/env python3
"""Read public PDFs: real figure crops and page-grounded experiment evidence.

PDFs and full-text excerpts stay in ignored work/. Only selected figure images
and short, verified evidence quotes are published. No generated substitute art.
"""
from __future__ import annotations

import argparse
import logging
import re
import sys
import unicodedata
from pathlib import Path

import fitz
import requests
from PIL import Image, ImageChops

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.common import load_config, read_json, write_json_atomic

from scripts.paper_links import download_pdf, landing_pdf, public_mirror_pdf

LOGGER = logging.getLogger("paper-signal.enrich")
EXPERIMENT = re.compile(r"FPGA|ASIC|LUT|DSP|BRAM|MHz|GHz|latency|throughput|speedup|speed.up|performance|evaluation|experiment|benchmark|cycles|area|power|energy|Table\s+\d", re.I)
CAPTION = re.compile(r"^(?:Fig(?:ure)?\.?\s*\d+[.:]|Table\s+[IVX\d]+[.:])", re.I)


def save_excerpt(pix, destination: Path) -> tuple[int, int]:
    image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    difference = ImageChops.difference(image, Image.new("RGB", image.size, "white")).convert("L")
    bbox = difference.point(lambda value: 255 if value > 18 else 0).getbbox()
    if bbox:
        image = image.crop((max(0, bbox[0] - 18), max(0, bbox[1] - 18), min(image.width, bbox[2] + 18), min(image.height, bbox[3] + 18)))
    destination.parent.mkdir(parents=True, exist_ok=True)
    image.save(destination, "JPEG", quality=88, optimize=True)
    return image.size


def normalized_evidence(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).replace("\u00ad", "")
    value = re.sub(r"(?<=[A-Za-z])-\s*\n\s*(?=[A-Za-z])", "", value)
    value = value.replace("\\times", "×").replace("$", "").replace("{,}", ",")
    value = re.sub(r"\^\{([^{}]+)\}", r"^\1", value)
    value = value.replace("’", "'").replace("‘", "'")
    value = re.sub(r"(?<=\d)\s*×\s*(?=\d)", "×", value)
    return re.sub(r"\s+", " ", value).strip()


def evidence_text(value: str) -> str:
    return normalized_evidence(value).casefold()


def extract_evidence(doc, max_chars: int = 20000) -> list[dict]:
    candidates = []
    for number, page in enumerate(doc):
        if number >= 60:
            break
        # Preserve the PDF's logical column order. Geometric y-sorting can
        # interleave two-column papers and corrupt experimental sentences.
        text = page.get_text("text", sort=False).replace("\u00ad", "")
        for offset in range(0, len(text), 1400):
            chunk = text[offset:offset + 1700]
            score = len(EXPERIMENT.findall(chunk))
            if score:
                candidates.append((score, number + 1, offset, chunk))
    chosen, used = [], 0
    for score, page, offset, text in sorted(candidates, key=lambda x: (-x[0], x[1], x[2])):
        if used + len(text) > max_chars:
            continue
        chosen.append({"id": f"p{page}-{offset}", "page": page, "text": text})
        used += len(text)
    return sorted(chosen, key=lambda x: (x["page"], int(x["id"].split("-")[1])))


def extract_figure(doc, destination: Path) -> dict:
    return extract_figures(doc, destination, 1)[0]


def extract_figures(doc, destination: Path, max_figures: int = 3) -> list[dict]:
    """Render the actual captioned figure band, including vector diagrams.

    Crops are explicitly called excerpts; they may contain adjoining text. If a
    PDF has no identifiable figure/table, do not dress up its title page as art.
    """
    choices = []
    for number, page in enumerate(doc):
        if number >= 40:
            break
        blocks = [b for b in page.get_text("blocks") if len(b) > 6 and b[6] == 0]
        for block in blocks:
            caption = re.sub(r"\s+", " ", block[4]).strip()
            if not CAPTION.match(caption):
                continue
            rect = fitz.Rect(block[:4])
            is_table = caption.lower().startswith("table")
            # Two-column papers: stay in the caption's column; broad captions
            # and single-column articles use the complete printable width.
            in_one_column = rect.x1 < page.rect.width * .53 or rect.x0 > page.rect.width * .47
            if rect.width < page.rect.width * .48 and in_one_column:
                left = 28 if rect.x0 < page.rect.width / 2 else page.rect.width / 2
                right = page.rect.width / 2 if rect.x0 < page.rect.width / 2 else page.rect.width - 28
            else:
                left, right = 28, page.rect.width - 28
            if is_table:  # Table captions usually precede the table.
                top, bottom = max(24, rect.y0 - 6), min(page.rect.height - 25, rect.y1 + 235)
                tables = page.find_tables().tables
                nearby = [fitz.Rect(table.bbox) for table in tables if abs(fitz.Rect(table.bbox).y1 - rect.y0) < 100 or abs(fitz.Rect(table.bbox).y0 - rect.y1) < 100]
                if nearby:
                    nearest = min(nearby, key=lambda box: min(abs(box.y1 - rect.y0), abs(box.y0 - rect.y1)))
                    area = nearest | rect
                    left, top, right, bottom = max(15, area.x0 - 8), max(15, area.y0 - 8), min(page.rect.width - 15, area.x1 + 8), min(page.rect.height - 15, area.y1 + 8)
                else:
                    rules = [fitz.Rect(d["rect"]) for d in page.get_drawings()
                             if d["rect"].height < 3 and d["rect"].width > page.rect.width * .3
                             and rect.y0 - 300 < d["rect"].y0 < rect.y1 + 300]
                    if rules:
                        closest = min(rules, key=lambda box: min(abs(box.y0 - rect.y0), abs(box.y0 - rect.y1)))
                        below = closest.y0 > rect.y1
                        rules = [box for box in rules if (box.y0 > rect.y1) == below]
                    if len(rules) >= 2:
                        area = fitz.Rect(rect)
                        for rule in rules:
                            area |= fitz.Rect(rule.x0, rule.y0 - 1, rule.x1, rule.y1 + 1)
                        left, top, right, bottom = area.x0 - 8, area.y0 - 8, area.x1 + 8, area.y1 + 8
                    else:
                        # Preserve both sides when caption placement is unknown.
                        left, right = 28, page.rect.width - 28
                        top, bottom = max(24, rect.y0 - 260), min(page.rect.height - 25, rect.y1 + 260)
            else:
                top, bottom = max(24, rect.y0 - 280), min(page.rect.height - 25, rect.y1 + 8)
                # A previous prose paragraph ending above the figure gives a
                # safer crop boundary than a fixed-height window.
                prose = [b for b in blocks if b[3] < rect.y0 - 65 and b[3] > top and len(b[4]) > 180 and b[0] < right and b[2] > left]
                if prose:
                    top = max(b[3] for b in prose) + 5
            clip = fitz.Rect(left, top, right, bottom)
            if clip.height < 65:
                continue
            architecture = bool(re.search(r"architecture|overview|data.?flow|block diagram|microarchitecture|pipeline|butterfly|memory|interconnect", caption, re.I))
            score = (0 if is_table else 100) + architecture * 90 + len(EXPERIMENT.findall(caption)) * 10 - number
            choices.append((score, number, clip, caption, is_table))
    if not choices:
        if not len(doc):
            return [{"status": "no_figure", "reason": "原文没有可渲染页面"}]
        # Theory papers often contain no figures. Show the actual first page,
        # explicitly labeled as a page excerpt, never as a fabricated diagram.
        page = doc[0]
        pix = page.get_pixmap(matrix=fitz.Matrix(1.5, 1.5), alpha=False)
        width, height = save_excerpt(pix, destination)
        return [{"id": "page-1", "status": "available", "path": f"assets/papers/{destination.name}", "page": 1,
                "kind": "page_excerpt", "label": "原文首页 · 未识别到图表", "caption": "这是论文原始页面，不是实验图或生成配图。",
                "width": width, "height": height}]
    output, seen_captions = [], set()
    for _, number, clip, caption, is_table in sorted(choices, key=lambda x: -x[0]):
        caption_id = re.match(CAPTION, caption).group(0)
        if caption_id in seen_captions:
            continue
        seen_captions.add(caption_id)
        page = doc[number]
        target = destination if max_figures == 1 else destination.with_name(f"{destination.stem}-p{number+1}-{len(output)+1}.jpg")
        pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), clip=clip, alpha=False)
        width, height = save_excerpt(pix, target)
        context = page.get_text("text", sort=False)
        output.append({
            "id": f"p{number+1}-figure-{len(output)+1}", "status": "available", "path": f"assets/papers/{target.name}",
            "page": number + 1, "kind": "table_excerpt" if is_table else "figure_excerpt",
            "label": f"{caption_id} · PDF 第 {number + 1} 页", "caption": caption[:600],
            "width": width, "height": height, "context": context[:6000],
        })
        if len(output) >= max_figures:
            break
    return output


def extract_document(paper: dict, pdf: Path, source: dict, config: dict, cache: Path, assets: Path) -> dict:
    """Bind every crop and evidence page to the same, already verified document."""
    from scripts.inspect_artifacts import inspect_artifacts
    sha = source["sha256"]
    with fitz.open(str(pdf)) as doc:
        evidence = [{"id": "abstract", "page": 0, "text": paper.get("abstract", "")}]
        evidence.extend(extract_evidence(doc, config.get("enrichment", {}).get("max_evidence_chars", 20000)))
        figures = extract_figures(doc, assets / (sha[:24] + ".jpg"), config.get("enrichment", {}).get("max_figures", 3))
        for fig in figures:
            fig.update(source_url=source["url"], source_version=source["version"], pdf_sha256=sha)
        return {**paper, "original_pdf_url": paper.get("pdf_url", ""), "pdf_url": source["url"],
                "fulltext_status": "available", "pdf_sha256": sha, "pdf_pages": len(doc),
                "fulltext_provenance": source, "evidence": evidence, "figures": figures, "figure": figures[0],
                "code_evidence": inspect_artifacts(doc, paper, config, cache)}


def enrich_one(paper: dict, config: dict, cache: Path, assets: Path, resolver=None) -> dict:
    from scripts.public_fulltext import PublicFulltexts
    owned = resolver is None
    if owned:
        resolver = PublicFulltexts(config, cache, cache / "limits")
    try:
        pdf, source, reasons = resolver.resolve(paper)
        if pdf is not None:
            return extract_document(paper, pdf, source, config, cache, assets)
    except (requests.RequestException, ValueError, RuntimeError, OSError) as exc:
        from scripts.public_fulltext import failure_code
        reasons = ["extraction=" + failure_code(exc)]
    finally:
        if owned:
            resolver.close()
    LOGGER.warning("PDF unavailable for %s: %s", paper.get("id"), ", ".join(reasons))
    return {**paper, "fulltext_status": "unavailable", "fulltext_failures": reasons,
            "evidence": [{"id": "abstract", "page": 0, "text": paper.get("abstract", "")}],
            "figure": {"status": "unavailable", "reason": "本次未取得可核验的全文，仍可从原文入口阅读。"}}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", default="work/candidates.json")
    parser.add_argument("--output", default="work/enriched.json")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--cache", default="work/pdf-cache")
    parser.add_argument("--assets", default="work/paper-assets")
    parser.add_argument("--state", default="work/fulltext-state", help="Persistent public rate ledger and retry times")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    payload = read_json(args.input, None)
    config = load_config(args.config)
    output = []
    # Sequential requests avoid hammering arXiv/ePrint and PyMuPDF threading.
    from scripts.private_library import require_private_output
    for target in [args.output, args.cache, args.assets, args.state]:
        require_private_output(payload, Path(target), Path(args.input))
    from scripts.public_fulltext import PublicFulltexts
    resolver = PublicFulltexts(config, Path(args.cache), Path(args.state))
    try:
        for paper in payload["papers"]:
            enriched = enrich_one(paper, config, Path(args.cache), Path(args.assets), resolver)
            output.append(enriched)
            LOGGER.info("Enriched %s: PDF=%s figure=%s", paper["id"], enriched["fulltext_status"], enriched["figure"]["status"])
    finally:
        resolver.close()
    payload["papers"] = output
    payload["enrichment_version"] = 3
    write_json_atomic(args.output, payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
