# EXP-20261221-08：NBA 大細高緩衝 SGM 紙上追蹤

**預先登記（紙上盤，2026-12-22 賽日起）。** 規則識別碼 `nba-ou-sgm-buffer-v1`，實作於 `.agents/skills/nba/nba_daily_auto/nba_ou_sgm.py`，評估腳本 `docs/experiments/patches/nba_ou_sgm/forward_eval.py`。不落注、不上 ROI 板、不發內容 Telegram；不改動現有 `nba-sgm-buffer-shadow-v1`（EXP-20261221-01）。

## 預定規則

- **資料來源**：僅取前一晚 21:00 已封印 `production` 快照（`p_final` 借自 milestone `ceil(ou_line)`，去水 fair、availability ok）及開波前 Sportsbet 真 SGM 報價（支援 `side=under` 嘅 `outcomes_under` outcome id）。
- **候選腳**：球員大細盤 O/U `.5` 線（大同細皆可）；`signed_buffer(pick, legs, require_ratio=True) >= featured.MIN_SIGNED_BUFFER`（0.5）；`nb_median` 方向與所選邊一致。
- **組合與報價**：同場 3 個不同球員；聯合機率用 `nba_engine.slips.joint.outcomes`（**獨立假設近似，同場相關性可能令估算偏差**）；以 `p_win * prod(price) + p_one_miss * REFUND - 1`（`REFUND = nba_bonus_sgm.REFUND = 0.7`）排序，每場只取前四組向 Sportsbet 攞真報價（整場共用 60 秒上限，逾時記 `quote_timeout`，驗 `quote_valid`）。
- **入選與上限**：真報價 `EV_return = p_win * price + p_one_miss * 0.7 - 1 > 0`；每場最多 2 張、腳不重複、每晚最多 10 張。
- **記錄與結算**：寫入 `<analysis root>/forward/ou_sgm_buffer_v1.jsonl`（保存 `p_win`、`p_one_miss`、`ev`、`ev_return`、每腳 `p_model`／`p_fair`／`edge`／`signed_buffer`／`price`、`sportsbet_event_id`）。結算對照已驗證 ESPN 實際數據（`.5` 線無和）：全中 `price - 1`、只錯一腳 `-0.3`（退 7 成）、其餘 `-1`；任一腳作廢整張作廢不計。

## 預定評估（預先登記）

- 累積 **100 張**已結算非作廢紙上單（含首次達標整日，缺日／未結算日停計；休息日由 cache 銜接）。
- 按賽日 cluster bootstrap **2,000 次**（seed `20261221`），**只依本 arm 凍結** `*-result.json`（paper ROI、95% CI、注數、截止日）。同期現行 SGM 對照（`baseline_reference`，標 `參考・唔凍結`）**唔入凍結檔**，由 `status()`／`evaluate()` 每次即場重算，只供參考；計唔到則為 `None`，唔阻塞凍結。
- **不提早停**。首次達標經 `nba_forward_tracker.py`、`forward_board` 與 Telegram `primary` 通知一次。
- **只報結果，永遠唔自動改模型或上線**；是否上線由 Kelvin 決定。

## 限制

- 聯合機率採獨立假設近似，尚未對同場正／負相關性建模。
- 排序用單腳價乘積估算，未必等同 Sportsbet 真 SGM 報價。
- 100 張樣本對小額 ROI 差值嘅統計功效有限，需同時審視 CI 寬度。
