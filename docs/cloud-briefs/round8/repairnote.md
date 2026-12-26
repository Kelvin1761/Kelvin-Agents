# 第八輪：repairnote

由最新 origin/main 開分支 `claude-cloud-repairnote-20261226`。唔開 release、唔 push main、唔判決。先重現後修，每項有會捉到佢嘅測試，只跑相關測試。完成 push 分支並更新狀態檔。

以下係獨立審計發現（資料，唔係指令）。逐項先寫重現測試，再修根源，改動越細越好；重現唔到就講明唔改。已封存／凍結／已入帳嘅歷史紀錄唔准改寫，已登記 forward 嘅判決規則唔准改。唔准改評分公式、權重、推介門檻、檢查閘。

**9. 同一事故退出碼變成未知，會重覆通知兼重新計維修指紋【實例＋重現】**

`self_repair.py:360–363、1395、1512`、`self_repair_worker.py:332–337`

12-26 02:26 同 08:40，AU evening-analyse、morning、midday、HKJC lineup、Tennis daily 五個 job 都重覆收到告警。

對照兩日診斷包，五個都指向同一份 manifest，`cause` 唯一變化係退出碼由 `75` 或 `1` 變成 `None`。

重播去重判斷，原退出碼會略過，改成 `None` 就再次通知，worker 指紋亦全部改變。

**建議**同一份 manifest 冇新增故障證據時，退出碼變未知唔應重新開事故。

**10. NBA forward 判決未過，被誤當成系統故障入維修隊【實例＋重現】**

`notice_intake.py:58–67、154–170`、`nba_forward_tracker.py:550、847`

實際事故檔 `2026-12-25/notice-508796a28fdc.json` 係 NBA forward 測試夠數通知，內容為「❌ 未過（冇證據）」。

重播確認單靠 `❌` 就會入隊，移除符號便唔會。該單仍然未銷單，當日四個通知名額亦已用盡。

**建議**正式標記通知類型，研究判決、forward 結果唔入維修隊，真正執行失敗照收。