#!/usr/bin/env python3
"""Build a deterministic entity registry from LLM extraction cache files."""

from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INPUT = ROOT / "metadata" / "llm_extraction"
DEFAULT_OUTPUT = ROOT / "metadata" / "entity_registry.json"

KINDS = {
    "tools": ("tools", "aliases"),
    "methods": ("methods", ""),
    "topics": ("topics", ""),
    "scenarios": ("scenarios", ""),
}


def norm_key(value: str) -> str:
    text = value.lower()
    text = re.sub(r"[\s_\-·・.。/\\|:：()（）【】\[\]{}<>《》\"'“”‘’]+", "", text)
    return text.strip()


def clean(value: Any) -> str:
    return re.sub(r"\s+", " ", "" if value is None else str(value)).strip()


def choose_canonical(names: list[str]) -> str:
    # Prefer the most frequent name; tie-break toward names with uppercase/spacing,
    # which usually preserves official product spelling such as "PPT Master".
    counts: dict[str, int] = defaultdict(int)
    for name in names:
        counts[name] += 1
    return sorted(counts, key=lambda n: (-counts[n], -sum(ch.isupper() for ch in n), -len(n), n.lower()))[0]


def iter_extractions(input_dir: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not input_dir.exists():
        return rows
    for path in sorted(input_dir.glob("fav-*.json")):
        if path.name.startswith("_"):
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            rows.append(data)
    return rows


def add_entity(groups: dict[str, dict[str, Any]], name: str, aliases: list[str] | None = None) -> None:
    name = clean(name)
    if not name:
        return
    key = norm_key(name)
    if not key:
        return
    group = groups.setdefault(key, {"names": [], "aliases": []})
    group["names"].append(name)
    for alias in aliases or []:
        alias = clean(alias)
        if alias:
            group["aliases"].append(alias)


def build_registry(extractions: list[dict[str, Any]]) -> dict[str, Any]:
    registry: dict[str, Any] = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "sources": len(extractions),
    }
    for out_key, (source_key, alias_key) in KINDS.items():
        groups: dict[str, dict[str, Any]] = {}
        for data in extractions:
            values = data.get(source_key, [])
            if not isinstance(values, list):
                continue
            for item in values:
                if isinstance(item, dict):
                    aliases = item.get(alias_key, []) if alias_key else []
                    add_entity(groups, clean(item.get("name")), aliases if isinstance(aliases, list) else [])
                else:
                    add_entity(groups, clean(item))

        merged: dict[str, Any] = {}
        for group in groups.values():
            canonical = choose_canonical(group["names"])
            aliases = sorted(
                {
                    alias
                    for alias in [*group["names"], *group["aliases"]]
                    if alias and norm_key(alias) != norm_key(canonical)
                },
                key=lambda value: value.lower(),
            )
            merged[canonical] = {
                "aliases": aliases,
                "count": len(group["names"]),
                "norm": norm_key(canonical),
            }
        registry[out_key] = dict(sorted(merged.items(), key=lambda row: (-row[1]["count"], row[0].lower())))
    return registry


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()

    registry = build_registry(iter_extractions(args.input))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(registry, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"sources": registry["sources"], "output": str(args.output)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
