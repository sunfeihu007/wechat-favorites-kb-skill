#!/usr/bin/env python3
"""Fetch full text for recent WeChat favorite article links."""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import random
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from datetime import date, datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import rebuild_obsidian_usage_wiki as usage


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INPUT = ROOT / "reports" / "data.json"
DEFAULT_DB = ROOT / "raw" / "favorite_decrypted.db"
DEFAULT_OUTPUT = ROOT / "raw_articles"
DEFAULT_STATUS = ROOT / "metadata" / "fulltext_fetch_status.json"
DEFAULT_REPORT = ROOT / "metadata" / "fulltext_fetch_report.json"
DEFAULT_OBSIDIAN_REPORT = ROOT / "obsidian" / "07 全文抓取报告.md"

BLOCK_TAGS = {
    "address",
    "article",
    "aside",
    "blockquote",
    "br",
    "dd",
    "details",
    "div",
    "dl",
    "dt",
    "figcaption",
    "figure",
    "footer",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "header",
    "hr",
    "li",
    "main",
    "ol",
    "p",
    "pre",
    "section",
    "table",
    "tbody",
    "td",
    "tfoot",
    "th",
    "thead",
    "tr",
    "ul",
}
SKIP_TAGS = {"script", "style", "noscript", "svg", "canvas"}
DROP_LINE_MARKERS = (
    "微信扫一扫",
    "长按二维码",
    "继续滑动看下一个",
    "向上滑动看下一个",
    "喜欢此内容的人还喜欢",
    "该公众号已迁移",
    "赞赏",
)
UNAVAILABLE_MARKERS = (
    ("deleted", "该内容已被发布者删除"),
    ("complaint_blocked", "此内容因违规无法查看"),
    ("stopped", "已停止访问该网页"),
    ("wechat_client_only", "请在微信客户端打开链接"),
    ("rate_limited", "访问过于频繁"),
    ("environment_error", "环境异常"),
    ("not_found", "页面不存在"),
)


class WeChatContentParser(HTMLParser):
    """Extract markdown-like article content from #js_content."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.in_content = False
        self.content_depth = 0
        self.skip_depth = 0
        self.done = False
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        attr = {key.lower(): value or "" for key, value in attrs}
        if self.done:
            return
        if not self.in_content and attr.get("id") == "js_content":
            self.in_content = True
            self.content_depth = 1
            self._newline(2)
            return
        if not self.in_content:
            return
        self.content_depth += 1
        if tag in SKIP_TAGS:
            self.skip_depth += 1
            return
        if self.skip_depth:
            return
        if tag in BLOCK_TAGS:
            self._newline(2 if tag in {"h1", "h2", "h3", "h4", "h5", "h6", "p", "section"} else 1)
        if tag == "li":
            self._append("- ")
        if tag == "img":
            src = attr.get("data-src") or attr.get("src") or attr.get("data-original") or ""
            alt = clean_text(attr.get("alt") or attr.get("title") or "image")
            if src.startswith("//"):
                src = "https:" + src
            if src.startswith(("http://", "https://")):
                self._newline(1)
                self._append(f"![{alt}]({src})")
                self._newline(1)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if self.done or not self.in_content:
            return
        if tag in SKIP_TAGS and self.skip_depth:
            self.skip_depth -= 1
        elif not self.skip_depth and tag in BLOCK_TAGS:
            self._newline(1)
        self.content_depth -= 1
        if self.content_depth <= 0:
            self.in_content = False
            self.done = True

    def handle_data(self, data: str) -> None:
        if self.in_content and not self.skip_depth and not self.done:
            self._append_text(data)

    def handle_entityref(self, name: str) -> None:
        self.handle_data(f"&{name};")

    def handle_charref(self, name: str) -> None:
        self.handle_data(f"&#{name};")

    def markdown(self) -> str:
        return normalize_markdown("".join(self.parts))

    def _append_text(self, value: str) -> None:
        text = html.unescape(value).replace("\xa0", " ")
        text = re.sub(r"[ \t\r\f\v]+", " ", text)
        text = text.strip()
        if not text:
            return
        if self.parts:
            prev = self.parts[-1][-1:] if self.parts[-1] else ""
            if prev and prev not in {" ", "\n"} and prev.isascii() and text[0].isascii() and prev.isalnum() and text[0].isalnum():
                self.parts.append(" ")
        self.parts.append(text)

    def _append(self, value: str) -> None:
        self.parts.append(value)

    def _newline(self, count: int) -> None:
        existing = 0
        for part in reversed(self.parts):
            for ch in reversed(part):
                if ch == "\n":
                    existing += 1
                else:
                    break
            if part and not part.endswith("\n"):
                break
        needed = max(0, count - existing)
        if needed:
            self.parts.append("\n" * needed)


class PageMetaParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, str] = {}
        self.capture_id: str | None = None
        self.capture_depth = 0
        self.capture_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = {key.lower(): value or "" for key, value in attrs}
        if tag.lower() == "meta":
            name = attr.get("name") or attr.get("property") or attr.get("itemprop")
            content = attr.get("content")
            if name and content:
                self.meta[name.lower()] = clean_text(content)
        element_id = attr.get("id")
        if element_id in {"js_name", "js_author_name"}:
            self.capture_id = element_id
            self.capture_depth = 1
            self.capture_parts = []
        elif self.capture_id:
            self.capture_depth += 1

    def handle_endtag(self, tag: str) -> None:
        if not self.capture_id:
            return
        self.capture_depth -= 1
        if self.capture_depth <= 0:
            self.meta[self.capture_id] = clean_text(" ".join(self.capture_parts))
            self.capture_id = None
            self.capture_parts = []

    def handle_data(self, data: str) -> None:
        if self.capture_id:
            text = clean_text(data)
            if text:
                self.capture_parts.append(text)


def clean_text(value: Any, max_len: int | None = None) -> str:
    text = "" if value is None else str(value)
    text = html.unescape(text)
    text = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), text)
    text = re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), text)
    text = text.replace("\\/", "/").replace('\\"', '"').replace("\\'", "'")
    text = re.sub(r"\s+", " ", text).strip()
    if max_len and len(text) > max_len:
        return text[: max_len - 1].rstrip() + "..."
    return text


def regex_first(patterns: list[str], text: str) -> str:
    for pattern in patterns:
        match = re.search(pattern, text, re.S | re.I)
        if match:
            return clean_text(match.group(1))
    return ""


def parse_wechat_metadata(doc: str) -> dict[str, str]:
    parser = PageMetaParser()
    parser.feed(doc)
    meta = parser.meta
    ct = regex_first(
        [
            r"var\s+ct\s*=\s*[\"']?(\d{10})[\"']?\s*;",
            r"[\"']ct[\"']\s*:\s*[\"']?(\d{10})[\"']?",
        ],
        doc,
    )
    published_at = ""
    if ct:
        try:
            published_at = datetime.fromtimestamp(int(ct)).strftime("%Y-%m-%d %H:%M:%S")
        except (ValueError, OSError):
            published_at = ""
    if not published_at:
        published_at = regex_first(
            [
                r"publish_time\s*=\s*[\"']([^\"']+)[\"']",
                r"[\"']publish_time[\"']\s*:\s*[\"']([^\"']+)[\"']",
            ],
            doc,
        )
    return {
        "title": meta.get("og:title")
        or meta.get("twitter:title")
        or regex_first([r"var\s+msg_title\s*=\s*[\"'](.*?)[\"']\s*;"], doc),
        "desc": meta.get("description")
        or meta.get("og:description")
        or regex_first([r"var\s+msg_desc\s*=\s*[\"'](.*?)[\"']\s*;"], doc),
        "publisher": meta.get("js_name")
        or meta.get("author")
        or regex_first([r"nick_name\s*:\s*[\"']([^\"']*)[\"']"], doc),
        "publisher_id": regex_first(
            [
                r"user_name\s*:\s*[\"']([^\"']*)[\"']",
                r"var\s+user_name\s*=\s*[\"'](.*?)[\"']\s*;",
            ],
            doc,
        ),
        "author": meta.get("js_author_name")
        or regex_first(
            [
                r"var\s+author\s*=\s*[\"'](.*?)[\"']\s*;",
                r"appmsg_author\s*=\s*[\"'](.*?)[\"']",
            ],
            doc,
        ),
        "published_at": published_at,
    }


def normalize_markdown(text: str) -> str:
    text = html.unescape(text).replace("\xa0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    lines: list[str] = []
    blank = 0
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if line and any(marker in line for marker in DROP_LINE_MARKERS):
            continue
        if not line:
            blank += 1
            if blank <= 1 and lines:
                lines.append("")
            continue
        blank = 0
        lines.append(line)
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_wechat_body(doc: str) -> str:
    parser = WeChatContentParser()
    parser.feed(doc)
    body = parser.markdown()
    if body:
        return body
    fallback = re.sub(r"<(script|style|noscript|svg|canvas)\b.*?</\1>", " ", doc, flags=re.S | re.I)
    fallback = re.sub(r"<[^>]+>", "\n", fallback)
    return normalize_markdown(fallback)


def detect_unavailable(doc: str) -> str:
    compact = clean_text(doc[:8000])
    for reason, marker in UNAVAILABLE_MARKERS:
        if marker in compact:
            return reason
    return ""


def is_wechat_article_url(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    return parsed.netloc.endswith("mp.weixin.qq.com") and parsed.path.startswith("/s")


def fetch_html(url: str, timeout: int, retries: int) -> str:
    last_error: Exception | None = None
    for attempt in range(retries + 1):
        try:
            request = urllib.request.Request(
                url,
                headers={
                    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/136.0.0.0 Safari/537.36",
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.7",
                    "Cache-Control": "no-cache",
                    "Referer": "https://mp.weixin.qq.com/",
                },
            )
            with urllib.request.urlopen(request, timeout=timeout) as response:
                charset = response.headers.get_content_charset() or "utf-8"
                return response.read().decode(charset, errors="replace")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = exc
            if attempt < retries:
                time.sleep(min(2.0, 0.6 + attempt * 0.6))
    raise RuntimeError(str(last_error) if last_error else "fetch failed")


def content_hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


def yaml_scalar(value: Any) -> str:
    return json.dumps("" if value is None else str(value), ensure_ascii=False)


def yaml_list(values: list[str]) -> str:
    if not values:
        return "[]"
    return "\n" + "\n".join(f"  - {yaml_scalar(value)}" for value in values)


def article_path(output_dir: Path, item: dict[str, Any], title: str) -> Path:
    dt = usage.item_dt(item) or datetime.now()
    safe_title = usage.safe_name(title, fallback=f"favorite-{item['id']}", max_len=78)
    filename = f"{dt.date().isoformat()} fav-{item['id']} {safe_title}.md"
    return output_dir / str(dt.year) / filename


def build_markdown(item: dict[str, Any], meta: dict[str, str], body: str, category: str, tags: list[str]) -> str:
    title = meta.get("title") or usage.clean(item.get("title")) or f"微信收藏 {item['id']}"
    desc = meta.get("desc") or usage.clean(item.get("desc"))
    publisher = meta.get("publisher") or usage.clean(item.get("publisher")) or "未知发布者"
    publisher_id = meta.get("publisher_id") or usage.clean(item.get("publisher_id"))
    author = meta.get("author") or usage.clean(item.get("author"))
    collected_at = usage.clean(item.get("timestamp"))
    raw_source = usage.clean(item.get("raw_source") or item.get("source"))
    source_url = usage.clean(item.get("link"))
    created = collected_at[:10]
    fm = [
        "---",
        "type: wechat-fulltext",
        f"title: {yaml_scalar(title)}",
        f"created: {yaml_scalar(created)}",
        f"collected_at: {yaml_scalar(collected_at)}",
        f"published_at: {yaml_scalar(meta.get('published_at', ''))}",
        f"category: {yaml_scalar(category)}",
        f"author: {yaml_scalar(author)}",
        f"publisher: {yaml_scalar(publisher)}",
        f"publisher_id: {yaml_scalar(publisher_id)}",
        f"raw_source_id: {yaml_scalar(raw_source)}",
        f"source_url: {yaml_scalar(source_url)}",
        f"favorite_id: {yaml_scalar(item.get('id'))}",
        f"content_hash: {yaml_scalar(content_hash(body))}",
        f"usage_tags:{yaml_list(tags)}",
        "tags:",
        "  - 微信收藏",
        "  - 微信全文",
    ]
    fm.extend(f"  - {yaml_scalar('分类/' + category.replace(' ', '_'))}" for _ in [None])
    fm.extend(f"  - {yaml_scalar('标签/' + tag.replace(' ', '_'))}" for tag in tags)
    fm.append("---")
    sections = ["\n".join(fm), f"# {title}"]
    sections.append("## 来源")
    source_lines = [
        f"- 收藏时间：{collected_at or '未知'}",
        f"- 发布时间：{meta.get('published_at') or '页面未提供'}",
        f"- 作者：{author or '页面未提供'}",
        f"- 发布者：{publisher}",
        f"- 原始来源 ID：`{raw_source or '未知'}`",
        f"- 原文链接：{source_url}",
    ]
    sections.append("\n".join(source_lines))
    if desc:
        sections.append("## 页面摘要")
        sections.append(desc)
    sections.append("## 正文")
    sections.append(body or "正文未抓取成功。")
    return "\n\n".join(sections).strip() + "\n"


def load_status(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"entries": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"entries": {}}
    if "entries" not in data or not isinstance(data["entries"], dict):
        data["entries"] = {}
    return data


def write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def select_items(data_path: Path, db_path: Path, start: date, end: date) -> list[dict[str, Any]]:
    items = usage.load_items(data_path, db_path, start, end)
    return [item for item in items if is_wechat_article_url(usage.clean(item.get("link")))]


def update_status_header(status: dict[str, Any], args: argparse.Namespace, total: int) -> None:
    status.update(
        {
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "start": args.start,
            "end": args.end,
            "target_total": total,
            "output_dir": str(args.output),
            "method": "direct_http_js_content",
            "min_body_chars": args.min_body_chars,
        }
    )


def summarize_entries(entries: dict[str, Any]) -> dict[str, int]:
    summary = {"success": 0, "partial": 0, "failed": 0, "skipped_success": 0}
    for entry in entries.values():
        status = entry.get("status")
        if status in summary:
            summary[status] += 1
    return summary


def write_reports(
    status: dict[str, Any],
    report_path: Path,
    obsidian_report_path: Path,
    run_summary: dict[str, Any],
    write_obsidian: bool,
) -> None:
    entries = status.get("entries", {})
    total_by_status: dict[str, int] = {}
    for entry in entries.values():
        key = str(entry.get("status") or "unknown")
        total_by_status[key] = total_by_status.get(key, 0) + 1
    failures = [
        {
            "favorite_id": entry.get("favorite_id"),
            "title": entry.get("title"),
            "url": entry.get("url"),
            "reason": entry.get("reason") or entry.get("error"),
        }
        for entry in entries.values()
        if entry.get("status") in {"failed", "partial"}
    ]
    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "target_total": status.get("target_total"),
        "total_by_status": total_by_status,
        "run_summary": run_summary,
        "output_dir": status.get("output_dir"),
        "status_path": str(DEFAULT_STATUS),
        "failures": failures[:300],
    }
    write_json(report_path, report)
    if not write_obsidian:
        return
    lines = [
        "# 全文抓取报告",
        "",
        f"- 生成时间：{report['generated_at']}",
        f"- 时间范围：{status.get('start')} 到 {status.get('end')}",
        f"- 目标微信文章数：{status.get('target_total')}",
        f"- 全文目录：`{status.get('output_dir')}`",
        f"- 状态文件：`{DEFAULT_STATUS}`",
        f"- 机器报告：`{report_path}`",
        "",
        "## 状态汇总",
        "",
    ]
    for key in ["success", "partial", "failed"]:
        lines.append(f"- {key}：{total_by_status.get(key, 0)}")
    lines.extend(
        [
            "",
            "## 失败与待补抓",
            "",
        ]
    )
    if failures:
        for item in failures[:80]:
            lines.append(f"- `{item.get('favorite_id')}` {item.get('title') or '无标题'}：{item.get('reason') or 'unknown'}")
    else:
        lines.append("- 暂无。")
    lines.extend(
        [
            "",
            "## 后续使用",
            "",
            "- `raw_articles/` 是后续向量检索、Graphify 重新编译和 AI 分类的正文输入层。",
            "- `metadata/fulltext_fetch_status.json` 可以用于定位某篇收藏对应的全文 Markdown。",
            "- `partial` 和 `failed` 适合用 Chrome/CDP 或微信客户端登录态做二次补抓。",
        ]
    )
    obsidian_report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def process_item(item: dict[str, Any], args: argparse.Namespace) -> dict[str, Any]:
    url = usage.clean(item.get("link"))
    doc = fetch_html(url, args.timeout, args.retries)
    unavailable = detect_unavailable(doc)
    meta = parse_wechat_metadata(doc)
    body = extract_wechat_body(doc)
    title = meta.get("title") or usage.clean(item.get("title")) or f"微信收藏 {item['id']}"
    desc = meta.get("desc") or usage.clean(item.get("desc"))
    text_for_classify = " ".join([title, desc, body[:4000], usage.clean(item.get("search_key"))])
    category, tags, reasons = usage.classify(text_for_classify)
    if item.get("_override_category"):
        category = usage.clean(item["_override_category"])
    if item.get("_override_tags"):
        tags = [usage.clean(tag) for tag in item["_override_tags"] if usage.clean(tag)]
    body_chars = len(re.sub(r"\s+", "", body))
    status = "success" if body_chars >= args.min_body_chars and not unavailable else "partial"
    reason = unavailable or (f"body_too_short:{body_chars}" if body_chars < args.min_body_chars else "")
    output_path = article_path(args.output, item, title)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(build_markdown(item, meta, body, category, tags), encoding="utf-8")
    return {
        "favorite_id": str(item.get("id")),
        "status": status,
        "reason": reason,
        "title": title,
        "url": url,
        "path": str(output_path.relative_to(ROOT)),
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
        "body_chars": body_chars,
        "publisher": meta.get("publisher") or usage.clean(item.get("publisher")),
        "author": meta.get("author") or usage.clean(item.get("author")),
        "published_at": meta.get("published_at", ""),
        "category": category,
        "usage_tags": tags,
        "classification_reasons": reasons,
        "method": "direct_http",
    }


def record_result(
    item: dict[str, Any],
    future: Future[dict[str, Any]] | None,
    entries: dict[str, Any],
    run_summary: dict[str, int],
    error: Exception | None = None,
) -> None:
    favorite_id = str(item.get("id"))
    run_summary["attempted"] += 1
    try:
        if error:
            raise error
        if future is None:
            raise RuntimeError("missing future")
        entry = future.result()
        entries[favorite_id] = entry
        run_summary[entry["status"]] += 1
    except Exception as exc:  # noqa: BLE001 - batch jobs must preserve failure detail and continue
        entries[favorite_id] = {
            "favorite_id": favorite_id,
            "status": "failed",
            "reason": "exception",
            "error": str(exc)[:500],
            "title": usage.clean(item.get("title")),
            "url": usage.clean(item.get("link")),
            "fetched_at": datetime.now().isoformat(timespec="seconds"),
            "method": "direct_http",
        }
        run_summary["failed"] += 1


def checkpoint(
    args: argparse.Namespace,
    status: dict[str, Any],
    run_summary: dict[str, int],
    processed: int,
    total: int,
) -> None:
    update_status_header(status, args, total)
    write_json(args.status, status)
    write_reports(status, args.report, args.obsidian_report, run_summary, not args.no_obsidian_report)
    print(json.dumps({"processed": processed, **run_summary}, ensure_ascii=False), flush=True)


def sleep_between_submits(args: argparse.Namespace) -> None:
    if args.sleep:
        time.sleep(args.sleep + random.random() * args.jitter)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--status", type=Path, default=DEFAULT_STATUS)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--obsidian-report", type=Path, default=DEFAULT_OBSIDIAN_REPORT)
    parser.add_argument("--start", default="2023-05-23")
    parser.add_argument("--end", default="2026-05-24")
    parser.add_argument("--timeout", type=int, default=20)
    parser.add_argument("--retries", type=int, default=1)
    parser.add_argument("--sleep", type=float, default=0.25)
    parser.add_argument("--jitter", type=float, default=0.1)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--min-body-chars", type=int, default=120)
    parser.add_argument("--checkpoint-every", type=int, default=25)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--no-obsidian-report", action="store_true")
    args = parser.parse_args()

    start = datetime.strptime(args.start, "%Y-%m-%d").date()
    end = datetime.strptime(args.end, "%Y-%m-%d").date()
    items = select_items(args.input, args.db, start, end)
    if args.limit:
        items = items[: args.limit]
    status = load_status(args.status)
    update_status_header(status, args, len(items))
    entries = status["entries"]
    if args.dry_run:
        print(json.dumps({"target_total": len(items), "first_ids": [item["id"] for item in items[:10]]}, ensure_ascii=False, indent=2))
        return 0

    run_summary: dict[str, int] = {
        "target": len(items),
        "attempted": 0,
        "success": 0,
        "partial": 0,
        "failed": 0,
        "skipped_success": 0,
    }
    pending_items: list[dict[str, Any]] = []
    for item in items:
        favorite_id = str(item.get("id"))
        existing = entries.get(favorite_id)
        if existing and existing.get("status") == "success" and not args.refresh:
            run_summary["skipped_success"] += 1
            continue
        pending_items.append(item)

    if args.workers <= 1:
        for item in pending_items:
            try:
                entry = process_item(item, args)
                favorite_id = str(item.get("id"))
                entries[favorite_id] = entry
                run_summary["attempted"] += 1
                run_summary[entry["status"]] += 1
            except Exception as exc:  # noqa: BLE001
                favorite_id = str(item.get("id"))
                entries[favorite_id] = {
                    "favorite_id": favorite_id,
                    "status": "failed",
                    "reason": "exception",
                    "error": str(exc)[:500],
                    "title": usage.clean(item.get("title")),
                    "url": usage.clean(item.get("link")),
                    "fetched_at": datetime.now().isoformat(timespec="seconds"),
                    "method": "direct_http",
                }
                run_summary["attempted"] += 1
                run_summary["failed"] += 1
            processed = run_summary["skipped_success"] + run_summary["attempted"]
            if processed % args.checkpoint_every == 0:
                checkpoint(args, status, run_summary, processed, len(items))
            sleep_between_submits(args)
    else:
        iterator = iter(pending_items)
        inflight: dict[Future[dict[str, Any]], dict[str, Any]] = {}
        with ThreadPoolExecutor(max_workers=args.workers) as executor:
            def submit_next() -> bool:
                try:
                    next_item = next(iterator)
                except StopIteration:
                    return False
                inflight[executor.submit(process_item, next_item, args)] = next_item
                return True

            for _ in range(min(args.workers, len(pending_items))):
                submit_next()
            while inflight:
                done, _ = wait(inflight.keys(), return_when=FIRST_COMPLETED)
                for future in done:
                    item = inflight.pop(future)
                    record_result(item, future, entries, run_summary)
                    processed = run_summary["skipped_success"] + run_summary["attempted"]
                    if processed % args.checkpoint_every == 0:
                        checkpoint(args, status, run_summary, processed, len(items))
                    sleep_between_submits(args)
                    submit_next()

    update_status_header(status, args, len(items))
    write_json(args.status, status)
    write_reports(status, args.report, args.obsidian_report, run_summary, not args.no_obsidian_report)
    print(json.dumps(run_summary, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
