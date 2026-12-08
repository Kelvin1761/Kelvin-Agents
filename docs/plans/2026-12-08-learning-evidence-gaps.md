# Learning evidence：賽前封存缺口（2026-12-08）

全部只適用於往後新快照（forward-only）；不可用事後資料補寫舊快照。`decision_at` 定義為快照 `created_at`：發佈決策就是該份封存快照。manifest 雜湊只證明檔案一致，獨立 `observed_at` 留待 PR2b，不能視作已驗證真實封存時間。

- AU：writer 尚未封存以下完整格式，現有快照維持拒收。同一 manifest 需封存 `Race_Schedule.json`（`meeting`、完整 `races` 字典，場次字串對 `scheduled`／`cancelled`）、`Race_Start_Times.json`（同一 `meeting`，`races` 包含全部 scheduled 場次及附時區 ISO 時間）和 Logic；取消場不計入截止。manifest 內每個 Logic 場次都要在賽程內。缺時間不可用 11:30 代替。
- HKJC：同一 manifest 封存首場及目標場排位表，包含場次、日期、地點和唯一開跑時間，連同含 `race_analysis.race_number` 的目標場 Logic。首場時間用作整個賽日截止。
- NBA：writer 尚未封存以下時間檔，現有快照維持拒收。同一 manifest 需封存 `NBA_Tip_Offs.json`：`date` 及 `games`，每場記 `date`、`away`、`home`、`away_abbr`、`home_abbr`、`event_id`、附時區 `start`；球隊縮寫按客隊_主隊構成 game tag。sidecar 日期、主客隊、Sportsbet 賽事 ID 和 manifest game tags 須一致。sidecar 往後攜帶來源的 `captured_at_utc`；無時區舊欄位不可估時區。`picked` 暫無獨立封存，仍不支援。
- 網球：建立賽前 append-only `prop_versions`，封存實體鍵、盤口、模型值、價格、擷取及決策時間和開賽時間，並有可獨立核實的封存／觀察時間；現階段全部拒收。
