# EXP-20261211-01 HKJC 馬位（PR-B）抽取正確性修正 —— 回放中性

- 日期：2026-12-11　負責：Terra r1–r4 實作、Opus 收貨；Sol 三輪覆核
- 改動：HKJC 往績馬位／「賽果查詢失敗」佔位行處理（`_facts.py` 佔位行唔當跑得近；scraper 馬位解析）。屬 §7 正確性修正（抽取層），唔係新特徵／權重。
- baseline：origin/main 3185290b；語料 `replay_all` 2020-09-01..2024-07-31，3,323 場（dev 窗 2,488 場）。
- 命令：`hkjc_history_replay_eval.py run ... --dump-matrix --out {base,cand2}.jsonl`；`hkjc_replay_compare_v5.py`；`market_ruler.py --platform hkjc --window dev`。
- 結果（cand2 − base）：Δlog-loss +0.00000 [−0.00010,+0.00012]；ΔAUC −0.0002 [−0.0005,+0.0002]；Gold +0.00、Good −0.04pp（CI 跨零）；頭二選有中 +0.08pp。市場尺 m3 FAIL（win −0.00001 CI 跨零）；追市場 +0.00012 CI 跨零。v5.2 判決 REJECT（冇改善）。
- 限制：回放讀預先建好嘅 Facts，scraper 層改動喺回放量唔到（第一次回放 0 差異即因此）；只有 `_facts.py` 佔位行部分有被量到。
- 判決：**唔係模型改善，唔聲稱改善**。以正確性修正發佈（golden 120 一致、排名中性、修正問題板報嘅錯誤顯示）。
