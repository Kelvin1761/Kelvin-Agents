# EXP-20261216-08：AU Lpos 試上線撤回監察（實作未完成）

Kelvin 2026-12-16 批試上線；呢個 arm 係撤回監察。生效日期係系統首次完整執行賽前凍結嘅賽日；實作同驗證完成之前唔開始收數。原 EXP-20261116-20 保持凍結，兩者分開記錄同判決。

## 賽前資料及分數

每日 04:30 抓取前一日資料後，當日賽事頁獨立存入 `AU_Mobile_Sectionals/_prerace/<賽日>/`，另設頁數上限，沿用限速、時窗及失敗即停規則；唔准賽後補抓入呢個目錄。頁面須驗證賽事身份及 `fetched_at < 評分時間 ≤ 開跑時間`；只用日期早於今仗嘅往績，排除試閘及動態摘要。缺頁或無法驗證則 Lpos 為零，其他分不變。

Lpos.avg4、固定常數同權重沿用 EXP-20261116-20。全場有效出賽馬嘅 baseline 計 population standard deviation；有 Lpos 值嘅馬計場內 z，缺值或零方差為零。candidate = baseline + 0.10 × pstdev(baseline) × z(Lpos.avg4)。baseline 為賽前凍結 Logic 嘅 `score_pre_lpos`（未加 Lpos 嘅分數）；兩套分數及排名須於賽前凍結，之後先 join 賽果，唔重新標準化。冇賽前頁、冇往績或身份不符都寫 `score_pre_lpos = 最終分`、`lpos_adj = 0`，並分別記 `lpos_status` 為 `no_prerace_page`、`no_history`、`identity_mismatch`；有值記 `ok`。已開跑場次不重評。

## 監察與判決

首次完整賽前凍結起累積 2,500 場，採用 EXP-20261116-20 同一組指標及 `evaluate_full_record(domain="au", mode="fixed_rule")` v3 判一次；未夠數唔睇賽果指標。判決唔係 PRIMARY_WIN／RANKING_WIN，就建議撤回：`LPOS_LIVE=False` 並拆除標籤。任何 7 日有 Lpos 值嘅馬比例低於 50%，健康檢查發出 ⚠️；分母及無資料處理須喺實作時明確記錄。達標須經 AU forward tracker 同 forward board 通知及顯示。

母體為首次完整實施後全部有評分嘅正式賽場次，無論有冇 Lpos；覆蓋率分母係全部有評分馬，分子係 `lpos_status == ok`。安全掣用最近 7 個悉尼日子賽前凍結嘅同一口徑；無可用凍結數據時報資料不足，唔當 0% 或正常。只讀賽前快照，唔以賽果或賽後頁計覆蓋。
