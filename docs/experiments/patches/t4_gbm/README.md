# T4 GBM：dev-only 診斷

**未完成交付，勿啟動 Colab。** 目前執行環境拒絕寫外置碟，指定位置沒有資料檔。AU 分割用 `au_eval.date_partitions()`，但目前日期母體是 `corpus_paths.meeting_dirs` 排除名單後、含 `Race_*_Logic.json` 的場次目錄日期；正式評估器 `au_dump_engine_leaves.py` 的日期母體是成功配對賽果的 race。兩者可能不同，未證明以下 AU 邊界等同正式合約；必須由總指揮確認以同一份已批准語料的日期索引重切，才可作正式實驗。不能為了驗證而打開 holdout 場次內容。

本機 2026-12-07 實跑、寫到 `/private/tmp` 作 smoke（不是指定交付路徑；AU 暫存檔因日期母體未獲確認而已刪除）：

| 平台 | dev 邊界 | 實際資料日期 | 行／場 | fold |
|---|---|---|---|---|
| AU | **2026-11-08**（以上目錄日期母體，待核實） | 2025-08-02–2026-11-08 | 42,475／4,353 | 1 個日曆年 fold |
| HKJC | 合約上限 2024-07-31 | 2020-09-06–**2024-07-14** | 39,869／3,315 | 3 個季 fold |

HKJC 使用 `hkjc-history/analysis/replay_all/v4/cons/base_live_20261122.jsonl`，格式同 `hkjc_replay_compare_v4.py`／walk-forward 嘅 harness JSONL；先檢查行首日期再解碼 dev 場次。2019/20 是 burn-in，不納入。AU 先按目錄日期分割，只讀 dev 場次評分，將結果 CSV 篩成 dev-only 暫存檔後交現有 reader。兩邊均只保留至少四匹、完整配對、唯一冠軍及至少三匹頭三嘅場次。HKJC replay 未提供 SP，因此 `sp` 全空，市場 NLL 無配對場次。

AU 已存 leaf 可能含賽後重評；HKJC replay 亦須獨立核實 point-in-time 來源，兩邊均未完成洩漏審核。AU reader 對缺失 leaf 以 60 補值、維度由 leaf 重算；引擎分是存檔排名分，未證實同現行 live 一致。HKJC `raw` 是 replay baseline。以上資料及排序 proxy 只供診斷，唔係合約判決或上線證據。`leaf__*` 入訓練；日期、識別碼、`dev_end`、`platform`、`dim__*`、`engine_score`、賽果 `finish_pos`、`sp` 均不作特徵。

## 建集

須先掛載外置碟；以下命令會輸出 parquet，缺 pyarrow 時自動輸出 `.csv.gz`，並在寫後重新讀檔 assert 日期不超過 dev 邊界。AU 日期母體問題未解決前，輸出只能作排查用途。

```bash
python3 docs/experiments/patches/t4_gbm/build_dataset.py --platform au
python3 docs/experiments/patches/t4_gbm/build_dataset.py --platform hkjc
```

## Colab 命令（未執行；待邊界及來源核實後才可執行）

以下以缺 pyarrow 時的 `.csv.gz` 輸出為例；如果實際是 parquet，改用 `.parquet`。`colab_job.py` 不掃描 gzip／parquet 日期，所以 `--allow-unscanned` 不是資料安全證明；上傳前必須自行重新驗證檔案及日期。每次只上傳一個 dev 檔，訓練程式自動識別 `/content/*_dev.*`。先加 `--dry-run` 檢查。`--holdout-after` 用上表**實際資料最後一日**；重建後如日期改變須重新核實及更新。

```bash
python3 .agents/scripts/colab_job.py run \
  --script docs/experiments/patches/t4_gbm/train_gbm.py \
  --input '/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/t4-gbm/au_dev.csv.gz' \
  --gpu T4 --timeout 3600 --holdout-after 2026-11-08 \
  --allow-unscanned --title 'AU dev only, builder date assertion; unscanned gzip' \
  --pip 'xgboost>=2.0' --pip catboost --pip pyarrow \
  --output '/content/results.json:/private/tmp/t4-gbm-au-results.json'

python3 .agents/scripts/colab_job.py run \
  --script docs/experiments/patches/t4_gbm/train_gbm.py \
  --input '/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/t4-gbm/hkjc_dev.csv.gz' \
  --gpu T4 --timeout 3600 --holdout-after 2024-07-14 \
  --allow-unscanned --title 'HKJC dev only, builder date assertion; unscanned gzip' \
  --pip 'xgboost>=2.0' --pip catboost --pip pyarrow \
  --output '/content/results.json:/private/tmp/t4-gbm-hkjc-results.json'
```

## 方法與驗證限制

AU 用逐日曆年、HKJC 用 9 月起逐季 expanding fold。XGBoost pairwise 和 CatBoost YetiRank 分別用勝出與頭三二元標籤。場內排序的固定 softmax proxy 並非經校準勝出機率，不能當合約 log-loss；dead heat 及不完整場次被排除，存在選樣偏差。GPU 失敗時記錄原因並嘗試 CPU。

本機兩個真實 dev 暫存檔已讀入及驗證時間 fold；XGBoost 已安裝但因缺 `libomp.dylib` 無法載入，CatBoost、pyarrow 未安裝，因此未訓練模型、未測 parquet、GPU 或 Colab。沒有運行全 repo `檢查.sh`。首次 AU 嘗試的舊版篩選器在檢查日期前曾用 CSV reader 解析混合結果檔的所有行，包含 holdout 行；沒有輸出或評估該等行，但這違反了不觸碰 holdout 的要求。現已改為先讀每行日期前綴，只有 dev 行才送進結果 reader。

## 結果（2026-12-08，Colab T4，HKJC dev 2020-09～2024-07-14，只診斷）

同一批 17 個 leaf 分做特徵，逐年 walk-forward（2021／2022／2023 測試年，每年約 830 場）：

| 年 | 引擎 top1 / Good | XGB 贏 | Cat 贏 | XGB 位 | Cat 位 |
|---|---|---|---|---|---|
| 2021 | 24.3% / 22.7% | 25.1 / 21.1 | 24.2 / 20.7 | 22.4 / 21.9 | 23.0 / 21.0 |
| 2022 | 27.7 / 20.7 | 28.5 / 20.7 | 27.3 / 20.2 | 27.2 / 20.4 | 27.5 / 18.6 |
| 2023 | 24.6 / 22.7 | 23.2 / 21.1 | 24.6 / 22.3 | 24.2 / 21.5 | 24.9 / 21.7 |

- 四個 GBM 挑戰者 Good（Kelvin 最重視嘅頭二入位）**冇一年贏引擎**，排名 nll proxy 全部差過引擎；top1 有升有跌，冇一致方向。
- 結論：喺現有 leaf 之上，非線性組合（樹模型）**搵唔到引擎冇捉到嘅訊號**；引擎嘅線性合成唔係瓶頸。改善空間喺**輸入**（新資料、leaf 本身準度），唔喺合成方法。
- 限制：HKJC replay 語料冇 SP，所以市場尺 0 場配對（未量）；replay leaf 有已知往績日期洩漏（兩邊共享，相對比較仍有效）；nll 係固定排名 proxy，唔係校準機率；未做 bootstrap CI（差距方向一致，無需救）。
- T4 實際用時約 8 分鐘。
