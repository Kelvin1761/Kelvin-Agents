# EXP-20261129-10 協議：SGM 揀腳改用 C（MS2 聯合機率最高）上線＋現行 B2 做 shadow，真報價 forward

- **日期**：2026-11-29（喺上線同任何 C 數據之前 commit）
- **平台**：NBA
- **決定人**：Kelvin（2026-11-28「yes SGM 改用 C 公式」，2026-11-29「go」）。佢 11-25 定咗「NBA SGM 唔再開研究」，今次係佢親自重開。
- **背景**：EXP-20261127-42 事後回測（11-12…11-26，85 場）：C 全中 44.7% 對 B2 32.1%（只 C 中 12、只 B2 中 2），但 C 揀平啲（腳價相乘 2.12 對 2.45），
  冇真 SGM 報價，盈利講唔到。
- **風險級別**：B（改揀注規則）。Terra 實作、Sol 覆核、Opus 收貨。

## 上線咩
1. **C 揀腳**（新規則 `banker-c-ms2-v1`）：用 B2 同一個候選池（`banker.pool`，STRICT 先、冇組合先 FALLBACK），每個池取頭 25 條腿，
   喺所有 2–4 腳組合入面揀 **MS2（`p_final`）聯合機率最高** 嘅一個；要過 `banker.allowed()`、每隊最多 3 腳、腳價相乘喺該池嘅目標範圍
   （`lo ≤ 相乘 ≤ hi × TOLERANCE`）。同分：腳少優先，再揀相乘高。實作同 `patches/nba_sgm_ms2/replay.py` 嘅 `alternative()` 一樣。
2. **出注**：C 組合要 Sportsbet **真 SGM 報價**驗證有效而且 **≥2.0**（同而家一樣）；C 嘅停損唔暫停。
3. **停損分開**：C 用新 policy `banker-steady-c-ms2-v1`，S1／S2／S3 規則同 B2 一樣（−10u；60 注 ROI 上限 <0；40 注審查），**由 C 上線嗰日由零開始**，
   狀態檔分開。B2（`banker-steady-b2-v1`）而家 S1 暫停中，照舊唔會自己恢復。
4. **B2 做 shadow**：每場照揀 B2 組合、照攞真報價，寫入 sidecar（`research_shadow`），唔上 dashboard 主卡、唔入 SGM ROI、唔發 Telegram。
5. **Dashboard**：SGM 主卡同追蹤跟 C；標籤「SGM 公式 C（MS2 聯合機率最高）」＋tooltip 寫明 EXP 同 B2 shadow。SGM 仍然係 `TRACK_ONLY`，唔入合共累計，唔發 Telegram（`SGM_TELEGRAM` 唔郁）。
6. 朝早 final refresh 換單邏輯照舊，但比較嘅係 C 組合。

## Forward（真報價）
- **母體**：第一個 sidecar 寫住 C 規則嘅 21:00 production 快照起（數據定義上線日，唔估日子）；每場每個 arm 一個組合。
- **每個 arm 嘅「注」**：該 arm 組合有效真報價 ≥2.0 就算一注（**唔理停損暫停**，兩邊一樣計），平注 $1，結算規則同而家 dashboard SGM 追蹤（`nba_tracking`）一模一樣（包括 void 腳點處理），兩個 arm 用同一套。
- **主指標**：Δ = ROI(C) − ROI(B2)；按日 cluster bootstrap 2,000 次，seed 20261129。
- **夠數**：≥60 個比賽日 **而且** C ≥150 注；用到夠數嗰日為止，判一次，結果凍結，Telegram primary 推一次。未結算齊嘅日子要等（最多 3 日，之後當 void 剔走），同 EXP-20261127-41 修訂 1 一樣。
- **判決**：CI 下限 >0 → C 盈利較好；CI 上限 <0 → C 較差，建議退返 B2（Kelvin 決定）；跨零 → 冇分別，C 照留（Kelvin 已揀 C）。
- **次要（只報告）**：每個 arm 嘅報價 ≥2.0 比率、平均報價、全中率、單腳命中、各自 ROI 同 CI、報價 ÷ 腳價相乘（Sportsbet 扣幾多）。
- **功效（預先講明）**：C 平均腳價相乘 2.12，好多組合報價會低過 2.0；估計每日約 2–4 注 → 60 日約 150–250 注。ROI 差嘅 CI 半闊大約 ±25–30pp，**只捉得到好大嘅差距**。
  呢個測試主要係睇 C 會唔會明顯蝕多過 B2，唔係證明 C 賺錢。

## 洩漏檢查
- 兩個 arm 用同一份 21:00 輸入同同一刻報價；C 嘅規則喺今日之前定死；判決只用上線後數據。EXP-20261127-42 嘅事後數據唔入母體。

## 唔准
- 唔准改門檻、改窗、改規則再判；唔准提早停。改 C 規則 = 開新版本。

## 修訂 1（2026-11-29 晚，上線同任何 C 數據之前；Sol 四輪覆核後）
- **上線日**：第一個 C 嘅 21:00 production run = 2026-11-30 晚（target_date 2026-12-01）。11-29 晚嗰輪（target 11-30）仍然係 B2。
  朝早 final refresh 只可以更新同一規則嘅紀錄：B2 production 嘅場次唔會被 C refresh 改寫或者新增 C 紀錄，停損跟 production 嘅規則。
- **母體**：逐場揀最早、開波前、通過 dashboard 發佈驗證嘅 production 快照（21:00 部分＋21:45 補場都收）；排除 `no_prediction`；只有含 C 規則場次嘅日子計入；START = 第一日有 C 場次。
- **結算**：同 dashboard SGM 結算一樣（任何一腳 void = 成張 void），但 forward 要等晒每隻腳有結果先計（一腳輸、一腳未結算 = 等，唔先記 −1u）；
  過咗 target 日＋3 日（悉尼時間，按 `settled_at`）仍未結算嘅注剔走，之後補返都唔再計。
- **停損**：C policy 只計每隻腳都有結果嘅組合，避免「一腳輸先記 −1u、之後另一腳 void」留低錯誤暫停。
- **報價**：C 先報；B2 同腳就共用報價，唔同先第二次報；任何報價錯誤（缺欄、None）= 嗰邊 NO BET，唔會令場次分析失敗。B2 shadow 唔出 dashboard feed。

## 修訂 2（2026-11-29 21:45，11-30 比賽開波同朝早 refresh 之前；Kelvin「can we use it for tonight's analysis for tmr's games」）
- C 已經喺 e63a4307 上線（21:39 activated）。11-29 21:07 嗰份 production（target 11-30）係 B2。
- **切換日例外**：朝早 final refresh（06:30 起，用 C）可以**單向**取代 B2 21:00 嘅 SGM 注單（腿唔同先換；B2 NO BET 嘅場次 C 可以新增紀錄），
  紀錄改用 C 規則同 C 停損 policy；C 注單永遠唔會被 B2 refresh 取代。**只限 target 2026-11-30、只限 final_refresh**（`nba_tracking.SGM_SWITCH_DAY`）；C 朝早 NO BET 唔會作廢原本嘅 B2 注單（Sol 覆核）。SGM 唔發 Telegram，精選唔跟朝早更新（凍結 21:00），所以唔會重發精選 card。
- **Forward（SC）唔變**：母體只用 production 快照，11-30 嘅 production 係 B2 → 11-30 唔計；START 仍然係第一日有 C production 場次 = 12-01。
  11-30 嘅 C 朝早注單只喺 dashboard 追蹤同 C 停損入面出現。
- C 停損由 11-30 嘅 C 朝早注單開始計（只計每隻腳都有結果嘅組合）。
