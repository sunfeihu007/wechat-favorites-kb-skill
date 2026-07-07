# wechat-cli 工具限制与替代查询模式

## wechat-cli favorites 支持的参数

`wechat-cli favorites` 只支持：
```
--limit INTEGER          返回数量
--type [text|image|article|card|video]   按类型过滤
--query TEXT             关键词搜索
--format [json|text]     输出格式
```

**不支持 `--id`。如果尝试 `wechat-cli favorites --id <id>` 会报错。**

## 按 ID 查询单篇收藏

### 方法一：reports/data.json

```python
import json
with open('reports/data.json', 'r', encoding='utf-8') as f:
    data = json.load(f)
# data 是 dict，items 数组
item = next((x for x in data['items'] if x['id'] == target_id), None)
# 字段：id, type, type_name, source, timestamp, title, desc, link, thumb, tags
```

### 方法二：直接查 SQLite

```bash
sqlite3 raw/favorite_decrypted.db "SELECT content FROM fav_db_item WHERE local_id = <id>;"
```

数据库表结构：`fav_db_item(local_id, server_id, type, update_seq, flag, update_time, version, content, source_id, sync_status, upload_status, fromusr, fromusr_id, ...)`

`content` 字段是 XML，包含文章详情。可用 Python 解析提取标题和 URL。

## 原始文章 Markdown 存储路径

已抓取的全文存在：
```
raw_articles/YYYY/YYYY-MM-DD fav-<id> <title>.md
```

例如：`raw_articles/2026/2026-06-01 fav-3926 北京户口含金量下跌.md`

## 实践要点

- 要获取收藏链接时，`wechat-cli favorites --limit N` 只能返回摘要（无完整 URL），必须通过 `reports/data.json` 或数据库查询获取 `link` 字段。
- 对于今天新增但尚未夜间同步的收藏，数据库快照中没有，只能等待下次同步或手动运行 `scripts/wxfav refresh-source --decrypt-current`。