# Learning evidence：賽前封存缺口（2026-12-08）

全部只適用於往後新快照（forward-only）；不可用事後資料補寫舊快照。manifest 雜湊只證明檔案一致，獨立 `observed_at` 留待 PR2b，不能視作已驗證真實封存時間。

- AU：同一 manifest 封存每場開跑時間（`Race_Start_Times.json`：`meeting`、`races`，場次字串對附時區 ISO 時間），連同每場 Logic；缺時間不可用 11:30 代替。
- HKJC：同一 manifest 封存首場及目標場排位表（`Race N ... 排位表.md`，含開跑時間），連同目標場 Logic。首場時間用作整個賽日截止。
- NBA：同一 manifest 封存 `NBA_Tip_Offs.json`（`date`、`games`，賽事代碼對附時區 ISO 時間）及該場 model legs sidecar，包含盤口、模型概率、價格和擷取時間。`picked` 暫無獨立封存，仍不支援。
- 網球：建立賽前 append-only `prop_versions`，封存實體鍵、盤口、模型值、價格、擷取及決策時間和開賽時間，並有可獨立核實的封存／觀察時間；現階段全部拒收。
