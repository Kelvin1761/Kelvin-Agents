# EXP-20261211-04：HKJC 外隊馬評估分入正式排名

狀態：**上線（Kelvin 2026-12-11 拍板，§7 未證實改善）**。歷史回放冇海外 PDF 資料，量唔到；由 forward tracker 40 匹次判點監察（推 Telegram）。

- 做法：外隊馬（`tags.is_foreign`）`foreign_assessment.score` 取代矩陣入面中性 60 嘅維度。換分判斷只有一個（`foreign_scored._replaceable`）：非置中維度（`distance_fit` 排除，否則觸發 SCORE-008）、權重 >0（DEBUT 權重套初出馬）、值 ==60。段速換分之後，表現數字段速扣回全場重新置中。開關 `foreign_scored.FOREIGN_SCORE_LIVE`；任何失敗還原快照用中性分並唔寫比較。
- 同時修正：`foreign_shadow.formsheet_rows` 級別 regex 只收 G1-3／-，12-13 PDF 48 行（24 行 L）原本漏收。
- Logic `foreign_scored.horses[n]` = official_rank／neutral_rank／replaced_dimensions／score；dashboard tooltip「評估分入分：第 N 名（中性做法第 M 名）」。
- 12-13 沙田試算（中性→入分，冇抓網上資料）：R4 #10 9→7、R5 #8 8→5、R7 #12 5→2、R8 #6 3→2。
- 覆核：Sol 三輪（r1 FIX 4 項、r2 FIX 2 項、r3 PASS）。
- 未做：表現評分／欄位全解析／級別加權（下一輪）；海外段速換算（Astra 設計：12-13 只有赤夢夠資料，PF 扣回需特別處理，暫只顯示）。
