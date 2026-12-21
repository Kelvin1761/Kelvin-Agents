# EXP-20261222-02 — HKJC 泥草轉換（dev 診斷，未完成）

## 預先登記（任何候選效果計算之前）

僅用 2020-09-01 至 2024-07-31 dev；嚴禁讀入 2024/25、2025/26 holdout 或 2026/27 賽果。個案不納入統計。今日賠率只作事後市場診斷，不作特徵。歷史必須日期嚴格早於當日；未知跑道不能當草地。

以下均是待總指揮決定是否進一步評估的假設，**會影響入分**；尚未實作或量度效果，不可聲稱改善：

- A：只改 form：令現有近六仗名次分為 vᵢ、原次序權重 wᵢ=1/i，計 60 + Σ(wᵢ × aᵢ × (vᵢ−60))/Σwᵢ；同跑道 a=1、另一跑道 a=0.5、未知表面 a=0。0.5 為事前保守折半假設，非估計值，不掃參數。無有效名次按現行中性；海外賽表面未知用 a=0。consistency 暫不納入，避免多 leaf 混改。
- B：只將同程紀錄限制於同跑道；沿用現行同程名次及無樣本 fallback，必須同步檢查所有讀該統計的入分位置。此為概念一致性假設，不添加 bonus；需驗證 fallback 不會重新讀跨跑道統計。
- C：使用現有嚴格 PIT 個別場地性能取代 form leaf，缺資料中性 60；現有定義不改參數。此為替代而非新增訊號，必須識別跑馬地 race-shape 已用該訊號造成重複。與 EXP-20260928-03 替換 race-shape trip 不同。

A/B/C 固定且分開比較，不按診斷結果揀參數；不含 C 和 A 合併臂。功效假設須標明 coverage、預設效應及樂觀上限，不能當成已量度效果。

## 舊研究及今次分別

- 09-28-01：研究按目標場地 PIT 表現及 shape，同場同程直接 bonus 不支持；今次研究跨表面歷史是否使其他 leaf 偏高。
- 09-28-03：surface 替代 shape trip，當時 dev Gold 倒退而按當時規則 REJECT；今次 C 擬替代 form。
- 09-28-05：未跑泥地馬海外／父系 fallback，樣本不足；今次用本地賽前跑道歷史。
- 09-28-10：shape/stability 外權及跑馬地 surface forward；今次不調外權、不開 forward。
- 11-27-31：重評 surface/shape，指出 surface-quality 減弱及 baseline 不一致；禁用年份結果沒有用於今次分析。
- 11-27-80：不同跑道情境顯示幅度，非歷史轉換；舊資料 course 曾缺漏，今次未知跑道不猜。

## 版本核對

`source_commit.txt` = `5a8c77ab52d54921db7b2eee02b9e5c5e066b59c`；worktree HEAD = `185e7c45e8ea4e04b99119e3451f4f3d29c407e0`。`git diff` 顯示 engine、Facts 及 Logic 上游均有改動；**不是同一版本**。`draw_style.py:21` 由 ENABLED=True 改為 False（影響 raw 排名）；`features/speed.py:254` 同程零場修正由預設關改為預設開。另有多個檔案差異未逐項評估。form、consistency、distance 主 leaf 檔在兩 commit 間無差異，但不能推論輸入或整條引擎相同。`BASELINE_VERIFIED` 記明舊 Facts 缺截點證明時 formline 中性 60，故 form-line 及整體排序未必代表現場。未做同一輸入逐馬對照，差異幅度未知。

## 程式追蹤（路徑相對 repo）

以下 engine = `.agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts/hkjc_racing_engine/`：

- form：`features/form.py:7` 讀近六名次，`:18` 名次轉分、`:61` 越近越重，沒有按草泥過濾。
- consistency：`_leaves.py:251` 讀近六名次；`:939` 使用近六仗名次及輸距，沒有按跑道過濾；需追實際覆蓋流程確認每次生效路徑。
- speed：`features/speed.py:100` 讀近六段速 FT、`:142` 讀 L400，上游逐仗標準化可考慮場地，但 leaf 自身沒有明顯以今仗表面篩選；不能斷言所有段速成分混草泥。
- class：`_leaves.py:47` 用生涯出賽及季內上名；`.agents/scripts/inject_hkjc_fact_anchors.py:1898` 的季內累計不分表面。
- form-line：`_leaves.py:364`、`_facts.py:280` 使用對手與往績摘要，未見按今仗表面篩選；舊 Facts 可因缺證據中性，不能由 code 推定本次 dev coverage。
- distance：`_leaves.py:151`、`:436` 讀 `_facts.py:575` 同程紀錄；`.agents/scripts/inject_hkjc_fact_anchors.py:1905` 只比距離，不比跑道；`:1909` 同場同程另有場地判斷。`_leaves.py:86` 現有同表面 distance V2 是 shadow。
- 沿途／跑法：`run_style.py:56` 取最近最多六個沿途位置比例，表內不帶表面；`draw_style.py:21` 現行加分已關；其他沿途路徑未完成逐項核對。
- 現有 PIT surface：`_facts.py:108`、`_leaves.py:534`；跑馬地 V3 已用，C 可能重複。

## 初步覆蓋（未估偏差）

來源 `patches/hkjc_surface_switch/coverage.py`／`coverage.json`：逐場讀指定 `results/base.jsonl`，從同包排位表用馬號連 horse ID，再讀 `horses_dev.jsonl.gz`；僅歷史日期嚴格早於當日。以近六仗：全部同表面＝同跑道，另一表面佔至少 2/3＝主要另一表面，其餘混合；少於六仗按實際仗數，若任何所取仗表面不明則 unknown。當日表面採 base `awt` boolean，尚未獨立核對。這是按馬次而非獨立馬匹數；頭三為 base `picks` 頭三，不代表候選真的改分。各方向場數可重疊。

| dev 季 | 全部馬次分母 | 草←主要泥：馬次／頭三馬次／有頭三場數 | 泥←主要草：馬次／頭三馬次／有頭三場數 | 歷史未知馬次 |
|---|---:|---:|---:|---:|
| 2020/21 | 10,197 | 163／25／25 | 627／114／64 | 477 |
| 2021/22 | 10,008 | 197／35／34 | 562／104／65 | 434 |
| 2022/23 | 10,022 | 147／22／20 | 538／101／57 | 451 |
| 2023/24 | 9,809 | 118／32／31 | 571／111／70 | 526 |

這只量可能接觸的 cohort，**不等於實際有多少馬或賽事分數改變，更不是表現或根因證據**。B 影響人群需按同程表面另計。

## 功效及後續（未完成）

執行 `PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 TMPDIR=<worktree> python3 .agents/skills/shared_racing/scripts/power_precheck.py --platform hkjc <base.jsonl> --gap-pp 3 --coverage 0.1 --seeds 3 --null 1 --window dev`：假設 10% 馬次受影響、入位差 3pp，獨立合成訊號 2/3 PASS；斜率 0.1381、平均入位率 0.2497。兩個假設均非實測，三個種子和 null=1 極不穩定，訊號獨立是樂觀上限，不能據此聲稱真功效或挑候選。

**未完成**：softmax 勝率／入位率校準及按賽日 bootstrap、好／差及直路分層、同期市場殘差、各候選真正改分覆蓋與全引擎配對評估，均未計；故未能證實「高估」、定根因、或推薦任何候選直接全量回放。先以現行引擎同一 dev 包重建 base、逐馬核對，再完成上述診斷與候選專屬功效，獲總指揮選擇後才安排 Colab CPU：以 `.agents/scripts/colab_job.py`／`colab_replay.py` 打包經審核的 dev-only 輸入與固定 arm、單臂配對同 baseline、儲存版本與摘要，先 smoke 再按賽日分塊。不可上傳 holdout／生產資料、不可將市場 SP 變為特徵；此次沒有提交或執行 Colab 任務。

## 2026-12-22 第二步：固定候選（實作及回放前登記）

總指揮指定取代上方原構想：A 同時改 form、consistency，另一跑道往績權重固定乘 0.5，按失去的有效仗數向 60 收縮；未知跑道當同跑道。B 同程統計及 distance_score 只計相同跑道類別，無同類紀錄中性。C = A+B；base/A/B/C 均用同一現行引擎及同一 dev 輸入，禁止掃參數或讀 2024-08 之後賽果。此四臂會影響入分；預設關閉。評估按合約尺、同市場差距、逐季、受影響場數及賽日配對 bootstrap，另報 residual.py 重量組別係數。全部效果及判決未量度；不自行 KEEP／REJECT。

### 第二步施工狀態（未完成）

未接入候選，亦未建立四臂回放包或執行效果評估。已新增 `patches/hkjc_surface_switch/pair_check.py`，用於預先確認 dev 回放場次、馬號及名次配對，逐季報 raw 分改變的場數／馬次；並非合約評估器，亦不能證明兩臂使用相同引擎。輸入必須先由 dev-only 打包程序篩好，不能指向含 holdout 的檔案。合成測試見 `test_pair_check.py`。

實作須先解決：歷史逐仗跑道資料與 `last_6_finishes` 及 `recent_6_detail` 對齊、同程聚合的 PIT 跑道分項供應；`_apply_mainline_context` 的逐仗穩定性會覆蓋初始 leaf。舊 1213 runner 對舊 Logic 直接評分，不重建 Facts，且包內 engine 版本不同，不能直接當今次現行版本四臂。`residual.py` 內 `G` 是泥草轉換組別，並非負磅組別；負磅分析另見 `patches/hkjc_weight_residual/analyze.py`。需要釐清本次「重量組別係數」的具體定義及輸出，才可保證交付正確指標。

## 候選 D（2026-12-22 登記；登記時只睇過 residual_dev.txt，未睇過任何候選效果）

A／B／C 未接入引擎，先測較簡單嘅加減項：
- 規則：近 6 仗（≥2 仗）至少 2/3 喺另一種跑道 → raw 減 k 分。D1 兩個方向都減，但「草轉泥＋草地近績差」唔減（診斷冇偏差）；D2 只減泥轉草。
- k 逐季 walk-forward：只用之前季度嘅 Plackett–Luce 係數／斜率 ×10，×0.5 收縮，封頂 0 至 5 分。21/22、22/23、23/24 三季做測試，20/21 只做暖機。
- 主判：三季合併勝出 Δnll／場同頭三 PL Δnll，賽日配對 bootstrap 95% CI；另報 Gold／Good／頭名／頭三 AUC、受影響場同市場差距。
- 限制：分組方法係睇過同一批 dev 先定，所以 dev 改善會偏樂觀；要 holdout 單次確認先可以建議 Kelvin。

## 候選 D 結果同判決（2026-12-22）：NEEDS MORE TESTING，唔入分、唔開 holdout

- 我嘅初步計法：D1 頭三 PL Δnll −0.00284 [−0.00528,−0.00039]、Good +0.32pp [+0.08,+0.61]、Gold −0.04pp（跨零）、勝出 Δnll −0.00121（跨零）。
- Astra 用合約 v5.2 主指標（逐匹入頭三 log-loss、兩臂各自校準）重算：−0.000219 [−0.000440,+0.000012]；修退賽後 −0.000194 [−0.000415,+0.000043]。**主指標 CI 跨零 = 未達標**。
- 已知錯處：退賽（WV／WX）誤當出賽，22 匹次扣分決定會變；同日配對有錯例；缺名次當第 99 名；29 場頭三平頭。最新一季（23/24）改善反轉。最終估計 k 應該係約 1.7，唔係 2.3。
- 高估現象本身（residual_dev.txt）仍要用修正版重算先可以當定論。
- 下一步：只加「少跑呢種跑道」提示標籤（未入分）；等 forward 樣本。詳細：`patches/hkjc_surface_switch/astra_review_r1.md`。

## 修正版殘差（`residual_v2.py`、`residual_v2_dev.txt`；剔退賽、缺名次、頭三平頭；草地分田草／谷草）

之前漏 grep：EXP-20261117-06（轉場組件，12-17 已退回）、EXP-20261117-09（泥地四個方向 REJECT）早已研究過轉場。舊結果「泥→田草全負、泥→谷草全正」，所以唔可以將草地攪埋。

| 組別 | 匹次 | 實際入位 | 同名次預期 | PL 係數（200 次賽日 bootstrap） |
|---|---:|---:|---:|---|
| 泥→沙田草 | 296 | 14.2% | 23.3% | −0.599 [−0.910,−0.278] |
| 泥→谷草 | 297 | 18.9% | 22.9% | −0.217 [−0.537,+0.027] |
| 草→泥（近績好） | 293 | 29.0% | 35.4% | −0.280 [−0.553,−0.020] |
| 草→泥（近績差） | 1,941 | 21.2% | 20.5% | +0.133 [−0.015,+0.294] |

分組係睇過 dev 先細分，屬探索性。入分候選維持 NEEDS MORE TESTING；若重開，只可以預先登記「泥→沙田草」單一方向，用合約主指標判。

## 上線：提示標籤（未入分）

12-17 退回轉場入分時，`tags._surface_move_tags` 見組件關咗就返回空，連未入分嘅「泥地轉沙田草地」提示都一齊冇咗。今次用 `surface_notice.py` 補返，場地定義沿用 `surface_move`。實測 12-20 沙田 R10 致力之城會出標籤。分數、排名不變。

## 候選 E（2026-12-22 登記，未睇任何 E 嘅效果）

- 規則：近 6 次有效出賽（≥2）至少 2/3 喺泥地、今仗沙田草地 → raw 減 k。其他方向唔郁。
- k：同 D 一樣公式（逐季只用之前季度，×0.5 收縮，0–5 封頂；2020/21 = 0），唔掃參數。
- 判：正式比較器 `hkjc_replay_compare_v5.py`（v5.2，dev 窗，null 200），全部護欄照合約。同家族已試 D1、D2、K5 → 主指標 p 要過 Holm（家族 4，最嚴 0.0125 雙邊口徑）先叫 dev PASS；只係名義過 = 弱證據，唔開 holdout。
- 偏差：分組睇過同一批 dev 先收窄；舊實驗 EXP-20261117-09 用獨立定義亦見泥地→田草七季全負，屬部分佐證，唔係獨立確認。

## 候選 E 結果（dev，正式比較器 v5.2）

k = 3.18／3.85／2.99；205 場、233 匹受影響。Δlog-loss −0.00016 [−0.00032,−0.00000]，好過 null 100%，護欄全過，Good +0.24pp [+0.08,+0.44]、Gold −0.04、頭二 PL −0.0016 [−0.0027,−0.0005]、首選贏 0。**名義 PASS，但喺邊緣**；準確 p 值同逐季見 `candidate_e_check.txt`。
按登記嘅 Holm 規則判：p 未細過 0.0125 = 弱證據，唔開 holdout。底稿係舊引擎回放包，上線前要用現行引擎重跑。
