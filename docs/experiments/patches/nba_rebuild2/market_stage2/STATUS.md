# NBA PTS 市場對照：資料盤點及未完成事項

## 現況

預登記見 [PREREGISTRATION.md](PREREGISTRATION.md)。未產生 B 概率，未計 B−p_final、B−市場、混合臂、校準或 bootstrap CI；因此不能判任何模型優劣。沒有讀取其他研究已排除的 holdout 資料，沒有讀取 2026-11-29 之後的資料，沒有訪問網絡。原 `history_0b.py` 不是現成的賽前重播器，不能直接拿評估日賽後球員行當目標資料。

T4 指定 dev CSV 中 PTS 2,365 腿、7 個悉尼 target 日期；全是整數 over milestone X+，label 為 actual ≥ X。有配對兩邊 Sportsbet 價 43 腿（1.82%），分布 6 個日期，餘 2,322 無可驗證配對價。每日時點依次為 2026-10-23: 233/5、10-25: 183/0、10-27: 779/15、10-28: 336/6、11-11: 242/4、11-25: 118/3、11-28: 474/10（總腿／配對腿）。PTS 鍵 date/game/player/market/line/side 無重複；p_final 均在 [0,1]，label 無缺；43 組兩邊價均 >1，重算比例去水與 CSV 一致，最大差 5.6e-17。這些是輸入檢查，並非模型評估或來源時間完整性認證。T4 是已封存且有合資格結算的選擇性資料，不是全部 Sportsbet 盤，亦不含 under 母體。

## Box 缺口及補法

`/private/tmp/nba-hist/players_2026.csv.gz`、`teams_2026.csv.gz` 及 `stage0b_r2/features.csv.gz` 最晚均為 2026-06-10，沒有 2026-27 的 box。現有 `export_cached_2026.py` 硬編碼只讀 2025-10-01 至 2026-06-30；直接用它不能補。唯讀盤點 scoreboard 檔名 2026-10-20 至 11-27，跳過其他實驗的 holdout 日期（10-29、11-01 至 11-03、11-12 至 11-24），22 個日期有 168 個 regular/postseason final 索引項；按 ESPN summary URL SHA256 對應的 168 個本機 response 檔均存在。這只驗證檔案存在，未驗證內容完整、可用性或當時已完場；亦沒有檢視已跳過日期的 scoreboard 或 summary，因此不能推斷整季覆蓋。

要完成：

1. 先由總指揮釐清「唔郁 holdout」是否容許將其他實驗 holdout 賽日的公開 box 單純作其後日子已知歷史特徵，並確立適用的截點。若不容許，應明示歷史缺口，不能將缺日視作沒比賽或聲稱符合完整 rolling-10。不可讀 holdout 的腿、標籤或用來選參。
2. 新增獨立只讀匯出器：限定 scoreboard 美國日期與目標上界，按 `export_cached_2026.py` 相同 URL/hash 查 response，驗 URL、game ID、final、球隊／球員及 box 完整性，輸出新檔至 `/private/tmp/nba-hist/` 而非覆寫 2025-26。整場隔離重複 ID、缺身份／分鐘或球員與球隊得分不符；記錄缺場及每腿受影響狀態。檔案存在不等於在預測截點前已可得；核對確切完場時間及快取擷取時間，不能證明就保守排除或獨立標記。不要讀取日期晚於 2026-11-28 的紀錄。
3. 用 ESPN athlete ID、確定性姓名正規化及同場隊伍建立身份映射；重名、轉隊或 team／game 無法唯一對上就排除並列原因。不能以現代 roster 或賽後身份資料補假設。球隊及對手的歷史 box 同樣需要。
4. 逐 target 建只含身份、球隊、對手、home、target 日期的空目標列，嚴格以實際截點前完成且已可得的比賽建立球員／球隊 lag；悉尼 target 日期與 ESPN 美國賽日不同，不能將同一字串當同一時區。只用最近 10 個合資格球員出賽日（不夠以早前球季補足，並記錄）；出手、命中收縮、休息、對手 pace／防守及 NB 模型均沿 `history_0b.py` 原公式。2025-26 合資格 feature 訓練 B，檢查 fit 收斂；用 `nbinom.sf(X-1, r, r/(r+mu))` 預測 X+。不把當日真實分鐘、得分、DNP 或球隊分數代入預測。
5. 對合成資料測試：改動當日／之後 box 不改當日預測、日期／時區及截點邊界、球員重名轉隊、X+ 與 half-point 等價、配對市場去水、同日群組 bootstrap、缺資料不得默認為零。再依預登記輸出覆蓋、日群組區間及十桶校準；只得 6 個有市場的日子，bootstrap 對少數日的抽樣十分不穩，置信區間不能代表訓練不確定性。

ESPN 本機快取的數據權利及歷史完整性仍未核實；T4 的 snapshot 不代表其 p_final 上游所有輸入均已 point-in-time 核實。即使完成本分析，亦只屬 dev 探索，不能視作 forward 或收益證據。
