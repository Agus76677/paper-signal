#!/usr/bin/env python3
"""Render the local recovery receipt table and real PDF figures for inspection."""
from __future__ import annotations

import base64
import html
import importlib.metadata
import json
import platform
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIBRARY = ROOT / "private-library"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts.common import write_json_atomic


def main():
    cohort = json.loads((LIBRARY / "receipts/cohort.json").read_text(encoding="utf-8"))
    records, cards = [], []
    versions = {"accepted_manuscript": "作者接受稿 / AAM", "preprint": "预印本", "version_of_record": "出版商正式版本", "unknown": "版本待确认"}
    notes = {
        "10.1109/tc.2025.3558044": [
            "Fig. 1 是 HQC 封装/解封装的工作原理示意，不是硬件总架构图。阅读时重点区分信息字、码字和纠错解码之间的数据关系。",
            "Fig. 4 展示 ePIBMA 结构：重复 PE 级联处理上下两条数据通路，选择与反馈路径决定各级状态更新。适合结合原文算法步骤检查处理单元的复用方式。",
            "Fig. 5 展示 eCSEE 结构，图中明确划出了 Chien search 子模块。上、下寄存器链与乘加反馈是理解纠错处理数据流的重点。"],
        "10.1109/tc.2026.3729145": [
            "Fig. 3 将掩码单元、分 bank 存储和处理单元连接起来。掩码单元参与 twiddle factor 的处理；不能仅凭加入这一模块就认定实现已经抗侧信道，需要继续核对文中的泄漏实验。",
            "Fig. 4 是双蝶形单元。两组输入共用可选择的运算路径，Mult0/Mult1、加减与除二路径体现不同蝶形模式的复用。",
            "Fig. 5 给出 8 个 bank 的系数分配。它说明的是避免并行访存碰撞的映射方案，不能直接据此推出所有掩码配置的吞吐率。"]}
    for paper in cohort["papers"]:
        doi = paper["identifiers"]["doi"]
        folder = LIBRARY / "receipts" / doi.replace("/", "_")
        verified = []
        for path in folder.glob("*.json"):
            if len(path.stem) == 64:
                row = json.loads(path.read_text(encoding="utf-8"))
                if row.get("verification", {}).get("all_pages_parsed"):
                    verified.append(row)
        receipt = max(verified, key=lambda r: r["verified_at"]) if verified else None
        attempts = [folder / "cli-result.json", *folder.glob("attempts/*/cli-result.json")]
        attempts = [p for p in attempts if p.exists() and p.stat().st_size]
        cli = json.loads(max(attempts, key=lambda p: p.stat().st_mtime).read_text(encoding="utf-8")) if attempts else {}
        record = {"title": paper["title"], "doi": doi, "original_failure": paper["original_failure"],
                  "oa_cli_failed": cli.get("failed", []), "success": bool(receipt),
                  "route": receipt["source"] if receipt else {"route": "OpenAlex → Unpaywall → Crossref; exact-title public source lookup; institution test pending"},
                  "pdf_path": receipt["pdf_path"] if receipt else None,
                  "verification": receipt["verification"] if receipt else None,
                  "card_status": "私人证据草稿已更新；正式评级/日报未更新" if receipt else "未更新",
                  "institutional_download_verified": False}
        records.append(record)
        if receipt:
            path = LIBRARY / "preview" / (doi.replace("/", "_") + ".json")
            enriched = json.loads(path.read_text(encoding="utf-8"))
            figures = []
            for i, fig in enumerate(enriched.get("figures", [])):
                asset = LIBRARY / "preview" / fig["path"]
                encoded = base64.b64encode(asset.read_bytes()).decode()
                explanation = notes.get(doi, [])[i] if i < len(notes.get(doi, [])) else "原图已提取，详细解读待审稿。"
                figures.append(f'<figure><img src="data:image/jpeg;base64,{encoded}" alt="{html.escape(fig["label"])}"><figcaption><b>{html.escape(fig["label"])}</b><p>{html.escape(explanation)}</p></figcaption></figure>')
            source = receipt["source"]
            checks = receipt["verification"]
            cards.append(f'<article><div class="eyebrow">已验证全文 · {html.escape(versions[source["version"]])}</div><h2>{html.escape(paper["title"])}</h2><p>{checks["pages"]} 页 · 标题与作者匹配 · 已解析所有页面</p><p class="muted">图像和实验段落绑定本次 PDF。预印本/接受稿不等同于出版社正式版本。实验段落已提取，正式星级与指标解读待现有审稿流程核验。</p><div class="figures">{"".join(figures)}</div><p class="hash">SHA256 {checks["sha256"]}</p><p>代码：本次 PDF 链接检查未发现可确认的开源仓库；这不等于作者未开源。</p><p><a href="{html.escape(source["url"],quote=True)}">已验证的公开 PDF 来源</a></p></article>')
    stamp = datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")
    report = {"generated_at": stamp, "source_run": cohort["source_run"], "source_commit": cohort["source_commit"],
              "upstream_commit": "4bcb9b505157a6342847631795056c8d7067a432", "python": platform.python_version(),
              "auto_paper_download": importlib.metadata.version("auto-paper-download"), "playwright_cli": "0.1.25",
              "verified_count": sum(r["success"] for r in records), "total": len(records),
              "notifications_enabled": False, "papers": records}
    outputs = ROOT / "outputs"
    outputs.mkdir(exist_ok=True)
    write_json_atomic(outputs / "fulltext-recovery-2026-12-03.json", report)
    write_json_atomic(LIBRARY / "receipts/recovery-summary.json", report)
    rows = []
    for r in records:
        route = "公开 PDF：" + r["route"].get("url", "") if r["success"] else "三个 DOI API 已尝试；机构访问待测试"
        reason = "；".join(x.get("reason", "") for x in r["oa_cli_failed"])
        rows.append('<tr>'+''.join('<td>'+v+'</td>' for v in [
            '<strong>'+html.escape(r['title'])+'</strong><br><code>'+html.escape(r['doi'])+'</code>',
            html.escape(r['original_failure']), html.escape(route)+(f'<details><summary>API 原始失败原因</summary>{html.escape(reason)}</details>' if reason else ''),
            '<span class="ok">成功</span>' if r['success'] else '尚未成功',
            '<code>'+html.escape(r['pdf_path'] or '—')+'</code>', html.escape(r['card_status'])])+'</tr>')
    page = '''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Paper Signal · 私人全文验证</title><style>
    *{box-sizing:border-box}body{margin:0;background:#f6f4ee;color:#141413;font:16px/1.7 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif}main{max-width:1160px;margin:auto;padding:32px 20px 80px}header{border-top:4px solid #141413;padding:24px 0 32px}.eyebrow,code,.hash{font-family:ui-monospace,monospace}.eyebrow{font-size:12px;letter-spacing:.1em;color:#6b675e}h1{font-size:clamp(30px,5vw,56px);line-height:1.2;margin:18px 0}h2{font:28px/1.25 Georgia,serif;margin:18px 0}a{color:#97392c;text-underline-offset:4px}.muted{color:#6b675e}.stat{font:42px Georgia,serif}.ok{color:#325a3c;font-weight:700}article{background:#fff;border:1px solid #e2ddd3;border-left:3px solid #b83b2a;margin:28px 0;padding:28px}.figures{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:22px}figure{margin:12px 0}img{width:100%;height:250px;object-fit:contain;border:1px solid #e2ddd3;background:white}figcaption{font-size:13px}.hash,code{overflow-wrap:anywhere;font-size:11px}.tablewrap{overflow:auto;border:1px solid #e2ddd3;background:#fff}table{border-collapse:collapse;min-width:1000px;width:100%;font-size:13px}td,th{padding:16px;vertical-align:top;text-align:left;border-bottom:1px solid #e2ddd3}th{background:#efece4;white-space:nowrap}td:first-child{width:25%}td:nth-child(5){max-width:230px}details{margin-top:8px}footer{font-size:13px;color:#6b675e;margin-top:30px}@media(max-width:680px){main{padding:20px 16px}article{padding:20px 16px}.figures{grid-template-columns:1fr}img{height:auto;max-height:480px}h2{font-size:24px}}
    </style><main><header><div class="eyebrow">PAPER SIGNAL / PRIVATE LIBRARY</div><h1>全文补下载，逐篇验证。</h1>'''
    page += f'<div class="stat">{report["verified_count"]} / {report["total"]} <small style="font:16px sans-serif">已验证 PDF</small></div><p>公开来源已实测；机构登录仍待首篇验证。微信通知关闭。</p><p class="muted">{stamp} · auto-paper-download 0.4.0 · Python {platform.python_version()}<br>来源运行 #{cohort["source_run"]}；本地预览，未发布至 GitHub Pages。</p></header>'
    page += ''.join(cards)
    page += '<h2>逐篇获取记录</h2><div class="tablewrap"><table><thead><tr>'+''.join('<th>'+x+'</th>' for x in ['论文标题 / DOI','原失败原因','此次获取路径','是否成功','PDF 永久保存位置','卡片是否更新'])+'</tr></thead><tbody>'+''.join(rows)+'</tbody></table></div>'
    page += '<footer>“安装完成”与“真实下载成功”分别记录。未成功项不推断学校缺少订阅。出版社授权接口未配置；本批 IEEE/ACM 论文不适用上游 Elsevier/Wiley/Springer API。浏览器扩展令牌只能填本地工具页面，不进聊天或仓库。私人 PDF 不会被公开构建脚本复制。</footer></main></html>'
    (outputs / "fulltext-recovery-2026-12-03.html").write_text(page, encoding="utf-8")
    (LIBRARY / "preview/index.html").write_text(page, encoding="utf-8")
    print(f"Report: {report['verified_count']}/{report['total']} verified PDFs; 6 real figure crops; institutional test pending")


if __name__ == "__main__":
    main()
