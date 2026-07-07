#!/usr/bin/env python3
"""Build a local searchable index for fetched WeChat full-text Markdown files."""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE = ROOT / "raw_articles"
DEFAULT_STATUS = ROOT / "metadata" / "fulltext_fetch_status.json"
DEFAULT_DB = ROOT / "metadata" / "fulltext_search.sqlite"
DEFAULT_REPORT = ROOT / "metadata" / "fulltext_search_index_report.json"
DEFAULT_GUIDE = ROOT / "obsidian" / "08 全文检索使用指南.md"
DEFAULT_PARTIAL_TODO = ROOT / "metadata" / "fulltext_partial_todo.json"
DEFAULT_DISCARDED = ROOT / "metadata" / "fulltext_discarded_records.json"


def clean(value: Any, max_len: int | None = None) -> str:
    text = "" if value is None else str(value)
    text = re.sub(r"\s+", " ", text).strip()
    if max_len and len(text) > max_len:
        return text[: max_len - 1].rstrip() + "..."
    return text


def parse_scalar(value: str) -> str:
    value = value.strip()
    if not value:
        return ""
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return value.strip('"').strip("'")
    if isinstance(parsed, str):
        return parsed
    return str(parsed)


def parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---", 4)
    if end == -1:
        return {}, text
    raw = text[4:end].splitlines()
    body = text[end + 4 :].lstrip()
    meta: dict[str, Any] = {}
    current_key: str | None = None
    for line in raw:
        if not line.strip():
            continue
        if line.startswith("  - ") and current_key:
            meta.setdefault(current_key, []).append(parse_scalar(line[4:]))
            continue
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip()
        value = value.strip()
        current_key = key
        if not value:
            meta[key] = []
        elif value == "[]":
            meta[key] = []
        else:
            meta[key] = parse_scalar(value)
    return meta, body


def section(text: str, title: str) -> str:
    pattern = rf"(?ms)^## {re.escape(title)}\s*\n(.*?)(?=^## |\Z)"
    match = re.search(pattern, text)
    return match.group(1).strip() if match else ""


def cjk_spaced(text: str) -> str:
    chars: list[str] = []
    for ch in text.lower():
        if "\u4e00" <= ch <= "\u9fff":
            chars.append(f" {ch} ")
        elif ch.isalnum() or ch in {"+", "#", ".", "_", "-"}:
            chars.append(ch)
        else:
            chars.append(" ")
    return re.sub(r"\s+", " ", "".join(chars)).strip()


def load_status(path: Path) -> dict[str, dict[str, Any]]:
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {str(key): value for key, value in data.get("entries", {}).items()}


def read_article(path: Path, status: dict[str, dict[str, Any]]) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8", errors="replace")
    meta, body = parse_frontmatter(text)
    favorite_id = clean(meta.get("favorite_id"))
    source_status = status.get(favorite_id, {})
    summary = clean(section(body, "页面摘要"))
    content = section(body, "正文") or body
    tags = [clean(tag) for tag in meta.get("usage_tags", []) if clean(tag)]
    all_tags = [clean(tag) for tag in meta.get("tags", []) if clean(tag)]
    return {
        "favorite_id": favorite_id,
        "title": clean(meta.get("title")),
        "path": str(path.relative_to(ROOT)),
        "created": clean(meta.get("created")),
        "collected_at": clean(meta.get("collected_at")),
        "published_at": clean(meta.get("published_at")),
        "author": clean(meta.get("author")),
        "publisher": clean(meta.get("publisher")),
        "publisher_id": clean(meta.get("publisher_id")),
        "raw_source_id": clean(meta.get("raw_source_id")),
        "source_url": clean(meta.get("source_url")),
        "content_hash": clean(meta.get("content_hash")),
        "category": clean(meta.get("category")),
        "usage_tags": tags,
        "obsidian_tags": all_tags,
        "status": clean(source_status.get("status") or "unknown"),
        "reason": clean(source_status.get("reason")),
        "body_chars": int(source_status.get("body_chars") or len(re.sub(r"\s+", "", content))),
        "summary": summary,
        "content": content.strip(),
    }


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        drop table if exists articles;
        drop table if exists article_fts;

        create table articles (
            favorite_id text primary key,
            title text,
            path text,
            created text,
            collected_at text,
            published_at text,
            author text,
            publisher text,
            publisher_id text,
            raw_source_id text,
            source_url text,
            content_hash text,
            category text,
            usage_tags_json text,
            obsidian_tags_json text,
            status text,
            reason text,
            body_chars integer,
            summary text,
            content text
        );

        create virtual table article_fts using fts5(
            favorite_id unindexed,
            searchable,
            tokenize='unicode61'
        );

        create index idx_articles_created on articles(created);
        create index idx_articles_publisher on articles(publisher);
        create index idx_articles_author on articles(author);
        create index idx_articles_category on articles(category);
        create index idx_articles_status on articles(status);
        """
    )


def insert_articles(conn: sqlite3.Connection, articles: list[dict[str, Any]]) -> None:
    rows = []
    fts_rows = []
    for item in articles:
        rows.append(
            (
                item["favorite_id"],
                item["title"],
                item["path"],
                item["created"],
                item["collected_at"],
                item["published_at"],
                item["author"],
                item["publisher"],
                item["publisher_id"],
                item["raw_source_id"],
                item["source_url"],
                item["content_hash"],
                item["category"],
                json.dumps(item["usage_tags"], ensure_ascii=False),
                json.dumps(item["obsidian_tags"], ensure_ascii=False),
                item["status"],
                item["reason"],
                item["body_chars"],
                item["summary"],
                item["content"],
            )
        )
        searchable = "\n".join(
            [
                item["title"],
                item["publisher"],
                item["author"],
                item["category"],
                " ".join(item["usage_tags"]),
                item["summary"],
                item["content"],
            ]
        )
        fts_rows.append((item["favorite_id"], cjk_spaced(searchable)))
    conn.executemany(
        """
        insert into articles (
            favorite_id, title, path, created, collected_at, published_at, author,
            publisher, publisher_id, raw_source_id, source_url, content_hash, category,
            usage_tags_json, obsidian_tags_json, status, reason, body_chars,
            summary, content
        ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
    conn.executemany("insert into article_fts (favorite_id, searchable) values (?, ?)", fts_rows)


def write_partial_todo(path: Path, articles: list[dict[str, Any]]) -> None:
    todo = []
    for item in articles:
        if item["status"] != "partial":
            continue
        url = item["source_url"]
        if len(item["summary"]) >= 120:
            kind = "summary_usable"
            action = "页面摘要已可用于检索；若需要正文级引用，再用 Chrome/CDP、微信登录态或 OCR 补抓。"
        elif "pages/image_detail" in url:
            kind = "image_detail"
            action = "用微信/Chrome 登录态打开图片详情页，优先抽取页面摘要和图片 OCR。"
        elif "pages/video_detail" in url:
            kind = "video_detail"
            action = "用微信/Chrome 登录态打开视频页，优先抽取标题、描述和转写文本。"
        elif item["reason"] == "environment_error":
            kind = "environment_error"
            action = "用 Chrome/CDP 带登录态重试。"
        else:
            kind = "short_body"
            action = "用 Chrome/CDP 重试；若仍短正文，保留页面摘要作为可检索材料。"
        todo.append(
            {
                "favorite_id": item["favorite_id"],
                "title": item["title"],
                "kind": kind,
                "reason": item["reason"],
                "body_chars": item["body_chars"],
                "path": item["path"],
                "url": url,
                "suggested_action": action,
            }
        )
    path.write_text(json.dumps(todo, ensure_ascii=False, indent=2), encoding="utf-8")


def write_guide(path: Path, db_path: Path, total: int, status_counts: Counter[str]) -> None:
    partial_count = status_counts.get("partial", 0)
    lines = [
        "# 全文检索使用指南",
        "",
        f"- 生成时间：{datetime.now().isoformat(timespec='seconds')}",
        f"- 索引文件：`{db_path}`",
        f"- 入库文章：{total}",
        f"- 成功全文：{status_counts.get('success', 0)}",
        f"- 摘要可用但正文不完整：{partial_count}",
        "",
        "## 常用搜索",
        "",
        "```bash",
        "python3 scripts/search_fulltext_kb.py \"画图 生成图片 PPT\" --limit 8",
        "python3 scripts/search_fulltext_kb.py \"HTML 可编辑 PPT frontend-slides\" --limit 8",
        "python3 scripts/search_fulltext_kb.py \"企业级架构 Agent 平台\" --category \"企业级架构\" --limit 8",
        "python3 scripts/search_fulltext_kb.py \"PPT\" --publisher \"AI辉\" --date 2026-05-22",
        "```",
        "",
        "## 给 Agent 的用法",
        "",
        "让 Codex、Claude Code、Hermes 先运行上面的搜索命令，再基于输出回答。回答时引用每条结果里的 `原文链接`、`收藏 ID` 和 `本地文件`。",
        "",
        "推荐提问格式：",
        "",
        "```text",
        f"先在 {ROOT} 运行：",
        "python3 scripts/search_fulltext_kb.py \"我的问题关键词\" --limit 10",
        "然后只基于搜索结果总结方法，并列出引用来源。",
        "```",
        "",
        "## 定向查找",
        "",
        "- 按收藏日期：加 `--date 2026-05-22`，或用 `--from-date 2026-05-01 --to-date 2026-05-24`。",
        "- 按作者：加 `--author 作者名`。",
        "- 按公众号/发布者：加 `--publisher 发布者名`。",
        "- 按分类：加 `--category \"PPT 制作\"`。",
        "- 按标签：加 `--tag \"AI Coding\"`。",
        "- 包含摘要可用的 partial：加 `--status all`。",
        "- 查看摘要可用 partial：打开 `metadata/fulltext_partial_todo.json`。",
        "- 查看已丢弃记录：打开 `metadata/fulltext_discarded_records.json`。",
        "",
        "## 文件说明",
        "",
        f"- SQLite 索引：`{db_path}`",
        f"- partial 待办：`{DEFAULT_PARTIAL_TODO}`",
        f"- 已丢弃记录：`{DEFAULT_DISCARDED}`",
        f"- 索引报告：`{DEFAULT_REPORT}`",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--status", type=Path, default=DEFAULT_STATUS)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--guide", type=Path, default=DEFAULT_GUIDE)
    parser.add_argument("--partial-todo", type=Path, default=DEFAULT_PARTIAL_TODO)
    args = parser.parse_args()

    status = load_status(args.status)
    paths = sorted(args.source.rglob("*.md"))
    articles = [read_article(path, status) for path in paths]
    args.db.parent.mkdir(parents=True, exist_ok=True)
    if args.db.exists():
        args.db.unlink()
    conn = sqlite3.connect(args.db)
    init_db(conn)
    insert_articles(conn, articles)
    conn.commit()
    conn.close()

    status_counts = Counter(item["status"] for item in articles)
    category_counts = Counter(item["category"] for item in articles)
    publisher_counts = Counter(item["publisher"] for item in articles)
    partial_kind_counts: Counter[str] = Counter()
    for item in articles:
        if item["status"] != "partial":
            continue
        if len(item["summary"]) >= 120:
            partial_kind_counts["summary_usable"] += 1
        elif "pages/image_detail" in item["source_url"]:
            partial_kind_counts["image_detail"] += 1
        elif "pages/video_detail" in item["source_url"]:
            partial_kind_counts["video_detail"] += 1
        elif item["reason"] == "environment_error":
            partial_kind_counts["environment_error"] += 1
        else:
            partial_kind_counts["short_body"] += 1
    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "source": str(args.source),
        "db": str(args.db),
        "total": len(articles),
        "status_counts": dict(status_counts),
        "partial_kind_counts": dict(partial_kind_counts),
        "top_categories": category_counts.most_common(20),
        "top_publishers": publisher_counts.most_common(20),
    }
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    write_partial_todo(args.partial_todo, articles)
    write_guide(args.guide, args.db, len(articles), status_counts)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
