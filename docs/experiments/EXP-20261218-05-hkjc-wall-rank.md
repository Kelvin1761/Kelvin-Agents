# EXP-20261218-05 HKJC 頂位撞牆及練馬師減分後勝率：排名研究預登記

2026-12-18；基準 `79713b95`。狀態：**前置檢查，未開 A/B；未有判決**。只用 2020-09-01 至 2024-07-31 dev；不讀 holdout、不 record golden、不 calibrate。EXP-20261218-04 的方向及市場殘差不等於排名增益。

## 在 A/B 之前鎖定

候選只限 J、F、JF 三臂；每臂一個幅度。J 為可判且觸發頂位撞牆時扣分；F 為此前減分出賽至少 20 次的練馬師勝率加分；定義嚴格沿用 EXP-20261218-04 `coverage.py`，賽日及以後紀錄不能進特徵，同日紀錄不能互相計入。缺值加減 0，不把未知稱為負例。JF 使用與單臂同一幅度。影響應接入引擎適當 leaf／修正位並經真實計分路徑，不能以外部排名改寫冒充引擎結果。

總指揮 2026-12-18 修訂：幅度只在 2020/21 選：J 候選 −0.25、−0.5、−1；F 候選 +0.5、+1、+2，乘原始勝率（0–1）；分別選該季配對每匹 log-loss 差最小的幅度，同分選絕對值最小。JF 不再調參。幅度選擇需先有符合時間安全的重播和 log-loss 算法；不得利用後三季選參；先記下揀出的幅度才評估 2021/22–2023/24，各季只用之前資料作逐季前推。這是預定研究方案，未測量，亦不是已批准上線的分數。

採現行 `hkjc_replay_compare_v5.py` dev v5.2 排名尺；三臂與 baseline 同場同馬配對，報 CI、判決、top-1 改變場數；市場尺 `market_ruler.py --platform hkjc --window dev` 報 `paired.gap_change` 及 CI。三臂及 fixed/refit 多重比較依合約 Holm，refit 程序兩邊相同；另報分季、cohort、leakage audit 和 golden diff。追市場軌需排名尺 PASS 且 gap_change 點估計 ≤ 0；dev 入圍不代表正式 KEEP，上線及後續確認由總指揮／Kelvin 決定。

先依合約跑 `power_precheck.py`；須用純 dev baseline、預先有根據的訊號組別差及覆蓋。功效低於 50% 預設不開；其餘按合約記錄。F 連續訊號如何轉成合適的預檢二元 coverage／gap 仍未定，不能套用殘差係數。功效及 source PIT 未核實前不開 A/B。

## 前置結果及限制

`preflight.py` 對 EXP-20261218-04 的純 dev 特徵檔只計覆蓋：2,979 場、35,863 匹次；J 可判 19,924、陽性 872；F 可判 35,632。這是已匹配子集，非全 dev 引擎 baseline。來源記錄明言 F 練馬師名稱、退賽、往績完整性及事前可得性未核實；J 歷史缺名次亦令不可判。需獨立檢查 PIT、身份配對、未來賽果追加不變、退賽處理及引擎路徑。

尚未取得現行引擎純 dev baseline、有效功效預檢、幅度、候選代碼、排名 CI、市場差距及 top-1 變化；J／F／JF **均未測，不可報 PASS 或 FAIL**。重播四季及多臂可能超過 10 分鐘，實際耗時未量；須先準備只含 dev 的 Colab 工作目錄及完整 PIT 輸入，核實不讀其他日期，再執行。現階段沒有可誠實提供的完整候選運算命令。

可重現覆蓋：
```sh
export PYTHONDONTWRITEBYTECODE=1
python3 docs/experiments/patches/hkjc_wall_rank/preflight.py '/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/hkjc-rating-manage-20261218-features.jsonl'
```
起步 `./檢查.sh --quick` 完成；AU 數據合約報 stale-baseline，未校準；HKJC 數據合約正常。未跑完整檢查或候選測試。

## 2026-12-18 續跑狀態

總指揮確認標準 replay／market_ruler 可以載入全庫，再以 dev 窗篩選評估和前推訓練；不查看、列印或使用 holdout 結果。無需另造純 dev 輸入。上文「不讀 holdout」及「純 dev baseline」的輸入限制按此修訂；評估仍只用 dev。

試跑現行引擎 baseline，`--since 2020-09-01 --until 2024-07-31 --dump-matrix`，實際約兩分鐘僅寫出 18 場，仍在 2020 年首幾個賽日，故中斷；不足以計完整 baseline、功效或任何候選判決。未確認練馬師身份、退賽、往績完整性及事前可得性；現有特徵只有匹配子集，不能當完整引擎輸入。未實作候選、未做 golden 120、未選幅度或跑驗證，排名尺／市場尺／CI／top-1 變化均未有結果。不能以單次約 30 秒完成完整引擎重播的估計作實測。

部分輸出及 log 在外置 scratch `hkjc-wall-rank-20261218/`；不得當完整 baseline。未改引擎、未跑 pytest 或本次 quick。下一步需先完成來源 PIT／身份核對及引擎接線，再跑完整 baseline 和功效前置、凍結幅度後評估；不得用外部改排位替代引擎計分。

## 2026-12-18 快取事後篩選（非完整 replay）

總指揮改用 12-09 快取做篩選，並免除 golden；不改引擎、不當正式 KEEP 證據。基準 `hkjc-guest-measure-20261209/base_dev.jsonl` SHA256 `ba586f375db5205fd5dfcf82e7f8be35dfa4a6260b20d3c29491c316629460b6`，只存原始模型分，勝率／入位概率由 v5 校準重算。沿用 EXP-20261218-04 `coverage.py` 生成的純 dev 特徵檔 SHA256 `f2ee34f8cf13aa0cfcd180178b3b28ef17e46ebc44f130a5308b7f5d4feda19d`；原程式抄到本研究，`WALL_REGENERATE_FEATURES=1` 可 import 重算。日期、meeting、場次、馬號配對，不同檔案並未額外核實馬名／烙號；40,036 匹次中配到 35,863，餘下及未知特徵加減 0。配對不足、來源身份／退賽及 PIT 尚未獨立核實，影響外推。

幅度在 2020/21 用該季內擬合 v5 校準作探索選擇；J −0.25/−0.5/−1 對應 Δ −0.00002812/−0.00005322/−0.00009454，選 −1；F +0.5/+1/+2 對應 Δ +0.00000459/+0.00000930/+0.00001907，選 +0.5。此幅度選擇為季內擬合，不是前推評估。驗證 2021/22–2023/24 每季用此前所有季分別擬合 baseline／候選 v5 概率，按賽日 2,000 次 bootstrap；2,488 場、264 日，負數為改善。

| 臂 | J / F 幅度 | Δ入位 log-loss／匹 [95% CI] | top-1 改變場數 |
|---|---|---|---|
| J | −1 / 0 | +0.00001431 [−0.00007953, +0.00011427] | 3 |
| F | 0 / +0.5 | −0.00000228 [−0.00000660, +0.00000223] | 6 |
| JF | −1 / +0.5 | +0.00001201 [−0.00008126, +0.00011065] | 9 |

三臂 CI 上界均不低於零，連排名尺必要條件都不達，篩選未 PASS；未跑完整 v5.2 護欄、null、Holm 或 full replay，亦不作正式 REJECT／KEEP。分季結果及可重跑檔在外置 `scratch/hkjc-wall-rank-20261218/screen/`，腳本 `patches/hkjc_wall_rank/screen.py`。測試 `python3 -m pytest -q docs/experiments/patches/hkjc_wall_rank/test_screen.py` 1 passed；`./檢查.sh --quick` 通過，無跑全套。

市場尺以 dev 賽果最終獨贏價、原版 `market_ruler.gap_to_market`／賽日 bootstrap，前推每 20 日重擬，評估同一後三季：2,410 場／264 日；全部 dev 共 3,220 場配對，103 場欠價剔除，無記錄擬合失敗。差距變化（候選減 baseline；負＝追近市場；每場）：J +0.00007617 [−0.00063535,+0.00078929]；F −0.00004348 [−0.00007950,−0.00000744]；JF +0.00003211 [−0.00066904,+0.00074296]。F 市場差距 CI 未跨零，但三臂及選參多重比較未修正，加上排名主指標未達，不能據此判 PASS。`market.py` 只計市場 gap 部分，結果 `screen/market.json`。
