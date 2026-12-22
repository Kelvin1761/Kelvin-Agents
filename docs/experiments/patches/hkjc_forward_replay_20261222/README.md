# HKJC forward 歷史回放接通檢查

只列 raw 同排名變化；未評估成效。build 路徑均相對 `docs/experiments/patches/`。下列含回放 dev 或更後資料擬合嘅固定係數均屬 **樣本內，要逐季重擬合先可以判**。缺失輸入未逐個核實，不能據此安排批量回放。

| Arm | 狀態 | raw 馬／場 | 排名場 | 缺失輸入 | β 擬合期；build |
|---|---|---:|---:|---|---|
| market_history_revert | 完成；需查輸入（92/92） | 1082／92 | 81 | 未確認 | 2019/20–2023/24；hkjc_market_history/build.py |
| incident_history_revert | 完成；需查輸入（92/92） | 163／14 | 10 | 未確認 | 2019/20–2025/26；hkjc_incidents/build_cand.py |
| venue_age_revert | 完成；需查輸入（92/92） | 472／40 | 24 | 未確認 | 2019/20–2025/26；hkjc_samedist_venue/build_venue.py；hkjc_samedist_venue/build_age.py |
| excuse_streak_revert | 完成；需查輸入（92/92） | 87／7 | 6 | 未確認 | 2019/20–2025/26；hkjc_excuse_streak/build_excuse_streak.py |
| distance_move_revert | 完成；需查輸入（92/92） | 209／18 | 6 | 未確認 | 2019/20–2025/26；hkjc_distance/build_distance.py |
| distance_home_revert | 完成；需查輸入（92/92） | 92／8 | 5 | 未確認 | 2019/20–2025/26；hkjc_distance/build_distance.py；hkjc_distance/build_distance_e5.py |
| straight_figure_revert | 完成；需查輸入（92/92） | 63／5 | 5 | 未確認 | 2019/20–2025/26；註解指 hkjc_distance/build_awt_figure.py，但檔案不存在 |
| performance_figure_revert | 完成；需查輸入（92/92） | 1081／92 | 78 | 未確認 | 2019/20–2025/26；磅數 β 另用 2019/20；hkjc_distance/build_figure_replay.py |
| debut_trainer_revert | 完成；需查輸入（92/92） | 240／20 | 10 | 未確認 | 2019/20–2025/26；hkjc_distance/build_debut.py |
| samedist_figure_shadow | 完成；需查輸入（92/92） | 1015／86 | 55 | 未確認 | 註解只稱實驗 walk-forward，實際擬合年份待查；未確認 |
| group_rating_shadow | 完成；需查輸入（92/92） | 11／1 | 1 | 未確認 | 註解只稱實驗 walk-forward，實際擬合年份待查；未確認 |
| awt_figure_shadow | 完成；需查輸入（92/92） | 120／10 | 10 | 未確認 | 註解只稱實驗 walk-forward，實際擬合年份待查；未確認 |
| trial_time_shadow | 完成；需查輸入（92/92） | 240／20 | 17 | 未確認 | 2019/20–2025/26；未確認 |
| form_patterns_shadow | 完成；需查輸入（92/92） | 13／13 | 12 | 未確認 | 2019/20–2023/24；未確認 |
| weight_rating_shadow | 完成；需查輸入（92/92） | 11／1 | 1 | 未確認 | 2019/20–2025/26；hkjc_weight_resid/build_hr.py |
| rating_back_placed_shadow | 零改動；未接通，原因待查（92/92） | 0／0 | 0 | 未確認 | 2019/20–2025/26；hkjc_distance/fit_forward_betas.py |
| joint_signals_lean_shadow | 完成；需查輸入（92/92） | 1025／87 | 41 | 未確認 | 2019/20–2025/26；hkjc_distance/build_refit_lean.py |
| joint_signals_shadow | 完成；需查輸入（92/92） | 1078／92 | 52 | 未確認 | 2019/20–2025/26；hkjc_distance/build_joint.py |
| weight_refit_shadow | 完成；需查輸入（92/92） | 1082／92 | 87 | 未確認 | 2019/20–2025/26；未確認 |
| std_pace_shadow | 完成；需查輸入（92/92） | 1062／91 | 1 | 未確認 | 加減分固定；門檻採 2026-09-06 前 live 數值分位數；未確認 |
| warmup_entry_shadow | 未完成（0/92） | — | — | 缺 HKJC_Entries 賽前報名快照；來源目錄不存在 | 2019/20–2025/26；hkjc_distance/fit_forward_betas.py |
| interaction_shadow | 完成；需查輸入（92/92） | 912／79 | 67 | 未確認 | 2019/20–2023/24；hkjc_interactions/build.py |
| jockey_up_shadow | 零改動；未接通，原因待查（92/92） | 0／0 | 0 | 未確認 | 全 dev walk-forward 揀固定值；年份待核；未確認 |
| surface_move_on | 完成；需查輸入（92/92） | 1038／88 | 63 | 未確認 | 2019/20–2025/26；hkjc_distance/build_kelvin7.py |
| draw_style_on | 完成；需查輸入（92/92） | 1082／92 | 82 | 未確認 | 回放 v3 至 2026-11-11；hkjc_draw_style/freeze.py；逐季 build 待確認 |
