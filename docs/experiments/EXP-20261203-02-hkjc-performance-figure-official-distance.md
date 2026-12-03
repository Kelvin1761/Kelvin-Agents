# EXP-20261203-02：HKJC 表現數字改用官方路程（Astra 審計 #4，預先登記）

- **日期**：2026-12-03（dev 判決之前 commit；Terra 只跑咗粗略回放計受影響數）
- **狀態**：待 dev 判決
- **背景**：`hkjc_racing_engine/performance_figure.py` 用頭馬時間估路程；快場會分錯組或整場漏計（今季 236 場對官方表頭：10/04 R3、10/28 R9 1650 米當 1600 米；09/06 R3 1200 米 66.11 秒整場被剔）。
- **候選**：直接讀同一份免費官方賽果表頭路程；缺失／有歧義先退返舊估算並記 warning。冇改權重、公式、其他輸入。
- **粗略影響（Terra，舊基準、非完整現行模型回放，只作背景）**：dev 42 場 494 匹原本路程錯或被剔；其後 3,315 場／33,534 匹表現數字改變（含共同平移）；估算排名變 107 場／224 匹。
- **把尺**：`docs/model-evaluation-contract.md` m3 KEEP（追市場軌）＋ HKJC 歷史回放尺 v5.2（`hkjc_replay_compare_v5.py`）。baseline = origin/main、候選 = 本分支，同一份 `replay_all` 語料、同一 dev 窗。
  - 排名尺：v5.2 判法 1–5＋護欄（AUC Δ 下界 > −0.0015、Gold／Good 點估計 > −1pp、頭二 PL 唔顯著變差）。
  - 市場尺：`paired.gap_change` 點估計 ≤ 0。
  - 照印：頭二入頭三總匹數差、首選贏差（dev，連 CI）。
- **判決**：dev PASS 而且 gap 唔變大 → Opus 開 holdout 確認一次（獨贏 ΔΔ ≥ 0）→ Kelvin 決定上唔上線。dev 唔過 → REJECT，但因為係數據 bug 修正，記錄要寫明「修正正確但排名無改善」並交 Kelvin 決定（唔准換指標救）。
- 唔准用 holdout 揀或者調。
