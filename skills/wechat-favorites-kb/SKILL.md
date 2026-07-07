---
name: wechat-favorites-kb
description: 查询和维护本地已整理的微信收藏知识库。用户说“查我的微信收藏知识库”“查我的收藏知识库”“微信收藏夹查询技能”“微信收藏知识库”“收藏知识库”“PPT 制作”“Graphify”“LLM Wiki”“Obsidian 图片不显示”“微信图片本地化”时使用；也用于刷新同步、重编译、图片本地化、夜间任务排查、按作者/日期/分类/标签检索。
metadata:
  version: 1.8.0
  platforms: [macos]
  hermes:
    tags: [wechat, favorites, local-kb, graphify, obsidian]
    triggers:
      - 查我的微信收藏知识库
      - 查我的收藏知识库
      - 微信收藏夹查询技能
      - 微信收藏知识库
      - 收藏知识库
      - 微信收藏
      - PPT 制作
      - Graphify
      - LLM Wiki
      - Obsidian 图片不显示
      - 微信图片本地化
  openclaw:
    homepage: https://github.com/sunfeihu007/wechat-favorites-kb-skill
---

# 微信收藏知识库查询技能

本技能查询和维护本地已整理的微信收藏知识库。默认项目目录为 `__WECHAT_FAVORITES_KB_ROOT__`；如果项目被移动，先使用环境变量 `WECHAT_FAVORITES_KB_ROOT` 指向新目录，或重新运行 `scripts/install_agent_skill.sh --root /path/to/kb`。

知识库包含：

- Markdown 原文：`raw_articles/`
- SQLite 全文索引：`metadata/fulltext_search.sqlite`
- Obsidian Vault：`obsidian/`
- LLM Wiki：`obsidian/LLM Wiki/` 和 `compiled/`
- Graphify fulltext：`obsidian/graphify-out-fulltext/`

## 首选检索入口

先提取用户问题里的核心关键词，然后只运行这一类命令：

```bash
cd "${WECHAT_FAVORITES_KB_ROOT:-__WECHAT_FAVORITES_KB_ROOT__}"
timeout 30s scripts/wxfav search "核心 关键词" --limit 8 --status all
```

例子：

```bash
cd "${WECHAT_FAVORITES_KB_ROOT:-__WECHAT_FAVORITES_KB_ROOT__}"
timeout 30s scripts/wxfav search "HTML 可编辑 PPT 方案" --limit 8 --status all
timeout 30s scripts/wxfav search "画图 生成图片 PPT 方法" --limit 8 --status all
timeout 30s scripts/wxfav search "PPT Master Paper2Any 区别" --limit 8 --status all
timeout 30s scripts/wxfav search "PPT" --date 2026-05-22 --limit 8 --status all
```

`scripts/wxfav search` 会输出收藏 ID、原文链接、本地文件、作者、发布者和命中片段。需要更强的答案上下文时，可在同一目录运行 `timeout 45s scripts/wxkb "核心 关键词"`。

## 截图内线索与 OCR 兜底

当用户凭记忆找收藏文章，且线索像“某个案例/截图/把某段话做成 PPT”时，全文索引可能查不到，因为 PPT 教程常把案例文字放在图片里。先按正常关键词检索；若不命中，扩大同义词并对候选文章图片做 OCR。详细流程见 `references/ppt-article-image-ocr-search.md`。

## LLM Wiki / Graphify 查询与版本检查

### 分工

- **LLMwiki**（`obsidian/LLM Wiki/` 和 `compiled/`）：给人直接阅读的结构化维基入口，按 Topics、Methods、Tools、Questions、Scenarios 组织。适合“某主题有哪些方法/工具？”类问题。
- **Graphify**（`obsidian/graphify-out-fulltext/` 和 `obsidian/Graphify-Fulltext/`）：知识图谱分析，将文章概念连成网络。适合“某两个概念有什么关系？”、“发现隐藏关联”。

两者由同一脚本 `scripts/compile_llmwiki_graphify_knowledge.py` 在同一次编译中生成，数据源相同。

### 检索入口

用户明确提到 LLM Wiki、Graphify、图谱路径、节点解释、主题路线时，可使用下面这些入口：

```bash
cd "${WECHAT_FAVORITES_KB_ROOT:-__WECHAT_FAVORITES_KB_ROOT__}"
timeout 45s scripts/wxkb "问题关键词"
timeout 30s .venv/bin/python scripts/graphify_local.py query "关键词"
timeout 30s .venv/bin/python scripts/graphify_local.py explain "节点名"
timeout 30s .venv/bin/python scripts/graphify_local.py path "节点 A" "节点 B"
```

官方 Graphify 兼容查询可作为备选：

```bash
cd "${WECHAT_FAVORITES_KB_ROOT:-__WECHAT_FAVORITES_KB_ROOT__}"
PYTHONPATH=tools/graphify timeout 45s .venv/bin/python -m graphify query "问题" --graph obsidian/graphify-out-fulltext/graph.json --budget 1200
```

### 版本检查

Graphify 作为 git 子模块或嵌套仓库存在于 `tools/graphify/`。常见版本检查命令和升级建议见 `references/llmwiki-graphify-version-check.md`。

不要把整个 Obsidian Vault 或全部 Markdown 塞进上下文，先用上述检索命令拿到有限来源。

## 图片本地化

当用户说 Obsidian 图片不显示、微信 CDN 图片 403、要把文章图片保存到本地、要执行图片本地化交付建议时，使用：

```bash
cd "${WECHAT_FAVORITES_KB_ROOT:-__WECHAT_FAVORITES_KB_ROOT__}"
scripts/wxfav image-backfill --limit 5
scripts/wxfav image-backfill --all --workers 4
```

脚本会把 `mmbiz.qpic.cn` 等微信 CDN 图片下载到每篇文章同目录的 `assets/fav-<收藏ID>/`，再把 Markdown/HTML 图片链接改写成相对路径。每篇文章的 `assets/fav-<收藏ID>/images.json` 是本地文件到原始 URL 的映射，保留它用于回滚和溯源。需要回滚时单独执行 `scripts/wxfav image-backfill --restore --all`。

夜间任务必须在 `scripts/wxfav sync ...` 之后执行 `scripts/wxfav image-backfill --recent-days "$RECENT_DAYS"`，随后运行 `scripts/wxfav index` 和 `scripts/wxfav compile-kb --full`；sync 可能覆盖最近文章，本地化放在 sync 后可自动补回。详细说明见 `references/image-localization.md`。

## 编译管线原理与优化路径

当用户询问知识库编译原理、schema 来源、实体/关系提取方式、问答效果优化、GraphRAG / LLM Wiki / G-Brain 对比时，先读 `references/kb-compilation-architecture.md`。

关键事实：

- `config/kb_rules.json` 是 77 条人工关键词规则（17 topic + 14 method + 29 tool + 9 scenario + 8 question），概念提取采用字符串包含匹配。
- 文章到概念的边由关键词命中触发，关系类型固定（HAS_TOPIC / USES_TOOL 等）。社区检测用 networkx Louvain，10 个社区标签预定义。
- `kb_agent_context.py` 是只读问答上下文生成器，无 INSERT/UPDATE。
- `refine_llmwiki_answers.py` 的 BLUEPRINTS 是硬编码，新问题靠全文搜索 + LLM 现场生成。
- 检索层是 SQLite LIKE + 中文 n-gram 分词，没有 embedding 相似度。

LLM 提取层已经接入为可选增强：`scripts/wxfav extract-llm` 产出 `metadata/llm_extraction/fav-*.json`，`scripts/wxfav build-entity-registry` 产出 `metadata/entity_registry.json`，`compile-kb` 会优先读取 hash 匹配的 LLM 缓存，缺失时自动回退关键词规则。试点和验收流程见 `references/llm-extraction-layer.md`。已知瓶颈和优化路径（LLM 提取、向量检索、动态精炼、GraphRAG）详见 `references/kb-compilation-architecture.md`。

## LLM 提取试点

当用户要求推进 LLM 提取层、开放词表实体抽取、提升工具/方法发现能力时，先确认 `KB_LLM_BASE_URL`、`KB_LLM_API_KEY`、`KB_LLM_MODEL` 已配置。然后使用：

```bash
cd "${WECHAT_FAVORITES_KB_ROOT:-__WECHAT_FAVORITES_KB_ROOT__}"
scripts/wxfav extract-llm --filter "ppt 幻灯片 演示 slides" --limit 100 --workers 3
scripts/wxfav build-entity-registry
scripts/wxfav compile-kb --full
```

抽检 `metadata/llm_extraction/fav-*.json` 和 `obsidian/LLM Wiki/Tools/`、`obsidian/LLM Wiki/Methods/` 中新增的“各文用法”“独特做法”。没有模型环境变量时，不要强行跑抽取；先完成脚本、schema、编译集成与无缓存回退验证。

## 同步和重编译

用户要求刷新收藏、同步知识库或检查夜间任务时，使用：

```bash
cd "${WECHAT_FAVORITES_KB_ROOT:-__WECHAT_FAVORITES_KB_ROOT__}"
scripts/wxfav status
scripts/wxfav refresh-source --decrypt-current
scripts/wxfav sync --recent-days 14 --workers 4
scripts/wxfav image-backfill --recent-days 14 --workers 4
scripts/wxfav index
scripts/wxfav compile-kb --full
```

如果已配置 `KB_LLM_BASE_URL`、`KB_LLM_API_KEY`、`KB_LLM_MODEL`，可在 `compile-kb --full` 前插入：

```bash
scripts/wxfav extract-llm --recent-days 14 --workers 3
scripts/wxfav build-entity-registry
```

夜间任务由 Hermes cron 调用 `scripts/wxfav-nightly.sh`。该脚本会刷新收藏、抓取 Markdown、本地化图片、重建 SQLite、重编译 LLM Wiki 和 Graphify fulltext。LLM 提取默认关闭；配置好模型环境变量后设置 `WXFAV_EXTRACT_LLM=1` 启用夜间增量提取。

## 单篇收藏详情与原始链接

当用户要求“拉最近的收藏”“给出收藏链接”或需要查看单篇详情时，`wechat-cli favorites` 不支持 `--id` 参数。正确做法：

1. 读 `reports/data.json`（字段：`items` 数组，每篇含 `id`, `title`, `link`, `timestamp`, `source`）。
2. 或查 SQLite：`sqlite3 raw/favorite_decrypted.db "SELECT local_id, content FROM fav_db_item WHERE local_id = <id>;"`

原始文章本地 Markdown 路径模式：

```text
raw_articles/YYYY/YYYY-MM-DD fav-<id> <title>.md
```

## 夜间同步任务排查

夜间 cron 任务日志保存在 `logs/wxfav-nightly.log`。关键指标行：

- `decrypted_db_stats`：当前收藏总数、max_id、latest_time
- `fetch_wechat_fulltext.py` 输出：本次新增/尝试/成功/失败数
- `backfill_article_images.py` 输出：本次图片下载、复用、改写和失败数
- `llm_extract_articles.py` 输出：本次 LLM 提取 ok/cached/failed 数；仅在 `WXFAV_EXTRACT_LLM=1` 时出现
- `build_fulltext_search_index.py` 输出：总文章数、分类分布
- `=== wxfav nightly done ===`：执行结束时间

查看最近执行：

```bash
grep "wxfav nightly" logs/wxfav-nightly.log
```

如果 Hermes cron 显示 `Script timed out after 120s`，通常是本轮新收藏多、抓取/图片补抓/编译超过 no-agent 脚本超时。处理顺序：

1. 手动在项目目录运行 `scripts/wxfav refresh-source --decrypt-current && scripts/wxfav sync --recent-days 14 --workers 4 && scripts/wxfav image-backfill --recent-days 14 --workers 4 && scripts/wxfav index && scripts/wxfav compile-kb --full`，terminal timeout 设 600 秒。若已启用 LLM 提取，把 `scripts/wxfav extract-llm --recent-days 14 --workers 3 && scripts/wxfav build-entity-registry` 插入 `compile-kb` 前。
2. 再用 `cronjob action='run'` 触发正式任务验证 wrapper/cron workdir 是否正常。
3. 核对 `hermes cron list` 的 Last run 和 `logs/wxfav-nightly.log` 中最新一段是否出现 `done`。

## 禁止

- 不要直接运行硬编码绝对路径下的 Python 脚本。
- 不要用 `find`、`rg`、`sed` 扫全库来替代检索入口。
- 不要打开大 Markdown 文件。
- 不要把整个 Obsidian Vault 或全部 Markdown 塞进上下文。
- 不要反复重试 terminal。命令失败一次就说明失败原因，让用户稍后再试。
- 不要对 `wechat-cli favorites` 使用 `--id` 参数，该参数不存在。

## 回答规则

- 基于检索输出回答。
- 按方法路线组织答案。
- 每个关键结论引用收藏 ID 或标题。
- 作者未知时写未知，不要把发布者当作者。
- 如果证据不足，直接说明缺口。
