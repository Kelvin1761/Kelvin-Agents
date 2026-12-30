# EXP-20261229-08 香港 TabICL 乾淨 context（I504）
預先登記，2026-12-29。基線係 EXP-20261222-38 嘅 F2，三份訓練 CSV 以現役凍結 manifest 核實。Dev 2020-09-01 至 2024-07-31。2020/21 只做 context，其後三季逐季向前。沿用原有 TabICL 2.2.1、seed 0、兩個 estimators、場內相對特徵及逐季 OOF 校準。比較同一批賽事、同一批實際出賽者，兩邊用同一份獨贏價；模型 context 同場內轉換各自重做。缺場只可以用相符原始紀錄補 PIT；新找到嘅場唔加入既定評估樣本。
按次序逐步比較退出往績、今仗身份及排位、標籤、上仗市場表、三日缺口、引擎版本；另報最終對原版。按賽日配對重抽 2,000 次；報勝出 NLL、同市場差距、頭三 log-loss、Gold、Good、場內 AUC、頭二 PL 護欄。未齊逐季 OOF 或測試預測唔作結論。只做 dev 研究，正式凍結、發佈同 forward 分界另批。

## 資料路徑同版本分界

| 資料 | 入同核對 | 保存、再用、其他入口 |
|---|---|---|
| 往績 | 歷史馬匹頁／live profile cache，共用正式出賽定義，限早過今仗同剔退出，先截最近十仗 | F2 六仗欄、場內相對值、三季 context。舊表可逐欄重演 |
| 今仗 | 賽日、場地、場次、馬號、馬匹 ID 對官方結果。今仗評分、實際負磅、檔、班以排位為準 | 歷史重建同 live prepare 共用排位 parser。重試重新核對排位及 context |
| 99 | 官方結果狀態判斷有冇出賽。有效未完成留作 F2 負例，真退出唔入 context 或場內平均 | 原版同期作比較亦只計實際出賽者。EXP-03 原有研究協議另外遮起 99 訓練標籤 |
| 上仗賠率、騎練 PIT | 原市場表、逐賽日 JSON、官方馬匹頁。以可核對賽果嘅場次序號對齊三日馬匹頁 | 市場表 v2 同 PIT CSV 各自另存。冇價嘅實際出賽令下一仗缺價。引擎照原來方法場內置中 |
| 引擎輸出 | dev 回放同賽前程式共用 engine_values。核對 raw、九維、leaf、引擎指紋、PIT 同市場表雜湊 | assemble.py 要所有場次、馬匹身份、名次齊全先出最後 context。中途輸出只作分項比較 |
| Forward、手動補跑 | 現役 EXP-20261222-38 讀 Model_Blend.json。研究版另存 Model_Blend.EXP-20261229-08.json | 現役 300 場警報、700 場確認保留原有 cohort。候選紙上封印、收據以版本同訓練雜湊分目錄。日後上線要由新切換賽日起獨立登記，保留舊封印、場數同 CI |

## 重現

腳本目錄 `docs/experiments/patches/hkjc_tabicl_clean_20261229/`。本機輸出根目錄係外置碟 `WongChoi-Archive/scratch/hkjc-clean-20261229/`。`tables/row_diff.csv.gz` 記每個有變嘅格，完整逐行身份喺 `runner_keys.csv.gz`。有賽果或市場價嘅對照檔只供本機用。

```sh
python3 rebuild.py cards
python3 rebuild.py history
python3 rebuild.py auxiliary
python3 rebuild.py tables
python3 study.py handoff
python3 study.py pack gap_market
```

完整引擎重建用 `replay.py --corpus <已核對嘅pack2/corpus> --history <輸出根>/history --base <v2/root/results/base.jsonl> --out <replay.jsonl>`。另一份加 `--pit-only-control --original-pit <原有pit_rows_dev.csv.gz>`，用同一版引擎、同一張完整市場表，只換由三日賽果衍生嘅騎練 PIT 同跑法歷史表。逐季分檔亦可以，合併後行 `assemble.py <replay.jsonl>`，對照組加 `--pit-only-control`。程式拒收缺馬、缺場、重覆或者指紋唔同嘅輸出。

`study.py predict <arm> <輸出目錄>` 用原版固定 F2 配方。`study.py judge <左arm> <左pred.csv> <右arm> <右pred.csv> --contract-dir <新目錄>` 跑配對判官同原有 v5.2 dev 場內洗牌 null。baseline 須用剔除兩場 WXNR 後重新訓練嘅各季 F2 預測；舊凍結預測只作歷史紀錄。依次比較 baseline → history → card → labels → market → gap_market → engine_pit_control → clean，再比 baseline → clean。兩組市場 ablation 嘅 raw 只重算已知置中市場差額。gap_market → engine_pit_control 量其餘共同場次重跑引擎嘅總差；兩場 WXNR 唔納入訓練或評估。同一引擎下三日騎練及跑法 PIT 嘅效應睇 engine_pit_control → clean。判官沿用 EXP-38 試閘之前嘅混合設定。輸出列出各季 OOF 係數，以及全 dev 測試段供日後凍結參考嘅另一次 fit。

完整比較以官方出賽者為共同場，獨贏 SP 只喺本機做市場尺。第一季只用原本有 OOF 預測嗰段做市場熱身同 v5.2 首季校準。`study.py pack` 輸出到 `views-local-wxnr-excluded-<arm>/`，限 EXP-03 當時 71 個欄名，三個測試季各自遮賽果，逐份記錄大小上限同雜湊。D26 批准嘅範圍係原有三包指定內容。完整 F2 其餘欄名見新 manifest 嘅 `additional_F2_columns`。新包雜湊、用途同額外欄位要另外批先可以上傳。

## Dev 實測及交接（2026-12-29）

工作區起點係 `aad679b926293268001dbecf9ec4cd32afe5ff4c`。凍結三份 CSV 嘅 SHA256 符合正式 manifest。用原取值方法重算 3,323 場、40,036 匹次，逐行比較原來全部 100 欄，零差異。固定同一批四季 352 個賽日，由 2020-09-06 到 2024-07-14。改動以賽日、場地、場次、馬號、馬匹 ID 對齊。離線重建重跑亦核對所有產物雜湊。

| 項目 | 實際改動 | 場內轉換後 F2 輸入 |
|---|---|---|
| 退出往績 | 3,507 匹次（8.76%），先剔退出再截十仗 | 2,193 場、26,190 匹次至少一格有變 |
| 今仗身份及排位 | J050 於 2024-03-03 沙田 R7 檔位由空白改 10、負磅 130 改 126。同日 2000 米退出，實際跑 1800 米。12 場共 162 匹嘅排位冇普通班資料，舊今仗欄將四歲馬賽當班次 | 162 匹次。排位評分零差異 |
| 99 標籤 | 73 個原 99，E295、E158 兩個 WXNR 剔出；保留 PU 23、UR 15、FE 12、DNF 11、TNP 9、DISQ 1 作有效出賽 | 2 場、24 匹留低嘅同場馬場數欄改變。最後 40,034 匹次 |
| 補未完成馬嘅上仗價 | 28 匹、28 場，置中後 332 行 raw 有變 | 349 匹次 |
| 再補三日上仗價 | 167 匹、93 場，置中後 1,097 行 raw 有變。兩步合共 195 匹次、120 個不同場次 | 再有 1,136 匹次 |
| 補三日跑法、騎練 PIT | 同一批 174 個可核實嘅完成紀錄寫入三份來源。2024-02-15 R4 第八名兩匹跑 71.40 秒，之後第十名；完成匹數係 11。按原引擎逐場重算檔位×跑法，86 場、1,066 匹次嘅修正值有變 | 跑法會影響混合底分；F2 raw 用原有規則扣除呢項。騎練分全期影響仍要齊兩份引擎回放 |
| Live／訓練提取 | 同一批官方往績，經 live profile parser 同歷史讀取器逐格對數，40,034 匹次 × 60 個往績欄，零差異（容差 1e−10） | 全期卡面／往績表已產出；其餘引擎欄只核實咗實跑樣本 |

三日全由 150 個已知馬匹／賽日作錨，核對正式年度場次序號、名次、賠率、騎師同練馬師。2022-12-24 由 56 加 70（R6–10），2023-02-22 由 82 加 12（R9），2024-02-15 由 12 加 92（R2–9），合共 324 筆有名次紀錄。原有逐日賽果、分段 HTML 同舊回放只覆蓋 4／7／1 場。首兩日嘅 R5／R8 冇足夠來源重建；補到嘅馬匹頁亦冇提供整場事件或逐段時間。騎練、上仗價、跑法各按佢嘅資料定義補，合約評估場次固定。

### 同場配對數字

三個測試季共 2,488 場、264 日。市場尺有 2,483 場，另有 4 場冇唯一頭馬、1 場缺價。以下鎖定原有 F2 預測同各季舊 OOF 混合係數，只變表內可確定嘅引擎分項。Δ 係右邊減左邊；勝出 NLL、同市場差距以負數為佳。95% CI 按日配對重抽 2,000 次。

| 對照 | Δ 勝出 NLL [95% CI] | Δ 同市場差距 [95% CI] |
|---|---|---|
| 補未完成馬嘅上仗價 | +0.000023 [−0.000038, +0.000123] | +0.000013 [−0.000076, +0.000137] |
| 再補三日上仗價 | −0.000047 [−0.000236, +0.000086] | −0.000072 [−0.000268, +0.000067] |
| 兩步市場價合計 | −0.000024 [−0.000225, +0.000146] | −0.000059 [−0.000279, +0.000130] |
| 上述市場價固定，再補三日跑法 | +0.000016 [−0.000029, +0.000066] | +0.000006 [−0.000027, +0.000042] |

兩步合計嘅絕對市場差距由 0.170646 變 0.170587。混合頭三 NLL Δ −0.000006 [−0.000027, +0.000013]，Gold／Good 各 0 pp，場內 AUC Δ −0.000058 [−0.000155, +0.000037]，頭二 PL Δ +0.000018 [−0.000089, +0.000134]。呢個固定機率對照符合 v5.2 護欄 2、4。A/A 核對有封印嘅 48,333 筆原預測名次及 raw，再按官方出賽者配對 48,330 筆 OOF／test 預測後，全部配對差同 CI 為零；200 次洗牌亦冇顯示優勢。完整數字喺 `fixed-p-diagnostics/*/paired.json` 同 `baseline-aa-verified/`。

同一 dev 基線做訊號功效模擬，假設覆蓋 8.76%、組別差 2pp，五個種子中得兩個過 v5.2（40%）。呢次喺確認輸入差異之後、取得候選 F2 預測之前量。資料修復由逐筆官方紀錄支持，功效模擬唔構成模型表現證據。

### 交付邊界

- `hkdrift/clean_card_history.csv.gz` 有 40,034 行、72 欄（身份／名次 4、原始卡面及往績 68），SHA256 `6b4abc7ece9f6b202ea0bd9a3ab764fd909e85c98967523a9e2df470450353a6`。
- `exp03/certified_inputs.csv.gz` 有同一批 40,034 行，66 個已核實、屬 EXP-03 欄表嘅欄，SHA256 `a4d225ca783327750c88f3563ba143136328cab41e5fcd2e639274b700672013`。全量含名次，只畀本機 join。餘下五欄係 debut、騎師、練馬師、檔位、負磅引擎分。現有 `views-local-gap_market/` 三折盲包共 71 欄，manifest 逐名標示嗰五欄沿用舊引擎。最後要用 `study.py pack clean` 另打有完整引擎證明嘅包。
- `tables/row_diff.csv.gz` 有逐匹逐欄新舊值，`prior_odds_diff.csv.gz` 有 195 個上仗價新舊值，`sample-diff/old-new.csv.gz` 有真引擎樣本逐格值。`tables/{history,card,labels,market,gap_market}.csv.gz` 各自係對照用嘅完整分項表。
- 試過 `study.py predict history`，本機報 `PackageNotFoundError: tabicl`。查過 Python 環境、HF 快取及指定研究資料夾，冇 TabICL 2.2.1、torch 同相符權重。完整引擎另要兩次四季大回放；repo 規定上 Colab，今次授權禁止入隊。完整 `clean/features.csv.gz`、重新 fit 嘅逐折預測、五項準確度配對、正式混合重校仍未有結果；部分回放交畀 assemble 會被拒收。
- D26 限舊三個折包。新包雜湊、採用用途同完整 F2 額外 29 欄要交總指揮另核准，包括六個上仗官方價、raw、九個矩陣及十三個 leaf 分。所有含比賽結果、SP、馬匹 ID 嘅本機核對表均留本機。現役 300／700 場沿用 12-22 封印，今次冇登記、累計或啟動新 forward。

### 引擎版本對數及操作

`verify_release.py` 唯讀核對實際部署嘅 Git SHA 同引擎檔，另開臨時目錄將同一份候選改動套喺該 SHA 上。保留正式目錄原狀，喺隔離嘅 dev 資料跑。2026-12-29 實測正式版 `1a6add97953626ec1fdc42c80851a1a0d9a92559`，現役引擎指紋 `f4ddc7d0b200`，加今次候選後 `5236a0cc9cb6`。委派工作區候選係 `02cde755b9f6`。三個樣本喺兩個候選版本嘅卡面雜湊、馬匹身份、名次、F2 引擎欄、混合底分、PIT 及市場來源逐格一致。

| 同舊凍結 F2 比較 | 實際出賽者 | 引擎欄對數 | 有變 |
|---|---:|---:|---:|
| 2021-10-20 跑馬地 R3，剔 WXNR 後重評 | 11 | 308 格 | 15 |
| 2024-03-03 沙田 R7，乾淨 PIT | 14 | 392 格 | 48 |
| 同場同引擎，同一張已補市場表，改用原始騎練及跑法 PIT | 14 | 392 格 | 0 |

四季最終回放要喺整合後版本執行，組表、live prepare 同凍結候選 context 必須指向同一指紋。舊訓練基準每行冇正式引擎指紋，能核實嘅範圍係三份凍結 CSV、封印預測、排位／身份同上表嘅實跑樣本。候選會扣返現役重開嘅轉場修正，保留原有試閘、檔位×跑法及混合修正扣除口徑。試用舊 context 嘅候選輸入冇訓練雜湊，唔可以變成混合輸出。

可重現嘅額外命令（喺補丁目錄行）：

```sh
python3 verify_release.py
python3 diagnostics.py sample
python3 diagnostics.py profiles
python3 diagnostics.py features
python3 diagnostics.py prices --pred <剔除兩場後重新訓練baseline的pred.csv>
```

`tables/manifest.json` 記錄原基線、馬匹頁、排位 cache、最終市場表、凍結清單同逐日賽果 SHA256。`deployed-base-probe/manifest.json` 對應部署 commit、候選 patch 同兩邊樣本。換咗 patch 嘅重驗會另存帶 patch 雜湊嘅目錄。完整功效設定同逐個種子判決喺 `power-dev.json`；基線用 `baseline-aa-verified/baseline.jsonl`，`power_precheck.py --platform hkjc --gap-pp 2 --coverage 0.0876 --seeds 5 --window dev`。跑法及上仗價固定機率對照都用原本馬號、場次及賽日配對。正式 A/B 要重估每個 arm 嘅 F2 機率同 OOF 係數。

兩場 WXNR 剔除後嘅 `handoff` 寫入 `hkdrift-wxnr-excluded/` 同 `exp03-wxnr-excluded/`，診斷亦寫入帶 `wxnr` 版本嘅新目錄；舊數字同封印保留作歷史紀錄。`sample` 只為核對引擎而讀原凍結基線中被剔除嘅樣本，唔用於訓練或評估。`prices` 需要先取得剔場後重訓 baseline 及相符 manifest；原凍結 pred 會被拒收。重訓預測未產出前唔可以重跑該診斷。

### Colab 四季回放打包（第二輪，未入隊）

`make_jobs.py --repo-commit <SHA>` 將正式組同 `--pit-only-control` 各按季包成四張 CPU 單，共八張，放喺 `replay-jobs/`。pack 用 `colab_replay` 嘅守門重新核對，每張單都過咗 `colab_queue.validate_job`，但未入隊。上傳檔解壓後每個 ≤10MB，大檔按行拆件，Colab 會還原成同一個雜湊。每張單連 corpus 最多 20 個輸入。Colab 上面行 `replay_worker.py`：佢用 parse_known_args 讀參數，還原檔案之後原封不動叫 `replay.main()`，完成就寫 complete 標記，記低場數同引擎指紋。

現有四張 control 同四張 formal 使用原 base，已完成結果及 pending 單保留；唔重打包或重跑回放。WXNR 只喺組表之後由研究臂剔場。

`check_jobs.py` 每季每組抽三場，由包內檔案同上傳用嘅 repo 包行一次，再直接行 `replay.py` 行一次，逐匹馬對數。`collect.py` 收齊八份結果，核對 complete 標記、場數、指紋，確保冇重覆冇遺漏，同埋抽樣同本機一致，之後先叫 `assemble.py`。

已知限制：隊列上傳前會清走 `hkjc_draw_style.json`、`hkjc_model_blend.json`、`hkjc_trainer_patterns.json` 嘅註解欄，呢三個檔都計入引擎指紋，所以 Colab 嘅指紋同本機唔同。`collect.py` 核對抽樣一致後會附上等值證據交 `assemble.py`；證據不合要求仍會拒收，唔會改寫指紋。

### 引擎等值收據同完整 F2 重訓折包（第三輪，未入隊）

工作區跟 main 之後指紋係 `5236a0cc9cb6`，同打包時 `02cde755b9f6` 只差離線評估工具 `hkjc_eval_harness.py`。`check_engine.py` 用 `check_jobs.py` 同一條 `replay.py` 命令重跑 `replay-jobs/check/report.json` 嘅 24 場抽樣，同儲存咗嘅本機輸出逐匹逐欄比，唯一准差嘅係引擎指紋由打包版變而家版。全部一致先寫 `<輸出根>/engine-equivalence/<指紋>.json`；有一場唔同就 exit 1，唔寫收據。`study.py` 讀 clean／engine_pit_control 時，接受三種情況：manifest 引擎同而家一樣、`engine_proof.local` 同而家一樣，或者有相符收據（打包版、而家版、≥24 場、0 差異）。`assemble.py` 照舊嚴格，冇改。

`pack_f2.py pack` 用 `study.source("clean")` 同 `study.fold()` 打三折，帶齊凍結 F2 嘅 100 欄，次序照舊，包括 D27 批准嘅 raw。只遮測試期；有效未完成嘅 99 照 F2 原法留低做負例。CSV 由 `%.7g` 開始，先證明每場每欄嘅排序同平手冇變，唔得先加位數，原因寫入 manifest。`run_f2.py` 係每折自包含腳本，同原 F2 一樣用 TabICL 2.2.1、seed 0、兩個 estimators、`feats()`、`pos<=3`、70% 截點。輸出只有 `date,race,n,part,p`；真實測試名次同 join 用嘅 raw 副本留喺本機 `reference.csv.gz`；訓練用 raw 亦包含喺上傳折包。`pack_f2.py join` 核對三折結果，寫出 `study.inputs("clean")` 直接讀得嘅 `pred.csv` 同 `manifest.json`。

守門方面，D27 嘅 29 欄逐個列喺 `colab_queue.HKJC_CLEAN_COLUMNS`；HKJC domain 額外准許指定輸入檔 SHA-256 名單內嘅檔案使用呢些欄，仍要過日期及數值檢查。EXP-03 原有封存折包照舊。空名單時沿用 origin/main 守門行為；其他 domain 或冇指定 domain 嘅輸入不經此新增欄位檢查，BOM、sep=、轉置 JSON 等亦唔保證偵測，唔可視為全面封鎖。

### 正式組表同上傳包（2026-12-30，未有判決）

四季乾淨回放齊，組表 40,010 匹、100 欄，context SHA256 `a8bd29bf12c9d1027f9e2f75bda3bbbe454fedfbcbedf61a7ab8a0d6cf7cc624`；CSV `%.7g` 已證明每場排序同平手冇變。D27 批准嘅清乾淨表三折共五個輸入檔已逐個填入 `HKJC_CLEAN_PACKS`。`pack_f2.py pack --arm baseline` 可以用同一做法打對照舊表，舊表唔喺 D27 批准範圍；Kelvin 2026-12-30 22:01 以 D30 另批（同一批 100 欄、到 2024-07-31、只作 EXP-20261229-08 對照），五個輸入檔已逐個加入同一名單。判決要兩臂齊先計。

判決規則（2026-12-30 17:07 喺入隊前登記，判官 `hkrefit-clean-2023`）：主判兩臂用同一份 clean `blend_raw`，只有 TabICL 機率唔同。過關＝v5.2 dev PASS 而且同市場差距點估計 ≤0；明顯變差＝log-loss 95% CI 下界 >0；其餘＝樣本分唔到。原因：用兩組獨立亂數機率試行，`study.py judge baseline … clean …` 直接比竟然過關（log-loss −0.00210 [−0.00280, −0.00136]、市場差距 −0.0079），因為舊表底分係較舊引擎計，會將引擎更新當成清理資料嘅功勞。改用同一份底分後，同一批亂數判「樣本分唔到」（+0.00032 [−0.00016, +0.00079]）。連底分總差只作參考。

### 判決（2026-12-31 03:38）：REJECT 換模型，樣本分唔到，維持現行模型

三折對照（D30）同三折清乾淨（D27）齊，判官 `hkrefit-clean-2023` 按上面預先登記規則判。候選＝清乾淨表重訓嘅 TabICL；基線＝同一做法用剔除兩場 WXNR 嘅舊表重訓。兩臂共用同一份引擎底分，2020/21 只做 context，計分季 2021/22–2023/24。log-loss 同市場差距負數＝候選較好；Gold、Good 正數＝候選較好。

| 指標 | 候選 − 基線 | 95% CI |
|---|---:|---:|
| 入頭三 log-loss（主判） | +0.00004 | [−0.00003, +0.00010] |
| 同市場差距（0.1676 → 0.1676，2,481 場） | −0.0001 | [−0.0006, +0.0005] |
| 頭馬 log-loss | +0.0000 | [−0.0005, +0.0005] |
| Gold | −0.04pp | [−0.24, +0.16] |
| Good | −0.20pp | [−0.52, +0.12] |

- 主判跨零，場內洗牌只好過 36%（要 95%），未有足夠證據證明整套清理後重訓改善或變差。退出往績修正涉及 3,505 匹次（剔除兩場 WXNR 後），今次同時改咗往績、排位、上仗市場價同引擎特徵，分唔開逐項效果。新資料照用清乾淨做法。
- 獨立覆核：由逐匹預測重新計五項指標同 CI，全部一致；六份結果冇調轉或者重用，94.3% 匹次機率有變，排除誤用同一份預測。
- 參考（唔入判決）：連引擎底分一齊由舊表換做乾淨表，入頭三 log-loss −0.00099 [−0.00149, −0.00047]、市場差距 −0.0035 [−0.0075, +0.0002]。兩份底分嘅引擎版本唔同，分唔開係資料定引擎版本造成，唔可以當重訓有效。
- 正式排名、凍結 context 同撤回監察都冇改，亦冇用過 holdout。日後定期重訓由乾淨表開始。

### 外置碟歷史來源同產物指紋

| 檔案 | SHA256 |
|---|---|
| 原 dev 資料 `pit_rows_dev.csv.gz` | `ee9a206119e67bbd25977780e9c5d4b0c1e231ea0a163414ac6430e8a79331f5` |
| 本單 `history/recovered.csv` | `7c271eee64fc1f4682d20a45734b8a1f9ae2bd1b7f8e44ab3585384f9f01dec7` |
| 本單 `history/pit_rows_dev.csv.gz` | `6a0fe4cb867e494968dd9f88022230c2db4deaca29b4aa9af0551ea8646e28da` |
| 原 pack2 `HKJC_Sections/market_history.json` | `f2c2335d7531dd1d953ad03658161ab7b648561333e0c57363f493b99133de61` |
| 本單 `history/market_starts.json` | `57f8286b6fbd70e3d3c3b38a86f3ed5c572eed76ee3b609415d5ccfdce61fed5` |
| 本單 `history/market_complete.json` | `e1b69d996e3d80d0232e76c9a01c519194b2a0c15137f97b47b9afe1177d6b65` |
| 原 pack2 `HKJC_Sections/run_style.json` | `6db63cb1d14d8d46abd6fcb07628cf66951dc2a8eab3f4e5b193fd2ef1e82c2b` |
| 本單 `auxiliary/run_style_complete.json` | `75516370430dfe570caa8bb8dd0a5cbe54e56e4e40a24482157a0349f2dd0e0e` |

### 改動檔案同測試範圍

以下係呢個委派工作區嘅交接範圍，包括接手時已留低嘅改動。HKJC 路徑嘅前綴係 `.agents/skills/hkjc_racing/`。

| 目錄 | 檔案 |
|---|---|
| `hkjc_daily_auto/` | `hkjc_tabicl_features.py`、`hkjc_tabicl_paper.py`、`hkjc_model_blend_live.py`、`hkjc_model_blend_forward.py` |
| `hkjc_daily_auto/tests/` | `test_tabicl_paper.py`、`test_model_blend_live.py`、`test_hkjc_model_blend_forward.py` |
| `hkjc_race_extractor/scripts/` | `hkjc_pit_sections_build.py` |
| `hkjc_reflector/` | `scripts/hkjc_history_replay_build.py`、`scripts/hkjc_history_replay_pit.py`、`scripts/hkjc_history_replay_profile.py`、`tests/test_history_replay_profile.py` |
| `hkjc_wong_choi_auto/scripts/` | `hkjc_auto_orchestrator.py`、`hkjc_racing_engine/market_history.py` |
| `.agents/skills/shared_wong_choi/` | `learning_racing_time.py` |
| `docs/experiments/patches/hkjc_tabicl_clean_20261229/` | `rebuild.py`、`replay.py`、`assemble.py`、`study.py`、`diagnostics.py`、`verify_release.py`、`test_clean.py`、`make_jobs.py`、`replay_worker.py`、`check_jobs.py`、`collect.py`、`test_replay_jobs.py`、`check_engine.py`、`pack_f2.py`、`run_f2.py` |
| `.agents/scripts/` | `colab_queue.py`、`tests/test_colab_queue.py`（D27 欄名守門） |
| `docs/experiments/` | 本記錄 `EXP-20261229-08-hkjc-tabicl-clean.md` |

最後一次合併執行相關 pytest，109 passed、1 skipped（47.63 秒）。跳過嗰項要一份 `HKJC_TABICL_TESTDATA` 嘅 2026-12-23 實卡測試副本，同埋配套 train fixture。覆蓋正常出賽、退出同未完成、平頭、缺欄、互相矛盾嘅身份／賠率／日期、同日及跨日邊界、過期引擎、重跑同跨版本收據、半份回放拒收、三折遮標籤、對照判官。模擬分類器只驗訓練切割及配方，研究數字只用有來源嘅預測。另已行 `./檢查.sh --quick` 及 `git diff --check`。

```sh
PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 python3 -m pytest -q \
  docs/experiments/patches/hkjc_tabicl_clean_20261229/test_clean.py \
  .agents/skills/hkjc_racing/hkjc_daily_auto/tests/{test_hkjc_model_blend_forward,test_model_blend_live,test_tabicl_paper,test_tabicl_features,test_tabicl_freeze_cloud}.py \
  .agents/skills/hkjc_racing/hkjc_reflector/tests/test_history_replay_profile.py \
  .agents/skills/hkjc_racing/hkjc_wong_choi_auto/tests/{test_market_history,test_model_blend,test_pit_sections,test_run_style}.py \
  .agents/skills/shared_wong_choi/tests/test_learning_racing_time.py
```

重驗樣本按引擎指紋存於 `smoke/<指紋>/`，診斷寫入 `sample-diff-<指紋>/`；部署對照亦按 patch 同兩邊指紋存檔，舊證據保留。

### WXNR 賽前證據限制（結果未出前決定）

2021-10-20 跑馬地 R3 同 2022-02-12 沙田 R5 嘅 WXNR 未有賽前退出時間證據，兩場由所有新舊研究臂嘅訓練及評估一齊剔走；其他 dev 場如發現官方 WXNR 但排位無退出標記，重建即報錯。既有數字並未按此剔場重算。原凍結 F2 預測嘅訓練 context 包含該兩場，study 會拒收；必須以剔場後 context 重訓 baseline，唔可以只刪預測行。
