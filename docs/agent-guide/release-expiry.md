# 發佈過期、排隊同舊 manifest 點處理

> 由 `AGENTS.md` 逐字搬出（2026-12-23，瘦身）。**效力同 `AGENTS.md` 一樣**；同主檔有衝突以主檔為準。

**發佈過期點處理**：自動批准（2026-10-10 授權嗰條路）而家會自己處理大部分過期 ——
main 期間改嘅檔同今次範圍**冇重疊**（`docs/experiments/INDEX.md` 係 union merge，唔計）就喺臨時
worktree replay 去新 main、對**新 SHA** 重跑完整 gate 先 merge，最多 3 次；結果會有 `replayed_from`。
有重疊、replay 唔乾淨、或者 gate 失敗，就照舊停低。停低嘅時候（`approval expired`／`origin/main
changed while approval gate was running`）**唔好人手開新分支重做** —— 咁做會留低一份永遠 pending
嘅舊 manifest。用 refresh：

```bash
C=.agents/skills/central_wong_choi/scripts/central_wong_choi.py
python3 $C refresh --commit <過期嗰個 SHA> --actor <你> --dry-run   # 先睇
python3 $C refresh --commit <過期嗰個 SHA> --actor <你>             # replay 去新 main + 重新 gate + 舊 manifest 自動 superseded
python3 .agents/skills/central_wong_choi/scripts/auto_approve_release.py --commit <新 SHA>
```

要在乾淨 worktree 跑（refresh 會 checkout 同 cherry-pick）。replay 唔乾淨 = 真係撞咗檔，要人手處理。
批准鎖而家會**排隊**：另一個 release 揸住鎖時，`./保存.sh` 會印「⏳ approval lock busy — queued」
然後等（預設最多 3 個鐘，`WC_RELEASE_LOCK_WAIT_SECONDS` 可改），等到之後 main 郁咗就自動 replay。
所以 `./保存.sh` 有時會跑得耐 —— 要放背景跑，唔好當咗佢死機。真係等到逾時先會報
`another automatic release is running (holder …)`，訊息入面有揸鎖嗰個 release 同續做嘅指令
（`auto_approve_release.py --commit <SHA>`，manifest 仲喺度，唔使重做）。揸鎖紀錄喺
`~/WongChoiData/WongChoiControl/auto-release.lock.json`。
已經被取代、內容已經喺 main 嘅舊 manifest，用 `python3 $C reject --commit <SHA> --actor <你> --reason "superseded: …"`
清走，reason 寫明取代佢嘅 commit。量度同後續改善方案：`docs/plans/2026-10-21-release-expiry-fast-path.md`。
