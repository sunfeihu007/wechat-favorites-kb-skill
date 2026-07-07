#!/usr/bin/env python3
"""Localize WeChat CDN images referenced by raw_articles Markdown files.

WeChat's CDN blocks most direct image requests without a WeChat Referer.
This script downloads CDN images to each article's local assets directory and
rewrites Markdown/HTML image references to Obsidian-friendly relative paths.

Examples:
  python3 scripts/backfill_article_images.py --limit 5
  python3 scripts/backfill_article_images.py --all --workers 4
  python3 scripts/backfill_article_images.py --recent-days 14
  python3 scripts/backfill_article_images.py --restore --all
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse


SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_ARTICLES = (
    SCRIPT_DIR.parent / "raw_articles"
    if (SCRIPT_DIR.parent / "raw_articles").exists()
    else SCRIPT_DIR / "raw_articles"
)

IMAGE_MD_RE = re.compile(r"!\[([^\]]*)\]\((https?://[^)\s]+)\)")
LINK_MD_RE = re.compile(r"(?<!!)\[([^\]]*)\]\((https?://[^)\s]+)\)")
HTML_IMG_RE = re.compile(r"""<img\b[^>]*\bsrc=["'](https?://[^"']+)["'][^>]*>""", re.IGNORECASE)
CDN_HOST_RE = re.compile(r"(?:mmbiz|qpic\.cn|qlogo\.cn|mmecoa)", re.IGNORECASE)
FAVORITE_ID_RE = re.compile(r'^favorite_id:\s*"?(\w+)"?', re.MULTILINE)
FILENAME_FAV_RE = re.compile(r"fav-(\w+)")

WX_FMT_EXT = {
    "png": "png",
    "jpeg": "jpg",
    "jpg": "jpg",
    "gif": "gif",
    "webp": "webp",
    "svg": "svg",
    "bmp": "bmp",
}
CONTENT_TYPE_EXT = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/gif": "gif",
    "image/webp": "webp",
    "image/svg+xml": "svg",
    "image/bmp": "bmp",
}
REQUEST_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
    ),
    "Referer": "https://mp.weixin.qq.com/",
    "Accept": "image/avif,image/webp,image/png,image/*,*/*;q=0.8",
}


def is_cdn_url(url: str) -> bool:
    return bool(CDN_HOST_RE.search(url))


def guess_ext(url: str, content_type: str) -> str:
    fmt = parse_qs(urlparse(url).query).get("wx_fmt", [""])[0].lower()
    if fmt in WX_FMT_EXT:
        return WX_FMT_EXT[fmt]
    ct = (content_type or "").split(";")[0].strip().lower()
    if ct in CONTENT_TYPE_EXT:
        return CONTENT_TYPE_EXT[ct]
    match = re.search(r"mmbiz_([a-z]+)/", url)
    if match and match.group(1) in WX_FMT_EXT:
        return WX_FMT_EXT[match.group(1)]
    return "jpg"


def local_name(url: str, ext: str) -> str:
    digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:10]
    return f"img-{digest}.{ext}"


def download(url: str, timeout: int = 25, retries: int = 2) -> tuple[bytes, str]:
    last_error: Exception | None = None
    for attempt in range(retries + 1):
        try:
            request = urllib.request.Request(url, headers=REQUEST_HEADERS)
            with urllib.request.urlopen(request, timeout=timeout) as response:
                data = response.read()
                content_type = response.headers.get("Content-Type", "")
            if len(data) < 100 or "text/html" in content_type:
                raise RuntimeError(f"suspicious response ({len(data)} bytes, {content_type})")
            return data, content_type
        except (urllib.error.URLError, TimeoutError, RuntimeError, OSError) as exc:
            last_error = exc
            if attempt < retries:
                time.sleep(1.0 + attempt * 2.0 + random.random())
    raise RuntimeError(str(last_error))


def favorite_id_for(md_path: Path, text: str) -> str:
    match = FAVORITE_ID_RE.search(text[:4000])
    if match:
        return match.group(1)
    match = FILENAME_FAV_RE.search(md_path.name)
    if match:
        return match.group(1)
    return hashlib.sha1(md_path.name.encode("utf-8")).hexdigest()[:8]


def collect_urls(text: str, include_links: bool) -> list[str]:
    urls = [url for _, url in IMAGE_MD_RE.findall(text) if is_cdn_url(url)]
    urls += [url for url in HTML_IMG_RE.findall(text) if is_cdn_url(url)]
    if include_links:
        urls += [url for _, url in LINK_MD_RE.findall(text) if is_cdn_url(url)]
    return list(dict.fromkeys(urls))


def load_mapping(assets_dir: Path) -> dict[str, str]:
    mapping_path = assets_dir / "images.json"
    if not mapping_path.exists():
        return {}
    try:
        loaded = json.loads(mapping_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    return loaded if isinstance(loaded, dict) else {}


def save_mapping(assets_dir: Path, mapping: dict[str, str]) -> None:
    assets_dir.mkdir(parents=True, exist_ok=True)
    (assets_dir / "images.json").write_text(
        json.dumps(mapping, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def mapped_existing_name(url: str, assets_dir: Path, mapping: dict[str, str]) -> str | None:
    for name, mapped_url in mapping.items():
        if mapped_url == url and (assets_dir / name).exists() and (assets_dir / name).stat().st_size > 0:
            return name
    return None


def process_article(md_path: Path, args: argparse.Namespace) -> dict[str, Any]:
    text = md_path.read_text(encoding="utf-8")
    urls = collect_urls(text, args.include_links)
    result: dict[str, Any] = {
        "file": str(md_path),
        "images": len(urls),
        "downloaded": 0,
        "reused": 0,
        "rewritten": 0,
        "failed": [],
    }
    if not urls:
        return result

    fav_id = favorite_id_for(md_path, text)
    assets_dir = md_path.parent / "assets" / f"fav-{fav_id}"
    rel_prefix = f"assets/fav-{fav_id}"
    mapping = load_mapping(assets_dir)

    def fetch_one(url: str) -> tuple[str, str | None, str, str | None]:
        existing_name = mapped_existing_name(url, assets_dir, mapping)
        if existing_name:
            return url, existing_name, "reused", None

        ext_guess = guess_ext(url, "")
        name = local_name(url, ext_guess)
        target = assets_dir / name
        if target.exists() and target.stat().st_size > 0:
            return url, name, "reused", None
        if args.dry_run:
            return url, name, "planned", None
        try:
            time.sleep(args.sleep + random.random() * args.jitter)
            data, content_type = download(url, timeout=args.timeout, retries=args.retries)
            ext = guess_ext(url, content_type)
            name = local_name(url, ext)
            assets_dir.mkdir(parents=True, exist_ok=True)
            (assets_dir / name).write_bytes(data)
            return url, name, "downloaded", None
        except Exception as exc:  # noqa: BLE001 - record failed image and keep the article usable
            return url, None, "failed", str(exc)

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        outcomes = list(pool.map(fetch_one, urls))

    new_text = text
    for url, name, status, error in outcomes:
        if error:
            result["failed"].append({"url": url[:160], "error": error[:200]})
            continue
        if status == "downloaded":
            result["downloaded"] += 1
        elif status == "reused":
            result["reused"] += 1
        if name is None:
            continue
        relative = f"{rel_prefix}/{name}"
        mapping[name] = url
        if not args.dry_run:
            replaced = new_text.replace(url, relative)
            if replaced != new_text:
                result["rewritten"] += new_text.count(url)
                new_text = replaced

    if not args.dry_run and new_text != text:
        md_path.write_text(new_text, encoding="utf-8")
        save_mapping(assets_dir, mapping)
    return result


def restore_article(md_path: Path) -> int:
    text = md_path.read_text(encoding="utf-8")
    fav_id = favorite_id_for(md_path, text)
    assets_dir = md_path.parent / "assets" / f"fav-{fav_id}"
    mapping = load_mapping(assets_dir)
    if not mapping:
        return 0
    restored = 0
    for name, url in mapping.items():
        relative = f"assets/fav-{fav_id}/{name}"
        replaced = text.replace(relative, url)
        if replaced != text:
            restored += text.count(relative)
            text = replaced
    if restored:
        md_path.write_text(text, encoding="utf-8")
    return restored


def iter_articles(articles_dir: Path, recent_days: int | None) -> list[Path]:
    cutoff = datetime.now() - timedelta(days=recent_days) if recent_days else None
    files: list[Path] = []
    for md_path in sorted(articles_dir.glob("*/*.md")):
        if "assets" in md_path.parts:
            continue
        if cutoff and datetime.fromtimestamp(md_path.stat().st_mtime) < cutoff:
            continue
        files.append(md_path)
    return files


def report_path_for(args: argparse.Namespace) -> Path:
    if args.report:
        return args.report.expanduser()
    metadata_dir = args.articles_dir.parent / "metadata"
    return metadata_dir / "image_backfill_report.json"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--articles-dir", type=Path, default=DEFAULT_ARTICLES)
    parser.add_argument("--report", type=Path, help="Report JSON path. Defaults to metadata/image_backfill_report.json.")
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--all", action="store_true", help="Process every article.")
    scope.add_argument("--recent-days", type=int, help="Only articles modified in the last N days.")
    parser.add_argument("--limit", type=int, help="Stop after N articles that contain CDN images.")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--timeout", type=int, default=25)
    parser.add_argument("--retries", type=int, default=2)
    parser.add_argument("--sleep", type=float, default=0.2)
    parser.add_argument("--jitter", type=float, default=0.15)
    parser.add_argument("--include-links", action="store_true", help="Also rewrite [text](qpic-url) plain links.")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--restore", action="store_true", help="Rewrite local image paths back to original URLs.")
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    args.articles_dir = args.articles_dir.expanduser().resolve()

    if not args.articles_dir.exists():
        print(f"articles dir not found: {args.articles_dir}")
        return 1
    if not (args.all or args.recent_days or args.limit or args.dry_run or args.restore):
        parser.error("choose a scope: --all, --recent-days N, or --limit N (add --dry-run to preview)")
    if args.recent_days is not None and args.recent_days < 1:
        parser.error("--recent-days must be >= 1")
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be >= 1")

    articles = iter_articles(args.articles_dir, args.recent_days)

    if args.restore:
        total = sum(restore_article(md_path) for md_path in articles)
        print(f"restored {total} image links to original URLs")
        return 0

    summary: dict[str, Any] = {
        "articles_scanned": 0,
        "articles_with_images": 0,
        "downloaded": 0,
        "reused": 0,
        "rewritten": 0,
        "failures": [],
    }
    processed = 0
    for md_path in articles:
        summary["articles_scanned"] += 1
        result = process_article(md_path, args)
        if result["images"]:
            summary["articles_with_images"] += 1
            processed += 1
            summary["downloaded"] += result["downloaded"]
            summary["reused"] += result["reused"]
            summary["rewritten"] += result["rewritten"]
            for failure in result["failed"]:
                summary["failures"].append({"file": md_path.name, **failure})
            print(
                f"[{processed}] {md_path.name}: {result['images']} imgs, "
                f"{result['downloaded']} downloaded, {result['reused']} reused, "
                f"{result['rewritten']} rewritten, {len(result['failed'])} failed",
                flush=True,
            )
        if args.limit and processed >= args.limit:
            break

    report_path = report_path_for(args)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps({"generated_at": datetime.now().isoformat(timespec="seconds"), **summary}, ensure_ascii=False, indent=2)
        + "\n",
        encoding="utf-8",
    )
    print(json.dumps({k: v for k, v in summary.items() if k != "failures"}, ensure_ascii=False))
    print(f"failures: {len(summary['failures'])} (details in {report_path})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
