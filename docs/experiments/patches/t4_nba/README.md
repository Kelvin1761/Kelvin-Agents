# NBA 腿挑戰者：dev-only 診斷

只作研究，唔改 engine／config，唔用結果自動揀模型、落注或部署。`p_final` 同 C／MS 已經含市場價格（`nba_engine/model.py`），因此 GBM 特徵**不能**放佢哋；指定校準及市場混合臂則明確以 `p_final` 作輸入，唔係無市場模型。市場混合比較只能診斷有冇額外預測資訊，唔證明可盈利。

## 本機建立資料

```bash
python3 docs/experiments/patches/t4_nba/build_dataset.py
python3 -m unittest discover -s docs/experiments/patches/t4_nba -p 'test*.py' -v
```

預設輸出 `/private/tmp/t4-nba-dev.csv.gz`；可用 `--ledger`、`--analysis`、`--out` 指定測試資料。以 ledger 檔名所代表嘅日期排序，尾 20% 日期整日保留；先切窗，再只打開 dev 檔。NBA 評估合約冇定 NBA 全局 split，但為保守起見，另排除 `nba_rebuild/evaluate.py` 既有 holdout（10-29、11-01 至 11-03）及 `nba_ms_recal/evaluate.py` 既有 holdout（11-12 至 11-24），即使佢哋位於新 dev 窗都唔讀。尾 20% 係按 ledger 檔案日期近似賽日；空檔／冇合資格腿嘅日期亦計入切窗，唔係按已結算腿數切。新窗同舊 holdout 嘅關係仍需總指揮決定。

2026-12-08 本機：dev 上界 **2026-11-28**，輸出 **6,675** 腿、2026-10-23 至 2026-11-28（7 個有合資格腿的賽日）、229 人；10 月 3,972 腿、11 月 2,703 腿；pts 2,365、reb 1,727、ast 1,182、fg3m 1,401；427 腿有配對去水價。此為有封存、賽前、結算且嚴格符合截點嘅選擇性子集。日期每日 ledger 更新後分界會變；重新交收時要記錄新邊界，同步修改 `train_nba.py` 嘅 `DEFAULT_CUTOFF` 及下列命令，切勿用較後邊界覆蓋已鎖定嘅研究窗。

### 一個重要事故

首次試跑（修正之前）把部分其他 NBA 實驗舊 holdout 日期包含在導出中，亦印咗包含該批日子嘅整體人口統計；沒有跑任何模型指標。該臨時檔已刪除並重建；現時產物及程式額外排除上述舊 holdout。呢次接觸可能污染相關候選家族嘅保留窗，需總指揮判斷，唔應視作完全未接觸。

## 洩漏表／欄位

| 欄位 | 21:00 可用？ | 用途、來源及限制 |
|---|---|---|
| date、game、player、market、line、side | 是 | 鍵；`line` 同四個盤種 one-hot 可入 GBM，個人／比賽名稱不入 GBM。全部係 over milestone；並非全面 O/U 母體。 |
| snapshot_id、model_id | 是 | 溯源，不入特徵。snapshot manifest 時間及 sidecar SHA 驗證；ledger 時間、snapshot 時間及 tip 均須可證明，拒絕 21:00 後或賽後。 |
| p_c、p_ms、p_final | 是 | 封存 sidecar；含市場訊息，**不入 GBM**。`p_final` 係基準、校準同混合臂。舊版 `p_final` 未必等同 MS，按實際封存值。 |
| p_s、p_s2 | 有時 | 封存 sidecar，價錢以外嘅模型概率；可入 GBM。版本與歷史擬合來源未逐一審計，需另查。 |
| p_l10_base_rate、hit_l5、cov | 有時 | 封存 sidecar，允許特徵；缺值保持空。 |
| minutes_ratio、minutes_ratio_m2、minutes_ratio_m3、pool_persist、first_game_out_pool、returning_pool | 有時 | 封存 sidecar，允許特徵；今次 M2／M3 相關欄全空，不可假設有 M3 覆蓋。 |
| home、availability_out、availability_dtd | 有時 | 由封存 sidecar 球隊／availability 推得；未知保持空，dtd 係 sidecar 標籤而非確定缺陣。 |
| l10_mean、l10_minutes_mean、season_rate、rest_days、opponent_defense | 未驗證 | 預留欄全空：暫未證實來源由該 sidecar 封存，不從事後重建資料補值。p_s 含季度／對手效應，但不能視作上述欄直接有值。 |
| price、complement_price、market_fair、market_status | 有時 | ledger `ou_two_way` 同 player／game／stat／line 配對，兩邊均是同次報價且可證明在 21:00／tip 前記錄。`fair=(1/over)/((1/over)+(1/under))`；單邊或不可驗證標缺失，**全部不入 GBM**。 |
| label | 否 | 賽後 ledger `hit`／`miss`，參照 `_verified_settlement` 檢查時間、hash 格式及 actual；void 排除。只作標籤，不能入特徵。 |
| 收市價、actual、minutes、結算時間 | 否 | 不輸出作特徵；不以收市價填補市場基準。 |

Sidecar 經 manifest 的內容 hash 核對，概率欄同 ledger 一致先接受；ledger 結算檢查同 dashboard 一致，**只檢查結果 hash 格式，不代表已重新雜湊原始賽果**。市場報價取截點前最新合資格 two-way，不一定同模型的 milestone 單邊價同時；不同報價時點及版本變更會影響比較。模型內部歷史訓練／上游資料是否完全 point-in-time 未逐個證實；必須進一步審計，唔可將 snapshot 時間當成所有上游資料無洩漏證明。

## 稍後交 Colab T4（**本任務未執行**）

`colab_job.py` 目前唔會掃描 `.gz` 日期；唔好用 `--allow-unscanned` 繞過。先由已檢查 gzip 轉成 CSV，交由上傳工具逐行掃描 `date`。只可上傳已獲授權嘅指定研究檔，保留窗同資料根唔上傳：

```bash
gzip -dc /private/tmp/t4-nba-dev.csv.gz > /private/tmp/t4-nba-dev.csv
python3 .agents/scripts/colab_job.py run \
  --gpu T4 --holdout-after 2026-11-28 \
  --script docs/experiments/patches/t4_nba/train_nba.py \
  --input /private/tmp/t4-nba-dev.csv \
  --pip 'xgboost>=2,<4' --pip catboost --pip scikit-learn --pip pandas --pip numpy \
  --output /content/t4-nba-results.json:/private/tmp/t4-nba-results.json \
  --title 'NBA pre-21 dev-only diagnostics'
```

腳本預設讀 `/content/t4-nba-dev.csv`、寫 `/content/t4-nba-results.json`；Colab job wrapper 不傳訓練參數。訓練腳本獨立檢查日期上界及舊 holdout，GPU 預檢失敗會停止；XGBoost／CatBoost 個別訓練失敗會在 JSON `errors` 明示，不能當成功。需檢查實際 GPU 使用、錯誤、各臂覆蓋後先解讀。`--cpu` 只適合小型 smoke。

逐月 expanding fit：每個月只用之前月份資料，首月 warm-up 無分；空特徵只在訓練 fold 用 median 補值。報每臂 log-loss、Brier、AUC、十桶校準，與同一批有市場價嘅腿做配對 Δlog-loss（臂減市場，負數較好），按賽日 1,000 次 bootstrap；另報與市場分歧 >5／10／20 個百分點嘅子集。子集基數小、臂之間覆蓋唔同，唔可以用未配對數字直接排名；分歧由各臂各自估計，存在事後切片及多重比較。GBM 每個 family 最少 50 條訓練腿、雙類先 fit；非足夠樣本保持未預測。只有兩個月，實際只得一個可計分月，CI 唔包含模型訓練不確定性，不能當正式 forward 或 holdout 結論。

## 結果（2026-12-08，Colab T4，dev-only 至 2026-11-28）

計分月 2026-11（訓練 3,972 條腿 / 測試 2,703 條）。配對市場 = 同一批有 two-way 市場價嘅 174 條腿（臂減市場，負數 = 好過市場；95% CI 按賽日 bootstrap）。

| 臂 | log-loss (n=2703) | AUC | Δlog-loss vs 市場 (n=174) | 95% CI |
|---|---|---|---|---|
| p_final（現行） | 0.44349 | 0.8634 | −0.00217 | [−0.0054, −0.0001] |
| Platt 校準 | 0.44266 | 0.8634 | −0.00411 | [−0.0059, +0.0019] |
| isotonic | 0.44991 | 0.8618 | +0.00835 | [+0.0017, +0.0110] |
| 市場混合 | 0.66823 (n=174) | 0.6314 | −0.00063 | [−0.0174, +0.0261] |
| XGBoost | 0.46567 | 0.8487 | +0.04056 | [+0.0121, +0.0563] |
| CatBoost | 0.46558 | 0.8488 | +0.04430 | [+0.0006, +0.0704] |
| XGB 逐 family | 0.47090 | 0.8430 | +0.04390 | [+0.0319, +0.0730] |

**解讀**：GBM 三臂全部明顯差過現行 p_final 同市場 —— 同 HKJC／AU 一樣，用現有 leg 特徵重新擬合贏唔到現行公式。Platt 輕微改善但 CI 跨零。p_final 對市場嘅 −0.0022 只係 174 條腿、一個月，唔算證據。結論：NBA 改善要靠新輸入（上場時間、隊友傷停、對位、逐項公式），即 `docs/plans/2026-12-08-nba-model-rebuild-design.md` 嘅路線，唔係換學習器。
