# PPT article search when the remembered clue is inside screenshots

Use this when the user asks for a WeChat favorite article by a remembered example/case, especially PPT/slide tutorials, and plain full-text search does not find the clue.

## Why

Many PPT tutorial articles put the actual case text inside embedded screenshots. The Markdown/full-text index may only contain `![image](url)` links, so keywords like `教宗`, `梵蒂冈`, `Pope`, `Vatican`, `通谕`, or a slide title may not appear in SQLite or `scripts/wxfav search`.

## Search escalation pattern

1. Run the normal `scripts/wxfav search` queries first with Chinese synonyms and domain terms.
2. Query SQLite across `title`, `summary`, and `content` with expanded terms.
3. If the article class is known (e.g. `category='PPT 制作'`), list likely candidates by category and inspect a few high-probability Markdown files.
4. If keywords are not in text, extract image URLs from the candidate article set and OCR downloaded screenshots.
5. For bilingual clues, OCR/search both Chinese and English terms.

Useful term sets for the “教宗发布 AI 相关文告/神谕做成 PPT” type of clue:

- Chinese: `教宗`, `教皇`, `梵蒂冈`, `教廷`, `方济各`, `利奥十四`, `良十四`, `通谕`, `训谕`, `文告`, `宗座`, `天主教`, `人工智能伦理`, `AI伦理`
- English: `Pope`, `Vatican`, `Holy See`, `Francis`, `Leo XIV`, `papal`, `pontifical`, `Antiqua et Nova`, `Dignitas Infinita`

## Minimal OCR probe

```bash
cd "${WECHAT_FAVORITES_KB_ROOT:-/Users/hiyees/Documents/微信收藏夹整理}"
python3 - <<'PY'
import sqlite3, re, subprocess, hashlib
from pathlib import Path

conn = sqlite3.connect('metadata/fulltext_search.sqlite')
conn.row_factory = sqlite3.Row
rows = conn.execute("SELECT favorite_id,title,path,source_url FROM articles WHERE category='PPT 制作'").fetchall()
img_re = re.compile(r'!\[[^\]]*\]\((https?://[^)]+)\)|<img[^>]+src=["\'](https?://[^"\']+)')
outdir = Path('/tmp/wxfav_ppt_ocr'); outdir.mkdir(exist_ok=True)
keywords = ['pope','vatican','leo xiv','francis','antiqua','nova','holy see','pontifical',
            '教宗','教皇','梵蒂冈','教廷','方济各','利奥十四','通谕','训谕','文告','宗座']
for r in rows:
    p = Path(r['path'])
    if not p.is_absolute(): p = Path.cwd() / p
    if not p.exists(): continue
    text = p.read_text(errors='ignore')
    for m in img_re.finditer(text):
        url = m.group(1) or m.group(2)
        fp = outdir / (hashlib.md5(url.encode()).hexdigest() + '.png')
        if not fp.exists() or fp.stat().st_size < 1000:
            subprocess.run(['curl','-L','--max-time','12','-A','Mozilla/5.0','-o',str(fp),url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if not fp.exists() or fp.stat().st_size < 1000: continue
        # Requires tesseract language data appropriate for the clue; use chi_sim+eng if available.
        res = subprocess.run(['tesseract',str(fp),'stdout','-l','chi_sim+eng','--psm','6'], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=20)
        low = res.stdout.lower()
        if any(k.lower() in low for k in keywords):
            print('\nOCR_HIT')
            print('ID', r['favorite_id'])
            print('TITLE', r['title'])
            print('ARTICLE', r['source_url'])
            print('FILE', p)
            print('IMG', url)
            print('TEXT', ' '.join(res.stdout.split())[:800])
PY
```

If `chi_sim` is unavailable, do not record that as a durable limitation; install/enable Tesseract Chinese language data or ask before installing packages.

## Answering rule

When reporting candidates, include at least: 收藏 ID, title, author if known, publisher, original WeChat URL, and local Markdown path. State confidence if OCR/full-text evidence is incomplete.
