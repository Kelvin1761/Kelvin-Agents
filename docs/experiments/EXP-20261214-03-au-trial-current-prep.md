# EXP-20261214-03 — AU 試閘只計今輪備戰（問題板 12-13 P1）：REJECT，舊試閘有預測價值

- 日期：2026-12-14｜平台：AU｜判決：**REJECT（正確性修正都唔上線）**
- 起因：調查員 12-13 報 `preparation_score`（trial_preparation）／`trial_speed_score` 用咗早過上一場正式賽嘅「上一輪備戰」試閘（例：#7 試閘喺 2026-07，之後跑咗多場正式賽，仍得 63.38）。
- 候選（Terra r1–r3、Astra 三輪覆核）：試閘只計日期**晚過今仗前最後一場正式賽**（截點：Formguide 正式賽日期 → Facts 後備）；截點未核實 = 同 origin/main 完全一樣（24 組參數化 oracle 測試）；名次 0／缺照舊跳過；敘述／renderer 截點未核實用中性字眼。分支 `terra-au-trial-20261214`（2528ee12，未入 main）。

## 評估（EXP-20261213-01 方法：au_dump_engine_leaves 全 PIT 語料 → au_logloss_ruler v2，null 200）
base = origin/main 05978afa；cand = 2528ee12。4,237 場／110 日。

| 指標 | Δ（cand − base） | 95% CI |
|---|---|---|
| log-loss | **+0.00043** | [+0.00024, +0.00063]（顯著變差） |
| AUC | −0.00135 | [−0.00211, −0.00061] |
| Gold | −0.07pp | |
| Good | +0.24pp | |
| capture@5 | −0.09pp | |
| 頭二任一中 | +0.02pp | |
beats_null 0.5%。§7 正確性修正準則（排名唔可以顯著變差）唔過 → REJECT。

## 解讀
「上一輪備戰」嘅試閘對今仗仍然有資訊（馬匹能力／試閘速度係長期屬性，唔只係今輪狀態）。調查員見到嘅「用舊試閘」係設計上有用嘅行為，唔係 bug。
- 問題板：呢類 candidate 應標 design（EXP-20261214-03），唔再當 bug 報。
- 如果將來想表達「今輪狀態」，應該係**加**一個今輪備戰訊號（新假設、預先登記），唔係剔走舊試閘。
- model code 唔入 main（失敗實驗 code 只留喺分支）。

## 重現
```
S=/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/au-trial-20261214
(base worktree @05978afa) python3 .agents/skills/au_racing/au_wong_choi_auto/scripts/au_dump_engine_leaves.py --out $S/base.json
(cand worktree @2528ee12) 同上 --out $S/cand.json
python3 .agents/skills/au_racing/au_wong_choi_auto/scripts/au_logloss_ruler.py $S/base.json $S/cand.json --null 200
```
