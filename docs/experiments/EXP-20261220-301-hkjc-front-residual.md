# EXP-20261220-301：HKJC 表現數字以外嘅前段剩餘資訊

- 日期：2026-12-20｜平台：HKJC｜狀態：**NEEDS MORE，功效預檢已做，候選 A/B 未完成**。
- 假設：扣除現役表現數字、跑法同全程速度後，前段仍有獨立資訊；訓練窗估殘差，嚴格時間前推，單一候選加喺表現數字之後，保留原 FT 計算。
- 已查：EXP-20261113-08／09、EXP-20261114-04、EXP-20261123-10、`performance_figure.py`、`pit_sections.py`、評估合約、四個指定審核流程及 `power_precheck.py`。舊概念證據同引擎 A/B 並不等同今次殘差候選嘅結果。

## 預先登記：負磅敏感度及候選 A/B（2026-12-20）

總指揮指定：香港實際負磅為宣佈負磅加見習減磅／超磅調整，相關資料宣佈出賽時已知，與賽前負磅差異細；此為工作假設，非本次獨立驗證。主臂使用現有回放實磅；敏感度臂將所有負磅相關組件中性化（同場每匹一樣），baseline 與 candidate 均如此處理，不能沿用受負磅影響的舊派生分數。兩臂須方向及結論一致，否則 NEEDS MORE；此安排不消除其他賽後欄位或 point-in-time 風險。

只用已排除 7 場／80 匹次的 3,316 場 dev；同一回放、同一窗 walk-forward，候選僅放 `patches/hkjc_front_resid/`。兩臂各報 v5.2 Gold／Good 及配對 bootstrap、頭二 PL 護欄、市場尺 A／B、`paired.gap_change` 與 95% CI。全量回放若預估超過三小時，先以固定隨機種子抽取全 dev 一半賽日作初判並標明；不使用 holdout。候選規格及門檻必須在查看候選 A/B 結果前定妥，證據不足不判 KEEP／REJECT。

## 數據及功效

### 接續結果（取代下方首次停工時嘅未完成狀態）

總指揮更正可以正常優先級運行。以檔名前綴先限制 2019-09-01 至 2024-07-31，讀取外置 `hkjc-history/raw/sectional` 共 4,151 份逐場分段，2019/20 只作暖機；配對上述純 dev 基線，按同一匹馬嚴格只用賽日前已完成往績，用 `pit_sections.ft_values` 及純 dev 季標準、往績日場地修正估算。基線 3,323 場／40,036 匹次，馬號配對 40,036 匹次；有 `first_v` 36,343（90.78%），其中上四分一佔全部馬次 **22.694%**，即功效預檢 `coverage=0.2269395044459986`。有 13 匹次分段頁名次與回放名次不符（原因未查）；配對憑賽日、場次及馬號，尚未逐匹核實馬身份，故覆蓋係估算而非經審核嘅實際引擎覆蓋。480 筆歷史分段不完整，未用作歷史分段。計數及重跑工具：`patches/hkjc-front-residual-301/coverage.py`，原始輸出 `coverage.json`。

以同一基線及覆蓋，`power_precheck.py --platform hkjc --seeds 5 --window dev`、各用預設 `--null 50`，順序測 2／4／6pp：

| 假設入前三差 | 五種子 PASS | PASS 率 |
|---|---:|---:|
| 2pp | 3／5 | 60%（邊緣） |
| 4pp | 4／5 | 80% |
| 6pp | 5／5 | 100% |

模擬係與模型無關嘅理想訊號，真實功效可更低；2pp 只有 60%，而且覆蓋受上述配對限制，唔應視為已證實有足夠功效。三份逐種子 JSON 同 coverage 腳本放 `patches/hkjc-front-residual-301/`。Power 工具會用成份基線計整體入前三率及校準斜率；呢個係功效近似，唔係候選嘅逐窗擬合。

進一步核對：舊基線源 commit `5a8c77ab` 與本 worktree `1ee3fb1c` 之間，`features/speed.py` 同 `past_runs.py` 均有變動；舊回放明確設 `WC_HKJC_FIX_SAMEDIST=0`，而現役預設啟用修正。回放未保存逐駒 `first_v`、表現數字及跑法，單靠總分無法忠實喺表現數字之後注入候選並保留現役 FT。必須重建同一語料嘅現役基線、確認逐馬特徵與引擎一致，並查清賽前磅及 13 宗名次差異；未完成前唔能夠將估算特徵冒充現役 A/B。

**判斷 NEEDS MORE**：未訓練 walk-forward 殘差、未產生候選；`paired.gap_change`、95% CI、市場尺 A／B、排名尺及頭二 PL 全部未量，不能判 KEEP／REJECT。執行 `./檢查.sh --quick` 全部列出項目通過（單元測試按 quick 跳過）；冇跑完整檢查及相關 pytest。冇讀 holdout、改評分 code、commit、發佈或通知。

以下為更正之前嘅原始工作記錄，保留作歷史；其中功效未知、優先級受阻及檢查未執行嘅描述已由本節更新。

指定 dev 2020-09 至 2024-07；搵到現存純 dev 回放 `scratch/hkjc-1213-fix-20261216/colab/results/base.jsonl`（外置碟 `WongChoi-Archive` 下），SHA256 `2d67a33460f99a9ea4672b59df10e33bc57debf7e887a5483eb68c9952638cdc`，舊記錄報 3,323 場、40,036 匹。該回放冇逐駒 `first_v`；舊 `sect_features_v2.pkl` 係跨時段特徵檔，未讀入以免讀到 holdout。未能計到今次實際有值馬上四分一覆蓋，唔可以用舊 88.6% 或假設 25% 冒充。

已執行功效工具 `--help`，**未執行五種子模擬**：2／4／6pp PASS 率全部未知。工具先讀入全份輸入，必須只傳純 dev；即使用純 dev baseline，仍要先取得準確 coverage。執行 `nice -n 10` 時系統回報 `setpriority: Operation not permitted`，未能保證低優先級，故未啟動重運算。`df -h /System/Volumes/Data` 顯示可用 20 GiB。

## 風險及未完成

- 跨季：FT 每季標準以之前季計，但其固定 z 統計用至 2024-08 前，不能直接當早年 PIT 標準化；殘差、缺值處理及縮放均需逐訓練窗重估。
- 當日場地：只可使用歷史往績日嘅事後修正，必須證實往績日期早於預測日；缺修正回退需記錄。
- 負磅：舊回放表現數字曾用賽後實磅；要對照賽前排位負磅，未證明一致前屬洩漏風險。
- 回放：上述來源版本 `5a8c77ab52d54921db7b2eee02b9e5c5e066b59c`，舊記錄指賽績線與 live 不同；尚未核對現役版本、表現數字覆蓋及配對忠實度。
- leakage-audit：**FLAG，未完成**。未訓練殘差、未產生 candidate、未跑 A/B、排名尺或市場尺；`paired.gap_change`、95% CI、A／B、頭二 PL 全部未知，唔可判 KEEP 或 REJECT。冇改引擎，冇跑 golden／data contract／pytest／quick check。

## 下一步及重跑

當時待辦（現已量估算覆蓋及跑模擬）：建立只含 dev 嘅逐駒分段及賽前身份對應，量 `first_v` 有值比例，按四分一換算 `C`，核對純 dev baseline 與現役差異。原計劃依序執行（`G` 為 2、4、6；總指揮其後更正無需 `nice`）：

```bash
export PYTHONDONTWRITEBYTECODE=1
nice -n 10 python3 .agents/skills/shared_racing/scripts/power_precheck.py --platform hkjc '<純dev基線.jsonl>' --gap-pp <G> --coverage <C> --seeds 5 --window dev
```

PASS 率不足 50% 停；達標先按預登記候選、PIT 與現役忠實度檢查做同語料配對評估。以上命令係待補齊實測 `C` 嘅模板，尚未執行模擬。冇 commit、部署或發送通知。

## 接續身份及洩漏審核（2026-12-20）

歷史回放建檔程式 `hkjc_history_replay_build.py` 的 `racecard_md`／`formguide_md` 把**當場賽果** `actual_wt` 寫成今場負磅；不是經證實下注時可得的排位負磅。建檔亦由 `_started` 過濾賽後已知的實際出賽名單；騎師、檔位及馬重取自賽果，不能假設下注時已知或相同。現存舊回放及其分數不能用作無洩漏 A/B；需取得有時間戳的賽前資料，否則對受影響的今場實磅及其他無法證實的資料採取缺值／中性並重建同一 baseline 與 candidate，再報實際排除覆蓋及與現役的差別。未證明欄位不等於必然洩漏，但不可當已通過。

欄位逐項：前段分段、全程速度、跑法及過往負磅／名次／事件短評，**只在來源賽日嚴格早於下注日且資料當時已公布時可得**；`race_inputs` 對過往賽事使用 `< date`，事件短評來自過往而非今場，惟公布時間及各項實際特徵仍須驗證。現役表現數字需歷史成績與今場負磅；歷史成績依上述條件可得，**今場賽果實磅不可用**。馬號、身份、日期、場次、班次、路程、賽道、宣佈負磅、評分及配備一般賽前可公布，但此回放來源為賽後資料，無法證明下注時快照一致；場地狀況、騎師、檔位、馬重及退賽尤其須按實際下注時間核對。最終名次及賽果只作標籤，賽後市場價只可作明確標註的事後尺，不可放進候選訓練特徵。標準化、跑法、速度、殘差擬合、缺值處理同選擇門檻都須限訓練窗；舊 FT 固定標準含至 2024-08 前資料，不可當早年 point-in-time 標準。

候選尚未建立，四季 walk-forward、排名尺 Gold／Good 與配對 bootstrap、頭二 PL、市場尺 A／B 及 `paired.gap_change`／95% CI **全部未跑、未知**，不能判 KEEP 或 REJECT；暫列 **NEEDS MORE**。`./檢查.sh --quick` 通過（不包括單元測試）；未跑完整檢查、release 測試或候選 pytest。未讀 holdout、未改正式模型、未發布。

身份審核：`patches/hkjc_front_resid/identity_audit.py` 對純 dev 回放逐駒比對分段頁與回放 Logic 馬名；40,036／40,036 一致，13 宗名次差異嘅馬名亦全部一致（逐項見 `identity_audit.json`）。所以無證據顯示呢 13 宗係馬號配錯；但兩份賽果名次版本不同嘅具體原因、邊個版本適合評估仍未證實，不能武斷認作改判。保守預定將涉及 7／3,323 場（0.211%），即 80／40,036 匹次（0.200%）整場排除，避免只刪馬破壞場內排名；目前未有 A/B，未實際生成排除後樣本。其餘馬名一致亦不等於已證明所有 source identity 或下注時間可用。

## 接續：剔除名冊及負磅來源（2026-12-20）

`patches/hkjc_front_resid/exclude_uncertain.py` 已根據 `identity_audit.json` 真正整場剔除 13 宗差異涉及嘅 7 場／80 匹次，餘下 **3,316 場／39,956 匹次**。輸出為外置碟 `scratch/hkjc-front-residual-301/filtered_outcome_roster.jsonl`，SHA-256 `57f99cd7b4c718dc58d5f72a5cbb3c24eae390893ae3fae3df92abe21f9acb67`；場次、計數及來源列於同目錄 `filtered_outcome_roster_manifest.json`。呢份只係賽果標籤名冊，**唔係引擎回放**，不含舊分數、特徵或市場資料。

舊 replay 的排位表及 Facts 由 `hkjc_history_replay_build.py` 以賽果 `actual_wt` 建成，不能視為獨立賽前來源；現時未接入經驗證賽前排位來源。名冊 39,956 匹次負磅全部設 `null`，有核實賽前來源的覆蓋 **0／39,956 = 0%**；此數只反映本次名冊已接入嘅來源，並非證明其他地方完全冇歷史排位表。未清洗／重建整套 Logic、歷史派生欄位或引擎回放；舊 `weight_score`、表現數字等派生分數不得沿用。歷史已完成往績嘅實磅與今場賽後實磅係不同時間點，重建時須逐欄審核，不能只機械刪一個 `weight` 欄。

**NEEDS MORE**：未有可驗證同窗乾淨 baseline、candidate 或預先定義嘅完整候選擬合／注入規格；未跑 walk-forward、v5.2 排名尺、頭二 PL、`market_ruler.py` paired.gap_change／95% CI 或市場尺 A／B，不能判 KEEP／REJECT。仍須補賽前來源與下注時間證據、查明其他賽後欄位及逐窗標準化、清洗全部負磅相關來源與派生欄位、重建兩臂再評估；上線與最終判決由總指揮決定。

驗證：名冊腳本執行成功，內置核對 13 宗、7 場、80 匹次及 dev 日期；`./檢查.sh --quick` 通過，單元測試按 quick 跳過；未跑相關 pytest 或完整檢查。

## 接續：負磅雙臂實作核對（2026-12-20）

預先登記見本文上方；本次未查看候選 A/B 結果。現成 `hkjc_history_replay_prun.py` 硬編碼 2019–2027 賽季，不能直接用於只限 dev 的測試；其文件記載 6,000 場單 process 約兩小時，並非本次兩臂全流程實測時間，不能據此認定超過三小時或抽半樣本。

負磅中性化必須核對整條路徑：`performance_figure._wavg` 同時用今仗與往績負磅，`straight_figure` 共用該換算，`features/speed.py` 的 L400 換算亦用兩者，`past_runs.std_pace` 另有換算；`weight_score` 可依官方評分差距計算，不能只覆寫今場負磅就當全部中性。需在研究 patch 隔離各項、驗證同場中性及重算派生分數；清單未確認窮盡。表現數字歷史賽事效應本身亦使用負磅，必須釐清及測試處理，不能沿用未經審核結果。

**狀態仍為 NEEDS MORE**：未實作候選與雙臂、未產生配對回放；兩臂 Gold／Good、bootstrap、頭二 PL、市場尺 A／B、gap_change 及信賴區間全部未知。仍需預先具體指定候選擬合、注入及判斷門檻，限定 dev 的回放與逐時點特徵，驗證中性化及其他賽後欄位，再做 A/B；既有負磅假設為總指揮指示，非獨立核實。今次 `./檢查.sh --quick` 通過，單元測試按 quick 跳過；未跑相關 pytest、完整檢查及 A/B。

## 候選規格凍結（Opus 研究員，2026-12-20，未有任何候選 A/B 數字之前寫低）

**回放**：`patches/hkjc_front_resid/replay_two_arms.py`，現役 code（worktree `1ee3fb1c`）＋ EXP-20261209-01 dev bundle
（`hkjc-1213-fix-20261216/colab/work` 嘅 data／data_root，賽果庫、分段表、跑法表最遲 2024-07-14；replay_dev 抄去
`scratch/hkjc-front-resid-301/replay_dev` 先跑）。只限 2020-09-01..2024-07-31，holdout 唔讀。兩臂各自跑一次 baseline：
- **main**：引擎原樣（回放負磅）。
- **noweight**：`performance_figure.BETA_LB=0`（賽事效應估算、figW 及直路 gap 嘅今仗換算全部唔用負磅）、
  `scoring.L400_WEIGHT_ADJUST=False`、`past_runs.WEIGHT_SECONDS_PER_KM_PER_LB=0`、`weight_score` 冇官方評分差距時嘅負磅後備改中性 60
  （評分差距嗰支唔係負磅，照舊）。顯示用 tags 唔入分，唔郁。

**候選**（`patches/hkjc_front_resid/build_candidate.py`，兩臂同一份 code，各自用自己臂嘅 baseline 欄位擬合）：
- 輸入（逐駒，全部係引擎賽前已算嘅值，喺 `performance_figure.apply` 前後 dump）：`first_v`、`total_v`（`pit_sections.ft_values`，
  賽日前近 6 仗、≥2 仗）、`figW`（現役表現數字，已含該臂負磅處理）、`habit`（`run_style` 慣性跑法比例）。
- 季度 walk-forward（同 v5.2 校準一樣）：測試季 s ∈ {2021/22, 2022/23, 2023/24} 只用 s 之前嘅 dev 季訓練；2020/21 Δ=0（冇之前季，v5.2 亦唔計分）。
- 第一步（訓練窗 OLS，只用有 `first_v` 嘅馬）：`first_v ~ 1 + figW + 冇figW + total_v + 冇total_v + habit + 冇habit`（缺值用訓練窗平均＋指示變數）；殘差 r = first_v − ŷ。
- 第二步：z = r − 同場有 `first_v` 馬匹嘅 r 平均；同場 <2 匹有值或該馬冇 `first_v` → z=0。
- 第三步（訓練窗 logistic，入頭三）：`top3 ~ a + α·(raw − 場均) + γ·logit(3/N) + β·z`；k = β／α（raw 單位）。
- 入分：Δraw = clip(k·z, −2, +2)，加喺 baseline 最終 raw（表現數字係最後入 raw 嘅主組件，Δ 喺佢之後）；picks 按新 raw 重排（同分馬號細先）。
  現有 FT（`sectional_ft.points` 入 speed_score）完全唔郁。

**判決（凍結）**：每臂用 `hkjc_replay_compare_v5.py base cand --window dev`（v5.2：Δlog-loss CI 上界<0、好過 95% null、AUC 下界>−0.0015、
Gold／Good 點估計>−1pp、頭二 PL 唔顯著變差）＋ `market_ruler.py --platform hkjc --window dev`（報 A：各臂有冇市場以外資訊；
B：paired verdict；`paired.gap_change` 點估計及 95% CI）。
- **KEEP 候選**：兩臂 v5.2 都 KEEP，而且兩臂 gap_change CI 下界都唔 >0（差距冇顯著變大）。KEEP 候選只代表可以考慮 holdout 單次確認，唔係上線。
- **REJECT**：兩臂 v5.2 都唔 KEEP（方向一致）。
- **NEEDS MORE**：兩臂結論唔一致，或者任何一臂回放唔完整（有 error／配對唔齊）。
- 唔准換指標、換窗、改 clip／k 去救。

## 結果（2026-12-21，按上面凍結規格，無改規則）：**REJECT**

兩臂各自 352／352 個 dev 賽日完整回放（0 錯誤；重開機後續跑，續跑部分同原有輸出逐位元比對 194／193 個賽日完全一致先合併）。剔除 identity_audit 7 場。季度 walk-forward 擬合（k＝β／α）：main 2021／22／23 季 k＝1.17／0.68／0.43；noweight 1.17／0.68／0.39 —— 隨訓練窗變長，前段殘差嘅邊際係數一路縮。

| 臂 | Δlog-loss（每匹，95% CI） | 好過 null | ΔAUC | Gold | Good | 頭二 PL | v5.2 |
|---|---|---|---|---|---|---|---|
| main（回放負磅） | +0.00000 [−0.00013, +0.00013] | 76% | −0.0002 [−0.0009, +0.0005] | +0.00 | −0.04 | −0.0002 | REJECT |
| noweight（負磅中性化） | +0.00000 [−0.00012, +0.00012] | 75% | +0.0004 [−0.0003, +0.0011] | −0.08 | −0.04 | −0.0001 | REJECT |

市場尺（SP，3,036 場、332 日）：兩臂 B 都 FAIL（win Δll 每場 −1.1e-5，CI 跨零；正區塊 1／3、0／3）；`paired.gap_change` main −2.1e-5 [−0.00077, +0.00074]、noweight −2.7e-5 [−0.00072, +0.00067] —— 同市場差距冇變。

**解讀**：扣除表現數字、全程速度同跑法之後，前段速度剩餘資訊喺排名同市場尺上都量唔到（點估計接近零，唔係「方向啱但功效唔夠」）；兩臂一致，所以負磅處理唔係原因。功效預檢 2pp 只有 60%，所以細過 2pp 嘅效果排除唔到。
**唔再試**：同一殘差定義加 clip／k 調整（凍結規則禁止事後救）。仍可試：逐駒分段原始資料（非季標準化）、早段位置變化（L800→L400 位次），或者分路程／場地分層嘅預先登記新假設。
回放洩漏量化（同日另查）：磅差 565／2,291 匹次入面 507 宗等於賽前已知見習減磅；騎師 0.35%、檔位 1.13% 不同 —— 回放洩漏細，唔影響本判決方向。
