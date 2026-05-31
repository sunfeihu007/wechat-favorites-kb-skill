#!/usr/bin/env python3
"""Search the local WeChat full-text knowledge base with citations."""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = ROOT / "metadata" / "fulltext_search.sqlite"
STOP_CJK = set("我想知道了解请帮关于相关这个那个哪些那些一下以及或者可以是否通过基于方式方法都有什么里的一个一些如何怎么用和与了的在是对把给就")


def clean(value: Any, max_len: int | None = None) -> str:
    text = "" if value is None else str(value)
    text = re.sub(r"\s+", " ", text).strip()
    if max_len and len(text) > max_len:
        return text[: max_len - 1].rstrip() + "..."
    return text


def load_json_list(value: str) -> list[str]:
    try:
        parsed = json.loads(value or "[]")
    except json.JSONDecodeError:
        return []
    return [clean(item) for item in parsed if clean(item)] if isinstance(parsed, list) else []


def query_terms(query: str) -> tuple[list[str], list[str]]:
    latin = [term.lower() for term in re.findall(r"[A-Za-z][A-Za-z0-9_+.#-]*|\d+(?:\.\d+)?", query)]
    latin = [term for term in latin if len(term) >= 2 or term in {"ai", "llm"}]
    cjk_terms: list[str] = []
    for seq in re.findall(r"[\u4e00-\u9fff]{2,}", query):
        max_window = min(6, len(seq))
        for size in range(max_window, 1, -1):
            for index in range(0, len(seq) - size + 1):
                term = seq[index : index + size]
                if all(ch in STOP_CJK for ch in term):
                    continue
                if term in cjk_terms:
                    continue
                cjk_terms.append(term)
                if len(cjk_terms) >= 48:
                    break
            if len(cjk_terms) >= 48:
                break
        if len(cjk_terms) >= 48:
            break
    return list(dict.fromkeys(latin)), cjk_terms


def build_where(args: argparse.Namespace) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if args.status != "all":
        clauses.append("status = ?")
        params.append(args.status)
    if args.date:
        clauses.append("created = ?")
        params.append(args.date)
    if args.from_date:
        clauses.append("created >= ?")
        params.append(args.from_date)
    if args.to_date:
        clauses.append("created <= ?")
        params.append(args.to_date)
    if args.author:
        clauses.append("author like ?")
        params.append(f"%{args.author}%")
    if args.publisher:
        clauses.append("publisher like ?")
        params.append(f"%{args.publisher}%")
    if args.category:
        clauses.append("category = ?")
        params.append(args.category)
    if args.tag:
        clauses.append("usage_tags_json like ?")
        params.append(f"%{args.tag}%")
    where = " where " + " and ".join(clauses) if clauses else ""
    return where, params


def row_to_article(row: sqlite3.Row) -> dict[str, Any]:
    item = dict(row)
    item["usage_tags"] = load_json_list(item.pop("usage_tags_json", "[]"))
    item["obsidian_tags"] = load_json_list(item.pop("obsidian_tags_json", "[]"))
    return item


def score_article(item: dict[str, Any], latin_terms: list[str], cjk_terms: list[str], query: str) -> tuple[float, list[str]]:
    title = item["title"].lower()
    summary = item["summary"].lower()
    content = item["content"].lower()
    category_tags = " ".join([item["category"], *item["usage_tags"]]).lower()
    score = 0.0
    hits: list[str] = []
    query_lower = query.lower().strip()
    if query_lower and query_lower in content:
        score += 80
        hits.append(query_lower)
    for term in latin_terms:
        weight = 2.0 if term in {"ppt", "ai", "agent", "llm", "rag", "html"} else 1.0
        if term in title:
            score += 30 * weight
            hits.append(term)
        if term in category_tags:
            score += 22 * weight
            hits.append(term)
        if term in summary:
            score += 14 * weight
            hits.append(term)
        count = content.count(term)
        if count:
            score += min(30, count * 4) * weight
            hits.append(term)
    for term in cjk_terms:
        term_lower = term.lower()
        weight = 1.0 + min(2.0, len(term) / 4)
        if term_lower in title:
            score += 24 * weight
            hits.append(term)
        if term_lower in category_tags:
            score += 18 * weight
            hits.append(term)
        if term_lower in summary:
            score += 12 * weight
            hits.append(term)
        count = content.count(term_lower)
        if count:
            score += min(24, count * 3) * weight
            hits.append(term)
    if query.strip() and not hits:
        return 0.0, []
    if item["status"] == "success":
        score += 6
    elif item["status"] == "partial":
        score -= 14
    score += min(8, int(item["body_chars"] or 0) / 2000)
    unique_hits = list(dict.fromkeys(hits))
    return score, unique_hits[:12]


def make_snippet(item: dict[str, Any], terms: list[str], width: int = 220) -> str:
    candidates = [item["summary"], item["content"]]
    ordered_terms = sorted([term for term in terms if term], key=len, reverse=True)
    for text in candidates:
        compact = clean(text)
        lower = compact.lower()
        for term in ordered_terms:
            pos = lower.find(term.lower())
            if pos == -1:
                continue
            start = max(0, pos - width // 2)
            end = min(len(compact), pos + width // 2)
            prefix = "..." if start else ""
            suffix = "..." if end < len(compact) else ""
            return prefix + compact[start:end] + suffix
    return clean(item["summary"] or item["content"], width)


def search(args: argparse.Namespace) -> list[dict[str, Any]]:
    conn = sqlite3.connect(args.db)
    conn.row_factory = sqlite3.Row
    where, params = build_where(args)
    rows = conn.execute(f"select * from articles{where}", params).fetchall()
    conn.close()
    latin_terms, cjk_terms = query_terms(args.query)
    results: list[dict[str, Any]] = []
    for row in rows:
        item = row_to_article(row)
        score, hits = score_article(item, latin_terms, cjk_terms, args.query)
        if score <= 0 and args.query.strip():
            continue
        item["_score"] = round(score, 2)
        item["_hits"] = hits
        item["_snippet"] = make_snippet(item, hits or latin_terms + cjk_terms)
        results.append(item)
    results.sort(key=lambda item: item["_score"], reverse=True)
    return results[: args.limit]


def print_markdown(results: list[dict[str, Any]], args: argparse.Namespace) -> None:
    print(f"# 搜索：{args.query}")
    print("")
    if not results:
        print("没有找到匹配结果。")
        return
    for index, item in enumerate(results, start=1):
        print(f"## {index}. {item['title']}")
        print("")
        print(f"- 分数：{item['_score']}")
        print(f"- 状态：{item['status']}")
        print(f"- 分类：{item['category']}")
        print(f"- 标签：{'、'.join(item['usage_tags'])}")
        print(f"- 收藏时间：{item['collected_at']}")
        print(f"- 发布时间：{item['published_at'] or '未知'}")
        print(f"- 作者：{item['author'] or '未知'}")
        print(f"- 发布者：{item['publisher'] or '未知'}")
        print(f"- 收藏 ID：{item['favorite_id']}")
        print(f"- 原文链接：{item['source_url']}")
        print(f"- 本地文件：{ROOT / item['path']}")
        if item["_hits"]:
            print(f"- 命中词：{'、'.join(item['_hits'])}")
        print("")
        print(item["_snippet"])
        print("")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("query")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--status", choices=["success", "partial", "all"], default="success")
    parser.add_argument("--date")
    parser.add_argument("--from-date")
    parser.add_argument("--to-date")
    parser.add_argument("--author")
    parser.add_argument("--publisher")
    parser.add_argument("--category")
    parser.add_argument("--tag")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    results = search(args)
    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        print_markdown(results, args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
