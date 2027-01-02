# EXP-20270102-24 — HKJC SpeedPro 能量差：正式混合排名（歷史重建）（預先登記）

- **日期**：2027-01-02　**平台**：HKJC　**批准**：Kelvin D37、D40（2027-01-02）
- **上游**：EXP-20270102-11（引擎層 PASS；混合排名 39 場只做描述，w=0.0558：−0.01231 [−0.03027, +0.00308]）
- **寫低時知道嘅嘢**：只有 EXP-11 已公開嘅數字。**未計、未睇** 2026-10-14～12-20 任何新模型機率，亦未睇任何混合＋能量差指標。

## 已解決：D37 同現役模型輸入嘅衝突（Kelvin 2027-01-02 D40 批准一齊上傳）

D37 字面寫「唔包賠率」，但現役新模型（`hkjc_tabicl_frozen.json`，EXP-20261222-36）嘅輸入有：

| 欄 | 係咩 |
|---|---|
| `x_l1_odds` … `x_l6_odds` | 前 1–6 仗嘅 HKJC 官方最終獨贏賠率（由往績頁 `_win_odds` 嚟，只用早過今場嘅賽事） |
| `raw` | 引擎原始分，入面有 `market_history_delta` ＝ β·(上仗 log 獨贏賠率 − 場均)（`market_history.py`，ENABLED） |

**處理**：Kelvin 2027-01-02 批 D40，呢七欄（六欄舊賽事官方獨贏賠率＋引擎分）可以連 10-14～12-20 場次上傳，只供本實驗。
今場賠率、賽果、外面莊家價照舊唔准；上傳閘 `colab_job.D37_PRICE_APPROVED` 只列呢七欄。

## 問題（寫死）

正式混合排名分（歷史重建）加 `0.0558·z`，頭三排得準唔準過唔加？

- **對照** `u0 = a·(raw−t)/10 + b·logit(p) + β0·t/10`（`model_blend.frozen()`；試閘足額加返，EXP-11 第一輪覆核捉過漏加）。
  `raw` ＝ 賽前快照 Logic 嘅 `ability_score_raw − model_blend_delta`；`t` ＝ `trial_score_delta`；`p` ＝ 新模型前三機率（clip 同正式）。
- **Arm** `u1 = u0 + 0.0558·z`；**幅度凍結 0.0558**（EXP-11 用 2026-10-14～11-08 嗰 79 場擬合），唔再擬合、唔揀欄、唔揀變換。
- **z**：`speedproenergydifference` 喺實際出賽馬（包冇跑完）入面場內標準化（母體標準差）；缺值 → 0；有效值全部相同 → 全部 0。

## 新模型機率點嚟

- **歷史段（2026-10-14～12-20）**：Colab 用現役 TabICL（同一 `hkjc_tabicl_cloud.py` 雜湊、同一三份訓練表、`random_state=0`、`n_estimators=2`），
  逐個賽日各自 fit 一次再預測（同正式每晚一樣），再 fit＋預測一次核對逐位一樣。**唔重訓任何比重**。
  特徵由 `hkjc_tabicl_paper.prepare`（正式 `hkjc_model_blend_live` 用嗰個）喺賽前封存輸入上砌；機率經 `hkjc_model_blend_live.build` 同 `model_blend._load` 讀返（同正式一樣核對馬匹、指紋、賽前）。
- **封存段（2026-12-23～2027-01-01）**：用賽前快照（已部署、雜湊已核）Logic 入面當晚發布嘅 `model_blend_p`，而且 Logic 寫明混合 `applied`；
  唔讀活目錄 `Model_Blend.json`（之後重跑會覆寫），同 `hkjc_model_blend_forward`／`hkjc_trial_model_feed` 一樣。

## 合資格（每場；唔合格列原因，人手核實先計）

1. 賽前快照：首場開跑前最後一份已封存預測快照（`hkjc_shadow_monitor._prerace_snapshot`，雜湊核實）；Logic、排位表都由快照攞。
2. 截點：快照建立時間、報名表（`HKJC_Entries`）嘅修改時間要早過首場開跑。往績快取多數賽後會刷新幾匹馬，所以唔睇檔案時間，逐行剪走當日或之後、或者冇日期嘅往績（2027-01-02 改，未計任何機率；由 parity 對 12-23 起封存特徵逐匹證實，唔通過就唔准打包）。場次快取只有當日重抓過嘅馬；冇嘅馬由其他賽日快取補同樣剪過嘅往績（先用之後最近嗰日；用之前嘅就要證明中間冇再跑），`parity --borrow` 證實借返嚟都砌到一樣特徵。仍然欠嘅 165 匹（之後冇再重抓）2027-01-02 由馬會公開往績頁重抓，一樣剪到當日之前（`--extra-profiles`）。
   `HKJC_Entries` 2026-11-17 先開始抓（EXP-20261117-04）；冇首場前報名表嘅賽日改用快照內排位表場號（由 1 連續，兼同賽日資料夾最終場數一樣）做場次名單。`prepare` 只用報名表對場次 1..N，唔入特徵，所以兩者特徵一樣。
3. 新模型機率（歷史段）：`model_blend._load` 過到（出賽名單、騎師／檔位／負磅指紋一樣、賽前產生）。
4. 賽果：同 `hkjc_model_blend_forward._race` 一套核對——正式確認（`is_confirmed_race`，暫定／名次唔連貫唔要）、
   馬匹身份（`validate_horse_identities`，後備頂同號唔要）、無馬號退出行按馬名對返、頭三完整（`complete_top_three`）；
   快照出賽馬 ＝ 賽果出賽馬（快照之後有馬退出 → 成場剔走，同 EXP-11 覆核 12-26 R1 一樣）；出賽馬名次空白或 `---` → 剔走。
5. 賽前 SpeedPro 快照（賽日 03:00 UTC 前，`speedpro_pre_race_snapshot`）有嗰場檔案。
- 賽果、排位表、Logic、快照、預測任何一份**讀唔到或者壞咗就停**，唔退用舊版：外置碟離線（`SnapshotArchiveOffline`）、
  壞快照（`SnapshotCorrupt`、雜湊唔對）、壞 JSON、I/O 錯一律停；只有上面 1–5 條嘅「唔合資格」先列原因剔走。
- 背景（唔係閘）：2026-10-14～12-20 期間正式引擎有改過（11-15 上 `s_weights`／`market_history`、11-16～12-17 `draw_style`、
  11-18～12-17 `surface_move`、11-26 上 `performance_figure`），歷史封存 `raw` 同 12-23 後分佈唔完全一致；屬歷史重建固有差異。

## 樣本

| 段 | 用途 |
|---|---|
| 2026-10-14～11-08（歷史） | **只做樣本內描述**（0.0558 係喺呢段擬合），唔入判決 |
| 2026-11-11～12-20（歷史，約 119 場） | **主判** |
| 2026-12-23～2027-01-01（封存，EXP-11 嗰 39 場） | **主判** |

主判約 158 場。**唔係獨立證據**：呢 158 場喺引擎層已經用過兩次（EXP-20261110-02 篩選、EXP-11 主判），39 場混合層亦已經睇過（上面 −0.01231）。
結果最多係「喺已見過嘅場次上混合層都站得住」。12-21、12-22 如有賽事：唔喺 D37 範圍、又冇封存混合，唔入。

## 判決（只計一次）

- **主指標**：每場頭三 Plackett-Luce 損失，arm − 對照；平頭＝所有同名次先後次序嘅機率相加（頭三截斷後去重）。
  賽日配對 bootstrap 10,000 次、seed 0（比率：抽中賽日損失總和 ÷ 場數總和）。
- 95% CI 上界 < 0 → **「判決：值得再驗」**（可以提議試上線；仍要獨立覆核、標籤、撤回監察、Kelvin 決定）。
- 下界 > 0 → **「判決：REJECT（明顯變差）」**。
- 跨零 → **「判決：樣本分唔到」**。
- **護欄（只報，唔係閘）**：獨贏 nll（同樣 CI）；Gold（頭三全入模型頭四）、頭兩揀都入位（`eval_metrics.race_metrics`）；
  同市場差距（最終獨贏價去水機率，每場獨贏 nll 模型 − 市場，arm 對照變化，**只喺本機計**；平頭、欠價嘅場唔入）。
- 判決檔原子寫入、只寫一次；先存後印；每場印最終分點砌（混合＋試閘足額加返）。

## 同 EXP-11 Forward 嘅關係

Forward 規則（2027-01-02 起、夠 250 場、實際發布分 × β0/10）**一隻字都唔改**；兩者樣本冇重疊。
呢度就算「值得再驗」，都唔取代 forward；呢度 REJECT，forward 照跑照判。

## 功效預估

`power.py`（只用 EXP-11 已公開數字）。2027-01-02 結果（158 場，標準誤 0.00432）：真效應等於 39 場點估計 81%；一半 30%；零效應 3%。
粗算（常態近似）：若真效應等於 39 場點估計，158 場 PASS 機率約八成；只得一半效應就約三成 → 邊緣，要寫明點解仲做：
呢個係 forward 之前唯一可以用歷史場次答嘅方法，成本約 3 CU，而且唔改任何入分。

## 程序

```
P=docs/experiments/patches/hkjc_speedpro_blend_history_20270102
python3 $P/power.py                                           # 功效預估（只用已公開數字）
python3 $P/judge.py --fake --out <scratch>/fake.json          # 判官假資料行一次
python3 $P/build.py parity --root <HK_Racing>                 # 先對數：12-23 起幾個賽日逐匹比特徵同引擎分
python3 $P/build.py pack   --root <HK_Racing> --out <外置碟>/d37 --extra-profiles <外置碟>/profile_cache.json   # 賠率欄未批會停
# 覆核：包雜湊、colab.py 雜湊填入 colab_job.D37_PACK_SHA256／D37_SCRIPT_SHA256 → commit
python3 $P/judge.py --check --pack <外置碟>/d37 --root <HK_Racing> --out <外置碟>/eligible.json   # 只核資格，人手核實剔走名單
python3 $P/build.py job    --pack <外置碟>/d37 --out <外置碟>/d37/job.json
python3 .agents/scripts/colab_followup.py register --id d37-speedhist --judge $P/judge.py \
  --arg '{result}/pred.csv' --arg=--pack --arg <外置碟>/d37 --arg=--root --arg <HK_Racing> --arg=--approved --arg <外置碟>/eligible.json --arg=--out --arg '{out}/verdict.json' \
  --dep <外置碟>/eligible.json --dep repo:$P/build.py --dep repo:.agents/scripts/colab_job.py --dep <外置碟>/d37/pack_manifest.json
python3 .agents/scripts/colab_queue.py add --job-json <外置碟>/d37/job.json --title "EXP-20270102-24 SpeedPro 混合歷史補計" --est-cu 4 --id d37-speedhist
```

## 打包結果（2027-01-02，未計任何新模型機率、未睇任何結果）

- `parity`：12-23、12-26、12-29 三個賽日重砌特徵同當晚正式上傳嗰份雜湊一模一樣，指紋 0 匹唔同；`--borrow`（往績借其他賽日同重抓頁）亦一樣。
- `pack`：20 個賽日、198 場、2,467 匹，剔走 0 個賽日；主判歷史段 11-11～12-20 係 119 場。
- 引擎分用封存快照：上仗賠率組件 11-18 起先喺入面，之前嘅場次冇（即係當時真實發布嘅引擎分）。
- 覆核後補（未計任何分）：①持續讀取出錯就停（暫時性讀錯可能令打包剔走一日，但包指紋同已核實名單會對唔上而停）；封存四個賽日少一個都停 ②訓練表照查明確禁用日期
  ③`judge.py --check` 先列合資格同剔走名單，總指揮核實後先計分，正式判時名單要一模一樣。
  核實結果：238 場，樣本內 70、主判 149、剔走 19（18 場有馬臨場退出，11-14 沙田 R6 賽事取消，EXP-20261120-01）；主判場數少過預估嘅 158，標準誤約 0.00445，功效略低（約 79%）。
- `--borrow` 證明到借其他賽日快取一致；事後重抓嗰 221 匹次（12-23 起冇出賽）冇直接對照，屬已知限制。
