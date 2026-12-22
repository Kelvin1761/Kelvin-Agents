# EXP-20261222-03：HKJC TabICLv2 挑戰者

status: registered  
執行狀態：**可執行（總指揮 2026-12-22 接手，見文末修訂）**。研究用途，不是 KEEP 登記或生產變更。提交時點：2026-12-22；repo HEAD `1f0c7428d56ef122280bfa414b09f6979d124fc4`。本次無跑真資料評估、無讀 holdout 賽果。

## 舊研究及本次分別

先搜 `docs/experiments` 的 TabICL、TabPFN、GBM、T4。`EXP-20261109-03` 測過引擎維度的 HistGradientBoosting；`EXP-20261117-05` 測過聯合訊號 GBM；`EXP-20261216-13` 提及 T4 leaf-GBM。與本次不同：本次指定 TabICLv2、F1／F2、以勝出每場 NLL 和場內校準混合為主；不是重報上述結論。未找到直接名為 TabICL／TabPFN 的 HKJC 實驗記錄；搜尋結果不代表其他地方一定沒有。`patches/racing_full/stage1` 提及 `t4-gbm/hkjc_dev.csv.gz`，並非此試驗。

## 假設、切分及特徵

假設：TabICLv2 由賽前資料提取引擎之外的額外資訊。2020-09-01 至 2024-07-31 只作 dev；20/21 暖機；測 21/22 用 20/21、測 22/23 用 20/21–21/22、測 23/24 用 20/21–22/23。任何超出 dev 末日的輸入即停止；不開 holdout。只使用窗內歷史；缺失明示，不以未來資料填補。

F1：`f` 各 leaf 及 `m` 各 matrix 取同場去均值和同場名次；理由：均為賽前引擎計算，**但原始重播的 PIT 尚待核實，不能假設封印時點**。F2 加：評分（賽前官方評分）、負磅（賽前公布負磅）、檔位（賽前抽檔）、休息日（距上仗日期）、同跑道往績（嚴格早於當日）、最近六仗名次／頭馬距離／跑道（嚴格早於當日之已完成賽果）。當日負磅必須核實是賽前宣告值，不可把實際負磅當成已知；沒有可靠證據則阻止執行。不可用當日賠率或賽後欄；上仗最終獨贏賠率合約容許，但本實驗不加入。所有填補、縮放、編碼及擬合只用訓練季；場內轉換只用當場賽前參賽馬。歷史來源及時間戳須先經獨立核實。

目標為頭三；將模型頭三 logit 在訓練季內擬合溫度，再分別映射成場內獨贏機率（softmax）及入位機率（場內截距調整至派位數）；引擎 raw 用同一訓練季校準。混合以兩者獨贏 log 機率線性加權再 softmax，權重只在訓練季擬合。避免訓練內擬合預測帶來樂觀偏差：校準及混合用訓練季內按時間生成的 out-of-fold 預測；首季無更早資料時，折中不足要停止，不准用本樣本 fitted 預測替代。**因此首個 21/22 測試折目前尚無足夠暖機方案：須總指揮先確認方案並修訂登記，不能悄悄改窗。**

## 評估及輸出

逐場主指標 `NLL(引擎) − NLL(混合)`，正數表示混合較好；三季合併，按賽日配對 bootstrap 2,000 次、seed 20261222，比例總和及百分位 95% CI。只有合併 CI 下界 >0 且三季至少兩季正方向，稱「有額外資訊」，不是 KEEP。F1、F2 各自同一 baseline，需總指揮預先處理兩臂及既有多重測試，不能將探索結果當成正式顯著性。次指標頭三 AUC、合約 Gold（真前三均在首四）／Good（首兩選均入前三）、市場差距變化（只在可匹配共同場次評估，報缺漏分母）；不得將市場放入模型。逐場逐馬預測 JSONL、逐季表、依賴版本、各季與總秒數；每季完成即原子寫盤。內部截止須比外部 Colab timeout 早 600 秒。

## 實測輸入及阻擋

來源根 `/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/hkjc-1213-fix-20261216/colab/`，2026-12-22 以檔案位元組及 SHA-256 量度，未壓縮打包：

| 檔案 | bytes | SHA-256 |
|---|---:|---|
| `results/base.jsonl` | 34,123,758 | `2d67a33460f99a9ea4672b59df10e33bc57debf7e887a5483eb68c9952638cdc` |
| `work/data/horses_dev.jsonl.gz` | 2,924,856 | `fdaeefd02b18e34a36fbff2f845a54b75d6ac6496a5a2385d6b920e5e5a0a8a7` |
| `results/market.json` | 24,267 | `db8f196af447a2052fac5deec5e91705602164ebd50294187557e1920840757c` |

合計 37,072,881 bytes（只係三個檔案加總，非實際壓縮包）。抽看 base 首場（2020-09-06 race 1）每馬有 `n`、`raw`、`f`、`m`、`pos`，未見馬匹 ID；往績首筆按 `horse_id` 分組。不能用馬號當馬匹 ID。`market.json` 頂層為 S 等彙總報告，包含 score_window／common_races／paired，並非逐場逐馬價格，不能計新的候選市場差距。僅抽查上述例子，未斷言整份 base 無任何其他 ID。尚需可靠賽前 identity／race join、賽前出賽資料、逐馬市場評估資料，以及來源權利和 PIT 核驗；不能用賽後負磅假冒賽前欄。

合約要求跑事前功效估算；此 worktree 的 `shared_racing/scripts/power_precheck.py` 路徑不存在（2026-12-22 試 `--help` 失敗），亦未選定可辯護效應量；因此未通過功效前檢，不能執行實驗。尚未實作模型、假模型端到端、校準、混合、指標、輸出或限時邏輯；`patches/hkjc_tabicl_20261222/colab_job.py` 只提供 SHA、日期及歷史守門，刻意拒絕真資料執行。

## Colab 命令草案（未執行、不能直接用）

須先完成上述阻擋、獨立覆核及功效預估，並生成經審核 dev-only 輸入包。以下只是接口草案，並非可交付運行命令：

```bash
python3 .agents/scripts/colab_job.py run --script docs/experiments/patches/hkjc_tabicl_20261222/colab_job.py --input <DEV_ONLY_PACK> --holdout-after 2024-07-31 --gpu T4 --gpu-fallback L4 --timeout 7200 --pip tabicl --title 'EXP-20261222-03 HKJC dev'
```

實際包結構、腳本參數、回傳 output 及內部 6600 秒截止尚未接通；不可把這條草案當作可執行。未上傳任何資料或啟動 Colab。

## 本機驗證紀錄

`PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -q -p no:cacheprovider docs/experiments/patches/hkjc_tabicl_20261222/test_colab_job.py`：3 passed；只測日期守門、未來列不影響過去歷史選取、缺失連接鍵及市場明細時拒絕。**未測任何模型端到端。**

`HOME=/private/tmp/wc-hkjc-tabicl-quick-home PYTHONDONTWRITEBYTECODE=1 ./檢查.sh --quick`：exit 1；環境缺 `ruff`、`numpy`，故 ruff、AU golden、AU 模型說明失敗；HKJC golden、模型說明、兩平台數據合約腳本 exit 0，AU 數據合約另外警告 baseline 過期。注意 quick 的既有數據合約自動讀取近期運營欄位（AU 2026-11-04 之後、HKJC 2026-10-25 之後），**超出本實驗 dev 時窗**；沒有用該資料評估、擇參，是否影響盲態交總指揮判斷。沒有刻意讀 holdout 賽果；不能以 quick 結果聲稱此實驗完成或通過。


## 總指揮修訂（2026-12-22，睇任何 TabICL 結果之前寫低）

- 馬匹身份：由重播排位表嘅 `HKJC馬匹ID` 接返往績，3,323 場、40,036 匹全部入到。市場價用往績頁當仗最終獨贏，只喺本機評估，唔上傳。
- 暖機：每個測試季，訓練期較早 70% 賽日擬合、較後 30% 出折外預測，用嚟擬合溫度同混合權重；再用成個訓練期重擬合先預測測試季。21/22 嘅訓練期 = 20/21 一季。
- 今仗評分同今季 1,771/1,771 核實係賽前值；負磅係排位負磅；檔位賽前已公布。上仗賠率屬合約例外，F2 有用。
- 主判同判準照上文；bootstrap 4,000 次。功效前檢未做：呢次係「有冇額外資訊」探索，唔係 KEEP 登記。
- 流程測試用 HistGradientBoosting 假模型行過一次（混合 F1 +0.0007 [−0.0021,+0.0034]、F2 −0.0002 [−0.0046,+0.0040]，冇額外資訊），之後冇改特徵或者評估規則。
- 檔案：`build_features.py`、`run_tabicl.py`、`evaluate.py`。

## 執行修訂（12-22 14:35；三次都未出過任何預測，未睇過結果）

r3 用 L4 跑足 6,900 秒都未完，亦冇交返部分結果。改：集成 8 → 2、每次預測 20,000 行一批（以前 4,000 行會重複計上文）、5,400 秒硬時限並交返已完成季度。訓練窗、特徵、判決不變。再逾時就停，唔再加機時。
