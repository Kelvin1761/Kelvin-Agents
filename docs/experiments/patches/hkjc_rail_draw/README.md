# HKJC 欄位／檔位研究：dev-only 探索

**Baseline：回放 v3 `ds_SD`**，包含逐季 as-of SD、as-of 跑法格及 as-of 逐檔格；不再加任何 draw-style shift。2020/21 是校準暖身，2021/22 起作 OOS 評估。這是指定歷史 baseline，並非現行引擎：v3 之後的改動未包括，例如 EXP-20261214-04 外隊馬香港標準及 formline 過渡期修正（`b3772b00`）；與檔位的關係未量化。其他上游特徵是否完全 as-of、賽果來源是否等同賽前公布配置，仍待核實。結果只供探索，不能判 KEEP／REJECT 或上線。

**2026-12-16 執行狀態：未完成。** 外置碟已掛載，按 `job.sh` 提交；沙盒不容許寫 Colab CLI 的 `~/.config/colab-cli/colab.log`，亦不容許寫 `WongChoiControl/colab_jobs.jsonl`，任務退出，沒有研究結果或可核實的 CU 用量。`colab_job.py` 的記帳錯誤遮蓋其內部工作錯誤；獨立執行 Colab CLI 時確認 log 權限錯誤。沒有轉用本機大計算。請總指揮在有正常權限的環境重跑。

`draw_vs_tier` 是逐檔殘差與同 venue／surface／rail、三級檔位段殘差分別收縮後相減的疊加診斷，並非直接移除既有三級分或逐檔組件的因果比較。沙田草地 1000 米先驗段為 1–4／5–7／8+，其他為 1–4／5–8／9+。

## 與舊實驗的分別

- EXP-20261007-01：現行 PIT rail × 距離 × 三級檔位修正已上線；這裏按逐檔、跑法與模型殘差診斷，不是重做原回退比較。
- EXP-20261010-14：原日偏差 ledger 未判；這裏用上一／四個賽日或當季之前的資料預測翌後賽日，不用當日較早場。
- EXP-20261014-11：官方三季逐檔率直接取代或混合現行分已 REJECT；這裏是收縮後殘差疊加，不是官方率替代。
- EXP-20261110-04：E3 檔位 × 前速前瞻不確認；這裏用 `run_style.py` 四類及欄位的交叉格，不重做 E3。
- EXP-20261126-23：既有 rail × 三級檔位殘差沒穩定訊號；這裏增加逐檔、跑法、逐季及跨日偏差。
- EXP-20260927-04：連續 rail shadow only，預測今仗跑法移除；這裏用以往慣性跑法而非今仗預測。
- EXP-20261105-04：前置習慣加分 REJECT，當晚開關 forward；這裏只看之前賽日，不用同晚賽果。
- EXP-20261115-18／19、EXP-20261116-01：逐檔曲線及 SD 已研究，SD 現已上線；此處需要基線已包含 SD 才能量其邊際價值，指定 `ds_SD` baseline 已包含逐季 as-of SD。

## 資料、方法、限制

`pack.py` 讀已按賽日分檔的官方賽果資料；跑法嚴格用 `run_style.py`，最多之前六仗、至少兩仗，同日跑完才更新；馬號連結回放結果。2019/20 只用作跑法歷史，沒有放進 pack。回放順序檢查後在 2024-07-31 截止，後續資料不解碼；沒有複製其後的數據。欄位缺值為 unknown，全天候單列 AWT。檔位／跑道以結果資料重建，最終出賽匹數用作場內縮放，屬接近開跑時的資訊；無法假設更早的排位階段已知所有退出。PU、UR、FE、DNF、TNP、DISQ 作非上名，WX／WV 作非出賽；其他未知結果會中止。已知退出在排名前移除。

本次 dev pack：2020-09-06 至 2024-07-14，3,323 場、40,036 匹次、2,379,773 bytes；草地欄位 36,178／36,178（100%），AWT 3,858；檔位 40,034／40,036（99.995%），已知跑法 36,331／40,036（90.74%），賽果馬號配對 100%。

分析：以此前季 raw 中心化及場數校準勝／頭三機率；首季是校準暖身，2021/22 開始有 OOS 概率，收縮交叉格和曲線由 2022/23 開始有前季 OOS 殘差。先驗強度用以前季資料估計；細格向 venue × surface × rail × 短／長距離父格收縮。曲線在同 venue × surface × rail 內以 `(draw−1)/(field−1)` 作三角核平滑；未知檔位不中途插值。三個滾動窗按之前全部 HKJC 賽日計，篩出相同 venue × surface × rail × 檔位段，縮小到零；本日所有場次均在更新歷史前評估。每個候選概率加減最多 2.5pp，為固定探索設定，未聲稱最優；交叉格、曲線、逐檔對三級及三個偏差窗共六個 arm。勝／位 log-loss 按馬匹平均；頭二有中按場計，排列按校準位置概率。每項作賽日 cluster bootstrap，BH 同時包括整體及各馬場的六個 arm 各三個指標，另加三個相關檢驗；相關係數是逐匹殘差與先前偏差的關聯，CI 重抽整日。機率是逐匹二元校準，非場內加總為一的完整贏馬機率模型；bootstrap 是探索性近似，沒有重估基線，不能當獨立確認。單季 dry-run 的數字是測試產物，不作結論。

## 操作

重建 pack（本機、只讀指定歷史日期）：

```bash
python3 docs/experiments/patches/hkjc_rail_draw/pack.py
```

執行完整 Colab CPU job（正式 bootstrap 1,000 次）：

```bash
docs/experiments/patches/hkjc_rail_draw/job.sh
```

`colab_job.py` 用 `--holdout-after 2024-07-31` 掃描，只上傳 dev pack，輸出到外置碟 `scratch/hkjc-rail-draw-results/v2/{results.json,cells.csv}`。兩個馬場分開列出各 arm 指標；CI 按賽日 bootstrap，BH q 使用整體、各場地及相關檢驗合併的家族。實際 CU 用量須從 job 前後餘額量度。

測試：`python3 -m pytest -q -p no:cacheprovider docs/experiments/patches/hkjc_rail_draw/test_research.py`；`./檢查.sh --quick`。完整四季結果、基線其他上游時間界線、欄位公布時點和正式模型門檻均未驗證。
