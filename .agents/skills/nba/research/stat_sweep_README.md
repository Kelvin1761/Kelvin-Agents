# NBA 統計掃描 v3（dev 診斷，未入分）

## 資料與封裝

B 層只開 ledger 2026-10-16 至 2026-12-07；逐行檢查 target_date，四個排除日 2026-10-29、2026-11-01、2026-11-02、2026-11-03 嘅 ledger 檔完全唔開，12-08 起留作 forward。ESPN Parquet 由 Arrow predicate 先剔上述美東 game_date 及 12-08 起，再讀入 Python。為保守處理時區，ledger 的美東 tip 日期若屬排除日亦丟棄，因此較只按悉尼 target_date 排除略少；manifest 列明四日。只取賽前快照及有效結算；原始 ledger 不上傳。分析時校驗 pack SHA 和日期，`colab_job.py` 亦獨立用截止日及日期黑名單檢查上傳內容。

已打包至外置碟 `scratch/nba-stat-sweep-dev-v2`：58,314 腿、40 個 ledger 日；ESPN 2025-26 1,322 場、2026-27 318 場。呢啲唔係配對後或樣本外數字。重建：

```bash
/Users/imac/.local/share/uv/tools/google-colab-cli/bin/python .agents/skills/nba/research/stat_sweep.py pack \
  --ledger-dir "$HOME/WongChoiData/NBA_Market_Eval/ledger" \
  --boxscore '/Volumes/Kelvin Hardisk 1/WongChoi-Archive/research/nba/boxscore_context/boxscore_context.parquet' \
  --output-dir '/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/nba-stat-sweep-dev-v2'
```

Opus 開 Colab（只測指令可加 `--dry-run`，不開 runtime）：

```bash
.agents/skills/nba/research/stat_sweep_job.sh
```

CPU，timeout 4 小時；輸出落外置碟 `scratch/nba-stat-sweep-results-v3`。以本機歷史唯一有量度嘅 CPU 工作推算約 0.09 CU/小時，假設用足 4 小時約 0.36 CU；實際費率、抓取速度及計算時間未確認，呢個只係低可信度粗估，亦可能超時，應以實際餘額變化記帳。Colab 會即時抓免費 ESPN 2023-24、2024-25；現季使用本地已過濾 pack，唔會抓四個禁用日。抓取出錯、略過賽事或缺季會中止，必須先排查再分析。repo bundle 只含現有 ESPN 抓取腳本，`--allow-dirty` 係因工作樹尚未提交；上傳 manifest 記錄內容 hash。

## 結果解讀

- B：每市場 × over/under，每項指標採 expanding-day walk-forward；用訓練日擬合 `logit(p_final)` 校準截距，對照再加入指標的模型。`calibration_baseline_improvement` 係校準對原模型嘅 log-loss 改善；`logloss_improvement` 係指標再超過校準基準嘅改善（同一指標可用樣本）。依比賽日 cluster-t 算 p，按日 block bootstrap 置信區間，所有測試 BH。每行列 OOS 日、場及腿；`summary.json` 列 q<0.05、q<0.10 和前 20。重複腿、缺失特徵、配對同上場篩選均可能令比較樣本有偏。
- A：每個目標（PTS、REB、AST、FG3M、PRA、PR、PA、RA）獨立逐季擬合 Poisson ridge，基準用該項 per36 季／L10／L5／EWMA 乘預期時間（季和 L5 時間平均），加先前先發、主客、休息及背靠背；訓練 2023-24 測 2024-25，再訓練前兩季測 2025-26。目標自有原始均值及 per36 不再作增量候選。每個其他指標只用訓練季擬合 offset 校準截距及單一斜率；`incremental_over_strong` 是同一批 OOS 紀錄的 Poisson deviance 減幅（正值較好），不是博彩 log-loss。按日 cluster-t p 值、日 bootstrap CI、全部 target-feature BH；q<0.05、CI 下限>0、增量>0，且強基準須不遜於重建 S 才標 signal，summary 列頭 20。
- `baseline_comparison` 報強基準相對同季平均的 deviance 減幅，以及同一批 S 可計算紀錄的強基準 vs S；正值代表較 S 好。S 是直接調用 `nba_engine.model.season_fit`，以賽前歷史重建輸入；ESPN pack 無常規賽／季後賽類型及原始即時快照，對手聯盟均值和 early-season 歷史只屬近似，並非正式 S 精確回放；回測更使用現行凍結 S 參數，並非各歷史季當時已部署的參數；PRA 類為組件 S 均值相加。**跑完前未知強基準是否達到 S；若未達標不能當通過或作可靠訊號結論。**
- 對同隊歷史至少 3 場、以 5 場權重收縮到球員過往均值；位置防守按對手每場每位置合計再除回合 proxy（L10／季）；對手上次同位置先發之前的隊防守效率、抄截加封阻只係主防代理。沒有賽前對手傷停快照，不能從賽後未上陣推斷傷停，所以該項未測；須先取得有時間戳的賽前傷停與名單。
- 只用比賽日前資料；對位彙總先按日合併再嚴格往前取。主客、對手係預定賽程背景，但來源係賽後 boxscore，必須另驗賽前可取得性。進階用量、回合、效率係 boxscore proxy，並非官方 on-court advanced stats；positional 值為歷史全場位置合計、每百回合 proxy。未打比賽不在 ESPN player rows，存在選樣偏差。相關性與候選只作研究，非模型變更；同場球員相關、BH 依賴假設及多季異質性均影響結論。q 值並非上線證明，需獨立審核和預先登記 forward。
