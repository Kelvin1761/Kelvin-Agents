# HKJC 組合彩池：離線派彩與賠率探測（2026-12-16）

只用 Benter dev 結果的日期／場號作清單（2020-09-06 至 2024-07-14，共 3,323 場），並只讀外置碟 `hkjc-history/raw/results` 對應 gzip HTML。沒有讀 holdout、沒有補抓。派彩僅供結算及評估，不是模型輸入。JSON 逐場保留各組原文、每 HK$10 派彩數值及原始派彩文字；沒有數字的狀態為 null。三T記於公布該派彩的場次，斜線保留各關組合。

| 季度 | 清單場數 | 有 HTML／獨贏／位置／Q／單T／三重彩 | QP | 三T 正獎 | 三T 安慰獎 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2020–21 | 835 | 835 | 832 | 55 | 88 |
| 2021–22 | 836 | 836 | 832 | 52 | 88 |
| 2022–23 | 829 | 829 | 821 | 51 | 87 |
| 2023–24 | 823 | 81 | 77 | 5 | 9 |
| 總數 | 3,323 | 2,581 | 2,562 | 163 | 272 |

數字是出現該彩池列的場數，QP 缺列不代表一定缺資料（有些場次可能不設池）；三T只在相關關次公布，不能把全場數視為應有分母。設計文件估 QP 2,557，今次按表格彩池列算出 2,562，差異未查明。缺 HTML 742 場全在末季；逐場列表、解析錯誤及分季數字見下述 completeness JSON，解析失敗 0。結果只覆蓋預先指定 dev 清單，不能推斷其他日期完整率。

產出及清單存於 `/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/hkjc-exotics-20261216/`：`hkjc-exotic-dividends.json`、`hkjc-exotic-completeness.json`、`hkjc-exotics-dev-manifest.jsonl`。執行環境不可寫正式資料根，因此尚未放入 HK_Racing/HKJC_Sections；由總指揮審核後決定匯入。重跑：

```sh
python3 .agents/skills/hkjc_racing/hkjc_race_extractor/scripts/hkjc_exotic_dividends.py --manifest '<dev JSONL>' --source '<hkjc-history/raw/results>' --output '<output JSON>' --report '<report JSON>'
```

## GraphQL 唯讀探測

現有 `hkjc_odds_capture.py` 的白名單查詢接受 `oddsTypes: [OddsType]`，但程式與現有 fixture 只證實 WIN、PLA；未能由 fixture／註解證實 QIN、QPL、TRI、TCE 支援或全量。查詢欄位包括 pool 狀態、更新時間、leg、`oddsNodes` 的 `combString`、`oddsValue`、`hotFavourite`、`oddsDropValue`、`bankerOdds`；未證實組合池實際返回相同欄位或池額。

本地 2026-12-16 18:30 悉尼時間快照顯示 HV 第 1 場 WIN／PLA 開售；按上限只嘗試一次該場 QIN＋QPL 請求，DNS 失敗（`nodename nor servname provided, or not known`），未收到 payload，未改 capture 或排程。不能確認 API 支援或量到流量。

14 匹理論組合：QIN／QPL 各 91、TRI 364、TCE 2,184。以現有 WIN／PLA fixture node 緊湊 JSON 平均約 92 bytes 作粗略類比，分別約 8.2／8.2／32.6／196 KiB，未計組合字串增長、外層結構及壓縮，亦未驗證組合池結構；設計文檔約 9／9／36／216 KB 僅供規劃，不能當實測。

建議下次可連線賽日先單場驗證 QIN／QPL 狀態、節點數、更新時間、原始及壓縮大小；再評估 TRI／TCE 與池額。先試 T−10 最後有效開售快照，記錄擷取時間和來源更新時間、明確限制過舊資料；再以少量前後快照量更新及滑價，頻率待實測後決定。採獨立追加式壓縮快照、保留原始值與狀態、避免覆蓋及接入模型，容量和保留期待實測決定。缺失歷史派彩是否補抓由總指揮決定。

## Opus 補做真請求（2026-12-16 15:46 HKT，跑馬地第 1 場，一次）
`oddsTypes=["QIN","QPL"]`、`raceNo=1`：GraphQL 正常（冇 errors），回應 13,274 bytes。兩個池 `START_SELL`，各 66 組（12 匹 = C(12,2)），每組 `combString`（例 `02,05`）、`oddsValue`（Q 11、QP 4.2）、`hotFavourite`、`oddsDropValue`；池有 `lastUpdateTime`／`oddsLastUpdateTime`（秒級）。即係 Q＋QP 每場約 13KB，全日 9–11 場約 120–150KB／次快照，現有半小時一次抓價加入 Q／QP 負擔細。TRI／TCE 未試（下一步要時再試一次）。
