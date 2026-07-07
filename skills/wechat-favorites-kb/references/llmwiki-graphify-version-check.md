# LLMwiki / Graphify Version Check & Sync Pipeline

## Graphify version check (git submodule)

Graphify lives at `tools/graphify/` as a git submodule or nested clone.

```bash
cd "${WECHAT_FAVORITES_KB_ROOT:-/Users/hiyees/Documents/微信收藏夹整理}/tools/graphify"

# Local version
git log --oneline -1
git describe --tags --always 2>/dev/null

# Remote latest
git fetch origin --tags 2>/dev/null
git tag --sort=-version:refname | head -10
git log --oneline HEAD..origin/v8 2>/dev/null | wc -l   # 落后多少 commits
```

## LLMwiki "version"

LLMwiki is not an upstream package; it is the output layer inside `scripts/compile_llmwiki_graphify_knowledge.py`. Check its last modification:

```bash
ls -l "${WECHAT_FAVORITES_KB_ROOT:-/Users/hiyees/Documents/微信收藏夹整理}/scripts/compile_llmwiki_graphify_knowledge.py"
```

## Nightly sync pipeline

The cron task `scripts/wxfav-nightly.sh` runs in this order:

1. **Refresh source** → `reports/data.json` from decrypted WeChat DB
2. **Fetch fulltext** → `scripts/fetch_wechat_fulltext.py`
3. **Localize images** → `scripts/backfill_article_images.py`
4. **Build fulltext index** → `scripts/build_fulltext_search_index.py`
5. **Compile KB** → `scripts/compile_llmwiki_graphify_knowledge.py --incremental`
6. **Refine answers** → `scripts/refine_llmwiki_answers.py`

Log file: `logs/wxfav-nightly.log`

Key log lines:
- `=== wxfav nightly start: YYYY-MM-DD HH:MM:SS ===`
- `Incremental mode enabled. Found N previous cards.`
- `"articles": N, "status_counts": {...}`
- `=== wxfav nightly done ===`

## Upgrade decision tree

| Situation | Action |
|---|---|
| Graphify behind by 10–200 commits | `git pull origin v8` then run full recompile (no `--incremental`) |
| Graphify behind by 1–5 commits | `git pull origin v8` then `--incremental` should be safe |
| Rules changed (`config/kb_rules.json`) | Force full rebuild; `--incremental` auto-detects this |
| LLMwiki script modified | Same as rules changed → full rebuild |

## Typical rebuild command

```bash
cd "${WECHAT_FAVORITES_KB_ROOT:-/Users/hiyees/Documents/微信收藏夹整理}"
scripts/wxfav compile-kb          # incremental by default
# or force full rebuild:
# .venv/bin/python scripts/compile_llmwiki_graphify_knowledge.py
```
