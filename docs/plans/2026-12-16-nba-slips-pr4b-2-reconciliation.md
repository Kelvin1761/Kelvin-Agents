# NBA PR4b-2 獨立結算對帳（2026-12-16）

12/02–12/15 逐日獨立 dry-run（重用同一份唯讀 tracking 匯出，臨時 ledger）。Bet Return 以已驗證 market ledger 腿結果比較 state／actual；缺比較欄位列差異。Featured 雙方 void 只比較單狀態及盈虧，保留獨立 actual。資料不完整不可當通過。

| 賽日 | 狀態 | 差異數 | 不完整原因 |
|---|---|---:|---|
| 2026-12-02 | different | 1 | — |
| 2026-12-03 | different | 4 | — |
| 2026-12-04 | matched | 0 | — |
| 2026-12-05 | matched | 0 | — |
| 2026-12-06 | matched | 0 | — |
| 2026-12-07 | incomplete | 0 | ladbrokes incomplete game LAC_MIN: FileNotFoundError: [Errno 2] No such file or directory: '/Users/imac/wongchoi-scheduler/2026-12-07 NBA Analysis/Ladbrokes_Odds_LAC_MIN.json' |
| 2026-12-08 | matched | 0 | — |
| 2026-12-09 | matched | 0 | — |
| 2026-12-10 | incomplete | 0 | market ledger source missing for day；tracking source missing for day；ladbrokes source not scanned for day；ladbrokes source files missing for day；ladbrokes production snapshot unavailable；ladbrokes expected games unavailable；Bet Return frozen card missing；results brief missing |
| 2026-12-11 | incomplete | 1 | ladbrokes incomplete game HOU_LAC: FileNotFoundError: [Errno 2] No such file or directory: '/Users/imac/wongchoi-scheduler/2026-12-11 NBA Analysis/Ladbrokes_Odds_HOU_LAC.json' |
| 2026-12-12 | matched | 0 | — |
| 2026-12-13 | matched | 0 | — |
| 2026-12-14 | incomplete | 0 | ladbrokes incomplete game LAC_SAS: FileNotFoundError: [Errno 2] No such file or directory: '/Users/imac/wongchoi-scheduler/2026-12-14 NBA Analysis/Ladbrokes_Odds_LAC_SAS.json' |
| 2026-12-15 | incomplete | 0 | ladbrokes source files missing for day；ladbrokes incomplete game ATL_PHX: missing valid SGM result；ladbrokes incomplete game BKN_DET: missing valid SGM result；ladbrokes incomplete game GSW_MEM: missing valid SGM result；ladbrokes incomplete game MIA_CHI: missing valid SGM result；ladbrokes incomplete game MIL_DAL: missing valid SGM result；ladbrokes incomplete game MIN_UTA: missing valid SGM result；ladbrokes incomplete game NOP_LAL: missing valid SGM result；ladbrokes incomplete game NYK_HOU: missing valid SGM result；ladbrokes incomplete game PHI_ORL: missing valid SGM result；ladbrokes incomplete game TOR_CHA: missing valid SGM result；ladbrokes incomplete game WAS_BOS: missing valid SGM result |

## 欄位差異

- 12/02：SGM MEM_PHI 第一腿 actual 7 → 6。
- 12/03：SGM NYK_MIL 單及第一腿 void → pending；TOR_SAS 第一腿 void → pending；另有策略總數差異。現存賽果缺兩位球員，不能當 DNP。
- 12/11：Ladbrokes CHI_ORL 第三腿 actual 12 → 11。

覆核確認上述 actual 差異源於證據版本不同；雙方 void 的 featured 不再比較 actual。incomplete 表示來源缺失，matched 只涵蓋可比較注單。

## 2026-12-03 NYK_MIL：證據版本變更

SGM `35dea9fce4f82dacbab0adfe25434d4dbc7887583b73b82b95ed8746946a89df`：舊帳 `void`，新計算 `pending`；盈虧均為 null。Karl-Anthony Towns 助攻 4+：現存 Results_Brief_2026-12-02.json 無該球員，無法確認 DNP；Kyle Kuzma 得分 23，10+ 中。

舊帳該腿記錄 0 分鐘、VOID_DNP，賽果 SHA256 `002f91a348f5328748b927c8cd93a0e2a972c717e9796df9889bbb4f16bfebf9`，結算時間 2026-12-03T03:46:31.158970+00:00；現存檔 SHA256 `f1ee87e47501191be9fe857805f9452b26e07b19d92c3a09b8062f7b948f6ac4`。兩份證據不同，未找到舊 SHA 對應原檔前不能判舊帳錯或新邏輯錯，交總指揮判。新邏輯不以缺席 box score 當 DNP。


**證據版本變更：Results_Brief 賽後被改寫，舊 SHA 原檔搵唔到。** 不判舊帳錯；證據保存修復另開，唔屬本 PR。

12/03 另有整體策略總數差異，源於新舊結算結果不同。其他 incomplete 詳見上表；matched 只涵蓋現有可比較注單，不能證明缺失策略一致。
