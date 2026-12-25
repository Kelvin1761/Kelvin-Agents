# EXP-20261201-09 — 網球精選 shadow arm `shrunk_edge`（用收縮後機率揀注）

> 2026-12-26 由舊分支 `claude-tennis-shrunk-edge-arm-20261201` 原文補返（最後改動 2026-12-01）；當時冇入 main，同之後嘅記錄有出入時以較新嘅為準。文中提到嘅 code 或證據檔可能只喺嗰條分支。

- 日期：2026-12-01｜Domain：Tennis｜批准：Kelvin（2026-12-01，「select using the SHRUNK edge」）｜性質：紙上 shadow arm，唔改 live
- 背景：EXP-20261201-04 功效分析＋假設帳顯示，raw 模型機率高過市場時系統性高估，精選用 `model_prob_raw` 計 edge 會放大噪音。
  已公佈嘅 `blended_prob`（`market.blend(raw, fair, family_weight)`）已經收縮向市場；歷史上 raw Brier 明顯差過市場，blended ≈ 市場。

## 預先登記規則（寫第一注之前凍結）

Arm `shrunk_edge`（`select/featured_shadow.py`）：
1. 候選池 = `featured.candidates(..., require_complete=False)`（同其他 arm 一樣嘅 is_value=1、未開賽、FAMILIES、賠率帶池），
   **再要求 `data_complete`（Candidate.data_ok）= live 12-01 數據完整度門檻**。
   所以 arm = 「門檻＋收縮 edge」，對住**而家嘅 live（門檻＋raw edge）**比；唔同 cap3／no_game_hcp／max_disagree20 用「舊規則（冇門檻）」池。
2. 每個候選用 `blended_prob` 重新評估，公式同 `pricing/props.py` 逐字一樣：`edge = round(blended − fair, 4)`、
   `ev = round(blended × odds − 1, 4)`；再過 `families.is_value_selection(blended, fair, odds, profile)`（min_edge、EV>0、賠率帶）
   同 `featured.meets_formal_profile`（機率下限用 blended；data quality 候選池已過，唔重複扣）。edge>0 且 EV>0 先留。
3. 排序 `(blended edge, ev, odds)`，一場一注，每日 10 注上限（`featured.choose`）；凍結／補單規則同其他 arm。
   `featured_shadow_picks` 嘅 `edge`／`ev`／`model_prob` 存收縮後數值。
4. `Candidate` 新增可選欄位 `blended_prob`、`fair_prob`、`data_ok`（預設 None，其他 caller 唔受影響）。

## 比較同判決

- 判決：同 live 精選一樣預先登記規則（`featured.forward_verdict`，250 先睇、600 判），Telegram 經 `shadow_forward_milestones`（primary）。
- 次要（描述性）：`real_arm_same_dates` 同日正式精選 ROI；只喺 arm 出現／只喺 live 出現嗰批分開報，按日 bootstrap。
- 唔會自動改 live；上唔上線由 Kelvin 決定。改 arm = 新 arm 新名。

## 洩漏檢查

`blended_prob` 只用賽前同一份 snapshot 嘅 raw 機率、去水公平價同 `family_weight`（只用 `match_date <` 當日且已結算嘅行），
同 live 揀注用嘅資訊集一致；冇用賽果或開賽後價錢。

## 已知限制（寫喺登記時，描述性）

- 2026-11-25..30 唯讀重播（`pending_only=False`）：每日 shrunk arm 揀 0 注（live 式門檻＋raw：10／7／10／10／8／4）。
  原因：而家各 family 擬合出嚟嘅 model weight ≈ 0，`blended_prob` ≈ `market_prob_fair`，收縮後 edge 幾乎永遠 0，過唔到 min_edge 0.06。
  近 6 個月 is_value 行只有零星（8 月 20、7 月 8、11 月 1）收縮後 edge ≥ 0.06。
- 即係：只要 weight 維持 ≈ 0，arm 會好少甚至冇注，永遠夠唔到 250／600。呢個唔係 bug，而係假設本身嘅含意（模型冇資訊 → 冇得揀）；
  要決定係咪改規則（例如收縮用固定權重）係新 arm，唔係改呢個。

## 測試

`tennis-wong-choi/tests/test_featured_shrunk_edge.py`（重算 edge／EV、剔收縮後 edge≤0、按 blended edge 排序、一場一注＋10 注上限、
數據門檻只套用本 arm、Candidate 預設值、arm 登記）；`test_featured_data_gate.py` fixture 補 `market_prob_fair` 欄。

## Opus 判斷（2026-12-01）：唔啟用

- 唯讀重播 11-25..11-30：live 式（門檻＋raw edge）每日 4–10 注；shrunk_edge **0 注**。183 個過門檻候選嘅收縮後 edge 最大 0.0。
  原因：近期各 family 擬合嘅 model weight ≈ 0，`blended_prob` ≈ 市場 fair。近 6 個月收縮後 edge ≥0.06 得零星幾注。
- 開咗都夠唔到 250／600 注 → 冇判決力，唔啟用（code 保留分支）。
- **含意（交 Kelvin）**：引擎自己嘅校準話網球模型冇市場以外資訊；精選用 raw edge 揀，揀到嘅 edge 主要係模型偏差。
  同 11-06 起精選 −18.5%（數據齊）、market_ruler「模型冇市場以外資訊」一致。
