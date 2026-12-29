# EXP-20261220-303：HKJC Benter 17 leaf 功效預檢受阻

> 2026-12-20 總指揮更正：不再要求 nice；以下首次受阻紀錄保留，重跑結果及停止決定見文末。

- **日期／平台**：2026-12-20／HKJC；研究用途，未改評分引擎或第二階段。
- **假設**：維度內 leaf 互相抵銷；沿 EXP-20261216-13 預登記探索臂，以訓練窗去常數及完全重複欄、ridge 基準、固定 offset、內層時間切分擇正則化。EXP-20261220-122 發現部分欄位完全相同。
- **資料**：指定 2020-09-01 至 2024-07-31 dev 回放，原紀錄 3,323 場、40,036 匹；檔案 SHA256 核對為 `2d67a33460f99a9ea4672b59df10e33bc57debf7e887a5483eb68c9952638cdc`。未讀 holdout；舊回放與 live 賽績線不同，不能當作已證明賽前來源。
- **預檢**：目標以 25% 覆蓋、1／2／3pp、各五種子量功效；1pp 啟動時 `nice -n 10` 回報 `setpriority: Operation not permitted`，即時中止，未完成任何五種子輸出；2／3pp 未跑。無法計算 PASS 率，亦未做連續訊號模擬。
- **資源**：外置碟確認已掛載；`df -h /System/Volumes/Data` 顯示 20 GiB 可用。禁止多進程；設定單執行緒。因無法確認以指定低優先級運行而停止。
- **結果**：未建立或測試候選，故市場尺 A／B、`paired.gap_change`／95% CI、v5.2 排名尺及頭二 PL 護欄全部未量度。全期標準化、去共線偷看後季、回放時間證據仍待檢查；第二階段只可輸出合併勝率，不得回流評分引擎。
- **決定**：NEEDS MORE；功效未知，不是功效不達標，亦不能推論 KEEP 或 REJECT。先在容許 `nice -n 10` 嘅環境重跑預檢；任何效應假設五種子 PASS 率低於 50% 時按指令停。未跑測試或 quick 檢查；只有文件改動，quick 腳本會清理共享 bytecode cache。

## 重跑功效預檢

先確保外置碟掛載及內置碟可用空間至少 10GB，設定外置 scratch 為 `TMPDIR`、`PYTHONDONTWRITEBYTECODE=1`、`OPENBLAS_NUM_THREADS=1`、`OMP_NUM_THREADS=1`；以下逐項執行並確認 nice 生效，不可平行：

```bash
nice -n 10 python3 .agents/skills/shared_racing/scripts/power_precheck.py --platform hkjc '/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/hkjc-1213-fix-20261216/colab/results/base.jsonl' --gap-pp 1 --coverage 0.25 --seeds 5 --window dev
```

預檢容許後按相同命令分別以 `--gap-pp 2`、`--gap-pp 3` 執行；任何一次低於 50% 即停。

## 更正後重跑：1pp 不達停止線

按總指揮更正，以正常優先級、單一執行緒重跑；內置碟可用 21 GiB，外置碟已掛載，暫存及輸出寫入 `/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/hkjc-benter-leaf-303/`。用上述命令去掉 `nice -n 10`，設定 `TMPDIR` 指向該資料夾、`PYTHONDONTWRITEBYTECODE=1`、`OPENBLAS_NUM_THREADS=1`、`OMP_NUM_THREADS=1`、`VECLIB_MAXIMUM_THREADS=1`、`MKL_NUM_THREADS=1`。

1pp、25% 覆蓋：五個種子依次 REJECT、PASS、REJECT、PASS、REJECT，即 **2/5 = 40%**，低於 50% 停止線。逐種子每匹 Δlog-loss（95% CI）依次 −0.00010 [−0.00022,+0.00002]、−0.00011 [−0.00021,−0.00001]、−0.00006 [−0.00016,+0.00004]、−0.00011 [−0.00021,−0.00001]、+0.00002 [−0.00009,+0.00011]。完整輸出 `power-1pp.json`。這是理想二元訊號模擬，不是 17 leaf 候選表現。

依指令即停：2／3pp、連續訊號、候選擬合和評估全部未做；因此市場尺 A／B、配對 gap_change／95% CI、排名尺及頭二 PL 均未量度，不能判候選好壞。舊回放賽前來源未證實，去共線及標準化亦未實作審核。**決定：NEEDS MORE（1pp 功效不足；非候選 REJECT）**；後續是否修改研究設計交總指揮判斷，不能繞過停止線。未讀 holdout，未改正式評分。

驗證：`./檢查.sh --quick` 通過（ruff、兩地 golden、模型說明、數據合約）；quick 按設計跳過單元測試。沒有跑完整檢查或 pytest；沒有候選程式可測。
