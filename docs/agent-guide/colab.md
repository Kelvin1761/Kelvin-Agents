# Colab 點用（命令、上限、陷阱）

> 由 `AGENTS.md` 逐字搬出（2026-12-23，瘦身）。**效力同 `AGENTS.md` 一樣**；同主檔有衝突以主檔為準。

### Colab 研究運算

AU、HKJC、NBA、網球共用一個 Colab 帳戶。同一個 macOS 用戶下，Claude Code、Codex、agy 共用同一次授權，換 AI 帳戶唔使重新登入。
Colab 主要做研究重運算；日常評分、覆盤、發佈由本機排程負責。**唯一正式評分例外：HKJC 混合排名**（EXP-20261222-38）——
Colab 只計新模型機率，本機混合同發佈；失敗就沿用排位冇變嘅上一份，否則退返原有引擎。預設：歷史數據答得到嘅研究就上 Colab，唔好喺 8GB 本機跑大回放。
**任何時候都係 Colab 優先（Kelvin 2026-12-22）**：唔使等本機忙或者佢打機先轉過去。只有唔准上載嘅資料（holdout、賠率、帳密、未批嘅資料）、正式排程，同幾秒就跑完嘅嘢先留本機；上載守門照舊，唔准為咗用 Colab 而繞過。

| 要做咩 | 用咩 |
|---|---|
| 自包含腳本／GPU 訓練 | 寫 job JSON → `python3 .agents/scripts/colab_queue.py add --job-json F --title T --est-cu N --id ID`；launchd 每 30 分鐘自動開工，等唔切就 `colab_queue.py tick` |
| HKJC／AU 引擎四季回放、試一個 arm | `python3 .agents/scripts/colab_replay.py pack --platform hkjc --out <包>` → `python3 .agents/scripts/colab_replay.py build-job --pack <包> --job-dir <job> --arm X.py --timeout 14000 --out <結果.jsonl> --run`；HKJC 四季一個 arm 約 80 分鐘（CPU） |
| HKJC 四季回放自動排隊（隊列有空位先開機，唔使守住） | `python3 .agents/scripts/colab_replay.py enqueue --pack <包> --job-dir <外置碟資料夾> --title "<題目>" [--arm <arm.py>] [--id <編號>]`；完咗 `colab_replay.py collect --id <編號> --out <檔>`（自動核場次、賽日同評分齊唔齊）。12-23 實跑：CPU 82 分鐘、0.11 CU，40,036 匹同本機比只有 6 匹 raw 差 ≤0.01、排名全部一樣 |
| 開放權重模型 | `.agents/scripts/colab_llm.py` |
| 睇狀態／額度 | `colab_queue.py list`、`stats`；`./wongchoi-colab usage` |

- **可以上傳**：dev 期語料（AU 2026-08-05 起嘅 dev 日；HKJC 2020-09→2024-07）、公開數據、repo code、近期覆盤包。
  **唔准上傳**：holdout、帳密、Betfair 同自己抓落嚟嘅莊家賠率（Sportsbet／Ladbrokes）、成個資料根。
  HKJC dev 包入面嘅「上仗官方獨贏賠率」係引擎輸入，屬已批准語料。日期同機密檢查報錯就修輸入，唔准繞過。
  HKJC 打包要加 `--hkjc-trials <完整試閘表>`（I538）：正式庫 `barrier_trials.json` 2024-08 前全部六格舊格式、冇名次評語，截止日前冇一列夠格計試閘分就拒絕打包，照樣過同一個截止日過濾。
- **澳洲馬／NBA／網球自動排隊**（Kelvin 2026-12-23 批）：job JSON 加 `"domain": "au"|"nba"|"tennis"`，截止日由 `dev_inventory` 決定
  （AU 2026-11-23；NBA、網球 2026-11-30，NBA 四個保留日剔走）。只收 CSV：欄名要喺 `colab_queue.DOMAIN_COLUMNS`（實驗欄用 `z_<已登記因素組>_…`；新因素組要喺嗰度登記），
  每行要有 `date` 同賽事編號，賠率／盤口欄唔收；冇寫 `domain` 就照舊 2024-07-31。
- **網球 D36（Kelvin 2027-01-02 批）**：只供研究用嘅公開賽果可帶第 1–5 盤 A／B 雙方局數同搶七分、完賽／退賽狀態、雙方發球分贏數、發球分總數同發球局數。檔案有其中一欄，每行賽日都要喺 2000-01-01 至 2023-12-31（包頭尾）；賠率欄一律拒收。
- **跑完點跟進（Kelvin 2026-12-23）**：入隊同時一定要登記判決：`python3 .agents/scripts/colab_followup.py register --id <單號> --judge <judge.py> --arg '{result}/pred.csv'`。
  判決程式即刻封存；單跑完，隊列會自動喺本機判、寫 `colab_queue/judges/<單號>/`、Telegram 通知。出咗結果先登記會被拒。冇登記嘅單會 Telegram 提一次。
- **人話同下一步（Kelvin 2026-12-24，K151）**：判決同維度深入查出咗之後，`colab_next_steps.py` 夾埋一條 Telegram（🧭）講即係點、下一步，
  dashboard「改善空間」亦有。判決程式最後要印一行「判決：…」（REJECT／值得再驗／樣本分唔到），下一步按呢行分類；冇就當純分析。
  **以後新判官一定要分「過關／明顯變差／分唔到」三種（2026-12-30）**：95% 區間成段喺變差嗰邊要印「判決：REJECT（明顯變差）」，區間跨零先印「判決：樣本分唔到」，唔准將明顯變差都印成分唔到（EXP-20261229-02 NBA 判官就係咁）。已封存嘅判官唔改、唔重判；通知只發人話行同最後一行判決，原始 JSON 留喺判決檔。
  佢只列建議：唔判 KEEP、唔改入分、唔自動開新實驗，「總指揮跟進」嘅項目由開住嘅 session 做。試睇：`colab_next_steps.py preview`。
  一輪最多接單 3 個鐘，做完手上嗰張就收工，下一輪（30 分鐘內）再接。
  **每日維度**（EXP-20261224-01 香港馬、-32 澳洲馬、-34 NBA）：每輪開工前行 `shared_wong_choi/dimension_daily.py`，每日 06:00 後每個旺財派一張 `dim-…`（另有網球，`resources/dimension_daily_tennis.json`），香港八日、澳洲九日、NBA 六日、網球七日一轉；加旺財＝加 `resources/dimension_daily_*.json`＋輸入定義，計法共用；轉中途唔准改程式、門檻或者資料表。
  只出研究結果，唔改入分；「值得再驗」要用未見過嘅數據確認再問 Kelvin。`dim-` 單用 `dimension_daily.py` 自己判。
- **上限**：最多 3 部機同時開；每個文字檔 ≤10 MB（大檔要拆）；每月 200 CU；隊列冇單日上限（Kelvin 2026-12-24：想用得晒），唔再留額（Kelvin 2027-01-02 取消原本 20 CU 保留），淨返少過 1 CU（`MIN_BALANCE`）先停。GPU 機一跑完即停。開唔到機就等 5 分鐘再試。
- `colab_queue.py` 報 `Resource temporarily unavailable` = 有工作揸住隊列鎖跑緊，唔係壞，遲啲再睇。
- **開工目錄要乾淨**：有未 commit 改動會拒絕打包。開一個 detached worktree 專門畀 Colab 用。
- **用之前先對數**：新打包要先用幾個場次同正式引擎逐匹對分，一模一樣先跑四季。2026-12-22 發現舊包漏咗六張評分表，
  0/92 場對得上，累三個研究作廢。`hkjc-1213-fix-20261216` 嘅 `base.jsonl` 唔准再用。
- **arm 要證明真係有郁分**：先跑細樣本數「幾多匹分數變咗」；零改動多數係冇接通（例如舊檔冇賽日），唔係冇效。
- **係數用過同一段數據擬合**嘅 arm，直接開／關只係樣本內篩選；要支持入分就逐季重擬合。

詳細命令、傳檔同開放權重模型示例見 [SETUP.md](../../SETUP.md#colab-研究運算)。

### 實驗資料庫

`python3 .agents/scripts/colab_db.py update` 更新索引（`update --rebuild` 會先保留舊庫已消失原檔嘅紀錄再重建）；`list [--domain au] [--todo]`、`show <單號或EXP>`、`search <字>` 同 `export-json` 查詢。原始檔仍係真源；已消失嘅隊列檔會保留舊紀錄並標示。
