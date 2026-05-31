#!/usr/bin/env python3
"""Create refined answer pages from LLM Wiki question cards."""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_COMPILED = ROOT / "compiled"
DEFAULT_VAULT = ROOT / "obsidian"


BLUEPRINTS: dict[str, dict[str, Any]] = {
    "用画图或生成图片制作 PPT 有哪些方法？": {
        "answer": "可以分成四条路线：用 draw.io/Mermaid/Excalidraw 生成可编辑图解；用 GPT Image/Gemini 这类图像模型生成页面视觉稿；用 PPT Master 或类似工具把图片/PDF 转成可编辑 PPT；用 Claude Code/Codex 配合 Skill 把内容、版式和后期修改串成工作流。",
        "decision": [
            "需要流程图、架构图、系统图，优先走 draw.io 或 Mermaid，产物可继续编辑。",
            "需要视觉冲击力和海报式页面，优先用图像模型生成页面，再转成可编辑格式或人工重排。",
            "已经有图片、PDF、截图，优先尝试图片/PDF 转 PPT 或矢量重建工具。",
            "要做长期可复用的汇报流程，优先沉淀成 Skill 和提示词模板。",
        ],
        "methods": [
            ("AI 生成流程图/架构图", "让 AI 输出 draw.io XML、Mermaid 或 Excalidraw，再在专业画图工具里微调。适合流程、架构、泳道图。"),
            ("图片转可编辑 PPT", "先用 AI 生成图片或拿到截图/PDF，再转成 DrawingML、PPTX 或矢量对象。适合已有视觉稿的二次编辑。"),
            ("HTML 可编辑 PPT", "把演示做成 HTML 页面，浏览器里编辑、保存、导出。适合交互演示和单文件交付。"),
            ("Prompt 与上下文工程", "把风格、版式、页数、参考图和改动要求写成稳定提示词，降低重复返工。"),
        ],
        "query": "画图 生成图片 PPT draw.io PPT Master 可编辑",
    },
    "基于 HTML 的可编辑 PPT 有哪些方案？": {
        "answer": "主要有三类：HTML-PPT-Skill / frontend-slides 这类 Skill 直接生成 HTML 幻灯片；Oh My PPT 这类本地工具提供拖拽编辑和模板；PPT Master 这类工具把图片或页面转成真正可编辑的 PPTX。选择时看交付格式、是否需要浏览器内编辑、团队是否必须拿到 PowerPoint 文件。",
        "decision": [
            "只要演示和分享，HTML 单文件最轻，发出去即可打开。",
            "需要浏览器里继续改字、挪图、换样式，优先选可编辑 HTML 分支或 Oh My PPT。",
            "客户或团队要求 .pptx，优先选 PPT Master 或 HTML/PDF 转 PPTX 路线。",
            "复杂企业模板和品牌规范较多，先把模板沉淀成 Skill，再做批量生成。",
        ],
        "methods": [
            ("HTML 可编辑 PPT", "生成一个包含编辑器的 HTML 演示文件，适合 AI 生成后人工精修。"),
            ("图片转可编辑 PPT", "把 AI 生成图片、PDF 或截图转换为可改动的 PowerPoint 元素。"),
            ("AI Coding 规范驱动", "用 Claude Code/Codex 管理 HTML、CSS、组件和导出逻辑，适合长期维护。"),
            ("Prompt 与上下文工程", "用风格约束、页结构和参考样式控制输出稳定性。"),
        ],
        "query": "HTML 可编辑 PPT frontend-slides html-ppt-skill Oh My PPT",
    },
    "企业级 Agent 平台需要哪些架构能力？": {
        "answer": "企业级 Agent 平台要覆盖模型接入、工具协议、权限治理、审计观测、知识库检索、任务编排、评估反馈和部署运维。只有 Demo 能跑还不够，生产环境要能控权限、查日志、回放任务、评估效果，并支持私有化或内网场景。",
        "decision": [
            "先定义业务场景和边界，再决定是单 Agent、工作流 Agent 还是多 Agent。",
            "工具调用层优先标准化，MCP/A2A/内部 API 都要有权限和审计。",
            "知识库层要能追溯来源，回答必须保留引用。",
            "上线前补齐评估、回滚、告警、人工接管和成本控制。",
        ],
        "methods": [
            ("企业级 Agent 治理", "围绕权限、安全、审计、合规、可观测和运维设计平台能力。"),
            ("Agent 工具调用", "把业务系统、知识库、办公系统封装成可控工具。"),
            ("多 Agent 分工协作", "长任务用调度、专家分工和交接包减少失控。"),
            ("RAG 检索问答", "让 Agent 在回答和执行前检索企业知识，并保留来源。"),
        ],
        "query": "企业级 Agent 平台 治理 权限 审计 MCP",
    },
    "个人知识库如何让 Agent 高效检索？": {
        "answer": "关键是把原始材料、结构化摘要、检索索引和引用来源分层。Agent 不应直接扫几千篇原文；它先查索引，再读来源卡片和精炼页，最后打开原文核对证据。这样能兼顾速度、可解释性和长期维护。",
        "decision": [
            "原文保留在 Raw 层，任何摘要和标签都能追溯到原文。",
            "每篇文章生成 Source Card，包含主题、方法、工具、场景和证据片段。",
            "高频问题生成精炼页，Agent 优先读精炼页，再补查来源。",
            "新增收藏走增量抓取、增量索引、增量编译，避免全量重跑。",
        ],
        "methods": [
            ("全文抓取后结构化编译", "从原文提取 Source Card，再聚合成主题和问题页。"),
            ("RAG 检索问答", "Agent 根据问题检索相关文章和来源卡片。"),
            ("知识图谱导航", "用主题、方法、工具、场景之间的关系发现关联。"),
            ("Prompt 与上下文工程", "给 Agent 固定查询流程和引用规范。"),
        ],
        "query": "个人知识库 Agent 检索 Obsidian LLM Wiki Graphify",
    },
    "RAG、知识图谱和 LLM Wiki 怎么选？": {
        "answer": "RAG 适合回答具体问题，知识图谱适合看概念关系和发现连接，LLM Wiki 适合把大量材料沉淀成长期可读、可检索、可引用的知识工作台。实际使用中三者可以组合：RAG 负责找证据，图谱负责组织关系，Wiki 负责形成稳定入口。",
        "decision": [
            "问题明确、需要快速引用资料，优先 RAG。",
            "要看主题、工具、方法之间的关系，使用知识图谱。",
            "要长期维护个人或团队知识库，建立 LLM Wiki 层。",
            "资料持续新增时，先保证 Raw 和 Source Card 可追溯，再做图谱和 Wiki 精炼。",
        ],
        "methods": [
            ("RAG 检索问答", "面向问题召回来源材料，适合快速问答。"),
            ("知识图谱导航", "把概念和关系显式化，适合探索和发现。"),
            ("全文抓取后结构化编译", "把文章变成可复用的来源卡片和概念页。"),
            ("Prompt 与上下文工程", "规定 Agent 先查索引、再读精炼页、最后引用来源。"),
        ],
        "query": "RAG 知识图谱 LLM Wiki Graphify 怎么选",
    },
    "AI Coding 工作流怎么落地？": {
        "answer": "落地 AI Coding 要把需求、规格、测试、实现、审查和知识沉淀串起来。适合从小模块开始，用 Codex/Claude Code 读取仓库上下文，先生成计划和测试，再做小步修改，最后把经验写回规则或 Skill。",
        "decision": [
            "新功能先写规格和验收点，再让 Agent 改代码。",
            "复杂任务拆成小步，每步都跑测试或最小验证。",
            "团队场景要固定 AGENTS/规则文件、分支策略、审查模板。",
            "重复流程沉淀成 Skill、脚本或工作流，减少口头提示。",
        ],
        "methods": [
            ("AI Coding 规范驱动", "用规格、测试和审查约束 AI 编程。"),
            ("Prompt 与上下文工程", "给 Agent 明确上下文、边界和输出要求。"),
            ("Agent 工具调用", "让 Agent 调用测试、搜索、文档和部署工具。"),
            ("企业级 Agent 治理", "团队使用时补齐权限、日志、审计和成本控制。"),
        ],
        "query": "AI Coding Codex Claude Code 工作流 规范 测试",
    },
    "多 Agent 协作有哪些模式？": {
        "answer": "常见模式包括中心调度、专家接力、Agent-as-Tool、去中心协作和交接包。简单任务用单 Agent 或中心调度，长任务用专家接力，能力边界清晰时把专家 Agent 封装成工具，复杂协作必须设计交接边界和责任归属。",
        "decision": [
            "流程固定，选中心调度。",
            "任务阶段差异大，选专家接力。",
            "某个能力可独立复用，把专家 Agent 封成工具。",
            "去中心协作要谨慎使用，先补齐冲突处理和人工接管。",
        ],
        "methods": [
            ("多 Agent 分工协作", "通过调度、专家接力和交接包处理长任务。"),
            ("Agent 工具调用", "把专家 Agent 包装成可调用能力。"),
            ("企业级 Agent 治理", "用权限、日志、评估和人工接管降低风险。"),
            ("Prompt 与上下文工程", "明确角色、边界、交接格式和失败处理。"),
        ],
        "query": "多 Agent 协作 orchestrator handoff swarm Agent-as-Tool",
    },
    "语义层和问数系统如何建设？": {
        "answer": "问数系统要先建设可复用的数据底座和语义层，再接入 Text2SQL、指标解释、权限控制和结果校验。重点在于让模型进入受控语义层，理解指标、维度、口径和可查询范围，再生成可校验 SQL。",
        "decision": [
            "先整理数据模型、指标口径和维度层级。",
            "语义层要绑定权限、口径解释和可查询字段。",
            "Text2SQL 结果必须有校验、解释和可追溯 SQL。",
            "高频问题沉淀为问数模板，降低重复推理成本。",
        ],
        "methods": [
            ("语义层问数", "把数据模型和业务指标组织成可问答的语义层。"),
            ("RAG 检索问答", "检索指标定义、口径说明和业务文档。"),
            ("企业级 Agent 治理", "控制数据权限、审计查询和生产风险。"),
            ("Prompt 与上下文工程", "约束 SQL 生成、解释和校验流程。"),
        ],
        "query": "语义层 问数 Text2SQL 指标 数仓",
    },
}


def clean(value: Any, max_len: int | None = None) -> str:
    text = "" if value is None else str(value)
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


def markdown_file_link(path: Path, label: str) -> str:
    destination = str(path)
    if re.search(r"[\s()]", destination):
        destination = f"<{destination}>"
    return f"[{label}]({destination})"


def clean_evidence(value: Any, max_len: int = 180) -> str:
    text = "" if value is None else str(value)
    text = re.sub(r"!\[[^\]]*\]\([^)]*(?:\)|$)", " ", text)
    text = re.sub(r"!\[[^\]]*(?:\]|$)", " ", text)
    text = re.sub(r"\[([^\]]+)\]\((?:https?://|file:)[^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"\S*(?:mmbiz|qpic|wx_fmt|from=appmsg|_mmbiz_)\S*", " ", text)
    if re.search(r"不是.{0,80}而是", text):
        return ""
    return clean(text, max_len)


def load_question_cards(compiled: Path) -> dict[str, dict[str, Any]]:
    cards: dict[str, dict[str, Any]] = {}
    for path in (compiled / "questions").glob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        cards[data["name"]] = data
    return cards


def keyword_score(source: dict[str, Any], blueprint: dict[str, Any], extra: str = "") -> int:
    text = " ".join([source.get("title", ""), source.get("evidence", ""), extra]).lower()
    words = set(re.findall(r"[a-zA-Z][a-zA-Z0-9_.+-]*|[\u4e00-\u9fff]{2,}", blueprint.get("query", "").lower()))
    score = 0
    for word in words:
        if word and word in text:
            score += 10 + min(10, len(word))
    if source.get("status") == "success":
        score += 8
    score += min(8, len(clean(source.get("evidence"))) // 60)
    return score


def rank_sources(question: dict[str, Any], blueprint: dict[str, Any], limit: int = 12) -> list[dict[str, Any]]:
    sources = question.get("sources", [])
    ranked = sorted(
        sources,
        key=lambda source: (keyword_score(source, blueprint), source.get("favorite_id", "")),
        reverse=True,
    )
    return ranked[:limit]


def source_line(source: dict[str, Any]) -> list[str]:
    local = ROOT / source["local_path"]
    source_url = source.get("source_url", "")
    original = f"[打开]({source_url})" if source_url else "无"
    lines = [
        f"- {markdown_file_link(local, source['title'])}",
        f"  - 收藏 ID：`{source['favorite_id']}`；状态：{source.get('status', '')}；原文：{original}",
    ]
    evidence = clean_evidence(source.get("evidence"), 180)
    if evidence:
        lines.append(f"  - 依据：{evidence}")
    return lines


def top_list(items: list[list[Any]], limit: int = 8) -> list[str]:
    return [f"{name}（{count}）" for name, count in items[:limit]]


def refined_payload(question: dict[str, Any], blueprint: dict[str, Any]) -> dict[str, Any]:
    sources = []
    for source in rank_sources(question, blueprint, 14):
        item = dict(source)
        item["evidence"] = clean_evidence(source.get("evidence"), 320)
        sources.append(item)
    return {
        "name": question["name"],
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "source_count": question.get("count", 0),
        "answer": blueprint["answer"],
        "decision": blueprint["decision"],
        "methods": blueprint["methods"],
        "top_tools": question.get("top_tools", [])[:12],
        "top_methods": question.get("top_methods", [])[:12],
        "top_topics": question.get("top_topics", [])[:12],
        "top_scenarios": question.get("top_scenarios", [])[:12],
        "sources": sources,
        "agent_query": blueprint.get("query", question["name"]),
    }


def write_refined_page(out_dir: Path, payload: dict[str, Any]) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{safe_name(payload['name'])}.md"
    lines = [
        "---",
        "type: refined-answer",
        f"title: {yaml_str(payload['name'])}",
        f"source_count: {payload['source_count']}",
        f"generated_at: {yaml_str(payload['generated_at'])}",
        "---",
        "",
        f"# {payload['name']}",
        "",
        "## 结论",
        "",
        payload["answer"],
        "",
        "## 方法地图",
        "",
    ]
    for name, desc in payload["methods"]:
        lines.append(f"### {name}")
        lines.append(desc)
        lines.append("")
    lines += ["## 选型建议", ""]
    for item in payload["decision"]:
        lines.append(f"- {item}")
    lines += ["", "## 高频信号", ""]
    if payload["top_methods"]:
        lines.append(f"- 方法：{'、'.join(top_list(payload['top_methods']))}")
    if payload["top_tools"]:
        lines.append(f"- 工具：{'、'.join(top_list(payload['top_tools']))}")
    if payload["top_topics"]:
        lines.append(f"- 主题：{'、'.join(top_list(payload['top_topics']))}")
    if payload["top_scenarios"]:
        lines.append(f"- 场景：{'、'.join(top_list(payload['top_scenarios']))}")
    lines += [
        "",
        "## 代表来源",
        "",
    ]
    for source in payload["sources"][:10]:
        lines.extend(source_line(source))
    lines += [
        "",
        "## 给 Agent 的提示词",
        "",
        "```text",
        f"在 {ROOT} 中，先运行：python3 scripts/search_fulltext_kb.py \"{payload['agent_query']}\" --limit 10",
        "然后只基于搜索结果和本页代表来源，总结可执行方法，并列出收藏 ID、本地文件和原文链接。",
        "```",
        "",
        "## 相关页面",
        "",
        f"- 原问题页：{wikilink(Path('LLM Wiki/Questions') / safe_name(payload['name']), payload['name'])}",
        "- 精炼答案索引：[[LLM Wiki/Refined Answers/Index|Refined Answers Index]]",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def write_refined_json(out_dir: Path, payload: dict[str, Any]) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{safe_name(payload['name'])}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def write_index(vault_refined: Path, compiled_refined: Path, payloads: list[dict[str, Any]]) -> None:
    lines = [
        "# Refined Answers Index",
        "",
        f"- 生成时间：{datetime.now().isoformat(timespec='seconds')}",
        f"- 精炼问题：{len(payloads)}",
        f"- JSON 目录：`{compiled_refined}`",
        "",
        "## 问题入口",
        "",
    ]
    for payload in sorted(payloads, key=lambda item: -int(item.get("source_count", 0))):
        lines.append(f"- {wikilink(Path('LLM Wiki/Refined Answers') / safe_name(payload['name']), payload['name'])}：{payload['source_count']} 篇候选来源")
    lines += [
        "",
        "## 使用方法",
        "",
        "先读精炼答案页，确认方法路线；需要证据时打开代表来源；要扩展检索时复制页面里的 Agent 提示词。",
    ]
    (vault_refined / "Index.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (compiled_refined / "index.json").write_text(
        json.dumps(
            {
                "generated_at": datetime.now().isoformat(timespec="seconds"),
                "answers": [{"name": p["name"], "source_count": p["source_count"]} for p in payloads],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def update_llmwiki_index(vault: Path, payloads: list[dict[str, Any]]) -> None:
    index_path = vault / "LLM Wiki" / "Index.md"
    if not index_path.exists():
        return
    text = index_path.read_text(encoding="utf-8")
    block = ["", "## 精炼答案", ""]
    for payload in sorted(payloads, key=lambda item: -int(item.get("source_count", 0))):
        block.append(f"- {wikilink(Path('LLM Wiki/Refined Answers') / safe_name(payload['name']), payload['name'])}：{payload['source_count']} 篇候选来源")
    block.append("")
    if "## 精炼答案" in text:
        text = re.sub(r"\n## 精炼答案\n.*?(?=\n## |\Z)", "\n" + "\n".join(block).strip() + "\n", text, flags=re.S)
    else:
        marker = "\n## 高频主题\n"
        if marker in text:
            text = text.replace(marker, "\n".join(block) + marker)
        else:
            text += "\n" + "\n".join(block)
    index_path.write_text(text, encoding="utf-8")


def update_status_note(vault: Path, payloads: list[dict[str, Any]]) -> None:
    path = vault / "11 精炼答案说明.md"
    lines = [
        "# 精炼答案说明",
        "",
        f"- 更新时间：{datetime.now().isoformat(timespec='seconds')}",
        f"- 精炼问题数：{len(payloads)}",
        "- 入口：[[LLM Wiki/Refined Answers/Index|Refined Answers Index]]",
        "",
        "## 已精炼问题",
        "",
    ]
    for payload in sorted(payloads, key=lambda item: -int(item.get("source_count", 0))):
        lines.append(f"- {wikilink(Path('LLM Wiki/Refined Answers') / safe_name(payload['name']), payload['name'])}：{payload['source_count']} 篇候选来源")
    lines += [
        "",
        "## 说明",
        "",
        "精炼页基于已有来源卡片、问题页聚合信息和代表来源生成，用于日常阅读和 Agent 检索入口。每个结论都保留代表来源链接，后续可以继续做人工修订。",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiled", type=Path, default=DEFAULT_COMPILED)
    parser.add_argument("--vault", type=Path, default=DEFAULT_VAULT)
    args = parser.parse_args()

    questions = load_question_cards(args.compiled)
    compiled_refined = args.compiled / "refined_answers"
    vault_refined = args.vault / "LLM Wiki" / "Refined Answers"
    if compiled_refined.exists():
        for path in compiled_refined.glob("*"):
            if path.is_file():
                path.unlink()
    if vault_refined.exists():
        for path in vault_refined.glob("*.md"):
            path.unlink()
    compiled_refined.mkdir(parents=True, exist_ok=True)
    vault_refined.mkdir(parents=True, exist_ok=True)

    payloads: list[dict[str, Any]] = []
    for name, blueprint in BLUEPRINTS.items():
        question = questions.get(name)
        if not question:
            continue
        payload = refined_payload(question, blueprint)
        write_refined_json(compiled_refined, payload)
        write_refined_page(vault_refined, payload)
        payloads.append(payload)

    write_index(vault_refined, compiled_refined, payloads)
    update_llmwiki_index(args.vault, payloads)
    update_status_note(args.vault, payloads)
    print(json.dumps({"refined_answers": len(payloads), "vault": str(vault_refined), "compiled": str(compiled_refined)}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
