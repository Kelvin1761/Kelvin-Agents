# T4 GBM：dev-only 診斷

AU 使用正式 `au_eval.load_races()` 讀取既有 leaves JSON，再用 `date_partitions()` 按完整日期切 dev／holdout；只匯出 dev 每匹一行，寫前及重讀後驗證最大日期不超過 dev 最後一天。沒有對 holdout 計指標或輸出其記錄。

本次來源為 `/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/au-debut-trainer-20261124/BASE.json`，SHA256 `86c01ecbe46172ccbf295f8cca11b80b26399752a17073821722f2818c5b7179`，亦載於 EXP-20261125-11。此既有語料切出 dev **3,818 場／37,560 行，2025-08-02 至 2026-10-27**；holdout **1,245 場，2026-10-28 至 2026-11-23**。合約內 901／512 是 2026-08-21 歷史評估，並非這份較新語料；不能把數字差異解讀成切分錯誤或聲稱與歷史語料一致。這份來源也不是新鮮重建的當前語料。

SP 有 37,485 行；來源本身未附 BSP，BSP 欄為空，未接外部 BSP 配對。SP／BSP 僅供市場尺，不入特徵。每匹保留原始 evaluator rows，包括不完整場次；後續訓練可用場次須按自身條件篩選。

```bash
python3 docs/experiments/patches/t4_gbm/build_dataset.py --platform au \
  --au-data '/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/au-debut-trainer-20261124/BASE.json' \
  --out /private/tmp/t4-gbm-au-dev.csv.gz
```

HKJC 使用 `hkjc-history/analysis/replay_all/v4/cons/base_live_20261122.jsonl`：先檢查行首日期再解碼 dev 場次。已匯出 39,869 行／3,315 場，2020-09-06 至 **2024-07-14**；dev 合約上限 2024-07-31。SP 全空。兩平台來源均需獨立做 point-in-time 洩漏審核，結果只供診斷。只有 `leaf__*` 入訓練，SP、引擎分、日期及賽果均不作特徵。

## 訓練及 Colab

XGBoost pairwise 和 CatBoost YetiRank 用 win／place 二元標籤；XGBoost `rank:ndcg` 用名次 1/2/3/其他 = 3/2/1/0，啟用 topk LambdaMART；LightGBM 如可載入則以 CPU 訓練 `lambdarank`，否則記錄跳過原因。按賽日、配對賽事 bootstrap 1,000 次報 Good 差及 95% percentile CI；每場按相同權重。NLL 為固定 ordinal softmax 排名 proxy，並非校準概率。GPU 失敗會記錄錯誤及嘗試 CPU。

以下 HKJC 命令供重跑並加入 LambdaRank，尚未執行；檔案搬到指定位置並驗證後先加 `--dry-run`。`--allow-unscanned` 不驗證 gzip 內容，須獨立核實每行日期。AU 命令依上面既有語料之 dev 最後日填寫；尚未執行。訓練器要求每場至少四匹、唯一頭馬和至少三匹前三；原始 dev 有 10 場不合條件，先從 dev 製作訓練副本（3,808 場／37,470 行），不改原始匯出：

```bash
python3 - <<'PYDATA'
import pandas as pd
x = pd.read_csv('/private/tmp/t4-gbm-au-dev.csv.gz')
g = x.groupby('race_key')['finish_pos']
ok = (g.transform('size').ge(4) & g.transform(lambda p: (p == 1).sum()).eq(1)
      & g.transform(lambda p: (p <= 3).sum()).ge(3))
y = x[ok]
assert y.date.max() <= '2026-10-27'
y.to_csv('/private/tmp/t4-gbm-au-complete_dev.csv.gz', index=False, compression='gzip')
PYDATA
```

```bash
python3 .agents/scripts/colab_job.py run \
  --script docs/experiments/patches/t4_gbm/train_gbm.py \
  --input /private/tmp/t4-gbm-au-complete_dev.csv.gz \
  --gpu T4 --timeout 3600 --holdout-after 2026-10-27 \
  --allow-unscanned --title 'AU dev only, validated gzip' \
  --pip 'xgboost>=2.0' --pip catboost --pip lightgbm --pip pyarrow \
  --output '/content/results.json:/private/tmp/t4-gbm-au-results.json'
```

```bash
python3 .agents/scripts/colab_job.py run \
  --script docs/experiments/patches/t4_gbm/train_gbm.py \
  --input '/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/t4-gbm/hkjc_dev.csv.gz' \
  --gpu T4 --timeout 3600 --holdout-after 2024-07-14 \
  --allow-unscanned --title 'HKJC dev only, validated gzip' \
  --pip 'xgboost>=2.0' --pip catboost --pip lightgbm --pip pyarrow \
  --output '/content/results.json:/private/tmp/t4-gbm-hkjc-results.json'
```

本機 2026-12-08：定向測試 7 個通過；HKJC 真實 dev 做了切分、引擎指標及自身配對 bootstrap smoke。XGBoost 同 LightGBM 本機均因缺 `libomp.dylib` 未能載入，未訓練模型、未測 GPU；沒有運行全 repo `檢查.sh`。AU 建集及場數見上；尚未執行 AU 訓練。

## 結果（2026-12-08，Colab T4，HKJC dev 2020-09～2024-07-14，只診斷）

同一批 17 個 leaf 分做特徵，逐年 walk-forward（2021／2022／2023 測試年，每年約 830 場）：

| 年 | 引擎 top1 / Good | XGB 贏 | Cat 贏 | XGB 位 | Cat 位 |
|---|---|---|---|---|---|
| 2021 | 24.3% / 22.7% | 25.1 / 21.1 | 24.2 / 20.7 | 22.4 / 21.9 | 23.0 / 21.0 |
| 2022 | 27.7 / 20.7 | 28.5 / 20.7 | 27.3 / 20.2 | 27.2 / 20.4 | 27.5 / 18.6 |
| 2023 | 24.6 / 22.7 | 23.2 / 21.1 | 24.6 / 22.3 | 24.2 / 21.5 | 24.9 / 21.7 |

- 四個 GBM 挑戰者 Good（Kelvin 最重視嘅頭二入位）**冇一年贏引擎**，排名 nll proxy 全部差過引擎；top1 有升有跌，冇一致方向。
- 觀察：呢四種設定喺呢三個 dev fold 未見 Good 優於引擎；不能排除其他模型、調參或資料來源有效，也不能判定合成方法不是瓶頸。
- 限制：HKJC replay 語料冇 SP，所以市場尺 0 場配對（未量）；replay leaf 有已知往績日期洩漏（兩邊共享，相對比較仍有效）；nll 係固定排名 proxy，唔係校準機率；當次未做 bootstrap CI，不能單靠方向判斷不確定度。
- T4 實際用時約 8 分鐘。

### 加 LambdaRank 重跑（2026-12-08，T4）
XGBoost NDCG（LambdaMART，GPU）Good：2021 20.6%／2022 22.0%／2023 20.9%（引擎 22.7／20.7／22.7）；LightGBM lambdarank 20.7／20.8／20.2。
只有 2022 一年 LambdaMART 高過引擎，另外兩年都低，方向唔一致 → 同樹模型結論一樣：喺現有 leaf 之上換排序方法冇穩定改善。

### AU（2026-12-08，T4；dev 2025-08-02～2026-10-27，訓練 2025、測試 2026 共 3,626 場／134 賽日）
引擎 top1 25.3%、Good 25.7%。六個挑戰者 Good 全部顯著差過引擎（按賽日 bootstrap 95% CI 全部 < 0）：
CatBoost 位 −1.7pp [−3.0, −0.2]、CatBoost 贏 −3.3pp、XGB NDCG −4.0pp、LightGBM −4.9pp、XGB 贏 −6.0pp、XGB 位 −7.8pp。
限制：訓練段只得 2025 年約 5 個月（dev 窗短），引擎權重係用較長歷史定；nll 係排名 proxy，同 SP nll（1.78）唔可以直接比。
結論同 HKJC：leaf 上換合成方法冇用；完整訓練要靠原始欄位（見 Astra 設計）。
