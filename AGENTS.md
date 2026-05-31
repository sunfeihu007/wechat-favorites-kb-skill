# Agent 使用说明

当用户询问微信收藏知识库、文章查找、作者查找、日期检索、PPT 制作、Agent、RAG、知识图谱、Graphify 或 LLM Wiki 时，优先使用本项目的本地检索入口。

项目根目录按以下顺序确定：

1. 环境变量 `WECHAT_FAVORITES_KB_ROOT`。
2. 当前仓库根目录。

常用命令：

```bash
cd "${WECHAT_FAVORITES_KB_ROOT:-$PWD}"
scripts/wxfav search "问题关键词" --limit 8 --status all
scripts/wxkb "问题关键词"
.venv/bin/python scripts/graphify_local.py query "关键词"
.venv/bin/python scripts/graphify_local.py explain "节点名"
.venv/bin/python scripts/graphify_local.py path "节点 A" "节点 B"
```

回答必须包含收藏 ID、本地文件或原文链接。作者未知时写“未知”，不要把发布者当作者。
