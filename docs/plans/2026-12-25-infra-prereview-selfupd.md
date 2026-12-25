# 預先檢查：生產版自動更新唔好喺排程中途換 code（第 3 批）

- 分支：`claude-cloud-selfupd-20261225`，由 `claude-wip-selfupd-r8-20261225` 套落最新 `origin/main`（`e009240`），冇衝突。
- 呢份只係雲端預先檢查，**唔算正式獨立覆核**。返網後照規矩由本機總指揮安排獨立覆核先可以發佈。
- 範圍：`wongchoi_self_update.py`、`release_automation.py`、`run_au_daily_schedule.sh` 同兩個測試檔。冇掂評分、檢查閘、launchd。

## 搵到同修咗

| # | 真實會點出事 | 點修 |
|---|---|---|
| 1 | 部 Mac 瞓醒，幾個排程同一秒開。第一個換緊 code，第二個攞唔到更新鎖就**即刻照開工**，讀到一半舊一半新嘅 code，正正係呢批想避免嘅事 | 攞唔到就等，最多 150 秒，逾時先照舊跳過用現有版本。等過嗰個唔再 fetch（人哋啱啱 fetch 完），斷網時唔會逐個排隊等逾時 |
| 2 | 澳洲 wrapper 自己嗰兩句 `git fetch`／`git merge` 冇揸更新鎖，可以同其他 wrapper 撞；其他 wrapper 亦睇唔到佢換緊 code | 新增 `--locked ROOT 指令…`，澳洲兩句都經佢行，用同一把鎖；順帶 fetch 而家有 120 秒逾時（以前冇） |
| 3 | 等 12 個鐘嘅起點記錄從來冇人清。延後過一次、順利換咗版，幾日後發佈退返舊版，會攞返幾日前嘅起點，即刻當「等夠」，中途換 code | 冇班跑緊、或者已經追上最新，就清走記錄 |
| 4 | 搵澳洲／香港即場把鎖只認平台標記檔。引擎其實仲會退返總資料根（`SETUP.md` 寫明平台標記係可選），冇標記就**靜靜當冇人跑** | 次序改到同 `wongchoi_paths.py` 一樣；都搵唔到就出一句警告 |
| 5 | 香港 weekly-forward 同 L200C 回放喺主排程鎖**外面**跑，各自有鎖，漏咗喺名單 | 加入 `hkjc_weekly_forward`、`hkjc_l200c_forward` |

第 4 點嘅副作用：發佈時 `_wait_for_schedules` 等澳洲班都用同一個函數，所以以前報 `unknown_locks` 嘅情況而家會搵到把鎖，會真係等（上限照舊一個鐘）。

## 睇過，冇發現問題

- 更新程式被殺：`flock` 由系統放返，下一個即刻做得到（有測試）。冇用 pid，所以冇 pid 重用問題。
- 延後記錄寫一半：讀唔明就當冇，仲有第二份；兩份都寫唔到就用未追嘅 commit 時間計。
- 高頻輪詢班令更新永遠輪唔到：由第一次跳過計，12 個鐘上限；新 commit 再嚟唔會重置，換過版本先重置。
- 時區：只用 epoch 秒，冇當地時間。時鐘倒退會由嗰刻重新計。
- macOS 冇 `flock(1)`、BSD 工具：全部用 Python `fcntl`，冇用 GNU 專用旗號。改動嘅 wrapper 係 zsh，唔受 bash 3.2 影響。
- 三個 Python 檔用 3.9 文法解析得過（Mac 嘅 `/usr/bin/python3`）；只驗到文法，冇真 3.9 跑過。

## 測試結果原文

新增 7 條測試（`test_scheduler_self_update.py`）＋1 條（`test_release_automation.py`）。先擺返舊 code 跑：

```
10 failed, 56 passed in 6.78s
```

10 條紅入面 2 條係環境問題（下面），1 條係舊測試 `test_a_held_lock_skips_instead_of_waiting` 要用新常數 `UPDATE_WAIT_SECONDS`（佢斷言冇改，只係將等候上限設做 0），其餘 7 條重現問題或者缺口。`test_a_killed_updater_...` 舊 code 都過，純粹防退步。

修完：

```
2 failed, 66 passed in 5.48s
```

剩低 2 條紅同改動無關：

- `test_checking_never_takes_the_schedule_lock`：雲端用 root 跑，`chmod 0` 擋唔住 root。改用非 root 跑成個檔：`49 passed in 4.31s`。
- `test_generated_hkjc_cache_survives_sync_and_rollback`：原版 main 一樣紅（冇 `.agents/scripts/` 資料夾）。

相關測試（wrapper、安裝、部署核對、引號、輸出解碼、資料健康）：本分支 `13 failed, 194 passed in 19.99s`；原版 main 同一批 `12 failed, 162 passed in 15.87s`。多咗嗰條就係上面 root 嗰條，其餘 12 條一模一樣（安裝測試 10 條、資料健康 1 條、cache 1 條）。澳洲排程四個測試檔兩邊都係 `49 passed`。

用真 `run_au_daily_schedule.sh`（zsh）＋臨時 repo（control plane 同網絡等候用假檔）行咗三次：

- NBA 揸住鎖：用現有版本開工（v1）。
- 其他 wrapper 揸住更新鎖：等到佢放，先換 code 再開工（v2，3 秒）。
- 攞唔到 origin：出警告，照開工，rc=0。

`ruff check --select F821,F811,F823,F701,F702,F706,F707,E9`：`All checks passed!`

## 未驗到

- **macOS 嘅 `F_GETLK` 查鎖**：雲端係 Linux，行嘅係另一條分支。本機一定要喺 Mac 跑 `test_scheduler_self_update.py`（入面有「查鎖唔可以掂把鎖」嗰段只喺 Mac 生效）。
- 真 launchd 同時喚醒、真排程中途更新。
- 生產 worktree 實際有邊啲 `.wongchoi_*root` 標記、網球 plist 嘅 `TENNIS_LOG_DIR`。

## 知道但今次冇郁

1. **發佈啟用（`release_activation._sync_checkout`）冇揸更新鎖。** 啟用換 code 嗰幾秒，啱啱開工嘅 wrapper 仍然有機會撞到。檔案唔喺今批範圍；建議下一批用返同一把鎖。
2. **git 換到一半被 `SIGKILL` 或者斷電**，會留低 `.git/index.lock`，之後每次更新都失敗，直到有人清。實測有呢個檔時，連續兩次都只出「fast-forward 失敗…工作區可能有未 commit 改動」，句子仲會誤導。呢個係原本就有嘅行為；唔應該自動刪鎖，建議健康檢查加一項報出嚟。
3. 查完鎖到換完 code 之間、同埋 wrapper 更新完到攞到自己 run 鎖之間，仲有好短嘅窗。窗細咗，但唔係完全隔離。
4. 中央工作（備份、覆盤、Colab 隊列）冇 run 鎖，唔會令更新延後，同 r8 原設計一樣。
5. 發佈等候只等 `hkjc`／`au`／`nba`／`tennis` 主鎖，唔等香港即場同網球抓價班。

## 建議發佈次序

- 其餘四批備份分支冇一個改到今批呢五個檔，所以次序唔受檔案衝突限制。
- 建議**排喺第 1 批（開鎖檔）之後、其他三批之前**：呢批一上，之後幾批發佈就少咗中途換 code 嘅風險。
- 啟用要揀冇排程跑緊嘅時段，因為呢批自己上線嗰次仍然係用舊邏輯換 code。
- 發佈前：Mac 跑齊兩個測試檔 → 正式獨立覆核 → `./檢查.sh`。上線後睇一次夜班 log 有冇「搵唔到…資料根」警告。

冇嘢要 Kelvin 決定。

## 第二輪：照獨立覆核意見修（2026-12-26）

上面第一輪嘅 `--locked` 同 `--should-defer` 已經拆走，以呢節為準。

| 意見 | 核實 | 點做 |
|---|---|---|
| 1 澳洲 wrapper 拆開攞鎖 | 啱 | fetch、比較、判斷延後、merge 全部由 `self_update()` 一次揸鎖做晒；wrapper 只叫 `--print-warning`，攞返警告交畀排程 |
| 2 強追之後冇清延後記錄 | 啱，重現到 | 清記錄改喺兩個位：merge 成功之後、同埋已經係最新。由發佈程式追上嘅，下一個 wrapper 開工就會清；如果中間冇任何 wrapper 開過工又即刻退版，舊記錄仍然會留低 |
| 3 用等咗幾耐估有冇 fetch 過 | 啱 | fetch 完將時間同成敗寫落鎖檔。等鎖期間有人 fetch 完就沿用佢個結果，失敗都會出警告；佢未做完就死咗，就自己 fetch |
| 4 逾時會爆錯、警告被吞 | 啱 | 兩個指令拆走就冇咗；wrapper 唔再 `2>/dev/null` |
| 5 git 失敗會寫壞延後記錄 | 啱 | `rev-parse` 失敗就拋錯，唔再將空字串當版本或者路徑；搵唔到 git 路徑就只用暫存位嗰份，12 個鐘上限照計 |
| 6 平台標記檔讀唔到會拋錯 | 啱 | 同 `wongchoi_paths` 一樣退返總資料根 |
| 7 查鎖測試守唔住 | 啱 | 改做由另一個程序揸鎖；Mac 上面有冇人揸住都唔准掂把鎖。「讀唔到要拋錯」獨立一條，唔再靠改權限，用 root 跑都驗到 |

知道但冇改：等更新鎖超過 150 秒時，澳洲排程同其他旺財一樣，只喺 log 寫一句就照開工，唔當警告。

**仍然要 Mac 驗**：跑 `test_scheduler_self_update.py`、`test_release_automation.py`（雲端行唔到 macOS 查鎖嗰條分支）；確認生產 worktree 有 `.wongchoi_data_root` 或者平台標記檔。
