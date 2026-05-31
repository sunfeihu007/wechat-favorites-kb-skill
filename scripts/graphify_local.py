#!/usr/bin/env python3
"""Local query/path/explain helper for the generated WeChat Graphify graph."""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict, deque
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_GRAPH = ROOT / "obsidian" / "graphify-out-fulltext" / "graph.json"


def clean(value: Any, max_len: int | None = None) -> str:
    text = "" if value is None else str(value)
    text = re.sub(r"\s+", " ", text).strip()
    if max_len and len(text) > max_len:
        return text[: max_len - 1].rstrip() + "..."
    return text


def load_graph(path: Path) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    nodes = {node["id"]: node for node in data.get("nodes", [])}
    links = data.get("links", [])
    adjacency: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for edge in links:
        source = edge.get("source")
        target = edge.get("target")
        if source not in nodes or target not in nodes:
            continue
        adjacency[source].append(edge)
        reverse = dict(edge)
        reverse["source"], reverse["target"] = target, source
        reverse["_reverse"] = True
        adjacency[target].append(reverse)
    return nodes, links, adjacency


def terms(query: str) -> list[str]:
    parts = re.findall(r"[A-Za-z][A-Za-z0-9_.+-]*|[\u4e00-\u9fff]{2,}", query.lower())
    expanded: list[str] = []
    for part in parts:
        expanded.append(part)
        if re.search(r"[\u4e00-\u9fff]", part):
            for size in range(min(6, len(part)), 1, -1):
                for index in range(0, len(part) - size + 1):
                    expanded.append(part[index : index + size])
    return list(dict.fromkeys(expanded))


def node_score(node: dict[str, Any], query_terms: list[str]) -> float:
    label = clean(node.get("label", "")).lower()
    source = clean(node.get("source_file", "")).lower()
    text = f"{label} {source}"
    score = 0.0
    for term in query_terms:
        if term in label:
            score += 20 + min(len(term), 8)
        elif term in text:
            score += 5
    if node.get("file_type") == "concept":
        score += 4
    return score


def matching_nodes(nodes: dict[str, dict[str, Any]], query: str, limit: int = 12) -> list[tuple[str, dict[str, Any], float]]:
    query_terms = terms(query)
    ranked = []
    for node_id, node in nodes.items():
        score = node_score(node, query_terms)
        if score > 0:
            ranked.append((node_id, node, score))
    ranked.sort(key=lambda item: (item[2], str(item[1].get("label", ""))), reverse=True)
    return ranked[:limit]


def resolve_node(nodes: dict[str, dict[str, Any]], query: str) -> str | None:
    if query in nodes:
        return query
    exact = [node_id for node_id, node in nodes.items() if clean(node.get("label", "")).lower() == query.lower()]
    if exact:
        return sorted(exact, key=lambda node_id: kind_rank(node_id, nodes[node_id]))[0]
    ranked = matching_nodes(nodes, query, 1)
    return ranked[0][0] if ranked else None


def kind_rank(node_id: str, node: dict[str, Any]) -> int:
    source_file = str(node.get("source_file", ""))
    for rank, marker in enumerate(["questions/", "methods/", "topics/", "tools/", "scenarios/", "tags/"]):
        if marker in source_file:
            return rank
    if str(node_id).startswith("source:"):
        return 20
    return 10


def print_edge(edge: dict[str, Any], nodes: dict[str, dict[str, Any]]) -> str:
    source = nodes.get(edge.get("source"), {}).get("label", edge.get("source"))
    target = nodes.get(edge.get("target"), {}).get("label", edge.get("target"))
    relation = edge.get("relation", "related_to")
    confidence = edge.get("confidence", "")
    score = edge.get("confidence_score", "")
    source_file = edge.get("source_file", "")
    if edge.get("_reverse"):
        text = f"{source} <--{relation} [{confidence}, {score}]-- {target}"
    else:
        text = f"{source} --{relation} [{confidence}, {score}]--> {target}"
    return text + (f" | {source_file}" if source_file else "")


def command_query(args: argparse.Namespace) -> int:
    nodes, _links, adjacency = load_graph(args.graph)
    matches = matching_nodes(nodes, args.query, args.limit)
    print(f"# Graphify Local Query: {args.query}\n")
    if not matches:
        print("没有找到匹配节点。")
        return 0
    for index, (node_id, node, score) in enumerate(matches, start=1):
        print(f"## {index}. {node.get('label', node_id)}")
        print(f"- node_id: `{node_id}`")
        print(f"- type: {node.get('file_type', '')}")
        print(f"- community: {node.get('community', '')}")
        print(f"- score: {round(score, 2)}")
        if node.get("source_file"):
            print(f"- source_file: `{node.get('source_file')}`")
        rels = Counter(edge.get("relation", "related_to") for edge in adjacency[node_id])
        if rels:
            print(f"- top_relations: {', '.join(f'{name}({count})' for name, count in rels.most_common(5))}")
        print("")
    return 0


def command_explain(args: argparse.Namespace) -> int:
    nodes, _links, adjacency = load_graph(args.graph)
    node_id = resolve_node(nodes, args.node)
    if not node_id:
        print(f"没有找到节点：{args.node}")
        return 1
    node = nodes[node_id]
    print(f"# Explain: {node.get('label', node_id)}\n")
    print(f"- node_id: `{node_id}`")
    print(f"- type: {node.get('file_type', '')}")
    print(f"- community: {node.get('community', '')}")
    if node.get("source_file"):
        print(f"- source_file: `{node.get('source_file')}`")
    if node.get("url"):
        print(f"- url: {node.get('url')}")
    print("")
    ranked_edges = sorted(adjacency[node_id], key=lambda edge: (float(edge.get("weight", 1.0)), edge.get("confidence_score", 0)), reverse=True)
    print("## Strong Neighbors\n")
    for edge in ranked_edges[: args.limit]:
        print(f"- {print_edge(edge, nodes)}")
    return 0


def shortest_path(adjacency: dict[str, list[dict[str, Any]]], start: str, goal: str, max_depth: int) -> list[dict[str, Any]] | None:
    queue = deque([(start, [])])
    seen = {start}
    while queue:
        node, path = queue.popleft()
        if len(path) >= max_depth:
            continue
        for edge in sorted(adjacency[node], key=edge_rank):
            nxt = edge["target"]
            if nxt in seen:
                continue
            next_path = path + [edge]
            if nxt == goal:
                return next_path
            seen.add(nxt)
            queue.append((nxt, next_path))
    return None


def edge_rank(edge: dict[str, Any]) -> tuple[int, float]:
    target = str(edge.get("target", ""))
    source = str(edge.get("source", ""))
    if target.startswith("source:") or source.startswith("source:"):
        primary = 0
    elif target.startswith("community:") or source.startswith("community:"):
        primary = 3
    else:
        primary = 1
    return primary, -float(edge.get("weight", 1.0) or 1.0)


def command_path(args: argparse.Namespace) -> int:
    nodes, _links, adjacency = load_graph(args.graph)
    source = resolve_node(nodes, args.source)
    target = resolve_node(nodes, args.target)
    if not source:
        print(f"没有找到起点：{args.source}")
        return 1
    if not target:
        print(f"没有找到终点：{args.target}")
        return 1
    path = shortest_path(adjacency, source, target, args.max_depth)
    print(f"# Path: {nodes[source].get('label', source)} -> {nodes[target].get('label', target)}\n")
    if not path:
        print("没有在深度限制内找到路径。")
        return 0
    for index, edge in enumerate(path, start=1):
        print(f"{index}. {print_edge(edge, nodes)}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--graph", type=Path, default=DEFAULT_GRAPH)
    sub = parser.add_subparsers(dest="command", required=True)

    query = sub.add_parser("query")
    query.add_argument("query")
    query.add_argument("--limit", type=int, default=12)
    query.set_defaults(func=command_query)

    explain = sub.add_parser("explain")
    explain.add_argument("node")
    explain.add_argument("--limit", type=int, default=16)
    explain.set_defaults(func=command_explain)

    path = sub.add_parser("path")
    path.add_argument("source")
    path.add_argument("target")
    path.add_argument("--max-depth", type=int, default=4)
    path.set_defaults(func=command_path)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
