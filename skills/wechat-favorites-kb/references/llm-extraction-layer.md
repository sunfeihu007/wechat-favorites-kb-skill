# LLM 提取层

## 目标

用逐篇 LLM 结构化提取补强原来的关键词规则层。新层负责发现开放词表的 topics、tools、methods、scenarios，并记录每篇文章里的 `usage`、`unique_points`、`key_claims`。原有 `config/kb_rules.json` 保留为兜底；没有可用缓存时，编译结果保持可用。

## 数据流

```text
raw_articles/*.md
  -> scripts/wxfav extract-llm
  -> metadata/llm_extraction/fav-*.json
  -> scripts/wxfav build-entity-registry
  -> metadata/entity_registry.json
  -> scripts/wxfav compile-kb --full
  -> compiled/ + obsidian/LLM Wiki + obsidian/graphify-out-fulltext
```

`extract-llm` 按文章 frontmatter 的 `content_hash` 缓存。`compile-kb` 只使用 hash 匹配的 LLM 缓存；缓存缺失、过期或 JSON 解析失败时自动回退关键词规则。

## 环境变量

```bash
export KB_LLM_BASE_URL="https://your-openai-compatible-endpoint/v1"
export KB_LLM_API_KEY="..."
export KB_LLM_MODEL="..."
```

支持 OpenAI-compatible `/chat/completions` 接口。脚本请求 `response_format={"type":"json_object"}`。

## 试点命令

```bash
scripts/wxfav extract-llm --filter "ppt 幻灯片 演示 slides" --limit 100 --workers 3
scripts/wxfav build-entity-registry
scripts/wxfav compile-kb --full
```

抽检位置：

- `metadata/llm_extraction/fav-*.json`：单篇提取 JSON
- `metadata/entity_registry.json`：实体规范名和 aliases
- `compiled/sources.jsonl`：`extraction_source`、`tool_usages`、`method_details`、`unique_points`
- `obsidian/LLM Wiki/Tools/`：工具页的“各文用法”“独特做法”
- `obsidian/LLM Wiki/Methods/`：方法页的“做法摘要”“独特做法”

## 验收标准

- 工具识别准确率达到 90% 左右。
- 100 篇 PPT 试点里新发现至少 5 个旧关键词规则没有覆盖的工具或方法。
- `unique_points` 从严，误报率控制在 20% 内。
- 新闻速递、清单盘点类文章中的罗列工具应多为 `mentioned`，主角工具才标 `core`。

## 夜间任务

LLM 提取默认关闭。配置好模型环境变量后再启用：

```bash
WXFAV_EXTRACT_LLM=1 scripts/wxfav-nightly.sh
```

启用后夜间顺序是：

1. `refresh-source`
2. `sync`
3. `image-backfill`
4. `index`
5. `extract-llm --recent-days "$RECENT_DAYS"`
6. `build-entity-registry`
7. `compile-kb --full`

## 回退策略

- 临时停用 LLM 层：运行 `scripts/wxfav compile-kb --full --no-llm-extraction`。
- 清除试点缓存：删除对应 `metadata/llm_extraction/fav-*.json`，再重新运行 `extract-llm --force`。
- 只重建 registry：运行 `scripts/wxfav build-entity-registry`。
