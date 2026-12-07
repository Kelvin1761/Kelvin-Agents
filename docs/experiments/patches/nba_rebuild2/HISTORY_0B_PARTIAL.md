# NBA 0b：歷史 box 資料盤點（未完成）

## 範圍與狀態

只處理 2025-26 ESPN 已落盤快取，未讀 2026-27 的賽事內容，未計保留區場數或其他指標。這不是三季資料庫，也不是模型評估。程式在這個 worktree 未追蹤，交由總指揮收貨；原始資料庫不會被修改。

唯讀來源：`~/.cache/wongchoi/espn_box/scoreboard`（只開檔名 2025-10-01 至 2026-06-30）和 `~/.cache/wongchoi/espn_http/responses`；若本機缺 raw summary 且外置碟已掛載，查 `WongChoi-Archive/scratch/claude-nba-espn-primary-20261101/espn_responses`。精確依 scoreboard 的已完場 ID 算 ESPN summary URL 的 SHA256，並驗證 cache entry URL；不掃其他 summary。外置資料是先前 session 的快取，並非官方完整賽程。程式不發出網絡請求。

本機 `github.com`、`site.api.espn.com` DNS 無法解析，無法下載 2023-24、2024-25 hoopR ESPN 發布檔。外置 scratch 的 `claude-nba-individual-20261025/gamelogs_2023_24.csv`、`gamelogs_2024_25.csv`、`gamelogs_2025_26.csv` 和對應 teamlogs 有 NBA Stats 欄位與 ID，**不是 ESPN**，亦未核對授權及原始出處，沒有併入。

hoopR 維護者列出 [player box schema](https://github.com/sportsdataverse/hoopR-nba-data/blob/main/docs/datasets/player_box.md) 和 [team box schema](https://github.com/sportsdataverse/hoopR-nba-data/blob/main/docs/datasets/team_box.md)，球員表包含 starter、did_not_play、reason。hoopR 檔案以季尾年份命名。兩邊可用 ESPN game/team ID 連接；文件的覆蓋表是上游自行發布的數字，不代表本次已下載或驗證。hoopR 衍生表的[來源及條款說明](https://github.com/ismayc/nba-season-data#sources-and-terms)提醒原始數據權利並不由資料庫作者授出。Disney [美國條款 2.B.x](https://disneytermsofuse.com/english/) 限制以自動方式存取並建立資料庫；到底適用哪些地區／端點、既有快取及透過 hoopR 取得的發布檔有何權利，未核實，不能聲稱合規。無新增 ESPN 抓取。

## 本次 2025-26 統計

- scoreboard 索引標示常規賽（type 2）1,235 場、季後賽（type 3）85 場；成功匯出 raw summary 分別 1,235、76 場；缺少季後賽 9 場。33 場由外置備份補回。type 2 有 4 場 All-Star 比賽，初步特徵表用 ESPN 球隊 ID 1–30 排除；剩餘 1,231 場包括 NBA Cup 決賽。此場數是快取索引可見數，不證明官方賽程齊全。
- 共匯出 34,457 球員列、2,622 球隊列；28,489 列標示出賽、5,968 列標示 DNP。出賽列有 53 列缺 MIN；球員 ID 缺 43 列。已記錄欄位的 played 類別其他指定 box 數值沒有空值；DNP reason 與 starter 欄無空值。這是該批匯出的缺失率，不是原始聯盟總人口。
- 12 場存在某一隊球員得分總和與 team scoreboard 不一致，均屬缺球員 ID 場次；至少有部分缺 ID 人員仍有得分，不能因無分鐘就當無貢獻。初步表對 43 場有缺 ID、或得分不符的 NBA 常規賽整場隔離；因此餘 1,188 場、25,673 位出賽球員場次，25,094 列有同季既往出賽。未人工診斷缺 ID 原因。
- 數值核對：出賽球員 2×FGM + 3PM + FTM = PTS、3PM≤FGM 及 3PA≤FGA；本次匯出全部符合。這不保證完整或其他欄位正確。

## 暫存交付

`/private/tmp/nba-hist/players_2026.csv.gz`、`teams_2026.csv.gz`、`missing_games_2026.csv.gz`、`inventory_2026.json`：raw summary 結構化匯出；不代表完整名單。`training_2026_partial.csv.gz` 只有隔離後曾出賽且 MIN>0 的列，**沒有** DNP 球員訓練行，不滿足正式每球員每場要求。DNP 保留於原始表。只有季內上一場資料，無跨季冷啟動；所有 `pre_` 球員均值及命中率、出手率與份額、球隊和對手 pace/防守估算均以較早美國賽日為基礎，不是已證明符合任一實際 21:00 截點。休息日按前一次實際出賽計，對連續缺陣球員非球隊休息日。

`oracle_box_dnp_ids` 是賽後實際 box 已列 DNP 的 ID；**並非完整缺陣集合**，亦不代表開賽前或 21:00 已知，欄位 `oracle_absence_is_complete` 固定 false。它是條件研究標籤，必須另行以 roster、交易與 21:00 可得資訊驗證，不能直接上線。球員 starters、實際分鐘與實際得分均為賽後資料或標籤；做建模時必須只選允許的 `pre_` 欄及合規的條件欄。

重現（會覆寫上述 `/private/tmp/nba-hist/` 匯出）：

```sh
PYTHONDONTWRITEBYTECODE=1 python3 docs/experiments/patches/nba_rebuild2/export_cached_2026.py
PYTHONDONTWRITEBYTECODE=1 python3 docs/experiments/patches/nba_rebuild2/build_cached_features_2026.py
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s docs/experiments/patches/nba_rebuild2 -p 'test_cached_features_2026.py' -v
```

合成測試只驗當場球員及球隊得分變動不改當場 `pre_` 特徵、會影響下場歷史，及無球員 ID 時隔離整場；沒有覆蓋所有洩漏、跨季、賽程時間、傷停完整性或球員轉隊場景。

## 未完成／總指揮決定

取得至少多兩季經確認可用的 ESPN 檔，核對授權、逐季覆蓋、品質、身份、完整 roster、場次真正完結時間；將 DNP rows 加入訓練表並保留資料缺失狀態，檢查球員轉隊及 21:00 時序；明確估計分鐘、球隊出手、球員份額與效率，並以先前年度 dev 擬合／調 NB dispersion 和缺陣條件係數，對後一年做 walk-forward、分層校準和 NB log-loss。三版模型、分季 walk-forward、log-loss、校準都 **未跑**；不應將一季中的時間切片偽稱按季驗證。留意針對有上陣球員的評估有條件存活偏差；是否需要另建上陣機率由總指揮決定。不得讀保留區作模型選擇或估計。
