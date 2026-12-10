# EXP-20261210-04 HKJC 外隊馬：現況及開發窗描述

狀態：未完成；只診斷，沒有調模型或使用 holdout。外隊定義是烙號數字 ≥800；注意 engine `_facts.py:61` 另一套判定須有有效海外往績且沒有香港往績，資料缺失時可能不一致。以下路徑前綴 `E` 為 `.agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts/hkjc_racing_engine/`。

## 九維及 leaf

| 維度（一般馬權重） | leaf 及外隊馬資料／預設 |
|---|---|
| 狀態 24.51% | `form_score` 近績名次，有海外明細可入分，缺失60；`consistency_score` 近六仗，樣本少可66或60，初出走備戰分（`features/form.py:4`, `_leaves.py:251`）。 |
| 騎練 32.96% | `jockey_score`/`trainer_score` 香港人員實績或分級表；無評級時以海外賽事級別替代，騎師85/70、練馬師85/75/70，並非該騎練本人海外成績（`features/jockey.py:56`, `features/trainer.py:6`）。 |
| 段速 12.85% | `speed_score` 本地段速；不足兩項時海外上名＋級別加分，無有效上名60（`features/speed.py:260`）。 |
| 檔位走位 19.25% | `race_shape_context_score` 用排位檔、走位及消耗；缺過往走位並非真跑法（`_leaves.py:516`）。 |
| 健康 3.44% | `risk_score` 健康、新鮮感及體重；海外判定成功且無本地醫療資料時不作未知醫療扣分（`_leaves.py:270,294,877`）。 |
| 晨操 0% | `trackwork_trend_score` 操練實績或缺失，普通馬權重為零，初出權重另計（`dimensions.py:107`, `_leaves.py:449`）。 |
| 同程 centred 0.02 | `distance_fit_score` 同程資料；缺失時以中性收縮（`_leaves.py:86`）。 |
| 賽績線 6.99% | `formline_strength_score` 對手後續香港實績，缺失中性；海外對手通常欠可配對紀錄（`_leaves.py:364`）。 |
| 評分經驗 0% | `class_score` 經驗／季績；`weight_score` 評分差或負磅、缺失60；一般馬維度權重零，初出另計（`_leaves.py:47,205`; `dimensions.py:135`）。 |

額外 leaf：`distance_score` 同程上名72、未上名54、證據不足60；`track_going_score` 政策中性60；`confidence_score` 非維度入分，符合另一套海外判定時 floor 60；`margin_trend_score`／`same_distance_signal_score` 等是否影響需逐項追至 downstream（`_leaves.py:151,190,335,422,436`；`matrix_mapper.py:4`）。`market_history.py:54` 外隊場均及 missing=0；`incident_history.py:123` 空旗；`excuse_streak.py:33`、`thin_evidence.py:30` 跳過；轉場無香港往績無旗（`scoring.py:138`）；`distance_move.py:44` 依香港歷史取前仗，缺失無旗但場均中心化可令淨調整非零。不能將維度權重直接視作真資料比例：同一 leaf 可混合填充與資料，未量逐匹 provenance。

## 海外資料流

`.agents/scripts/hkjc_overseas_formsheet.py:279` 輸出日期、地區、場地、方向、距離、地面、名次、參賽數、級別、負磅、完成時間、輸距、配備；不輸出評分或賠率。`inject_hkjc_fact_anchors.py:1315,1337,2720` 擇 starter PDF 或 fsc fallback 注入及印出；其後解析成小寫 `rank`、`class_level` 等，引擎用於上述狀態、段速、騎練替代。`compute_stats` 亦用海外資料，具體轉換及各 leaf 來源覆蓋仍需逐馬核對。fsc 是否涵蓋短期訪港馬未驗證，不能假設有表。

## 歷史描述（未完成）

已掛載外置碟，腳本 `docs/experiments/patches/hkjc_foreign_20261210.py` 只讀 2020-09-01 至 2024-07-31 dev；用 `base_live_20261122.jsonl`，並非宣稱 12-10 最新引擎。取 2021/22 至 2023/24，以之前 dev 季 v5 logistic 校準每匹入三機率；只比較有外隊同場完成馬，按賽日 cluster bootstrap 2,000 次 seed 42，剩餘=實際−預測。20 場、7 日，識別未缺：外隊 83 匹，預測22.62%、實際27.71%、+5.09pp [−1.32,+10.44]；同場本地121匹，32.58%、30.58%、−2.00pp [−5.79,+1.67]。外隊模型頭三選10匹；不代表整體入三機率。相關賽日只有7個，CI 不穩。Facts 海外表標記外隊 0/83；只代表回放 Facts 無表，不能當歷史實際沒有海外賽績表。兩組有表／無表比較無法做。獨贏收市賠率、逐馬排名／結果表尚未接合；禁止由呢批描述作調參決策。

重現：`PYTHONDONTWRITEBYTECODE=1 TMPDIR='/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/hkjc-foreign-20261210' python3 docs/experiments/patches/hkjc_foreign_20261210.py`。腳本先按日期過濾再處理；不讀保留窗作量度。

## 12-13 資料及建議

HKJC_Entries 最新現有快照 12-09 00:30 UTC 列 28 個 ≥800 編號，分佈候選賽事 1/2/3/4 為 9/7/5/7；這是報名，不是最終排位，賽事號碼未確認。資料根未見 2026-12-13 場次目錄，故未有可核實 racecard、逐馬 Facts、海外表或當日 field health；不能聲稱 28 匹最後出賽。需抽取後逐匹核對海外表、往績、級別、距離、名次、騎練與缺失旗。

可測方向，均未開 arm、未宣稱有效：(1) 海外名次及級別已入現有 leaf，先審來源與次序再設單一新增訊號 shadow，按賽日分群評 log-loss；以至少 200 匹外隊及多個獨立賽日作可行性目標，正式樣本需功效分析。(2) 外隊資料覆蓋標籤，純顯示、不改分；收集至少 100 匹 shadow 檢查逐項缺失準確度，再 forward 核對；現已有外隊本地資料不足標籤，應先避免重複。(3) 海外評分候選只限 HKJC 官方有賽前可追溯數據時作 shadow；先做來源覆蓋及時間戳審核，目標200匹與多賽日並做功效分析。今仗賠率只作外部對照，絕不餵模型。樣本門檻是規劃估算，非已計功效。

## 總指揮判決（Opus 2026-12-10）
唔改入分、唔開 arm。外隊 83 匹 +5.09pp（CI −1.32..+10.44，7 個賽日）方向係「模型低估外隊」但 CI 跨零，未算訊號。跟進：(1) 外隊判定有兩套（烙號 ≥800 vs `_facts.py:61` 海外往績判定）——違反「一樣嘢一個標準」，要統一；(2) 12-13 國際賽日排位出咗之後核實海外賽績表抽取齊唔齊；(3) 累積到 ≥200 匹外隊、多個獨立賽日先考慮 shadow。
