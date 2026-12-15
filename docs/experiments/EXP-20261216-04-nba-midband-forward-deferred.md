# EXP-20261216-04：NBA 中間機率帶假設 forward 暫緩

- 假設：H-nba-2026-12-02-1，born 2026-12-02；擬監察 40–60% 帶實際命中減模型預期，並非模型改動。
- 2026-12-16 核對：`nba_forward_tracker.FORWARD_TESTS` 同 forward 總板已有本月假設 forward `hyp_gap`，即 EXP-20261208-01。AU 同月另有四個假設修正 arm（EXP-20261201-05 至 08）。
- 今次按任務要求先數本月已開 forward，NBA 已有一個、兩平台合計至少五個既有假設 forward，因此不新增、不開始計數，假設帳維持 watching。
- 注意：既有假設 forward 數量不等於自學 v2 自動 DSL 配額使用量；正式資料根未見 `learning/registrations.sqlite` 或 `learning/arms`。舊 forward 是否計入自動配額及是否另行批准，由總指揮判斷。
- 未做功效預估、未訂樣本量或判決規則；將來若獲准開測，須先凍結協議、功效、賽前資料及通知，並只使用登記後的新數據。
