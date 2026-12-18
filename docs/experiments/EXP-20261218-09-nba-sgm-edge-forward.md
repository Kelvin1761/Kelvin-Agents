# EXP-20261218-09：NBA SGM edge 紙上 forward

**狀態：接駁已實作，未部署、未開始計數；待獨立覆核及首日真實快照驗證。**

Kelvin 2026-12-18 選方向 A。以賽日前一晚悉尼 21:00 production 快照 sidecar 全部 milestone 腿作候選；只用快照時已驗證傷停資料，剔除傷疑、近十場分鐘不足及分鐘 population CoV > 0.20；平均分鐘 <32 定義為角色球員。市場機率為 (1/odds)/1.05；p_final 減市場機率 ≥0.03，按 edge 遞減（同分按球員、項目、線）選，每場最多三條不同球員，角色腿最多一條；不足兩條不出。

每張 1u 紙上注，只用 Sportsbet 真 SGM 報價，保留報價及時間；無報價記 no_quote，不計注。賽後用 ESPN 賽果結算；取消按既有結算規則處理。獨立記錄，不改現行 SGM、精選、p_final、發佈或 content Telegram。

首次達 600 張已結算注後，按賽日 cluster bootstrap 2,000 次，seed 20261218，ROI 95% CI 下限 > 0 為 PASS，否則未過；只判一次，整日截取。600 張不保證足夠功效，有效獨立樣本取決於賽日數及賠率波動，結果須同時報告樣本限制。達標須經 NBA forward tracker 同總板，notify_once primary。是否上線由 Kelvin 決定。

21:00 卡之後記錄，postgame 市場 ledger 結算後、forward tracker 前結算。Ladbrokes 只記同線兩邊價及去水機率；既有 SGM 檔保留原本組合，未必同 edge 揀腿相同。部署前須獨立覆核，首日須核對真實快照、報價及結算。
