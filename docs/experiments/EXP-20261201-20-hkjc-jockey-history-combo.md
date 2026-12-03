# EXP-20261201-20 HKJC 人馬歷史及騎練組合：前置檢查，未開 A/B

- 日期：2026-11-30；基準 commit：`528cec196e5288b1ee11392a00f67302ca00eb5c`。
- 狀態：**REJECT**（C1 dev v5.2 PASS 但 holdout 確認唔到；C2 screening 冇訊號）。冇改 live。
- 原任務：C1 近六仗無今場騎師時回退兩季人馬紀錄；C2 3–9 仗騎練組合以固定 k=10 向騎師及練馬師整體先驗收縮；兩者獨立及合併消融，僅 dev，不碰 holdout。
- 先查舊記錄：EXP-20260928-08 是 race-shape 外權，並非此兩個候選；EXP-20261018-03、EXP-20261114-12 做過現有組件消融；EXP-20261027-12 P3 做過另一種騎練收縮，並非這個 3–9 仗候選。EXP-20261015-02 記錄 formguide 曾有未來資料洩漏。
- C1 洩漏：`inject_hkjc_fact_anchors.py` 正常入口對 formguide、profile 分別按賽日過濾；但已存 Logic 的彙總表沒有逐行日期或來源證明，未能確認舊語料全部安全。重建必須逐仗嚴格早於賽日，未知日期剔除，並做追加未來賽果不變性測試。現行 code 在完全沒有近六仗表時已有 legacy fallback。
- C2：`_leaves.py` 的 ≥10 是顯示門檻；`_trainer_combo_adjustment` 對 <40 仗直接返回零。僅補顯示或平滑數值不會改排名，須明確設計 3–9 仗計分及 as-of 騎師／練馬師先驗，防重複計數。兩者 prior 的時間安全尚未逐來源驗證。
- 用戶提供的 fill 0.62→0.45、0.92→0.84 是既有診斷，不是候選前後覆蓋；兩候選實際觸發覆蓋及預期組別差未量，不能將缺口當作功效模型輸入。
- 功效預估：只執行 `python3 .agents/skills/shared_racing/scripts/power_precheck.py --help`，未有可用的候選 coverage、gap；現有歷史 baseline 含 holdout，工具先讀整個輸入，不能直接用。外置碟已掛載、內置碟剩 15 GiB，但本環境無外置碟寫權，不能按要求在指定位置建立 dev 暫存。PASS 率未知，依要求不開候選 A/B。沒有排名 CI、市場差距、候選 fill、golden diff 或聯合消融結果。
- 起步 `./檢查.sh --quick` 完成；HKJC data contract 有既存 stale-baseline 警告，對比不可信，未重新校準。沒有跑完整測試；沒有覆寫 golden。
- 下一步：Claude 在有權限的環境用純 dev、現行引擎同一語料重建來源及量 coverage，先指定有依據的 gap，按 `power_precheck.py --platform hkjc DEV.jsonl --gap-pp G --coverage C --window dev` 分別估算，PASS <50% 不開。合格及洩漏測試完成後再做獨立和合併 A/B，以 HKJC v5.2 及市場尺 m3 報告；最終判斷由 Opus 負責。

（原記為 EXP-20261130-01，同網球精選門檻撞號，12-01 Opus 改為 EXP-20261201-20；以上係 11-30 Terra 前置檢查。）

## 功效預檢結果＋第 5 步判決預先登記（Opus 2026-12-02，喺跑 A/B 之前 commit）
- 語料：dev 2020-09-01…2024-07-31（2019/20 暖身），三臂各 3,323 場／40,036 匹次，場次、馬號、賽果配對一致（Terra r5，`.scratch/*-r5.jsonl`）。兩欄（場地分、晨操）三臂一齊中性，唔構成臂間差異。
- **C1**（hk_history 當季＋上季逐仗人馬 fallback）：校準季 C=1.28%（加／減／零 130／40／10,015），G=+8.75pp [0.01, 18.06]；power_precheck **4/5 PASS → 開 A/B**。
- **C2**（騎練組合 10–39 仗殘差）：C=21.93%，G=−0.04pp [−2.15, 2.19] → 冇訊號，**照規則唔開、REJECT（screening）**。
- **第 5 步判決（凍結）**：只得 C1 一臂（Holm 家族 = 1）。`hkjc_replay_compare_v5.py --window dev` baseline-r5 vs c1-r5，逐季前推；`market_ruler.py --platform hkjc --window dev` 報 gap_to_market 同 `paired.gap_change`。
  - **KEEP（追市場軌）** = v5.2 PASS **而且** `gap_change` 點估計 ≤ 0；**KEEP（贏市場軌）** = 市場尺 B PASS。
  - 否則 REJECT（v5.2 primary 回歸）或 NEEDS MORE TESTING（v5.2 未過但冇回歸）。
  - dev 入圍先由 Opus 按合約開一次 holdout 確認；上唔上線由 Kelvin 決定。唔准改窗／門檻救。

## C1 dev 結果（Opus 2026-12-02 跑，冇用 Codex）
`hkjc_replay_compare_v5.py .scratch/baseline-r5.jsonl .scratch/c1-r5.jsonl --window dev`：2,488 場／264 日。
- Δlog-loss（每匹）−0.00006 [−0.00013, −0.00000]，好過 null 98%；場內 AUC +0.0004 [+0.0001, +0.0007]；Gold +0.08 [0.00, +0.20]；Good +0.08 [−0.12, +0.28]；爭勝馬頭二 PL −0.0002 [−0.0007, +0.0003]；頭二入頭三 +4 匹 [−2, +11]；首選贏 +1。
- **v5.2：PASS**（四項護欄全過）。
- 市場尺（sp，dev 3,042 場）：同市場差距 baseline +0.16812 → 候選 +0.16782，`gap_change` −0.00030 [−0.00082, +0.00020]（點估計 ≤0，CI 跨零）；m3 贏市場軌 FAIL（win CI 下界唔 >0）。
- **按預先登記：KEEP（追市場軌）候選** —— 效果細（只影響 1.3% 馬次）。下一步：holdout（2024-09-01…2026-07-31）一次確認，跑緊；之後交 Kelvin 決定上唔上線。

## C1 holdout 確認（Opus 2026-12-02，只開一次）
- 第一次跑用錯資料根（預設根只有 2026-04 起，26 日；C1 喺嗰批 0 匹觸發，所有差 = 0）—— 唔算數。
- 正確資料根 `hkjc-history/replay_all`：holdout 1,710 場／176 日。Δlog-loss −0.00002 [−0.00008, +0.00005]（好過 null 82%）；AUC −0.0000；Gold −0.06；Good 0.00；頭二入頭三 −2 [−6, +2]。**v5.2：REJECT**（log-loss CI 跨零、未好過 null）。
- 市場尺 holdout：gap_change −0.00037 [−0.00094, +0.00017]（兩個窗點估計都追近少少，但都唔顯著）。
- **判決：C1 REJECT** —— dev 細效果喺新數據確認唔到（只影響約 1.3% 馬次）。HKJC 人馬歷史填充率缺口唔用呢兩個做法補；如果要再試，要搵覆蓋大啲嘅新訊號，重新登記。
