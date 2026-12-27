# 2026-12-26 賽馬共用腳本審計（外部只讀審計）—— 未改項目

只記錄 **真、但會郁到診斷／學習輸入或歷史帳，所以冇改** 嘅項目。已修項目見同一批改動
（`ledger_io.py`、`field_health.py`、`miss_autopsy.py`、`post_review.py`）。

## A. miss_autopsy 冇賽前快照時退返讀 `meeting_dir`，仍當 `status: ok`（審計 #1）

- 證據：`miss_autopsy.py` `autopsy_meeting()`：只有 HKJC 且 `_post is None` 先回 `unverifiable`；
  其餘 `snapshot is None` 一律 `analysis_dir = snapshot or meeting_dir`。AU 場次目錄名冇合法日期時
  `au_prerace_cutoff()` 回 None → 一定冇快照 → 讀 `meeting_dir`。另外快照冇 `Data_Health.json` 會改讀
  `meeting_dir` 嗰份（可能係開跑後重寫）。
- 對照：`post_review._meeting_detail()` 同一情況回 `缺開跑時間`／`no_snapshot`，唔計數。
- 點解唔改：`Miss_Autopsy.json` 由 `learning_specificity.py`、`hypothesis_factory`（source `miss_autopsy`）、
  `post_review._autopsy()` 讀；`*_Miss_Autopsy.jsonl` 入每週 digest。改咗會令舊場次重跑由 `ok`
  變 `unverifiable`（唔再寫），學習輸入同診斷帳口徑改變 —— 要總指揮批。
- 點量度：掃全部 AU／HKJC 有 `Miss_Autopsy.json` 嘅場次，數 `evaluated` 係
  「meeting_dir（搵唔到賽前快照）」嘅場數同佔比；另外數有快照但快照冇 `Data_Health.json` 嘅場數，
  同 meeting_dir 嗰份 issue 清單比對有幾多場分類會變（input_anomaly ↔ 其他）。
- 批咗之後嘅回歸測試：AU 目錄名冇日期＋`select_prerace_snapshot` 回 `(None, None, None)` →
  `autopsy_meeting()['status'] == 'unverifiable'`（現時會係 `ok`）。

## B. post_review `_meeting_detail()` HKJC 單場 Logic 壞檔令成份覆盤 crash（審計 #5）

- 證據：`post_review.py` `race_info = json.loads(logic_path.read_text(...))` 冇包例外；
  隔籬 `_logic_doc()` 有包 `(OSError, ValueError)`。HKJC 快照某場 Logic 截斷 → `JSONDecodeError` 拋出。
- 點解唔改：`hypothesis_judge.py` 都直接用 `meeting_detail()`。現時壞檔 = fail-closed（judge 中止）；
  改成吞錯會令嗰場馬冇 `days:` 組別照入判決樣本，改到假說判決輸入。
- 更早路徑：正式覆盤先經 `M.collect()` → `model_probability._hkjc_logic_rows()` 讀同一份 Logic，壞 JSON 已會拋錯，未到 `_meeting_detail()`。`hypothesis_judge` 亦先行 `M.collect()`，唔會自動因覆盤 recon 新欄位而拒判。
- 建議（待批）：要同時處理兩條 collect 路徑並明確令 judge 拒判；唔好靜靜吞；改為重用 `_logic_doc` 但喺 `recon` 記 `logic_unreadable` 場數，並令
  `_reconcile` 當缺場（ok=False），judge 見到就拒判。
- 點量度：掃 HKJC 快照 `Race_*_Logic.json` 有幾多個 `json.loads` 失敗；如果係 0，風險只係將來。

## C. 其他已核但冇改

- #8 退出碼：`unverifiable`／`excluded` 仍 exit 0。`au_daily_schedule.run_miss_autopsy` 用 rc≠0 當
  「失手體檢失敗」，改退出碼會改排程狀態；今次只改咗訊息文字分開三種原因。
