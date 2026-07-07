# wechat-cli 收藏批量统计模式

当用户要求统计某段时间的微信收藏量（如"近7天每天多少篇""上个月总计""按月汇总"）时使用。

## 核心命令

```bash
wechat-cli favorites --limit 800 > /tmp/wx_fav.json
```

`--limit` 按需调整（200 够一周，800 够一月，2000 够数月）。输出为 JSON，含 `favorites` 数组。

## 快速统计模板（Python）

```python
import json
from datetime import datetime
from collections import defaultdict

with open('/tmp/wx_fav.json') as f:
    data = json.load(f)

# 过滤文章类收藏（排除 type=8 等空收藏）
articles = [x for x in data['favorites'] if x.get('type') == '文章']

counts = defaultdict(int)
for a in articles:
    d = datetime.strptime(a['time'], '%Y-%m-%d %H:%M').date()
    counts[d] += 1

# 按天打印
for date, cnt in sorted(counts.items()):
    print(f"{date}: {cnt}")

print(f"总计: {len(articles)}")
```

## 按月汇总

```python
monthly = defaultdict(int)
for a in articles:
    d = datetime.strptime(a['time'], '%Y-%m-%d %H:%M')
    monthly[d.strftime('%Y-%m')] += 1

for m, cnt in sorted(monthly.items()):
    print(f"{m}: {cnt}")
```

## 汇总表格输出（用户偏好格式）

多月份对比时，用紧凑 markdown 表格展示，只列月份、总收藏、日均三列：

```
| 月份 | 总收藏 | 每日平均 |
|------|--------|---------|
| 2026-02 | 165 | 5.9 |
| 2026-03 | 406 | 13.1 |
| 2026-04 | 368 | 12.3 |
| 2026-05 | 725 | 24.2 |
| **合计** | **1664** | **14.0** |
```

**用户偏好**：
- 用户先说"给我列表"时才输出单篇详情；只说"统计""汇总""平均每天多少"时，优先给数字和表格，不要展开每篇标题。
- 用户确认过：统计多天数据时，用紧凑表格 + 每日数量即可。
- 当用户说"汇总列表汇报一下"时，用上述 markdown 表格格式呈现。
