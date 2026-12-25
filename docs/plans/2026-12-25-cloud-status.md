# 雲端總指揮狀態（2026-12-25）

雲端冇本機資料：以下全部只代表 code 同測試，未用真資料驗證、未發佈。

| # | 工作單 | 分支 | 狀態 | 測試 |
|---|---|---|---|---|
| 1a | review-fixes：鎖檔撞車 | `claude-fix-lockrace-cloud-20261225` | 完成；macOS 未實跑 | 普通用戶 43 passed（root 有 1 條假紅，main 一樣） |
| 1b | review-fixes：自動維修後備 | `claude-fix-srbackup-cloud-20261225` | 完成；Sonnet 寫手停用；未用真 Codex／Gemini 試，未做正式獨立覆核 | 642 passed、3 failed（雲端冇 `agy`，main 一樣紅） |
| 1c | review-fixes：NBA 盤口帳 | `claude-fix-i208-cloud-20261225` | 完成；真帳本未對 | 448 passed；1,500 份隨機帳本新舊 0 份唔同 |
| 2 | dash-merge | `claude-dash-merge-cloud-20261225` | 完成；只用合成資料睇過畫面，真資料未對、未做正式獨立覆核 | node 310 passed；Dashboard pytest 688 passed、18 skipped（總指揮重跑） |
| 3 | nba-sgm-eval | `claude-nba-sgm-eval-cloud-20261225` | 工具完成；未用真資料跑，新模型好唔好仍然未知 | 36 passed（總指揮重跑） |
| 4 | colab-detached | `claude-colab-detached-cloud-20261225` | 做緊 | — |
| 5 | small-fixes | `claude-small-fixes-cloud-20261225` | 完成；真 log／真帳未對，健康監察同排程部分要獨立覆核 | 相關測試檔 377 passed、0 failed（總指揮重跑） |
| 6a | infra-prereview：生產自動更新 | `claude-cloud-selfupd-20261225` | 預檢做完，修咗 5 樣；macOS 查鎖未驗，未做正式獨立覆核 | 66 passed、2 failed（1 條因 root，1 條 main 一樣紅） |
| 6b | infra-prereview：每週成績單、Colab 隊列 | `claude-cloud-rota-20261225`、`claude-cloud-i207-20261225` | 做緊 | — |
| 7 | au-blend（六份做完後先檢查） | — | 未開始 | — |

## 等 Kelvin 決定
- NBA：21:45 之後先開盤嘅賽事冇正式班補做，嗰晚 Bet Return 就冇注。要唔要喺 22:15 或者 22:45 加一班？今次冇改排程。**Kelvin 12-25 答：等對完真 log 先決定。**本機先對 log，再帶結果問佢。
- NBA 換底：有真結果先問（唔換／只顯示／影子單／試上線），選擇寫喺嗰條分支嘅 `docs/plans/2026-12-25-nba-model-swap-decision.md`。

## Kelvin 已決定
- 澳洲精選卡並排三個數（合併獨贏｜原有獨贏｜原有入位）：Kelvin 12-25 喺雲端對話答「三個數並排得」。本機請補入決定清單。

## 本機要跟進
- dash-merge：用真資料砌一次，對精選三關、退款首選、NBA 盈虧、綵衣同 Sportsbet 連結。香港發佈後要重跑一次先出位置 Q 過關。
- dash-merge：馬會收唔收位置 Q 過關仍未核實，落注前要查。
- selfupd：喺 Mac 跑 `test_release_automation.py` 同 `test_scheduler_self_update.py`。發佈啟用 `release_activation._sync_checkout` 未攞更新鎖，建議另開一批。
- lockrace：喺 Mac 連跑 `test_dev_pack_verifier.py` 幾次。
- i208：用真帳本對新舊 `build_tracking` 輸出。
- srbackup：用真 Neon 審一份約 5 萬字假 diff，確認讀得晒；升級前已喺 `self_repair/ready/` 嘅候選會轉做 `needs_opus`；`notice_intake.py` 同 rota 分支都有改，合併要睇。
- small-fixes：核對 NBA Bet Return 連續失敗嗰幾晚嘅 `run-*-pregame.json`／`run-*-bet-return.json`，睇成因係咪 21:45 仲未開盤；第一晚睇 `tennis_night_status.json` 有冇寫到；確認本機 sqlite 有 `json_valid`。網球夜班監察嚴咗，部分失敗會報紅。
- nba-sgm-eval：砌候選腳同報價檔（雲端冇 ledger，未寫砌檔程式），先跑 `run.py power`，填晒〔待填〕、獨立覆核、登記，之後先跑。12 月建議打完先開封。唔好再行 `nba_model_profit_20261224` 嘅 `profit.py confirm`／`lines.py … confirm`，佢哋唔識呢把 12 月鎖。
