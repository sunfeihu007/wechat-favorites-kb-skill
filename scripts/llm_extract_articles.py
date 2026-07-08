#!/usr/bin/env python3
"""LLM extraction over raw_articles: open-vocabulary tools/methods/topics per article.

Replaces the 77-rule keyword matcher as the understanding layer. Results are
cached per article by content_hash, so re-runs only process new/changed
articles. Output feeds compile_llmwiki_graphify_knowledge.py (see 设计稿.md).

Environment (OpenAI-compatible endpoint; VolcEngine Ark / GLM / etc.):
  KB_LLM_BASE_URL   e.g. https://ark.cn-beijing.volces.com/api/v3
  KB_LLM_API_KEY    your key
  KB_LLM_MODEL      e.g. doubao-seed-1-6-250615  or  glm-4.5-air

The script also reads ROOT/.env.llm when present. Existing process
environment variables take precedence over values in that file.

Usage (from skill repo root):
  python3 scripts/llm_extract_articles.py --filter "ppt 幻灯片 演示" --limit 100   # pilot
  python3 scripts/llm_extract_articles.py --all --workers 4                        # full run
  python3 scripts/llm_extract_articles.py --recent-days 14                         # nightly increment
"""

from __future__ import annotations

import argparse
import json
import os
import re
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = SCRIPT_DIR.parent if (SCRIPT_DIR.parent / "raw_articles").exists() else SCRIPT_DIR
DEFAULT_ARTICLES = ROOT / "raw_articles"
DEFAULT_OUTPUT = ROOT / "metadata" / "llm_extraction"

COMMUNITIES = [
    "知识库与图谱", "Agent 工程", "模型与多模态", "使用技巧", "PPT 与视觉表达",
    "AI 新闻与趋势", "企业级架构", "数据分析与问数", "自动化与工具链", "产品商业与案例",
]

SYSTEM_PROMPT = """你是一个知识库编译器的提取引擎。你的任务是从一篇微信公众号文章中提取结构化知识，输出严格的 JSON。

## 实体定义

- **tool（工具）**：有名字的软件、产品、开源项目、模型、协议或 Skill。例如 PPT Master、draw.io、Claude Code、GraphRAG、MCP。
- **method（方法）**：一种做事的方式或工作流，用动宾结构命名。例如"图片转可编辑 PPT"、"用 HTML 生成幻灯片"、"规格驱动的 AI 编程"。方法不是工具；"用 X 工具做 Y"的做法应归为方法，X 归为工具。
- **topic（主题）**：文章讨论的知识领域。例如"知识图谱"、"PPT 制作"、"多 Agent 协作"。
- **scenario（场景）**：这些知识适用的工作情境。例如"汇报和方案制作"、"个人知识管理"。

## 关键规则

1. **开放词表**：工具名和方法名以文章实际内容为准，不要局限于任何已知列表。新工具、小众工具、作者自制的 skill 都必须提取。
2. **规范命名**：工具名用官方写法（保留大小写），文中的变体写法放进 aliases。例如 name="PPT Master"，aliases=["pptmaster","ppt-master"]。
3. **unique_points 从严**：只有文章给出了**不同于常见做法**的东西才填——作者自制的 skill/提示词、特殊参数、组合技巧、踩坑结论、与主流方案的对比结论。泛泛的功能介绍一律留空数组。宁缺毋滥。
4. **role 区分**：文章主要讲的工具是 core；配合使用的是 secondary；一笔带过的是 mentioned。列表页/新闻速递类文章里罗列的工具都是 mentioned。
5. **数量约束**：topics≤5、tools≤10、methods≤6、scenarios≤3、key_claims≤3。超出时保留最重要的。
6. 文章若与 AI/软件/知识工作无关（如纯生活、健康、新闻类），tools 和 methods 输出空数组，只填 topics/scenarios/summary。
7. community_hint 必须从以下列表中选：知识库与图谱 / Agent 工程 / 模型与多模态 / 使用技巧 / PPT 与视觉表达 / AI 新闻与趋势 / 企业级架构 / 数据分析与问数 / 自动化与工具链 / 产品商业与案例。

## 输出格式

只输出一个 JSON 对象，不要任何其他文字。结构：

{
  "language": "zh",
  "topics": [{"name": "PPT 制作", "community_hint": "PPT 与视觉表达"}],
  "tools": [{"name": "PPT Master", "aliases": ["ppt-master"], "kind": "skill", "role": "core",
             "usage": "把 AI 生成的 PPT 图片转成可编辑的 PPTX 元素",
             "unique_points": ["作者加了自定义字体映射表解决中文字体丢失"]}],
  "methods": [{"name": "图片转可编辑 PPT", "summary": "先用图像模型生成页面视觉稿，再用工具转成 DrawingML 可编辑元素",
               "steps": ["生成页面图", "转换", "微调"], "tools_used": ["PPT Master"],
               "is_unique": false, "unique_reason": ""}],
  "scenarios": ["汇报和方案制作"],
  "key_claims": ["图片转 PPT 路线比模板生成更适合有视觉要求的汇报"],
  "summary": "介绍了用 PPT Master 把 AI 生成图片转为可编辑 PPT 的完整工作流……"
}"""

FRONTMATTER_RE = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)


def load_env_file(path: Path) -> None:
    """Load simple KEY=VALUE lines without overriding existing variables."""
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key or key in os.environ:
            continue
        if (value.startswith('"') and value.endswith('"')) or (value.startswith("'") and value.endswith("'")):
            value = value[1:-1]
        os.environ[key] = value


def parse_frontmatter(text: str) -> dict[str, str]:
    match = FRONTMATTER_RE.match(text)
    if not match:
        return {}
    fields: dict[str, str] = {}
    for line in match.group(1).splitlines():
        kv = re.match(r'^(\w+):\s*"?(.*?)"?\s*$', line)
        if kv:
            fields[kv.group(1)] = kv.group(2)
    return fields


def article_body(text: str, max_chars: int) -> str:
    body = FRONTMATTER_RE.sub("", text, count=1)
    body = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", body)  # images carry no text signal
    body = re.sub(r"\n{3,}", "\n\n", body).strip()
    if len(body) <= max_chars:
        return body
    # Keep the head plus all headings from the tail so structure survives truncation.
    head = body[:max_chars]
    tail_headings = [line for line in body[max_chars:].splitlines() if line.startswith("#")]
    if tail_headings:
        head += "\n\n[正文过长已截断，后文小标题：]\n" + "\n".join(tail_headings[:20])
    return head


def call_llm(base_url: str, api_key: str, model: str, body_text: str, timeout: int = 120) -> str:
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": body_text},
        ],
        "temperature": 0,
        "response_format": {"type": "json_object"},
    }
    request = urllib.request.Request(
        base_url.rstrip("/") + "/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = json.loads(response.read().decode("utf-8"))
    return data["choices"][0]["message"]["content"]


def parse_extraction(raw: str) -> dict[str, Any]:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"\A```(?:json)?\s*|\s*```\Z", "", text)
    result = json.loads(text)
    for key, default in [("topics", []), ("tools", []), ("methods", []), ("scenarios", []), ("key_claims", []), ("summary", "")]:
        result.setdefault(key, default)
    return result


def extract_one(md_path: Path, args: argparse.Namespace) -> tuple[str, str]:
    text = md_path.read_text(encoding="utf-8")
    meta = parse_frontmatter(text)
    fav_id = meta.get("favorite_id") or (re.search(r"fav-(\w+)", md_path.name) or [None, md_path.stem])[1]
    content_hash = meta.get("content_hash", "")
    out_path = args.output / f"fav-{fav_id}.json"

    if out_path.exists():
        try:
            cached = json.loads(out_path.read_text(encoding="utf-8"))
            if cached.get("content_hash") == content_hash and not args.force:
                return fav_id, "cached"
        except json.JSONDecodeError:
            pass

    title = meta.get("title", md_path.stem)
    prompt = f"文章标题：{title}\n\n文章正文：\n{article_body(text, args.max_chars)}"

    last_error = ""
    for attempt in range(args.retries + 1):
        try:
            raw = call_llm(args.base_url, args.api_key, args.model, prompt)
            extraction = parse_extraction(raw)
            extraction.update(
                {
                    "favorite_id": str(fav_id),
                    "content_hash": content_hash,
                    "title": title,
                    "model": args.model,
                    "extracted_at": datetime.now().isoformat(timespec="seconds"),
                    "source_file": str(md_path.relative_to(args.articles_dir.parent)),
                }
            )
            args.output.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(extraction, ensure_ascii=False, indent=2), encoding="utf-8")
            return fav_id, "ok"
        except Exception as exc:  # noqa: BLE001 - record and retry with backoff
            last_error = str(exc)[:300]
            if attempt < args.retries:
                time.sleep(2.0 * (attempt + 1))
    return fav_id, f"failed: {last_error}"


def select_articles(args: argparse.Namespace) -> list[Path]:
    cutoff = datetime.now() - timedelta(days=args.recent_days) if args.recent_days else None
    keywords = [word.lower() for word in (args.filter or "").split() if word]
    picked: list[Path] = []
    for md_path in sorted(args.articles_dir.glob("*/*.md")):
        if "assets" in md_path.parts:
            continue
        if cutoff and datetime.fromtimestamp(md_path.stat().st_mtime) < cutoff:
            continue
        if keywords:
            text = md_path.read_text(encoding="utf-8").lower()
            if not any(word in text for word in keywords):
                continue
        picked.append(md_path)
        if args.limit and len(picked) >= args.limit:
            break
    return picked


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--articles-dir", type=Path, default=DEFAULT_ARTICLES)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--all", action="store_true")
    scope.add_argument("--recent-days", type=int)
    parser.add_argument("--filter", help="Space-separated keywords; article must contain at least one (pilot mode).")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--max-chars", type=int, default=7000)
    parser.add_argument("--retries", type=int, default=2)
    parser.add_argument("--force", action="store_true", help="Re-extract even when content_hash is unchanged.")
    args = parser.parse_args()

    load_env_file(ROOT / ".env.llm")
    args.base_url = os.environ.get("KB_LLM_BASE_URL", "")
    args.api_key = os.environ.get("KB_LLM_API_KEY", "")
    args.model = os.environ.get("KB_LLM_MODEL", "")
    if not (args.base_url and args.api_key and args.model):
        print("请设置环境变量 KB_LLM_BASE_URL / KB_LLM_API_KEY / KB_LLM_MODEL")
        return 1
    if not (args.all or args.recent_days or args.limit):
        parser.error("choose a scope: --all, --recent-days N, or --limit N")

    articles = select_articles(args)
    print(f"selected {len(articles)} articles -> {args.output}")

    summary = {"ok": 0, "cached": 0, "failed": 0}
    failures: list[str] = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(extract_one, md_path, args): md_path for md_path in articles}
        for index, future in enumerate(as_completed(futures), start=1):
            fav_id, status = future.result()
            key = status.split(":")[0].strip() if status.startswith("failed") else status
            summary[key if key in summary else "failed"] += 1
            if status.startswith("failed"):
                failures.append(f"fav-{fav_id}: {status}")
            if index % 20 == 0 or index == len(articles):
                print(f"[{index}/{len(articles)}] ok={summary['ok']} cached={summary['cached']} failed={summary['failed']}")

    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "model": args.model,
        **summary,
        "failures": failures[:100],
    }
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "_run_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if summary["failed"] == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
