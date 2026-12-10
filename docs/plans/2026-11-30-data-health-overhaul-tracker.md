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
| A7 | Tennis TML 身份錯配：停止 ingest 覆寫姓名 | 🟡 分支已 push；根因修正等 Sol、歷史修復升級 Astra 設計（12-01） | 分支 claude-tennis-identity-20261130 |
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
| B10 | ~~WTA 官方發球數據搬返~~ | ❌ **唔發**：更正 —— 唔係誤剷。EXP-20261026-04 試過接入定價，Brier 0.2645→0.2760 變差 REJECT；11-06 係刻意剷（EXP-20261127-70）。分支保留做記錄 | 分支 claude-wta-20261130（棄用） |

| B11 | **網球精選數據完整度門檻（live，12-01 起）**＋`no_data_gate` shadow（EXP-20261130-01） | ✅ 76e6c3c2；Sol 補審做緊 | 分支 claude-tennis-data-gate-20261130 |
| B12 | 每日覆盤 AI 解讀＋調查員 Sonnet 後備（Gemini 停到 12-03） | ✅ d1895c29 | 分支 claude-review-fallback-20261130 |
| B13 | 改善空間清假缺口（AU 12→1、HKJC 2→1、網球 52→33） | 🟡 已推分支，待發佈 | 分支 claude-gapclean-20261130 |
| B14 | 分工模式 Sonnet／Haiku 層＋Gemini 429 真重置＋測試隔離 | ✅ | 7b692bdc |

| B15 | NBA 情境特徵（全場總分線／隱含隊總分、Pace、按位置防守）shadow＋回測 | 🟡 Sonnet 做緊（第一步：收集＋shadow＋回測；第二步：過 model gate 先入分） | 分支 claude-nbactx-20261130 |
| B16 | 網球 Sportsbet 對 Betfair forward 停（Kelvin 決定）；Betfair 改做精選 CLV 基準 | 🟡 Sonnet 做緊 | 分支 claude-sharpclv-20261130 |

| B17 | 12-01 00:00 收貨：Sol 判 FIX 嘅 learning（round 3）、週審 #1#6#10（round 3）、每日數據健康（round 2，連 WTA 改已退役）→ Sonnet 改緊；Sol 補審三個（精選門檻、四條細分支批次、自動維修 r3）做緊（--force） | 🟡 | |
| B18 | Terra 做唔完（Codex 沙盒寫唔到外置碟／數據唔夠）：AU 四 arm（歷史快照冇 tags）、網球身份修復（事件 ID 含雙方 ID，要重設計）、HKJC A/B（兩季表未證 PIT；騎練組合加減分實際要 ≥40 仗）、網球收縮 forward（首次模型＋最早報價未還原）、WTA 評估（作廢）→ 改交 Sonnet 逐項重做 | 🟡 | |
| B19 | NBA 助攻／三分 forward（EXP 草稿 B/C，評估腳本＋tracker 接好，20 測試過） | 🟡 待收貨＋改 EXP 編號（撞號） | 分支 claude-fwd-20261130 |
| B20 | Astra 設計 AU 首次可見日期閘：三步（Formguide 擷取時寫 append-only 首見表 → 兩個評分器共用 as-of 查詢 → 對分後切 live） | 🟡 設計收到，待實作 | |

| B21 | NBA 比賽情境特徵（總分線／隱含隊總分、節奏、按位置防守） | ❌ REJECT（EXP-20261201-01）：S 層變差（log loss +0.0034 CI 唔包 0）、MS 冇分別；唔入 main | 分支 claude-nbactx-20261130 |
| B22 | 網球收縮 forward（EXP-20261201-04） | ❌ 唔開：功效 ~1%；發佈 model_prob 已經係 market.blend；真正問題喺揀注用原始 edge → 建議新精選 shadow arm「收縮後 edge 揀注」（未開，等 Kelvin） | 分支 claude-tennis-shrink-fwd-20261201 |
| B23 | 異地備份 5 日冇成功（上載卡死） | 🟡 發佈緊（細舊＋按大細逾時＋續傳＋單組失敗唔拖垮）；⏸ Kelvin：rclone 共用 Google client_id 2026 年內停用，要自己建 client_id | 分支 claude-offsite-timeout-20261201 |
| B24 | 每日數據健康第二輪（Sol 8 項 FIX＋網球 D−2 誤報） | 🟡 Sol 再覆核 | 8b314e85 |

| B25 | 12-01 05:00 進度：網球精選備註 ✅ 8656a00b（啟用時 DNS 斷咗一次，但之後排程 run 已部署，live 已見）；異地備份修正 ✅ 42899b20（04:00 run 用新 code 跑緊）；精選數據門檻跟進（統一抽 profile、no_data_gate 起點、舊規則序列、同日比較判法）等網球重播；NBA 清死欄 push_failed → 新分支重發；覆盤歸檔＋forward 總板 Opus 覆核後發佈緊；改善空間等 NBA 清死欄先發（同改 field_health_sports）；Terra 做緊數據健康 r3／週審 r4／AU arm r2；Sol 最後覆核自學循環／自動維修 | 🟡 | |

| B26 | 12-01 06:45 進度：✅ NBA 清死欄 be32e15c、覆盤歸檔 4a97683e、改善空間清假缺口 fdd1f11c（已用生產 code 重新生成：AU 12→1、HKJC 2→1、網球 52→33）、forward 總板 59e90f57、自學循環 5208a2a3（Sol 四輪 SHIP）＋真假設帳 retag 已 apply（備份 .bak_2026-12-01；13 watching、6 merged、1 void、0 covered）；異地備份新 code 跑緊（23 組已上載，網球 DB 上載中）。🟡 Sol 最後覆核：週審 #1#6#10、自動維修 r5、精選門檻跟進 r2；Sonnet：數據健康＋AU arm；NBA 助攻／三分 forward 分支待 Sol | 🟡 | |

| B27 | 12-01 08:45：✅ 週審 #1#6#10（異地備份 profile＋續傳 journal 跟 profile、AU 回退原子、週審清單）已發佈；異地備份 04:00 run 上載完 4 個鐘後 manifest 加密失敗（舊 code 吞原因）→ 加密改內置碟暫存＋重試＋保留 stderr，發佈中；聽朝 04:00 會全部重傳一次 | 🟡 | |

| B28 | 12-01 12:30（新 session 接手，offload-max；Codex 5 小時窗 11:20 到 86% 停派，最後兩份覆核 Opus 自己做）：✅ AU 首次可見閘第 1 步 b5c53cc4（Sol SHIP；舊 Formguide 遷移留待第 2 步）；✅ 自動維修 0d2a881d（Sol 多輪，剩診斷指紋「連續兩輪冇 manifest」邊界 Opus 判可接受）；✅ AU 四個修正 arm bcd84583（第一次發佈因 AU 模型說明未重新生成被 gate 擋，已補）；🟡 NBA 助攻／三分 forward（Sol SHIP；主指標 Opus 定：全部轉大盤方向＋按日球員項目線去重，避免大細逐對抵消）發佈中；🟡 每日數據健康（Terra 7 輪、Sol 6 輪、最後 Opus 覆核；第一次發佈撞 `$DHD_RC）` shell 陷阱，已修重發）；🟡 精選門檻跟進（Sol SHIP）等網球重播；🟡 Betfair CLV（Opus 覆核 PASS）等重播完喺 DB 複本重算 EXP-20261201-10 數字再發 | 🟡 | |

| B29 | 12-01 13:30：✅ NBA 助攻／三分 forward c66787ed；✅ 每日數據健康 a4b3964b（launchd 已喺 wongchoi-scheduler 裝好，07:45；第一份報告捉到 TML history_lowtier identity_conflict_held＝A7 掛錯人，同兩個撞鎖未補跑排程）；✅ 精選門檻跟進 1bb250e9（重播 2,466 場數值差異 0；唯一差異 0.069→0.068 係 Python 3.14 `sum()` 補償加法，3.9 重跑一致）；✅ 停 Sportsbet 對 Betfair＋Betfair CLV 012bbf87（重算：104 場，Betfair 收市 log loss 0.589 對模型 0.666；正式 betfair_clv 表發佈前係空，唔使重算）；🟡 AGENTS.md 網球一節更新發佈中。⏳ 15:50 Codex 重置後自動派：Sol 覆核網球身份根因修正、Astra 設計歷史修復（Terra 三輪失敗升級） | 🟡 | |

| B30 | 12-01 16:30（Kelvin「go ahead」HKJC A/B＋AU 首見閘 2–3）：網球身份 —— Sol 判根因修正 FIX（完全唔改名會令縮寫名對唔到 Sportsbet → DISPUTED 冇盤；held 彙總要入 source-errors），Terra 已修（同人先升級姓名），Sol 第 2 輪覆核中；歷史修復 Astra 六步設計（逐場撤銷錯配再重匯、複本 dry-run、排名＋Elo 一齊驗、定價重播、單一 transaction）→ `designs/2026-12-01-astra-tennis-tml-identity-repair.md`，根因上線後開第 2 步。HKJC A/B（改號 EXP-20261201-20）：Astra 設計 → `designs/2026-12-01-astra-hkjc-jockey-history-combo.md`（C1 用 hk_history 當季＋上季逐仗；C2 10–39 仗組合殘差 k=20；功效 5 種子 ≥3 PASS 先開），Terra 做第 1–4 步（外置碟 worktree）。AU 首見閘第 2 步：Terra 第 2 輪（遷移、旁路表、dry-run）；第 3 步切 live 要第 2 步上線兼數據累積 | 🟡 | |

### 重置之後（Kelvin：Codex 用盡後重置、返 balance 模式）要接住做
1. **精選門檻跟進第三輪**（wt-gate2，HEAD 8d2671f4，網球 636 測試過）：重播（Sonnet 撞 5 小時上限中斷）要重跑；冇數值差異就 Opus 覆核後發佈。
2. **每日數據健康**（wt-dh，d8b02c30）：Sol 最後一輪 FIX —— 網球／AU 活躍訊號要用 run 自己嘅目標賽日（tennis daily 18:00、AU discover.race_day）、AU discover 回空當失敗唔當零場、HKJC watch 見過嘅賽日、TML 匯入結果、退出碼 2＋舊成功唔可以判自癒。
3. **自動維修**（wt-repair，0bcc7ed1）：Sol FIX —— 新 stdout＋昨日 manifest＋exit 75 唔可以判自癒；pending 分支唔可以跳過已 bad 嘅告警升級；舊格式回填一次後空 first_seen 要用今次偵測時間。
4. **AU 修正 arm**（wt-auarms）：Terra 做緊最後修正（家族原子封存、NaN p 值當 FAIL、功效說明）；之後 Sol 覆核＋發佈。
5. **NBA 助攻／三分 forward**（claude-fwd-20261130，2e9fc8be）：未 Sol 覆核、未發佈。
6. **Tennis 身份歷史修復**（claude-tennis-identity-20261130）：根因修咗（停止覆寫姓名）未發；歷史修復未做（事件 ID 含雙方 ID，要重設計）。
7. **HKJC 人馬歷史／騎練組合 A/B**：未做（兩季表未證 PIT；騎練組合實際加減分要 ≥40 仗）。
8. **週審 #2–#5 AU 首次可見日期閘**：Astra 三步設計已收，未實作。
9. **網球停 Sportsbet 對 Betfair forward＋Betfair CLV 診斷**（claude-sharpclv-20261130，EXP-20261201-10，602 測試過）：Kelvin 已批停，未覆核、未發佈。現時數字：Betfair 收市 log loss 0.5929 好過模型 0.6462（99 場）。
10. **⏸ Kelvin**：rclone 共用 Google client_id 要換自己嘅（https://rclone.org/drive/#making-your-own-client-id）。

## D. Kelvin 今日要求 → 狀態總表（逐句對返）

| 要求 | 狀態 | 去咗邊 |
|---|---|---|
| 健康巡查 6 個趨勢 | ✅ 查清 | 4 個刻意退役、AU Time 係延遲補數、HKJC 騎練組合正常（門檻）→ A8 |
| Astra 週審 10 項 | 🟡 #7#8#9 ✅；#1#6#10 等 Sol；#2–#5 Astra 設計排隊 | A1 A3 A4 |
| 週報：AU 賽果欄位 | ✅ W49 未完週假警報；gap_report 已修（B13） | |
| 週報：Tennis TML 停更／aces | 🟡 根因＝ingest 覆寫姓名致身份錯配（A7）；TML 落後 30 日待修復後重核 | A7 |
| 週報：NBA LedgerIsolationError | 🟡 測試寫入真帳；修正喺 A5 等 Sol | A5 |
| 抽取錯誤／模型用錯全部修 | 🟡 見 A/B 各項 | |
| 多用賽前線索、補數據缺口 | 🟡 盤點完；網球 WTA（B10）、NBA 候選（B2）、HKJC 人馬歷史 A/B（A8） | |
| Astra 審全部假設＋要唔要做 | ✅ 審完；重標 A5；AU arm A9；網球收縮＋NBA 助攻／三分 A10 | |
| 自學系統改善建議 | 🟡 A5 A6 B6 B12 | |
| tennis recovery 自動維修 | ✅ 528cec19；自動維修本身 A6 第三輪（Sonnet 做緊） | |
| HKJC 騎練組合 | 🟡 正常；補缺口 A/B 排隊（A8） | |
| Tennis 掛錯人歷史 | 🟡 Terra 第三輪排隊（A7） | |
| 冇 arm 假設 → 測試／forward | 🟡 L3 自動判 bias＋AU 修正 arm（A9） | |
| 開網球收縮＋NBA 助攻 forward | 🟡 排隊（A10，加埋 NBA 三分） | |
| 接手網球 session | ✅ 11-21 已收尾，冇未完成 | |
| 清死來源／死欄位 | 🟡 WTA 搬返（B10）、NBA 26 欄停寫（B1 分支） | |
| 穩定新來源補數＋加新數據 | 🟡 只用免費（B2）；WTA125 由 WTA 官方覆蓋；ITF 冇合法免費來源；比分代理只補 23%（待評估）；NBA top5：總分線／隱含隊總分、Pace、按位置防守、隊級賽程密度、傷病審計 | B2 |
| 每日數據健康腳本 | 🟡 寫好，Sol 排隊（B3） | |
| 數據返嚟後 refit 網球／NBA | ⏸ 等 B10 WTA 評估＋NBA 新特徵 | B4 |
| 四個 forward tracker 正常計數 | 🟡 bug 修好待 Sol（B5）；網球 Betfair 71 場 1 注＝設計問題 ⏸ Kelvin | B5 |
| Portfolio 自學保留期 | 🟡 頁面 7 日、檔案 >14 日歸檔（B6 待 Sol） | |
| 改善空間四個 domain＋更新頁面 | 🟡 清假缺口（B13）；真缺口逐項跟；發佈後要重新生成 gap_report | B7 B13 |
| 假設帳全部有做？ | ✅ 19 條全部有去向（見 B8） | |
| 多用 Sonnet／Haiku＋更新分工模式 | ✅ 7b692bdc | B14 |
| 唔用付費來源 | ✅ 寫入 AGENTS.md | |
| ESPN 幫唔幫到網球 | ✅ 冇逐場發球；有持拍手／身高／出生日期／排名 → 候選特徵（未做） | B2 |
| 精選「數據唔齊唔上」 | 🟡 發佈緊（B11） | |
| 理想係全部有數據 | 🟡 WTA 125 經 B10 補返；ITF 只餘比分代理（評估後先用） | |
| Gemini 停 69 鐘點算 | ✅ 改 Sonnet 後備（B12 發佈緊）；分工模式自動避開 | |
| Telegram 通知用戶睇到嘅改動 | 🟡 每批發佈後發 primary（11-30 晚已發一次進度） | |

### D2. Kelvin 12-01 新加要求（逐句對返）

| 要求 | 狀態 | 去咗邊 |
|---|---|---|
| HKJC 人馬歷史／騎練組合 A/B go ahead | 🟡 Astra 設計完；Terra 實作 C1／C2 開關＋dev dump，20:55 續跑功效 | EXP-20261201-20 |
| AU 首次可見閘第 2–3 步 go ahead | 🟡 第 2 步旁路表完成（唔做遷移：md 唔可逆）→ Sol 20:55 覆核；第 3 步切 live 要數據累積 | |
| 換騎扣分唔合理（換大騎師／人馬合拍都扣）＋客串騎師（紀仁安）點處理 | 🟡 開實驗 EXP-20261201-21（A 降級先扣／B 合拍唔扣／C 拎走／D 客串用 HKJC 全歷史收縮）；Astra 20:52 設計 | |
| 讀數張冠李戴（黃寶妮 4 仗寫成紀仁安） | ✅ dd7dbc34 | |
| 「首次策騎此駒」要 label | ✅ a66c2b99（虛線未入分，一個標準 jockey_history） | |
| NBA SGM 唔要朝早換注單（多數晚上已落注） | 🟡 做緊 | |
| NBA SGM 加 Sportsbet 連結（似大細盤／網球） | 🟡 做緊 | |
| 確保唔漏任何加落嚟嘅工作 | ✅ 呢張表 | |
| 改善空間逐項核實（做咗未／冇問題就移除） | 🟡 查完：AU 試閘 71% = 假缺口（六仗截斷 disabled_neutral 當弱）→ 修計法移除；HKJC 人馬歷史 = 做緊（EXP-20261201-20），清單亂連舊實驗 → 修；TML 30 日 = 週內最大值，實際 ~9 日 → 改最新值；**網球場地 11-15 起 0%（新發現死數據）** → Terra 21:00 修＋重播；break point 67% → 一齊查；winsor10 → 12-02 tracker 自動判 retain；NBA S2 → gate | gap_report／surface 分支 |
| NBA S2 開 gate 睇精選有冇更好 | 🟡 EXP-20261201-22 預先登記（精選重播 MS vs MS2，ROI 差 CI、換注數）→ Terra 21:00 | |
| 跑 MS2 gate 同時再改善 MS2 | 🟡 EXP-20261201-23 walk-forward 5 候選（凍結/擴窗重擬合/逐 stat/S+S2/MSR）＋Holm；贏家要紙上 forward 先上 → Terra 21:02 | |
| Codex 聽日重置，盡量 offload | 🟡 今晚 20:52–21:06 排咗 11 單 Codex（Astra×1、Sol×2、Terra×8）；Opus 只做計劃／收貨／發佈；撞 5 小時上限就順延 | |

## E. 四個旺財全面審計（Kelvin 12-01：full audit／health／bug fix／改善／refit，Codex 為主、多啲 Astra，一次 1–2 單）

| 步 | 內容 | 狀態 |
|---|---|---|
| 0 | 健康基線（12-01 21:20）：4 ❌ —— 主 checkout 落後 28 commit ✅ 已 ff；AU 12 個 11-28／29 賽後抽場次 ✅ 補排除（發佈中）；**AU 30 日 SLO 57.3%**（網球 94.9%）→ 交 Astra AU 審計追根因（連埋點解週末成批賽後重抽、結果 CSV Time 40%）；異地備份（已知，12-02 04:00）；內置碟 14–15GB（worktree＋暫存 <2GB，係系統層面，未急）；未保存 worktree 6 個 ✅ 全部 commit＋push（gear-events 分叉推去 -local-20261201） | 🟡 |
| 1a | Codex 總隊列 14 單（一次 2 單，12-02 01:52 額度重置後自動行；進度 scratchpad audit/queue-progress.txt）：先清今晚積壓 10 單，再 Astra 審計 AU＋HKJC | ⏳ |
| 1b | Astra 深度審計 NBA＋網球 | ⏳ 排隊 |
| 2 | Opus 分流：bug → Terra 修＋Sol 覆核＋發佈；改善／refit → 預先登記＋功效＋model gate；唔值得 → 記原因 | ⏳ |
| 3 | 逐批執行（每次 1–2 單；Terra 兩次唔掂升 Astra） | ⏳ |

### E2. 12-02 進度（Codex 12-02 15:52 重置；只准一條隊列 ≤2 單、唔自動重試）
- ✅ 上線：gap_report 修正 5c92ecde；AU 首見閘第 2 步 e774a858；Sol 三項修正 87a82908；codex 預算分攤 424cfb5b；NBA 精選「點解揀」＋SGM C 復出 forward（EXP-20261202-01）ee171e92；文件：EXP-20 判決 196b28b0、MS2 記錄 fb41a93a。
- ❌ REJECT：HKJC 人馬歷史 C1（dev PASS、holdout 確認唔到）、C2（冇訊號）。
- 更正：MS2 11-27 已上線（Opus 冇查清楚就開 gate；記憶已記）。
- Astra AU 審計 10 項：#1 開跑後改排名（9 場）、#3 Time 合併 2,727 可補、#5 未開盤豁免矛盾、#8 首見查詢 755MB、#9 Sunshine Coast Poly → queue3 修；#6 覆盤口徑 Opus 定「逐場開跑前最後已發佈版」；#2 排除場地可用賽前快照回放、#10 新研究 → 稍後。
- 隊列：queue2（網球場地 r3、Astra HKJC／NBA／網球審計）→ queue3（AU 修正兩單、換騎 A/B/D）。
- 已知 bug 待修：codex_delegate 讀數過舊時連探測都攔（12-02 用 codex exec 手動解）。

### E3. 12-02 傍晚
- NBA 失手假設（EXP-20261202-02）：H2 分歧 ≥15pp 支持（−7pp，Holm .0015）；H1 分鐘突變、H3 前場缺陣籃板、H4 主力復出全部唔支持（Kelvin 理論；模型＋市場已計入）。精選紙上 shadow EXP-20261202-03：DS／AV_H1／AV_H3／AV_H4 四 arm（12-03 起，被剔注 150 判，Holm）＋SGM_AV（SGM 復出 forward 內）。實作 → queue3。
- Astra HKJC 審計：M 字頭馬晨操全漏（46/46）＋連帶漏轉場分（竹蜻蜓 +1.12）、退出當上仗、表現數字路程估錯、forward 配對門檻、10/07 排除、快照揀選、證據路徑、初出顯示 → queue3 四單 Terra。
- 網球場地：Challenger 11 月 561/592（95%）；Sol 覆核排 queue3；Opus 本機重播（main 對後備）跑緊。
- Codex：15:52 重置後兩份 Astra＋三單 Terra 已用 5 小時窗 92%（週 14%）；隊列 20:52 繼續。

### E4. 12-02 晚
- 網球場地後備影響量度：直接重播 0（上線後先生效，PIT 正確）；模擬 11 月 → 4.5% 盤 model_prob 變，中位 0.30pp、最大 2.78pp。已入 Sol brief。
- Astra 網球審計：精選重播偷睇下一輪價、主卡舊價（11/52 轉價／撤盤）、CLV 用混價勝率低估差距（0.1021 → 0.0832）、Elo `INSERT OR IGNORE` 留舊值（歷史修復時處理）、dashboard 理由／機率顯示、manifest 遮住部分失敗、資料年齡假設 → queue4 四單 Terra。
- Astra NBA 審計第二次撞 5 小時上限失敗（冇自動重試）→ queue4 最尾單獨重派。
- 隊列：queue3（AU×2、換騎、NBA 避開 arm、HKJC×4、Sol 場地）等 12-03 01:57；queue4 只喺 queue3 正常完成後開。週額度 30%。

### E5. NBA 主力傷退／復出 blind spot（Kelvin 12-02：「blindspot 太大，要修；要全面」）
- M1 MS2 分歧項 REJECT（EXP-20261202-04）。
- M2 持續傷缺分鐘（EXP-20261202-05 NEEDS MORE TESTING → Kelvin 決定先上線＋rollback forward EXP-20261202-06）：ef1980a2 待 Sol（queue3 第一單）；Ware 12-03：v2 24.9 → M2 26.0（實際 29–31），只追到部分。
- M3（Astra 設計，queue3 第一對）：情境矩陣 —— 傷退（頂上嘅人／本身正選隊友／板凳）、復出（本人限時／頂上嘅人回落／正選隊友 usage 收返）、多人同時缺陣、位置角色、對手方；分鐘＋每分鐘產出；先做歷史量化研究交 Opus 揀格再建模。depth chart 路線已 REJECT（EXP-20261121-60）。

### E6. 12-03 凌晨
- ✅ **NBA M2 上線 e4f07a72**（Sol 三輪：持續傷缺定義、ledger 記錄、tracker SR／M2F 摘要 KeyError、M2F 剔 tip_unknown、dashboard 按模型 ID 顯示 M2 欄）；Telegram 已發。M2F forward 監察中。
- AU 數據（audata）：Terra 做咗時間只補空值＋`Time_Source`、首見查詢懶讀、Sunshine Coast Poly；commit f40eb651（分支 `claude-au-audit-data-20261202`），Sol 窄覆核跑緊。未套用正式資料（2,727 補值要 dry-run 核數）。
- NBA 避開 arm（disagree）：Terra r1 冇改檔（卡喺重建 v1 精選）→ 改用已發佈 `featured_records`，r2 排 queue4 第 2 單（wt-nbahyp 已 ff 去 e4f07a72）。
- AU 開跑後封存：r2 排 queue4。

## C. 決策紀錄
- 11-30 Kelvin：Codex 40pp 今明兩日用盡；Terra／Astra 超預算照派。
- 11-30 Opus：AU 假設 9／14（>90 vs ≥90 日）合併，統一 ≥90。
- 11-30 Kelvin：批准網球收縮＋NBA 助攻 forward；Opus 加埋 NBA 三分（冇專屬 arm）。
- 11-30 Kelvin：多用 Sonnet／Haiku 慳 Opus；唔考慮任何付費數據來源。
- 11-30：Gemini（Hydrogen）個人額度用晒，12-03 18:33 先重置；期間 Hydrogen 工作改交 Sonnet／Haiku subagent。
- 11-30 Kelvin：精選「數據唔齊唔上」即刻 live＋紙上追蹤舊規則；賽事級別由 Opus 決定 → 唔另加級別規則（完整度門檻已排除 ITF／WTA125，一個標準）。
- 11-30 Kelvin：ITF 唔做（冇合法免費數據；精選門檻已排除；比分代理路線放棄）。
- 11-30 Opus（Kelvin 授權決定）：ESPN 網球持拍手／身高／年齡唔攞 —— Elo＋發球數據已涵蓋大部分，預期幫助細；數據多咗再考慮。
- 11-30 Kelvin：NBA 總分線／隱含隊總分、Pace、按位置防守 → 收集＋試入分（過 model gate）。
- 11-30 Kelvin：停網球 Sportsbet 對 Betfair forward（EXP-20261116-23）；Opus 提議 Betfair 數據改做精選 CLV。
- 規矩：假設只可以用出世之後數據驗證；唔可以由覆盤直接上 live；上線由 Kelvin 決定。

### E7. 12-03 傍晚（新 Claude 帳戶接手；04:30 記憶體不足後 18:11 重開機）
- 重開機令舊 scratchpad（brief、隊列腳本、r-*.md）全部冇咗；已由 `~/.codex/sessions` 抽返已完成 Codex 嘅 brief 同結果（Astra AU／HKJC／網球審計、M3 設計、換騎 brief）。NBA Astra 審計未完成（撞上限），之後要拆細重派。
- **新工作區喺外置碟**（重開機唔會冇）：`/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/overhaul-20261203/`（`queue.sh`、`jobs.tsv`、`briefs/`、`results/`、`queue-progress.txt`）。一條隊列、同時 ≤2 單、失敗即停唔重試。
- 異地備份 ✅ last_success 12-03 04:08（交接講未更新係誤讀）。
- AU evening 11-21 起十幾晚 partial 根因：每晚 Sportsbet 全場賽果由 07-01 起重建（650 場次），memo 指紋一變就全部重 parse、由最舊做起，忙時 1,800 秒只做 ~200 個 → 最新賽果反而入唔到全場欄。修：45 日滾動窗（分支 `claude-au-sched-fix-20261203`）＋ Terra r1 未開盤豁免（Sol r1 FIX 已修：只豁免全場零價）。
- 網球 TML 覆蓋 ⚠️ = 身份閘攔住衝突行（KE64 等），即「TML 身份歷史修復」待辦，唔係匯入壞。
- 自動維修 Luna 後備診斷唔識用工具（只列工具清單）→ 跟進：後備改 Terra low。
- HKJC 晨操 ID（Astra #1#2）、forward 門檻（#5#8）：Terra r1 → Sol FIX → r2 隊列中。

### E8. 12-03 晚 → 12-04 朝（Opus 自動跑；Kelvin「auto run until we finish」）
已上 main（全部 Sol SHIP、full gate 過、Telegram primary 已報）：
- f409c78d HKJC 晨操官方 ID＋品牌後備；8c382672 HKJC 表現數字官方路程（dev REJECT 但 Kelvin 批「數據修正」上）。
- 62d97447 網球審計（精選數據閘、重播用當時賽程狀態）；7e43a0c0 網球場地後備（r1–r10，as-of 版本化 `meta_changed_at`）。
- 3bda9144 NBA 避開 arm 紙上評估＋tracker；**事故**：用 `git checkout 分支 -- 檔` 砌 release 覆蓋咗 Ladbrokes／SBE 5 個 forward 登記 → 35ab3093 三方合併補返（記憶：release-checkout-overwrite-drops-main-changes）。之後一律 `merge --squash`／`apply --3way`。
- f0ff9844 HKJC forward tracker 版本化證據、7 日讀者窗、首次達標 at-least-once。
- **b57ddace NBA M3 上場時間上線**（12-04 21:00 起；EXP-20261203-01 修訂 7／8）：dev (a) 受影響 MAE −0.150 [−0.243,−0.059]；今季 (b) log-loss +0.00001 [−0.00008,+0.00009] 冇顯著變差；returning 特徵今季未驗到（21:00 仍 Out）；M3F forward 監察；`WC_NBA_MINUTES_MODEL=m2` 退回。生產 id `nba_engine:ms2m3:208dc2de:7fd7e774f78377ba` 已核。

### E9. 12-04 下午至晚間（Gemini Orchestrator / Balance Mode + Colab CLI）
已上 `main`（全經 Sol **`SHIP`** + 乾淨 `merge --squash` + `./保存.sh` 16 套完整測試通過 + Telegram primary 已報）：
- **`07d9b9dc3de7`**：網球審計 #2/#3/#6/#7/#9（Sportsbet `visible_price` 檢查 `market_coverage` 嘅 `groups_failed`／`groups_skipped`（連 `null`）／`listed`，Betfair CLV 排除 1–1 等平局，寫入 `event_markets` `source_warnings`；Cloudflare Dashboard 已部署）。
- **`365f923e4ca3`**：HKJC 審計 #3/#6/#7/#9（形式標籤排除退出馬、`first_post_time` 嚴認開跑時間兼必有 R1、`hkjc_shadow_monitor`／`model_probability`／`unified_reflector_core` 無賽前快照嚴格拒評或隔離跨賽日佇列；補 `test_offload_prediction_snapshots.py` 夾具）。
- **`2360ad48dde7`**：自動維修規則＋異地備份狀態加固（`known_cause`／`later_success` 同 domain／同日／同 mode 及拒發隔離、`Killed: 9`／`running` 殘留唔當自癒、`_historical_cutoff` 支援 `approx_end` 同 `YYYY/MM/DD` rclone 時間戳、`TZ=UTC` 可攜回歸測試）。
- **`EXP-20261201-21`（`jchange3`）Colab CLI 完成並停機**：8-core CPU strict dev `<= 2024-07-31`（花 `~0.14 CU`，結餘 `254.72 CU`）；Calibration ＋ 5-seed `power_precheck`：B `0/5`、C `0/5`（`stop_low_power`）、D 正負皆負；Arm A `5/5 PASS (open)` → Full Dev（3,323 場）`REJECT`（`gold` dev `-0.11pp`、terminal `-0.20pp`）；holdout 0% 未觸碰，已寫入實驗記錄存檔（分支唔併入 `main`）。
- **`8eb5e3caea2f`**：`EXP-20261201-21`（`jchange3`）實驗記錄併入 `main`（`./保存.sh` docs-only quick gate `12.1s`；分支唔會併入 `main`）。
- 清走重開機中斷嘅 `self-repair-tennis-wong-choi-daily-20261203`（5,243 個半檢出刪除檔，無用戶獨有工作）。
- **Wave 2 完成項目（21:00–23:55）**：
  - **NBA Astra／research 三分區審計完成**（`wt-nba-audit`，detached `2360ad48d`）：`r-astra-nba-ingest.md`（0 P0 / 4 P1 / 1 P2）、`r-astra-nba-model.md`（0 P0 / 2 P1 / 2 P2）、`r-astra-nba-settle.md`（0 P0 / 4 P1 / 2 P2）。
  - **NBA ingest P1 修正已寫好待審**（`wt-nbafix`，分支 `claude-nba-ingest-p1-20261204`，`0de2421e`，`.agents/skills/nba/` 686 測試＋`--quick` 全綠）：已寫 `briefs/sol-nba-ingest-p1.md`，待 Sol 覆核。
  - **NBA settle 工作樹就緒**（`wt-nba-settle-fix`，分支 `claude-nba-settle-p1-20261204` off `8eb5e3ca`，待下輪實作 `r-astra-nba-settle.md` P1 #1–#4＋P2 #6）。
  - **今晚 `2026-12-05 21:00` Live NBA M3 首次核實通過**：run manifest `succeeded`（9m50s、0 error/warning）；454 腿＋1,122 條帳本全帶 `nba_engine:ms2m3:208dc2de:7fd7e774f78377ba`、`p_ms4`、`p_ms2_m2`；4 隊 `m3_history` 正常（PHI:5, ATL:4, SAS:6, DAL:2）；今晚 `fg_out=[]`/`returning=[]`（無回退），`M3F` 正常列喺 `forward_tests/nba.json`。尚待 Opus 確認 `EXP-20261203-01` M3F 門檻字眼。
  - **Ladbrokes 每日「停止分析」誤會查清＋Dashboard 修正過 Sol `SHIP`**：`nba_ladbrokes.py` 其實喺 `2026-12-05` 21:04 正常跑完兩場（`PHI_ATL` 199/237 腿→`1.89x`、`SAS_DAL` 189/217 腿→`1.97x`）並於 21:12 部署 Cloudflare，純因兩場 `< 2.0` 全判 `NO_BET quote_under_2`，舊 dashboard 唔匯出／唔顯示 `NO_BET` 活動而淨係展示 `2026-12-04`。已於 `wt-lb-ui`（`claude-nba-ladbrokes-ui-20261204`，`20eee2bd`）修正（`ladbrokes_activity`＋`ladbrokes_scanned_days` 統一日期邊界＋主頁清楚寫明當日已分析場數、取得組合報價場數同各場 `NO_BET` 原因，不改模型／ROI），`test_nba_tracking.py` 50 passed、`test_static_template.mjs` 170 passed、`./檢查.sh --quick` 全綠，並獲 Codex Sol 第五輪 **`SHIP`**（`r-sol-nba-ladbrokes-ui-r5.md`）。因今晚部機高負載（LoL／OBS）令 `./保存.sh` 跑去 `Shared Wong Choi` 53% 撞出無關 `F`，已潔淨中止 `task-1474` 並還原 `wt-lb-ui` 至 `20eee2bd`，待部機閒置後直接執行 `./保存.sh`＋Cloudflare 部署。
- **最新交接檔**：`~/WongChoiData/WongChoiControl/handover/2026-12-04-23h-handover.md`（接替 `2026-12-04-claude-handover.md`）。
未完成（交接）：
- **第一優先（無需寫 code）**：部機閒置時喺 `wt-lb-ui` 跑 `./保存.sh` 上線 `claude-nba-ladbrokes-ui-20261204`（`20eee2bd`）＋觸發 `wongchoi-scheduler` Cloudflare Dashboard deploy，然後刪走 `wt-lb-ui`。
- **第二優先（NBA）**：Sol 覆核並發佈 `wt-nbafix`（`sol-nba-ingest-p1.md`）；實作 `wt-nba-settle-fix`（延期／取消波處理、postgame 先計 ROI／校準後 deploy、`updated="nba_featured"`、`clv["pp"]`、forward 狀態修復）同 `r-astra-nba-model.md` P1（`Questionable` 復出政策＋`min_corpus_m2.py:22` 收市讓分時間戳）；Opus 確認 M3F 門檻字眼。
- **其他**：AU 逐場發佈版本索引（`task_39ea780f` 等 Kelvin 決定生效日同 D1 依賴）；AU 審計 #2/#10；網球 TML 身份歷史修復（`wt-repair` `0f50840a4`）＋Elo `INSERT OR IGNORE`/`v2`（`elo_history.py`，可卸載去 Colab CLI）＋tennisdata／heuristic 級別行；覆核自動維修 `self_repair_triage.py` Luna→Terra low 後備係咪仍需補寫。

## F. 12-05 → 12-10 進度（Opus，C8 同步）
- 自學循環：NBA 自學 arm 四 PR 全部上線（e1db6cd7 見證、9d412031 登記、57100cc0 盲期 runner＋tracker、e7f0d16e 判決）；冇登記 arm 前唔會判任何嘢，PASS 只係紙上、交 Kelvin。
- 網球自學 arm（SL-PR4c）暫停：80% 功效要 ~9,900 有效樣本，精選一年 ≤3,650；PR1 要改生產定價證據。分支 terra-tennis-arm-20261210 保留，重開要 Kelvin 揀範圍。
- 自動維修 E2：PR1 分類器（a9a7be1b，只出 shadow 候選，唔授權修復）、PR2 shadow 帳（48338cf7，0 執行，24h 窗回填自然恢復）。12-17 後讀 7 日數據先開 PR3 執行器。
- 改善空間：D4 TML 新鮮度誤報、D3f 網球場地級別診斷（328dc60f）；AU formline 回歸測試（cd0459a7）；AU going 審計（b74a9127，只係顯示層）；HKJC tracker＋judge（3a20c744）。
- 未做／卡住：C7 網球 TML 身份（冇免費獨立身份來源）、J2 AU 段速改模型、G2 NBA 盲點（等 Sol 洩漏覆核）、E3／E4、K2–K7、L6／L7、M 系列工具細項。總清單：`~/WongChoiData/WongChoiControl/handover/2026-12-07-opus-backlog.md`。
