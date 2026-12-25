已完成對 diff 及相關後端／研究／呼叫上下文嘅唯讀覆核（冇執行 git、測試或改動任何檔案）。發現以下問題，其中 3 項高嚴重度、4 項中嚴重度、2 項低嚴重度：

### 高嚴重度

1. **港馬位置 Q 過關冇排除 `< 7` 匹馬場次，會揀中馬會冇開位置 Q 彩池嘅小馬場**
   - 位置：[ticket_display.py]、[ticket_display.py]、[ticket_preview.py]；對照 [qp_live.py]、[hkjc_benter_place.py]
   - 具體失敗情境：馬會 4–6 匹馬賽事只派頭兩名、唔開位置 Q（`QPL`）彩池，歷史核對腳本 `qp_live.py` 第 47 行亦明確排除 `len(ids) < 7`。但 `_hk_dist` 對 4–6 匹場一樣會計出理論 `dist["QP"]`，`attach_tickets` 第 439 行無條件放入 `leaders`，再交由 `qp_parlay` 按 `-sum(r['qp'])` 揀最高三場。小馬場 `sum(qp)` 遠高過 12–14 匹場（可高於 0.8–1.1），賽日只要有一場 5–6 匹分級賽／一二班賽事，佢幾乎必排頭位入選過關，除咗推錯冇得買嘅彩池，亦令過關預計命中率偏離已核對樣本。另注意：若只濾走 `< 7` 匹場而不調整第 447 行 `len(leaders) == len(runnable)`，全張過關會因有一場小馬場而被整張收起（應分開追蹤「完整核對場數」同「合資格 ≥7 匹候選場」）。
   - 測試缺口：[test_projection_fit_safety.py] 只用 7 匹馬測，未能發現 4–6 匹場會被揀入。

2. **港馬精選同試驗頁冇核對 `model_probability` 同 `hk_trial` 出自同一版已合併分數（機率來源不一致）**
   - 位置：[featured_picks.py]、[featured_picks.py]、[featured_picks.py]、[generate_static.py]、[generate_static.py]；對照 [hkjc_trial_model_feed.py]、[hkjc_trial_model_feed.py]
   - 具體失敗情境：
     1. 每次 `--from-snapshot` 發佈（AU／NBA／網球／改 code deploy），若舊快照入面港馬場次已有有效 `ticket_preview`（例如未套用 `Model_Blend` 嘅早版，或換騎／重評前版本），`_upgrade_open_projections` 唔會重刷該場 `horses` 同 `model_probability`；但 `generate_html` 會即時由磁碟最新 `Race_*_Logic.json` 重建 `hk_trial`。`judge()` 喺港馬分支只驗 `covers_field(active)`（`field_n == len(active)`＋總和接近 1）同馬號／馬名，**冇**核對 `other["blend_raw"]` 對 `horse["ability_score"]`（或 `rank_blend` 對 `horse["rank"]`），結果將磁碟新版 `current_raw`／`p` 同快照舊版（甚至未合併嘅）`model_probability["win"]` 混埋一齊判三關，開跑後仲會永久鎖定。
     2. 若賽卡已剔除退出馬並重算 7 匹 `model_probability`，而 `hk_trial` 仲係舊 8 匹 `Logic.json`（[test_featured_picks.py] 第 47 行甚至放行呢種組合），`judge()` 會將 8 匹場計出嘅 `current_raw`／`p` 混落 7 匹 `model_probability`。
     3. 第 181 行 `win_covers_field` 同樣冇同 `hk_trial` 對分數／名次，試驗頁（[static_template.html]）可能將新版 `rank_blend` 並排舊版 `model_probability.win`，甚至出現名次同勝率次序倒轉。

3. **港馬第 1 關將原始尺 `current_raw` 直接餵入顯示尺 `classify_gap`，違反合約兼同頁面／研究講法矛盾**
   - 位置：[featured_picks.py]、[featured_picks.py]、[featured_picks.py]、[test_featured_picks.py]、[test_featured_picks.py]
   - 對照證據：[leader_gap.py] 與 `#L77-L82`、`scoring.DISPLAY_SLOPE = 10/4.393 ≈ 2.276`（[scoring.py]）、[EXP-20261219-02.md]（顯示尺 ≥3 分覆蓋 73.9% 場次，明言「不能直接比較 raw 差」），對比 [featured.py]（`EXP-20261224-60` 寫 B 係現行 `leader_gap.py` 分差 ≥3，實際腳本係用未縮放 `d.raw`，只覆蓋 4.3/9.4 = 45.7% 場次）。
   - 具體失敗情境：`classify_gap(..., "hkjc")` 合約要求輸入**顯示分**並對 `summary.CLEAR_GAP = 3.0`（顯示分），而 `other["current_raw"]` 係**原始分**。直接傳入令實際門檻變成約 **6.83 顯示分**（比全站 `leader_gap`／`race_summary` 嚴 2.28 倍），寫入 `featured_pick["gap"]` 嘅亦係原始分差，但頁面（[static_template.html] 及 `#L7084`）仍然顯示「原有模型分數領先第二名 X 分」同「3 分或以上」——而全站港馬分數全部係顯示分，導致：① 顯示分拋離 5.5 分（原始分 2.4 分）嘅馬過唔到「3 分」關；② 過關寫「領先 3.2 分」但賽卡實際差約 7.3 分，違反「一樣嘢只准有一個標準」。
   - 測試缺口：`test_page_wording_matches_the_real_gates` 只測 `classify_gap(3.0, 0, "hkjc")` 同字串匹配，`hk()` fixture 又用似顯示分嘅 70.0／67.0 填 `current_raw`，證明唔到頁面講法同實際尺規一致。
   - **需總指揮拍板**：`EXP-20261224-60` 頁面引述嘅歷史數（港馬贏 31.2%、入前三 63.1%、每 $100 收 $80）正正係原始分差 ≥3.0 跑出嚟；若改用 `to_display_scale` 統一做顯示分 ≥3.0，嗰組歷史數要重算唔可以沿用；若保留原始分 ≥3.0 對齊歷史數，則唔應餵入顯示尺 `classify_gap`，頁面同 `gap` 顯示亦要清楚區分尺規。

---

### 中嚴重度

4. **`au_refund_export.late_scratched` 按悉尼「今日」截斷，午夜會漏掉仲跑緊嘅 WA 晚場同昨日已開跑場次**
   - 位置：[au_refund_export.py]、[featured_picks.py]
   - 具體失敗情境：
     1. 珀斯（AWST）慢悉尼（AEDT）3 個鐘（[ticket_display.py] 已有相關處理）。一場 `2026-12-22` WA 晚場到悉尼 `2026-12-23 00:05`（珀斯 21:05）仲有尾幾場未開跑，但 `match[1] >= today`（`"2026-12-23"`）即時跳過成個場次，令 `attach_featured` 當冇退出馬重判未開跑場次（開跑後鎖死錯誤結果），試驗頁退出馬亦會重新出現。
     2. 昨日（`2026-12-22`）若有馬喺上次判完後、開跑前臨場退出，昨日靠 `r.late_scratched` 喺前端隱藏（[static_template.html]）；過悉尼午夜後 `late_scratched` 唔再掃昨日、`attach` 先清 `late_scratched` 又保留舊 `featured_pick`，該退出馬會喺昨日分頁重新上榜。

5. **`featured_picks._started` 冇 `start_time` 時當「未開跑」照判兼覆寫已有賽前紀錄**
   - 位置：[featured_picks.py]、[featured_picks.py]、[generate_static.py]
   - 具體失敗情境：今次 diff 喺 `_read_race_start_times` 剔走 `None` 或超界開跑時間後，該場會冇 `start_time`（或舊快照有 `NaN`）。`_started` 回傳 `False`，導致：① 即使賽事已開跑／跑完，照樣判三關同寫 `judged_at = int(now)`，違反「開跑後唔再判」；② 若該場原本已有開跑前判過嘅 `featured_pick`，某轉時間表暫時缺咗佢嘅 `start_time`，`attach` 會直接覆寫舊紀錄；之後時間表回復時 `_kept` 見 `judged_at >= start_time`，原本有效嘅賽前紀錄會被永久清除。

6. **`ticket_display.au_fit` 借用舊日校準時略過 `key[2]`（code／golden／exclusions hash），放寬咗原本嘅版本相容檢查**
   - 位置：[ticket_display.py]、[test_open_projection_retry.py]、[test_open_projection_retry.py]
   - 具體失敗情境：原本 `test_read_only_daily_cache_checks_code_identity` 保證當 `au_exotic_probability._cache_key` 入面 16 個檔（包括 `exotic_probability.py`、`devig.py`、`au_exotic_probability.py`、排除名單）有改動時，唔會用舊 code hash 嘅校準。改動後，當日檔案因 `key[2]` 唔啱被拒之後，會即時落入 `back = 1..4` 迴圈，但迴圈只驗 `key[:2]`（日子同資料根）、完全無視 `key[2]`——生產環境幾乎日日都有前 4 日檔案，結果拒絕今日舊 code 檔後轉頭借用尋日同樣係舊 code（更舊數據）嘅檔，繞過咗版本閘。（舊測試只因 `tmp_path` 冇前 4 日檔案先照過。）另當日檔若已計完但 `status == "not_converged"`，亦會靜靜退返借舊日；迴圈內亦未檢查 `len(key) == 3`，且每次重算 `_cache_key(old, corpus)` 重覆讀 16 個檔計 SHA-256。

7. **`generate_static.py` 吞咗 `late_scratched` 失敗兼冇隔離 `attach_featured` 例外，損毀／舊快照可整冧成個發佈**
   - 位置：[generate_static.py]、[featured_picks.py]、[featured_picks.py]、[test_featured_picks.py]
   - 具體失敗情境：
     1. **錯誤被吞**：`late_scratched(AU_RACING)` 失敗時吞錯設 `late = {}` 並照跑 `attach_featured`，澳洲場次會喺唔知邊匹退出嘅情況下照判並寫 `judged_at`（開跑即鎖死錯結果）。
     2. **未隔離 crash**：`generate_html` 其他可選顯示都包 `try/except`，唯獨第 1411 行 `attach_featured(...)` 冇包；而 `featured_picks.py` 第 181 行 `covers_field([h for h in race.get("horses") or [] if _active(h)])` 喺 `try` 之外。若舊／壞快照有非 dict 嘅 `horse`（如 `[None]`）、非 iterable 嘅 `horses`，或非 dict 嘅 `model_probability`（`covers_field` 第 46 行 `p.get` 拋 `AttributeError`，唔喺第 48 行 catch 清單內），會直接整冧成個 dashboard build。`test_broken_race_group_does_not_stop_the_build` 冇測呢兩類形狀。

---

### 低嚴重度

8. **`au_refund_export._latest_scratched`／`late_scratched` 用字串比較 `captured_at`，非 ISO 壞字串或混合時區會排錯次序**
   - 位置：[au_refund_export.py]、[au_refund_export.py]
   - 具體失敗情境：同倉 [au_refund_pick.py] 同 [claw_sportsbet_form.py] 都用 `datetime.fromisoformat` 比較時間，呢度直接字串比較 `str(s.get("captured_at") or "")`。若有快照 `captured_at` 係非 ISO 壞字串（例如 `"unknown"`），字典序大過 `"2026-..."` 會蓋過有效快照（同 docstring「壞咗嘅快照略過」不符）；若將來／夏令時切換時混有唔同時區 offset（例如 `+00:00` vs `+11:00`），字串序會揀錯較舊快照（現有寫入路徑皆用本機 `astimezone().isoformat()`，跨時區暫屬防禦缺口）。另 `_latest_scratched` 唔似 `au_refund_pick` 限 `at < start`（未能單由 code 證實 `Odds.json` 會否寫入開跑後快照）。

9. **澳洲同分第一名順序依賴、2 日封存窗邊界、以及快照寫回缺少測試**
   - 位置：[featured_picks.py]、[generate_static.py]、[generate_static.py]、[generate_static.py]、[generate_static.py]
   - 具體失敗情境：
     1. 澳洲兩匹馬現有 `ability_score` 同分第一時，`order = sorted(rows, key=lambda r: -r["score"])` 視乎 `horses` 排列次序揀 `first`；若排先嗰匹唔係封存時最高 `engine_p`，第 129 行拋錯變 `status: "changed"`（誤報資料未對得上），調轉順序則回 `status: "no"`。
     2. [au_trial_model_feed.py] 只取最近 2 個封存賽日（`recent_days[:2]`），若罕有地同時存在 3 個賽日封存，今日未開跑場次會跌出 `au_trial` 變 `waiting`（日常晚更一般只封明日，未能單由 code 證實實際會出現三日並存）。
     3. `_retain_published_au_races`（第 900 行）處理取消場次時未順手 `pop("featured_pick")`（僅 `--json-only` 中間快照會暫留，正式 `generate_html` 會清走）；另 `_merge_incremental_meeting`（第 922–928 行）同 `main()`（第 1976–1982 行）搬運／回寫 `featured_pick` 均冇對應單元測試。

### 覆核確認正常嘅部分
- 舊快照兼容方面：`each_way_2_3` 過關由前端提示下次更新再列、未有 `featured_pick` 嘅已開跑舊場次唔補判、借用校準 `borrowed_fit_day` 喺未開跑時會由 `_upgrade_open_projections` 重試替換而開跑後保持不變；`ticket_preview.parlay` 喺全倉已冇遺留呼叫點。
- `EXP-20261222-23` 退款舊數據（`+11.5%`、`+6%`、`−10%`）同 `EXP-20261224-60` 位置 Q 過關命中率／回報數字（263 日 81/40/8% vs 82/43/10%、185 日 $56/$47/$78）與實驗記錄一致（港馬精選「3 分」尺規問題已列第 3 項）。

FIX
