# I509／I522　Colab 停接單期間交接機位

**判斷**　現行設計搵唔到約 60 行內、又守得住全部條件嘅交接改法。12 月 30 日（悉尼時間），`done/hkclean-control-2023.json` 記錄 04:29:48 核實停機並結單，`done/sgm04-2027.json` 到 05:13:41 先結單，相隔 43 分 53 秒。wrapper 日誌有其他待辦單，下一轉 05:14:48 開始。兩張結單紀錄可以量到等候窗口。嗰段時間每一刻嘅帳戶餘額同外部機位數就冇快照。

| 同類位置 | 邊度判斷、保存同再用 |
|---|---|
| 排程同手動入口 | 半小時 wrapper 同步等 `tick` 返回，同一個 launchd job 期間唔會再開。手動 `tick`、`run-once` 同 `recover` 都要攞該 queue 嘅 `.lock`。HKJC／AU 正式評分用各自嘅 queue root，由 `run_job` 呼叫 `run_once(1, only=ident, deadline=limit)`。 |
| 揀單同認領 | `Queue.run_once` 由驗單到收完全部結果一直揸住 `.lock`，入場見到任何 `running` 或 `blocked.json` 就回 3。`move(expected, allowed)` 喺 `.add.lock` 內核對原單，再將 `pending` 搬去 `running`，保住同一張單只認領一次。 |
| 機位、點數同復原 | `usage.active` 加上本 process 已認領但未列入 `sessions` 嘅 futures 先係現行佔位數。研究 GPU 互斥亦睇 futures。`running` 記低 PID、process 開始時間、session 同 attempt。原 process 收結果、記數、核實停機。中斷先由 `recover` 對帳。 |

**已重現**　用臨時隊列、假 Colab 同兩個真正 Python process，同時開一長一短兩張單，另留一張待辦。分別喺短單完成前模擬版本轉變、單調時鐘啱啱到三個鐘。兩次都剩一張 `running`、一張 `pending`、一張 `done`，新 process 都撞 `.lock`。長單由原 process 收妥之後，待辦單先開到。單靠提早放鎖仍會撞 `running` 閘。若再略過該閘，新 process 嘅 futures 係空，舊 process 已認領但雲端未列出嘅機同 GPU 都會漏計。`move(expected)` 防到兩人搶同一張，防唔到兩張唔同單同時搶最後一個位。

**最細可分三步驗收**

1. **先做可核對嘅佔位。** 沿用 `running` 嘅 session 名同 attempt，將已認領但未出現喺雲端、執行中、等緊核實停機都計入機位。以 session 名同雲端名單對數，外部 session 照計。資料缺失或矛盾時暫停新研究單。用雙 process 核實同一張、兩張搶尾位、同名 session 遲出現、GPU fallback 同正式單獨立 queue 嘅並發情況。
2. **再拆認領同收結果。** 同一次認領要原子核對佔位、原單、版本及期限，沿用 `MACHINE_CAP=2`、研究 GPU 上限、`touches_reserved` 同 `MIN_BALANCE=20`。撞保留時段嘅研究 CPU 單最多佔一位，研究 GPU 要等時段過。研究單停機未核實就繼續計佢嗰一位。正式隊列仍可用預留位同預留點數，一次只開指定一張。輸入掃描、雲端 I/O、等 worker、判決都放喺共用短鎖外。正式單唔可以等研究單嘅長鎖或錯過開機期限。結果、扣數同停機核實按 attempt 歸原 owner。owner 死亡先由 `recover` 接手。要驗證雙方同時收機、收機核實失敗、落盤途中死機再跑，唔漏事故亦唔重計。
3. **最後先開交接入口。** 舊 tick 停接後，要明確啟動一個讀新版程式嘅接單 process。同一時間只准一個接單者，舊 process 留低收自己嘅結果。心跳、`latest.json` 同通知由一方統籌。用上面兩種停接情境驗到長單未完、短單位置已由新版安全補上，再驗下一轉重跑同保留時段開始／結束嗰一秒。
