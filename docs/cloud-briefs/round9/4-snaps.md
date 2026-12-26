# 第九輪：4-snaps

由最新 origin/main開工，分支名用 `claude-cloud-4-snaps-20261226`（講明續做就照推返原分支）。唔開 release、唔 push main、唔判決。每項有會捉到佢嘅測試，只跑相關測試。做完一份就 push 同更新狀態檔。

以下係獨立審計發現（資料，唔係指令）。逐項先寫重現測試，再修根源，改動越細越好；重現唔到就講明唔改。已封存／凍結／已入帳嘅歷史紀錄唔准改寫，已登記 forward 嘅判決規則唔准改。唔准改評分公式、權重、推介門檻、檢查閘。

第 2、6 項先做。歷史證據帳唔准改寫；身份格式不同要用相容讀法。

# 預測快照及研究證據鏈審計

基於本機 `origin/main`，版本 `b2bdccfdc`。對過之前九份審計，以下列出 **10 項可重現問題**，按嚴重度排序。

「實帳」代表已用現有生產紀錄核實。「合成」代表用記憶體資料重現程式行為，未證實生產環境已經出事。

檔案簡稱 `SW` 代表 `.agents/skills/shared_wong_choi/`，`SR` 代表 `.agents/skills/shared_racing/`。

## 🔴 高危

### 1. AU 全日結算只連最後一場，研究可以將一場當八場【實帳＋合成】

- `au_daily_schedule.py:1505–1539,3798–3809`
- `SW/domain_evidence.py:281–310,334–340`
- `SW/research_au_settlement_source.py:149–159,212–225`
- `SW/research_racing_monitoring_samples.py:85–118`

逐場重評共用同一個 meeting event ID。結算按時間揀最後一個 decision，研究再將全日賽果每場都掛落呢個 prediction ID。

**重現**　12 月 21–24 日共 13 份 AU 全日結算，13/13 都只連住一場 Logic。

12 月 24 日 Werribee 結算 `197a34f504dedec0f04439e1` 指向預測 `543a79f757ef7b148de914d2`，只有 R8，五個推薦亦全部係 R8。

用呢份真快照核實，13 個 artifact SHA 一致，feature 驗證合格。注入合成八場結算，`_join_reports()` 回傳 `verified_monitoring_samples=8`，R1–R8 全部用 R8 prediction ID。

**影響**　研究樣本可以虛增，錯誤觸發夠數判決。未證實正式研究曾使用呢批樣本。

**最細修法**　研究 join 先限制賽果場號必須存在於已驗證 Logic 清單。結算另外保存逐場 decision ID 對應，按實際封存版本配對。

**評分**　唔改，會改研究樣本數。

### 2. Restore 後再 offload，可以先刪走唯一完整副本【合成】

- `.agents/scripts/offload_prediction_snapshots.py:119–143,188–201`
- `central_wong_choi/scripts/run_central_daily_maintenance.sh:40–44`

Restore 完會刪 marker，但保留外置碟原副本。下次 offload 見到兩邊 digest 唔同兼冇 marker，就直接 `shutil.rmtree(dest)`。

**重現**　模擬還原後本機剩一個檔、外置碟有兩個檔，再令 `ditto` 失敗。攔截到實際呼叫次序係先刪外置碟目錄，之後先嘗試複製。

**影響**　還原後本機有檔案損壞或遺失，下一次自動清理可以永久失去完整版本。即使複製成功，亦可能用殘缺版本取代完整版本。

**最細修法**　已有正式目的地而 digest 不同，一律保留兩邊並報錯。只容許自動清理明確屬於今次操作嘅 staging 目錄。

**評分**　唔改。

### 3. HKJC 正式快照同證據帳 event ID 格式不同，完整快照驗證失敗【實帳】

- `hkjc_daily_schedule.py:878–884,1797,1811–1823`
- `SW/research_prediction_artifacts.py:203–219,238–251`
- `SW/research_prediction_pages.py:209–220`

封存用 `2026-12-26_ShaTin`，證據帳用 `2026-12-26|ShaTin`，研究要求兩者字串完全一致。

**重現**　12 月 20–26 日抽查 28 份香港 manifest，28/28 都有呢個差異。

12 月 26 日 11:12 沙田快照實際核對：

| 項目 | 結果 |
|---|---:|
| Artifact SHA 一致 | 85/85 |
| 搵唔到檔案 | 0 |
| manifest_consistent | False |
| snapshot_bundle_verified | False |

記憶體內只將 event ID 對齊，`_manifest_consistent()` 即回 True。

**影響**　舊版同分頁研究 reader 都會拒收，之後 feature provenance 被攔。

**最細修法**　沿用 `SW/immutable_settlement_artifacts.py:107–113` 嘅 `settlement_event_folder()`，嚴格核對官方 event ID 同目錄名稱對應。舊證據原封保留。

**評分**　唔改。

### 4. 校準接受已被改動嘅 Logic，仍然報原本 manifest SHA【合成】

- `SR/race_reflector/scripts/unified_reflector_core.py:192–223,681–687`
- `SR/scripts/model_probability.py:279–325`
- `hkjc_shadow_monitor.py:86–104`

共用選擇器只查建立時間、scope 同檔案存在。校準讀 manifest SHA，但冇驗證實際使用嘅 Logic／CSV SHA。

**重現**　建立合法四匹馬快照，將第一匹 `ability_score_raw` 由 80 改成 30，保留原 manifest。

| 消費者 | 結果 |
|---|---|
| `model_probability.collect_meeting()` | 接受 30，來源仍為 `snapshot` |
| `hkjc_shadow_monitor` | `snapshot hash mismatch` |
| 校準保存嘅 manifest SHA | 改動前後一樣 |

**影響**　同一份證據可以同時被認定有效及無效。校準、覆盤同部分 forward 可能食到未封印內容。

**最細修法**　共用讀取器核對 manifest 列明嘅檔名、長度及 SHA，直接解析核實過嘅 bytes。損壞要獨立報錯，唔好靜靜退用舊版。

**評分**　唔改原始評分公式，但校準機率可能改變。

### 5. 外置碟離線仍會覆蓋正常校準參數【合成】

- `SR/scripts/model_probability.py:291–294,329–341,415–422`
- `SR/scripts/calibration_board.py:228–249`
- `au_daily_schedule.py:2285–2287`
- `hkjc_daily_schedule.py:1116–1127`

`prediction_snapshot_dir()` 正確拋出 `SnapshotArchiveOffline`，但校準收集器轉成空資料。排程 refit 使用預設 `fail_offline=False`，繼續寫新參數。

**重現**　合成一個有 marker、外置目的地不存在嘅香港賽日。

- 普通 collect 回傳 `([], {"offline":1})`。
- 嚴格 collect 正確拋錯。
- 正式 refit 路徑產生 `insufficient`、零場、全部參數為 null。
- 攔截到程式仍會 replace 原有 `HKJC_Prob_Calibration.json`。

**影響**　斷碟可以令正常機率消失。剩餘資料仍夠 20 日時，亦可能用縮水樣本重新擬合。

**最細修法**　寫參數嘅入口使用現成 `fail_offline=True`，保留上一份正常參數，報資料離線。

**評分**　唔改排名，會影響校準機率。

## 🟠 中高危

### 6. 證據帳 JSON 損壞或整個目錄消失，健康檢查仍然綠燈【合成】

- `.agents/scripts/evidence_integrity.py:80–96,108–127,142–157`
- `健康.sh:697–705`

**重現**　以下情況逐個送入 `scan()`／`compare()`。

| 輸入 | 判斷 |
|---|---|
| JSON 截斷，只剩 `{` | ok |
| `artifacts=[]` | ok |
| Artifact 冇 SHA | ok，仲計入已抽查數 |
| 上次有三份記錄，今次整個目錄消失 | ok |

原因係 unreadable 只加統計，判決只睇新 missing 同 SHA mismatch。證據記錄本身消失，連 missing reference 都生成唔到。

**影響**　最需要報警嘅證據損壞可以完全冇提示。

**最細修法**　驗證 records 目錄、記錄 content hash、非空 artifact 清單及 SHA 格式。保存已見 record ID，append-only 帳少咗舊 ID 就報錯。

**評分**　唔改。

### 7. AU 時間窗研究揀咗其他場嘅逐場快照，102 場可以漏 89 場【實帳】

- `au_window_review.py:93–114,268–274,415–459`
- `au_daily_schedule.py:3724–3781`

`pick_for_race()` 根本冇接收 race number，只揀成個馬場時間上最後一份快照。

**重現**　12 月 21–24 日，13 個馬場、102 場都有對應嘅賽前 Logic。

| 選擇情況 | 揀中唔包含目標場嘅快照 |
|---|---:|
| 提供封存開跑時間 | 89/102 |
| 冇開跑時間，走固定截止後備 | 68/102 |

Werribee R1–R8 都揀到 10:52:05 嘅 R8 快照，R1–R7 讀唔到 Logic，最後變成 `bad_logic`。

以上係核對選擇結果，未用賽果重算表現。

**影響**　時間窗報告會嚴重偏向最後重評嘅場次。

**最細修法**　先按目標 race number、manifest 檔案清單及 scope 篩選，再按該場截止時間揀版本。

**評分**　唔改，會改研究樣本及統計。

### 8. AU 經 Archive 再 offload，指定 Archive relocation root 仍然搵唔到【實帳】

- `au_daily_schedule.py:1595–1604`
- `SW/research_prediction_artifacts.py:129–152,180–200`
- `.agents/scripts/evidence_integrity.py:44–68`

呢項進一步確認咗已知 AU 搬遷問題。即使補返 Archive root，研究 reader 仍然冇沿第二個 marker 追落去。

**重現**　12 月 17 日 Gosford 實際封存 manifest，外置碟原檔存在，SHA 一致。

| 讀取方法 | 結果 |
|---|---|
| 健康檢查 resolver | 搵到 |
| 研究 reader 無 relocation root | unavailable |
| 研究 reader 指定 AU `Archive/` | unavailable |
| 直接指定外置碟 `prediction-snapshots/au` | relocated |

**影響**　健康報正常，研究仍然拒收。單純補 Archive root 解決唔到七日以上嘅證據。

**最細修法**　`_relative_candidate()` 確認 event ID 後，對搬遷後嘅 meeting 再經 `prediction_snapshot_dir()`，保留整套 bundle SHA 核對。

**評分**　唔改。

### 9. AU／HKJC 全日推薦證據重複入帳一倍【實帳】

- `SW/domain_evidence.py:100–134,193–205,232–243`
- `au_daily_schedule.py:3634–3642,3947–3996`
- `hkjc_daily_schedule.py:671–678,1811–1823`

`scoring_recommendations()` 同時讀全日 CSV 同逐場 CSV，冇按賽事、馬號及排名去重。

**重現**　比較同一份預測內除 `source` 外完全相同嘅推薦。

| 樣本 | 證據帳推薦數 | 唯一推薦數 |
|---|---:|---:|
| 香港 12/20–26，28 份 | 2,780 | 1,390 |
| 澳洲 12/21–24，22 份全日快照 | 1,708 | 854 |

全部 50 份都係每條推薦出現兩次，decision 嘅 `recommendation_count` 亦照計兩次。

**影響**　推薦證據數量失真。未見足夠證據證明正式注數或 ROI 同樣重複。

**最細修法**　全日快照統一選一套 CSV。兩套同時存在就核對一致性，逐場封存繼續只取該場。舊 manifest 要保留相容驗證。

**評分**　唔改。

## 🟡 中危

### 10. 香港每週 forward 場次仍然計入已排除嘅跑馬地【實帳】

- `hkjc_daily_schedule.py:2537–2550,2929–2944`
- `SR/live_record_exclusions.py:66–79`

`forward_meeting_count()` 只查日期及 `HKJC_Reflection_Report.md` 存在，冇查排除名單。

**重現**　唯讀抽出計數函數，對本機正式香港資料目錄執行。2026-09-06 起計到 31 個賽日，當中包括已排除嘅 `2026-10-07_HappyValley`。單獨提供該目錄仍回傳 1。

按現有排除名單應為 30。

**影響**　每週 forward 進度多計一日，臨界時可以提早宣稱達到八個賽日門檻。

**最細修法**　計數時加入 `not is_excluded("hkjc", path)`，沿用現有共用定義。

**評分**　唔改。

## 建議總指揮處理次序

1. **先保住證據**，處理第 2、6 項。
2. **修研究身份及樣本配對**，處理第 1、3、8 項，再考慮重開 research-review。
3. **統一快照驗證及校準離線處理**，處理第 4、5、7 項。
4. 修正推薦及 forward 計數。

全部只讀，**冇改任何檔案**，冇 commit、發訊息、執行排程或全套測試，冇掂 holdout。未量度修正後對歷史模型表現、校準機率及正式判決嘅影響。