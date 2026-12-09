# 網球重建階段 0：部分交付，未完成驗收

## 2026-12-08 第 0b 步：範圍更正與阻塞

**狀態：未完成。** 今輪只提議以賽事週 `2023-01-01 ≤ date < 2024-01-01` 作 dev；EXP-20261009-01 把 2022–23 列 dev，EXP-20261027-07／08 把 2023 兩半列 dev。已搜尋 repo 網球實驗、audit、plans、網球 docs、ruler 及 control 目錄檔名；**未找到獨立完整網球 holdout 帳**，所以不能保證沒有遺漏，提議窗須由總指揮對照實際帳本確認。2024–25 曾是 Elo 確認窗，2025H2 亦是另外兩項確認窗；保守起見全數剔除，不能再用下面上輪 2023–2025H1 投影作今輪 dev。原 `project_dev.py`、`manifest.json`、`population.csv` 仍是上輪產物，並未改成新窗口。

### 已找到的窗口（閉區間，除非寫明；不是完整帳）

| 原定價 family | 已找到記錄 | 未解 |
|---|---|---|
| `player_game_handicap`、`player_total_games`、`player_win_a_set`、`first_set_winner` | 2026-07-30 起至 08-10 報告時點之前的 later window；2026-08-07 起至 08-21 報告時點的 frozen audit；2026-10-16 至 11-16 featured 校準 holdout | 07-30、08-07 各研究實際資料終點及各自篩選需查原帳 |
| `player_set_handicap`、`player_first_set_game_handicap` | 08-07 起的 frozen audit；10-16 至 11-16 featured 校準 holdout | 前者報告日期 08-21 不等於已核實實際末日；首盤讓局的 08-21 文件只明言 replay，保守排除該窗 |
| `player_first_set_match` | 08-21 文件有 replay，具體 split 未列；保守排除 08-07 起至該報告時點 | 非目前 featured 六類，不可假設它參與 10-16 至 11-16 的 featured 研究 |

依據：`tennis-wong-choi/docs/RESULTS_2026-08-10_props.md`、`performance-audit-2026-08-21.md`、`professional-model-conversion-2026-08-21.md`、`EXP-20261116-08-tennis-family-calibration.md` 及 `select/featured.py`。此外 winner 研究另有 2026-08-28 起 live holdout（EXP-20261009-01）；總局數研究 2026-09-01 至 11-16（EXP-20261116-16）、勝負／疲勞研究 2026-08-01 起至該研究截點（EXP-20261116-17）。`RESULTS_2026-08-10_props.md` 另記 2026-05-11 至 08-03 的樣外比分研究。這些不同研究的 split 不等於每個 prop family 個別開封；在帳本核對前全部避開。上輪 2026-10-28～11-05 凍結檔結構比較事故見下節，受影響範圍須總指揮判斷。

### 新窗口的證據與未完成項

唯讀讀取上輪投影中 2023 賽事週：ATP 來源行 2,660，雙方數值型點數均滿足 `0 < won < total` 亦 2,660；這不是身份、真實賽制或 PIT 合格數。原 `baseline.db` 以 SQLite `immutable=1` 查同窗 `matches` 及 `prop_tracker` 各 0 行；這只證明**該快照**沒有該窗基礎行，不能推論其他資料源沒有。

因此無法在該快照取七 family 的最早 `MIN(id)` 賽前雙邊價、原始 odds-blind 機率、逐行比分及合約結算，也不能驗證七 family 逐行 1e-9。空集合不是 parity PASS。ATP 最終可信點數＋已知賽制＋完整早盤配對數仍 **未知**；本快照可供配對的 matches 是 0，不等同全資料源的最終合格數為 0。需要同一 dev 窗的原始 frozen 預測／feature、具 capture 和賽前時鐘的報價、身份可信點數、歷史規則及結果。兩側必須來自同一合格 capture，不補後價。

### 其他免費 WTA 發球來源盤點（沒有下載 TML 女子檔）

| 來源 | 可查覆蓋／限制 |
|---|---|
| [Sackmann WTA 封存鏡像](https://github.com/Aneeshers/tennis-sackmann-archive) | 列年度女子資料至 2026，但自述是 2026-06 上游快照，並非六月後持續來源；字段有雙方發球統計，逐月完整比例未核。CC BY-NC-SA，使用目的及授權須核實。 |
| [Match Charting Project](https://github.com/JeffSackmann/tennis_MatchChartingProject) | 女子逐分、`ServeBasics` 等；自願者挑選比賽，並非完整巡迴賽分母，分月份覆蓋未知。CC BY-NC-SA；歷史實際可用時間未驗。 |
| [WTA 官方 Stats Hub](https://www.wtatennis.com/stats) | 顯示發球及接發年度累計；不是已證實可逐場、歷史 PIT 重播的完整資料。自動取得及使用限制須按[條款](https://www.wtatennis.com/terms-and-conditions)核查。 |
| ESPN／TennisExplorer | 現有 repo 盤點指 ESPN 沒接入逐場發球數據、TennisExplorer 歷史亦無發球欄；不能用作已確認補缺，外部來源能力與覆蓋未另測。 |

以上只是來源與已知範圍，非已認證可商用、非配對覆蓋率。沒有下載 TML 女子檔，亦沒有將新抓取日期冒充歷史首見時計。

執行時間 2026-12-07 15:13 UTC（Sydney 2026-12-08 02:13）。這是來源及人口診斷，**不是可訓練、可發布或已通過 parity 的 cohort**。

## 邊界事故

曾使用 `replay.py --diff` 比較 2026-10-28 至 11-05 的既存 `old.json` 和 `new3.json`。這個窗口與既有研究的 holdout 窗重疊；雖然沒有輸出投注或模型表現指標，只做凍結檔的結構比較，仍超出用戶「holdout 只准數場數」的限制。比較結果不作驗收依據，沒有繼續讀該窗口；需要總指揮判斷哪些既有 holdout 家族受影響。上輪另曾輸出 2023-01-01 至 2025-06-30 投影（賽事週日期）；當中 2024–25 曾作 Elo 的 dev 確認窗，分類及是否另構成邊界事故須總指揮核實，今輪不再讀其該段行。

## 已鎖定的材料及方法

| 材料 | SHA-256／身份 |
|---|---|
| 目前 repo HEAD | `57752c422dc0b12ec2beeae212236a4e99a34e75` |
| 設計分支 | `19b7d16cedd6bb209bc540897287b545b154afd5`；設計文件 SHA-256 `298b90cb87cf6d15dc43933d61256013533b3a1c0d915046c15045ab661ea3b2` |
| 凍結資料 cohort | `f03-f09/cohort-v2.json` SHA-256 `285c0302f518651e62e7d2489e32c6df15db4be51638370f887538e193581b60`；其原始來源及 raw IDs 收錄於該檔 `sources`，Sackmann ATP/WTA 2020–2025，非 TML |
| 原開發 study lock | `f03-f09/study-lock.json` SHA-256 `a5eb5f8be49213ad7731adfd12e88198916c0b3fedc2075fe345719562c61b64` |
| 研究協議 | `docs/plans/tennis-research-protocol-20261028.md` SHA-256 `48b48c697a86d7d865dadac7d4e48f5680b83d53208ed22ed11db75a2717bf92` |
| Frozen ruler | `.agents/skills/shared_wong_choi/resources/evaluation_rulers/tennis-v1.json` SHA-256 `3dc8575351716ec7fea68b3c9bab6c4031f9dfe9731ed18e41f8295078a19788` |
| 歷史大滿貫規則登記 | `kernel-f02-rules-20261101/resolver-v1/pinned-registry.json` SHA-256 `8bd52b089ed026f5e43c79b9178266ec6009c1ba1fdc16a6ab86f04da634e247`；只涵蓋四大滿貫 2011–2024 成人單打正賽，2025／2026 不可外推。未接本投影。 |
| 舊重建 DB | `tennis-rebuild-20261105/baseline.db` SHA-256 `5b065dfcb722835fcbec2b3a0ae15ace81fe42e3d8d2b54b57d1ae388ac495b2`；舊 DB 程式版本 `c6e0e092bead5aa7979a47d4a683d4470a9b1561`。不是現役 DB。 |
| Replay 工具 | `docs/experiments/patches/tennis_rebuild/replay.py` SHA-256 `2489fae752b03f280c784454d3db8e7f0c94fef7781b00d0c8260e7a4feabfae` |
| 投影程式 | `project_dev.py` SHA-256 `e82f38f9ca5eaae47014da09e07da96bb836bd32fe6808d05cf9211e58362871`；Python 3.9.6 |
| 分割鍵／內容 | 排序後 source keys SHA-256 `0155e8a2944a9fd07d3f40e7fb854e8ef058f5c5fbef5bdfcb41b5e2ce8e1704`；投影 SHA-256 `56cc66bfeeb173c4f56589b44f801f8390cb786bb0d90a85cd28b4037015ddf9` |

上述外置材料根目錄均為 `/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/tennis-unified-20261028/`，除了舊重建 DB 路徑為 `/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/tennis-rebuild-20261105/`。現役 production SHA、其 config、實際市場時計和實際 split 的完整鎖定仍欠確認。舊 `available` 係以賽事週起計 21 日的合成開發近似，非資料實際發佈或入庫時間。源 key 不等於經驗證 canonical ID，`best_of` 不是已驗歷史賽制。

## 投影及 population

重跑（絕不覆寫來源）：

```sh
PYTHONDONTWRITEBYTECODE=1 python3 docs/experiments/patches/tennis_rebuild2/project_dev.py \
  '/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/tennis-unified-20261028/f03-f09/cohort-v2.json' \
  /private/tmp/tennis-stage0-20261208
```

輸出 `dev_projection.jsonl`（source ID、雙方、比分及原始點數等；不是市場結算）、`population.csv`（賽事週月份 × tour × surface × 原級別 × 原 best_of）、`manifest.json`。投影不含早盤或模型機率。人口行按來源已篩選，不能說是所有開賽或完整原始 population。分割以前的逐月表在 `population.csv`，按既有週日期作五段：

| 賽事週 fold | ATP | WTA | 合計 |
|---|---:|---:|---:|
| 2023H1 | 1,537 | 1,400 | 2,937 |
| 2023H2 | 1,123 | 1,039 | 2,162 |
| 2024H1 | 1,546 | 1,398 | 2,944 |
| 2024H2 | 1,169 | 1,146 | 2,315 |
| 2025H1 | 1,487 | 1,429 | 2,916 |
| 合計 | 6,862 | 6,412 | 13,274 |

ATP 硬地 3,651、泥地 2,290、草地 921；級別 A 3,747、G 1,342、M 1,758、F 15。WTA 硬地 3,795、泥地 1,736、草地 881。全部數字是來源行，不代表身份或賽前可用性已驗證。原整份 2020–2025 cohort 紀錄 raw 30,879，排除 incomplete/unsupported score 1,156、out of scope 2,460，餘 27,263；這兩個排除數是原整份來源而非本窗，不能當作本窗逐步排除數。

## ATP 配對及重播缺口

| 累進條件 | 來源行數 | 狀態 |
|---|---:|---|
| 已篩來源 ATP、指定 dev 週 | 6,862 | 是 source rows，非去重認證獨立場數 |
| 雙方 source `a_points/b_points` 有整數且 0 < Y < N | 6,861 | 僅數值合法；非身份可信、非 PIT，亦非完整 ace/df 核驗 |
| 再核身份、規則與雙邊完整、同 capture、確證賽前 Sportsbet 最早價 | 未知 | 無已驗配對，不能記 0 或將 6,861 當答案 |
| 原 odds-blind probability、比分、結算及七 family 與凍結證據 ≤1e-9 | 未完成 | 本窗舊凍結 DB 的 `matches` 無 2023–2025 賽程、相應 market odds join 為 0；此結果不代表其他來源沒有市場價格。未取得完整 replay-safe dev 證據。 |

原源 cohort 的 `sets` 只是來源比分；未重建七 family 合約及 RET/W/O/push 結算。最早價必須先查同 event／book／family／line／side 的最小 id，再驗同一次 capture、原文非走地、時間早於可信開賽；不可由後續 capture 補另一邊。上述時計與分割規則已記錄，但尚未實作完整 quote eligibility，不能稱已凍結可執行基準。

## WTA 女子年度檔

[TennisMyLife 目錄](https://stats.tennismylife.org/tennis-match-database)列出 2026 女子檔並指出資料整理自其他線上 CSV、可靠性仍待核實。工具開 `robots.txt`、該 CSV 和 API 都無法取得，命令列 `curl` 亦因 DNS 失敗；robots 內容未能核實，因此沒有繞過下載。沒有檔案，不可計逐月真分母或與現有 WTA 身份配對；六月後未知，**不是零**。網站條款僅授權個人、教育及非商業研究；商業模型訓練／驗證需書面許可，禁止重新分發原始 CSV，須先由總指揮釐清用途。

## 驗證及下一步

已驗來源 SHA、投影範圍、source key 唯一、population 和投影行數一致；未驗 identity、源資料發布時鐘、規則、報價或 settlement。執行 `./檢查.sh --quick` 結果失敗：系統 Python 缺 `ruff`、`numpy`；兩個數據合約另警告 baseline stale。依用戶要求未跑全套測試。

總指揮需確認各 family 保護中 holdout 的精確範圍及上述比較的影響；提供可讀且經批准的 dev 價格／原 frozen replay 投影，完成同時鐘配對、無補價排除表與 1e-9 驗收。TML 女子檔授權待 Kelvin，未獲授權前不要下載；其他來源亦須先核實用途、條款和來源時計。不可使用下載日期作歷史 PIT 證據。
