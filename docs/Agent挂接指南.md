# Hermes / OpenClaw 挂接指南

## 安装 Skill

在仓库根目录运行：

```bash
scripts/install_agent_skill.sh
```

只安装 Hermes：

```bash
scripts/install_agent_skill.sh --hermes-only
```

只安装 OpenClaw：

```bash
scripts/install_agent_skill.sh --openclaw-only
```

安装脚本会把当前仓库的绝对路径写入 Agent Skill。仓库移动后需要重新运行一次安装脚本。

如果代码仓库和实际知识库数据目录分离，安装时指定真实知识库根目录：

```bash
scripts/install_agent_skill.sh --root "/Users/hiyees/Documents/微信收藏夹整理"
```

## Hermes 使用

命令行测试：

```bash
hermes -s wechat-favorites-kb -z "查我的微信收藏知识库：HTML 可编辑 PPT 有哪些方案？请列出收藏 ID、本地文件和原文链接。"
```

进入交互：

```bash
hermes -s wechat-favorites-kb
```

在 Hermes 连接的聊天渠道里，推荐这样问：

```text
查我的微信收藏知识库：企业级 Agent 平台需要哪些架构能力？请给出处。
```

## OpenClaw 使用

安装后检查：

```bash
openclaw skills info wechat-favorites-kb
openclaw skills check
```

命令行测试：

```bash
openclaw agent --agent main --message "查我的微信收藏知识库：HA Claw 是什么？请列出收藏 ID、本地文件和原文链接。"
```

在 OpenClaw TUI 或聊天渠道里，推荐这样问：

```text
使用微信收藏夹查询技能，从我的微信收藏知识库里回答：用画图或生成图片的方式制作 PPT 有哪些方法？请给出处。
```

## 推荐问法

- `查我的微信收藏知识库：HTML 可编辑 PPT 有哪些方案？请给出处。`
- `查我的收藏知识库：2026-05-22 我收藏过哪些 PPT 相关文章？`
- `基于我的微信收藏知识库回答：Graphify、LLM Wiki、RAG 应该怎么组合？`
- `使用微信收藏夹查询技能：帮我找发布者包含“归藏”的 PPT 文章。`

## Agent 回答要求

Agent 应先调用本地检索命令，再组织答案：

```bash
cd "${WECHAT_FAVORITES_KB_ROOT:-$(pwd)}"
scripts/wxfav search "关键词" --limit 8 --status all
scripts/wxkb "关键词"
```

回答里保留：

- 收藏 ID
- 本地 Markdown 文件路径
- 原文链接
- 作者；缺失时写“未知”

## 图片本地化

当 Agent 被问到 Obsidian 图片不显示、微信 CDN 图片 403、文章图片需要保存到本地时，使用：

```bash
cd "${WECHAT_FAVORITES_KB_ROOT:-$(pwd)}"
scripts/wxfav image-backfill --limit 5
scripts/wxfav image-backfill --all --workers 4
```

图片会保存到 `raw_articles/YYYY/assets/fav-<收藏ID>/`，失败明细在 `metadata/image_backfill_report.json`。

## 夜间同步

Hermes cron 示例：

```bash
mkdir -p ~/.hermes/scripts
cp scripts/wxfav-nightly.sh ~/.hermes/scripts/wxfav-nightly.sh
hermes cron create "0 2 * * *" \
  --name wechat-favorites-nightly-sync \
  --deliver local \
  --script wxfav-nightly.sh \
  --no-agent \
  --workdir "$(pwd)"
```

OpenClaw 如需承接同一任务，可使用一条系统事件 cron：

```bash
openclaw cron add \
  --name wechat-favorites-nightly-sync \
  --cron "0 2 * * *" \
  --system-event "cd $(pwd) && scripts/wxfav-nightly.sh"
```

建议只启用一个夜间同步任务，避免两个调度器同时写入同一批产物。

夜间脚本默认会在正文同步后执行 `scripts/wxfav image-backfill --recent-days "$RECENT_DAYS"`，随后运行 `scripts/wxfav index` 和 `scripts/wxfav compile-kb --full`。临时关闭图片本地化可设置 `WXFAV_BACKFILL_IMAGES=0`。

配置 `KB_LLM_BASE_URL`、`KB_LLM_API_KEY`、`KB_LLM_MODEL` 后，可设置 `WXFAV_EXTRACT_LLM=1`，夜间任务会运行 `scripts/wxfav extract-llm --recent-days "$RECENT_DAYS"`、`scripts/wxfav build-entity-registry`，再全量重编译 LLM Wiki 和 Graphify。
