# NBA 結算同追蹤審計（Gemini 只讀審計）覆核

2026-12-26。原審計 8 項全部未核實；今次逐項讀現行 code 核對。**淨係第 8 項改咗 code**（純乾跑輸出）。
其餘唔係假、證明唔到，就係會掂到紙上帳／追蹤歷史帳，按規矩只記低喺度，等 Kelvin 決定。
今次冇得行指令：新測試**未行過**。

## 已改

### #8 `nba_ladbrokes.py` `main` 乾跑預覽係死碼 —— 真，已修
- `run()` 入面 `return` 排喺 `if args.dry_run:` 之前，`would write …` 永遠唔會印。
- 修法：將預覽區塊搬去 `return` 前面。唔影響寫檔、deploy、注單。
- 測試：`tests/test_nba_ladbrokes.py::test_ladbrokes_main_dry_run_previews_without_writing`（舊 code 應該紅；未行）。

## 唔改，原因

### #1 `nba_sgm_edge.settle` last-write-wins、冇驗 `_verified_settlement` —— 未能證實
- 帳本 `ledger/<日>.jsonl` 唯一寫入口係 `nba_market_ledger.append_rows`，用 `_row_key`（settlement = `game_tag, player, market, line, side`）去重，
  所以同一條腿唔會有第二行 settlement；first／last-write 結果一樣。
- 唯一產生 settlement 嘅 `nba_market_ledger.settle` 每行都寫 64 位 `results_sha256`、`settled_at=now`、明確 `side`；
  生產呼叫（`nba_daily_schedule.py`）冇傳 `now`，所以唔會有未來時間。
- 就算要加閘，都係改 EXP-20261218-09 紙上 arm 嘅結算規則（歷史帳），屬第 3 類。
- **影響同量度**：如果日後有第二個寫入口，先值得加。量法：逐日掃 `ledger/*.jsonl`，數同一 `_leg_key` 嘅 settlement 行數 >1、
  同埋 `_verified_settlement` 唔過嘅 settlement 行數；兩個都係 0 就唔使改。

### #2 `nba_tracking._ledger_rows` 遇空行／壞行成日歸零、`excluded` 殘留半截 —— 部分真（只記低）
- 空行／壞行即成日 `settlement_unavailable`：係刻意 fail-closed（`_ledger_rows` docstring：「壞行一定要發現」，I208）。
  跳過空行 = 放寬檢查，唔做。`append_rows` 每行都係 `json + "\n"`，唔會寫空行。
- `excluded` 殘留：真。`_ledger_rows` 係 generator，壞行之前嘅 `no_prediction` 已經加入 `excluded`，`except` 只清 `settlements/actuals`。
  觸發條件做得到：`docs/plans/2026-12-25-i208-ledger-read.md` 已記低 `append_rows` 會喺上次寫到一半嘅行後面黏住寫，壞行可以留喺檔中間。
- 點解唔改：`excluded` 會入 `ladbrokes_excluded_ids`，而 `generate_static.py` 用佢決定保留定剔走舊發佈嘅 Ladbrokes 紀錄；
  `None in excluded` 仲會成日 `continue`。清空定保留，都會改變追蹤歷史帳顯示，屬第 3 類。
- **影響同量度**：只喺帳本有壞行嘅日子出現。量法：逐日用 `json.loads` 掃 `ledger/*.jsonl`，列出有壞行嘅日子，
  再比較嗰日「壞行前 `no_prediction` game_tag」同「全檔 `no_prediction` game_tag」有冇分別；冇分別就冇實際影響。
  根治應該喺寫入端（`append_rows` 寫前檢查檔尾係咪 `\n`），另開工作單。

### #3 `nba_ladbrokes.paper_arm` 冇核賽事身份／日期／開波前／`report_sha256` —— 未能證實（只記低）
- `Ladbrokes_Odds_<tag>.json` 只由 `capture()` 寫，寫之前已經用 `match_event(odds, events)` 配 snapshot 嘅 Sportsbet 賽事，
  而且寫入 `target_date`、`tag`；檔喺當日 folder，`_write_once` 唔覆蓋。
- 開波後先行：時間只會向前，開波後再試都一樣係開波後，「鎖死唔可以重試」冇實際損失；`nba_tracking` 讀時已剔 `quoted_at >= tip_at`。
- sidecar 對應：`paper_arm` 已經用 `build()` 重砌腿同 sidecar 逐腿對（`snapshot_leg_mismatch`）。
- 加閘會改變邊啲 Ladbrokes 紙上單寫得出（注單揀選／歷史帳），屬第 3 類。
- **影響同量度**：掃所有 `Ladbrokes_SGM_*.json`，對返同 folder 嘅 `Ladbrokes_Odds_*.json`：`tag`、`target_date` 一致率、
  `captured_at < event_start_time` 比率、`ladbrokes_event_id` 一致率。全部 100% 就冇需要加。

### #4 `nba_featured_clv.day_quotes` 漏 `late_write` —— 假
- `late_write` = 寫入時間 ≥ 開波，`post_tip` = 報價時間 ≥ 開波。CLV 要嘅係「開波前報價」，`day_quotes` 已經排除 `post_tip`、
  `tip_unknown`，再自己檢查 `captured_at < tip_off`。
- 凍結研究定義 `docs/experiments/patches/nba_featured_clv/clv.py`（EXP-20261124-71）同樣只排除 `post_tip`／`tip_unknown`，
  冇排除 `late_write`；現行同凍結定義一致。加 `late_write` = 改 CLV 量度定義，唔做。
- **如要再議**：量 `ou_two_way` 行入面 `late_write=True and post_tip=False` 嘅數目同佢哋係咪成為某個精選嘅收盤價；係 0 就冇分別。

### #5 `nba_tracking` `actuals` 用 `(tag, player, market)` 首筆 vs `nba_ou_sgm` 聚合 —— 真（兩邊規則唔同），只記低
- 同一球員同一 stat 唔同 line 嘅 settlement 可以喺唔同 run、唔同賽果 brief 寫入（例如 final refresh 加咗新 line），
  `actual`／`void` 理論上可以唔一致。`nba_tracking` 取首筆；`nba_ou_sgm._verified_actuals_by_stat` 任一 void 即 void、多個 actual 就唔結算。
- 統一會改精選紀錄嘅贏／輸／void（歷史帳），屬第 3 類。
- **影響同量度**：逐日按 `(game_tag, player, market)` 分組已驗證 settlement，數「組內有 void 又有非 void」同「組內 actual 多過一個值」嘅組數，
  再對出邊啲係精選紀錄用到。0 組就冇實際分別。

### #6 `nba_tracking` Ladbrokes `read_ok` 喺解析失敗時仍入 `ladbrokes_read_ids` —— 未能證實（code 路徑真，只記低）
- code 路徑真：`isinstance(data, dict)` 之後即 `read_ok = True`，之後任何 `AttributeError/TypeError` 都唔入 `failed_*`，`finally` 仲加入 `read_ids`。
- 但生產寫入端 `paper_arm` 只寫 dict 腿、`_write_once` 原子寫，暫時證明唔到真檔會出現呢種結構錯。
- 後果比審計講嘅重：`generate_static.py` 用 `ladbrokes_read_ids` 判斷「已讀妥」，會剔走舊發佈入面同 id 嘅紀錄，
  而新紀錄又因為出錯冇砌出嚟 → 嗰張紙上單喺 dashboard 消失。所以改法會改歷史帳顯示，屬第 3 類。
- 審計建議嘅「搬 `read_ok = True` 去最尾」唔啱：中間幾個 `continue`（排除場、錯日、開波後報價、非 BET）會令正常檔既唔入 read 又唔入 failed。
  較穩陣做法係喺 `except` 入面一律記 failed，同埋 `read_ok = False`。
- **影響同量度**：掃所有 `Ladbrokes_SGM_*.json`，逐個行一次同 `build_tracking` 一樣嘅解析，數出錯檔數；
  再對比最新發佈同上一版 `ladbrokes_records` 有冇 id 消失。0 就冇實際影響。

### #7 `nba_sgm_buffer_shadow.settle` last-write-wins —— 未能證實
- 同 #1：`append_rows` 去重保證同一 `_leg_key` 只有一行 settlement，呢度仲已經先過 `_verified_settlement`。first／last 冇分別。

## 「未確定」部分
- 其他模組讀 jsonl 遇空行崩：`sgm_edge_v1.jsonl` 等 forward 檔都用 `_atomic_rows` 原子成檔寫，唔會有空行或半截行；帳本經 `read_rows`（跳空行壞行）。未見觸發路徑，冇改。
- 雙 root 同檔靜靜回空：要睇生產 `roots` 設定，今次冇改。量法：列出 `build_tracking` 生產 `roots`，查有冇同一日 folder 同時出現喺兩個 root。

## 未做
- 冇行任何測試或指令；冇 commit、冇發佈、冇改 launchd／安裝腳本。
