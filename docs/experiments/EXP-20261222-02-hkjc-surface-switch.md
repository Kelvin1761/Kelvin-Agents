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
