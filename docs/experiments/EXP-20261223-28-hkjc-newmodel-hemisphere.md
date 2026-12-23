# EXP-20261223-28：HKJC 新模型加「南北半球 × 馬齡 × 月份」輸入（K131）—— 預先登記（2026-12-23 23:10，跑之前寫）

- 獨立實驗：O（現行欄位）對 A（只加本組欄位：h_north、h_age（推算）、h_north_young、h_month），種子 0–2、逐季 walk-forward，`tabicl==2.2.1`、n_estimators=2，同正式版一樣。
- 全部欄位只用今仗日期之前嘅紀錄；體重係賽日朝早公佈（早過嗰個時間嘅 run 要用上仗）。設計只睇過 2020/21（EXP-20261223-21）。
- 語料：HKJC dev 2020-09 → 2024-07；O／A 三個種子平均後經現行 `model_blend` 混合，判 2021/22–2023/24。
- 第一關：`hkjc_replay_compare_v5.py --window dev --null 200`，候選 A 對 O，原裝 v5.2 PASS。唔過 = REJECT，唔改欄位再試。
- 第一關過咗都唔上線：要用未見過嘅新季賽事再確認一次，然後問 Kelvin。單邊 p 照記入假設帳，試過幾多項照實報。
- 程式：`patches/hkjc_tabicl_newfactors_20261223/`（make.py、run.py）。
