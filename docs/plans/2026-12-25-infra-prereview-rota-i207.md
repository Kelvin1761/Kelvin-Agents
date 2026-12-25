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
