# EXP-20261209-05 AU 初出及騎師 fallback：資料與舊證據審查

狀態：**已量歷史 dev 描述；現行基線、功效、A/B 均未量度**。本記錄只登記診斷方向，未預先登記任何可判決候選；未改生產 code。研究只處理舊語料 dev；例行 `檢查.sh` 數據合約讀最近 60 場，按總指揮補充不當作研究 holdout。

## 舊證據及重做條件

| 舊研究 | 原結果及原因 | 今次區別／限制 |
|---|---|---|
| EXP-20260831-10 | 近況、練馬師、騎師缺證據組超額較低；改成分桶對應值 REJECT，近況單臂顯著負；當時已有證據厚度安全欄 | 這次先按來源及同分數比較，不能將 cohort gap 當成排名改善。安全欄及現行接線須重新確認 |
| EXP-20261009-03 H2 | 初出近況用試閘替代 REJECT；H2a Good 正但 Gold 負，H2b clean PIT AUC 顯著負 | 沒有新資料或新設計，不重做 |
| EXP-20261105-07／09 | 舊混合場初出入三 28.9%，出過賽 31.5%；D1 52.4→60 fixed 有訊號但 §8 證據不足；用戶其後接受實驗性上線並 forward | 不能當成現行基線或證明 60 校準；先查 forward 而非重跑 D1。歷史 career_starts 錯值問題見 EXP-20261105-08 |
| EXP-20261124-50 | 練馬師初出率 REJECT：每名練馬師初出樣本中位數一匹、收縮後訊號薄，並非全國完整資料 | 未找到新增完整、賽前可用全國資料，不重做 |
| EXP-20261012-34 | 騎師缺資料預設值 walk-forward 候選 REJECT，受影響 1.58%，排名幾乎不動 | 現行有獎金混合，須分清來源及最終分；未證明新的候選可行 |
| EXP-20261016-12 J5 | 人馬冇證據 58 方向合理；改 56／60 兩臂 REJECT | 不能只因 58 低於 observed 就改；需新資料及新假設 |
| EXP-20261014-01／20261103-06 | 近期騎練及減磅候選 REJECT；薄騎師改 60 為 §7 正確性修正，並非證實表現改善 | 不重做近期狀態或見習減磅 |

## 現行程式核對

- `engine_core._jockey_score` 缺 LY／tier 時原始分 60、來源 `jockey_missing_neutral`；`_score_features` 之後可混入獎金分，因此 fallback 來源對應最終分不一定 60。應同時保存原分、最終分、獎金來源與時間，不能以數字判定來源。
- `feature_evidence_state` 明文區分 observed、derived、fallback；人馬配搭有試閘備戰或 adjustments 可屬 derived，零正式配搭不一定等於無任何證據。S2 亦可能在原 pace figure 後混合速度分；formline 是否入排名須按現行矩陣核對。
- 一般 `au_dump_engine_leaves.py` 只有 `--out`，輸出未見 provenance／evidence state，並讀完整歷史賽果；AU `power_precheck.py` 讀入檔案全部賽事，沒有 AU 的 dev 日期選項。不能將未確認分割的全量 dump 直接餵入，否則有接觸 holdout 風險。

## 上輪未完成事項（第二輪結果見下方）

| 項目 | 結果 | 狀態 |
|---|---|---|
| 現行 baseline：0／1 場實際及模型隱含入三率 | 未量 | 未確認只含 dev、可驗證賽前來源的配對語料 |
| 騎師／人馬 fallback vs 同 leaf 同分 observed／derived | 未量 | 普通 dump 欠來源及混合前分數 |
| 市場差距、功效預估、候選 A/B、ablation | 未跑 | 尚無安全 dev 輸入及實測覆蓋／假設效應 |

## 交總指揮的下一步

1. 以總指揮指定的 date_partitions 規則建立只含 dev 的資料來源；以日期在讀取場次前過濾，賽果亦需只讀該窗。保留來源、實際出賽及退出、快照時間、原始和最終 leaf、試閘及獎金 as-of；驗證同 live 路徑一致。歷史資料重播和賽前封存不可混稱。
2. 先報場數、匹數、各組覆蓋、缺失、實際／walk-forward 模型概率差（按賽日 bootstrap）、同場市場尺及分層；同分數比較須控制能力、馬群及市場，並披露重疊不足。60 分本身是 leaf 分而非概率，不能直接視作 60% 入位。
3. 只在 dev 診斷支持可預先指定的新候選時，另寫 protocol 鎖定 family、PIT 和同語料，按假定效應及覆蓋先跑 dev-only power precheck；低於 50% 停。多改動做 ablation，leaf 資訊量改變遵守 §8。所有欄位逐一核對落注時可取得；holdout、KEEP 交總指揮。

## 第二輪：歷史 dev 描述（2026-12-09；未完成現行基線）

先寫描述協議 `patches/au_debut_jockey_20261209/PROTOCOL.md`。可重跑 `historical_dev.py`，以 EXP-20261124-50 保存嘅 2026-11-24 BASE（main 17a1566a）日期標頭，按該 dump 全部唯一日期嘅 `date_partitions()` 規則切尾 15%，只解碼 dev；再取 2026-08-05 起。樣本 2026-08-05 至 2026-10-27、3,015 場。呢個係**舊語料自己嘅 dev**，唔係 12 月現行語料嘅完整 dev，舊 dump 未按現行 exclusions 重新生成，不能視為嚴格現行 PIT corpus。初出用 `prep_stage=debut`，其他組用存檔 career_starts；早期場數仍需核對 parser 和同場組成。入三率未校正場大小、能力同賽事類別。

| 組別 | 馬次 | 入三 | 入三率 | form_score 均值 |
|---|---:|---:|---:|---:|
| 初出 | 1,467 | 432 | 29.45% | 60.00 |
| 一仗，非初出標籤 | 1,485 | 465 | 31.31% | 62.58 |
| 至少兩仗，非初出標籤 | 26,109 | 8,159 | 31.25% | 63.24 |

數字只係未調整描述，唔能夠證明 60 應改。模型 leaf 並非機率；模型隱含入三率未估。騎師／人馬來源標籤唔在該 dump，不能靠分數推斷 fallback，故未比較同分 observed。

`au_matrix_refit.py verify` 用現行公式檢驗舊 dump：29,061 馬存檔 ability 與重算平均絕對差 0.85495、最大 3.3705、27,181 匹差 >0.01；**不合現行重播一致性**。因此 `au_eval.py` 在同一份純 dev 子集算出頭五 AUC 0.6969、Gold 21.63%、Good 26.60%，以及 `market_ruler.py` 的 SP 差距 +0.24858 [0.22301, 0.27424]（2,283 場、63 日）只係**現行 scorer 套舊 leaf 嘅參考輸出**，不能當現行模型 baseline 或比較候選。`au_eval` 印出嘅 terminal 係純 dev 檔內再切嘅子集，並非原語料 holdout。

未有足夠新證據設計不同於舊 REJECT 嘅候選，沒有 A/B、ablation 或 power precheck；不存在候選預設覆蓋與效應，不應虛構。未量市場差距變化。要完成任務：先在只讀指定 dev 日期下重新 dump 現行引擎，於 research-only 輸出補 `feature_evidence_state`、原始騎師來源和獎金混合，檢查賽前可得及新 exclusions；verify 確認一致後重新量現行 baseline、同分層與市場，先登記新候選並 power precheck，低於 50% 停。holdout 和 KEEP 交總指揮。
