# EXP-20261221-01：NBA 高緩衝 SGM 紙上 shadow

**草稿、未啟動。** 真報價記錄、結算、排程、forward 同 dashboard 有本地實作；整合仍待測試、獨立覆核同總指揮收貨，唔係已運行嘅預登記實驗。候選規則 `nba-sgm-buffer-shadow-v1`；正式啟動前由總指揮核實本文與實作一致。

## 預定規則

由 2026-12-22 賽日起，僅取前一晚 21:00 production 快照，開波前報價。每腳必須係 milestone X+，分鐘比例存在，`signed_buffer` ≥1，負二項中位數 > X；同場不同球員組成 2–3 腳。以現有 banker 聯合機率函數計原始與校準後機率。每場按校準後聯合機率 × 單腳價乘積 × 0.80 減 1 排序，只對前四組取 Sportsbet 真報價，整場上限 60 秒；逾時記 `quote_timeout`、不記單。用真價計 `EV_adj`，嚴格大於零先入選，記錄 raw EV 和 adjusted EV；全晚按 adjusted EV 排，每場最多兩張且腳不重複，每晚最多十張。每張紙上 1 單位，不落注、不上 ROI 板、不發內容 Telegram；全中才中，作廢按現行 SGM 結算。

## 固定校準

以 2026-11-11 至 2026-12-20 有雙副本已封印 21:00 production 快照、已驗證且非作廢結果的合資格腳，按「實際命中 − 原始 p_final 之和」除以腳數。以唯讀 [calibration.py](patches/nba_sgm_buffer/calibration.py) 重跑 [explore.py](patches/nba_sgm_buffer/explore.py) 同 [backtest.py](patches/nba_featured_v2/backtest.py) 嘅同一篩選，另納入 12 月 20 日；11 月 19、27 日及 12 月 10、21 日未找到合格雙副本快照。累積門檻重疊，實際使用最高符合門檻；調整後夾至 [0,1]，唔改 `p_final`。

| 緩衝門檻 | 腳數 | 命中數 | 模型 p 總和 | 修正值 |
|---|---:|---:|---:|---:|
| ≥1 | 7363 | 5989 | 6064.2157 | -0.010215360586717336 |
| ≥2 | 4927 | 4121 | 4166.6916 | -0.00927371625735744 |
| ≥3 | 3497 | 2996 | 3027.4721 | -0.008999742636545597 |

原探索摘要嘅 11 月 11 日至 12 月 19 日腳數分別為 7223／4829／3424；本次重跑為 7220／4827／3422，差異原因尚未核實。校準依賴結果完整度，可能有選擇偏差；門檻係事後探索，聯合獨立假設及 0.80 估價不等於真報價。啟動前應核對樣本變動及資料封存。

## 預定評估

累積 100 張已結算非作廢紙上單，包含首次達標整日，按賽日 cluster bootstrap 2,000 次報 shadow ROI 及 95% CI，與同期現行 SGM ROI 並排並報差值 CI；不提早停。首次達標經 tracker、forward board 和 primary 通知；是否上線由 Kelvin 決定。評估及 tracker 已有本地接線，仍待獨立覆核與部署。

## 2027-01-01 更改

Kelvin 2027-01-01 批准決定 D33：2026-12-26 斷網令 21:00 班提早跑，冇合格快照，forward 評估准許跳過呢一日。[forward_eval.py](patches/nba_sgm_buffer/forward_eval.py) 用具名常數 `EXCLUDED_DAYS = {'2026-12-26'}` 逐日寫死；嗰日缺就跳過，將來補到資料都唔計入（shadow 注同同期現行 SGM 對照都唔計）。狀態同結果檔會寫 `excluded_days`（結果檔另加 `excluded_days_source: "D33"`），報告同 tracker 睇得到少咗一日。其他任何缺日照舊 `missing_day` 停；100 張判決線、bootstrap、其他凍結規則完全不變。OU_SGM_BUFFER 等同類測試唔受影響。
