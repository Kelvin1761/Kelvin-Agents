# EXP-20261104-09 Tennis 賽前場地缺口

> 2026-12-26 由舊分支 `codex-tennis-source-owner-guard-20261104` 原文補返（最後改動 2026-11-04）；當時冇入 main，同之後嘅記錄有出入時以較新嘅為準。文中提到嘅 code 或證據檔可能只喺嗰條分支。

2026-11-04T05:57:59 UTC。唯讀掃描11月3至4日全部ACTIVE Sportsbet fixtures，使用現役feature assembly的metadata排序。11月3日58場中54場缺場地，分為19 ATP、6 WTA、29 UNKNOWN。其餘4場的值來自歷史索引。11月4日此刻有0場ACTIVE。對54場重跑現有curated及歷史index查找，兩邊各0個可補值。這份現役盤點與原55場凍結card分開保存。

用EXP-05原封存manifest核對全14份公開詳情。只讀主標題後的賽事metadata，避開球員歷年場地勝負表。8份該欄為空，5份只寫indoors，1份寫clay。clay的event 3368931仍屬來源身份未解。唯一雙方、tour及UTC時間吻合的event 3365751，該欄為空。可同時證明精確event及場地材質的紀錄為0。[原身份核對](EXP-20261104-05-tennis-event-identity-proof.md)

Newport Beach公開線索已保存。UTR官方event 378302的可讀頁未提供雙方對陣及球場，場館列有多種場地。次級賽程的HARD標示屬賽事頁，頁面未核實這一場的對陣及開始時間。這批來源只可作後續線索。下一輪應在賽前捕捉官方event與court assignment，保留雙方身份、UTC開賽時間及原文取得時間，再驗整批樣本資格。[UTR官方賽事](https://app.utrsports.net/events/378302) · [UTR場館資料](https://app.utrsports.net/club/9495?tab=info) · [次級賽程](https://www.tennis.com/tournaments/utr-ptt-newport-beach-women-26?date=2026-11-03)

證據存於 `te-fixture-surface-gap-v1-20261104/`，在統一研究外置根目錄下。manifest SHA256 `33701679e87e70f1363a525e02dd785b62fbaa872297164affb24a259c581043`。包含查詢、全14份的核對結果及公開來源連結。正式寫入0，新增合格樣本0。
