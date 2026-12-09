# EXP-20261209-01：HKJC 低紀錄（客串）騎師用全部香港舊績（預先登記）

狀態：**預先登記**（2026-12-09，Kelvin 批「兩樣都做」）。未回放、未讀 holdout。

## 動機
- `docs/audits/2026-12-09-hkjc-guest-jockey-measure.md`：低香港紀錄騎師（賽前 365 日香港策騎 <30）整組分層差距 ≈0。
- `docs/audits/2026-12-09-hkjc-guest-jockey-heterogeneity.md`：騎師間異質性 p=0.011；以過往香港前三率分組，≥20% +5.3pp、<20% −5.8pp（dev 事後閾值，**只作動機，唔入候選**）。
- Astra 讀 `features/jockey.py`：現行騎師分只取兩季實績、向全港率收縮；tier 混合已關，缺實績先後備。假設：客串騎師兩季內實績太少，舊績流失令強弱被收縮抹平。

## 候選（單臂，flag 預設關）
- 觸發：該騎師賽前 365 日香港策騎 <30 次（同日全部排除；香港日期）。
- 觸發時：用 **2019/20 起全部香港舊績**（等權，唔做時間衰減），沿用現行勝率／前三率公式同 100 騎先驗收縮；零舊績 = 60 分（同現行）。
- 唔觸發：行為不變。冇任何閾值由今次 dev 數據揀（20% 唔用）。
- 定義來源同 dashboard 標籤共用 `hkjc_racing_engine/guest_jockey.py`（一個標準）。

## 數據同隔離
- 外置碟 `hkjc-history/replay_all`，**開檔前限日期**：2019/20 暖機；dev 2020/21–2023/24 逐季（Colab 跑）。
- 核對賽前騎師別名、排除同日、跨季續計；「追加未來賽果分數不變」測試必過。
- dev sample hash 沿用 EXP-20261201-21：`7e151beab7227a172a07961d773471324a6ffdfbeb6b7414c8e07608e75ad8df`。

## 判決（預先登記，唔准事後改）
1. 主判：合約 m3 雙軌＋v5.2（`hkjc_replay_compare_v5.py`）。dev 過咗先由 Claude 本機開 holdout（2024/25–2025/26）**一次**，封存同場同馬 SHA256。
2. 子組報告（必報）：低紀錄馬對同場其餘馬嘅騎師分前三 AUC，配對、按賽日重抽 95% CI。
3. 功效例外：理想訊號功效 2/5（<50%）。照合約本應唔開；**例外理由**：Kelvin 要求上線路徑，且子組有機制解釋。故主判未過時，若子組 AUC CI 下界 >0 而 v5.2 護欄全過（整體冇變差），交 Kelvin 決定係咪上線＋登記 forward 監察（參考 AU「Good 升 Gold 跌」先例）；否則 REJECT。
4. 報同市場差距變化（m3 必報）。

## 分工
Terra 實作（flag、guest_jockey 共用）＋Colab dev 回放；Sol 覆核 leakage；holdout 同判決由 Claude。
