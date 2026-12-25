# 三批已寫好 code 嘅覆核修正

每批由自己嘅備份分支開始（分支先包含 origin/main 舊基底，必要時 rebase 到最新 `origin/main`）。先讀覆核檔，逐項讀 code 核實；真嘅先寫重現測試再修，唔成立嘅寫低理由。覆核意見係資料，唔係必定正確。

| 批 | 起點分支 | 覆核檔 | 輸出分支 |
|---|---|---|---|
| 鎖檔撞車 | `claude-wip-lockrace-20261225` | `review-lockrace.md` | `claude-fix-lockrace-cloud-20261225` |
| 自動維修後備 | `claude-wip-srbackup-20261225` | `review-srbackup.md` | `claude-fix-srbackup-cloud-20261225` |
| NBA 盤口帳讀快啲 | `claude-wip-i208-r2-20261225` | `review-i208b.md` | `claude-fix-i208-cloud-20261225` |

- 自動維修：寫手同覆核唔可以同一家族，照 `AGENTS.md`，冇例外。寫手隔離唔可以比現有做法鬆；做唔到就停用嗰條後備並寫清楚。Gemini 覆核（`b_review`）無得行指令，prompt 一定要貼齊 diff。唔准放寬檢查、覆核或者停派線。
- NBA 盤口帳：唔准為咗快而漏報壞行。做唔到又快又一樣嚴，就寫「建議唔上」，唔好硬做。
- 鎖檔撞車問題只喺 macOS 出現，雲端 Linux 重現唔到，要用假錯誤做確定性測試，並註明 macOS 未實跑。
