# 寫澳洲混合排名接駁（D11）

背景：Kelvin 12-25 批准（決定 D11）將凍結嘅 TabICL 新模型混入澳洲馬正式排名「試上線」，連撤回監察。歷史重驗 1,600 場：首選贏 +1.69pp [+0.24,+3.16]，未贏到市場。佢屋企今日 12:15 起斷網，要求盡量用雲端做嘢；部 Mac 離線期間呢個 session 只掂到 GitHub code。返網後由本機總指揮用真資料對分、做跨家族獨立覆核，先會發佈，所以呢度只負責寫好同測好。

由最新 `origin/main` 開分支 `claude-au-blend-cloud-20261225`，寫好澳洲馬「混合排名試上線」嘅接駁同測試，推上 GitHub。先讀 `AGENTS.md`，再讀香港現成範本，照同一個結構做，唔好自創另一套：
- `.agents/skills/hkjc_racing/` 入面嘅 `hkjc_racing_engine/model_blend.py`、`hkjc_daily_auto/hkjc_model_blend_live.py`、`hkjc_model_blend_forward.py`、`hkjc_daily_schedule.py` 嘅 `_blend_budget`／`_raw_scores`／`apply_model_blend`／`_notify_blend`，同對應測試 `test_model_blend*.py`。
- 記錄：`docs/experiments/` 入面 EXP-20261224-61（澳洲公平重驗）、EXP-20261222-38（香港）、EXP-20261222-43。

要做：
1. `au_racing_engine` 加 `model_blend.py`：用凍結檔 `.agents/skills/au_racing/au_daily_auto/resources/au_tabicl_frozen.json` 嘅 `blend_weights` [w_a, w_b] 同 `engine_weight`，唔准重新擬合。`u = w_a*ability/10 + w_b*logit(clip(p_win,1e-4))`，`delta = 10*u/engine_weight - ability`，再減全場平均（場內零和）。預測檔放喺場次資料夾，要核對 schema、日期、封印 sha256、賽前時間、出賽馬名單同逐匹指紋。環境開關 `WC_AU_MODEL_BLEND` 預設關；冇開就輸出要一個 byte 都唔變。任何一樣唔啱就成場 delta 為 0，寫低原因。
2. 接入 `.agents/skills/au_racing/au_wong_choi_auto/scripts/au_auto_orchestrator.py` 嘅 `score_logic_data`：喺 `_apply_lpos` 之後、`ensure_verdict` 之前，寫法照 `_apply_lpos`（連 `ability_score`、`final_rank_score`、`rank_score`、`grade`、`grade_transparency`），保存 `model_blend_delta`、`model_blend_p`；`validation.py` 嘅總分核對要同樣加入 delta。
3. 攞預測同重評嘅排程層（`au_daily_auto/` 新檔，仿 `hkjc_model_blend_live.py`，重用 `au_tabicl_paper.py`／`au_tabicl_features.py`／`au_tabicl_cloud.py`，唔好抄多份）。`ability` 係模型輸入，所以餵入去之前一定要扣返混合分。流程：原始分 → 攞預測 → 備份輸出 → 帶開關重評 → 核對扣返混合分後逐匹同原本一樣（容差 3e-4）→ 任何失敗還原並通知。要有時間上限：大賽日 50 場以上，19:00 班已經試過撞 5 小時上限，唔可以拖遲出單；Colab 失敗、過期、名單變或者斷網都要退返原本評分。接入 `au_daily_schedule.py` 時，一場未重評完之前唔可以發佈混合版。
4. 所有紙上或前向測試要用純引擎分：搜 `ability_score` 嘅讀者，經一個共用 helper 扣返 `model_blend_delta`（至少 `au_tabicl_paper.py`、`au_lpos_live_forward.py`、`au_h1_forward.py`、`au_speed_recency_shadow.py`、`au_benter_stage2.py`／`preview`、`au_sectional_audit.py`、`leader_paper.py`）。`au_hypothesis_forward.py` 同 `EXP-20261224-46.frozen.json` 唔准改：如果佢會被污染，寫低問題同建議，唔好改。
5. 標籤：評分構成／chip／tooltip 寫「新模型（試上線・forward 監察中）」；`explain_model.py` 加說明；`au_forward_tracker.py` 嘅 `FORWARD_TESTS` 加一行撤回監察（照香港 `model_blend_live` 嘅寫法，場數同撤回準則預先寫死，建議 1,000 場、只判一次），連判決程式。
6. 測試：場內零和、開關關咗輸出不變、壞檔／過期／名單變／指紋唔啱全部成場退回、重評失敗會還原、紙上測試唔受污染、撤回監察判決。跑相關 pytest 同 `python3 -m ruff check --select F821,F811,F823,F701,F702,F706,F707,E9`。

限制：唔准改 main、唔准開 PR 自動合併、唔准行 `./保存.sh`、唔准發 Telegram、唔准郁 launchd、唔准改權重或者 golden snapshot。唔好改 `Horse_Racing_Dashboard/static_template.html`（另一個 session 改緊）；dashboard 要改咩就寫低。雲端冇資料根，要真資料先驗到嘅嘢唔好當驗過。

完成標準：分支已推上 GitHub，每個階段都 commit＋push 一次（費事中途冇咗）；分支根目錄外另寫 `docs/plans/2026-12-25-au-blend-live.md`，列明做咗乜、測試結果原文、未驗到乜、邊度要喺本機用真資料逐匹對分。commit 尾行用 `Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>`。全程用港式中文。
