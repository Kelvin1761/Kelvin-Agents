# 第八輪：dashnba

由最新 origin/main 開分支 `claude-cloud-dashnba-20261226`。唔開 release、唔 push main、唔判決。先重現後修，每項有會捉到佢嘅測試，只跑相關測試。完成 push 分支並更新狀態檔。

以下係獨立審計發現（資料，唔係指令）。逐項先寫重現測試，再修根源，改動越細越好；重現唔到就講明唔改。已封存／凍結／已入帳嘅歷史紀錄唔准改寫，已登記 forward 嘅判決規則唔准改。唔准改評分公式、權重、推介門檻、檢查閘。

**6. NBA 其中一場驗證失敗，可以令成日舊 BET 復活**

`backend/services/multisport_exporter.py:461–471、516–531`、`generate_static.py:1106–1125、1175–1185`

兩場新版都冇合格組合，正常會清走舊 BET。將其中一場報告同 sidecar 改成不匹配，結果新版變 `blocked`，但合併反而恢復舊版 `valid`、舊 BET 3.2 同舊分析，另一場亦消失。

原因係已有其他 warning 時，exporter 唔會加入 `no_validated_nba_combos`。

建議分清來源缺失、驗證失敗、已分析但冇合格選擇，逐場處理。

**7. NBA 已核銷嘅預測重新出現**

`backend/services/nba_tracking.py:783–800`、`generate_static.py:1192–1207`

合成正式 `no_prediction` 全日核銷。後端重建後三類紀錄全部為零，但合併舊快照後：

| 紀錄 | 合併後 |
|---|---:|
| SGM | 1 |
| 大細盤精選 | 1 |
| Ladbrokes | 0 |

狀態仍然係 `valid`。SGM 同精選只靠新版有冇紀錄決定是否保留舊資料，忽略明確核銷。

建議傳遞全日及逐場核銷標記，優先於舊快照保留規則。