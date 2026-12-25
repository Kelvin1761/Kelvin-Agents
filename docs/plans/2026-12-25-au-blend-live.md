# 澳洲混合排名接駁（D11）交接

分支 `claude-au-blend-cloud-20261225`，由 origin/main `e00924094` 開。證據：EXP-20261224-61（1,600 場、36 日：頭馬 Δll +0.0193 [+0.0091,+0.0291]，首選贏 +1.69pp [+0.24,+3.16]，未贏到市場，市場尺 B FAIL）。
**排程開關預設關，合併咗都唔會郁排名。雲端冇真場次、冇真 Colab，以下「未驗」全部要喺本機做。未有正式獨立覆核。**

## 做咗乜

1. **引擎** `au_racing_engine/model_blend.py`：讀凍結權重，計場內零和加減分；冇設 `WC_AU_MODEL_BLEND=1` 輸出完全不變。預測檔 `Model_Blend.json` 核對 schema、日期、場次、封印、賽前時間、名單、指紋（馬名、騎師、練馬師、檔位、負磅）同引擎分（容差 3e-4）；一樣唔啱就成場 0，原因寫入 `python_auto_model_blend`。`validation.py` 總分核對、報告、chip、CSV 一齊跟。
2. **純引擎分 helper** `shared_racing/scripts/engine_score.py`：紙上同前向測試一律扣返混合分。工作單列嘅以外，再改咗組合機率、人馬合拍校準、速度場地審核、A/B 工具，同 `au_trainer_residual_table.py`（呢個係上線緊嘅練馬師剩餘表現表，唔扣就會食返自己嘅混合分）。
3. **排程層** `au_daily_auto/au_model_blend_live.py` ＋ `au_daily_schedule.py` 嘅 `step_model_blend`：
   - 次序：第一次評分 → 攞預測 → 逐場喺暫存資料夾重評 → 扣返混合分逐匹核對 → 先替換 → 合併總表 → 封存同發佈。核對唔過、重評失敗、已開跑，嗰場原檔一個 byte 都冇郁過；總表合併失敗就全部還原。
   - 晚更喺 `on_complete`（封存快照）之前做；早更重評之後再混一次先發佈；19:00 預熱唔做。
   - 時間上限：每場次 10 分鐘（攞預測最多 6.5 分鐘），晚更成個 run 40 分鐘，早更 20 分鐘，兼唔超過離下一場開跑嘅三分一；雲端連續失敗兩次，今次 run 唔再試。夠鐘嘅場次照原有排名出。
   - 有場次冇用齊，夾埋一條 Telegram（primary），同一結果唔重複。
4. **撤回監察** `au_model_blend_forward.py`，登記做 `model_blend_live`：頭 1,000 場（最少 10 個賽日）判一次並凍結；頭馬 log-loss 差按賽日 bootstrap 10,000 次，95% 上界 <0 建議撤回、下界 >0 留低、**跨零維持現狀**（照 12-22 規矩，同香港「跨零都建議撤回」唔同）。未夠數唔出任何表現數字。
5. `explain_model.py` 加說明；`forward-tests.md` 加一行。

## 測試原文（雲端 Python 3.13）

```
au_wong_choi_auto/tests   6 failed, 2064 passed, 261 subtests passed   （6 條同原版 main 一樣：雲端 scipy／sklearn 版本）
au_daily_auto/tests       1129 passed, 3 subtests passed
shared_racing             2 failed, 605 passed, 25 subtests passed
ruff --select F821,F811,F823,F701,F702,F706,F707,E9   All checks passed!
```

shared_racing 兩條紅：
- `test_drift_monitor`：雲端冇裝 `evidently`，main 一樣紅。
- `test_live_engine_matches_its_baseline[au]`：**呢條係今次改動引起，故意留紅。**引擎多咗 `model_blend.py`，`renderer.py` 骨架變咗，所以評分常數基準唔夾。工作單唔准改 golden snapshot；要本機覆核完先行 `golden_scoring.py --platform au --record-constants`。未記錄之前 `./檢查.sh` 會紅。

真評分程式用獨立行程由頭行到尾試過一場（合成馬、假雲端結果）：核對、替換、報告標籤、總表都啱。

## 本機要驗（次序）

1. 真場次睇排位欄有冇齊：馬名、騎師、練馬師、檔位、`weight`。缺一樣，嗰場就唔會混合。
2. **逐匹對分**：抄 2–3 個已評分場次去暫存，唔設開關重評，同原檔逐 byte 比（應該一樣）；再設 `WC_AU_MODEL_BLEND=1` 重評，每匹 `ability_score − model_blend_delta` 要等於原本 `ability_score`。
3. 用 EXP-20261224-61 其中幾場嘅 p_win 砌預測檔，混合後名次要同嗰次回放逐匹一樣。
4. 開一次真 Colab：`python3 au_model_blend_live.py <場次>`，再行一次應該報 `unchanged`；計實際用幾耐。
5. 量一場真重評要幾秒，乘大賽日場數，睇 40 分鐘上限夠唔夠；中途拔網一次，睇係咪照原有排名出單兼有通知。
6. 跨家族獨立覆核 → 記錄常數基準 → 重出模型說明 → 發佈。
7. 開啟：排程環境設 `WC_AU_MODEL_BLEND_LIVE=1`。要撤：改返 0 就得，下次評分即刻用返原有排名。

## 覆核時要決定或者留意

- **`au_hypothesis_forward.py` 會被污染（照工作單冇改）**：兩條路（`load_prediction_rows`、`prediction_rows_from_csvs`）都讀 `ability_score`，開咗混合之後比較就會變「混合分＋假設項」，同 `EXP-20261224-46.frozen.json` 登記嘅「純引擎分＋假設項」唔同。CSV 讀者已經帶埋 `model_blend_delta` 出嚟，建議改做 `engine_score(row)`，**喺開開關之前做**。
- 網頁獨贏機率用引擎歷史擬合嘅係數去套混合分；頭馬大致啱（同一個 engine_weight），上三名機率未驗，歷史亦會混住新舊兩段。
- 覆盤、校準板、濕地好手（已判決）跟已發佈分，即係混合後嘅分。離線研究工具（walk-forward、window review 等）仍然讀已發佈分，用嚟做研究前要先扣返。
- 晚更嗰次雲端失敗，早更只會補做當日場次同重評過嘅場次，其他照原有排名。
- 程式喺合併總表前被殺：逐場檔有自己還原記錄，下次行到會補合併。
- 紙上測試（EXP-20261222-43）同混合各開一次 Colab，計同一份嘢兩次；想慳先另外改。

## Dashboard 要改（冇掂 `static_template.html`）

- 評分構成要識得 overlay `model_blend`，寫「新模型（試上線・forward 監察中）」；引擎 chip 已經有文字同 tooltip。
- dash-merge 分支嘅精選「原有獨贏／原有模型分差」要用 `ability_score − model_blend_delta`，否則「原有」會變咗混合後。
- 前向測試板會自動多一行。
