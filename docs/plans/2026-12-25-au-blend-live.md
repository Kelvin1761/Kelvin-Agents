# 澳洲混合排名接駁（D11）交接

> **2026-12-26 收據式設計（K187）取代下面「做咗乜」第 1–3 項嘅引擎內混合。** 引擎目錄同 orchestrator 還原到 `b2bdccfdc`；
> 引擎檔（Logic、Analysis、逐場／總表 CSV）永遠純引擎。混合排名只寫入逐場 `Race_N_Blend_Receipt.json`（原子寫入），
> 正式排名一律經 `shared_racing/scripts/blend_receipt.py` 嘅 `official()`；冇收據／過期／壞檔 = 純引擎兼寫明原因。
> 讀收據嘅正式讀者：dashboard（名次、分數、grade、top picks、chip「試上線・forward 監察中」，tooltip 寫明報告內文係原有模型分析）、
> 落注頭兩選（`au_betting.official_top_two`）、`top_picks_snapshot`、評分建議、版本對照、覆盤、撤回監察；其餘紙上／前向讀者照純引擎。
> 總開關 `WC_AU_MODEL_BLEND_LIVE`（預設關）：關咗 `step_model_blend` 第一行就返，冇 IO、冇 runlog；**設返 0 只係唔再寫新收據，唔會撤回已寫嘅**。
> 撤回某場：`python3 .agents/skills/au_racing/au_daily_auto/au_model_blend_live.py <賽事資料夾> --withdraw <場次>`（已開跑嘅場次唔准撤）。
> 早更發佈前會核對：每場未開跑場次嘅收據（包括撤回）同最新快照一致，唔一致就重新封存，封唔到唔發佈。

分支 `claude-au-blend-cloud-20261225`，由 origin/main `e00924094` 開。證據：EXP-20261224-61（1,600 場、36 日：頭馬 Δll +0.0193 [+0.0091,+0.0291]，首選贏 +1.69pp [+0.24,+3.16]，未贏到市場，市場尺 B FAIL）。
**排程開關預設關，合併咗都唔會郁排名。雲端冇真場次、冇真 Colab，以下「未驗」全部要喺本機做。未有正式獨立覆核。**

## 做咗乜

1. **引擎** `au_racing_engine/model_blend.py`：讀凍結權重，計場內零和加減分；冇設 `WC_AU_MODEL_BLEND=1` 輸出完全不變。預測檔 `Model_Blend.json` 核對 schema、日期、場次、封印、賽前時間、名單、指紋（馬名、騎師、練馬師、檔位、負磅）同引擎分（容差 3e-4）；一樣唔啱就成場 0，原因寫入 `python_auto_model_blend`。`validation.py` 總分核對、報告、chip、CSV 一齊跟。
2. **純引擎分 helper** `shared_racing/scripts/engine_score.py`：紙上同前向測試一律扣返混合分。工作單列嘅以外，再改咗組合機率、人馬合拍校準、速度場地審核、A/B 工具，同 `au_trainer_residual_table.py`（呢個係上線緊嘅練馬師剩餘表現表，唔扣就會食返自己嘅混合分）。
3. **排程層** `au_daily_auto/au_model_blend_live.py` ＋ `au_daily_schedule.py` 嘅 `step_model_blend`：
   - 次序：第一次評分 → 攞預測 → 逐場喺暫存資料夾重評 → 扣返混合分逐匹核對 → 先替換 → 合併總表 → 封存同發佈。核對唔過、重評失敗、已開跑，嗰場原檔一個 byte 都冇郁過；總表合併失敗就還原未開跑嘅場次，已開跑嘅唔再郁兼出警告。
   - 每場逐場計時間：離開跑少過 30 分鐘、時間不明或者已開跑嘅場次唔混合，唔會拖冧後面場次。早更改寫過嘅場次即刻重新封存，封唔到就唔發佈。詳情睇「第五輪修正」。
   - 晚更喺 `on_complete`（封存快照）之前做；早更重評之後再混一次先發佈；19:00 預熱唔做。
   - 時間上限：每場次 10 分鐘（攞預測預留 6.5 分鐘，唔夠就唔開單），晚更成個 run 40 分鐘，早更 20 分鐘，兼唔超過離下一場開跑嘅三分一；雲端連續失敗兩次，今次 run 唔再試。夠鐘嘅場次照原有排名出。
   - 有場次冇用齊，夾埋一條 Telegram（primary），同一結果唔重複。
4. **撤回監察** `au_model_blend_forward.py`，登記做 `model_blend_live`：由頭收到同時夠 1,000 場同 10 個賽日先判一次並凍結；頭馬 log-loss 差按賽日 bootstrap 10,000 次，95% 上界 <0 建議撤回、下界 >0 留低、**跨零維持現狀**（照 12-22 規矩，同香港「跨零都建議撤回」唔同）。未夠數唔出任何表現數字。
5. `explain_model.py` 加說明；`forward-tests.md` 加一行。

## 第五輪修正（12-25，七點全部核實成立）

1. **紙上測試一律純引擎分。** `au_hypothesis_forward.py` 只改讀分嗰行（另加一行 import，冇得慳）；`au_registered_arm` 經佢讀，跟住啱。覆盤 `post_review._build` 同 `hypothesis_judge._racing_rows` 收集之後即刻扣返，所以濕地好手（**265／4,107 匹，未完**）、L3 判決、季度篩選都係純引擎；覆盤「模型頭三命中」照用用戶見到嘅排名，但組別成員資格用 `engine_rank`。`au_sb_betfair_forward` 有混合先改用純引擎頭兩選，真錢注單照跟已發佈排名。
2. **早更封存。** 混合改寫過嘅場次記入 `model_blend.rewritten`，即刻重新封存，發佈前再加入封存清單一次（之後補賠率會覆寫清單）；封唔到，原有 `_check_refresh_cutoffs` 會攔住發佈。
3. **逐場揀。** `au_model_blend_live.py --race N`；退出碼分雲端失敗 1、本機原因 10、停機未核實 11，本機原因唔計入連續失敗。更新失敗一律唔再用舊 `Model_Blend.json`。上載清單多一欄 `only_races`；`colab_job.validate_au_tabicl` 照同一個範圍由來源重砌，仍然逐項要一樣，冇放寬。
4. **撤回監察。** 夠場數兼夠賽日先凍結；`ready` 由狀態檔講，tracker 唔會提早通知。`--data-root` 試跑唔再掂正式判決檔。覆核講「缺逐場截點核對」**唔成立**：`applied=True` 本身已經要求評分時間早過該場開跑。
5. **回滾同 Colab。** 還原只限未開跑場次。停機未核實會即時推警報兼今次 run 唔再開機。雲端工作時限 300 → 240 秒，連開機要喺預留嘅 390 秒內做完；冇機位只試一次。
6. **負分同壞混合分。** 報告解析識讀負分。混合分壞咗：`engine_score` 拋錯，校準唔收嗰場，網頁帶 `engine_status="unavailable"`，「原有」機率留空，唔攞混合機率頂上。
7. **兩套校準。** `AU_Prob_Calibration.json` 主參數只用純引擎；`blend` 一格係混合專用，有自己 `model_id`（引擎 golden ＋ 凍結權重檔）同起點。校準板只計純引擎，因為混合嘅表現要等撤回監察判決先可以睇。

**混合校準未夠 20 個賽日之前：** 獨贏用凍結公式 softmax(engine_weight × 混合分 ÷ 10)，頭三同入位顯示「—」，網頁寫明未有賽果校準。限制：
- 獨贏呢條公式係 EXP-20261224-61 凍結嗰條，冇用上線後賽果校準過，準唔準要等監察。
- 用混合嘅場次冇組合預覽（位置 Q、三重彩嗰啲）：λ 係用純引擎擬合，撈埋唔啱。20 日之後都係咁，除非另外擬合。
- 入位機率要夠 20 日先第一次有，之前唔會估。

**兩個防守位：** 混合開住時，每場會由評分表睇有冇 `model_blend_delta`；冇就完全行舊路，所以開關關住輸出不變。

## 測試原文（雲端 Python 3.13，第五輪）

```
合併 main b2bdccfdc 之後，逐個測試檔分開行，同原版 main 對照：
shared_wong_choi/tests    3534 passed，16 紅，全部 main 一樣
au_daily_auto/tests       1168 passed，0 紅
au_wong_choi_auto/tests   2069 passed，7 紅，全部 main 一樣（雲端套件版本）
shared_racing/tests       575 passed，1 紅：test_live_engine_matches_its_baseline[au]（故意留紅，見下）
Horse_Racing_Dashboard    pytest 673 passed、18 skipped；node 306 passed
ruff --select F821,F811,F823,F701,F702,F706,F707,E9   All checks passed!
```

以下係第四輪嘅舊紀錄：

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

1. 真場次睇排位欄有冇齊：馬名、練馬師、檔位、`weight` 缺一樣，嗰場就唔會混合；騎師未定照混合（2026-12-26／27 有 37/88 場），落實後舊收據自動失效。
2. **逐匹對分**：真場次寫收據前後，引擎檔逐 byte 一樣；`official()` 每匹 `score − delta` 等於 Logic 嘅 `ability_score`。
3. 用 EXP-20261224-61 其中幾場嘅 p_win 砌預測檔，混合後名次要同嗰次回放逐匹一樣。
4. 開一次真 Colab：`python3 au_model_blend_live.py <場次>`，再行一次應該報 `unchanged`；計實際用幾耐。
5. 量一場真重評要幾秒，乘大賽日場數，睇 40 分鐘上限夠唔夠；中途拔網一次，睇係咪照原有排名出單兼有通知。
6. 跨家族獨立覆核 → 記錄常數基準 → 重出模型說明 → 發佈。
7. 開啟：排程環境設 `WC_AU_MODEL_BLEND_LIVE=1`。要撤：先改返 0（停寫新收據），再對未開跑場次逐場行 `au_model_blend_live.py <場次> --withdraw N`，下次發佈就用返原有排名。

## 覆核時要決定或者留意

- 覆盤嘅排名命中跟已發佈排名，機率同組別跟純引擎。離線研究工具（walk-forward、window review 等）仍然讀已發佈分，用嚟做研究前要先扣返。
- 晚更嗰次雲端失敗，早更只會補做當日場次同重評過嘅場次，其他照原有排名。
- 程式喺合併總表前被殺：逐場檔有自己還原記錄，下次行到會補合併。
- 紙上測試（EXP-20261222-43）同混合各開一次 Colab，計同一份嘢兩次；想慳先另外改。

## Dashboard 要改（冇掂 `static_template.html`）

- 評分構成要識得 overlay `model_blend`，寫「新模型（試上線・forward 監察中）」；引擎 chip 已經有文字同 tooltip。
- dash-merge 分支嘅精選三關同「原有獨贏／原有入位」：落下面「建議 diff 二」。
- 前向測試板會自動多一行。

## 讀分位改用純引擎分（第四輪 D，12-26）

**今次改咗 code 嘅只有一處**：`model_prob_display.race_probabilities`。評分表有混合分先會多附 `engine_win`／`engine_place`（純引擎機率）；已發佈嘅 `win`／`place` 照舊。
開關關住：同改之前比，400 場隨機合成場次輸出逐 byte 一樣。

### Diff 一：`au_hypothesis_forward.py`（**第五輪已落**）

兩條讀取路（一般快照、已驗快照）最後都行同一個 `collect_meeting`，所以改一行就夠；登記 arm 擬合（`au_registered_arm.py:244`）都係經佢。凍結檔唔使改。

```diff
diff --git a/.agents/skills/au_racing/au_wong_choi_auto/scripts/au_hypothesis_forward.py b/.agents/skills/au_racing/au_wong_choi_auto/scripts/au_hypothesis_forward.py
index a59490da4..33956b7bf 100644
--- a/.agents/skills/au_racing/au_wong_choi_auto/scripts/au_hypothesis_forward.py
+++ b/.agents/skills/au_racing/au_wong_choi_auto/scripts/au_hypothesis_forward.py
@@ -59,6 +59,7 @@ import learning_sealed_extract  # noqa: E402
 import learning_snapshot_observer as observer  # noqa: E402
 from immutable_snapshot import bounded_regular_read  # noqa: E402

+from engine_score import engine_score  # noqa: E402
 import au_h1_forward as H1  # noqa: E402  （共用：race_z、_core、_float、meeting_list、_atomic_write）

 CALIBRATION_SINCE = H1.CALIBRATION_SINCE
@@ -603,7 +604,7 @@ def collect_meeting(arm: Arm, meeting_dir: Path, core, weights: dict) -> tuple[l
                     or (arm.logic_fields and p["horse_no"] not in logic):
                 field = None
                 break
-            row = {"n": p["horse_no"], "name": p.get("horse_name"), "ability": float(p["ability_score"])}
+            row = {"n": p["horse_no"], "name": p.get("horse_name"), "ability": engine_score(p)}
             row.update({f: float(fs[f]) for f in arm.z_leaves})
             row.update(logic.get(p["horse_no"], {}))
             field.append(row)
```

核對（`docs/plans/2026-12-25-au-blend-hyp-check.py`，60 場合成場次，經真評分表產生器同真讀取器）：

| | 結果 |
|---|---|
| 開關關住，改前 對 改後 | **逐 byte 一樣** |
| 開關開咗，未改（第四輪） | 數字變咗（污染證實） |
| 開關開咗，改咗 | 同關住逐 byte 一樣 |

有行到嘅 arm：`EXP-20261126-01`、`-02`、`EXP-20261201-06`、`-07`、`EXP-20261224-46`。`EXP-20261201-05`、`-08` 要真封存見證，合成場次行唔到；佢哋用同一行 code，但本機要用真快照補驗。

### 建議 diff 二：精選三關（code 喺 dash-merge 分支先有，未抄過嚟）

對住 `claude-dash-merge-cloud-20261225` 第五輪 `57a7e73e2`（兩條分支都上咗先落）：
- `featured_picks.py` `judge`：首選同分差改用純引擎分。封存嗰邊（`engine_p`）本身已經係純引擎，兩邊同一把尺，`official leader changed after sealing` 就唔會因為混合而誤報。
- `static_template.html` `renderFeatured`：「原有獨贏」同「原有入位」改讀 `engine_win`／`engine_place`（要先有本分支嘅 `model_prob_display.py`）。

```diff
diff --git a/Horse_Racing_Dashboard/backend/services/featured_picks.py b/Horse_Racing_Dashboard/backend/services/featured_picks.py
index 966791666..d4a867084 100644
--- a/Horse_Racing_Dashboard/backend/services/featured_picks.py
+++ b/Horse_Racing_Dashboard/backend/services/featured_picks.py
@@ -109,6 +109,16 @@ def _au_engine_weight():
     return _num(frozen["engine_weight"])


+def _au_engine_score(horse):
+    """澳洲原有模型分：開咗混合排名就扣返新模型嗰部分（同封存時純引擎分比先啱），冇混合照用顯示分。"""
+    shown = horse.get("score_overlays") or {}
+    delta = next((x["value"] for x in shown.get("overlays") or () if x.get("key") == "model_blend"), None)
+    if delta is None:
+        return horse["ability_score"]
+    from engine_score import engine_score
+    return engine_score({"ability_score": shown["ability_score"], "model_blend_delta": delta})
+
+
 def _index(feed):
     """壞咗嘅場次當冇資料（waiting），唔會拖冧成個 build。"""
     out = {}
@@ -153,7 +163,7 @@ def judge(horses, trial, region, scratched=()):
             # 頁面顯示緊嘅獨贏率已經係合併後，用返同一個數，唔會同一匹馬兩個勝率。
             score, single, win = other["current_raw"], other["p"], horse["model_probability"]["win"]
         else:
-            score, single, win = horse["ability_score"], other["p_win"], other["mix_p"]
+            score, single, win = _au_engine_score(horse), other["p_win"], other["mix_p"]
             sealed[no] = _num(other["engine_p"])
         rows.append({"no": no, "score": _num(score), "trial": _num(single), "win": _num(win)})
     total = sum(r["win"] for r in rows)
diff --git a/Horse_Racing_Dashboard/backend/tests/test_featured_picks.py b/Horse_Racing_Dashboard/backend/tests/test_featured_picks.py
index 7535b85a8..11653b91a 100644
--- a/Horse_Racing_Dashboard/backend/tests/test_featured_picks.py
+++ b/Horse_Racing_Dashboard/backend/tests/test_featured_picks.py
@@ -269,3 +269,23 @@ def test_broken_trial_runner_is_changed():
             "races": {"2099-01-01|ShaTin": {"races_by_analyst": {"Kelvin": [race]}}}}
     attach(data, hk_trial={"meetings": [{"date": "2099-01-01", "meeting": "2099-01-01_ShaTin", "races": [{"race": "1", "horses": [None, *trial]}]}]})
     assert race["featured_pick"] == {"status": "changed"}
+
+
+def blended(h, t):
+    """混合後 2 號變咗首選；`score_overlays` 照真報告帶住四位小數同混合分。"""
+    for x, new in zip(h, (76.1234, 79.0021, 65.5)):
+        was = x["ability_score"]
+        x.update(ability_score=round(new, 1), score_overlays={"ability_score": new, "overlays": [
+            {"key": "lpos", "value": 0.2}, {"key": "model_blend", "value": round(new - was, 4)}]})
+
+
+def test_au_blend_does_not_change_the_featured_result():
+    """開咗混合排名：三關照用純引擎首選，同關住時一樣。"""
+    assert au_race(blended)["featured_pick"] == au_race()["featured_pick"]
+
+
+def test_au_overlays_without_blend_keep_the_shown_score():
+    def plain(h, t):
+        for x in h:
+            x["score_overlays"] = {"ability_score": x["ability_score"] + .04, "overlays": [{"key": "lpos", "value": 0.2}]}
+    assert au_race(plain)["featured_pick"] == au_race()["featured_pick"]
diff --git a/Horse_Racing_Dashboard/static_template.html b/Horse_Racing_Dashboard/static_template.html
index d0e2addb0..e8453c8e1 100644
--- a/Horse_Racing_Dashboard/static_template.html
+++ b/Horse_Racing_Dashboard/static_template.html
@@ -7056,7 +7056,10 @@ function renderFeatured() {
   const score = board && !board.error ? `${countText(board.settled)} 注已結 · ${countText(board.hits)} 中 · ${countText(board.pending)} 待結 · ${countText(board.void)} 作廢` : '暫時讀唔到紙上紀錄';
   const card = ({m,r,first,pick}) => {
     // 有馬退出而未重評：原有模型機率仲係舊名單，寫「—」，唔同重新計過嘅合併勝率並排
-    const own = r.late_scratched?.length ? null : first.model_probability;
+    const shown = r.late_scratched?.length ? null : first.model_probability;
+    // 澳洲開咗混合排名：「原有」要用純引擎機率，唔係混合後嗰個
+    // `engine_status` 只喺有混合先有；計唔到就寫「—」，唔准攞混合機率當原有
+    const own = !shown?.engine_status ? shown : shown.engine_status === 'ok' ? {...shown, win: shown.engine_win, place: shown.engine_place} : null;
     const i = DASHBOARD_DATA.meetings.indexOf(m);
     const started = r.start_time*1000 <= now;
     const reason = wcEvidence(first,'good'), risk = wcEvidence(first,'bad');
```

喺臨時合併版（dash-merge＋本分支，合併冇衝突）實試：dashboard 兩個資料夾 744 過 18 跳過、網頁 313 過；混合令 2 號變首選時，三關結果同關住時一樣（冇落 diff 呢條測試會紅）。網頁嗰兩行得現有模板測試，未有專門測試「開咗」嘅卡面。

### 全 repo 讀分／首選／名次位

搜法：`ability_score`、`final_rank_score`、`rank_score`、`rank`、排名表、`load_prediction_rows`、評分表檔名。「混合」＝跟已發佈排名；「純引擎」＝扣返 `model_blend_delta`。香港另有自己嘅處理，唔喺呢度。路徑簡寫：`auto/`＝`au_wong_choi_auto/scripts/`，`daily/`＝`au_daily_auto/`，`shared/`＝`shared_racing/scripts/`，`dash/`＝`Horse_Racing_Dashboard/`。

**要純引擎，已處理**

| 位置 | 讀咩 |
|---|---|
| `daily/au_tabicl_paper.py:383` | 模型輸入同紙上對照 |
| `daily/au_model_blend_forward.py:71`、`daily/au_daily_schedule.py:4818` | 撤回監察嘅舊分、重評核對 |
| `auto/au_benter_stage2.py:711,896`、`auto/au_benter_preview.py:37,217` | 第二階段輸入同擬合 |
| `auto/au_exotic_probability.py:158,366,382` | 組合紙上盤 |
| `auto/au_h1_forward.py:200`、`auto/au_lpos_live_forward.py:63`、`auto/au_fit_calibration_forward.py:107` | 前向測試 |
| `auto/au_trainer_residual_table.py:65,71` | 練馬師剩餘表現表（`auto/au_residual_shadow.py` 食佢個 `live`） |
| `auto/au_sectional_audit.py:241`、`auto/au_speed_recency_shadow.py:150`、`auto/au_speed_venue_audit.py:103`、`auto/au_feature_ab.py:74` | 審核同 A/B |
| `dash/backend/services/model_prob_display.py` `engine_win`／`engine_place` | 今次加，畀精選卡用 |

**要純引擎，本身已經係**：`au_speed_forward`、`au_s2_forward`、`au_fq_floor_forward`、`au_age_upnil_forward`、`au_pr1_shadow_forward`、`au_draw_forward`、`au_debut_neutral_forward`、`au_heavy_h2_forward`、`au_overseas_proxy_forward`、`au_l600_recency_forward`、`au_lpos_forward` 全部由儲存特徵用 `exact_score` 重算，唔讀總分。`daily/au_forward_tracker.py:438` 只核對馬號同價。

**要純引擎，未處理**

| 位置 | 而家 | 點做 |
|---|---|---|
| dash-merge `featured_picks.judge`、`static_template.html` `renderFeatured` | 已發佈分／機率 | 建議 diff 二 |

**第五輪改咗做純引擎**

| 位置 | 做法 |
|---|---|
| `auto/au_hypothesis_forward.py`（連 `daily`／`auto` 登記 arm） | `engine_score` |
| `daily/au_sb_betfair_forward.py` | `top_two`：有混合先扣返重排 |
| `shared/post_review.py`、`shared_wong_choi/hypothesis_judge.py`、`quarterly_screen.py`（經 judge） | `engine_races` |
| `shared/model_probability.py` 擬合、`shared/calibration_board.py` | 主參數同校準板純引擎；混合另開一格 |

**應該跟混合（已發佈排名），唔使改**

| 位置 | 讀咩 |
|---|---|
| `daily/au_betting.py:65`、`daily/au_daily_schedule.py:4300,4958,5793` | 落注單、名次變動、賠率飛起警號 |
| `daily/au_race_versions.py:140`、`dash/generate_static.py:625` | 核對顯示同封存係咪同一版 |
| `dash/backend/services/parser_au.py:813`、`ticket_display.py:79,97`、`consensus.py`、`static_template.html` 排名同總分 | 頁面排名、分差、組合預覽 |
| `shared/post_review.py` 嘅排名命中、`miss_autopsy.py:184`、`pair_autopsy.py:649,966,1432`、`unified_reflector_core.py:706`、`shared_wong_choi/learning_specificity.py:122` | 賽後覆盤：量緊用戶見到嘅排名 |
| `shared/racing_data_health.py:579`、`.agents/scripts/racing_observability.py:125`、`shared_wong_choi/review_investigator.py:82` | 健康檢查同記錄 |
| 引擎內部 `au_auto_orchestrator.py`、`renderer.py`、`validation.py`、`narrative.py` | 出分嗰邊 |

**人手研究工具，用新日子嘅存檔之前要先扣返（未改）**：`au_window_review.py:306`、`au_dump_sb_leaves.py:98`、`au_archive_calibrator.py:148–196,328–337`、`au_cached_walkforward_ml.py:182,304`、`au_failure_cohorts.py:55,97`、`au_model_improvement_shadow.py`、`au_rescore_and_eval.py:115`、`re_score_archive.py:121`、`au_serve_prediction_adapter.py:118`、`au_paired_significance.py:65`、`au_source_compare.py:117`、`au_reflector/scripts/` 四個診斷腳本。
`au_dump_engine_leaves.py`、`au_runtime_micro_ablation.py`、`au_serve_training_projection.py` 係自己重跑引擎，唔會有混合分。
