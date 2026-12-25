獨立覆核完成（只讀靜態核對，未有執行測試或 `./檢查.sh`）。
### 重點核對結論
- **混合分計算**：[model_blend.py](.agents/skills/au_racing/au_wong_choi_auto/scripts/au_racing_engine/model_blend.py#L57-L68) 嘅公式 `u = a·ability/10 + b·logit(clip(p, 1e-4))`、`delta = 10·u/engine_weight − ability` 再場內零和置中，數學上與 [au_tabicl_paper.py](.agents/skills/au_racing/au_daily_auto/au_tabicl_paper.py#L840) 嘅 softmax 機率完全等價，且 `engine_weight` 尺度兼容 `model_probability.py`；`ability_score`/`final_rank_score`/`rank_score`/`grade`/`grade_transparency` 及 [validation.py](.agents/skills/au_racing/au_wong_choi_auto/scripts/au_racing_engine/validation.py#L94) 核對一致。
- **套用次序**：單場評分內 `_apply_lpos` → `_apply_model_blend` → `ensure_verdict` → `validate_logic_data` 次序正確；晚更亦喺 `on_complete`（封存／發佈）之前呼叫。但**早更 `run_morning` 二次呼叫 `step_model_blend` 會繞過 `per_race_refreshed` 封存**（見 #2）。
- **過期或名單變時退回**：引擎層 `model_blend._load` 核對 schema、meeting、date、seal、賽前時間窗、出賽馬名單、騎練檔磅馬名指紋同純引擎分容差 `3e-4`，任何唔啱成場退回原有排名；但早更單場重評時外層會被全場 `LEAD_MINUTES` 攔截兼誤計熔斷（見 #5），且 `_blend_meeting` 異常還原冇守 `_race_is_future`（見 #4）。
- **Colab 失敗處理**：`recover()`、`run_job()`、`--recover` 回傳碼全部被吞；本機 skip 誤計入 `cloud_fails` 熔斷；外層超時短過內層 `JOB_TIMEOUT` 易強殺；`CAPACITY_WAIT < CAPACITY_POLL` 等唔到機位（見 #5）。
- **會唔會重複套用**：經 `score_logic_data` 重評會由 `engine.analyze_horse()` 重新建立 `python_auto`（唔帶舊 `model_blend_delta`），再套 Lpos 同一次混合，`step_model_blend` 亦只揀 `not _blend_applied`，`au_tabicl_paper.py:prepare` 亦改讀 `engine_score(pa)`，**正式路徑唔會重複疊加**。（只係直接記憶體內連叫兩次 `_apply_model_blend` 且 delta ≤ `3e-4` 時冇似 HKJC 咁先 `clear()`。）
- **開關預設關時係咪同 main 完全一樣**：當 `WC_AU_MODEL_BLEND_LIVE` 同 `WC_AU_MODEL_BLEND` 預設未開時，評分檔案輸出同排程寫入不變；但 **現狀 `./檢查.sh` 兩道守門必然紅燈**（見 #3），而且 [au_forward_tracker.py](.agents/skills/au_racing/au_daily_auto/au_forward_tracker.py#L109-L111) 會即時執行 `au_model_blend_forward.py` 並喺總板掛出 `model_blend_live`（0/1000 場）。
---
### 問題清單
#### 1. [高] 7 個現役假設 forward（及全部自學登記 arm）漏用 `engine_score`，開關一開即污染判決
- **位置**：[au_hypothesis_forward.py](.agents/skills/au_racing/au_wong_choi_auto/scripts/au_hypothesis_forward.py#L606)、[test_engine_score_readers.py](.agents/skills/au_racing/au_wong_choi_auto/tests/test_engine_score_readers.py#L109-L122)
- **失敗情境**：同源嘅 `au_h1_forward.py` 已改用 `engine_score(p)`，但 `au_hypothesis_forward.py:606` 仍然直接讀 `float(p["ability_score"])`。佢承載緊 7 個現役靜態 arm（`EXP-20261126-01/02`、`EXP-20261201-05..08`、`EXP-20261224-46`）同所有自學登記 arm，權重全部對純引擎分凍結。混合上線後會將 shift 疊喺混合分之上，並將純引擎／混合場次溝埋做 walk-forward 校準。`test_engine_score_readers.py` 嘅 `READERS` 清單亦漏咗呢個檔，所以測試攔唔住。
#### 2. [高] 早更 `run_morning` 二次呼叫 `step_model_blend` 會改寫已掛板場次嘅其餘賽事而不封存就發佈
- **位置**：[au_daily_schedule.py](.agents/skills/au_racing/au_daily_auto/au_daily_schedule.py#L3079-L3080)、[L4082-L4095](.agents/skills/au_racing/au_daily_auto/au_daily_schedule.py#L4082-L4095)、[L5655-L5658](.agents/skills/au_racing/au_daily_auto/au_daily_schedule.py#L5655-L5658)、[L7619-L7669](.agents/skills/au_racing/au_daily_auto/au_daily_schedule.py#L7619-L7669)
- **失敗情境**：
  1. 假設前晚場次 M 因雲端問題冇混合到（R1–R8 係純引擎）；今朝 `step_refresh_active` 見 R2 有變動，重評 R2 並寫 `per_race_refreshed[M] = [2]`，再做 `step_prediction_evidence(..., early=True)` 封存 R2。
  2. 跟住 `run_morning:7631` 行 `step_analyse_next_day(..., target_day=today)`，對已齊場次 M 嘅 `analyse_one_meeting` 回傳 `(M, complete=True, gained=False)`（`skipped_already_analysed`），但 `L3079-L3080` 冇分係咪新分析，照叫 `step_model_blend(runlog, M)`（`races=None` → 混合 R1、R3–R8 並覆寫磁碟）。
  3. 到 `L7651` 用 `per_race.setdefault(folder.name, race_numbers(folder))`，因為 key 已係 `[2]` 唔會更新 → `step_prediction_evidence` **完全唔封存新改寫嘅 R1、R3–R8**，但 `step_dashboard` 會把未封存嘅混合版發佈上網（並令 `au_race_versions.check_carried_race` 報 `current race differs from prior published snapshot`）。
  4. 若 R2 喺 `step_refresh_active` 混合失敗已封存純引擎版，喺 `step_analyse_next_day` 被混合改寫後啱啱開跑，`step_prediction_evidence:3918` 跳過重封，`_check_refresh_cutoffs` 會報「現有賽前資料同封印唔一致」而攔死成個早更發佈。
#### 3. [高] `./檢查.sh` 兩道守門基準未更新（評分常數金檔、模型說明文件）
- **位置**：[scoring_constants.json](.agents/skills/au_racing/au_wong_choi_auto/tests/golden/scoring_constants.json)、[AU Wong Choi 模型說明.md](Wong%20Choi%20%E6%A8%A1%E5%9E%8B%E8%AA%AA%E6%98%8E/AU%20Wong%20Choi%20%E6%A8%A1%E5%9E%8B%E8%AA%AA%E6%98%8E.md)（對照 [檢查.sh](%E6%AA%A2%E6%9F%A5.sh#L56-L63)、[golden_scoring.py](.agents/skills/shared_racing/scripts/golden_scoring.py#L139-L185)、[explain_model.py](.agents/skills/shared_racing/scripts/explain_model.py#L610-L625)）
- **失敗情境**：
  1. `golden_scoring.py` 掃描 `au_racing_engine/*.py` 全部頂層骨架與常數；diff 新增 `au_racing_engine/model_blend.py` 並改動 `renderer.py` 頂層 import 及新增 `_lpos_tags`，但 `scoring_constants.json` 未更新，`golden_scoring.py --platform au` 必紅。
  2. `explain_model.py` 新增「新模型混合排名」段落且 `renderer.py`/`validation.py`/`model_blend.py` 指紋已變，但 `AU Wong Choi 模型說明.md`/`.html` 未重產，`explain_model.py --platform au --check --no-corpus` 必紅。
#### 4. [中] `_blend_meeting` 異常還原冇檢查 `_race_is_future`，可覆寫已開跑賽事
- **位置**：[au_daily_schedule.py](.agents/skills/au_racing/au_daily_auto/au_daily_schedule.py#L4895-L4918)
- **失敗情境**：`_blend_meeting` 逐場用 `_rescore_races_isolated` 原子提交 R1、R2…；若 R1 提交後開跑，而重評後續場次或最後 `_merge_meeting_scoring_csv` 發生例外／收到 `SIGTERM`，`except BaseException:` 會無條件將 `backup` 入面所有 `names` 用 `os.replace` 蓋返入 `folder`，改寫已經開跑嘅 `Race_1_*`，違反開跑後不可變合約。
#### 5. [中] Colab 失敗／阻斷／超時處理有多處漏洞，易漏報未停機或誤觸熔斷
- **位置**：[au_model_blend_live.py](.agents/skills/au_racing/au_daily_auto/au_model_blend_live.py#L26-L28)、[L94-L107](.agents/skills/au_racing/au_daily_auto/au_model_blend_live.py#L94-L107)；[au_daily_schedule.py](.agents/skills/au_racing/au_daily_auto/au_daily_schedule.py#L4874-L4885)；[colab_queue.py](.agents/scripts/colab_queue.py#L39)、[L174-L184](.agents/scripts/colab_queue.py#L174-L184)
- **失敗情境**：
  1. **吞走 `recover()`／`run_job()`／`--recover` 回傳碼**：`au_model_blend_live.py:99-102` 冇檢查 `queue.recover(unblock=True)` 同 `run_job` 回傳碼（對比 `au_tabicl_paper.py:958,976`）。若上次漏停機令 `blocked.json` 仍在（`recover` 回 `3`），程式照 `paper.submit` 塞新單入隊兼複製檔案，隨後 `run_job` 即刻回 `3`，卻被報成「雲端額度或同時上限未許可」掩蓋停機未核實事故；排程 `L4883` 在 `rc == 124` 呼叫 `--recover` 亦完全唔睇回傳碼，停機失敗完全無聲。
  2. **本機 skip 誤計 `cloud_fails` 觸發全 run `cloud_down`**：`au_daily_schedule.py:4879` 將所有 `rc != 0` 計成雲端失敗。早更只需刷新 R8，但 `au_model_blend_live.py` 掃成個場次所有未開跑場次，見 R1 差 `<30` 分鐘即 `return 1`；連續兩個場次撞到本機時限／`roster_lt_4`／`card changed` 就會觸發 `cloud_fails >= 2`，令其餘健康場次全部被熔斷跳過。
  3. **外層超時短於 `JOB_TIMEOUT`**：`L4875-L4878` 只要 `budget >= 120` 就會以 `timeout = min(390, budget * 0.7)`（最低僅 84s）執行 `au_model_blend_live.py`，而後者寫死 `JOB_TIMEOUT = 300`。當預算喺 120–250s 之間，Colab T4 幾乎必然中途被 `rc=124` 強殺，白燒點數。
  4. **`CAPACITY_WAIT = 60` 實為無效等待**：`colab_queue.CAPACITY_POLL = 120`，`run_job(queue, ident, 60)` 第一次試唔到機位後 `monotonic() + 120 >= limit` 即刻 `break`，永遠唔會等位重試。
#### 6. [中] `au_forward_tracker.py` 漏設 `ready_from_status`，未夠 10 賽日就滿 1,000 場會提早消耗通知；forward 收集亦缺少快照完整度與單場截點核對
- **位置**：[au_forward_tracker.py](.agents/skills/au_racing/au_daily_auto/au_forward_tracker.py#L109-L111)、[L371-L380](.agents/skills/au_racing/au_daily_auto/au_forward_tracker.py#L371-L380)；[au_model_blend_forward.py](.agents/skills/au_racing/au_daily_auto/au_model_blend_forward.py#L39)、[L51-L57](.agents/skills/au_racing/au_daily_auto/au_model_blend_forward.py#L51-L57)、[L146-L168](.agents/skills/au_racing/au_daily_auto/au_model_blend_forward.py#L146-L168)
- **失敗情境**：
  1. `au_model_blend_forward.py` 要求 `1000 場 AND >= 10 賽日` 先凍結判決，但 `FORWARD_TESTS` 冇設 `ready_from_status=True`（status 亦冇 `ready` 欄）。若不足 10 賽日達 1,000 場，tracker 會提早當 `ready=True` 推送 Telegram 並寫入 `notified`，到日後真正夠 10 日凍結判決時唔會再通知。
  2. `collect()` 僅用 `select_prerace_snapshot`（悉尼 11:30 固定截點），冇驗 `manifest.json` 檔案 sha256 及逐場 `Race_Start_Times.sealed.json` 開跑時間（對比 `hkjc_model_blend_forward.py` / `au_fit_calibration_forward.py`），遇早於 11:30 開跑場次存在賽後快照洩漏風險；另 `main()` 冇隔離非正式 `--data-root`，傳測試目錄而未改控制根會覆寫正式 `forward_verdicts/`。
#### 7. [中] 測試證明唔到聲稱嘅關鍵保護
- **位置**：[test_au_model_blend_live.py](.agents/skills/au_racing/au_daily_auto/tests/test_au_model_blend_live.py)、[test_au_model_blend_forward.py](.agents/skills/au_racing/au_daily_auto/tests/test_au_model_blend_forward.py#L93-L103)、[test_engine_score_readers.py](.agents/skills/au_racing/au_wong_choi_auto/tests/test_engine_score_readers.py#L109-L131)
- **失敗情境**：
  - `test_au_model_blend_live.py` 全部 monkeypatch `colab_queue.run_job` 或 `paper._run_group`＋`S.run_cmd`，冇覆蓋真實 `run_job`（`CAPACITY_WAIT < CAPACITY_POLL`）、`blocked.json` 恢復失敗、多場早更單場刷新時 R1 臨近開跑、`step_refresh_active`＋`step_analyse_next_day` 疊加封存；`test_scheduler_blends_before_sealing_and_after_morning_rescore` 淨係做原始碼字串 `.index()` 檢查，證明唔到 `per_race_refreshed` 封存行為。
  - `test_au_model_blend_forward.py` 冇測 `1000 場 + <10 賽日` 經 `au_forward_tracker.progress()`，所以漏捉 #6。
  - `test_engine_score_readers.py` 只檢查硬編碼 12 檔，漏測 `au_hypothesis_forward.py`。
#### 8. [低] 其他邊界與合約細節
- **`_blend_budget` 缺開跑時間拋 `KeyError`**：[au_daily_schedule.py](.agents/skills/au_racing/au_daily_auto/au_daily_schedule.py#L4825-L4830) 若 `_sealed_race_start_times` 回 `unavailable`（例如未知州份馬場或場數 >12），`starts[str(r)]` 拋 `KeyError` 被當程式出錯，而唔係安全回 `0.0`。
- **同一個 run 可重複發 Telegram 警報**：[au_daily_schedule.py](.agents/skills/au_racing/au_daily_auto/au_daily_schedule.py#L4859) 整格覆蓋 `book["meetings"][folder.name]` 會抹走 `"notified": True`，早更同一場次先後經 `step_refresh_active` 同 `step_analyse_next_day`／`refresh_fill_today_odds` 失敗會重複推送。
- **單場排位未齊或 <4 匹賽事反覆重試／誤報**：[au_model_blend_live.py](.agents/skills/au_racing/au_daily_auto/au_model_blend_live.py#L44-L46) `build()` 會跳過排位未齊嘅單場，但 `_is_current()` ([L67-L68](.agents/skills/au_racing/au_daily_auto/au_model_blend_live.py#L67-L68)) 仍查全部 `manifest["races"]` 觸發 `KeyError` 回 `False`，令每次都重跑 Colab；而 `au_tabicl_paper.prepare` 跳過 `<4` 匹賽事，但 `step_model_blend` 仍放入 `todo`，令 2–3 匹場次長期被報「冇用到新模型」。
- **精選卡標籤重覆印分數 + `engine_win`/`engine_place` 暫無消費者**：[model_blend.py](.agents/skills/au_racing/au_wong_choi_auto/scripts/au_racing_engine/model_blend.py#L131-L133) 嘅 `label`（`新模型 +2.6 分・試上線`）唔符合 [static_template.html](Horse_Racing_Dashboard/static_template.html#L4963-L4965) 嘅尾端數字正則，精選卡會印「`新模型 +2.6 分・試上線 +2.6 分`」，且 `why` 首句含 `forward` 會令精選卡 tooltip 被清走；[model_prob_display.py](Horse_Racing_Dashboard/backend/services/model_prob_display.py#L107-L111) 新增嘅 `engine_win`/`engine_place` 目前喺 `Horse_Racing_Dashboard/` 全庫冇任何讀取位。
- **容差／有限值檢查細位**：[au_daily_schedule.py](.agents/skills/au_racing/au_daily_auto/au_daily_schedule.py#L4889) 用 `abs(...) > RAW_TOLERANCE` 喺 `NaN` 時會誤判為 `False`（建議比照 `model_blend.py:99` 改 `not abs(...) <= RAW_TOLERANCE`）；[au_sectional_audit.py](.agents/skills/au_racing/au_wong_choi_auto/scripts/au_sectional_audit.py#L238-L241) 未對 `engine_score(auto)` 結果再驗 `isfinite`；`model_blend.py:110` 濾走 `scratched` 而 `au_model_blend_live.py:38`/`au_tabicl_paper.py:375` 未濾（目前 AU Logic 唔寫 `scratched` 鍵，暫無即時影響）。
FIX
