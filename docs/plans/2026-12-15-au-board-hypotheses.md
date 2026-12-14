# AU 問題板候選分流（2026-12-15）

只作 dev 研究提案，方向係待驗證假設，未改入分；全歷史 dev、預先登記比較、holdout 及 forward 按既有規則處理。原始資料：`~/WongChoiData/WongChoiControl/reviews/au/2026-12-13.investigate.json`（下稱 I13）及 `2026-12-14.investigate.json`（I14）；每項嘅 PRE 檔名及行號為調查檔封存之證據摘錄，並非本文件檔案行號。

## 分流

- A：12-13 Geraldton R5 #3/#6。資料缺口，根因及修復狀態未確定。I13:2674 引 `PRE_race.md:18`「未知」、`PRE_model_{3,6}.json:53` provenance。另有 11:49 賽前快照 `12-13 Race 5 Racecard.md:2` 為 Good 4；不能假定調查所用快照同一份。現時 `data_prep.py:2502`、`:2555` 會從 Racecard 擷取地況，`engine_core.py:2333` 使用 meeting intelligence；`data_prep.py:1229` 刻意不把顯示字樣當步速圖輸入。須比對調查引用嘅實際快照及當時版本，再確認有冇仍存在嘅管線 bug；未證實前不改。
- B：12-13 Bordertown R1 #6/#11。現有證據不足以定為 bug。I13:1397 引 `PRE_horse_6.md:75`、`PRE_horse_11.md:81` 嘅 51.800 係同場勝出全程時間，不是各駒 L600；`PRE_model_{6,11}.json:85` missing。`engine_core.py:279` 需要試閘 `l600_delta`，`:3080` 同場少於三匹可用或無變異亦退 60。不可將全程勝出時間當個別 L600。仍需核對完整試閘 PF 資料及同場可用數，不能排除其他管線缺失。
- C：12-13 Bordertown R4 #7/#5。設計取捨，非已證實窗口計錯。I13:1745 引 `PRE_horse_7.md:15,21,22`：7 月試閘後跑至 11-27；`PRE_model_7.json:37` 63.38，#5 為 60。`engine_core.py:1838` 直接統計 formguide 試閘，`jockey_trainer.py:116` 以往績表兩課前列加 3.38，並無新鮮度窗口。
- D：12-13 Illawarra Grange R2 #9/#4。設計取捨。I13:182：`PRE_model_9.json:33,38,56,61` 為 72.46、78.712834 及 fallback 來源；#4 `PRE_model_4.json:38,84` observed 77.546819。`engine_core.py:3125` 說明 fallback composite。
- E：12-14 Orange R1 #10。設計取捨。I14:23 引 `PRE_horse_10.md:48,54` 6/8、9/9，`PRE_model_10.json:20,89,92` 62、boost、no recent top3；`engine_core.py:1426` 為 boost 路徑。
- F：12-14 Orange R1 #10/#5。設計取捨。I14:58 引 `PRE_model_10.json:38,61` fallback 60，`PRE_model_5.json:38` 28.462447。
- G：12-13 Hobart R7 #3/#6。設計取捨，排名差本身不足證明錯誤。I13:854 引 `PRE_model_3.json:19` 57.669787、`PRE_horse_3.md:15,27` 敗績與 PI 衰退；`PRE_model_6.json:19,32` 52.162723、90.88。

## 待登記假設（比較方向及機制，不代表有效）

| 項 | field | condition | direction | mechanism |
|---|---|---|---|---|
| C | preparation_score | 試閘後已有正式賽或試閘久遠 | 舊試閘密度貢獻下調 | 只讓接近今次備戰嘅證據影響備戰分；窗口及相對最近正式賽規則須預先凍結 |
| D | performance_quality_score、form_quality_score | 正式賽少於兩場、fallback | 向預先定義嘅中性先驗收縮 | 減少單場成績令複合 fallback 過度極端 |
| E | trial_score | 初出且近期試閘無前列 | 下調或取消初出 boost | 避免備戰次數本身抵消較弱試閘表現 |
| F | form_quality_score | 初出無正式賽 | 中性先驗改為以不確定度收縮或比較 | 檢驗固定 60 相對有差劣實測紀錄產生嘅排序偏差 |
| G | form_score | 最近兩仗大敗且 PI 衰退 | 負向調整 | 檢驗近期表現惡化能否提供現有近績分以外嘅前瞻訊號；須防重複計分 |
