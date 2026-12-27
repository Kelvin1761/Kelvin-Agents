# 2026-12-26 網球揀注／發佈／結算審計（Gemini 只讀審計跟進）

只記錄**唔准直接改**（會改到結算／歷史帳或者 forward 判決統計）同埋未完成嘅項目。第 1、5 項未以真實資料驗證。

## 第 1 項：BSD 賽果 p1/p2 冇按名對齊 player_a/player_b（真，只記錄）
- 證據：`settle/results.py` 嘅 `_result_score_json` → `_score_from_bsd_raw(raw)` / `_bsd_stat_payload(raw)` 直接當 `p1`=player_a。
  BSD raw 係 provider 原始行（`player1_*`／`player2_*`，`bsd_tennis_provider.py:150-172`）；`matches` 可以由 sportsbet 建立
  （`source_provider='sportsbet'`），主客次序未必同 BSD 一樣。ESPN 路徑（`_score_from_espn_raw`）就有按名對齊。
- 影響：只喺 `TENNIS_PROVIDER=bsd_tennis` 先會行（repo 預設係 `mock`，生產 `.env` 唔喺 repo，**未證實**有冇開）。
  開咗嘅話，局數／盤數／ace／雙誤會倒轉，令讓局、讓盤、首盤、ace、雙誤 prop 結算錯，或者製造假嘅來源衝突 → 改到歷史帳，所以唔改。
- 點量度：唯讀查 `match_results WHERE json_extract(score_json,'$.source')='bsd_sets_detail'`，同時查 `bsd_sets_detail` 及 resolver 寫入嘅 `bsd_tennis_resolver`，與同場 ESPN／TML 局數比較。一般匯入嘅 `raw_response_id` 可能係 NULL，未必能還原原始球員次序；要另外核對可取得嘅原始資料，查到零行或者無法對名都唔能證明冇影響。
- 修法建議（要批）：傳 `match` 入兩個函數，用 `same_player_name` 對齊，對唔上回 `None`；已入庫嘅錯行要另外決定點處理（唔准刪）。

## 第 5 項：`elo_forward.comparison()` 冇剔一致退賽／walkover（真，只記錄）
- 證據：`select/elo_forward.py` 全檔冇讀 `score_json`；`conflicting_result_matches` 唔攔各來源一致嘅 `retired`／`walkover`。
- 影響：EXP-20261224-38 嘅 600／1500 判決場數同 Δlog-loss 會包埋 walkover／中途退賽。預先登記文件冇寫明計唔計，
  收窄口徑等於改判決規則，所以唔改。
- 點量度：同一個 `since` 行兩次 `comparison()`：原樣一次、剔走 `retired`/`walkover`/`incomplete_scoreline` 一次，報
  `n`、`delta`、CI 嘅差。要 Kelvin 決定口徑之後，先更新實驗文件同 code（要喺判決點之前定）。

## 第 2 項附註（已修部分以外）
- `featured.record` 被全域 UNIQUE 擋咗嘅注會食咗當日名額同埋留低 rank 空位。補返名額會改到揀注，所以唔改；如要處理，要當新規則。
