#!/usr/bin/env python3
"""Compile fetched WeChat articles into an LLM Wiki style layer and Graphify graph."""

from __future__ import annotations

import argparse
import collections
import hashlib
import html
import json
import math
import re
import shutil
import sqlite3
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import networkx as nx


ROOT = Path(__file__).resolve().parents[1]
GRAPHIFY_SRC = ROOT / "tools" / "graphify"
if GRAPHIFY_SRC.exists():
    sys.path.insert(0, str(GRAPHIFY_SRC))

from graphify.export import to_canvas, to_html, to_json  # type: ignore  # noqa: E402
from graphify.wiki import to_wiki  # type: ignore  # noqa: E402


DEFAULT_DB = ROOT / "metadata" / "fulltext_search.sqlite"
DEFAULT_COMPILED = ROOT / "compiled"
DEFAULT_VAULT = ROOT / "obsidian"
DEFAULT_GRAPH_OUT = ROOT / "obsidian" / "graphify-out-fulltext"
DEFAULT_GRAPHIFY_DIR = ROOT / "obsidian" / "Graphify-Fulltext"
DEFAULT_RULES = ROOT / "config" / "kb_rules.json"
DEFAULT_LLM_EXTRACTION = ROOT / "metadata" / "llm_extraction"
DEFAULT_ENTITY_REGISTRY = ROOT / "metadata" / "entity_registry.json"

PIPELINE_VERSION = "llm-extraction-v1"
ROLE_SCORES = {"core": 3, "secondary": 2, "mentioned": 1}


@dataclass(frozen=True)
class Rule:
    name: str
    keywords: tuple[str, ...]
    description: str
    community: int
    kind: str


# ---------------------------------------------------------------------------
# Global state populated by load_rules()
# ---------------------------------------------------------------------------
COMMUNITY_LABELS: dict[int, str] = {}
CATEGORY_TO_COMMUNITY: dict[str, int] = {}
MATCHING_MIN_SCORES: dict[str, int] = {}
MATCHING_LIMITS: dict[str, int] = {}
CO_OCCURRENCE_THRESHOLD: int = 3
ALL_RULES: list[Rule] = []
ENTITY_ALIASES: dict[str, dict[str, str]] = {}


def load_rules(config_path: Path) -> None:
    """Load rules from JSON config file into global state."""
    global COMMUNITY_LABELS, CATEGORY_TO_COMMUNITY, MATCHING_MIN_SCORES
    global MATCHING_LIMITS, CO_OCCURRENCE_THRESHOLD, ALL_RULES

    raw = json.loads(config_path.read_text(encoding="utf-8"))

    COMMUNITY_LABELS = {int(k): v for k, v in raw.get("community_labels", {}).items()}
    CATEGORY_TO_COMMUNITY = raw.get("category_to_community", {})

    matching = raw.get("matching", {})
    MATCHING_MIN_SCORES = matching.get("min_scores", {"topic": 1, "method": 1, "tool": 1, "scenario": 2, "question": 2})
    MATCHING_LIMITS = matching.get("limits", {"topic": 4, "method": 4, "tool": 6, "scenario": 3, "question": 3})

    CO_OCCURRENCE_THRESHOLD = raw.get("co_occurrence_threshold", 3)

    rules = []
    for r in raw.get("rules", []):
        rules.append(Rule(
            name=r["name"],
            keywords=tuple(r["keywords"]),
            description=r.get("description", ""),
            community=r["community"],
            kind=r["kind"],
        ))
    ALL_RULES = rules


def rules_hash() -> str:
    """Return a stable hash of current rules for invalidation checks."""
    payload = {
        "pipeline_version": PIPELINE_VERSION,
        "rules": [
            {
                "name": r.name,
                "keywords": list(r.keywords),
                "description": r.description,
                "community": r.community,
                "kind": r.kind,
            }
            for r in ALL_RULES
        ],
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:16]


# ---------------------------------------------------------------------------
# Incremental helpers
# ---------------------------------------------------------------------------
def load_previous_cards(compiled: Path) -> tuple[dict[str, dict[str, Any]], dict[str, Any] | None]:
    """Load previous source cards from sources.jsonl and manifest."""
    cards_by_id: dict[str, dict[str, Any]] = {}
    manifest: dict[str, Any] | None = None

    jsonl_path = compiled / "sources.jsonl"
    if jsonl_path.exists():
        with jsonl_path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    card = json.loads(line)
                    cards_by_id[str(card["favorite_id"])] = card
                except (json.JSONDecodeError, KeyError):
                    continue

    manifest_path = compiled / "incremental_manifest.json"
    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            manifest = None

    return cards_by_id, manifest


def build_manifest(cards: list[dict[str, Any]]) -> dict[str, Any]:
    """Build incremental manifest from current cards."""
    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "rules_hash": rules_hash(),
        "articles": {
            str(card["favorite_id"]): {
                "status": card["status"],
                "body_chars": card["body_chars"],
                "collected_at": card["collected_at"],
                "content_hash": card.get("content_hash", ""),
                "extraction_source": card.get("extraction_source", "keywords"),
                "extraction_hash": card.get("extraction_hash", ""),
            }
            for card in cards
        },
    }


def needs_rebuild(article: dict[str, Any], manifest: dict[str, Any] | None) -> bool:
    """Check if an article needs to be re-processed."""
    if manifest is None:
        return True

    articles = manifest.get("articles", {})
    fav_id = str(article["favorite_id"])

    if fav_id not in articles:
        return True  # New article

    prev = articles[fav_id]
    if prev.get("status") != article.get("status"):
        return True
    if prev.get("body_chars") != article.get("body_chars"):
        return True
    if prev.get("collected_at") != article.get("collected_at"):
        return True
    if prev.get("content_hash", "") != article.get("content_hash", ""):
        return True
    if prev.get("extraction_hash", "") != article.get("llm_extraction_hash", ""):
        return True
    expected_source = "llm" if isinstance(article.get("llm_extraction"), dict) else "keywords"
    if prev.get("extraction_source", "keywords") != expected_source:
        return True

    return False


# ---------------------------------------------------------------------------
# Original helpers
# ---------------------------------------------------------------------------
def clean(value: Any, max_len: int | None = None) -> str:
    text = "" if value is None else str(value)
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    if max_len and len(text) > max_len:
        return text[: max_len - 1].rstrip() + "..."
    return text


def safe_name(value: str, fallback: str = "untitled", max_len: int = 120) -> str:
    text = clean(value)
    text = re.sub(r'[\\/:*?"<>|#^[\]]+', " ", text)
    text = re.sub(r"\s+", " ", text).strip(" .")
    return text[:max_len].strip(" .") or fallback


def yaml_str(value: Any) -> str:
    return json.dumps("" if value is None else str(value), ensure_ascii=False)


def wikilink(path: str | Path, label: str | None = None) -> str:
    target = str(path).replace(".md", "")
    return f"[[{target}|{label}]]" if label and label != target else f"[[{target}]]"


def load_articles(db_path: Path) -> list[dict[str, Any]]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    columns = {row["name"] for row in conn.execute("pragma table_info(articles)").fetchall()}
    content_hash_expr = "content_hash" if "content_hash" in columns else "'' as content_hash"
    rows = conn.execute(
        f"""
        select favorite_id, title, path, created, collected_at, published_at, author,
               publisher, publisher_id, raw_source_id, source_url, {content_hash_expr}, category,
               usage_tags_json, status, reason, body_chars, summary, content
        from articles
        order by collected_at desc
        """
    ).fetchall()
    conn.close()
    articles: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        try:
            item["usage_tags"] = json.loads(item.pop("usage_tags_json") or "[]")
        except json.JSONDecodeError:
            item["usage_tags"] = []
        item["text"] = "\n".join([item.get("title") or "", item.get("summary") or "", item.get("content") or ""])
        articles.append(item)
    return articles


def norm_entity_key(value: str) -> str:
    text = clean(value).lower()
    return re.sub(r"[\s_\-·・.。/\\|:：()（）【】\[\]{}<>《》\"'“”‘’]+", "", text)


def load_entity_registry(path: Path) -> dict[str, dict[str, str]]:
    aliases: dict[str, dict[str, str]] = defaultdict(dict)
    if not path.exists():
        return aliases
    try:
        registry = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return aliases
    for plural in ["topics", "tools", "methods", "scenarios"]:
        values = registry.get(plural, {})
        if not isinstance(values, dict):
            continue
        for canonical, meta in values.items():
            canonical = clean(canonical)
            if not canonical:
                continue
            aliases[plural][norm_entity_key(canonical)] = canonical
            if isinstance(meta, dict):
                for alias in meta.get("aliases", []):
                    alias = clean(alias)
                    if alias:
                        aliases[plural][norm_entity_key(alias)] = canonical
    return aliases


def canonical_name(kind: str, name: str) -> str:
    plural = {"topic": "topics", "tool": "tools", "method": "methods", "scenario": "scenarios"}.get(kind, kind)
    return ENTITY_ALIASES.get(plural, {}).get(norm_entity_key(name), clean(name))


def community_from_hint(hint: str, fallback: int = 3) -> int:
    hint = clean(hint)
    for cid, label in COMMUNITY_LABELS.items():
        if label == hint:
            return cid
    return fallback


def load_llm_extraction(article: dict[str, Any], extraction_dir: Path) -> tuple[dict[str, Any] | None, str]:
    fav_id = str(article["favorite_id"])
    path = extraction_dir / f"fav-{fav_id}.json"
    if not path.exists():
        return None, ""
    raw = path.read_bytes()
    fingerprint = hashlib.sha256(raw).hexdigest()[:16]
    try:
        data = json.loads(raw.decode("utf-8"))
    except json.JSONDecodeError:
        return None, fingerprint
    if not isinstance(data, dict):
        return None, fingerprint
    article_hash = clean(article.get("content_hash"))
    extraction_hash = clean(data.get("content_hash"))
    if article_hash and extraction_hash and article_hash != extraction_hash:
        return None, fingerprint
    return data, fingerprint


def score_rule(text: str, rule: Rule) -> tuple[int, list[str]]:
    lower = text.lower()
    hits = [kw for kw in rule.keywords if kw.lower() in lower]
    return len(hits), hits


def keyword_matches_for_article(article: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    text = article["text"]
    matched: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rule in ALL_RULES:
        score, hits = score_rule(text, rule)
        min_score = MATCHING_MIN_SCORES.get(rule.kind, 1)
        if score < min_score:
            continue
        matched[rule.kind].append({"name": rule.name, "score": score, "hits": hits, "community": rule.community, "description": rule.description})
    for kind in matched:
        matched[kind].sort(key=lambda item: (-item["score"], item["name"]))
        limit = MATCHING_LIMITS.get(kind, 4)
        matched[kind] = matched[kind][:limit]
    return matched


def matches_from_extraction(article: dict[str, Any], extraction: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    matched: dict[str, list[dict[str, Any]]] = defaultdict(list)
    fallback_community = category_to_community(article.get("category", ""))

    def add(kind: str, name: str, score: int, community: int, **extra: Any) -> None:
        name = canonical_name(kind, name)
        if not name:
            return
        matched[kind].append(
            {
                "name": name,
                "score": score,
                "hits": [name],
                "community": community,
                "description": clean(extra.get("description")),
                **extra,
            }
        )

    topics_raw = extraction.get("topics", [])
    for topic in topics_raw if isinstance(topics_raw, list) else []:
        if isinstance(topic, dict):
            add("topic", clean(topic.get("name")), 2, community_from_hint(topic.get("community_hint", ""), fallback_community))

    tools_raw = extraction.get("tools", [])
    for tool in tools_raw if isinstance(tools_raw, list) else []:
        if not isinstance(tool, dict):
            continue
        role = clean(tool.get("role")) or "mentioned"
        add(
            "tool",
            clean(tool.get("name")),
            ROLE_SCORES.get(role, 1),
            fallback_community,
            role=role,
            usage=clean(tool.get("usage")),
            unique_points=[clean(point) for point in tool.get("unique_points", []) if clean(point)] if isinstance(tool.get("unique_points"), list) else [],
            kind_hint=clean(tool.get("kind")),
        )

    methods_raw = extraction.get("methods", [])
    for method in methods_raw if isinstance(methods_raw, list) else []:
        if not isinstance(method, dict):
            continue
        add(
            "method",
            clean(method.get("name")),
            3 if method.get("is_unique") else 2,
            fallback_community,
            summary=clean(method.get("summary")),
            steps=[clean(step) for step in method.get("steps", []) if clean(step)] if isinstance(method.get("steps"), list) else [],
            tools_used=[canonical_name("tool", clean(tool)) for tool in method.get("tools_used", []) if clean(tool)] if isinstance(method.get("tools_used"), list) else [],
            is_unique=bool(method.get("is_unique")),
            unique_reason=clean(method.get("unique_reason")),
        )

    scenarios = extraction.get("scenarios", [])
    if isinstance(scenarios, list):
        for scenario in scenarios[:3]:
            add("scenario", clean(scenario), 2, fallback_community)

    for kind in ["topic", "method", "tool", "scenario"]:
        seen: set[str] = set()
        deduped: list[dict[str, Any]] = []
        for item in sorted(matched.get(kind, []), key=lambda row: (-int(row.get("score", 0)), row["name"])):
            if item["name"] in seen:
                continue
            seen.add(item["name"])
            deduped.append(item)
        matched[kind] = deduped[: MATCHING_LIMITS.get(kind, 4)]

    keyword_questions = keyword_matches_for_article(article).get("question", [])
    if keyword_questions:
        matched["question"] = keyword_questions
    return matched


def matches_for_article(article: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    extraction = article.get("llm_extraction")
    if isinstance(extraction, dict):
        return matches_from_extraction(article, extraction)
    return keyword_matches_for_article(article)


def excerpt_for(article: dict[str, Any], hits: list[str], max_len: int = 320) -> str:
    text = clean(article.get("summary")) or clean(article.get("content"), 1200)
    if not text:
        return ""
    lower = text.lower()
    for hit in sorted(hits, key=len, reverse=True):
        pos = lower.find(hit.lower())
        if pos == -1:
            continue
        start = max(0, pos - max_len // 2)
        end = min(len(text), pos + max_len // 2)
        return ("..." if start else "") + text[start:end] + ("..." if end < len(text) else "")
    return clean(text, max_len)


def card_relevance(card: dict[str, Any], rule: Rule | None) -> int:
    if not rule:
        return 0
    text = " ".join(
        [
            card.get("title", ""),
            card.get("evidence", ""),
            " ".join(card.get("topics", [])),
            " ".join(card.get("methods", [])),
            " ".join(card.get("tools", [])),
            " ".join(card.get("scenarios", [])),
        ]
    )
    score, hits = score_rule(text, rule)
    title_score, _ = score_rule(card.get("title", ""), rule)
    method_score = sum(1 for method in card.get("methods", []) if any(kw.lower() in method.lower() for kw in rule.keywords))
    tool_score = sum(1 for tool in card.get("tools", []) if any(kw.lower() in tool.lower() for kw in rule.keywords))
    return score * 10 + title_score * 20 + method_score * 8 + tool_score * 8 + len(set(hits))


def source_card(article: dict[str, Any], matched: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    methods = [item["name"] for item in matched.get("method", [])]
    tools = [item["name"] for item in matched.get("tool", [])]
    topics = [item["name"] for item in matched.get("topic", [])]
    scenarios = [item["name"] for item in matched.get("scenario", [])]
    questions = [item["name"] for item in matched.get("question", [])]
    all_hits = []
    for items in matched.values():
        for item in items:
            all_hits.extend(item.get("hits", [item.get("name", "")]))
    extraction = article.get("llm_extraction") if isinstance(article.get("llm_extraction"), dict) else {}
    tool_usages = [
        {
            "name": item["name"],
            "role": item.get("role", ""),
            "usage": item.get("usage", ""),
            "unique_points": item.get("unique_points", []),
            "kind_hint": item.get("kind_hint", ""),
        }
        for item in matched.get("tool", [])
    ]
    method_details = [
        {
            "name": item["name"],
            "summary": item.get("summary", ""),
            "steps": item.get("steps", []),
            "tools_used": item.get("tools_used", []),
            "is_unique": bool(item.get("is_unique")),
            "unique_reason": item.get("unique_reason", ""),
        }
        for item in matched.get("method", [])
    ]
    unique_points: list[dict[str, str]] = []
    for usage in tool_usages:
        for point in usage.get("unique_points", []):
            unique_points.append({"kind": "tool", "name": usage["name"], "point": point})
    for detail in method_details:
        if detail.get("is_unique") and detail.get("unique_reason"):
            unique_points.append({"kind": "method", "name": detail["name"], "point": detail["unique_reason"]})
    return {
        "favorite_id": article["favorite_id"],
        "title": article["title"],
        "status": article["status"],
        "category": article["category"],
        "usage_tags": article["usage_tags"],
        "topics": topics,
        "methods": methods,
        "tools": tools,
        "scenarios": scenarios,
        "questions": questions,
        "publisher": article["publisher"],
        "author": article["author"],
        "collected_at": article["collected_at"],
        "published_at": article["published_at"],
        "source_url": article["source_url"],
        "local_path": article["path"],
        "evidence": excerpt_for(article, all_hits),
        "body_chars": article["body_chars"],
        "content_hash": article.get("content_hash", ""),
        "extraction_source": "llm" if extraction else "keywords",
        "extraction_hash": article.get("llm_extraction_hash", ""),
        "extraction_model": extraction.get("model", "") if extraction else "",
        "extracted_at": extraction.get("extracted_at", "") if extraction else "",
        "llm_summary": extraction.get("summary", "") if extraction else "",
        "key_claims": extraction.get("key_claims", []) if isinstance(extraction.get("key_claims"), list) else [],
        "tool_usages": tool_usages,
        "method_details": method_details,
        "unique_points": unique_points,
    }


def add_node(G: nx.Graph, node_id: str, label: str, file_type: str, source_file: str, community: int, **extra: Any) -> None:
    G.add_node(node_id, label=label, file_type=file_type, source_file=source_file, community=community, **extra)


def add_edge(G: nx.Graph, source: str, target: str, relation: str, confidence: str = "EXTRACTED", weight: float = 1.0, source_file: str = "") -> None:
    G.add_edge(
        source,
        target,
        relation=relation,
        confidence=confidence,
        confidence_score=1.0 if confidence == "EXTRACTED" else 0.75,
        weight=weight,
        source_file=source_file,
        _src=source,
        _tgt=target,
    )


def node_id(kind: str, name: str) -> str:
    digest = hashlib.sha1(f"{kind}:{name}".encode("utf-8")).hexdigest()[:10]
    return f"{kind}:{digest}"


def rule_by_name(kind: str, name: str) -> Rule | None:
    for rule in ALL_RULES:
        if rule.kind == kind and rule.name == name:
            return rule
    return None


def category_to_community(category: str) -> int:
    return CATEGORY_TO_COMMUNITY.get(category, 3)


def build_graph(articles: list[dict[str, Any]], cards: list[dict[str, Any]]) -> tuple[nx.Graph, dict[int, list[str]], dict[int, str]]:
    G = nx.Graph()
    add_node(G, "corpus:wechat-llm-wiki", "微信收藏 LLM Wiki 编译层", "document", "compiled/README.md", 0)
    for cid, label in COMMUNITY_LABELS.items():
        add_node(G, f"community:{cid}", label, "concept", f"compiled/communities/{safe_name(label)}.md", cid)
        add_edge(G, "corpus:wechat-llm-wiki", f"community:{cid}", "has_community", "EXTRACTED", 2.0)

    article_by_id = {a["favorite_id"]: a for a in articles}
    seen_concepts: set[str] = set()
    for card in cards:
        article = article_by_id[card["favorite_id"]]
        community = category_to_community(article["category"])
        aid = f"source:{card['favorite_id']}"
        add_node(
            G,
            aid,
            card["title"],
            "document",
            card["local_path"],
            community,
            url=card["source_url"],
            status=card["status"],
            date=card["collected_at"][:10],
            category=card["category"],
            publisher=card["publisher"],
        )
        add_edge(G, f"community:{community}", aid, "contains_source", "EXTRACTED", 1.0, card["local_path"])

        for tag in card["usage_tags"]:
            tid = node_id("tag", tag)
            if tid not in seen_concepts:
                add_node(G, tid, tag, "concept", f"compiled/tags/{safe_name(tag)}.md", community)
                seen_concepts.add(tid)
            add_edge(G, aid, tid, "has_tag", "EXTRACTED", 1.2, card["local_path"])

        for kind, relation, weight in [("topics", "discusses_topic", 2.0), ("methods", "uses_method", 2.4), ("tools", "mentions_tool", 1.8), ("scenarios", "applies_to_scenario", 1.7), ("questions", "answers_question", 2.2)]:
            singular = kind[:-1] if kind != "scenarios" else "scenario"
            if kind == "questions":
                singular = "question"
            for name in card[kind]:
                rule = rule_by_name(singular, name)
                community_id = rule.community if rule else community
                nid = node_id(singular, name)
                if nid not in seen_concepts:
                    add_node(G, nid, name, "concept", f"compiled/{kind}/{safe_name(name)}.md", community_id, description=(rule.description if rule else ""))
                    seen_concepts.add(nid)
                add_edge(G, aid, nid, relation, "INFERRED", weight, card["local_path"])
                add_edge(G, f"community:{community_id}", nid, f"has_{singular}", "INFERRED", 1.0, card["local_path"])

        # Cross-link methods, tools, topics, scenarios on the same source.
        for method in card["methods"]:
            mid = node_id("method", method)
            for tool in card["tools"]:
                add_edge(G, mid, node_id("tool", tool), "implemented_with", "INFERRED", 1.1, card["local_path"])
            for topic in card["topics"]:
                add_edge(G, mid, node_id("topic", topic), "supports_topic", "INFERRED", 0.9, card["local_path"])
            for scenario in card["scenarios"]:
                add_edge(G, mid, node_id("scenario", scenario), "useful_for", "INFERRED", 0.9, card["local_path"])
        for question in card["questions"]:
            qid = node_id("question", question)
            for method in card["methods"]:
                add_edge(G, qid, node_id("method", method), "answered_by_method", "INFERRED", 1.4, card["local_path"])
            for topic in card["topics"]:
                add_edge(G, qid, node_id("topic", topic), "about_topic", "INFERRED", 1.0, card["local_path"])

    # Co-occurrence edges among concept nodes, bounded to keep the graph readable.
    for key in ["topics", "methods", "tools", "scenarios"]:
        counts: Counter[tuple[str, str]] = Counter()
        kind = key[:-1] if key != "scenarios" else "scenario"
        for card in cards:
            names = sorted(set(card[key]))
            for i, left in enumerate(names):
                for right in names[i + 1 :]:
                    counts[(left, right)] += 1
        for (left, right), count in counts.items():
            if count < CO_OCCURRENCE_THRESHOLD:
                continue
            add_edge(G, node_id(kind, left), node_id(kind, right), "co_occurs_with", "INFERRED", min(3.0, 0.4 + math.log(count + 1)), "")

    communities: dict[int, list[str]] = defaultdict(list)
    for nid, data in G.nodes(data=True):
        communities[int(data.get("community", 0))].append(nid)
    return G, dict(communities), COMMUNITY_LABELS.copy()


def prepare_dirs(compiled: Path, vault_wiki: Path, graph_out: Path, graphify_dir: Path) -> None:
    for target in [compiled, vault_wiki, graph_out, graphify_dir]:
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True, exist_ok=True)


def write_source_cards(compiled: Path, vault_wiki: Path, cards: list[dict[str, Any]]) -> None:
    sources_dir = compiled / "sources"
    vault_sources = vault_wiki / "Sources"
    sources_dir.mkdir(parents=True, exist_ok=True)
    vault_sources.mkdir(parents=True, exist_ok=True)
    jsonl = compiled / "sources.jsonl"
    with jsonl.open("w", encoding="utf-8") as fh:
        for card in cards:
            fh.write(json.dumps(card, ensure_ascii=False) + "\n")
            year = (card["collected_at"] or "unknown")[:4]
            source_dir = sources_dir / year
            source_dir.mkdir(parents=True, exist_ok=True)
            (source_dir / f"fav-{card['favorite_id']}.json").write_text(json.dumps(card, ensure_ascii=False, indent=2), encoding="utf-8")
    for card in cards[:400]:
        # Keep Obsidian wiki lean; full source cards are in compiled/sources.
        lines = [
            "---",
            "type: llmwiki-source-card",
            f"favorite_id: {yaml_str(card['favorite_id'])}",
            f"title: {yaml_str(card['title'])}",
            f"status: {yaml_str(card['status'])}",
            f"category: {yaml_str(card['category'])}",
            "---",
            "",
            f"# {card['title']}",
            "",
            f"- 收藏 ID：`{card['favorite_id']}`",
            f"- 收藏时间：{card['collected_at']}",
            f"- 发布者：{card['publisher'] or '未知'}",
            f"- 原文链接：{card['source_url']}",
            f"- 本地全文：`{ROOT / card['local_path']}`",
            f"- 主题：{'、'.join(card['topics']) or '未匹配'}",
            f"- 方法：{'、'.join(card['methods']) or '未匹配'}",
            f"- 工具：{'、'.join(card['tools']) or '未匹配'}",
            "",
            "## 证据片段",
            "",
            card["evidence"] or "无",
        ]
        (vault_sources / f"fav-{card['favorite_id']} {safe_name(card['title'], max_len=70)}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_concept_pages(compiled: Path, vault_wiki: Path, cards: list[dict[str, Any]]) -> dict[str, Any]:
    index: dict[str, Any] = {"topics": {}, "methods": {}, "tools": {}, "scenarios": {}, "questions": {}}
    folders = {
        "topics": ("Topics", "主题"),
        "methods": ("Methods", "方法"),
        "tools": ("Tools", "工具"),
        "scenarios": ("Scenarios", "场景"),
        "questions": ("Questions", "问题"),
    }
    for key, (folder, cn_name) in folders.items():
        cdir = compiled / key
        vdir = vault_wiki / folder
        cdir.mkdir(parents=True, exist_ok=True)
        vdir.mkdir(parents=True, exist_ok=True)
        by_name: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for card in cards:
            for name in card[key]:
                by_name[name].append(card)
        for name, related in sorted(by_name.items(), key=lambda row: (-len(row[1]), row[0])):
            rule = rule_by_name("scenario" if key == "scenarios" else ("question" if key == "questions" else key[:-1]), name)
            ranked_related = sorted(
                related,
                key=lambda c: (card_relevance(c, rule), c["status"] == "success", c["collected_at"]),
                reverse=True,
            )
            tools = Counter(tool for card in related for tool in card["tools"])
            methods = Counter(method for card in related for method in card["methods"])
            topics = Counter(topic for card in related for topic in card["topics"])
            scenarios = Counter(scenario for card in related for scenario in card["scenarios"])
            publishers = Counter(card["publisher"] for card in related if card["publisher"])
            usage_rows: list[dict[str, Any]] = []
            detail_rows: list[dict[str, Any]] = []
            unique_rows: list[dict[str, Any]] = []
            for card in ranked_related:
                if key == "tools":
                    for usage in card.get("tool_usages", []):
                        if usage.get("name") == name:
                            usage_rows.append(
                                {
                                    "favorite_id": card["favorite_id"],
                                    "title": card["title"],
                                    "role": usage.get("role", ""),
                                    "usage": usage.get("usage", ""),
                                    "unique_points": usage.get("unique_points", []),
                                }
                            )
                if key == "methods":
                    for detail in card.get("method_details", []):
                        if detail.get("name") == name:
                            detail_rows.append(
                                {
                                    "favorite_id": card["favorite_id"],
                                    "title": card["title"],
                                    "summary": detail.get("summary", ""),
                                    "steps": detail.get("steps", []),
                                    "tools_used": detail.get("tools_used", []),
                                    "is_unique": detail.get("is_unique", False),
                                    "unique_reason": detail.get("unique_reason", ""),
                                }
                            )
                for point in card.get("unique_points", []):
                    if point.get("name") == name:
                        unique_rows.append(
                            {
                                "favorite_id": card["favorite_id"],
                                "title": card["title"],
                                "kind": point.get("kind", ""),
                                "point": point.get("point", ""),
                            }
                        )
            payload = {
                "name": name,
                "kind": key,
                "description": rule.description if rule else "",
                "count": len(related),
                "top_tools": tools.most_common(12),
                "top_methods": methods.most_common(12),
                "top_topics": topics.most_common(12),
                "top_scenarios": scenarios.most_common(12),
                "top_publishers": publishers.most_common(12),
                "usages": usage_rows[:80],
                "method_details": detail_rows[:80],
                "unique_points": unique_rows[:80],
                "sources": [
                    {
                        "favorite_id": card["favorite_id"],
                        "title": card["title"],
                        "status": card["status"],
                        "source_url": card["source_url"],
                        "local_path": card["local_path"],
                        "evidence": card["evidence"],
                    }
                    for card in ranked_related[:80]
                ],
            }
            index[key][name] = {"count": len(related), "path": str(cdir / f"{safe_name(name)}.json")}
            (cdir / f"{safe_name(name)}.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            lines = [
                "---",
                f"type: llmwiki-{key[:-1] if key.endswith('s') else key}",
                f"title: {yaml_str(name)}",
                f"count: {len(related)}",
                "---",
                "",
                f"# {name}",
                "",
                rule.description if rule else "",
                "",
            ]
            if key == "questions":
                lines += ["## 答案框架", ""]
                if methods:
                    lines.append("### 可用方法")
                    for method, count in methods.most_common(8):
                        lines.append(f"- {wikilink(Path('LLM Wiki/Methods') / safe_name(method), method)}：{count} 篇来源")
                    lines.append("")
                if tools:
                    lines.append("### 常见工具")
                    for tool, count in tools.most_common(8):
                        lines.append(f"- {wikilink(Path('LLM Wiki/Tools') / safe_name(tool), tool)}：{count} 篇来源")
                    lines.append("")
                if related:
                    lines.append("### 建议阅读顺序")
                    for card in ranked_related[:8]:
                        local = ROOT / card["local_path"]
                        lines.append(f"- [{card['title']}]({local})")
                    lines.append("")
            if key == "tools" and usage_rows:
                lines += ["## 各文用法", ""]
                for row in usage_rows[:30]:
                    role = f"（{row['role']}）" if row.get("role") else ""
                    usage = clean(row.get("usage"), 120) or "仅提及"
                    lines.append(f"- 收藏 ID `{row['favorite_id']}` {role}：{usage}")
                    lines.append(f"  - 文章：{row['title']}")
                lines.append("")
            if key == "methods" and detail_rows:
                lines += ["## 做法摘要", ""]
                for row in detail_rows[:30]:
                    summary = clean(row.get("summary"), 140)
                    tools_used = "、".join(row.get("tools_used", []))
                    suffix = f"；工具：{tools_used}" if tools_used else ""
                    lines.append(f"- 收藏 ID `{row['favorite_id']}`：{summary}{suffix}")
                    steps = row.get("steps", [])
                    if steps:
                        lines.append(f"  - 步骤：{' → '.join(steps[:6])}")
                    lines.append(f"  - 文章：{row['title']}")
                lines.append("")
            if unique_rows:
                lines += ["## 独特做法", ""]
                for row in unique_rows[:30]:
                    lines.append(f"- 收藏 ID `{row['favorite_id']}`：{clean(row.get('point'), 160)}")
                    lines.append(f"  - 文章：{row['title']}")
                lines.append("")
            lines += ["## 相关入口", ""]
            if key != "topics":
                for topic, count in topics.most_common(8):
                    lines.append(f"- 主题：{wikilink(Path('LLM Wiki/Topics') / safe_name(topic), topic)}（{count}）")
            if key != "methods":
                for method, count in methods.most_common(8):
                    lines.append(f"- 方法：{wikilink(Path('LLM Wiki/Methods') / safe_name(method), method)}（{count}）")
            if key != "tools":
                for tool, count in tools.most_common(8):
                    lines.append(f"- 工具：{wikilink(Path('LLM Wiki/Tools') / safe_name(tool), tool)}（{count}）")
            if key != "scenarios":
                for scenario, count in scenarios.most_common(8):
                    lines.append(f"- 场景：{wikilink(Path('LLM Wiki/Scenarios') / safe_name(scenario), scenario)}（{count}）")
            lines += ["", "## 高频来源", ""]
            for publisher, count in publishers.most_common(8):
                lines.append(f"- {publisher}：{count}")
            lines += ["", "## 代表文章", ""]
            for card in ranked_related[:30]:
                local = ROOT / card["local_path"]
                evidence = clean(card["evidence"], 160)
                lines.append(f"- `{card['collected_at'][:10]}` [{card['title']}]({local})")
                lines.append(f"  - 收藏 ID：`{card['favorite_id']}`；原文：{card['source_url']}")
                if evidence:
                    lines.append(f"  - 证据：{evidence}")
            (vdir / f"{safe_name(name)}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (compiled / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
    return index


def write_index_pages(compiled: Path, vault_wiki: Path, cards: list[dict[str, Any]], concept_index: dict[str, Any], graph_summary: dict[str, Any]) -> None:
    status_counts = Counter(card["status"] for card in cards)
    category_counts = Counter(card["category"] for card in cards)
    method_counts = Counter(method for card in cards for method in card["methods"])
    topic_counts = Counter(topic for card in cards for topic in card["topics"])
    tool_counts = Counter(tool for card in cards for tool in card["tools"])
    question_counts = Counter(question for card in cards for question in card["questions"])
    scenario_counts = Counter(scenario for card in cards for scenario in card["scenarios"])
    extraction_counts = Counter(card.get("extraction_source", "keywords") for card in cards)
    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "articles": len(cards),
        "status_counts": dict(status_counts),
        "extraction_counts": dict(extraction_counts),
        "category_counts": category_counts.most_common(),
        "topic_counts": topic_counts.most_common(),
        "method_counts": method_counts.most_common(),
        "tool_counts": tool_counts.most_common(),
        "scenario_counts": scenario_counts.most_common(),
        "question_counts": question_counts.most_common(),
        "graph": graph_summary,
        "compiled_dir": str(compiled),
    }
    (compiled / "build_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    html_preview = graph_summary.get("html_preview", {})
    lines = [
        "# 微信收藏 LLM Wiki 编译层",
        "",
        f"- 生成时间：{report['generated_at']}",
        f"- 活动文章：{len(cards)}",
        f"- 成功全文：{status_counts.get('success', 0)}",
        f"- 摘要可用：{status_counts.get('partial', 0)}",
        f"- LLM 提取：{extraction_counts.get('llm', 0)}",
        f"- 关键词兜底：{extraction_counts.get('keywords', 0)}",
        f"- Graphify 节点：{graph_summary['nodes']}",
        f"- Graphify 边：{graph_summary['edges']}",
    ]
    if html_preview.get("mode") == "aggregated":
        lines.append(
            f"- HTML 预览：社区聚合图，{html_preview['nodes']} 节点 / {html_preview['edges']} 边；全量数据见 `graph.json`"
        )
    lines += [
        "",
        "## 主要入口",
        "",
        "- [[LLM Wiki/Topics/LLM Wiki|LLM Wiki]]",
        "- [[LLM Wiki/Topics/知识图谱|知识图谱]]",
        "- [[LLM Wiki/Topics/PPT 制作|PPT 制作]]",
        "- [[LLM Wiki/Questions/用画图或生成图片制作 PPT 有哪些方法？|用画图或生成图片制作 PPT 有哪些方法？]]",
        "- [[LLM Wiki/Questions/基于 HTML 的可编辑 PPT 有哪些方案？|基于 HTML 的可编辑 PPT 有哪些方案？]]",
        "- [[LLM Wiki/Questions/企业级 Agent 平台需要哪些架构能力？|企业级 Agent 平台需要哪些架构能力？]]",
        "",
        "## 高频主题",
        "",
    ]
    for name, count in topic_counts.most_common(16):
        lines.append(f"- {wikilink(Path('LLM Wiki/Topics') / safe_name(name), name)}：{count}")
    lines += ["", "## 高频方法", ""]
    for name, count in method_counts.most_common(16):
        lines.append(f"- {wikilink(Path('LLM Wiki/Methods') / safe_name(name), name)}：{count}")
    lines += ["", "## 高频工具", ""]
    for name, count in tool_counts.most_common(20):
        lines.append(f"- {wikilink(Path('LLM Wiki/Tools') / safe_name(name), name)}：{count}")
    lines += ["", "## 常见问题", ""]
    for name, count in question_counts.most_common(12):
        lines.append(f"- {wikilink(Path('LLM Wiki/Questions') / safe_name(name), name)}：{count}")
    lines += [
        "",
        "## 文件位置",
        "",
        f"- 结构化编译层：`{compiled}`",
        f"- 来源卡片 JSONL：`{compiled / 'sources.jsonl'}`",
        f"- 图谱 HTML：`{DEFAULT_GRAPH_OUT / 'graph.html'}`",
        f"- 图谱 JSON：`{DEFAULT_GRAPH_OUT / 'graph.json'}`",
    ]
    (vault_wiki / "Index.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (compiled / "README.md").write_text("\n".join(lines).replace("[[", "").replace("]]", "") + "\n", encoding="utf-8")


def write_graph_outputs(G: nx.Graph, communities: dict[int, list[str]], labels: dict[int, str], graph_out: Path, graphify_dir: Path) -> dict[str, Any]:
    graph_out.mkdir(parents=True, exist_ok=True)
    graphify_dir.mkdir(parents=True, exist_ok=True)
    to_json(G, communities, str(graph_out / "graph.json"), force=True)
    to_html(G, communities, str(graph_out / "graph.html"), community_labels=labels, node_limit=5000)
    god_nodes = [{"id": n, "label": d.get("label", n), "degree": G.degree(n)} for n, d in sorted(G.nodes(data=True), key=lambda row: G.degree(row[0]), reverse=True)[:24]]
    confidence_counts = collections.Counter(data.get("confidence", "UNKNOWN") for _, _, data in G.edges(data=True))
    relation_counts = collections.Counter(data.get("relation", "unknown") for _, _, data in G.edges(data=True))
    cohesion = {cid: 0.7 for cid in communities}
    to_wiki(G, communities, graphify_dir / "Wiki", community_labels=labels, cohesion=cohesion, god_nodes_data=god_nodes[:12])
    meta = G.copy()
    meta.remove_nodes_from([n for n in meta.nodes if str(n).startswith("source:")])
    meta_communities: dict[int, list[str]] = defaultdict(list)
    for n, d in meta.nodes(data=True):
        meta_communities[int(d.get("community", 0))].append(n)
    to_canvas(meta, meta_communities, str(graphify_dir / "concept-map.canvas"), community_labels=labels)
    if G.number_of_nodes() > 5000:
        node_to_community = {nid: cid for cid, members in communities.items() for nid in members}
        cross_pairs = set()
        for u, v in G.edges():
            cu, cv = node_to_community.get(u), node_to_community.get(v)
            if cu is not None and cv is not None and cu != cv:
                cross_pairs.add((min(cu, cv), max(cu, cv)))
        html_preview = {
            "mode": "aggregated",
            "nodes": len(communities),
            "edges": len(cross_pairs),
            "communities": len(communities),
            "node_limit": 5000,
        }
    else:
        html_preview = {
            "mode": "full",
            "nodes": G.number_of_nodes(),
            "edges": G.number_of_edges(),
            "communities": len(communities),
            "node_limit": 5000,
        }
    summary = {
        "nodes": G.number_of_nodes(),
        "edges": G.number_of_edges(),
        "communities": len(communities),
        "html_preview": html_preview,
    }
    report = [
        "# Graph Report - 微信收藏 LLM Wiki 编译层",
        "",
        "## Summary",
        f"- {summary['nodes']} nodes · {summary['edges']} edges · {summary['communities']} communities",
        (
            f"- HTML preview: aggregated community view, {html_preview['nodes']} nodes · {html_preview['edges']} edges"
            if html_preview["mode"] == "aggregated"
            else f"- HTML preview: full graph view, {html_preview['nodes']} nodes · {html_preview['edges']} edges"
        ),
        "- 图谱围绕 Source、Topic、Method、Tool、Scenario、Question 建立关系。",
        "- 发布者只保留在 Source 元数据里，不进入主图谱。",
        "- 已丢弃的删除/违规文章不进入本图谱。",
        "- 这份图谱使用 Graphify 导出格式和可视化组件；概念抽取采用本项目的微信收藏规则层，没有调用官方 `/graphify` CLI 的 Claude 子代理抽取流程。",
        "",
        "## Graphify Compatibility",
        "",
        "- 已对齐：`graph.json`、`graph.html`、`GRAPH_REPORT.md`、Wiki 页面、边级 `confidence` 和 `confidence_score` 字段。",
        "- 已适配：用微信收藏元数据、全文搜索索引、Source Card 和精炼答案页替代代码 AST / 多模态 Claude vision 抽取。",
        "- 待增强：官方 `cache/` 增量抽取、`/graphify query`、`/graphify path`、`/graphify explain`、`AMBIGUOUS` 边和超边。",
        "- 官方 CLI：本项目内置 `tools/graphify`，可用 `PYTHONPATH=tools/graphify python3 -m graphify ... --graph obsidian/graphify-out-fulltext/graph.json` 调用。",
        "- 本地优先：使用 `scripts/kb_agent_context.py` 做问答上下文，使用 `scripts/graphify_local.py` 做微信知识库图谱查询、路径和节点解释。",
        "",
        "## God Nodes",
        "",
    ]
    for node in god_nodes[:12]:
        report.append(f"- {node['label']}：degree {node['degree']}")
    report += [
        "",
        "## Relationship Confidence",
        "",
    ]
    for name, count in confidence_counts.most_common():
        report.append(f"- {name}：{count}")
    report += [
        "",
        "## Top Relations",
        "",
    ]
    for name, count in relation_counts.most_common(16):
        report.append(f"- {name}：{count}")
    report += [
        "",
        "## Communities",
        "",
    ]
    for cid, nodes in sorted(communities.items(), key=lambda row: -len(row[1])):
        report.append(f"- {labels.get(cid, f'Community {cid}')}：{len(nodes)} nodes")
    report += [
        "",
        "## Suggested Questions",
        "",
        "- 用画图或生成图片制作 PPT 有哪些方法？",
        "- 基于 HTML 的可编辑 PPT 有哪些方案？",
        "- 企业级 Agent 平台需要哪些架构能力？",
        "- RAG、知识图谱和 LLM Wiki 怎么选？",
        "",
        "## Agent Entry Points",
        "",
        "- 主题问答：`python3 scripts/kb_agent_context.py \"问题\" --limit 8`",
        "- 图谱节点解释：`python3 scripts/graphify_local.py explain \"PPT 制作\"`",
        "- 图谱路径查询：`python3 scripts/graphify_local.py path \"PPT 制作\" \"PPT Master\"`",
        "- 图谱关键词查询：`python3 scripts/graphify_local.py query \"HTML 可编辑 PPT\"`",
        "- 官方 Graphify 查询：`PYTHONPATH=tools/graphify python3 -m graphify path \"PPT 制作\" \"PPT Master\" --graph obsidian/graphify-out-fulltext/graph.json`",
    ]
    text = "\n".join(report) + "\n"
    (graph_out / "GRAPH_REPORT.md").write_text(text, encoding="utf-8")
    (graphify_dir / "GRAPH_REPORT.md").write_text(text, encoding="utf-8")
    (graphify_dir / "build-summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    write_graphify_cache_manifest(G, graph_out)
    return summary


def write_graphify_cache_manifest(G: nx.Graph, graph_out: Path) -> None:
    cache_dir = graph_out / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    entries: list[dict[str, Any]] = []
    for node_id_value, data in G.nodes(data=True):
        source_file = data.get("source_file") or ""
        if not source_file or not str(node_id_value).startswith("source:"):
            continue
        path = ROOT / source_file
        digest = ""
        size = 0
        if path.exists():
            raw = path.read_bytes()
            digest = hashlib.sha256(raw).hexdigest()
            size = len(raw)
        entries.append(
            {
                "node_id": node_id_value,
                "label": data.get("label", ""),
                "source_file": source_file,
                "sha256": digest,
                "bytes": size,
                "status": data.get("status", ""),
                "date": data.get("date", ""),
            }
        )
    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "note": "Compatibility manifest for this WeChat KB pipeline. It records source hashes for future incremental checks; it is not the upstream Graphify extractor cache format.",
        "sources": entries,
    }
    (cache_dir / "source-manifest.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def write_status_note(vault: Path, cards: list[dict[str, Any]], graph_summary: dict[str, Any]) -> None:
    status_counts = Counter(card["status"] for card in cards)
    html_preview = graph_summary.get("html_preview", {})
    lines = [
        "# LLM Wiki / Graphify 编译结果",
        "",
        f"- 更新时间：{datetime.now().isoformat(timespec='seconds')}",
        f"- 活动文章：{len(cards)}",
        f"- 成功全文：{status_counts.get('success', 0)}",
        f"- 摘要可用：{status_counts.get('partial', 0)}",
        f"- 图谱节点：{graph_summary['nodes']}",
        f"- 图谱边：{graph_summary['edges']}",
    ]
    if html_preview.get("mode") == "aggregated":
        lines.append(
            f"- HTML 预览：社区聚合图，{html_preview['nodes']} 节点 / {html_preview['edges']} 边；全量数据见 `graphify-out-fulltext/graph.json`"
        )
    lines += [
        "",
        "## 入口",
        "",
        "- [[LLM Wiki/Index|LLM Wiki Index]]",
        "- [[Graphify-Fulltext/GRAPH_REPORT|Graphify Fulltext Report]]",
        "- `graphify-out-fulltext/graph.html`",
        "- `compiled/build_report.json`",
        "",
        "## 编译方法",
        "",
        "这次采用 Raw -> Source Cards -> Wiki Concepts -> Graphify Graph 的流程：",
        "",
        "1. `raw_articles/` 保存活动原文。",
        "2. `compiled/sources.jsonl` 保存每篇文章的来源卡片。",
        "3. `compiled/topics|methods|tools|scenarios|questions/` 保存聚合概念页。",
        "4. `obsidian/LLM Wiki/` 提供人工阅读入口。",
        "5. `obsidian/graphify-out-fulltext/` 提供图谱浏览入口。",
    ]
    (vault / "10 LLM Wiki Graphify 编译结果.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--compiled", type=Path, default=DEFAULT_COMPILED)
    parser.add_argument("--vault", type=Path, default=DEFAULT_VAULT)
    parser.add_argument("--graph-out", type=Path, default=DEFAULT_GRAPH_OUT)
    parser.add_argument("--graphify-dir", type=Path, default=DEFAULT_GRAPHIFY_DIR)
    parser.add_argument("--rules", type=Path, default=DEFAULT_RULES)
    parser.add_argument("--llm-extraction", type=Path, default=DEFAULT_LLM_EXTRACTION)
    parser.add_argument("--entity-registry", type=Path, default=DEFAULT_ENTITY_REGISTRY)
    parser.add_argument("--no-llm-extraction", action="store_true", help="Ignore metadata/llm_extraction cache and use keyword rules only.")
    parser.add_argument("--incremental", action="store_true", help="Enable incremental compilation (only re-process changed articles)")
    args = parser.parse_args()

    # -----------------------------------------------------------------------
    # 1. Load rules
    # -----------------------------------------------------------------------
    if not args.rules.exists():
        print(f"Rules config not found: {args.rules}", file=sys.stderr)
        return 1
    load_rules(args.rules)
    global ENTITY_ALIASES
    ENTITY_ALIASES = load_entity_registry(args.entity_registry)

    vault_wiki = args.vault / "LLM Wiki"

    # -----------------------------------------------------------------------
    # 2. Prepare incremental state
    # -----------------------------------------------------------------------
    previous_cards: dict[str, dict[str, Any]] = {}
    manifest: dict[str, Any] | None = None
    incremental = args.incremental

    if incremental:
        previous_cards, manifest = load_previous_cards(args.compiled)
        if manifest:
            prev_rules_hash = manifest.get("rules_hash", "")
            if prev_rules_hash != rules_hash():
                print("Rules changed since last build, forcing full rebuild...")
                previous_cards = {}
                manifest = None
                incremental = False
            else:
                print(f"Incremental mode enabled. Found {len(previous_cards)} previous cards.")
        else:
            print("No previous manifest found, doing full build...")
            incremental = False

    # -----------------------------------------------------------------------
    # 3. Prepare dirs after loading previous cards. Incremental mode still
    #    rewrites complete downstream artifacts to avoid stale concept pages.
    # -----------------------------------------------------------------------
    prepare_dirs(args.compiled, vault_wiki, args.graph_out, args.graphify_dir)

    # -----------------------------------------------------------------------
    # 4. Load articles and build cards (incrementally)
    # -----------------------------------------------------------------------
    articles = load_articles(args.db)
    if not args.no_llm_extraction:
        llm_count = 0
        stale_count = 0
        for article in articles:
            extraction, extraction_hash = load_llm_extraction(article, args.llm_extraction)
            article["llm_extraction_hash"] = extraction_hash
            if extraction:
                article["llm_extraction"] = extraction
                llm_count += 1
            elif extraction_hash:
                stale_count += 1
        if llm_count or stale_count:
            print(f"LLM extraction cache: usable={llm_count}, stale_or_invalid={stale_count}")

    cards: list[dict[str, Any]] = []
    reused = 0
    rebuilt = 0

    for article in articles:
        fav_id = str(article["favorite_id"])
        if incremental and not needs_rebuild(article, manifest) and fav_id in previous_cards:
            cards.append(previous_cards[fav_id])
            reused += 1
        else:
            cards.append(source_card(article, matches_for_article(article)))
            rebuilt += 1

    if incremental:
        print(f"Incremental: {reused} cards reused, {rebuilt} cards rebuilt")

    # -----------------------------------------------------------------------
    # 5. Write outputs (always full rebuild of downstream artifacts)
    # -----------------------------------------------------------------------
    write_source_cards(args.compiled, vault_wiki, cards)
    concept_index = write_concept_pages(args.compiled, vault_wiki, cards)
    G, communities, labels = build_graph(articles, cards)
    graph_summary = write_graph_outputs(G, communities, labels, args.graph_out, args.graphify_dir)
    write_index_pages(args.compiled, vault_wiki, cards, concept_index, graph_summary)
    write_status_note(args.vault, cards, graph_summary)

    # -----------------------------------------------------------------------
    # 6. Save manifest for next incremental run
    # -----------------------------------------------------------------------
    new_manifest = build_manifest(cards)
    (args.compiled / "incremental_manifest.json").write_text(
        json.dumps(new_manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    summary = {
        "articles": len(cards),
        "status_counts": dict(Counter(card["status"] for card in cards)),
        "extraction_counts": dict(Counter(card.get("extraction_source", "keywords") for card in cards)),
        "compiled": str(args.compiled),
        "llm_wiki": str(vault_wiki),
        "graph": str(args.graph_out / "graph.html"),
        **graph_summary,
    }
    if incremental:
        summary["incremental"] = {"reused": reused, "rebuilt": rebuilt}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
