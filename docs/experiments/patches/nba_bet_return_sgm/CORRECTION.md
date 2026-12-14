# Bet Return SGM v1 forward 勘誤（12-15）

登記見 `nba_forward_tracker.py` 的 BR3／BR4。原 `_used()` 只按腿數、莊家、結算狀態篩選，沒有隔離注單 rule；現只接受注單 `rule == bet_return_sgm_v1`，缺失或其他版本不入樣。以 2026-12-15 當時紀錄重算：舊 BR3 5 日／5 注、新 BR3 5 日／5 注；舊 BR4 4 日／4 注、新 BR4 4 日／4 注；兩者均未達各 200 注。void、pending 不計。門檻不變；未做判決。
