# EXP-20261201-03：NBA 三分高估 forward

- 假設：H-nba-2026-11-28-2；純紙上，不改模型。
- 母體：2026-12-01 起 ledger 中所有已結算、非 void、賽前正式發佈三分（fg3m）大／細腿；每腿採現有 ledger 最新賽前正式 snapshot 規則，包含 final refresh，不用 warmup。p_final 是當時發布概率，settlement 的 y 是賽後結果；以 target_date 分日。模型、球員、market、line、side 在賽前存在，y 只用於賽後結算；不讀 Markdown 或賽後報價。
- 首次同時達 3,000 腿及 30 個有樣本日，以整日截斷，一次鎖定。主指標（Opus 於 2026-12-01 定）：同一日、球員、市場及線只計一次，有 over 取 over，否則將 under 轉成 over（y_over = 1 − y_under、p_over = 1 − p_under）；取去重後 mean(y_over − p_over)，3,000 腿門檻亦按去重後計。原因：大細兩邊殘差逐對抵消，按日有放回抽樣 5,000 次，種子 20261130，百分位 95% CI；上限 < −1pp supported，下限 > −1pp rejected，其餘 undecided。over／under 分開報數與殘差；判決前只報數量。
- 功效估算：若獨立 Bernoulli 方差取保守 0.25，3,000 腿標準誤約 0.91pp；單側近似 80% 功效需真實殘差比 −1pp 門檻低約 2.6pp。按日相關會令有效樣本減少、所需效應更大，實際功效未估定。每日約 390 腿為全市場，三分子集較少；至少 30 個有樣本日，實際速度待累積。
