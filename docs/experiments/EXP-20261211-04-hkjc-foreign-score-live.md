# EXP-20261211-04：HKJC 外隊馬評估分入正式排名

狀態：**上線（Kelvin 2026-12-11 拍板，§7 未證實改善）**。歷史回放冇海外 PDF 資料，量唔到；由 forward tracker 40 匹次判點監察（推 Telegram）。

- 做法：外隊馬（`tags.is_foreign`）`foreign_assessment.score` 取代矩陣入面中性 60 嘅維度。換分判斷只有一個（`foreign_scored._replaceable`）：非置中維度（`distance_fit` 排除，否則觸發 SCORE-008）、權重 >0（DEBUT 權重套初出馬）、值 ==60。段速換分之後，表現數字段速扣回全場重新置中。開關 `foreign_scored.FOREIGN_SCORE_LIVE`；任何失敗還原快照用中性分並唔寫比較。
- 同時修正：`foreign_shadow.formsheet_rows` 級別 regex 只收 G1-3／-，12-13 PDF 48 行（24 行 L）原本漏收。
- Logic `foreign_scored.horses[n]` = official_rank／neutral_rank／replaced_dimensions／score；dashboard tooltip「評估分入分：第 N 名（中性做法第 M 名）」。
- 12-13 沙田試算（中性→入分，冇抓網上資料）：R4 #10 9→7、R5 #8 8→5、R7 #12 5→2、R8 #6 3→2。
- 覆核：Sol 三輪（r1 FIX 4 項、r2 FIX 2 項、r3 PASS）。
- 未做：表現評分／欄位全解析／級別加權（下一輪）；海外段速換算（Astra 設計：12-13 只有赤夢夠資料，PF 扣回需特別處理，暫只顯示）。

## 2026-12-11 r2：加表現評分＋級別加權（同屬 Kelvin 拍板範圍，未證實改善）

- 表現評分：PDF 每行第 3 欄，近 3 仗最高值，用同國際評分一樣嘅 `rating_score(top)` 映射；top 照用全場 `rating_value`（已知問題：本地馬用港評分，見 backlog）。
- 海外近績：改為新→舊加權（之前 FormScorer 按 PDF 舊→新次序，最舊嗰仗權重最大），再乘預先登記級別權重 G1 1.0／G2 0.9／G3 0.85／L 0.8／其他 0.7。
- PDF 行同 Facts 行按日期合併（同日用 PDF）；PDF 舊格式回退。
- 12-13 試算：R5 前四 純魔法 → 精算暴雪；R4／R7／R8 前四不變；培育佳法評估分 80.5→75.2。
- 覆核：Sol r1 FIX（3 項，2 項修、1 項判原有設計入 backlog）、r2 PASS。
