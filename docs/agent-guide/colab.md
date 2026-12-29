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
- **澳洲馬／NBA／網球自動排隊**（Kelvin 2026-12-23 批）：job JSON 加 `"domain": "au"|"nba"|"tennis"`，截止日由 `dev_inventory` 決定
  （AU 2026-11-23；NBA、網球 2026-11-30，NBA 四個保留日剔走）。只收 CSV：欄名要喺 `colab_queue.DOMAIN_COLUMNS`（實驗欄用 `z_<已登記因素組>_…`；新因素組要喺嗰度登記），
  每行要有 `date` 同賽事編號，賠率／盤口欄唔收；冇寫 `domain` 就照舊 2024-07-31。
- **跑完點跟進（Kelvin 2026-12-23）**：入隊同時一定要登記判決：`python3 .agents/scripts/colab_followup.py register --id <單號> --judge <judge.py> --arg '{result}/pred.csv'`。
  判決程式即刻封存；單跑完，隊列會自動喺本機判、寫 `colab_queue/judges/<單號>/`、Telegram 通知。出咗結果先登記會被拒。冇登記嘅單會 Telegram 提一次。
- **人話同下一步（Kelvin 2026-12-24，K151）**：判決同維度深入查出咗之後，`colab_next_steps.py` 夾埋一條 Telegram（🧭）講即係點、下一步，
  dashboard「改善空間」亦有。判決程式最後要印一行「判決：…」（REJECT／值得再驗／樣本分唔到），下一步按呢行分類；冇就當純分析。
  佢只列建議：唔判 KEEP、唔改入分、唔自動開新實驗，「總指揮跟進」嘅項目由開住嘅 session 做。試睇：`colab_next_steps.py preview`。
  排程 tick 每三個鐘或者偵測到換版就交棒，wrapper 即刻重新行每日派題同 tick。已開嘅單由原 worker 收結果、核實停機同記帳。
  **每日維度**（EXP-20261224-01 香港馬、-32 澳洲馬、-34 NBA）：每輪開工前行 `shared_wong_choi/dimension_daily.py`，每日 06:00 後每個旺財派一張 `dim-…`，香港八日、澳洲九日、NBA 六日一轉；加旺財＝加 `resources/dimension_daily_*.json`＋輸入定義，計法共用；轉中途唔准改程式、門檻或者資料表。
  只出研究結果，唔改入分；「值得再驗」要用未見過嘅數據確認再問 Kelvin。`dim-` 單用 `dimension_daily.py` 自己判。
- **上限**：最多 2 部機同時開（以 `colab_queue.MACHINE_CAP` 為準）；每個文字檔 ≤10 MB（大檔要拆）；每月 200 CU；隊列冇單日上限（Kelvin 2026-12-24：想用得晒），餘額少過 20 CU（`MIN_BALANCE`）先停，留畀正式評分。GPU 機一跑完即停。開唔到機就等 5 分鐘再試。
- 入隊本機會用 notebook 嘅 `-f` 參數預演 Python 啟動，限時 10 秒，冇上載。碰到讀檔、雲端套件或者未支援嘅程式會列出未核實位置。可證明多報嘅輸出會拒絕，動態檔名逐個提示。時限連開收機掂到保留時段亦會提示。
- 手動、重試同正式評分共用認領流程。`.tick.lock` 保護 tick 狀態同通知，隊列 `.lock` 保護認領、收尾同 recover，帳戶 `.colab_capacity.lock` 串行核對雲端用量同寫入機位。帳戶 `colab_capacity_roots.json` 指向要一齊數嘅隊列。`.add.lock` 保護單號、內容比對同原子搬單。
- tick 將嘗試寫入 `running`，啟動獨立 worker，先保存 worker PID、程序啟動時間同 session，再放行。新 tick 會把未喺雲端列表出現嘅認領都計入機位；其他隊列 `blocked.json` 嘅事故只按雲端列表計（部機仲喺度先佔位），所以研究隊列封住唔會霸住正式評分。正式單遇到 `colab sessions` 讀唔到照用 `usage` 開，未有開機證據（`ownership`）嘅認領一律當佔位。worker 收到 `go` 先標 `session_reserved`，記錄寫 `workers/<單號>-attempt-N.log`（唔放 `results/`，判官照登記得）；派單程序已換版離開嘅 worker 收尾後自己行 `colab_followup`。recover 核對 PID 同啟動時間，死機先核對 session、結果同嘗試紀錄；`blocked.json` 記低未核實停機，核實後先解封。第一次切換仍揸全程鎖嘅舊 tick 要自然收尾。
- 研究供應由 `.supply.lock` 保護。每輪從四域觀察中假設、已判有線索嘅維度、改善空間板舊 REJECT 整理 `learning/colab_backlog.json`。已核輸入指紋嘅 `kind=confirm` 草稿入 `items`，欠資料或證據矛盾入 `needs_input`。草稿保留來源，正式登記仲要落實確認用資料、程式同判官。用 `research_supply.py --dry-run` 可以唯讀預覽。
- **開工目錄要乾淨**：有未 commit 改動會拒絕打包。開一個 detached worktree 專門畀 Colab 用。
- **用之前先對數**：新打包要先用幾個場次同正式引擎逐匹對分，一模一樣先跑四季。2026-12-22 發現舊包漏咗六張評分表，
  0/92 場對得上，累三個研究作廢。`hkjc-1213-fix-20261216` 嘅 `base.jsonl` 唔准再用。
- **arm 要證明真係有郁分**：先跑細樣本數「幾多匹分數變咗」；零改動多數係冇接通（例如舊檔冇賽日），唔係冇效。
- **係數用過同一段數據擬合**嘅 arm，直接開／關只係樣本內篩選；要支持入分就逐季重擬合。

詳細命令、傳檔同開放權重模型示例見 [SETUP.md](../../SETUP.md#colab-研究運算)。

### 實驗資料庫

`python3 .agents/scripts/colab_db.py update` 更新索引（`update --rebuild` 會先保留舊庫已消失原檔嘅紀錄再重建）；`list [--domain au] [--todo]`、`show <單號或EXP>`、`search <字>` 同 `export-json` 查詢。原始檔仍係真源；已消失嘅隊列檔會保留舊紀錄並標示。
