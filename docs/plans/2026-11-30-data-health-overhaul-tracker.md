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
| B1 | **Tennis／NBA 死來源、死欄位盤點** → 剷走冇用嘅 | 🟡 | 盤點完：**WTA 官方發球數據 11-05 起死（11-06 重建誤剷 ingest_wta_stats）→ 搬返（Hydrogen，分支 claude-wta-20261130）**；jeff_sackmann 6 月停（上游停更，已退役）；composite player-stats 7-30 停（mock，已冇用）；NBA 26 個退役欄仍寫 null → 停寫（Hydrogen，分支 claude-nbaclean-20261130）。發球 profile 65%：Challenger 男子 TML 已有（98%）；缺 WTA（修緊）＋WTA125／ITF（冇免費穩定來源） |
| B2 | 用穩定新來源補返數據；加新而有用嘅數據 | ⏸ | 網球：WTA 搬返後補 11-05→今日；ITF／WTA125 發球只有付費來源 → **Kelvin 11-30：唔用任何付費來源**，呢部分維持缺口。ESPN 網球（已經用緊做賽程／賽果，provider=composite）實測冇逐場發球數據；但有免費新資料可試：**持拍手、身高、出生日期**（core athletes API）、每週排名積分、搶七比分 → 候選新特徵（要洩漏檢查＋model gate）。NBA 候選（未研究）：盤口隱含球隊總分／讓分做情境、ESPN box 自建對位防守（重建 team_dvp）、節奏、休息／背靠背／旅程、球證。每個要洩漏檢查 |
| B3 | **每日數據健康總檢腳本**（來源新鮮度＋欄位＋排程＋覆蓋缺口）四個 domain | 🟡 Sol 覆核排隊 | `.agents/scripts/data_health_daily.py`＋launchd 07:45＋健康.sh 一節（695c6dbc，分支 claude-data-health-daily-20261130）。第一次跑即捉到 WTA ❌ |
| B4 | 數據補返之後 Tennis／NBA 重新 fit／調整模型 | ⏸ 等 B2 | 一定過 model-regression-gate；網球重播、NBA evaluate.py |
| B5 | **四個 forward tracker 核實有冇正常計數** | 🟡 | Hydrogen 核實：HKJC 1016-53 count 寫死 None（bug）；NBA S2、HKJC 1008-03 已判但總板仲 ready（顯示 bug）→ 修緊（分支 claude-fwdfix-20261130）；網球 Sportsbet 對 Betfair 71 場得 1 注＝條件近乎冇樣本（設計問題，⏸ Kelvin 決定改唔改）；HKJC 11-23/24 arm 由 11-26 先計（正常）；AU 幾個少見條件（正常）。原記錄：Tennis Sportsbet 對 Betfair 0/1000（11-16 起）；HKJC EXP-20261016-53 計數 None；AU EXP-20261125-08 0/7；HKJC EXP-20261008-03 137/80 同 NBA S2 14/14 夠數未判；HKJC 11-23/24 嘅只計到 11 場 |
| B6 | Portfolio 自學面板保留期 | 🟡 | 頁面維持 7 日；原始覆盤檔 >14 日歸檔（唔刪，假設證據要追溯） |
| B7 | 改善空間（gap_report）四個 domain 逐項做＋更新頁面 | 🟡 | 第一步清假缺口（未成熟週、網球欄名夾真 ID、HKJC 換騎係事件欄、quote.line 按盤口類型）→ Hydrogen（分支 claude-gapclean-20261130）。真缺口：AU 試閘證據弱 63%、網球發球 profile 65%／場地分層 15%、HKJC 人馬歷史（A8 A/B）|
| B8 | 假設帳全部有人跟 | 🟡 | 19 條：重標後 watching 由 L3 自動判；AU 4 條加修正 arm（A9）；網球合併做收縮 forward（A10）；NBA 助攻／三分 forward（A10）；HKJC 2 條部分覆蓋，L3 判 bias |

| B9 | 分工模式加 Sonnet／Haiku 層（Gemini／Codex 之後、Opus 之前；覆核設計唔落）；Gemini 429 按真重置停派；TeamSplitTest 隔離（Gemini 停派令所有 release gate 紅） | 🟡 發佈緊 | 分支 claude-balance-sonnet-haiku-20261130 |
| B10 | WTA 官方發球數據搬返（含 serve profile 讀 wta_match_stats、CLI 補數） | 🟡 一個測試紅，Sonnet 修緊；之後重播＋model gate＋補 11-05→今日 | 分支 claude-wta-20261130 |

| B11 | **網球精選數據完整度門檻（live，12-01 起）**＋`no_data_gate` shadow（EXP-20261130-01） | 🟡 發佈緊；Sol 重置後補審 | 分支 claude-tennis-data-gate-20261130 |
| B12 | 每日覆盤 AI 解讀＋調查員 Sonnet 後備（Gemini 停到 12-03） | 🟡 發佈緊 | 分支 claude-review-fallback-20261130 |
| B13 | 改善空間清假缺口（AU 12→1、HKJC 2→1、網球 52→33） | 🟡 已推分支，待發佈 | 分支 claude-gapclean-20261130 |
| B14 | 分工模式 Sonnet／Haiku 層＋Gemini 429 真重置＋測試隔離 | ✅ | 7b692bdc |

## C. 決策紀錄
- 11-30 Kelvin：Codex 40pp 今明兩日用盡；Terra／Astra 超預算照派。
- 11-30 Opus：AU 假設 9／14（>90 vs ≥90 日）合併，統一 ≥90。
- 11-30 Kelvin：批准網球收縮＋NBA 助攻 forward；Opus 加埋 NBA 三分（冇專屬 arm）。
- 11-30 Kelvin：多用 Sonnet／Haiku 慳 Opus；唔考慮任何付費數據來源。
- 11-30：Gemini（Hydrogen）個人額度用晒，12-03 18:33 先重置；期間 Hydrogen 工作改交 Sonnet／Haiku subagent。
- 11-30 Kelvin：精選「數據唔齊唔上」即刻 live＋紙上追蹤舊規則；賽事級別由 Opus 決定 → 唔另加級別規則（完整度門檻已排除 ITF／WTA125，一個標準）。
- 規矩：假設只可以用出世之後數據驗證；唔可以由覆盤直接上 live；上線由 Kelvin 決定。
