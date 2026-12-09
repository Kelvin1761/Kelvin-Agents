# NBA C4 審計量度（2026-12-09）

本次只讀現存資料；冇接觸 holdout、改模型參數或寫生產。重跑：`PYTHONDONTWRITEBYTECODE=1 python3 docs/experiments/patches/nba_c4_audit/measure.py`。樣本係 2026-11-04 至 12-09 現存 Sportsbet／extractor 配對，並非完整 ledger 歷史或所有賽前快照。

## P1-a：Questionable 復出

233 個配對入面只有 15 個有 M3 history；符合「缺陣至少三場、Questionable、在已核實名單」嘅場次 0、可比較腿 0；最近 30 日亦 0。故兩政策嘅 mean／p95／max 絕對機率差全部 **不可計**，唔係 0。測試將符合者由 returning pool 移除，對照現行納入；呢個係敏感度，唔等同知道球員最終有否上陣。歷史輸入覆蓋不足，唔可以推斷全部 ledger 冇受影響。需補齊帶傷停及 M3 history 嘅賽前快照，再按實際上陣分組重算。

## P1-b：收市讓分時間

原 M2 corpus pickle 喺此工作區及其他本機 worktree 搜尋均未找到；生成器 `min_corpus_m2.py` 只保存 spread，冇保存選中報價時間戳或開賽時間。故未能量度冇時間戳／賽後報價嘅行數及比例，亦無法剔除後重擬合；唔可以將缺少欄位當成報價本身冇時間戳。需找回原 corpus 和對應原始 ESPN pickcenter／開賽時間快照，確認報價時間戳語義及資料覆蓋，限 dev 重建並 refit；唔好讀 holdout。

## 建議

兩項均**未有足夠證據判細到可以忽略**。任何 live 政策或係數改動先經 model-regression-gate；本次冇建議改動 live 機率。

## P2 影響限制

cache 修正唔改機率公式或係數，但舊 list 錯誤地把缺失正選標記當作已知；重抓後 `start_known`／後備判斷可改變，因而**個別 live `p_final` 可能改變**。現有 NBA 單元測試唔構成全量 replay 證明；未取得可用封存 golden replay 輸入。總指揮需判斷呢個必要嘅資料修正是否符合「唔改 live 機率」限制，若不符合應暫緩採用此項。
