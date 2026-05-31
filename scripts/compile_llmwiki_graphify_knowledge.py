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


@dataclass(frozen=True)
class Rule:
    name: str
    keywords: tuple[str, ...]
    description: str
    community: int
    kind: str


COMMUNITY_LABELS = {
    0: "知识库与图谱",
    1: "Agent 工程",
    2: "模型与多模态",
    3: "使用技巧",
    4: "PPT 与视觉表达",
    5: "AI 新闻与趋势",
    6: "企业级架构",
    7: "数据分析与问数",
    8: "自动化与工具链",
    9: "产品商业与案例",
}


TOPIC_RULES = [
    Rule("LLM Wiki", ("llm wiki", "llm_wiki", "karpathy", "知识库", "第二大脑"), "把原始资料编译成可被 LLM 高效读取的个人知识系统。", 0, "topic"),
    Rule("知识图谱", ("知识图谱", "graphify", "graphrag", "ontology", "本体", "图谱"), "用实体和关系组织知识，服务发现、推理和导航。", 0, "topic"),
    Rule("RAG 与检索", ("rag", "检索", "向量", "embedding", "rerank", "召回", "chunk"), "围绕召回、排序、引用和知识库问答的检索增强生成。", 0, "topic"),
    Rule("Agent 开发", ("agent", "智能体", "tool use", "function call", "工具调用", "agent loop"), "智能体工程、工具调用、执行循环和任务编排。", 1, "topic"),
    Rule("多 Agent 协作", ("多智能体", "multi-agent", "swarm", "handoff", "orchestrator", "subagent"), "多个 Agent 的分工、交接、协作拓扑和治理。", 1, "topic"),
    Rule("MCP 与协议", ("mcp", "model context protocol", "a2a", "协议", "adapter"), "Agent 与外部工具、服务、其他 Agent 的连接协议。", 1, "topic"),
    Rule("AI Coding", ("claude code", "codex", "cursor", "copilot", "opencode", "openclaw", "coding", "代码"), "AI 辅助软件开发、规范驱动、代码生成和调试。", 1, "topic"),
    Rule("模型能力与评测", ("模型", "benchmark", "评测", "推理", "token", "上下文", "能力"), "大模型能力、成本、上下文、推理和评测。", 2, "topic"),
    Rule("多模态生成", ("多模态", "图像生成", "生图", "视频生成", "语音", "image", "sora"), "图像、视频、语音等多模态生成和应用。", 2, "topic"),
    Rule("PPT 制作", ("ppt", "powerpoint", "pptx", "slide", "slides", "幻灯片", "演示", "汇报"), "PPT、汇报、幻灯片和视觉表达工作流。", 4, "topic"),
    Rule("HTML 幻灯片", ("html", "html-ppt", "frontend-slides", "可编辑", "单文件", "浏览器"), "用 HTML/CSS/JS 生成或交付可编辑演示文稿。", 4, "topic"),
    Rule("AI 绘图与图解", ("draw.io", "mermaid", "excalidraw", "流程图", "架构图", "绘图", "图解"), "流程图、架构图、信息图和图解生成。", 4, "topic"),
    Rule("企业级架构", ("企业级", "架构", "治理", "权限", "审计", "合规", "生产环境", "私有化"), "企业环境中的平台、治理、安全和落地架构。", 6, "topic"),
    Rule("智能客服", ("客服", "客户服务", "工单", "会话", "知识库客服"), "客服 Agent、服务流程和长期记忆。", 6, "topic"),
    Rule("数据分析与问数", ("问数", "text2sql", "sql", "bi", "语义层", "指标", "数仓", "报表"), "语义层、指标体系、Text2SQL 和数据产品。", 7, "topic"),
    Rule("自动化工作流", ("自动化", "workflow", "工作流", "n8n", "zapier", "飞书", "钉钉", "企业微信"), "跨工具自动化、办公流程和 Agent 工具链。", 8, "topic"),
    Rule("产品与商业案例", ("产品", "商业", "创业", "增长", "变现", "案例", "用户"), "产品判断、商业模式、增长和落地案例。", 9, "topic"),
]


METHOD_RULES = [
    Rule("全文抓取后结构化编译", ("全文", "markdown", "知识库", "结构化", "编译", "索引"), "先保留原文，再抽取主题、方法、工具和引用。", 0, "method"),
    Rule("RAG 检索问答", ("rag", "检索", "引用", "召回", "rerank", "embedding"), "用检索结果作为上下文回答，并保留来源引用。", 0, "method"),
    Rule("知识图谱导航", ("graphify", "知识图谱", "graph", "节点", "关系", "community"), "把概念、工具、方法和文章连成可导航图谱。", 0, "method"),
    Rule("HTML 可编辑 PPT", ("html", "可编辑", "幻灯片", "frontend-slides", "html-ppt", "单文件"), "生成浏览器可打开、可修改、可交付的 HTML 幻灯片。", 4, "method"),
    Rule("图片转可编辑 PPT", ("图片", "ppt master", "drawingml", "可编辑", "pptx", "powerpoint"), "把 AI 生成图片或截图转成可编辑 PowerPoint 元素。", 4, "method"),
    Rule("AI 生成流程图/架构图", ("draw.io", "mermaid", "excalidraw", "流程图", "架构图", "xml"), "让 AI 生成可编辑图形，再用专业画图工具微调。", 4, "method"),
    Rule("Agent 工具调用", ("tool use", "function call", "工具调用", "mcp", "skills", "插件"), "把外部能力封装成工具，让 Agent 可执行任务。", 1, "method"),
    Rule("多 Agent 分工协作", ("多智能体", "swarm", "handoff", "orchestrator", "subagent", "协作"), "通过调度、专家接力和交接包处理长任务。", 1, "method"),
    Rule("AI Coding 规范驱动", ("codex", "claude code", "spec", "openspec", "测试", "重构", "代码"), "用规格、测试、增量修改和审查约束 AI 编程。", 1, "method"),
    Rule("企业级 Agent 治理", ("企业级", "权限", "审计", "治理", "安全", "合规", "可观测"), "让 Agent 平台具备权限、安全、审计和生产运维能力。", 6, "method"),
    Rule("语义层问数", ("语义层", "问数", "text2sql", "指标", "数仓", "bi"), "把数据模型和业务指标组织成可问答的语义层。", 7, "method"),
    Rule("长文档阅读与转写", ("notebooklm", "长文档", "pdf", "阅读", "总结", "播客"), "用 AI 阅读、提炼和重组长文档资料。", 0, "method"),
    Rule("Prompt 与上下文工程", ("prompt", "提示词", "context engineering", "上下文", "规则"), "通过提示词、上下文、规则文件提升输出稳定性。", 3, "method"),
    Rule("本地/私有化部署", ("本地", "私有化", "部署", "离线", "docker", "内网"), "在本地或企业内网部署模型、工具和知识库。", 6, "method"),
]


SCENARIO_RULES = [
    Rule("汇报和方案制作", ("ppt", "汇报", "方案", "演示", "幻灯片", "路演"), "面向汇报、售前、方案和演示材料。", 4, "scenario"),
    Rule("个人知识管理", ("obsidian", "知识库", "llm wiki", "第二大脑", "笔记"), "个人长期知识沉淀、复盘和检索。", 0, "scenario"),
    Rule("企业平台建设", ("企业级", "平台", "治理", "权限", "审计", "生产"), "企业大模型平台、Agent 平台和治理体系。", 6, "scenario"),
    Rule("AI 编程", ("codex", "claude code", "cursor", "代码", "编程", "开发"), "用 AI 辅助研发、测试、重构和交付。", 1, "scenario"),
    Rule("数据分析和问数", ("问数", "数据分析", "bi", "sql", "指标", "报表"), "自然语言查数、报表、指标和分析。", 7, "scenario"),
    Rule("内容创作", ("写作", "文章", "视频", "生图", "海报", "内容"), "写作、图片、视频和社媒内容生产。", 2, "scenario"),
    Rule("自动化办公", ("自动化", "飞书", "钉钉", "企业微信", "workflow", "表格"), "日常办公、消息、表格、会议和流程自动化。", 8, "scenario"),
    Rule("产品商业判断", ("产品", "商业", "创业", "增长", "用户", "市场"), "产品分析、商业判断和市场案例。", 9, "scenario"),
    Rule("模型选型和趋势跟踪", ("模型", "评测", "benchmark", "发布", "更新", "趋势"), "跟踪模型、工具、行业趋势和选型。", 5, "scenario"),
]


QUESTION_RULES = [
    Rule("用画图或生成图片制作 PPT 有哪些方法？", ("画图", "生图", "图片", "ppt", "流程图", "架构图", "draw.io", "mermaid"), "汇总图片、图解、流程图到 PPT 的方法。", 4, "question"),
    Rule("基于 HTML 的可编辑 PPT 有哪些方案？", ("html", "可编辑", "ppt", "幻灯片", "frontend-slides", "html-ppt"), "查找 HTML 幻灯片和可编辑演示方案。", 4, "question"),
    Rule("企业级 Agent 平台需要哪些架构能力？", ("企业级", "agent", "平台", "治理", "权限", "审计"), "整理企业 Agent 平台建设能力清单。", 6, "question"),
    Rule("个人知识库如何让 Agent 高效检索？", ("知识库", "agent", "检索", "llm wiki", "obsidian", "rag"), "整理个人知识库和 Agent 检索协同方式。", 0, "question"),
    Rule("多 Agent 协作有哪些模式？", ("多智能体", "multi-agent", "handoff", "swarm", "orchestrator"), "整理多 Agent 协作、交接和失败模式。", 1, "question"),
    Rule("AI Coding 工作流怎么落地？", ("codex", "claude code", "cursor", "代码", "spec", "测试"), "整理 AI 编程工具、规范和实践。", 1, "question"),
    Rule("RAG、知识图谱和 LLM Wiki 怎么选？", ("rag", "知识图谱", "llm wiki", "graphify", "graphrag"), "比较几类知识库技术路线。", 0, "question"),
    Rule("语义层和问数系统如何建设？", ("问数", "语义层", "text2sql", "指标", "数仓"), "整理自然语言问数和数据底座建设方法。", 7, "question"),
]


TOOL_RULES = [
    Rule("Claude Code", ("claude code",), "AI 编程和自动化执行工具。", 1, "tool"),
    Rule("Codex", ("codex",), "OpenAI 编程代理和代码执行工具。", 1, "tool"),
    Rule("OpenClaw", ("openclaw",), "本地 Agent/多渠道工具。", 1, "tool"),
    Rule("Hermes", ("hermes",), "本地 Agent/自动化调度工具。", 1, "tool"),
    Rule("Obsidian", ("obsidian",), "本地 Markdown 知识库。", 0, "tool"),
    Rule("LLM Wiki", ("llm wiki", "llm_wiki"), "面向 LLM 的 Wiki 式知识库思想和工具。", 0, "tool"),
    Rule("Graphify", ("graphify",), "知识图谱生成和可视化工具。", 0, "tool"),
    Rule("NotebookLM", ("notebooklm",), "长文档阅读和资料重组工具。", 0, "tool"),
    Rule("PPT Master", ("ppt master", "ppt-master"), "把 AI PPT 图片转成可编辑 PPT 的工具。", 4, "tool"),
    Rule("frontend-slides-editable", ("frontend-slides-editable",), "可编辑 HTML 幻灯片 Skill/项目。", 4, "tool"),
    Rule("frontend-slides", ("frontend-slides",), "HTML 幻灯片生成 Skill。", 4, "tool"),
    Rule("draw.io", ("draw.io", "drawio"), "可编辑流程图和架构图工具。", 4, "tool"),
    Rule("Mermaid", ("mermaid",), "文本生成流程图和图表工具。", 4, "tool"),
    Rule("Excalidraw", ("excalidraw",), "手绘风图解工具。", 4, "tool"),
    Rule("MCP", ("mcp", "model context protocol"), "模型上下文协议。", 1, "tool"),
    Rule("A2A", ("a2a", "agent2agent"), "Agent 间通信协议。", 1, "tool"),
    Rule("LangGraph", ("langgraph",), "Agent 工作流编排框架。", 1, "tool"),
    Rule("LlamaIndex", ("llamaindex", "llama index"), "知识库和 RAG 框架。", 0, "tool"),
    Rule("Qdrant", ("qdrant",), "向量数据库。", 0, "tool"),
    Rule("Milvus", ("milvus",), "向量数据库。", 0, "tool"),
    Rule("Dify", ("dify",), "LLM 应用开发平台。", 1, "tool"),
    Rule("Coze", ("coze", "扣子"), "智能体和应用搭建平台。", 1, "tool"),
    Rule("Gemini", ("gemini",), "Google 大模型。", 2, "tool"),
    Rule("DeepSeek", ("deepseek",), "大模型和 AI 编程相关工具。", 2, "tool"),
    Rule("Qwen", ("qwen", "通义千问", "千问"), "阿里通义千问模型。", 2, "tool"),
    Rule("Kimi", ("kimi",), "月之暗面模型和长上下文工具。", 2, "tool"),
    Rule("豆包", ("豆包",), "字节 AI 助手和模型。", 2, "tool"),
    Rule("OpenAI", ("openai", "gpt"), "OpenAI 模型和工具。", 2, "tool"),
    Rule("Anthropic", ("anthropic", "claude"), "Anthropic Claude 模型和工具。", 2, "tool"),
]


ALL_RULES = TOPIC_RULES + METHOD_RULES + SCENARIO_RULES + QUESTION_RULES + TOOL_RULES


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
    rows = conn.execute(
        """
        select favorite_id, title, path, created, collected_at, published_at, author,
               publisher, publisher_id, raw_source_id, source_url, category,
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


def score_rule(text: str, rule: Rule) -> tuple[int, list[str]]:
    lower = text.lower()
    hits = [kw for kw in rule.keywords if kw.lower() in lower]
    return len(hits), hits


def matches_for_article(article: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    text = article["text"]
    matched: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rule in ALL_RULES:
        score, hits = score_rule(text, rule)
        min_score = 1
        if rule.kind in {"question", "scenario"}:
            min_score = 2
        if score < min_score:
            continue
        matched[rule.kind].append({"name": rule.name, "score": score, "hits": hits, "community": rule.community, "description": rule.description})
    for kind in matched:
        matched[kind].sort(key=lambda item: (-item["score"], item["name"]))
        limit = {"topic": 4, "method": 4, "tool": 6, "scenario": 3, "question": 3}.get(kind, 4)
        matched[kind] = matched[kind][:limit]
    return matched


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
            all_hits.extend(item["hits"])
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
            if count < 3:
                continue
            add_edge(G, node_id(kind, left), node_id(kind, right), "co_occurs_with", "INFERRED", min(3.0, 0.4 + math.log(count + 1)), "")

    communities: dict[int, list[str]] = defaultdict(list)
    for nid, data in G.nodes(data=True):
        communities[int(data.get("community", 0))].append(nid)
    return G, dict(communities), COMMUNITY_LABELS.copy()


def category_to_community(category: str) -> int:
    mapping = {
        "知识库、知识图谱类": 0,
        "Agent 开发应用类": 1,
        "模型类": 2,
        "使用技巧分享类": 3,
        "PPT 制作": 4,
        "AI 新闻": 5,
        "企业级架构": 6,
        "数据分析、问数类": 7,
        "自动化、工具链类": 8,
        "产品商业、案例类": 9,
    }
    return mapping.get(category, 3)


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
    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "articles": len(cards),
        "status_counts": dict(status_counts),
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
    lines = [
        "# 微信收藏 LLM Wiki 编译层",
        "",
        f"- 生成时间：{report['generated_at']}",
        f"- 活动文章：{len(cards)}",
        f"- 成功全文：{status_counts.get('success', 0)}",
        f"- 摘要可用：{status_counts.get('partial', 0)}",
        f"- Graphify 节点：{graph_summary['nodes']}",
        f"- Graphify 边：{graph_summary['edges']}",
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
    summary = {"nodes": G.number_of_nodes(), "edges": G.number_of_edges(), "communities": len(communities)}
    report = [
        "# Graph Report - 微信收藏 LLM Wiki 编译层",
        "",
        "## Summary",
        f"- {summary['nodes']} nodes · {summary['edges']} edges · {summary['communities']} communities",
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
    lines = [
        "# LLM Wiki / Graphify 编译结果",
        "",
        f"- 更新时间：{datetime.now().isoformat(timespec='seconds')}",
        f"- 活动文章：{len(cards)}",
        f"- 成功全文：{status_counts.get('success', 0)}",
        f"- 摘要可用：{status_counts.get('partial', 0)}",
        f"- 图谱节点：{graph_summary['nodes']}",
        f"- 图谱边：{graph_summary['edges']}",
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
    args = parser.parse_args()

    vault_wiki = args.vault / "LLM Wiki"
    prepare_dirs(args.compiled, vault_wiki, args.graph_out, args.graphify_dir)
    articles = load_articles(args.db)
    cards = [source_card(article, matches_for_article(article)) for article in articles]
    write_source_cards(args.compiled, vault_wiki, cards)
    concept_index = write_concept_pages(args.compiled, vault_wiki, cards)
    G, communities, labels = build_graph(articles, cards)
    graph_summary = write_graph_outputs(G, communities, labels, args.graph_out, args.graphify_dir)
    write_index_pages(args.compiled, vault_wiki, cards, concept_index, graph_summary)
    write_status_note(args.vault, cards, graph_summary)
    summary = {
        "articles": len(cards),
        "status_counts": dict(Counter(card["status"] for card in cards)),
        "compiled": str(args.compiled),
        "llm_wiki": str(vault_wiki),
        "graph": str(args.graph_out / "graph.html"),
        **graph_summary,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
