# EXP-20261210-01：AU 對手後續試閘與重複紀錄

狀態：未完成評估；並非已證實的表現改善，不作 KEEP／REJECT。

本 worktree 基線 `3a20c744` 已包含 `a10e5124`（2026-12-09）的修正：產生 Facts 時排除 trial／非正數名次，並以 `sb_horse_index._merge` 去重；已有測試 `test_problem_board_fixes.py`。本次沒有再改評分或提取程式。

2026-12-07 至 09 調查員 formline extraction_error 分別 15、12、26 條。新增合成案例重現 Viperstrike 試閘勝、Pac Fair First Start 重複勝、Desert Edge 試閘勝及非正數名次；情境按調查線索構造，日期及其餘資料並非原案逐字重建。與既有測試合共 29 項通過。

限制：缺場次號時現行去重僅在 First Start 前綴不同、名次及距離相同才合併；距離缺失的疑似重複會保留，因不能確認同日同場是否同一場。非正數名次目前是剔除整筆，而非保留賽事、名次設缺值；實際含義須總指揮決定。試閘／重複源頭修正不會自動改寫歷史 Facts 文本。

基線 AU golden 120 匹一致，這是現行版本對既有 golden，不是修正前後比較。`au_dump_engine_leaves.py` 讀已存 Facts、會掃整個 archive，並無 dev-only 參數；直接跑既無法重建修正後對手資料，亦可能觸及禁用的 holdout。因此未跑功效預估、dev／時間 fold、Gold／Good／ranking／市場尺，沒有變化數字；亦未跑 leakage audit、未做 Sol 獨立覆核。需先設計只處理 dev、以當時可用對手索引重建 Facts 的配對重播，再依合約量度。無 `--record`／calibrate；未讀 holdout 做評估。

驗證命令：`PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -q .agents/skills/au_racing/au_wong_choi_auto/tests/test_formline_recent_cases.py .agents/skills/au_racing/au_wong_choi_auto/tests/test_problem_board_fixes.py .agents/skills/au_racing/au_wong_choi_auto/tests/test_sb_horse_index.py`。
