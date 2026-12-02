#!/usr/bin/env python3
"""Send the ranked issue through every configured WeChat notification channel."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any, Callable

import requests

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.common import load_config, read_json, safe_error  # noqa: E402


def resolve_site_url(config: dict[str, Any]) -> str:
    explicit = os.getenv("SITE_URL", "").strip()
    if explicit:
        return explicit.rstrip("/") + "/"
    repository = os.getenv("GITHUB_REPOSITORY", "").strip()
    if "/" in repository:
        owner, name = repository.split("/", 1)
        return f"https://{owner}.github.io/{name}/"
    configured = str(config.get("site", {}).get("default_url") or "").strip()
    if configured:
        return configured.rstrip("/") + "/"
    return "https://YOUR_GITHUB_USERNAME.github.io/YOUR_REPOSITORY/"


def compose_message(issue: dict[str, Any], site_url: str) -> tuple[str, str]:
    papers = issue.get("papers") or []
    distribution = issue.get("distribution") or {}
    gold_count = int(distribution.get("3", 0))
    date_text = str(issue.get("date") or "")
    month_day = date_text[5:].replace("-", ".") if len(date_text) >= 10 else date_text
    if gold_count:
        title = f"【出金×{gold_count}】今日论文盲盒 ({month_day})"
    else:
        title = f"【早八论文】今日 {len(papers)} 篇已就绪 ({month_day})"

    lines = [
        f"★★★ {int(distribution.get('3', 0))}篇 · ★★ {int(distribution.get('2', 0))}篇 · ★ {int(distribution.get('1', 0))}篇 · ○ {int(distribution.get('0', 0))}篇",
        "",
    ]
    mix = issue.get("reading_mix") or {}
    if mix:
        lines.extend([f"近期新作 {mix.get('fresh', 0)} 篇 · 近两年硬件补读 {mix.get('backfill', 0)} 篇", ""])
    notable = [paper for paper in papers if int(paper.get("stars", 0)) >= 2]
    if notable:
        lines.append("**今日重点**")
        lines.append("")
        for paper in notable:
            stars = "★" * int(paper.get("stars", 0))
            headline = paper.get("title_zh") or paper.get("title") or "未命名论文"
            insight = (
                paper.get("gold_reason")
                or paper.get("innovation")
                or paper.get("summary")
                or paper.get("highlight")
                or "建议查看卡片详情"
            )
            track = f"【补读 · {paper.get('published_date', '')}】" if paper.get("reading_track") == "backfill" else ""
            lines.append(f"- {stars} {track}**{headline}**：{insight}")
        lines.append("")
    elif not papers:
        lines.extend(["新作与近两年顶刊顶会补读池暂没有未读的合格硬件论文，可先翻阅往期。", ""])
    lines.extend(["**直达卡片流**", "", site_url])
    source_meta = issue.get("source_meta") or {}
    if source_meta.get("source_errors") or source_meta.get("source_warnings"):
        lines.extend(["", "本期部分数据源访问异常，已展示成功抓取的结果。"])
    return title, "\n".join(lines)


def send_pushplus(session: requests.Session, title: str, body: str) -> None:
    response = session.post(
        "https://www.pushplus.plus/send",
        json={
            "token": os.environ["PUSHPLUS_TOKEN"],
            "title": title,
            "content": body,
            "template": "markdown",
        },
        timeout=30,
    )
    response.raise_for_status()
    payload = response.json()
    if int(payload.get("code", -1)) != 200:
        raise RuntimeError(f"PushPlus rejected the message: code={payload.get('code')} msg={payload.get('msg')}")


def send_wxpusher(session: requests.Session, title: str, body: str) -> None:
    response = session.post(
        "https://wxpusher.zjiecode.com/api/send/message",
        json={
            "appToken": os.environ["WXPUSHER_APP_TOKEN"],
            "content": body,
            "summary": title[:100],
            "contentType": 3,
            "uids": [uid.strip() for uid in os.environ["WXPUSHER_UID"].split(",") if uid.strip()],
            "url": resolve_site_url(load_config()),
        },
        timeout=30,
    )
    response.raise_for_status()
    payload = response.json()
    if not payload.get("success") and int(payload.get("code", -1)) != 1000:
        raise RuntimeError(f"WxPusher rejected the message: code={payload.get('code')} msg={payload.get('msg')}")


def send_serverchan(session: requests.Session, title: str, body: str) -> None:
    key = os.environ["SERVERCHAN_KEY"]
    response = session.post(
        f"https://sctapi.ftqq.com/{key}.send",
        data={"title": title.replace("\n", " "), "desp": body},
        timeout=30,
    )
    response.raise_for_status()
    payload = response.json()
    if int(payload.get("code", -1)) != 0:
        raise RuntimeError(f"ServerChan rejected the message: code={payload.get('code')} message={payload.get('message')}")


def configured_channels() -> list[tuple[str, Callable[[requests.Session, str, str], None]]]:
    channels: list[tuple[str, Callable[[requests.Session, str, str], None]]] = []
    if os.getenv("PUSHPLUS_TOKEN"):
        channels.append(("PushPlus", send_pushplus))
    if os.getenv("WXPUSHER_APP_TOKEN") and os.getenv("WXPUSHER_UID"):
        channels.append(("WxPusher", send_wxpusher))
    if os.getenv("SERVERCHAN_KEY"):
        channels.append(("ServerChan", send_serverchan))
    return channels


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", default="data/latest.json")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    issue = read_json(args.data, None)
    if not isinstance(issue, dict):
        raise SystemExit(f"Invalid issue JSON: {args.data}")
    config = load_config(args.config)
    site_url = resolve_site_url(config)
    title, body = compose_message(issue, site_url)
    if args.dry_run:
        print(title)
        print("-" * 48)
        print(body)
        return 0
    enabled = os.getenv("NOTIFICATIONS_ENABLED", str(config.get("notifications", {}).get("enabled", False))).lower() == "true"
    if not enabled:
        print("Notifications disabled: debugging mode. No messages sent.")
        return 0
    channels = configured_channels()
    if not channels:
        print("No notification secret configured; skipping WeChat notification.")
        return 0
    session = requests.Session()
    failures: list[str] = []
    for name, sender in channels:
        try:
            sender(session, title, body)
            print(f"{name}: accepted")
        except (requests.RequestException, RuntimeError, ValueError) as exc:
            failures.append(f"{name}: {safe_error(exc)}")
            print(f"{name}: failed ({safe_error(exc)})", file=sys.stderr)
    if failures:
        raise SystemExit("One or more notification channels failed: " + "; ".join(failures))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
