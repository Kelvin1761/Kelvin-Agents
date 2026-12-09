# HKJC 休息日數分歧（已修，3abf9a38）

`shared_racing/scripts/post_review.py:meeting_detail` 從賽前 Logic 的
`python_auto.preparation_cycle.days_since_last_run`（存在 preparation_cycle 時）或
頂層 `days_since_last` 產生 `days:` cohort，再由 `_cohorts` 匯總。HKJC 歷史 Logic
的舊 `days_since_last` 可能代表上仗與其前一仗的間隔，而非今仗距上仗的日數。
因此四個 `days:` 組別（≤14、15–35、36–89、≥90 日）均可能分錯；影響 HKJC
覆盤分組及依賴該分組的後續假設／季度篩選。未逐條重算，不能推斷實際受影響的
覆盤數量或判決。

引擎 `hkjc_racing_engine/_facts.py:_days_since_last` 優先以
`race_analysis.race_date` 減 `recent_6_detail` 最近賽事日期；缺資料時才退回舊欄位。
同檔註釋記載過往 3,438 個 runner 的比較；這是既有記錄，不是本次重新驗證。
`learning_sealed_extract.py:_racing` 的現有 HKJC `days:` 抽取亦讀同一舊欄位，
上述為修正前狀況。3abf9a38 已令覆盤及封存抽取沿用引擎休息日計法；歷史受影響數量及判決未重新核算。
