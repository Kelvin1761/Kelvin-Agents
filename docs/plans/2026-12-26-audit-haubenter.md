# 澳洲兩階段同 Betfair 審計（外部只讀審計，2026-12-26）：核實結果同待批項

今輪按獨立覆核甲組補核：第 4、5 項已修復，第 1 項會改判決規則，保留待判；未改歷史帳。

| # | 結論 | 處理 |
|---|---|---|
| 1 | 真 | 判決規則待判，保留 xfail |
| 2 | 現行入口不成立 | 不改 |
| 3 | 行為真 | 保留規則 |
| 4 | 真 | 新判決保存及核對證據 |
| 5 | 真 | 隔離非正式 work_dir |
| 6 | 現行資料未見觸發 | 不改 |
| 7 | 真 | 保留凍結規則，修正數字 |
| 8 | 邊界存在，實際觸發未證實 | 不改 |

## 1. 入位 arm 有啲驗證失敗嘅行，靜靜唔計（`au_forward_tracker.py:753-791`）

- **核實**：`k` 對唔上、同日訓練（`fit_until`）、缺 `protocol`／`code_version`、`placed` 唔啱，同埋 `except` 呢幾種情況都係直接 `continue`，唔會加 `settle_errors`，亦唔會加 `rejected_evidence`。淨係「機率對唔上」先會報 `settle_error`。
- **點解唔改**：現有測試寫明咗呢啲行係「唔計」，唔係「報錯」：`test_reject_mismatched_k_and_same_day_training`、`test_missing_or_mixed_code_version`（缺版本 count=1）、`test_warmup_deviation_and_missing_fit_are_not_pass`，同埋 code 註解「缺版本唔計（Astra r3）」。如果改做報錯，有一行壞數據就會擋死成個 arm 唔凍結，等於改咗預先登記嘅判決規則。
- **影響**：如果有壞行，佢會喺分母度消失，剩低嘅行照湊夠 60 個賽日照判。總板顯示 `error=""`，`rejected_evidence=0`。
- **點量度**：每晚分開數幾多行因為各個原因被略過（例如加一個 `skipped_invalid` 計數，只顯示、唔擋判決）。行咗一段時間之後睇吓係咪真係 0；唔係 0 先決定應該擋住判決定照計。
- **要 Kelvin 揀**：(a) 維持現狀；(b) 只加計數放上總板；(c) 計數大過 0 就唔准凍結判決。

## 2. WIN 結算比較 `horse_no` 嘅型別（`au_benter_stage2.py:1039-1042`）

- **假**。兩邊都係由 `unified_reflector_core` 讀：`load_structured_results` 用 `int(competitor_number)`，race key 用 `int(race_key)`（L520、L532）；`prediction_rows_from_csvs` 用 `int(float(horse_number))`，race key 用 `int(float(race_number))`（L700-701）。`races` 嘅 key 由 pool 嚟，一樣係 int。所以型別唔會唔一致。冇改，亦冇加測試。

## 3. `betfair_files()` 遇到空行就成日 `no_match`（`au_benter_stage2.py:240`）

- **行為真**：WIN 路冇開 `skip_blank`，所以 `RecorderBook.read` 會拋 `ValueError`，之後被轉做 `no_match`。
- **但係刻意設計**：`test_au_recorder_book.py:110` `test_blank_line_rules_and_returned_rows_are_not_shared` 明文斷言 WIN 係 `no_match`、PLACE 係 `ok`。即係兩條路嘅規則唔同係有意，有測試鎖住。
- **點解唔改**：改咗之後，有空行嘅日子 WIN arm 會多咗行入 `AU_Benter_Stage2.jsonl`，改咗 shadow 樣本同 forward 判決嘅輸入。
- **點量度**：用同一份 recorder 原始資料作只讀雙路比較，只改空行處理，逐場對照輸出；status 只有匯總，無法識別同一場，亦不能排除其他配對失敗。

## 4. WIN arm 凍結判決冇核對證據（`au_forward_tracker.py:610-637`）

- **真**：判決檔冇 `evidence` 雜湊，重讀時亦唔核對。來源行刪走或者遺失之後，只要剩低嗰啲行仲驗證得過，就會照舊回傳 `done=True` 同舊判決，`error=""`。
- **審計有一句講錯咗**：佢話「`rejected_evidence>0` 冇告警」。其實總板有顯示「拒絕來源證據 N 行」（`_board_note`、`summary_line`），`settle_errors` 亦會顯示做 `settle_error`。缺嘅只係 `evidence_missing` 嗰種 Telegram。
- **修復**：新 verdict 保存逐日 prediction／result 雜湊，重讀時核對；缺失、變動或舊格式無雜湊均報錯，不改寫舊檔。並發寫入撞檔時不展示未核對結果。
- **限制**：先前獨立覆核指正式兩個 WIN verdict 均未存在；今輪未再次讀取正式環境。舊格式如存在，無法從 verdict 還原當時逐行資料，需另行處理，不能自動補封。現有 verdict 只能核對日期及彙總，無法還原逐行 delta。

## 5. `au_tabicl_paper` 唔理 `work_dir`

- **真**：普通離線呼叫亦會將 settle 指向正式 control root；pytest 隔離並非函數本身嘅保護。
- **修復**：scheduler 本身嘅 work 路徑沿用 control root，其他 work_dir 用各自目錄保存 paper 同 status；測試用 mock，沒有寫正式資料。

## 6. `_ts()` 混合有時區同冇時區嘅時間（`au_sb_betfair_forward.py`）

- **假**。兩個檔嘅所有寫入點都係 `datetime.now().isoformat(timespec='seconds')`，即係本機冇時區時間：`odds_history.json` 喺 `au_daily_schedule.py:4898`、`5043`，`betfair_odds_history.json` 喺 `5019`。冇任何一個寫入點寫帶時區嘅字串，所以唔會撞到 `TypeError`。夏令時回撥嗰個鐘（凌晨 2–3 點）唔會有早更快照。唔改。

## 7. 未有 Betfair 價都永久凍結（`au_sb_betfair_forward.py:142-163`）

- **行為真**：`bf_key=None` 嗰行一寫入就永遠唔再配對，結算時會被略過。
- **已觸發**：獨立覆核只讀正式帳 3,230 行，282 行 `bf_key=None`；另 33 行有 key 但缺有效位置價，2,915 行兩邊均有有效位置價。282 行對現存時間鍵均無合資格配對；未證實之後曾有可補配價格。今輪未重查正式帳。
- **點解唔改**：模組說明寫明「凍結紀錄之後唔再改」，屬於預先登記。如果改做事後補配，就會用到凍結點之後先出現嘅資料揀樣本。
- **點量度**：逐行分開數 `bf_key=None` 同有 key 但缺有效位置價，再按日對照時間鍵及 runlog；不能用 frozen 與 paired 相減當作未配對數。

## 8. 記錄器按 `now` 嘅悉尼日期開資料夾（`au_betfair_logger.py:136`）

- **行為真**：悉尼時間 23:xx 影嘅快照，就算場賽事喺午夜後先開跑，都會寫入「今日」嘅資料夾。
- **審計提議嘅修法冇用**：下游 `betfair_files()`／`betfair_place_files()` 本身有一個條件，要求 `start` 嘅悉尼日期等於 `race_day`（`au_benter_stage2.py:235`、`608`）。`race_day` 係場次自己嘅日期，例如珀斯本地日期。所以午夜後開跑嘅場次（悉尼日期 D+1，場次日期 D），放喺邊個資料夾都會 `no_match`。真正嘅問題係「場次日期」同「悉尼日期」嘅定義唔一致。
- **觸發條件未能證實**：要有 AU 純種馬賽事喺悉尼 00:00 之後開跑，例如珀斯夏天晚馬 21:00 AWST 之後。
- **點解唔改**：改咗會影響邊啲場次入到 Benter shadow 樣本，同埋原始記錄嘅目錄結構。
- **點量度**：用 `catalogue.jsonl` 數 `start` 嘅悉尼日期唔等於資料夾日期嘅 WIN 市場有幾多個（只讀），再對返 Benter `no_match` 嘅場次。
