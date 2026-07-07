# 微信收藏知识库 Skill

把微信收藏里的公众号文章同步到本地，转换成 Markdown，建立 SQLite 全文索引、Obsidian Vault、LLM Wiki 和 Graphify 风格图谱，并挂接到 Hermes Agent、OpenClaw、Codex 等 Agent 的问答流程。

## 能做什么

- 从本机微信收藏库刷新结构化数据。
- 抓取微信公众号文章正文并保存为 Markdown。
- 建立本地全文检索索引，支持主题、作者、发布者、日期、分类、标签检索。
- 生成 Obsidian 可读的知识库和 Graphify 风格图谱。
- 安装为 Hermes / OpenClaw Skill，直接用自然语言提问。
- 配置夜间自动同步任务。

## 目录结构

```text
scripts/                    # CLI、同步、索引、知识库编译脚本
skills/wechat-favorites-kb/  # Agent Skill
docs/                       # 中文安装与使用手册
tools/wx-favorites-report/   # 收藏解析工具
tools/graphify/              # 图谱导出与查询兼容工具
```

运行后会生成这些本地目录，默认不会进入 Git：

```text
raw/
reports/
raw_articles/
metadata/
obsidian/
compiled/
wiki/
logs/
```

## 快速开始

```bash
git clone https://github.com/sunfeihu007/wechat-favorites-kb-skill.git ~/Documents/wechat-favorites-kb-skill
cd ~/Documents/wechat-favorites-kb-skill
scripts/bootstrap.sh
```

刷新收藏并小批量试跑：

```bash
scripts/wxfav doctor
scripts/wxfav refresh-source --decrypt-current
scripts/wxfav sync --recent-days 1 --limit 5 --dry-run
scripts/wxfav sync --recent-days 1 --limit 5 --refresh
scripts/wxfav image-backfill --limit 5
scripts/wxfav index
scripts/wxfav compile-kb --full
```

搜索：

```bash
scripts/wxfav search "HTML 可编辑 PPT" --limit 8 --status all
scripts/wxkb "Graphify 和 LLM Wiki 怎么组合"
.venv/bin/python scripts/graphify_local.py query "PPT 制作"
```

图片本地化：

```bash
scripts/wxfav image-backfill --all --workers 4
scripts/wxfav index
scripts/wxfav compile-kb --full
```

图片会保存到每篇文章同目录的 `assets/fav-<收藏ID>/`，`metadata/image_backfill_report.json` 记录失败明细。图片回填改写的是 Markdown 文件，回填后先运行 `scripts/wxfav index`，再运行 `scripts/wxfav compile-kb --full`，才能让检索库、LLM Wiki 和 Graphify 使用本地图片路径。需要回滚时单独执行 `scripts/wxfav image-backfill --restore --all`。

LLM 提取层（可选增强）：

```bash
export KB_LLM_BASE_URL="https://your-openai-compatible-endpoint/v1"
export KB_LLM_API_KEY="..."
export KB_LLM_MODEL="..."
scripts/wxfav extract-llm --filter "ppt 幻灯片 演示 slides" --limit 100 --workers 3
scripts/wxfav build-entity-registry
scripts/wxfav compile-kb --full
```

提取结果缓存到 `metadata/llm_extraction/fav-*.json`，同一文章按 `content_hash` 复用。编译时有可用缓存就使用开放词表的 LLM 结果；没有缓存或 hash 不匹配时自动回退到 `config/kb_rules.json` 的关键词规则。

## 安装到 Hermes 和 OpenClaw

```bash
scripts/install_agent_skill.sh
```

如果代码仓库和实际知识库数据目录分离，安装时指定真实知识库根目录：

```bash
scripts/install_agent_skill.sh --root "/Users/hiyees/Documents/微信收藏夹整理"
```

Hermes 测试：

```bash
hermes -s wechat-favorites-kb -z "查我的微信收藏知识库：HTML 可编辑 PPT 有哪些方案？请列出收藏 ID、本地文件和原文链接。"
```

OpenClaw 测试：

```bash
openclaw agent --agent main --message "查我的微信收藏知识库：HA Claw 是什么？请列出收藏 ID、本地文件和原文链接。"
```

日常提问推荐：

```text
查我的微信收藏知识库：企业级 Agent 平台需要哪些架构能力？请给出处。
```

```text
使用微信收藏夹查询技能：帮我找 2026-05-22 收藏的 PPT 相关文章。
```

## 每晚自动同步

Hermes cron：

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

`scripts/wxfav-nightly.sh` 默认会在同步正文之后执行最近文章的图片本地化，再重编译知识库。临时关闭可设置 `WXFAV_BACKFILL_IMAGES=0`。配置好模型环境变量后，可设置 `WXFAV_EXTRACT_LLM=1` 让夜间任务增量运行 LLM 提取。

macOS LaunchAgent：

```bash
scripts/install_launchd.sh
```

建议只保留一个夜间调度器。

## Docker

第一阶段本地运行不要求 Docker。常规路径使用 Python、微信本地收藏数据库、`wechat-cli` 的本机密钥文件和本仓库内置脚本即可完成同步。

Docker 只适合团队统一运行环境，或需要隔离上游解析工具依赖时使用。

## 隐私说明

本仓库只包含代码、Skill 和中文文档。`.gitignore` 已排除微信数据库、解密库、收藏正文、索引、日志、环境变量和密钥文件。

公开发布前建议运行：

```bash
git status --short
rg -n "sk-|ghp_|gho_|token|secret|password|enc_key|all_keys|favorite_decrypted|BEGIN .*PRIVATE KEY" .
```

详见 [安全与隐私](docs/安全与隐私.md)。

## 详细手册

- [一站式安装与使用手册](docs/一站式安装与使用手册.md)
- [Hermes / OpenClaw 挂接指南](docs/Agent挂接指南.md)
