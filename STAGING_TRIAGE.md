# Staging 研究成果盤點

來源：`/private/tmp/wc-1219-progress/staging`；目標基底：`1ee3fb1c`（origin/main）。來源 status 現有 863 項，與任務原述 674 不同；以實際只讀 status 為準。

- (a) 研究新增：543；複製 543；已相同 0；衝突 0。
- (b) INDEX：1 個，按 staging 次序新增 241 行。
- (c) 其他變更：319 個，沒有複製。
- 複製後 SHA-256 核對差異：0。
- 行數使用 staging 檔案內容對照目標 origin/main，顯示新增／刪除；不存在於 main 的檔案以空檔為基準，二進制顯示 `-`。
- 測試先用系統 python3，41 個目錄均因缺少 pytest 未能啟動；之後 PATH 使用 `/Users/imac/Antigravity-repo/.venv/bin`，停用第三方 pytest 自動載入及 cache，HOME 指向獨立臨時目錄。
- 第二次 pytest：23 個目錄通過、18 個目錄失敗或收集錯誤。每目錄獨立執行；子目錄可能重複計算。
- `./檢查.sh --quick`：exit 0，ruff、AU/HKJC golden、模型說明、數據合約通過；單元測試依 --quick 跳過。

## 衝突

無。

## 複製校驗差異

無。

## (c) 差異行數最多的十個

1. `Horse_Racing_Dashboard/static_template.html`：+1086/-104
2. `.agents/scripts/runtime_health.py`：+957/-0
3. `.agents/scripts/tests/test_runtime_health.py`：+860/-0
4. `.agents/scripts/data_health_daily.py`：+671/-25
5. `Horse_Racing_Dashboard/tests/test_static_template.mjs`：+671/-22
6. `.agents/scripts/offsite_backup.py`：+520/-80
7. `.agents/skills/au_racing/au_wong_choi_auto/scripts/au_sectional_audit.py`：+454/-0
8. `.agents/skills/shared_wong_choi/daily_data_health.py`：+443/-0
9. `.agents/skills/shared_racing/scripts/leader_paper.py`：+423/-0
10. `.agents/scripts/tests/test_tennis_source_health.py`：+420/-0

## (c) 完整清單

| 狀態 | 路徑 | 新增行 | 刪除行 | main 存在 |
|---|---|---:|---:|---|
| ` M` | `.agents/scripts/colab_replay.py` | 17 | 10 | 是 |
| ` M` | `.agents/scripts/data_health_daily.py` | 671 | 25 | 是 |
| ` M` | `.agents/scripts/hkjc_profile_scraper.py` | ? | ? | 是 |
| ` M` | `.agents/scripts/inject_hkjc_fact_anchors.py` | ? | ? | 是 |
| ` M` | `.agents/scripts/job_freshness.py` | 65 | 9 | 是 |
| ` M` | `.agents/scripts/offsite_backup.py` | 520 | 80 | 是 |
| ` M` | `.agents/scripts/scrape_hkjc_horse_profile.py` | ? | ? | 是 |
| ` M` | `.agents/scripts/self_repair.py` | 56 | 0 | 是 |
| ` M` | `.agents/scripts/tests/test_colab_replay.py` | 26 | 0 | 是 |
| ` M` | `.agents/scripts/tests/test_data_health_daily.py` | 273 | 0 | 是 |
| ` M` | `.agents/scripts/tests/test_job_freshness.py` | 39 | 3 | 是 |
| ` M` | `.agents/scripts/tests/test_offload_prediction_snapshots.py` | 8 | 0 | 是 |
| ` M` | `.agents/scripts/tests/test_offsite_backup.py` | 122 | 1 | 是 |
| ` M` | `.agents/scripts/tests/test_self_repair.py` | 43 | 0 | 是 |
| ` M` | `.agents/skills/au_racing/au_daily_auto/au_daily_schedule.py` | 220 | 38 | 是 |
| ` M` | `.agents/skills/au_racing/au_daily_auto/au_exotic_settlement.py` | 14 | 6 | 是 |
| ` M` | `.agents/skills/au_racing/au_daily_auto/au_exotic_shadow.py` | 31 | 9 | 是 |
| ` M` | `.agents/skills/au_racing/au_daily_auto/au_forward_tracker.py` | 8 | 1 | 是 |
| ` M` | `.agents/skills/au_racing/au_daily_auto/au_healthcheck.py` | 209 | 40 | 是 |
| ` M` | `.agents/skills/au_racing/au_daily_auto/au_race_versions.py` | 108 | 0 | 是 |
| ` M` | `.agents/skills/au_racing/au_daily_auto/au_sb_betfair_forward.py` | 59 | 29 | 是 |
| ` M` | `.agents/skills/au_racing/au_daily_auto/au_telegram_bot.py` | 64 | 1 | 是 |
| ` M` | `.agents/skills/au_racing/au_daily_auto/tests/test_au_exotic_settlement.py` | 19 | 0 | 是 |
| ` M` | `.agents/skills/au_racing/au_daily_auto/tests/test_au_exotic_shadow.py` | 34 | 0 | 是 |
| ` M` | `.agents/skills/au_racing/au_daily_auto/tests/test_au_forward_tracker.py` | 19 | 0 | 是 |
| ` M` | `.agents/skills/au_racing/au_daily_auto/tests/test_au_sb_betfair_forward.py` | 77 | 0 | 是 |
| ` M` | `.agents/skills/au_racing/au_daily_auto/tests/test_healthcheck.py` | 14 | 12 | 是 |
| ` M` | `.agents/skills/au_racing/au_daily_auto/tests/test_publication_isolation.py` | 60 | 5 | 是 |
| ` M` | `.agents/skills/au_racing/au_daily_auto/tests/test_ra_ratings_alarm.py` | 17 | 0 | 是 |
| ` M` | `.agents/skills/au_racing/au_daily_auto/tests/test_stage5_production_adapter.py` | ? | ? | 是 |
| ` M` | `.agents/skills/au_racing/au_wong_choi_auto/scripts/au_benter_stage2.py` | 47 | 27 | 是 |
| ` M` | `.agents/skills/au_racing/au_wong_choi_auto/scripts/au_bsp.py` | 22 | 6 | 是 |
| ` M` | `.agents/skills/au_racing/au_wong_choi_auto/scripts/au_early_prices.py` | 8 | 2 | 是 |
| ` M` | `.agents/skills/au_racing/au_wong_choi_auto/scripts/au_exotic_probability.py` | 88 | 14 | 是 |
| ` M` | `.agents/skills/au_racing/au_wong_choi_auto/scripts/au_fit_calibration_forward.py` | 3 | 1 | 是 |
| ` M` | `.agents/skills/au_racing/au_wong_choi_auto/scripts/au_hypothesis_forward.py` | 15 | 1 | 是 |
| ` M` | `.agents/skills/au_racing/au_wong_choi_auto/scripts/au_result_times.py` | 1 | 1 | 是 |
| ` M` | `.agents/skills/au_racing/au_wong_choi_auto/scripts/au_time_sources.py` | 1 | 1 | 是 |
| ` M` | `.agents/skills/au_racing/au_wong_choi_auto/scripts/au_venue_state.py` | ? | ? | 是 |
| ` M` | `.agents/skills/au_racing/au_wong_choi_auto/tests/test_au_benter_stage2.py` | 73 | 0 | 是 |
| ` M` | `.agents/skills/au_racing/au_wong_choi_auto/tests/test_au_exotic_probability.py` | 30 | 0 | 是 |
| ` M` | `.agents/skills/au_racing/au_wong_choi_auto/tests/test_au_fit_calibration_forward.py` | 45 | 1 | 是 |
| ` M` | `.agents/skills/au_racing/au_wong_choi_auto/tests/test_au_hypothesis_forward.py` | 64 | 0 | 是 |
| ` M` | `.agents/skills/au_racing/au_wong_choi_auto/tests/test_sb_results_full_field.py` | ? | ? | 是 |
| ` M` | `.agents/skills/au_racing/ra_fields.py` | 90 | 25 | 是 |
| ` M` | `.agents/skills/au_racing/sb_exotic_price.py` | 70 | 2 | 是 |
| ` M` | `.agents/skills/au_racing/sb_http_fetch.py` | 40 | 22 | 是 |
| ` M` | `.agents/skills/au_racing/sb_results.py` | ? | ? | 是 |
| ` M` | `.agents/skills/au_racing/tests/test_sb_exotic_price.py` | 195 | 0 | 是 |
| ` M` | `.agents/skills/hkjc_racing/hkjc_daily_auto/hkjc_benter_preview.py` | 143 | 16 | 是 |
| ` M` | `.agents/skills/hkjc_racing/hkjc_daily_auto/hkjc_daily_schedule.py` | 50 | 2 | 是 |
| ` M` | `.agents/skills/hkjc_racing/hkjc_daily_auto/hkjc_exotic_shadow.py` | 204 | 59 | 是 |
| ` M` | `.agents/skills/hkjc_racing/hkjc_daily_auto/hkjc_forward_tracker.py` | 64 | 14 | 是 |
| ` M` | `.agents/skills/hkjc_racing/hkjc_daily_auto/hkjc_live_results.py` | 86 | 17 | 是 |
| ` M` | `.agents/skills/hkjc_racing/hkjc_daily_auto/hkjc_scratched_shadow.py` | ? | ? | 是 |
| ` M` | `.agents/skills/hkjc_racing/hkjc_daily_auto/tests/test_exotic_shadow.py` | 229 | 0 | 是 |
| ` M` | `.agents/skills/hkjc_racing/hkjc_daily_auto/tests/test_hkjc_benter_place_integration.py` | 2 | 1 | 是 |
| ` M` | `.agents/skills/hkjc_racing/hkjc_daily_auto/tests/test_hkjc_benter_preview.py` | 263 | 6 | 是 |
| ` M` | `.agents/skills/hkjc_racing/hkjc_daily_auto/tests/test_hkjc_benter_stage2.py` | 15 | 0 | 是 |
| ` M` | `.agents/skills/hkjc_racing/hkjc_daily_auto/tests/test_hkjc_daily_schedule.py` | 29 | 0 | 是 |
| ` M` | `.agents/skills/hkjc_racing/hkjc_daily_auto/tests/test_hkjc_live_results.py` | 66 | 3 | 是 |
| ` M` | `.agents/skills/hkjc_racing/hkjc_daily_auto/tests/test_live_odds.py` | 44 | 0 | 是 |
| ` M` | `.agents/skills/hkjc_racing/hkjc_daily_auto/tests/test_prerace_step_timing.py` | ? | ? | 是 |
| ` M` | `.agents/skills/hkjc_racing/hkjc_daily_auto/tests/test_scratched_shadow.py` | ? | ? | 是 |
| ` M` | `.agents/skills/hkjc_racing/hkjc_race_extractor/scripts/batch_extract.py` | ? | ? | 是 |
| ` M` | `.agents/skills/hkjc_racing/hkjc_race_extractor/scripts/hkjc_odds_capture.py` | 106 | 39 | 是 |
| ` M` | `.agents/skills/hkjc_racing/hkjc_race_extractor/tests/test_batch_extract_contracts.py` | ? | ? | 是 |
| ` M` | `.agents/skills/hkjc_racing/hkjc_race_extractor/tests/test_hkjc_odds_capture.py` | 90 | 1 | 是 |
| ` M` | `.agents/skills/hkjc_racing/hkjc_wong_choi/scripts/hkjc_orchestrator.py` | ? | ? | 是 |
| ` M` | `.agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts/hkjc_auto_orchestrator.py` | ? | ? | 是 |
| ` M` | `.agents/skills/nba/nba_daily_auto/nba_bonus_sgm.py` | 11 | 4 | 是 |
| ` M` | `.agents/skills/nba/nba_daily_auto/nba_combo_roi.py` | 2 | 1 | 是 |
| ` M` | `.agents/skills/nba/nba_daily_auto/nba_daily_schedule.py` | 79 | 13 | 是 |
| ` M` | `.agents/skills/nba/nba_daily_auto/nba_featured_clv.py` | 32 | 1 | 是 |
| ` M` | `.agents/skills/nba/nba_daily_auto/nba_featured_shadow_record.py` | 1 | 1 | 是 |
| ` M` | `.agents/skills/nba/nba_daily_auto/nba_forward_tracker.py` | 55 | 1 | 是 |
| ` M` | `.agents/skills/nba/nba_daily_auto/nba_ladbrokes.py` | 36 | 26 | 是 |
| ` M` | `.agents/skills/nba/nba_daily_auto/nba_market_ledger.py` | 19 | 2 | 是 |
| ` M` | `.agents/skills/nba/nba_daily_auto/tests/test_nba_bonus_sgm.py` | 36 | 1 | 是 |
| ` M` | `.agents/skills/nba/nba_daily_auto/tests/test_nba_featured_availability.py` | 1 | 1 | 是 |
| ` M` | `.agents/skills/nba/nba_daily_auto/tests/test_nba_featured_shadow_record.py` | 3 | 3 | 是 |
| ` M` | `.agents/skills/nba/nba_daily_auto/tests/test_nba_ladbrokes.py` | 13 | 0 | 是 |
| ` M` | `.agents/skills/nba/nba_daily_auto/tests/test_nba_market_ledger.py` | 46 | 0 | 是 |
| ` M` | `.agents/skills/nba/nba_daily_auto/tests/test_nba_partial_snapshot.py` | 1 | 1 | 是 |
| ` M` | `.agents/skills/nba/nba_daily_auto/tests/test_nba_slips_shadow.py` | 27 | 0 | 是 |
| ` M` | `.agents/skills/nba/nba_daily_auto/tests/test_nba_steady_formal.py` | 2 | 2 | 是 |
| ` M` | `.agents/skills/nba/nba_data_extractor/scripts/claw_sportsbet_odds.py` | 102 | 0 | 是 |
| ` M` | `.agents/skills/nba/nba_engine/slips/reconcile.py` | 29 | 5 | 是 |
| ` M` | `.agents/skills/nba/nba_engine/slips/settlement.py` | 94 | 1 | 是 |
| ` M` | `.agents/skills/nba/nba_engine/tests/test_slips_reconcile.py` | 54 | 1 | 是 |
| ` M` | `.agents/skills/nba/nba_engine/tests/test_slips_settlement.py` | 182 | 0 | 是 |
| ` M` | `.agents/skills/nba/nba_results_brief.py` | 77 | 1 | 是 |
| ` M` | `.agents/skills/shared_racing/race_reflector/scripts/unified_reflector_core.py` | 19 | 13 | 是 |
| ` M` | `.agents/skills/shared_racing/scripts/exotic_probability.py` | 4 | 1 | 是 |
| ` M` | `.agents/skills/shared_racing/scripts/field_health.py` | 8 | 2 | 是 |
| ` M` | `.agents/skills/shared_racing/scripts/model_probability.py` | 14 | 0 | 是 |
| ` M` | `.agents/skills/shared_racing/scripts/post_review.py` | 16 | 2 | 是 |
| ` M` | `.agents/skills/shared_racing/scripts/racing_telegram.py` | 16 | 1 | 是 |
| ` M` | `.agents/skills/shared_racing/tests/test_field_health_trend.py` | 15 | 0 | 是 |
| ` M` | `.agents/skills/shared_racing/tests/test_model_probability.py` | 17 | 0 | 是 |
| ` M` | `.agents/skills/shared_racing/tests/test_post_review.py` | 24 | 0 | 是 |
| ` M` | `.agents/skills/shared_wong_choi/dashboard_payload_digest.py` | 5 | 1 | 是 |
| ` M` | `.agents/skills/shared_wong_choi/field_health_sports.py` | 107 | 25 | 是 |
| ` M` | `.agents/skills/shared_wong_choi/forward_board.py` | 73 | 10 | 是 |
| ` M` | `.agents/skills/shared_wong_choi/gap_report.py` | 13 | 4 | 是 |
| ` M` | `.agents/skills/shared_wong_choi/hypothesis_factory.py` | 145 | 50 | 是 |
| ` M` | `.agents/skills/shared_wong_choi/hypothesis_judge.py` | 43 | 3 | 是 |
| ` M` | `.agents/skills/shared_wong_choi/knowledge_ingest.py` | 177 | 32 | 是 |
| ` M` | `.agents/skills/shared_wong_choi/learning_specificity.py` | 7 | 4 | 是 |
| ` M` | `.agents/skills/shared_wong_choi/post_review_sports.py` | 3 | 2 | 是 |
| ` M` | `.agents/skills/shared_wong_choi/resources/knowledge_sources.json` | 82 | 4 | 是 |
| ` M` | `.agents/skills/shared_wong_choi/resources/learning_cohort_atoms.json` | 2 | 2 | 是 |
| ` M` | `.agents/skills/shared_wong_choi/review_ai.py` | 57 | 8 | 是 |
| ` M` | `.agents/skills/shared_wong_choi/tests/test_field_health_sports.py` | 138 | 0 | 是 |
| ` M` | `.agents/skills/shared_wong_choi/tests/test_forward_board.py` | 93 | 0 | 是 |
| ` M` | `.agents/skills/shared_wong_choi/tests/test_gap_report.py` | 23 | 0 | 是 |
| ` M` | `.agents/skills/shared_wong_choi/tests/test_review_ai.py` | 24 | 0 | 是 |
| ` M` | `AGENTS.md` | 14 | 5 | 是 |
| ` M` | `Horse_Racing_Dashboard/backend/services/au_exotic_display.py` | 49 | 9 | 是 |
| ` M` | `Horse_Racing_Dashboard/backend/services/hkjc_exotic_display.py` | 25 | 19 | 是 |
| ` M` | `Horse_Racing_Dashboard/backend/services/hkjc_insights.py` | 166 | 29 | 是 |
| ` M` | `Horse_Racing_Dashboard/backend/services/learning_board_export.py` | 6 | 1 | 是 |
| ` M` | `Horse_Racing_Dashboard/backend/services/model_prob_display.py` | 106 | 10 | 是 |
| ` M` | `Horse_Racing_Dashboard/backend/services/nba_tracking.py` | 73 | 23 | 是 |
| ` M` | `Horse_Racing_Dashboard/backend/tests/test_au_exotic_display.py` | 33 | 6 | 是 |
| ` M` | `Horse_Racing_Dashboard/backend/tests/test_model_prob_display.py` | 18 | 2 | 是 |
| ` M` | `Horse_Racing_Dashboard/deploy.sh` | 23 | 0 | 是 |
| ` M` | `Horse_Racing_Dashboard/generate_static.py` | 180 | 17 | 是 |
| ` M` | `Horse_Racing_Dashboard/static_template.html` | 1086 | 104 | 是 |
| ` M` | `Horse_Racing_Dashboard/tests/test_generate_static.py` | 19 | 1 | 是 |
| ` M` | `Horse_Racing_Dashboard/tests/test_hkjc_exotic_display.py` | ? | ? | 是 |
| ` M` | `Horse_Racing_Dashboard/tests/test_hkjc_insights.py` | 149 | 0 | 是 |
| ` M` | `Horse_Racing_Dashboard/tests/test_nba_tracking.py` | 207 | 0 | 是 |
| ` M` | `Horse_Racing_Dashboard/tests/test_static_template.mjs` | 671 | 22 | 是 |
| ` M` | `docs/experiments/patches/au_mobile_sectionals/parse_mobile.py` | 8 | 4 | 是 |
| ` M` | `docs/experiments/patches/nba_featured/evaluate.py` | 2 | 2 | 是 |
| ` M` | `docs/experiments/patches/nba_featured_disagree/evaluate.py` | 1 | 1 | 是 |
| ` M` | `tennis-wong-choi/README.md` | 2 | 2 | 是 |
| ` M` | `tennis-wong-choi/scripts/tennis_daily_schedule.py` | 78 | 7 | 是 |
| ` M` | `tennis-wong-choi/src/tennis_wc/monitor.py` | 263 | 33 | 是 |
| ` M` | `tennis-wong-choi/src/tennis_wc/run.py` | 118 | 11 | 是 |
| ` M` | `tennis-wong-choi/src/tennis_wc/select/prop_seal.py` | 108 | 10 | 是 |
| ` M` | `tennis-wong-choi/src/tennis_wc/select/seal_replay.py` | 10 | 1 | 是 |
| ` M` | `tennis-wong-choi/src/tennis_wc/settle/results.py` | 99 | 9 | 是 |
| ` M` | `tennis-wong-choi/src/tennis_wc/sources/ingest_odds.py` | 20 | 3 | 是 |
| ` M` | `tennis-wong-choi/src/tennis_wc/sources/ingest_tennisexplorer_history.py` | 69 | 3 | 是 |
| ` M` | `tennis-wong-choi/src/tennis_wc/sources/providers/tennisexplorer_provider.py` | 20 | 7 | 是 |
| ` M` | `tennis-wong-choi/src/tennis_wc/store/results.py` | 6 | 1 | 是 |
| ` M` | `tennis-wong-choi/tests/test_prop_seal.py` | 212 | 3 | 是 |
| ` M` | `tennis-wong-choi/tests/test_scheduler.py` | 76 | 4 | 是 |
| ` M` | `tennis-wong-choi/tests/test_settle_results.py` | 227 | 0 | 是 |
| ` M` | `tennis-wong-choi/tests/test_tennisexplorer_history_sources.py` | 45 | 0 | 是 |
| ` M` | `wongchoi_paths.py` | 5 | 0 | 是 |
| ` M` | `健康.sh` | 20 | 3 | 是 |
| `??` | `.agents/scripts/au_postrun_health.py` | 202 | 0 | 否 |
| `??` | `.agents/scripts/fixed_quote_health.py` | 227 | 0 | 否 |
| `??` | `.agents/scripts/hkjc_enrichment_cache.py` | ? | ? | 是 |
| `??` | `.agents/scripts/hkjc_frozen_enrichment.py` | ? | ? | 是 |
| `??` | `.agents/scripts/missing_daily_review_audit.py` | 186 | 0 | 否 |
| `??` | `.agents/scripts/offsite_receipt.py` | 72 | 0 | 否 |
| `??` | `.agents/scripts/offsite_scratch.py` | 138 | 0 | 否 |
| `??` | `.agents/scripts/runtime_health.py` | 957 | 0 | 否 |
| `??` | `.agents/scripts/tennis_settlement_diagnostic.py` | 408 | 0 | 否 |
| `??` | `.agents/scripts/tennis_source_health.py` | 400 | 0 | 否 |
| `??` | `.agents/scripts/tests/test_au_postrun_cancellation_edges.py` | 242 | 0 | 否 |
| `??` | `.agents/scripts/tests/test_au_postrun_health.py` | 162 | 0 | 否 |
| `??` | `.agents/scripts/tests/test_fixed_quote_health.py` | 266 | 0 | 否 |
| `??` | `.agents/scripts/tests/test_hkjc_frozen_enrichment.py` | ? | ? | 是 |
| `??` | `.agents/scripts/tests/test_hkjc_profile_cache_merge.py` | ? | ? | 是 |
| `??` | `.agents/scripts/tests/test_missing_daily_review_audit.py` | 102 | 0 | 否 |
| `??` | `.agents/scripts/tests/test_nba_receipt_edges.py` | 74 | 0 | 否 |
| `??` | `.agents/scripts/tests/test_offsite_generation_safety.py` | 219 | 0 | 否 |
| `??` | `.agents/scripts/tests/test_offsite_publication_order.py` | 153 | 0 | 否 |
| `??` | `.agents/scripts/tests/test_offsite_receipt.py` | 108 | 0 | 否 |
| `??` | `.agents/scripts/tests/test_offsite_scratch.py` | 131 | 0 | 否 |
| `??` | `.agents/scripts/tests/test_offsite_state_contract.py` | 123 | 0 | 否 |
| `??` | `.agents/scripts/tests/test_offsite_workdirs.py` | 141 | 0 | 否 |
| `??` | `.agents/scripts/tests/test_runtime_health.py` | 860 | 0 | 否 |
| `??` | `.agents/scripts/tests/test_runtime_retry_semantics.py` | 99 | 0 | 否 |
| `??` | `.agents/scripts/tests/test_runtime_review_edges.py` | 72 | 0 | 否 |
| `??` | `.agents/scripts/tests/test_tennis_runtime_edges.py` | 72 | 0 | 否 |
| `??` | `.agents/scripts/tests/test_tennis_settlement_diagnostic.py` | 282 | 0 | 否 |
| `??` | `.agents/scripts/tests/test_tennis_source_health.py` | 420 | 0 | 否 |
| `??` | `.agents/skills/au_racing/au_daily_auto/au_board_coverage.py` | 254 | 0 | 否 |
| `??` | `.agents/skills/au_racing/au_daily_auto/au_exotic_recovery.py` | 1 | 7 | 是 |
| `??` | `.agents/skills/au_racing/au_daily_auto/au_lpos_diagnostic.py` | 96 | 0 | 否 |
| `??` | `.agents/skills/au_racing/au_daily_auto/au_price_coverage.py` | 90 | 0 | 否 |
| `??` | `.agents/skills/au_racing/au_daily_auto/au_timetable_projection.py` | 92 | 0 | 否 |
| `??` | `.agents/skills/au_racing/au_daily_auto/au_withdrawal_audit.py` | 335 | 0 | 否 |
| `??` | `.agents/skills/au_racing/au_daily_auto/ra_rating_diagnostic.py` | 133 | 0 | 否 |
| `??` | `.agents/skills/au_racing/au_daily_auto/test_study_bot.py` | 62 | 0 | 否 |
| `??` | `.agents/skills/au_racing/au_daily_auto/tests/test_au_board_coverage.py` | 312 | 0 | 否 |
| `??` | `.agents/skills/au_racing/au_daily_auto/tests/test_au_exotic_recovery.py` | ? | ? | 是 |
| `??` | `.agents/skills/au_racing/au_daily_auto/tests/test_au_exotic_retries.py` | 102 | 0 | 否 |
| `??` | `.agents/skills/au_racing/au_daily_auto/tests/test_au_lpos_diagnostic.py` | 54 | 0 | 否 |
| `??` | `.agents/skills/au_racing/au_daily_auto/tests/test_au_price_coverage.py` | 100 | 0 | 否 |
| `??` | `.agents/skills/au_racing/au_daily_auto/tests/test_au_recovery_eligibility.py` | 42 | 0 | 否 |
| `??` | `.agents/skills/au_racing/au_daily_auto/tests/test_au_timetable_projection.py` | 110 | 0 | 否 |
| `??` | `.agents/skills/au_racing/au_daily_auto/tests/test_au_withdrawal_audit.py` | 376 | 0 | 否 |
| `??` | `.agents/skills/au_racing/au_daily_auto/tests/test_prior_published_races.py` | 162 | 0 | 否 |
| `??` | `.agents/skills/au_racing/au_daily_auto/tests/test_public_card_messages.py` | 173 | 0 | 否 |
| `??` | `.agents/skills/au_racing/au_daily_auto/tests/test_ra_rating_diagnostic.py` | 127 | 0 | 否 |
| `??` | `.agents/skills/au_racing/au_daily_auto/tests/test_rating_column_integrity.py` | 95 | 0 | 否 |
| `??` | `.agents/skills/au_racing/au_daily_auto/tests/test_sectional_health_context.py` | 109 | 0 | 否 |
| `??` | `.agents/skills/au_racing/au_wong_choi_auto/scripts/au_lpos_input_audit.py` | 100 | 0 | 否 |
| `??` | `.agents/skills/au_racing/au_wong_choi_auto/scripts/au_lpos_timing_audit.py` | 312 | 0 | 否 |
| `??` | `.agents/skills/au_racing/au_wong_choi_auto/scripts/au_recorder_book.py` | 67 | 0 | 否 |
| `??` | `.agents/skills/au_racing/au_wong_choi_auto/scripts/au_sectional_audit.py` | 454 | 0 | 否 |
| `??` | `.agents/skills/au_racing/au_wong_choi_auto/scripts/au_sectional_sentinel.py` | 12 | 0 | 否 |
| `??` | `.agents/skills/au_racing/au_wong_choi_auto/scripts/au_sectional_split_quality.py` | 103 | 0 | 否 |
| `??` | `.agents/skills/au_racing/au_wong_choi_auto/tests/test_au_exotic_context.py` | 128 | 0 | 否 |
| `??` | `.agents/skills/au_racing/au_wong_choi_auto/tests/test_au_lpos_input_audit.py` | 113 | 0 | 否 |
| `??` | `.agents/skills/au_racing/au_wong_choi_auto/tests/test_au_lpos_timing_audit.py` | 216 | 0 | 否 |
| `??` | `.agents/skills/au_racing/au_wong_choi_auto/tests/test_au_recorder_book.py` | 118 | 0 | 否 |
| `??` | `.agents/skills/au_racing/au_wong_choi_auto/tests/test_au_target_prices.py` | 70 | 0 | 否 |
| `??` | `.agents/skills/au_racing/au_wong_choi_auto/tests/test_backup_temp_suffix.py` | 79 | 0 | 否 |
| `??` | `.agents/skills/au_racing/au_wong_choi_auto/tests/test_exotic_hoisted_math.py` | 148 | 0 | 否 |
| `??` | `.agents/skills/au_racing/au_wong_choi_auto/tests/test_ra_scratchings.py` | 68 | 0 | 否 |
| `??` | `.agents/skills/au_racing/au_wong_choi_auto/tests/test_sectional_audit.py` | 352 | 0 | 否 |
| `??` | `.agents/skills/hkjc_racing/hkjc_daily_auto/hkjc_live_windows.py` | 125 | 0 | 否 |
| `??` | `.agents/skills/hkjc_racing/hkjc_daily_auto/tests/test_intraday_dormant_lock.py` | 70 | 0 | 否 |
| `??` | `.agents/skills/hkjc_racing/hkjc_daily_auto/tests/test_live_windows.py` | 170 | 0 | 否 |
| `??` | `.agents/skills/hkjc_racing/hkjc_daily_auto/tests/test_shadow_job_timings.py` | ? | ? | 是 |
| `??` | `.agents/skills/hkjc_racing/hkjc_wong_choi_auto/tests/test_auto_profile_observations.py` | ? | ? | 是 |
| `??` | `.agents/skills/nba/nba_daily_auto/nba_featured_coverage.py` | 104 | 0 | 否 |
| `??` | `.agents/skills/nba/nba_daily_auto/nba_production_context.py` | 206 | 0 | 否 |
| `??` | `.agents/skills/nba/nba_daily_auto/nba_production_health.py` | 245 | 0 | 否 |
| `??` | `.agents/skills/nba/nba_daily_auto/nba_source_receipt.py` | 190 | 0 | 否 |
| `??` | `.agents/skills/nba/nba_daily_auto/tests/test_nba_featured_clv_performance.py` | 154 | 0 | 否 |
| `??` | `.agents/skills/nba/nba_daily_auto/tests/test_nba_featured_coverage.py` | 173 | 0 | 否 |
| `??` | `.agents/skills/nba/nba_daily_auto/tests/test_nba_production_context.py` | 100 | 0 | 否 |
| `??` | `.agents/skills/nba/nba_daily_auto/tests/test_nba_production_health.py` | 139 | 0 | 否 |
| `??` | `.agents/skills/nba/nba_daily_auto/tests/test_nba_source_receipt.py` | 127 | 0 | 否 |
| `??` | `.agents/skills/nba/nba_daily_auto/tests/test_nba_source_snapshot.py` | 84 | 0 | 否 |
| `??` | `.agents/skills/nba/nba_daily_auto/tests/test_production_seal_boundaries.py` | 86 | 0 | 否 |
| `??` | `.agents/skills/nba/nba_daily_auto/tests/test_sportsbet_source_capture.py` | 130 | 0 | 否 |
| `??` | `.agents/skills/nba/nba_daily_auto/tests/test_tracker_receipt.py` | 130 | 0 | 否 |
| `??` | `.agents/skills/shared_racing/scripts/au_timetable_evidence.py` | 184 | 0 | 否 |
| `??` | `.agents/skills/shared_racing/scripts/exotics_dev_diagnostic.py` | 152 | 0 | 否 |
| `??` | `.agents/skills/shared_racing/scripts/fixed_q_diagnostic.py` | 222 | 0 | 否 |
| `??` | `.agents/skills/shared_racing/scripts/fixed_q_evidence.py` | 204 | 0 | 否 |
| `??` | `.agents/skills/shared_racing/scripts/fixed_q_simulation.py` | 137 | 0 | 否 |
| `??` | `.agents/skills/shared_racing/scripts/hkjc_jackpot_capture.py` | 282 | 0 | 否 |
| `??` | `.agents/skills/shared_racing/scripts/hkjc_jackpot_observation.py` | 78 | 0 | 否 |
| `??` | `.agents/skills/shared_racing/scripts/hkjc_jackpot_summary.py` | 135 | 0 | 否 |
| `??` | `.agents/skills/shared_racing/scripts/hkjc_shadow_timing.py` | ? | ? | 是 |
| `??` | `.agents/skills/shared_racing/scripts/jackpot_diagnostic.py` | 232 | 0 | 否 |
| `??` | `.agents/skills/shared_racing/scripts/jackpot_simulation.py` | 76 | 0 | 否 |
| `??` | `.agents/skills/shared_racing/scripts/leader_gap.py` | 224 | 0 | 否 |
| `??` | `.agents/skills/shared_racing/scripts/leader_paper.py` | 423 | 0 | 否 |
| `??` | `.agents/skills/shared_racing/scripts/leader_paper_au.py` | 279 | 0 | 否 |
| `??` | `.agents/skills/shared_racing/scripts/leader_payoff_diagnostic.py` | 307 | 0 | 否 |
| `??` | `.agents/skills/shared_racing/scripts/market_assist_diagnostic.py` | 184 | 0 | 否 |
| `??` | `.agents/skills/shared_racing/scripts/model_priority_audit.py` | 148 | 0 | 否 |
| `??` | `.agents/skills/shared_racing/scripts/quinella_sensitivity.py` | 210 | 0 | 否 |
| `??` | `.agents/skills/shared_racing/scripts/sectional_simulation.py` | 97 | 0 | 否 |
| `??` | `.agents/skills/shared_racing/scripts/ticket_preview.py` | 185 | 0 | 否 |
| `??` | `.agents/skills/shared_racing/tests/test_exotics_dev_diagnostic.py` | 32 | 0 | 否 |
| `??` | `.agents/skills/shared_racing/tests/test_fixed_q_day_coverage.py` | 58 | 0 | 否 |
| `??` | `.agents/skills/shared_racing/tests/test_fixed_q_diagnostic_binding.py` | 160 | 0 | 否 |
| `??` | `.agents/skills/shared_racing/tests/test_fixed_q_distribution_invariants.py` | 37 | 0 | 否 |
| `??` | `.agents/skills/shared_racing/tests/test_hkjc_jackpot_capture.py` | 183 | 0 | 否 |
| `??` | `.agents/skills/shared_racing/tests/test_hkjc_jackpot_observation.py` | 116 | 0 | 否 |
| `??` | `.agents/skills/shared_racing/tests/test_hkjc_jackpot_summary.py` | 76 | 0 | 否 |
| `??` | `.agents/skills/shared_racing/tests/test_hkjc_shadow_timing.py` | ? | ? | 是 |
| `??` | `.agents/skills/shared_racing/tests/test_jackpot_diagnostic.py` | 111 | 0 | 否 |
| `??` | `.agents/skills/shared_racing/tests/test_leader_gap.py` | 31 | 0 | 否 |
| `??` | `.agents/skills/shared_racing/tests/test_leader_paper.py` | 327 | 0 | 否 |
| `??` | `.agents/skills/shared_racing/tests/test_leader_paper_au.py` | 149 | 0 | 否 |
| `??` | `.agents/skills/shared_racing/tests/test_leader_payoff_diagnostic.py` | 62 | 0 | 否 |
| `??` | `.agents/skills/shared_racing/tests/test_market_assist_diagnostic.py` | 43 | 0 | 否 |
| `??` | `.agents/skills/shared_racing/tests/test_model_priority_audit.py` | 94 | 0 | 否 |
| `??` | `.agents/skills/shared_wong_choi/daily_data_health.py` | 443 | 0 | 否 |
| `??` | `.agents/skills/shared_wong_choi/dev_evidence_audit.py` | 151 | 0 | 否 |
| `??` | `.agents/skills/shared_wong_choi/learning_decisions.py` | 197 | 0 | 否 |
| `??` | `.agents/skills/shared_wong_choi/research_counts.py` | 45 | 0 | 否 |
| `??` | `.agents/skills/shared_wong_choi/research_loop.py` | 285 | 0 | 否 |
| `??` | `.agents/skills/shared_wong_choi/research_nba_coverage.py` | 145 | 0 | 否 |
| `??` | `.agents/skills/shared_wong_choi/research_nba_schedule.py` | 309 | 0 | 否 |
| `??` | `.agents/skills/shared_wong_choi/research_screen.py` | 250 | 0 | 否 |
| `??` | `.agents/skills/shared_wong_choi/research_tennis_dev_pack.py` | 204 | 0 | 否 |
| `??` | `.agents/skills/shared_wong_choi/research_update_worker.py` | 195 | 0 | 否 |
| `??` | `.agents/skills/shared_wong_choi/research_worklist.py` | 175 | 0 | 否 |
| `??` | `.agents/skills/shared_wong_choi/selection_bias_simulation.py` | 117 | 0 | 否 |
| `??` | `.agents/skills/shared_wong_choi/tests/test_daily_data_health.py` | 203 | 0 | 否 |
| `??` | `.agents/skills/shared_wong_choi/tests/test_dev_evidence_audit.py` | 46 | 0 | 否 |
| `??` | `.agents/skills/shared_wong_choi/tests/test_knowledge_observation.py` | 233 | 0 | 否 |
| `??` | `.agents/skills/shared_wong_choi/tests/test_learning_decisions.py` | 162 | 0 | 否 |
| `??` | `.agents/skills/shared_wong_choi/tests/test_learning_decisions_delivery.py` | 40 | 0 | 否 |
| `??` | `.agents/skills/shared_wong_choi/tests/test_research_loop.py` | 129 | 0 | 否 |
| `??` | `.agents/skills/shared_wong_choi/tests/test_research_nba_coverage.py` | 75 | 0 | 否 |
| `??` | `.agents/skills/shared_wong_choi/tests/test_research_nba_schedule.py` | 178 | 0 | 否 |
| `??` | `.agents/skills/shared_wong_choi/tests/test_research_screen.py` | 100 | 0 | 否 |
| `??` | `.agents/skills/shared_wong_choi/tests/test_research_update_worker.py` | 134 | 0 | 否 |
| `??` | `.agents/skills/shared_wong_choi/tests/test_research_worklist.py` | 136 | 0 | 否 |
| `??` | `.agents/skills/shared_wong_choi/tests/test_selection_bias_simulation.py` | 51 | 0 | 否 |
| `??` | `Horse_Racing_Dashboard/backend/services/decision_center.py` | 226 | 0 | 否 |
| `??` | `Horse_Racing_Dashboard/backend/services/hkjc_jackpot_display.py` | 184 | 0 | 否 |
| `??` | `Horse_Racing_Dashboard/backend/services/leader_board_export.py` | 117 | 0 | 否 |
| `??` | `Horse_Racing_Dashboard/backend/services/ticket_display.py` | 409 | 0 | 否 |
| `??` | `Horse_Racing_Dashboard/backend/tests/test_au_shadow_identity_regression.py` | 59 | 0 | 否 |
| `??` | `Horse_Racing_Dashboard/backend/tests/test_decision_center.py` | 234 | 0 | 否 |
| `??` | `Horse_Racing_Dashboard/backend/tests/test_decision_intake_integration.py` | 35 | 0 | 否 |
| `??` | `Horse_Racing_Dashboard/backend/tests/test_fixed_q_receipt_render.py` | 208 | 0 | 否 |
| `??` | `Horse_Racing_Dashboard/backend/tests/test_hkjc_jackpot_display.py` | 153 | 0 | 否 |
| `??` | `Horse_Racing_Dashboard/backend/tests/test_leader_board_export.py` | 104 | 0 | 否 |
| `??` | `Horse_Racing_Dashboard/backend/tests/test_open_projection_retry.py` | 213 | 0 | 否 |
| `??` | `Horse_Racing_Dashboard/backend/tests/test_projection_fit_safety.py` | 110 | 0 | 否 |
| `??` | `Horse_Racing_Dashboard/backend/tests/test_ticket_display.py` | 45 | 0 | 否 |
| `??` | `Horse_Racing_Dashboard/scripts/observe_leader_paper.py` | 283 | 0 | 否 |
| `??` | `Horse_Racing_Dashboard/tests/test_au_shadow_archive_prices.mjs` | 45 | 0 | 否 |
| `??` | `Horse_Racing_Dashboard/tests/test_jackpot_freshness_regressions.py` | 65 | 0 | 否 |
| `??` | `Horse_Racing_Dashboard/tests/test_observe_leader_paper.py` | 96 | 0 | 否 |
| `??` | `Horse_Racing_Dashboard/tests/test_open_projection_boundaries.py` | 122 | 0 | 否 |
| `??` | `tennis-wong-choi/tests/test_market_group_coverage.py` | 150 | 0 | 否 |
| `??` | `tennis-wong-choi/tests/test_result_resolver_malformed.py` | 58 | 0 | 否 |
| `??` | `tennis-wong-choi/tests/test_serve_health.py` | 168 | 0 | 否 |
| `??` | `tennis-wong-choi/tests/test_tennisexplorer_observation_details.py` | 89 | 0 | 否 |
| `??` | `tests/test_research_tennis_dev_pack.py` | 138 | 0 | 否 |

## 測試結果

| 目錄 | exit | 秒 | 摘要 |
|---|---:|---:|---|
| `docs/experiments/patches/ai_missing_review` | 0 | 0.8 | 5 passed in 0.21s |
| `docs/experiments/patches/au_cold_fit` | 1 | 1.4 | 4 failed, 10 passed in 0.78s |
| `docs/experiments/patches/au_hk_sectional_transfer` | 2 | 0.9 | 1 error in 0.45s |
| `docs/experiments/patches/au_live_health` | 0 | 0.6 | 6 passed in 0.16s |
| `docs/experiments/patches/au_mobile_sectionals` | 2 | 1.6 | 23 errors in 1.17s |
| `docs/experiments/patches/au_pf_boundary` | 0 | 0.5 | 17 passed in 0.11s |
| `docs/experiments/patches/au_place_followup` | 0 | 0.9 | 10 passed in 0.46s |
| `docs/experiments/patches/au_shadow_budget` | 0 | 2.8 | 3 passed in 2.33s |
| `docs/experiments/patches/betfair_quality` | 0 | 0.6 | 8 passed in 0.15s |
| `docs/experiments/patches/daily_manifest_audit` | 0 | 0.8 | 5 passed in 0.36s |
| `docs/experiments/patches/dashboard_latency` | 0 | 3.7 | 14 passed in 3.09s |
| `docs/experiments/patches/dashboard_profile` | 0 | 0.6 | 10 passed in 0.15s |
| `docs/experiments/patches/fixed_q_audit` | 2 | 0.7 | 1 error in 0.17s |
| `docs/experiments/patches/fixed_q_browser` | 1 | 2.7 | 3 errors in 2.24s |
| `docs/experiments/patches/fixed_q_chain` | 2 | 2.5 | 3 errors in 1.83s |
| `docs/experiments/patches/fixed_q_pipeline_qa` | 2 | 2.2 | 1 error in 1.61s |
| `docs/experiments/patches/forward_health` | 0 | 0.7 | 6 passed in 0.12s |
| `docs/experiments/patches/hk_forward_audit` | 1 | 1.0 | 4 failed, 1 passed in 0.37s |
| `docs/experiments/patches/hk_jackpot_coverage` | 0 | 0.7 | 5 passed, 17 subtests passed in 0.12s |
| `docs/experiments/patches/hk_jackpot_uncertainty` | 2 | 0.9 | 1 error in 0.42s |
| `docs/experiments/patches/hkjc_conditions` | 2 | 1.9 | 15 errors in 1.41s |
| `docs/experiments/patches/hkjc_paired_dividends` | 2 | 1.5 | 7 errors in 0.90s |
| `docs/experiments/patches/jackpot_day_check` | 0 | 0.6 | 8 passed in 0.12s |
| `docs/experiments/patches/market_priority` | 2 | 1.2 | 8 errors in 0.66s |
| `docs/experiments/patches/nba_ai_retry` | 1 | 1.4 | 35 failed, 9 passed in 0.88s |
| `docs/experiments/patches/nba_live_health` | 1 | 0.7 | 1 failed, 3 passed in 0.14s |
| `docs/experiments/patches/nba_sgm_two_leg` | 2 | 0.9 | 2 errors in 0.42s |
| `docs/experiments/patches/racing_calibration` | 0 | 1.9 | 26 passed in 1.42s |
| `docs/experiments/patches/racing_dev_inventory` | 2 | 2.1 | 3 errors in 1.53s |
| `docs/experiments/patches/research_throughput` | 0 | 0.5 | 6 passed in 0.09s |
| `docs/experiments/patches/sport_input_receipts_nba` | 2 | 0.6 | 1 error in 0.19s |
| `docs/experiments/patches/sport_input_receipts_tennis` | 0 | 1.0 | 5 passed in 0.49s |
| `docs/experiments/patches/synthetic_clustered_payouts` | 0 | 1.2 | 7 passed in 0.70s |
| `docs/experiments/patches/synthetic_two_states` | 0 | 0.9 | 5 passed in 0.37s |
| `docs/experiments/patches/tennis_dev_universe` | 0 | 0.9 | 10 passed in 0.41s |
| `docs/experiments/patches/tennis_live_health` | 1 | 1.1 | 2 failed, 37 passed in 0.66s |
| `docs/experiments/patches/tennis_live_health/official_probe` | 0 | 0.6 | 15 passed in 0.15s |
| `docs/experiments/patches/tennis_results_audit` | 0 | 0.9 | 58 passed in 0.38s |
| `docs/experiments/patches/tennis_round_origin` | 0 | 1.0 | 8 passed in 0.49s |
| `docs/experiments/patches/tennis_serve_qa` | 0 | 1.1 | 8 passed in 0.50s |
| `docs/experiments/patches/tennis_wta_legacy_check` | 0 | 1.1 | 5 passed in 0.54s |

## 失敗或收集錯誤輸出

### `docs/experiments/patches/au_cold_fit`

```text
.......FFFF...                                                           [100%]
=================================== FAILURES ===================================
__________________ test_non_mapping_scope_is_not_eligible[[]] __________________

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2985/test_non_mapping_scope_is_not_0')
payload = '[]'

    @pytest.mark.parametrize('payload', ['[]', 'null', '"text"'])
    def test_non_mapping_scope_is_not_eligible(tmp_path, payload):
        m = meeting(tmp_path)
        snap(m, 'bad_scope', '2026-12-19T10:00:00+11:00', scope=payload)
>       assert core.select_prerace_snapshot(m, 'au')[0] is None
               ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

docs/experiments/patches/au_cold_fit/test_snapshot_selection.py:78: 
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ 

meeting_dir = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2985/test_non_mapping_scope_is_not_0/2026-12-19 Test Race 1-8')
platform = 'au', names = ('Prediction_Snapshots', '_prediction_snapshots')
required_glob = 'Race_*_Auto_Scoring.csv'

    def select_prerace_snapshot(meeting_dir: Path, platform: str = "hkjc", *, names=SNAPSHOT_DIRS, required_glob="Race_*_Auto_Scoring.csv") -> tuple[Path | None, datetime | None, datetime | None]:
        """→ (snapshot dir, its created_at, first post time / cutoff). None when none qualifies."""
        post = first_post_time(meeting_dir) if platform == "hkjc" else au_prerace_cutoff(meeting_dir)
        if post is None:
            return (None, None, None)
        best = None
        for name in names:
            for manifest in prediction_snapshot_dir(meeting_dir, name).glob("*/manifest.json"):
                try:
                    created = datetime.fromisoformat(json.loads(manifest.read_text(encoding="utf-8"))["created_at"])
                except (OSError, ValueError, KeyError, TypeError):
                    continue
                if created.tzinfo is None or created >= post:
                    continue
                scope_path = manifest.parent / "Race_Snapshot_Scope.json"
                if scope_path.is_file():
                    try:
>                       if json.loads(scope_path.read_text(encoding="utf-8")).get("scope") == "per_race":
                           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E                       AttributeError: 'list' object has no attribute 'get'

.agents/skills/shared_racing/race_reflector/scripts/unified_reflector_core.py:209: AttributeError
_________________ test_non_mapping_scope_is_not_eligible[null] _________________

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2985/test_non_mapping_scope_is_not_1')
payload = 'null'

    @pytest.mark.parametrize('payload', ['[]', 'null', '"text"'])
    def test_non_mapping_scope_is_not_eligible(tmp_path, payload):
        m = meeting(tmp_path)
        snap(m, 'bad_scope', '2026-12-19T10:00:00+11:00', scope=payload)
>       assert core.select_prerace_snapshot(m, 'au')[0] is None
               ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

docs/experiments/patches/au_cold_fit/test_snapshot_selection.py:78: 
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ 

meeting_dir = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2985/test_non_mapping_scope_is_not_1/2026-12-19 Test Race 1-8')
platform = 'au', names = ('Prediction_Snapshots', '_prediction_snapshots')
required_glob = 'Race_*_Auto_Scoring.csv'

    def select_prerace_snapshot(meeting_dir: Path, platform: str = "hkjc", *, names=SNAPSHOT_DIRS, required_glob="Race_*_Auto_Scoring.csv") -> tuple[Path | None, datetime | None, datetime | None]:
        """→ (snapshot dir, its created_at, first post time / cutoff). None when none qualifies."""
        post = first_post_time(meeting_dir) if platform == "hkjc" else au_prerace_cutoff(meeting_dir)
        if post is None:
            return (None, None, None)
        best = None
        for name in names:
            for manifest in prediction_snapshot_dir(meeting_dir, name).glob("*/manifest.json"):
                try:
                    created = datetime.fromisoformat(json.loads(manifest.read_text(encoding="utf-8"))["created_at"])
                except (OSError, ValueError, KeyError, TypeError):
                    continue
                if created.tzinfo is None or created >= post:
                    continue
                scope_path = manifest.parent / "Race_Snapshot_Scope.json"
                if scope_path.is_file():
                    try:
>                       if json.loads(scope_path.read_text(encoding="utf-8")).get("scope") == "per_race":
                           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E                       AttributeError: 'NoneType' object has no attribute 'get'

.agents/skills/shared_racing/race_reflector/scripts/unified_reflector_core.py:209: AttributeError
________________ test_non_mapping_scope_is_not_eligible["text"] ________________

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2985/test_non_mapping_scope_is_not_2')
payload = '"text"'

    @pytest.mark.parametrize('payload', ['[]', 'null', '"text"'])
    def test_non_mapping_scope_is_not_eligible(tmp_path, payload):
        m = meeting(tmp_path)
        snap(m, 'bad_scope', '2026-12-19T10:00:00+11:00', scope=payload)
>       assert core.select_prerace_snapshot(m, 'au')[0] is None
               ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

docs/experiments/patches/au_cold_fit/test_snapshot_selection.py:78: 
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ 

meeting_dir = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2985/test_non_mapping_scope_is_not_2/2026-12-19 Test Race 1-8')
platform = 'au', names = ('Prediction_Snapshots', '_prediction_snapshots')
required_glob = 'Race_*_Auto_Scoring.csv'

    def select_prerace_snapshot(meeting_dir: Path, platform: str = "hkjc", *, names=SNAPSHOT_DIRS, required_glob="Race_*_Auto_Scoring.csv") -> tuple[Path | None, datetime | None, datetime | None]:
        """→ (snapshot dir, its created_at, first post time / cutoff). None when none qualifies."""
        post = first_post_time(meeting_dir) if platform == "hkjc" else au_prerace_cutoff(meeting_dir)
        if post is None:
            return (None, None, None)
        best = None
        for name in names:
            for manifest in prediction_snapshot_dir(meeting_dir, name).glob("*/manifest.json"):
                try:
                    created = datetime.fromisoformat(json.loads(manifest.read_text(encoding="utf-8"))["created_at"])
                except (OSError, ValueError, KeyError, TypeError):
                    continue
                if created.tzinfo is None or created >= post:
                    continue
                scope_path = manifest.parent / "Race_Snapshot_Scope.json"
                if scope_path.is_file():
                    try:
>                       if json.loads(scope_path.read_text(encoding="utf-8")).get("scope") == "per_race":
                           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E                       AttributeError: 'str' object has no attribute 'get'

.agents/skills/shared_racing/race_reflector/scripts/unified_reflector_core.py:209: AttributeError
___________ test_valid_newer_choice_does_not_read_older_score_lists ____________

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2985/test_valid_newer_choice_does_n0')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x107551810>

    def test_valid_newer_choice_does_not_read_older_score_lists(tmp_path, monkeypatch):
        m = meeting(tmp_path)
        earlier = snap(m, 'earlier', '2026-12-19T09:59:00+11:00')
        latest = snap(m, 'latest', '2026-12-19T10:01:00+11:00')
        original = Path.glob
        def traced(path, pattern):
            assert path != earlier
            if path == latest:
                yield path / 'Race_1_Auto_Scoring.csv'
                pytest.fail('does not need a second matching score file')
            yield from original(path, pattern)
        monkeypatch.setattr(Path, 'glob', traced)
>       assert core.select_prerace_snapshot(m, 'au')[0] == latest
               ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

docs/experiments/patches/au_cold_fit/test_snapshot_selection.py:95: 
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ 
.agents/skills/shared_racing/race_reflector/scripts/unified_reflector_core.py:213: in select_prerace_snapshot
    if not list(manifest.parent.glob(required_glob)):
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ 

path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2985/test_valid_newer_choice_does_n0/2026-12-19 Test Race 1-8/_prediction_snapshots/earlier')
pattern = 'Race_*_Auto_Scoring.csv'

    def traced(path, pattern):
>       assert path != earlier
E       AssertionError: assert PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2985/test_valid_newer_choice_does_n0/2026-12-19 Test Race 1-8/_prediction_snapshots/earlier') != PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2985/test_valid_newer_choice_does_n0/2026-12-19 Test Race 1-8/_prediction_snapshots/earlier')

docs/experiments/patches/au_cold_fit/test_snapshot_selection.py:89: AssertionError
=========================== short test summary info ============================
FAILED docs/experiments/patches/au_cold_fit/test_snapshot_selection.py::test_non_mapping_scope_is_not_eligible[[]]
FAILED docs/experiments/patches/au_cold_fit/test_snapshot_selection.py::test_non_mapping_scope_is_not_eligible[null]
FAILED docs/experiments/patches/au_cold_fit/test_snapshot_selection.py::test_non_mapping_scope_is_not_eligible["text"]
FAILED docs/experiments/patches/au_cold_fit/test_snapshot_selection.py::test_valid_newer_choice_does_not_read_older_score_lists
4 failed, 10 passed in 0.78s
```

### `docs/experiments/patches/au_hk_sectional_transfer`

```text

==================================== ERRORS ====================================
_ ERROR collecting docs/experiments/patches/au_hk_sectional_transfer/test_segment_grid.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/au_hk_sectional_transfer/test_segment_grid.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/au_hk_sectional_transfer/test_segment_grid.py:7: in <module>
    from segment_grid import grid_event, summarize
docs/experiments/patches/au_hk_sectional_transfer/segment_grid.py:16: in <module>
    from rq_split_history import relative_field
docs/experiments/patches/au_mobile_sectionals/rq_split_history.py:15: in <module>
    from ft_rerun_b2 import dev_roster, _norm
docs/experiments/patches/au_mobile_sectionals/ft_rerun_b2.py:32: in <module>
    import au_sectional_audit as audit  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'au_sectional_audit'
=========================== short test summary info ============================
ERROR docs/experiments/patches/au_hk_sectional_transfer/test_segment_grid.py
!!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!
1 error in 0.45s
```

### `docs/experiments/patches/au_mobile_sectionals`

```text

==================================== ERRORS ====================================
_ ERROR collecting docs/experiments/patches/au_mobile_sectionals/test_capture_selection.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/au_mobile_sectionals/test_capture_selection.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/au_mobile_sectionals/test_capture_selection.py:12: in <module>
    import prior_outcomes as prior
docs/experiments/patches/au_mobile_sectionals/prior_outcomes.py:19: in <module>
    from rq_split_history import relative_field
docs/experiments/patches/au_mobile_sectionals/rq_split_history.py:15: in <module>
    from ft_rerun_b2 import dev_roster, _norm
docs/experiments/patches/au_mobile_sectionals/ft_rerun_b2.py:32: in <module>
    import au_sectional_audit as audit  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'au_sectional_audit'
_ ERROR collecting docs/experiments/patches/au_mobile_sectionals/test_context_dev.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/au_mobile_sectionals/test_context_dev.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/au_mobile_sectionals/test_context_dev.py:9: in <module>
    import context_dev as dev  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/au_mobile_sectionals/context_dev.py:17: in <module>
    from ft_rerun_b2 import DEV_SHA, _norm, accepted_fields, dev_roster  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/au_mobile_sectionals/ft_rerun_b2.py:32: in <module>
    import au_sectional_audit as audit  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'au_sectional_audit'
_ ERROR collecting docs/experiments/patches/au_mobile_sectionals/test_dns_outcomes.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/au_mobile_sectionals/test_dns_outcomes.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/au_mobile_sectionals/test_dns_outcomes.py:6: in <module>
    import dns_outcomes as dns
docs/experiments/patches/au_mobile_sectionals/dns_outcomes.py:10: in <module>
    import prior_outcomes as prior
docs/experiments/patches/au_mobile_sectionals/prior_outcomes.py:19: in <module>
    from rq_split_history import relative_field
docs/experiments/patches/au_mobile_sectionals/rq_split_history.py:15: in <module>
    from ft_rerun_b2 import dev_roster, _norm
docs/experiments/patches/au_mobile_sectionals/ft_rerun_b2.py:32: in <module>
    import au_sectional_audit as audit  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'au_sectional_audit'
_ ERROR collecting docs/experiments/patches/au_mobile_sectionals/test_leading_window.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/au_mobile_sectionals/test_leading_window.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/au_mobile_sectionals/test_leading_window.py:7: in <module>
    from leading_window import Observation, leading
docs/experiments/patches/au_mobile_sectionals/leading_window.py:6: in <module>
    from mobile_official_clock import differences
docs/experiments/patches/au_mobile_sectionals/mobile_official_clock.py:7: in <module>
    from rq_card_preview import TODAY, intervals, norm
docs/experiments/patches/au_mobile_sectionals/rq_card_preview.py:12: in <module>
    from rq_identity import TODAY, SAMPLE, ZONE, clock, evidence, norm
docs/experiments/patches/au_mobile_sectionals/rq_identity.py:16: in <module>
    from rq_split_history import relative_field
docs/experiments/patches/au_mobile_sectionals/rq_split_history.py:15: in <module>
    from ft_rerun_b2 import dev_roster, _norm
docs/experiments/patches/au_mobile_sectionals/ft_rerun_b2.py:32: in <module>
    import au_sectional_audit as audit  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'au_sectional_audit'
_ ERROR collecting docs/experiments/patches/au_mobile_sectionals/test_marker_prediction.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/au_mobile_sectionals/test_marker_prediction.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/au_mobile_sectionals/test_marker_prediction.py:7: in <module>
    from test_dns_outcomes import finished_tree, mark_dns
docs/experiments/patches/au_mobile_sectionals/test_dns_outcomes.py:6: in <module>
    import dns_outcomes as dns
docs/experiments/patches/au_mobile_sectionals/dns_outcomes.py:10: in <module>
    import prior_outcomes as prior
docs/experiments/patches/au_mobile_sectionals/prior_outcomes.py:19: in <module>
    from rq_split_history import relative_field
docs/experiments/patches/au_mobile_sectionals/rq_split_history.py:15: in <module>
    from ft_rerun_b2 import dev_roster, _norm
docs/experiments/patches/au_mobile_sectionals/ft_rerun_b2.py:32: in <module>
    import au_sectional_audit as audit  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'au_sectional_audit'
_ ERROR collecting docs/experiments/patches/au_mobile_sectionals/test_marker_resample.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/au_mobile_sectionals/test_marker_resample.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/au_mobile_sectionals/test_marker_resample.py:10: in <module>
    from first_marker import First, credit, scores
docs/experiments/patches/au_mobile_sectionals/first_marker.py:7: in <module>
    from leading_window import TAILS, leading
docs/experiments/patches/au_mobile_sectionals/leading_window.py:6: in <module>
    from mobile_official_clock import differences
docs/experiments/patches/au_mobile_sectionals/mobile_official_clock.py:7: in <module>
    from rq_card_preview import TODAY, intervals, norm
docs/experiments/patches/au_mobile_sectionals/rq_card_preview.py:12: in <module>
    from rq_identity import TODAY, SAMPLE, ZONE, clock, evidence, norm
docs/experiments/patches/au_mobile_sectionals/rq_identity.py:16: in <module>
    from rq_split_history import relative_field
docs/experiments/patches/au_mobile_sectionals/rq_split_history.py:15: in <module>
    from ft_rerun_b2 import dev_roster, _norm
docs/experiments/patches/au_mobile_sectionals/ft_rerun_b2.py:32: in <module>
    import au_sectional_audit as audit  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'au_sectional_audit'
_ ERROR collecting docs/experiments/patches/au_mobile_sectionals/test_mobile_official_clock.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/au_mobile_sectionals/test_mobile_official_clock.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/au_mobile_sectionals/test_mobile_official_clock.py:7: in <module>
    from mobile_official_clock import compare_seconds, differences
docs/experiments/patches/au_mobile_sectionals/mobile_official_clock.py:7: in <module>
    from rq_card_preview import TODAY, intervals, norm
docs/experiments/patches/au_mobile_sectionals/rq_card_preview.py:12: in <module>
    from rq_identity import TODAY, SAMPLE, ZONE, clock, evidence, norm
docs/experiments/patches/au_mobile_sectionals/rq_identity.py:16: in <module>
    from rq_split_history import relative_field
docs/experiments/patches/au_mobile_sectionals/rq_split_history.py:15: in <module>
    from ft_rerun_b2 import dev_roster, _norm
docs/experiments/patches/au_mobile_sectionals/ft_rerun_b2.py:32: in <module>
    import au_sectional_audit as audit  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'au_sectional_audit'
_ ERROR collecting docs/experiments/patches/au_mobile_sectionals/test_outcome_audit.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/au_mobile_sectionals/test_outcome_audit.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/au_mobile_sectionals/test_outcome_audit.py:12: in <module>
    from prior_outcomes import captured_at, event_observations, build_pairs
docs/experiments/patches/au_mobile_sectionals/prior_outcomes.py:19: in <module>
    from rq_split_history import relative_field
docs/experiments/patches/au_mobile_sectionals/rq_split_history.py:15: in <module>
    from ft_rerun_b2 import dev_roster, _norm
docs/experiments/patches/au_mobile_sectionals/ft_rerun_b2.py:32: in <module>
    import au_sectional_audit as audit  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'au_sectional_audit'
_ ERROR collecting docs/experiments/patches/au_mobile_sectionals/test_pace_coverage.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/au_mobile_sectionals/test_pace_coverage.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/au_mobile_sectionals/test_pace_coverage.py:10: in <module>
    from test_prerace_cells import run
docs/experiments/patches/au_mobile_sectionals/test_prerace_cells.py:12: in <module>
    from prerace_cells import _one_horse, summarize  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/au_mobile_sectionals/prerace_cells.py:6: in <module>
    from split_quality import examine
docs/experiments/patches/au_mobile_sectionals/split_quality.py:9: in <module>
    from au_sectional_split_quality import examine
E   ModuleNotFoundError: No module named 'au_sectional_split_quality'
_ ERROR collecting docs/experiments/patches/au_mobile_sectionals/test_paired_mobile_clock.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/au_mobile_sectionals/test_paired_mobile_clock.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/au_mobile_sectionals/test_paired_mobile_clock.py:9: in <module>
    from paired_mobile_clock import TODAY, _track, combine, current, gather, report
docs/experiments/patches/au_mobile_sectionals/paired_mobile_clock.py:7: in <module>
    from ft_rerun_b2 import dev_roster, _norm, venue_key, valid_prerace_snapshot
docs/experiments/patches/au_mobile_sectionals/ft_rerun_b2.py:32: in <module>
    import au_sectional_audit as audit  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'au_sectional_audit'
_ ERROR collecting docs/experiments/patches/au_mobile_sectionals/test_position_markers.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/au_mobile_sectionals/test_position_markers.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/au_mobile_sectionals/test_position_markers.py:9: in <module>
    from test_dns_outcomes import finished_tree, mark_dns
docs/experiments/patches/au_mobile_sectionals/test_dns_outcomes.py:6: in <module>
    import dns_outcomes as dns
docs/experiments/patches/au_mobile_sectionals/dns_outcomes.py:10: in <module>
    import prior_outcomes as prior
docs/experiments/patches/au_mobile_sectionals/prior_outcomes.py:19: in <module>
    from rq_split_history import relative_field
docs/experiments/patches/au_mobile_sectionals/rq_split_history.py:15: in <module>
    from ft_rerun_b2 import dev_roster, _norm
docs/experiments/patches/au_mobile_sectionals/ft_rerun_b2.py:32: in <module>
    import au_sectional_audit as audit  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'au_sectional_audit'
_ ERROR collecting docs/experiments/patches/au_mobile_sectionals/test_prerace_cells.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/au_mobile_sectionals/test_prerace_cells.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/au_mobile_sectionals/test_prerace_cells.py:12: in <module>
    from prerace_cells import _one_horse, summarize  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/au_mobile_sectionals/prerace_cells.py:6: in <module>
    from split_quality import examine
docs/experiments/patches/au_mobile_sectionals/split_quality.py:9: in <module>
    from au_sectional_split_quality import examine
E   ModuleNotFoundError: No module named 'au_sectional_split_quality'
_ ERROR collecting docs/experiments/patches/au_mobile_sectionals/test_prior_outcomes.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/au_mobile_sectionals/test_prior_outcomes.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/au_mobile_sectionals/test_prior_outcomes.py:9: in <module>
    from prior_outcomes import build_pairs, captured_at, event_observations, write_isolated
docs/experiments/patches/au_mobile_sectionals/prior_outcomes.py:19: in <module>
    from rq_split_history import relative_field
docs/experiments/patches/au_mobile_sectionals/rq_split_history.py:15: in <module>
    from ft_rerun_b2 import dev_roster, _norm
docs/experiments/patches/au_mobile_sectionals/ft_rerun_b2.py:32: in <module>
    import au_sectional_audit as audit  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'au_sectional_audit'
_ ERROR collecting docs/experiments/patches/au_mobile_sectionals/test_prior_quality.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/au_mobile_sectionals/test_prior_quality.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/au_mobile_sectionals/test_prior_quality.py:6: in <module>
    import prior_quality as p
docs/experiments/patches/au_mobile_sectionals/prior_quality.py:21: in <module>
    from au_sectional_split_quality import examine
E   ModuleNotFoundError: No module named 'au_sectional_split_quality'
_ ERROR collecting docs/experiments/patches/au_mobile_sectionals/test_rq_card_preview.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/au_mobile_sectionals/test_rq_card_preview.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/au_mobile_sectionals/test_rq_card_preview.py:12: in <module>
    import rq_card_preview as p  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/au_mobile_sectionals/rq_card_preview.py:12: in <module>
    from rq_identity import TODAY, SAMPLE, ZONE, clock, evidence, norm
docs/experiments/patches/au_mobile_sectionals/rq_identity.py:16: in <module>
    from rq_split_history import relative_field
docs/experiments/patches/au_mobile_sectionals/rq_split_history.py:15: in <module>
    from ft_rerun_b2 import dev_roster, _norm
docs/experiments/patches/au_mobile_sectionals/ft_rerun_b2.py:32: in <module>
    import au_sectional_audit as audit  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'au_sectional_audit'
_ ERROR collecting docs/experiments/patches/au_mobile_sectionals/test_rq_daily_moments.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/au_mobile_sectionals/test_rq_daily_moments.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/au_mobile_sectionals/test_rq_daily_moments.py:9: in <module>
    from rq_daily_moments import aggregate, coefficients, cpu, direct
docs/experiments/patches/au_mobile_sectionals/rq_daily_moments.py:6: in <module>
    import rq_early_repeat as sample
docs/experiments/patches/au_mobile_sectionals/rq_early_repeat.py:12: in <module>
    from rq_split_history import relative_field
docs/experiments/patches/au_mobile_sectionals/rq_split_history.py:15: in <module>
    from ft_rerun_b2 import dev_roster, _norm
docs/experiments/patches/au_mobile_sectionals/ft_rerun_b2.py:32: in <module>
    import au_sectional_audit as audit  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'au_sectional_audit'
_ ERROR collecting docs/experiments/patches/au_mobile_sectionals/test_rq_early_repeat.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/au_mobile_sectionals/test_rq_early_repeat.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/au_mobile_sectionals/test_rq_early_repeat.py:2: in <module>
    from rq_early_repeat import pairs, describe
docs/experiments/patches/au_mobile_sectionals/rq_early_repeat.py:12: in <module>
    from rq_split_history import relative_field
docs/experiments/patches/au_mobile_sectionals/rq_split_history.py:15: in <module>
    from ft_rerun_b2 import dev_roster, _norm
docs/experiments/patches/au_mobile_sectionals/ft_rerun_b2.py:32: in <module>
    import au_sectional_audit as audit  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'au_sectional_audit'
_ ERROR collecting docs/experiments/patches/au_mobile_sectionals/test_rq_identity.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/au_mobile_sectionals/test_rq_identity.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/au_mobile_sectionals/test_rq_identity.py:9: in <module>
    import rq_identity as q
docs/experiments/patches/au_mobile_sectionals/rq_identity.py:16: in <module>
    from rq_split_history import relative_field
docs/experiments/patches/au_mobile_sectionals/rq_split_history.py:15: in <module>
    from ft_rerun_b2 import dev_roster, _norm
docs/experiments/patches/au_mobile_sectionals/ft_rerun_b2.py:32: in <module>
    import au_sectional_audit as audit  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'au_sectional_audit'
_ ERROR collecting docs/experiments/patches/au_mobile_sectionals/test_rq_split_history.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/au_mobile_sectionals/test_rq_split_history.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/au_mobile_sectionals/test_rq_split_history.py:3: in <module>
    from rq_split_history import stage_metrics, relative_field, available_before
docs/experiments/patches/au_mobile_sectionals/rq_split_history.py:15: in <module>
    from ft_rerun_b2 import dev_roster, _norm
docs/experiments/patches/au_mobile_sectionals/ft_rerun_b2.py:32: in <module>
    import au_sectional_audit as audit  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'au_sectional_audit'
_ ERROR collecting docs/experiments/patches/au_mobile_sectionals/test_rq_stage_transfer.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/au_mobile_sectionals/test_rq_stage_transfer.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/au_mobile_sectionals/test_rq_stage_transfer.py:11: in <module>
    import rq_stage_transfer as st  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/au_mobile_sectionals/rq_stage_transfer.py:7: in <module>
    from rq_early_repeat import _read_pairs
docs/experiments/patches/au_mobile_sectionals/rq_early_repeat.py:12: in <module>
    from rq_split_history import relative_field
docs/experiments/patches/au_mobile_sectionals/rq_split_history.py:15: in <module>
    from ft_rerun_b2 import dev_roster, _norm
docs/experiments/patches/au_mobile_sectionals/ft_rerun_b2.py:32: in <module>
    import au_sectional_audit as audit  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'au_sectional_audit'
_ ERROR collecting docs/experiments/patches/au_mobile_sectionals/test_sectional_pit.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/au_mobile_sectionals/test_sectional_pit.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/au_mobile_sectionals/test_sectional_pit.py:3: in <module>
    from sectional_pit import classify
docs/experiments/patches/au_mobile_sectionals/sectional_pit.py:8: in <module>
    from au_sectional_split_quality import segments
E   ModuleNotFoundError: No module named 'au_sectional_split_quality'
_ ERROR collecting docs/experiments/patches/au_mobile_sectionals/test_split_quality.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/au_mobile_sectionals/test_split_quality.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/au_mobile_sectionals/test_split_quality.py:2: in <module>
    from split_quality import examine
docs/experiments/patches/au_mobile_sectionals/split_quality.py:9: in <module>
    from au_sectional_split_quality import examine
E   ModuleNotFoundError: No module named 'au_sectional_split_quality'
_ ERROR collecting docs/experiments/patches/au_mobile_sectionals/test_strict_outcomes.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/au_mobile_sectionals/test_strict_outcomes.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/au_mobile_sectionals/test_strict_outcomes.py:8: in <module>
    import prior_outcomes as prior
docs/experiments/patches/au_mobile_sectionals/prior_outcomes.py:19: in <module>
    from rq_split_history import relative_field
docs/experiments/patches/au_mobile_sectionals/rq_split_history.py:15: in <module>
    from ft_rerun_b2 import dev_roster, _norm
docs/experiments/patches/au_mobile_sectionals/ft_rerun_b2.py:32: in <module>
    import au_sectional_audit as audit  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'au_sectional_audit'
=========================== short test summary info ============================
ERROR docs/experiments/patches/au_mobile_sectionals/test_capture_selection.py
ERROR docs/experiments/patches/au_mobile_sectionals/test_context_dev.py
ERROR docs/experiments/patches/au_mobile_sectionals/test_dns_outcomes.py
ERROR docs/experiments/patches/au_mobile_sectionals/test_leading_window.py
ERROR docs/experiments/patches/au_mobile_sectionals/test_marker_prediction.py
ERROR docs/experiments/patches/au_mobile_sectionals/test_marker_resample.py
ERROR docs/experiments/patches/au_mobile_sectionals/test_mobile_official_clock.py
ERROR docs/experiments/patches/au_mobile_sectionals/test_outcome_audit.py
ERROR docs/experiments/patches/au_mobile_sectionals/test_pace_coverage.py
ERROR docs/experiments/patches/au_mobile_sectionals/test_paired_mobile_clock.py
ERROR docs/experiments/patches/au_mobile_sectionals/test_position_markers.py
ERROR docs/experiments/patches/au_mobile_sectionals/test_prerace_cells.py
ERROR docs/experiments/patches/au_mobile_sectionals/test_prior_outcomes.py
ERROR docs/experiments/patches/au_mobile_sectionals/test_prior_quality.py
ERROR docs/experiments/patches/au_mobile_sectionals/test_rq_card_preview.py
ERROR docs/experiments/patches/au_mobile_sectionals/test_rq_daily_moments.py
ERROR docs/experiments/patches/au_mobile_sectionals/test_rq_early_repeat.py
ERROR docs/experiments/patches/au_mobile_sectionals/test_rq_identity.py
ERROR docs/experiments/patches/au_mobile_sectionals/test_rq_split_history.py
ERROR docs/experiments/patches/au_mobile_sectionals/test_rq_stage_transfer.py
ERROR docs/experiments/patches/au_mobile_sectionals/test_sectional_pit.py
ERROR docs/experiments/patches/au_mobile_sectionals/test_split_quality.py
ERROR docs/experiments/patches/au_mobile_sectionals/test_strict_outcomes.py
!!!!!!!!!!!!!!!!!!! Interrupted: 23 errors during collection !!!!!!!!!!!!!!!!!!!
23 errors in 1.17s
```

### `docs/experiments/patches/fixed_q_audit`

```text

==================================== ERRORS ====================================
_ ERROR collecting docs/experiments/patches/fixed_q_audit/test_bonus_split.py __
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/fixed_q_audit/test_bonus_split.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/fixed_q_audit/test_bonus_split.py:10: in <module>
    from fixed_q_diagnostic import quote_math
E   ModuleNotFoundError: No module named 'fixed_q_diagnostic'
=========================== short test summary info ============================
ERROR docs/experiments/patches/fixed_q_audit/test_bonus_split.py
!!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!
1 error in 0.17s
```

### `docs/experiments/patches/fixed_q_browser`

```text
EEE                                                                      [100%]
==================================== ERRORS ====================================
___ ERROR at setup of test_active_receipt_visible_and_expires_without_reload ___

    @pytest.fixture
    def page():
        if not Path(CHROME).is_file():
            pytest.skip('local Chromium executable unavailable')
        with sync_playwright() as p:
>           browser = p.chromium.launch(executable_path=CHROME, headless=True,
                                        args=['--disable-background-networking', '--disable-sync', '--no-first-run',
                                              '--host-resolver-rules=MAP * ~NOTFOUND', '--proxy-server=127.0.0.1:9'])

docs/experiments/patches/fixed_q_browser/test_widget.py:44: 
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ 
/Users/imac/Antigravity-repo/.venv/lib/python3.14/site-packages/playwright/sync_api/_generated.py:16814: in launch
    self._sync(
/Users/imac/Antigravity-repo/.venv/lib/python3.14/site-packages/playwright/_impl/_browser_type.py:101: in launch
    await self._channel.send(
/Users/imac/Antigravity-repo/.venv/lib/python3.14/site-packages/playwright/_impl/_connection.py:76: in send
    return await self._connection.wrap_api_call(
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ 

self = <playwright._impl._connection.Connection object at 0x10775de80>
cb = <function Channel.send.<locals>.<lambda> at 0x106dfa1f0>
is_internal = False, title = None

    async def wrap_api_call(
        self, cb: Callable[[], Any], is_internal: bool = False, title: str = None
    ) -> Any:
        if self._api_zone.get():
            return await cb()
        task = asyncio.current_task(self._loop)
        parsed_st = _attach_api_call_information(
            getattr(task, "__pw_stack__", None) or _capture_stack_trace(),
            is_internal,
            title,
        )
        self._api_zone.set(parsed_st)
        try:
            return await cb()
        except Exception as error:
>           raise rewrite_error(error, f"{parsed_st['apiName']}: {error}") from None
E           playwright._impl._errors.TargetClosedError: BrowserType.launch: Target page, context or browser has been closed
E           Browser logs:
E           
E           <launching> /Applications/Google Chrome.app/Contents/MacOS/Google Chrome --disable-field-trial-config --disable-background-networking --disable-background-timer-throttling --disable-backgrounding-occluded-windows --disable-back-forward-cache --disable-breakpad --disable-client-side-phishing-detection --disable-component-extensions-with-background-pages --disable-component-update --no-default-browser-check --disable-default-apps --disable-dev-shm-usage --disable-edgeupdater --disable-extensions --disable-features=AvoidUnnecessaryBeforeUnloadCheckSync,DestroyProfileOnBrowserClose,DialMediaRouteProvider,GlobalMediaControls,HttpsUpgrades,LensOverlay,MediaRouter,PaintHolding,ThirdPartyStoragePartitioning,BlockOriginHeaderModificationOnRedirect,Translate,AutoDeElevate,OptimizationHints,msForceBrowserSignIn,msEdgeUpdateLaunchServicesPreferredVersion --enable-features=CDPScreenshotNewSurface --allow-pre-commit-input --disable-hang-monitor --disable-ipc-flooding-protection --disable-popup-blocking --disable-prompt-on-repost --disable-renderer-backgrounding --disable-updater-scheduler --force-color-profile=srgb --metrics-recording-only --no-first-run --password-store=basic --use-mock-keychain --no-service-autorun --export-tagged-pdf --disable-search-engine-choice-screen --unsafely-disable-devtools-self-xss-warnings --edge-skip-compat-layer-relaunch --disable-infobars --disable-search-engine-choice-screen --disable-sync --enable-unsafe-swiftshader --headless --hide-scrollbars --mute-audio --blink-settings=primaryHoverType=2,availableHoverTypes=2,primaryPointerType=4,availablePointerTypes=4 --no-sandbox --disable-background-networking --disable-sync --no-first-run --host-resolver-rules=MAP * ~NOTFOUND --proxy-server=127.0.0.1:9 --user-data-dir=/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/playwright_chromiumdev_profile-EdKFL6 --remote-debugging-pipe --no-startup-window
E           <launched> pid=76346
E           Call log:
E             - <launching> /Applications/Google Chrome.app/Contents/MacOS/Google Chrome --disable-field-trial-config --disable-background-networking --disable-background-timer-throttling --disable-backgrounding-occluded-windows --disable-back-forward-cache --disable-breakpad --disable-client-side-phishing-detection --disable-component-extensions-with-background-pages --disable-component-update --no-default-browser-check --disable-default-apps --disable-dev-shm-usage --disable-edgeupdater --disable-extensions --disable-features=AvoidUnnecessaryBeforeUnloadCheckSync,DestroyProfileOnBrowserClose,DialMediaRouteProvider,GlobalMediaControls,HttpsUpgrades,LensOverlay,MediaRouter,PaintHolding,ThirdPartyStoragePartitioning,BlockOriginHeaderModificationOnRedirect,Translate,AutoDeElevate,OptimizationHints,msForceBrowserSignIn,msEdgeUpdateLaunchServicesPreferredVersion --enable-features=CDPScreenshotNewSurface --allow-pre-commit-input --disable-hang-monitor --disable-ipc-flooding-protection --disable-popup-blocking --disable-prompt-on-repost --disable-renderer-backgrounding --disable-updater-scheduler --force-color-profile=srgb --metrics-recording-only --no-first-run --password-store=basic --use-mock-keychain --no-service-autorun --export-tagged-pdf --disable-search-engine-choice-screen --unsafely-disable-devtools-self-xss-warnings --edge-skip-compat-layer-relaunch --disable-infobars --disable-search-engine-choice-screen --disable-sync --enable-unsafe-swiftshader --headless --hide-scrollbars --mute-audio --blink-settings=primaryHoverType=2,availableHoverTypes=2,primaryPointerType=4,availablePointerTypes=4 --no-sandbox --disable-background-networking --disable-sync --no-first-run --host-resolver-rules=MAP * ~NOTFOUND --proxy-server=127.0.0.1:9 --user-data-dir=/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/playwright_chromiumdev_profile-EdKFL6 --remote-debugging-pipe --no-startup-window
E             - <launched> pid=76346
E             - [pid=76346] <gracefully close start>
E             - [pid=76346] <kill>
E             - [pid=76346] <will force kill>
E             - [pid=76346] exception while trying to kill process: Error: kill EPERM
E             - [pid=76346] <process did exit: exitCode=null, signal=SIGABRT>
E             - [pid=76346] starting temporary directories cleanup
E             - [pid=76346] finished temporary directories cleanup
E             - [pid=76346] <gracefully close end>

/Users/imac/Antigravity-repo/.venv/lib/python3.14/site-packages/playwright/_impl/_connection.py:632: TargetClosedError
______ ERROR at setup of test_stale_at_render_never_shows_active_receipt _______

    @pytest.fixture
    def page():
        if not Path(CHROME).is_file():
            pytest.skip('local Chromium executable unavailable')
        with sync_playwright() as p:
>           browser = p.chromium.launch(executable_path=CHROME, headless=True,
                                        args=['--disable-background-networking', '--disable-sync', '--no-first-run',
                                              '--host-resolver-rules=MAP * ~NOTFOUND', '--proxy-server=127.0.0.1:9'])

docs/experiments/patches/fixed_q_browser/test_widget.py:44: 
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ 
/Users/imac/Antigravity-repo/.venv/lib/python3.14/site-packages/playwright/sync_api/_generated.py:16814: in launch
    self._sync(
/Users/imac/Antigravity-repo/.venv/lib/python3.14/site-packages/playwright/_impl/_browser_type.py:101: in launch
    await self._channel.send(
/Users/imac/Antigravity-repo/.venv/lib/python3.14/site-packages/playwright/_impl/_connection.py:76: in send
    return await self._connection.wrap_api_call(
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ 

self = <playwright._impl._connection.Connection object at 0x1079a4410>
cb = <function Channel.send.<locals>.<lambda> at 0x10785bd70>
is_internal = False, title = None

    async def wrap_api_call(
        self, cb: Callable[[], Any], is_internal: bool = False, title: str = None
    ) -> Any:
        if self._api_zone.get():
            return await cb()
        task = asyncio.current_task(self._loop)
        parsed_st = _attach_api_call_information(
            getattr(task, "__pw_stack__", None) or _capture_stack_trace(),
            is_internal,
            title,
        )
        self._api_zone.set(parsed_st)
        try:
            return await cb()
        except Exception as error:
>           raise rewrite_error(error, f"{parsed_st['apiName']}: {error}") from None
E           playwright._impl._errors.TargetClosedError: BrowserType.launch: Target page, context or browser has been closed
E           Browser logs:
E           
E           <launching> /Applications/Google Chrome.app/Contents/MacOS/Google Chrome --disable-field-trial-config --disable-background-networking --disable-background-timer-throttling --disable-backgrounding-occluded-windows --disable-back-forward-cache --disable-breakpad --disable-client-side-phishing-detection --disable-component-extensions-with-background-pages --disable-component-update --no-default-browser-check --disable-default-apps --disable-dev-shm-usage --disable-edgeupdater --disable-extensions --disable-features=AvoidUnnecessaryBeforeUnloadCheckSync,DestroyProfileOnBrowserClose,DialMediaRouteProvider,GlobalMediaControls,HttpsUpgrades,LensOverlay,MediaRouter,PaintHolding,ThirdPartyStoragePartitioning,BlockOriginHeaderModificationOnRedirect,Translate,AutoDeElevate,OptimizationHints,msForceBrowserSignIn,msEdgeUpdateLaunchServicesPreferredVersion --enable-features=CDPScreenshotNewSurface --allow-pre-commit-input --disable-hang-monitor --disable-ipc-flooding-protection --disable-popup-blocking --disable-prompt-on-repost --disable-renderer-backgrounding --disable-updater-scheduler --force-color-profile=srgb --metrics-recording-only --no-first-run --password-store=basic --use-mock-keychain --no-service-autorun --export-tagged-pdf --disable-search-engine-choice-screen --unsafely-disable-devtools-self-xss-warnings --edge-skip-compat-layer-relaunch --disable-infobars --disable-search-engine-choice-screen --disable-sync --enable-unsafe-swiftshader --headless --hide-scrollbars --mute-audio --blink-settings=primaryHoverType=2,availableHoverTypes=2,primaryPointerType=4,availablePointerTypes=4 --no-sandbox --disable-background-networking --disable-sync --no-first-run --host-resolver-rules=MAP * ~NOTFOUND --proxy-server=127.0.0.1:9 --user-data-dir=/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/playwright_chromiumdev_profile-PvIvm0 --remote-debugging-pipe --no-startup-window
E           <launched> pid=76350
E           Call log:
E             - <launching> /Applications/Google Chrome.app/Contents/MacOS/Google Chrome --disable-field-trial-config --disable-background-networking --disable-background-timer-throttling --disable-backgrounding-occluded-windows --disable-back-forward-cache --disable-breakpad --disable-client-side-phishing-detection --disable-component-extensions-with-background-pages --disable-component-update --no-default-browser-check --disable-default-apps --disable-dev-shm-usage --disable-edgeupdater --disable-extensions --disable-features=AvoidUnnecessaryBeforeUnloadCheckSync,DestroyProfileOnBrowserClose,DialMediaRouteProvider,GlobalMediaControls,HttpsUpgrades,LensOverlay,MediaRouter,PaintHolding,ThirdPartyStoragePartitioning,BlockOriginHeaderModificationOnRedirect,Translate,AutoDeElevate,OptimizationHints,msForceBrowserSignIn,msEdgeUpdateLaunchServicesPreferredVersion --enable-features=CDPScreenshotNewSurface --allow-pre-commit-input --disable-hang-monitor --disable-ipc-flooding-protection --disable-popup-blocking --disable-prompt-on-repost --disable-renderer-backgrounding --disable-updater-scheduler --force-color-profile=srgb --metrics-recording-only --no-first-run --password-store=basic --use-mock-keychain --no-service-autorun --export-tagged-pdf --disable-search-engine-choice-screen --unsafely-disable-devtools-self-xss-warnings --edge-skip-compat-layer-relaunch --disable-infobars --disable-search-engine-choice-screen --disable-sync --enable-unsafe-swiftshader --headless --hide-scrollbars --mute-audio --blink-settings=primaryHoverType=2,availableHoverTypes=2,primaryPointerType=4,availablePointerTypes=4 --no-sandbox --disable-background-networking --disable-sync --no-first-run --host-resolver-rules=MAP * ~NOTFOUND --proxy-server=127.0.0.1:9 --user-data-dir=/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/playwright_chromiumdev_profile-PvIvm0 --remote-debugging-pipe --no-startup-window
E             - <launched> pid=76350
E             - [pid=76350] <gracefully close start>
E             - [pid=76350] <kill>
E             - [pid=76350] <will force kill>
E             - [pid=76350] exception while trying to kill process: Error: kill EPERM
E             - [pid=76350] <process did exit: exitCode=null, signal=SIGABRT>
E             - [pid=76350] starting temporary directories cleanup
E             - [pid=76350] finished temporary directories cleanup
E             - [pid=76350] <gracefully close end>

/Users/imac/Antigravity-repo/.venv/lib/python3.14/site-packages/playwright/_impl/_connection.py:632: TargetClosedError
___ ERROR at setup of test_visibility_return_rechecks_after_throttled_timer ____

    @pytest.fixture
    def page():
        if not Path(CHROME).is_file():
            pytest.skip('local Chromium executable unavailable')
        with sync_playwright() as p:
>           browser = p.chromium.launch(executable_path=CHROME, headless=True,
                                        args=['--disable-background-networking', '--disable-sync', '--no-first-run',
                                              '--host-resolver-rules=MAP * ~NOTFOUND', '--proxy-server=127.0.0.1:9'])

docs/experiments/patches/fixed_q_browser/test_widget.py:44: 
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ 
/Users/imac/Antigravity-repo/.venv/lib/python3.14/site-packages/playwright/sync_api/_generated.py:16814: in launch
    self._sync(
/Users/imac/Antigravity-repo/.venv/lib/python3.14/site-packages/playwright/_impl/_browser_type.py:101: in launch
    await self._channel.send(
/Users/imac/Antigravity-repo/.venv/lib/python3.14/site-packages/playwright/_impl/_connection.py:76: in send
    return await self._connection.wrap_api_call(
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ 

self = <playwright._impl._connection.Connection object at 0x1079a6d50>
cb = <function Channel.send.<locals>.<lambda> at 0x10785b530>
is_internal = False, title = None

    async def wrap_api_call(
        self, cb: Callable[[], Any], is_internal: bool = False, title: str = None
    ) -> Any:
        if self._api_zone.get():
            return await cb()
        task = asyncio.current_task(self._loop)
        parsed_st = _attach_api_call_information(
            getattr(task, "__pw_stack__", None) or _capture_stack_trace(),
            is_internal,
            title,
        )
        self._api_zone.set(parsed_st)
        try:
            return await cb()
        except Exception as error:
>           raise rewrite_error(error, f"{parsed_st['apiName']}: {error}") from None
E           playwright._impl._errors.TargetClosedError: BrowserType.launch: Target page, context or browser has been closed
E           Browser logs:
E           
E           <launching> /Applications/Google Chrome.app/Contents/MacOS/Google Chrome --disable-field-trial-config --disable-background-networking --disable-background-timer-throttling --disable-backgrounding-occluded-windows --disable-back-forward-cache --disable-breakpad --disable-client-side-phishing-detection --disable-component-extensions-with-background-pages --disable-component-update --no-default-browser-check --disable-default-apps --disable-dev-shm-usage --disable-edgeupdater --disable-extensions --disable-features=AvoidUnnecessaryBeforeUnloadCheckSync,DestroyProfileOnBrowserClose,DialMediaRouteProvider,GlobalMediaControls,HttpsUpgrades,LensOverlay,MediaRouter,PaintHolding,ThirdPartyStoragePartitioning,BlockOriginHeaderModificationOnRedirect,Translate,AutoDeElevate,OptimizationHints,msForceBrowserSignIn,msEdgeUpdateLaunchServicesPreferredVersion --enable-features=CDPScreenshotNewSurface --allow-pre-commit-input --disable-hang-monitor --disable-ipc-flooding-protection --disable-popup-blocking --disable-prompt-on-repost --disable-renderer-backgrounding --disable-updater-scheduler --force-color-profile=srgb --metrics-recording-only --no-first-run --password-store=basic --use-mock-keychain --no-service-autorun --export-tagged-pdf --disable-search-engine-choice-screen --unsafely-disable-devtools-self-xss-warnings --edge-skip-compat-layer-relaunch --disable-infobars --disable-search-engine-choice-screen --disable-sync --enable-unsafe-swiftshader --headless --hide-scrollbars --mute-audio --blink-settings=primaryHoverType=2,availableHoverTypes=2,primaryPointerType=4,availablePointerTypes=4 --no-sandbox --disable-background-networking --disable-sync --no-first-run --host-resolver-rules=MAP * ~NOTFOUND --proxy-server=127.0.0.1:9 --user-data-dir=/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/playwright_chromiumdev_profile-AzVuUP --remote-debugging-pipe --no-startup-window
E           <launched> pid=76355
E           Call log:
E             - <launching> /Applications/Google Chrome.app/Contents/MacOS/Google Chrome --disable-field-trial-config --disable-background-networking --disable-background-timer-throttling --disable-backgrounding-occluded-windows --disable-back-forward-cache --disable-breakpad --disable-client-side-phishing-detection --disable-component-extensions-with-background-pages --disable-component-update --no-default-browser-check --disable-default-apps --disable-dev-shm-usage --disable-edgeupdater --disable-extensions --disable-features=AvoidUnnecessaryBeforeUnloadCheckSync,DestroyProfileOnBrowserClose,DialMediaRouteProvider,GlobalMediaControls,HttpsUpgrades,LensOverlay,MediaRouter,PaintHolding,ThirdPartyStoragePartitioning,BlockOriginHeaderModificationOnRedirect,Translate,AutoDeElevate,OptimizationHints,msForceBrowserSignIn,msEdgeUpdateLaunchServicesPreferredVersion --enable-features=CDPScreenshotNewSurface --allow-pre-commit-input --disable-hang-monitor --disable-ipc-flooding-protection --disable-popup-blocking --disable-prompt-on-repost --disable-renderer-backgrounding --disable-updater-scheduler --force-color-profile=srgb --metrics-recording-only --no-first-run --password-store=basic --use-mock-keychain --no-service-autorun --export-tagged-pdf --disable-search-engine-choice-screen --unsafely-disable-devtools-self-xss-warnings --edge-skip-compat-layer-relaunch --disable-infobars --disable-search-engine-choice-screen --disable-sync --enable-unsafe-swiftshader --headless --hide-scrollbars --mute-audio --blink-settings=primaryHoverType=2,availableHoverTypes=2,primaryPointerType=4,availablePointerTypes=4 --no-sandbox --disable-background-networking --disable-sync --no-first-run --host-resolver-rules=MAP * ~NOTFOUND --proxy-server=127.0.0.1:9 --user-data-dir=/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/playwright_chromiumdev_profile-AzVuUP --remote-debugging-pipe --no-startup-window
E             - <launched> pid=76355
E             - [pid=76355] <gracefully close start>
E             - [pid=76355] <kill>
E             - [pid=76355] <will force kill>
E             - [pid=76355] exception while trying to kill process: Error: kill EPERM
E             - [pid=76355] <process did exit: exitCode=null, signal=SIGABRT>
E             - [pid=76355] starting temporary directories cleanup
E             - [pid=76355] finished temporary directories cleanup
E             - [pid=76355] <gracefully close end>

/Users/imac/Antigravity-repo/.venv/lib/python3.14/site-packages/playwright/_impl/_connection.py:632: TargetClosedError
=========================== short test summary info ============================
ERROR docs/experiments/patches/fixed_q_browser/test_widget.py::test_active_receipt_visible_and_expires_without_reload
ERROR docs/experiments/patches/fixed_q_browser/test_widget.py::test_stale_at_render_never_shows_active_receipt
ERROR docs/experiments/patches/fixed_q_browser/test_widget.py::test_visibility_return_rechecks_after_throttled_timer
3 errors in 2.24s
```

### `docs/experiments/patches/fixed_q_chain`

```text

==================================== ERRORS ====================================
_ ERROR collecting docs/experiments/patches/fixed_q_chain/test_live_binding.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/fixed_q_chain/test_live_binding.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/fixed_q_chain/test_live_binding.py:15: in <module>
    from fixed_q_evidence import validate, _digest
E   ModuleNotFoundError: No module named 'fixed_q_evidence'
_ ERROR collecting docs/experiments/patches/fixed_q_chain/test_spec_boundaries.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/fixed_q_chain/test_spec_boundaries.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/fixed_q_chain/test_spec_boundaries.py:13: in <module>
    from fixed_q_diagnostic import band, quote_math
E   ModuleNotFoundError: No module named 'fixed_q_diagnostic'
_ ERROR collecting docs/experiments/patches/fixed_q_chain/test_ui_receipt_audit.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/fixed_q_chain/test_ui_receipt_audit.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/fixed_q_chain/test_ui_receipt_audit.py:9: in <module>
    import test_live_binding as chain
docs/experiments/patches/fixed_q_chain/test_live_binding.py:15: in <module>
    from fixed_q_evidence import validate, _digest
E   ModuleNotFoundError: No module named 'fixed_q_evidence'
=========================== short test summary info ============================
ERROR docs/experiments/patches/fixed_q_chain/test_live_binding.py
ERROR docs/experiments/patches/fixed_q_chain/test_spec_boundaries.py
ERROR docs/experiments/patches/fixed_q_chain/test_ui_receipt_audit.py
!!!!!!!!!!!!!!!!!!! Interrupted: 3 errors during collection !!!!!!!!!!!!!!!!!!!!
3 errors in 1.83s
```

### `docs/experiments/patches/fixed_q_pipeline_qa`

```text

==================================== ERRORS ====================================
_ ERROR collecting docs/experiments/patches/fixed_q_pipeline_qa/test_pipeline.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/fixed_q_pipeline_qa/test_pipeline.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/fixed_q_pipeline_qa/test_pipeline.py:17: in <module>
    from fixed_q_evidence import validate
E   ModuleNotFoundError: No module named 'fixed_q_evidence'
=========================== short test summary info ============================
ERROR docs/experiments/patches/fixed_q_pipeline_qa/test_pipeline.py
!!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!
1 error in 1.61s
```

### `docs/experiments/patches/hk_forward_audit`

```text
F.FFF                                                                    [100%]
=================================== FAILURES ===================================
________ test_legacy_ready_and_frozen_verdict_not_replayed_on_migration ________

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2991/test_legacy_ready_and_frozen_v0')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x108f9a2c0>

    def test_legacy_ready_and_frozen_verdict_not_replayed_on_migration(tmp_path,monkeypatch):
        test=item('energy_off')
        monkeypatch.setattr(tracker,'FORWARD_TESTS',(test,))
        monkeypatch.setattr(tracker,'_registered_tests',lambda *a,**kw:())
        board=FakeBoard();monkeypatch.setattr(tracker,'_forward_board',lambda:board)
        state={'forward_tracker':{'paired':{test.key:79}}}
        sent=[]
        def notify(message):sent.append(message);return True
        tracker.remind(state,root=tmp_path,ledger_path=None,notify=notify)
        assert len(sent)==1 and board.rows[0]['status']=='ready'
        assert board.rows[0]['note']=='已核實兩臂配對（上次評估）'
        state['forward_tracker']['judged']={test.key:{'line':'建議拎走能量（等你決定）',
            'count':60,'decided_at':'synthetic','passed':True,'first_enough_notify':True}}
        assert tracker.progress(test,root=tmp_path,ledger={},state=state)['status']=='decided'
        tracker.remind(state,root=tmp_path,ledger_path=None,notify=notify)
        assert len(sent)==1  # No reliable record that legacy decisions need replay.
>       assert board.rows[0]['review_stage']=='awaiting_choice'
               ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E       KeyError: 'review_stage'

docs/experiments/patches/hk_forward_audit/test_ready_projection.py:39: KeyError
_____ test_compare_failure_leaves_above_threshold_paired_without_judgment ______

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2991/test_compare_failure_leaves_ab0')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x108f9a190>

    def test_compare_failure_leaves_above_threshold_paired_without_judgment(tmp_path,monkeypatch):
        test=item('thin_shrink_post_live')
        monkeypatch.setattr(tracker,'FORWARD_TESTS',(test,))
        monkeypatch.setattr(tracker,'_harness_count',lambda *args:70)
        monkeypatch.setattr(tracker,'_eligible_keys',lambda *args:set(range(70)))
        calls=[]
        def fake_cmd(cmd,**kwargs):
            calls.append(cmd)
            return (1,'synthetic failure') if cmd[2]=='compare' else (0,'ok')
        state={}
        lines=tracker.judge_ready(state,root=tmp_path,run_cmd=fake_cmd,harness=tmp_path/'harness.py',
                                  python='python',out_dir=tmp_path/'out',stamp=lambda:'synthetic')
        assert len(calls)==3
        assert any('自動判失敗' in line for line in lines)
        assert test.key not in state['forward_tracker']['judged']
        assert state['forward_tracker']['paired'][test.key]==70
        out=tracker.progress(test,root=tmp_path,ledger={},state=state)
>       assert out['status']=='ready' and out['review_stage']=='retry'
                                          ^^^^^^^^^^^^^^^^^^^
E       KeyError: 'review_stage'

docs/experiments/patches/hk_forward_audit/test_ready_projection.py:73: KeyError
_______ test_newly_frozen_verdict_has_own_receipt_even_after_first_ready _______

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2991/test_newly_frozen_verdict_has_0')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x108fe5eb0>

    def test_newly_frozen_verdict_has_own_receipt_even_after_first_ready(tmp_path, monkeypatch):
        import json
        test=item('energy_off')
        monkeypatch.setattr(tracker,'FORWARD_TESTS',(test,))
        monkeypatch.setattr(tracker,'_registered_tests',lambda *a,**kw:())
        monkeypatch.setattr(tracker,'_harness_count',lambda *args:79)
        keys={('a',n) for n in range(79)}
        monkeypatch.setattr(tracker,'_eligible_keys',lambda *args:keys)
        board=FakeBoard()
        monkeypatch.setattr(tracker,'_forward_board',lambda:board)
        state={'forward_tracker':{'paired':{test.key:79}}}
        meta=state['forward_tracker']
        sent=[]
        def send(ok):
            return tracker.remind(state,root=tmp_path,ledger_path=None,notify=lambda m: sent.append(m) or ok)
        assert len(send(True))==1
>       assert board.rows[0]['review_stage']=='verification'
               ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E       KeyError: 'review_stage'

docs/experiments/patches/hk_forward_audit/test_ready_projection.py:95: KeyError
_____________ test_comparison_malformed_or_unchanged_never_frozen ______________

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2991/test_comparison_malformed_or_u0')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x1091357b0>

    def test_comparison_malformed_or_unchanged_never_frozen(tmp_path,monkeypatch):
        import json
        test=item('thin_shrink_post_live')
        monkeypatch.setattr(tracker,'FORWARD_TESTS',(test,))
        monkeypatch.setattr(tracker,'_harness_count',lambda *args:70)
        monkeypatch.setattr(tracker,'_eligible_keys',lambda *args:{('a',i) for i in range(70)})
        state={}
        def run(cmd,**kwargs):
            out=Path(cmd[cmd.index('--out')+1])
            if cmd[2]!='compare':out.write_text('ok')
            elif payload is not None:out.write_text(payload)
            return 0,'irrelevant'
        def report(gold):
            return json.dumps({'races':70,'races_with_ranking_change':3,'verdict':{'detail':{
                'primary':{'gold':{'delta':gold},'good_positional':{'delta':0}},
                'ranking':{'ndcg_at5':{'delta':0}}}}})
        opts=dict(root=tmp_path,run_cmd=run,harness=tmp_path/'harness.py',python='python',
                  out_dir=tmp_path/'out',stamp=lambda:'synthetic')
        path=tmp_path/'out'/test.experiment/test.key/'compare.json'
        path.parent.mkdir(parents=True)
        path.write_text(report(0.2))
        for payload in (None,'{','[]',report(True),report(float('nan')),report('0.1')):
            tracker.judge_ready(state,**opts)
            meta=state['forward_tracker']
>           assert test.key not in meta['judged'] and test.key in meta['comparison_issues']
E           AssertionError: assert ('thin_shrink_post_live' not in {'thin_shrink_post_live': {'line': '薄證據收窄上線後 vs 冇收窄（EXP-20261119-05）forward 70 場：Gold Δ +20.00pp、Good Δ +0.00pp、NDCG Δ +0.0000 → 建議退回（等你決定）', 'count': 70, 'decided_at': 'synthetic', 'passed': True, ...}})
E            +  where 'thin_shrink_post_live' = ForwardTest(key='thin_shrink_post_live', label='薄證據收窄上線後 vs 冇收窄', experiment='EXP-20261119-05', kind='harness_ab', min...old、Good、NDCG@5 Δ 全部 ≥ 0 → 建議退回（等你決定）；否則保留', decided='', extra={'pass_verdict': '建議退回（等你決定）'}, cohort=(), direction='').key

docs/experiments/patches/hk_forward_audit/test_ready_projection.py:140: AssertionError
=========================== short test summary info ============================
FAILED docs/experiments/patches/hk_forward_audit/test_ready_projection.py::test_legacy_ready_and_frozen_verdict_not_replayed_on_migration
FAILED docs/experiments/patches/hk_forward_audit/test_ready_projection.py::test_compare_failure_leaves_above_threshold_paired_without_judgment
FAILED docs/experiments/patches/hk_forward_audit/test_ready_projection.py::test_newly_frozen_verdict_has_own_receipt_even_after_first_ready
FAILED docs/experiments/patches/hk_forward_audit/test_ready_projection.py::test_comparison_malformed_or_unchanged_never_frozen
4 failed, 1 passed in 0.37s
```

### `docs/experiments/patches/hk_jackpot_uncertainty`

```text

==================================== ERRORS ====================================
_ ERROR collecting docs/experiments/patches/hk_jackpot_uncertainty/test_study.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/hk_jackpot_uncertainty/test_study.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/hk_jackpot_uncertainty/test_study.py:2: in <module>
    from study import bootstrap, daily_counts, paired, DRAWS
docs/experiments/patches/hk_jackpot_uncertainty/study.py:17: in <module>
    import jackpot_diagnostic as canonical
E   ModuleNotFoundError: No module named 'jackpot_diagnostic'
=========================== short test summary info ============================
ERROR docs/experiments/patches/hk_jackpot_uncertainty/test_study.py
!!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!
1 error in 0.42s
```

### `docs/experiments/patches/hkjc_conditions`

```text

==================================== ERRORS ====================================
_ ERROR collecting docs/experiments/patches/hkjc_conditions/test_confidence_days.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/hkjc_conditions/test_confidence_days.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/hkjc_conditions/test_confidence_days.py:7: in <module>
    import confidence_days as days
docs/experiments/patches/hkjc_conditions/confidence_days.py:16: in <module>
    import dataset
docs/experiments/patches/hkjc_conditions/dataset.py:27: in <module>
    _spec.loader.exec_module(replay)
docs/experiments/patches/hkjc_paired_dividends/preview_replay.py:20: in <module>
    _spec.loader.exec_module(base)
docs/experiments/patches/hkjc_paired_dividends/aggregate.py:20: in <module>
    import leader_payoff_diagnostic as historic  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'leader_payoff_diagnostic'
_ ERROR collecting docs/experiments/patches/hkjc_conditions/test_daily_leg_order.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/hkjc_conditions/test_daily_leg_order.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/hkjc_conditions/test_daily_leg_order.py:9: in <module>
    import daily_leg_order as daily
docs/experiments/patches/hkjc_conditions/daily_leg_order.py:15: in <module>
    import roster_sensitivity as rs
docs/experiments/patches/hkjc_conditions/roster_sensitivity.py:9: in <module>
    import coverage_replay
docs/experiments/patches/hkjc_conditions/coverage_replay.py:7: in <module>
    import roster_replay as replay
docs/experiments/patches/hkjc_conditions/roster_replay.py:7: in <module>
    import dataset
docs/experiments/patches/hkjc_conditions/dataset.py:27: in <module>
    _spec.loader.exec_module(replay)
docs/experiments/patches/hkjc_paired_dividends/preview_replay.py:20: in <module>
    _spec.loader.exec_module(base)
docs/experiments/patches/hkjc_paired_dividends/aggregate.py:20: in <module>
    import leader_payoff_diagnostic as historic  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'leader_payoff_diagnostic'
__ ERROR collecting docs/experiments/patches/hkjc_conditions/test_dataset.py ___
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/hkjc_conditions/test_dataset.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/hkjc_conditions/test_dataset.py:6: in <module>
    import dataset as d
docs/experiments/patches/hkjc_conditions/dataset.py:27: in <module>
    _spec.loader.exec_module(replay)
docs/experiments/patches/hkjc_paired_dividends/preview_replay.py:20: in <module>
    _spec.loader.exec_module(base)
docs/experiments/patches/hkjc_paired_dividends/aggregate.py:20: in <module>
    import leader_payoff_diagnostic as historic  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'leader_payoff_diagnostic'
_ ERROR collecting docs/experiments/patches/hkjc_conditions/test_dead_heat_audit.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/hkjc_conditions/test_dead_heat_audit.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/hkjc_conditions/test_dead_heat_audit.py:5: in <module>
    import dead_heat_audit as m
docs/experiments/patches/hkjc_conditions/dead_heat_audit.py:10: in <module>
    import dataset
docs/experiments/patches/hkjc_conditions/dataset.py:27: in <module>
    _spec.loader.exec_module(replay)
docs/experiments/patches/hkjc_paired_dividends/preview_replay.py:20: in <module>
    _spec.loader.exec_module(base)
docs/experiments/patches/hkjc_paired_dividends/aggregate.py:20: in <module>
    import leader_payoff_diagnostic as historic  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'leader_payoff_diagnostic'
_ ERROR collecting docs/experiments/patches/hkjc_conditions/test_dead_heat_place.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/hkjc_conditions/test_dead_heat_place.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/hkjc_conditions/test_dead_heat_place.py:5: in <module>
    import dead_heat_place as p
docs/experiments/patches/hkjc_conditions/dead_heat_place.py:13: in <module>
    import dataset
docs/experiments/patches/hkjc_conditions/dataset.py:27: in <module>
    _spec.loader.exec_module(replay)
docs/experiments/patches/hkjc_paired_dividends/preview_replay.py:20: in <module>
    _spec.loader.exec_module(base)
docs/experiments/patches/hkjc_paired_dividends/aggregate.py:20: in <module>
    import leader_payoff_diagnostic as historic  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'leader_payoff_diagnostic'
_ ERROR collecting docs/experiments/patches/hkjc_conditions/test_drop_stress.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/hkjc_conditions/test_drop_stress.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/hkjc_conditions/test_drop_stress.py:2: in <module>
    from drop_stress import influence
docs/experiments/patches/hkjc_conditions/drop_stress.py:8: in <module>
    import class_replay as base
docs/experiments/patches/hkjc_conditions/class_replay.py:9: in <module>
    import dataset
docs/experiments/patches/hkjc_conditions/dataset.py:27: in <module>
    _spec.loader.exec_module(replay)
docs/experiments/patches/hkjc_paired_dividends/preview_replay.py:20: in <module>
    _spec.loader.exec_module(base)
docs/experiments/patches/hkjc_paired_dividends/aggregate.py:20: in <module>
    import leader_payoff_diagnostic as historic  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'leader_payoff_diagnostic'
_ ERROR collecting docs/experiments/patches/hkjc_conditions/test_paired_class_dividends.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/hkjc_conditions/test_paired_class_dividends.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/hkjc_conditions/test_paired_class_dividends.py:6: in <module>
    import paired_class_dividends as lab
docs/experiments/patches/hkjc_conditions/paired_class_dividends.py:8: in <module>
    import dataset
docs/experiments/patches/hkjc_conditions/dataset.py:27: in <module>
    _spec.loader.exec_module(replay)
docs/experiments/patches/hkjc_paired_dividends/preview_replay.py:20: in <module>
    _spec.loader.exec_module(base)
docs/experiments/patches/hkjc_paired_dividends/aggregate.py:20: in <module>
    import leader_payoff_diagnostic as historic  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'leader_payoff_diagnostic'
_ ERROR collecting docs/experiments/patches/hkjc_conditions/test_paired_class_drop.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/hkjc_conditions/test_paired_class_drop.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/hkjc_conditions/test_paired_class_drop.py:7: in <module>
    import paired_class_drop as lab
docs/experiments/patches/hkjc_conditions/paired_class_drop.py:11: in <module>
    import dataset
docs/experiments/patches/hkjc_conditions/dataset.py:27: in <module>
    _spec.loader.exec_module(replay)
docs/experiments/patches/hkjc_paired_dividends/preview_replay.py:20: in <module>
    _spec.loader.exec_module(base)
docs/experiments/patches/hkjc_paired_dividends/aggregate.py:20: in <module>
    import leader_payoff_diagnostic as historic  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'leader_payoff_diagnostic'
_ ERROR collecting docs/experiments/patches/hkjc_conditions/test_paired_class_order.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/hkjc_conditions/test_paired_class_order.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/hkjc_conditions/test_paired_class_order.py:8: in <module>
    import paired_class_order as order
docs/experiments/patches/hkjc_conditions/paired_class_order.py:6: in <module>
    import dataset
docs/experiments/patches/hkjc_conditions/dataset.py:27: in <module>
    _spec.loader.exec_module(replay)
docs/experiments/patches/hkjc_paired_dividends/preview_replay.py:20: in <module>
    _spec.loader.exec_module(base)
docs/experiments/patches/hkjc_paired_dividends/aggregate.py:20: in <module>
    import leader_payoff_diagnostic as historic  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'leader_payoff_diagnostic'
_ ERROR collecting docs/experiments/patches/hkjc_conditions/test_relative_weight.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/hkjc_conditions/test_relative_weight.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/hkjc_conditions/test_relative_weight.py:8: in <module>
    import relative_weight as lab
docs/experiments/patches/hkjc_conditions/relative_weight.py:9: in <module>
    import dataset
docs/experiments/patches/hkjc_conditions/dataset.py:27: in <module>
    _spec.loader.exec_module(replay)
docs/experiments/patches/hkjc_paired_dividends/preview_replay.py:20: in <module>
    _spec.loader.exec_module(base)
docs/experiments/patches/hkjc_paired_dividends/aggregate.py:20: in <module>
    import leader_payoff_diagnostic as historic  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'leader_payoff_diagnostic'
_ ERROR collecting docs/experiments/patches/hkjc_conditions/test_roster_sensitivity.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/hkjc_conditions/test_roster_sensitivity.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/hkjc_conditions/test_roster_sensitivity.py:8: in <module>
    import roster_sensitivity as subject
docs/experiments/patches/hkjc_conditions/roster_sensitivity.py:9: in <module>
    import coverage_replay
docs/experiments/patches/hkjc_conditions/coverage_replay.py:7: in <module>
    import roster_replay as replay
docs/experiments/patches/hkjc_conditions/roster_replay.py:7: in <module>
    import dataset
docs/experiments/patches/hkjc_conditions/dataset.py:27: in <module>
    _spec.loader.exec_module(replay)
docs/experiments/patches/hkjc_paired_dividends/preview_replay.py:20: in <module>
    _spec.loader.exec_module(base)
docs/experiments/patches/hkjc_paired_dividends/aggregate.py:20: in <module>
    import leader_payoff_diagnostic as historic  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'leader_payoff_diagnostic'
_ ERROR collecting docs/experiments/patches/hkjc_conditions/test_selection_coverage.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/hkjc_conditions/test_selection_coverage.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/hkjc_conditions/test_selection_coverage.py:8: in <module>
    import selection_coverage as tool
docs/experiments/patches/hkjc_conditions/selection_coverage.py:14: in <module>
    import three_leg
docs/experiments/patches/hkjc_paired_dividends/three_leg.py:16: in <module>
    _spec.loader.exec_module(base)
docs/experiments/patches/hkjc_paired_dividends/aggregate.py:20: in <module>
    import leader_payoff_diagnostic as historic  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'leader_payoff_diagnostic'
_ ERROR collecting docs/experiments/patches/hkjc_conditions/test_straight_neighbors.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/hkjc_conditions/test_straight_neighbors.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/hkjc_conditions/test_straight_neighbors.py:7: in <module>
    import straight_neighbors as study
docs/experiments/patches/hkjc_conditions/straight_neighbors.py:10: in <module>
    import dataset
docs/experiments/patches/hkjc_conditions/dataset.py:27: in <module>
    _spec.loader.exec_module(replay)
docs/experiments/patches/hkjc_paired_dividends/preview_replay.py:20: in <module>
    _spec.loader.exec_module(base)
docs/experiments/patches/hkjc_paired_dividends/aggregate.py:20: in <module>
    import leader_payoff_diagnostic as historic  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'leader_payoff_diagnostic'
_ ERROR collecting docs/experiments/patches/hkjc_conditions/test_three_leg_uncertainty.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/hkjc_conditions/test_three_leg_uncertainty.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/hkjc_conditions/test_three_leg_uncertainty.py:8: in <module>
    import three_leg_uncertainty as tool
docs/experiments/patches/hkjc_conditions/three_leg_uncertainty.py:10: in <module>
    import confidence_days as plan
docs/experiments/patches/hkjc_conditions/confidence_days.py:16: in <module>
    import dataset
docs/experiments/patches/hkjc_conditions/dataset.py:27: in <module>
    _spec.loader.exec_module(replay)
docs/experiments/patches/hkjc_paired_dividends/preview_replay.py:20: in <module>
    _spec.loader.exec_module(base)
docs/experiments/patches/hkjc_paired_dividends/aggregate.py:20: in <module>
    import leader_payoff_diagnostic as historic  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'leader_payoff_diagnostic'
_ ERROR collecting docs/experiments/patches/hkjc_conditions/test_unknown_neighbors.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/hkjc_conditions/test_unknown_neighbors.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/hkjc_conditions/test_unknown_neighbors.py:7: in <module>
    import unknown_neighbors as study
docs/experiments/patches/hkjc_conditions/unknown_neighbors.py:8: in <module>
    import straight_neighbors as study
docs/experiments/patches/hkjc_conditions/straight_neighbors.py:10: in <module>
    import dataset
docs/experiments/patches/hkjc_conditions/dataset.py:27: in <module>
    _spec.loader.exec_module(replay)
docs/experiments/patches/hkjc_paired_dividends/preview_replay.py:20: in <module>
    _spec.loader.exec_module(base)
docs/experiments/patches/hkjc_paired_dividends/aggregate.py:20: in <module>
    import leader_payoff_diagnostic as historic  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'leader_payoff_diagnostic'
=========================== short test summary info ============================
ERROR docs/experiments/patches/hkjc_conditions/test_confidence_days.py
ERROR docs/experiments/patches/hkjc_conditions/test_daily_leg_order.py
ERROR docs/experiments/patches/hkjc_conditions/test_dataset.py
ERROR docs/experiments/patches/hkjc_conditions/test_dead_heat_audit.py
ERROR docs/experiments/patches/hkjc_conditions/test_dead_heat_place.py
ERROR docs/experiments/patches/hkjc_conditions/test_drop_stress.py
ERROR docs/experiments/patches/hkjc_conditions/test_paired_class_dividends.py
ERROR docs/experiments/patches/hkjc_conditions/test_paired_class_drop.py
ERROR docs/experiments/patches/hkjc_conditions/test_paired_class_order.py
ERROR docs/experiments/patches/hkjc_conditions/test_relative_weight.py
ERROR docs/experiments/patches/hkjc_conditions/test_roster_sensitivity.py
ERROR docs/experiments/patches/hkjc_conditions/test_selection_coverage.py
ERROR docs/experiments/patches/hkjc_conditions/test_straight_neighbors.py
ERROR docs/experiments/patches/hkjc_conditions/test_three_leg_uncertainty.py
ERROR docs/experiments/patches/hkjc_conditions/test_unknown_neighbors.py
!!!!!!!!!!!!!!!!!!! Interrupted: 15 errors during collection !!!!!!!!!!!!!!!!!!!
15 errors in 1.41s
```

### `docs/experiments/patches/hkjc_paired_dividends`

```text

==================================== ERRORS ====================================
_ ERROR collecting docs/experiments/patches/hkjc_paired_dividends/test_hk_leg_invariants.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/hkjc_paired_dividends/test_hk_leg_invariants.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/hkjc_paired_dividends/test_hk_leg_invariants.py:9: in <module>
    import three_leg as t
docs/experiments/patches/hkjc_paired_dividends/three_leg.py:16: in <module>
    _spec.loader.exec_module(base)
docs/experiments/patches/hkjc_paired_dividends/aggregate.py:20: in <module>
    import leader_payoff_diagnostic as historic  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'leader_payoff_diagnostic'
_ ERROR collecting docs/experiments/patches/hkjc_paired_dividends/test_pair.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/hkjc_paired_dividends/test_pair.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/hkjc_paired_dividends/test_pair.py:17: in <module>
    a = load("aggregate")
        ^^^^^^^^^^^^^^^^^
docs/experiments/patches/hkjc_paired_dividends/test_pair.py:13: in load
    spec.loader.exec_module(module)
docs/experiments/patches/hkjc_paired_dividends/aggregate.py:20: in <module>
    import leader_payoff_diagnostic as historic  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'leader_payoff_diagnostic'
_ ERROR collecting docs/experiments/patches/hkjc_paired_dividends/test_preview_replay.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/hkjc_paired_dividends/test_preview_replay.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/hkjc_paired_dividends/test_preview_replay.py:8: in <module>
    import preview_replay as r
docs/experiments/patches/hkjc_paired_dividends/preview_replay.py:20: in <module>
    _spec.loader.exec_module(base)
docs/experiments/patches/hkjc_paired_dividends/aggregate.py:20: in <module>
    import leader_payoff_diagnostic as historic  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'leader_payoff_diagnostic'
_ ERROR collecting docs/experiments/patches/hkjc_paired_dividends/test_three_leg.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/hkjc_paired_dividends/test_three_leg.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/hkjc_paired_dividends/test_three_leg.py:7: in <module>
    import three_leg as m
docs/experiments/patches/hkjc_paired_dividends/three_leg.py:16: in <module>
    _spec.loader.exec_module(base)
docs/experiments/patches/hkjc_paired_dividends/aggregate.py:20: in <module>
    import leader_payoff_diagnostic as historic  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'leader_payoff_diagnostic'
_ ERROR collecting docs/experiments/patches/hkjc_paired_dividends/test_trifecta_bankers.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/hkjc_paired_dividends/test_trifecta_bankers.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/hkjc_paired_dividends/test_trifecta_bankers.py:5: in <module>
    import trifecta_bankers as mod
docs/experiments/patches/hkjc_paired_dividends/trifecta_bankers.py:9: in <module>
    import preview_replay as replay
docs/experiments/patches/hkjc_paired_dividends/preview_replay.py:20: in <module>
    _spec.loader.exec_module(base)
docs/experiments/patches/hkjc_paired_dividends/aggregate.py:20: in <module>
    import leader_payoff_diagnostic as historic  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'leader_payoff_diagnostic'
_ ERROR collecting docs/experiments/patches/hkjc_paired_dividends/test_union_calibration.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/hkjc_paired_dividends/test_union_calibration.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/hkjc_paired_dividends/test_union_calibration.py:5: in <module>
    import union_calibration as calibration
docs/experiments/patches/hkjc_paired_dividends/union_calibration.py:10: in <module>
    import preview_replay as replay
docs/experiments/patches/hkjc_paired_dividends/preview_replay.py:20: in <module>
    _spec.loader.exec_module(base)
docs/experiments/patches/hkjc_paired_dividends/aggregate.py:20: in <module>
    import leader_payoff_diagnostic as historic  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'leader_payoff_diagnostic'
_ ERROR collecting docs/experiments/patches/hkjc_paired_dividends/test_verified_withdrawals.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/hkjc_paired_dividends/test_verified_withdrawals.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/hkjc_paired_dividends/test_verified_withdrawals.py:7: in <module>
    import three_leg as m
docs/experiments/patches/hkjc_paired_dividends/three_leg.py:16: in <module>
    _spec.loader.exec_module(base)
docs/experiments/patches/hkjc_paired_dividends/aggregate.py:20: in <module>
    import leader_payoff_diagnostic as historic  # noqa: E402
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ModuleNotFoundError: No module named 'leader_payoff_diagnostic'
=========================== short test summary info ============================
ERROR docs/experiments/patches/hkjc_paired_dividends/test_hk_leg_invariants.py
ERROR docs/experiments/patches/hkjc_paired_dividends/test_pair.py
ERROR docs/experiments/patches/hkjc_paired_dividends/test_preview_replay.py
ERROR docs/experiments/patches/hkjc_paired_dividends/test_three_leg.py
ERROR docs/experiments/patches/hkjc_paired_dividends/test_trifecta_bankers.py
ERROR docs/experiments/patches/hkjc_paired_dividends/test_union_calibration.py
ERROR docs/experiments/patches/hkjc_paired_dividends/test_verified_withdrawals.py
!!!!!!!!!!!!!!!!!!! Interrupted: 7 errors during collection !!!!!!!!!!!!!!!!!!!!
7 errors in 0.90s
```

### `docs/experiments/patches/market_priority`

```text

==================================== ERRORS ====================================
_ ERROR collecting docs/experiments/patches/market_priority/test_agreement_robustness.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/market_priority/test_agreement_robustness.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/market_priority/test_agreement_robustness.py:12: in <module>
    import agreement_replay as replay
docs/experiments/patches/market_priority/agreement_replay.py:8: in <module>
    from leader_agreement import metrics, summarize
docs/experiments/patches/market_priority/leader_agreement.py:7: in <module>
    from model_priority_audit import _vector
E   ModuleNotFoundError: No module named 'model_priority_audit'
_ ERROR collecting docs/experiments/patches/market_priority/test_conditional_partner.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/market_priority/test_conditional_partner.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/market_priority/test_conditional_partner.py:9: in <module>
    from model_priority_audit import distributions, evaluate
E   ModuleNotFoundError: No module named 'model_priority_audit'
_ ERROR collecting docs/experiments/patches/market_priority/test_gap_contrast.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/market_priority/test_gap_contrast.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/market_priority/test_gap_contrast.py:7: in <module>
    import gap_contrast as g
docs/experiments/patches/market_priority/gap_contrast.py:7: in <module>
    from leader_agreement import _bucket, _size, summarize
docs/experiments/patches/market_priority/leader_agreement.py:7: in <module>
    from model_priority_audit import _vector
E   ModuleNotFoundError: No module named 'model_priority_audit'
_ ERROR collecting docs/experiments/patches/market_priority/test_gap_replay.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/market_priority/test_gap_replay.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/market_priority/test_gap_replay.py:13: in <module>
    import gap_replay as replay
docs/experiments/patches/market_priority/gap_replay.py:4: in <module>
    from agreement_replay import DAY_ROSTER, PRICE_INDEX, day_fingerprint, paired_replay
docs/experiments/patches/market_priority/agreement_replay.py:8: in <module>
    from leader_agreement import metrics, summarize
docs/experiments/patches/market_priority/leader_agreement.py:7: in <module>
    from model_priority_audit import _vector
E   ModuleNotFoundError: No module named 'model_priority_audit'
_ ERROR collecting docs/experiments/patches/market_priority/test_leader_agreement.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/market_priority/test_leader_agreement.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/market_priority/test_leader_agreement.py:8: in <module>
    import leader_agreement as a
docs/experiments/patches/market_priority/leader_agreement.py:7: in <module>
    from model_priority_audit import _vector
E   ModuleNotFoundError: No module named 'model_priority_audit'
_ ERROR collecting docs/experiments/patches/market_priority/test_leader_only.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/market_priority/test_leader_only.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/market_priority/test_leader_only.py:6: in <module>
    from leader_only import metrics, project
docs/experiments/patches/market_priority/leader_only.py:11: in <module>
    from model_priority_audit import MODEL_SHARE, _ordered, _vector, preserve_order
E   ModuleNotFoundError: No module named 'model_priority_audit'
_ ERROR collecting docs/experiments/patches/market_priority/test_leader_replay.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/market_priority/test_leader_replay.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/market_priority/test_leader_replay.py:11: in <module>
    import leader_replay
docs/experiments/patches/market_priority/leader_replay.py:5: in <module>
    from agreement_replay import DAY_ROSTER, PRICE_INDEX, day_fingerprint, paired_replay
docs/experiments/patches/market_priority/agreement_replay.py:8: in <module>
    from leader_agreement import metrics, summarize
docs/experiments/patches/market_priority/leader_agreement.py:7: in <module>
    from model_priority_audit import _vector
E   ModuleNotFoundError: No module named 'model_priority_audit'
_ ERROR collecting docs/experiments/patches/market_priority/test_temperature_daily.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/market_priority/test_temperature_daily.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/market_priority/test_temperature_daily.py:4: in <module>
    from leader_only import metrics
docs/experiments/patches/market_priority/leader_only.py:11: in <module>
    from model_priority_audit import MODEL_SHARE, _ordered, _vector, preserve_order
E   ModuleNotFoundError: No module named 'model_priority_audit'
=========================== short test summary info ============================
ERROR docs/experiments/patches/market_priority/test_agreement_robustness.py
ERROR docs/experiments/patches/market_priority/test_conditional_partner.py
ERROR docs/experiments/patches/market_priority/test_gap_contrast.py
ERROR docs/experiments/patches/market_priority/test_gap_replay.py
ERROR docs/experiments/patches/market_priority/test_leader_agreement.py
ERROR docs/experiments/patches/market_priority/test_leader_only.py
ERROR docs/experiments/patches/market_priority/test_leader_replay.py
ERROR docs/experiments/patches/market_priority/test_temperature_daily.py
!!!!!!!!!!!!!!!!!!! Interrupted: 8 errors during collection !!!!!!!!!!!!!!!!!!!!
8 errors in 0.66s
```

### `docs/experiments/patches/nba_ai_retry`

```text
..F.FFFFFFFFFFFFFFFFFFFFFFFFFF.....FFFFFFF.F                             [100%]
=================================== FAILURES ===================================
_________ test_pending_retry_rejects_numeric_report_identity_mismatch __________

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_pending_retry_rejects_num0')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x10a8f1eb0>

    def test_pending_retry_rejects_numeric_report_identity_mismatch(tmp_path, monkeypatch):
        (tmp_path / f'{DAY}.json').write_text(json.dumps(report(domain='tennis', day='2026-12-18')))
        seed(tmp_path); calls = []
        monkeypatch.setattr(R, 'run_gemini', lambda domain, path: (calls.append(domain) or {'narrative': 'mock', 'hypotheses': []}, ''))
        monkeypatch.setattr(R, 'fact_check', lambda narrative, obj: (narrative, []))
        monkeypatch.setattr(R, 'check_hypotheses', lambda *args: ([], []))
        monkeypatch.setattr(R, 'review_hypotheses', lambda *args: ([], 'mock', ''))
        result = R.retry_pending(today=DAY, root=tmp_path)
>       assert calls == [] and result['writer_healed'] == 0
E       AssertionError: assert (['nba'] == []
E         
E         Left contains one more item: 'nba'
E         Use -v to get more diff)

docs/experiments/patches/nba_ai_retry/test_existing_retry.py:60: AssertionError
_______ test_standard_python_fallback_does_not_prove_all_ai_unavailable ________

    def test_standard_python_fallback_does_not_prove_all_ai_unavailable():
        result = R._python_fallback_review('nba', report())
>       assert '所有 AI 額度暫滿' not in result['narrative']
E       AssertionError: assert '所有 AI 額度暫滿' not in '⚠️ 所有 AI 額度...摘要數據：legs=3。'
E         
E         '所有 AI 額度暫滿' is contained here:
E           ⚠️ 所有 AI 額度暫滿，以下係 Python 確定性摘要（額度恢復後會自動補跑 AI 深度解讀）：摘要數據：legs=3。
E         ?    ++++++++++

docs/experiments/patches/nba_ai_retry/test_existing_retry.py:75: AssertionError
_ test_invalid_nba_report_skips_writer_and_preserves_pending[domain_tennis-row0] _

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_0')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x10b664d10>
case = 'domain_tennis'
row = {'version': 'post-review-sports-v1', 'domain': 'tennis', 'date': '2026-12-19', 'generated_at': '2026-12-19T03:00:00+00:00', ...}

    @pytest.mark.parametrize('case,row', list(invalid_cases()))
    def test_invalid_nba_report_skips_writer_and_preserves_pending(tmp_path, monkeypatch, case, row):
        path = prepare(tmp_path, row); before = path.read_bytes(); calls = []
        monkeypatch.setattr(R, 'run_gemini', lambda *a: (calls.append(a) or None, 'synthetic'))
        result = R.retry_pending(today=DAY, root=tmp_path)
>       assert calls == [], case
E       AssertionError: domain_tennis
E       assert [('nba', Posi...12-19.json'))] == []
E         
E         Left contains one more item: ('nba', PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_0/2026-12-19.json'))
E         Use -v to get more diff

docs/experiments/patches/nba_ai_retry/test_identity.py:44: AssertionError
_ test_invalid_nba_report_skips_writer_and_preserves_pending[date_2026-12-18-row1] _

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_1')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x10b63c750>
case = 'date_2026-12-18'
row = {'version': 'post-review-sports-v1', 'domain': 'nba', 'date': '2026-12-18', 'generated_at': '2026-12-19T03:00:00+00:00', ...}

    @pytest.mark.parametrize('case,row', list(invalid_cases()))
    def test_invalid_nba_report_skips_writer_and_preserves_pending(tmp_path, monkeypatch, case, row):
        path = prepare(tmp_path, row); before = path.read_bytes(); calls = []
        monkeypatch.setattr(R, 'run_gemini', lambda *a: (calls.append(a) or None, 'synthetic'))
        result = R.retry_pending(today=DAY, root=tmp_path)
>       assert calls == [], case
E       AssertionError: date_2026-12-18
E       assert [('nba', Posi...12-19.json'))] == []
E         
E         Left contains one more item: ('nba', PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_1/2026-12-19.json'))
E         Use -v to get more diff

docs/experiments/patches/nba_ai_retry/test_identity.py:44: AssertionError
_ test_invalid_nba_report_skips_writer_and_preserves_pending[version_post-review-v1-row2] _

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_2')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x10b63cd50>
case = 'version_post-review-v1'
row = {'version': 'post-review-v1', 'domain': 'nba', 'date': '2026-12-19', 'generated_at': '2026-12-19T03:00:00+00:00', ...}

    @pytest.mark.parametrize('case,row', list(invalid_cases()))
    def test_invalid_nba_report_skips_writer_and_preserves_pending(tmp_path, monkeypatch, case, row):
        path = prepare(tmp_path, row); before = path.read_bytes(); calls = []
        monkeypatch.setattr(R, 'run_gemini', lambda *a: (calls.append(a) or None, 'synthetic'))
        result = R.retry_pending(today=DAY, root=tmp_path)
>       assert calls == [], case
E       AssertionError: version_post-review-v1
E       assert [('nba', Posi...12-19.json'))] == []
E         
E         Left contains one more item: ('nba', PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_2/2026-12-19.json'))
E         Use -v to get more diff

docs/experiments/patches/nba_ai_retry/test_identity.py:44: AssertionError
_ test_invalid_nba_report_skips_writer_and_preserves_pending[version_None-row3] _

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_3')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x10b683110>
case = 'version_None'
row = {'version': None, 'domain': 'nba', 'date': '2026-12-19', 'generated_at': '2026-12-19T03:00:00+00:00', ...}

    @pytest.mark.parametrize('case,row', list(invalid_cases()))
    def test_invalid_nba_report_skips_writer_and_preserves_pending(tmp_path, monkeypatch, case, row):
        path = prepare(tmp_path, row); before = path.read_bytes(); calls = []
        monkeypatch.setattr(R, 'run_gemini', lambda *a: (calls.append(a) or None, 'synthetic'))
        result = R.retry_pending(today=DAY, root=tmp_path)
>       assert calls == [], case
E       AssertionError: version_None
E       assert [('nba', Posi...12-19.json'))] == []
E         
E         Left contains one more item: ('nba', PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_3/2026-12-19.json'))
E         Use -v to get more diff

docs/experiments/patches/nba_ai_retry/test_identity.py:44: AssertionError
_ test_invalid_nba_report_skips_writer_and_preserves_pending[generated_at_None-row4] _

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_4')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x10b682120>
case = 'generated_at_None'
row = {'version': 'post-review-sports-v1', 'domain': 'nba', 'date': '2026-12-19', 'generated_at': None, ...}

    @pytest.mark.parametrize('case,row', list(invalid_cases()))
    def test_invalid_nba_report_skips_writer_and_preserves_pending(tmp_path, monkeypatch, case, row):
        path = prepare(tmp_path, row); before = path.read_bytes(); calls = []
        monkeypatch.setattr(R, 'run_gemini', lambda *a: (calls.append(a) or None, 'synthetic'))
        result = R.retry_pending(today=DAY, root=tmp_path)
>       assert calls == [], case
E       AssertionError: generated_at_None
E       assert [('nba', Posi...12-19.json'))] == []
E         
E         Left contains one more item: ('nba', PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_4/2026-12-19.json'))
E         Use -v to get more diff

docs/experiments/patches/nba_ai_retry/test_identity.py:44: AssertionError
_ test_invalid_nba_report_skips_writer_and_preserves_pending[generated_at_not-a-time-row5] _

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_5')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x10b6991d0>
case = 'generated_at_not-a-time'
row = {'version': 'post-review-sports-v1', 'domain': 'nba', 'date': '2026-12-19', 'generated_at': 'not-a-time', ...}

    @pytest.mark.parametrize('case,row', list(invalid_cases()))
    def test_invalid_nba_report_skips_writer_and_preserves_pending(tmp_path, monkeypatch, case, row):
        path = prepare(tmp_path, row); before = path.read_bytes(); calls = []
        monkeypatch.setattr(R, 'run_gemini', lambda *a: (calls.append(a) or None, 'synthetic'))
        result = R.retry_pending(today=DAY, root=tmp_path)
>       assert calls == [], case
E       AssertionError: generated_at_not-a-time
E       assert [('nba', Posi...12-19.json'))] == []
E         
E         Left contains one more item: ('nba', PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_5/2026-12-19.json'))
E         Use -v to get more diff

docs/experiments/patches/nba_ai_retry/test_identity.py:44: AssertionError
_ test_invalid_nba_report_skips_writer_and_preserves_pending[generated_at_2026-12-19T03:00:00-row6] _

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_6')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x10b698830>
case = 'generated_at_2026-12-19T03:00:00'
row = {'version': 'post-review-sports-v1', 'domain': 'nba', 'date': '2026-12-19', 'generated_at': '2026-12-19T03:00:00', ...}

    @pytest.mark.parametrize('case,row', list(invalid_cases()))
    def test_invalid_nba_report_skips_writer_and_preserves_pending(tmp_path, monkeypatch, case, row):
        path = prepare(tmp_path, row); before = path.read_bytes(); calls = []
        monkeypatch.setattr(R, 'run_gemini', lambda *a: (calls.append(a) or None, 'synthetic'))
        result = R.retry_pending(today=DAY, root=tmp_path)
>       assert calls == [], case
E       AssertionError: generated_at_2026-12-19T03:00:00
E       assert [('nba', Posi...12-19.json'))] == []
E         
E         Left contains one more item: ('nba', PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_6/2026-12-19.json'))
E         Use -v to get more diff

docs/experiments/patches/nba_ai_retry/test_identity.py:44: AssertionError
_ test_invalid_nba_report_skips_writer_and_preserves_pending[generated_at_2026-12-18T12:00:00+00:00-row7] _

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_7')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x10b6393d0>
case = 'generated_at_2026-12-18T12:00:00+00:00'
row = {'version': 'post-review-sports-v1', 'domain': 'nba', 'date': '2026-12-19', 'generated_at': '2026-12-18T12:00:00+00:00', ...}

    @pytest.mark.parametrize('case,row', list(invalid_cases()))
    def test_invalid_nba_report_skips_writer_and_preserves_pending(tmp_path, monkeypatch, case, row):
        path = prepare(tmp_path, row); before = path.read_bytes(); calls = []
        monkeypatch.setattr(R, 'run_gemini', lambda *a: (calls.append(a) or None, 'synthetic'))
        result = R.retry_pending(today=DAY, root=tmp_path)
>       assert calls == [], case
E       AssertionError: generated_at_2026-12-18T12:00:00+00:00
E       assert [('nba', Posi...12-19.json'))] == []
E         
E         Left contains one more item: ('nba', PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_7/2026-12-19.json'))
E         Use -v to get more diff

docs/experiments/patches/nba_ai_retry/test_identity.py:44: AssertionError
_ test_invalid_nba_report_skips_writer_and_preserves_pending[generated_at_2099-12-19T03:00:00+00:00-row8] _

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_8')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x10b6c2c90>
case = 'generated_at_2099-12-19T03:00:00+00:00'
row = {'version': 'post-review-sports-v1', 'domain': 'nba', 'date': '2026-12-19', 'generated_at': '2099-12-19T03:00:00+00:00', ...}

    @pytest.mark.parametrize('case,row', list(invalid_cases()))
    def test_invalid_nba_report_skips_writer_and_preserves_pending(tmp_path, monkeypatch, case, row):
        path = prepare(tmp_path, row); before = path.read_bytes(); calls = []
        monkeypatch.setattr(R, 'run_gemini', lambda *a: (calls.append(a) or None, 'synthetic'))
        result = R.retry_pending(today=DAY, root=tmp_path)
>       assert calls == [], case
E       AssertionError: generated_at_2099-12-19T03:00:00+00:00
E       assert [('nba', Posi...12-19.json'))] == []
E         
E         Left contains one more item: ('nba', PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_8/2026-12-19.json'))
E         Use -v to get more diff

docs/experiments/patches/nba_ai_retry/test_identity.py:44: AssertionError
__ test_invalid_nba_report_skips_writer_and_preserves_pending[legs_None-row9] __

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_9')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x10b6c1610>
case = 'legs_None'
row = {'version': 'post-review-sports-v1', 'domain': 'nba', 'date': '2026-12-19', 'generated_at': '2026-12-19T03:00:00+00:00', ...}

    @pytest.mark.parametrize('case,row', list(invalid_cases()))
    def test_invalid_nba_report_skips_writer_and_preserves_pending(tmp_path, monkeypatch, case, row):
        path = prepare(tmp_path, row); before = path.read_bytes(); calls = []
        monkeypatch.setattr(R, 'run_gemini', lambda *a: (calls.append(a) or None, 'synthetic'))
        result = R.retry_pending(today=DAY, root=tmp_path)
>       assert calls == [], case
E       AssertionError: legs_None
E       assert [('nba', Posi...12-19.json'))] == []
E         
E         Left contains one more item: ('nba', PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_9/2026-12-19.json'))
E         Use -v to get more diff

docs/experiments/patches/nba_ai_retry/test_identity.py:44: AssertionError
___ test_invalid_nba_report_skips_writer_and_preserves_pending[legs_0-row10] ___

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_10')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x10b6955a0>
case = 'legs_0'
row = {'version': 'post-review-sports-v1', 'domain': 'nba', 'date': '2026-12-19', 'generated_at': '2026-12-19T03:00:00+00:00', ...}

    @pytest.mark.parametrize('case,row', list(invalid_cases()))
    def test_invalid_nba_report_skips_writer_and_preserves_pending(tmp_path, monkeypatch, case, row):
        path = prepare(tmp_path, row); before = path.read_bytes(); calls = []
        monkeypatch.setattr(R, 'run_gemini', lambda *a: (calls.append(a) or None, 'synthetic'))
        result = R.retry_pending(today=DAY, root=tmp_path)
>       assert calls == [], case
E       AssertionError: legs_0
E       assert [('nba', Posi...12-19.json'))] == []
E         
E         Left contains one more item: ('nba', PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_10/2026-12-19.json'))
E         Use -v to get more diff

docs/experiments/patches/nba_ai_retry/test_identity.py:44: AssertionError
__ test_invalid_nba_report_skips_writer_and_preserves_pending[legs_-1-row11] ___

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_11')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x10b675440>
case = 'legs_-1'
row = {'version': 'post-review-sports-v1', 'domain': 'nba', 'date': '2026-12-19', 'generated_at': '2026-12-19T03:00:00+00:00', ...}

    @pytest.mark.parametrize('case,row', list(invalid_cases()))
    def test_invalid_nba_report_skips_writer_and_preserves_pending(tmp_path, monkeypatch, case, row):
        path = prepare(tmp_path, row); before = path.read_bytes(); calls = []
        monkeypatch.setattr(R, 'run_gemini', lambda *a: (calls.append(a) or None, 'synthetic'))
        result = R.retry_pending(today=DAY, root=tmp_path)
>       assert calls == [], case
E       AssertionError: legs_-1
E       assert [('nba', Posi...12-19.json'))] == []
E         
E         Left contains one more item: ('nba', PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_11/2026-12-19.json'))
E         Use -v to get more diff

docs/experiments/patches/nba_ai_retry/test_identity.py:44: AssertionError
_ test_invalid_nba_report_skips_writer_and_preserves_pending[legs_True-row12] __

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_12')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x10b678ff0>
case = 'legs_True'
row = {'version': 'post-review-sports-v1', 'domain': 'nba', 'date': '2026-12-19', 'generated_at': '2026-12-19T03:00:00+00:00', ...}

    @pytest.mark.parametrize('case,row', list(invalid_cases()))
    def test_invalid_nba_report_skips_writer_and_preserves_pending(tmp_path, monkeypatch, case, row):
        path = prepare(tmp_path, row); before = path.read_bytes(); calls = []
        monkeypatch.setattr(R, 'run_gemini', lambda *a: (calls.append(a) or None, 'synthetic'))
        result = R.retry_pending(today=DAY, root=tmp_path)
>       assert calls == [], case
E       AssertionError: legs_True
E       assert [('nba', Posi...12-19.json'))] == []
E         
E         Left contains one more item: ('nba', PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_12/2026-12-19.json'))
E         Use -v to get more diff

docs/experiments/patches/nba_ai_retry/test_identity.py:44: AssertionError
__ test_invalid_nba_report_skips_writer_and_preserves_pending[legs_2.5-row13] __

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_13')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x10b67a170>
case = 'legs_2.5'
row = {'version': 'post-review-sports-v1', 'domain': 'nba', 'date': '2026-12-19', 'generated_at': '2026-12-19T03:00:00+00:00', ...}

    @pytest.mark.parametrize('case,row', list(invalid_cases()))
    def test_invalid_nba_report_skips_writer_and_preserves_pending(tmp_path, monkeypatch, case, row):
        path = prepare(tmp_path, row); before = path.read_bytes(); calls = []
        monkeypatch.setattr(R, 'run_gemini', lambda *a: (calls.append(a) or None, 'synthetic'))
        result = R.retry_pending(today=DAY, root=tmp_path)
>       assert calls == [], case
E       AssertionError: legs_2.5
E       assert [('nba', Posi...12-19.json'))] == []
E         
E         Left contains one more item: ('nba', PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_13/2026-12-19.json'))
E         Use -v to get more diff

docs/experiments/patches/nba_ai_retry/test_identity.py:44: AssertionError
___ test_invalid_nba_report_skips_writer_and_preserves_pending[legs_3-row14] ___

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_14')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x10af87020>
case = 'legs_3'
row = {'version': 'post-review-sports-v1', 'domain': 'nba', 'date': '2026-12-19', 'generated_at': '2026-12-19T03:00:00+00:00', ...}

    @pytest.mark.parametrize('case,row', list(invalid_cases()))
    def test_invalid_nba_report_skips_writer_and_preserves_pending(tmp_path, monkeypatch, case, row):
        path = prepare(tmp_path, row); before = path.read_bytes(); calls = []
        monkeypatch.setattr(R, 'run_gemini', lambda *a: (calls.append(a) or None, 'synthetic'))
        result = R.retry_pending(today=DAY, root=tmp_path)
>       assert calls == [], case
E       AssertionError: legs_3
E       assert [('nba', Posi...12-19.json'))] == []
E         
E         Left contains one more item: ('nba', PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_14/2026-12-19.json'))
E         Use -v to get more diff

docs/experiments/patches/nba_ai_retry/test_identity.py:44: AssertionError
__ test_invalid_nba_report_skips_writer_and_preserves_pending[ok_False-row15] __

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_15')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x10b61efd0>
case = 'ok_False'
row = {'version': 'post-review-sports-v1', 'domain': 'nba', 'date': '2026-12-19', 'generated_at': '2026-12-19T03:00:00+00:00', ...}

    @pytest.mark.parametrize('case,row', list(invalid_cases()))
    def test_invalid_nba_report_skips_writer_and_preserves_pending(tmp_path, monkeypatch, case, row):
        path = prepare(tmp_path, row); before = path.read_bytes(); calls = []
        monkeypatch.setattr(R, 'run_gemini', lambda *a: (calls.append(a) or None, 'synthetic'))
        result = R.retry_pending(today=DAY, root=tmp_path)
>       assert calls == [], case
E       AssertionError: ok_False
E       assert [('nba', Posi...12-19.json'))] == []
E         
E         Left contains one more item: ('nba', PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_15/2026-12-19.json'))
E         Use -v to get more diff

docs/experiments/patches/nba_ai_retry/test_identity.py:44: AssertionError
__ test_invalid_nba_report_skips_writer_and_preserves_pending[ok_None-row16] ___

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_16')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x10b61ced0>
case = 'ok_None'
row = {'version': 'post-review-sports-v1', 'domain': 'nba', 'date': '2026-12-19', 'generated_at': '2026-12-19T03:00:00+00:00', ...}

    @pytest.mark.parametrize('case,row', list(invalid_cases()))
    def test_invalid_nba_report_skips_writer_and_preserves_pending(tmp_path, monkeypatch, case, row):
        path = prepare(tmp_path, row); before = path.read_bytes(); calls = []
        monkeypatch.setattr(R, 'run_gemini', lambda *a: (calls.append(a) or None, 'synthetic'))
        result = R.retry_pending(today=DAY, root=tmp_path)
>       assert calls == [], case
E       AssertionError: ok_None
E       assert [('nba', Posi...12-19.json'))] == []
E         
E         Left contains one more item: ('nba', PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_16/2026-12-19.json'))
E         Use -v to get more diff

docs/experiments/patches/nba_ai_retry/test_identity.py:44: AssertionError
____ test_invalid_nba_report_skips_writer_and_preserves_pending[ok_1-row17] ____

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_17')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x10b68eb30>
case = 'ok_1'
row = {'version': 'post-review-sports-v1', 'domain': 'nba', 'date': '2026-12-19', 'generated_at': '2026-12-19T03:00:00+00:00', ...}

    @pytest.mark.parametrize('case,row', list(invalid_cases()))
    def test_invalid_nba_report_skips_writer_and_preserves_pending(tmp_path, monkeypatch, case, row):
        path = prepare(tmp_path, row); before = path.read_bytes(); calls = []
        monkeypatch.setattr(R, 'run_gemini', lambda *a: (calls.append(a) or None, 'synthetic'))
        result = R.retry_pending(today=DAY, root=tmp_path)
>       assert calls == [], case
E       AssertionError: ok_1
E       assert [('nba', Posi...12-19.json'))] == []
E         
E         Left contains one more item: ('nba', PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_17/2026-12-19.json'))
E         Use -v to get more diff

docs/experiments/patches/nba_ai_retry/test_identity.py:44: AssertionError
_ test_invalid_nba_report_skips_writer_and_preserves_pending[legs_settled_2-row18] _

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_18')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x10b68f700>
case = 'legs_settled_2'
row = {'version': 'post-review-sports-v1', 'domain': 'nba', 'date': '2026-12-19', 'generated_at': '2026-12-19T03:00:00+00:00', ...}

    @pytest.mark.parametrize('case,row', list(invalid_cases()))
    def test_invalid_nba_report_skips_writer_and_preserves_pending(tmp_path, monkeypatch, case, row):
        path = prepare(tmp_path, row); before = path.read_bytes(); calls = []
        monkeypatch.setattr(R, 'run_gemini', lambda *a: (calls.append(a) or None, 'synthetic'))
        result = R.retry_pending(today=DAY, root=tmp_path)
>       assert calls == [], case
E       AssertionError: legs_settled_2
E       assert [('nba', Posi...12-19.json'))] == []
E         
E         Left contains one more item: ('nba', PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_18/2026-12-19.json'))
E         Use -v to get more diff

docs/experiments/patches/nba_ai_retry/test_identity.py:44: AssertionError
_ test_invalid_nba_report_skips_writer_and_preserves_pending[legs_settled_True-row19] _

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_19')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x10b68f3f0>
case = 'legs_settled_True'
row = {'version': 'post-review-sports-v1', 'domain': 'nba', 'date': '2026-12-19', 'generated_at': '2026-12-19T03:00:00+00:00', ...}

    @pytest.mark.parametrize('case,row', list(invalid_cases()))
    def test_invalid_nba_report_skips_writer_and_preserves_pending(tmp_path, monkeypatch, case, row):
        path = prepare(tmp_path, row); before = path.read_bytes(); calls = []
        monkeypatch.setattr(R, 'run_gemini', lambda *a: (calls.append(a) or None, 'synthetic'))
        result = R.retry_pending(today=DAY, root=tmp_path)
>       assert calls == [], case
E       AssertionError: legs_settled_True
E       assert [('nba', Posi...12-19.json'))] == []
E         
E         Left contains one more item: ('nba', PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_19/2026-12-19.json'))
E         Use -v to get more diff

docs/experiments/patches/nba_ai_retry/test_identity.py:44: AssertionError
_ test_invalid_nba_report_skips_writer_and_preserves_pending[featured_unsettled_1-row20] _

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_20')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x10b68d0f0>
case = 'featured_unsettled_1'
row = {'version': 'post-review-sports-v1', 'domain': 'nba', 'date': '2026-12-19', 'generated_at': '2026-12-19T03:00:00+00:00', ...}

    @pytest.mark.parametrize('case,row', list(invalid_cases()))
    def test_invalid_nba_report_skips_writer_and_preserves_pending(tmp_path, monkeypatch, case, row):
        path = prepare(tmp_path, row); before = path.read_bytes(); calls = []
        monkeypatch.setattr(R, 'run_gemini', lambda *a: (calls.append(a) or None, 'synthetic'))
        result = R.retry_pending(today=DAY, root=tmp_path)
>       assert calls == [], case
E       AssertionError: featured_unsettled_1
E       assert [('nba', Posi...12-19.json'))] == []
E         
E         Left contains one more item: ('nba', PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_20/2026-12-19.json'))
E         Use -v to get more diff

docs/experiments/patches/nba_ai_retry/test_identity.py:44: AssertionError
_ test_invalid_nba_report_skips_writer_and_preserves_pending[featured_unsettled_None-row21] _

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_21')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x10b68f070>
case = 'featured_unsettled_None'
row = {'version': 'post-review-sports-v1', 'domain': 'nba', 'date': '2026-12-19', 'generated_at': '2026-12-19T03:00:00+00:00', ...}

    @pytest.mark.parametrize('case,row', list(invalid_cases()))
    def test_invalid_nba_report_skips_writer_and_preserves_pending(tmp_path, monkeypatch, case, row):
        path = prepare(tmp_path, row); before = path.read_bytes(); calls = []
        monkeypatch.setattr(R, 'run_gemini', lambda *a: (calls.append(a) or None, 'synthetic'))
        result = R.retry_pending(today=DAY, root=tmp_path)
>       assert calls == [], case
E       AssertionError: featured_unsettled_None
E       assert [('nba', Posi...12-19.json'))] == []
E         
E         Left contains one more item: ('nba', PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_21/2026-12-19.json'))
E         Use -v to get more diff

docs/experiments/patches/nba_ai_retry/test_identity.py:44: AssertionError
_ test_invalid_nba_report_skips_writer_and_preserves_pending[featured_unsettled_False-row22] _

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_22')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x10b68fa10>
case = 'featured_unsettled_False'
row = {'version': 'post-review-sports-v1', 'domain': 'nba', 'date': '2026-12-19', 'generated_at': '2026-12-19T03:00:00+00:00', ...}

    @pytest.mark.parametrize('case,row', list(invalid_cases()))
    def test_invalid_nba_report_skips_writer_and_preserves_pending(tmp_path, monkeypatch, case, row):
        path = prepare(tmp_path, row); before = path.read_bytes(); calls = []
        monkeypatch.setattr(R, 'run_gemini', lambda *a: (calls.append(a) or None, 'synthetic'))
        result = R.retry_pending(today=DAY, root=tmp_path)
>       assert calls == [], case
E       AssertionError: featured_unsettled_False
E       assert [('nba', Posi...12-19.json'))] == []
E         
E         Left contains one more item: ('nba', PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_22/2026-12-19.json'))
E         Use -v to get more diff

docs/experiments/patches/nba_ai_retry/test_identity.py:44: AssertionError
_ test_invalid_nba_report_skips_writer_and_preserves_pending[summary_missing-row23] _

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_23')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x10b860130>
case = 'summary_missing'
row = {'version': 'post-review-sports-v1', 'domain': 'nba', 'date': '2026-12-19', 'generated_at': '2026-12-19T03:00:00+00:00', ...}

    @pytest.mark.parametrize('case,row', list(invalid_cases()))
    def test_invalid_nba_report_skips_writer_and_preserves_pending(tmp_path, monkeypatch, case, row):
        path = prepare(tmp_path, row); before = path.read_bytes(); calls = []
        monkeypatch.setattr(R, 'run_gemini', lambda *a: (calls.append(a) or None, 'synthetic'))
        result = R.retry_pending(today=DAY, root=tmp_path)
>       assert calls == [], case
E       AssertionError: summary_missing
E       assert [('nba', Posi...12-19.json'))] == []
E         
E         Left contains one more item: ('nba', PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_23/2026-12-19.json'))
E         Use -v to get more diff

docs/experiments/patches/nba_ai_retry/test_identity.py:44: AssertionError
_ test_invalid_nba_report_skips_writer_and_preserves_pending[reconciliation_missing-row24] _

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_24')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x10b68e580>
case = 'reconciliation_missing'
row = {'version': 'post-review-sports-v1', 'domain': 'nba', 'date': '2026-12-19', 'generated_at': '2026-12-19T03:00:00+00:00', ...}

    @pytest.mark.parametrize('case,row', list(invalid_cases()))
    def test_invalid_nba_report_skips_writer_and_preserves_pending(tmp_path, monkeypatch, case, row):
        path = prepare(tmp_path, row); before = path.read_bytes(); calls = []
        monkeypatch.setattr(R, 'run_gemini', lambda *a: (calls.append(a) or None, 'synthetic'))
        result = R.retry_pending(today=DAY, root=tmp_path)
>       assert calls == [], case
E       AssertionError: reconciliation_missing
E       assert [('nba', Posi...12-19.json'))] == []
E         
E         Left contains one more item: ('nba', PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_invalid_nba_report_skips_24/2026-12-19.json'))
E         Use -v to get more diff

docs/experiments/patches/nba_ai_retry/test_identity.py:44: AssertionError
_____ test_report_mutation_during_writer_aborts_before_review_and_publish ______

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_report_mutation_during_wr0')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x10b68ef90>

    def test_report_mutation_during_writer_aborts_before_review_and_publish(tmp_path, monkeypatch):
        source, ai = prep(tmp_path); before = ai.read_bytes(); calls = no_real_side_effects(monkeypatch)
        md = tmp_path / f'{DAY}.md'; md.write_text('unchanged')
        def writer(*_):
            data = json.loads(source.read_text()); data['summary']['legs'] = 4
            data['reconciliation']['legs_settled'] = 4; source.write_text(json.dumps(data))
            return {'narrative': 'Synthetic.', 'hypotheses': []}, ''
        monkeypatch.setattr(R, 'run_gemini', writer)
        monkeypatch.setattr(R, 'review_hypotheses', lambda *a: pytest.fail('must stop before reviewer'))
>       result = R.retry_pending(today=DAY, root=tmp_path)
                 ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

docs/experiments/patches/nba_ai_retry/test_mutations.py:37: 
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ 
.agents/skills/shared_wong_choi/review_ai.py:840: in retry_pending
    reviewed, reviewer, serr = review_hypotheses(domain, day, ok_h)
                               ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ 

a = ('nba', '2026-12-19', [])

>   monkeypatch.setattr(R, 'review_hypotheses', lambda *a: pytest.fail('must stop before reviewer'))
                                                           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   Failed: must stop before reviewer

docs/experiments/patches/nba_ai_retry/test_mutations.py:36: Failed
_________ test_report_mutation_during_reviewer_aborts_before_register __________

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_report_mutation_during_re0')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x10b890bb0>

    def test_report_mutation_during_reviewer_aborts_before_register(tmp_path, monkeypatch):
        source, ai = prep(tmp_path); before = ai.read_bytes(); calls = no_real_side_effects(monkeypatch)
        md = tmp_path / f'{DAY}.md'; md.write_text('unchanged')
        h = {'title': 'synthetic', 'cohort': ['market:synthetic'], 'direction': 'model_under'}
        monkeypatch.setattr(R, 'run_gemini', lambda *_: ({'narrative': 'Synthetic.', 'hypotheses': [h]}, ''))
        monkeypatch.setattr(R, 'check_hypotheses', lambda hs, *_: (hs, []))
        def reviewer(_domain, _day, hs):
            data = json.loads(source.read_text()); data['summary']['legs'] = 4
            data['reconciliation']['legs_settled'] = 4; source.write_text(json.dumps(data))
            return hs, 'synthetic', ''
        monkeypatch.setattr(R, 'review_hypotheses', reviewer)
        result = R.retry_pending(today=DAY, root=tmp_path)
>       assert result['writer_healed'] == 0 and calls == [] and ai.read_bytes() == before
E       assert (1 == 0)

docs/experiments/patches/nba_ai_retry/test_mutations.py:55: AssertionError
_____ test_nba_file_in_other_domain_folder_never_calls_writer[2026-12-18] ______

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_nba_file_in_other_domain_0')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x10b890de0>
file_day = '2026-12-18'

    @pytest.mark.parametrize('file_day', ['2026-12-18', DAY])
    def test_nba_file_in_other_domain_folder_never_calls_writer(tmp_path, monkeypatch, file_day):
        wrong = tmp_path / 'hkjc'; _, ai = prep(wrong, file_day); before = ai.read_bytes(); calls = []
        no_real_side_effects(monkeypatch)
        monkeypatch.setattr(R, 'run_gemini', lambda *a: (calls.append(a) or None, 'synthetic'))
        result = R.retry_pending(today=DAY, root=wrong)
>       assert calls == [] and result['writer_healed'] == 0 and ai.read_bytes() == before
E       AssertionError: assert ([('nba', Posi...12-18.json'))] == []
E         
E         Left contains one more item: ('nba', PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_nba_file_in_other_domain_0/hkjc/2026-12-18.json'))
E         Use -v to get more diff)

docs/experiments/patches/nba_ai_retry/test_mutations.py:66: AssertionError
_____ test_nba_file_in_other_domain_folder_never_calls_writer[2026-12-19] ______

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_nba_file_in_other_domain_1')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x10b892c10>
file_day = '2026-12-19'

    @pytest.mark.parametrize('file_day', ['2026-12-18', DAY])
    def test_nba_file_in_other_domain_folder_never_calls_writer(tmp_path, monkeypatch, file_day):
        wrong = tmp_path / 'hkjc'; _, ai = prep(wrong, file_day); before = ai.read_bytes(); calls = []
        no_real_side_effects(monkeypatch)
        monkeypatch.setattr(R, 'run_gemini', lambda *a: (calls.append(a) or None, 'synthetic'))
        result = R.retry_pending(today=DAY, root=wrong)
>       assert calls == [] and result['writer_healed'] == 0 and ai.read_bytes() == before
E       AssertionError: assert ([('nba', Posi...12-19.json'))] == []
E         
E         Left contains one more item: ('nba', PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_nba_file_in_other_domain_1/hkjc/2026-12-19.json'))
E         Use -v to get more diff)

docs/experiments/patches/nba_ai_retry/test_mutations.py:66: AssertionError
______ test_malformed_first_item_does_not_block_next_valid[pending_array] ______

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_malformed_first_item_does0')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x10b891160>
broken = 'pending_array'

    @pytest.mark.parametrize('broken', ['pending_array', 'numeric_array', 'cohorts_array_member', 'numeric_meta_array'])
    def test_malformed_first_item_does_not_block_next_valid(tmp_path, monkeypatch, broken):
        bad_day = '2026-12-18'; old_report, old_ai = prep(tmp_path, bad_day)
        if broken == 'pending_array': old_ai.write_text('[]')
        elif broken == 'numeric_array': old_report.write_text('[]')
        else:
            data = json.loads(old_report.read_text())
            if broken == 'cohorts_array_member': data['cohorts'] = [None]
            if broken == 'numeric_meta_array': data['meta'] = []
            old_report.write_text(json.dumps(data))
        _, valid_ai = prep(tmp_path)
        calls = []; no_real_side_effects(monkeypatch)
        monkeypatch.setattr(R, 'run_gemini', lambda domain, path: (calls.append(path.name) or {'narrative': 'Synthetic.', 'hypotheses': []}, ''))
        monkeypatch.setattr(R, 'review_hypotheses', lambda *a: ([], 'synthetic', ''))
>       result = R.retry_pending(today=DAY, root=tmp_path)
                 ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

docs/experiments/patches/nba_ai_retry/test_mutations.py:83: 
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ 

days = 14, today = '2026-12-19'
root = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_malformed_first_item_does0')
max_files = 5

    def retry_pending(days: int = 14, today: str | None = None, root: Path | None = None,
                      max_files: int = 5) -> dict:
        if os.environ.get("PYTEST_CURRENT_TEST") and root is None:
            return {"retried": 0, "healed": 0, "writer_healed": 0, "errors": [], "too_old": []}
        cutoff = Date.fromisoformat(today) if today else Date.today()
        counts = {"retried": 0, "healed": 0, "writer_healed": 0, "errors": [], "too_old": []}
        roots = [Path(root)] if root is not None else [PR.output_dir(d) for d in DOMAIN_ZH]
        stop = reviewers_unavailable() if not os.environ.get("PYTEST_CURRENT_TEST") else False
        if stop:
            counts["errors"].append("Sol 停派／429，Claude 不可用；跳過補審")
        for directory in roots:
            for path in sorted(directory.glob("*.ai.json")):
                try:
                    day = path.name.removesuffix(".ai.json")
                    age = (cutoff - Date.fromisoformat(day)).days
                    data = json.loads(path.read_text(encoding="utf-8"))
>                   needs_writer = bool(data.get("writer_pending") or data.get("status") in ("fallback", "gemini_failed"))
                                        ^^^^^^^^
E                   AttributeError: 'list' object has no attribute 'get'

.agents/skills/shared_wong_choi/review_ai.py:798: AttributeError
______ test_malformed_first_item_does_not_block_next_valid[numeric_array] ______

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_malformed_first_item_does1')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x10b8918d0>
broken = 'numeric_array'

    @pytest.mark.parametrize('broken', ['pending_array', 'numeric_array', 'cohorts_array_member', 'numeric_meta_array'])
    def test_malformed_first_item_does_not_block_next_valid(tmp_path, monkeypatch, broken):
        bad_day = '2026-12-18'; old_report, old_ai = prep(tmp_path, bad_day)
        if broken == 'pending_array': old_ai.write_text('[]')
        elif broken == 'numeric_array': old_report.write_text('[]')
        else:
            data = json.loads(old_report.read_text())
            if broken == 'cohorts_array_member': data['cohorts'] = [None]
            if broken == 'numeric_meta_array': data['meta'] = []
            old_report.write_text(json.dumps(data))
        _, valid_ai = prep(tmp_path)
        calls = []; no_real_side_effects(monkeypatch)
        monkeypatch.setattr(R, 'run_gemini', lambda domain, path: (calls.append(path.name) or {'narrative': 'Synthetic.', 'hypotheses': []}, ''))
        monkeypatch.setattr(R, 'review_hypotheses', lambda *a: ([], 'synthetic', ''))
>       result = R.retry_pending(today=DAY, root=tmp_path)
                 ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

docs/experiments/patches/nba_ai_retry/test_mutations.py:83: 
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ 
.agents/skills/shared_wong_choi/review_ai.py:838: in retry_pending
    narrative, dropped = fact_check(str(wdata.get("narrative") or ""), review_obj)
                         ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
.agents/skills/shared_wong_choi/review_ai.py:386: in fact_check
    nums = _numbers_in_json(review)
           ^^^^^^^^^^^^^^^^^^^^^^^^
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ 

review = []

    def _numbers_in_json(review: dict) -> set[str]:
        """覆盤 JSON 入面所有數字嘅常見寫法（原值、1 位小數、百分比、pp、分數）。"""
        out: set[str] = set()
    
        def add(v):
            if isinstance(v, bool) or v is None:
                return
            if isinstance(v, (int, float)):
                f = float(v)
                for x in (f, 100 * f):
                    out.update({f"{x:g}", f"{x:.1f}", f"{x:.2f}", f"{x:.0f}", f"{x:.4f}"})
                    out.update({f"{x:+.1f}", f"{x:+.2f}", f"{x:+g}"})          # 有正負號嘅寫法（正負號要對）
                    ax = abs(x)                                                 # 冇寫號（「跌 5.9pp」）就比絕對值
                    out.update({f"{ax:g}", f"{ax:.1f}", f"{ax:.2f}", f"{ax:.0f}"})
            elif isinstance(v, str):
                for m in NUM_RE.finditer(v):
                    out.update({m.group(0).replace("−", "-"), m.group(0).lstrip("+-−")})
            elif isinstance(v, dict):
                for x in v.values():
                    add(x)
            elif isinstance(v, (list, tuple)):
                for x in v:
                    add(x)
        add(review)
        # 分數（a/b）：summary 嘅組合
>       s = review.get("summary") or {}
            ^^^^^^^^^^
E       AttributeError: 'list' object has no attribute 'get'

.agents/skills/shared_wong_choi/review_ai.py:350: AttributeError
__ test_malformed_first_item_does_not_block_next_valid[cohorts_array_member] ___

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_malformed_first_item_does2')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x10b8927b0>
broken = 'cohorts_array_member'

    @pytest.mark.parametrize('broken', ['pending_array', 'numeric_array', 'cohorts_array_member', 'numeric_meta_array'])
    def test_malformed_first_item_does_not_block_next_valid(tmp_path, monkeypatch, broken):
        bad_day = '2026-12-18'; old_report, old_ai = prep(tmp_path, bad_day)
        if broken == 'pending_array': old_ai.write_text('[]')
        elif broken == 'numeric_array': old_report.write_text('[]')
        else:
            data = json.loads(old_report.read_text())
            if broken == 'cohorts_array_member': data['cohorts'] = [None]
            if broken == 'numeric_meta_array': data['meta'] = []
            old_report.write_text(json.dumps(data))
        _, valid_ai = prep(tmp_path)
        calls = []; no_real_side_effects(monkeypatch)
        monkeypatch.setattr(R, 'run_gemini', lambda domain, path: (calls.append(path.name) or {'narrative': 'Synthetic.', 'hypotheses': []}, ''))
        monkeypatch.setattr(R, 'review_hypotheses', lambda *a: ([], 'synthetic', ''))
>       result = R.retry_pending(today=DAY, root=tmp_path)
                 ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

docs/experiments/patches/nba_ai_retry/test_mutations.py:83: 
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ 
.agents/skills/shared_wong_choi/review_ai.py:838: in retry_pending
    narrative, dropped = fact_check(str(wdata.get("narrative") or ""), review_obj)
                         ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
.agents/skills/shared_wong_choi/review_ai.py:386: in fact_check
    nums = _numbers_in_json(review)
           ^^^^^^^^^^^^^^^^^^^^^^^^
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ 

review = {'version': 'post-review-sports-v1', 'domain': 'nba', 'date': '2026-12-18', 'generated_at': '2026-12-18T03:00:00+00:00', ...}

    def _numbers_in_json(review: dict) -> set[str]:
        """覆盤 JSON 入面所有數字嘅常見寫法（原值、1 位小數、百分比、pp、分數）。"""
        out: set[str] = set()
    
        def add(v):
            if isinstance(v, bool) or v is None:
                return
            if isinstance(v, (int, float)):
                f = float(v)
                for x in (f, 100 * f):
                    out.update({f"{x:g}", f"{x:.1f}", f"{x:.2f}", f"{x:.0f}", f"{x:.4f}"})
                    out.update({f"{x:+.1f}", f"{x:+.2f}", f"{x:+g}"})          # 有正負號嘅寫法（正負號要對）
                    ax = abs(x)                                                 # 冇寫號（「跌 5.9pp」）就比絕對值
                    out.update({f"{ax:g}", f"{ax:.1f}", f"{ax:.2f}", f"{ax:.0f}"})
            elif isinstance(v, str):
                for m in NUM_RE.finditer(v):
                    out.update({m.group(0).replace("−", "-"), m.group(0).lstrip("+-−")})
            elif isinstance(v, dict):
                for x in v.values():
                    add(x)
            elif isinstance(v, (list, tuple)):
                for x in v:
                    add(x)
        add(review)
        # 分數（a/b）：summary 嘅組合
        s = review.get("summary") or {}
        for a, b in (("model_top3_hits", "slots"), ("market_top3_hits", "slots"), ("model_top1_wins", "races"),
                     ("fav_wins", "races"), ("winner_in_model_top5", "races")):
            if s.get(a) is not None and s.get(b) is not None:
                out.add(f"{s[a]}/{s[b]}")
        for c in review.get("cohorts") or []:
>           out.add(f"{c.get('today_hits')}/{c.get('today_n')}")
                       ^^^^^
E           AttributeError: 'NoneType' object has no attribute 'get'

.agents/skills/shared_wong_choi/review_ai.py:356: AttributeError
________ test_empty_fact_checked_narrative_cannot_complete_or_register _________

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2992/test_empty_fact_checked_narrat0')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x10b893930>

    def test_empty_fact_checked_narrative_cannot_complete_or_register(tmp_path, monkeypatch):
        source, ai = prep(tmp_path); before = ai.read_bytes(); calls = no_real_side_effects(monkeypatch)
        data = json.loads(source.read_text()); data['cohorts'] = [{'cohort': 'market:synthetic', 'today_hits': 0, 'today_n': 1}]
        source.write_text(json.dumps(data))
        hypothesis = {'title': 'mock', 'cohort': ['market:synthetic'], 'direction': 'model_under'}
        # 999.99 is absent from report, so the real fact_check removes the sentence.
        monkeypatch.setattr(R, 'run_gemini', lambda *_: ({'narrative': 'There were 999.99 events.', 'hypotheses': [hypothesis]}, ''))
        monkeypatch.setattr(R, 'review_hypotheses', lambda domain, day, hs: (hs, 'synthetic', ''))
        result = R.retry_pending(today=DAY, root=tmp_path)
>       assert result['writer_healed'] == 0 and calls == []
E       assert (1 == 0)

docs/experiments/patches/nba_ai_retry/test_mutations.py:97: AssertionError
=========================== short test summary info ============================
FAILED docs/experiments/patches/nba_ai_retry/test_existing_retry.py::test_pending_retry_rejects_numeric_report_identity_mismatch
FAILED docs/experiments/patches/nba_ai_retry/test_existing_retry.py::test_standard_python_fallback_does_not_prove_all_ai_unavailable
FAILED docs/experiments/patches/nba_ai_retry/test_identity.py::test_invalid_nba_report_skips_writer_and_preserves_pending[domain_tennis-row0]
FAILED docs/experiments/patches/nba_ai_retry/test_identity.py::test_invalid_nba_report_skips_writer_and_preserves_pending[date_2026-12-18-row1]
FAILED docs/experiments/patches/nba_ai_retry/test_identity.py::test_invalid_nba_report_skips_writer_and_preserves_pending[version_post-review-v1-row2]
FAILED docs/experiments/patches/nba_ai_retry/test_identity.py::test_invalid_nba_report_skips_writer_and_preserves_pending[version_None-row3]
FAILED docs/experiments/patches/nba_ai_retry/test_identity.py::test_invalid_nba_report_skips_writer_and_preserves_pending[generated_at_None-row4]
FAILED docs/experiments/patches/nba_ai_retry/test_identity.py::test_invalid_nba_report_skips_writer_and_preserves_pending[generated_at_not-a-time-row5]
FAILED docs/experiments/patches/nba_ai_retry/test_identity.py::test_invalid_nba_report_skips_writer_and_preserves_pending[generated_at_2026-12-19T03:00:00-row6]
FAILED docs/experiments/patches/nba_ai_retry/test_identity.py::test_invalid_nba_report_skips_writer_and_preserves_pending[generated_at_2026-12-18T12:00:00+00:00-row7]
FAILED docs/experiments/patches/nba_ai_retry/test_identity.py::test_invalid_nba_report_skips_writer_and_preserves_pending[generated_at_2099-12-19T03:00:00+00:00-row8]
FAILED docs/experiments/patches/nba_ai_retry/test_identity.py::test_invalid_nba_report_skips_writer_and_preserves_pending[legs_None-row9]
FAILED docs/experiments/patches/nba_ai_retry/test_identity.py::test_invalid_nba_report_skips_writer_and_preserves_pending[legs_0-row10]
FAILED docs/experiments/patches/nba_ai_retry/test_identity.py::test_invalid_nba_report_skips_writer_and_preserves_pending[legs_-1-row11]
FAILED docs/experiments/patches/nba_ai_retry/test_identity.py::test_invalid_nba_report_skips_writer_and_preserves_pending[legs_True-row12]
FAILED docs/experiments/patches/nba_ai_retry/test_identity.py::test_invalid_nba_report_skips_writer_and_preserves_pending[legs_2.5-row13]
FAILED docs/experiments/patches/nba_ai_retry/test_identity.py::test_invalid_nba_report_skips_writer_and_preserves_pending[legs_3-row14]
FAILED docs/experiments/patches/nba_ai_retry/test_identity.py::test_invalid_nba_report_skips_writer_and_preserves_pending[ok_False-row15]
FAILED docs/experiments/patches/nba_ai_retry/test_identity.py::test_invalid_nba_report_skips_writer_and_preserves_pending[ok_None-row16]
FAILED docs/experiments/patches/nba_ai_retry/test_identity.py::test_invalid_nba_report_skips_writer_and_preserves_pending[ok_1-row17]
FAILED docs/experiments/patches/nba_ai_retry/test_identity.py::test_invalid_nba_report_skips_writer_and_preserves_pending[legs_settled_2-row18]
FAILED docs/experiments/patches/nba_ai_retry/test_identity.py::test_invalid_nba_report_skips_writer_and_preserves_pending[legs_settled_True-row19]
FAILED docs/experiments/patches/nba_ai_retry/test_identity.py::test_invalid_nba_report_skips_writer_and_preserves_pending[featured_unsettled_1-row20]
FAILED docs/experiments/patches/nba_ai_retry/test_identity.py::test_invalid_nba_report_skips_writer_and_preserves_pending[featured_unsettled_None-row21]
FAILED docs/experiments/patches/nba_ai_retry/test_identity.py::test_invalid_nba_report_skips_writer_and_preserves_pending[featured_unsettled_False-row22]
FAILED docs/experiments/patches/nba_ai_retry/test_identity.py::test_invalid_nba_report_skips_writer_and_preserves_pending[summary_missing-row23]
FAILED docs/experiments/patches/nba_ai_retry/test_identity.py::test_invalid_nba_report_skips_writer_and_preserves_pending[reconciliation_missing-row24]
FAILED docs/experiments/patches/nba_ai_retry/test_mutations.py::test_report_mutation_during_writer_aborts_before_review_and_publish
FAILED docs/experiments/patches/nba_ai_retry/test_mutations.py::test_report_mutation_during_reviewer_aborts_before_register
FAILED docs/experiments/patches/nba_ai_retry/test_mutations.py::test_nba_file_in_other_domain_folder_never_calls_writer[2026-12-18]
FAILED docs/experiments/patches/nba_ai_retry/test_mutations.py::test_nba_file_in_other_domain_folder_never_calls_writer[2026-12-19]
FAILED docs/experiments/patches/nba_ai_retry/test_mutations.py::test_malformed_first_item_does_not_block_next_valid[pending_array]
FAILED docs/experiments/patches/nba_ai_retry/test_mutations.py::test_malformed_first_item_does_not_block_next_valid[numeric_array]
FAILED docs/experiments/patches/nba_ai_retry/test_mutations.py::test_malformed_first_item_does_not_block_next_valid[cohorts_array_member]
FAILED docs/experiments/patches/nba_ai_retry/test_mutations.py::test_empty_fact_checked_narrative_cannot_complete_or_register
35 failed, 9 passed in 0.88s
```

### `docs/experiments/patches/nba_live_health`

```text
...F                                                                     [100%]
=================================== FAILURES ===================================
________ test_current_runtime_health_missing_steps_gap_is_reproducible _________

tmp_path = PosixPath('/private/var/folders/h1/br6y1s5j0nb07gfb5rjqxk6r0000gn/T/pytest-of-imac/pytest-2993/test_current_runtime_health_mi0')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x109038fc0>

    def test_current_runtime_health_missing_steps_gap_is_reproducible(tmp_path, monkeypatch):
        import json
        import sys
        from pathlib import Path
        root = Path(__file__).resolve().parents[4]
        sys.path.insert(0, str(root / '.agents/scripts'))
>       import runtime_health
E       ModuleNotFoundError: No module named 'runtime_health'

docs/experiments/patches/nba_live_health/test_diagnose.py:49: ModuleNotFoundError
=========================== short test summary info ============================
FAILED docs/experiments/patches/nba_live_health/test_diagnose.py::test_current_runtime_health_missing_steps_gap_is_reproducible
1 failed, 3 passed in 0.14s
```

### `docs/experiments/patches/nba_sgm_two_leg`

```text

==================================== ERRORS ====================================
_ ERROR collecting docs/experiments/patches/nba_sgm_two_leg/test_dev_ou_calibration.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/nba_sgm_two_leg/test_dev_ou_calibration.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/nba_sgm_two_leg/test_dev_ou_calibration.py:9: in <module>
    import dev_ou_calibration as code
docs/experiments/patches/nba_sgm_two_leg/dev_ou_calibration.py:18: in <module>
    import research_nba_schedule as schedule
E   ModuleNotFoundError: No module named 'research_nba_schedule'
_ ERROR collecting docs/experiments/patches/nba_sgm_two_leg/test_dev_ou_decomposition.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/nba_sgm_two_leg/test_dev_ou_decomposition.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/nba_sgm_two_leg/test_dev_ou_decomposition.py:8: in <module>
    import dev_ou_decomposition as lab
docs/experiments/patches/nba_sgm_two_leg/dev_ou_decomposition.py:8: in <module>
    import dev_ou_calibration as dev
docs/experiments/patches/nba_sgm_two_leg/dev_ou_calibration.py:18: in <module>
    import research_nba_schedule as schedule
E   ModuleNotFoundError: No module named 'research_nba_schedule'
=========================== short test summary info ============================
ERROR docs/experiments/patches/nba_sgm_two_leg/test_dev_ou_calibration.py
ERROR docs/experiments/patches/nba_sgm_two_leg/test_dev_ou_decomposition.py
!!!!!!!!!!!!!!!!!!! Interrupted: 2 errors during collection !!!!!!!!!!!!!!!!!!!!
2 errors in 0.42s
```

### `docs/experiments/patches/racing_dev_inventory`

```text

==================================== ERRORS ====================================
_ ERROR collecting docs/experiments/patches/racing_dev_inventory/test_coverage_receipt.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/racing_dev_inventory/test_coverage_receipt.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/racing_dev_inventory/test_coverage_receipt.py:8: in <module>
    import coverage_receipt as receipt
docs/experiments/patches/racing_dev_inventory/coverage_receipt.py:8: in <module>
    import research_worklist
E   ModuleNotFoundError: No module named 'research_worklist'
_ ERROR collecting docs/experiments/patches/racing_dev_inventory/test_race_clock_audit.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/racing_dev_inventory/test_race_clock_audit.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/racing_dev_inventory/test_race_clock_audit.py:8: in <module>
    import race_clock_audit as m
docs/experiments/patches/racing_dev_inventory/race_clock_audit.py:20: in <module>
    from snapshot_inventory import seal_manifest, core, prediction_snapshot_dir, SnapshotArchiveOffline
docs/experiments/patches/racing_dev_inventory/snapshot_inventory.py:20: in <module>
    from au_sectional_audit import Seal, _json, _time, _unique, _registered
E   ModuleNotFoundError: No module named 'au_sectional_audit'
_ ERROR collecting docs/experiments/patches/racing_dev_inventory/test_snapshot_inventory.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/racing_dev_inventory/test_snapshot_inventory.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/racing_dev_inventory/test_snapshot_inventory.py:2: in <module>
    from snapshot_inventory import names_match
docs/experiments/patches/racing_dev_inventory/snapshot_inventory.py:20: in <module>
    from au_sectional_audit import Seal, _json, _time, _unique, _registered
E   ModuleNotFoundError: No module named 'au_sectional_audit'
=========================== short test summary info ============================
ERROR docs/experiments/patches/racing_dev_inventory/test_coverage_receipt.py
ERROR docs/experiments/patches/racing_dev_inventory/test_race_clock_audit.py
ERROR docs/experiments/patches/racing_dev_inventory/test_snapshot_inventory.py
!!!!!!!!!!!!!!!!!!! Interrupted: 3 errors during collection !!!!!!!!!!!!!!!!!!!!
3 errors in 1.53s
```

### `docs/experiments/patches/sport_input_receipts_nba`

```text

==================================== ERRORS ====================================
_ ERROR collecting docs/experiments/patches/sport_input_receipts_nba/test_receipt.py _
ImportError while importing test module '/private/tmp/wc-claude-staging-research/docs/experiments/patches/sport_input_receipts_nba/test_receipt.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/opt/homebrew/Cellar/python@3.14/3.14.7/Frameworks/Python.framework/Versions/3.14/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
docs/experiments/patches/sport_input_receipts_nba/test_receipt.py:6: in <module>
    import receipt
docs/experiments/patches/sport_input_receipts_nba/receipt.py:12: in <module>
    import research_nba_schedule as policy
E   ModuleNotFoundError: No module named 'research_nba_schedule'
=========================== short test summary info ============================
ERROR docs/experiments/patches/sport_input_receipts_nba/test_receipt.py
!!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!
1 error in 0.19s
```

### `docs/experiments/patches/tennis_live_health`

```text
...........................F..F........                                  [100%]
=================================== FAILURES ===================================
___________________ test_tick_reports_returned_source_errors ___________________

monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x10bac4f30>

    def test_tick_reports_returned_source_errors(monkeypatch):
        class Conn:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def execute(self, *args): return types.SimpleNamespace(fetchone=lambda: (1,))
        import tennis_wc.settle.props as props
        monkeypatch.setattr(run, 'get_connection', lambda: Conn())
        monkeypatch.setattr(run, 'due_featured', lambda conn, now: [{'prop_id': 1, 'dates': {'2026-01-01'}}])
        monkeypatch.setattr(props, 'settle_props', lambda conn: None)
        result = run.settle_finished_featured(datetime(2026, 1, 2, tzinfo=timezone.utc),
            fetch=lambda date: {'tennisexplorer': {'errors': ['synthetic redirect']}})
>       assert result['errors'] == ['2026-01-01: source errors (1)']
E       AssertionError: assert [] == ['2026-01-01:...e errors (1)']
E         
E         Right contains one more item: '2026-01-01: source errors (1)'
E         Use -v to get more diff

docs/experiments/patches/tennis_live_health/test_redirect_probe.py:68: AssertionError
_________________ test_tick_exception_diagnostics_are_redacted _________________

monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x10bc0c6b0>

    def test_tick_exception_diagnostics_are_redacted(monkeypatch):
        class Conn:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def execute(self, *args): return types.SimpleNamespace(fetchone=lambda: (1,))
        import tennis_wc.settle.props as props
        monkeypatch.setattr(run, 'get_connection', lambda: Conn())
        monkeypatch.setattr(run, 'due_featured', lambda *args: [{'prop_id': 1, 'dates': {'2026-01-01'}}])
        monkeypatch.setattr(props, 'settle_props', lambda conn: None)
        def fail(day):
            raise RuntimeError('private synthetic message')
        out = run.settle_finished_featured(datetime(2026, 1, 2, tzinfo=timezone.utc), fetch=fail)
>       assert out['errors'] == ['2026-01-01: RuntimeError']
E       AssertionError: assert ['2026-01-01:...etic message'] == ['2026-01-01: RuntimeError']
E         
E         At index 0 diff: '2026-01-01: RuntimeError: private synthetic message' != '2026-01-01: RuntimeError'
E         Use -v to get more diff

docs/experiments/patches/tennis_live_health/test_redirect_probe.py:132: AssertionError
=========================== short test summary info ============================
FAILED docs/experiments/patches/tennis_live_health/test_redirect_probe.py::test_tick_reports_returned_source_errors
FAILED docs/experiments/patches/tennis_live_health/test_redirect_probe.py::test_tick_exception_diagnostics_are_redacted
2 failed, 37 passed in 0.66s
```

