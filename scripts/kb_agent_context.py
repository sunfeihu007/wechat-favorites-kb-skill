#!/usr/bin/env python3
"""Build citation-ready context for agent Q&A over the WeChat favorites KB."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

import search_fulltext_kb as fulltext


ROOT = Path(__file__).resolve().parents[1]
REFINED_DIR = ROOT / "compiled" / "refined_answers"
REFINED_MD_DIR = ROOT / "obsidian" / "LLM Wiki" / "Refined Answers"
OFFICIAL_GRAPHIFY_DIR = ROOT / "compiled" / "official_graphify"

INVOCATION_PREFIX_PATTERNS = [
    r"^(?:请)?(?:先)?(?:帮我)?(?:使用|用)?(?:微信收藏夹查询技能|微信收藏查询技能|wechat-favorites-kb)\s*(?:帮我|来|从(?:我的)?微信收藏知识库里)?\s*(?:查|查询|检索|回答|看一下|找一下)?\s*",
    r"^(?:请)?(?:帮我)?(?:查|查询|检索|看一下|找一下)\s*(?:我的)?(?:本地)?(?:微信收藏知识库|微信知识库|收藏知识库|微信收藏|收藏夹)\s*(?:里|里面|中)?\s*(?:的|关于|有关)?\s*",
    r"^(?:基于|根据)\s*(?:我的)?(?:本地)?(?:微信收藏知识库|微信知识库|收藏知识库)\s*(?:回答|查|查询)?\s*",
    r"^在\s*(?:我的)?(?:本地)?(?:微信收藏知识库|微信知识库|收藏知识库|微信收藏)\s*(?:里|里面|中)?\s*(?:帮我)?(?:查|查询|检索|看一下|找一下|回答)?\s*",
]


def clean(value: Any, max_len: int | None = None) -> str:
    text = "" if value is None else str(value)
    text = re.sub(r"\s+", " ", text).strip()
    if max_len and len(text) > max_len:
        return text[: max_len - 1].rstrip() + "..."
    return text


def safe_name(value: str) -> str:
    text = clean(value)
    text = re.sub(r'[\\/:*?"<>|#^[\]]+', " ", text)
    text = re.sub(r"\s+", " ", text).strip(" .")
    return text or "untitled"


def normalize_invocation_query(query: str) -> str:
    """Strip natural-language skill invocation prefixes before retrieval."""
    text = clean(query)
    if not text:
        return ""

    if re.search(r"(微信收藏夹查询技能|微信收藏知识库|微信知识库|收藏知识库|wechat-favorites-kb)", text):
        parts = re.split(r"[：:]", text, maxsplit=1)
        if len(parts) == 2:
            head, tail = parts
            if re.search(r"(微信收藏夹查询技能|微信收藏知识库|微信知识库|收藏知识库|wechat-favorites-kb)", head):
                text = tail.strip()

    for _ in range(3):
        before = text
        for pattern in INVOCATION_PREFIX_PATTERNS:
            text = re.sub(pattern, "", text, flags=re.IGNORECASE).strip()
        text = re.sub(r"^[，,。；;：:\s]+", "", text).strip()
        if text == before:
            break
    return text


def markdown_link(path: str | Path, label: str) -> str:
    destination = str(path)
    if re.search(r"[\s()]", destination):
        destination = f"<{destination}>"
    return f"[{label}]({destination})"


def clean_snippet(value: Any, max_len: int = 260) -> str:
    text = "" if value is None else str(value)
    text = re.sub(r"!\[[^\]]*\]\([^)]*(?:\)|$)", " ", text)
    text = re.sub(r"!\[[^\]]*(?:\]|$)", " ", text)
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"\S*(?:mmbiz|qpic|wx_fmt|from=appmsg|_mmbiz_)\S*", " ", text)
    return clean(text, max_len)


def load_refined_answers() -> list[dict[str, Any]]:
    answers: list[dict[str, Any]] = []
    for path in sorted(REFINED_DIR.glob("*.json")):
        if path.name == "index.json":
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        data["_json_path"] = str(path)
        data["_md_path"] = str(REFINED_MD_DIR / f"{safe_name(data['name'])}.md")
        answers.append(data)
    return answers


def query_terms(query: str) -> list[str]:
    latin, cjk = fulltext.query_terms(query)
    words = latin + cjk
    for token in re.findall(r"[\u4e00-\u9fff]{2,}|[A-Za-z][A-Za-z0-9_+.#-]*", query):
        if token not in words:
            words.append(token)
    return list(dict.fromkeys([word.lower() for word in words if word]))


def score_refined(answer: dict[str, Any], terms: list[str], query: str) -> float:
    parts = [
        answer.get("name", ""),
        answer.get("answer", ""),
        answer.get("agent_query", ""),
        " ".join(item for item, _ in answer.get("methods", [])),
        " ".join(str(item[0]) for item in answer.get("top_tools", [])),
        " ".join(str(item[0]) for item in answer.get("top_methods", [])),
        " ".join(str(item[0]) for item in answer.get("top_topics", [])),
    ]
    text = " ".join(parts).lower()
    score = 0.0
    if query and query.lower() in text:
        score += 80
    for term in terms:
        if term in text:
            score += 8 + min(8, len(term))
            if term in answer.get("name", "").lower():
                score += 16
    return score


def load_official_graphify_topics() -> list[dict[str, Any]]:
    topics: list[dict[str, Any]] = []
    if not OFFICIAL_GRAPHIFY_DIR.exists():
        return topics
    for path in sorted(OFFICIAL_GRAPHIFY_DIR.glob("*_backfill_summary.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        data["_summary_path"] = str(path)
        page = Path(data.get("official_page", ""))
        if page.exists():
            data["_official_text"] = page.read_text(encoding="utf-8")
        else:
            data["_official_text"] = ""
        topics.append(data)
    return topics


def score_official_graphify(topic: dict[str, Any], terms: list[str], query: str) -> float:
    parts = [
        topic.get("topic", ""),
        topic.get("topic_key", ""),
        topic.get("_official_text", "")[:12000],
    ]
    text = " ".join(parts).lower()
    score = 0.0
    if query and query.lower() in text:
        score += 80
    for term in terms:
        if term in text:
            score += 6 + min(8, len(term))
            if term in topic.get("topic", "").lower():
                score += 20
    return score


def rank_official_graphify(query: str, limit: int = 2) -> list[dict[str, Any]]:
    terms = query_terms(query)
    ranked: list[tuple[float, dict[str, Any]]] = []
    for topic in load_official_graphify_topics():
        score = score_official_graphify(topic, terms, query)
        if score > 0:
            ranked.append((score, topic))
    ranked.sort(key=lambda item: item[0], reverse=True)
    return [topic for _, topic in ranked[:limit]]


def rank_refined(query: str, limit: int) -> list[dict[str, Any]]:
    terms = query_terms(query)
    ranked: list[tuple[float, dict[str, Any]]] = []
    for answer in load_refined_answers():
        score = score_refined(answer, terms, query)
        if score > 0:
            ranked.append((score, answer))
    ranked.sort(key=lambda item: item[0], reverse=True)
    return [answer for _, answer in ranked[:limit]]


def search_articles(args: argparse.Namespace) -> list[dict[str, Any]]:
    search_args = argparse.Namespace(
        query=args.query,
        db=args.db,
        limit=args.limit,
        status=args.status,
        date=args.date,
        from_date=args.from_date,
        to_date=args.to_date,
        author=args.author,
        publisher=args.publisher,
        category=args.category,
        tag=args.tag,
        json=False,
    )
    return fulltext.search(search_args)


def refined_summary(answer: dict[str, Any]) -> dict[str, Any]:
    sources = []
    for source in answer.get("sources", [])[:5]:
        sources.append(
            {
                "favorite_id": source.get("favorite_id"),
                "title": source.get("title"),
                "source_url": source.get("source_url"),
                "local_path": str(ROOT / source.get("local_path", "")),
                "evidence": clean(source.get("evidence"), 180),
            }
        )
    return {
        "name": answer.get("name"),
        "answer": answer.get("answer"),
        "source_count": answer.get("source_count"),
        "markdown_path": answer.get("_md_path"),
        "sources": sources,
    }


def article_summary(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "title": item.get("title"),
        "score": item.get("_score"),
        "status": item.get("status"),
        "category": item.get("category"),
        "tags": item.get("usage_tags", []),
        "collected_at": item.get("collected_at"),
        "published_at": item.get("published_at"),
        "author": item.get("author"),
        "publisher": item.get("publisher"),
        "favorite_id": item.get("favorite_id"),
        "source_url": item.get("source_url"),
        "local_path": str(ROOT / item.get("path", "")),
        "hits": item.get("_hits", []),
        "snippet": clean_snippet(item.get("_snippet")),
    }


def official_graphify_summary(topic: dict[str, Any]) -> dict[str, Any]:
    page = Path(topic.get("official_page", ""))
    text = topic.get("_official_text", "")
    method_lines = []
    in_methods = False
    for line in text.splitlines():
        if line.strip() == "## 方法路线":
            in_methods = True
            continue
        if in_methods and line.startswith("## "):
            break
        if in_methods and line.startswith("- "):
            method_lines.append(line[2:])
    return {
        "topic": topic.get("topic"),
        "batch_dir": topic.get("batch_dir"),
        "official_page": str(page),
        "articles": topic.get("articles"),
        "nodes": topic.get("nodes"),
        "edges": topic.get("edges"),
        "source_cards_updated": topic.get("source_cards_updated"),
        "method_routes": method_lines[:8],
    }


def compact_url(value: Any, max_len: int = 120) -> str:
    text = clean(value)
    if len(text) <= max_len:
        return text
    return text[: max_len - 1].rstrip() + "..."


def print_compact(refined: list[dict[str, Any]], articles: list[dict[str, Any]], official_graphify: list[dict[str, Any]], args: argparse.Namespace) -> None:
    print(f"# 微信收藏知识库检索摘要：{args.query or '筛选查询'}")
    raw_query = getattr(args, "raw_query", "")
    if raw_query and raw_query != args.query:
        print(f"- 原始提问：{raw_query}")
        print(f"- 检索问题：{args.query or '筛选查询'}")
    print(f"- 命中：精炼答案 {len(refined)}；官方 Graphify 专题 {len(official_graphify)}；文章 {len(articles)}")
    print("")

    if refined:
        print("## 可直接使用的结论")
        for answer in refined[:1]:
            print(f"- {answer.get('name')}: {clean(answer.get('answer'), 260)}")
        print("")

    if official_graphify:
        print("## 方法路线")
        for topic in official_graphify[:1]:
            summary = official_graphify_summary(topic)
            print(f"- 专题：{summary['topic']}；规模：{summary['articles']} 篇，{summary['nodes']} 节点，{summary['edges']} 边")
            for route in summary["method_routes"][:5]:
                print(f"- {clean(route, 180)}")
        print("")

    print("## 主要来源")
    source_rows: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for answer in refined[:2]:
        for source in answer.get("sources", [])[:2]:
            favorite_id = str(source.get("favorite_id") or "")
            if favorite_id and favorite_id in seen_ids:
                continue
            seen_ids.add(favorite_id)
            source_rows.append(
                {
                    "favorite_id": favorite_id,
                    "title": source.get("title", ""),
                    "author": "",
                    "publisher": "",
                    "source_url": source.get("source_url", ""),
                    "local_path": str(ROOT / source.get("local_path", "")),
                    "short_path": source.get("local_path", ""),
                    "evidence": source.get("evidence", ""),
                }
            )
    for item in articles:
        favorite_id = str(item.get("favorite_id") or "")
        if favorite_id and favorite_id in seen_ids:
            continue
        seen_ids.add(favorite_id)
        source_rows.append(article_summary(item))
    if not source_rows:
        print("- 没有找到匹配来源。")
    for index, source in enumerate(source_rows[: args.source_limit], start=1):
        author = source.get("author") or "未知"
        publisher = source.get("publisher") or "未知"
        print(f"{index}. 收藏 ID `{source.get('favorite_id')}`｜{clean(source.get('title'), 70)}")
        print(f"   作者：{author}；发布者：{publisher}")
        if not args.omit_links and source.get("source_url"):
            print(f"   原文：{compact_url(source.get('source_url'))}")
        if not args.omit_paths:
            print(f"   本地：{source.get('short_path') or source.get('local_path')}")
        if source.get("snippet") or source.get("evidence"):
            print(f"   线索：{clean(source.get('snippet') or source.get('evidence'), 120)}")
    print("")
    print("## 回答要求")
    print("- 直接回答用户问题；按方法路线组织。")
    print("- 每个关键结论引用收藏 ID 或标题。")
    print("- 作者未知时写未知，不要把发布者当作者。")


def print_markdown(refined: list[dict[str, Any]], articles: list[dict[str, Any]], official_graphify: list[dict[str, Any]], args: argparse.Namespace) -> None:
    print(f"# 知识库问答上下文：{args.query or '筛选查询'}")
    print("")
    print(f"- 知识库目录：`{ROOT}`")
    raw_query = getattr(args, "raw_query", "")
    if raw_query and raw_query != args.query:
        print(f"- 原始提问：{raw_query}")
        print(f"- 检索问题：{args.query or '筛选查询'}")
    print(f"- 精炼答案命中：{len(refined)}")
    print(f"- 官方 Graphify 专题命中：{len(official_graphify)}")
    print(f"- 文章检索命中：{len(articles)}")
    filters = []
    for key in ["date", "from_date", "to_date", "author", "publisher", "category", "tag", "status"]:
        value = getattr(args, key)
        if value and not (key == "status" and value == "success"):
            filters.append(f"{key}={value}")
    if filters:
        print(f"- 筛选条件：{'; '.join(filters)}")
    print("")

    if refined:
        print("## 精炼答案")
        print("")
        for index, answer in enumerate(refined, start=1):
            print(f"### {index}. {answer['name']}")
            print("")
            print(answer.get("answer", ""))
            print("")
            print(f"- 候选来源数：{answer.get('source_count', 0)}")
            print(f"- 页面：{markdown_link(answer['_md_path'], answer['name'])}")
            for source in answer.get("sources", [])[:3]:
                local = ROOT / source.get("local_path", "")
                print(f"- 代表来源：收藏 ID `{source.get('favorite_id')}`，{markdown_link(local, source.get('title', '来源'))}，原文：{source.get('source_url', '')}")
            print("")

    if official_graphify:
        print("## 官方 Graphify 专题")
        print("")
        for index, topic in enumerate(official_graphify, start=1):
            summary = official_graphify_summary(topic)
            print(f"### {index}. {summary['topic']}")
            print("")
            print(f"- 专题页：{markdown_link(summary['official_page'], summary['topic'])}")
            print(f"- 批次：`{summary['batch_dir']}`")
            print(f"- 规模：{summary['articles']} 篇；{summary['nodes']} 节点；{summary['edges']} 边")
            print("- 方法路线：")
            for route in summary["method_routes"][:5]:
                print(f"  - {route}")
            print("")

    print("## 文章检索结果")
    print("")
    if not articles:
        print("没有找到匹配文章。")
    for index, item in enumerate(articles, start=1):
        local = ROOT / item.get("path", "")
        print(f"### {index}. {item['title']}")
        print("")
        print(f"- 分数：{item['_score']}")
        print(f"- 分类：{item['category']}")
        print(f"- 标签：{'、'.join(item.get('usage_tags', []))}")
        print(f"- 收藏时间：{item.get('collected_at')}")
        print(f"- 发布时间：{item.get('published_at') or '未知'}")
        print(f"- 作者：{item.get('author') or '未知'}")
        print(f"- 发布者：{item.get('publisher') or '未知'}")
        print(f"- 收藏 ID：`{item.get('favorite_id')}`")
        print(f"- 本地文件：{markdown_link(local, item['title'])}")
        print(f"- 原文链接：{item.get('source_url')}")
        if item.get("_hits"):
            print(f"- 命中词：{'、'.join(item['_hits'])}")
        print("")
        print(clean_snippet(item.get("_snippet"), 260))
        print("")

    print("## 回答要求")
    print("")
    print("- 只基于上面的精炼答案、官方 Graphify 专题和文章检索结果作答。")
    print("- 每个关键结论后给出收藏 ID、本地文件或原文链接。")
    print("- 来源不足时直接说明缺口，再给出下一步检索建议。")
    print("- 不要把发布者当作者；作者未知时写未知。")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("query_words", nargs="*", help="Query words. Multiple words are joined, so quoting is optional.")
    parser.add_argument("--query", dest="query_option", default="", help="Full query string. Overrides positional query words.")
    parser.add_argument("--db", type=Path, default=fulltext.DEFAULT_DB)
    parser.add_argument("--limit", type=int, default=8)
    parser.add_argument("--refined-limit", type=int, default=2)
    parser.add_argument("--status", choices=["success", "partial", "all"], default="success")
    parser.add_argument("--date")
    parser.add_argument("--from-date")
    parser.add_argument("--to-date")
    parser.add_argument("--author")
    parser.add_argument("--publisher")
    parser.add_argument("--category")
    parser.add_argument("--tag")
    parser.add_argument("--compact", action="store_true", help="Print compact agent context for chat gateways.")
    parser.add_argument("--source-limit", type=int, default=5)
    parser.add_argument("--omit-links", action="store_true", help="Do not print long source URLs in compact mode.")
    parser.add_argument("--omit-paths", action="store_true", help="Do not print local file paths in compact mode.")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    args.query = args.query_option or " ".join(args.query_words)
    args.raw_query = args.query
    args.query = normalize_invocation_query(args.query)

    refined = rank_refined(args.query, args.refined_limit) if args.query.strip() else []
    official_graphify = rank_official_graphify(args.query, 2) if args.query.strip() else []
    articles = search_articles(args)

    if args.json:
        print(
            json.dumps(
                {
                    "query": args.query,
                    "raw_query": args.raw_query,
                    "root": str(ROOT),
                    "refined_answers": [refined_summary(item) for item in refined],
                    "official_graphify": [official_graphify_summary(item) for item in official_graphify],
                    "articles": [article_summary(item) for item in articles],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if args.compact:
        print_compact(refined, articles, official_graphify, args)
    else:
        print_markdown(refined, articles, official_graphify, args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
