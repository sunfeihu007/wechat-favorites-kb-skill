# KB 编译管线架构与优化路径

> Session 2026-07-07 深度审阅 `compile_llmwiki_graphify_knowledge.py` 全部 919 行后的总结。

## 编译管线 4 层架构

```
raw_articles/  (微信收藏原文 Markdown)
    ↓ load_articles() — 读 SQLite metadata/fulltext_search.sqlite
Source Cards (每篇文章的结构化 JSONL 卡片)
    ↓ matches_for_article() — 优先读取 LLM extraction cache，缺失时回退 rules.json
LLM Wiki 概念页 (Topics/Methods/Tools/Scenarios/Questions)
    ↓ write_concept_pages()
Graphify 图谱 (graph.json + graph.html + Wiki + Canvas)
    ↓ build_graph() + write_graph_outputs()
```

## Schema 的本质：LLM 缓存 + 人工关键词兜底

`metadata/llm_extraction/fav-*.json` 是开放词表提取缓存，包含 topics、tools、methods、scenarios、key_claims、summary。`metadata/entity_registry.json` 负责把 aliases 归并到规范名。

`config/kb_rules.json` 保留 77 条人工规则：

| Kind | 数量 | min_score | limit/篇 |
|---|---|---|---|
| topic | 17 | 1 | 4 |
| method | 14 | 1 | 4 |
| tool | 29 | 1 | 6 |
| scenario | 9 | 2 | 3 |
| question | 8 | 2 | 3 |

每条规则 = `name + keywords[] + community`。兜底提取逻辑：

```python
for rule in ALL_RULES:
    hits = [kw for kw in rule.keywords if kw.lower() in text.lower()]
    if len(hits) >= min_score:
        matched[rule.kind].append(rule.name)
```

编译流程先检查单篇 LLM cache 的 `content_hash` 是否匹配当前文章。匹配则使用 LLM 提取的 topic/method/tool/scenario，同时保留关键词规则里的 question 匹配；不匹配或缺失则走上述关键词兜底。文章文本由 title + summary + content 拼接。

## 图谱构建

- **节点类型**: Source（文章）+ Topic/Method/Tool/Scenario/Question（概念）
- **边类型**: HAS_TOPIC / USES_TOOL / USES_METHOD / HAS_SCENARIO / ANSWERS_QUESTION
- **边属性**: confidence="EXTRACTED", weight, source_file
- **社区检测**: networkx Louvain → 10 个社区，标签在 `community_labels` 中预定义
- **Graphify 导出**: to_json / to_html / to_wiki / to_canvas，但用的是自己的概念抽取，没调用 Graphify 官方的 Claude 子代理抽取流程

## 问答检索流程 (kb_agent_context.py)

1. 分词: 中文 n-gram 滑窗 (2-6字, 最多48个词) + 拉丁词
2. 三路并行检索:
   - **精炼答案** (refined_answers/): 只有 8 个，全部手写 BLUEPRINTS
   - **文章全文搜索**: SQLite LIKE 匹配，按命中词数排序
   - **官方 Graphify 专题** (official_graphify/): 备选
3. 合并 Top N → 输出上下文给 LLM

**问答是纯只读，不回写知识库。** 没有 INSERT/UPDATE/写文件操作。

## 已知瓶颈（问答效果差的根因）

### 瓶颈 1: Schema 封闭列表，无法发现新概念
77 条规则是穷举式。新工具（如 Gamma AI）不在 rules.json 里就永远不会被提取。
→ 问"有哪些 PPT 工具"时，答案只覆盖已知工具。

### 瓶颈 2: 关键词匹配太粗
- "PPT Master" 只有 2 个关键词 ["ppt master", "ppt-master"]，"PPTmaster" 就漏了
- "可编辑" 太泛，大量无关文章被命中
- 无同义词、无模糊匹配

### 瓶颈 3: 精炼答案只有 8 个手写
`refine_llmwiki_answers.py` 的 BLUEPRINTS 是硬编码。新问题全靠全文搜索 + LLM 现场生成。

### 瓶颈 4: 无向量检索
SQLite LIKE + 关键词。"制作 PPT 有多少种方法" 和 "PPT 生成方案" 是两套关键词。
没有 embedding 相似度。

## 优化路径（按投入产出比排序）

### 优化 1: LLM 提取替代关键词匹配（已接入基础版）
已新增 `scripts/wxfav extract-llm`、`scripts/wxfav build-entity-registry`、`config/extraction_schema.json`。编译阶段会读取 LLM cache；缺失时自动回退关键词规则。

下一步重点：

- 跑 100 篇 PPT 试点并抽检工具/方法准确率。
- 根据误报调整 `llm_extract_articles.py` 里的 `SYSTEM_PROMPT`。
- 全量运行后再评估是否需要 LLM 批量确认 aliases。

### 优化 2: 向量检索层
在 `kb_agent_context.py` 加 embedding 相似度检索。
- 可用 sentence-transformers 本地跑
- 或用 API embedding

### 优化 3: 动态精炼答案
改 `refine_llmwiki_answers.py` → 按需生成：检索相关文章 → LLM 现场归纳（方法列表 + 用法 + 独特之处 + 来源）。
替代手写 BLUEPRINTS。

### 优化 4: Microsoft GraphRAG（重方案）
- GitHub: `microsoft/graphrag`
- LLM 逐篇提取实体 → 社区检测 → 社区摘要 → 全局问答
- 能彻底解决提取问题，但侵入性强（需替换编译管线）
- 建议先做优化 1+3，效果不够再考虑

## 版本状态 (2026-07-07)

| 组件 | 当前 | 最新 | 落后 |
|---|---|---|---|
| Graphify (safishamsi/graphify) | v0.8.16 | v0.9.8 (v8 branch) | 487 commits |
| Microsoft GraphRAG | 未安装 | v2.x+ | 需全新安装 |
| LLM Wiki (Karpathy) | 自建实现 | 参考 karpathy/llm-wiki | — |

注意: Graphify 远程主分支是 `v8`。版本检查时要用 `origin/v8`。

## 外部项目参考

| 项目 | GitHub | 核心思路 |
|---|---|---|
| LLM Wiki | karpathy/llm-wiki | 把知识编译成 Topics/Methods/Tools/Questions 互联 Wiki |
| GraphRAG | microsoft/graphrag | LLM 提取实体→社区检测→社区摘要→全局问答 |
| Graphify | safishamsi/graphify | 代码/知识图谱导出 + 可视化 (你项目只用导出格式) |
| G-Brain | ❌ 不存在 | 未找到 Gary Tan 开源的此类项目 |
