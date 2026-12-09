# D4／D3f 改善空間核查（2026-12-10）

只讀生產資料；冇寫生產 DB、改入分或碰 holdout。以下健康週數使用 ISO 週。數字是當日查閱，會隨資料更新而變。

## 1. TennisMyLife：口徑 bug，另有部分資料被隔離

工作樹 `tennis-wong-choi/data/logs/` 只有 .gitignore；實際排程 log 在 `/Users/imac/wongchoi-scheduler/tennis-wong-choi/data/logs/launchd.stdout.log`，並查看 11-27 至 12-09 daily manifest。12-05 至 12-09 的 manifest 有 `history_lowtier` 成功；12-09 成功處理 11,221 場、22,442 球員行，但 357 個身份衝突被隔離。11-27 至 12-04 manifest 無此 stage 詳情，不能反推成功或失敗。資料庫 TML 最新 match_date 11-30 是賽事內容日期，不是抓取日期；12-09 run 完成 07:45 UTC，12-10 悉尼計落後 1 日。

真 bug：`tml_freshness` 原本把逐條 `identity_conflict_held` warning 當整次失敗，亦會被未完成 manifest 的 null `completed_at` 中斷；已修正並顯示隔離數。未知：357 包含真 ID 撞號及名稱差異，需逐案核對來源與身份，不應自動合併；source 最新內容為何停於 11-30 未驗證上游。

## 2. 網球 aces／surface／id2：混合口徑及資料缺口

健康帳 12-01 至 12-08 每日仍有 `serve.ace_count`（例如 12-08 id1 53.54%、id2 33.07%），並非欄位消失；它源自 `serve_return_profile` 的歷史 ace 數平均，TML 提供 ATP/Challenger，WTA/ITF 缺口不能單憑比例斷言來源故障。舊欄可能因歷史 evidence 結構及逐日市場組成不同而消失，未逐行證實。

原 surface 2–4% 是 profile **實際採用**場地，不是賽事場地填充率；`serve.py` 同場地少於 5 場會回退全場地，未指定場地亦不會採用。新週報按場次球員去重、級別列賽事場地、採用場地及推定回退原因。W49 Challenger 202 球員觀測：重建 24 有賽事場地、16 採用、8 回退；178 場地未知。ITF 702、UTR 200 球員觀測重建場地均未知。這是資料缺口，但不能斷言全部是抽取故障。賽事 metadata 有部分非時間快照，重建結果可能受事後更改影響，不可視作嚴格歷史證據。

id2 是數字 ID 較大者，並非固定某一球員或級別；W49 去重後 id2 hold 有值：Challenger 69/101，ITF 40/351，UTR 2/100，Tour 3/6，unknown 1/2；這些按球員計，與原按報價行計嘅 33% 不可直接相比。下一步查 ITF／UTR 免費來源及 metadata 覆蓋；未知來源本身有否資料。

## 3. NBA M3：適用範圍加可能缺輸入，未能量化

`legs.py` 只有 M3 啟用、球隊 history 可用才算；`minutes_ratio_m3` 依賴 M2，而 `nba_minutes.py` 的 M2 要最少 5 場、基準 15 分鐘、spread 和可用特徵；`p_ms4` 還依賴 season probability。部分空值屬模型不適用；球隊 history、spread 或係數等缺失亦會造成回退。未逐筆分解 67% 各原因，不能判全部正常或全部故障；建議以賽前 ledger 連同當日 package 做缺失原因分桶。

## 4. HKJC：主要為條件口徑，未逐匹確認真缺

W49 騎練 206/252（81.75%），人馬 126/252（50%）。`_leaves.py` 僅 prior 有至少 10 仗才記騎練 adjustment；低於 10 仗、無 prior 或來源缺失都不記。`_facts.py` 人馬只計馬近 6 仗同現任騎師；未在近 6 仗策騎即無此信號，不等於生涯首次合作。無歷史或樣本不足為真無適用數據，但來源漏抓仍可能；未逐匹對原始資料，不可判定所有空值原因。下一步按有無原始表、近期無合作、歷史不足及抓取失敗分桶。

## 5. AU：Time 未死；proven class 為退役監測口徑

`AU_Field_Health.jsonl` 最新記錄 W48 Time 2879 行 100%，W49 3128 行 99.97%；直接讀現時 `AU_Historical_Raw_Race_Results.csv`，W48 2879/2879、W49 3128/3128 非空（簡單非空包含佔位符，與健康帳定義不同）。無證據支持 Time 欄位消失，未執行任何 `--fill-missing` 寫入。`field_health.py` `RETIRED_LEAVES` 將 `proven_class_feature` 由 W46 起排除監測，標註 EXP-20261113-22；帳上最後 W46 297 筆。W48–49 無 health row 是監測口徑，不能據此證明評分輸出消失；未逐份核對同期 Logic。舊週報可能是較舊健康快照，需重跑診斷觀察。

## 變更與驗證

更改 `.agents/skills/shared_wong_choi/gap_report.py` 及其測試；TML 的成功時間與最新內容分開顯示，保留身份隔離數；網球新增按級別診斷。沒有寫回生產週報，總指揮需自行審閱／發布。個別場地回退原因是依現時 resolver 重建推定，並非當時已封存原因。

針對週報 16 項測試及 `./檢查.sh --quick` 通過。完整 `./檢查.sh` 的 Shared Wong Choi 測試組長時間無輸出後手動中斷（當時 1,727 項通過），不能算完整檢查通過；需由總指揮重跑完整檢查。
