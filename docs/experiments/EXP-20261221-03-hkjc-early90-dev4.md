# EXP-20261221-03 — HKJC 季初練馬師 90 日：四季 dev 驗證草稿

- 日期：2026-12-21；狀態：**完成；判決 REJECT（dev 四季冇重現 forward 改善）**。
- 基準 commit：`fa5dcd78a73d42a91dd0c897b3f51f379836cd70`。
- 候選與背景：`EXP-20261005-01-hkjc-trainer-recency.md` 的 `trainer_recency_st_early90`；9–12 月沙田草地非初出馬，以 90 日半衰取代 trainer master base，其餘不變。每個目標日只可用 `Date < target_date`。
- 目標：2020-09-01 至 2024-07-31 全 dev 四季；Gold、Good、NDCG@5、頭三捕捉@5、冠軍；按賽日配對 bootstrap 2,000 次，seed 20261221，分季及合併；記錄 active 場數及市場差距（如可安全取得）。

## 已查及阻塞

1. `hkjc_history_replay_eval.py` 包裝 `hkjc_eval_harness.py` 走評分流程；`hkjc_history_replay_pit.py` 擴充舊季；原候選 90 日加權 EB 實作見 `patches/hkjc_trainer_recency_ab.py` 的 `build_recency_trainer_ratings`，forward shadow 實作見 `hkjc_racing_engine/_shadows.py`。前者是舊實驗重評路徑，後者保留 context delta 並重算 matrix；尚未證明兩者對歷史語料逐匹等價。
2. 現有 `load_all_rows_extended()` 先調用 `pit_backtest.load_all_rows()`，後者讀所有配置季度及 supplement，然後 `inject_as_of()` 才按賽日截斷。單加 `--until 2024-07-31` **不能避免讀入 holdout 賽果**。`hkjc_history_replay_profile.py` 亦先讀整份混合年份 `horses.jsonl.gz`，其 name index 又調用全期 loader。未建立保證不開啟／讀取 2024-09 後賽果的隔離資料源及路徑，故未運行回放、市場尺或 A/B。
3. 既有 `docs/audits/2026-12-10-hkjc-dev-pack-coverage.md` 指四季 3,323 場排位表由賽果重建，已查來源中沒有核實賽前名單及負磅版本證據；這是來源可信度限制，並非證明所有賽前來源都不存在。即使完成隔離回放，也不可當作已通過完整 PIT／leakage audit。
4. 核查時內置碟可用 36 GiB；外置碟已掛載。未建立大型暫存，未讀 holdout 賽果。原計劃的功效預估未跑。

## 結果（2026-12-21 完成，Opus 判）

兩邊完整回放各 3,323 場、`race_date_mismatches=0`、RC=0。active = 候選規則有機會改分嘅場次（9–12 月沙田草地）。按賽日配對 bootstrap 2,000 次（seed 20261221），Δ = 候選 − 基準：

| 季度 | active 場／日 | Gold Δ [CI] | Good Δ [CI] | NDCG@5 Δ | 頭三捕捉@5 Δ |
|---|---:|---|---|---|---|
| 2020/21 | 147／17 | +0.68pp [0, +2.17] | −1.36pp [−3.47, 0] | −0.0017 | 0.0 |
| 2021/22 | 137／16 | −0.73pp [−2.27, 0] | 0.0 [−2.22, +2.21] | −0.0014 | −0.24pp |
| 2022/23 | 122／15 | 0.0 | 0.0 | +0.0003 | 0.0 |
| 2023/24 | 132／15 | 0.0 | 0.0 | +0.0014 | −0.25pp |
| **合併** | **538／63** | **0.0 [−0.55, +0.54]** | **−0.37pp [−1.14, +0.36]** | −0.0004 [−0.0025, +0.0016] | −0.12pp [−0.38, +0.12] |

官方尺 `hkjc_replay_compare_v5.py --window dev`（2,488 場）：Δlog-loss −0.00000 [−0.00003, +0.00002]、好過 null 68%、ΔAUC −0.0000、Gold −0.04 [−0.12, 0]、Good 0.00、capture@5 −0.03 → **v5.2 判決 REJECT**（log-loss CI 上界唔 <0、好過 null 唔到 95%）。市場差距：候選對 log-loss 幾乎零影響，差距不變（未另跑市場尺）。

**Opus 判決：REJECT。** forward 86 場見到 Gold +3.49pp、Good +1.16pp，但四季 538 場 active dev 完全冇重現（合併 Gold 0.0、Good −0.37pp、兩季根本冇一場改到名次），forward 改善應屬細樣本噪音。建議：停呢個 shadow 嘅上線考慮；保留記錄，唔再為同一 90 日半衰規則開 forward。限制：排位表由賽果重建（見上），只係 dev 證據，冇用 holdout。

## 已執行命令及驗證

- 讀取原實驗及上述 harness／候選源碼；`git rev-parse HEAD`、`git status --short`、`df -h /System/Volumes/Data`、`mount` 確認環境；檢查實驗 INDEX 下一個編號。
- `PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -q -p no:cacheprovider .agents/skills/hkjc_racing/hkjc_wong_choi_auto/tests/test_trainer_recency_shadow.py`：2 passed。只驗證 synthetic shadow 範圍及 matrix 行為，並非 dev 四季或 PIT 驗證。
- 未跑 `./檢查.sh --quick`：其 `data_contract.py --check --limit 60` 讀取最近資料語料，無 dev 截止參數保障，會與本任務禁讀 holdout 的限制衝突；未改 production code。

## 交總指揮跟進

須先找到已隔離且可證明內容不含禁用賽果的歷史馬匹頁及騎練資料，為所有 loader 建立開檔前日期限制，核實來源與賽前證據；比較舊 arm 和 production shadow 在同一輸入下逐匹等價及 no-op，才可按原窗執行配對評估。市場尺亦須獨立隔離。不能以關閉 profile 或其他替代資料冒充原回放。

## 第二輪：隔離 pack 及執行情況（2026-12-21）

- 內置碟 36 GiB 可用，外置碟確認已掛載；所有大型暫存放在 `/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/early90-dev4/`。`PYTHONDONTWRITEBYTECODE=1`。
- 原指定 `python3 .agents/scripts/colab_replay.py pack --platform hkjc --out <scratch>/pack` 在 `colab_replay.py:990` 因預設 `hkjc-history/replay` 不存在失敗；改用 `--meeting-root .../hkjc-history/replay_all`。第一次打包在 `verify_file_no_holdout`（`colab_replay.py:413`）拒絕可選 display-only `HKJC_Sections/battlefield.json.last_date=2026-12-20`，沒有封存。完整掃描暫存內容的 14,088 檔，只有該檔觸發；把第一次生成的暫存移至 `pack-source`，只從這份暫存移除該可選顯示檔，原始資料不動；以其 dev replay、hk_dev_racing、已過濾 horses archive 為 `--meeting-root`、`--data-root`、`--horses-archive`，重新執行同一 pack 命令，未放寬 gate。
- 最終 manifest：352 賽日、13,644 場次檔、14,086 個掃描檔、439 日舊季賽果、65,547 筆馬匹往績。四季 3,323 場排位表來源仍有上文 PIT 證據限制。Pack corpus SHA-256 `0218ef7c12b1e75984504c943ded3b60406257067349e32dd7ec72a1d2af83ff`（排序每檔 `sha256  corpus相對路徑\n` 記錄後再 SHA-256；相對路徑以 pack 為根）；manifest SHA-256 `ef7a6f0301acbe28d823a0fd65b467ee15331bd8b9657344d31b9e54a0edec75`。
- Colab 優先嘗試 `colab usage`，在 CLI `common.py:258` 開啟 `/Users/imac/.config/colab-cli/colab.log` 被 sandbox 拒絕，未能查額度或啟動雲端；改用 `_render_hkjc_remote_runner` 產生的本機 runner，將 `/content/corpus`、repo、control、arm 路徑改指 worktree／隔離 scratch。Baseline 和 candidate 各自獨立進程；候選的 `early90_arm.py` 每日以 `Date < meeting_date` 建立 90 日加權 EB trainer base，只在 9–12 月沙田草地非初出馬套用，其餘使用基準。未改生產預設。
- 合成測試：原 shadow 2 passed；新增 scratch arm 測試 1 passed（同日數據排除、非適用／初出馬直接不切換、restore）。`./檢查.sh --quick` 使用隔離空資料根：ruff、兩地 golden 及模型說明通過；兩地資料合約因零資料跳過，不能當資料健康通過。
- 前段配對中，少數初出馬最終 raw 分有極細差異，雖然其直接 trainer 切換未套用；同場後處理的間接影響仍待查，不可視為逐匹 no-op 已證實。Terra 第二輪因 1800 秒上限只跑到約 1,800 場；Opus 之後喺背景完整重跑兩邊（無時限），結果見上。

## 判決

REJECT（見上「結果」）。dev 四季合併 Δ 全部 ≈0 而 CI 跨零；v5.2 REJECT。上線與否最終由 Kelvin 決定，建議唔上。
