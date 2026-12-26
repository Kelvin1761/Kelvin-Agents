# EXP-20261202-01：SGM 穩膽（C 公式）應唔應該復出 —— forward（預先登記）

- **日期**：2026-12-02（喺任何判決之前 commit）
- **狀態**：進行中（forward）
- **決定人**：Kelvin（12-02：「restart the forward for SGM 穩膽 and start tracking to see if we should bring it back; the performance seems strong since formula C」）
- **背景**：SGM 11-16 起只追蹤（唔發 Telegram、唔入 ROI 合計）。11-30 改用 C 公式（EXP-20261129-10）。開登記時 C 正式注 21 注已結算：14 中 6 唔中 1 作廢，+10.9u（約 +54%）—— **3 日、樣本極細，唔可以當證據**；B2 11-15…11-29 大致輸。
- **母體**：重用 EXP-20261129-10 凍結載入（`nba_sgm_c/evaluate.py`）：production 21:00 C 注單、開波前 Sportsbet 真報價 ≥2.0、2–4 腳、grace 3 日核實結算；由 2026-11-30 起（實際第一個 21:00 production C 注單係 12-01：11-30 嗰批 C 係切換日朝早 refresh 出，凍結載入只認 production，所以唔計）。進度會落後約 3 日（等結算 grace）。
- **主指標**：C 注單 $1 平注絕對 ROI。
- **夠數**：≥30 個有注比賽日而且 ≥100 注（整日截），判一次、結果凍結（`nba_forward_tracker` 自動評估＋Telegram primary）。
- **判決**：按日 bootstrap 2,000 次（seed 20261202）ROI 95% CI —— 下限 > 0 = **建議復出**（入 ROI 板＋恢復 SGM Telegram；Kelvin 決定）；上限 < 0 = 維持只追蹤；跨零 = 繼續追蹤（唔准提早停、唔准改窗救）。
- **次要（只報）**：命中率、單位盈利。
- 判決腳本：`docs/experiments/patches/nba_sgm_return/evaluate.py`（`status`／`evaluate`）。

### 勘誤（12-15）

`progress()` 原先連 `live=[]` 都計作一日，與預先登記「有注日」不符；判決及 SGM_AV 截取亦改用同一批有注日。以 2026-12-15 可讀 production／結算資料重算：舊 13 日、64 注；新 13 有注日、64 注，兩者均未達 30 日及 100 注。門檻及 bootstrap 不變；未做判決。

### 修訂 1（2026-12-26）：按模型版本分開計同判

- 起計之後正式模型換過，舊計法會將唔同版本嘅注夾埋。而家同 SC 一樣，每個 `probability_model_id` 自己計、自己凍結一次。Kelvin 2026-12-26 喺雲端對話答「五件事全部照建議做」。
- 每個版本都要自己夠 30 個有注日兼 100 注，所以現役版本會由細啲嘅數重新儲，耐咗先有答案。
- 混合版本或者冇模型 ID 嘅注報異常，唔計入任何版本。舊有未分版本嘅凍結檔照讀，唔改寫、唔重判。
- 主指標、門檻、種子同判決準則都冇變。未做過判決。
