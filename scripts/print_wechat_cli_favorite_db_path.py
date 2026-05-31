#!/usr/bin/env python3
"""Print the decrypted favorite.db path from an initialized wechat-cli setup."""

from __future__ import annotations

import argparse
import os
import sys


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=None, help="Optional wechat-cli config.json path")
    args = parser.parse_args()

    try:
        from wechat_cli.core.context import AppContext
    except ImportError:
        print(
            "Cannot import wechat_cli. Install it first, or run with "
            "PYTHONPATH=/path/to/wechat-cli.",
            file=sys.stderr,
        )
        return 2

    try:
        app = AppContext(args.config)
    except Exception as exc:
        print(f"wechat-cli is not ready: {exc}", file=sys.stderr)
        return 1

    pre_decrypted = os.path.join(app.decrypted_dir, "favorite", "favorite.db")
    if os.path.exists(pre_decrypted):
        print(pre_decrypted)
        return 0

    fav_path = app.cache.get(os.path.join("favorite", "favorite.db"))
    if not fav_path:
        print(
            "favorite.db could not be decrypted. Re-run wechat-cli init while "
            "WeChat Favorites is open.",
            file=sys.stderr,
        )
        return 3

    print(fav_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
