# EXP-20261213-01 AU Formguide 別名重複

## 2026-12-13 Round 3 邊界及量度狀態

- 共用 helper 現時同 main Facts 行為一致：A/B/A 只保留首行；先有 A/A 再有 B 時保留兩條 A，其後兩種名稱均剔除。兩個 parser 嘅多重重複測試連原有測試共 5 項通過。已按 main 補回 Facts 文案、引擎及相關測試；受任務禁止 merge 限制，未 merge main。
- Astra 指 v2 使用全部合資格 PIT 賽日，無固定尾段 holdout；但 `au_eval.date_partitions` 仍將尾 15% 日期定義為 holdout，而標準 dumper 會在 v2 篩選前讀整個 archive 和完整賽果 CSV。任務明令唔准碰 holdout，未能確認呢個禁止是否包括舊尺 holdout，故未跑全量 dump 或 ruler，交總指揮釐清。變分場／馬、log-loss CI、AUC、Gold／Good、capture@5、null 同 §7 判決仍未知；不應聲稱改善。
- 外置碟已掛載，內置可用 20 GiB；`./檢查.sh --quick` 通過，但 AU 數據合約 baseline stale，相關比較不可信。未跑 golden --record 或 calibrate。
- 完整 `./檢查.sh`：AU Wong Choi 1,661、AU daily 608、AU racing 90、HKJC 及 shared racing 測試通過；shared Wong Choi 1,886 項通過後因耗時中斷，完整檢查未通過或完成。

狀態：未完成量度；正確性修正，唔係已證實嘅改善。基線 fca425fc；不作 KEEP／REJECT。只確認 Cranbourne／Southside Cranbourne 別名，同一日期、賽事編號、路程及 race/trial 類型先去重，保留原次序及首條；其他場地不歸併。Facts 在讀 Last10 之前去重；評分 Formguide parser 在產生近績及試閘資料之前去重，兩者共用同一函數。其他分支 terra-auevid-rel-003833 正改同一個 Facts parser，合併時必須保留其他修正並移除其重複的別名定義。

合成測試覆蓋兩條解析路徑、實際 refresh、正式賽／試閘及不同日期、場地、編號、路程、類型邊界。Astra 提供的 0.252007 → 0.530795 例子沒有提供原始行，未能核實或重現該數字。

量度未完成：標準 `au_dump_engine_leaves.py` 無 dev 日期選項，會掃完整 archive；不能直接用以遵守禁用 holdout。dev 完整窗口邊界、符合該窗口且不讀 holdout 的 baseline／candidate 成對重播尚未核定，故 Gold、Good、log-loss、ranking、market-gap 和排名改變場數均未知。下一步先鎖定 dev 日期、在讀取場次前過濾及核對配對覆蓋，再用 AU log-loss v2 和市場尺按合約跑完整 dev；不應以未量度結果聲稱改善。未做 leakage audit 或獨立覆核。

## 2026-12-13 Round 2 量度核查

- 外置碟已掛載，內置可用 20 GiB。最近相關重播 EXP-20261211-03 以 `au_dump_engine_leaves.py --out` 比較 baseline／candidate，但掃完整 archive；本任務禁止碰 holdout，不能照跑。
- 現成 `patches/au_pace_missing_20261209/dump_dev.py` 雖在讀 Logic 前篩保守 dev，仍逐行讀完整歷史賽果 CSV，亦未重建去重後的 Facts；標準 dump 只會重新解析 Formguide 的一部分，不能量度 Facts 生成器改動的完整影響。現時缺少已核定的 dev 邊界和完整成對重建方法，故未跑 dump 或 ruler；不能用零差異代替結果。
- 變動場數／馬數、Δlog-loss 95% CI、場內 AUC Δ及 CI、Gold／Good、capture@5 均未量度；§7 排名尺判決 **未能判定**。仍須 leakage audit 及獨立覆核，交總指揮處理。此修正未通過表現閘，並非已證實的改善。
- 已執行模型說明生成器；`./檢查.sh --quick` 完成，AU 數據合約仍報 stale-baseline，該比較不可信。未執行 golden --record 或 data_contract --calibrate。

測試：前輪新去重測試 4 passed。Round 2 `./檢查.sh --quick` 通過但有上述警告；完整 `./檢查.sh` 中 AU Wong Choi 1,656、AU daily 608、AU racing 90、HKJC 及 shared racing 測試通過；shared Wong Choi 1,066 項通過後因耗時中斷，整套未完成。`git diff --check` 無錯。

## 結果（Opus 2026-12-13 跑，Astra 設計嘅方法）

- 方法：base = origin/main 隔離副本；cand = 同一副本加 `au_formguide_dedupe.py`＋`data_prep.py` 評分路徑去重。兩邊各自
  `au_dump_engine_leaves.py` 全 PIT 語料（5,698 場，鍵完全一致），`au_logloss_ruler.py --null 200`（v2，冇固定 holdout）。
  暫存：`/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/au-formdedupe-20261213/`。各 16.6 分鐘。
- 計分 4,177 場／109 賽日：Δlog-loss −1.03e-6，95% CI [−2.94e-6, +3.3e-10]；場內 AUC Δ 0；Gold 0pp、Good 0pp、capture@5 0pp、頭二有中 0pp；
  null 89%（未過 95%）。
- v2 改善尺判 REJECT（CI 上界未 < 0、未贏 null）——預期之內：受影響出賽好少，而且係修正而唔係改善候選。
- **§7 正確性修正判法**（合約 L37、L30–33）：排名唔准顯著變差（Δ CI 下界 −2.94e-6 ≤ 0 ✅）、護欄（AUC Δ 0 > −0.0015 ✅；Gold／Good 0 > −1pp ✅）→ **PASS，可以上線**。
  影響：排名零變化，只係重複往績馬匹嘅原始分唔再虛高。
