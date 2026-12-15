# EXP-20261215-01 NBA 全統計掃描 v3（強基準＋增量＋對位）

- 日期：2026-12-15；執行：Terra 寫 code、Colab CPU 跑、Opus 判讀
- 結論：**REJECT（冇訊號）**——公開 box score 統計（包括對位）喺現有模型之上冇增量。
- 代碼：`.agents/skills/nba/research/stat_sweep*.py`；結果：外置碟 `scratch/nba-stat-sweep-results-v3/`（pack sha `8c156275…`）
- 唔改模型，唔改 `nba_engine/config.json`。

## 為咩做

v1 只得 3–6 個 OOS 日（`--holdout-after` 切錯）；v2 擴到 ESPN 2023-24 起，但 A 層基準太弱（季度平均），661 個「顯著」差唔多全部係 stat 用自己嘅平均預測自己。v3 改用強基準，只計增量。

## 設計

- dev：ledger 2026-10-16～12-07，剔除 holdout 日 10-29、11-01、11-02、11-03；12-08 起留做 forward。ESPN 2023-24～現季（3,963 場，668 日）。
- **B 層**：ledger 57,814 條腿對 `p_final`，2,780 個統計×盤×方向，賽日 bootstrap 999 次，BH-FDR。
- **A 層**：強 Poisson GLM 基準（只用之前季度擬合，季內協變量只用之前比賽日）；對比重建嘅 S 公式；1,328 個增量檢驗（目標×特徵）。對位：同對手往績（收縮）、對手位置防守（按節奏調整）、前一陣正選對手防守代理。

## 結果

| 層 | 測試數 | q<0.05 | 備註 |
|---|---:|---:|---|
| B（ledger 對 p_final） | 2,780 | 0 | top 20 全部 oos 得 5 日／24 場，CI 跨零 |
| A（強基準之上增量） | 1,328 | 0 | 包括對位特徵 |

A 層基準比較（OOS 53,347 次出場，Poisson deviance）：強基準比季度平均好 3.9–6.0%（全部 8 個目標），但**全部差過重建 S**（deviance 差 −0.09～−0.24）——現有引擎 S 已經係比呢個 GLM 更好嘅均值模型。v2 見到嘅「對手位置 plus-minus 對 ast／fg3m」喺強基準下消失。

## 限制

- 冇免費賽前傷停 feed：對手同位置傷缺唔可以測（唔准用賽後缺陣推斷）。
- S 係用 box score 重建，ESPN 冇 season-type，聯賽常規季 context 屬近似。
- B 層 OOS 日數少（ledger 本身只有約 7 週），功效有限；A 層係均值診斷，唔係投注 log-loss。

## 下一步（改善空間）

1. 賽前傷停／出場時間預測：搵免費賽前來源（例如官方 injury report PDF 時間戳），先做 PIT 審核。
2. B 層等 ledger 累積多啲 forward 日再重跑同一把尺（唔改設計）。
3. SGM／milestone 聯合命中、Bet Return：照 backlog 排。
