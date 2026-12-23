# 系統總覽

舊「Antigravity Kit」嘅 agent 角色、slash workflow、LoL 同 LLM 分析 skill 已於 2026-12-23 剷走（要睇就用 git 歷史）。
規則真源係 [AGENTS.md](../AGENTS.md)，各旺財入口睇 [domains.md](../docs/agent-guide/domains.md)。

| 位置 | 用途 |
|---|---|
| `.agents/skills/au_racing`、`hkjc_racing`、`nba` | 各旺財引擎、排程同覆盤（網球喺 `tennis-wong-choi/`） |
| `.agents/skills/shared_racing`、`shared_wong_choi` | 共用評估、覆盤、發佈、自學同自動維修 |
| `.agents/skills/central_wong_choi` | 中央排程、安裝同 release |
| `.agents/skills/horserace_game_developers`、`game-development` | 賽馬遊戲 |
| `.agents/scripts` | 健康、備份、派工、清理工具 |
| `.claude/skills` | 改模型、查洩漏、派工、Colab 等現役 skill |

驗證入口：`./檢查.sh --quick`（改完即刻跑）、`./檢查.sh`（交嘢之前）、`./健康.sh`（資料同排程）。
