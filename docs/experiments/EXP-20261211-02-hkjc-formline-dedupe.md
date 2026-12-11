# EXP-20261211-02 HKJC 賽績線對手去重＋截日（B7）—— 回放中性，以正確性修正發佈

- 日期：2026-12-11　負責：Terra r1–r3 實作、Opus 收貨＋信任開關；Sol 三輪覆核（最後一輪 FIX 已於 5d9b4fc7 處理）
- 改動：新 `hkjc_formline_dedupe.py`（`before_cutoff`、`dedupe_opponents`、`strength_rating`）。對手後續賽績只計截日（今仗）之前、同 ID 去重、同名異 ID 分開；Facts 寫「後續賽績截點（不含）」證明；冇證明嘅舊 Facts 正式運行唔信（`TRUST_LEGACY_FORMLINE_FACTS = False`，只有回放入口按 `WC_HKJC_FORMLINE_TRUST_LEGACY=1` 開）。
- 性質：洩漏／重複計修正（§7 正確性），form_line 係入分維度，所以照跑 model-regression-gate。
- baseline：origin/main 3185290b；回放 2020-09-01..2024-07-31 共 3,323 場（dev 2,488 場）；candidate 用舊 Facts 信任開關。
- 結果（cand_b7 − base）：Δlog-loss +0.00006 [−0.00007,+0.00020]；ΔAUC +0.0000 [−0.0006,+0.0007]；Gold −0.20pp [−0.48,+0.04]；Good −0.08pp [−0.37,+0.20]；頭二選有中 +0.20pp；首選贏 +8 [+2,+15]。v5.2 REJECT（冇改善）。市場尺 m3 FAIL：win +0.00002 [−0.00010,+0.00013]、top3 −0.00009 [−0.00033,+0.00014]；同市場差距 +0.00056 [−0.00048,+0.00158]（CI 跨零，冇顯著拉闊）。
- 限制：回放 Facts 係預先建好，未必包含截日之後嘅對手紀錄，所以量到嘅主要係去重部分；舊 Facts 洩漏多少未量。小樣本信任開關開時 168/723 匹變，未拆清純去重 vs 日期過濾（Sol 備註）。
- 判決：**唔聲稱改善**。所有指標 CI 跨零、追市場差距冇顯著變大 → 以洩漏／重複計正確性修正發佈（AGENTS：統計閘捉唔到洩漏，修洩漏唔使等回測證明變好）。之後由 forward／欄位健康睇 form_line。
