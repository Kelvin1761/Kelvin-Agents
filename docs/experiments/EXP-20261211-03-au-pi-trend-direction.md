# EXP-20261211-03：AU PI 趨勢方向

狀態：**Stage 4 REJECT（冇改善）→ Opus 判以 §7 正確性修正上線（標籤方向錯，排名影響≈0）**

- 基準 commit：`d56dae62d0f84df14f4db03ef222c871de840152`。
- 候選：PI 同 L400 PI 各自用最新有數值一仗減第三新有數值一仗；沿用原本門檻。會影響 `pi_stable_bonus`，並非純顯示。
- Launceston R2 #3：新至舊 `0,5,6,6,-4,4`，舊 delta = 1.67（上升軌），新 delta = -6（衰退中）。呢個例子只證明標籤改變，唔證明表現改善。
- 舊實驗：`rg -in 'pi_trend|pi_stable' docs/experiments` 只找到 HKJC 標籤診斷程式，未找到 AU 對應實驗記錄。
- 語料／窗口：尚未鎖定及重播；未接觸 holdout。功效預估、leakage audit、分層及 refit arms 未做。
- 標準 `au_dump_engine_leaves.py` 從已生成 Logic 的 `_data.sectional_trend_line` 評分，唔會呼叫 `compute_pi_trends` 重生成標籤；直接比較改動前後 dump 無法量度候選。須在 harness 重算 PI 標籤、核對受影響馬匹及分數，鎖定相同語料與 dev 窗後才比較。
- Gold、Good、AUC、log-loss、市場尺 SP/BSP、同市場差距及配對區間：**未量到**。唔可以由 golden 一致推斷候選無影響。
- 測試：`PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -q .agents/skills/au_racing/au_wong_choi_auto/tests/test_pi_trend_direction.py`：2 passed。
- 下一步：先做功效預估及 dev 重播，驗證樣本與接駁、完整排名及市場尺；只有符合合約後先由總指揮決定是否一次性最終 holdout 確認。

## 2026-12-11 r2：引擎接駁，未開大型回播

- Facts 生成器對 entries 註明 newest first（`inject_fact_anchors.py:2102`），`compute_pi_trends` 按原次序篩選、輸出，故數值為新至舊、跳過缺值。測試固定 `0,5,6,6,-4,4`。
- `sectional_trend.trend_label` 實作最新減第三新及原門檻；引擎 `RECOMPUTE_PI_TREND` 預設 False，True 從 Facts 數值重算兩個標籤。舊 `parse_numbers` 剝走負號；候選獨立保留符號。候選亦支援 Facts 分行，原 regex 單用 `$` 不能匹配非末行；此解析差異須在 A/B 影響歸因時披露。
- R1 生成器已改為候選計法；當前引擎預設仍使用既有 Facts 字串。若最後證據支持 KEEP，上線改動須令生成器 import 同一 helper、移除研究開關、驗證生成器與引擎一致，並完成正式 gate；不可依此測試宣稱已經可上線。
- 本機空間 `df -h /System/Volumes/Data`：9.7 GiB，低於 AGENTS.md 大型實驗 10 GB 下限；外置碟已掛載。因此沒有啟動全 archive dump、A/B 或市場尺；不觸碰 holdout。標準 dump 無日期參數，會讀全 archive；AU power_precheck 讀完整輸入，不能把含 holdout 的 dump 直接餵入。未取得純 dev baseline、候選覆蓋及事前有效 gap，功效未知，不能虛構數值。
- Gold／Good／AUC／log-loss／市場差距：未量度；建議維持 **NEEDS MORE TESTING**。先恢復內置可用空間至 10 GB 以上，準備純 dev 同窗語料、事前確定有理據的 coverage 和 gap，跑功效後才按規則回播。主裁判、分層、洩漏審計及最終一次 holdout 仍欠，交總指揮判斷。
- 定向測試：`PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -q -p no:cacheprovider .agents/skills/au_racing/au_wong_choi_auto/tests/test_pi_trend_direction.py`：4 passed。`./檢查.sh --quick`：AU／HKJC golden 各 120 匹一致；AU 模型說明因引擎檔案雜湊變動過期而失敗；AU 數據合約提示 baseline stale，不能當新基準驗證。
- 完整 `./檢查.sh` 曾嘗試將測試暫存指到外置碟，但 pytest 隔離器將該 archive 路徑視為真實資料而拒絕，數個 suite 未能啟動；重複失敗後中斷（exit 130），完整測試未完成。

## 2026-12-11 Opus：全 archive A/B 結果同判決

- 命令：`au_dump_engine_leaves.py --out base.json`（baseline，讀 Facts 標籤）；同一 dumper 喺 `engine_core.RECOMPUTE_PI_TREND=True` 下出 `cand.json`（由 Facts 數值重算，最新−第三新）。輸出 `/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/au-pitrend-20261211/`。判決 `scratchpad/pitrend_judge.py`：兩份 dump 逐匹配對，`au_eval.compare`（v2 同 fixed_rule）。
- 接通核對：5,599 場、54,402 匹；**801 匹／430 場分數有變**（唔係冇接通）。
- 結果（v2 同 fixed_rule 一樣）：頭 5 位配對 AUC dev +0.0000、holdout +0.0000 [+0.0000,+0.0000]；全場 AUC +0.0000；Gold −0.02pp、gold_strict +0.02、Good位 −0.05、pass −0.02、champion／winT3 +0.00。判決 **REJECT（primary_regression，點估計 −0.02／−0.05pp）**。市場尺未跑（AUC 完全不變，冇資訊量可言）。
- 判決：**唔係模型改善，唔聲稱改善**。但現行標籤方向錯（近三仗連跌報「上升軌」），影響 Facts／報告顯示同 `pi_stable_bonus` 觸發；排名影響量到 ≈0。Opus 以 §7 正確性修正上線：只改 Facts 生成器 `compute_pi_trends`（最新−第三新），引擎照讀 Facts 標籤（一個標準）；研究開關 `RECOMPUTE_PI_TREND` 同 `sectional_trend.py` 已拆走。
