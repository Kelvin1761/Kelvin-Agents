# 第三輪工作單（12-26）

次序：先做完第二輪。之後下面兩份，各開獨立分支 `claude-cloud-<名>-20261226`，由最新 `origin/main` 開。
兩份都屬 B 級（排程）：雲端只寫 code 同測試，唔判、唔發佈；本機用真資料驗、Neon 覆核。每份完成就 push 同更新狀態檔。
守則照 `docs/cloud-briefs/README.md`：唔改入分、唔放寬任何檢查、唔改 launchd plist。

- `au-retry.md`（I241）：動手前先確認 main 已有「澳洲夜更開工前等網絡」（`network_readiness.py` 有等候記錄）。未有就先做香港嗰份，因為同一批檔。
- `hkjc-lock.md`（I220）
