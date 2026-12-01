# EXP-20261201-22：NBA MS2 發佈機率回歸閘

## 預先登記（2026-12-02；讀取本實驗數據之前）

Kelvin 2026-12-01 批准評估將發佈 `p_final` 由 MS 換成 MS2；只重播，不改 live。
母體為 2026-11-12 起、與 S2 forward 同批的第一個開波前 production `model_obs`，有 `p_final`、價及非 void 結算；MS2 用凍結的 `docs/experiments/patches/nba_s2_forward/evaluate.py` 係數，根據 `p_s2` 及價計算，缺 `p_s2` 沿用 MS 並報比例。以同一批輸入逐場分別代入現行 `nba_engine/featured.py` 原有揀注規則。所需揀注時資料必須可證明於 21:00 可取得；缺資料不猜測。

主指標：兩組各自揀出注的平均 log-loss、命中率及以 21:00 價計算的 $1 平注 ROI；以日期為 cluster，配對 bootstrap 2,000 次、seed 20261201，報 ROI 差的 95% CI。逐注 join 報 shared／only-MS／only-MS2，各組 n、命中、ROI、CLV（如有 `nba_featured_clv`）及逐 stat 分佈。平注下改機率影響的是揀注，不可假設同一批注。

判決：PASS 須全腿 log-loss 的 S2 forward 已 PASS，且精選 ROI 差點估計 ≥ 0、命中率跌不超過 2pp；FAIL 為 ROI 差 CI 上限 < 0；其餘 NEEDS MORE TESTING，建議新 RULE 紙上 forward。不得改窗口、門檻或選注規則救結果。若上線，須開新 RULE 版本並重新計算精選 forward F250／F1000；上線由 Kelvin 決定。

功效：沒有適用於此 NBA 選注回播的預先功效估計；現有 `power_precheck.py` 僅支援 AU／HKJC，不能當成 NBA 的功效證據。結果須連 CI 解讀。

## 原始重播結果（當時暫定；其後判決見下文）

- 版本 `a66c2b993a1a8d8222fc17012a73b94bcb3ab975`；ledger `~/WongChoiData/NBA_Market_Eval/ledger`，配合 `~/WongChoiData/Wong Choi NBA Analysis` 的 production 快照。S2 凍結結果 `~/WongChoiData/NBA_Market_Eval/reports/EXP-20261111-05-S2-result.json`：14 日、15,787 腿，MS2 − MS log-loss −0.001828，95% CI [−0.003130, −0.000650]，PASS。重播同樣有 14 日及 15,787 腿，2026-11-12 至 11-26（11-19 沒有 production），未觸碰 holdout。
- 98 場可重建，MS 每場揀注與原 sidecar 98/98 一致；16,904 條可用 production 腿中 250 條（1.48%）缺 S2、沿用 MS。
- MS：62 注、38 中（61.29%）、ROI +9.68%、log-loss 0.66409；MS2：64 注、38 中（59.38%）、ROI +9.84%、log-loss 0.68428。ROI 差 +0.17pp，日 cluster bootstrap 95% CI [−30.32, +33.78]pp；命中率差 −1.92pp。兩組揀注不同，log-loss 非同一批注的配對比較。
- 注單 join：shared 16、only-MS 46、only-MS2 48。stat 分佈：MS PTS 16／AST 45／REB 1／3PM 0；MS2 PTS 13／AST 12／REB 23／3PM 16。
- CLV 使用 `nba_featured_clv` 相同線、去水機率定義，收市必須晚於記錄時間；以 model observation `recorded_at` 近似發佈時間，未驗證與實際發佈時間完全相同。MS 48 注有同線 CLV，平均 +0.83pp；MS2 46 注，平均 +1.03pp。其餘有轉線或無報價，不可當零。
- 非結算／void 分別 2／3 注；`Featured_Availability.json` 明確標記已收盤者剔除 MS 7／MS2 3 注。

**當時阻塞：不可照表面數字判 PASS；其後依照下方敏感度分析處理。** `Featured_Availability.json` 只記實際發佈的注，並不完整記錄未被發佈的 MS2 候選後來是否收盤。因此 `docs/experiments/patches/nba_ms2_publish_gate/replay.py` 的收盤作廢處理只能識別符合原注的候選，候選獨有注可能被錯計；ROI 差僅 +0.17pp，個別注已足以反轉判決。需以可核實的逐次賽前完整大細盤快照對兩組按同一規則重建收盤狀態，確認覆蓋率及記錄時間後重跑；若資料不足則保持 NEEDS MORE TESTING，Claude／Kelvin 決定後續。這不是對候選的有效 PASS 或 FAIL。

重跑（只讀生產資料，輸出至 worktree 暫存）：
```bash
mkdir -p .scratch
PYTHONDONTWRITEBYTECODE=1 python3 docs/experiments/patches/nba_ms2_publish_gate/replay.py > .scratch/ms2-publish-replay.json
```

## 收盤狀態敏感度分析及判決（2026-12-02）

按 Opus 指示，以已結算、未被已知收盤記錄剔除的注做兩個極端情境；共有注維持原狀，MS 組維持 62 注、38 中，命中率 61.29%、ROI +9.68%。兩組 join 為共有 16、MS 獨有 46、MS2 獨有 48 注。原有非結算／void 及已知收盤處理不變；不補選其他注。按原登記的日期 cluster 配對 bootstrap、2,000 次、seed 20261201，兩情境均有 2,000 次有效重抽。

| 情境 | MS2 注數／中 | MS2 命中率 | MS2 ROI | ROI 差（MS2−MS） | 95% CI | 原登記判決 |
|---|---:|---:|---:|---:|---:|---|
| (a) MS2 獨有注全部有效 | 64／38 | 59.38% | +9.84% | +0.17pp | [−30.32, +33.78]pp | PASS |
| (b) MS2 獨有注全部作廢、不計 | 16／13 | 81.25% | +47.56% | +37.89pp | [+3.91, +81.69]pp | PASS |

**按登記及指定敏感度規則，判決 PASS。** S2 forward 已 PASS；兩個情境 ROI 差點估計均非負，命中率分別較 MS 低 1.92pp 及高 19.96pp，均符合跌幅不超過 2pp。原規則的 PASS 不要求 ROI 差 CI 下限高於零，不能因 (a) 區間寬而改判 NEEDS MORE TESTING。

限制：48 注的真實收盤狀態未知；兩個極端一致並不證明任意中間組合都 PASS，亦不代表真實收益確定。尤其 (b) 僅剩 16 注，估計不穩。這是指定規則下的回播判決，並非自動上線；是否上線、新 RULE 及重置精選 forward F250／F1000 由 Kelvin 決定。沒有實作 shadow。

## Opus 更正（2026-12-02）
**MS2 已於 2026-11-27 上線**（851cc5b8，EXP-20261127-41，Kelvin「上線 and track with forward」）。開呢個 gate 時 Opus 冇查到，以為發佈機率仲係 MS。後果：11-27 之後嘅日子，重播入面嘅「MS（`p_final`）」其實已經係 MS2，baseline 混咗兩種機率，**呢份精選 ROI 比較唔成立**，只作記錄。MS2 對舊 MS 嘅乾淨比較見 EXP-20261201-23（用記錄低嘅 `p_legacy` 做 baseline）。冇任何 live 改動。
