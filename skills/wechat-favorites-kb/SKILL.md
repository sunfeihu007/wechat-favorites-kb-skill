---
name: wechat-favorites-kb
description: 查询本地已整理的微信收藏知识库。用户说“查我的微信收藏知识库”“查我的收藏知识库”“微信收藏夹查询技能”时使用。
version: 1.5.0
platforms: [macos]
triggers:
  - 查我的微信收藏知识库
  - 查我的收藏知识库
  - 微信收藏夹查询技能
  - 微信收藏知识库
  - 收藏知识库
  - 微信收藏
  - PPT 制作
  - Graphify
metadata:
  hermes:
    tags: [wechat, favorites, local-kb, graphify]
  openclaw:
    homepage: https://github.com/sunfeihu007/wechat-favorites-kb-skill
---

# 微信收藏知识库查询技能

本技能查询本地已整理的微信收藏知识库。项目目录为 `__WECHAT_FAVORITES_KB_ROOT__`；如果目录移动，请重新运行 `scripts/install_agent_skill.sh`。

知识库包含：

- Markdown 原文：`raw_articles/`
- SQLite 全文索引：`metadata/fulltext_search.sqlite`
- Obsidian Vault：`obsidian/`
- LLM Wiki：`obsidian/LLM Wiki/` 和 `compiled/`
- Graphify fulltext：`obsidian/graphify-out-fulltext/`

## 首选检索入口

先提取用户问题里的核心关键词，然后运行：

```bash
cd "__WECHAT_FAVORITES_KB_ROOT__"
timeout 30s scripts/wxfav search "核心 关键词" --limit 8 --status all
```

例子：

```bash
cd "__WECHAT_FAVORITES_KB_ROOT__"
timeout 30s scripts/wxfav search "HTML 可编辑 PPT 方案" --limit 8 --status all
timeout 30s scripts/wxfav search "画图 生成图片 PPT 方法" --limit 8 --status all
timeout 30s scripts/wxfav search "PPT Master Paper2Any 区别" --limit 8 --status all
timeout 30s scripts/wxfav search "PPT" --date 2026-05-22 --limit 8 --status all
```

`scripts/wxfav search` 会输出收藏 ID、原文链接、本地文件、作者、发布者和命中片段。需要更强的答案上下文时，可运行：

```bash
cd "__WECHAT_FAVORITES_KB_ROOT__"
timeout 45s scripts/wxkb "核心 关键词"
```

## LLM Wiki / Graphify 查询

用户明确提到 LLM Wiki、Graphify、图谱路径、节点解释、主题路线时，使用：

```bash
cd "__WECHAT_FAVORITES_KB_ROOT__"
timeout 45s scripts/wxkb "问题关键词"
timeout 30s .venv/bin/python scripts/graphify_local.py query "关键词"
timeout 30s .venv/bin/python scripts/graphify_local.py explain "节点名"
timeout 30s .venv/bin/python scripts/graphify_local.py path "节点 A" "节点 B"
```

官方 Graphify 兼容查询可作为备选：

```bash
cd "__WECHAT_FAVORITES_KB_ROOT__"
PYTHONPATH=tools/graphify timeout 45s .venv/bin/python -m graphify query "问题" --graph obsidian/graphify-out-fulltext/graph.json --budget 1200
```

## 同步和重编译

用户要求刷新收藏、同步知识库或检查夜间任务时，使用：

```bash
cd "__WECHAT_FAVORITES_KB_ROOT__"
scripts/wxfav status
scripts/wxfav refresh-source --decrypt-current
scripts/wxfav sync --recent-days 14 --workers 4
scripts/wxfav compile-kb
```

夜间任务应调用 `scripts/wxfav-nightly.sh`。该脚本会刷新收藏、抓取 Markdown、重建 SQLite、重编译 LLM Wiki 和 Graphify fulltext。

## 禁止

- 不要用全库 `rg` 扫描替代检索入口。
- 不要一次性打开大量 Markdown。
- 不要把整个 Obsidian Vault 或全部 Markdown 塞进上下文。
- 命令失败一次就报告失败原因。

## 回答规则

- 基于检索输出回答。
- 按方法路线组织答案。
- 每个关键结论引用收藏 ID 或标题。
- 作者未知时写“未知”，不要把发布者当作者。
- 证据不足时直接说明缺口。
