# EXP-20261208-03：TML WTA 發球資料長窗量度

**判決：待 Opus 判。** 此實驗只量度，沒有更改模型或正式資料庫。

## 假設及資料

假設：加入 TennisMyLife WTA 發球紀錄，可能增加雙方可用發球資料覆蓋，並改變歷史報價的預測 log-loss；方向及效果待量度，不能預設改善。

- code：`716e6fb6380793888beeb4d1e7e5967152ef6d1f`；唯讀 baseline：`.n2scratch/baseline.db`；其複本 `.n2scratch/candidate.db` 匯入資料後用於兩個 arm，完成後刪除。
- 來源：`/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/tml-wta-20261208/{2018..2026}_wta.csv`，同目錄 `SHA256SUMS` 九個檔案以 `shasum -a 256 -c SHA256SUMS` 核對一致；匯入結果：9 檔、10,599 場／21,198 個球員記錄，未配對 415、重複 9,958、無效 1,675。各數字係匯入器計數，唔代表來源所有比賽均已成功配對。
- TML 使用賽事週日期加 14 日後嚴格早於比賽日；發布日期未知，14 日只係假設，唔係實際發布時間證據。
- 量度窗 2026-06-01 至 2026-08-27；只用 `settled_at < 2026-08-28` 並已贏／輸的配對報價計 log-loss。8 月 28 日及之後的結果不作評估。
- 覆蓋率另依要求查看 6–11 月已完成賽事是否有結果紀錄作分母，無讀取勝負或比分，亦無用該段結果量度模型；去重鍵為比賽日、賽事 ID、無序球員組合。兩個 arm 均以至少一條有效 hold rate、比賽日前嚴格超過 14 日為標準；此處係資料有無，唔等於模型要求 ≥5 場的可用 profile。

## 執行

`.n2scratch/n2_run.sh`：`cp baseline.db candidate.db`，以 `.n2scratch/n2_ingest.py` 本地 CSV callback 呼叫 `ingest_tml_wta_serve(conn, 2018, 2026)`，之後用 `replay.py --src tennis-wong-choi/src --db <candidate> --start 2026-06-01 --end 2026-08-27 --out <off/on>` 分別 unset flag 及設 `TENNIS_TML_WTA_SERVE=1`。`.n2scratch/n2_baseline.sh` 對 baseline 在窗內均勻抽 10 日 replay，與 candidate flag 關比較，容差 1e-9。`.n2scratch/n2_coverage.py` 計覆蓋；`.n2scratch/n2_analyze.py` 配對報價、計算 log-loss 及按日重抽樣 2,000 次（seed 20261208）。背景輸出在 `.n2scratch/n2_*.log`。

## 每場覆蓋率

| 月份 | 已完成去重比賽 | flag 關 | flag 開 |
|---|---:|---:|---:|
| 2026-06 | 98 | 82 (83.67%) | 84 (85.71%) |
| 2026-07 | 259 | 178 (68.73%) | 181 (69.88%) |
| 2026-08 | 215 | 112 (52.09%) | 117 (54.42%) |
| 2026-09 | 684 | 353 (51.61%) | 372 (54.39%) |
| 2026-10 | 721 | 431 (59.78%) | 449 (62.27%) |
| 2026-11 | 402 | 177 (44.03%) | 177 (44.03%) |

## Replay 結果

flag 關 candidate 對 baseline：2026-06-01、06-10、06-20、06-30、07-09、07-19、07-29、08-08、08-17、08-27 共 10 日，`replay.py --diff` 以 1e-9 容差逐項比較，全部 0 differences。部分日期無報價；抽樣不能證明整個窗零差異。

全窗 off/on（Opus 12-08 本機重跑，`n2_analyze.py`）：WTA 報價 579／583 行，291 行模型機率改變。已結算配對 477 注、32 日：

| family | n | off | on | Δ(on−off) | 95% CI（按日 2,000 次） |
|---|---:|---:|---:|---:|---|
| 全部 | 477 | 0.57776 | 0.57832 | +0.00056 | [−0.00050, +0.00188] |
| player_game_handicap | 117 | 0.64270 | 0.64460 | +0.00190 | [−0.00138, +0.00688] |
| player_total_games | 88 | 0.67312 | 0.67351 | +0.00039 | [−0.00074, +0.00207] |
| first_set_winner | 70 | 0.56520 | 0.56506 | −0.00015 | [−0.00109, +0.00098] |
| player_win_a_set／set_handicap | 171 | 不變 | 不變 | 0 | — |

同市場（去水公平價 log-loss 0.57700）差距：off +0.00075 → on +0.00132（**差距擴大**）。off replay 日誌有 `market source identity` 的 `wrong_event` 警告（6 月 16–18 日）；其對配對樣本的影響尚未量化。候選庫只可在兩個 replay 及覆核完成後刪除。

## 判決（Opus 2026-12-08）：**REJECT**

- 主指標 log-loss 開 flag 反而差 +0.00056（CI 跨零），同市場差距由 +0.00075 擴大到 +0.00132 —— 唔符合合約 m3 任何一條 KEEP 路（追市場軌要差距唔變大）。
- 逐場覆蓋率只升 0–3pp：現有來源已經覆蓋大部分 WTA 發球，TML WTA 邊際資訊少。
- 匯入器同 flag 留喺分支 `claude-tennis-tml-wta-20261208`（預設關，唔入 main）；README 更正（TML 有 WTA CSV）入 main。
- 限制：樣本細（477 注／32 日）；14 日可知延遲係假設；6 月 16–18 日 `wrong_event` 警告未量化。將來重開條件：WTA 結算樣本 ≥2,000 注或者 profile 門檻（≥5 場）改變。
