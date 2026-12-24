#!/usr/bin/env python3
"""影低 dashboard 每一頁並量度版面，用嚟證明純樣式改動冇改到內容。

  ui_snapshot.py capture --html <index.html> --out <dir>
  ui_snapshot.py compare <before> <after>     # 有問題 exit 1

時鐘固定、外部請求全部封鎖（只放行 Google Fonts），所以同一份 HTML 影兩次結果一樣。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

WIDTHS = {1440: 900, 1024: 768, 390: 844}
MAX_GROWTH = 1.10
MIN_FONT = 12
FONT_HOSTS = ("https://fonts.googleapis.com/", "https://fonts.gstatic.com/")

# 會跟住砌版時間行嘅字，唔算內容改動。
CLOCK = re.compile(r"\d+/\d+/\d{4} [上下]午[\d:]+|[\d.]+ (?:鐘|分鐘)前")

PAGES = {
    "hk-home": "showSport('hkjc')",
    "hk-race": "showSport('hkjc');showRace(1)",
    "hk-featured": "showSport('hkjc');showFeatured()",
    "hk-timeline": "showSport('hkjc');showTimeline()",
    "hk-roi": "showSport('hkjc');showROI()",
    "hk-trial": "showTrial('hkjc')",
    "hk-insights": "showSport('hkjc');showInsights()",
    "au-home": "showSport('au')",
    "au-race": "showSport('au');showRace(1)",
    "au-featured": "showSport('au');showFeatured()",
    "au-timeline": "showSport('au');showTimeline()",
    "au-roi": "showSport('au');showROI()",
    "au-trial": "showTrial('au')",
    "nba-today": "showSport('nba');setSportsTab('history')",
    "nba-featured": "showSport('nba');setSportsTab('featured')",
    "nba-archive": "showSport('nba');setSportsTab('archive')",
    "tennis-today": "showSport('tennis');setSportsTab('history')",
    "tennis-archive": "showSport('tennis');setSportsTab('archive')",
    "tennis-bets": "showSport('tennis');setSportsTab('bets')",
    "tennis-roi": "showSport('tennis');setSportsTab('roi')",
    "portfolio": "showSport('portfolio')",
}

MEASURE = r"""() => {
  const main = document.querySelector('#app-main');
  const seen = [], small = {}, faint = {}, cut = {};
  const rgba = c => { const v = (c.match(/[\d.]+/g) || []).map(Number); return v.length < 3 ? [0, 0, 0, 0] : [v[0], v[1], v[2], v[3] ?? 1]; };
  const mix = (a, b, k) => a.map((x, i) => x * k + b[i] * (1 - k));
  const lum = c => { const [r, g, b] = c.map(x => (x /= 255) <= .03928 ? x / 12.92 : ((x + .055) / 1.055) ** 2.4); return .2126 * r + .7152 * g + .0722 * b; };
  // 對比：逐層向上疊底色同透明度；有漸變底就跳過（量唔準）。
  const contrast = el => {
    const layers = [];
    let fade = 1;
    for (let n = el; n; n = n.parentElement) {
      const s = getComputedStyle(n), c = rgba(s.backgroundColor);
      if (s.backgroundImage !== 'none') return null;
      fade *= Number(s.opacity);
      if (c[3] > 0) layers.push(c);
      if (c[3] === 1) break;
    }
    const bg = layers.reduceRight((acc, c) => mix(c.slice(0, 3), acc, c[3]), [255, 255, 255]);
    const f = rgba(getComputedStyle(el).color);
    const a = lum(mix(f.slice(0, 3), bg, f[3] * fade)), b = lum(bg);
    return (Math.max(a, b) + .05) / (Math.min(a, b) + .05);
  };
  let minFont = 99;
  for (const el of document.querySelectorAll('body *')) {
    if (el.closest('svg,script,style,noscript') || !el.getClientRects().length) continue;
    if (![...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim())) continue;
    // 切字：文字闊過自己個格（蓋住隔籬），或者俾外層切走超過四成。
    const range = document.createRange();
    range.selectNodeContents(el);
    const box = range.getBoundingClientRect(), own = el.getBoundingClientRect();
    let left = box.left, right = box.right;
    for (let n = el; n && n.id !== 'app-main'; n = n.parentElement) {
      if (getComputedStyle(n).overflowX !== 'hidden') continue;
      const r = n.getBoundingClientRect();
      left = Math.max(left, r.left); right = Math.min(right, r.right);
    }
    const oneLine = box.height < parseFloat(getComputedStyle(el).fontSize) * 2.2;   // 多行字行尾標點會凸出少少，唔算
    const spill = oneLine && getComputedStyle(el).display !== 'inline' && box.right > own.right + 2 && right > own.right + 2;
    if (box.width > 0 && (spill || (right - left) / box.width < .6)) {
      const k = el.getAttribute('class') || el.tagName;
      cut[k] = [(cut[k] ? cut[k][0] : 0) + 1, el.textContent.trim().slice(0, 20)];
    }
    const size = parseFloat(getComputedStyle(el).fontSize);
    seen.push(size);
    if (size < minFont) minFont = size;
    if (size < 12) { const k = el.className || el.tagName; small[k] = (small[k] || 0) + 1; }
    const ratio = contrast(el);
    if (ratio !== null && ratio < 4.5) {
      const k = (el.getAttribute('class') || el.tagName) + ' ' + getComputedStyle(el).color;
      faint[k] = [Math.round(ratio * 100) / 100, (faint[k] ? faint[k][1] : 0) + 1, el.textContent.trim().slice(0, 20)];
    }
  }
  return {
    text: main.innerText.replace(/\s+/g, ' ').trim(),
    height: document.documentElement.scrollHeight,
    overflow: document.documentElement.scrollWidth > document.documentElement.clientWidth,
    min_font: minFont,
    sizes: [...new Set(seen)].sort((a, b) => a - b),
    small,
    faint,
    cut,
  };
}"""


PLACEHOLDER = ('<svg xmlns="http://www.w3.org/2000/svg" width="40" height="40">'
               '<circle cx="20" cy="20" r="16" fill="#94a3b8"/></svg>')


def _offline_route(route):
    """外部圖片用灰色圓形代替（保留綵衣佔位），其他外部請求一律封鎖。"""
    request = route.request
    if request.url.startswith(("file:", "data:", "blob:", *FONT_HOSTS)):
        route.continue_()
    elif request.resource_type == "image":
        route.fulfill(status=200, content_type="image/svg+xml", body=PLACEHOLDER)
    else:
        route.abort()


def capture(html: Path, out: Path, pages: list[str]) -> None:
    from playwright.sync_api import sync_playwright

    out.mkdir(parents=True, exist_ok=True)
    url = html.resolve().as_uri()
    metrics: dict[str, dict] = {}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for width, height in WIDTHS.items():
            ctx = browser.new_context(viewport={"width": width, "height": height},
                                      reduced_motion="reduce", timezone_id="Australia/Sydney")
            ctx.route("**/*", _offline_route)
            page = ctx.new_page()
            page.clock.set_fixed_time("2026-12-24T14:00:00+11:00")
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(url)
            page.evaluate("document.fonts.ready.then(() => 1)")
            for name in pages:
                errors.clear()
                page.evaluate(PAGES[name])
                page.wait_for_timeout(500)
                page.evaluate("document.querySelectorAll('#app-main details').forEach(d => d.open = true)")
                page.wait_for_timeout(300)
                key = f"{name}-{width}"
                metrics[key] = {**page.evaluate(MEASURE), "errors": list(errors)}
                page.evaluate("window.scrollTo(0, 0)")
                page.screenshot(path=str(out / f"{key}.png"),
                                clip={"x": 0, "y": 0, "width": width,
                                      "height": min(metrics[key]["height"], 5000)}, full_page=True)
            ctx.close()
        browser.close()
    (out / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"✅ {len(metrics)} 版面 → {out}")


def compare(before: Path, after: Path, allow_small: bool) -> int:
    old = json.loads((before / "metrics.json").read_text(encoding="utf-8"))
    new = json.loads((after / "metrics.json").read_text(encoding="utf-8"))
    bad = 0
    for key in sorted(old):
        a, b = old[key], new.get(key)
        why = []
        if b is None:
            why.append("冇影到")
        else:
            if CLOCK.sub("", a["text"]) != CLOCK.sub("", b["text"]):
                why.append("文字或次序變咗")
            if b["overflow"] and not a["overflow"]:
                why.append("新增左右碌")
            if key.endswith("-390") and b["height"] > a["height"] * MAX_GROWTH:
                why.append("手機版長多過 10%")
            if len(b["errors"]) > len(a["errors"]):
                why.append(f"新錯誤 {b['errors'][:1]}")
            for cls, (count, sample) in b["cut"].items():
                if count > a["cut"].get(cls, [0])[0]:
                    why.append(f"切字 {cls}×{count}「{sample}」")
            if not allow_small and b["min_font"] < MIN_FONT:
                why.append(f"最細字 {b['min_font']:.1f}px {list(b['small'])[:4]}")
        growth = f"{(b['height'] / a['height'] - 1) * 100:+.1f}%" if b else ""
        print(f"{'❌' if why else '✅'} {key:22} {a['height']:>6}px {growth:>7} {'；'.join(why)}")
        bad += bool(why)
    print(f"\n{bad} 個版面有問題" if bad else "\n全部通過")
    return 1 if bad else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    cap = sub.add_parser("capture")
    cap.add_argument("--html", type=Path, required=True)
    cap.add_argument("--out", type=Path, required=True)
    cap.add_argument("--page", action="append", choices=list(PAGES))
    cmp_ = sub.add_parser("compare")
    cmp_.add_argument("before", type=Path)
    cmp_.add_argument("after", type=Path)
    cmp_.add_argument("--allow-small", action="store_true", help="唔查 12px 下限（改動前嘅基準用）")
    args = parser.parse_args()
    if args.cmd == "capture":
        capture(args.html, args.out, args.page or list(PAGES))
        return 0
    return compare(args.before, args.after, args.allow_small)


if __name__ == "__main__":
    sys.exit(main())
