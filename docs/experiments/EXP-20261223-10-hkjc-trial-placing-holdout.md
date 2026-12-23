# EXP-20261223-10 HKJC 試閘名次＋時間 R2：holdout 單次確認 — 預先登記

2026-12-23，Kelvin K109／K111。候選 = `frozen_r2.json`（dev 四季擬合一次，之後唔准改）。家族：T1、T2、D1、N1、R、RT、R2、RQ 全部只喺 dev 睇過；holdout 只開 R2 一個。

- 前置：Astra 覆核 ACCEPT（或者 FIX 修完再 ACCEPT）；未過唔開。
- 資料：現行引擎重播 2024-09-01 至 2026-07-31（只喺本機，唔上 Colab），加封存試閘頁同期資料；時間標準繼續只用之前日子。試閘選取窗同 -08 一樣。
- 判決：`hkjc_replay_compare_v5.py --window holdout`，v5.2 全部護欄，開一次。附報市場差距、初出／非初出只描述。
- PASS → 出決定卡交 Kelvin，建議試上線＋forward 撤回監察。REJECT → 唔上，唔改細節重試。
- 記入 `holdout-ledger-hkjc-replay.md`。
