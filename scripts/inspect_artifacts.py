"""Read public repository metadata/README. Never execute third-party code."""
from __future__ import annotations
import base64
import hashlib
import os
import re
from pathlib import Path
from urllib.parse import urlparse
from scripts.common import make_session, now_utc, iso_utc, read_json, write_json_atomic

REPO = re.compile(r"https?://(?:www\.)?(github\.com|gitlab\.com)/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)", re.I)


def inspect_artifacts(doc, paper: dict, config: dict, cache: Path) -> list[dict]:
    found = {}
    for page_number, page in enumerate(doc):
        text = page.get_text("text", sort=False)
        links = [link.get("uri", "") for link in page.get_links()]
        for match in REPO.finditer(text + "\n" + "\n".join(links)):
            host, owner, name = match.groups()
            name = name.rstrip(".,;").removesuffix(".git") if hasattr(str, "removesuffix") else re.sub(r"\.git$", "", name.rstrip(".,;"))
            if owner.casefold() in {"orgs", "topics", "search", "settings"}:
                continue
            url = f"https://{host.lower()}/{owner}/{name}"
            pos = text.find(match.group(0))
            context = text[max(0, pos-350):pos+450] if pos >= 0 else text[:1800]
            score = 20 if re.search(r"our (?:code|implementation|artifact)|code (?:is|and)|open.source|available at|availability", context, re.I) else 0
            score += 10 if page_number < 4 else 0
            item = {"url": url, "found_on_page": page_number+1, "paper_context": context, "score": score}
            if url not in found or score > found[url]["score"]:
                found[url] = item
    output = []
    session = make_session(config)
    for item in sorted(found.values(), key=lambda x: -x["score"])[:3]:
        digest = hashlib.sha256(item["url"].encode()).hexdigest()[:24]
        location = cache / f"repo-{digest}.json"
        stored = read_json(location, {})
        if not stored:
            stored = {"checked_at": iso_utc(now_utc()), "accessible": False, "license": "未确认", "readme": "", "files": [], "executed": False}
            try:
                path = urlparse(item["url"]).path.strip("/")
                if urlparse(item["url"]).hostname == "github.com":
                    headers = {"Accept": "application/vnd.github+json"}
                    token = os.getenv("GH_READ_TOKEN", "")
                    if token:
                        headers["Authorization"] = f"Bearer {token}"
                    api = f"https://api.github.com/repos/{path}"
                    response = session.get(api, headers=headers, timeout=20)
                    response.raise_for_status()
                    meta = response.json()
                    readme = session.get(api + "/readme", headers=headers, timeout=20)
                    readme.raise_for_status()
                    readme_text = base64.b64decode(readme.json().get("content", "")).decode("utf-8", errors="replace")
                    listing = session.get(api + "/contents", headers=headers, timeout=20)
                    files = [entry.get("name", "") for entry in listing.json()] if listing.ok and isinstance(listing.json(), list) else []
                    stored.update({"accessible": True, "license": (meta.get("license") or {}).get("spdx_id", "未确认"), "readme": readme_text[:18000], "files": files[:80], "default_branch": meta.get("default_branch"), "description": meta.get("description"), "readme_url": readme.json().get("html_url"), "updated_at": meta.get("pushed_at")})
                else:
                    response = session.get(item["url"], timeout=20)
                    response.raise_for_status()
                    stored["accessible"] = True
                    stored["description"] = "GitLab 项目链接可访问，未核查完整 README 与构建入口"
            except Exception:
                stored["inspection_note"] = "公开接口暂不可用；开源范围与运行方式未确认"
            location.parent.mkdir(parents=True, exist_ok=True)
            write_json_atomic(location, stored)
        output.append({**item, **stored})
    return output
