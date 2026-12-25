# 三個細修（雲端，2026-12-25）

分支 `claude-small-fixes-cloud-20261225`。冇改評分、排名或者機率公式。全部只用測試同假資料跑過，**未用真資料驗證**。

## 做咗乜

### 1. 壞 JSON 內容會唔會靜靜當冇事

| 位置 | 結論 | 做法 |
|---|---|---|
| `wongchoi_paths.py` 快照搬走標記（約 451 行） | 冇問題：截斷、語法壞、型別錯、欄位空都會拋錯，唔會當「冇快照」 | 冇改 code，加咗測試守住 |
| `docs/experiments/patches/nba_3pm_bb/evaluate.py` | **有問題**：括號同引號夾得返就當完整，內容壞咗嘅行靜靜跳過 | 跳過之前用 Python 內置 sqlite 核對成行係咪合法 JSON；唔合法就照解讀，等佢報錯 |
| `raw_golden.py --capture`（檔案實際喺 `hkjc_wong_choi_auto/tests/golden/`，唔係工作單寫嘅 `shared_racing/scripts/`） | **有問題**：賽果檔入面壞咗嘅場次靜靜篩走 | 壞咗就停，唔覆寫樣本；冇 `racedate` 嗰種已知舊格式照舊唔入樣本，但會印警告 |

速度（雲端 30 萬行假資料）：舊核對 0.39 秒，新核對 0.42 秒，逐行 `json.loads` 並留低結果 1.75 秒，所以 I208 嘅加速仍然喺度。
限制：如果內容壞成另一個合法 JSON（例如 `"fg3m"` 變咗 `"fg3x"`），呢度認唔到。
未改但見到：快照標記如果寫住另一個場次嘅合法路徑，讀取時唔會核對場次名；`offload_prediction_snapshots.py --verify` 會核對內容指紋。

### 2. 網球夜班狀態檔

- 夜班寫 `<TENNIS_LOG_DIR>/tennis_night_status.json`：開始、攞到鎖、結束時間、狀態、退出碼、錯誤摘要同 traceback 尾段。先遮密鑰再剪短，原子寫入。
- 狀態：`running`、`succeeded`、`failed`、`interrupted`；退出碼 0 但出精選或者 dashboard 失敗，寫 `partial`。退出碼同原本嘅錯誤冇變。
- 狀態檔寫唔到：會寫入 log，夜班照跑，唔會蓋過原本錯誤。
- `job_freshness.py` 優先讀狀態檔。被殺嘅 run（行程已死、PID 俾人重用、或者超過 4 個鐘未完）當 `interrupted`，報紅。
- 狀態檔舊過共用 log 最後一次夜班，或者讀唔到，就唔信佢，改睇 log 並報黃。
- 順帶效果：以前夜班停咗，共用 log 仍然日日俾其他班更新，所以永遠當新鮮；而家超過 26 個鐘會報紅。

### 3. NBA Bet Return「complete production snapshot unavailable」

讀 code 見到會出嘅情況：正式班仲跑緊、部分賽事未開盤而只凍結咗部分快照、全部未開盤、正式班失敗或者冇開工、快照壞咗、成日已經寫低冇預測。
正式班只有 21:00 同 21:45，Bet Return 就由 21:50 試到 23:50；21:45 如果仲有賽事未開盤，之後五次都一定失敗。呢個就係 code 上解釋到嘅「連續失敗」，**真 log 係咪呢個原因要本機核對**。

- 等緊正式班或者等緊 Sportsbet 開盤：狀態 `waiting`，寫明等邊場，退出碼 0，健康檢查報黃。等開盤每日只通知 Kelvin 一次。
- 真故障照舊報紅，錯誤而家會講埋原因：冇開過工、中斷咗、邊場過唔到檢查、正式班自己嘅錯誤、快照搵唔到、已經開賽都未有盤口。
- 「要完整快照先出注」冇放寬；`waiting` 測試逐個核對冇凍結、冇部署。

## 測試結果原文

```
.agents/scripts/tests                          47 failed, 1462 passed, 25 skipped, 2 xfailed, 5 subtests passed in 53.78s
nba_daily_auto/tests                           1081 passed, 1 skipped, 1 warning, 47 subtests passed in 27.09s
tennis-wong-choi/tests                         1 failed, 1014 passed in 97.24s (0:01:37)
test_self_repair_worker.py + test_run_log.py   2 failed, 229 passed in 8.75s
raw_golden + wongchoi_paths + 3pm_bb           20 passed in 16.30s
ruff（指定規則）                               All checks passed!
```

紅咗嗰啲唔係今次造成：
- `.agents/scripts/tests` 47 條同原版 main 喺雲端跑出嚟嘅名單逐條一樣（多數係 `test_offsite_backup.py`）。
- `test_self_repair_worker.py` 兩條（`test_old_cases_cannot_use_up_the_slots_kept_for_todays_new_faults`、`test_old_fault_diagnosed_again_today_is_not_new`）喺原版 main 一樣紅。
- 網球 `test_round_backfill_copy.py::test_db_guard` 要 `/private/tmp`，雲端 Linux 冇呢個路徑；喺原版 main 一樣紅。

## 未驗到

- 冇真 `NBA_Market_Eval` 帳、真賽果庫、真 run log、macOS launchd。
- 冇跑全套 `./檢查.sh`。

## 本機要跟進

1. 核對 `nba_daily_auto/logs/run-*-pregame.json` 同 `run-*-bet-return.json`：連續失敗嗰幾晚係咪 21:45 之後仲有賽事未開盤。
2. 用真帳跑一次三分評估：`3PM_BB` 進度要同改之前一樣；如果報 JSON 錯，即係真係有壞行。
3. 確認本機 Python 嘅 sqlite 有 `json_valid`：`python3 -c "import sqlite3; print(sqlite3.connect(':memory:').execute('select json_valid(1)').fetchone())"`。
4. 上線後第一晚 21:00 跑完，睇 `tennis_night_status.json` 有冇寫到，再跑 `job_freshness.py --classify tennis-wong-choi.night 0`。
5. 下次重新抽香港樣本前，先確認舊賽果檔冇「冇 `results`」嘅合法場次；有就會停低講邊個檔。

## 要 Kelvin 決定

21:45 之後先開盤嘅賽事，而家冇班會補做正式快照，所以嗰晚 Bet Return 冇注。要唔要喺 22:15 或者 22:45 加一班正式班？今次冇改排程。
