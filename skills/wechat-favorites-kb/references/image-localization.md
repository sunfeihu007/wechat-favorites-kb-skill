# 微信文章图片本地化

## 背景

Obsidian 里图片显示不出来时，常见原因是文章 Markdown 保留了微信 CDN 链接（如 `mmbiz.qpic.cn`）。微信 CDN 对请求头有要求，直接由 Obsidian 加载容易返回 403。`scripts/backfill_article_images.py` 会带 `Referer: https://mp.weixin.qq.com/` 下载图片到本地，并把文章里的图片链接改成相对路径。

## 推荐执行顺序

```bash
cd "${WECHAT_FAVORITES_KB_ROOT:-/Users/hiyees/Documents/微信收藏夹整理}"

# 小批量验证
scripts/wxfav image-backfill --limit 5

# 全量历史补抓
scripts/wxfav image-backfill --all --workers 4

# 重建索引，让改写后的正文进入检索库、LLM Wiki 和 Graphify
scripts/wxfav index
scripts/wxfav compile-kb --full
```

图片会保存到每篇文章同目录的 `assets/fav-<收藏ID>/` 下。失败明细在 `metadata/image_backfill_report.json`。

## 夜间任务接入

`scripts/wxfav-nightly.sh` 的顺序必须保持为：

1. `scripts/wxfav refresh-source --decrypt-current`
2. `scripts/wxfav sync ...`
3. `scripts/wxfav image-backfill --recent-days "$RECENT_DAYS"`
4. `scripts/wxfav index`
5. `scripts/wxfav compile-kb --full`

原因：`sync` 可能重抓最近文章并覆盖已本地化链接，图片本地化放在 sync 后可以自动补回。

可用环境变量：

| 变量 | 默认 | 作用 |
|---|---:|---|
| `WXFAV_BACKFILL_IMAGES` | `1` | 设为 `0` 可临时关闭 nightly 图片本地化 |
| `WXFAV_IMAGE_WORKERS` | `4` | 图片下载并发 |
| `WXFAV_RECENT_DAYS` | `14` | nightly 处理最近 N 天文章 |

## 常用命令

| 命令 | 作用 |
|---|---|
| `scripts/wxfav image-backfill --dry-run --limit 10` | 预览，不下载、不改写 |
| `scripts/wxfav image-backfill --all --workers 4` | 全量补抓 |
| `scripts/wxfav image-backfill --recent-days 14` | 只处理最近被同步/改动的文章 |
| `scripts/wxfav image-backfill --restore --all` | 按 `images.json` 把本地路径改回原始 CDN 链接 |
| `scripts/wxfav image-backfill --include-links --limit 20` | 连普通 `[文字](qpic链接)` 也本地化 |

## 设计要点

- 文件名使用 URL 的 SHA1 前 10 位，重复运行可复用已下载文件。
- 扩展名优先取 URL 的 `wx_fmt=` 参数，其次取响应 `Content-Type`。
- 每篇文章的 `assets/fav-<收藏ID>/images.json` 记录本地文件到原始 URL 的映射，是 `--restore` 的依据。
- 响应小于 100 字节或返回 HTML 时视为失败，记录到报告，不写坏文件。
- 脚本处理 Markdown 图片、HTML `<img src="...">` 图片；普通链接默认保留，除非加 `--include-links`。
