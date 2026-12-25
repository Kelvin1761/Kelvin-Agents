# 預先檢查：每週輪值成績單（第 4 批）同 Colab 壞單隔離（第 5 批）

呢份只係雲端預先檢查，**唔算正式獨立覆核**。返網後照規矩由本機總指揮安排獨立覆核先可以發佈。評分、機率、檢查閘、launchd 全部冇掂。

## 第 4 批：每週輪值（`claude-cloud-rota-20261225`）

來源 `claude-wip-rota-r8-20261225`，套落最新 `origin/main`（`e009240`）。後端八個檔全部套得到；**dashboard 頁面撞咗，今次冇套**（見下面）。

### 搵到同修咗

| # | 真實會點出事 | 點修 |
|---|---|---|
| 1 | 程式有 120 秒上限，超時由系統即刻殺咗自己。殺咗就冇機會報錯，所以如果每轉都超時（例如外置碟或者資料夾卡住），**一直冇成績單，又冇人知** | 開工前寫低 `_unfinished.json`，做完先刪。同一日連續兩轉未做完，第三轉就發一次警報（同原有警報共用「一日一次」） |
| 2 | 疊得太深嘅壞卡：檢查用嘅寫法同真正落盤嗰個唔同，Python 3.12／3.13 檢查會過、落盤會爆（3.9 冇事）。後果係每轉報錯，但唔會拖住其他卡 | 改為自己數層數（上限 20 層），唔再靠各版本 Python 嘅極限 |

第 2 點係原本測試喺雲端 3.12 同 3.13 紅咗先發現（`test_card_that_cannot_be_written_back_does_not_block_the_others`）。

### 睇過，冇發現問題

- 兩個行程同時出卡：有鎖，後嚟嗰個即走。
- 發到一半被殺：先寫「發送中」，之後當「結果不明」，唔重發；確定冇送到（DNS、拒絕連線、4xx）先下一轉再發。今日呢種斷網，返網後會補發，保留原本日期。
- 成績單檔寫一半：落盤係先寫暫存再換名；壞卡會重出，但唔再發。
- 悉尼夏令時同跨週：用日曆日期計，冇用「24 小時 = 一日」；問題板新鮮度用連時區嘅時間相減。
- 壞單唔會因為輪值排次序而爆：認唔到旺財就當「唔係主角」。
- `notice_intake` 只係唔收例行成績單（寄件人 `rota_card`）；出卡失敗用 `weekly_scorecard`，照入維修隊。

### 留低冇改（唔係 bug，或者超出呢批範圍）

- 部 Mac 成個星期六都熄機嘅話，星期日唔會補出「補跑」卡（設計寫明星期日休息）。
- 休季成個星期冇覆盤檔會列做「要查」，可能係假警報；資料健康嗰段會寫住休季。
- Telegram 如果次次都回 4xx（例如權杖過期），卡會每半個鐘試一次，最多七日，期間 dashboard 會標「未確認送到」。
- `test_colab_queue.py::test_domain_job_cannot_widen[extra3]` 會掃真 `/tmp`，隔籬有人開緊測試就偶然紅；main 本來就係咁寫。

### dashboard 頁面：一定要補返先可以發佈

- `static_template.html` 同 main 新嘅字體統一（`2ec2dafbd`）撞，所以連埋 `test_static_template.mjs` 嗰條測試都冇放入呢個分支。後端已經會輸出 `weekly_scorecards`，但**而家冇地方顯示**。Kelvin 規矩係睇得到嘅改動要有 dashboard 顯示，所以未補之前唔好發佈第 4 批。
- 等 `claude-dash-merge-cloud-20261225` 落咗 main，再喺最新 main 做：
  1. 攞返原改動：`git diff $(git merge-base origin/claude-wip-rota-r8-20261225 origin/main) origin/claude-wip-rota-r8-20261225 -- Horse_Racing_Dashboard/static_template.html Horse_Racing_Dashboard/tests/test_static_template.mjs`
  2. `renderLearningBoard` 入面：保留 main 嗰行 `nsCard`；喺佢後面加 `wsRows`、`wsCard` 兩行；`gapPanel` 嘅條件加 `|| wsCard`，格仔入面第一個放 `${wsCard}`。
  3. `wsCard` 入面嘅 `font-size:.85rem` 要改做 `font-size:var(--text-base)`，跟新字體標準。
  4. 跑 `node --test Horse_Racing_Dashboard/tests/test_static_template.mjs Horse_Racing_Dashboard/tests/test_style_tokens.mjs`，再用真資料睇一次畫面。

### 同第 2 批（自動維修後備寫手）點合

兩批都改 `notice_intake.py`，但唔同位置：第 4 批改頂部 `EXCLUDED_SENDERS`，第 2 批喺 `retryable` 前面加 `waiting_quota()`。已經試過將第 2 批備份套落呢個分支，冇衝突，邊個先都得。

- 建議第 2 批先落（影響自動維修，較急），第 4 批後落。
- 合完兩樣都要喺度：`EXCLUDED_SENDERS` 有 `'rota_card'`、檔案有 `def waiting_quota`。萬一撞咗，兩邊都保留，唔好二揀一。
- `retryable` 唔好改：第 4 批冇掂過佢。

### 測試結果原文（第 4 批）

新測試擺返備份版 code 跑（證明真係重現到）：Python 3.13 `3 failed, 76 passed`；3.12 `3 failed, 76 passed`；3.9 `2 failed, 77 passed`。修完之後：

```
test_weekly_scorecard.py + test_colab_queue.py（3.13）  279 passed in 12.96s
同上（3.12）                                            279 passed in 15.41s
同上（3.9）                                             1 failed, 278 passed in 15.05s   ← 掃真 /tmp 嗰條，見上面
test_learning_board_export.py                           21 passed in 0.35s
test_post_review.py + shared_wong_choi 揀咗相關嗰批      2 failed, 411 passed, 3163 deselected
```

最後嗰兩條紅（`test_self_repair_worker.py` 嘅 `test_old_cases_cannot_use_up_the_slots_kept_for_todays_new_faults`、`test_old_fault_diagnosed_again_today_is_not_new`）喺原版 main 都係紅，唔關呢批事。

### 未驗到（第 4 批）

- 冇真資料：未見過真正一張成績單，數字啱唔啱、句子順唔順都未知。返網後喺本機用臨時 control root 副本行一次，逐張睇。
- 冇喺 macOS 跑過：`SIGALRM` 殺行程、`fcntl` 鎖、zsh wrapper 只係 Linux 測試或者讀 code。
- 冇真發 Telegram。

## 第 5 批：Colab 壞單隔離（`claude-cloud-i207-20261225`，疊喺第 4 批上面）

查過歷史：`claude-wip-i207` 直接疊喺 `claude-wip-rota-r8` 上面，唔係舊版，所以冇退返 r8 嘅修正。呢個分支只多咗 `colab_queue.py` 同 `test_colab_queue.py`（同呢份文件）。

### 搵到同修咗

| # | 真實會點出事 | 點修 |
|---|---|---|
| 1 | 正式單用 `run_job` 指定淨跑一張。如果嗰條隊入面有另一張舊單壞咗，會令**正式單嗰次運行報失敗**：明明跑完都當失敗，或者未等到機位就即刻放棄。澳洲正式單見到失敗會直接拋錯。（香港、澳洲正式單各有自己嘅隊列，所以一般研究單唔會影響到，要嗰條隊自己有壞單先會中） | 淨跑一張時，隔籬張單壞咗照隔離照記錄，但唔計入呢張嘅結果；自己張單壞咗一定報失敗 |
| 2 | 仲有幾種壞法隔離唔到，照樣拖停成轉：嘗試序號係文字、標題有寫唔返落盤嘅字元、點數係幾百位數、GPU 單嘅時限係 NaN／無限大／超大 | 全部當壞單隔離，或者交畀原有驗證移去 `failed` |
| 3 | 寫完「壞單記錄」、未搬走原檔就死機，下一轉會再寫一張：通知兩次，點數計兩次 | 沿用上次嗰張記錄 |
| 4 | 餘額唔夠而手上仲有單跑緊，原本改成每分鐘試一次；資料夾輸入（上限 1.2GB）會每分鐘成個重掃 | 餘額唔夠就每張只試一次。讀唔到用量同冇機位照舊會再試 |
| 5 | 「輸入冇變就唔再掃」會連正式單嘅開跑前時限檢查都跳過，亦冇計 manifest 檔。真正開機前 `colab_job` 仲有兩次檢查，所以唔會真係遲開，但會白白用咗一次嘗試 | 正式單一律每次重新驗 |
| 6 | 完成／失敗／跑緊嘅記錄檔壞咗，隊列照停（刻意保留，因為可能仲有機開緊），但警報冇講邊個檔 | 警報寫明檔名，例如 `done/odd.json` |

### 睇過，冇發現問題

- 壞單唔會無聲消失：原檔喺 `quarantine/`，`failed/` 有原因，每張通知一次；通知發唔到下一轉會補發。
- 入隊同隔離用同一把鎖，入隊又係原子寫入，唔會將寫緊嘅單當壞單。
- 掃緊檔期間單被取消或者改咗：唔會照舊開。檢查同搬檔之間仲有極短空檔（兩步之間冇鎖），今次冇改。
- 讀 `failed/` 嘅其他程式（香港、澳洲正式單、每日維度、成績單）都受得住空嘅 `args`。

### 留低冇改

- **GPU 研究單時限太長會永遠排緊而冇人講**：正式時段之間最長空檔約 9 個半鐘，時限加 20 分鐘開機大過呢個數就永遠開唔到。main 本來就係咁，唔屬呢批；建議另開一張單，入隊時直接拒。
- 單檔冇讀取權限會照停隊列並報警，唔會隔離：如果係成個資料夾權限出事，隔離會將好單一次過搬走。

### 測試結果原文（第 5 批）

加咗 7 條測試共 13 個情況；用備份版 code 跑係 `13 failed, 217 passed`，全部重現到。修完之後：

```
test_colab_queue.py + test_weekly_scorecard.py（3.13）  309 passed in 18.27s
同上（3.12）                                            309 passed in 21.02s
同上（3.9）                                             309 passed in 19.22s
followup／next_steps／queue／job／weekly_scorecard      422 passed in 24.92s
au_tabicl_prerace／tabicl_prerace／replay               61 passed in 2.51s
test_au_tabicl_paper.py                                 49 passed in 4.28s
```

將每日維度、澳洲／香港模型單、三個 colab 測試檔擺埋一次過跑，會有 8 條紅（`8 failed, 146 passed, 1 skipped`）。原版 main 同樣跑法係一模一樣嘅 8 條，分開跑就全過，屬測試檔之間互相影響，唔關呢批事。

### 未驗到（第 5 批）

- 冇真 Colab：開機、斷線、讀用量全部係假嘅測試替身。
- 冇喺 macOS 跑過；冇用真隊列入面嘅舊單試過。**返網後第一件事**：將真 `colab_queue/pending/` 抄一份去臨時目錄，用 `job_problem()` 逐張試，確認冇好單俾人當壞單。

## 建議發佈次序

1. 第 2 批（自動維修後備寫手），同 `notice_intake.py` 有關，先落。
2. `claude-dash-merge-cloud-20261225` 落 main。
3. 第 4 批：由最新 main 重套，補返 dashboard 頁面同嗰條頁面測試，用真資料出一張卡睇過先落。
4. 第 5 批：最後落，要用第 4 批嘅 `weekly_scorecard.shallow`／`read`，所以唔可以單獨先上。

第 1、3 批同呢兩批冇改同一個檔（第 3 批試過合併，冇衝突）。發佈第 4、5 批最好揀 Colab 隊列冇單跑緊嘅時間；跑緊嘅話，舊一轉見到 code 變咗會做完手上嗰張就收手。
