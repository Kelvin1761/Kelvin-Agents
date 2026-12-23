---
name: model-regression-gate
description: 'Enforce measured evidence before any Wong Choi model change is kept. Use this skill whenever scoring, ranking, feature weighting, dimension gains, calibration, ML weights or prediction logic change, or when the user asks to "improve the model", optimise, tune weights, add a signal, or make predictions more accurate — in au_racing_engine, hkjc_racing_engine, tennis_wc pricing, or the NBA engine. Establishes a baseline first, compares candidate against baseline on the same corpus and window, and returns KEEP / REJECT / NEEDS MORE TESTING.'
---

# model-regression-gate

呢個 repo 已經有一把尺同一堆 harness。呢個 skill **唔係** 新砌一套評估，而係
強制你行返現有嘅路，唔准另開一個「睇落好啲」嘅量度方式。

## 第一件事：定住把尺

**唯一真源係 [`docs/model-evaluation-contract.md`](../../../docs/model-evaluation-contract.md)**
—— 開工之前讀佢最頂嘅 m3，再讀自己平台嗰把尺。下面係摘要，同合約有出入就以合約為準。
合約入面「v1 歷史記錄」嘅舊尺（頭 5 位 AUC）**唔再係主裁判**，只可以做輔助數字。

**AU／HKJC 要 KEEP，過其中一條路（合約 m3）**：
- **追市場軌**：排名尺 PASS，而且 `market_ruler.py` 嘅 `paired.gap_change` 點估計 ≤ 0。
- **贏市場軌**：下面三樣都要，排名尺唔使整體 PASS：
  1. AU：`--price sp` 市場尺 B PASS，而且 `--price bsp` 獨贏 ΔΔ 點估計 ≥ 0。
     HKJC：`--window dev` 市場尺 B PASS，而且 holdout 獨贏 ΔΔ 點估計 ≥ 0。
  2. 排名 Δlog-loss 95% CI 下界 ≤ 0（即係冇顯著變差）。
  3. 排名尺護欄照過。

  真錢落注只准用呢條軌嘅版本，另外要過嗰個落注規則自己嘅 ROI forward。
  （`market_ruler.py` 每次只判一個價／一個窗，單次 PASS 未算完成。）

**腳本印 PASS 之後仲要**：同一候選家族做 Holm（AU、HKJC 都要，判決器唔會自動校正）。
AU 可用 `p_dlogloss_ge0_boot`；HKJC 判決器冇直接輸出所需 p 值，要另行計算，唔准用場內洗牌 null 比例代替。
HKJC holdout 每個候選家族只睇一次，睇之前登記入 `docs/experiments/holdout-ledger-hkjc-replay.md`。

| 平台 | 排名尺 | 語料 |
|---|---|---|
| AU | `au_logloss_ruler.py`（v2） | 2026-08-05 起乾淨賽前語料；頭 20 個賽日只訓練唔計分 |
| HKJC | `hkjc_replay_compare_v5.py`（v5.2） | 歷史回放：dev 四季主判（預設上 Colab），過咗先開 holdout 單次確認 |

兩把尺嘅主指標都係**入頭三 log-loss**：Δ 95% CI 上界 < 0，加護欄，同埋好過至少 95% 場內洗牌 null。
護欄：場內 AUC Δ 95% CI 下界 > −0.0015，而且 Gold、Good 點估計 > −1.0pp。
HKJC 另加爭勝馬頭二 PL 損失：Δ 95% CI 下界 > 0（顯著變差）即 REJECT。

細 forward 樣本唔准推翻 HKJC 四季歷史判決；CI 跨零 = 未分到，維持現狀。
NBA 用 `docs/experiments/patches/nba_rebuild/evaluate.py`。tennis 改定價 code 先過
`docs/experiments/patches/tennis_rebuild/replay.py`，回測**一定要** `MIN(id)` 取賠率快照（詳見 leakage-audit）。

## 流程（次序唔可以調）

0. **先搜舊實驗，再跑功效預估。** 理想訊號 PASS 率 < 50% = 預設唔開（合約 §6）。
   ```bash
   python3 .agents/scripts/experiment_search.py "<假設>"
   python3 .agents/skills/shared_racing/scripts/power_precheck.py --platform au BASE.json --gap-pp <pp> --coverage <0-1>
   ```

1. **先寫落 baseline，改之前。**
   ```bash
   ./檢查.sh --quick                       # 確認起步係綠燈
   python3 .agents/skills/au_racing/au_wong_choi_auto/scripts/au_dump_engine_leaves.py --out /tmp/leaves.json
   ```
   `au_dump_engine_leaves.py` 會用**現行引擎**重評全 archive。舊 dump 唔可以
   混住用 —— leaf 標尺同矩陣權重都改過，舊 A/B 數字唔作準。

2. **清 bytecode。** macOS 系統 Python 將 `.pyc` 放喺
   `~/Library/Caches/com.apple.python`，靠 `(mtime, 檔案大細)` 判斷。權重由
   `0.08037` 改做 `0.09037` **位元組數一樣**，同一秒改完再跑 = 靜靜行舊 code。
   `./檢查.sh` 第 0 步做咗；手動跑要 `export PYTHONDONTWRITEBYTECODE=1`。
   **「A/B 結果同 baseline 一模一樣」唔等於「呢個改動冇效果」** —— 先查係唔係
   冇接通（見 `ab-identical-means-unwired`）。

3. **同一份語料、同一個時間窗。** baseline 同 candidate 都行同一份
   `leaves.json` / 同一個 archive 掃描。跨 harness 攞數字互相比 = 錯結論。

4. **量。** 揀對嘅工具：
   | 你改咩 | 用邊個 |
   |---|---|
   | **AU 判決** | `au_logloss_ruler.py BASE.json CAND.json` |
   | **HKJC 判決** | `hkjc_replay_compare_v5.py base.jsonl cand.jsonl --window dev`；過咗所行嗰條軌嘅 dev 要求先開 `--window holdout`（家族一次） |
   | **同市場差距（兩邊都要報）** | `market_ruler.py --platform au BASE.json CAND.json --price sp`，再跑 `--price bsp`；HKJC 用 `--platform hkjc --window dev` |
   | 篩選：加一個候選特徵入排名分 | `au_feature_ab.py`（dev 85% / holdout 15%，z-score 場內做） |
   | 篩選：改維度權重 / display gain | `au_matrix_refit.py`（先 `verify`，未 verify 過唔好信搜索結果） |
   | 篩選：改 leaf 公式 | `au_eval.py --swap-leaf` 快查，再 `au_rescore_and_eval.py` 全跑 |
   | 想知兩個版本嘅差距係咪真 | `au_paired_significance.py`（McNemar，唔係兩獨立比例） |

   「篩選」工具只用嚟快查，佢哋嘅輸出唔係 KEEP 判決。係數用過該段資料擬合嘅候選，要交 walk-forward 預測。

5. **睇分層，唔係只睇總數。** 至少睇：短賠 vs 長賠、馬群大細、場地／going、
   班次、初出馬 / 久休。一個總數升但短賠段跌嘅改動係退步（見
   `au-missed-favourites-cohort`）。

6. **跑 golden + 數據合約。** 評分路徑一動就會連累三個維度：
   ```bash
   python3 .agents/skills/shared_racing/scripts/golden_scoring.py --platform au
   python3 .agents/skills/shared_racing/scripts/data_contract.py  --platform au --check
   ```
   golden 會逐匹馬印出邊度變咗。**未睇過 golden diff 唔准 `--record`。**

## 硬規矩

- **holdout 唔准調參。** `au_feature_ab.py` / `au_matrix_refit.py` 已經幫你切好
  時間排序 dev 85% / holdout 15%。唔准手動改切法去令個候選靚啲。
- **唔准改量度方式去救個候選。** 換指標、換窗、換語料、換 top-K —— 一律當
  REJECT。要改把尺就當一個獨立改動，先單獨論證。
- **唔准取 argmax。** 取閘後候選嘅逐維度中位數（共識）。argmax 係教科書級
  overfit：實測 dev good_pos +3.80 但 holdout −5.61。
- **冇量到改善，默認唔留。** 「code 睇落合理啲」唔係證據。
- **一個 cohort gap 唔等於一個可上線嘅收益**（`au-cohort-gap-is-not-a-gain`）。
  先問模型係咪已經另有路捉到同一件事。
- **保住可以退返嘅 baseline。** 開獨立 worktree（唔好用 `git stash`：所有 worktree 共用同一疊），`golden_scoring`
  舊 snapshot 唔准同 code 一次過覆蓋。
- **唔准因為「理論上好啲」就 commit / push。**

## 輸出格式

```
候選：<一句講改咗咩>
改到嘅檔案：<路徑>
語料：<archive 掃描範圍> ｜ 窗口：<dev 日期範圍 / holdout 日期範圍>
樣本：<場數> 場 / <匹數> 匹 / <配對數> 對

主裁判 —— 入頭三 log-loss（AU v2 / HKJC v5.2）
  Δlog-loss（候選 − baseline）  −0.xxxxx   95% CI [lo, hi]   → PASS / FAIL
  場內洗牌 null：好過 xx%（要 ≥95%）｜家族 Holm：k 個候選，校正後 p = x.xxx
  護欄：場內 AUC Δ 下界 / Gold / Good（HKJC 加頭二 PL）→ 過 / 唔過
  另報（唔係閘）：AU = Gold／Good CI 下界、capture@5、頭二選有中、v3 判決；
                HKJC = 頭二入頭三總匹數差、首選贏差（dev／holdout，連 CI）

市場尺
  同市場差距變化 gap_change：±0.xxxx  [lo, hi]
  市場尺 B：AU sp ＿ / bsp ΔΔ ＿；HKJC dev ＿ / holdout ΔΔ ＿ ｜ 軌：追市場 / 贏市場

功效預估：x/5 PASS

次要（場數指標，語料 N 場）
  Gold      xx.x% → xx.x%   (+x.xpp,  +x.x%)
  Good位    xx.x% → xx.x%   (+x.xpp)
  Pass      xx.x% → xx.x%   (+x.xpp)

分層
  短賠 $1–3    xx.x% → xx.x%   (+x.xpp)
  長賠 $21+    xx.x% → xx.x%   (−x.xpp)   ⚠️ 退步
  ...

退步：<逐條列，冇就寫「冇」>
golden diff：<有冇馬匹分數郁到、郁咗邊個維度>
可重現：<命令 + leaves.json 路徑 + commit hash>

決定：KEEP / REJECT / NEEDS MORE TESTING
```

跟住去 `experiment-review` 落底。
