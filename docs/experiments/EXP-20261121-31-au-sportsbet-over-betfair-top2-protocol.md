# EXP-20261121-31 Sportsbet 價明顯高過 Betfair 係咪訊號？（AU 頭兩選，紙上 forward，預先登記）

- 日期：2026-11-21　平台：AU　狀態：**forward 進行中（盲測）**
- 提出：Kelvin 2026-11-21「could that be a signal when sportsbet odds is higher than betfair? … only looking at top 2」
- Code：`.agents/skills/au_racing/au_daily_auto/au_sb_betfair_forward.py`；排程 `step_sb_betfair_forward`（evening，每晚）；
  追蹤表 `au_forward_tracker.FORWARD_TESTS["sb_over_betfair"]`

## 背景

- EXP-20261104-10：模型對市場冇額外資訊；EXP-20261105-01：同一批注 Sportsbet −15%、BSP ≈ 打和，差距全部係抽水。
- 所以如果有 edge，只可能嚟自「Sportsbet 定價慷慨過 sharp 市場」，唔係嚟自模型揀馬。
- BSP 開跑先知 → 回測用 BSP 做篩選係前視。只可以用落注嗰刻嘅 Betfair 即時價（`betfair_odds_history.json`，11-17 起有記錄）。

## 設計（睇任何賽果之前定死）

| 項目 | 規則 |
|---|---|
| 群體 | 每場模型頭兩選（`au_betting.top_two`），唔設 2.0 門檻 |
| 凍結點 | 賽日**第一個**早更 Sportsbet 快照（`morning-refresh`／`morning-rebuild`，過入錯場守衛 `odds_quality.outside_field`） |
| Betfair 價 | ±30 分鐘內最近嘅 Betfair 早更快照，按馬名（字母數字小寫）配對；位賠 > 獨贏 = 壞價，唔用 |
| 凍結 | 寫入 `work/au-sb-betfair-forward-picks.jsonl`，之後唔改 |
| 高價組 | Sportsbet 位賠 ÷ Betfair 位賠（未扣佣金）≥ **1.10** |
| 結算 | Sportsbet 位注 1u，凍結嘅位賠；派位數同落注單（`au_reflect_notify.places_paid`）；遲退出 = 退注、未有賽果唔計 |
| 樣本 | 高價組 **1,000** 注已結算先判一次，判完凍結 |
| P1 | 高價組 ROI 95% CI 下限 > 0 |
| P2 | 高價組 − 其餘 ROI 差 95% CI 下限 > 0 |
| 判決 | P1 同 P2 都過 = PASS；否則 REJECT。Bootstrap 按賽日抽，2,000 次，seed 20261121 |
| 次要（只報唔判） | 比例分段 ≤0.9／0.9–1.0／1.0–1.1／>1.1 嘅位注 ROI；高價組獨贏 ROI |
| 盲測 | 未夠數只報數量（凍結、配對、結算、高價組注數），**唔報 ROI** |

### 門檻點樣定（只用賽前價錢）

初次運行（2026-11-21，11-18→11-21 共 434 匹有配對）：位賠比例中位 1.06，74% > 1；獨贏比例中位 1.02，77% > 1。
即係「Sportsbet 高過 Betfair」係常態（早上 Betfair 盤薄、back 價偏低），本身冇篩選作用，所以門檻定 1.10 ≈ 最高四分一。
定門檻時冇睇過任何賽果或 ROI。

## 限制

- Betfair 早上流動性薄，價唔一定落得到；判決係 Sportsbet 位注 ROI，唔係 Betfair。
- 落注單實際時間可能遲過凍結點；凍結用第一個早更係為咗唔可以揀價。
- PASS 都唔會自動落注；點用由 Kelvin 決定。dashboard forward 面板 Kelvin 延後咗（2026-11-20），進度經 forward tracker Telegram。

## 附加（2026-11-25，唔改主判決）：落唔落到注
Kelvin 第三輪升級第 2 項（Astra 提出：紙上價差唔等於落到）。結算時多兩個賽前欄位，判決點另報「落得到子集」：
- `sb_place_next`／`persisted`：凍結後**最少 20 分鐘**嗰張早更 Sportsbet 快照，仲係 ≥ 1.10 倍 Betfair 先算維持到
  （幾十秒後嘅 `morning-rebuild` 係同一份價，唔計）。
- `bf_place_winners` vs `sb_places_paid`／`terms_match`：Betfair 位置盤 numberOfWinners（記錄器，`au_bsp.place_terms`）同 Sportsbet 派位數。
- 落得到子集 = 高價組 ∩ 價維持 ∩ 位置規則一樣；冇數據嘅唔計入（唔當落到）。主判決 P1／P2 照舊。
- 加入時（只數量、冇睇賽果）：高價組 185 匹；20 分鐘後價冇咗 18（10%）；位置規則唔同 39（21%）；落得到 128（69%）。
- 仲未計：Sportsbet 對贏錢帳戶限注／封戶（軟莊風險）—— 紙上量唔到，真錢之前要考慮。

## 修正（2026-12-27，I363，唔改判決規則、門檻同已凍結紀錄）：排名同價對時
- 問題：每晚凍結時 `top_two` 讀**當刻**分析檔，但價係賽日第一個早更；排名之後重出過，就配咗遲過個價嘅排名（落注嗰刻拎唔到）。
- 修正：新紀錄嘅頭兩選改由封存快照證明 —— manifest `created_at` ≤ 價時間、有封呢場、SHA 核實過嘅最後一份（`ranking_at`）。
  唔用檔案 mtime（分析檔之後會重寫，真資料試過 202 場變 0）。
- 證明唔到（冇快照、全部喺價之後、SHA 唔啱、manifest 時間讀唔到、外置碟冇插）→ 照原有做法讀現行分析檔，
  `rank_verified=false`＋`rank_check` 原因，照計入樣本，status `interim.rank_unverified` 報數量。
- 12-27 之前凍結嘅紀錄冇呢兩欄，唔補、唔重寫。建議判決時另列「已核實／未核實／修正前」三組數量（只附加，唔改 P1／P2）。
