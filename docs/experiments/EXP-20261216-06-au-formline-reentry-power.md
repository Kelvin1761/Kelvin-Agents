# EXP-20261216-06 — AU 賽績線（form_line）重新入分：功效不足，未開

- 日期：2026-12-16（Astra 設計；Opus 跑功效＋判）
- 狀態：**未開（功效不足）**；冇改模型、冇讀 holdout。

## 背景
AU `form_line` 權重 0（只顯示）。賽績線去重修好（96f8925e、05978afa）後重新考慮入分。舊結果：EXP-20260826-04（3／6／10% 全部 dev 負）、EXP-20260902-07 F 跌；修 parser 後單項 AUC 0.520，未證明增量。

## 設計（Astra，預先登記一個候選）
- **as-of**：`sb_horse_index.lookup(as_of=D)` 只截賽果日期、先去重後截日 → 日後補入嘅舊賽果會改寫歷史，**唔係 as-of**。可行替代：`AU_Historical_Raw_Race_Results.csv.bak_<UTC>`（`au_results_ingest.py:736` 每次更新前備份；封存 dev 106 日有 95 日有較早備份），每個 D 取悉尼零時前最新備份，先截 `race_date < D` 再去重。
- **洩漏審計**：擴 `test_au_future_append_invariance.py`（同日／未來賽果、補登舊勝仗、partial 升完整、重複／更正名次）＋正控制。
- **候選 `fixed_rule`**：近 60 日最近一場正式賽，其餘前三對手至少一匹喺原場之後、D 之前勝出 → ability +0.30，否則 0。粗配 dev 3,828／44,949 匹次觸發（≈8.5%）。

## 功效預估（合約 §6）
`power_precheck.py --platform au <scratch/au-debut-trainer-20261124/BASE.json> --gap-pp 1.5 --coverage 0.085 --seeds 5 --null 50`
→ **PASS 0.2**（理想、同模型無關訊號 = 上限；「預設唔開」）。真訊號同近績／班次重疊，實際更低。

## 判決
未開。Astra 估篩查 0.5–1 人日、正式重播＋審計 2–3 人日，以上限 20% 唔值得。
重開條件：dev 量到觸發組別殘差入三差 ≥3pp（先描述統計），或者觸發覆蓋擴到 ≥20%（例如放寬到近 3 仗）而且功效 ≥50%。as-of 備份方法同洩漏審計設計留低畀將來用。

另記：Astra 盤點時讀過 11-22 備份嘅統計同末行（晚過封存 dev 截止 11-19），已排除喺覆蓋估算；冇讀 holdout 賽果。
