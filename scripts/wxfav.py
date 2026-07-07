#!/usr/bin/env python3
"""Unified local CLI for WeChat favorite article sync.

Phase 1 keeps the existing data pipeline intact:

reports/data.json -> raw_articles/*.md -> metadata/fulltext_search.sqlite
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import shutil
import sqlite3
import subprocess
import sys
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]

DATA_JSON = ROOT / "reports" / "data.json"
DECRYPTED_DB = ROOT / "raw" / "favorite_decrypted.db"
BACKUP_DIR = ROOT / "raw" / "backups"
RAW_ARTICLES = ROOT / "raw_articles"
FETCH_STATUS = ROOT / "metadata" / "fulltext_fetch_status.json"
FETCH_REPORT = ROOT / "metadata" / "fulltext_fetch_report.json"
SEARCH_DB = ROOT / "metadata" / "fulltext_search.sqlite"
INDEX_REPORT = ROOT / "metadata" / "fulltext_search_index_report.json"

FETCH_SCRIPT = ROOT / "scripts" / "fetch_wechat_fulltext.py"
INDEX_SCRIPT = ROOT / "scripts" / "build_fulltext_search_index.py"
SEARCH_SCRIPT = ROOT / "scripts" / "search_fulltext_kb.py"
BUILD_REPORT_SCRIPT = ROOT / "scripts" / "build_report_from_decrypted_db.sh"
WECHAT_CLI_DB_SCRIPT = ROOT / "scripts" / "print_wechat_cli_favorite_db_path.py"
COMPILE_KB_SCRIPT = ROOT / "scripts" / "compile_llmwiki_graphify_knowledge.py"
REFINE_ANSWERS_SCRIPT = ROOT / "scripts" / "refine_llmwiki_answers.py"
IMAGE_BACKFILL_SCRIPT = ROOT / "scripts" / "backfill_article_images.py"
LLM_EXTRACT_SCRIPT = ROOT / "scripts" / "llm_extract_articles.py"
ENTITY_REGISTRY_SCRIPT = ROOT / "scripts" / "build_entity_registry.py"

DEFAULT_WECHAT_CLI_CONFIG = Path.home() / ".wechat-cli" / "config.json"
DEFAULT_WECHAT_CLI_KEYS = Path.home() / ".wechat-cli" / "all_keys.json"


def clean(value: Any) -> str:
    return "" if value is None else str(value).strip()


def read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return default


def load_favorites() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    data = read_json(DATA_JSON, {})
    if isinstance(data, dict):
        items = data.get("items", [])
        stats = data.get("stats", {})
    elif isinstance(data, list):
        items = data
        stats = {}
    else:
        items = []
        stats = {}
    return [item for item in items if isinstance(item, dict)], stats


def is_wechat_article(item: dict[str, Any]) -> bool:
    link = clean(item.get("link"))
    return "mp.weixin.qq.com" in link


def parse_item_date(item: dict[str, Any]) -> date | None:
    raw = clean(item.get("timestamp") or item.get("time") or item.get("created"))
    if len(raw) < 10:
        return None
    try:
        return datetime.strptime(raw[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def article_items() -> list[dict[str, Any]]:
    items, _ = load_favorites()
    return [item for item in items if is_wechat_article(item)]


def latest_article_date() -> date | None:
    dates = [parsed for item in article_items() if (parsed := parse_item_date(item))]
    return max(dates) if dates else None


def count_markdown_files() -> int:
    if not RAW_ARTICLES.exists():
        return 0
    return sum(1 for _ in RAW_ARTICLES.rglob("*.md"))


def sqlite_article_stats() -> dict[str, Any]:
    if not SEARCH_DB.exists():
        return {}
    try:
        conn = sqlite3.connect(SEARCH_DB)
        total = conn.execute("select count(*) from articles").fetchone()[0]
        min_created, max_created = conn.execute(
            "select min(created), max(created) from articles"
        ).fetchone()
        status_rows = conn.execute(
            "select status, count(*) from articles group by status order by count(*) desc"
        ).fetchall()
        conn.close()
    except sqlite3.Error:
        return {}
    return {
        "total": total,
        "min_created": min_created,
        "max_created": max_created,
        "status_counts": dict(status_rows),
    }


def decrypted_db_stats(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        conn = sqlite3.connect(path)
        row = conn.execute(
            """
            select count(*), max(local_id), max(update_time)
            from fav_db_item
            """
        ).fetchone()
        conn.close()
    except sqlite3.Error:
        return {}
    latest_time = ""
    if row and row[2]:
        latest_time = datetime.fromtimestamp(int(row[2])).isoformat(timespec="seconds")
    return {
        "items": row[0] if row else 0,
        "max_id": row[1] if row else 0,
        "latest_time": latest_time,
    }


def data_source_stats() -> dict[str, Any]:
    items, stats = load_favorites()
    articles = [item for item in items if is_wechat_article(item)]
    dates = [parsed for item in articles if (parsed := parse_item_date(item))]
    return {
        "items": len(items),
        "wechat_articles": len(articles),
        "first_article_date": min(dates).isoformat() if dates else "",
        "last_article_date": max(dates).isoformat() if dates else "",
        "reported_first_date": clean(stats.get("first_date")),
        "reported_last_date": clean(stats.get("last_date")),
    }


def command_available(name: str) -> str:
    found = shutil.which(name)
    return found or ""


def crypto_available() -> bool:
    return importlib.util.find_spec("Crypto.Cipher") is not None


def print_kv(rows: list[tuple[str, Any]]) -> None:
    width = max((len(key) for key, _ in rows), default=0)
    for key, value in rows:
        print(f"{key.ljust(width)} : {value}")


def command_version(command: list[str]) -> str:
    try:
        result = subprocess.run(
            command,
            cwd=ROOT,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=False,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return result.stdout.strip().splitlines()[0] if result.stdout.strip() else ""


def cmd_doctor(args: argparse.Namespace) -> int:
    source = data_source_stats()
    index = sqlite_article_stats()
    checks = {
        "root": str(ROOT),
        "python": sys.version.split()[0],
        "reports/data.json": DATA_JSON.exists(),
        "raw/favorite_decrypted.db": DECRYPTED_DB.exists(),
        "decrypted_db_stats": decrypted_db_stats(DECRYPTED_DB),
        "raw_articles": RAW_ARTICLES.exists(),
        "markdown_files": count_markdown_files(),
        "search_db": SEARCH_DB.exists(),
        "search_db_articles": index.get("total", 0),
        "source_items": source["items"],
        "source_wechat_articles": source["wechat_articles"],
        "source_article_range": f"{source['first_article_date']}..{source['last_article_date']}",
        "wx-favorites-report": (
            ROOT / "tools" / "wx-favorites-report" / "scripts" / "parse_favorites.py"
        ).exists(),
        "pycryptodome": crypto_available(),
        "wechat_cli_config": DEFAULT_WECHAT_CLI_CONFIG.exists(),
        "wechat_cli_keys": DEFAULT_WECHAT_CLI_KEYS.exists(),
        "wechat-cli": command_version(["wechat-cli", "--version"]) if command_available("wechat-cli") else "",
        "docker": command_available("docker"),
    }
    if args.json:
        print(json.dumps(checks, ensure_ascii=False, indent=2))
        return 0
    print_kv(list(checks.items()))
    missing = [
        key
        for key in ["reports/data.json", "raw/favorite_decrypted.db"]
        if not checks[key]
    ]
    if missing:
        print("")
        print("Missing required phase-1 inputs: " + ", ".join(missing))
        return 2
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    source = data_source_stats()
    fetch_status = read_json(FETCH_STATUS, {})
    fetch_report = read_json(FETCH_REPORT, {})
    index_report = read_json(INDEX_REPORT, {})
    index = sqlite_article_stats()

    entries = fetch_status.get("entries", {}) if isinstance(fetch_status, dict) else {}
    status_counts = Counter(
        clean(entry.get("status") if isinstance(entry, dict) else "")
        for entry in entries.values()
    )
    status_counts.pop("", None)

    data = {
        "source": source,
        "fetch": {
            "generated_at": fetch_report.get("generated_at"),
            "target_total": fetch_report.get("target_total") or fetch_status.get("target_total"),
            "run_summary": fetch_report.get("run_summary", {}),
            "total_by_status": fetch_report.get("total_by_status", dict(status_counts)),
            "range": f"{fetch_status.get('start', '')}..{fetch_status.get('end', '')}",
            "entries": len(entries),
        },
        "markdown_files": count_markdown_files(),
        "index": {
            "generated_at": index_report.get("generated_at"),
            "db": str(SEARCH_DB),
            "articles": index.get("total", index_report.get("total", 0)),
            "range": f"{index.get('min_created', '')}..{index.get('max_created', '')}",
            "status_counts": index.get("status_counts", index_report.get("status_counts", {})),
        },
    }
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0

    print("Data source")
    print_kv(
        [
            ("items", source["items"]),
            ("wechat_articles", source["wechat_articles"]),
            ("article_range", f"{source['first_article_date']}..{source['last_article_date']}"),
        ]
    )
    print("")
    print("Fetch")
    print_kv(
        [
            ("generated_at", data["fetch"]["generated_at"] or ""),
            ("range", data["fetch"]["range"]),
            ("entries", data["fetch"]["entries"]),
            ("target_total", data["fetch"]["target_total"] or 0),
            ("run_summary", json.dumps(data["fetch"]["run_summary"], ensure_ascii=False)),
            ("total_by_status", json.dumps(data["fetch"]["total_by_status"], ensure_ascii=False)),
        ]
    )
    print("")
    print("Index")
    print_kv(
        [
            ("generated_at", data["index"]["generated_at"] or ""),
            ("markdown_files", data["markdown_files"]),
            ("articles", data["index"]["articles"]),
            ("range", data["index"]["range"]),
            ("status_counts", json.dumps(data["index"]["status_counts"], ensure_ascii=False)),
            ("db", data["index"]["db"]),
        ]
    )
    return 0


def parse_date_arg(value: str, name: str) -> date:
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"{name} must be YYYY-MM-DD") from exc


def resolve_sync_range(args: argparse.Namespace) -> tuple[str, str]:
    latest = latest_article_date() or date.today()
    if args.start or args.end:
        start = parse_date_arg(args.start, "--start") if args.start else latest
        end = parse_date_arg(args.end, "--end") if args.end else latest
    else:
        days = args.recent_days or 1
        if days < 1:
            raise argparse.ArgumentTypeError("--recent-days must be >= 1")
        end = latest
        start = end - timedelta(days=days - 1)
    if start > end:
        raise argparse.ArgumentTypeError("--start must be earlier than or equal to --end")
    return start.isoformat(), end.isoformat()


def run_script(script: Path, extra_args: list[str]) -> int:
    command = [sys.executable, str(script), *extra_args]
    print("+ " + " ".join(command), flush=True)
    result = subprocess.run(command, cwd=ROOT, check=False)
    return result.returncode


def decrypted_db_from_wechat_cli() -> Path | None:
    result = subprocess.run(
        [sys.executable, str(WECHAT_CLI_DB_SCRIPT)],
        cwd=ROOT,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if result.returncode != 0:
        if result.stderr.strip():
            print(result.stderr.strip(), file=sys.stderr)
        if result.stdout.strip():
            print(result.stdout.strip(), file=sys.stderr)
        return None
    output = result.stdout.strip().splitlines()
    return Path(output[-1]).expanduser() if output else None


def read_text_json(path: Path, label: str) -> Any:
    if not path.exists():
        raise FileNotFoundError(f"{label} not found: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def current_encrypted_favorite_db(config_path: Path, encrypted_db: str | None) -> Path:
    if encrypted_db:
        return Path(encrypted_db).expanduser()
    config = read_text_json(config_path, "wechat-cli config")
    db_dir = clean(config.get("db_dir"))
    if not db_dir:
        raise ValueError(f"wechat-cli config has no db_dir: {config_path}")
    return Path(db_dir).expanduser() / "favorite" / "favorite.db"


def favorite_key(keys_path: Path) -> bytes:
    keys = read_text_json(keys_path, "wechat-cli keys")
    row = keys.get("favorite/favorite.db", {}) if isinstance(keys, dict) else {}
    key_hex = clean(row.get("enc_key"))
    if len(key_hex) != 64:
        raise ValueError("favorite/favorite.db enc_key is missing or invalid")
    return bytes.fromhex(key_hex)


def decrypt_current_favorite_db(args: argparse.Namespace) -> Path:
    if not crypto_available():
        raise RuntimeError(
            "Missing PyCryptodome. Run scripts/bootstrap.sh, or install requirements.txt in the project venv."
        )
    sys.path.insert(0, str(ROOT))
    from scripts import capture_decrypt_wx_favorites as dec

    config_path = Path(args.config).expanduser()
    keys_path = Path(args.keys).expanduser()
    encrypted_db = current_encrypted_favorite_db(config_path, args.encrypted_db)
    if not encrypted_db.exists():
        raise FileNotFoundError(f"Encrypted favorite.db not found: {encrypted_db}")

    out_path = Path(args.db).expanduser()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_name(out_path.name + ".tmp")
    if tmp_path.exists():
        tmp_path.unlink()

    key = favorite_key(keys_path)
    pages = dec.decrypt_db(encrypted_db, tmp_path, key)
    wal_pages = dec.decrypt_wal(Path(str(encrypted_db) + "-wal"), tmp_path, key)
    tables = dec.validate_sqlite(tmp_path)
    if "fav_db_item" not in tables:
        tmp_path.unlink(missing_ok=True)
        raise RuntimeError("Decrypted database has no fav_db_item table")

    if out_path.exists() and not args.no_backup:
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup_path = BACKUP_DIR / f"{out_path.stem}.{stamp}{out_path.suffix}"
        shutil.copy2(out_path, backup_path)
        print(f"Backup: {backup_path}", flush=True)

    tmp_path.replace(out_path)
    stats = decrypted_db_stats(out_path)
    print(
        json.dumps(
            {
                "decrypted_db": str(out_path),
                "encrypted_db": str(encrypted_db),
                "pages": pages,
                "wal_pages": wal_pages,
                "items": stats.get("items"),
                "max_id": stats.get("max_id"),
                "latest_time": stats.get("latest_time"),
            },
            ensure_ascii=False,
            indent=2,
        ),
        flush=True,
    )
    return out_path


def cmd_refresh_source(args: argparse.Namespace) -> int:
    try:
        if args.decrypt_current:
            db_path = decrypt_current_favorite_db(args)
        else:
            db_path = decrypted_db_from_wechat_cli() if args.from_wechat_cli else Path(args.db).expanduser()
        if not db_path:
            return 1
        if not db_path.exists():
            print(f"Decrypted database not found: {db_path}", file=sys.stderr)
            return 1
    except Exception as exc:  # noqa: BLE001 - CLI should show actionable setup errors
        print(f"refresh-source failed: {exc}", file=sys.stderr)
        return 1
    command = ["bash", str(BUILD_REPORT_SCRIPT), str(db_path), args.output]
    print("+ " + " ".join(command), flush=True)
    result = subprocess.run(command, cwd=ROOT, check=False)
    return result.returncode


def cmd_sync(args: argparse.Namespace) -> int:
    start, end = resolve_sync_range(args)
    fetch_args = [
        "--input",
        str(DATA_JSON),
        "--db",
        str(DECRYPTED_DB),
        "--output",
        str(RAW_ARTICLES),
        "--status",
        str(FETCH_STATUS),
        "--report",
        str(FETCH_REPORT),
        "--start",
        start,
        "--end",
        end,
        "--workers",
        str(args.workers),
        "--timeout",
        str(args.timeout),
        "--retries",
        str(args.retries),
        "--sleep",
        str(args.sleep),
        "--jitter",
        str(args.jitter),
        "--checkpoint-every",
        str(args.checkpoint_every),
    ]
    if args.limit:
        fetch_args.extend(["--limit", str(args.limit)])
    if args.refresh:
        fetch_args.append("--refresh")
    if args.dry_run:
        fetch_args.append("--dry-run")
    if args.no_obsidian_report:
        fetch_args.append("--no-obsidian-report")

    print(f"Sync range: {start}..{end}", flush=True)
    if args.limit:
        print(f"Limit: {args.limit}", flush=True)
    code = run_script(FETCH_SCRIPT, fetch_args)
    if code != 0 or args.dry_run or args.no_index:
        return code
    return run_script(INDEX_SCRIPT, [])


def cmd_index(args: argparse.Namespace) -> int:
    index_args = [
        "--source",
        str(RAW_ARTICLES),
        "--status",
        str(FETCH_STATUS),
        "--db",
        str(SEARCH_DB),
        "--report",
        str(INDEX_REPORT),
    ]
    return run_script(INDEX_SCRIPT, index_args)


def cmd_search(args: argparse.Namespace) -> int:
    search_args = [
        args.query,
        "--db",
        str(SEARCH_DB),
        "--limit",
        str(args.limit),
        "--status",
        args.status,
    ]
    for option in ["date", "from_date", "to_date", "author", "publisher", "category", "tag"]:
        value = getattr(args, option)
        if value:
            search_args.extend([f"--{option.replace('_', '-')}", value])
    if args.json:
        search_args.append("--json")
    return run_script(SEARCH_SCRIPT, search_args)


def cmd_compile_kb(args: argparse.Namespace) -> int:
    compile_args = ["--incremental"] if not getattr(args, "full", False) else []
    if getattr(args, "no_llm_extraction", False):
        compile_args.append("--no-llm-extraction")
    code = run_script(COMPILE_KB_SCRIPT, compile_args)
    if code != 0 or args.no_refine:
        return code
    return run_script(REFINE_ANSWERS_SCRIPT, [])


def cmd_image_backfill(args: argparse.Namespace) -> int:
    image_args = ["--articles-dir", str(args.articles_dir)]
    if args.all:
        image_args.append("--all")
    if args.recent_days is not None:
        image_args.extend(["--recent-days", str(args.recent_days)])
    if args.limit:
        image_args.extend(["--limit", str(args.limit)])
    image_args.extend(["--workers", str(args.workers)])
    image_args.extend(["--timeout", str(args.timeout)])
    image_args.extend(["--retries", str(args.retries)])
    image_args.extend(["--sleep", str(args.sleep)])
    image_args.extend(["--jitter", str(args.jitter)])
    if args.report:
        image_args.extend(["--report", str(args.report)])
    if args.include_links:
        image_args.append("--include-links")
    if args.dry_run:
        image_args.append("--dry-run")
    if args.restore:
        image_args.append("--restore")
    return run_script(IMAGE_BACKFILL_SCRIPT, image_args)


def cmd_extract_llm(args: argparse.Namespace) -> int:
    extract_args = ["--articles-dir", str(args.articles_dir), "--output", str(args.output)]
    if args.all:
        extract_args.append("--all")
    if args.recent_days is not None:
        extract_args.extend(["--recent-days", str(args.recent_days)])
    if args.filter:
        extract_args.extend(["--filter", args.filter])
    if args.limit:
        extract_args.extend(["--limit", str(args.limit)])
    extract_args.extend(["--workers", str(args.workers)])
    extract_args.extend(["--max-chars", str(args.max_chars)])
    extract_args.extend(["--retries", str(args.retries)])
    if args.force:
        extract_args.append("--force")
    return run_script(LLM_EXTRACT_SCRIPT, extract_args)


def cmd_build_entity_registry(args: argparse.Namespace) -> int:
    registry_args = ["--input", str(args.input), "--output", str(args.output)]
    return run_script(ENTITY_REGISTRY_SCRIPT, registry_args)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Sync WeChat favorite articles to local Markdown and SQLite."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    doctor = subparsers.add_parser("doctor", help="Check local phase-1 inputs and tools.")
    doctor.add_argument("--json", action="store_true")
    doctor.set_defaults(func=cmd_doctor)

    status = subparsers.add_parser("status", help="Show source, fetch, and index status.")
    status.add_argument("--json", action="store_true")
    status.set_defaults(func=cmd_status)

    refresh = subparsers.add_parser(
        "refresh-source",
        help="Rebuild reports/data.json from a decrypted favorite.db.",
    )
    refresh.add_argument("--db", default=str(DECRYPTED_DB), help="Decrypted favorite.db path.")
    refresh.add_argument("--output", default="reports", help="Output directory under project root.")
    refresh.add_argument(
        "--decrypt-current",
        action="store_true",
        help="Decrypt the current WeChat favorite.db using ~/.wechat-cli/all_keys.json first.",
    )
    refresh.add_argument("--encrypted-db", help="Encrypted favorite.db path. Defaults to ~/.wechat-cli/config.json.")
    refresh.add_argument("--config", default=str(DEFAULT_WECHAT_CLI_CONFIG), help="wechat-cli config.json path.")
    refresh.add_argument("--keys", default=str(DEFAULT_WECHAT_CLI_KEYS), help="wechat-cli all_keys.json path.")
    refresh.add_argument("--no-backup", action="store_true", help="Do not back up an existing decrypted DB.")
    refresh.add_argument(
        "--from-wechat-cli",
        action="store_true",
        help="Read the decrypted favorite.db path from an initialized wechat-cli setup.",
    )
    refresh.set_defaults(func=cmd_refresh_source)

    sync = subparsers.add_parser("sync", help="Fetch article full text and rebuild the search index.")
    sync.add_argument("--start", help="Start date, YYYY-MM-DD.")
    sync.add_argument("--end", help="End date, YYYY-MM-DD.")
    sync.add_argument("--recent-days", type=int, default=1, help="Use the latest source date as end date.")
    sync.add_argument("--limit", type=int, default=0, help="Limit selected articles for a small batch.")
    sync.add_argument("--workers", type=int, default=1)
    sync.add_argument("--timeout", type=int, default=20)
    sync.add_argument("--retries", type=int, default=1)
    sync.add_argument("--sleep", type=float, default=0.25)
    sync.add_argument("--jitter", type=float, default=0.1)
    sync.add_argument("--checkpoint-every", type=int, default=25)
    sync.add_argument("--refresh", action="store_true", help="Refetch records even if already successful.")
    sync.add_argument("--dry-run", action="store_true", help="Only show target count and sample IDs.")
    sync.add_argument("--no-index", action="store_true", help="Skip SQLite index rebuild after fetch.")
    sync.add_argument("--no-obsidian-report", action="store_true")
    sync.set_defaults(func=cmd_sync)

    index = subparsers.add_parser("index", help="Rebuild SQLite search index from Markdown files.")
    index.set_defaults(func=cmd_index)

    compile_kb = subparsers.add_parser(
        "compile-kb",
        help="Rebuild Obsidian LLM Wiki and Graphify full-text outputs from the SQLite index.",
    )
    compile_kb.add_argument("--no-refine", action="store_true", help="Skip refined answer page rebuild.")
    compile_kb.add_argument("--full", action="store_true", help="Force full rebuild instead of incremental.")
    compile_kb.add_argument("--no-llm-extraction", action="store_true", help="Ignore metadata/llm_extraction and use keyword rules only.")
    compile_kb.set_defaults(func=cmd_compile_kb)

    image = subparsers.add_parser(
        "image-backfill",
        help="Download WeChat CDN images and rewrite article Markdown to local assets.",
    )
    image.add_argument("--articles-dir", type=Path, default=RAW_ARTICLES)
    image.add_argument("--report", type=Path)
    image_scope = image.add_mutually_exclusive_group()
    image_scope.add_argument("--all", action="store_true", help="Process every article.")
    image_scope.add_argument("--recent-days", type=int, help="Only articles modified in the last N days.")
    image.add_argument("--limit", type=int, help="Stop after N articles that contain CDN images.")
    image.add_argument("--workers", type=int, default=4)
    image.add_argument("--timeout", type=int, default=25)
    image.add_argument("--retries", type=int, default=2)
    image.add_argument("--sleep", type=float, default=0.2)
    image.add_argument("--jitter", type=float, default=0.15)
    image.add_argument("--include-links", action="store_true")
    image.add_argument("--dry-run", action="store_true")
    image.add_argument("--restore", action="store_true")
    image.set_defaults(func=cmd_image_backfill)

    extract = subparsers.add_parser(
        "extract-llm",
        help="Run open-vocabulary LLM extraction over article Markdown and cache results.",
    )
    extract.add_argument("--articles-dir", type=Path, default=RAW_ARTICLES)
    extract.add_argument("--output", type=Path, default=ROOT / "metadata" / "llm_extraction")
    extract_scope = extract.add_mutually_exclusive_group()
    extract_scope.add_argument("--all", action="store_true", help="Process every article.")
    extract_scope.add_argument("--recent-days", type=int, help="Only articles modified in the last N days.")
    extract.add_argument("--filter", help="Space-separated keywords; article must contain at least one.")
    extract.add_argument("--limit", type=int, help="Stop after N selected articles.")
    extract.add_argument("--workers", type=int, default=3)
    extract.add_argument("--max-chars", type=int, default=7000)
    extract.add_argument("--retries", type=int, default=2)
    extract.add_argument("--force", action="store_true")
    extract.set_defaults(func=cmd_extract_llm)

    registry = subparsers.add_parser(
        "build-entity-registry",
        help="Normalize aliases from metadata/llm_extraction into metadata/entity_registry.json.",
    )
    registry.add_argument("--input", type=Path, default=ROOT / "metadata" / "llm_extraction")
    registry.add_argument("--output", type=Path, default=ROOT / "metadata" / "entity_registry.json")
    registry.set_defaults(func=cmd_build_entity_registry)

    search = subparsers.add_parser("search", help="Search the local full-text SQLite index.")
    search.add_argument("query")
    search.add_argument("--limit", type=int, default=10)
    search.add_argument("--status", choices=["success", "partial", "all"], default="success")
    search.add_argument("--date")
    search.add_argument("--from-date")
    search.add_argument("--to-date")
    search.add_argument("--author")
    search.add_argument("--publisher")
    search.add_argument("--category")
    search.add_argument("--tag")
    search.add_argument("--json", action="store_true")
    search.set_defaults(func=cmd_search)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        return args.func(args)
    except argparse.ArgumentTypeError as exc:
        parser.error(str(exc))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
