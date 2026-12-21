# AU staging 第 4 批重播比較（Kelvin 12-21 條件：重播紙上注一樣先上）

重跑：`TMPDIR=<外置碟> python3 docs/experiments/patches/au_port4/replay_compare.py`（只讀生產輸入，寫外置碟 scratch）。
2026-12-21 19:35 完成（第二次，含 Astra 第一輪兩個修正）。

## 閘：新舊 code 差異 = 0 ✅
- Benter stage2：12-16→12-20 預測 268 行、結算 384 行，新舊逐欄位（容差 1e-9）**0 差異**，狀態 0 差異。
- 校準 forward：2,599 行新舊配對 **0 差異**，metadata 0 差異。

## 同生產原封存比較（唔係閘，係環境／數據差，新舊 code 一樣）
| 日 | 檔 | 行 | 分類 | 原因 |
|---|---|---|---|---|
| 12-18 | Stage2 | 41（7 個場次） | 同狀態欄位差（snapshot、sha256、abilities、f、field） | 封存時選用 09:29 早更預測快照；重播時同一場已有 12:54 午更快照（之後先寫嘅數據），所以揀咗較新快照。屬重播時點差。 |
| 12-18 | Results | 1（Canterbury R4 bf_place_t10） | 結算 error → matched | 原封存快照 field 12 匹、pi 8 匹，觸發 `au_benter_stage2.py:830` 結算錯誤；重播用較新快照變 8 匹而配對成功。屬**快照時點差**（同上一行同源），唔係賽果後補（Astra 第二輪更正）。 |
| 12-20 | Stage2 27＋Results 54 | 81 | 封存缺行 | 12-20 22:07 晚更被重開機 SIGTERM 殺咗，生產當晚冇寫 stage2；重播先有。屬生產漏跑（已由晚上拆段＋重開機保護處理）。 |

結論：差異全部來自重播時點同生產漏跑，唔係今批 code 改動；按 Kelvin 條件可以上。
