# 數據健康大執位追蹤表（Kelvin 2026-11-30 起）

> 呢份係今次所有工作嘅唯一追蹤表。每完成／改變一項就更新狀態。狀態：✅ 已上線｜🟡 做緊／排隊｜🔴 卡住｜⏸ 等 Kelvin｜📝 只記錄
> 分工：Opus 計劃＋收貨＋發佈；Terra 重活；Hydrogen 讀檔／細改；Sol 覆核 B 級；Astra 設計／難題。

## A. 今日較早已做（11-30 上半場）

| # | 項目 | 狀態 | 位置／commit |
|---|---|---|---|
| A1 | Astra 週審 #7 #8 #9（odds_quality 未開盤、NBA 精選 CLV 方向、dashboard 校準賽日閘） | ✅ | 6f2db02b |
| A2 | Tennis recovery「輸出過期」假警報（健康路徑唔寫 state） | ✅ | 528cec19 |
| A3 | 週審 #1 #6 #10（異地備份按鑰匙 LATEST、AU 回退原子寫、Astra 週審待審清單） | 🟡 Sol 再覆核排隊 | 分支 claude-audit-ops-20261130 |
| A4 | 週審 #2–#5（AU WinningTime 首次可見日期閘、sb_full_time as-of、資料根） | 🟡 要 Astra 重新設計（mtime 方案會令 live 死欄） | 分支 claude-weekly-fixes-20261130 |
| A5 | 自學循環：covered 要真 arm、按方向去重、重標 19 條、hypothesis_judge 清舊錯、field_health 成熟週／退役 leaf、health_sweep 過濾退役欄、grade ts 撞 | 🟡 Sol 再覆核排隊；通過後先跑 retag `--apply` | 分支 claude-learning-fixes-20261130 |
| A6 | 自動維修改善（只餵新 log、LLM 每事故 1 次、benign 分類、等驗證、統計） | 🔴 Sol 判 FIX，要第三輪 | 分支 claude-self-repair-20261130 |
| A7 | Tennis TML 身份錯配：停止 ingest 覆寫姓名 | 🟡 分支已 push；歷史修復第三輪排隊 | 分支 claude-tennis-identity-20261130 |
| A8 | HKJC 騎練組合／人馬歷史下跌：診斷＝正常（≥10 仗門檻、近 6 場窗口）；補缺口 A/B（人馬歷史 fallback 兩季表、騎練組合收縮） | 🟡 Terra 排隊 | 分支 claude-hkjc-jt-gap-20261130 |
| A9 | AU 四個假設修正 arm（同場未上過名、休後第三仗、隔 36–89 日、大幅縮程）＋發現窗前歷史檢查 | 🟡 Terra 排隊 | 分支 claude-auarms-20261130 |
| A10 | Forward：網球向市場收縮（0.9 市場＋0.1 模型）、NBA 助攻低估、NBA 三分高估 | 🟡 Terra 排隊 | 分支 claude-fwd-20261130 |

## B. 11-30 下半場新加

| # | 項目 | 狀態 | 備註 |
|---|---|---|---|
| B1 | **Tennis／NBA 死來源、死欄位盤點** → 剷走冇用嘅 | 🟡 | 先盤點：每個來源最後更新、每個欄位填充率、有冇入模型 |
| B2 | 用穩定新來源補返數據；加新而有用嘅數據 | ⏸ 盤點後列方案 | 每個新欄位要做洩漏檢查（落注嗰刻拎唔拎得到） |
| B3 | **每日數據健康總檢腳本**（評分 leaf、數據欄位、來源新鮮度、排程輸出）四個 domain | 🟡 | 一樣嘢一個標準：整合現有 field_health、data_contract、field_health_sports、job_freshness、health_sweep，唔重寫門檻 |
| B4 | 數據補返之後 Tennis／NBA 重新 fit／調整模型 | ⏸ 等 B2 | 一定過 model-regression-gate；網球重播、NBA evaluate.py |
| B5 | **四個 forward tracker 核實有冇正常計數** | 🟡 | 已見：Tennis Sportsbet 對 Betfair 0/1000（11-16 起）；HKJC EXP-20261016-53 計數 None；AU EXP-20261125-08 0/7；HKJC EXP-20261008-03 137/80 同 NBA S2 14/14 夠數未判；HKJC 11-23/24 嘅只計到 11 場 |
| B6 | Portfolio 自學面板保留期 | 🟡 | 頁面維持 7 日；原始覆盤檔 >14 日歸檔（唔刪，假設證據要追溯） |
| B7 | 改善空間（gap_report）四個 domain 逐項做＋更新頁面 | 🟡 | AU／HKJC／Tennis 缺口多 |
| B8 | 假設帳全部有人跟 | 🟡 | 19 條：重標後 watching 由 L3 自動判；AU 4 條加修正 arm（A9）；網球合併做收縮 forward（A10）；NBA 助攻／三分 forward（A10）；HKJC 2 條部分覆蓋，L3 判 bias |

## C. 決策紀錄
- 11-30 Kelvin：Codex 40pp 今明兩日用盡；Terra／Astra 超預算照派。
- 11-30 Opus：AU 假設 9／14（>90 vs ≥90 日）合併，統一 ≥90。
- 11-30 Kelvin：批准網球收縮＋NBA 助攻 forward；Opus 加埋 NBA 三分（冇專屬 arm）。
- 規矩：假設只可以用出世之後數據驗證；唔可以由覆盤直接上 live；上線由 Kelvin 決定。
