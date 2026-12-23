# HKJC mutation probe（實驗，不改正式評分）

`mutate.py` 用 AST 節點定位、token 改原文；seed 20261222、每檔最多 40。ID 包含相對路徑、位置、類型、原文和改後內容；來源 SHA 不符拒絕套用。`date_compare` 係比較式含 `date` 名稱嘅啟發式，未必涵蓋所有日期比較。無法安全定位或 parse 嘅候選會跳過。等價與否須人手判斷，`return_60` 對非評分回傳亦可能係不合理變異。

呼叫鏈核實：`engine_core.py` 引入 `scoring`、`_leaves`；`past_runs.py` 引入 `starts`；`draw_style.py` 引入 `run_style` 並更新分數；`market_history.py`、`performance_figure.py` 本身有分數更新邏輯。其他評分模組亦存在，七個目標不是全引擎。

`run_mutants.py` 預設先在乾淨複本跑 HKJC Wong Choi 整個 tests 目錄及 HKJC golden；基準非綠即停。之後每個變異獨立複本、禁 bytecode、移除 cache，預設 worker 數為 CPU 數、每個 180 秒；每個結果原子寫 JSON。總時限含基準及執行階段（生成候選與複製檔案不保證準時中斷）。以相同目錄、相同源碼和參數重跑可續跑；更改來源、測試、命令或 timeout 要換輸出目錄。錯誤、逾時、未完成不計入捕捉率。複本及輸出目錄須位於源碼目錄以外；使用已審核的 code-only 封包作 root，勿直接使用包含資料的工作目錄。

## 本機記錄（2026-12-22）

`local_evidence/` 是本機三個變異及基準（產生於 runner 最後加入來源樹摘要之前）；六個相關測試檔加 HKJC golden，基準 29 passed、golden 120/120。scoring.py 3 個中 1 個被捉、2 個存活，不代表整個引擎；非真實賽果日期窗。抽樣是每檔 seed 後先排序，`--max-mutants 3` 只選到 scoring.py。原始 build 把 `hkjc_draw_style.json` 因日期檢查剔除，導致基準 7 failed / 29；本機只把該凍結資源複製進封包解壓複本後才完成 3 個測試。不得因此假定可把該檔上傳。

## Colab（尚未執行）

build 會從已提交 SHA 打包並排除 `docs/experiments`；工具另外以 `--input` 提供。原 build 封包缺 HKJC 凍結資源，默認全套基準亦可能有其他缺檔／依賴，預期會先停；必須先由總指揮核准一個符合資料上傳規矩的解法，不能關閉日期檢查或自行補傳資料。以下是核准後供檢視的命令，必須使用經核准封包：

```bash
P=docs/experiments/patches/mutation_probe
B="$PWD/.mutation-colab"
mkdir -p "$B"
PYTHONDONTWRITEBYTECODE=1 python3 /private/tmp/wc-colab-tests/.agents/scripts/colab_tests.py build --commit 3e3c025e55fc4957055568f9b5a328098888cc40 --output "$B"
PYTHONDONTWRITEBYTECODE=1 python3 /private/tmp/wc-colab-tests/.agents/scripts/colab_tests.py preflight "$B"
python3 /private/tmp/wc-colab-tests/.agents/scripts/colab_job.py run --script "$P/colab_entry.py" --input "$P/mutate.py" --input "$P/run_mutants.py" --input "$B/code.tar.gz" --input "$B/requirements.lock.txt" --output "/content/mutation-results.tar.gz:$B/mutation-results.tar.gz" --gpu none --timeout 6600 --allow-unscanned --title 'HKJC mutation probe' --dry-run
# 檢查後才移除 --dry-run；結果解壓後用 report.py <結果目錄>。
```

Colab 入口可另加 `--input mutation-config.json`，內容例如 `{"total_seconds":5400,"workers":2}`；不指定 workers 則用 CPU 數。續跑時上傳上次結果包為 `resume.tar.gz`，並保持封包、測試與設定一致。`runner-exit.txt`／`baseline.json` 要先檢查。結果逐個寫在遠端磁碟，唯有工作正常結束才下載打包結果，雲端突然中斷可能丟失尚未下載成果。

估時：遠端全套尚未量度；最多 280 個、每個限 180 秒，理論上界約 `280×180/worker` 秒另加基準、打包及安裝；實際受複製 I/O、worker 數及 5400 秒總限影響。本機小套件基準 3.27 秒、三個變異分別 2.72–2.82 秒，不能用作遠端全套估時。
