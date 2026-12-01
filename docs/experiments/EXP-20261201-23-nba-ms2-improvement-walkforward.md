# EXP-20261201-23：MS2 改善候選 walk-forward（預先登記）

研究用途，唔改 live。先登記以下固定方案再讀取實驗數據；不得事後增減候選或調整參數。

- 母體：ledger 每腿第一個開波前 production model_obs，具 p_final、p_s、p_s2、價及非 void 結算；擬合 2026-11-03 起，評估 2026-11-12 起逐日擴窗，只用日期早於評估日的腿。
- 基準：發佈 MS；上線 MS2 前使用 p_final，上線後使用記錄的 p_legacy（舊 MS），避免比較口徑轉換。缺基準則不計並報數。
- 模型：logit(p) = a_stat + β logit(clip(1/價)) + γ logit(clip(S))，輸入 clip [0.02, 0.98]；四 stat 截距。C0 使用 EXP-20261111-05 凍結 MS2；C1 MS2 擴窗共用斜率；C2 MS2 每 stat 獨立斜率，斜率 ridge λ=1.0（負 log-likelihood 的斜率平方和乘 0.5，不罰截距）；C3 共用市場斜率及 S、S2 各一斜率；C4 舊 S 共用斜率。C1/C3/C4 不加 ridge。
- 主指標：對基準平均 log-loss 差；賽日 cluster bootstrap 2,000 次，seed 20261201，95% CI；五項改善方向單邊 p 值 Holm 校正，並以對應 Holm 單邊臨界值計上限。零或正上限不過。拟合不收斂或無數據須報缺，不能當通過。
- 次指標：現行 nba_engine/featured.py 規則重播，每候選 ROI、命中、shared／各自 only；按日 bootstrap ROI 差 95% CI，只作報告。候選缺預測之腿沿用基準，避免因缺欄製造選注差異。
- 合格需 Holm 上限 < 0；精選 ROI 差 CI 上限 < 0 者排除。揀 Holm 上限 < 0 而且 log-loss 最低的候選；同時過的揀最簡單（C0、C1、C4、C3、C2）。兩項排序不一致時交 Claude 釐清，不事後決定。重播不能可靠完成時不作最終贏家判決。
- 建議僅限 2026-12-02 起另訂新 RULE、probability_model_id 紙上 forward，至少 14 日及 10,000 已結算腿；由 Kelvin 決定，絕不自動上線。

## 執行狀態（2026-12-02）

未讀取評估期數據、未跑任何候選及精選重播。指定評估日 2026-11-12…11-24 與 EXP-20261124-70 指定 holdout 同期；本任務硬性要求不郁 holdout，交 Claude 釐清兩項指示的適用範圍，不能自行更改窗口。候選模型計算和統計函數只是未完成的研究原型，尚欠 ledger 配對、逐日 orchestration、精選重播及測試，不可用作判決。沒有 Δ、CI、Holm 或 ROI 結果，亦未揀贏家。
