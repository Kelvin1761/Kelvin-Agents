# 三個細修（雲端，2026-12-25）

分支 `claude-small-fixes-cloud-20261225`。冇改評分、排名或者機率公式。全部只用測試同假資料跑過，**未用真資料驗證**。

## 做咗乜

### 1. 壞 JSON 內容會唔會靜靜當冇事

| 位置 | 結論 | 做法 |
|---|---|---|
| `wongchoi_paths.py` 快照搬走標記（約 451 行） | 冇問題：截斷、語法壞、型別錯、欄位空都會拋錯，唔會當「冇快照」 | 第一輪冇改；第二輪將型別錯嘅例外統一做 `SnapshotArchiveOffline`，測試守住 |
| `docs/experiments/patches/nba_3pm_bb/evaluate.py` | **有問題**：括號同引號夾得返就當完整，內容壞咗嘅行靜靜跳過 | 跳過之前用 Python 內置 sqlite 核對成行係咪合法 JSON；唔合法就照解讀，等佢報錯 |
| `raw_golden.py --capture`（檔案實際喺 `hkjc_wong_choi_auto/tests/golden/`，唔係工作單寫嘅 `shared_racing/scripts/`） | **有問題**：賽果檔入面壞咗嘅場次靜靜篩走 | 壞咗就停，唔覆寫樣本；冇 `racedate` 嗰種已知舊格式照舊唔入樣本，但會印警告 |

速度（雲端 30 萬行假資料）：舊核對 0.39 秒，新核對 0.42 秒，逐行 `json.loads` 並留低結果 1.75 秒，所以 I208 嘅加速仍然喺度。
限制：如果內容壞成另一個合法 JSON（例如 `"fg3m"` 變咗 `"fg3x"`），呢度認唔到。
未改但見到：快照標記如果寫住另一個場次嘅合法路徑，讀取時唔會核對場次名；`offload_prediction_snapshots.py --verify` 會核對內容指紋。

### 2. 網球夜班狀態檔（第二輪之後嘅樣）

- 夜班攞到鎖先寫 `<TENNIS_LOG_DIR>/tennis_night_status.json`：開始、結束、狀態、退出碼、行程身份、錯誤摘要同 traceback 尾段。錯誤文字先遮密鑰再剪短，原子寫入，寫完先放鎖。
- 狀態：`running`、`succeeded`、`failed`、`interrupted`；退出碼 0 但出精選或者 dashboard 失敗，寫 `partial`。退出碼同原本嘅錯誤冇變。
- 狀態檔寫唔到：會寫入 log，夜班照跑，唔會蓋過原本錯誤。
- `job_freshness.py` 優先讀狀態檔。被殺嘅 run（行程已死、PID 俾人重用、或者超過 4 個鐘未完）當 `interrupted`，報紅。
- 狀態檔舊過共用 log 最後一次夜班，或者內容唔啱（包括冇開始時間），就唔信佢，改睇 log 並報黃。
- 順帶效果：以前夜班停咗，共用 log 仍然日日俾其他班更新，所以永遠當新鮮；而家超過 26 個鐘會報紅。

### 3. NBA Bet Return「complete production snapshot unavailable」（第二輪之後嘅樣）

**更正**：第一輪推斷「21:45 仲有賽事未開盤」係錯。本機真 log 證實 12-24 晚五次失敗，係因為 20:10 同 21:00 賽前班都寫 `dormant`（翌日冇賽事）。
main 喺 12-25 05:33 嘅 I226（`cdda1956d`）已經處理咗「賽程源話冇賽事＋冇快照」，嗰次修正遲過 12-24 晚嘅失敗。今次只係補返兩樣：

- 今晚最新一次正式班寫低呢個比賽日冇賽事，Bet Return 亦寫 `dormant`，退出碼 0，唔發通知（I226 係寫 `complete`）。
- 嗰刻賽程源啱啱斷咗，都可以靠正式班嘅紀錄收 `dormant`，唔使報紅。

其他情況照 main 報失敗。

## 第二輪（獨立覆核後）

覆核意見逐項：

| 項目 | 處理 |
|---|---|
| 1 `waiting` 令自動維修吞咗崩潰；3 `nothing_frozen`；4 用 21:00 舊 log；5 舊 holder 競態；通知去重；`started_at` 冇保護 | **拆走**：成套 `waiting` 同佢喺健康檢查、通知、測試入面嘅嘢刪晒，問題一齊消失。第一輪加嘅「成日已寫低冇預測就當正常」亦拆埋，照 main |
| 2 狀態檔喺鎖外寫、暫存檔撞名 | **改咗**：攞到鎖先寫，寫埋結果先放鎖；暫存檔名帶 PID。等 40 分鐘都攞唔到鎖嘅夜班唔寫狀態檔，健康檢查靠 log 嗰行 `giving up` 認出 |
| 6 人手夜班俾人當事故 | **改咗**：欄位改名 `process_start_token`，`running_evidence` 唔使改；遮密鑰只遮錯誤文字，唔會遮走佢 |
| 7 stderr 寬限無限 | **改咗**：成功或者 `partial` 冇寬限；失敗 60 秒（traceback 係寫完狀態檔先印）；未寫完成嘅 60 分鐘 |
| 8 `raw_golden.py` 空日期 | **改咗**：冇日期（包括空字串、0）唔入樣本兼警告；有日期但唔係「年-月-日」、或者成個檔唔係物件，就停低唔覆寫 |
| `wongchoi_paths.py` 例外類型 | **改咗**：一律 `SnapshotArchiveOffline`，測試唔再收 `TypeError` |
| `state` 冇驗值域、`OverflowError`、重複加 `sys.path` | **改咗**：只認五個狀態；`running` 有完成時間、或者其他狀態冇完成時間都唔信 |
| `self_repair.py` 驗證段嘅 `note` 去唔到 | **刪咗**嗰半句，照返 main。夜班俾人殺咗要等驗證限期先完，係所有工作共用嘅規矩，今次唔改 |
| `evaluate.py` 多線程 | **唔改**：而家只有單線程用；加鎖係預先做冇人用嘅嘢 |
| 測試缺口 | **補咗**：鎖內寫檔、人手夜班經自動維修、成功後即刻重跑崩潰、怪狀態值、dashboard 回報失敗、空日期 |

NBA `dormant` 點樣先算（全部要中）：

- run log 係賽日前一晚 21:00 之後開嘅，`target_date` 係同一個比賽日，角色係 `production`；熱身班同賽前更新唔計。
- 係最新一次正式班；之後有更新嘅正式班係其他狀態、仲跑緊、或者份 log 讀唔到，就唔算。
- 原因係 `no_nba_games`；「全部已開賽」嘅 `dormant` 唔算。
- 賽程源冇列到當日賽事；讀得到賽程就照 I226 逐場確認。快照資料夾有嘢都唔算。

`dormant` 本來就係 `job_freshness.py` 同自動維修識得嘅健康狀態，冇加新狀態。

## 第三輪（第二輪覆核之後）

先合併咗最新 main，冇衝突。覆核七點逐項：

| 項目 | 處理 |
|---|---|
| 1 夜班卡死每半個鐘重發 | **修咗**：訊息照講「開始咗 4.6 個鐘」，計指紋時將鐘數換走，同一次卡死只發一次。舊有嗰句「跑咗 X 個鐘仲未完」有同一個毛病，同一行一齊修。嚴重度表補咗 `interrupted`，同 `failed` 一樣 |
| 2 `giving up` 俾之後先完成嘅班遮住；`started_at` 冇驗 | **修咗**：改用開始時間比。`started_at` 要有、唔可以遲過完成時間；完成時間亦唔可以喺將來。揸住鎖嗰班自己失敗或者卡死，就照報紅，唔會因為「放棄」嗰行變返黃燈 |
| 3 退款優惠舊測試讀到真 log | **修咗**：成個測試檔自動隔離 `LOG_DIR`。放一份假嘅 12-24 正式班紀錄入 checkout 重現過：舊測試 3 條紅，新測試全綠 |
| 4 `steps` 型別；快照資料夾係捷徑 | **修咗**：`steps` 唔係一列物件就當未確認；快照資料夾係 symlink 就唔當「冇開過」 |
| 5 抽樣日期 | **修咗**：只有冇呢欄、`null` 同空字串先當「冇日期」；`0`、`false`、`[]`、`{}` 同唔存在嘅日子（例如 2026-99-99）都會停 |
| 6 快照標記有 NUL | **唔成立**：Python 3.9、3.11、3.12、3.13 逐個試過，`Path.is_dir()` 遇到 NUL 係回 `False`，唔會拋 `ValueError`，所以本來就會報 `SnapshotArchiveOffline`。冇改 code，加咗一條測試守住（舊 code 都係綠） |
| 7 sqlite 線程檢查 | **修咗**：刪咗 `check_same_thread=False`，第日有人多線程用會即刻報錯。而家嘅追蹤表係邊個線程載入就邊個線程用，唔受影響 |

除咗第 6 點，每項嘅新測試都喺舊 code 上面跑過係紅，改完先綠。

## 測試結果原文（第三輪）

```
nba_daily_auto/tests                    1086 passed, 1 skipped, 1 warning, 47 subtests passed in 51.02s
job_freshness＋self_repair*             357 passed in 17.77s
data_health*＋offload*                  1 failed, 94 passed, 16 skipped in 10.54s
tennis-wong-choi/tests                  1 failed, 1017 passed in 99.82s
raw_golden＋wongchoi_paths              16 passed in 31.19s
ruff（指定規則）                                       All checks passed!
```

兩條紅喺原版 main 一樣紅：`test_data_health_daily.py::test_au_evening_analyse_discovery_and_missing_run`、
網球 `test_round_backfill_copy.py::test_db_guard`（要 `/private/tmp`，雲端 Linux 冇呢個路徑）。
第二輪嘅新測試喺第一輪 code 上面有 14 條紅，改完變綠（其中一條係測試自己寫錯，已修正）。

## 未驗到

- 冇真 `NBA_Market_Eval` 帳、真賽果庫、真 run log、macOS launchd。
- 冇跑全套 `./檢查.sh`。

## 本機要跟進

1. 用 12-24 晚嘅真 run log 核對：21:00 正式班嗰份有冇 `freshness_role: production` 同 `reason: no_nba_games`；之後冇賽事嘅晚上，Bet Return 應該寫 `dormant`。
2. 用真帳跑一次三分評估：`3PM_BB` 進度要同改之前一樣；如果報 JSON 錯，即係真係有壞行。
3. 確認本機 Python 嘅 sqlite 有 `json_valid`：`python3 -c "import sqlite3; print(sqlite3.connect(':memory:').execute('select json_valid(1)').fetchone())"`。
4. 上線後第一晚 21:00 跑完，睇 `tennis_night_status.json` 有冇寫到，再跑 `job_freshness.py --classify tennis-wong-choi.night 0`。
5. 下次重新抽香港樣本前，先確認舊賽果檔冇「冇 `results`」嘅合法場次；有就會停低講邊個檔。

## 要 Kelvin 決定

冇。第一輪問「要唔要加一班正式班」係建基於錯嘅推斷，收回。
