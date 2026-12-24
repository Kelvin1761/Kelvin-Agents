# Dashboard UI Tokens Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 全站字體、顏色、圓角同間距由 `index.css` 一套共用設定控制，內容同次序不變。

**Architecture:** 直接改原有樣式嘅數值做 `var(--…)`，唔加新覆蓋層。新測試攔住寫死值；同一份固定資料影改前改後，比文字、闊度、高度同最細字。

**Tech Stack:** 靜態 HTML/CSS/JS、`node:test`、Python Playwright（系統 Python 3.9，Chromium 已裝）。

**Spec:** `docs/superpowers/specs/2026-12-24-dashboard-ui-tokens-design.md`

## Global Constraints

- 數值以 spec「標準」一節為準；例外以 spec「例外」一節為準。
- 唔改 render 出嚟嘅文字、次序、資料；唔改評分 code。
- 唔加新 `<style>` 區塊，唔用 `!important` 去壓。
- 每批 Kelvin 睇完改前改後圖先發佈（`./保存.sh`）。
- 執行方式：主 session 自己做（Kelvin 12-21：唔開 Claude 子代理）；設計屬顯示層。

## Review Focus

- 長馬名／長球員名：字放大後要換行，唔准切走或者撐闊頁面 → Task 1 `overflow`。
- 撳開咗嘅細節（馬卡、`<details>`）入面仍有細字 → Task 1 影相前全部展開再量一次。
- 空資料日（冇場次、讀檔失敗）：版面照出 → Task 2 用 `EMPTY_DASHBOARD_DATA` 現有測試。
- 已開跑嘅淡化卡：加深文字後仍分得出已開跑 → Task 3 人手核對澳洲首頁。
- 769–1160px 平板闊度：頂欄唔准疊 → Task 1 多影 1024px。

## Task 1: 固定資料影相同量度工具

**Files:** Create `Horse_Racing_Dashboard/scripts/ui_snapshot.py`

**Interfaces — Produces:** `ui_snapshot.py capture --html <index.html> --out <dir>` 寫 `<page>-<width>.png` 同 `metrics.json`（`{"<page>-<width>": {text, height, overflow, min_font, low_contrast, errors}}`）；`ui_snapshot.py compare <before> <after>` 有問題就 exit 1。

- [ ] `scripts/fetch_live_snapshot.py --output <scratch>/live.json`，`generate_static.py --from-snapshot` 砌 before 頁。
- [ ] capture：頁 = hk/au 各自 home、race、featured、timeline、roi、trial，加 nba、tennis 每個分頁、portfolio；闊度 1440／1024／390；固定時鐘；封鎖外部請求；race 頁將 `<details>` 全部展開。
- [ ] compare 條件：`text` 相同；`overflow` 係 false；390px 高度增幅 ≤10%；`errors` 冇新增；`min_font` ≥12（SVG 除外）。
- [ ] 同一份 before 影兩次，compare 必須 PASS（證明量度穩定）。

## Task 2: 字體大細同粗幼

**Files:** Modify `frontend/src/index.css`、`static_template.html`；Create `tests/test_style_tokens.mjs`

**Interfaces — Produces:** `--text-xs … --text-3xl`（12/13/14/15/16/18/22/28）、`--text-hero: 2.25rem`、`--weight-regular: 400`、`--weight-label: 600`、`--weight-strong: 700`。

- [ ] 寫失敗測試：兩個檔嘅 `font-size:` 只准 `var(--text-*)`／`inherit`／列名例外；`font-weight:` 只准 `var(--weight-*)`／`inherit`；例外只有讀檔失敗後備畫面。
- [ ] `node --test tests/test_style_tokens.mjs` → FAIL。
- [ ] 用一次性 script（留喺 scratchpad）照 spec 對照表換；`em`、`clamp()`、`font:` 簡寫逐個人手改；SVG `font-size="…"` 屬性不變。
- [ ] h1 → `--text-2xl`，分段標題 → `--text-xl`，卡標題 → `--text-lg`，按 render 出嚟嘅角色核對。
- [ ] 測試 → PASS；commit。

## Task 3: 文字、賺蝕同評級顏色

**Files:** Modify 同上三個檔

- [ ] 寫失敗測試：由 `index.css` 讀 token，計對比 ≥4.5：淡字對 `#ffffff/#f3f4f7/#eceef3`；up/down 對白底、頁底、自己淺底；12 個評級對自己底色。`--color-text-soft` 同 `--color-text-muted` 值相同。
- [ ] 改 token；將寫死嘅灰字、賺蝕綠紅換做 token。綵衣、球衣、國旗、圖表色不變。
- [ ] 加上限測試：非例外色碼種類唔准多過改完之後嘅數。
- [ ] 測試 → PASS；影 after、compare → PASS；逐頁睇圖；`package.json` test 加新檔；`run_tests.sh`、`./檢查.sh`；commit、push 分支。
- [ ] **交改前改後圖畀 Kelvin；佢批咗先 `./保存.sh`，之後 Telegram。**

## Task 4（第二批）: 圓角同間距

- [ ] 測試擴大：`border-radius` 只准 `var(--radius-*)`、`50%`、`0`、`inherit` 或者 <6px；1 個值對應：6–10 → `--radius-s`，11–16 → `--radius-m`，18–28 → `--radius-l`，≥99 → `--radius-full`。
- [ ] 頁邊、分段、大卡、內層卡嘅 `padding`／`gap`／`margin` 換 `--space-*`；390px 每頁內容左邊 = 16px（Task 1 加量度 `left`）。
- [ ] compare、睇圖、全套測試、Kelvin 睇圖、發佈。

## Task 5（第三批）: 收尾

- [ ] 試驗頁標題同日期選單用共用樣式；「晨操狀態」疊字（I210）加 390px 不重疊測量；數字欄加 `font-variant-numeric: tabular-nums` 同靠右。
- [ ] 只刪已證明冇 class 對應嘅舊樣式（template、`nba_dashboard_text.js`、generator 同測試都搵唔到）。
- [ ] compare、睇圖、全套測試、Kelvin 睇圖、發佈；K169／I210 更新。
