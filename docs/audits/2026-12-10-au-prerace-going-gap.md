# AU 賽前 going 空白調查（2026-12-10）

## 結論
調查員所見空白，未足以證明評分缺地況。調查員 `review_investigator.py:612-637` 將快照 Facts.md 前言原封不動放進 `PRE_race.md`；`inject_fact_anchors.py:2647` 將官方 going 傳給 **display_going**，而非 speed-map 的 going。`build_au_speed_map_block` 顯示兩個欄，前者可以空白；現有 `test_problem_board_fixes.py::test_going_display_without_pace_change` 明確保護此設計。評分讀 `meeting_intelligence.going` → `speed_map.going` → `race_analysis.going`（`engine_core.py:2314-2322`）。不能因 Facts 欄空白或某馬 60 分便斷言今仗地況未入分；各馬往績缺少亦可能造成中性分。

## 量度與限制
範圍 2026-11-26 至 12-09，AU live 與 Archive 場次；經 `wongchoi_paths.prediction_snapshot_dir`。每場次選第一場預定開跑前最新快照，逐場讀 Logic（按引擎次序）及 speed_map。時間以 Sydney 計；數字係可讀快照中有 Logic 的場，不是全部預定賽事。453 個快照缺 `Race_Start_Times.sealed.json`，以場次現存 `Race_Start_Times.json` 推算，可能被後續更新，故非嚴格 point-in-time 證明；有封存開跑時間的子集只有 7 場次、51 場，均有 going。91 場次目錄中 89 個有符合條件快照，另兩個未納入；不代表缺 going。未讀 holdout。

結果：89 場次、686 場，Logic 引擎讀取次序下 going 空白 0 場次／0 場；speed_map.going 空白亦 0 場。此處只判非空，未驗證值新鮮、有效或確為官方。按州、場地、快照時間分組如下；方括號依次為「已覆核場數、有效 going 空白數、speed_map 空白數」。州 `?` 為現有 venue_state 無法歸類，未自行猜測。

- state {'?': [43, 0, 0], 'NSW': [202, 0, 0], 'NT': [19, 0, 0], 'QLD': [139, 0, 0], 'SA': [47, 0, 0], 'TAS': [27, 0, 0], 'VIC': [134, 0, 0], 'WA': [75, 0, 0]}
- venue {'Albany': [7, 0, 0], 'Albury': [7, 0, 0], 'Alice Springs': [8, 0, 0], 'Armidale': [7, 0, 0], 'Ascot': [28, 0, 0], 'Balaklava': [7, 0, 0], 'Ballarat': [10, 0, 0], 'Ballina': [7, 0, 0], 'Belmont': [8, 0, 0], 'Bendigo': [8, 0, 0], 'Bunbury': [8, 0, 0], 'Cairns': [15, 0, 0], 'Canberra': [7, 0, 0], 'Canterbury': [8, 0, 0], 'Coffs Harbour': [7, 0, 0], 'Cranbourne': [8, 0, 0], 'Darwin': [11, 0, 0], 'Doomben': [20, 0, 0], 'Esperance': [7, 0, 0], 'Gatton': [8, 0, 0], 'Geelong': [8, 0, 0], 'Geraldton': [16, 0, 0], 'Gold Coast': [16, 0, 0], 'Gosford': [7, 0, 0], 'Gunnedah': [7, 0, 0], 'Hamilton': [8, 0, 0], 'Hawkesbury': [14, 0, 0], 'Hobart': [10, 0, 0], 'Ipswich': [15, 0, 0], 'Kembla Grange': [7, 0, 0], 'Kempsey': [6, 0, 0], 'Kyneton': [10, 0, 0], 'Launceston': [17, 0, 0], 'Mackay': [7, 0, 0], 'Mornington': [16, 0, 0], 'Morphettville': [17, 0, 0], 'Mount Gambier': [7, 0, 0], 'Mudgee': [8, 0, 0], 'Muswellbrook': [8, 0, 0], 'Narromine': [8, 0, 0], 'Newcastle': [20, 0, 0], 'Pakenham': [8, 0, 0], 'Pinjarra': [8, 0, 0], 'Port Lincoln': [9, 0, 0], 'Queanbeyan': [8, 0, 0], 'Randwick-Kensington': [6, 0, 0], 'Rockhampton': [13, 0, 0], 'Rosehill': [20, 0, 0], 'Sandown': [25, 0, 0], 'Sapphire Coast': [7, 0, 0], 'Stony Creek': [7, 0, 0], 'Strathalbyn': [7, 0, 0], 'Sunshine Coast': [22, 0, 0], 'Tamworth': [7, 0, 0], 'Taree': [7, 0, 0], 'Toowoomba': [16, 0, 0], 'Townsville': [7, 0, 0], 'Traralgon': [8, 0, 0], 'Tuncurry': [7, 0, 0], 'Wagga': [6, 0, 0], 'Wagga Riverside': [7, 0, 0], 'Wangaratta': [8, 0, 0], 'Warrnambool': [9, 0, 0], 'Warwick Farm': [7, 0, 0], 'Werribee': [8, 0, 0], 'Wodonga': [8, 0, 0], 'Wyong': [6, 0, 0], 'Yarra Valley': [7, 0, 0]}
- time {'當日00-09': [7, 0, 0], '當日10-11': [254, 0, 0], '當日12後': [425, 0, 0]}

調查員 12-06、07、08、09 分別有 15、10、7、11 條 `track_score/data_gap`，係調查發現數，唔係缺失場數。例：12-09 Strathalbyn R3 的 PRE_race 被指空白；同日嚴格封存樣本 7 場次 51 場實際 Logic 三層及 speed_map 均非空。調查員採用嘅特定快照與上述最新快照不保證完全相同，須逐個 case 對回同一 snapshot 才能逐項推翻。

## 抽取與刷新
SportsbetForm `claw_sportsbet_form.py:490-516` 解析 Track，`build_au_logic.py:284-314` 從 Meeting_Summary / Racecard 建 meeting_intelligence；日常 `au_daily_schedule.py:970-987` 讀 Sportsbet NextEvents trackStatus。既有 `refresh_one_meeting` 早上同時讀官方 API 和 race page、比對變化；只有 going 變便 `au_auto_orchestrator --going` 重評分，名單變化先重建。因已有此路徑，且目前未證實缺欄由抓取時機造成，沒有新增 refresh 或改分。賽後結果 `Race_Results_Reflector.md` 只載名次及 SP，未見 going；未取得可逐場匹配的賽後地況，因此未能分類「賽前無／賽後有」與「兩邊皆無」，亦不能以此判斷來源或時機。未發網絡請求；Racenet 在現行 skill 記錄為封鎖及已退役。

## 建議後續
1. 對照 investigator 選定的同一快照，在 PRE_race 加入 Logic 中實際三層來源、值與 snapshot 時間（只供調查，不修改評分），並測試空值、互相衝突及不回退賽後資料；再評估每條 finding。此屬獨立修正，尚未實作。
2. 補逐場可信賽後地況及每個快照 sealed 開跑時間，標明時間與來源，再重新做時間／來源分類；不能把賽後值回填成賽前證據。若證實早上官方來源才出值，先查現有早更未覆蓋原因，再考慮只拉 NextEvents 單場地並沿現有 `--going` 路徑更新；mock 網絡、測不同來源／空值與快照隔離，評分影響須經 model-regression-gate。
3. 不據此聲稱抓取完整或模型改善；調查未接觸生產寫入、排程、網絡及 holdout。

## Opus 結論（2026-12-10）
評分用嘅 Logic 地況全部有值；調查員報「going 空白」係讀 Facts 顯示層。Facts 地況顯示已由 a10e5124（12-09，問題板 4 bug）修正，所以 12-09 之前嘅案例係顯示問題，唔影響分數。驗收：12-11 起 track_score data_gap 數量應下降；如果冇跌，再開調查。
