# Tennis C7：TML 身份及 Elo 歷史初步診斷（未完成）

2026-12-10。只讀生產 SQLite，以 SQLite backup API 建立一致性副本：`/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/tennis-c7/production-copy.sqlite`。外置 APFS 已確認掛載；來源約 3,290,734,592 bytes。未寫生產 DB、未碰 holdout，亦未跑 walk-forward。

## 已查證

- `sources/ingest_sackmann.py` 透過 `get_or_create_player`，以 TML provider ID 配對；遇到身份衝突暫停該場。`sources/entity_mapping.py` 亦可能根據同名 canonical 資料與歷史量選擇球員。`sources/identity.py` 的 alias／精確姓名查找沒有以 tour 限制，須留意跨性別同名風險；這是程式風險，不代表已證明實際性別混淆。
- 副本 TML `provider_entities` 有 2,079 個 player ID。取每個 `entity_external_id` 最新非空 TML raw response，共 15 份、49,208 個原始賽事列；逐 winner／loser 按原始 ID 彙集原始名字，有 **153 個 ID 出現多於一個字面姓名**。這不是題目 157 個歧義 ID 的同一個已驗證定義；歷史較早快照、姓名正規化、歧義判準均可能影響數字，未可當成完整分類。
- 多名例子：`KE64` 現有 importer 註解記錄 Toby Samuel／Stefan Kozlov；最新 raw 樣本 `VA25` 有 Valentin Vacherot、Mats Rosenkranz、Taym Al Azmeh，而 `S0H2` 有 Aleksandr Shevchenko／Alexander Shevchenko。前者看似不同人，後者可能只是拼法；兩者均未經獨立來源驗證，不能自動判定改名或同名。
- 樣本 raw 有 age、IOC，但 age 不是已驗證出生日期；`players` 表沒有生日欄。姓名、年齡、國籍及賽事 tour 各自不足以證實身份；國籍亦可能變更。缺生日、同名、改名、跨性別混淆的各類數量尚未核實，不能憑名字相異作因果分類。
- `model/elo_history.py` 原表按 `(player_id, as_of_date, surface)` 用 `INSERT OR IGNORE` 留住首次寫入；現有 `player_elo_history_v2` 是既存 shadow 表，按日保留賽後值，每次重建會清表，並非可供本次覆蓋的新表。程式註解所載 47.9% 指當時生產預測 overall Elo component 對現有語料重算的比例，不是兩次新重建逐行一致率。
- `model/elo_builder.py` 按日期及 source reference 排序，但沒有完整 tie-break；且 builder 會改 `players`、`player_match_history` 和舊 Elo 表。不能直接拿來當只寫新表的隔離重建器。

## 未完成及建議

未建立身份修復表／腳本，未量度身份改變的賽事列，亦未重建 Elo 或量度兩次逐行一致率。未對全部 157 ID 分類；未檢查 tennisdata／heuristic 行之影響。不可據此聲稱改善或可投產。

後續需保存可追溯至 raw response、賽事、原始雙方 ID／名字的逐場證據；以獨立可靠生日、tour／性別及來源身份驗證建立可審計的確定性對照，衝突或證據不足一律標 ambiguous 並隔離，不以姓名及國籍自行合併。先釐清 157 原始清單和範圍，再分別報缺欄與可證實原因（可重疊）；以全排序鍵、固定輸入快照及既有 Elo 公式寫入**另外命名**的隔離表，逐鍵逐值比較兩次輸出、報差異與缺漏。是否進一步使用該研究結果須獨立 B 級覆核及總指揮決定。
