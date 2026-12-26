# EXP-20261202-03：NBA 大細盤精選 —— 剔走「模型市場分歧 ≥15pp」紙上 shadow（預先登記）

- **日期**：2026-12-02（喺任何 forward 數據判決之前 commit）
- **狀態**：進行中（forward）
- **來源**：EXP-20261202-02 H2 支持（1,536 腿，分歧大時 MS2 過度自信約 7pp，Holm p 0.0015）。Kelvin 12-02「開」。
- **arm**：現行精選規則（`nba_engine/featured.py` RULE、日上限、作廢規則全部照舊）；如果該注借用嘅 milestone 腿（ceil(ou_line)+，第一個開波前 production model_obs）|p_s2 − p_market| ≥ 0.15（p_market = 1／milestone 價），**剔走、唔替補**。純紙上，唔發、唔上 ROI 板、唔改 live 精選。
- **重建**：全部由 market ledger 開波前紀錄重建（同 EXP-20261120-60 v2 shadow 一樣做法）；起點 2026-12-03（之後新出嘅精選）。
- **主指標**：「被剔走嘅注」$1 平注 ROI（21:00 價、ledger 結算、void 唔計）。
- **檢查點**：被剔走注 60 注中期（只報）；**150 注終判一次**、結果凍結；`nba_forward_tracker` 自動評估＋Telegram primary。
- **判決**：按日 bootstrap 2,000 次（seed 20261203）被剔走注 ROI 95% CI —— 上限 < 0 = **建議上線**（剔走嘅真係蝕；Kelvin 決定）；下限 > 0 = REJECT（剔走咗會賺嘅注）；跨零 = 未有證據，照記。
- **次要（只報）**：保留注 ROI、全部注 ROI、逐 stat。唔准改 0.15 門檻、改窗、改起點救。
- 判決腳本：`docs/experiments/patches/nba_featured_disagree/evaluate.py`（Terra 實作，Opus 收貨）。

## 修訂 1（Opus 2026-12-02，Kelvin「冇 edge 都可以用嚟 avoid some bets」；喺任何 forward 數據之前 commit）
加兩個「避開」arm，同 H2 一齊做家族判決：
- **AV_H1（避開分鐘突變）**：精選注球員賽前近 3 場平均分鐘 − 近 10 場 ≥ 6 或比例 ≥ 1.25（同 EXP-20261202-02 H1 定義，ledger settlement 分鐘，只用目標日之前）→ 剔走。
- **AV_H3（避開前場主力缺陣籃板）**：REB 精選注，同隊有 21:00 production ESPN `Out` 而賽前籃板平均 ≥ 7（≥ 5 場）嘅隊友 → 剔走。
- 理由：精選揀 edge 最大嘅注 = 贏家詛咒；全腿冇偏差唔代表「被揀中」嘅呢類注冇問題。主指標同 H2 一樣：被剔走注 $1 平注 ROI。
- 判決：三個 arm（DS = H2、AV_H1、AV_H3）各自被剔走注滿 150 注判一次；按日 bootstrap 2,000 次 seed 20261203；三個一齊 Holm（單邊，方向 = 被剔走注 ROI < 0）。過 Holm 且 ROI CI 上限 < 0 = 建議上線該 arm（Kelvin 決定）。未滿 150 注嘅 arm 唔判。

## 修訂 2（Opus 2026-12-02，Kelvin「主力 returned 都會影響」；forward 數據前 commit）
- **AV_H4（避開主力復出）**：精選注球員係「復出主力」本人，或者佢嘅隊友（定義同 EXP-20261202-02 H4）→ 剔走。
- 加入同一個 Holm 家族（DS、AV_H1、AV_H3、AV_H4 四個），其餘判決規則不變。

## 修訂 3（Opus 2026-12-02，Kelvin「this apply to sgm as well」；SGM 復出 forward 0 日數據時 commit）
- **SGM_AV（次要，同 EXP-20261202-01 一齊判）**：用 EXP-20261202-01 同一批 C 正式注單（`nba_sgm_c` 凍結載入），每張注單標記「含任何一條 DS／AV_H1／AV_H3／AV_H4 腿」對「乾淨」。兩組各自報命中率同 $1 平注 ROI＋按日 bootstrap CI；夠數 = EXP-20261202-01 判決嗰陣（≥30 日＋≥100 注）。
- 判讀：如果「含避開腿」組 ROI CI 上限 < 0 而且差過乾淨組，就建議 SGM 揀腿加避開規則（要另開 RULE 版本＋forward；Kelvin 決定）。唔郁 SGM 現行揀腿。

## 修訂 4（Opus 2026-12-03 19:25，實作覆核時；forward 只有 3 注、未有任何判決）
- **Holm 凍結規則（次序無關）**：每個 arm 被剔走注第一次滿 150 注時，凍結佢自己嘅原始單邊 p 同 ROI CI（呢刻只報「原始 p、Holm 待定」）。Holm 只計一次：四個 arm 全部凍結，或者 2027-06-30（今季完），以較早者為準；未凍結嘅 arm 當 p = 1。建議上線 = 該 arm Holm 後顯著而且 ROI CI 上限 < 0。
- **中期**：每個 arm 第一次滿 60 注嗰刻凍結（唔係之後幾時跑就報幾多注），只報，另外照報逐 stat。
- **資料閘**：只用開波時間已知（唔係 `tip_unknown`）而且早過開波嘅 production `model_obs`／availability；開波時間未知 = 該注該 arm 標 unknown。
- **H4** 照 EXP-20261202-02 H4 原定義，唔加額外場數門檻。

## 修訂 5（2026-12-26）：SGM_AV 按模型版本分開

SGM_AV 跟 EXP-20261202-01 修訂 1，一樣按 `probability_model_id` 分開計、分開凍結。Kelvin 2026-12-26 喺雲端對話答「五件事全部照建議做」。四個精選 arm（DS、AV_H1、AV_H3、AV_H4）同 Holm 規則冇改。
