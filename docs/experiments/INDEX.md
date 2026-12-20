# 實驗索引

最新喺上面。一行一個實驗。

| ID | 日期 | 平台 | 假設 | 決定 |
|---|---|---|---|---|
| [EXP-20261218-08](EXP-20261218-08-nba-sgm-edge-legs.md) | 2026-12-18 | NBA | SGM edge 腿 dev 前後半重播 | 探索；固定抽水及無真 SGM 報價，未核實正式對照 |
| [EXP-20261218-07](EXP-20261218-07-nba-sgm-two-leg-banker.md) | 2026-12-18 | NBA | Two-leg SGM dev replay | Exploratory; baseline not verified; ROI unavailable |
| [EXP-20261218-09](EXP-20261218-09-nba-sgm-edge-forward.md) | 2026-12-18 | NBA | SGM edge 揀腿紙上 forward | **未完成、未啟動**：排程、tracker 同獨立覆核待辦 |
| [EXP-20261218-11](EXP-20261218-11-au-exotic-shadow-forward.md) | 2026-12-18 | AU | 組合定額紙上 ROI | **預登記 shadow**：合計 300 注，賽日 bootstrap ROI 下界 > 0；不自動上線 |
| [EXP-20261216-18](EXP-20261216-18-hkjc-scratched-starts-fix.md) | 2026-12-16 | HKJC | 退出不計出賽與撤回監察 | **未完成**：Kelvin 批試上線；影子重建及 tracker 尚未接通，未部署 |
| [EXP-20261216-16](EXP-20261216-16-hkjc-exotic-paper-roi-protocol.md) | 2026-12-16 | HKJC | 組合彩池無價選注紙上 ROI | [結果](EXP-20261216-16-hkjc-exotic-paper-roi-results.md)：研究用途，未證明可落注 EV |
| [EXP-20261216-15](EXP-20261216-15-hkjc-exotic-joint-prob-protocol.md) | 2026-12-16 | HKJC | 組合聯合機率三臂 | **PASS（研究層，Opus 12-16）**：discounted Harville＋IPF 組合機率全期贏普通 Harville（Q log-loss −0.011、單T −0.028、三重彩 −0.032，CI 全 <0）—— 做組合彩池 shadow 嘅機率基礎；未證明投注價值；派彩 parser＋Q／QP 官方賠率探測 |
| [EXP-20261216-12](EXP-20261216-12-hkjc-harville-exponent-protocol.md) | 2026-12-16 | HKJC | Harville 頭三條件指數修正 | **REJECT（Opus 12-16）**：候選比現行校準差 —— 逐匹頭三 log-loss +0.000357 [+0.000035,+0.000690]、ECE 0.0078→0.0104；比普通 Harville 好（−0.0020）但現行校準已經更好。Benter 借鏡 B2；引擎冇改 |
| [EXP-20261216-10](EXP-20261216-10-hkjc-l200c-shadow-forward.md) | 2026-12-16 | HKJC | 上仗末段 200 米 C 臂 shadow forward | **已實作**：2026-12-16 起，1,000 場；前日 walk-forward 校準 |
| [EXP-20261216-09](EXP-20261216-09-tennis-live-max20-shadow.md) | 2026-12-16 | Tennis | 試上線＋撤回監察 | **試上線**：600 注判撤回、2,500 注再判 |
| [EXP-20261216-08](EXP-20261216-08-au-lpos-live-forward-protocol.md) | 2026-12-16 | AU | Lpos 試上線 forward 撤回監察 | **實作未完成**：2,500 場、v3 fixed_rule；未開始收數 |
| [EXP-20261216-06](EXP-20261216-06-au-formline-reentry-power.md) | 2026-12-16 | AU | 賽績線重新入分 | **未開（功效不足）**：理想訊號 PASS 0.2；sb_horse_index 唔係 as-of，備份 CSV 可做 |
| [EXP-20261216-05](EXP-20261216-05-au-combo-zero-place.md) | 2026-12-16 | AU | 合作過零上名配搭 | **未開（功效不足）**：理想訊號 PASS 0.4（gap 2.5pp）；姓名漏配 0.04% 唔係成因 |
| [EXP-20261216-04](EXP-20261216-04-nba-midband-forward-deferred.md) | 2026-12-16 | NBA | 中間機率帶殘差 | **紙上 forward**：Kelvin 12-16 破例批准；30 日及 2,334 腿 |
| [EXP-20261216-03](EXP-20261216-03-au-wet-track-forward.md) | 2026-12-16 | AU | 濕地好手殘差 | forward：每日覆盤組別殘差；4,107 匹首次達標凍結判決 |
| [EXP-20261214-05](EXP-20261214-05-nba-featured-buffer-balanced.md) | 2026-12-14 | NBA | 精選帶方向緩衝及平衡揀注 | **協議草稿，未啟動**：探索結果未證實；shadow 持久化、評估器及 tracker 未接好 |
| [EXP-20261210-01](EXP-20261210-01-au-formline-trial-dedupe.md) | 2026-12-10 | AU | 對手後續排除試閘、重複及異常名次 | **未完成評估**：基線已有修正；補合成案例，dev 重播及市場尺未量度 |
| [EXP-20261201-10](EXP-20261201-10-tennis-betfair-clv.md) | 2026-11-30 | Tennis | 停 EXP-20261116-23（Sportsbet 對 Betfair 紙上測試）；Betfair 價改做精選嘅 CLV／模型對比診斷 | **停測試**（71 場只 1 注，冇樣本）；新診斷只量度、唔准擇參 |
| [EXP-20261129-10](EXP-20261129-10-nba-sgm-c-golive-forward-protocol.md) | 2026-11-29 | NBA | SGM 揀腳改用 C（MS2 聯合機率最高）上線，B2 做 shadow，真報價比 ROI | **協議（上線前 commit）**：C 報價 ≥2.0 先出注、停損由零分開計；60 日＋C 150 注判一次；功效低，主要睇 C 會唔會明顯蝕多過 B2 |
| [EXP-20261127-42](EXP-20261127-42-nba-sgm-ms2-selection-replay.md) | 2026-11-27 | NBA | SGM（B2）揀腳改用 MS2 會唔會好啲（事後回測） | **探索，冇改 code**：只換 edge 冇分別（1 對 2）；揀 MS2 聯合機率最高全中 44.7% 對 32.1%（12 對 2），但組合平啲（2.12 對 2.45），粗略兩個都蝕；冇真 SGM 報價唔判。B2 池單腳 MS2 log-loss −0.0047 [−0.0078,−0.0016] |
| [EXP-20261127-41](EXP-20261127-41-nba-ms2-golive-profit-forward-protocol.md) | 2026-11-27 | NBA | MS2 上線後盈利有冇改善（live MS2 對 shadow 舊 MS，同一張盤） | **協議（上線前 commit）**：p_final 改 MS2、舊 MS 做 `p_legacy` shadow；現有 forward 改讀 `p_legacy` 樣本唔斷；主指標全部 edge≥5pp 大細盤 ROI 差，28 日＋600 注判一次 |
| [EXP-20261127-33](EXP-20261127-33-au-weight-walkforward-results.md) | 2026-11-27 | AU | 排名權重 walk-forward refit（預先登記，v3＋市場尺），新工具 `au_weight_walkforward.py` | **REJECT（primary_regression）**：3,581 場樣本外，Gold +0.14、Good 0.00（時間塊 3/6，要 4）、NDCG +0.24 CI 正；同市場差距 SP／BSP 都收窄 −0.0027 [−0.0043,−0.0011]（追近市場），市場尺 B FAIL；冇改權重，工具保留 |
| [EXP-20261127-32](EXP-20261127-32-au-small-field-draw-protocol.md) | 2026-11-27 | AU | 細場次（5–7 匹）檔位分，同 Z8 一樣公式同 β | **預先登記（未開始）**：等 EXP-20261102-08 判決＋功效預估 ≥50%＋shadow 接好先計數；600 場 v3＋市場尺 |
| [EXP-20261127-40](EXP-20261127-40-nba-s2-forward-verdict.md) | 2026-11-27 | NBA | S2 forward（EXP-20261111-05）判決：MS2（市場＋S2，S 份額 0.35）勝過現行發佈機率 | **PASS（主指標）**：14 日／15,787 腿，Δ log-loss −0.00183 [−0.00313, −0.00065]；Brier −0.00064 [−0.00111, −0.00022]。但 MS2 − MSR +0.00017 跨零 = 改善嚟自重擬合，唔係新上場時間；精選重揀換走約七成注（ROI 差係噪音）。冇改 code，上唔上線交 Kelvin |
| [EXP-20261127-30](EXP-20261127-30-au-reeval-weights-and-draw-ladder.md) | 2026-11-27 | AU | 重評 EXP-20260826-02（pace_perf 權重）、EXP-20260821-02（gain＋權重重 fit）、EXP-20260821-03（檔位階梯×馬匹數），語料 5,102 場 | **REJECT 維持，冇改 live**：調低 pace_perf dev NDCG CI 全負；refit 而家 19–26/400 過 fold 閘、方向穩定（pace_perf↑≈0.19），但 08-05+ walk-forward 2,400 場 Gold +0.25、Good −0.12、OBJ 2/6；gain 機制已退役；檔位階梯已由 draw.py 解決，馬匹數倍數由 6.7× 跌到約 1.8×、細場次內檔 +2.6pp 顯著，交 EXP-20261102-08 forward（793/1,000） |
| [EXP-20261127-31](EXP-20261127-31-hkjc-reeval-surface-shape-course.md) | 2026-11-27 | HKJC | 重評 EXP-20260927-04、EXP-20260928-01、EXP-20260928-03，489 場（09-28 後新賽事 169 場） | **冇候選升級，冇改 live**：rail 連續 shadow 新賽事 Good −3.55 → 建議收；draw 再確認（新賽事 Good +8.28 CI 正）、fit／trip 仍無用、surface_quality OOS 減弱；28-03 dev Gold −0.73 鎖定規則 REJECT；harness baseline 同 live 唔一致（跑馬地 V3）、27-04 有 9 場重複 |
| [EXP-20261125-11](EXP-20261125-11-au-h1-trial-prep-forward.md) | 2026-11-25 | AU | H1：試閘＋備戰分喺 ability 份量太細（EXP-06 in-sample 殘差 +5.05／+4.56pp） | **預先登記 forward（shadow，唔郁排名）**：候選 = ability + 0.794·z(試閘) + 1.345·z(備戰)（β 一次 fit，frozen.json sha256 b497ca53…）；賽前快照、2026-11-26 起、30 賽日＋1,000 場判一次；m3 追市場軌（log-loss v2 PASS＋gap_change ≤ 0） |
| [EXP-20261125-06](EXP-20261125-06-market-right-model-wrong.md) | 2026-11-25 | AU／HKJC | 「市場揀中、模型揀唔中」有冇訊號睇到（分歧組別、早更 vs SP、殘差） | **診斷，唔郁模型**：AU 每場 0.31 次（反向 0.17）；分歧時結果貼市場機率（D 實際 56.4%／市場 57.5%／模型 30.9%）。模型→SP 距離：~10% 現有輸入用得唔好（試閘、備戰、騎練、休後；市場已定價）、~69% 市場朝早有而我哋冇（集中喺冇證據馬）、~22% late money；輸入對早更價零額外。H1 試閘／備戰功效 3/3、H2 騎練 2/3、H4 新資料 1/3 |
| [EXP-20261125-09](EXP-20261125-09-goals-and-keep-m3.md) | 2026-11-25 | AU／HKJC | 判決規則：分階段目標（追市場→贏市場→盈利）＋KEEP m3 雙軌＋同市場差距指標 | **規則改動（Kelvin 決定）**：取代 m2；起點差距 AU 對 SP +0.240、朝早 +0.203、HKJC dev +0.173（11-25 修正窗口 bug 後；原報 +0.178）（每場頭馬 nll） |
| [EXP-20261125-07](EXP-20261125-07-calibrated-probability-shadow.md) | 2026-11-25 | AU／HKJC／NBA／Tennis | 校準模型機率（入頭三 σ(a+α·Δraw+γ·logit(3/N))、獨贏 softmax）同校準板 | **Shadow 工具上線（JSON，未上 dashboard）**：AU／HKJC 現行模型未夠 20 日 = insufficient；板：AU 入頭三 ll 0.557 vs 市場 0.509、0.4–0.8 段高估 2–5pp；Tennis 精選預 64% 中 39% |
| [EXP-20261125-08](EXP-20261125-08-au-residual-table-autorollback.md) | 2026-11-25 | AU | 練馬師剩餘表現表每晚重建：版本化＋shadow（只比改寫咗舊歷史嘅版本）＋自動回退 | **上線（管線，唔郁分數）**：指針＋sha256，冇指針照讀 live；7 賽日窗口×3，CI 下界 >0 或連續 3 個點估計 >0 = 回退並鎖定；今日真改寫 Δ −0.00005 CI 跨零唔回退；調轉表 10/10 點估計 >0；golden 120/120 |
| [EXP-20261125-04](EXP-20261125-04-keep-requires-market-ruler.md) | 2026-11-25 | AU／HKJC | 判決規則：KEEP 改為要過市場尺（m2） | **規則改動（Kelvin 決定）**：市場尺 B PASS（AU SP＋BSP；HKJC dev 窗、holdout 確認）＋排名唔顯著變差；例外：正確性／管線／顯示、Kelvin「分析用途上線」。HKJC dev 基準 −0.00018 [−0.00044,+0.00007] |
| [EXP-20261125-05](EXP-20261125-05-au-model-vs-early-price.md) | 2026-11-25 | AU | 模型對落注嗰刻嘅價（早更／前一晚 Sportsbet）有冇額外資訊 | **冇**：早更 −0.00018 [−0.00110,+0.00079]（3,344 場）、前一晚 −0.00011 [−0.00106,+0.00085]；SP／BSP 一樣係零 → 早落注都救唔到。新工具 `--price early` |
| [EXP-20261125-03](EXP-20261125-03-nba-archive-keeps-evidence.md) | 2026-11-25 | NBA | research-review NBA 10-21 起日日 failed 嘅原因 | **修正（管線）**：賽後歸檔 `shutil.move` 成個資料夾，證據絕對路徑全斷（5,651 檔）；改為快照抄去歸檔、原位留低，證據殼唔當 live；sha256 逐檔還原；NBA cursor 四項重驗 OK、dashboard tracking 逐字不變 |
| [EXP-20261125-02](EXP-20261125-02-power-precheck.md) | 2026-11-25 | AU／HKJC | 實驗前功效預估：理想訊號（組別差 G、覆蓋 C、同模型無關）真把尺量唔量到 | **工具＋合約 §6 規則**：PASS 率 <50% 唔開。驗證：1.4pp×9%（EXP-20261122-32 嗰類）1/3、3pp×15% 2/3、5pp×30% 3/3 |
| [EXP-20261125-01](EXP-20261125-01-hkjc-market-ruler.md) | 2026-11-25 | HKJC | 市場尺接駁 HKJC（今仗最終獨贏賠率只做基準） | **工具上線**：5,873/6,047 場配齊（熱門頭馬 30.4%、overround 1.225）；現行 live 獨贏 Δll −0.00029 [−0.00066,+0.00005] → 冇市場以外資訊 |
| [EXP-20261124-92](EXP-20261124-92-market-ruler-bsp.md) | 2026-11-25 | AU | 市場尺接駁 Betfair BSP（`--price bsp`；記錄器＋公開 CSV） | **工具上線**：配對 99.6% 匹、4,243/4,260 場齊；記錄器同 CSV 重疊 7,889 匹完全一樣；BSP 比 SP sharp（nll −0.018/場）；現行 live 喺 BSP 獨贏 Δll −0.00037 [−0.00133,+0.00058] → 冇市場以外資訊；F1 配對 FAIL |
| [EXP-20261124-91](EXP-20261124-91-betfair-logger-bsp-null.md) | 2026-11-24 | AU | Betfair 記錄器 BSP 11-06 起全部 null 嘅原因同修正 | **修正（數據管線）**：只要求 SP_TRADED 嘅話 Betfair 唔回 `sp`；改用 SP_AVAILABLE，真 API 沙盒 133/133 有 BSP；null 舊行自動重新結算，冇 BSP 就推 Telegram；假 rpc 改成同真 API 一樣 |
| [EXP-20261124-90](EXP-20261124-90-market-ruler.md) | 2026-11-24 | AU（跨平台工具） | 標準「市場尺」：模型喺收市 SP 以外有冇額外資訊（條件 logit walk-forward，賽日 bootstrap） | **工具上線（唔郁模型）**：現行 live 獨贏 Δll −0.00043 [−0.00159,+0.00078] → 冇市場以外資訊（同 -60 BSP 一致）；正對照 +0.1 SD PASS、洗牌 FAIL；F1／SPG 排名尺 KEEP 但市場尺 FAIL＝分析改善唔係投注改善。合約加「市場尺 m1」：AU 候選必報、真錢落注規則必過；KEEP 規則唔變。順手發現 Betfair 記錄器 bsp 18 日全 null |
| [EXP-20261124-80](EXP-20261124-80-tennis-momentum-confirm-and-forward.md) | 2026-11-24 | Tennis | F4 動量（前 7 日場數）喺未用過嘅 2024 fit／2025 確認；精選前向第二次覆核 | **CONFIRMED 但唔用**：ΔLL +0.00041 [+0.00003,+0.00078]，按賽事分群 CI 跨零（Sol），5.8% 抽水預期 −3%，ITF 計唔到 → 冇改動。精選 164 注 −22.4% [−37.4,−7.4]（同場盲買 −10%）、cap3 −31.6%、no_game_hcp −47%；照跑到 250 注先判 |
| [EXP-20261122-21](EXP-20261122-21-hkjc-distance-up-proven-results.md) | 2026-11-22 | HKJC | 大幅增程扣分應唔應該豁免今仗路程上過名嘅馬（E1）、未跑過嘅加扣（E2） | **REJECT ×2（dev）**：E1 β 一直正但 Δlog-loss +0.00005、好過 null 10%；E2 −0.00003 CI 跨零。維持現行 D1，holdout 冇開 |
| [EXP-20261121-41](EXP-20261121-41-hkjc-trainer-and-assistant-trackwork.md) | 2026-11-21 | HKJC | 練馬師／副練馬師親自晨操（近21日、上仗至今）有冇上名訊號 | **冇訊號，唔入分**：練馬師親操 51 次 +2.7pp [−8.3, +14.9]；副練馬師 416 次 −0.0pp [−3.7, +3.7]。練馬師親操只做「留意」標籤，副練馬師唔加；順手修晨操練馬師欄「詳情」（1,921 匹，騎手角色 0 改變） |
| [EXP-20261121-60](EXP-20261121-60-nba-depth-chart-starters.md) | 2026-11-21 | NBA | ESPN depth chart 喺 21:00／朝早估當日正選，補上場時間模型 | **REJECT（只量度）**：上一場正選 85.2%；depth chart 82–83%（唔剔傷兵）；最好組合 86.0%，只多 0.8pp，估計時間 MAE 只改善約 0.02 分鐘。當日正選要等開波前 30 分鐘官方公佈 |
| [EXP-20261120-60](EXP-20261120-60-nba-featured-v2-shadow-protocol.md) | 2026-11-20 | NBA | 大細盤精選 v2 紙上：修正模型低估「大」（logit 加 δ）、剔 ≤1.5 線、門檻 3pp | **FORWARD 預先登記（紙上）**：模型 P(大) 45.2% 對實際 48.9%、去水 48.7% —— v1 永遠揀細係模型偏差；修正後仍輸去水價 log-loss。11-21 起 250 注中期、600 注終判；dashboard 精選 tab 有 v1／v2 同期對照。EXP-20261111-01 P 同日結案（冇判決） |
| [EXP-20261120-50](EXP-20261120-50-tennis-forward-review.md) | 2026-11-20 | Tennis | 上線兩星期覆核：精選、cap3 shadow、Sportsbet 對 Betfair | **唯讀覆核，冇改動**。精選 129 注 −11.9% [−28.6,+5.3]；讓局 −37.9% [−68.9,−6.6] 同上線前同方向；21:00 +21% vs 09:00 −33% 但 CLV 兩邊都係零（運氣）；賠率 ≥3 0/12（cap3 shadow 測緊）。Betfair 測試 3 晚 5 場 0 注：決定窗只得 21:00，Tour／Challenger 價第二朝先有；改任何輪亦只有 1/67 場 Sportsbet 高過 Betfair。prop_price_log 11-05 起停寫；ATP 排名 11-17 起被拒 |
| [EXP-20261120-51](EXP-20261120-51-tennis-featured-no-game-hcp-shadow.md) | 2026-11-20 | Tennis | 精選剔走全場讓局會唔會好啲（上線前 349 注 −15.8%、前向 29 注 −37.9%，同方向） | **shadow arm 預先登記（Kelvin 決定）**。規則同精選一樣，只係 `player_game_handicap` 唔做候選；同時同價寫入 `featured_shadow_picks`；250／600 注判、夠數 Telegram。紙上，唔發、唔改真精選 |
| [EXP-20261119-03](EXP-20261119-03-hkjc-vet-history-results.md) | 2026-11-20 | HKJC | 歷史傷患紀錄（HKJC 馬匹傷患頁，現役 999 匹）入分：嚴重傷患／任何醫療／傷後第一仗（[協議](EXP-20261119-03-hkjc-vet-history-protocol.md)） | **REJECT ×3**：β 正（存活偏差），覆蓋 94% 嘅 2026/27 殘差 ≈0；holdout／terminal Δlog-loss 全部 ≥0；建議 B1 維持 off |
| [EXP-20261119-11](EXP-20261119-11-hkjc-draw-double-and-blocked-wording.md) | 2026-11-19 | HKJC | 檔位計兩次直接量度（walk-forward 檔位×跑法）＋塞車擴闊字眼純診斷 | **兩樣都唔使改**：係數比 維度 1.03／0.99、檔位×跑法 1.17／0.81（CI 包 1）；新增字眼「難以望空／受困」下仗 holdout −4.3pp，唔係藉口 |
| [EXP-20261119-09](EXP-20261119-09-hkjc-night-hot-hand.md) | 2026-11-19 | HKJC | 當晚騎師／練馬師手風（舊季，唔掂 forward） | **REJECT（診斷）**：holdout 全部貼近 0（已贏 ≥1 +0.1、≥2 −0.8、冷手 −0.2）；對照組都 +0.4；唔調整 |
| [EXP-20261119-08](EXP-20261119-08-hkjc-1118-race-review.md) | 2026-11-19 | HKJC | 11-18 跑馬地逐場覆盤＋逐維度按貢獻五等分校準 | **冇新候選**：holdout 七維全部平坦；檔位與走位兩段輕微負（−0.9／−0.8，跨零，同已知「形勢偏高」一致）；其餘失手屬市場同錯／可寬恕事故 |
| [EXP-20261119-07](EXP-20261119-07-hkjc-fast-closer-poor-finish.md) | 2026-11-19 | HKJC | 末段快（L400 嗰場前三）但名次差嘅馬被低估（耀寶型） | **REJECT（診斷）**：上仗 dev +1.4／holdout −1.1；耀寶型 +2.9／−0.1；冇一組兩段同方向顯著，段速維度已捉到 |
| [EXP-20261119-12](EXP-20261119-12-hkjc-trackwork-since-last-race.md) | 2026-11-20 | HKJC | 晨操「上仗至今」窗 vs 近 21 日（快操、試閘、放鬆佔比、騎師親操、課數） | **REJECT（篩選）**：上仗至今全部弱過 21 日；21 日課數 t 3.32 但確認窗唔單調；晨操顯示用 21 日類型 |
| [EXP-20261119-10](EXP-20261119-10-hkjc-scenario-magnitude.md) | 2026-11-19 | HKJC | 排名表手動情境（利跑法／利欄 ±10pp）幅度合唔合理 | **診斷**：真強偏差日慣性放頭只多 +1.8／≈0pp、守中 +1.0／+2.7、內檔 +2.7／+3.2 → 情境大 3–5 倍；已改：跑法 ±2、檔位 ±3pp、即場上限 ±2pp（純顯示） |
| [EXP-20261119-06](EXP-20261119-06-hkjc-excuse-streak.md) | 2026-11-19 | HKJC | 連續兩仗有藉口（塞車／走外疊／騎法被質疑）入分（X1＋都未入位、X2） | **X1 實驗性上線（Kelvin）／NEEDS MORE TESTING**：殘差 +3.8／+4.2pp 逐季全正；dev／holdout Δlog-loss −0.00007／−0.00020 名義 PASS，但 Holm holdout p 0.0155 > 0.0125；排名輕微負。X2 holdout REJECT；擴闊受阻字眼 X1w dev REJECT。淨係塞車冇訊號（耀寶型）|
| [EXP-20261119-05](EXP-20261119-05-hkjc-thin-evidence-confidence-shrink.md) | 2026-11-19 | HKJC | 本地、≤2 仗、休 >180 日嘅馬收窄信心（raw 向場均，λ 0.5／walk-forward） | **REJECT（dev，冇功效）**：歷史排頭 2 入位 29% vs 估 55%（14 匹），逐季 λ 0.14–0.50 方向一致，但每季 ~20 匹次，Δlog-loss CI 跨零；建議顯示「證據薄」標籤或由 Kelvin 決定實驗性上線 |
| [EXP-20261119-04](EXP-20261119-04-hkjc-trainer-layoff-record.md) | 2026-11-19 | HKJC | 練馬師長休（≥90 日）後殘差，賽前已知（只用之前季）收縮入分（k 50／150） | **REJECT（dev）**：Δlog-loss +0.00003／+0.00004、好過 null 只 25–28%；β 早兩季負、2023 後先轉正 → 全期揀嘅 −6.9pp 格唔延續，維持標籤 |
| [EXP-20261119-02](EXP-20261119-02-hkjc-thin-evidence-first-hv.md) | 2026-11-19 | HKJC | 通情達理型薄證據疊加；經驗淺（≤3 仗）初次谷草被高估，加指標扣分（F1）或唔畀田草轉谷草加分（F2） | **REJECT（dev）**：β 每季都負，殘差 −1.5／−3.4pp，但 F1 Δlog-loss −0.00002 CI 跨零、F2 −0.00003 跨零；涉及馬太少。通情達理就算上線都仍然排第 2；真缺口係傷患／晨操復出資訊（回放冇數據源） |
| [EXP-20261113-30](EXP-20261113-30-hkjc-long-history-results.md) | 2026-11-13 | HKJC | 狀態／輸距穩定性延長至十二仗、同程調整改同場同程；四 arm＋對稱 walk-forward refit | **未證實改善，live 不改**：290場；單獨延長窗 Good各−0.34pp；合併 Gold／Good打和、微弱排序訊號 family Holm p=0.384；同場同程 Good−1.03pp，泥地僅7場 |
| [EXP-20261113-50](EXP-20261113-50-tennis-challenger-surface.md) | 2026-11-13 | Tennis | 「數據完整度 65」點解永遠一樣；Challenger 補返場地（維基 ATP Challenger 賽程，94% 覆蓋、295/295 同 TML 一致）會唔會令勝負模型更準 | **REJECT（唔駁入定價）**。分數警告扣分上限 35 → 冇錯誤一律 65＝門檻；分數同門檻冇改（精選預先登記）。補場地後 449 場 ΔLL +0.0182 [−0.0002,+0.0375]，硬地／紅土／前後半全部變差；Challenger 分場地 Elo 唔準。只上線 dashboard 文字：剷 65 分句，改講「場地未知」。場地來源 code 留分支 d48ae706 |
| [EXP-20261113-24](EXP-20261113-24-au-l600-weight-conversion-results.md) | 2026-11-13 | AU | HKJC L400 負磅換算搬去 AU：L600 環境分逐仗按今仗－該仗負磅換算（係數用判決窗前 84,677 仗量） | **REJECT ×2，效果近乎零**：AU 每 kg 只多輸 0.004 秒（長途 0.026），HKJC 約 0.035；Gold／Good 只差 1 場 |
| [EXP-20261113-23](EXP-20261113-23-au-new-components-results.md) | 2026-11-13 | AU | 新計分組件：騎練 point-in-time 情境率（近期／地況／路程／休後）、試閘覆蓋擴闊、長途段速、短直路前置加分 | **十個 arm 全部 REJECT**：情境率覆蓋 ~90% 但冇好過 LY 整體率；試閘擴闊覆蓋反而蝕；長途段速同短直路前置打和 |
| [EXP-20261113-22](EXP-20261113-22-au-trial-wet-improve-and-loo-results.md) | 2026-11-13 | AU | 試閘只計今次備戰期、場地×濕地重疊減半、其餘每個入分組件逐個剷走 | **改善 arm 全 REJECT**（只計今次令試閘覆蓋跌到 95–97% 中性）；消融：每個組件都蝕，**只有高班實績證明剷咗唔蝕**（Gold +0.13、Good +0.05，CI 跨零）→ **用戶決定剷走**（`PROVEN_CLASS_LIVE=False`，真引擎重評驗證一致）；dashboard overlay 歸組顯示 |
| [EXP-20261113-21](EXP-20261113-21-au-noise-and-double-count-results.md) | 2026-11-13 | AU | 標籤審計嘅噪音嫌疑訊號（試閘 L600、試閘備戰、級數分、場地維度）同場地×濕地重複計分係咪可以剷 | **六個 arm 全部 REJECT，全部保留**（窄而唔係嘈：剷試閘短賠首選 Gold CI 全負；剷濕地 overlay Good +0.70 但 Gold −0.48 CI 全負）；重複計分改為「按維度合計」顯示；同改：近績穩定性改名、賽績線延續行 parser 修正（每場只讀到頭一個對手） |
| [EXP-20261113-07](EXP-20261113-07-hkjc-front-section-no-weight.md) | 2026-11-13 | HKJC | 前段組件唔換算負磅（雙向／單邊，b 0.25／0.5） | **REJECT**：有／冇負磅相關 0.990，結果幾乎一樣；holdout Gold 0–21 百分位；前段同檔位走位維度完全正交（ρ 0.00）—— 模型真係冇睇前段，但放入排名唔改善 Gold／Good |
| [EXP-20261113-06](EXP-20261113-06-hkjc-front-section-oneside-pace.md) | 2026-11-13 | HKJC | 前段組件 Gold 跌嘅原因＋單邊（慢前段唔扣）／單邊＋步速（快馬多就減）修正 | **REJECT**：換出頭四嘅馬入位率 33% > 換入 25%；單邊令 Good 唔跌但 holdout Gold 喺 null 0–7 百分位；V2 dev 正 holdout 失效 |
| [EXP-20261113-05](EXP-20261113-05-hkjc-weights-insample-check.md) | 2026-11-13 | HKJC | 外層權重係咪喺同一批場次揀出嚟（Gold 遇擾動就跌） | **唔係樣本內**：權重 2026-07-10 定，之後嘅 C 段擾動 Gold 跌得更多（−1.38 vs −0.83）；隨機錨點附近擾動 Gold 只 −0.18 → 現行權重係真 Gold 尖峰；capture@5／頭二隨機擾動都 +0.3 |
| [EXP-20261113-04](EXP-20261113-04-hkjc-front-section-component.md) | 2026-11-13 | HKJC | 前段（L400 之前各段）對馬會標準做段速維度獨立組件，加喺 speed_score 上（b 0.25／0.5，唔減其他） | **REJECT（兩個）**：Gold −2.06／−1.54、Good −1.54／−1.03；b=0.5 recall@5 +0.87 CI 全正，但 Gold 同隨機擾動 null 分唔開 |
| [EXP-20261113-03](EXP-20261113-03-hkjc-figure-and-standard-into-sectional.md) | 2026-11-13 | HKJC | 表現數字／全程對馬會標準 混合入 speed_score（a 0.33／0.5，段速權重唔郁） | **REJECT（四個）**：Gold −1.54 至 −2.06 CI 全負；capture@5、頭二選有中輕微升 —— 同權重遷移一樣嘅形狀 |
| [EXP-20261113-02](EXP-20261113-02-hkjc-per-section-vs-standard-screen.md) | 2026-11-13 | HKJC | 逐段段速對馬會標準（第一段、前段、L800、L400、後勁、全程）有冇模型之上增量 | **診斷**：L400／L800／後勁模型已食晒（ρ 0.5+、係數跨零）；前段同全程對標準有增量（Holm 0.007–0.009）；表現數字最強 |
| [EXP-20261113-01](EXP-20261113-01-hkjc-results-db-signal-screen.md) | 2026-11-13 | HKJC | 賽果庫六個訊號：步速×跑法、體重變化、降班、騎師／練馬師手風、上仗受阻 | **REJECT 全部**：F1／F1b／F5 係數過 Holm 但 Gold／Good 冇一個 CI 全正，幅度 < 0.4pp；其餘冇訊號 |
| [EXP-20261112-26](EXP-20261112-26-hkjc-weight-transfer-keep-class-sectional.md) | 2026-11-13 | HKJC | 權重遷移保留評分與經驗（K）／再保留段速（S） | **REJECT（四個）**：S100 Gold −3.08、Good −4.63 CI 全負；S50 Gold −1.80；K 版 recall@5 升但 Gold／Good 跌 |
| [EXP-20261112-25](EXP-20261112-25-hkjc-weight-transfer-from-results-db.md) | 2026-11-12 | HKJC | 用賽果庫 5,528 場（同引擎語料唔重疊）估各維度份量，搬落真引擎外層權重 | **REJECT（T100、T50）**：狀態 8.8%→26%、檔位 27%→16%、評分與經驗→0；T100 頭二選有中 +3.60 CI 全正但 Good −3.86 CI 全負；T50 recall@5／頭三平均名次 CI 支持但 Gold −2.31。廣義排序改善、全中（Gold／Good）跌 |
| [EXP-20261112-24](EXP-20261112-24-hkjc-label-renames-and-component-audit.md) | 2026-11-12 | HKJC | 留低但名不副實嘅標籤改名；33 個組件訊號審計 | **KEEP（純顯示）**：穩定性分→上名／大敗紀錄分、風險分→健康分、引擎型態→分段形態等 13 項；審計：狀態類用少咗、檔位類用多咗，但單一組件 A/B 全部唔過 |
| [EXP-20261112-23](EXP-20261112-23-hkjc-st-trip-consumption.md) | 2026-11-12 | HKJC | 沙田近仗消耗分（AUC 0.468）剷走／調轉 | **REJECT（兩個）**：剷走 Gold −1.03；調轉 Good −2.06 CI 全負 |
| [EXP-20261112-21](EXP-20261112-21-hkjc-hv-draw-weight.md) | 2026-11-12 | HKJC | 跑馬地檔位份量 ×0.5／×0 | **REJECT**：×0.5 Good −0.51；×0 Good −3.08 CI 全負 |
| [EXP-20261112-20](EXP-20261112-20-hkjc-l400-trend-removal.md) | 2026-11-12 | HKJC | 剷走 L400 趨勢 | **REJECT**：Gold −1.54；留低改名 |
| [EXP-20261112-19](EXP-20261112-19-hkjc-route-fit-move.md) | 2026-11-12 | HKJC | 路程配合剷走／搬去同程表現 | **兩個都 REJECT（Good −0.26 = 1 場）→ Kelvin 揀搬去同程表現上線** |
| [EXP-20261112-22](EXP-20261112-22-hkjc-wellin-figure-concept.md) | 2026-11-12 | HKJC | 用表現數字做能力，well-in（能力高過負磅反映）跑贏預期 | **REJECT（well-in 旗冇剩餘）**：5,757 場讓磅賽；有表現數字之後負磅係數每磅 −0.011 [−0.015,−0.007]（7 季全負，大小 = 物理拖慢）；well-in 旗喺表現數字之上 Good −0.04；cohort +1.56pp 但轉化唔到 |
| [EXP-20261112-18](EXP-20261112-18-hkjc-body-weight-micro-label.md) | 2026-11-12 | HKJC | 體重「微增／微減 +1」實際畀咗波幅 > 5 磅嘅馬：改畀穩定／剷走 | **KEEP 剷走（§7，零差）**：兩個 arm 指標全部 0.00；冇訊號 |
| [EXP-20261112-17](EXP-20261112-17-hkjc-formline-higher-class-label.md) | 2026-11-12 | HKJC | 賽績線「對手更高班再贏」同今仗比：改同原場比／剷走 | **REJECT（兩個）→ 留現行＋改名**：同原場比 Good −1.29；剷走 Good −2.06 CI 全負；真正更高班贏家訊號係負（−3.82pp） |
| [EXP-20261112-16](EXP-20261112-16-hkjc-engine-type-label.md) | 2026-11-12 | HKJC | 引擎型態由路程決定：改對標準分段分類／剷走 | **REJECT（兩個）→ 留現行＋改名**：對標準 Gold −1.29；剷走 Good −1.54；新舊標籤都冇訊號 |
| [EXP-20261112-15](EXP-20261112-15-hkjc-true-pace-correction-concept.md) | 2026-11-12 | HKJC | 真步速修正（全場領放馬分段量步速、對標準、扣當日場地快慢、換算負磅）贏輸頭馬秒數 | **REJECT**：5,161 場 AUC 對標準 0.636 → 步速修正 0.643 → 當日快慢 0.659，追返輸頭馬 0.660 但冇贏；負磅換算反而跌；k = 0.633 |
| [EXP-20261112-14](EXP-20261112-14-hkjc-race-class-parse-fix.md) | 2026-11-12 | HKJC | 今仗班次解析：Facts 中文數字班次、排位表空白班次行 | **KEEP（§7，排名 0 差）**：所有非第四班讓磅賽 Facts／Logic 一律寫成 C4（78／450）；新馬賽排位表班次捉咗下一行標題 |
| [EXP-20261112-13](EXP-20261112-13-hkjc-l400-weight-live-and-std-pace-display.md) | 2026-11-12 | HKJC | 上線 L400 按今仗負磅換算（§7）；「步速修正」改名「輸頭馬差距」；對馬會標準只顯示 | **KEEP（§7，Kelvin 決定，未證實改善）**：production 449 場 picks 同 EXP-05 arm 449/449 一樣；forward `l400_weight_post_live`（60 場退回判）、`std_pace_shadow`（150 場入分判）；發現 EXP-09 表 18% 場次用錯班次標準，shadow 門檻喺 live 數值重計 |
| [EXP-20261112-12](EXP-20261112-12-hkjc-fig-added-engine.md) | 2026-11-12 | HKJC | 真引擎保留輸頭馬等級，另加表現數字＋負磅換算等級（半分） | **REJECT**：389 場 Gold −0.51、Good −1.03 [−2.04,−0.25]；holdout Gold 0／Good −0.54；隨機加項對照百分位 Gold 87%／Good 69%／NDCG 33%。EXP-11 簡化模型嘅改善喺真引擎冇重現（引擎已有重疊 leaf） |
| [EXP-20261112-11](EXP-20261112-11-hkjc-figure-concept-walkforward.md) | 2026-11-12 | HKJC | 概念測試：賽果庫 2019 起 5,206 場逐季 walk-forward，簡化模型入面輸頭馬秒數換做表現數字＋負磅換算 | **概念唔成立（按規則）**：B − A Gold +0.12／Good +0.25（CI 跨零，5/7 季）；leaf AUC 0.6688 vs 0.6603，6/7 季贏；β(2019/20)=0.0094；兩樣都放 capture@5 +0.39 [+0.02,+0.74]、NDCG +0.003、Good 7/7 季 ≥0 —— 非主 arm，留做候選 |
| [EXP-20261112-10](EXP-20261112-10-hkjc-pace-leaf-blend-and-null.md) | 2026-11-12 | HKJC | 步速修正等級用 P3（輸頭馬）同 P0–P2／表現數字加權混合；負磅擺喺輸頭馬上；跌 Gold 係咪任何改動都會 | **混合 REJECT（dev 冇合格）**；leaf 層：P3 0.648 > P0 0.630 > P2 0.612（對標準唔知當日場地快慢），表現數字 W 0.669（兩半都贏、包含 P3）；負磅喺輸頭馬上冇用；null：同幅度隨機改動 Gold −1.7pp，W 嘅 Good 贏晒 200 次但 Gold 同隨機一樣 → 建議 forward |
| [EXP-20261112-09](EXP-20261112-09-hkjc-std-sectional-pace-weight.md) | 2026-11-12 | HKJC | 步速修正偏差改為逐段對馬會標準＋近 6 仗＋負磅換算（取代或加入現行等級） | **REJECT（5 個 arm）**：取代 P0／P1／P2 Gold −1.54／−1.03／−0.77（每步好啲但都差過現行）；加入版 Gold 0、Good −0.26～−0.51 跨零。現行項其實係「輸頭馬幾多秒」，但預測力好過所有時間替代品；ρ=0.382 |
| [EXP-20261112-08](EXP-20261112-08-hkjc-fig-level-input.md) | 2026-11-12 | HKJC | 「步速修正等級」輸入換做近 6 仗 PIT 表現數字（U 唔換算／W 按負磅換算） | **REJECT**：U Gold −1.29／Good −0.26；W Gold −1.54／Good +0.77；W 嘅 Good 好過 U ~1pp，但取代現行輸入 Gold 跌 |
| [EXP-20261112-07](EXP-20261112-07-hkjc-margin-field-weight-converted.md) | 2026-11-12 | HKJC | 現有 `finish_time_adj` 逐仗按負磅換算 | **REJECT**：Gold −0.77／Good −0.77（＋L400：−1.29／−0.51）；發現 `finish_time_adj` = 輸頭馬幾多秒（V5.1 減頭馬偏差），相對數按絕對負磅換算會雙重罰降班馬 |
| [EXP-20261112-06](EXP-20261112-06-hkjc-weight-effect-panel.md) | 2026-11-12 | HKJC | 負磅對完成時間有直接影響；近 6 仗表現按當時負磅換算到今仗預測力更好；換算後表現數字加落總分排名改善 | **MEASUREMENT 成立／overlay REJECT**：70,628 匹次，每磅 0.01123 s/km [0.0104,0.0121]（10 磅 ≈ 1 馬位／1400m）；「加磅＝近況好」唔成立（控制評分係數不變）；負磅抵銷 ~70% 評分優勢；PIT AUC 0.6647→0.6728（換算），反推每磅 0.0133 吻合；但冇時間數字時負磅項係零；overlay holdout Gold −2.69 CI 全負 |
| [EXP-20261112-05](EXP-20261112-05-hkjc-l400-weight-adjusted-by-distance.md) | 2026-11-12 | HKJC | 上仗 L400 按負磅差調整，C 跟路程（0.007／0.016／0.021 秒／磅，EXP-04 實測） | **REJECT / ranking_evidence_too_weak（交 Kelvin 決定 §7）**：389 場、73 場郁；Gold 0、Good +0.51pp [0,+1.30]，冇 primary／分層為負，排名證據全跨零；比固定 C 乾淨但差距只係 1–3 場 |
| [EXP-20261112-04](EXP-20261112-04-hkjc-l400-weight-adjusted.md) | 2026-11-12 | HKJC | 上仗 L400 按今仗−上仗負磅調整（C 秒／磅）再過門檻，排名會改善 | **REJECT（判唔到）**：同馬比較每磅 L400 慢 +0.0127s [+0.0103,+0.0151]（物理效應真，長途更大）；但 C=0.02 102 場郁、Gold 0／Good +0.26 全跨零（ranking_evidence_too_weak），C=0.04 微負；加磅嘅快馬反而 +5pp（加磅＝近況好） |
| [EXP-20261112-03](EXP-20261112-03-hkjc-unproven-heavy-total-penalty.md) | 2026-11-12 | HKJC | 重磅未證明喺總分扣足劑量（0.5–3 分）排名會改善；首選係未證明重磅就換下一匹 | **REJECT（排名層）**：dev 203 場五個劑量 Good −1.5 至 −2.0pp（k≥1 CI 全負），holdout 冇開；被扣嘅馬上名 37.9% vs 頂替嗰匹 33.0%；首選替換 +3.9pp [−11.8,+18.5] 冇證據。剩低係信心訊號：首選未證明重磅上名 40.5% vs 其餘 54.1% |
| [EXP-20261112-02](EXP-20261112-02-hkjc-proven-weight-arms.md) | 2026-11-12 | HKJC | 重磅 ≥130 要喺今仗磅數上過名先攞官方評分分頂級分（A 只扣未證明；B 兩邊） | **REJECT（兩個）**：389 場；A 74 場郁、Gold 0／Good −0.26pp，等於零；B Gold −0.26／Good −0.77、NDCG −0.0034 CI 全負（「證明過 +」係雙計）。screening 差距真但落唔到排名 |
| [EXP-20261112-01](EXP-20261112-01-hkjc-weight-history-screen.md) | 2026-11-12 | HKJC | 今仗負磅對比歷史仗負磅（加磅幅度／未喺今仗磅數上過名）喺模型之上有上名資訊 | **MEASUREMENT／NEEDS MORE TESTING**：354 場；直線磅數差全部跨零（段速、近績按磅數調冇根據）；重磅 ≥130 未證明 − 證明過 −7.83pp [−12.69,−2.42]，預先登記 Holm 0.070；模型整體冇高估重磅（−0.28pp）；A/B 見 EXP-20261112-02（REJECT） |
| [EXP-20261111-21](EXP-20261111-21-hkjc-purton-rival-protocol.md) | 2026-11-11 | HKJC | 上仗潘頓騎、今仗潘頓同場揀咗另一匹，被放棄嗰匹會唔會跑差過賠率／模型預期 | **預先登記**：舊季（2019/20–2023/24）市場鏡頭一次過判（結果另記）；forward 2026-11-11 起 400 匹模型鏡頭判，已登記追蹤表；排名 arm 寫死 −0.5 原始分 |
| [EXP-20261111-06](EXP-20261111-06-nba-stat-specific-rates.md) | 2026-11-11 | NBA | S 逐項公式：三分拆出手×命中率、節奏、籃板前後場、助攻×隊友入球、罰球×對手送罰 | **REJECT（全部）**：節奏／助攻冇作用，籃板拆法同罰球更差；三分拆法研究語料 −0.012 但喺上線 S（撈上季）入面打和 −0.0002 [−0.0049,+0.0041]。第一次用均值比例套落 S 得 +0.014 係方法錯 |
| [EXP-20261111-13](EXP-20261111-13-hkjc-class-dimension-rename.md) | 2026-11-11 | HKJC | 「級數優勢」改名「評分與經驗」，班次分→經驗與季內分、負磅分→官方評分分 | **KEEP（純顯示）**：內部 key 唔改；golden 120 匹一致；dashboard 新舊路由都測咗 |
| [EXP-20261111-14](EXP-20261111-14-hkjc-weight-advantage-lbs.md) | 2026-11-11 | HKJC | 負磅著數（評分應負 − 實際負磅，主要係見習減磅）喺模型之上加上名 | **REJECT（冇訊號）**：343 場 / 4,185 匹，每磅係數 −0.0129 [−0.0482,+0.0221]；23% 有著數（22.2% 減磅），編排差得 1.2%。輕磅著數喺模型之上唔存在 |
| [EXP-20261111-11](EXP-20261111-11-hkjc-l400-standardised-forward.md) | 2026-11-11 | HKJC | L400 按上仗場地路程標準化（EXP-20261105-03 B1 原 arm）喺未見過嘅 10-11 起賽事唔輸 | **FORWARD 登記**：B1 回放 Gold +1.40 [+0.34,+2.78]、Good −0.35 → REJECT；10-11 起 holdout 已有 90 場，下次排程自動判（Gold／Good／NDCG 全 ≥0 → 建議上線） |
| [EXP-20261111-10](EXP-20261111-10-hkjc-rating-gap-live.md) | 2026-11-11 | HKJC | 負磅分改讀官方評分差距（≤1 重、≥13 輕） | **KEEP（Kelvin 決定上線；閘門判 REJECT）**：380 場 Gold +1.05 [+0.26,+2.12]、Good −0.53 跨零；production 同 arm 440 場排名 0 差。差異來自頂磅係 135 唔係 133（舊分界等於距頂 ≤3／≥15），18% 匹馬換分類 |
| [EXP-20261111-09](EXP-20261111-09-hkjc-top-weight-recheck-and-rating-gap-rerun.md) | 2026-11-11 | HKJC | 頂磅缺口仲喺唔喺；評分差距代替負磅喺今日 main 過唔過閘 | **MEASUREMENT／REJECT**：頂磅（模型排名 4+）+8.7pp → **+1.50pp [−3.34,+6.65]**，調轉後已消失；讓磅賽頂磅＝最高評分。評分差距 380 場 Gold +1.05 [+0.26,+2.12]、Good −0.53 跨零 → primary_regression；forward 30 場打和、NDCG −0.0083 |
| [EXP-20261111-08](EXP-20261111-08-hkjc-well-in-vs-rating.md) | 2026-11-11 | HKJC | 模型能力（唔含負磅／班次）固定之後，官方評分越低越著數（well-in） | **REJECT（冇訊號）**：343 讓磅場 / 4,185 匹；zR +0.028 [−0.054,+0.108]；well-in 組 −2.28pp [−8.33,+3.38]；完整模型之上評分 −0.017 跨零。我哋能力估計搵唔到讓磅官評錯嘅馬，同 AU 一樣 |
| [EXP-20261111-07](EXP-20261111-07-hkjc-class-up-penalty.md) | 2026-11-11 | HKJC | 升班喺 class_score −4（控制上仗名次後升班 −4.1pp） | **REJECT / primary_regression**：380 場、39 場有變；Gold −0.26pp、Good −0.26pp；實際頭三平均模型名次 +0.0079 [+0.0009,+0.0157]。群體效應真，但負磅／form 已消化，再扣係雙計 |
| [EXP-20261111-06](EXP-20261111-06-hkjc-trainer-jockey-class-move.md) | 2026-11-11 | HKJC | 練馬師／騎師帶馬升班、降班嘅超額係穩定特質，加到排序力 | **REJECT（screening，兩條）**：練馬師 Δ AUC +0.0001 [−0.0001,+0.0003]、跨季 r −0.553（反向）；騎師 Δ −0.0000，跨季 r +0.616 穩定但加唔到分（揀坐騎習慣）。順帶：匹馬升班 52% 上仗贏咗，加落上仗名次之上 Δ −0.0001 —— 係 form 嘅影子 |
| [EXP-20261111-05](EXP-20261111-05-hkjc-trainer-by-class.md) | 2026-11-11 | HKJC | 練馬師喺今場班次嘅上名超額（相對自己整體）加到排序力 | **REJECT（screening）**：12,935 行 OOS，加落騎練＋同程＋場地之上 Δ AUC +0.0000 [−0.0000,+0.0001]；單獨 AUC 0.4987；跨季 r −0.027 [−0.336,+0.301]（場地係 +0.504）。覆蓋 95.7% ≥30 仗，唔係樣本問題；陽性對照（同程）重現 ✅ |
| [EXP-20261111-05](EXP-20261111-05-nba-s2-shadow-forward-protocol.md) | 2026-11-11 | NBA | 自己模型佔更大份額：市場＋S2（v2 上場時間）勝過現行發佈機率 | **SHADOW 接線＋FORWARD 預先登記**：`p_s2` 入 sidecar／ledger，`p_final` 不變；MS2 β 0.65、γ 0.35（現行 0.93／0.11）；樣本內留一日 −0.0014 CI 跨零；11-12 起 14 日／10,000 腿判一次，已登記追蹤表 |
| [EXP-20261111-03](EXP-20261111-03-nba-minutes-model-v2.md) | 2026-11-11 | NBA | 用休息／讓分／正選角色／上場缺陣調整 S 嘅上場時間預測 | **NEEDS MORE TESTING（候選未接線）**：時間 MAE holdout −0.102 [−0.140,−0.062]、跨季 −0.085；S 腿 log-loss −0.0015 [−0.0021,−0.0006]；知道當日正選嘅上限 −0.0044。ESPN summary 有 starter／DNP 原因／賽前讓分，冇逐場時間預測 |
| [EXP-20261111-04](EXP-20261111-04-nba-banker-line-closeness-scan.md) | 2026-11-11 | NBA | 穩膽合資格腿：條線離近況越遠命中越高，距離篩可以減少「差一」 | **REJECT（冇候選）**：613 腿五種距離量度冇一種單調，命中率全部約 70%；離線遠嘅腿價更短、ROI 更差。「差一」係腿數×命中率嘅必然結果，唔係揀線太貼 |
| [EXP-20261111-02](EXP-20261111-02-nba-s-model-error-decomposition.md) | 2026-11-11 | NBA | 獨立模型 S 輸喺上場時間定係每分鐘效率 | **MEASUREMENT**：9 日 10,750 腿，S 單獨同連抽水市場打和（−0.0033，CI 跨零）；知道真實時間值 −0.042（MS 優勢嘅 7 倍）；時間佔 PTS／REB 均值誤差方差約兩成；換加權方法冇用，損失喺打少／打多兩條尾；讓分 8–12 主力 15% 打少過 75%。冇改 code |
| [EXP-20261111-01](EXP-20261111-01-nba-banker-pick-penalty-forward-protocol.md) | 2026-11-11 | NBA | 穩膽揀中嘅腿命中率低過模型自己估嘅（揀腿懲罰），對照係合資格但冇揀嘅腿 | **FORWARD 預先登記**。探索：模型整體冇高估（2,897 腿 66.4% 對 65.1%），只有揀中嗰 214 腿 −6.5pp；80 張穩膽有 13 張淨係因一腿差 1 而輸。11-12 起 400 腿／20 日判一次（Δ 殘差 95% CI 上限<0），已登記追蹤表；唔改模型同揀腿規則 |
| [EXP-20261110-04](EXP-20261110-04-hkjc-early-draw-e3-forward.md) | 2026-11-10 | HKJC | EXP-20261009-15 E3（檔位 × 習慣前速，未 merge）喺 10-09 之後未見過嘅賽日企唔企得住 | **REJECT（前瞻唔確認）**：90 場 Gold −3.33pp [−8.42, 0.00]、Good 0；已見過 350 場 Good +0.86pp 冇延續；唔上線，分支維持唔 merge |
| [EXP-20261110-03](EXP-20261110-03-tennis-profit-scan.md) | 2026-11-10 | Tennis | 全掃描：現有模型＋Sportsbet 單一莊之內，有冇任何 family／分層／選注方法可以賺錢 | **唯讀診斷，冇改動**。13,964 行可核實賽前行：模型分歧係數 g=−0.106 [−0.283,+0.106]（6,654 行）；value 注 1,376 注 −11.4% [−19.1,−3.4]，差過盲買（抽水 7.5–9.9%）；冇軟位。獨贏移動量唔到（快照同一個鐘內）。未試方向：外部參考價、多莊比價 |
| [EXP-20261110-03](EXP-20261110-03-nba-ou-under-arms-forward-protocol.md) | 2026-11-10 | NBA | 大細盤 under 兩個紙上 arm：線高過 L10 平均 >5%（FU_AVG）、模型同去水價分歧 ≥8pp（FU_EDGE） | **FORWARD 預先登記**。探索：全部 under −2.3% [−5.8,+1.1]、over −10.6%；兩個子集後半段 +13～15% 但切咗好多刀。11-11 起 FU_AVG 1,200 注／FU_EDGE 300 注各判一次（97.5% CI 下限>0），已登記追蹤表；純紙上、冇 card |
| [EXP-20261110-02](EXP-20261110-02-hkjc-speedpro-energy-diff-forward.md) | 2026-11-10 | HKJC | 馬會 SpeedPro 能量差喺控制模型排名之後仲有上名資訊 | **篩選 PASS_SCREEN（探索性，未入分）**：79 場分層上名率差 +15.3pp [+8.0, +23.9]，但混合後 Good／Gold 冇郁；forward 由 2026-11-11 起 150 場一次判定，已登記追蹤表 |
| [EXP-20261110-01](EXP-20261110-01-nba-featured-ou-forward-protocol.md) | 2026-11-10 | NBA | 大細盤精選紙上盤：每場揀模型 edge 最高（≥5pp）嘅一邊、每日最多 10 注；大細盤抽水約係 milestone 一半 | **FORWARD 預先登記（Kelvin 決定）**。dev：大細盤精選 104 注 +6.1% [−12,+25]、milestone 精選 −9.9%、模型 under logloss 差過去水價。11-11 起，F250 中期（CI 上限<0 先 STOP）、F1000 終判（CI 下限>0）。紙上 card＋dashboard「⭐ 大細盤精選」，唔落真錢、唔入 ROI 板 |
| [EXP-20261110-06](EXP-20261110-06-hkjc-weak-last-jockey-results.md) | 2026-11-10 | HKJC | 上仗弱騎師（365 日入位率最低三分一）、今仗換人嘅馬，入位率高過模型排名預期（起因：iHorse「黃寶妮換走 38.2%」帖）（[協議](EXP-20261110-06-hkjc-weak-last-jockey-protocol.md)） | **REJECT**：M 段 9,538 匹次，J1 −1.48pp [−4.24,+1.40]；J2（今仗非頂級）−5.33 [−8.20,−2.19]、J3（上仗 ≥6）−4.32 [−7.68,−1.04] 方向相反；市場鏡頭 ≈0。帖嘅 38.2% = 多重比較＋換上頂級騎師（P1，已 REJECT）。live 冇改 |
| [EXP-20261110-07](EXP-20261110-07-hkjc-age-and-load-results.md) | 2026-11-10 | HKJC | 馬齡（≥8 歲／≤4 歲）、60 日內 ≥4 仗、備戰第 3–4 仗，模型有冇漏（[協議](EXP-20261110-07-hkjc-age-and-load-protocol.md)） | **REJECT**：四個都唔過；老馬 −3.7pp [−9.9,+2.6] n154 功效不足；香港 60 日 4 仗得 51 匹次。**發現賽果庫 2026-05 起每場存兩份**（350 場），研究 scan 計雙；已加 `hkjc_results_dedup`，EXP-20261027-12 P1 覆核企得住（+4.73 [+1.09,+8.49]）；生產 `overlays.py` 同一個 glob 但全部 shadow，live 冇影響 |
| [EXP-20261109-04](EXP-20261109-04-nba-minutes-risk-and-late-receivers-protocol.md) | 2026-11-09 | NBA | M：上場時間風險旗標（大比數／分鐘波動／傷患標籤／背靠背）令 p_final 高估；T：21:00 後主力臨場缺陣，接手出手／助攻隊友被低估 | **FORWARD 預先登記**（只用 11-10 起數據，凍結腳本）。M：≥21 日＋≥800 旗標腿，Δ ≤ −3pp 且 CI 上限 <0；T：≥60 宗＋≥200 腿，Δ校準 ≥ +5pp、CI 下限 >0、ROI >0。`nba_forward_tracker` 夠數自動判一次＋Telegram，唔改模型 |
| [EXP-20261106-01](EXP-20261106-01-tennis-rebuild.md) | 2026-11-06 | Tennis | 全面重建（一本帳、7 個定價 family、剷死 code），輸出要同舊引擎一樣 | **結構重建，已驗證等價**。9 日 978 行定價重播 0 差異；11,712 行結算重播 0 差異。src 36,907→約 17,500 行，CLI 47→7 命令，測試 551 全過。模型數學冇改；抓數層只剷死 code（冇原始 HTML 做重播） |
| [EXP-20261105-10](EXP-20261105-10-tennis-featured-forward.md) | 2026-11-05 | Tennis | 精選：一場一注（edge 最高）、每日最多 10 注、21:00 出 card；取代每日「資料未就緒」card | **前向測試登記（Kelvin 決定）**。可核實 value 注 1,357 注 −10.7% [−15.7,−5.7]、每 family 都負；同場額外注差 15.1pp [+4.2,+25.9]；按信心揀頭 10 注最差。250 注判一次、600 注終判，唔落真錢直到 ELIGIBLE。模型數學冇改 |
| [EXP-20261105-tennis-component-blockers](EXP-20261105-tennis-card-component-blockers.md) | 2026-11-05 | Tennis | 固定 card 的資格阻擋及三站官方場地來源 | **診斷／來源核實**。45 賽前場次有 28 active warning、17 無有效 component；六場 Challenger 找齊公開標籤，官方 Hard／Hard／Clay，5/6 雙方完整姓名在 draw 唯一吻合。未套用 metadata，qualification 仍 0 |
| [EXP-20261105-tennis-merged-source-alias](EXP-20261105-tennis-merged-source-alias.md) | 2026-11-05 | Tennis | 以完整來源姓名／tour／最新合併收據讀取正式 ID | **來源修正**。同 476 actor／478 場，衝突 12→3、阻擋 17→6；464 原有解析 ID 不變；固定封存庫 18→7 場，同九筆 plan hash。53 測試過，live DB 無手動寫入，今日 57 場與恢復 9 人 ID／姓名交集 0，未證實準確度提升 |
| [EXP-20261105-tennis-pregame-phase](EXP-20261105-tennis-pregame-phase-guard.md) | 2026-11-05 | Tennis | 分離明示 live 原文與賽前定價，檢查建構／定價跨開賽時間 | **資料修正**。固定 57 場有 12 已開賽且原文明示 live，篩後 45 場輸入 SHA 一致。qualification 仍 0，無 accuracy 改善證據，發佈以 Central manifest 為準 |
| [EXP-20261105-04](EXP-20261105-04-hkjc-front-habit-and-night-bias-results.md) | 2026-11-05 | HKJC | 全場步速預測準唔準；前置習慣 ±K 入檔位與走位；當晚前置唔著數就熄（偏外檔守中）（[協議](EXP-20261105-04-hkjc-front-habit-and-night-bias-protocol.md)） | **A 全部 REJECT（286 場）**：步速預測 ρ 0.125 唔入分；A4 Gold +1.75pp [+0.33,+3.45]、前三平均名次改善，但 Good 一路細負（沙田三個 K 都負，A6 −2.45pp）→ primary_regression，live 冇改。cohort +8.6pp 唔等於排名收益。**C（當晚開關）照舊 forward**，tracker `front_habit_night_gate` 60 晚 |
| [EXP-20261105-03](EXP-20261105-03-hkjc-form-linear-and-l400-standardised-results.md) | 2026-11-05 | HKJC | 近績分改直線名次（12 名封頂）並剷穩定性分；L400 門檻改為對場地路程標準化（[協議](EXP-20261105-03-hkjc-form-linear-and-l400-standardised-protocol.md)） | **7 個 arm 全部 REJECT（286 場）**：A1 直線名次 Good −2.45pp CI 全負（現行分檔＋輸距覆核穩定性分要留）；A2 合併判唔到（Gold −0.35、Good −0.70）；B1 L400 標準化 Gold +1.40 [+0.34,+2.78] 但 Good −0.35，refit 後 Gold 0；冇開 forward、live 冇改。篩選 +0.012 係比較基準錯（用咗簡化重砌穩定性分），對 live 係打和 |
| [EXP-20261105-02](EXP-20261105-02-hkjc-weight-score-into-class.md) | 2026-11-05 | HKJC | 負磅分由馬匹健康（38.9%）搬入級數優勢，總權重不變 | **STRUCTURAL KEEP（rank-neutral，唔聲稱改善）**：剷走已經 REJECT 過（EXP-20260904-08、20261019-04）；shim `LEGACY_WEIGHT_MERGE` 保持兩維度加權和逐匹不變，全語料 5,365 匹（170 初出）2 位小數零差，4 場次 538 匹真引擎除 class／health 四欄外逐格一樣；shim 唔可以 round（6 位已令 2 匹翻轉）；兩維度顯示尺重量 |
| [EXP-20261104-07](EXP-20261104-07-nba-extractor-orchestrator-simplify.md) | 2026-11-04 | NBA | extractor／orchestrator 剷死 code（第三方賠率、新聞、h2h、splits、prop_analytics、fatigue、--legacy／debug／[FILL]、schema 驗證） | **工程簡化，模型不變**：11-05 全 14 場 408 球員 nba_game_data 逐欄一樣（除時間戳同刻意剷走嘅 7 欄）；orchestrator 11-05 乾跑 12 場全流程通過、2 場正確等盤；extractor 1611→935 行 |
| [EXP-20261104-06](EXP-20261104-06-nba-reflector-sidecar-only.md) | 2026-11-04 | NBA | Reflector／verify_props_hits 只讀 sidecar，剷走 Markdown 腿解析 | **工程重構，結算不變**：12 日 Props_Verification 逐字一樣（282 腿、174 中）；reflector 行只有舊 Markdown 先有嘅 L10 次數／avg／med／SD／CoV 標籤變 None、model_version 變 legacy:hybrid。Markdown 而家冇人 parse |
| [EXP-20261104-11](EXP-20261104-11-hkjc-live-track-and-connections-prereg.md) | 2026-11-04 | HKJC | 當晚已完成場次嘅檔位／跑法偏差同騎師、練馬師、騎練合作手風，可唔可以幫後面場次排名 | **預先登記，收集中**：即場 job 逐場記錄賽果＋captured_at；forward tracker 60 個完整賽晚提醒；判法（洩漏審查、逐訊號、Holm）已固定，冇改模型 |
| [EXP-20261104-05](EXP-20261104-05-tennis-event-identity-proof.md) | 2026-11-04 | Tennis | 全39人公開事件及source身份proof | **proposal未apply**：全32profile／14詳情，精確雙方＋tour＋UTC start只1場／2人，保存beforeimages；37人保留未確認，forward未新增 |
| [EXP-20261104-04](EXP-20261104-04-tennis-book-tour-entry.md) | 2026-11-04 | Tennis | 明示tour早期接線及provisional交易 | **REJECT_INPUT_OWNER**：110針對／初次full過仍觸發錯人。Shaurya來源在tour修正後會接入Siddharth21144；b7研究分支保留、3cf refresh取消，Central已拒絕，未合併／啟用 |
| [EXP-20261104-04](EXP-20261104-04-nba-sidecar-only-interface.md) | 2026-11-04 | NBA | Stage 2：dashboard／防火牆／SGM 匯總改為只讀 sidecar，唔再解析 Markdown | **工程重構，模型不變**：27 日 × 3 條匯出路徑 + 55 條 tracking，推薦／價／狀態／腿完全一樣；差異只有 source_row 冇咗、舊腿 CoV→null（舊 sidecar 冇存）、3 條腿 EV 差 1e-4、10-10～15 季前賽冇 sidecar 唔再匯出。Reflector 仍讀 Markdown |
| [EXP-20261104-03](EXP-20261104-03-tennis-target-tour-lineage.md) | 2026-11-04 | Tennis | 全39人UNKNOWN tour的source接線診斷 | **只讀線索／未修身份**：21人stored tour已知、18人未知；10人來源全名及stored tour同向但仍非ownership。38人normalized receipt亦無已知tour，1人shape未判；13檔已封存 |
| [EXP-20261104-02](EXP-20261104-02-tennis-te-classification-repair.md) | 2026-11-04 | Tennis | TE 明示tour／draw與fixture歧義防護 | **工程隔離驗證**：34版完整比分parity；33日22712雙側rows、歧義2全留置；71 tests；5ff76919 full0／main／activation已驗，啟用後新receipt0待正常入庫。39人ownership仍0，準確度未證實 |
| [EXP-20261104-01](EXP-20261104-01-tennis-header-source-correction.md) | 2026-11-04 | Tennis | 獨立更正無link head沿用舊URL的source audit錯誤 | **原歸因撤回／候選未驗收**：9367 URL／4958當前icon；1857 head男女一致。failed matrix及取消full143照保留；先登記明示icon規格，再改候選；未改ruler或證明準確度 |
| [EXP-20261103-14](EXP-20261103-14-tennis-te-draw-tour-coverage.md) | 2026-11-03 UTC | Tennis | 固定33日TE來源／全39人候選，核對draw與tour分類 | **輸入缺陷重現／未部署**：30新頁及32profiles，34結果版本14325 parsed；單打5116 tour推斷不符、2542雙打送history迴圈。23人profile全名吻合但39人tour UNKNOWN，ownership仍0；115檔封存、離線全量parity，四臂修正協議已固定，未量準確度 |
| [EXP-20261102-06](EXP-20261102-06-tennis-rank-reference-contract.md) | 2026-11-02 | Tennis | rank annotations無損對齊原六欄evidence point | **1011c649已部署／非模型改善**：main full Tennis1096及runtime smoke；112組memory pair不改pricing／quality。真實新card65個rank points用新格式，但兩份空card、55行非空card仍受Elo／warning攔截，qualified forward0；[交付補證](../audits/tennis-rank-reference-release-20261103.md) |
| [EXP-20261102-03](EXP-20261102-03-au-rating-trend-results.md) | 2026-11-02 | AU | 官方評分趨勢（上仗 → 今場評分差）做能力訊號 | **REJECT（診斷，唔開排名候選）**：1,946 場，趨勢單獨 AUC 0.5792 [0.5679,0.5902]、升≥3 上名 39.7% vs 跌≥3 20.9%；但同 form ρ +0.43，加入模型測試 ΔLL +0.00176 [−0.00001,+0.00339] 唔全正、ΔAUC −0.0012。協議預先登記 |
| [EXP-20261102-02](EXP-20261102-02-tennis-identity-elo-cache.md) | 2026-11-02 | Tennis | 身份修正與 legacy Elo cache warm／cold 對照 | **工程診斷／未改 live**：全401046行／四臂對照通過；warm保留391099舊key，同修正輸入cold有175個legacy key差>1 Elo。保留差幅／中斷紀錄及generation合約；full gate全綠，未量準確度 |
| [EXP-20261102-01](EXP-20261102-01-tennis-te-source-capture.md) | 2026-11-02 | Tennis | history按日保存真正scoreboard，parse失敗留原文 | **來源工程已交付41cad292／非模型改善**：Tennis1080 full gate，28針對測試；同HTML311場／622視角／522玩家及兩版592行Elo相同，無損retention通過。runtime code對齊；首批實際receipt待核實，舊summary不追認 |
| [EXP-20261101-60](EXP-20261101-60-nba-espn-everything.md) | 2026-11-01 | NBA | ESPN for everything: remove every nba.com dependency (R1 reflector, R2 extractor + ESPN ids) | **R1 shipped 37c4d8f4; R2 ships (Kelvin pre-approved)**: settlement 14,695 legs identical; labels 7,464/7,464 identical; R2 re-extraction 37 players 0 field differences, C 3,848 cells 0 changes, +20 rookies previously dropped; opportunity ESPN rebuild MIN median 0.2 > 0.1 not shipped; official injury report over 5 days changed 0 bankers → removed |
| [EXP-20261101-27](EXP-20261101-27-tennis-source-owner-repair-readiness.md) | 2026-11-01 | Tennis | source-owned 身份修補能否直接重入現有 history API | **修補前置／未 apply**：628 行 current cluster 唯讀 capture；記憶體雙側 upsert 後 2→4 ACTIVE、舊行未退役；明列 proposal／collision／clock／rollback 合約，未量準確度 |
| [EXP-20261101-26](EXP-20261101-26-tennis-source-owner-identity-audit.md) | 2026-11-01 | Tennis | raw點數連結以外的source-owner語義檢查及reader路徑 | **唯讀診斷／未修資料**：3729個ID旗標live2849結構收斂／880未解釋；全160900條另找2153個原LINKED label衝突；live reader可用25場profile含7個來源標籤衝突，非實際投注證據 |
| [EXP-20261101-40](EXP-20261101-40-au-position-aware-l600-results.md) | 2026-11-01 | AU | 速度重建 2b：用 RQ 真值學嘅 800m／400m 位置估算式取代「輸距 × 0.17」估本駒末段 600m | **REJECT**：估算準好多（場內 Spearman 0.599→0.910），但預測力差（leaf AUC −0.0157 CI 全負、逐匹 logistic CI 全負、v3 Gold −0.25pp、§8 both_arms_reject、後上首選 Gold 全負）。現行分有用係因為佢實質係「輸頭馬幾遠」；速度能力應該以全程表現做核心 |
| [EXP-20261101-25](EXP-20261101-25-tennis-public-point-input-inventory.md) | 2026-11-01 | Tennis | Sackmann／TML被history引用的raw point denominators唯讀盤點 | **輸入診斷／無fit**：160900 sides全留，145539通過raw連結、15361暫扣；72686雙側group未跨provider去重，不是訓練／PIT／準確度認證 |
| [EXP-20261101-24](EXP-20261101-24-tennis-point-input-feasibility.md) | 2026-11-01 | Tennis | point kernel輸入可行性，WTA-only盤點 | **輸入診斷**：966 sides中302（151場）通過本次cutoff欄位檢查，185玩家中5人≥5場；不代表all-provider coverage，未fit／未改訓練資格 |
| [EXP-20261101-39](EXP-20261101-39-au-speed-information-ceiling.md) | 2026-11-01 | AU | 用 3,246 場逐匹 walk-forward logistic 答：準咗嘅 L600 標準（G）同埋權重適當 fit 之後，有冇多咗預測力？ | **診斷**：冇 —— G vs 現行 log-likelihood Δ −0.00000 [−0.0011,+0.0011]、AUC Δ −0.0001；新標準嘅「準」係模型已有嘅資訊。速度權重唔支持郁（fit 權重排名反而差 −0.0017）。Sportsbet 冇逐駒分段；唯一未用來源係 RQ 逐駒 200m（之前只測過 6 場）。§8 refit baseline 9 窗 6 窗 fallback |
| [EXP-20261101-38](EXP-20261101-38-au-overlay-audit-results.md) | 2026-11-01 | AU | 唔喺 dashboard 顯示嘅 overlay／後置調整逐個消融（濕地、班次證明、全程速度、距離轉變罰分、證據厚度安全欄） | 濕地 overlay **有幫助**（拎走 Good −0.77pp CI 全負）；距離轉變罰分有幫助（頭 5 AUC CI 全負）；班次證明弱幫助；全程速度量唔到。**證據厚度安全欄有害**：首選上名 −1.17pp [−2.34,−0.03]，6 段 5 段蝕，觸發清單過時（track／人馬配搭停 60 好平常）→ 建議剷走 |
| [EXP-20261101-37](EXP-20261101-37-au-speed-wet-fixes-results.md) | 2026-11-01 | AU | G 加地況配對權重（GW）／再關 wet overlay（GWX），修 EXP-36 診斷出嘅兩個濕地問題 | **REJECT ×2，差過 G**：GW Good −0.80pp、GWX Good −0.86pp CI 全負；乾地頭 2 仍 −10.5pp。EXP-36 兩個解釋都唔成立（濕地往績比例係伴隨特徵；「冇 overlay」係兩邊都拎走嘅比較）。乾地頭 2 蝕未解釋 |
| [EXP-20261101-36](EXP-20261101-36-au-accurate-speed-wet-runs-and-overlays.md) | 2026-11-01 | AU | G 頭 2 蝕係咪 overlay 換位？全程時間有冇偏幫 20% 有數據嘅馬？ | **診斷（in-sample）**：乾地日頭 2 蝕 −11pp 同 overlay 無關，因為推入嘅馬 60% 往績係濕地（被擠走嘅 34%），G 地況修正後速度分 +15.7；濕地日冇 wet overlay 時 G 頭 2 +5.5pp → G 同 wet overlay 重複計。全程時間冇有害偏幫（頭 2 有數據上名 56.5% vs 50.9%），226 場只換 5 匹頭 2，唔係原因 |
| [EXP-20261101-35](EXP-20261101-35-au-accurate-speed-top2-diagnosis.md) | 2026-11-01 | AU | 準咗嘅速度分點解喺頭 2 蝕？兩段式（頭 2 照現行、第 3 名起用 G）補唔補到？ | **診斷（in-sample）**：頭 2 換馬差唔多每個分組都負、頭 5 差唔多每組都正 → 係位置唔係某類馬。TS2 Good ±0、top3@5 +0.0037，但 Gold −0.15pp；頭 4 改變嘅 683 場 Gold 得 59 失 64 = 擲毫。改善真但細，要未來賽事驗證或者 Kelvin 決定 |
| [EXP-20261101-34](EXP-20261101-34-au-accurate-speed-swap-diagnosis.md) | 2026-11-01 | AU | 準咗嘅速度分（G）喺邊度幫、邊度蝕？ | **診斷**：中段幫（頭 5 換入上名率 +5.5pp、頭 4 +2.8pp），頭 2 蝕（−6.4pp）→ Good 跌；Gold 要三匹全中所以唔郁。頭 2 蝕 4／6 段、頭 5 幫 5／6 段，部分穩定。兩段式配套只可以用未來賽事驗證 |
| [EXP-20261101-33](EXP-20261101-33-au-l600-surface-standard-results.md) | 2026-11-01 | AU | L600 標準只除純路面效應（SH，馬匹固定效應估場地）／完全冇場地項（G） | **REJECT ×2**：leaf AUC SH +0.0086、G +0.0130（CI 唔跨零），top3@5 都顯著升，但 Gold／Good 點估計都負（SH −0.37／−0.46pp，首選 $1–3 Gold CI 全負）；§8 both_arms_reject。速度分越準越似近績質素分（ρ 0.306→0.36）—— 排名瓶頸唔喺速度分準唔準 |
| [EXP-20261101-32](EXP-20261101-32-au-l600-standard-absorbs-field-quality.md) | 2026-11-01 | AU | 點解 point-in-time L600 標準 leaf 準咗但排名差：場地標準係路面快慢定馬匹質素？ | **診斷**：同一匹馬跨場地估純路面效應，場地平均效應 SD 0.96 秒得 0.65 秒係路面；對獎金水平斜率 −1.72 秒／10 倍得 −0.42 係路面（被吸收部分相關 −0.88）。Flemington 標準快 1.81 秒其中 1.17 秒係好馬。按場地平均嘅標準抹走能力差異；下一步應該只除純路面效應 |
| [EXP-20261101-31](EXP-20261101-31-au-l600-pit-standard-results.md) | 2026-11-01 | AU | L600 標準由手寫表（36 場地、冇地況；59% 賽事後備 +0.82 秒、大爛地 +1.98 秒）改為 point-in-time 情境標準（S）／冇同日修正（S0） | **REJECT ×2**：leaf AUC S +0.0072 [+0.0009,+0.0133]，但 v3 Gold −0.31pp、Good −0.52pp；§8 refit Gold −1.03pp CI 全負；S0 首選 $1–3 Gold CI 全負。速度分同近績／場地 leaf 重疊升（ρ 0.300→0.336、0.070→0.115）。舊表保留 |
| [EXP-20261101-30](EXP-20261101-30-au-l600-recency-distance-results.md) | 2026-11-01 | AU | L600 環境分聚合：近期加權 0.8^k（R）／路程相近度（P）／兩樣（RP），用戶問「速度應唔應該好似狀態咁近期加權」 | **REJECT ×3**：R leaf AUC +0.0053 [+0.0022,+0.0084] 重現 D3c，但 v3 Gold −0.18pp、§8 both_arms_reject；P leaf 都冇改善；RP top3@5 CI 全負。Trend 斜率單獨 AUC 0.520。**R 其後用戶決定上線**（[ship](EXP-20261101-30-au-l600-recency-ship.md)，`1c7e1794`，600 場 forward 監察）。**Forward 2026-11-15：REJECT**（Gold、Good 各 −0.17pp = 600 場差 1 場，CI 包零），用戶決定保留 |
| [EXP-20261101-23](EXP-20261101-23-tennis-historical-rule-resolver.md) | 2026-11-01 | Tennis | F02歷史規則resolver及封裝／接線 | **研究正確性／未接pricing**：110支援、2取消拒絕，1980接線比較一致；10513條既有Slam只驗規則路由，訓練資格不變；76測試及wheel resource載入通過 |
| [EXP-20261101-22](EXP-20261101-22-tennis-rule-aware-kernel-protocol.md) | 2026-11-01 | Tennis | F02 point/rule kernel：明示年份／決勝盤規則，重用已審計oracle | **來源及負例已核對／未接線**：現役7–6不符合WB2019決勝盤或advantage規則；255 comparisons事前固定但未跑，不宣稱準確度或promotion |
| [EXP-20261101-21](EXP-20261101-21-tennis-ranking-warning-attribution.md) | 2026-11-01 | Tennis | fresh valid published ranking 不應掛棄用來源的 warning | **研究候選／未部署**：26,272 玩家所選值/ID/date 零改動，1,445 個 warning 另歸屬並保留 3,029 rejection；46 針對測試過，full gate／下游判決待驗證，無準確率結論 |
| [EXP-20261101-22](EXP-20261101-22-tennis-rule-aware-kernel-protocol.md) | 2026-11-01 | Tennis | F02 point/rule kernel：明示決勝盤規則，重用已審計oracle | **研究正確性／未接線**：18測試及固定255個DP/MC比較通過；年份／賽事resolver、整合仍未完成，不宣稱準確度或promotion |
| [EXP-20261101-21](EXP-20261101-21-tennis-ranking-warning-attribution.md) | 2026-11-01 | Tennis | fresh valid published ranking 不應掛棄用來源的 warning | **來源正確性／6b01f07f已部署**：26,272 玩家所選值/ID/date 零改動，1,445 warning另歸屬並保留3,029 rejection；46測試及full gate通過，259筆配對pricing／decision／stake不變，無準確率結論 |
| [EXP-20261101-20](EXP-20261101-20-tennis-historical-source-readers.md) | 2026-11-01 | Tennis | 同一完整來源核對兩個歷史讀取器，錯 event 不補位 | **來源正確性**：124 日 earliest 84014→83126（扣起888行／84場）；6585 close match 中扣起104。保留行相同，無準確率／ROI結論；其他讀取器仍待驗證 |
| [EXP-20261101-02](EXP-20261101-02-nba-espn-one-ruler.md) | 2026-11-01 | NBA | ESPN 做唯一數據來源：用 ESPN 重建 49 個賽事訓練語料（一把尺），C 層 non-inferior；剷 `defender_pm`／DvP | **KEEP（已上線，Kelvin 2026-11-01 批准）**：8,286 腿 C 層 ΔBrier −0.000003 [−0.000009, 0]，只 2 腿郁（最多 1.5pp）；`hit_rate_l10` 99.98% 一樣；RF 剷防守者 +0.0002、換尺 +0.0001 CI 跨零；全季球員 DEF_RATING 中位差 0.7 |
| [EXP-20261101-01](EXP-20261101-01-nba-pbp-lineup-parity.md) | 2026-11-01 | NBA | ESPN PBP 還原場上陣容計球員 OFF/DEF rating、在場 PACE | **KEEP（數據來源）**：0/979 節解析失敗；球隊 0.7–0.8；球員回合 ×1.016（dev 定、test 驗）後 DEF 中位差 1.5、r 0.98、≥100 分鐘 0.9 |
| [EXP-20261030-20](EXP-20261030-20-tennis-event-response-identity.md) | 2026-10-30 | Tennis | Sportsbet 單場回應必須匹配所請求 event ID；拒絕不等於隔離正確 fixture | **來源正確性修正／非準確率結論**：凍結 9,988 份，299 不符；44 宗隔離重播中 42 宗錯 event 回應被拒絕、2 宗同 ID 身份爭議仍隔離。歷史 217 份已連結 snapshot 未修復；native earliest market reader 暴露 84 場／888 行，須獨立追查 |
| [EXP-20261030-01](EXP-20261030-01-nba-nbacom-outage-fallback.md) | 2026-10-30 | NBA | stats.nba.com 封 IP 時用 ESPN 陣容／賽績 + 一日內聯盟數據快照；冇快照 fail closed | **KEEP（數據後備，非模型改動）**：L10 逐場一樣 358/378（94.7%），餘下係 1 分鐘捨入／1 助攻更正／尾段舊季後賽；修 Play-In 混入常規賽；nba.com 正常時零改變 |
| [EXP-20261029-30](EXP-20261029-30-hkjc-weight-input-results.md) | 2026-10-29 | HKJC | 負磅分讀「讓磅官意見」：A 宣佈負磅（§7）／B 場內官方評分差距／D 剷 SIP-C 輕磅加分；同步修正倒轉嘅文字層 | **A 上線（§7，Gold +0.29／Good +0.58，冇分層負，未證實改善）；B REJECT（live 重量 Gold +1.16 [+0.29,+2.30]／Good −0.58）→ forward 60 場 `weight_rating_gap`；D 唔上線（Good −1.16，交 Kelvin）** |
| [EXP-20260929-01](EXP-20260929-01-hkjc-hv-v3-experimental-live.md)／[EXP-20261007-01](EXP-20261007-01-hkjc-pre-race-draw-context-v2.md) | 2026-10-27 | HKJC | 兩個 rollback 對照夠數嘅人手 review（immutable ledger），規則借用 shadow monitor rollback gate | **兩個都維持 live**：跑馬地 V3 舊版 27 場 Good −1、捕捉／NDCG CI 全負；檔位 v1 舊版 53 場 Good −2、NDCG CI 全負。A+B（`race_shape_v3_hv_t02`）撤走：V3 已 live，t02 喺跑馬地就等於 A+B |
| [EXP-20261027-13](EXP-20261027-13-hkjc-top-jockey-overlay-walk-forward.md) | 2026-10-27 | HKJC | 頂級騎師 overlay（今仗／換上）walk-forward 幅度＋換騎 −1.5 方向 ablation；同時交付 overlay registry | **全部 REJECT**：A1 walk-forward 次次揀 0；A2 Good −1.19pp [−2.35,−0.29]；B／A1+B Good −0.30 跨零。忠實度 50/50。掃描 +5.5pp 入位率落唔到頭四。registry 交付（全部 shadow、排名 bit-identical、`o` 欄匯出畀 refit／ML） |
| [EXP-20261027-12](EXP-20261027-12-hkjc-situational-overlay-scan.md) | 2026-10-27 | HKJC | 10 個情境 pattern（換騎方向、騎練組合、狀態差＋換騎、快速回師、長休、馬重、負磅、練馬師手風）預先登記，賠率分層＋模型排名分層，Holm | **P1「換上頂級騎師」overlay 候選**：模型鏡頭 +5.5pp [+1.7,+9.2] Holm p 0.025，市場鏡頭 ≈0（市場已反映、模型漏咗）；拆解似「今仗頂級騎師」被低估＋換騎 −1.5 唔分方向。出擊組合（P4／P10）冇訊號。未改 live |
| [EXP-20261027-06](EXP-20261027-06-tennis-stored-nudge-ablation.md) | 2026-10-27 | Tennis | 直接保存分項、方向及風險折扣作全nudge／9項消融 | **REJECT 移除候選**：1702場忠實誤差<=1e-6；全關 ΔLL +0.000638 CI跨零，EV>0紙上ROI −19.67%→−20.76%；單項無Holm改善。dev-only，無promotion，v1遺漏後處理明示保留。 |
| [EXP-20261027-05](EXP-20261027-05-tennis-profit-feasibility.md) | 2026-10-27 | Tennis | 固定<=1.6短賠熱門舊假設，用嚴格賽前語料覆核 | **NEEDS MORE TESTING／不採用收窄策略**：3492獨立場中269短賠未達600；原卡BET257單ROI−16.75%，收窄35單−24.58%；legacy無完整fixture身份，唔改正式模型。 |
| [EXP-20261027-03](EXP-20261027-03-hkjc-awt-aptitude-pit-rebuild.md) | 2026-10-27 | HKJC | 沙田 AWT 適性：用 production parser＋profile cache 由存檔賽績重建 PIT 證據（忠實度 32/32、leakage 0），v2 路程殘差／場地殘差 w0.08 cap4 | **UNRESOLVABLE（唔上線）**：32 場 AWT 頭四只變 1／7 場；兩個訊號場內 AUC 0.518／0.470（模型 0.671）—— 適性分本身冇料。事後發現「冇 AWT 經驗」分層差 +12.7pp [+5.6,+21.1]（in-sample），由 10-28 起 forward 登記，≥30 場先判 |
| [EXP-20261026-03](EXP-20261026-03-tennis-model-audit.md) | 2026-10-26 | Tennis | 全面資料／模型審計及既有 frozen Elo shadow 前向檢查 | **SHADOW／NEEDS MORE TESTING**：349 場相對現役 ΔLL −0.00792，仍輸市場；PIT paper ROI −15.93%。四類離線工具修正留審閱分支，WTA stale／重複 history／衝突結果／BO5 等另列；無模型 promotion。 |
| [EXP-20261025-07](EXP-20261025-07-nba-prop-forward-training-evidence.md) | 2026-10-25 | NBA | 新機會量與80/80逐腿賽前輸入、C baseline及獨立Final targets接線 | **ENGINEERING／FORWARD PENDING**：native snapshot自動留來源、日期、GP與缺失；最新pretip export不回填舊features，舊ledger合格新資料0行；不fit、不改C／EV／selector。 |
| [EXP-20261025-05](EXP-20261025-05-nba-prop-opportunity-intake.md) | 2026-10-25 | NBA | 各prop專屬機會量來源與選中腿校準監測 | **DATA CONTRACT／MONITORING**：7未開賽場175 provider player-games，7來源成功、缺值明列；補opponent 3PA/3PM及picked監測盲點，不fit、不改C／EV。 |
| [EXP-20261025-04](EXP-20261025-04-nba-price-free-opportunity-model.md) | 2026-10-25 | NBA | 市場獨立、逐stat公式與分鐘／角色／對手／賽程消融 | **NOT SHOWN BETTER／研究分支**：5,305列32場OOF，full Brier .176236、core .175155、市場 .171768；選中單腿+10.69%但CI極寬且高估近20pp；40/41資料類別擷取成功，不改C。 |
| [EXP-20261025-03](EXP-20261025-03-nba-daily-multi-feasibility.md) | 2026-10-25 | NBA | 跨場兩張參考Multi及進階數據接線審計 | **DESCRIPTIVE／NEEDS MORE TESTING**：保留EV零張，研究2張但參考EV為負；修正離隊／Out防守名單，新增opponent描述collector，不改C／正式策略。 |
| [EXP-20261021-05](EXP-20261021-05-nba-pregame-population-refit.md) | 2026-10-21 | NBA | 喺賽前可知 population（prior-10 MIN≥20、冇賽後過濾）重做擬合層，驗證可否過六條件校準門檻 | **PASSES（離線）：(A)(B)(C) 六條全過、bias 檢查通過**；增益主要係 Poisson/NB＋per-stat 重校準 (A)（slope .57→.92），7 個 live 項經擬合只剩 buffer／sip_n04 細幅貢獻（(B) 對 (A) ~−0.0006）；live 最終機率 (E) 最差（slope .446、p≥0.80 預測 .897 對實際 .767）。DNP 缺失 3–5%（最壞 +2pp 高估）。冇利潤／production 聲稱；只建議 shadow 設計（首選 (A)）。 |
| [EXP-20261021-04](EXP-20261021-04-nba-adjustment-layer-refit.md) | 2026-10-21 | NBA | 喺 Poisson/NB 底上用 dev 擬合 logistic 調整層（含 7 個 live 項）代替逐項移除，驗證可否過 calibration 門檻 | **規則字面 (B)(C) passes、(A) not shown；但 passes 係賽後 MIN≥15 選擇偏差偽影（sip_n01 係數反向 −2.4×；bench 行 y−p +14pp）→ NEEDS MORE TESTING**：S1 賽前 population 下對 (c) 增益 ~0；(c)/(A) 已大勝 live base（slope .77→.90），live base 於 p≥0.70 高估 5–9pp。唔建議 shadow／production；下一步 EXP-05 用賽前 population 重做。冇利潤聲稱。 |
| [EXP-20261021-03](EXP-20261021-03-nba-adjustment-ablation.md) | 2026-10-21 | NBA | live 可重現調整項（trend／cov／buffer／sip_n04／sip_n01／b2b／home_away）逐項 ablation：邊項令 base 機率更差 | **ABLATION／NEEDS MORE TESTING**：add-one H1 ΔBrier：cov +0.0077、sip_n01 +0.0043、buffer +0.0029、sip_n04 +0.0020、b2b +0.0006 → harmful；trend、home_away no evidence；0 項 helpful。害處 ~91% 係加法（單項總和 +0.0173 vs 聯合 +0.0190），重疊 pair ≤0.0007；主因係項多只減（Σadj 平均 −7.7pp）而 base 已低估 3pp。判決部分依賴 population（S1）。唔講利潤、冇改 production。 |
| [EXP-20261021-02](EXP-20261021-02-nba-probability-calibration.md) | 2026-10-21 | NBA | 只用公開 game log、嚴格時間切分，量度 live 球員 prop 機率（L10 命中率＋調整項）喺近平均 milestone 線嘅校準度 | **NOT SHOWN BETTER（全部候選）／MEASUREMENT**：live base slope≈0.55（過度自信，兩季穩定，PTS 0.16）；Poisson/NB、live MC、收縮 Brier 顯著贏 base（−0.007～−0.013）但 slope 全 <0.85 未過預先登記條件；可重現嘅 live 調整項令 Brier 更差（+0.019）。唔講利潤、冇改 production。 |
| [EXP-20261021-01](EXP-20261021-01-nba-ml-train-serve-parity.md) | 2026-10-21 | NBA | live ML 特徵同訓練唔一致 | 已修 live 側（hit-rate／pace／usg／defender）；−5pp 懲罰 58%→6.5% 但加分 11%→46%，故 hybrid ML 調整改 shadow（預設關）；**唔聲稱改善**；訓練側 opp_abbr 缺陷未修；公佈 AUC 無效，建議時間分組重訓 |
| [EXP-20261015-02](EXP-20261015-02-au-trial-cutoff-refit.md) | 2026-10-15 | AU | 用戶確認六場起移除試閘表現；比較2／4／6場並refit | **USER-ACCEPTED simplification；refit REJECT**：3,297場較低門檻冇更好headline；1,493場逐窗OOS六場refit Gold+3但Good−3，訓練門檻policy Good−4，全部無顯著收益；保留六場／原權重，PIT FLAG未當PASS。 |
| [EXP-20261012-03](EXP-20261012-03-au-unused-intake-cutoff-standards.md) | 2026-10-12 | AU | 未用欄位零樣本intake、prior-only unique-event speed references | **HARNESS／PARTIAL RESEARCH**：448 meetings完整盤點；future／duplicates／root cache反例修正，14 scoped／AU808 tests PASS；source-bound outcome研究與actual fitted producer仍待接駁，無績效判決。 |
| [EXP-20261012-02](EXP-20261012-02-au-exact-venue-results-identity.md) | 2026-10-12 | AU | Archive／reflector取消venue substring／layout collapse／all-row fallback | **CORRECTNESS／G2 PARTIAL**：16 fixtures PASS、full AU798；183配對轉unmatched，140僅source-bound metadata可恢復、43仍未解；無PIT／candidate KPI／release。 |
| [EXP-20261012-01](EXP-20261012-01-au-dated-results-fill-safety.md) | 2026-10-12 | AU | CSV exact venue補值、raw draw保留、dated lineage CLI與研究副本驗收 | **CORRECTNESS／G2 PARTIAL**：34410列、83951 fills、全部原有非placeholder值保持；20880 conflicts／80 flags保留；43 scoped tests PASS，無PIT／績效／release判決。 |
| [EXP-20261011-02](EXP-20261011-02-au-source-bound-baseline-description.md) | 2026-10-11 | AU | 原來源 serving baseline、完整 reported roster、19 leaf cohort 描述 | **DESCRIPTIVE／PIT FLAG**：1879場18075馬57日；leaf outcome只到09-26保護既有blind；無候選、CI、WIN或release。 |
| [EXP-20261011-01](EXP-20261011-01-au-serving-directory-cache-audit.md) | 2026-10-11 | AU | 原目錄／Markdown-only serving copies 的 PF cache 差異、fresh worker 接駁與 RA publication/capture audit | **DIAGNOSTIC／PIT FLAG**：3385場34473馬 fresh worker ability/final ranking精確一致；copy root cache影響404場有序Top4，08-05後2579場零差；329 RA explicit publication stamps，22 pairs revision晚於capture。無候選KPI／WIN／release。 |
| [EXP-20261009-05](EXP-20261009-05-au-speed-recency-orth.md) | 2026-10-09 | AU | 速度評分重新開發：近期加權（最少 2 仗）＋同 pace_figure 去重疊，k=0.5 | **PRE-REGISTERED／BLIND SHADOW**：dev（<09-27，2,078 場）36 組合全正，揀中 Gold +0.63pp [+0.14,+1.11]、Good +0.67pp [+0.14,+1.20]、5/5 fold，但有揀選偏差；同 EXP-20260927-02 共用 terminal（09-27 起 2,000 場），未揭盲（457 場）。 |
| [EXP-20261009-04](EXP-20261009-04-au-class-score-prospective.md) | 2026-10-09 | AU | class_score 加入 class_weight（現行無 gain 架構，預先登記，k 只喺 09-09 前 dev 揀） | **dev REJECT → USER-ACCEPTED EXPERIMENTAL LIVE**：2,087 場 k=0.15 Gold −0.10pp、Good +0.19 [+0.05,+0.38]、NDCG@5 +0.13 [+0.02,+0.25]，9 指標 7 正；Kelvin 接受 2 場 Gold 噪音。`WC_AU_CLASS_SCORE_LIVE=0` 回退、`class_score_live_delta` 影子、≥600 場前瞻回退閘。**唔係已證實改善**。 |
| [EXP-20261009-03](EXP-20261009-03-au-first-up-and-debut.md) | 2026-10-09 | AU | 預先登記：休後≥180日舊績打折（H1a/b）、初出馬近績用試閘分（H2a/b） | **REJECT（四臂）**：只用發現窗口前 2,087 場判；H1a Gold −0.19pp、H2a Good +0.58 [+0.05,+1.10] 但 Gold −0.14。H1 喺發現窗口 Gold +0.42（CI>0）而之前係負 —— 發現窗口幻覺。 |
| [EXP-20261009-02](EXP-20261009-02-au-class-move-off-by-one.md) | 2026-10-09 | AU | 「今場降班」讀咗上一仗行嘅班次欄（上上仗→上一仗），錯位一場；今場獎金自 Sportsbet 起冇來源 | **KEEP（§7 正確性修正）**：3,264場重評分 Gold/Good 冇顯著退步（terminal Good −0.13 [−0.38, 0.00]）、9 cohort 冇 CI 全負；今場獎金改由 RA Acceptances 補。**唔係已證實改善**。 |
| [EXP-20261009-01](EXP-20261009-01-au-month-review.md) | 2026-10-09 | AU | 09-09→10-08 用儲存咗嘅賽前排名逐 cohort 對比按馬匹數預期同市場差距，搵做得差嘅場同原因 | **NEEDS MORE TESTING／診斷**：1,200場 Gold 19.1% vs SP 31.9%，差距平均分佈；唯一顯著差格係 Stakes 賽（相對市場再輸 10.7pp，8月冇重現）。休後≥180日模型揀馬上名 33.6% vs 46.6%（8月 n=27 冇重現）、初出馬被低估 0.63 名次（兩月一致）。找到 class_move 錯位一場、今場獎金死咗、「極慢」= 冇領放證據（53% 場次）三個 bug。冇改模型。 |
| [EXP-20261008-05](EXP-20261008-05-hkjc-pure-7d-official-ranking.md) | 2026-10-08 | HKJC | complete-strength同7D訊號大量重疊，正式排名回復純7D；原15%公式從runtime、shadow同Dashboard完整移除 | **USER-SELECTED ARCHITECTURE ROLLBACK／NOT A PERFORMANCE WIN**：同EXP-04 locked evidence倒號，terminal Gold 0、Good −1.67pp、Capture −2.22pp；用戶接受歷史回測取捨以降低重複計分／overfit風險。歷史實驗保留審計，現役模型只有純7D。 |
| [EXP-20261008-04](EXP-20261008-04-hkjc-complete-strength-objective.md) | 2026-10-08 | HKJC | 以全場連續名次強度取代純入位目標，測 horse-level complete-strength overlay | **PROMOTE／Stage-4 RANKING_WIN**：global 15% 全340場 vs winsor10 Gold/Good 各 +0.59pp、Capture +0.49pp、NDCG +0.00315、meeting Top-5 hits SD −6.9%；terminal Gold 0、Good +1.67pp、三個 ranking metrics 全升。場地分開 arm 較弱，正式用全場85/15同式、無rank lock，保留ability-only rollback shadow。 |
| [EXP-20261008-03](EXP-20261008-03-hkjc-holistic-shape-robustness.md) | 2026-10-08 | HKJC | 全場 race-shape 減權及極端 deviation robustification，改善逐日一兩匹高估／低估 | **USER-ACCEPTED EXPERIMENTAL LIVE**：340場；`shape_winsor10` 全樣本 Gold/Good 0、Champion +0.59pp、Capture +0.98pp、NDCG +0.00645、meeting Top-5 hits SD −3.6%；terminal 少1場 Gold令 Stage 4 原判 REJECT，但用戶明確接受噪音 trade-off。全場同式上線、保留 env rollback＋legacy immutable shadow；≥80 forward races rollback gate。 |
| [EXP-20261008-02](EXP-20261008-02-hkjc-top2-locked-reranker.md) | 2026-10-08 | HKJC | 鎖首兩名、ML重排第3–8位修正 Top-5 邊界 | **REJECT／ARCHITECTURE WITHDRAWN**：dev/terminal ranking 弱正、Top-5 hits SD −4.2%，但 Stage 4 證據不足；Top-2 lock 結構上保護 Good／Champion，唔代表整體變準，用戶拒絕 overfit 做法，零 live／shadow 改動。 |
| [EXP-20261008-01](EXP-20261008-01-hkjc-ranking-tail-stability.md) | 2026-10-08 | HKJC | 極端 horse-core／context 分歧作小幅封頂修正，減少每日一兩匹嚴重高估／低估 | **REJECT／方向正面但太弱**：340場；最佳 over-only Gold／Good 全窗零回歸，development Capture@5 +0.24pp、NDCG +0.00084，meeting Top-5 hits SD −2.8%；但 terminal 60場全部排序指標零差，Stage 4 `ranking_evidence_too_weak`，零 live 改動。  2026-12-10：有新資料，功效未知，未重跑；詳見重評。 |
| [EXP-20261007-04](EXP-20261007-04-hkjc-distance-component.md) | 2026-10-07 | HKJC | 同程性能唔應混入 class；拆出獨立低權重 component 並按 ST/HV refit | **STRUCTURAL KEEP／REFIT REJECT**：331場嚴格PIT；純拆 class terminal Good -2pp，8%/cap10 獨立 component 雖 walk-forward 六項全升，但 terminal Gold -2pp，兩者均 primary regression。採用 score/rank bit-identical 語義搬移：class 不再讀同程，原貢獻改為獨立可見 capped distance adjustment；唔聲稱績效提升。另修 direct orchestrator deploy 成功但只重發舊 snapshot。 |
| [EXP-20261008-07](EXP-20261008-07-hkjc-history-alignment-correctness.md) | 2026-10-08 | HKJC | 歷史按日期對齊、名次 0 唔當入位、退出馬唔再令 profile 錯位、DNF／退出分開、DH 解析 | **CORRECTNESS PROMOTE**：333 場配對 replay，236 匹輸入改變，33 場排名有郁；Gold／Good dev 同 terminal 完全 0 差，cohort 冇退步，leakage 0；10-07 R3 佳登照排第一。1,108 匹身份未能證明而棄權、18 場引擎拒絕（兩邊一樣）。未通過表現改善閘，唔聲稱已證實提升。 |
| [EXP-20261007-03](EXP-20261007-03-hkjc-full-history-distance-records.md) | 2026-10-07 | HKJC | 完整 horse-profile 歷史補回同程／同場同程／最佳距離 | **CORRECTNESS PROMOTE**：4,517 匹靜態掃描有 2,378 匹同程摘要少計較舊歷史；331 場 PIT A/B 消除 335 個錯誤 distance risk，terminal Gold／Good 完全不變，leakage 0；未通過表現改善閘，唔聲稱已證實提升。 |
| [EXP-20261005-01](EXP-20261005-01-hkjc-trainer-recency.md) | 2026-10-05 | HKJC | 沙田季初 trainer AUC跌幅最大；用90／180／365日半衰取代整季直接累加，trainer-only消融 | **LIVE REJECT／EARLY-SEASON SHADOW**：沙田草地dev71場＋terminal51場。90日dev Good −2.82pp、terminal −1.96；180日terminal −1.96，均REJECT。365日primary打和、NDCG dev +0.17／terminal +0.10pp但CI下界=0，新季39場零實質改善，唔上live。90日喺已見新季＋10/04方向較好，只凍結9–12月沙田草地前瞻shadow；HV/AWT/初出馬no-op，80場先review。 |
| [EXP-20261004-01](EXP-20261004-01-hkjc-season-aware-priors.md) | 2026-10-04 | HKJC | 新季賽果已存在但 stats／live priors／PIT loader 仍 hardcode 舊兩季；修正 current-season freshness、官方header路程／泥草還原、研究四元組 | **KEEP DATA REPAIR／WEIGHTS UNCHANGED**：生成7賽日／837 finisher rows，核心欄位零缺失；67場嚴格PIT A/B Gold／Good／Champion全部0差，只有Single −1.49pp CI [−4.48,0]。按§7保留正確性接線，唔稱改善；10月4日後 immutable snapshot 先係 forward improvement evidence。 |
| [EXP-20260928-10](EXP-20260928-10-hkjc-weight-race-shape-v3-prospective.md) | 2026-09-28 | HKJC | 將 shape→stability 2pp、HV draw＋PIT surface、及兩者 interaction 凍結做 forward arms | **ACTIVE PROSPECTIVE SHADOW／MAINLINE UNCHANGED**：A/B/A+B 已接入每次 pre-race immutable snapshot；賽後只從 snapshot hash驗證後同官方結果結算。A門檻120 active races；B/A+B各80跑馬地；達標亦只進 Stage-4 review，永不自動 promote。 |
| [EXP-20260928-09](EXP-20260928-09-hkjc-shape-coordinate-transfer.md) | 2026-09-28 | HKJC | race-shape 減權後，份額應該交去邊一個可信維度 | **REJECT_DEV／BEST SHADOW ONLY**：12/12 單維轉移 fail。最接近係 shape→stability 2pp：Good／Champion不變，capture@5 +0.97pp、recall +0.75pp且兩者 CI 全正，但少1場 Gold、只2/5時段守住 primary。terminal 未開，live 權重不變。 |
| [EXP-20260928-08](EXP-20260928-08-hkjc-race-shape-weight-profile.md) | 2026-09-28 | HKJC | 單獨掃描 race-shape 10–26%，其餘六維只按比例重配 | **REJECT_DEV／PARETO TRADE-OFF**：14% 三個 ranking metric CI 全正（capture +2.07pp、recall +1.93pp、NDCG +1.21pp），但少5場 Gold；連26%都少1 Gold、3 Good。7/7 fail，terminal 未開。減 shape 真係改善頭五排序，但會損害完整捕捉前三。  2026-12-10：有新資料，功效未知，未重跑；詳見重評。 |
| [EXP-20260928-07-HK](EXP-20260928-07-hkjc-refit-shrinkage-path.md) | 2026-09-28 | HKJC | joint refit 方向只行 10–50% 能否保住 primary | **REJECT_DEV**：10/10 fail；最細10%仍 Gold −1.23pp、Good −1.84pp，只有2/5 folds守住 primary。幅度越大 ranking 越好但 Gold 越差，terminal 未開。 |
| [EXP-20260928-06](EXP-20260928-06-hkjc-hierarchical-weight-refit.md) | 2026-09-28 | HKJC | 同時重估 7D 外層同 ST/HV race-shape 內部分量 | **REJECT_DEV**：修正 harness 後 baseline 3,972行逐行零差；outer／inner／combined 全部 Gold、Good回歸且只2/5 folds守住 primary。outer ranking 有改善但 optimizer 將弱 health 錯誤放大；inner Gold CI 全負。terminal 未開，零 live 改動。 |
| [EXP-20260928-07](EXP-20260928-07-au-ml-top4-constrained-rerank.md) | 2026-09-28 | AU | 鎖死 Matrix Top 4 成員，只用 XGBoost place probability 重排 Top 4 內次序 | **REJECT_RETROSPECTIVE／NOT SHIPPED**：dev 揀保守 `rank1_locked_place`（第一名亦鎖死），Gold／Champion 0.00pp，Good +1.28pp、Pass +0.58pp、4/5 folds Good 非負；舊 terminal Gold 0.00pp、Good +0.77pp、Pass +1.41pp，但 Good CI [−1.41,+2.96] 跨 0。低場地只得 0–19 場且方向互相矛盾，唔做 course override。ML 有弱正訊號但未有可採用證據，保持 Matrix。 |
| [EXP-20260928-05](EXP-20260928-05-hkjc-awt-transfer-evidence.md) | 2026-09-28 | HKJC | 未跑香港泥地馬用真正海外 Dirt／Synthetic，再用父系嚴格 PIT 子嗣 evidence fallback | **DATA REPAIR KEEP／MODEL UNRESOLVABLE・SHADOW ONLY**：修正 PDF parser 將香港本地往績誤標為海外、掉失 racecourse／surface 嘅 bug；Facts→Logic 而家保存所有馬父母系、結構化海外逐仗、海外 AWT fallback。惟 archive 只有 11 場 AWT；海外 Dirt/Synthetic coverage 3.70%，真正補到無本地 AWT 只 1 匹；父系 AUC 0.5037、hierarchy 0.5819 低過本地表面 0.5853。資料鏈保留，零 live ranking 改動，等 ≥30 場再重測。 |
| [EXP-20260928-04](EXP-20260928-04-hkjc-same-day-track-bias.md) | 2026-09-28 | HKJC | 用同日較早、同表面賽事頭三名早段位置識別即日偏差 | **REJECT／SHADOW ONLY**：320 場中 228 場可嚴格 PIT 啟用。正式 position arm 全樣本 Good +1.88pp [CI +0.31,+3.44]，但 terminal Gold／Champion 各 −2.17pp，capture／recall／NDCG 全轉負 → `primary_regression`。同日 draw arm亦冇 ranking CI 支持；官方結果冇 XW，未能量實際走疊。唔接 live 7D。 |
| [EXP-20260928-03](EXP-20260928-03-hkjc-race-shape-v2-ab.md) | 2026-09-28 | HKJC | 用 PIT 個別場地性能取代 race-shape 內錯方向 trip，並拆 draw／fit／trip | **全部 REJECT／跑馬地 follow-up shadow**：32 meeting／320場。唯一 eligible `surface_replaces_trip` 三個排序指標全樣本有正 CI（capture@5 +1.35pp、recall +1.16pp、NDCG +0.57pp），Good +1.25pp，但 dev Gold −1.09pp → Stage-4 `primary_regression`，唔上線。分場地揭示跑馬地 Gold 0、Good +0.87、NDCG +0.71pp CI 正；沙田草地 Gold −1.55pp。唔拆完整 7D；凍結「沙田照舊、只重建跑馬地 race-shape」作未來 prospective shadow。 |
| [EXP-20260928-01](EXP-20260928-01-hkjc-surface-shape-ml.md) | 2026-09-28 | HKJC | 個別場地性能、同場同程、race-shape component、沙田／跑馬地拆公式、ML 必要性 | **RESEARCH PASS／PRODUCTION HOLD**：嚴格 PIT surface-quality coverage 88.05%，19/19 folds 正；現有同場同程僅 16.54% coverage、係數 3/19 正，直接 bonus REJECT。draw 19/19 正；fit 近零；trip 1/19 正。官方 7D ML 亦將 race-shape 27.37% fit 到 20.03–21.73%，但整體 primary 較差所以唔抄權重。完整 ST/HV split 四項全較 pooled 差；保留共用 7D＋場地子公式。已接 surface evidence 入 Facts→Logic shadow，未入分。 |
| [EXP-20260928-02](EXP-20260928-02-au-matrix-ml-scale-rerun.md) | 2026-09-28 | AU | 語料比上次多一倍，重跑七維 Matrix refit 同完整 ML／Hybrid | **KEEP CURRENT MATRIX／ML RESEARCH ONLY**：ML 可用場次 1,406→2,853。Matrix 共識候選 dev Gold −0.16pp，REJECT。XGBoost 獨立模型 dev／terminal Gold、Good 全負。50% Hybrid terminal Good +1.16pp、Pass +3.08pp、Top-3 +0.64pp，5/5 舊 selection score 正，但 dev／terminal Gold −0.26／−0.13pp，Gold CI [−1.67,+1.67]、Good CI [−0.77,+3.08]，Stage 4 REJECT。修正 ML harness 兩個 bug：constant-rank learning curve crash，同舊 promotion gate 漏咗 canonical Gold／Good no-regression。低場地 terminal 0–19 場，UNRESOLVABLE；零 live 改動。 |
| [EXP-20260927-04](EXP-20260927-04-hkjc-course-style-ab.md) | 2026-09-27 | HKJC | 場地適性、rail×distance 欄位先驗、沙田／跑馬地拆公式、低準確度預測跑法 | **預測跑法 REMOVE／完整公式 NO SPLIT**：247 場 PIT A/B；只移除今仗跑法預測及信心修正 Gold 0.00pp、Good +0.40pp、NDCG +0.15pp，零顯著退步；連歷史真實走位一併剷走 Gold −2.83pp CI 全負，故保留歷史 PI／內外疊。同場同程直接加分 Good −3.24pp CI 全負，REJECT。rail 連續版 Min +1.21、NDCG +0.49，但 Good −0.40 且 CI 跨零，SHADOW ONLY。另修 AWT 名稱不一致令 456 匹同場同程全零；暫維持共用7D＋venue-specific component。 |
| [EXP-20260927-03](EXP-20260927-03-hkjc-rail-position-venue-shadow.md) | 2026-09-27 | HKJC | 跑馬地 rail×距離×檔位／走位，同沙田、跑馬地是否需要兩套完整公式 | **資料修復 KEEP／模型 SHADOW ONLY**：rail dataset 21,760 runners、1,755場、181 meeting，完整度 99.4%。跑馬地C欄1400–1650m外檔9+收縮後只 −0.5pp（A −7.4、B −5.4、C+3 −2.7），但C欄短途外檔仍 −6.4pp，證明要 rail×distance，唔係「C欄一律利後追外檔」。暫不拆兩套7D：現行 race-shape 已按場地分 component，舊 PIT 12個 venue ranking arm 全不過閘；保持共用7D＋venue component shadow。另修逐馬 incident、弱項 theme、退出馬 gate、中文班次標準時間。 |
| [EXP-20260927-02](EXP-20260927-02-au-pit-speed-and-venue-audit.md) | 2026-09-27 | AU | PIT WinningTime 速度＋低表現場地審計 | **PROMISING／SHADOW ONLY**：2,081 場、23,297 場 prior-only 標準；固定 `global_add k=.5` Gold +0.43pp CI [+0.05,+0.86]、Good +0.48，08-17 後高覆蓋期 Gold +0.71 CI [+0.14,+1.35]；rank4/5 swap 冇效。Kalgoorlie／Ballarat Synthetic／Randwick／Caulfield 同日調整仍低，但每個只得 4–7 日，唔做 venue override。09-28 喺 prospective outcome 仍為 0 場時按 paired/date-cluster power 將盲測門檻由 1,000 修正為 2,000 場；09-29 喺 71 場且 outcome 仍封存時接入自動 Stage 4＋immutable candidate gate。通過可準備候選 release，但 merge／activation 必須 `/approve SHA`；零 live 改動。 |
| [EXP-20260927-01](EXP-20260927-01-au-registered-retests.md) | 2026-09-27 | AU | `speed_fig_best3`／`class_score` 預註冊重測到期 | **speed REJECT**：修正 stale meeting-ID 語料同拆賽日 split 後，2,090 場完整賽日 A/B；最佳 k=0.5，terminal Gold +1.17pp 但 Good −0.23pp、winner@3 −0.23pp、t3prec −0.23pp，唔上線。**class_score OBSOLETE／NOT SHIPPED**：乾淨語料已 2,095 場，但原 scratch harness 從未入 git，且候選依賴嘅 display gain 已退役；如再追要按現行架構另開預註冊實驗。 |
| [EXP-20260912-01](EXP-20260912-01-hkjc-standard-times-refresh.md) | 2026-09-12 | HKJC | 官方標準時間表由 2025-08-26 刷新至 2026-08-25 | **KEEP（§7 正確性修正，非表現改善）**：21 meeting／200 場／2,269 匹同場同馬 replay；Gold、Good、capture、recall 全部零差，只有 3 場 top-5 次序／邊界有變；dev NDCG −0.034pp、terminal 零差。歷史回套有時間穿越，只作敏感度檢查；另發現中文班次跌落 C4 fallback，留待獨立實驗。 |
| [EXP-20260904-01](EXP-20260904-01-au-trial-reallocation.md) | 2026-09-04 | AU | 試閘分準過兩個攞 36 倍權重嘅 leaf —— 應唔應該搬位？ | **REJECT（terminal primary 回歸）**：`trial_score` AUC 0.5587／98.6% 覆蓋，但傳導率 0.0070 對 preparation／fit 嘅 0.2524。三個固定配置：由 `pace_figure`（AUC 0.5714）手上攞份額一定蝕（a25 gold −0.65、a50 −0.36，dev 即停）；同 `preparation`（0.5466）各佔一半（b50）**dev 五個指標全正**（gold +0.65）→ 開一次 terminal → **gold −0.99 符號反轉**，頭5位 AUC +0.000033 CI [−0.0047,+0.0049]。四個指標 terminal 仍正但 primary 規則唔准換尺。**第五次確認重配份額過唔到 holdout** |
| [EXP-20260903-03](EXP-20260903-03-au-trial-signal-rebuild.md) | 2026-09-03 | AU | 試閘訊號重組：時間、影片、密度雙計 | **三個候選全部零差；根因係傳導率**：`trial_score` 每 1 分只值 **0.0070** 綜合分（全幅 44 分 = **0.31 分**，細過最擠迫場次頭三分差 0.84），而同一件證據放 `preparation`／`fit` 係 **0.2524**（36 倍）。T1 試閘時間改場內相對令覆蓋 1.43%→25.1%、3,196 匹分數變，但 dev 1,384 場只有 **4 場** top-4 有變、兩個 primary 0.000；T2 剷六個影片項（全語料只發放 12 次，因為 77,336 條試閘行得 15 條有評語）只動 2 匹；T3 解密度雙計（+2.0 值 0.014 vs +3.38 值 0.853，60 倍不對稱）動 4,370 匹但 top-4 只變 6 場。**冇開 terminal**（§6 功效前置：4/1,384 唔可能喺 507 場出到資訊性證據）。未試方向：把試閘時間放入 preparation |
| [EXP-20260903-02](EXP-20260903-02-au-prize-column-corpus-repair.md) | 2026-09-03 | AU | 「班次水平調整」喺評估語料熄咗 12 個月 | **KEEP（§7 正確性修正，非表現改善）**：`horse_prize_level` 讀嘅 Facts 獎金欄 2026-07-31 先寫，**2025-08→2026-07 有施加率 0.0%**（2026-08 起 95%）。Live 冇壞（09-03 實測 90.7–94.7%），壞嘅係語料 → 每次回放喺 dev 窗評緊一個同 production 唔同嘅模型。Formguide 逐仗獎金 100% 仲喺度，回填 51,035 行。dev gold −0.150pp / good位 +0.674pp → **過唔到候選閘**；§7 bootstrap 兩個 primary CI 跨零、18 個 cohort 冇一個 CI 全負；大馬群 good位 13+ 匹 +2.55pp [+1.09,+4.73]。⚠️ terminal 零差係因為嗰個窗本身已有欄位。順帶：矩陣 refit 喺修復前後都 REJECT（修復前嗰次尺本身錯，唔算數）|
| [EXP-20260903-01](EXP-20260903-01-au-class-tier-and-dead-multiplier.md) | 2026-09-03 | AU | 班次水平調整：死咗嘅近績班次乘數，同 metro／country 折算 | **K1 REJECT／K2-K4 測唔到**：`_form_score` 個班次乘數由來冇讀到逐匹馬班次（`entry["class"]` 唔存在），**1,980/1,980 場全場同一個值**；但剷走佢 dev gold −0.225pp、good位 −0.973pp → 意外行為要保留，改註釋唔改行為。三個真正加班次資訊嘅候選靠 `source_race_class`，而該欄 2026-08-25 先加、backfill 唔到：**dev 51,474 行 0% 覆蓋、terminal 50.9%** → K2/K3 喺 dev 同 K1 逐匹一樣、K4 dev 零變化。唔係 REJECT 係測唔到；terminal 冇開。約需再等 42 個賽日 |
| [EXP-20260902-07](EXP-20260902-07-au-matrix-followthrough.md) | 2026-09-02 | AU | 移除尾段倍率、拆備戰訊號、班次／跑道／賽績線獨立測試 | **結構重整，非效能提升**：`MATRIX_DISPLAY_GAINS` 同 `MATRIX_ABILITY_SCALE` 併入單一組合係數，矩陣分唔再喺尾段放大；試閘密度由人馬配搭拆成獨立「試閘備戰」維度（係數 0.25244，唔係新加權）。1,822 場 terminal Gold／Good／Pass／Champion／winner@3／top3 precision **全部零差**，Stage 4 判 `REJECT / ranking_evidence_too_weak` —— 呢個係用戶要求嘅結構交付，唔可以扮 PRIMARY_WIN。其餘五項（P 刪 −4、S 跨跑道 PQ、L 逐仗獎金班次、F 賽績線 proximity、T 擴大試閘配搭）**dev primary 回歸，全部不採用**。Sunburnt Country 仍第 2；新增有日期嘅 `AU_FORMLINE_EVIDENCE` 來源保存 |
| [EXP-20260902-06](EXP-20260902-06-au-matrix-feedback.md) | 2026-09-02 | AU | 矩陣去重、冠軍馬群修正與 Sunburnt Country 轉場問題 | **C 本機 KEEP／RANKING_WIN**：1,822 場，冠軍按出馬數收縮；terminal Gold／Good 各 +2/512（CI 跨零），排序有支持，功效過濾後仍過閘。其餘四個確切編碼 dev primary 回歸；賽績線移除 22% 近績、修 Metro 名單／部分記錄上名率／解說。Sunburnt 仍第 2，草地轉換問題未解。已於 `6b97eea1808c` 發佈、merge 並 activate（2026-09-03） |
| [EXP-20260902-09](EXP-20260902-09-au-preparation-cycle.md) | 2026-09-03 | AU | Gunroom 復出週期識別、休前近績／PQ 可信程度 | **週期修正保留，三個評分候選 REJECT**：dev 1310 場各有 primary 回歸，terminal 未開；Gunroom 是休 239 日後第二仗，距上仗 14 日；未發佈 |
| [EXP-20260902-08](EXP-20260902-08-au-bacetti-performance-quality.md) | 2026-09-02 | AU | Bacetti 高估與表現質素分是否噪音、定磅條件識別 | **PQ 刪減 REJECT／條件識別修正保留**：全移除 terminal Gold -2.3438pp；定磅修正 Gold +2/512、Good 持平，走正確性條款；Bacetti 仍第三，未發佈 |
| [EXP-20260902-05](EXP-20260902-05-au-settle-position-feature.md) | 2026-09-02 | AU | 步速圖 + 跑法 + 賽道幾何 夾埋落到排名 | **REJECT**：覆蓋修好之後預測起步位覆蓋 **92.5%**（原本 38.8%）、場內 AUC **0.5416**、對模型 ρ 只有 **+0.147** —— 三樣都好過大部分現有 leaf，但 dev 十五個配置 `gold` **從未改善**（最好 +0.12pp = 867 場之中 1 場，k 一大就跌）；`x_straight` 同 `plain` 逐格一樣，再次確認幾何冇交互。terminal **冇開**（gold CI 半寬 ±4.9pp，分唔到 +0.12pp）。`au-feature-set-is-saturated` 第三次獨立確認：今次唔可以再推說「覆蓋唔夠」或「唔夠準」。留低一個未試方向：重測場級 `_pace_bias_adjustment` |
| [EXP-20260902-04](EXP-20260902-04-au-settled-position-cascade.md) | 2026-09-02 | AU | 跑法證據覆蓋率低係我哋讀錯欄位，唔係 Sportsbet 冇數據 | **正確性修正 KEEP／候選 REJECT**：Sportsbet 由 **2025-11** 起唔再喺 ≤1200m 出 `@Settled`（94.1%→51.9%→**0.6%**），而 `@800m` 一直 91–98%。我哋只讀前者 → 2026 短途起步位 **0.3%**、PI **0.2%**，但「段速質素」欄照樣 100% 有值。改 `Settled→800m→400m`（80,523 條實測：≤1200m 平均差 −0.00、標籤一致 **99.9%**），跑法證據覆蓋 **27%→76%**。891 場 A/B：gold dev +0.000 / terminal −1.961 [−6.863,+2.941] → `REJECT/primary_regression`，但 terminal CI 半寬 ±4.9pp 分唔到嘢；配對全體 gold −0.22 [−2.81,+2.24]、good位 +1.01 [−1.80,+3.82]，四個馬匹數 cohort **冇一個 CI 全負** → 行合約 §7 |
| [EXP-20260902-03](EXP-20260902-03-au-official-speedmap-wired.md) | 2026-09-02 | AU | Sportsbet 有冇自己嘅步速預測？值唔值得攞嚟顯示同分析 | **修正 + 駁線 KEEP**：官方 `Speed Map — Predicted settling positions` 存在，但 (a) `parse_speedmap` 喺 **836/836** 個 cache 頁都錯（頁面有兩款版面，舊 regex 只識一款，撞正另一款就每匹平移一格兼靜靜丟咗預測跑最尾嗰匹；fixture 只寫咗一款所以測試一直綠），(b) `write_meeting()` 由來冇收過 `speedmaps=` —— **11,356 行 `SpeedPos:` 全部係 `-`**。兩樣都修咗，日常抽取加 `warm_speedmap_pages`（cache-only 駁線、零額外請求；暖 cache 一場一版，可 `WC_AU_SPEEDMAP=0` 熄）。接返量 353 場：官方 ρ **+0.241** vs 我哋 **+0.443**（單論準確度我哋贏，舊結論企得住），但**兩者 ρ 只有 +0.005 —— 近乎正交**；30/70 混合喺未碰過嘅 holdout（106 場）**+0.063 CI [+0.023,+0.102] ✅**。⚠️ 係步速圖層嘅改善，唔係排名層 |
| [EXP-20260902-02](EXP-20260902-02-au-run-style-single-source.md) | 2026-09-02 | AU | 跑法收成單一 Sportsbet 來源、剔走預設守中之後，落得到排名 | **正確性 KEEP／排名 REJECT**：剷走三條假來源（`race_shape_summary`、facts token 掃描、由**檔位**砌出嚟嘅 `expected_position`），預設守中拆成 unknown/mixed/實測三態，速度圖加 `unclassified`；golden 冇郁。排名 A/B 用 canonical Stage 4 v2 重判（初版用咗自己發明嘅 fold 閘＋兩個唔喺合約嘅指標，已更正）：dev Gold **+0.57** / Good **+1.15** 且五個 cohort 全部唔倒退，但 terminal 兩個 primary 都調轉（**−0.68 / −1.35**）→ `REJECT / primary_regression`；⚠️ terminal 只有 ~150 場、CI ±3.4pp，係「證明唔到」唔係「有害」，登記 shadow 重測。順帶：`run_style_bonus` (w=5.2) **由來冇 fire 過** —— 走位跑法欄 26,381 行 100% `-`，因為 Sportsbet 冇賽評（60 個 cache 頁 0 個有），已剷走 |
| [EXP-20260902-01](EXP-20260902-01-au-track-geometry-and-run-style.md) | 2026-09-02 | AU | 賽道幾何（短直路利前置）× Sportsbet 跑法 有獨立資訊，可以落到排名 | **幾何 REJECT**：三個切法（全場 0.5149→0.5140、top-4 0.5128→0.5037、有證據 0.5489→0.5423）加咗直路之後全部**變差**；檔位 × 緊度 0.5106→0.5106 一模一樣；cohort 唔單調，唯一顯著嗰格就係樣本最多嗰格。**幾何修正本身 KEEP**（14,727 行印緊 Canterbury 嘅數、6,227 行冇數，已改為兩來源生成，85/96 場地）。**順帶發現**：剔走「證據不足預設守中」之後跑法 AUC **0.5489 [0.5241,0.5781]**、對模型 ρ 只有 +0.079，而 race_shape 退役後跑法喺排名權重係零 —— NEEDS MORE TESTING |
| [EXP-20260826-09](EXP-20260826-09-tennis-corpus-and-tier-gate.md) | 2026-08-26 | Tennis | Tennis prop 帳面 +2.86% ROI 係真績效；match-winner 冇落注係因為冇機會 | **兩個都係假**：70% 語料係賽果出咗之後才評分（08-10 一個 run 寫咗三個月），證實賽前 291 注 ROI **−23.38%** CI [−33.92,−12.65]，而利潤全部喺「量唔到幾時寫」嗰 1,392 行（+11.74%）。修：`is_point_in_time` 三態 + upsert 守衛（排程一直喺開賽後 0.3–144 鐘覆蓋賽前價，45.7% 中招）。match-winner 加 tier allow-list（必須傳 level，26 個賽事「名」係外部 id）。短賠熱門 **NOT SHIPPED**（CI 跨零，抽水逐段一樣 ~1.072 所以唔係書商冇落力）。跨盤不一致 **結構性 REJECT**（中位分歧只係抽水 0.20×）。**08-27 續**：排名覆蓋率低唔係「ITF 冇排名」，係七個 500 上限（四個喺 parser 入面）＋ 合併掉咗 `current_rank`；ITF 21.0%→**49.2%**，順手關掉一條 19.0% 嘅前視路徑。順手：`feature_snapshots` 冇 retention，1.9GB→1.1GB |
| [EXP-20260825-04](EXP-20260825-04-au-proven-class-overlay.md) | 2026-08-25 | AU | 高班次只有在當仗實際表現好時才應當成排名實績 | **USER-ACCEPTED EXPERIMENTAL KEEP**：dev +0.00305、4/5 folds 非負、holdout +0.00301，但 CI [-0.00066,+0.00680] 跨零；Gold +0.78pp、Good +0.23pp，用戶明確接受不確定性後啟用及向前監測 |
| [EXP-20260825-03](EXP-20260825-03-au-exact-class-performance-proof.md) | 2026-08-25 | AU | Sportsbet 精確歷史班次應否按該仗實際表現轉成「高班證明」signal | **PROMISING／暫不 ship**：鎖定 proven-class 候選 dev/holdout AUC 均 +0.0030、Gold +0.78pp、Good +0.23pp，但 holdout CI [-0.0007,+0.0068] 跨零；R2 Lovecats仍第8、DDE/Zubba仍第2/3 |
| [EXP-20260825-02](EXP-20260825-02-au-exact-class-pace-reliability.md) | 2026-08-25 | AU | Sportsbet 原始班次 transport 及低班次 race-level PacePerf 收縮可否修正 R2 | **Correctness KEEP／scoring REJECT**：保存 53,142 個原始班次 label 作 evidence；class_form dev/holdout 點估計正，但 holdout CI [-0.0043,+0.0082] 跨零，Lovecats仍第8、DDE/Zubba仍第2/3 |
| [EXP-20260825-01](EXP-20260825-01-au-poor-trial-pace-wet-interaction.md) | 2026-08-25 | AU | 已觀察差試閘時，正面 PacePerf／wet 應否收縮，令 Clear Proof 入 R1 Top 2 | **REJECT**：PF-half、wet-half、兩者合用喺 dev 頭5 AUC 全部精確 0；三者雖都令 R1 排成 Isawyou／Clear Proof／Gunroom，但 holdout 不開、唔准用單場答案上線 |
| [EXP-20260824-05](EXP-20260824-05-au-data-semantics-full-scan.md) | 2026-08-24 | AU | 全鏈掃描 Sportsbet→Facts→Logic→score→deploy 有冇語義錯、runner misalignment、leakage；Aeliana 試閘缺名次必修 | **Correctness KEEP／權重不變**：修 8 類問題；63,515 個完整 finish 100% 合法，active runner 5,239/5,239 對齊；trial 修正只改 12/1,411 場，Gold 不變、Gold Strict +0.071pp，holdout AUC 打和 |
| [EXP-20260824-04](EXP-20260824-04-au-winner-margin-semantics.md) | 2026-08-24 | AU | Sportsbet 頭馬勝距被當輸距；修正後需否重 fit | **Correctness KEEP / refit REJECT**：R9 恢復 Autumn Glow／Sheza Alibi Top 2；整體 Good -0.28pp、Pass +0.14pp；refit holdout AUC -0.0025、CI [-0.0062,+0.0012] |
| [EXP-20260824-03](EXP-20260824-03-au-sportsbet-pace-attribution.md) | 2026-08-24 | AU | Sportsbet race-level L600 只計正式賽輸距 ≤3L，會否變成較可信嘅逐駒 PacePerf | **REJECT**：holdout 頭5 AUC +0.0035、CI [-0.0040,+0.0110]；Pass / winner@3 -1.37pp；Randwick R1 Gunroom 仍第1、Clear Proof 反跌第3 |
| [EXP-20260824-02](EXP-20260824-02-au-prep-evidence-volatile-rail.md) | 2026-08-24 | AU | 休後狀態 × 證據厚度 × wet/pace 高波動支持可否只降 Gunroom 型首選 | **REJECT** — R1 可修成 Clear Proof／Isawyou／Gunroom，但三條件 dev 只觸發 1 場；較闊「休後＋高波動」holdout 頭五 AUC +0.0006，95% CI [−0.0003,+0.0016] 跨零 |
| [EXP-20260824-01](EXP-20260824-01-au-post-spell-poor-return.md) | 2026-08-24 | AU | 長休後復出未上名、短期內再跑應扣分（Gunroom 個案） | **REJECT**（holdout 頭五 AUC +0.0011，95% CI [-0.0012,+0.0036] 跨零）；撤回不完整 archived Logic 得出嘅「第1→第4」說法；另修正 reflector 將部分賽果誤當完整名單嘅排名污染 |
| [EXP-20260823-04](EXP-20260823-04-au-partnership-trainer-lookup.md) | 2026-08-23 | AU | 合夥練馬師名解析失敗（用戶提問觸發） | **KEEP** — 根因係 `&amp;` 冇 unescape 令 `amp` 留喺 key；合夥名成功率 **0% → 100%**，佔 runner 5.8% |
| [EXP-20260823-03](EXP-20260823-03-au-l600-standard-table.md) | 2026-08-23 | AU | L600 標準表向上取整（33.1% pf_runs 中招）＋ 41 處非單調條目 | **KEEP**（Gold +1.06 ✅、walk-forward 3/3 從未負）；試閘按生涯仗數條件剔走 **REJECT**（越剔越蝕）|
| [EXP-20260823-02](EXP-20260823-02-au-going-specific-overlay-and-pace-perf.md) | 2026-08-23 | AU | 濕地 overlay 按今日地況分離；pace_figure 多個明顯缺陷應該修得到 | 濕地分離 **KEEP**（Gold +0.62 ✅）；pace_figure 七個修法 + 三個分層 **全 REJECT**（佢係模型唯一正交輸入，ρ≤0.13）|
| [EXP-20260823-01](EXP-20260823-01-au-correct-gold-retest.md) | 2026-08-23 | AU | 08-22 全日用錯 `gold` 定義（用咗「頭馬喺 top-4」而唔係「真前三全部喺 top-4」）；用正確定義重測 | **REJECT ×10**（「gold 升」嘅好處全部消失，幾個變顯著蝕）；`--obj place` **KEEP**；負磅加法版 NEEDS MORE TESTING |
| [EXP-20260822-04](EXP-20260822-04-au-thin-evidence-rail.md) | 2026-08-23 | AU | 單一 leaf 預設影響量唔到，但**多因子計數**量得到：首選唔應該由「冇證據」撐起 | **KEEP**（首選上名 +1.70pp [+0.15,+3.36]✅、首選頭馬 +1.39✅、四個上名指標結構上零成本；10 個變體冇一個贏）|
| [EXP-20260822-03](EXP-20260822-03-au-refit-and-wet-overlay.md) | 2026-08-22 | AU | 名次修好後重 fit 權重可收返綜合打和；濕地 overlay 值得獨立審視 | **NEEDS MORE TESTING**（603 場冇 power；overlay 五個修法全打和）|
| [EXP-20260822-02](EXP-20260822-02-au-late-fade-scoring.md) | 2026-08-22 | AU | 末段跌位（PI）落到排名分可修 Gunroom 型個案 | **REJECT**（ρ +0.26 對全模型；安全欄符號逐 rank 調轉）|
| [EXP-20260822-01](EXP-20260822-01-au-unplaced-run-placings.md) | 2026-08-22 | AU | 未上名嘅仗名次被讀成輸距，一律當中性 60，令「末段跌位」結構上冇得表達 | **KEEP**（5 個 leaf 顯著變好、無倒退）；⚠️ 08-23 補：`finish` token 嘅 cache 回測無效（頁面封頂 10 條，賽後抓取令歷史被截 7.5%），排名效果只能向前量 |
| [EXP-20260821-06](EXP-20260821-06-au-race-shape-contribution.md) | 2026-08-21 | AU | `race_shape` 回測價值大部分係檔位矩陣洩漏造成 | **KEEP**（污染界線改正為 08-09；真乾淨 403 場 6/7 指標升）|
| [EXP-20260821-05](EXP-20260821-05-audit-followup-fixes.md) | 2026-08-21 | AU+HKJC | 審計後續：`racing_data_health` AU 分支每匹馬報 3 個假警報（test 自己鎖死個 bug）、場數指標加馬群分層、退役工具加閘、長期紅 test 修好 | KEEP |
| [EXP-20260821-04](EXP-20260821-04-au-draw-field-size-scaling.md) | 2026-08-21 | AU | 按馬匹數縮放檔位修正（實測訊號 5-8 匹 1.6pp vs 12-14 匹 10.7pp）可改善排名 | **REJECT**  2026-12-10：有新資料，功效未知，未重跑；詳見重評。 |
| [EXP-20260821-03](EXP-20260821-03-au-pace-map-gradient.md) | 2026-08-21 | AU | `race_shape` 場內 SD 低係因為 `pace_map_score` 係 4 級階梯；階梯粒度啱，但修正幅度冇按馬匹數縮放 | 診斷完成（候選見 EXP-04 → REJECT） |
| [EXP-20260821-02](EXP-20260821-02-au-gain-weight-joint-refit.md) | 2026-08-21 | AU | 重擬顯示尺 gain 並同步重 fit 權重，可令權重＝影響力並救活「啞」維度 | **REJECT（兩個候選）** |
| [EXP-20260821-01](EXP-20260821-01-au-archive-corpus-blindspot.md) | 2026-08-21 | AU | `Archive/` 令 49.1% 已評分場次對所有評估工具隱形；stale-baseline 警告本身係假警報 | 待決定 |
- [EXP-20260826-01](EXP-20260826-01-au-pace-perf-distance-crossover.md) — AU pace_perf：PF 同段速嘅判別力隨距離對調（>1600m 段速贏 +0.0589 ✅），但落到排名量唔到，NOT SHIPPED
- [EXP-20260826-02](EXP-20260826-02-au-pace-perf-weight-reverification.md) — AU pace_perf 權重重新驗證：五種量法都唔支持調低，兩次重 fit 反而想調高，保持 0.12205（REJECT）
- [EXP-20260826-03](EXP-20260826-03-au-randwick-0822-review-fixes.md) — 0822 Randwick 十場覆核：pace_perf display gain 喺污染語料上 fit（已修，排名不變）、weight_score 降班 nudge 方向調轉（已修）；兩個我自己量錯嘅發現已撤回
- [EXP-20260826-04](EXP-20260826-04-au-new-data-and-retired-dimensions.md) — WinningTime 速度評分（過 fold 閘、主裁判九個配置全部跨 0，覆蓋只 25%，已登記重測）；form_line / race_shape / sectional 三個退役維度復活全部失敗
- [EXP-20260826-05](EXP-20260826-05-au-backfill-draw-unused-leaves-hkjc.md) — 補抓唔可行但揾到結果 CSV `Time` 欄死咗；檔位真但太細；18 個 leaf 得 9 個入排名，class_score 最接近過閘；同 HKJC 逐維度對照
- [EXP-20260826-06](EXP-20260826-06-au-class-score-revival.md) — class_score 復活：乾淨語料七個測試 dev 全部正但 holdout 跨 0；全語料三個「過閘」係喺污染資料上 fit gain 嘅產物，REJECT + 登記重測
- [EXP-20260826-07](EXP-20260826-07-au-gear-change-signal.md) — 配備變更：抽取層完全冇攞；OFF FIRST TIME −3.86pp 顯著，但同 form_score 重複（59.83 vs 62.10），排名唔過閘。建議抽落嚟出報告
- [EXP-20260826-08](EXP-20260826-08-au-market-price.md) — 市場價：賽前 WinOdds AUC 0.7332 vs 模型 0.6665，加落去每個 k 都過閘（Pass +3.35pp）；但最佳混合 w=0.0，模型貢獻係零。等 methodology 決定
- [EXP-20260826-09](EXP-20260826-09-tennis-corpus-and-tier-gate.md) — Tennis 績效係事後回填（證實賽前 ROI −23.38%）；排程喺開賽後覆蓋賽前價；match-winner 補 tier 閘；短賠熱門未夠 power；跨盤不一致結構性 REJECT；排名七個 500 上限已修（ITF 21%→49.2%）
- [EXP-20260831-01](EXP-20260831-01-au-low-hit-race-filter.md) — 低命中場次識別得到（出馬數 AUC 0.6583，分桶 3.4%→24.7% 單調），但跳過佢哋令 ROI 由 −6.0% 變 −6.9%；完全 miss 率同 ROI 方向相反，真正蝕錢係中間帶 10-11 匹 / 大熱 $3-4.5（REJECT）
- [EXP-20260831-02](EXP-20260831-02-au-composite-collapse-cohort.md) — 我哋 miss 嘅場次唔係更難：市場 AUC 兩組相同（0.7278 / 0.7281），但我哋由 0.6681 跌到 0.6193；24.3% 場次六維合成同單一 leaf 打和，換 #2 亦無效（上名馬排位近乎平坦）。診斷完成，兩個候選未試
- [EXP-20260831-03](EXP-20260831-03-au-pace-figure-teardown.md) — pace_figure 拆解：12 個支援欄位得 1 個有數據（其餘係 Racenet 死 code），量緊「跑過嘅賽事幾快」唔係「本駒幾快」；喺失效 cohort AUC 0.5126（擲毫）而佔 11.49% 權重；個體化候選 B +0.0598 AUC [+0.0504,+0.0688] 但正交性由 0.103 跌到 0.418 —— 未行排名 A/B，未上
- [EXP-20260831-04](EXP-20260831-04-au-pace-figure-rebuild-gate.md) — 個體化 pace_figure 過閘：leaf 層 +0.0598 AUC 但排名層淨得 +0.0010，holdout CI [−0.0049,+0.0066] 跨零；ablation 顯示重配權有害（W 全負 [−0.0110,−0.0014]）；要 59,000 場語料先分得開，結構上驗唔到。NOT SHIPPED，patch 已存
- [EXP-20260831-05](EXP-20260831-05-au-pace-figure-individualised-shipped.md) — **SHIPPED**：個體化 pace_figure（dev +0.0027 [+0.0002,+0.0054]、8/8 次要指標正、零退步）＋ **合約修訂**：14 個 leaf 有 11 個「完全剷走」都細過閘門門檻，加咗功效前置條件同 UNRESOLVABLE 判決
- [EXP-20260831-06](EXP-20260831-06-au-handicap-weight-adjusted-rating.md) — 讓磅補償 **UNRESOLVABLE（已更正，原判 REJECT 係錯測試）**：場內 corr(rating,負磅) 0.884 但斜率只 0.389 kg/pt（慣例 0.5）＝補償不足，所以 raw rating AUC 0.6002 有料而「well in」殘差 0.4989 係擲毫；掃 λ 最佳 0.1 只贏 +0.0002
- [EXP-20260831-07](EXP-20260831-07-au-winningtime-speed-index-retest.md) — WinningTime 速度指數重測：單獨 AUC 0.5872 有料，但加落排名 dev/holdout 對最佳 k 唔一致；根因係 pace_figure 個體化（同日上線）令 ρ 由 +0.271 升到 +0.418，重疊咗。NOT SHIPPED；示範「上一個改動會改變下一個改動嘅正交性」
- [EXP-20260831-08](EXP-20260831-08-au-wet-overlay-prior.md) — 濕地 overlay prior 0.5 → **0.3758**（匯總實測；註釋嗰句「~0.496 measured」四種計法都重現唔到）。舊 prior 令跑到群體平均率嘅馬被罰，濕地經驗越多罰越重（40 場 −1.68）。作**正確性修正**上線（冇過表現閘，每刀 ≥0 或噪音級）。**拆軟地／重地 REJECT**（每格都差過單一值）。順帶揾到 golden 冚唔到兩個 overlay
- [EXP-20260831-09](EXP-20260831-09-au-unused-leaves-retest-and-sportsbet-sectionals.md) — 九個未入排名 leaf 喺新配置下重測，全部 CI 跨零（NOT SHIPPED）；**另附一個已撤回嘅「發現」**：我report 過 `Sectionals 600m` 係逐駒值且冇 parse —— 兩樣都錯（分組鍵用 Winning Time 撞名；用 (場地,日期,場次) 重驗 276 場 0.0% 唔同；而且佢一直經 `_l600_delta` 餵緊 pace_figure）
- [EXP-20260831-10](EXP-20260831-10-au-no-evidence-neutral-point.md) — 「冇證據」中性點 **REJECT**：三個 leaf 反推到 50.8/54.2/49.4（而家當 60），但落到排名冇收益、form_score 單獨做全語料 [−0.0020,−0.0001] 顯著負；原因係證據厚度安全欄已經喺排名層處理咗，改分值等於重複計
- [EXP-20260831-11](EXP-20260831-11-au-adopt-stage4-v2-rejudge.md) — **採用 Stage 4 v2 判決規則**（Kelvin 決定）並重判今日十個候選：冇一個 REJECT 被推翻，而個體化 pace_figure 由「證明唔到」升級為 **PRIMARY_WIN**（gold holdout +2.99pp [+1.00,+5.19]）；合約加第 7 節「正確性修正」類別
- [EXP-20260831-12](EXP-20260831-12-au-rejudge-past-candidates-and-trial-time.md) — 新尺重判 22 個過往候選：**冇一個翻案**（四個更清楚有害）；GBM 教科書級過擬合（gold dev +10.48pp / terminal −2.59pp）；重配權第四次 REJECT；**試閘名次贏時間**（0.5571 vs 0.5197／0.5496）—— 試閘唔盡全力跑，個體化救唔到
- [EXP-20260831-13](EXP-20260831-13-au-barrier-is-prescratching-draw.md) — 檔位一直係退出前原始抽籤（對真值 47.4%，密集排位 99.3%）；語料 CSV `Barrier` 2026-08 覆蓋 0%＋`isdigit()` 拒 `"2.0"` = 偏差表主 CSV 讀 0 行；修完 cell 161→558、cascade global fallback 43.5%→15.4%；**排名零變化**（race_shape 零權重）
- [EXP-20260831-14](EXP-20260831-14-au-race-shape-revival-and-conditional-weights.md) — 修好檔位之後 race_shape 復活仍然 REJECT（5 個 k 全負）；距離交互作用真實（trial >1800m AUC 0.5014、sectional 0.5754）但條件式候選 UNRESOLVABLE（>1800m terminal 只 47 場）；**分層 AUC ≠ 該層邊際貢獻**（中和 trial 令子集 21.3%→18.5%）
- [EXP-20260831-15](EXP-20260831-15-au-market-gap-is-orthogonal-information.md) — 市場 gold 26.0% vs 我哋 18.7%；我哋單調地低估大熱高估冷門；`ρ(市場分歧,結果)=+0.1490` 但 18 個 leaf 最高正相關只 +0.0375 —— **缺口係資訊唔係配權**，重組現有特徵動唔到
- [EXP-20260831-16](EXP-20260831-16-au-orthogonal-information-hunt.md) — 追正交資訊四條路全塞：評述來源已死（2026-07 之後零檔，且窗口全落污染期）、騎練 profile cache 全部 2026-08 所以 as-of 無效、段速距離縮放 REJECT（k=0.8 CI 不跨零，顯著有害）、四個走位欄位 0% 命中但只影響顯示層。段速真瓶頸 = **48.8% 坐 60 地板**（全覆蓋場 AUC 0.5624 vs 0.5328）
- [EXP-20260901-01](EXP-20260901-01-au-pi-coverage-unlock.md) — PI 其實係「落後位置 − 終點」（8,852 條 100% 吻合，唔係名字講嘅 L400）；瓶頸唔喺抽取層（Sportsbet 只印 41.6% `Settled`，我哋抽咗 99.8%）；800m 做代理偏差 +0.044 / ρ 0.9688 → 覆蓋 47.5%→61.5%、段速地板 48.9%→33.5%、AUC 0.5328→0.5559。**已上線但排名零影響**；段速加權重六個配置仍然 REJECT
- [EXP-20260901-02](EXP-20260901-02-au-people-database-unlocked.md) — 騎練資料庫一直有 **2,255 人 × 八張情境表**（唔需要 top-50 頁），但 `name` 全部空（caller 硬寫 `""`，而個人頁本身冇名）→ 由賽事頁 `title` 補返 **100%**，交叉驗證 97.3%；join 覆蓋騎師 98.0% / 練馬師 99.7%。另外量到 `jockey_score` 有**教科書級前視簽名**（2025-09 +1.75pp → 2026-05 起 ≈0），但 terminal holdout 落喺零偏差區所以公布數字冇被抬高；as-of 替換 UNRESOLVABLE（Monthly 只回溯 13 個月）
- [EXP-20260901-03](EXP-20260901-03-au-distance-barrier-audit.md) — 距離／檔位使用審計：`distance_score` 中性 60 嗰批**係全部最差**（−6.60pp，中位 16 場出賽 = 紀錄散亂唔係冇證據），重新定中心令 AUC 0.5619→0.5676 但加權重更差（**唔上線** —— 呢個係 fit 常數唔係修數據）；語料 CSV 檔位分母錯（我自己造成，75.9%→98.8%，已修）；距離×檔位 point-in-time 表確認內檔有利（短途 +2.02pp、長途 +3.90pp）但 AUC 只 0.5120 全 REJECT；騎練近期形態 AUC 0.5088–0.5166 八個配置全 REJECT
- [EXP-20260901-04](EXP-20260901-04-au-leaf-accuracy-drives-influence.md) — **撤回**「改善 leaf ≠ 排名收益」（Kelvin 質疑，佢對）。9 個計分 leaf swap-to-neutral 消融：**ρ(單獨 AUC, 跌幅) = +0.6109** 而 ρ(權重, 跌幅) 只 +0.1451 —— 準確度比權重更能預測影響力。真正失敗嘅係（a）硬加零權重 leaf（正確重新組合方法都 REJECT）同（b）重配權重（按 dev 影響力移動，terminal 單調變差 → 過擬合）。改善路線 = 令 9 個矩陣內 leaf 更準，最弱係 track 0.5434、jockey_horse_fit 0.5467
- [EXP-20260901-05](EXP-20260901-05-au-leaf-accuracy-improvements-tested.md) — 三條「令矩陣內 leaf 更準」全部 REJECT。`rating_score` 校得好靚冇嘢修；`track_score` 去重令 ρ(overlay) 0.3067→0.1064 但 AUC **跌**（going 帶真訊號唔係純重複）；`jt_fit` 三個符號反嘅騎師連續性項**首次做到條件化量度**（同層差距 +7.05／+4.67／−7.49pp，倒退倖存），清走令 AUC 0.5467→**0.5668**、gold dev +0.0023 term +0.0019 **兩邊正**，但 good_positional −0.0057 → REJECT（最接近嘅一次）。方法發現：清噪音後 gain **唔應該**重算。refit 今日測兩次都 REJECT
- [EXP-20260901-06](EXP-20260901-06-au-jockey-continuity-terms-removed.md) — **SHIPPED**：騎師連續性三項（`leave_proven_jockey_pen` −2.98、`latest_downgrade_pen` −4.11、`signal_reunite_bonus` +2.00）歸零。條件化量度**首次做到**，同層差距 +7.05／+4.67／−7.49pp，倒退倖存 → 符號真係反。真引擎：`jockey_horse_fit` AUC **0.5480→0.5644**、`gold` 18.74%→**19.01%**（terminal 23.63%→**23.83%**）、top-4 有變 15.6%。`good_positional` terminal −0.0059 令 Stage 4 v2 判 REJECT，**Kelvin 裁定為修 bug 按 §7 上線**（有紀錄嘅例外，判決規則冇改）
- [EXP-20260904-03](EXP-20260904-03-hkjc-display-scale-and-class-inversion.md) — **顯示層上線、評分層 12 個候選全 REJECT**。加權平均封頂：3,438 匹實測全距 50–77、27 個場次冇一匹過 80，`GRADE_THRESHOLDS` 由 A(80) 到 S+(96) 六級數學上到唔到。`class_advantage` 係「負磅倒數」：場內 ρ(官方評分, weight_score) = **−0.868**。負磅方向實測係反嘅（1,527 場，重磅上名 29.5% vs 輕磅 21.8%，場內 ρ −0.0852 CI 不跨零；leaf 場內 AUC **0.4630**），但**調轉／中性化／混入官方評分 12 個 arm 冇一個過閘**。上線嘅係：`days_since_last` 錯一整格（66.5% runner，季初 +41 日）、`parse_record` 第四項當 starts、頭馬距離贏幅當輸距、同**顯示尺**。嘉應高昇 75.12 B+ → **90.93 S-**
- [EXP-20260904-04](EXP-20260904-04-hkjc-formline-rows-and-class.md) — 賽績線：**60.9% 對手行（22,685/37,265）由來冇入過引擎** —— 每場只有第一個對手嗰行帶 `#`，`int(cols[1])` 令亞軍／季軍續行全部丟掉，而 `_formline_summary()` docstring 寫住「EVERY notable past opponent」。嘉應高昇 11 條剩 5 條，丟掉嗰批正正係兩隻 ✅✅ 超強組 → 修完兌現度 0/5 → 3/10。**行數修正 SHIPPED**（六指標 bit-identical、ΔAUC +0.0024、wiring 46/193 場核實）；班次入分 **REJECT**（單獨落 good 24.87→23.32，配合行數修正只值 +0.0002 AUC）。另：連續比例實測**差過**離散分（AUC 0.5228 vs 0.5531）—— 粗粒度 ≠ 蝕資訊
- [EXP-20260904-05](EXP-20260904-05-hkjc-dimension-display-ruler.md) — 七個維度企七把唔同尺（SD 3.47–12.26，差 3.5 倍）但共用一套 band 門檻 → **五個維度永遠出唔到 ✅✅**、`馬匹健康` 詞彙只有 {✅,➖}、`賽績線` 永遠出唔到 ❌；而「60 = 中性」喺 leaf 層本身唔成立（馬匹健康中位 66.9、賽績線 80.0）。校正後嘉應高昇**兩個「中性」原形係「偏弱」**（級數優勢 60.0→51.2 ❌ 第21百分位、馬匹健康 61.3→43.9 ❌ 第8百分位），而 `賽績線` 94.0→71.4 ✅（一直被高估）、`騎練訊號` 76.7→94.5 ✅✅（一直被低估）。排名 bit-identical。**順手量到權重同準確度嚴重錯配**：`race_shape` 27.4% 權重 / 場內 AUC 0.5900（其中 `近仗消耗` 20% 係 **0.4708**、`走位匹配` 25% 係 0.5243），而最準嘅 `form_score` 0.6762 同 `consistency_score` 0.6632 合共只有 8.8% 權重
- [EXP-20260904-06](EXP-20260904-06-hkjc-pit-metadata-gap.md) — **先搜記錄，唔重做已判嘅實驗**：`race_shape` 內部 fit/trip 消融 `EXP-20260902-08` 已預先登記做過並判唔保留，而且功效前置證明**剷走整個 27.4% 維度都細過噪音底**（capture@5 |Δ| 2.38pp vs CI 半寬 4.76pp）。改做嗰份文指定嘅前置：PIT 距離／班次缺口。缺口唔係散開 —— **2026-07-15 跑馬地整個場次 107/107 行冇 metadata**，因為佢從來冇評分過（0 個 Logic）而賽果 payload 本身冇距離欄。改用排位表（同一個賽前事實、一直喺硬碟）→ 缺 Distance **119 → 12**，填返 2,262 行。剩低 12 行核過係真.冇資料（7 行冇 RaceNo、5 行係後加馬唔喺當時排位表）。193 場回測 **bit-identical 而且係應該嘅**：Distance 真係入逐距離騎練先驗，但 07-15 喺最後一個回測場次（07-12）之後，as-of 過濾令佢永遠入不到。另：`2026-04-04` 唔係缺口 —— 資料夾名同內容唔同日
- [EXP-20260904-07](EXP-20260904-07-hkjc-draw-fit-and-trip.md) — 嘉應高昇個案逐項核實：`走位匹配` 判定只睇 `avg_out − avg_in`，所以**16/16 上名、內外平均名次都係 1.0 → 判「無特別影響」**（差距 ≠ 水平；2.3% 兩邊都好但判平手、35.7% 永遠拿唔到 ±12）；`消耗` 標籤係純疊數闊度代理，**由頭領到尾贏 3¾ 個馬位嗰仗被標「高消耗」**。「走位PI 係噪音」**唔成立** —— 場內 AUC **0.5697**（好過 formline 0.5610），但同跑法糾纏（領放 −2.88 vs 其餘 +0.43），所以 pi_down_pen 等於罰領放。**只有去重 key 修正上線**（六指標 bit-identical；ablation 顯示成本全來自樣本門檻：good 24.87→23.83 即 2 場，等裁定）。自我更正：最初講「1,002 runner 多攞返 1,809 仗」係 key-space 大細，真正改到 digest 只有 40 份
- [EXP-20260904-08](EXP-20260904-08-hkjc-health-terms-and-corpus-ceiling.md) — **風險分 62 拆解**：乾淨醫療確實拿咗 bonus；扣分係長休 133 日（−3.0）+ 今仗較上仗 **+29 磅**（−5.0）+ 波幅（−2.0）。逐項量（16,959 runner-start）：長休 >75 日「回來重咗 − 輕咗」上名率 **+7.9pp, CI [+2.1,+13.7] 不跨零 → 方向反**；短休同一對比 CI 跨零（冇訊號）；長休本身 −3.7pp CI 不跨零（**罰分係啱嘅**）。但五個 arm（含 Kelvin 要求嘅「剷走負磅分」）**全部過唔到 primary**。**根因：語料量。** 193 場之下 `good` 1 SE = 3.11pp = 6 場，而今日約 20 個候選嘅差距全部係 1.0–1.6pp（**0.4–0.7 SE**）—— 個閘睇唔到，唔係否決。盤點：**176 個賽日有賽果，只有 27 個入過引擎（15%）**；150 個未評分之中 **145 個完全冇源材料**，本地只補得返 5 個。所以「用 ML 揀設計」喺 193 場上面等於擬合噪音，先補語料再揀設計。上線嘅只有顯示層：長休後體重增加唔再寫成警號（六指標 bit-identical）
- [EXP-20260905-03](EXP-20260905-03-hkjc-trainer-signal-venue-split.md) — 騎練訊號三問。**第三部分（09-06）：兩樣上線，兩樣都唔郁排名（2,438 匹馬 bit-identical）** —— 騎練組合獨立一節（「同一個權重」本身就係恆等變換）＋ 練馬師場地往績報告行（頭2揀控制綜合分後 +6.8pp/1SD ✅，但五個排名擺位全部唔過閘：佢改機率唔改次序）；順手修咗 `VENUE_NORM` 令「HappyValley」分裂場地（203→158 行）。⚠️ 量度陷阱：`t_dv` 幅度 ±0.08，sklearn 預設 L2 會將係數壓到零，造出一個「CI 不跨零」假象。**第二部分真引擎 A/B：12 個排名 arm 全部唔過閘。** §6 部件預算：騎練組合完全剷走只值 1.03pp gold vs 閘門噪音 2.07pp、練馬師同程 0.55pp vs 0.78pp → 193 場判唔到，記 `UNRESOLVABLE` 唔係 `REJECT`。但機制答到：**組合同 `jockey_score` ρ=+0.79、同 `trainer_score` ρ=+0.60 —— 0.505 「損耗」其實係防雙重計算**（放大幅度嘅三個 arm 全部更差）；**練馬師場地係真正交（ρ≈−0.08）但傳導到綜合分只得場內 SD 嘅 1.0%**（0.102 分 vs 9.95 分），放大到郁得郁排名就連估計誤差一齊放大（B3 −2.04pp CI 全負）。順手撞到：`_feature_score_label` 用 `}[key]`，新 leaf 冇 label 會令每匹馬 KeyError 而 backtest 靜靜回 0 場照印結果。以下係第一部分（screening）:**Q1 組合獨立 leaf = 得**：而家攤成 0.55/0.45 再用 `0.55·J+0.45·T` 重組，淨傳導率 **0.505** —— 一半訊號係表示法食走，唔係數據食走（±4「馬房皇牌」只郁綜合分 ±0.477）；連續值 vs 現行離散門檻 out-of-sample **+0.0022 [+0.0004,+0.0039] ✅**，而 ≥40 仗 gate 令 51.3% 出賽行完全攞唔到組合訊號（EB shrink 之下唔設門檻最好，0.6110 vs 0.6080）。**Q2 練馬師場地得、騎師場地唔得**：騎師 × 場地真訊號只佔 1% 方差、拆半 r=+0.072、跨季 r=**−0.160**、單獨 AUC **0.4628**（低過 0.5）；練馬師 × 場地 73% 方差係真、拆半 r=**+0.639**、跨季 r=+0.504、覆蓋 97.3%，邊際 **+0.0029 [+0.0010,+0.0048] ✅**，而且**贏過現行已入分嘅「練馬師同程」**（同程加落場地之上唔顯著 → 場地包住咗同程）。**Q3 組合 × 場地唔得，係樣本唔係概念**：兩邊各 ≥50 仗得 17 對／覆蓋 16.4%，Δ AUC = −0.0000。附帶：四個場地統計檔已生成但 `GENERAL_PRIOR_FILES` 一個都冇讀；`jockey_venue_track_stats.csv` 場地名混用「沙田」同「HappyValley」

- [EXP-20260910-02](EXP-20260910-02-hkjc-incident-reliability-shadow.md) — 「多仗能力＋異常仗可靠度」固定 M/R/M+R 消融：歷史193場只有4場觸發且全在同一日，所有排序指標零改變；今季已知18場 M+R 排序小幅向好但 Gold/Good/首選不變，財將第12→第8。**NEEDS MORE TESTING／SHADOW ONLY**，往後收 prospective 樣本，未改主線。
- [EXP-20260910-01](EXP-20260910-01-hkjc-season-opening.md) — 開季18場覆盤、財將第12→第二歸因；檔位轉10pp去狀態於歷史193場Good 26.42→22.28%，REJECT。修正零出賽被扣季內未上名及醫療判讀，未聲稱命中率改善。
- [EXP-20260929-01](EXP-20260929-01-hkjc-hv-v3-experimental-live.md) — **USER-ACCEPTED EXPERIMENTAL LIVE**：只限跑馬地標準馬匹用 `draw + 0.45×(PIT谷草性能−60)`；沙田／AWT／初出馬／7D權重不變；115場歷史方向正但屬 post-hoc，保留 env rollback 同 V2 rollback shadow，未稱正式改善
- [EXP-20260929-02](EXP-20260929-02-hkjc-sha-tin-shape-shrink.md) — `trip_half`／`fit_half`／`both_half` 全因 Gold 回歸 REJECT；`draw70` Gold/Good打和但 ranking證據不足，凍結成80場沙田草地 forward shadow；HV/AWT/初出馬 no-op
- [EXP-20260929-03](EXP-20260929-03-hkjc-sha-tin-season-regime-audit.md) — 沙田新季係**多維度 predictive drift**：live AUC −0.1089、trainer −0.1172、class −0.0873、stability −0.0785、shape −0.0447；sectional持平、form-line上升。資料冇死欄位，28場不足即時重配權，只能 forward shadow

- [EXP-20261012-04](EXP-20261012-04-au-production-training-projection.md): exact production projection + actual day-consensus fitter; full-corpus baseline/coefficient probes, synthetic OOS integration and scoped/quick checks PASS; canonical full check RED (Shared phase timeouts), G1 remains PARTIAL; no candidate gain/PIT/release claim.

- [EXP-20261012-05](EXP-20261012-05-au-captured-snapshot-recovery.md): byte-exact 13-resource local ref witnesses; 23,933 captured ability instances reconstructed, wet/profile divergences explicit; G2 PARTIAL, no PIT/gain/release claim.

- [EXP-20261012-06](EXP-20261012-06-au-historical-label-backup-observations.md): 62 frozen backups,1658 exact complete historical label observations/25 unmatched; byte-bound, timestamp unverified; G2 PARTIAL, no PIT/fit/price/shadow/release claim.

- [EXP-20261012-07](EXP-20261012-07-au-result-identity-and-trial-repair.md): 12 source-bound Track corrections +2 proven trial rows separately quarantined;25/25 complete target rosters recovered, actual writer fixtures25/25 PASS; G2 PARTIAL/no availability or gain/release claim.

- [EXP-20261012-08 — result reader boundaries](EXP-20261012-08-au-result-reader-boundaries.md): five actual reader fixtures, copy invariants and operational limits; G2 PARTIAL, no performance verdict.

- [EXP-20261012-09 — retest readiness semantics](EXP-20261012-09-au-retest-readiness-semantics.md): date matches no longer certify PIT; pending registrations remain inactive; correctness scope only.

- [EXP-20261012-10 — AU registry report/snapshot](EXP-20261012-10-au-registry-report-snapshot.md): captured spec transport, real dimension plugin and full captured-input equivalence; Phase A PARTIAL.

- [EXP-20261012-11 — shadow terminal state](EXP-20261012-11-au-shadow-terminal-state.md): durable blind freeze/config integrity/reveal reuse/OS lock; original candidate configs preserved, lifecycle/PIT PARTIAL.

- [EXP-20261012-12 — sectional zero display](EXP-20261012-12-au-sectional-zero-display.md): dormant helper preserves numeric zero;3,385/34,473 captured rendering comparison exact; H/PIT/calibration PARTIAL.

- [EXP-20261012-13 — field-size leaf diagnostics](EXP-20261012-13-au-field-size-leaf-diagnostics.md): all76 cells/source-bound sample exact; nominal day CIs added; incremental/provenance/OOS still PARTIAL.

- [EXP-20261012-14 — refit canonical rounding](EXP-20261012-14-au-refit-canonical-rounding.md):937 meaningful rounding mismatches corrected; all34,473 default published vectors exact; harness/PIT gaps retained.
- [EXP-20261012-15 — genuine new leaf](EXP-20261012-15-au-genuine-leaf-plugin.md): actual three-arm pipeline/report/dashboard/eval/refit/contract/explanation connection; dormant exact, safety trace preserved; G3 PARTIAL.

- [EXP-20261012-16 — registry display](EXP-20261012-16-au-registry-display-alignment.md): fixed count/label mismatch; real static cards6/6/7 after transport; default corpus exact; G3 PARTIAL.
- [EXP-20261012-17 — registry cache schema](EXP-20261012-17-dashboard-registry-cache-schema.md): schema5 stale shape rejected by6; isolated fixtures, no live cache apply.

- [EXP-20261012-18 — question coverage/inventory](EXP-20261012-18-au-question-coverage-inventory.md):414 scoped working cells/historical witnesses; exact names/count/coefficient clause verified; full audit incomplete.

- [EXP-20261012-19 — AU offline performance baseline](EXP-20261012-19-au-offline-performance-baseline.md):8-race full cache-only replay, median16.99s, four exact output repeats; source timeout overrides verified, live/headroom/optimization pending.

- [EXP-20261012-20 — people refresh single parse](EXP-20261012-20-au-people-refresh-single-parse.md):20people fixedclockcache/snapshotbytesexact,fulloutputequivalence;warm8race median15.37s;fullchecksPASS,live/nightlyunverified.

- [EXP-20261012-21 — loaded AU scheduler/source provenance](EXP-20261012-21-au-loaded-scheduler-provenance.md):fourloadedargv/cwdverified/currentlocalHEADmatches;allidle,source/profilebundle andhistoricalduration notcertified;train/servePARTIAL.

- [EXP-20261012-22 — output-layer descriptions](EXP-20261012-22-au-output-layer-descriptions.md):1399 core verdicts/13423 grades exact;43 fixed-window cohorts;confidence/safety nominal diagnostics,no calibration/WIN;fullchecksPASS.

- [EXP-20261012-23 — refresh failure gate / actual field E2E](EXP-20261012-23-au-refresh-rebuild-failure-and-field-e2e.md):nonzero rebuild cannot report success;172scope/fullchecksPASS;actual16→15refresh/snapshot checks,parsergoing andraw/densepost-withdrawal gapsremain.

- [EXP-20261012-24 — raw draw / going transport](EXP-20261012-24-au-refresh-draw-and-going-transport.md):actual field→unchanged→going-only/parser/static chainPASS;3385capturedraces outputrow-only/fullLogicexact;classheader/legacy/live/browser/domainrollbackpending.

- [EXP-20261012-25 — modern class/cache](EXP-20261012-25-au-modern-class-header-cache.md):3385classmetadatacorrect/otherfields exact;cache7+fullchecksPASS;staticheaderclass/Heavy8verified;aggregateDRAFTcreated,fingerprintreuse/live/PITpending.

- [EXP-20261012-26 — static fingerprint reuse](EXP-20261012-26-au-static-fingerprint-reuse.md):JSONnativediskfingerprint;actual8racecollector1/0/1 reparses/fullpayloadsexact;fullchecksPASS,ROI/live/Drive/fullscopepending.

- [EXP-20261012-27 — silent dependencies／75-hit source semantics](EXP-20261012-27-au-silent-dependency-and-semantic-review.md):4import fallbacks fixed,RED5F/GREEN7P/fullPASS;75original hits rebound;open caller/PIT/missing-source pathways retained.

- [EXP-20261012-28 — draw baseline refusal](EXP-20261012-28-au-draw-baseline-refusal.md):19tests/18validmatrixbytepairs;missingCSVnonzero,unverifiablebaselinepreserved;atomic/PITpending.
- [EXP-20261012-29 — finite PF guard](EXP-20261012-29-au-pf-finite-input-guard.md):NaN100faultrefused,108testsGREEN/actualCLI;3575storedsummary+36543pacecalls exact;fullserving/PIT/publishpending.

- [EXP-20261012-30 — fresh serving source parity](EXP-20261012-30-au-fresh-serving-source-parity.md):actual3385/34473/frozenFacts/root/fullverdict exact;4270runtimebodychecks/importreads/controlfaulttests;profile/PIT/live scopes explicit.

- [EXP-20261013-01](EXP-20261013-01-au-per-race-weight-oracle.md) — AU 逐場賽後反推：1,176 失手，正權重 455 場可同達 Gold＋Good；反向仍 207 無解；失手共識四段 forward 排名全退步，保留診斷、唔改 live。
- [EXP-20261013-02](EXP-20261013-02-au-decoded-form-correctness.md) — Tamworth R4 Platinum Card：decoded `10` 被拆成虛構冠軍＋大敗；格式分源修正，完整賽前排名2→3；dev72／terminal47匹受影響，Gold／Good無回歸，保留正確性修正，未聲稱表現改善。
- [EXP-20261013-03](EXP-20261013-03-au-stability-redesign.md) — Stability來源／情境及六格配比：40:60 dev多14場Good但CI跨零；前段選比後段Gold−1.07pp；B情境平均僅弱正，保留研究，live不改。
- [EXP-20261013-04](EXP-20261013-04-au-stability-evidence-routing.md) — 按FORM／PQ證據缺口自動routing三版本全部DEV_REJECT；無有效FORM比例早期26%、後段近零，配比需先處理資料regime。
| 2026-10-13 | [EXP-20261013-05](EXP-20261013-05-au-history-source-integrity.md) | AU | 非標準正式賽果漏行、試閘 PF 來源透明度 | correctness；收縮規則 REJECT |
- [EXP-20261013-06](EXP-20261013-06-au-fixed-40-60-review.md) — AU：固定40:60原增益重現及現行main覆核；研究保留；未通過primary
- [EXP-20261013-07：AU完整PQ／fallback來源分流](EXP-20261013-07-au-source-aware-stability-mix.md) — exploratory；Gold+4／Good+5，尚未獨立驗證。
- [EXP-20261013-09](EXP-20261013-09-au-engine-winning-time-sub-minute.md) — 正確性修正：引擎 `WinningTime` 讀唔到 <60 秒（18.8% token，全部短途）；冇 consumer、golden 120/120 一致；死咗嘅 Racenet 試閘速度加分 live 永遠唔觸發但舊語料會，留住加註解
- [EXP-20261013-10](EXP-20261013-10-au-speed-rebuild-early-pace-and-late-speed.md) — **REJECT ×3**：頭段步速（場）AUC 0.5001 零訊號；本駒頭段速度正交（ρ≤0.07）但弱，terminal Good位回歸；位置修正末段速度**差過現行** pace_figure（0.5787 vs 0.5981，名次×0.877 馬位估落後誤差太大）。Sportsbet 速度代理已用盡，要真逐駒計時先答到
- [EXP-20261013-11](EXP-20261013-11-au-pace-luck-and-speed-map.md) — **REJECT ×3**：蝕步速效應真但細（β +0.267 馬位）；調整負距反而蝕資訊（0.6207→0.6158）；被蝕過嘅馬冇反彈（0.4928）；單騎領放形勢 gold 全負。Speed map 最準係過往 800m 位置 ρ 0.451，加頭段速度跌到 0.394，SpeedPos 0.163。PI 0.5547 弱過純負距 0.6240 且同 form ρ 0.38。疊數 Sportsbet 冇資料
- [EXP-20261013-12](EXP-20261013-12-pi-removal-au-hkjc.md) — 剷 PI：**AU 早已零權重**（swap sectional_score 3,461 場全部 +0.0000，冇嘢 refit）；**HKJC REJECT** —— PI 喺沙田走位匹配 ±5/±2，剷走 362 場 gold 20→19、good 87→83，Stage 4 v2 primary_regression；細但方向一致支持保留
- [EXP-20261014-01](EXP-20261014-01-au-people-recent-form-and-apprentice-claim.md) — **REJECT ×4**：騎練近三個已完結月份狀態正交（ρ≈−0.03）但冇料（AUC 0.508/0.514）；見習減磅淨效應負（0.4833，新手騎師蓋過揹輕）。附帶：Sportsbet 負磅係分配負磅、Formguide 剝走減磅 → 見習馬記錄多揹 1.5–4kg（未修，另開）
- [EXP-20261014-02](EXP-20261014-02-au-apprentice-claim-carried-weight.md) — §7 正確性修正（跟進 14-01）：抽取層保存見習減磅 `(a-N)` 同超磅 `(aN)`，Racecard 寫 `Weight: 59.5kg (Claim 1.5kg, Carried 58kg)`；引擎讓磅代理照用分配負磅（實負磅等於後門加減磅特徵），實負磅只入報告；Rosehill 8 場 Scoring CSV 逐 byte 不變
- [EXP-20261014-05](EXP-20261014-05-au-pace-reliability.md) — horse-analyst方向：REJECT_DEV；定位可靠度dev有訊號、terminal只有53匹標籤。
- [EXP-20261014-06](EXP-20261014-06-au-cumulative-workload.md) — horse-analyst方向：路程／場數兩個低負荷加分arm均REJECT_DEV。
- [EXP-20261014-07](EXP-20261014-07-au-ranking-sensitivity.md) — horse-analyst方向：分層診斷有方向，terminal CI跨零；未入分。
- [EXP-20261014-08](EXP-20261014-08-au-top4-pace-diversity.md) — horse-analyst方向：89場觸發，terminal多1場Gold但CI跨零，Stage4 REJECT。
- [EXP-20261014-09](EXP-20261014-09-au-market-movement-readiness.md) — AU 賠率變動ML資料審計：353 meeting／2,731場有history，2,246場多capture，34%重複獨贏價向量；265賽後補錄排除；clean-era Flucs全部單價。歷史jump time／freshness未驗證，**DATA_GATE_HOLD，未fit**；獨立市場增量試驗設計完成，現役模型不變。
- [EXP-20261015-07](EXP-20261015-07-au-full-time-activation.md) — 用戶要求先啟用逐駒全程A、更新dashboard；原逐窗Gold+1／Good+3／Pass+3，按原規則final refit gain1.5，固定版本回看+1／+1／+3（非新盲測）。10/16起只用已capture來源；5431筆研究／正式轉換一致；不加新步速修正。
- [EXP-20261015-02](EXP-20261015-02-hkjc-pit-leak-fixes.md) — §7 正確性修正：HKJC 三個 PIT 洩漏（formguide 往績冇 as-of 閘、歷史回放跌落冇日期層級表、守衛未知日期 fail-open）。live 今日 101 匹逐位不變、golden 120/120；回放 4,477 匹只 7 匹郁、canonical 297 場 0 場排名改變；外層權重 neutral／wf_refit、race_shape 幅度三個 REJECT 喺乾淨 harness 照樣 REJECT。EXP-20260902-03「乾淨版」本身係層級表洩漏，數字作廢
- [EXP-20261015-04](EXP-20261015-04-au-pit-leaks-l1-fixes.md) — §7 正確性修正：L1 不變性測試搵到嘅四個 AU PIT 洩漏（頁面累積統計、騎練 LY cache、檔位矩陣、tier 表）用同一個「D < 今日（悉尼）」定義分 live／歷史；全語料強制 live dump 逐位元不變；乾淨語料 Gold 20.59% → 20.59%；7 個同日賽後抽場次 stored 檔仍有洩漏（未重抽）
- [EXP-20261016-12](EXP-20261016-12-au-jockey-trainer-audit-results.md) — 騎練訊號六項審計：「沿用上仗騎師 +2.0」條件化方向反（−4.2pp [−6.1,−2.4]）→ §7 退出計分；試閘計兩次前提錯（已搬走）；現役騎師計次數有用（剷走 Good −0.20pp CI 全負）；58 點位、LY as-of 冇問題。連同 EXP-13 合併版 Gold/Good 各 +0.04pp CI 跨零，唔係改善
- [EXP-20261016-13](EXP-20261016-13-au-form-entry-class-tier-protocol.md) — §7 K2：近績分班次乘數改讀往績 `source_race_class`（以前讀唔存在嘅 `entry["class"]`，乘數變全場常數）；認唔到 → ×1.0；586 場郁，冇 CI 全負
- [EXP-20261016-18](EXP-20261016-18-au-class-weight-audit-results.md) — 官方評分對位六項：混合場代理改用負磅尺（R1x）、代理馬級數只計一次（R2x）、上仗名次場內百分位（R4x）、剷 BM／處女乘數同前三門檻（R5a/b）、補阿德萊德／珀斯都會（R6x）。真引擎合併版 v3 PRIMARY_WIN Gold +0.60pp [+0.19,+1.04]，§8 fixed arm OOS Gold +0.81pp（Holm p 0.002）；窗口重用，要新賽日確認。降班 +2.1 觸發馬超額 +10.6pp，幅度另登記
- [EXP-20261016-30](EXP-20261016-30-au-fit-weak-class-minus3-results.md) — 「配搭分 ≥72 而 class_score <58 → −3」（2026-05-16 加入，冇 A/B）：乾淨窗 23,949 匹觸發 **0** 匹（配搭分 ≥72 只得 3 匹），係死 code；依登記只報告唔改
- [EXP-20261016-31](EXP-20261016-31-au-jockey-trainer-inner-shares-results.md) — 騎練訊號內部份額按暖身 AUC − 0.5 分配（練馬師 0.29→0.37、人馬配搭 0.38→0.28）：§8 both_arms_reject，refit NDCG@5 −0.0046 CI 全負，頭兩名 $15+ 跑包尾 +8 [+1,+15]；配搭分單獨最唔準但邊際貢獻最大，唔再試份額
- [EXP-20261016-14](EXP-20261016-14-hkjc-sectional-dimension-review.md) — HKJC 段速表現審查：L400 絕對值同趨勢都有貢獻（剷走 Good −1.6～−2.0pp）；維度調整 +5 因標籤錯（改善中 vs 進步）從未觸發；段速冇早段速度訊號，模型 4–6 名前置馬上名 33.9% vs 後上 20.9%
- [EXP-20261016-15](EXP-20261016-15-hkjc-early-habit-results.md) — 前置習慣（近 3 仗第一沿途位 ≤3 比例）K=3/6/9 預先登記：**REJECT**，K=3 Gold +1.40 但 Good −1.05，Holm 0.684；cohort 差距冇轉化
- [EXP-20261016-16](EXP-20261016-16-hkjc-remove-finish-time-trend.md) — §7：剷走段速完成時間趨勢 ±5（實際單邊 −5）；306 場 Gold +0.33／Good +0.98 CI 跨零，冇 cohort CI 全負。**唔係已證實改善**
- [EXP-20261016-17](EXP-20261016-17-hkjc-remove-engine-type.md) — 剷引擎型態 **REJECT／未上線**：喺完成時間趨勢剷走後 Good −1.31pp；EXP-14 嘅 ±0.33 已過時
- [EXP-20261016-51](EXP-20261016-51-hkjc-first-section-speed-screen.md) — 第一段速度篩選：近 6 仗最快 Δ1 AUC 0.565、對模型 ρ +0.07、對今仗第一沿途位 ρ −0.42，增量未顯著；EXP-20261010-10 parser 讀錯欄、TAU=3 太自信
- [EXP-20261016-52](EXP-20261016-52-hkjc-first-section-results.md) — 最快第一段 K=2/4/6 預先登記：**UNRESOLVABLE**（Good +0.70/+1.40/+1.05，Holm 0.697，< MDE）；換馬層面頭 2 換入上名 52% vs 換出 23%（探索性）
- [EXP-20261016-53](EXP-20261016-53-hkjc-first-section-owner-release.md) — **Kelvin 決定上線 K=4，未證實**：Facts → Logic `first_section_min_delta`，段速 +4/+2/0/−1/−2；forward 退回條件 2026-10-17 起 60 場中期止蝕、150 場最終判定
- [EXP-20261018-01](EXP-20261018-01-hkjc-9d-label-mismatch-scan.md) — HKJC 全 9D 標籤錯配掃描：222 個關鍵字檢查對 4,788 匹存檔；除已修嘅「進步」外，舊存檔九日冇 venue 令沙田配方唔生效（§7 由資料夾名補，live 零改變，回放 57 場郁、Gold +0.58pp CI 跨零）；段速兩個死分支、長休晨操顯示句、持續增減磅分支留俾各維度審查
- [EXP-20261018-02](EXP-20261018-02-hkjc-jt-distance-key-regression.md) — §7：騎師同程／練馬師同程 live 由 10-07 起 0 命中（統計重建寫 `1200.0`，引擎查 `1200`）；loader 正規化後 10-19 144/144 命中、首選 0 場變、頭 2 組合 3 場變；回放本身冇呢個 bug（PIT 已正規化）
- [EXP-20261018-03](EXP-20261018-03-hkjc-jockey-trainer-review.md) — 騎練訊號深入審查：六個加減項成套剷走 Good −2.61pp（CI 全負、平均名次 Holm p<0.001）→ 全部保留；換騎 −1.5 剷走 Good −1.16 CI 全負；升級／降級換騎對市場冇分別，唔使拆方向；同程鍵 live 退步見 EXP-02
- [EXP-20261018-04](EXP-20261018-04-hkjc-jt-adjustment-guard.md) — 監控：field_health 加「騎練調整項」逐週出現率（≤1% 而曾經 ≥30% → 💀），真數據回放 W41 即報同程兩項死咗（早五日）；生成器 Distance 改寫整數
- [EXP-20261018-05](EXP-20261018-05-hkjc-race-shape-review.md) — 檔位與走位深入審查：§7「中低消耗」1,169 仗當咗「低消耗」（70 vs 66），回放 26 場郁（全沙田）、Gold +0.29pp、前三平均名次改善 CI 全負；欄位偏差／跑馬地 v3 正常，v3 rollback review 下個跑馬地賽日後到期；消融唔重做
- [EXP-20261018-06](EXP-20261018-06-hkjc-class-advantage-review.md) — 級數優勢深入審查：§7 見習減磅扣兩次（Logic 負磅已係實際負磅，327/335 同賽果一樣），90 個坐騎跌錯負磅分級；回放 25 場郁、Gold／Good 0、冇 cohort 為負；方向同班次資訊之前已判，唔重做
- [EXP-20261018-07](EXP-20261018-07-hkjc-stability-review.md) — 狀態與穩定性深入審查：冇問題 —— 近 6 仗名次對賽果庫 99.8% 一致、海外重複計只有 1 行、香港馬匹數令絕對名次分級可用；冇改動
- [EXP-20261018-08](EXP-20261018-08-hkjc-formline-review.md) — 賽績線審查：「(強組比例…)」入面個「強」令弱組全部當 strong（78），weak 由來冇觸發；修正回放 224 場郁、Good −1.74pp（CI 跨零）—— 唔上線；Kelvin 揀弱組用中性，見 EXP-09
- [EXP-20261018-09](EXP-20261018-09-hkjc-formline-neutral-weak-results.md) — 賽績線標籤修正、弱組用中性 64：**REJECT**（Good −0.87pp CI 跨零）；弱 54 蝕 1.74、弱 64 蝕 0.87 —— 越少開動越少蝕；唔上線，記錄做已知缺陷
- [EXP-20261018-10](EXP-20261018-10-hkjc-horse-health-review.md) — 馬匹健康審查：休賽日數 99.7% 對賽果庫、醫療欄冇誤罰；「持續增減磅／穩定」唔入分支但 CI 全包 1，冇根據補；修長休晨操顯示句（以前永遠「充足」），評分 0 改變
- [EXP-20261018-11](EXP-20261018-11-hkjc-trackwork-review.md) — 晨操審查：§7「加強／放緩」有 38% 係比較唔同路程快操（首尾差 >4 秒），而家當中性；回放 80 場郁、Good −0.29pp（一場，CI 上界 0）、competitive_recall CI 全正；標籤方向正確
- [EXP-20261018-12](EXP-20261018-12-hkjc-same-distance-review.md) — 同程表現審查：同程往績只數賽績頁列出嘅仗，40% 出賽次數少數、113 匹（7.9%）有上名被當冇（應 +4）；完整來源只喺回放側，修正要新增 live 資料路徑，等 Kelvin 決定（⚠️ 已更正：只係 10-04 前存檔，見 EXP-13）
- [EXP-20261018-13](EXP-20261018-13-hkjc-full-distance-history.md) — 同程用賽果庫完整往績：回放 133 場郁（全部 10-07 前）、**Good −1.45pp CI 全負**、兩格 cohort 全負 → REJECT；更正 EXP-12（live 由 10-07 已用完整往績）；暗示「近期同程」比「生涯同程」有用，10-07 嗰次改動可能令 live 變差，建議預先登記近 N 仗 A/B
- [EXP-20261019-01](EXP-20261019-01-hkjc-recent-distance-results.md) — 同程只計近 N 仗（baseline=完整往績）：N=6 Good +1.16pp 但 Gold −0.58pp，Holm 0.459、< MDE → REJECT；Kelvin 決定維持完整往績。arm 依賴 branch `claude-hkjc-recent-distance-20261019` 嘅完整往績注入
- [EXP-20261019-02](EXP-20261019-02-hkjc-outer-weights-rerun-results.md) — 外層權重重跑（修 bug 後）：neutral Good −5.80pp CI 全負；wf_refit／wf_refit_tau 打和 → 維持現行。τ fit ≈ 5–6.4（唔係 3），τ 校正後 fit 權重貼近現行
- [EXP-20261019-03](EXP-20261019-03-hkjc-inner-shares-results.md) — 四個維度內部份額 walk-forward：REJECT 但設計冇功效（λ=2 釘死份額）→ UNRESOLVABLE；診斷：騎師份額想 0.70、級數／健康想剷負磅，NLL 改善全部 ≤0.0015，維持現行
- [EXP-20261019-04](EXP-20261019-04-hkjc-leaf-removal-results.md) — 逐 leaf 移除（9 個）：全部 REJECT → 全部保留；騎師分（Good −4.35）同負磅分（−2.61）Holm 後顯著；consistency 同晨操判唔到有貢獻，唔剷
- [EXP-20261020-01](EXP-20261020-01-hkjc-signal-screen-results.md) — 新訊號篩選（唔係 A/B）：直路 1000 內檔差企得住（外−內 +0.25 [+0.00,+0.50]）但幅度可能高估；L400 按上仗場地路程標準化 AUC +0.0064 [−0.0024,+0.0152]，未證實；兩樣都唔開 A/B
- [EXP-20261020-02](EXP-20261020-02-hkjc-official-injury-results.md) — 官方傷患記錄頁（全日出賽馬匹資料 PDF）入健康分：B1 −12／+6 Holm 前 RANKING_WIN（頭 3 平均排名 p 0.009），Holm 後 0.108、Gold／Good 只差 1 場 → UNRESOLVABLE，交 Kelvin；B2 −2 REJECT；live 維持 off，報告顯示傷患詳情
- [EXP-20261020-02 forward](EXP-20261020-02-hkjc-official-injury-forward.md) — Kelvin 決定：B1 由 2026-10-21 起 forward shadow，第一次 ≥60 場一次性判定（Gold／Good／NDCG@5 Δ 全部 ≥0 → CONFIRM，要人手發佈；否則 STAY_OFF）；每週 review 代跑，唔自動轉
- [EXP-20261016-70](EXP-20261016-70-au-track-audit-results.md) — 場地與地況適性六項：同場斷崖係真（1 戰 −3.7pp → 2 戰 −9.1pp），剷斷崖、濕地唔重扣、剷重地專項三個都輸 → 保留；只上線 base 62.9 → 60（§7，consistency −4 門檻跟住 60 → 57.1，排名不變）。留低：同場比率（6+ 戰 1 次上名 −11.0pp 照加 +5）、未跑濕地 −6.4 過重、合成跑道 85 場未夠
- [EXP-20261016-71](EXP-20261016-71-au-form-quality-distance-results.md) — 近績路程相關度 + 大幅增減程：模型名次層內 |Δ|≥400m 剩餘 −5.8pp [−7.6,−4.1]（大幅縮程最差）；F1 路程加權 REJECT（OOS Gold −1.08pp 六 block 全負）；F2 大幅轉程近績質素分 −5 上線（v3 RANKING_WIN，Good +0.28pp，Holm p 0.096 唔算顯著改善）
- [EXP-20261016-72](EXP-20261016-72-au-track-rate-and-centralise-results.md) — 地況扣分集中一個 `_going_adjustment`（32,448 匹逐位元相同）上線；同場比率 R REJECT（Gold −0.32pp，§8 both_arms_reject）；合成跑道維持當好地，85 場，夠 100 場再測
- [EXP-20261016-75](EXP-20261016-75-au-preparation-audit-results.md) — 試閘備戰六項：兩項加分方向都啱（合格 +7.4pp、T1 +9.5pp）；只數今次備戰（P1）、只俾初出（P4）、數據定頂級騎練（P3）全部 REJECT；試閘前列改場內百分位（P2）§7 上線（Gold −0.08、Good −0.12，CI 跨零，唔係改善）；「近期試閘」改字眼；`timing_trial_600m_avg_speed` 語料 0% 有值（新馬試閘時間 +5 規則從未觸發）
- [EXP-20261016-76](EXP-20261016-76-au-trial-speed-field-dead-results.md) — `timing_trial_600m_avg_speed`（同正式賽 `timing_600m_*`）乾淨窗 0% 有值：解析只認 Racenet 逐駒 600m，Sportsbet 冇；剷讀佢嘅死規則令 Racenet 年代存檔 15 場排名改變（乾淨窗 0），照登記**唔上線**，留喺分支等用戶決定
- [EXP-20261016-77](EXP-20261016-77-au-trial-speed-to-preparation-results.md) — 試閘速度由 L600 環境分搬去試閘備戰（0.5/0.5）：§8 both_arms_reject；搬走唔似剷走（F6c）咁蝕，資訊保得住但冇改善 → 維持現行
- [EXP-20261016-78](EXP-20261016-78-au-dead-trial-speed-rule-section7-results.md) — §7（用戶決定）：剷走讀 `timing_trial_600m_avg_speed` 嘅兩條死規則；乾淨窗 0 匹改變，Racenet 年代存檔 15 場排名改變；唔係改善
- [EXP-20261016-77 上線](EXP-20261016-77-au-trial-speed-to-preparation-ship.md) — 用戶決定：試閘速度由 L600 環境分搬去試閘備戰（試閘 L600 分 0.5 + 試閘密度 0.5），可解釋性理由；§8 冇改善亦冇顯著變差；dashboard／報告加試閘備戰細項
- [EXP-20261016-79](EXP-20261016-79-au-trial-dimension-rebuild-results.md) — 試閘維度重建：試閘證據全部集中（⅓ 份額）REJECT（§8 fixed Good −0.61pp、NDCG CI 全負）；唔用試閘名次再差（三個排名指標 CI 全負）→ 名次保留；集中可以改喺報告層做
- [EXP-20261015-20](EXP-20261015-20-ruler-refit-both-arms.md) — 把尺：合約 §8「兩邊都 refit」—— 改 leaf 資訊量嘅候選要有 A0／A1／B0／B1 四個 arm，fixed 同 refit 兩個 arm 做 Holm；判決器 `evaluate_with_refit_arms`。2026-10-16 已經喺 EXP-12／17／18／31／71／77／79 等用分支模組做參考判決，2026-10-18 正式發佈
- [EXP-20261022-01](EXP-20261022-01-nba-banker-phase1-baseline.md) — NBA 穩膽 Phase 1 baseline：上季 131 份賽前莊家梯級 19,601 行；莊家隱含機率每 stat 贏 L10；穩膽式單腿 flat ROI −6.3%（CI 包 0）；3PM 移出白名單；只量度，冇改 production
- [EXP-20261022-02](EXP-20261022-02-nba-banker-selection-rules-ablation.md) — NBA 穩膽揀腿規則 ablation（上季梯級，dev/holdout）：S/C/P/ALL 全部 not shown（holdout 每 arm 20–183 腿，MDE≈9pp）；S、P 方向一致但跨 0；建議 forward shadow 而非改 live
- [EXP-20261022-03](EXP-20261022-03-nba-probability-layer-vs-market.md) — NBA 機率層 vs 莊家價：live 式引擎 slope 0.52、穩膽區高估 13.6pp；C（莊家價＋L10 logistic）按預先登記規則 passes（ΔBrier vs E −0.025，slope 0.96，唔差過市場），L10 增量極細；今日 10 個 combo 1 校準後 9 個 EV 為負；未改 production
- [EXP-20261023-01](EXP-20261023-01-nba-b2b-flag-correctness.md) — NBA B2B 旗標正確性修正：舊規則 22/22 隊永遠觸發（任何歷史 PPG 跌幅）、MC 由來冇收到旗標、UTC 日期令晚場錯一日；p_10f 平均 +1.08pp 但 p_final／選腿零變化；冇聲稱改善
- [EXP-20261023-02](EXP-20261023-02-nba-injury-status-matching.md) — NBA 傷病排除：精確字串配對漏重音名、只認字面 Out；改全名身份配對＋Doubtful／Suspension 排除、Questionable 排出穩膽；真實 11 場 A/B 零變化，防禦性正確性修正，冇聲稱改善
- [EXP-20261023-04](EXP-20261023-04-nba-partial-season-fill.md) — NBA 開季數據：聯盟 feed 28/30 隊（未打首戰嘅隊冇行）過咗 ≥25 門檻，DEN／CLE 全無 team_stats 同 advanced，兩場零組合；改為逐隊／逐球員由上季補缺（守住賽前截止）；真實 API 驗證 DEN 0→14/14；冇聲稱改善
- [EXP-20261023-05](EXP-20261023-05-nba-fit-layer-shadow-integration.md) — NBA 擬合層 A（Poisson/NB＋逐 stat 重校準）shadow 接駁：只記錄 shadow_fit_* 欄位，唔影響機率／揀注；前瞻證據累積中，未採納
- [EXP-20261021-08](EXP-20261021-08-nba-final-probability-recalibration.md) — live 最終機率 E 嘅單調重校準（isotonic／Platt）可否令每條腿（含賽季初）都有校準機率 | **全覆蓋 passes：冇**。P1（n_cur≥10）K1 isotonic passes（slope .45→.95）、K2 not shown；P2 賽季初全部 not shown（E 水平隨 n_cur 變：第 1 場高估、第 6–10 場低估，P1 映射令第 1 場高估 +8pp）。E 排序力只比 base 高 0.004 AUC，K1 仍輸 layer A（+0.009 Brier、AUC −0.035）；E≥0.80 腿經 K1 後只 22–24% 仍 ≥0.80。預先登記 shuffle test harness 內 FAIL（求解器發散），補充重跑 PASS。無利潤聲稱。
- [EXP-20261021-07](EXP-20261021-07-nba-early-season-minutes-calibration.md) — 賽季初分鐘因子 `f`（μ=rate×min10×f）可否移除高估，令 frozen layer A 喺早期 unit 有效 | **只有 M3 policy（`n_cur≥5` 先出機率）passes；分鐘因子 M1／M2 全部 not shown**：f 將分鐘 bias 拉近 0 但第 1 場 H2 仍高估 −4pp（賽季間比率 0.887–0.925）且 Brier 增益 ≤0.0009；M3 coverage ≈50%，H2／H3 對 live base −0.0124／−0.0154，slope .98／1.00。H2 上季分鐘桶仍有 ±3pp 殘差（描述性警號）。賽季頭 4 場 shadow 維持 null；shadow-extension 設計（新版本 artefact，不改 v1）已寫。無利潤聲稱。
- [EXP-20261021-06](EXP-20261021-06-nba-early-season-carryover.md) — 賽季初（同季第 1–10 場）用上季 rate carryover，frozen layer A 可否由第 1 場起出有效機率 | **冇任何 arm 被採納（NEEDS MORE TESTING）**：A0／A1／X1 六條全過但 selection-bias 預檢否決（20–30 分鐘桶 y−p −4pp，第 1 場 −8pp：賽季初實際分鐘低過 prior-10 4–11%）；carryover 令 count model 大勝 live base（H2 −0.011～−0.016，三季一致），frozen A slope 可轉移但水平高估；live final E 更差。建議 EXP-07 做賽季初分鐘校正；賽季初 shadow 維持 null。無利潤聲稱。
- [EXP-20261023-06](EXP-20261023-06-nba-verified-temporal-ml-rebuild.md) — NBA v2 修正己隊／對手、Final／US 日期標籤、缺值及隨機逐盤切分；49 場實價資料、訓練 7,344／terminal 942 列；RF Brier .1822 輸現役 C .1711 → 不晉升，資料／訓練／推論／回測合約修正
- [EXP-20261023-07](EXP-20261023-07-nba-context-wiring-ablation.md) — NBA blowout／傷停使用率／MC 單位／隊伍 pace 接線及防守 Totals 修正；9×50 captures、p_final／組合零變化；MC ΔBrier −.000688 CI 跨零，唔聲稱改善；官方防守覆蓋 0→523／576

- [EXP-20261024-01](EXP-20261024-01-nba-latest-analysis-review-candidates.md) — NBA 最新逐場分析及 review-only SGM 候選；同源五場 305 個 p_final／正式 combos 不變，15 個真實 SGM 報價接線；工程驗證，無盈利聲稱，正式策略不晉升。

- [EXP-20261024-02](EXP-20261024-02-nba-banker-only-ev-shadow.md) — 正式產品集中穩膽；EV 保留，新增逐關漏斗、零穩膽審計提醒及 B0/B1/B2 forward-only EV 消融；工程隔離驗證，未證明盈利改善。

- [EXP-20261024-03](EXP-20261024-03-nba-actual-price-search.md)：NBA opt-in真價搜尋Q0/Q1/Q2，有限報價、正式策略不變；NEEDS MORE TESTING。

- [EXP-20261025-02](EXP-20261025-02-nba-calibrated-accuracy-review.md)：同一真價搜尋集合的joint機率排序／最弱腿審計；已見6場重播4→5全中不作採用證據，角色資料不足不硬禁AST；正式selector／EV／C不變。

- [EXP-20261025-08](EXP-20261025-08-hkjc-same-course-best-time-protocol.md)：HKJC 同程最佳時間（對全場，扣場地 variant）＋近 6 仗最快 L400 預先登記；篩選 ΔΔLL +0.008（5/5 fold）、對模型 ρ +0.29；fixed_rule 4 arm 全部 REJECT：同程時間將上名馬拉入頭 5（cap@5 +1.1pp）但推走首選（Good −1.6～−2.2pp）；最快 L400 打和，維持上仗 L400。結果見 [results](EXP-20261025-08-hkjc-same-course-best-time-results.md)。
- [EXP-20261025-11](EXP-20261025-11-nba-season-rate-core.md)：獨立模型核心由L10換全季分鐘×產出率，OOF Brier 0.1752→0.1731（CI跨零，4/5 fold）；REB／AST／3PM追平市場、PTS落後；市場＋S vs C結構 −0.0004（CI跨零）；NEEDS MORE TESTING。

- [EXP-20261025-12](EXP-20261025-12-nba-ms-vs-c-forward-protocol.md)：市場＋S（MS）對 Layer C 嘅 forward 判決協議，喺零數據時凍結；MS 係數只用歷史 dev fit；150 場傷害檢查／400 場主要／800 場最終，97.5% 比賽日 cluster CI；工具 nba_ms_forward.py 只讀。

- [EXP-20261025-13](EXP-20261025-13-nba-season-rate-v2.md)：獨立模型 S_v2（對手調整、PTS 拆解、離散度、分鐘 half-life 3）；例行賽 VALID log-loss −0.0055 [−0.0071,−0.0039]；唔用價已同市場打和（REB／3PM 贏市場）；MS2 vs C_refit −0.0003 CI 跨零；未接線。
- [EXP-20261025-14](EXP-20261025-14-nba-ms2-vs-c-forward-protocol.md)：MS2（市場＋S_v2）對 Layer C forward 判決協議，零數據時凍結；同 EXP-12 同一把尺並行；S_v2 shadow 同對手數據（每晚 1 次聯盟球隊 game log）同步接線。
- [EXP-20261025-15](EXP-20261025-15-nba-ms2-reb-3pm-forward-protocol.md)：MS2 只用喺 REB＋3PM 對 C 嘅 forward 協議，零數據時預先登記；400 場 MDE 0.00069；三個並行測試切換前要 Holm 調整。
- [EXP-20261025-16](EXP-20261025-16-nba-season-rate-v3-teammate-absence.md)：S_v3 候選（隊友缺陣，PTS γ0.2／AST γ0.15）；例行賽 VALID −0.0034（PTS −0.0091），屬洩漏上限；有價季後賽冇改善；NEEDS MORE TESTING，未接線。
- [EXP-20261026-01](EXP-20261026-01-nba-s-v3-shadow-and-forward-protocol.md)：S_v3（賽前傷停名單：out／doubtful 權重 1、day-to-day 權重 0 另記 A_dtd、離隊唔計）以 shadow 接線；MS3 forward 協議零數據時凍結；四個並行測試要 Holm。
- [EXP-20261026-02](EXP-20261026-02-nba-availability-official-report-and-late-refresh.md)：NBA 官方傷停報告做輔助來源（只會令穩膽更嚴）、availability_obs 記錄 ESPN／官方狀態同實際上場、final refresh 加 08:30／10:00／11:30／13:00；冇改機率。

- [EXP-20261026-04](EXP-20261026-04-tennis-wta-fresh-history.md)：WTA 官方新 history 固定消融，114 場／300 props；A1 Brier 0.2645→0.2760，落後市場；REJECT，source 及 exposure 品質問題完整保存。
- [EXP-20261026-05](EXP-20261026-05-tennis-simulator-service-order.md)：跨盤發球輪轉 correctness 修正；665 場／1,230 props，Brier 0.251512→0.251835（CI 跨零），未證明準確度提升；不 promotion 投注 family。
- [EXP-20261026-06](EXP-20261026-06-nba-early-season-cross-season-l10.md)：季初 L10 大部分係上季時 AST −7.8pp、3PM −4.5pp（PTS／REB 冇影響），轉隊全部 stat −7～−9pp；季中 AST 同 PTS 一樣可信；live 穩膽區 AST 32 中 16；未改 code。
- [EXP-20261026-07](EXP-20261026-07-nba-season-rate-v4-early-season-weight.md)：S_v4 季初上季比賽 0.25 權重（轉隊再減）；2024 季初揀、2025 季初驗證 −0.0061 [−0.0092,−0.0037]，AST −0.0090；季初 L10 失準係 C 嘅 L10 項造成，S 本身已校準；未接線。
- EXP-20261026-02（補充）：用戶跟 21:00 版本落注 → 朝早 final refresh 唔再重新發佈推介，只發傷停提示；組合 ROI／B2 shadow／季初保護監察新增 21:00 落注版本。
- [EXP-20261026-08](EXP-20261026-08-nba-s-v4-shadow-and-forward-protocol.md)：S_v4 shadow 接線（season_log 加每場球隊）；forward 只比較有上季比賽嘅腿（S_v4 對 S_v2），季初完結或 12-01 判一次；零數據時凍結。
- [EXP-20261026-09](EXP-20261026-09-nba-experiment-readiness-alerts.md)：NBA 實驗準備度通知：每日賽後計，星期一發進度總結，檢查點首次到期即刻提示（primary）；只讀。
- [EXP-20261027-01](EXP-20261027-01-au-1016-bundle-forward-replay.md) — 10-16 改動整批 forward 回放（473 場／10 賽日，舊 6de9e625 vs 現行 c60bcb38）：Gold +1.48pp [+0.30,+2.72]、Good +0.63pp CI 跨零、首選上名 −2.75pp [−7.92,+1.33]；W43 下跌兩個引擎都有，唔係新 code 造成；≥30 賽日再跑
- [EXP-20261027-04](EXP-20261027-04-au-race-time-going-results.md) — 用開跑時官方場地狀況重評（704／2,265 場評分場地 ≠ 開跑評級，多數轉乾 1 級）：v3 fixed_rule **REJECT / primary_regression**，Gold −0.18pp [−0.60,+0.21]、Good −0.04pp；差異場次差係場次本身難，唔係輸入過期

- [EXP-20261027-07](EXP-20261027-07-tennis-game-share-strength.md)：Tennis 過往局數實力＋訓練 combiner，五段 dev 較準，但確認 1819 場 ΔLL CI 跨零；REJECT 上線，保留研究。
- [EXP-20261027-08](EXP-20261027-08-tennis-continuous-rank-prior.md)：Tennis 直接排名先驗五段 dev 較準，確認 ΔLL −.005743 CI 不跨零；但8240場固定歷史價模擬 ROI −12.07%→−14.37%、仍輸去水市場，REJECT 盈利／上線；合併 games arm 未過 dev。
- [EXP-20261016-09](EXP-20261016-09-au-form-quality-margin-results.md) — 近績質素分加負距（eq3／pen／gate_N6）：三個都唔合資格，保留 eq2_N6；跑包尾減少但唔顯著、Gold 輕微跌。記錄原本只喺分支 `claude-au-stability-20261016`，2026-10-27 補入 main。
- [EXP-20261016-10](EXP-20261016-10-au-form-quality-placing-gate-results.md) — 名次先決定獎金加分（pg50／pg33／pgw_N6）：三個都唔合資格；pg33 點估計全部向好（Gold +0.13pp、跑包尾 −9）但 Holm p 0.795。同一 41 日窗第三個 family，轉 forward（EXP-20261027-09）。2026-10-27 補入 main。
- [EXP-20261027-09](EXP-20261027-09-au-pg33-forward-protocol.md) — pg33_N6 forward 測試**預先登記同凍結**：10-28 起新賽日，夠 30 個賽日先開一次；B vs A `fixed_rule`，要 PRIMARY_WIN／RANKING_WIN，否則結案 REJECT。已宣告功效不足（預期效應 +0.13pp vs CI 約 ±1pp）。

- [EXP-20261027-09](EXP-20261027-09-tennis-opponent-adjusted-serve-return.md)：Tennis 對手校正S/R點數實力，五段勝未校正、只四段LL勝rank，REJECT；固定歷史價少蝕147.81u對rank、僅17.87u對原binary且CI跨零，仍輸市場；實際Sportsbet盈利未驗證。
- [EXP-20261027-20](EXP-20261027-20-nba-version-alignment-audit.md)：NBA 版本一致性審計：Telegram ROI 改用 dashboard tracking（21:00 第一個發佈嘅穩膽）；MS 四個測試 epoch 改 10-27；readiness 警告用字；正式穩膽 vs 用戶實際跟嘅 steady 候選未統一，待用戶決定。
- [EXP-20261027-21](EXP-20261027-21-nba-steady-b2-formal-banker-protocol.md) — NBA 正式穩膽改用 steady（B2）：冇 EV 閘、真價 ≥2.0、$1 平注；**模型預期 EV 為負**（基準 14 注 −1.57u、模型估 EV 約 −12%）；預先登記停損 S1 −10u／S2 60 注 CI／S3 命中率審查，暫停唔會自動恢復。產品決定，唔係模型改善。
- [EXP-20261028-11](EXP-20261028-11-au-form-quality-sample-size-results.md) — 近績質素分按場數收縮（k 0.80）／獎金 z 封頂 ±1.567／兩樣一齊：三個 REJECT（primary 點估計負；A1 兩個分層 CI 全負）。少場數馬喺頭 3 名冇被高估，低名次反而被低估。
- [EXP-20261028-12](EXP-20261028-12-au-set-weight-proxy-results.md) — 定磅賽唔再用負磅代理（正面認讓磅，處理截斷名）：§7 正確性修正上線，**唔係已證實改善**。1,265 匹中招；定磅賽負磅代理 AUC 0.511，級數分 0.565。
- [EXP-20261028-13](EXP-20261028-13-au-class-score-rule-audit-results.md) — 級數分逐條審計：只剷「≥15 場」三條（冇代價簡化，Gold +0.03／Good +0.07）；初出、降班剷走有害，留。級數分整體 AUC 0.570。順帶：處女賽懲罰喺「Maidens Ineligible」場都觸發。
- [EXP-20261028-14](EXP-20261028-14-au-class-g5-bonus-magnitude-results.md) — 級數分「1–5 場、上仗頭 25%」加分幅度 walk-forward（網格 0–10）：REJECT，逐窗從未揀過大過 2.31，全紀錄曲線平（Gold 21.26–21.36%）。cohort 差距唔係可落分收益，維持 2.31。
- [EXP-20261028-15](EXP-20261028-15-au-career-starts-calibration-results.md) — 按生涯出賽數校準綜合分（九組 walk-forward）：REJECT，Gold −0.20pp、首選 20+ 仗 Gold CI 全負；3 仗 offset 穩定 +1.5 但換唔到前三，20+ 仗 offset 由正變負。出賽經驗唔需要校準。
- [EXP-20261029-01](EXP-20261029-01-hkjc-trackwork-readiness-results.md) — HKJC 晨操深度審查：四個 §7 錯（比賽行冒充操練，35%「賽日騎師有參與操練」係假；賽後抽嘅檔包埋今仗；跑步機當快操）喺抽取層修正，**唔係已證實改善**（Good −0.29pp 一場，cohort 冇 CI 全負）。六個新讀法（試閘、距最後一課、上仗後負荷、同日同場地快操速度、同平時習慣比、騎師真係有操）Holm 後全部 UNRESOLVABLE，forward 夠 60 個賽日重跑。
- [EXP-20261029-02](EXP-20261029-02-hkjc-trackwork-v2-results.md) — HKJC 晨操 v2：剷走晨操 135 場郁但 Gold／Good 0.00（冇貢獻）；四個新讀法（試閘速度、末段、快操加速、高質課數）冇一個過，試閘速度 OOS 顯著負；十特徵 walk-forward REJECT（Good −0.87pp）。「操得快跑輸」係非單調噪音。修「試閘段速訊號強」常數顯示。
- [EXP-20261029-21](EXP-20261029-21-hkjc-cleanroom-logit-results.md) — 「砍掉重練」測試：賽果庫 14 特徵 conditional logit（walk-forward、零人手規則）vs 現行引擎 345 場：**REJECT／primary_regression**，Good −5.51pp [−10.63, −0.58]、Gold −2.61pp；capture@5 打和（62.3% vs 62.3%），差距全喺頭三排序
- [EXP-20261029-02](EXP-20261029-02-hkjc-trackwork-v2-results.md) — HKJC 晨操 v2：剷走晨操 135 場郁但 Gold／Good 0.00（冇貢獻）；四個新讀法（試閘速度、末段、快操加速、高質課數）冇一個過，試閘速度 OOS 顯著負；十特徵 walk-forward REJECT（Good −0.87pp）。「操得快跑輸」係非單調噪音。修「試閘段速訊號強」常數顯示。 **決定：晨操退出排名**（`TRACKWORK_SCORING="off"`，live = 已測 arm，404 場零差異）。
- [EXP-20261031-01](EXP-20261031-01-nba-espn-league-tables.md) — NBA：stats.nba.com 封鎖期間用 ESPN 賽果計球隊／球員進階數據（回合數 ×0.98 後 PACE 中位差 0.65、DEF_RANK 1 位、TS/eFG 一樣、USG 0.6）；同環境重跑 13,376 條腿：拎走追蹤數據零變化，完整後備 2.5% 腿有變、最多 7pp。**KEEP（數據後備）**，nba.com 一通自動切返。
- [EXP-20261101-41](EXP-20261101-41-au-whole-race-speed-core-results.md) — AU 速度重建 2c：全程速度（頭馬時間＋輸距，情境標準）取代 L600 做速度分。leaf AUC 0.6196 vs 0.6063，但 v3 Gold −0.79pp／Good −0.91pp、§8 both_arms_reject。原因：同 form／consistency／class 重疊（ρ 0.356 vs 0.237）。只用 08-05→10-16，保護 S2 forward。**REJECT**。
- [EXP-20261101-42](EXP-20261101-42-au-l800-l600-l400-results.md) — AU 逐駒 L800／L600／L400／L200（RQ 真值，2,458 場）：單獨全部輸畀完成時間（AUC −0.010 到 −0.024，CI 全負）；疊加 log-lik 微量正但 AUC 冇升，係數負（收腳快但輸 = 被高估）。Sportsbet 冇逐駒段速。**結案，只做顯示**。
- [EXP-20261101-43](EXP-20261101-43-au-speed-wrapup.md) — AU 速度重建收尾：速度分全部改叫 `speed.py`、剷 Racenet 死聚合、往績行存原始 `RaceL600`、修說明（own 唔再寫成賽事數）、修 dashboard 比較圖（近期加權改句令 regex 失效）、加逐仗證據表。全語料 4,049 場重評 byte-identical。**結構交付，排名零變化**。
- [EXP-20261102-04](EXP-20261102-04-au-class-rebuild-results.md) — AU 班次部分重建：計算搬入 `class_rating.py`（全語料 4,086 場 A/A byte-identical）；剷死 RT 豁免／錨點；修負磅分基礎分同維度判語。逐條消融：剷「兩歲初出」（只郁 1 場）同「省賽轉都會 −5.48」（Gold、Good +0.03pp）；初出馬、出賽 ≤5 場、降班有訊號保留（全剷 top3 capture CI 全負）。F1（§7）負磅代理唔再扣級數份額。高班實績搬入級數分 REJECT。**冇代價簡化＋正確性修正，唔係改善**。
- [EXP-20261102-07](EXP-20261102-07-au-draw-big-field-results.md) — AU 大場次檔位分（walk-forward β，Z8／Z10／R8 raw 格數／ZD8 按路程）：四個 arm NDCG／AUC 全正、Gold 冇負（Z8、ZD8 單獨 RANKING_WIN），但 Holm 後最細 p 0.068 → **REJECT**；β 長短途差唔多；建議 forward shadow。
- [EXP-20261102-08](EXP-20261102-08-au-draw-forward-protocol.md) — AU 大場次檔位分（≥8 匹，β 1.4274）**USER-ACCEPTED EXPERIMENTAL LIVE**（`draw.py`，`WC_AU_DRAW_LIVE=0` 回退）：forward 監察有檔位 vs 冇檔位，每晚 interim 累計，1,000 場 v3 fixed_rule 判一次；已入 forward tracker。**唔係已證實改善，進行中**。
- [EXP-20261102-09](EXP-20261102-09-au-draw-rebuild.md) — AU 檔位重建：`pace_map_score` 改為 60 + draw.py 檔位分（同入綜合分一致），剷舊逐場地矩陣／計算器／as-of 載入（約 1MB）同 `WC_PACE_BIAS`；全語料 40,080 匹排名 0 差。檔位同其餘模型場內 ρ +0.000 → 唔需要 refit。**結構交付**。
- [EXP-20261102-10](EXP-20261102-10-au-track-going-rebuild-results.md) — AU 場地／地況／濕地重建：計算搬入 `track_going.py`（A/A byte-identical）；剷「爛地未經驗證 −6.4」同重地專項三條（合併 Gold +0.03pp／Good 0）；同場 0 上名扣分（剷走 Gold CI 全負）同濕地 overlay（剷走 Good −0.52pp）保留。地況往績 ② 剷走排序指標 CI 全正但 Good −0.03pp，另行跟進。濕地審查：分析地況同官方地況 24.2% 唔同，但用官方地況重評冇變好。**冇代價簡化，唔係改善**。
- [EXP-20261102-11](EXP-20261102-11-au-overseas-class-labels.md) — §7：英愛港法 `CLn`（1 最高）被當澳洲 Class（1 最低）讀，Group 馬被當鄉鎮 Class 1；`overseas.py` 換成澳洲對等標籤。35 場郁、零顯著退步；效果細（外地馬低估主因係獎金、冇 L600、冇騎師數據）。**正確性修正，唔係改善**。
- [EXP-20261102-12](EXP-20261102-12-au-overseas-form-quality-rating-proxy.md) — 英愛法往績為主嘅馬：近績質素分（獎金冇得同澳洲比）改由官方讓磅分推算（0.43 × 場內評分 z）。08-05 起只郁 29 場，Gold／Good 各 −1 場、名次誤差 3.60 → 3.37 —— 樣本太細判唔到。**USER-ACCEPTED EXPERIMENTAL LIVE**（`WC_AU_OVERSEAS_RATING_PROXY=0` 回退）。
- [EXP-20261103-01](EXP-20261103-01-au-track-specialism-results.md) — AU 場地與地況適性改「相對生涯」專長（＋好地往績）：SPG／SP／SPW 全部 REJECT。SP 最接近：排序指標兩個 CI 全正、Gold +0.27pp，但 Good −0.03pp（約 1 場）觸發 primary_regression；SPW 證實濕地 overlay 仲有用。leaf AUC +0.019 冇轉化成場數指標。研究碼喺分支 `claude-track-specialism-exp-20261103`，live 冇改。
- [EXP-20261103-02](EXP-20261103-02-au-track-module-simplify.md) — AU 場地模組簡化：單一 parser／常數 dict、剷由來冇觸發嘅乾地扣分；全語料 40,216 匹分數零差異。搵到截斷紀錄兩個讀法唔同（改正 Good −0.12pp 顯著）同「同場同程: 1:」字串比對入分。
- [EXP-20261103-03](EXP-20261103-03-au-truncated-wet-record-fix.md) — AU 濕地 overlay：2026-08 截斷紀錄（`7:`，上名數唔知）唔再當「0 上名」。good_positional −0.12pp CI 全負、§7 唔過；**USER-ACCEPTED**（反映真實能力）。只改 2026-08 歷史語料，live 唔郁。
- [EXP-20261103-04](EXP-20261103-04-au-track-specialism-s8-results.md) — AU 場地 SP 用 §8 兩邊 refit 重測（短名單得 SP：其餘「準咗但被食」候選已用 §8 測過或者冇權重）：**REJECT / both_arms_reject**。fixed Gold +0.30 Good +0.04 但排序 CI 跨零；refit Good −0.09；stale 重配權重 Good −0.30，搵唔返截斷修正嗰 −0.12pp。
- [EXP-20261103-05](EXP-20261103-05-au-jockey-trainer-module-simplify.md) — AU 騎練訊號簡化：`jockey_trainer.py` 唯一計算位置；剷由來冇觸發嘅練馬師 empirical fill、研究開關、六個 0.0 key；全語料 40,216 匹分數零差、797 匹報告文字零差。搵到薄樣本騎師另一把尺同練馬師證據標籤永遠 observed。
- [EXP-20261103-06](EXP-20261103-06-au-thin-jockey-and-trainer-evidence.md) — §7：LY 少過 10 場嘅騎師由另一把尺（prior 0.365／spread 100）改為中性 60（同練馬師一致；96 匹，Gold／Good 0.00）；練馬師證據標籤以前永遠 observed，改為只限統一率／tier。
- [EXP-20261103-07](EXP-20261103-07-au-fit-class-rule-results.md) — 「人馬配搭 ≥72 兼級數分 <58 → −3」（日常 Agent 更新加嘅手寫規則）全語料 0 匹觸發：配搭分 ≥72 得 25 匹、冇一匹級數分 <58（初出馬先會 <58，但佢哋去唔到 72）。已剷，分數零差。
- [EXP-20261103-08](EXP-20261103-08-au-flemington-straight-draw-results.md) — AU Flemington 直路賽（≤1200m）檔位分歸零：直路冇彎，內檔機制唔存在（最內五分位上名 20.6% vs 其他場地 32.1%）。67 場郁、乾淨窗口 12 場；Gold 0、Good +0.06、ndcg +0.006；**USER-ACCEPTED 機制修正，上線**。
- [EXP-20261103-09](EXP-20261103-09-au-stability-module-simplify.md) — AU 狀態與穩定性簡化：`stability.py` 唯一計算位置；後備組合三份複本合一；剷 `WC_DISABLE_AU_PERFORMANCE_QUALITY`。全語料 40,216 匹零差。後備組合佔語料 36.8%（live ~10%），live 後備實質係 0.6 近績 + 0.4 穩定性。
- [EXP-20261103-10](EXP-20261103-10-au-stability-minus4-rules-results.md) — §7：剷「近績分 ≥72 兼級數 <60 → −4」同「穩定性分 ≥72 兼場地 <57.1 → −4」（日常 Agent 更新加、重複計分）。809 匹郁；Gold +0.06、Good −0.03，CI 全跨零 → 上線。
- [EXP-20261103-11](EXP-20261103-11-au-stability-fallback-calibration.md) — 診斷：近績質素分後備組合有冇偏差。08-05 起後備馬被高估 −2.11pp，但全部係 8 月舊 Formguide 冇出馬數嘅語料問題；09 起（代表 live）後備 +0.06pp [−1.21, +1.41]，同主路對齊 → **唔修**。
- [EXP-20261103-12](EXP-20261103-12-au-form-quality-low-tail-results.md) — AU 近績質素分低端加斜（z < −1 斜率加倍）：**REJECT**。fixed Gold −0.18pp CI 全負、三個分層 CI 全負（含首選 $1–3）；§8 both_arms_reject。最低 10% −7.65pp 嘅 cohort 殘差落唔到排名，方向唔好再試。
- [EXP-20261103-13](EXP-20261103-13-au-engine-dead-code-and-preparation-split.md) — AU 引擎清理：剷 2 個 0 引用 function 同 `WC_DISABLE_AU_HEALTH_SCORE`；試閘備戰由「加入配搭分再搬出」改為一開始分開計。全語料 40,216 匹零差；順手修好 27 匹人馬配搭說明被刪成空字串嘅顯示 bug。
- [EXP-20261014-11](EXP-20261014-11-hkjc-official-draw-stats.md) — **REJECT ×2**（HKJC 官方檔位統計入分）：官方頁窗口 = 今季+前兩季，用 rail_draw_results 逐格 PIT 重建，26/27 季九份存檔頁 437/478 格（91.4%）五個數全同（其餘多數只差冇完成嘅馬）；05-31 頁 0%（缺 2023/24）。取代／對半混合現行 draw_score：F 窗口（85 場，重建=live）primary 點估計負，但連成個 draw leaf 都細過 MDE（UNRESOLVABLE）；S 窗口（~200 場）replace ndcg@5 −2.81 CI 全負。場內 ρ≈0.3 正交但逐檔位格太嘈
- [EXP-20261103-14](EXP-20261103-14-au-engine-core-split-data-prep.md) — `engine_core.py` 拆出 `data_prep.py`（7,161 → 4,734 行）；145 個舊名 re-export。全語料分數零差、報告文字完全一樣、入口鏈同 dashboard 核對通過。
- [EXP-20261104-01](EXP-20261104-01-au-dashboard-display-fixes.md) — AU dashboard 顯示修正：試閘備戰加判讀同證據、leaf 標籤由 registry 推導（以前印英文 key）、直路賽劇本冇「首彎」。分數零差，文字只改預期三處。
- [EXP-20261103-15](EXP-20261103-15-nba-rebuild-formula-results.md) — NBA 重寫：唔睇價嘅 ESPN 季度模型 S 做主機率 holdout 顯著輸 C（+0.0051）；**MS（市場 0.93＋S 0.11）KEEP**（−0.0039 [−0.0049,−0.0026]）；「聯合機率最高」揀腿同 B2 分唔出（CI ±15pp）→ B2 保留但乾淨重寫（88/89 場一樣）；新 `nba_engine` 取代 generate_nba_reports／MC／ML／fit／prob layer
- [EXP-20261103-16](EXP-20261103-16-nba-forward-tests-closed.md) — NBA 全部 forward／shadow 測試（MS1–3、S_v4、季初保護、Q/P 上場率、落注時間、B0/B1 shadow、fit A）隨 nba_engine 重寫中止，**冇判決**；記低中止時進度
- [EXP-20261104-02](EXP-20261104-02-au-engine-core-split-narrative.md) — `engine_core.py` 拆出 `narrative.py`（64 個純報告 method，AST 呼叫圖證實評分路徑去唔到；4,734 → 3,557 行）；引擎指紋改為包晒成個 AU package（以前漏咗 6 個維度模組）並重新 calibrate。分數、文字、dashboard payload 全部零差。
- [EXP-20261104-10](EXP-20261104-10-au-betting-edge-results.md) — AU 點樣贏錢：模型對市場**冇**額外資訊（6 個市場 Δlogloss CI 全部跨零）；Sportsbet 定額乜規則都蝕（熱門 −5% 至 −11%），Betfair BSP 同樣規則 ≈ 打和；冇場次類型要避開；Kelly = 0。揸到退出馬扣減陷阱（未扣時假 +18%）同 `au_betting` 結算冇扣減。
- [EXP-20261104-12](EXP-20261104-12-nba-market-errors-and-late-news-results.md) — NBA：莊家錯價分類（項目／價位／角色／往績／主客／S 分歧）全部負 ROI、0 個候選；21:00 後臨場缺陣 37 宗、隊友腿冇效應（−1.2pp CI 跨零）；21:00→收市價幾乎唔郁
- [EXP-20261104-12](EXP-20261104-12-au-betting-settlement-scratch-deductions.md) — §7：`au_betting.settle` 加退出馬扣減（估算：Σ1/退出馬位賠 ÷ 派位數）。08-13..11-03 共 1,896 注，106 注中咗有遲退出；ROI −21.82% → −23.59%，以前每日結算報好咗 1.8pp。
- [EXP-20261104-13](EXP-20261104-13-nba-teammate-absence-shift-results.md) — NBA「缺陣變化」（今日缺陣 − 最近缺陣，按份額）：加入模型 holdout 反而差 +0.0005 → REJECT；接手／復出腿 ROI 同對照一樣；live 模型反而輕微高估接手球員
- [EXP-20261105-01](EXP-20261105-01-au-rank1-odds-threshold.md) — AU 模型第 1 選 × 賠率門檻（用戶：≥ 2.0）：贏注 Sportsbet −15.7%、Betfair BSP +1.0% [−7.5, +10.5]；所有門檻 BSP ≈ 0、Sportsbet −15 至 −20%；位注門檻越高越差。門檻唔會變出優勢，差距全部係抽水。
- [EXP-20261105-05](EXP-20261105-05-au-form-quality-prize-dominance-results.md) — AU 近績質素分獎金蓋過名次（大賽輸遠都高分）：C1 獎金封頂 §8 RANKING_WIN；用戶揀 **C2（跑得好先攞獎金分）+ C2 refit 權重 USER-ACCEPTED 上線**（Good +0.91～+1.15，Gold 冇升，大爛地 Good CI 全負待跟進）；C3（PF 場數收縮）REJECT。
- [EXP-20261105-06](EXP-20261105-06-au-c2-heavy-going-results.md) — AU C2 大爛地 Good 變差：大爛地名次 AUC 跌（0.638→0.599）、獎金 AUC 升（0.568→0.591），C2 用名次閂獎金分喺大爛地蝕。**H2 今場 Heavy 用舊公式** v3 PRIMARY_WIN（Good +0.15 [+0.03,+0.31]；大爛地 +2.59，收返 ~83%）但 §8 功效唔夠 REJECT；用戶揀 **forward 測試**（200 場大爛地，tracker `heavy_h2`），live 照用 C2。H1（往績 Heavy 唔打折）REJECT。
- [EXP-20261105-07](EXP-20261105-07-au-debut-gap-diagnosis.md) — AU 初出馬診斷：主要缺口係**成組低估**（混合場模型頭三揀 339 個初出 vs 實際 563、市場 602；模型名次 7+ 嘅初出入三 +4.3pp），源頭係表現質素分「冇證據」= 52.4 令 fallback 近績質素 57.0；初出馬之間排序差市場 0.085 AUC，練馬師初出成績幫唔到。順帶：2026-08-05～09 共 23 場次 Logic 儲住過期 `career_race_starts=0`（1,695 匹有往績）。冇改 code。
- [EXP-20261105-08](EXP-20261105-08-au-replay-stale-career-starts.md) — AU 重播正確性修正：08-05～09 共 23 場次 Logic 存住過期 `career_race_starts=0`（2,086 匹有往績馬被當初出、試閘分照計），live 經 enrich 冇事但 dump 直接讀。dump 而家由 `facts_section` 重抽；v3 改 119 場，Gold −0.09 [−0.24,0]、Good +0.03，§7 PASS。
- [EXP-20261105-09](EXP-20261105-09-au-debut-no-evidence-neutral-results.md) — AU 初出馬「冇證據」穩定性分 52.4 → 60（D1，零參數）：v3 RANKING_WIN（Good +0.17 [0,+0.37]、ndcg +0.07 CI 全正），§8 兩 arm 方向正但證據唔夠 REJECT；混合場頭三初出 344→417（實際 574），拉入嗰批入三率同出過賽一樣。**用戶接受上線**（rollback `WC_AU_DEBUT_NEUTRAL=0`）+ forward 監察 700 場（tracker `debut_neutral`）。
- [EXP-20261106-02](EXP-20261106-02-au-betfair-market-movement-protocol.md) — AU Betfair 交易所價格走勢：Basic 1 分鐘 LTP（16,999 場）資料檢查三項唔過（T−60 覆蓋 67%、過期 LTP），**冇睇賽果即停**；修訂為 API 自己記錄（每分鐘最佳買賣價、delayed key、只讀），夠 2,000 場先判 Q1／Q2。
- [EXP-20261109-01](EXP-20261109-01-hkjc-rebuild.md) — HKJC 引擎重建：god class 拆 4 個 mixin、features 改 package import、剷 7 個 shadow／3 個合成 shim／19 個冇入口 script；434 場排名只有 7 場頭三以外打和對調、Gold/Good/首選不變；退出馬唔再令成場拒評（+6 場）；新增白話重點（按 impact 講原因、👀 留意）同頭馬追蹤。win focus：主 KPI 維持 Good（首選頭馬 25.1% vs 熱門 28.1%，上名 52.3% vs 60.1%）。審計：docs/audits/hkjc-rebuild-20261109.md
- [EXP-20261109-02](EXP-20261109-02-hkjc-rolling-class-record.md) — HKJC 今季下跌診斷＋級數分改用賽前 365 日往績：**REJECT**（Gold／Good −0.26pp，今季 −1.13pp）。市場 AUC 都跌 0.02、模型跌 0.05；最大跌幅喺 class_score（季內新季冇料），但補返嘅資訊同近績重疊。數據管線冇斷；檔位原始號碼今季本身弱咗。
- [EXP-20261111-06](EXP-20261111-06-nba-stat-specific-rates.md) — NBA S 逐項公式五個改動全部 REJECT；三分拆法嘅好處已經由上季數據混合提供。
- [EXP-20261111-13](EXP-20261111-13-hkjc-class-dimension-rename.md) — HKJC 級數優勢改名評分與經驗，純顯示、排名零變化。
- [EXP-20261111-14](EXP-20261111-14-hkjc-weight-advantage-lbs.md) — HKJC 負磅著數（磅數差）：模型之上冇訊號；見習減磅唔係著數。
- [EXP-20261111-11](EXP-20261111-11-hkjc-l400-standardised-forward.md) — HKJC L400 標準化 forward：用 10-11 起未見過嘅 holdout 判一次；arm 原封。
- [EXP-20261111-10](EXP-20261111-10-hkjc-rating-gap-live.md) — HKJC 負磅分改讀官方評分差距，Kelvin 決定上線；差異係分界擺位，唔係評分 vs 負磅。
- [EXP-20261111-09](EXP-20261111-09-hkjc-top-weight-recheck-and-rating-gap-rerun.md) — HKJC 頂磅缺口已消失；評分差距第三次量：Gold 升 Good 微跌，交 Kelvin 決定。
- [EXP-20261111-08](EXP-20261111-08-hkjc-well-in-vs-rating.md) — HKJC well-in：模型能力固定後評分冇影響；負磅調轉後頂磅缺口已消失。
- [EXP-20261111-07](EXP-20261111-07-hkjc-class-up-penalty.md) — HKJC 升班扣分：群體 −4.1pp 係真，但引擎 A/B 輸；文字層「降班有著數」要改。
- [EXP-20261111-06](EXP-20261111-06-hkjc-trainer-jockey-class-move.md) — HKJC 練馬師／騎師 × 升降班：兩條都 REJECT；匹馬升班＝上仗贏咗，form 已捉到。
- [EXP-20261111-05](EXP-20261111-05-hkjc-trainer-by-class.md) — HKJC 練馬師 × 班次：冇訊號而且唔穩定（跨季 r −0.027），唔開引擎 A/B；升降班未測。
- [EXP-20261111-05](EXP-20261111-05-nba-s2-shadow-forward-protocol.md) — NBA S2 shadow（v2 上場時間）接入引擎，市場＋S2（S 份額 0.35）forward 對現行 MS，14 日／10,000 腿判。
- [EXP-20261111-03](EXP-20261111-03-nba-minutes-model-v2.md) — NBA 上場時間模型 v2：as-of 候選細但真（S −0.0015），最大嘅獎係當日正選名單；候選未接線，下一步 shadow＋forward。
- [EXP-20261111-04](EXP-20261111-04-nba-banker-line-closeness-scan.md) — NBA 穩膽「線太貼」：五種距離量度都分唔開，命中率一律約 70%；差一係結構性，REJECT。
- [EXP-20261111-02](EXP-20261111-02-nba-s-model-error-decomposition.md) — NBA 獨立模型 S 誤差拆解：上場時間係最大槓桿（完美時間 −0.042 log-loss），下一步係時間模型唔係新得分公式；只量度。
- [EXP-20261111-01](EXP-20261111-01-nba-banker-pick-penalty-forward-protocol.md) — NBA 穩膽「差一」核實係真；模型整體冇高估，問題喺揀腿；揀腿懲罰 forward 登記（400 腿／20 日）。
- [EXP-20261110-03](EXP-20261110-03-nba-ou-under-arms-forward-protocol.md) — NBA 大細盤 under 兩個紙上 arm（線高過 L10 平均、模型分歧 ≥8pp）forward 登記；全面掃描結果：冇盤口證實賺錢，under 接近打和。
- [EXP-20261110-01](EXP-20261110-01-nba-featured-ou-forward-protocol.md) — NBA 大細盤精選紙上盤（每場一注、每日最多 10 注）forward 登記；F250 中期／F1000 終判，dashboard 獨立顯示。
- [EXP-20261109-04](EXP-20261109-04-nba-minutes-risk-and-late-receivers-protocol.md) — NBA forward 預先登記：M 上場時間風險、T 臨場缺陣接手隊友；只用 11-10 起數據，`nba_forward_tracker` 夠數自動判一次＋Telegram。
- [EXP-20261109-03](EXP-20261109-03-hkjc-weight-refit-ml.md) — HKJC 外層權重 walk-forward refit（τ／free）＋ML（條件 logit、GBM）：**全部 REJECT，維持現行**。三個擬合一致話形勢偏高（有效份額 ~21% vs 29%）、狀態偏低、級數偏低，但冇一個 out-of-sample 贏；GBM 最差（Gold −2.89pp CI 全負）。
- [EXP-20261110-05](EXP-20261110-05-au-pf-coverage-alert-debut.md) — AU PF 覆蓋警報唔再將初出馬當缺數據（診斷修正，排名零差；原編號 -03 同 tennis 撞號）：舊警報 402 場 → 92 場；失手體檢 ledger 用新規則重寫 199 場；剩低缺口（Port Lincoln 等 18 個場地）係 Sportsbet 本身冇 600m 段速，唔係管線問題
- [EXP-20261111-31](EXP-20261111-31-au-form-quality-scale-results.md) — AU 狀態與穩定性場內 SD 放大（Warwick Farm R1 Shahaameh 94.6）：SD 下限 F1／固定尺 F2 **兩個都 REJECT**（Gold／Good 點估計負，只有 top3@5 +0.3）；細 SD 場次 ≥85 首選跑少 4–6pp 但 CI 跨零
- [EXP-20261113-08](EXP-20261113-08-hkjc-historic-sectional-screen.md) — HKJC 歷史逐匹分段 6,036 場（2019 起，同 formguide 10,047 匹次 0 差異）：**段速概念 PASS**。整組喺評分＋輸頭馬＋表現數字之上 +0.145／SD、頭二選有中 +0.74pp CI 全正，Gold／Good 冇跌；有用嘅係前段／全程對標準扣當日快慢＋前段走位，L400 已被食晒。下一步引擎 A/B
- [EXP-20261113-09](EXP-20261113-09-hkjc-hist-sectional-engine-ab.md) — HKJC 引擎 A/B：歷史標準前段／全程對標準入段速（b=0.5，三個 arm）：**REJECT**（389 場 Gold −1.3、Good −1.0~−2.3）；但 Gold 跌幅同場內洗牌 null 一樣（38–51 百分位），capture@5／競爭 recall CI 全正、F 高過 97.5% null。呢個語料判唔到；要歷史回放或 forward
- [EXP-20261113-41](EXP-20261113-41-au-short-straight-front-walkforward-results.md) — AU 短直路（<375m）前置馬加分，幅度 walk-forward 擬合（β ≈ 2.2，同人手 L2 一樣）：**REJECT / primary_regression**（Gold +0.08、Good −0.05 3/6 塊）；只有 top5 AUC +0.11 CI 全正 —— 頭 5 名排序準咗但換唔到 Gold／Good
- [EXP-20261113-42](EXP-20261113-42-au-track-geometry-fill.md) — AU 賽道直路補齊：85 → 108 → 120 個場地（場次覆蓋 76% → 93%）；Sportsbet cache 準確度 70% 只補空格；racinglife 回防機械人頁，加 horise 做第二來源（justhorseracing 有過期數，Gawler 2030/220 vs 官方 1840/300）；生成器 `--fill-missing` 唔再洗走級別；全語料排名零差
- [EXP-20261114-03](EXP-20261114-03-hkjc-replay-diagnostic-refit.md) — HKJC 外層權重 S 版（6,047 場歷史回放 dev fit、段速固定）：回放 holdout 1,710 場 Gold +1.93、Good +2.16、capture@5 +1.61、頭二 +2.22（全 CI>0）；live 389 場 fixed_rule REJECT（舊權重調參場次）；**Kelvin 決定上線**＋forward `s_weights_post_live`
- [EXP-20261114-04](EXP-20261114-04-hkjc-replay-sectional-arms.md) — HKJC 段速 FT 組件（前段＋全程對 as-of 標準、扣當日快慢）：回放 holdout 方向全正、CI 跨零（邊緣）；**Kelvin 決定上線**＋每日自動更新表＋forward `sectional_ft_post_live`；backfill 兩位數年份修正一齊入
- [EXP-20261114-06](EXP-20261114-06-hkjc-replay-debut.md) — HKJC 初出馬練馬師初出紀錄：模型之上 dev／holdout 都真；加分邊緣（holdout Good −0.06）→ **Kelvin 決定顯示層（標籤）＋forward shadow `debut_trainer_shadow`**
- [EXP-20261114-07](EXP-20261114-07-hkjc-replay-international.md) — HKJC 外隊馬：每個模型排名組入位率係本地馬 1.5–2 倍（42 場，描述）；原因係「中性 60」喺精英場次偏低；**Kelvin 決定只標示「外隊馬｜本地資料不足」＋國際賽日提示，唔用外部數據**
- [EXP-20261114-01](EXP-20261114-01-hkjc-weight-per-section.md) — HKJC 逐段負磅效應（~16,000 對同馬配對）：前段冇影響；L400 ~0.008 秒／磅唔隨路程升；現行中長途 L400 係數可能高估 2–3.5 倍（排名影響實測近零，EXP-20261114-12）
- [EXP-20261114-02](EXP-20261114-02-hkjc-replay-fidelity-gate.md) — HKJC 歷史引擎回放忠實度閘 **PASS**（378 場：raw 排序 0.973、首選一致 82.5%、Gold −0.79、Good −1.85）；離線真流程 6,047 場 0 失敗；回放 Good／頭二系統性低少少
- [EXP-20261114-05](EXP-20261114-05-hkjc-replay-awt-straight-experience.md) — HKJC 冇泥地經驗 −9pp（三窗確認，H2 forward PASS）但扣分 REJECT；冇直路經驗 REJECT
- [EXP-20261114-08](EXP-20261114-08-hkjc-replay-rating-gear-intent.md) — HKJC 評分跌／到贏馬水平、配備、馬房出擊：模型之上只有「換上頂級騎師」真，但加分 holdout Gold −0.88 REJECT
- [EXP-20261114-09](EXP-20261114-09-hkjc-replay-awt-sectional-and-integration.md) — HKJC 泥地段速（新訊號）holdout Good −1.19 REJECT；整合 refit = S 版
- [EXP-20261114-10](EXP-20261114-10-hkjc-replay-forward-tests.md) — HKJC 現有 forward 測試回放判：評分差距、L400 負磅換算維持；L400 標準化唔上
- [EXP-20261114-11](EXP-20261114-11-hkjc-replay-awt-straight-deep.md) — HKJC 泥地／直路深挖（Kelvin 決定 5、7）：直路表現、泥地相對草地、泥地前段係真訊號，但加分 dev 全部 REJECT
- [EXP-20261114-12](EXP-20261114-12-hkjc-replay-signal-audit-and-retries.md) — HKJC 19 組訊號審計：S 版權重下冇可剷噪音（舊權重下嘅「噪音」係權重錯配）；賽績線「強」字修正唔修；三個重試 REJECT
- [EXP-20261115-01](EXP-20261115-01-hkjc-course-fit-and-small-fixes.md) — HKJC 泥地／直路轉化（校準加分、分段權重）同一般化場地類型適性（全部場次篩選 CI 全正、δ 穩定）排名都唔過 Gold／Good；結論：把尺同改善幅度唔配（改尺交 Kelvin）；L400 係數改實測、賽績線顯示修正、換騎 forward shadow
- [EXP-20261115-02](EXP-20261115-02-hkjc-ruler-v4-and-course-fit.md) — **HKJC 歷史回放尺 v4**（Kelvin 決定：主指標 log-loss，Gold／Good CI 下界 > −1pp，贏 null）；A/A REJECT ✅；場地類型適性用 v4 仍然 REJECT（效果本身細）
- [EXP-20261115-03](EXP-20261115-03-hkjc-leaf-continuous.md) — HKJC 19 組訊號重建第一批：近績／L400／完成時間由階梯改連續，dev 三個都 REJECT（log-loss CI 跨零）；缺口唔喺 leaf 形狀
- [EXP-20261115-04](EXP-20261115-04-hkjc-signal-interactions.md) — HKJC 訊號 × 情境互動（維度 × 短途／長途／泥地／跑馬地，walk-forward）：dev PASS、holdout Δlog-loss −0.00069 同 dev 一致但 Holm 99% 唔過 → REJECT；交 Kelvin 揀 forward shadow
- [EXP-20261115-05](EXP-20261115-05-hkjc-class-advantage-negative.md) — HKJC 班次優勢喺模型之上係反指標（同路程適性／穩定性重複）：單參數扣分 dev PASS、holdout −0.00023 CI 跨零 REJECT；已由 EXP-04 shadow 覆蓋
- [EXP-20261115-06](EXP-20261115-06-hkjc-longshot-diagnostic.md) — HKJC 冷門馬診斷：賠率 ≥10 群組內市場 AUC 0.683 vs 我哋 0.621；同市場唔同意嘅冷門 ROI −35%；上仗賠率 dev in-sample −0.0025 但係市場衍生，待 Kelvin 批准
- [EXP-20261115-07](EXP-20261115-07-hkjc-market-history.md) — HKJC 上仗賠率（Kelvin 批准測市場歷史）：holdout Δlog-loss −0.00315（Holm PASS）、AUC +0.0055、Good +1.11；兩部分（賠率＋冇上仗指示）各自有用；上線待 Kelvin
- [EXP-20261115-08](EXP-20261115-08-hkjc-run-style-draw-bias.md) — HKJC 跑法／檔位／場地偏差：跑法偏差 holdout PASS（−0.00037，排名幾乎唔郁）、檔位偏差邊緣 REJECT、上仗逆偏差冇訊號；搵到賽果庫 2024-09–2026-05 Course／Going 欄壞（只影響研究）
- [EXP-20261115-09](EXP-20261115-09-hkjc-kelvin-questions-diagnostic.md) — Kelvin 8 條問題診斷：熟手換騎冇訊號；上仗賠率喺休息 ≥90 日／轉場地過度追熱門；自購馬首戰仍高估 6pp；降班＋換騎、轉馬房、除去配備正、首次配備負（只診斷）
- [EXP-20261115-10](EXP-20261115-10-hkjc-pattern-batch-l400-ft.md) — HKJC 候選批次：12 個 pattern（合併 log-loss −0.00089 但 Good 下界 −1.25）、L400 近 6 仗（變差）、FT 負磅（冇效）全部 dev REJECT；dump fit 改標準化 newton-cg
- [EXP-20261115-11](EXP-20261115-11-hkjc-run-style-bias-deep.md) — HKJC 跑法偏差深挖：73% 日子同向、強反向 0.3%；中場壓地冇影響；即場偏差相關 0.01（長期 0.19）；喺上仗賠率之上 dev REJECT → 唔上線
- [EXP-20261115-12](EXP-20261115-12-hkjc-refit-v3.md) — HKJC 外層權重 refit（v3：S 版＋FT＋L400 實測＋上仗賠率）—— dev REJECT，唔上線
- [EXP-20261115-13](EXP-20261115-13-hkjc-l400-standardised-6-runs.md) — HKJC L400 對標準＋扣當日快慢＋負磅換算，近 6 仗 —— dev REJECT
- [EXP-20261115-14](EXP-20261115-14-hkjc-trainer-longshot-oldfav-diagnostic.md) — 練馬師出擊、冷門、上仗熱門／老馬、潘頓 —— 診斷
- [EXP-20261115-15](EXP-20261115-15-hkjc-old-winner-jockey-rating.md) — 老馬贏後、騎師升降級、評分跌返贏馬分 —— holdout 全 REJECT；兩個 pattern 改做顯示標籤＋forward shadow
- [EXP-20261115-16](EXP-20261115-16-hkjc-trackwork-energy-data.md) — 晨操同能量數據可用性；能量 forward；晨操補抓
- [EXP-20261115-17](EXP-20261115-17-hkjc-trainer-shrinkage.md) — 練馬師收縮分數 —— dev REJECT
- [EXP-20261115-18](EXP-20261115-18-hkjc-draw-curve.md) — HKJC 檔位曲線（逐檔號×組別×場大細）：現行三級漏 1 檔／最外檔／跑馬地內檔；dev PASS、holdout −0.00054 同方向但 REJECT；交 Kelvin
- [EXP-20261115-20](EXP-20261115-20-hkjc-trainer-pattern-labels.md) — 個別練馬師出擊 pattern 標籤：239 格揀 19 格（前後段一致、CI 唔跨零），純顯示唔入分
- [EXP-20261115-19](EXP-20261115-19-hkjc-draw-model.md) — HKJC 正式檔位模型：歷史比率取代三級制最多打和（S=80 頂點 −0.00023）；「現有＋逐檔殘差曲線」dev −0.00081 PASS、holdout／terminal 同方向；交 Kelvin forward
- [EXP-20261116-01](EXP-20261116-01-au-prior-odds-results.md) — AU 上仗賠率（HKJC EXP-20261115-07 嘅 AU 版，Kelvin 批准測）：walk-forward β 上仗 log 賠率 −3.8 分，但 **REJECT ×3**：P Gold −1.02 [−1.96,−0.16]、Good +0.32、冠軍 +0.86；首選更似熱門、頭四覆蓋變窄；只冇往績指示 NDCG CI 全負
- [EXP-20261116-02](EXP-20261116-02-au-outer-refit-results.md) — AU 外層權重 walk-forward refit（HKJC S 版做法，pace_perf 固定）：**REJECT ×2**：R Gold −0.51、Good −0.78、top5 AUC −0.30 CI 全負；AU 冇 2026-08 前乾淨回放，3,736 場 refit 只加噪音（同 EXP-20260928-02 一致）
- [EXP-20261116-01](EXP-20261116-01-hkjc-draw-style-live.md) HKJC 檔位×跑法＋逐檔曲線：2026-12-17 按 60 場 forward 退回（Gold／Good Δ 0、NDCG@5 +0.0061）；負磅殘差修正 REJECT；SIP-C 實為檔位修正
- EXP-20261116-03 HKJC 剷走 SIP-C（打和；訊號由檔位×跑法接手）
- EXP-20261116-04 HKJC 跑法×場地偏差喺 live 上重測 REJECT（β fit 到 0）；跑法多變馬用分佈加權 REJECT，現行平均法唔改
- EXP-20261115-21 HKJC 晨操特徵篩選（現役馬 1,003 匹、1,696 場）：11 個特徵冇穩定剩餘訊號，唔上線
- EXP-20261115-22 HKJC 上仗事件報告診斷：走外疊冇遮擋兩段都 +2–4pp；醫療 −2–4pp；冷門有藉口好過乾淨冷門
- [EXP-20261116-05](EXP-20261116-05-hkjc-weight-residual-ft-and-hiclass.md) — 負磅殘差：段速 FT 負磅換算三個 arm 打和、高班直接修正 H log-loss 跨零，全部 REJECT
- [EXP-20261116-06](EXP-20261116-06-hkjc-incident-history-live.md) — HKJC 上仗事件報告入分（走外疊冇遮擋 +、醫療 −）：補抓 2019–23 後 dev／holdout PASS（Holm 2），上線＋forward 退回監察
- [EXP-20261117-06](EXP-20261117-06-hkjc-kelvin-seven-labels.md) — HKJC Kelvin 七個構思：轉場組件 2026-12-17 按 60 場 forward 退回（Gold +1.67pp、Good Δ 0、NDCG@5 +0.0077）；初落班＋同程上過名、騎師揀馬入分唔過 → 標籤；3 歲頂磅、同馬房正次選冇訊號 → 注意
- [EXP-20261117-09](EXP-20261117-09-hkjc-awt-transitions-trainer.md) — HKJC 泥地轉場四方向入分 dev −0.00015 跨零 REJECT（β 穩定，維持標籤）；練馬師×泥地轉場：蔡約翰冇訊號，容天鵬 +6.2pp 兩段一致 → 練馬師 pattern 標籤
- [EXP-20261117-08](EXP-20261117-08-hkjc-ranking-scenario.md) — HKJC 排名表重做（騎練、檔位、跑法、全部標籤、開跑前賠率）＋情境（利咩跑法／欄；強偏差日 ±10pp ≈ ±8.7 分；即場偏差只持續約兩成 → ×0.2）；全場重點改結構化、寫馬名
- [EXP-20261117-07](EXP-20261117-07-hkjc-refit-ablation-trackwork-battlefield.md) — HKJC J1 逐個拎走（老馬贏後唯一單獨顯著、匆匆再出有害 → 精簡版 forward）；現行權重 refit AUC +0.0031 但 log-loss 跨零 REJECT；晨操×出賽頻率冇訊號；戰場全景 6 季跑法／檔位表
- [EXP-20261117-05](EXP-20261117-05-hkjc-joint-refit.md) — HKJC 13 個未入分訊號一齊 refit：線性 J1 dev −0.00062、holdout −0.00108（AUC +0.0019 顯著）但 holdout Good 下界 −1.28 穿護欄 → REJECT，改 forward shadow；GBM 輸線性
- [EXP-20261117-04](EXP-20261117-04-hkjc-entries-warmup-forward.md) — HKJC 熱身：事後「下仗 ≤7 日」−2.5～−2.8pp（倒果為因會誇大）；開始儲 HKJC 報名表快照、「已報 N 日後」留意標籤；forward shadow 熱身 −1.465、上仗入位＋評分跌返 +1.51（各 150 場）
- [EXP-20261117-03](EXP-20261117-03-hkjc-big-distance-increase-live.md) — HKJC 大幅增程（≥400 米）入分：dev −0.00011、holdout −0.00013（Holm 2 PASS）上線，107／107 忠實；短途轉一哩子集 REJECT；初出馬父系 dev 有梯度 holdout 平 → REJECT
- [EXP-20261117-02](EXP-20261117-02-hkjc-kelvin-six-questions.md) — HKJC 疲勞／匆匆再出冇一致方向（唔扣分）；增程係真（≥400 米 holdout −2.6pp、7 季全負）→ 扣分位標籤未入分；評分跌返贏馬分 2024 起冇訊號（只上仗入位子集 dev +4.3／holdout +1.8 未確認）→ 留意標籤；一星期內再出今仗 −2.5～−2.8pp（研究，要報名表先用得）
- [EXP-20261117-01](EXP-20261117-01-hkjc-split-midfield-style.md) — HKJC 守中拆守好位：dev Δlog-loss +0.00009 REJECT，跑法維持 3 類（run_style.py 唯一標準）
- [EXP-20261116-18](EXP-20261116-18-hkjc-incident-wide-two-back.md) — HKJC 上上仗走外疊冇遮擋（上仗冇）：殘差 dev +2.1／holdout +2.3、7 季全正；W2 入分 dev CI 上界 +0.00001 REJECT → 顯示標籤；近 6 仗擴闊：3–6 仗冇訊號、經常走外疊偏負，唔使睇晒 6 仗
- [EXP-20261116-13](EXP-20261116-13-hkjc-group-race-model.md) — HKJC 分級賽專用模型（評分＋、負磅−、維度 L2）：dev PASS（Holm），holdout −0.00018 [−0.00038,+0.00001] 啱啱跨零 → REJECT；冇開 shadow（每季 31 場）
- [EXP-20261116-12](EXP-20261116-12-hkjc-kelvin-round3-checks.md) — HKJC 班內評分位置（通用效應 holdout −1.4pp／10 分，A1／A3 REJECT）；上仗賠率唔使因事件重調；見習減磅已入 L400 換算、殘差唔一致；直路檔位殘差全跨零唔使改
- [EXP-20261116-11](EXP-20261116-11-hkjc-incident-round3-and-wording.md) — HKJC 事件報告擴闊：騎法被查詢 dev／holdout +3pp 但 R1 REJECT → 顯示標籤；慣性出閘慢唔係負；用字審計（出血、帶出外疊、小傷）加入全部更差；加用字漂移監察
- [EXP-20261116-07](EXP-20261116-07-hkjc-weight-vs-rating-split.md) — 負磅殘差拆解：讓賽係高評分被高估、分級賽先係真負磅效應（−14.7／10 磅）；HR／HG 候選 dev CI 跨零 REJECT
- [EXP-20261116-08](EXP-20261116-08-tennis-family-calibration.md) — Tennis 逐 family 校準：Platt 解決唔到冷門高估；市場錨定校準後 ≈ 市場、value 注幾乎冇晒，照蝕；B／C 都 REJECT，odds ≥3 只可以做安全欄
- [EXP-20261116-09](EXP-20261116-09-nba-sgm-review-and-single-bets.md) — NBA 穩膽 S3 審查：腿命中 68.5% 對模型 70.2%（後段 2 SE 壞運），SGM 報價高過腿價相乘 7.5%；每場一注 milestone 單注六個揀法全部 −4%…−9%；分別喺盤口唔喺單注／SGM（只量度）
- [EXP-20261116-10](EXP-20261116-10-tennis-calibrated-residual-scan.md) — Tennis 校準後殘差掃描：28 格冇一格過 Bonferroni；holdout p×odds>1 −7.2% ≈ 盲買；要贏只剩外部參考價／多莊／時間
- [EXP-20261116-14](EXP-20261116-14-tennis-featured-cap3-shadow.md) — Tennis 精選 shadow arm cap3（賠率 <3.0）：預先登記紙上 forward，250／600 注判，夠數推 Telegram
- [EXP-20261116-15](EXP-20261116-15-tennis-sportsbet-vs-betfair-close.md) — Tennis Sportsbet 獨贏對 Betfair 收市（Pinnacle 2026-02 後冇數）：506 場 holdout −3.9% CI 跨零 INCONCLUSIVE；Sportsbet 抽水 5.8%、冷門 EV −8.4% 係熱門兩倍；9% 嘅邊對收市 +4.6%，要即時 sharp 價先執行到
- [EXP-20261116-16](EXP-20261116-16-tennis-total-games-model.md) — Tennis 搵 NBA 式大細位＋總局數模型：雙邊大細盤冇一邊偏；發球特徵令 RMSE 跌（CI 全負）但對 Sportsbet 條線 AUC 0.492 輸市場 0.544，REJECT
- [EXP-20261116-17](EXP-20261116-17-tennis-fatigue-residual.md) — Tennis 疲勞喺收市價之上：前 3 日局數 NO EVIDENCE（方向仲相反）；前 7 日場數正向過 Holm（「較忙一方」holdout +7.2pp，dev 只 +2.2pp 跨零），似動量唔係疲勞，要用 2025 檔＋Betfair 即時價重新登記先算
- [EXP-20261116-19](EXP-20261116-19-au-mobile-sectionals-results.md) — AU sportsbetform 手機版逐駒 200m 分段（全國、每場一版、PIT 安全、對 RQ 0.991）：318 場 walk-forward，末段 L600 同前段可變基準 E2 REJECT（有害），前段 E／末段減速 D／平均速度 A CI 跨零；單獨全部輸完成時間，同 EXP-20261101-42 一致；唔建議專登累積
- [EXP-20261116-22](EXP-20261116-22-au-sectionals-deep-dive-results.md) — AU 段速深入診斷（Kelvin 唔信 EXP-19）：對嗰場正規化後末段 Lr／扣位置 Lpos 喺現行模型上有殘差資訊（Holm 0.013／0.02），EXP-19「L 有害」係 β 大 10–40 倍；正確權重 ~0.1 SD、318 場 MDE ~4pp 量唔到 → NEEDS MORE TESTING；QLD 5,514 場 Lpos 係唯一贏完成時間嘅段速（log-lik CI 正、AUC +0.008 跨零）；收腳×步速、走地距離冇資訊；pace_figure 換真 L600 REJECT（leaf AUC −0.019）
- [EXP-20261116-20](EXP-20261116-20-au-lpos-forward-protocol.md) — AU 末段扣位置 Lpos forward（Kelvin 批）：β 0.10 固定、只追蹤唔郁排名、2026-11-17 起、夠 2,500 場 v3 fixed_rule 判；每日 04:30 抓手機分段（隔 25 秒、非 200 即停）；登記 `au_forward_tracker`
- [EXP-20261116-21](EXP-20261116-21-au-hkjc-style-ft-results.md) — 借 HKJC FT（前段＋全程對頭三名標準、扣當日場地速度）落 AU：手機殘差有（Holm 0.01，全程最強 c +0.087），但 QLD 疊加喺同場相對完成時間上全部跨零 → 係完成質素唔係段速；唔開第二 forward arm；建議用手機全國完成時間補 `full_time_speed` 來源
- [EXP-20261116-23](EXP-20261116-23-tennis-sharp-forward.md) — Tennis Sportsbet 對 Betfair 即時價紙上前向測試（預先登記）：每 15 分鐘抓 Betfair 網球 MATCH_ODDS，每場喺 21:00 嗰輪做一次決定就凍結，EV>0 落 1u；300／1,000 注推 Telegram
- [EXP-20261118-01](EXP-20261118-01-hkjc-good-form-gear-change.md) — HKJC 近績好（近3仗≥2入位）＋轉配備：整體冇訊號（+1.1／+3.4pp 跨零）；只除配備 dev +9.3 顯著、holdout +5.6 跨零未證實；首次配備贏馬 dev −5.3 唔穩定；唔改分
- [EXP-20261118-02](EXP-20261118-02-hkjc-consistency-overlap.md) — 上名／大敗紀錄分係真訊號（AUC 0.672，控制 raw 後仍正）但同近績 ρ0.84、輸頭馬 ρ0.85；合併／對調明顯差、剷走打和 → 唔改；剷輸頭馬差距 dev PASS、holdout 跨零 REJECT；順手發現現行 main 回放差過 K2／D1（轉場組件往績來源懷疑），另查
- [EXP-20261118-03](EXP-20261118-03-hkjc-replay-profile-history-fix.md) — 轉場 live 對唔返測試：回放冇 horseid → D1／K2 喺回放完全冇郁（已修，讀馬匹頁存檔）；修後 live = K2 測試；live 馬匹頁只得近季（已加 Option=1 全部往績）
- [EXP-20261118-04](EXP-20261118-04-hkjc-form-merge-refit.md) — 近績＋上名／大敗＋輸頭馬合併 refit：F1 dev −0.00048 但 Holm 3 唔過；M1 剷段速輸頭馬 holdout 跨零 → 全部 REJECT，live 唔改
- [EXP-20261118-05](EXP-20261118-05-hkjc-same-distance-rate-and-layoff.md) — 同程上名率 >2/3 殘差 +3.5pp（dev＋holdout）但入分 S1／S2 dev REJECT（Good 護欄）；1/5 冇被高估；長休冇額外訊號
- [EXP-20261119-01](EXP-20261119-01-hkjc-same-distance-venue-and-age.md) — 同程上名全喺另一場地被高估（dev −2.7／holdout −4.6pp）→ V2 β −1.27 上線；馬齡 A2（6 歲後 −0.37／歲）上線；一仗馬收縮 K1／K2 REJECT
- [EXP-20261127-02](EXP-20261127-02-au-s2-port-current-live.md) — S2 移植現行 live：C（S2＋保留速度分＋pace_perf ×1.64）PASS Δ −0.00080；消融：淨權重有害、S2 leaf 邊際 Δ −0.0012 Good +0.82 CI 全正、剷速度分有害 → 揀 C（偏離 tie-break，原因已記）
- [EXP-20261127-01](EXP-20261127-01-au-s2-forward-result.md) — S2 forward（EXP-20261016-03）唯一一次評估：**ship_eligible**，B1 vs B0 Gold +1.27pp [+0.34, +2.16]、頭五 AUC +0.0047 CI 全正（1,812 場未睇過）；凍結 commit 實為 3903102b、評估前要 --restore 176 場次快照；同 10-16 引擎比，移植現行 live 要重量
- [EXP-20261121-60](EXP-20261121-60-nba-depth-chart-starters.md) — NBA depth chart 估正選冇贏「上一場正選」（86.0% 對 85.2%），REJECT。
- [EXP-20261120-60](EXP-20261120-60-nba-featured-v2-shadow-protocol.md) — NBA 精選 v2 紙上 arm：修正模型低估「大」、剔低線、3pp；v1 照舊。
- [EXP-20261120-01](EXP-20261120-01-hkjc-1114-shatin-review-going.md) — 11-14 沙田覆盤：R6 取消令 R7–R11 賽果漏抓（抽取 break，已修）；黏地唔利後追（6 季：前 34.3%／後 12.3%）、黏地往績市場已計入 → 唔開
- [EXP-20261120-02](EXP-20261120-02-hkjc-going-record.md) — HKJC 黏地／濕地往績入分：殘差跨零、適性對比冇訊號、β 逐季調轉；G1 dev Δlog-loss −0.00000 → REJECT（冇開 holdout）
- [EXP-20261120-03](EXP-20261120-03-hkjc-inrace-bias-persistence.md) — HKJC 同日偏差唔延續（沙田 288 日 r −0.003、跑馬地 292 日 r +0.031，CI 跨零）→ dashboard「即場」改標只作參考（純顯示）
- [EXP-20261113-43](EXP-20261113-43-au-front-by-straight-length-results.md) — AU 前置馬加分按直路長度（V1）／逐場地收縮（V2），補齊幾何後 walk-forward：**兩個 REJECT**（V1 Gold −0.21、V2 Gold −0.08）；直路斜率隨數據變弱、逐場地 β 同直路無關 —— 「直路 × 前置」第四次唔過閘
- [EXP-20261120-87](EXP-20261120-87-au-lpos-historical-backfill-protocol.md) — AU Lpos 歷史回填測試預先登記：08-05 → 11-05 手機段速每晚 03:00–09:00 回填（約 8 晚），規格同 forward EXP-20261116-20 一樣；完齊自動判一次並凍結
- [EXP-20261121-30](EXP-20261121-30-au-wet-overlay-by-wetness-results.md) — AU 濕地 overlay 按濕度調幅度（walk-forward）：**REJECT**（Gold −0.19、2/6 塊）；大爛地倍數一直 ≈1（現行幅度已啱），軟地倍數跌到 0.3–0.45；大爛地弱點係往績 leaf 唔轉移，H2 forward 跟緊
- [EXP-20261121-31](EXP-20261121-31-au-sportsbet-over-betfair-top2-protocol.md) — AU 頭兩選 Sportsbet 位賠 ≥1.10 倍 Betfair 早更價係咪訊號：紙上 forward 預先登記（盲測，高價組 1,000 注判一次）；「高過」本身係常態（74%），所以門檻定最高四分一
- [EXP-20261121-32](EXP-20261121-32-au-ranking-metrics-top2.md) — AU 把尺加頭二選有中／頭二上名率／頭三上名率（Kelvin 2026-11-21）：A/A REJECT、噪音誤判 0/80、13 個舊候選冇一個翻案（3 個改判「有害」）；跑緊嘅 6 個 forward 凍結舊尺
- [EXP-20261121-33](EXP-20261121-33-au-same-distance-record-protocol.md) — AU 生涯同程往績入分（首本路程，Kelvin Kembla R7）：D1 同程／D2 同場同程／D3 頭馬計兩次 walk-forward 新尺全部 REJECT（Holm 1.0；D3 頭三上名率 −0.31pp 有害）；路程分改讀生涯同程紀錄同標籤統一（純顯示，零排名影響）
- [EXP-20261121-35](EXP-20261121-35-au-logloss-ruler-validation.md) — AU log-loss 尺（照 HKJC v4，walk-forward 校準）驗證：噪音誤判 0/40、人工真改善 20/20（v3 2–14/30）、13 個舊候選冇翻案（F1／F2 機率明顯好咗但 Good 踩護欄）；AU 做唔到 HKJC 式長回放；Kelvin 決定採用（`au_logloss_ruler.py`）
- [EXP-20261121-39](EXP-20261121-39-au-going-aware-form-protocol.md) — AU 場地感知（Kelvin 唔想兩套公式）：近績按場地相似度加權（λ 0.5／0.25）同軟地／大爛地各自維度倍數 walk-forward，新尺五個 arm 全部 REJECT（相似度加權明顯變差：往績新 > 場地夾）；大爛地係本身難預測，唔係用錯資訊
- [EXP-20261121-34](EXP-20261121-34-au-labels-from-hkjc.md) — AU 新標籤（由 HKJC 搬，Kelvin 2026-11-21）：先量模型名次之上剩餘上名率定語氣；上線短日再出（+3.1）、老馬（−5.4）、休後首／第二仗 0 上名（−6.1／−7.3）、休後好手（模型已高估 −3pp，事實語氣）、頂磅；同馬房／初次跑場地冇訊號唔出；藉口類標籤冇 AU 數據（寬恕認定欄已退役）
- [EXP-20261121-36](EXP-20261121-36-au-lay-scan.md) — AU lay（做莊）探索（Kelvin 2026-11-21）：BSP 全部 lay −0.07% 打和；模型唔睇好嘅熱門 lay 反而蝕（−4%），市場啱；冇 edge，唔開 forward
- [EXP-20261121-37](EXP-20261121-37-au-logloss-rescreen.md) — 新 log-loss 尺重新篩選 9 個 walk-forward arm（預先登記，Holm）：**老馬 8 歲以上 −3.5 分 PASS**（Δ −0.00053、Holm <0.001）、**休後第二仗 0 上名 −1.9 分 PASS**；同程往績單獨過 Holm 後唔過；有選擇偏差，唔上線，要 forward
- [EXP-20261121-38](EXP-20261121-38-au-heavy-overlay.md) — AU 大爛地 overlay（同一批 leaf 今日 Heavy 先調權重，Kelvin 唔想兩套公式）：24 個 walk-forward arm 新尺全部 REJECT（Holm 最細 0.64；加重近績／穩定性有害）；問題係往績點讀唔係權重，下一步試近績按場地相似度加權
- [EXP-20261122-01](EXP-20261122-01-au-stewards-nsw.md) — AU NSW 競賽主任 PDF（WIDE／VET／TROUBLE）：場地代碼砌齊但批量抓觸發防機械人驗證（448 份得 1 份），唔繞過；Kelvin：得 NSW 唔夠，擱置
- [EXP-20261122-02](EXP-20261122-02-au-people-residual.md) — AU 騎練「剩餘表現」（扣坐騎質素，walk-forward，唔用市場）：**練馬師 PASS**（Δ −0.00057、Holm 0.01、Gold +0.27／Good +0.40）；騎師方向正但 CI 跨零 REJECT；未上線，等 forward 決定
- [EXP-20261122-03](EXP-20261122-03-au-people-prize.md) — AU 騎練「每仗平均獎金」（Kelvin 問代替勝率）：取代 REJECT（Gold −0.89）；加落現行／剩餘表現 log-loss 明顯好（平均 Δ −0.0021；**總獎金 Δ −0.0032**，Holm <0.001）但 Good 踩護欄 → 六個 arm 全 REJECT（T3 Gold +0.23 只差 Good 護欄）
- [EXP-20261122-04](EXP-20261122-04-au-people-redesign.md) — AU 騎練分重新設計（Kelvin：總獎金做 base）：**R2 一半勝率一半總獎金 PASS**（Δ −0.00178、Holm <0.001、Gold +0.20／Good +0.60）；全換 REJECT；同 T3 正面對決 R2 Gold 顯著較好、T3 機率較準 → Kelvin 揀 R2 實驗性上線，T3 預設關
- [EXP-20261122-05](EXP-20261122-05-au-performance-rating.md) — AU 自砌表現評分（輸距＋負磅＋22×log 獎金，Kelvin「反映馬匹實力」）：對舊 baseline PR1／PR2／PR3 PASS（PR2 Δ −0.00103、Holm <0.001），取代近績質素分有害；但疊喺 11-22 live（練馬師剩餘表現＋R2）之上全部 REJECT（Gold 跌踩護欄）→ 唔上，下一步係重新設計實力維度
- [EXP-20261122-06](EXP-20261122-06-au-prior-odds-logloss.md) — AU 上仗賠率用新 log-loss 尺重判：三個 arm 冇改善（Δ ≈ 0）、Gold −0.9 → REJECT，同 EXP-20261116-01 一致
- [EXP-20261122-07](EXP-20261122-07-au-ability-redesign.md) — AU 實力重新設計（近績穩定性 leaf 混入表現評分，改 leaf 唔疊 overlay，Kelvin「試下佢」）：四個 arm 疊喺 live 之上全部 REJECT（Gold 全跌 > 1pp）；表現評分路暫停，等 forward
- [EXP-20261122-08](EXP-20261122-08-au-l600-standard-logloss-rejudge.md) — AU L600 標準（EXP-31／33／37 七個 arm）用新 log-loss 尺重判：全部 REJECT（Δ ≈ 0、頭二選有中跌 0.5–1.2pp）→「準咗反而差」係真，唔使同其他改動一齊重新設計
- [EXP-20261122-22](EXP-20261122-22-hkjc-distance-up-definition.md) — 大幅增程重新定義（新領域 ≥200／降門檻 200）dev 三個 REJECT；殘差大部分係場間（長途成場新），入分場內置中捉唔到；維持 D1
- [EXP-20261122-23](EXP-20261122-23-hkjc-distance-up-centred-fit.md) — 大幅增程 β 改場內置中估法：C0／C1／C3 dev 全 REJECT；新領域喺同場比較冇額外訊號，估法唔係原因
- [EXP-20261122-24](EXP-20261122-24-hkjc-replay-ruler-v5-field-size.md) — 回放尺 v5：校準加馬匹數；baseline log-loss dev 0.5070→0.5015；7 個舊判決全部唔變；取代 v4 做新判決器
- [EXP-20261122-25](EXP-20261122-25-hkjc-distance-up-proven-replace.md) — 證明過路程就唔扣大幅增程（取代式，v5）：P1／P2 dev REJECT；證明過嘅馬增程照樣跑差，扣分應得
- [EXP-20261122-26](EXP-20261122-26-hkjc-distance-up-prep-return.md) — 休後縮程熱身再返首本唔扣大幅增程（W1，v5）：dev 顯著變差 REJECT；呢批馬扣咗分仲係高估
- [EXP-20261122-27](EXP-20261122-27-hkjc-distance-up-mechanism-and-layoff.md) — 大幅增程改為打折段速優勢（M1／M2）dev REJECT；同題已試 12 版停手；休後復出（休幾耐／第幾仗）兩窗唔一致，冇訊號
- [EXP-20261122-28](EXP-20261122-28-hkjc-v5-residual-scan.md) — v5 全面殘差掃描：冇一項兩窗都顯著；dev 狀態／段速／近績高嘅馬高估，holdout 淡咗；場地班次馬匹數偏差計 N 後消失
- [EXP-20261122-33](EXP-20261122-33-hkjc-ruler-guard-v51.md) — 回放尺護欄 v5.1：Gold／Good CI 護欄冇靈敏度（剷走狀態維度 Good 仲升；同幅度雜訊捉 14/30）→ 改場內 AUC CI 下界 > −0.0015 ＋ Gold／Good 點估計 > −1pp；唔追溯
- [EXP-20261122-29](EXP-20261122-29-hkjc-l400-standardised-replay.md) — L400 按場地路程標準化（6,047 場引擎重跑）：L1 −0.00010 CI 跨零、L2 剷走 L400 差咗 → REJECT；L400 有 FT 冇嘅資訊
- [EXP-20261123-02](EXP-20261123-02-hkjc-sectional-joint.md) — 段速／場地一齊入（L400 標準化＋泥地相對草地＋泥地前段＋直路往績，喺 J3 之上）：SJ／SJ0 dev REJECT；覆蓋太窄
- [EXP-20261122-31](EXP-20261122-31-hkjc-samedist-vs-own-average.md) — 同程上名率比自己平均低 >0.25 殘差 −4.0／−4.1；R1 dev 過、holdout CI 跨零 REJECT；R2 REJECT；同程上名率高唔罕見（11%）
- [EXP-20261122-32](EXP-20261122-32-hkjc-samedist-class-and-wins.md) — 同程贏過冇額外價值；同程高班上名 +1.4／+1.6 但 K1／K2 REJECT；細訊號功效算術（1.4pp × 9% ≈ 0.00005 vs 尺 ±0.0003）
- [EXP-20261122-34](EXP-20261122-34-hkjc-joint-signals-j3.md) — 聯合訊號 J3（J1 13 項＋同程 4 項）v5.1 holdout −0.00152、AUC +0.0032、Gold +0.64、Good +0.99（舊護欄都過）→ Kelvin 決定暫時唔上（頭二冇改善）
- [EXP-20261123-01](EXP-20261123-01-au-ruler-guard-review.md) — AU log-loss 尺 v2：護欄改場內 AUC 下界 > −0.0015＋Gold／Good 點估計 > −1pp（舊護欄對同幅度雜訊只捉 8/30，AUC 29/30）；校準加 logit(3/N)，baseline 0.5693→0.5533；舊判決唔變（F1 喺舊 dump 會 PASS，唔追溯）
- [EXP-20261123-03](EXP-20261123-03-hkjc-top2-ruler.md) — 頭二尺 v5.2：爭勝馬（兩模型頭四聯集）頭二 PL 損失；舊頭二計法連剷一半騎練都量唔到，新尺捉到剷維度同雜訊；舊 PASS 全部照過；J3 頭二 z −2.6
- [EXP-20261123-04](EXP-20261123-04-hkjc-j3-top2-variants.md) — J3 頭二向四改法（換目標、半力度、保護頭二）dev 頭二入頭三全部 < 0 → REJECT；J3h 保住 11-22 頭二但未過；Kelvin 暫停 J3
- [EXP-20261123-05](EXP-20261123-05-hkjc-rating-drop-switch-return.md) — 評分跌 ≥10＋近仗轉程／配備＋今仗返首本組合：+0.2／−0.9pp 冇訊號（模型已經反映）
- [EXP-20261124-60](EXP-20261124-60-au-betfair-back-current-model.md) — 現行 AU 模型喺 Betfair BSP 落注：Q1 模型對 BSP 冇額外資訊（獨贏／位 CI 全跨零）；第 1 選獨贏／位、頭兩選位 dev −5%～−7%、new −4%～+1.5%（CI 跨零）→ 冇得贏；交易所只係少蝕（Sportsbet −22%）
- [EXP-20261124-50](EXP-20261124-50-au-debut-trainer-rate.md) — AU 初出馬練馬師初出上名率（由 HKJC 搬）：REJECT（全語料 Δ ≈ 0、初出馬之間 AUC 0.646→0.627）；723 個練馬師每人中位 1 匹初出馬，數據太薄；要完整全國初出歷史先值得重試
- [EXP-20261124-41](EXP-20261124-41-au-ruler-null-asymmetry.md) — AU log-loss 尺 null 唔計冇郁場次（Sol 搵到）：v2.1 修正後 14 對判決 0 改變、噪音 10/10 照 REJECT → 唔換預設尺，v2.1 留做研究選項
- [EXP-20261124-40](EXP-20261124-40-au-winningtime-speed-v2.md) — AU WinningTime 速度分（EXP-20260927-02）現行 live 新尺重做：S1 固定 0.5 **PASS**（Δ −0.00028、Holm 0.005、覆蓋 73.8%）但 Gold／Good 點估計輕微負；S2 walk-forward CI 啱啱跨零；live code 重現 PASS；Kelvin 批**實驗性上線**＋1,000 場退回監察（EXP-20261124-42，首選兩項都跌就建議回退）
- [EXP-20261124-31](EXP-20261124-31-miss-autopsy-market-wrong-bucket.md) — 失手體檢加「市場都估唔中」（SP 頭三熱門最多中 1 隻）：舊「模型判錯」47% 係呢種（頭馬平均 $8.2）；AU 近期模型判錯 75%→40%、市場都唔中 34%；冇數據缺口；只做賽後診斷
- [EXP-20261124-30](EXP-20261124-30-au-transfer-and-same-distance-elsewhere.md) — AU 版轉場／同程上名只喺其他場地（由 HKJC 搬）：V2 β +1.10 方向同 HKJC 相反、T1 人造地 103 匹冇功效、T2 方向轉換冇改善 → 三個 REJECT
- [EXP-20261124-32](EXP-20261124-32-au-sectionals-status-and-capture-guard.md) — AU 段速用得未：逐駒手機分段覆蓋 11-24 得 6%（Sportsbet 只留 11 日、11-17 先開始抓），推算 12-08 66%、12-15 76% → 12 月中重做逐駒段速測試；加抓取健康警報（斷咗 11 日永遠補唔返）
- [EXP-20261124-23](EXP-20261124-23-au-place-bets-paper-only.md) — AU 位注策略轉紙上盤（Kelvin 2026-11-24）：2,379 注 ROI −22.3%，每個賠率段／月／metro 實際入位低過隱含 7–10pp；冇用結果揀新門檻；順手修冇 SP 完成馬當退注（2 注，累計 −0.3u）
- [EXP-20261124-21](EXP-20261124-21-au-lpos-backfill-impossible.md) — AU Lpos 歷史回填（EXP-20261120-87）停：Sportsbet AllRacing 只回溯約 11 日，08-05 起每晚第一個請求 HTTP 400、0/3,974；放棄冇判決，Lpos 只靠 forward
- [EXP-20261124-22](EXP-20261124-22-au-rejudge-on-true-live.md) — AU 真 live dump 重判：**R2 PASS 更強**（Δ −0.00211、Gold +0.99 CI 全正）；練馬師剩餘表現 CI 跨零（點估計正，交 forward 判）；-05 PR2／PR3 v2 PASS 但 Gold／Good 負，唔建議上；-07 四個 arm 照 REJECT
- [EXP-20261124-20](EXP-20261124-20-au-fq-sd-floor-live.md) — AU 近績質素分場內 SD 下限 0.3065（F1）上線（Kelvin 2026-11-24）：v2 證據 Δ −0.00171、AUC CI 全正；58% 馬喺細 SD 場受影響；`WC_AU_FQ_SD_FLOOR_LIVE=0` 回退；1,000 場退回監察 forward
- [EXP-20261124-08](EXP-20261124-08-hkjc-distance-home-exempt.md) — 大幅增程返首本（±100 米上過名或者近仗跑過）唔扣：兩窗打和、頭二 +2／+1 → 上線（正確性修正）
- [EXP-20261124-04](EXP-20261124-04-hkjc-straight-figure-experimental-live.md) — 直路表現數字實驗性上線（Kelvin 決定；六季直路 206 場 Gold +1.94、Good +2.91、頭二 +5 但 CI 跨零，v5.2 REJECT）；forward 退回監察 1,000 場；Sol 覆核
- [EXP-20261123-13](EXP-20261123-13-hkjc-debut-trainer-on-figure-base.md) — 初出馬練馬師初出上名率入分（β 1.88，表現數字 base）：v5.2 dev −0.00020、holdout −0.00026、六季初出馬場 −0.00066／AUC +0.0021 全 PASS；11-22 唔差 → 上線＋forward 退回監察
- [EXP-20261123-10](EXP-20261123-10-hkjc-performance-figure-replaces-sectional.md) — 表現數字（扣賽事效應＋按今仗負磅換算）取代段速維度：回放 v5.2 dev −0.00117、holdout −0.00151、頭二入頭三 +19／+3；11-22 頭二 14→16 → 上線＋forward 退回監察；只加負磅換算（WD）冇效
- [EXP-20261123-06](EXP-20261123-06-au-v2-rescreen-old-candidates.md) — AU 舊候選用 v2 尺重跑：81 個舊 arm 篩出 F1（近績 SD 下限）同 SPG；喺現行 live 重建 F1 PASS（Δ −0.00171、AUC CI 全正、Gold／Good／頭二選正），SPG PASS 但細到唔建議；dump 工具補 field_trainers（之前 baseline 冇練馬師剩餘表現）；上唔上線待 Kelvin
- [EXP-20261124-70](EXP-20261124-70-nba-ms-vig-recalibration-results.md) — NBA p_final 事後校準：holdout −0.0035（12/12 日改善；中段低估 5–6pp＝精選永遠揀細、頂段穩膽高估 3.4pp），但假設來源同 holdout 重疊、二次項乾淨子集唔顯著 → NEEDS MORE TESTING，等 S2 判咗先開 forward
- [EXP-20261124-61](EXP-20261124-61-nba-weekly-recalibration-forward-protocol.md) — NBA 每週重校準層 forward（11-25 起，14 日＋10,000 腿判）；設計量度發現純市場去水曲線＝R2，即 p_final 喺市場之上冇加到資訊，RW − MKT 做次要對照
- [EXP-20261124-71](EXP-20261124-71-nba-featured-clv.md) — NBA 精選收市價 CLV：同線 +0.88pp [−0.61,+2.09]，扣 under 自然漂移 +0.28 後跨零；線郁嗰批 2 順 8 逆 → 冇真 edge 證據（67 注，旁證）
- [EXP-20261125-10](EXP-20261125-10-tennis-disagreement-shadow.md) — Tennis 精選 shadow arm `max_disagree20`：唔揀模型同市場差距（edge）>20pp，改揀同場下一注；11-25 起前向，250／600 注用 forward_verdict 判；預期少蝕唔係製造 edge（預先登記）
- [EXP-20261126-01](EXP-20261126-01-h2-jockey-trainer-forward.md) — AU H2 騎師＋練馬師分加重 forward shadow（通用假設引擎第一個 arm；11-27 起，60 日＋2,000 場判，m3 追市場軌；預先登記）
- [EXP-20261126-02](EXP-20261126-02-h3-spell-backup-forward.md) — AU H3 休後狀態曲線（休 ≥90 日 −1.72、隔 ≤14 日 +1.15 分）forward shadow（11-27 起，60 日＋2,000 場判；預先登記）
- [EXP-20261126-21](EXP-20261126-21-hkjc-upswing-and-backed-fail.md) — HKJC 天下寵兒：熱門而輸／回落馬冇被高估；上升馬 U1 dev Δll +0.00000 REJECT（功效 33%，披露）；狀態標籤改印 6 仗＋回落／回升（純顯示）
- [EXP-20261126-22](EXP-20261126-22-hkjc-three-followups.md) — HKJC 三項跟進：退出馬唔再當模型揀咗（計分修正）、intraday 取消場跳過；快照時間冇缺口；穩定性／評分頂尖被高估（兩窗）但 T1 dev、T2 holdout REJECT
- [EXP-20261126-23](EXP-20261126-23-hkjc-pace-pressure-and-rail-draw.md) — HKJC 各賽道欄位檔位：模型已分欄位、冇殘差（C+3 1650 米近 3 季中檔 29% vs 內 27% 屬噪音）；同場放頭馬多寡：獨放 +／多放頭 − 兩窗單調，但 P1／P2／P3 dev 全 REJECT
- [EXP-20261126-70](EXP-20261126-70-tennis-data-source-audit.md) — 網球數據源審計：TML 歷史 10-28 起因一個 ID 衝突每日成檔中止（已修，擱置衝突行，Challenger 補到 11-16、ATP 11-22）；UTR／Challenger／雙打被 tennis-data 城市名配成巡迴賽約 413 場（已修＋清理）；ITF 發球數據冇來源
- [EXP-20261127-02](EXP-20261127-02-nba-official-injury-recheck.md) — NBA 官方傷停報告重新量度（原誤用 -01，同 AU S2 撞號，2026-11-27 改）（大細盤精選時代）：精選凍結嗰刻官方 0 個 ESPN 漏咗嘅開盤球員、受影響精選 0 → 唔達標、確認停用；旁證 ESPN DTD 可能標得太緊（只係假設）
- [EXP-20261127-70](EXP-20261127-70-tennis-deep-data-check.md) — 網球數據深入檢查：TE 往績一直有入庫但掛喺「姓 + 縮寫」player，從冇連到 Sportsbet 全名 player（plan_merges 只合併完全同名）；連結後 ITF 46%→~84%、UTR 23%→~80%，價值未知要凍結 DB 重定價先知；composite 排名 10-30 停；分析時間 11-21 起 ×3
- [EXP-20261127-40](EXP-20261127-40-nba-s2-forward-verdict.md) — NBA S2 forward 判決 PASS（Δ −0.0018 CI 唔跨零），但新上場時間冇貢獻（MS2≈MSR），改善嚟自重擬合；精選會大換血；交 Kelvin 揀 MS2／MSR／定期重擬合。
- [EXP-20261127-41](EXP-20261127-41-nba-ms2-golive-profit-forward-protocol.md) — NBA MS2 上線協議＋盈利 forward（live MS2 vs shadow 舊 MS，ROI 差，28 日／600 注）。
- [EXP-20261127-71](EXP-20261127-71-tennis-te-identity-link-results.md) — 網球 TE 縮寫名連結：受影響 2,340 場 log-loss −0.0249 [−0.0302,−0.0199] KEEP 候選；ITF −0.022、UTR −0.079、Challenger 0；剔重播日期洩漏（TE 記早一日）後仍 −0.022；模型仍輸市場；開關 TENNIS_ABBREV_LINK 預設關等 Kelvin
- [EXP-20261127-80](EXP-20261127-80-hkjc-scenario-magnitude-by-surface.md) — HKJC 情境幅度分草地／全天候量：全天候樣本細（CI ±8pp+），預先登記得守中過（反向）；Kelvin 揀全天候利放頭 ±6pp（量到 +10pp，未過 holdout）。另揭 2024–25 季賽果 `course` 全空（168 場全天候當草地）。
- [EXP-20261127-42](EXP-20261127-42-nba-sgm-ms2-selection-replay.md) — NBA SGM 揀腳用 MS2 回測：換 edge 冇用；揀聯合機率最高中得多但組合平啲，要真報價 shadow 先判。
- [EXP-20261129-10](EXP-20261129-10-nba-sgm-c-golive-forward-protocol.md) — NBA SGM 改用 C 上線協議＋真報價 forward（C vs B2 shadow，60 日／150 注）。
- [EXP-20261201-10](EXP-20261201-10-tennis-betfair-clv.md) — 停 Sportsbet 對 Betfair 紙上測試；Betfair 價做精選診斷基準（betfair_clv，只診斷）。
- [EXP-20261201-02](EXP-20261201-02-nba-assists-residual-forward.md) — NBA 助攻大細腿殘差 forward：3,000 腿及 30 日後一次判決。
- [EXP-20261201-03](EXP-20261201-03-nba-threes-residual-forward.md) — NBA 三分大細腿殘差 forward：3,000 腿及 30 日後一次判決。
- [EXP-20261130-01](EXP-20261130-01-tennis-featured-data-completeness-gate.md) — 網球精選加數據完整度門檻（兩人發球 profile 都可用先上，12-01 live）；冇門檻舊規則由 shadow `no_data_gate` 追蹤。
- [EXP-20261201-05](EXP-20261201-05-au-correction-arms-forward.md) — AU 四個自學假設修正 arm（同場未上過名／休後第三仗／隔 36–89 日／大幅縮程；EXP-20261201-05…08）預先登記 forward：欄位由原始快照欄位推導（同標籤同函數）、frozen w、發現窗外歷史檢查（只有縮程仍顯著）；紙上 shadow。
- [EXP-20261201-20](EXP-20261201-20-hkjc-jockey-history-combo.md) — HKJC 人馬歷史 fallback（hk_history 逐仗）＋騎練組合 10–39 仗收縮：**REJECT** —— C1 dev v5.2 PASS 但 holdout 確認唔到；C2 冇訊號；原 EXP-20261130-01 改號。
- [EXP-20261201-22](EXP-20261201-22-nba-ms2-publish-gate.md) — NBA MS2 精選重播 gate：作廢（MS2 11-27 已上線，baseline 混咗）；乾淨比較見 -23。
- [EXP-20261201-23](EXP-20261201-23-nba-ms2-improvement-walkforward.md) — NBA MS2 改善 walk-forward（11-28…12-01 新數據）：凍結 MS2 對舊 MS 再確認（−0.0020，Holm 過）；四個改良版都唔過 → 維持現行。
- [EXP-20261202-01](EXP-20261202-01-nba-sgm-c-return-forward.md) — NBA SGM 穩膽（C 公式）復出 forward：11-30 起，≥30 日＋≥100 注判一次絕對 ROI CI。
- [EXP-20261202-02](EXP-20261202-02-nba-miss-hypotheses-backtest.md) — NBA 精選失手三假設 ledger 回測（分鐘突變／模型市場分歧／前場主力缺陣籃板）：進行中。
- [EXP-20261202-03](EXP-20261202-03-nba-featured-disagree-shadow-protocol.md) — NBA 精選剔走模型市場分歧 ≥15pp 紙上 shadow＋避開分鐘突變／前場主力缺陣籃板（12-03 起；各自被剔注 150 注判 ROI CI，Holm）：進行中。
- [EXP-20261202-04](EXP-20261202-04-nba-ms2-disagreement-blend.md) — MS2 分歧保險掣（|S2−市場|≥15pp 另一個 S2 權重）walk-forward：進行中。
- [EXP-20261202-05](EXP-20261202-05-nba-minutes-role-change.md) — NBA 上場時間模型 M2：持續傷缺釋放分鐘＋接手正選＋減弱回歸：進行中。
- [EXP-20261202-06](EXP-20261202-06-nba-minutes-m2-shadow-forward.md) — M2 上場時間 P1 shadow forward（p_s3；持續傷缺 400 場次＋21 日判）：進行中。
- [EXP-20261203-02](EXP-20261203-02-hkjc-performance-figure-official-distance.md) HKJC 表現數字改用官方路程（Astra #4；預先登記，待 dev 判決）
- [EXP-20261203-41](EXP-20261203-41-nba-ladbrokes-cross-book-forward.md) — NBA Ladbrokes 對 Sportsbet：Ladbrokes SGM 紙上追蹤（LS）＋揀較高價（BP）、價差訊號（GAP）、模型喺 Ladbrokes／Sportsbet 有冇 edge（LBE／SBE，12-04 加 SBE）預先登記 forward（12-04 起）：進行中。
- [EXP-20261203-01](EXP-20261203-01-nba-absence-return-scenario-study.md) — NBA 主力傷退／復出情境矩陣歷史量化（M3 第 1–2 步）：進行中。
- [EXP-20261208-03](EXP-20261208-03-tennis-tml-wta-serve.md) — TML WTA 發球資料 flag 長窗量度；REJECT（log-loss +0.00056 CI 跨零、同市場差距擴大；code 留分支）。
- [EXP-20261209-01](EXP-20261209-01-hkjc-guest-jockey-history.md) — HKJC 低紀錄（客串）騎師用全部香港舊績（單臂 flag）：預先登記（12-09），未回放。
- [EXP-20261210-02](EXP-20261210-02-au-distance-unproven-residual.md) — AU 今仗距離 ±100m 冇近績（增程／縮程）描述性剩餘：增程 −1.18pp CI 跨零；縮程 −3.35pp 同現有 trip_cut arm 重疊 → 唔開新 arm。
- [EXP-20261210-03](EXP-20261210-03-au-first-gear-prerace.md) — AU 首次戴配備賽前快照剩餘 −1.94pp，絕對幅度未達 2pp，無跑功效或登記 forward；現存 Racecard −2.56pp，差額不能當洩漏因果估計。
- [EXP-20261210-04](EXP-20261210-04-hkjc-foreign-inventory.md) — HKJC 外隊馬現況及 dev 描述；未完成海外表分組、收市價對照及最終排位欄位核對。
- [EXP-20261212-01](EXP-20261212-01-hkjc-foreign-per-dimension.md) — HKJC 外隊馬用海外往績逐維度入分、唔當初出馬（Kelvin 12-12 拍板，§7 實驗性上線＋forward；修走外地練馬師初出加分假象）
- [EXP-20261211-02](EXP-20261211-02-hkjc-formline-dedupe.md) — HKJC 賽績線對手去重＋截日（B7）：4 年回放全部 CI 跨零（Gold −0.20pp、Δll +0.00006、市場差距 +0.00056 不顯著），唔聲稱改善，以洩漏／重複計正確性修正發佈。
- [EXP-20261211-01](EXP-20261211-01-hkjc-margins-prb.md) — HKJC 馬位抽取正確性修正（PR-B）：4 年回放中性（Δll +0.00000、Gold +0.00、市場尺 FAIL），唔聲稱改善，以正確性修正發佈。
- [EXP-20261211-04](EXP-20261211-04-hkjc-foreign-score-live.md) — HKJC 外隊馬評估分入正式排名（Kelvin 拍板，未證實改善）；修 PDF 級別漏行 48 行；forward 40 匹次監察。
- [EXP-20261211-03](EXP-20261211-03-au-pi-trend-direction.md) — AU PI 趨勢方向（最新−第三新）：801 匹／430 場分數變，AUC +0.0000、Gold −0.02pp、Good −0.05pp → REJECT 改善；標籤方向錯，以 §7 正確性修正上線，排名影響≈0。
- EXP-20261212-05 HKJC J1 鎖頭二 dev 回放 walk-forward：capture@5 +0.10pp［−0.21,+0.42］INCONCLUSIVE → 唔開開關（Kelvin 12-12）
- [EXP-20261214-01](EXP-20261214-01-hkjc-exact-distance-interactions-prereg.md) — 四大模型：HKJC 7 項交互盤點；騎師×精確途程冇訊號、檔位×精確途程 INCONCLUSIVE（Δll −0.00007 CI 跨零）；AU 場地×檔段／×途程／×跑法冇訊號 → 唔上線，瓶頸係新資料
- [EXP-20261214-02](EXP-20261214-02-hkjc-last200-deceleration.md) — HKJC 上仗最後 200 米減速（L200）：二元／連續兩臂 v5.2 REJECT（CI 上界 +0.00001／+0.00004、null 100%）；dev 三分二冇資料，建議 live shadow
- [EXP-20261214-03](EXP-20261214-03-au-trial-current-prep.md) — AU 試閘只計今輪備戰（問題板 P1）：Δll +0.00043［+0.00024,+0.00063］、AUC −0.0013 → REJECT；舊備戰試閘有預測價值，問題板改標 design

- [EXP-20261214-04 HKJC 外隊馬香港標準試上線及 forward 監察](EXP-20261214-04-hkjc-foreign-hk-standard.md)
- [EXP-20261215-01](EXP-20261215-01-nba-stat-sweep-v3.md) — NBA 全統計掃描 v3：強 GLM 基準＋增量＋對位；B 層 2,780／A 層 1,328 測試全部 q≥0.05 → REJECT；強基準仍差過現有 S
- [EXP-20261216-01](EXP-20261216-01-au-days-since-score-v1-exploratory.md) — AU 上次出賽相隔日數 score_v1 試判 p=0.0035（探索性、同一 dev 揀出）；機制同 forward EXP-20261201-07／H3 重疊 → 唔開新 arm，只記旁證
- [EXP-20261216-02](EXP-20261216-02-hkjc-rail-draw-v2.md) — HKJC 欄位×檔位×跑法×當季偏差×場地 dev 探索：6 個 arm 冇一個改善；逐檔 vs 三級變差（+0.00086）→ 檔位分唔係太粗
- [EXP-20261216-11](EXP-20261216-11-hkjc-samedist-foreign-starts.md) — HKJC 同程及外隊港績修正：兩臂 dev 預先登記，待回放。
- [EXP-20261216-13](EXP-20261216-13-hkjc-benter-clogit-weights-protocol.md) — HKJC Benter offset 維度及 leaf 權重：**REJECT（Opus 12-16）**，v5.2 Δll −0.00014 [−0.00028,+0.00001]、市場尺 FAIL；擬合權重≈現行 → 權重唔係瓶頸；17 leaf 臂因共線延後。
- [EXP-20261216-13](EXP-20261216-13-hkjc-benter-clogit-weights-protocol.md) — HKJC Benter offset 維度及 leaf 權重：dev 預先登記，待研究。
- [EXP-20261216-14](EXP-20261216-14-au-benter-stage2-shadow-protocol.md) — AU Benter 雙截點 shadow 協議；60 個合資格賽日先判。

- [EXP-20261216-19](EXP-20261216-19-au-benter-place-shadow.md) — AU Benter 入位雙截點 shadow；各臂 60 個合資格賽日判一次。

- [EXP-20261216-17 HKJC Benter Stage 2 shadow 協議](EXP-20261216-17-hkjc-benter-stage2-shadow-protocol.md)

- [EXP-20261217-01：HKJC Benter 入位 shadow](EXP-20261217-01-hkjc-benter-place-shadow.md)
- [EXP-20261217-02 AU Benter 合併勝率做排名](EXP-20261217-02-au-benter-combined-ranking.md) — dev＋holdout PASS（追市場軌）；同純市場冇分別；Kelvin 決定唔上線（模型權重近零）。
- [EXP-20261217-03 贏市場 dev 診斷 AU＋HKJC](EXP-20261217-03-beat-market-dev-diagnostics.md) — 殘差／分段 FAIL；AU 步速分其實係檔位分（非 bug）；HKJC log f 係數弱正留做假設。

- [EXP-20261218-01](EXP-20261218-01-au-pace-figure-market-residual.md) — AU 真步速對市場殘差：原值及場內百分位 dev 均未達預登記門檻，FAIL（CI 跨零）。
- [EXP-20261218-02 HKJC 負磅市場殘差（dev）](EXP-20261218-02-hkjc-weight-market-residual.md) — a／b FAIL，見習減磅無資料；影響量度為近似。
- [EXP-20261218-04 HKJC 評分管理市場殘差](EXP-20261218-04-hkjc-rating-management-market-residual.md) — **dev FAIL**：九臂未過市場殘差門檻；c 缺實際評分帶未測，不開 holdout，label 只顯示、未入分。

- [EXP-20261218-05 HKJC 頂位撞牆及練馬師排名研究](EXP-20261218-05-hkjc-wall-rank.md) — 12-09 快取事後篩選，三臂排名必要條件未達；非正式 KEEP 證據。
- [EXP-20261218-06 HKJC 頂位撞牆／練馬師減分賽前價 forward](EXP-20261218-06-hkjc-wall-trainerdrop-preprice-forward.md) — 不開：60 賽日功效 f 0%、j 0.5%（合約 §6 <50% 唔開）。
- [EXP-20261218-03](EXP-20261218-03-hkjc-sub200-pace-market-residual.md) — HKJC 上仗 sub200／近三仗／上仗步速交互對市場殘差：三臂 dev FAIL；覆蓋約 42%，c 相對市場變差。

- [EXP-20261218-10 NBA 分鐘風險 MVP](EXP-20261218-10-nba-minutes-risk.md) — dev 預登記及資料可用性檢查。
| [EXP-20261220-229](EXP-20261220-229.md) | 2026-12-20 | NBA | 同一場大細用兩代封存訊號 | 固定完整開發窗同三項比較 |
| [EXP-20261220-228](EXP-20261220-228.md) | 2026-12-20 | NBA | 精選明細分開大細同模型預期 | 封存 136 條細盤同 5 條大盤 |
| [EXP-20261220-227](EXP-20261220-227.md) | 2026-12-20 | NBA | 揀細估值來自邊度 | 舊版精選 106 條只有 7 條移除截距後仍高過市場 |
| [EXP-20261220-226](EXP-20261220-226.md) | 2026-12-20 | NBA | 揀細集中嘅來源 | 拆開報價同模型校準 |
| [EXP-20261220-225](EXP-20261220-225.md) | 2026-12-20 | NBA | 大細盤全場同精選信心 | 120 場 2356 條可核對 |
| [EXP-20261220-224](EXP-20261220-224.md) | 2026-12-20 | NBA | 全開發期大細信心與大細盤做穩膽 | 先定三組對照 |
| [EXP-20261220-223](EXP-20261220-223.md) | 2026-12-20 | NBA | 精選追蹤按資料期讀取 | 合成 57 日兩次合計 114 降至 36 |
| [EXP-20261220-222](EXP-20261220-222.md) | 2026-12-20 | 港馬 | 同場落班馬組合實際派彩 | 587 場三池平均仍負 |
| [EXP-20261220-221](EXP-20261220-221.md) | 2026-12-20 | NBA | 賽後分項核對同大細精選讀取 | 先定相同結果要求 |
| [EXP-20261220-220](EXP-20261220-220.md) | 2026-12-20 | 港馬 | 落班組合按每場相同本金模擬 | 固定搭檔同雙膽互換 |
| [EXP-20261220-219](EXP-20261220-219.md) | 2026-12-20 | 港馬 | 775 對同場落班組合 | 頭二差較多但尚未有穩定優勢 |
| [EXP-20261220-218](EXP-20261220-218.md) | 2026-12-20 | 港馬 | 連續減分再落班入位同連贏 | 配對追查 |
| [EXP-20261220-217](EXP-20261220-217.md) | 2026-12-20 | 港馬 | 連減兩次同場配對 | 775 對三季同方向但仍不確定 |
| [EXP-20261220-216](EXP-20261220-216.md) | 2026-12-20 | 港馬 | 兩度減分再落班對同場近似機率馬 | 固定分組同配對 |
| [EXP-20261220-215](EXP-20261220-215.md) | 2026-12-20 | 港馬 | 相對負磅只可賽後描述 | 排位表用實磅重建 |
| [EXP-20261220-214](EXP-20261220-214.md) | 2026-12-20 | 港馬 | 落班同相對負磅變化 | 先定同場對照及時間限制 |
| [EXP-20261220-213](EXP-20261220-213.md) | 2026-12-20 | 港馬 | 直路鄰駒缺往績原因 | 27 場未見舊仗及 13 場僅一仗 |
| [EXP-20261220-212](EXP-20261220-212.md) | 2026-12-20 | 港馬 | 拆開直路鄰駒資料不足 | 描述方法 |
| [EXP-20261220-211](EXP-20261220-211.md) | 2026-12-20 | 港馬 | 鄰駒放頭不足以解釋直路失準 | 首選命中 8/32 對 11/39 |
| [EXP-20261220-210](EXP-20261220-210.md) | 2026-12-20 | 港馬 | 直路賽相鄰檔早段壓力 | 預先界定描述方法 |
| [EXP-20261220-209](EXP-20261220-209.md) | 2026-12-20 | NBA | 細盤信心高估及揀選偏差 | 58 場描述結果 |
| [EXP-20261220-208](EXP-20261220-208.md) | 2026-12-20 | NBA | 模型估細同篩選集中 | 全盤同場對照方法 |
| [EXP-20261220-207](EXP-20261220-207.md) | 2026-12-20 | NBA | 由雙邊盤去到精選嘅偏差 | 先定分母 |
| [EXP-20261220-206](EXP-20261220-206.md) | 2026-12-20 | NBA | 晚間大細與穩膽同場比較 | 45 場有效配對 |
| [EXP-20261220-205](EXP-20261220-205.md) | 2026-12-20 | NBA | 球員大細單注同混合穩膽 | 同場紙上盤描述方法 |
| [EXP-20261220-204](EXP-20261220-204.md) | 2026-12-20 | 澳馬 | 末段異常資料窄範圍修正重播 | 只在隔離副本驗證 |
| [EXP-20261220-203](EXP-20261220-203.md) | 2026-12-20 | 港馬 | 即場勝率預覽時間拆解 | 讀取歷史資料佔大部分時間 |
| [EXP-20261220-202](EXP-20261220-202.md) | 2026-12-20 | 澳馬 | 異常末段曾入分與完整七日資料範圍 | 只讀事故診斷 |
| [EXP-20261220-201](EXP-20261220-201.md) | 2026-12-20 | 澳馬 | 末段資料佔位值進入評分嘅檢查方法 | 資料事故 |
| [EXP-20261220-200](EXP-20261220-200.md) | 2026-12-20 | 港馬 | 分差第一匹較常入位但回報未見優勢 | 開發探索 |
| [EXP-20261220-199](EXP-20261220-199.md) | 2026-12-20 | 港馬 | 每日最大分差單場同兩關 | 比較前記錄 |
| [EXP-20261220-198](EXP-20261220-198.md) | 2026-12-20 | 港馬 | 臨場報價邊界同預覽容錯 | 254 項針對測試 |
| [EXP-20261220-197](EXP-20261220-197.md) | 2026-12-20 | 港馬 | 速報分母同正式名次 | 第四場核對 |
| [EXP-20261220-196](EXP-20261220-196.md) | 2026-12-20 | 澳馬 | 分段頁及評分時間核對 | 110 場有 19 場未用頁 |
| [EXP-20261220-195](EXP-20261220-195.md) | 2026-12-20 | 港馬 | 六匹加退出位置核實 | 342 日重播一致 |
| [EXP-20261220-194](EXP-20261220-194.md) | 2026-12-20 | 自學 | 共同因素影響誤報 | 九組合成結果 |
| [EXP-20261220-193](EXP-20261220-193.md) | 2026-12-20 | 自學 | 同日相關及少中高回報誤報 | 純合成預先設計 |
| [EXP-20261220-192](EXP-20261220-192.md) | 2026-12-20 | 港馬 | 三關按評分名單核對 | 351 日敏感度 |
| [EXP-20261220-191](EXP-20261220-191.md) | 2026-12-20 | 港馬 | 三關按評分名單選日 | 事前規格 |
| [EXP-20261220-190](EXP-20261220-190.md) | 2026-12-20 | 港馬 | 預覽更新核對 | 隔離測試 |
| [EXP-20261220-189](EXP-20261220-189.md) | 2026-12-20 | 港馬 | 空白名次逐匹核對 | 73 項有原始狀態 |
| [EXP-20261220-188](EXP-20261220-188.md) | 2026-12-20 | 港馬 | 三關未齊派彩日核對 | 290 日結果 |
| [EXP-20261220-187](EXP-20261220-187.md) | 2026-12-20 | 港馬 | 三關缺失賽果敏感度 | 事前規格 |
| [EXP-20261220-186](EXP-20261220-186.md) | 2026-12-20 | 港馬 | 臨場收價同賽前封價分開核實 | 修正候選 |
| [EXP-20261220-185](EXP-20261220-185.md) | 2026-12-20 | 組合機率 | 隱藏場況壓測 | 合成結果 |
| [EXP-20261220-184](EXP-20261220-184.md) | 2026-12-20 | 組合機率 | 邊際機率固定下嘅連贏誤差 | 合成設計 |
| [EXP-20261220-183](EXP-20261220-183.md) | 2026-12-20 | 澳馬 | 起步至餘程估算可用性 | 輸入診斷 |
| [EXP-20261220-182](EXP-20261220-182.md) | 2026-12-20 | 港馬 | 即場價同預覽診斷 | 核實首場 |
| [EXP-20261220-181](EXP-20261220-181.md) | 2026-12-20 | 澳馬 | 分段賽前實際覆蓋 | 資料核對 |
| [EXP-20261220-180](EXP-20261220-180.md) | 2026-12-20 | 網球 | 來源回傳格式及空白錯誤 | 修正候選 |
| [EXP-20261220-179](EXP-20261220-179.md) | 2026-12-20 | NBA | 精選賽後健康 | 修正候選 |
| [EXP-20261220-178](EXP-20261220-178.md) | 2026-12-20 | 港馬 | 過關同時點核對 | 只證明來源覆蓋 |
| [EXP-20261220-177](EXP-20261220-177.md) | 2026-12-20 | 港馬 | 三場獨立相乘及同日命中 | 探索性結果 |
| [EXP-20261220-176](EXP-20261220-176.md) | 2026-12-20 | 港馬 | 三場誤差同跨日依賴 | 預先說明 |
| [EXP-20261220-175](EXP-20261220-175.md) | 2026-12-20 | 自學 | 跨日相關同誤報 | 純模擬結論 |
| [EXP-20261220-174](EXP-20261220-174.md) | 2026-12-20 | 自學 | 純合成日與日相關性壓測 | 事前設計 |
| [EXP-20261220-173](EXP-20261220-173.md) | 2026-12-20 | 港馬 | 三場過關避高信心同位置派彩覆核 | 探索性結果 |
| [EXP-20261220-172](EXP-20261220-172.md) | 2026-12-20 | 港馬 | 固定三場對極高模型信心敏感度 | 探索性預先說明 |
| [EXP-20261220-171](EXP-20261220-171.md) | 2026-12-20 | 賽馬 | 已封存開跑時間對照同舊版預覽 | 只讀診斷 |
| [EXP-20261220-170](EXP-20261220-170.md) | 2026-12-20 | 澳馬 | 完整發佈回執及取消保護 | 候選驗證 |
| [EXP-20261220-169](EXP-20261220-169.md) | 2026-12-20 | 港馬 | 同一時點前鎖定場地代碼對照 | 只驗可用性 |
| [EXP-20261220-168](EXP-20261220-168.md) | 2026-12-20 | 澳洲 | 七場改時同公開版本核對 | 資料已核 |
| [EXP-20261220-167](EXP-20261220-167.md) | 2026-12-20 | NBA | 核對賽前資料歸屬同單一路線 | 候選診斷 |
| [EXP-20261220-166](EXP-20261220-166.md) | 2026-12-20 | 數據健康 | 同日重跑及可比分母 | 候選診斷 |
| [EXP-20261220-165](EXP-20261220-165.md) | 2026-12-20 | 澳馬 | 重播新舊公開版本及收價錯誤 | 候選診斷 |
| [EXP-20261220-164](EXP-20261220-164.md) | 2026-12-20 | NBA | 賽後追蹤與來源證明一併測試 | 候選驗證 |
| [EXP-20261220-163](EXP-20261220-163.md) | 2026-12-20 | 澳馬 | 局部更新嘅舊版本核對 | 候選診斷 |
| [EXP-20261220-162](EXP-20261220-162.md) | 2026-12-20 | 澳馬 | 午更重讀範圍缺口 | 候選修正 |
| [EXP-20261220-161](EXP-20261220-161.md) | 2026-12-20 | 澳馬 | 午間無價時段同官方空白 | 診斷 |
| [EXP-20261220-160](EXP-20261220-160.md) | 2026-12-20 | 系統 | 資料衝突同退出對照程序 | 候選修正 |
| [EXP-20261220-159](EXP-20261220-159.md) | 2026-12-20 | 共用 | 研究提案每日健康同賽卡證據 | 候選修正 |
| [EXP-20261220-158](EXP-20261220-158.md) | 2026-12-20 | 澳馬 | 區分全場封存同逐場補齊後嘅分段覆蓋 | 候選修正 |
| [EXP-20261220-157](EXP-20261220-157.md) | 2026-12-20 | 港馬 | 賽前檢查唔使白等主鎖嘅條件 | 候選修正 |
| [EXP-20261220-156](EXP-20261220-156.md) | 2026-12-20 | 港馬 | 賽前退出馬對照超時同分段計時 | 候選修正 |
| [EXP-20261220-155](EXP-20261220-155.md) | 2026-12-20 | 澳馬 | 未開場次重試減少重複寫入 | 候選修正 |
| [EXP-20261220-154](EXP-20261220-154.md) | 2026-12-20 | 港馬 | 同日賽事識別同馬匹編號一致性 | 核對加強 |
| [EXP-20261220-153](EXP-20261220-153.md) | 2026-12-20 | 澳馬 | 更新期間退出核對同派送驗證 | 候選修正 |
| [EXP-20261220-152](EXP-20261220-152.md) | 2026-12-20 | 澳馬 | 晨更重算同發佈之間新退出 | 核對完成待午更 |
| [EXP-20261220-151](EXP-20261220-151.md) | 2026-12-20 | 港馬 | 同注額過關組合及有盈利賽日 | 探索性設計 |
| [EXP-20261220-150](EXP-20261220-150.md) | 2026-12-20 | 澳馬 | 組合未封存同開市時間 | 營運診斷 |
| [EXP-20261220-149](EXP-20261220-149.md) | 2026-12-20 | 港馬 | 過關防重複及價格門檻登記 | 286 日一致 |
| [EXP-20261220-148](EXP-20261220-148.md) | 2026-12-20 | 港馬 | 賽前排位表同報價實測 | 時間證據不足 |
| [EXP-20261220-147](EXP-20261220-147.md) | 2026-12-20 | 港馬 | 賽前獨贏位置身份核對 | 只讀診斷 |
| [EXP-20261220-146](EXP-20261220-146.md) | 2026-12-20 | 港馬 | 直路勝率信心校準 | 探索性設計 |
| [EXP-20261220-145](EXP-20261220-145.md) | 2026-12-20 | NBA | 每日賽前時間同名單核對 | 只讀驗證 |
| [EXP-20261220-144](EXP-20261220-144.md) | 2026-12-20 | 港馬 | 直路賽預期勝率校準 | 探索性記錄 |
| [EXP-20261220-143](EXP-20261220-143.md) | 2026-12-20 | 澳馬 | 官方評分空欄與資料中斷 | 只讀驗證 |
| [EXP-20261220-142](EXP-20261220-142.md) | 2026-12-20 | 港馬 | 平頭及混合過關 | 補核方法 |
| [EXP-20261220-141](EXP-20261220-141.md) | 2026-12-20 | 港馬 | 降班獨贏大派彩風險 | 探索性記錄 |
| [EXP-20261220-140](EXP-20261220-140.md) | 2026-12-20 | 港馬 | 連續減分與落班修正 | 探索性記錄 |
| [EXP-20261220-139](EXP-20261220-139.md) | 2026-12-20 | 港馬 | 退出馬核對與派彩覆蓋 | 資料覆核 |
| [EXP-20261220-138](EXP-20261220-138.md) | 2026-12-20 | 港馬 | 降班騎練及沙田直路 | 預先記錄 |
| [EXP-20261220-137](EXP-20261220-137.md) | 2026-12-20 | 港馬 | 每賽日三匹獨贏位置過關 | 預先記錄 |
| [EXP-20261220-136](EXP-20261220-136.md) | 2026-12-20 | 港馬 | 三重彩雙膽互換 | 預先記錄 |
| [EXP-20261220-135](EXP-20261220-135.md) | 2026-12-20 | 賽事頁 | 三種組合不重複計命中 | 展示測試 |
| [EXP-20261220-134](EXP-20261220-134.md) | 2026-12-20 | 港馬 | 三組任何一組命中機會 | 預先記錄 |
| [EXP-20261220-133](EXP-20261220-133.md) | 2026-12-20 | 澳馬 | 組合補價時間預算 | 合成重播 |
| [EXP-20261220-132](EXP-20261220-132.md) | 2026-12-20 | 自學 | 網球與籃球輸入可用性 | 只讀核對 |
| [EXP-20261220-131](EXP-20261220-131.md) | 2026-12-20 | 澳馬 | 舊賽績日期與來源 | 隔離驗證 |
| [EXP-20261220-130](EXP-20261220-130.md) | 2026-12-20 | NBA | 結算時點及版本證據 | 隔離驗證 |
| [EXP-20261220-129](EXP-20261220-129.md) | 2026-12-20 | 港馬 | 同本金實測三組展示策略 | 預先記錄 |
| [EXP-20261220-128](EXP-20261220-128.md) | 2026-12-20 | 賽事頁 | 校準邊界與快取 | 覆核修正 |
| [EXP-20261220-127](EXP-20261220-127.md) | 2026-12-20 | 自學 | 重建草稿後核實分組一致 | 兩次重播 |
| [EXP-20261220-126](EXP-20261220-126.md) | 2026-12-20 | 賽事頁 | 首選及次選要同時符合現有名單 | 覆核修正 |
| [EXP-20261220-125](EXP-20261220-125.md) | 2026-12-20 | 澳馬 | 未分析資料夾阻塞補跑 | 覆核修正 |
| [EXP-20261220-124](EXP-20261220-124.md) | 2026-12-20 | 澳馬 | PF 回填開發打包逐場時間 | 合成驗證 |
| [EXP-20261220-123](EXP-20261220-123.md) | 2026-12-20 | 自學 | 文獻路程條件數值化 | 草稿驗證 |
| [EXP-20261220-122](EXP-20261220-122.md) | 2026-12-20 | 港馬 | 開發資料欄位對照 | 只讀診斷 |
| [EXP-20261220-121](EXP-20261220-121.md) | 2026-12-20 | 自學 | 賽馬研究逐項欄位覆蓋 | 只讀預檢 |
| [EXP-20261220-120](EXP-20261220-120.md) | 2026-12-20 | 澳馬 | 餘八百米位置及沿途走勢 | 開發設計 |
| [EXP-20261220-119](EXP-20261220-119.md) | 2026-12-20 | 網球 | 複姓及對賽連結核對 | 只讀診斷 |
| [EXP-20261220-118](EXP-20261220-118.md) | 2026-12-20 | 澳馬 | 次仗賽前爭放壓力資料覆蓋 | 只讀診斷 |
| [EXP-20261220-117](EXP-20261220-117.md) | 2026-12-20 | 澳馬 | 較長前段對下一仗入前二前三 | 開發設計 |
| [EXP-20261220-116](EXP-20261220-116.md) | 2026-12-20 | 系統 | 來源時鐘同通知內容保護 | 候選驗證 |
| [EXP-20261220-115](EXP-20261220-115.md) | 2026-12-20 | 澳馬 | 累積前段對官方第一段嘅代表性 | 開發設計 |
| [EXP-20261220-114](EXP-20261220-114.md) | 2026-12-20 | 澳馬 | 跨場地核對較長前段估算 | 只讀擴展 |
| [EXP-20261220-113](EXP-20261220-113.md) | 2026-12-20 | 澳馬 | 跨來源核對較長前段估算 | 只讀驗證 |
| [EXP-20261220-112](EXP-20261220-112.md) | 2026-12-20 | 澳馬 | 手機總時間可唔可以還原起跑速度 | 賽前資料診斷 |
| [EXP-20261220-111](EXP-20261220-111.md) | 2026-12-20 | 澳馬 | 直接用連贏損失校準與時間次序 | 開發設計 |
| [EXP-20261220-110](EXP-20261220-110.md) | 2026-12-20 | 澳馬 | 由首版封存到賽前逐匹量度分段 | 只讀診斷 |
| [EXP-20261220-109](EXP-20261220-109.md) | 2026-12-20 | 澳馬 | 官方退出表同公開名單核對 | 資料修正候選 |
| [EXP-20261220-108](EXP-20261220-108.md) | 2026-12-20 | 網球 | UTR 比分同決勝搶十分開核對 | 只讀設計 |
| [EXP-20261220-107](EXP-20261220-107.md) | 2026-12-20 | 網球 | ITF 免費來源跟既有結果交叉對照 | 只讀設計 |
| [EXP-20261220-106](EXP-20261220-106.md) | 2026-12-20 | 網球 | 同場未結算項嘅賽期同掛牌分母 | 只讀驗證 |
| [EXP-20261220-105](EXP-20261220-105.md) | 2026-12-20 | 系統 | 每日檢查升級提醒同讀取失敗 | 候選驗證 |
| [EXP-20261220-104](EXP-20261220-104.md) | 2026-12-20 | 澳馬 | 連贏首名次名分開校準 | 開發設計 |
| [EXP-20261220-103](EXP-20261220-103.md) | 2026-12-20 | 澳馬 | 分段名單同頁面時間相容性 | 實機只讀 |
| [EXP-20261220-102](EXP-20261220-102.md) | 2026-12-20 | 系統 | Dashboard 重建同澳馬組合冷啟動 | 隔離驗證 |
| [EXP-20261220-101](EXP-20261220-101.md) | 2026-12-20 | 系統 | 備份完成紀錄同索引一致性 | 合成驗證 |
| [EXP-20261220-100](EXP-20261220-100.md) | 2026-12-20 | 澳馬 | 保留首選後逐日校準機率 | 開發設計 |
| [EXP-20261220-99](EXP-20261220-99.md) | 2026-12-20 | 港馬 | 多寶觀察及原有名單掃描接駁 | 候選驗證 |
| [EXP-20261220-98](EXP-20261220-98.md) | 2026-12-20 | 系統 | 備份暫存保護與模擬還原 | 合成核對 |
| [EXP-20261220-97](EXP-20261220-97.md) | 2026-12-20 | 網球 | 待結算原因與失敗來源識別 | 只讀診斷 |
| [EXP-20261220-96](EXP-20261220-96.md) | 2026-12-20 | 澳馬 | 保留模型第一名同保留全排序比較 | 開發探索 |
| [EXP-20261220-95](EXP-20261220-95.md) | 2026-12-20 | 系統 | 組合回看分隔報價同名單變更 | 隔離核對 |
| [EXP-20261220-94](EXP-20261220-94.md) | 2026-12-20 | 澳馬 | 分段頁面同賽前封存時間對照 | 只讀診斷 |
| [EXP-20261220-93](EXP-20261220-93.md) | 2026-12-20 | 澳馬 | 全日賽程逐場核對與補發佈保護 | 候選驗證 |
| [EXP-20261220-92](EXP-20261220-92.md) | 2026-12-20 | 港馬 | 歷史退出重建逐段計時 | 候選驗證 |
| [EXP-20261220-91](EXP-20261220-91.md) | 2026-12-20 | 系統 | 異地備份中斷恢復及保留既有版本 | 合成核對 |
| [EXP-20261220-90](EXP-20261220-90.md) | 2026-12-20 | 系統 | 自學清單及各項待辦原因 | 隔離核對 |
| [EXP-20261220-89](EXP-20261220-89.md) | 2026-12-20 | 澳馬 | 大分差同市場熱度分層 | 探索 |
| [EXP-20261220-88](EXP-20261220-88.md) | 2026-12-20 | 系統 | 組合機率與多寶畫面驗證 | 隔離核對 |
| [EXP-20261220-87](EXP-20261220-87.md) | 2026-12-20 | 澳馬 | 同意度同熱門程度 | 探索 |
| [EXP-20261220-86](EXP-20261220-86.md) | 2026-12-20 | 系統 | 全隊列指紋及分類 | 隔離重播 |
| [EXP-20261220-85](EXP-20261220-85.md) | 2026-12-20 | 澳馬 | 模型膽入前二條件下揀腳 | 探索 |
| [EXP-20261220-84](EXP-20261220-84.md) | 2026-12-20 | 澳馬 | 市場分支重跑核數 | 匿名診斷 |
| [EXP-20261220-83](EXP-20261220-83.md) | 2026-12-20 | 港馬 | 多寶成本同關次 | 只計覆蓋 |
| [EXP-20261220-82](EXP-20261220-82.md) | 2026-12-20 | 網球 | 三日賽果來源 | 候選 |
| [EXP-20261220-81](EXP-20261220-81.md) | 2026-12-20 | 澳馬 | 舊收據逐場時間 | 未能核實 |
| [EXP-20261220-80](EXP-20261220-80.md) | 2026-12-20 | 系統 | 異地備份來源變動 | 待復核 |
| [EXP-20261220-79](EXP-20261220-79.md) | 2026-12-20 | 港馬 | 騎練組合出現率 | 分母核數 |
| [EXP-20261220-78](EXP-20261220-78.md) | 2026-12-20 | 澳馬 | 連贏市場配腳時間穩定性 | 未見穩定優勢 |
| [EXP-20261220-77](EXP-20261220-77.md) | 2026-12-20 | 澳馬 | 單馬場查價 | 局部提速 |
| [EXP-20261220-76](EXP-20261220-76.md) | 2026-12-20 | NBA | 球員盤封存時點 | 合成驗證 |
| [EXP-20261220-75](EXP-20261220-75.md) | 2026-12-20 | 網球 | 賽事及發球資料覆蓋 | 唯讀重播 |
| [EXP-20261220-74](EXP-20261220-74.md) | 2026-12-20 | 系統 | 公開研究自學草稿 | 未發佈 |
| [EXP-20261220-73](EXP-20261220-73.md) | 2026-12-20 | 系統 | 前向測試同判決通知 | 待發佈 |
| [EXP-20261220-72](EXP-20261220-72.md) | 2026-12-20 | 澳馬 | 早段入位核對 | 隔離重播 |
| [EXP-20261220-71](EXP-20261220-71.md) | 2026-12-20 | 澳馬 | 頭段同中段交互 | 未見穩定增益 |
| [EXP-20261220-70](EXP-20261220-70.md) | 2026-12-20 | 澳馬 | 連贏報價瀏覽器時鐘 | 合成驗證 |
| [EXP-20261220-69](EXP-20261220-69.md) | 2026-12-20 | 澳馬 | 每日匿名矩陣重建 | 逐格相同 |
| [EXP-20261220-68](EXP-20261220-68.md) | 2026-12-20 | 澳馬 | Betfair 匿名元資料 | 合成驗證 |
| [EXP-20261220-67](EXP-20261220-67.md) | 2026-12-20 | 澳馬 | Betfair 市場走勢 | 待核實 |
| [EXP-20261220-66](EXP-20261220-66.md) | 2026-12-20 | 港馬 | 夠數同判決投影 | 問題重現 |
| [EXP-20261220-65](EXP-20261220-65.md) | 2026-12-20 | 系統 | 每日來源同警報區分 | 待發佈 |
| [EXP-20261220-64](EXP-20261220-64.md) | 2026-12-20 | NBA | 每日 AI 覆盤補審 | 回歸驗證 |
| [EXP-20261220-63](EXP-20261220-63.md) | 2026-12-20 | 網球 | 每日結果身份 | 只讀 |
| [EXP-20261220-62](EXP-20261220-62.md) | 2026-12-20 | 澳馬 | 來源摘要及擷取時間 | 缺獨立收據 |
| [EXP-20261220-61](EXP-20261220-61.md) | 2026-12-20 | 賽馬 | 賽前選檔比較 | 無提速結論 |
| [EXP-20261220-60](EXP-20261220-60.md) | 2026-12-20 | 澳馬 | 固定連贏顯示反例 | 合成驗證 |
| [EXP-20261220-59](EXP-20261220-59.md) | 2026-12-20 | 澳馬 | 段速對照同結果配對 | 限制核對 |
| [EXP-20261220-58](EXP-20261220-58.md) | 2026-12-20 | 澳馬 | 固定連贏時效 | 待發佈 |
| [EXP-20261220-57](EXP-20261220-57.md) | 2026-12-20 | 賽馬 | 快照選擇器 | 回歸驗證 |
| [EXP-20261220-56](EXP-20261220-56.md) | 2026-12-20 | 系統 | 巡查同來源證據 | 待發佈 |
| [EXP-20261220-55](EXP-20261220-55.md) | 2026-12-20 | 澳馬 | 明確未出賽標記 | 重播核對 |
| [EXP-20261220-54](EXP-20261220-54.md) | 2026-12-20 | 澳馬 | 固定連贏規格邊界 | 合成驗證 |
| [EXP-20261220-53](EXP-20261220-53.md) | 2026-12-20 | 網球 | 每日來源核對 | 舊格式未驗 |
| [EXP-20261220-52](EXP-20261220-52.md) | 2026-12-20 | 澳馬 | 前仗分段與前二前三 | 開發期 |
| [EXP-20261220-51](EXP-20261220-51.md) | 2026-12-20 | 澳馬 | 後仗結果完整度 | 開發期 |
| [EXP-20261220-50](EXP-20261220-50.md) | 2026-12-20 | 澳馬 | 固定連贏來源到顯示 | 合成驗證 |
| [EXP-20261220-49](EXP-20261220-49.md) | 2026-12-20 | 澳馬 | 昆士蘭前後仗逐段配對 | 開發期 |
| [EXP-20261220-48](EXP-20261220-48.md) | 2026-12-20 | 網球 | 自修驗證來源範圍 | 待驗 |
| [EXP-20261220-47](EXP-20261220-47.md) | 2026-12-20 | 澳馬 | 組合冷啟動及熱啟動 | 重播核對 |
| [EXP-20261220-46](EXP-20261220-46.md) | 2026-12-20 | NBA | 發佈紀錄讀取效能 | 未發佈 |
| [EXP-20261220-45](EXP-20261220-45.md) | 2026-12-20 | 賽馬 | 固定本金組合及最大分差 | 開發期診斷 |
| [EXP-20261220-44](EXP-20261220-44.md) | 2026-12-20 | 系統 | 自學同 Colab 隊列 | 只讀 |
| [EXP-20261220-43](EXP-20261220-43.md) | 2026-12-20 | 系統 | 前向總板同登記對照 | 核實狀態 |
| [EXP-20261220-42](EXP-20261220-42.md) | 2026-12-20 | 網球 | TennisExplorer 轉址診斷 | 核對來源 |
| [EXP-20261220-41](EXP-20261220-41.md) | 2026-12-20 | 澳馬 | 相同場地路程每段額外資料 | 只評估段速 |
| [EXP-20261220-40](EXP-20261220-40.md) | 2026-12-20 | NBA | 每日 AI 覆盤缺檔 | 只讀核對 |
| [EXP-20261220-39](EXP-20261220-39.md) | 2026-12-20 | 網球 | ITF 公開畫面結構 | 未達結算要求 |
| [EXP-20261220-38](EXP-20261220-38.md) | 2026-12-20 | NBA | Dashboard 收市價重複掃描 | 合成效能測試 |
| [EXP-20261220-37](EXP-20261220-37.md) | 2026-12-20 | 澳馬 | Fixed Q 報價時序 | 只用合成數據 |
| [EXP-20261220-36](EXP-20261220-36.md) | 2026-12-20 | 澳馬 | Cairns 排位同實際分段 | 賽前配對核對 |
| [EXP-20261220-35](EXP-20261220-35.md) | 2026-12-20 | 澳馬 | 相同馬匹逐二百米重複性 | 開發樣本比較 |
| [EXP-20261220-34](EXP-20261220-34.md) | 2026-12-20 | 港馬 | 多寶公告時間證據 | 未有完整賽前紀錄 |
| [EXP-20261220-33](EXP-20261220-33.md) | 2026-12-20 | 網球 | ITF 同 UTR 官方公開賽程 | 來源核對 |
| [EXP-20261220-32](EXP-20261220-32.md) | 2026-12-20 | 港馬 | 孖T同三T同日差異 | 區間包括零 |
| [EXP-20261220-31](EXP-20261220-31.md) | 2026-12-20 | 賽馬 | 港澳分段方法對照 | 移植可行性 |
| [EXP-20261220-30](EXP-20261220-30.md) | 2026-12-20 | 港馬 | 三T同孖T配對命中 | 未證實優勢 |
| [EXP-20261220-29](EXP-20261220-29.md) | 2026-12-20 | 網球 | 待結算賽事同現有免費來源 | 待補賽果 |
| [EXP-20261220-28](EXP-20261220-28.md) | 2026-12-20 | 澳馬 | 十二月十九日早更缺價 | 逐場診斷 |
| [EXP-20261220-27](EXP-20261220-27.md) | 2026-12-20 | 網球 | TennisExplorer 故障時替代賽果 | 未達結算要求 |
| [EXP-20261220-26](EXP-20261220-26.md) | 2026-12-20 | NBA | 十二月十九日賽後交付 | 核對已交付項目 |
| [EXP-20261220-25](EXP-20261220-25.md) | 2026-12-20 | 澳馬 | 凌晨數據健康告警 | 診斷 |
| [EXP-20261220-24](EXP-20261220-24.md) | 2026-12-20 | 網球 | 來源同結算健康 | 診斷 |
| [EXP-20261220-23](EXP-20261220-23.md) | 2026-12-20 | 澳馬 | 官方專頁同分段檔配對 | 來源核對 |
| [EXP-20261220-22](EXP-20261220-22.md) | 2026-12-20 | 網球 | WTA 舊發球資料 | 開發資料核對 |
| [EXP-20261220-21](EXP-20261220-21.md) | 2026-12-20 | 澳馬 | 昆士蘭頭中末段相對速度 | 開發樣本比較 |
| [EXP-20261220-20](EXP-20261220-20.md) | 2026-12-20 | 網球 | 全開發資料同精選範圍 | 資料缺口 |
| [EXP-20261220-19](EXP-20261220-19.md) | 2026-12-20 | 澳馬 | 自學重播結構同證據 | 資料缺口 |
| [EXP-20261220-18](EXP-20261220-18.md) | 2026-12-20 | NBA | 追蹤紀錄重複讀取 | 效能診斷 |
| [EXP-20261220-17](EXP-20261220-17.md) | 2026-12-20 | 澳馬 | 同馬相對段速有幾穩定 | 預先定義 |
| [EXP-20261220-16](EXP-20261220-16.md) | 2026-12-20 | 賽馬 | 港澳 Dashboard 發佈延遲 | 效能診斷 |
| [EXP-20261220-15](EXP-20261220-15.md) | 2026-12-20 | 網球 | 發球局同破發一致性 | 診斷 |
| [EXP-20261220-14](EXP-20261220-14.md) | 2026-12-20 | 澳馬 | 昆士蘭解析一致性同馬匹身份 | 資料缺口 |
| [EXP-20261220-13](EXP-20261220-13.md) | 2026-12-20 | 網球 | WTA 發球欄 | 來源追蹤 |
| [EXP-20261220-12](EXP-20261220-12.md) | 2026-12-20 | 澳馬 | 昆士蘭歷史分段同時序覆蓋 | 來源核對 |
| [EXP-20261220-11](EXP-20261220-11.md) | 2026-12-20 | 網球 | 輪次原料離線檢查 | 來源核對 |
| [EXP-20261220-10](EXP-20261220-10.md) | 2026-12-20 | 澳馬 | 昆士蘭官方逐馬分段存檔 | 來源核對 |
| [EXP-20261220-09](EXP-20261220-09.md) | 2026-12-20 | 澳馬 | Fixed Q Bonus 分飛 | 只用合成數據 |
| [EXP-20261220-08](EXP-20261220-08.md) | 2026-12-20 | 澳馬 | 逐段資料質素同港馬對照 | 診斷 |
| [EXP-20261220-07](EXP-20261220-07.md) | 2026-12-20 | 賽馬 | 港澳獨贏同入位機率 | 校準診斷 |
| [EXP-20261220-06](EXP-20261220-06.md) | 2026-12-20 | 網球 | 精選開發資料資格 | 覆蓋核對 |
| [EXP-20261220-05](EXP-20261220-05.md) | 2026-12-20 | 澳馬 | 分段資料可用時間 | 診斷 |
| [EXP-20261220-04](EXP-20261220-04.md) | 2026-12-20 | 澳馬 | 保留模型排序下嘅市場輔助 | 開發樣本比較 |
| [EXP-20261220-03](EXP-20261220-03.md) | 2026-12-20 | 澳馬 | 同場未上過名嘅前向測試計數 | 核對分母 |
| [EXP-20261220-02](EXP-20261220-02.md) | 2026-12-20 | NBA | 三分球欄位健康分母 | 診斷 |
| [EXP-20261220-01](EXP-20261220-01.md) | 2026-12-20 | NBA | 賽程同封存分析覆蓋 | 開發資料核對 |
| [EXP-20261219-13](EXP-20261219-13.md) | 2026-12-19 | 澳馬 | 全程時間同名次嘅額外資料 | 描述研究 |
| [EXP-20261219-12](EXP-20261219-12.md) | 2026-12-19 | 澳馬 | 逐段速度同資料時序 | 檢查來源 |
| [EXP-20261219-11](EXP-20261219-11.md) | 2026-12-19 | 港馬 | 多寶及三T | 資料核對 |
| [EXP-20261219-10](EXP-20261219-10.md) | 2026-12-19 | 澳馬 | 早價同模型對頭兩名嘅解釋能力 | 開發樣本比較 |
| [EXP-20261219-09](EXP-20261219-09.md) | 2026-12-19 | 澳馬 | Fixed Q 五步驗算 | 待實際報價 |
| [EXP-20261219-08](EXP-20261219-08.md) | 2026-12-19 | NBA | 開發資料覆蓋 | 初步核對 |
| [EXP-20261219-07](EXP-20261219-07.md) | 2026-12-19 | 賽馬 | 模型優先配合市場 | 開發樣本比較 |
| [EXP-20261219-06](EXP-20261219-06.md) | 2026-12-19 | 澳馬 | 賽果同組合結算隔離 | 結算修正 |
| [EXP-20261219-05](EXP-20261219-05.md) | 2026-12-19 | 網球 | 資料健康同免費來源 | 來源檢查 |
| [EXP-20261219-04](EXP-20261219-04.md) | 2026-12-19 | 港馬 | 獨贏及組合彩歷史派彩 | 未核實當時可落注價 |
| [EXP-20261219-02](EXP-20261219-02.md) | 2026-12-19 | 港馬 | 首選分差與命中 | 描述研究 |
| [EXP-20261219-01](EXP-20261219-01.md) | 2026-12-19 | 港馬 | 首五全包同膽拖嘅命中覆蓋 | 只計命中 |
