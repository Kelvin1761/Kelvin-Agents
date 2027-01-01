# EXP-20270102-04　網球 A 分巡迴賽／級別訓練（dev 預先登記）

2027-01-02，基準 ada5cf2c3055ac09bd55e6581df32e752c8bbb43。先查 experiment_search、實驗標題及分組訓練程式。EXP-20261226-11 同 EXP-20261227-02 有分組報告；後者測 A、S 對舊模型。未見以下三臂。登記前已見舊比較同元資料覆蓋，未擬合候選。

|資料入口|有效條件|保存／再用，包括重跑|
|---|---|---|
|原 A 單 a.json 指向三份 tennis2 dev CSV|原 manifest 三個 SHA、唯一場次、ISO 開始日、ATP/WTA、原標籤及有限數字；欄空值照 A 原規則|建表只投影身分、日期、tour、tier、surface、y 同 A 需要嘅原始 z 欄。守門照原 DOMAIN_COLUMNS，唔傳價。|
|原 A 訓練器同 manifest|原始方向、28 欄、固定 600 棵、鏡像訓練／反對稱 logit、同一組 LightGBM 4.6.0 參數同 seed|單檔包含共用函數；按原表順序重訓。手動同隊列共用同一入口。|
|舊 A 按日 dev 結果|manifest 指紋、計分日、場數、每日日損失總和核對至 1e-6|本機封印計分名冊指紋同舊 A 按日總和；判官只用逐場輸出計新統計。|
|refreeze 歷史重建|require_historical_availability 仍然拒絕新表；唔用嚟補 2026 或 ITF|只用原 A 全部封印語料。重試逐摺核輸入／程式指紋、名冊同完整預測；新機冇 checkpoint 就重算。|

## 資料、假設同時間

訓練及評估母體係 EXP-20261227-02 本身嘅全 dev 封印表，2021-07-05 至 2025-12-17；上傳硬截止 2026-11-30。前 40% 開始日只熱身，302 個計分日沿用原 daily_folds。每摺訓練開始日 ≤ 計分日減 14 個曆日，當日所有場合併計分。全臂共用原 A 600 棵同所有可用訓練年，唔重新揀樹數。只比較未收縮勝率。唔用正式已經食過評估日嘅凍結模型回算。

1. Tour：訓練同預測依 ATP／WTA 分開，各自一棵樹組。
2. Tier：按正式 tier_of 嘅分類分開「主巡迴」「Challenger／ITF」。UNKNOWN 冇足夠證據分類，預測沿用同摺 A，唔撥入其中一池。任何已知組喺訓練段冇場次而要計分亦沿用 A，報回退數。
3. Joint：全場一個模型。四個原始發球差值 first、second、return、ace 乘 (1 + x_hv)，將 Challenger × 發球交互留喺原欄，保留原缺值同正反號。訓練時已知主、低兩組權重各取 sqrt(已知總場數 / 該組場數)，再按訓練場數歸一至已知場合計平均權重 1；UNKNOWN 權重 1。正反兩行用同一權重。相同 28 輸入，唔加獨立資料欄。此臂只判整套組合，未能歸因到交互或權重其中一項。

低級別現有場次全部係 Challenger。ITF 計分 0 場亦要列出。UNKNOWN 保留，唔由賽果、特徵缺值或者女單身份推斷級別。ATP_*／WTA_* 有性別標示而同 tour 衝突就拒絕。場地缺值沿用 A 嘅 hard 指標。資料係重建語料，14 日只控制訓練標籤邊界；無法證明當年每個欄嘅入庫時間。新臂結果只適用於呢批 dev。

## 指標、分段同判決

逐場配對 Δ = 候選 log-loss − A log-loss，負值好。依原 A summary 按開始日聚類，按場加權、有限日數修正、雙側常態 95% CI。四段依計分日序號四分位切。三臂同 A 比，一側改善 p 做 Holm（三項，5%）。同一臂要總體 CI 上界 < 0、Holm p < .05、至少三段負、而且任何主要組都冇顯著變差，先判「值得再驗」。總體或任何主要組 Δ 下界 > 0 就判「REJECT（明顯變差）」。其他判「樣本分唔到」。零差退化區間 [0,0]，改善 p=.5。

分組包括 ATP、WTA、兩邊已知主巡迴分列、低級別、每個原始 tier（包括 UNKNOWN）、ITF；報場數、日數、各臂 log-loss、校準斜率、對 A 配對 Δ 同區間。主要組＝有至少 200 場兼 20 個開始日嘅上述各組；事前固定，壞方向用逐組雙側 95% CI 保守攔截，唔用校正放寬。校準斜率係以 logit 為解釋變數、有截距嘅二元 logistic MLE；樣本單一結果、常數 logit 或完全／準完全分離報 NA。斜率做診斷，風險閘以主指標 log-loss 判。每臂分開報；總結有過關就列過關臂，冇過關但有明顯變差就列變差臂，其餘分唔到。唔自動揀模型或用 holdout。

## 事前功效規則

舊 A−M 95% CI [−.00167,+.00005]，以半寬 / 1.96 作按日整體 SE。只用原表日、tour、tier 計實際日 × 組場數；日內相關設 .05，逐日共同常態誤差加每組獨立場次噪音，縮放到上述歷史 SE。理想訊號預設每個已知級別 −.002（約舊 A 對正式公式收益四分之一），UNKNOWN 零改善但保留噪音；另報 −.001 靈敏度。固定種子 20270102，2,000 次，用 Holm 最嚴 .05/3、四段同所有主要組變差閘計單臂 PASS 率。呢個係設計假設，唔係新臂預計收益。理想 PASS <50% 即停，唔建 Colab 包。功效只讀協變量及已發表誤差，唔讀新臂預測。

## 計算安排

原 A 在 Colab CPU 302 次重訓約 1,917 秒；三臂多兩對分組訓練同一次合併訓練。估 2–3.5 小時，timeout 14,000 秒，CPU 0.08 CU／小時，預留 0.33 CU。每摺原子寫 checkpoint，完成先合併逐場預測同 metrics。獨立判官唔重訓，唔用遠端 metrics 做判決。入隊、封存判官及結果解讀由總指揮負責。

## 功效結果及本機驗證（未跑 Colab）

- 原表 54,997 場，計分 34,398 場，由 2023-04-10 至 2025-12-17，共 302 個開始日。計分組有 Challenger 16,336、級別不明 10,409、大滿貫 3,725、ATP 1000／500／250 分別 2,507／384／907、ATP／WTA 年終賽分別 70／60、ITF 0。
- 歷史 SE 0.00043878；理想 −0.002 每場有 1,680/2,000 次過關（84.0%），−0.001 有 627/2,000 次（31.35%）。可以開實驗，但細收益難以驗出。未知級別唔歸入主巡迴，ITF 留白，尤其唔可以由 Challenger 外推 ITF。
- 22 個相關 pytest 通過。1,600 場合成訓練煙試用 8 棵樹，改禁窗及計分日結果後四臂當日預測一致，三個候選都有改動預測。每摺 checkpoint 可續跑，篡改會被拒。判官驗咗三種判決、Holm、四段同主要組護欄。另用正式 600 棵參數喺不同工作目錄呼叫封裝 train.py，1,600 場合成資料輸出 960 場同兩份結果檔，14.05 秒；首摺 A 對原訓練器最大 logit 差 0。以 34,398 條合成預測行經封裝判官，本機 1.14 秒。
- 三份真 dev 原表各取首 16 場，原訓練器、包內訓練器同正式 features 合共 48 × 28 個數值逐欄一致（包括缺值）。正式 600 棵 × 302 摺逐日 A 對數要等 Colab 輸出。舊 archive 的 a.py 全檔與 manifest 版本有一處差異，位於另一個維度分析函數；打包用 repo 重建、核對 manifest SHA 嘅正式版本，並核對兩份抽出嚟嘅 A 函數逐字相同。
- 各自用不同 Python hash seed 重建一次，包內 7 個檔連 manifest 一致。隊列 validate_job、程式敏感字串掃描通過，3 個 CSV 只含 26 個准許欄（6 個元資料／結果欄＋20 個原始 A 欄）。兩個輸出名已經煙試實際寫出。quick 通過；另有 AU 資料合約 stale-baseline 警告。

## 總指揮入隊

外置碟根目錄 `/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/tennis-tier-20270102/`。功效明細喺 `power.json`。草稿 `package/job.json`，逐檔絕對路徑、SHA-256、大小、時間同 CU 喺 `package/manifest.json`，manifest SHA-256 係 `ce2fec09ef58148d9b77eb72f1b57aff4bcff8d9a06f436554bafac962d3a130`。只傳三份 CSV 同 `train.py`。判官、封印同 manifest 留本機。

重建用 `python3 docs/experiments/patches/tennis_tier_20270102/build.py`。以下兩步由總指揮喺 repo 根目錄執行。先封存判官同名冊，兩次用同一個單號。

```bash
pkg='/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/tennis-tier-20270102/package'
python3 .agents/scripts/colab_followup.py register --id tennis-tier-20270102 \
  --judge "$pkg/judge.py" --dep "$pkg/judge-seal.json" \
  --arg "$pkg/judge-seal.json" --arg '{result}/predictions.csv'
python3 .agents/scripts/colab_queue.py add --id tennis-tier-20270102 \
  --job-json "$pkg/job.json" --title '網球 A 分巡迴賽／級別訓練' --est-cu 0.33
```

結果檔係 `predictions.csv`（逐場、四臂原始方向 logit）同 `metrics.json`（逐組同每日後備數）。判官只取前者配本機封印。未入隊、未登記判官，現階段冇候選勝負。
