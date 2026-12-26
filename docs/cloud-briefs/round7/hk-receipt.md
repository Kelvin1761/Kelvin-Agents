# 第七輪 A：香港發佈收據＋混合模型有效版本（I278）

由最新 `origin/main` 開分支 `claude-cloud-hk-receipt-20261226`。以下係 Astra 設計（已用本機紀錄核對影響），照做，唔改入分、唔改已登記 forward 口徑：
- 先做第二項（校準分開純引擎／混合嘅有效模型 ID），再做第一項（部署成功收據同選快照）。兩項分開 commit。
- 切換點之前嘅歷史保留舊規則同既有判決；唔好回寫舊檔。分拆後混合樣本唔夠要照報 insufficient，頁面要寫得明。
- 「剔除 31 場未綁定」唔好做，舊口徑保留。
- 每項要有會捉到佢嘅測試；只跑相關測試；唔好開 release。完成 push 分支並更新狀態檔。

## 結論

兩個問題都成立。**第 1 項暫時未證實有失敗版本誤計入正式覆盤，第 5 項已經實際污染校準，同時影響 Benter 同版本要求。**

只讀核對基準 `b2bdccfdc`，資料截至 2026-12-26 悉尼上午。已讀 AGENTS.md、相關實驗協議、production state、中央 run manifest、排程日誌、封存快照、校準檔同 forward 帳。快照全部經 `prediction_snapshot_dir()` 讀取。

## 一、發佈失敗版本仍可入覆盤

### 本機實際影響

用現有 selector 重揀今季賽前版本，再對照成功 run 嘅 snapshot 路徑、完成時間同首場開跑時間。

| 2026-09-06 至 12-23 | 賽日 | 場數 |
|---|---:|---:|
| 現行校準全部版本合資格樣本 | 30 | 295 |
| 直接對得上賽前成功 run 嘅版本 | 27 | 264 |
| 只有同時段部署成功日誌，欠快照直接綁定 | 3 | 31 |
| 證實發佈失敗仍獲選 | 0 | 0 |

已排除 10-07，12-26 未結算亦冇計入。

三個證據較弱嘅賽日，實際 `HKJC_Reflection_Report.md` 都揀咗下列版本。

| 賽日 | 場數 | 日誌確認部署完成（HKT） | 換返上一份有直接成功紀錄嘅版本，原始分有變 |
|---|---:|---|---:|
| 10-11 | 11 | 09:19 | 0 場 |
| 10-28 | 9 | 13:42 | 7 場 |
| 11-22 | 11 | 10:52 | 3 場 |

三次都有正確場地嘅 incremental refresh 同 Cloudflare deployment complete，亦早過首場。**唔應直接當 31 場失敗，更加唔應自動退返上一份**，否則會改動其中 10 場原始分。現存證據未足以逐份證明實際上板內容。

另外發現 **12-23 Benter 第 2、7 場**，WIN 同 PLA 都用咗已建立但報價時未完成部署嘅快照。

| 場次 | 報價 HKT | 部署完成 HKT |
|---|---|---|
| R2 | 18:58:29 | 19:02:48 |
| R7 | 21:33:02 | 21:44:37 |

兩次最終都有部署成功。現有 WIN v2 協議只要求評分快照建立時間不遲於報價，未要求當刻已上板，所以呢兩場**唔可以直接判違規**。

### 最細修正

1. **`hkjc_daily_schedule.py`** 保留現有先封存、再過 evidence／contract／deploy 嘅次序。部署成功後、mirror 之前，原子追加獨立發佈收據，記錄賽日、場地、snapshot 名、manifest SHA256、部署成功時間、run ID、dashboard digest。
   - 重用 `deploy.sh` 已有嘅 `WC_DASHBOARD_JSON_SHA256_V1` 同 `shared_wong_choi/dashboard_payload_digest.py`。
   - Dashboard 目前從可變 meeting 目錄生成，要核對輸入 Logic／CSV 同封存版本一致，並確認部署內容包含該場次。單靠 exit code 或 dashboard digest 都證明唔到兩者相同。
   - 相同快照重發可有多次成功收據。唔覆寫 manifest，唔改原有 evidence。
   - 收據寫入失敗要報錯並標示未核實，唔可以當正式成功。

2. **`unified_reflector_core.py`** 擴充共用 selector，HKJC 新口徑只接受：
   - 完整全日、immutable、manifest 同收據吻合；
   - `created_at ≤ published_at < first_post`；
   - 按最後成功發佈時間揀，時間有衝突就拒絕。
   
   保留原有 AU 行為、offload、`required_glob`、per-race 排除。無合資格版本時，正式覆盤要停止計算，唔可以沿用 1668 行附近嘅 meeting 目錄後備評分。診斷報告可以另行保留。

3. **`model_probability.py`** 共用上述 selector，分開記 `created_at` 同真正 `published_at`。現時 323 行將建立時間當發佈時間，亦要修正。

4. **`hkjc_model_blend_forward.py`** 已經共用 selector，毋須另寫揀法。`hkjc_shadow_monitor.py`、失手體檢、post-review 同樣要做相容測試。

### 遷移

- 訂明香港賽日切換點，之前保留舊 selector 同既有判決證據，之後強制收據。
- 歷史成功 run 可以建立獨立對照索引，標明證據等級。上述三日留待核實，唔事後製造發佈收據。
- **唔好直接用 `state.latest_snapshot` 做唯一標準**，佢會被開跑後重評覆蓋。
- Benter 保留逐場報價截點。要求報價之前已部署屬新增限制，要另行修訂協議及切換版本。

## 二、混合模型同純引擎共用版本號

### 本機實際影響

`HKJC_Prob_Calibration.json` 目標日 12-24，訓練截至 12-23。逐場讀 Logic，核對 `python_auto_model_blend.applied`、每匹馬 delta 同現行 contract。

| 校準 | 現行混合樣本 | 分拆後純引擎 | 分拆後混合 |
|---|---:|---:|---:|
| WIN／Top3 | 217 場／22 日 | 208 場／21 日 | 9 場／1 日 |
| Top2 | 216 場／22 日 | 207 場／21 日 | 9 場／1 日 |

12-23 全日 9 場都實際混合，占現行 WIN／Top3 樣本 **4.15%**。12-26 最新成功賽前版本亦係全日 11 場混合，未有賽果。

分拆後純引擎仍夠 20 日暖身，混合只得 1 日，必須 `insufficient`。以上係沿用舊發佈口徑嘅數量。如果再直接剔除第 1 項未直接綁定嘅 31 場，純引擎會剩 **177 場／18 日**，連純引擎都唔夠暖身。兩項修正要協調遷移。

### 對現有 forward 帳嘅影響

| 項目 | 現有紀錄 | 影響 |
|---|---|---|
| 混合撤回監察 | 8／300 場 | 12-23 R8 名次唔完整已拒絕，其餘 8 場揀中成功上板版本。毋須因校準分拆清零 |
| Benter WIN v2 | 20 封印、19 結算、2／60 日 | 12-20 純引擎 11 場，12-23 混合 9 場，其中 8 場結算、R8 平頭作廢。兩種模型被當成同版本 |
| Benter PLA v1 | 17 封印及結算 | 12-23 有 8 場混合。v1 已退役，保留原帳 |
| Benter PLA v2 | 0／60 日 | 12-26 起計，目前未有封印 |
| 12-26 Exotic shadow | 11 場 | 封印來源係早期純引擎快照，但使用已混入 9 場混合分嘅校準 |
| 12-26 退出馬對照 | 最新封存 7 場 | 使用同一份受影響 `beta_win`，未結算 |

Benter 12-23 問題更加直接，當日混合模型根本冇 20 個歷史同版本賽日，卻借用純引擎校準產生 `f`。已核對現有 WIN、PLA 封印都係暖身 `α=0、β=1`，因此 `p=π`，暫時冇改合併機率，但同版本資格同日數仍受影響。

### 最細修正

**保留 `SCORING_CONTRACT_VERSION` 做基礎引擎版本，另加唯一共用嘅有效模型 ID。**

唔建議直接改原有 `scoring_contract_id`，因為 `validation.py:115` 要求佢等於基礎版本，亦有其他對照依賴。

- 純引擎／明確 fallback → 原基礎 ID。
- 實際混合 → 基礎 ID 加固定混合協議版本及凍結參數 fingerprint。包括試閘處理次序等公式版本，唔用每日預測檔 hash 做模型版本。
- 逐場判定。`applied=True` 即使某匹 delta 恰巧為零仍屬混合。旗標、逐匹 delta／p、基礎版本互相矛盾就拒絕成場。
- 舊 Logic 冇旗標、亦冇混合痕跡先視為純引擎。已封存舊檔只讀推導，唔回寫。

建議落點：

1. `model_blend.py` 記錄有效模型版本，抽共用讀取 helper。唔改任何分數、delta、排名或權重。
2. `model_probability.py` 嘅 `_hkjc_logic_rows()` 讀完整場 Logic 推導有效 ID，`current_model_races()` 保留現有整場同版本篩選。分開輸出兩套校準及暖身狀態，WIN／Top3／Top2 一致。
3. `hkjc_benter_stage2.py`、`hkjc_benter_place.py`、`hkjc_benter_preview.py` 改為先揀該場快照，再取得有效 ID，按 ID 快取 prior 同係數。依家三個入口都預先用全日單一 `model_id('hkjc')`。
4. 同步處理 `ticket_display.py`、`model_prob_display.py`、`hkjc_exotic_shadow.py` 同退出馬對照嘅版本檢查。混合未夠樣本就顯示「校準樣本不足」，禁止借純引擎、`reference_all_models` 或上一份參數補位。

### Forward 遷移要總指揮拍板

兩個 Benter evaluator 都會重讀歷史快照、重算 `f`，仲會檢查全帳版本唯一。**直接換 ID 會令舊帳重驗失敗，甚至新舊全部被拒。**

建議：

- 保留原始 JSONL、舊 evaluator 及舊版本讀法，凍結舊帳並註明版本混用，唔作正式判決。
- WIN 訂明新協議版本、切換日、tracker key，重新累積首 60 個有效賽日。PLA v2 目前零樣本，可在首次封印前正式補登有效版本規則。
- 同一判決序列只容許一個有效模型版本。建議以混合為主，fallback 另列，唔混算。若另開獨立 forward arm，按既有批准規矩處理。
- 混合撤回監察維持原有 300／700 場、CI、配對公式同已核實 8 場。任何新發佈資格限制明文記錄切換點。
- 舊 shadow 唔重封、唔補造歷史預測。12-26 已封存對照標記校準來源問題，另行決定判決資格。

## 測試清單

- **發佈**：11 點成功、12 點 contract／evidence／deploy 各自失敗、13 點首場，必須揀 11 點。測埋跨首場先部署成功、同快照重發、收據遺失、hash 錯、時間衝突、全日無成功版本。
- **相容**：歷史切換日前後、10-07 排除、外置碟離線、per-race 快照、AU selector 不變、無正式快照唔落 meeting 目錄計分。
- **版本**：純引擎、成功混合、失敗還原、零 delta、同日部分場 fallback、缺旗標但有 delta、半場版本矛盾、凍結參數版本改變。
- **校準**：兩版本完全隔離，19／20 日暖身邊界、嚴格早於目標日、Top2／Top3／WIN 同口徑，舊參數及 dashboard cache 唔可以跨版本沿用。
- **Forward**：舊帳重驗結果可重現，新帳不能跨版本、跨切換日或重複封印。WIN／PLA 保留原報價截點，暖身 `p=π`，混合監察 8 場及撤回規則不變。
- **不改入分**：改前後逐匹比較 raw、顯示分、排名、grade、混合 delta，全部應相同。

**改動檔案：零。** 本次只做設計同本機點算，冇跑單元測試、`檢查.sh`、重擬合或收益評估，亦冇接觸 holdout。兩項涉及 forward／發佈證據，實作後要獨立 B 級覆核。建議優先同負責 I281 嘅 Terra 協調 Benter 共用讀取位置，避免兩邊同時改同一段。
# 必讀：第二位獨立審查嘅必改項（資料；設計同佢有衝突就跟佢，逐項處理）

**結論：大方向啱，但未可以照做。** 設計漏咗兩樣嘢：Benter 重驗會用新口徑重算 `f`；另外有一批 caller 冇列入。照現稿落手，會令已登記 forward 舊帳被拒，L200C 亦會靜靜跌場。

已讀 AGENTS.md 相關段落，對照 `b2bdccfdc` 嘅 code。冇跑測試，亦冇讀賽日資料，所以設計入面嘅場數、日數我冇覆核。

## 已核實嘅設計前提（成立）

- selector 只睇 `created_at < 首場`，唔理有冇發佈，亦唔查 immutable：`unified_reflector_core.py:201-207`。
- 次序係 snapshot → evidence → contract → deploy → mirror：`hkjc_daily_schedule.py:1796-1847`。`latest_snapshot` 每次成功都會被覆寫：`:1857`。
- 混合同純引擎共用同一個 ID。model_id 取自 `scoring_contract_id`（`model_probability.py:274`），`current_model_races` 只比較呢個 ID（`:226`）。三個 Benter 入口都係全日預先攞一個 ID：`hkjc_benter_stage2.py:507`、`hkjc_benter_place.py:238`、`hkjc_benter_preview.py:36`。
- `validation.py:115` 要求 `scoring_contract_id` 等於基礎版本，所以唔改原欄位係啱嘅。
- 行號小錯：HKJC 落 meeting 目錄嘅後備喺 `unified_reflector_core.py:1674-1676`，1668 係 AU 分支。`published_at` 喺 `model_probability.py:322`，唔係 323。

## 問題（按嚴重度）

### 1. 高：Benter 重驗會用新口徑重算 `f`，舊封印會被拒
- `hkjc_benter_forward.py:90-98` 每次重驗都用**現行**嘅 `model.collect` 加 `current_model_races`（`hkjc_benter_stage2.py:181`）重新 fit `beta_win`，再要求同封印時嘅 `f` 相差 ≤1e-9。PLA 一樣：`hkjc_benter_place_forward.py:94-96`。
- **觸發點**：設計第二部分將 12-23 混合場剔出純引擎校準。12-24 之後純引擎封印嘅 prior 本身包含 12-23，剔走之後 `beta_win` 就會變，結果係 `fundamental probability mismatch`。
- 暖身 `α=0、β=1` 幫唔到手，因為 `f` 嘅比對同 α、β 無關。
- 設計第一部分如果改咗 selector 揀邊份快照，亦會改動 prior，所以要靠切換日限制住。
- 設計只講「換 ID 會失敗」，但凍結舊帳**唔止要保留舊 ID 讀法**，仲要凍結舊嘅 collect／`current_model_races` 口徑。
- 另外證實：只要同一個 `code_version` 底下出現第二個 model_version，全帳都會被拒（`hkjc_benter_forward.py:28,53`、`hkjc_benter_place_forward.py:28,57,129`）。所以新 ID 一定要同 code_version／since 喺同一個改動一齊換。

### 2. 高：漏咗 caller；selector 唔一致會令 L200C 靜靜停
- 設計冇列入、但直接用 selector 嘅有：`hkjc_registered_forward.py:146`（已登記 DSL forward 嘅點數）、`post_review.py:202`、`pair_autopsy.py:1334`、`review_investigator.py:731`、`health_sweep.py:116`。
- 經 `M.collect` 間接用嘅有：`hkjc_fix1213_forward.py:24`、`hkjc_l200c_forward.py:28`。
- **觸發點**：`hkjc_l200c_forward.py:43-57` 要求 `hkjc_shadow_monitor` 揀出嚟嘅快照同 `M.collect` 揀出嚟嘅係同一份。如果按設計第三點，`model_probability` 用收據版 selector，而 shadow monitor 仲用舊版，兩邊一唔同，成個賽日就只會寫一句 warning，然後 `cache={}` 全部跌走，唔會報錯。
- 要喺 `select_prerace_snapshot` 入面按 `platform=="hkjc"` 加切換日處理，等所有 caller 一齊轉。唔好另外寫一個 selector。

### 3. 中：兩個 shadow 喺發佈閘之前已經封印
- `step_exotic_shadow`（`hkjc_daily_schedule.py:1803`）同 `write_l200c_shadow`（`:1806`）都喺 evidence／contract／deploy（`:1810-1845`）之前跑。
- 設計話保留現有次序，但冇處理呢兩個 shadow 會由發佈失敗嘅快照封印。
- L200C 有第 2 點嘅配對檢查擋住（前提係 selector 一致）。exotic shadow 嘅讀取端我冇追，要另外核實。

### 4. 中：「兩版本完全隔離」唔包 `walk_forward`
- `model_probability.py:181-199` 完全唔按模型篩。fix1213（`hkjc_fix1213_forward.py:29,39`）同 L200C（`hkjc_l200c_forward.py:33,66`）都用佢做校準，而且每次都重算全段（fix1213 由 12-17 起計）。
- 如果順手改佢，就等於追溯改動兩個進行中嘅 forward；唔改，佢哋就繼續混合純引擎同混合樣本。要明文揀其中一個，記低切換點。

### 5. 低：selector 冇查 immutable，同下游唔一致
- selector 揀咗之後，`hkjc_model_blend_forward.py:34` 先查 `immutable_prediction_snapshot`。如果揀中嘅唔係 immutable，混合監察嗰日就得零場，唔會退返上一份。
- 設計要求 immutable 係啱，但一定要跟切換日。如果套落歷史，會改動舊賽日揀中嘅版本。

## 必改項

1. **凍結舊帳要連校準口徑一齊凍結**：保留一個舊 collect／`current_model_races` 實作，供 WIN v2、PLA 舊帳重驗，令 `f` 可以 1e-9 重現。新 ID 同新 `code_version`／since 喺同一個改動切換。
2. **收據同 immutable 檢查要放喺 `select_prerace_snapshot` 本身**（HKJC 限定，加切換日），等第 2 點列出嘅所有 caller 一齊轉。補一個測試：L200C 配對喺切換日前後都唔會跌場。
3. **HKJC 冇合資格快照時要停**：拆走 `unified_reflector_core.py:1674-1676` 嘅後備，同 `:1662` 一樣 `SystemExit`。
4. **明文決定 `walk_forward` 改唔改**：fix1213／L200C 維持現狀並記錄，或者新開切換點。唔准追溯改。
5. **處理兩個 shadow 封印時間**：exotic／L200C shadow 要喺發佈成功後先封印，否則判決時要求有收據，連切換點寫入協議。
6. **補測試**：上面第 1、2 點嘅「舊封印 `f` 重現」同「selector 一致」兩項，連同設計原有嘅測試清單一齊。

改動檔案：零。