#!/usr/bin/env python3
"""Build a small Markdown knowledge index from wx-favorites-report data.json."""

from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any


def clean_text(value: Any, max_len: int | None = None) -> str:
    text = "" if value is None else str(value)
    text = re.sub(r"\s+", " ", text).strip()
    if max_len and len(text) > max_len:
        return text[: max_len - 1].rstrip() + "..."
    return text


def safe_name(value: str) -> str:
    name = clean_text(value) or "未分类"
    name = re.sub(r'[\\/:*?"<>|]+', "_", name)
    return name[:80].strip(" .") or "未分类"


def md_link(title: str, url: str) -> str:
    title = clean_text(title) or "未命名"
    url = clean_text(url)
    if url.startswith(("http://", "https://")):
        return f"[{title}]({url})"
    return title


def load_data(path: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, dict):
        return data.get("items", []), data.get("stats", {})
    if isinstance(data, list):
        return data, {}
    raise ValueError(f"Unsupported data shape in {path}")


def item_time(item: dict[str, Any]) -> str:
    ts = clean_text(item.get("timestamp"))
    return ts[:10] if ts else "未知日期"


def item_title(item: dict[str, Any]) -> str:
    return clean_text(item.get("title") or item.get("desc") or item.get("search_key"), 120) or "未命名收藏"


def render_item(item: dict[str, Any]) -> str:
    title = md_link(item_title(item), clean_text(item.get("link")))
    typ = clean_text(item.get("type_name")) or "其他"
    source = clean_text(item.get("source")) or "未知来源"
    desc = clean_text(item.get("desc"), 220)
    tags = item.get("tags") or []
    tag_text = " ".join(f"#{clean_text(t)}" for t in tags if clean_text(t))

    line = f"- {item_time(item)} | {typ} | {title} | 来源: {source}"
    if tag_text:
        line += f" | {tag_text}"
    if desc and desc != item_title(item):
        line += f"\n  - 摘要: {desc}"
    return line


def write_overview(out_dir: Path, items: list[dict[str, Any]], stats: dict[str, Any]) -> None:
    lines = [
        "# 微信收藏总览",
        "",
        f"- 生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M')}",
        f"- 收藏总数: {stats.get('total', len(items))}",
        f"- 时间范围: {stats.get('first_date', '未知')} ~ {stats.get('last_date', '未知')}",
        f"- 日均收藏: {stats.get('daily_avg', '未知')}",
        f"- 最忙日期: {stats.get('busiest_day', '未知')} ({stats.get('busiest_count', 0)} 条)",
        "",
        "## 类型分布",
        "",
    ]

    for row in stats.get("type_dist", []):
        lines.append(f"- {row.get('name', '其他')}: {row.get('value', 0)}")

    lines.extend(["", "## 来源 Top 20", ""])
    for row in stats.get("source_top", [])[:20]:
        lines.append(f"- {row.get('name', '未知来源')}: {row.get('value', 0)}")

    lines.extend(["", "## 入口", "", "- [全部收藏](all-favorites.md)", "- [标签索引](tags.md)", "- [按类型](by-type/)"])
    (out_dir / "00-overview.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_all(out_dir: Path, items: list[dict[str, Any]]) -> None:
    sorted_items = sorted(items, key=lambda it: clean_text(it.get("timestamp")), reverse=True)
    lines = ["# 全部微信收藏", ""]
    lines.extend(render_item(item) for item in sorted_items)
    (out_dir / "all-favorites.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_by_type(out_dir: Path, items: list[dict[str, Any]]) -> None:
    type_dir = out_dir / "by-type"
    type_dir.mkdir(parents=True, exist_ok=True)
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in items:
        groups[clean_text(item.get("type_name")) or "其他"].append(item)

    index_lines = ["# 按类型", ""]
    for typ, group in sorted(groups.items(), key=lambda pair: (-len(pair[1]), pair[0])):
        filename = f"{safe_name(typ)}.md"
        index_lines.append(f"- [{typ}](by-type/{filename}) ({len(group)})")
        lines = [f"# {typ}", ""]
        lines.extend(render_item(item) for item in sorted(group, key=lambda it: clean_text(it.get("timestamp")), reverse=True))
        (type_dir / filename).write_text("\n".join(lines) + "\n", encoding="utf-8")

    (out_dir / "by-type.md").write_text("\n".join(index_lines) + "\n", encoding="utf-8")


def write_tags(out_dir: Path, items: list[dict[str, Any]]) -> None:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in items:
        for tag in item.get("tags") or []:
            tag = clean_text(tag)
            if tag:
                groups[tag].append(item)

    lines = ["# 标签索引", ""]
    if not groups:
        lines.append("当前数据没有解析到标签。")
    for tag, group in sorted(groups.items(), key=lambda pair: (-len(pair[1]), pair[0])):
        lines.extend([f"## {tag}", ""])
        lines.extend(render_item(item) for item in sorted(group, key=lambda it: clean_text(it.get("timestamp")), reverse=True))
        lines.append("")

    (out_dir / "tags.md").write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", "-i", required=True, type=Path, help="wx-favorites-report data.json")
    parser.add_argument("--output", "-o", required=True, type=Path, help="Output wiki directory")
    args = parser.parse_args()

    items, stats = load_data(args.input)
    args.output.mkdir(parents=True, exist_ok=True)

    write_overview(args.output, items, stats)
    write_all(args.output, items)
    write_by_type(args.output, items)
    write_tags(args.output, items)

    print(f"Wrote wiki files to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
