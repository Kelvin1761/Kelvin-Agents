# NBA 傷停、盤口、賽程審計（2026-12-26）

本檢查只用合成資料，無連外或讀寫生產資料。以下為現行行為，並非已批准嘅修改；涉及模型輸入、注單或歷史帳，不在本次修改範圍。

| 項 | 資料流及同類入口 | 結果與待量度方案 |
|---|---|---|
| 1 | Sportsbet refresh → featured availability 精確名稱查找 → Featured_Availability.json 永久 withdrawal → tracking/ROI；重跑維持 withdrawal | 合成名稱大小寫變化重現永久誤作廢。任何修正會改未來及重算歷史帳：用凍結 21:00 pick、賽前快照離線比較現行與唯一身份匹配，報變動注數、ROI、同名歧義及缺失；禁止回寫歷史，先由總指揮判斷。 |
| 2 | ESPN 兩日 scoreboard → load_espn_schedule 的 tags/reachable → Sportsbet run 白名單 → odds 檔 → 模型；required-tag 另一路 | 合成 partial 結果證實 helper 丟棄 reachable；未實測整個 run 寫檔。修正失敗處理會改可取得的盤口及推薦，需比較完整、半失敗、全失敗、空賽程、重試及 required-tag 各情境的檔案與下游腿、概率和缺場；不可把無比賽誤判為故障。 |
| 3 | scoreboard 經 schedule urllib 或 extractor requests；後者錯誤回空；其他 ESPN HTTP 共用節流／熔斷；手動和重試共用入口 | 已用 timeout 與正常空回應證實 extractor 難以區分。裸請求繞過共用節流屬源碼事實；未模擬實際 breaker。更換路徑及錯誤語意會改資料供應，需離線注入 403、429、timeout、半份賽程、正常空回應與重試，比較 package、模型及完成率。另 extractor.fetch_team_injuries 明確傳 requests.get，亦應納入同類入口檢查。 |
| 4 | 賽前 HTML → group API 抓取跨開賽 → traverse 解析及 odds 輸出；scheduler 精選有獨立時間閘；protected tags 另作保護 | 合成開始時間已過、仍有 HTML 盤口，重現 skipped_live 同時輸出快照；尚未直接模擬 HTML 賽前、API 完成跨界或完整寫檔。保留舊盤會改模型輸入，需測試開賽前、剛到、過後、缺時間、重跑及 required/protected tags，離線比較模型和注單。 |
| 5 | 手動 --game → 賽程 tag 別名及子字串匹配 → 抽取 package；stats 預載另用 canonical_game_tag | 從現行判斷式合成重現短字串 BOS 命中 BOS_LAL；未完整執行 CLI。錯場更正會改模型輸入，需離線對完整 tag、ESPN 別名、短字串、衝突同缺場比較所選 game 和 package。 |
| 6 | roster response → 球員清單；第二個 roster response → InjuryMap → apply_availability；手動 refresh 再獨立抓 | 合成兩份名單有差異會令舊球員標為 Not On Verified Roster，影響入分；未量化發生頻率。需用同一模擬來源比對兩次抓取與單次快照，涵蓋交易、傷停、缺欄、正常名單、刷新及重試，量度 usage、概率及推薦差別。 |
| 7 | CLI 未指定日期及解析失敗 fallback 用機器本地時間；metadata extracted_at 同樣 naive；排程一般明傳日期 | 源碼證實無時區；尚未模擬跨時區或整條 CLI，發生頻率未知。改預設日期會改抽取賽日及模型輸入；應用固定 UTC 時刻測 Sydney 夏令、冬令、午夜邊界、明傳日期、無效日期與重跑，離線比較選場及 package。 |
| 8 | identity 的 player_name_key 用於 roster/傷停；availability_name_key 用於警告；研究 context 的 injury-out 分類另行判斷 | 合成 suffix／倒序鍵及 Suspended 分類可不一致；研究分類未必與 live 判斷用途相同，不可假設必須等同。統一會改傷停配對、usage 或研究歷史；要離線量化名稱歧義、同名 suffix、傷停分類與模型輸出，並釐清研究語義。 |

新增測試記錄現況，故刻意斷言已觀察風險，並非修復後應維持的規格。未掃真實歷史、未用 holdout，亦無聲稱任何修法已改善表現。正式改動需先制定不可變歷史及回歸評估方案，遵守模型及發佈閘。

## 補充離線覆核

- #1 使用符合產生器合約嘅完整雙邊盤，仍重現名稱大小寫變化造成永久作廢。
- #2 直接跑 `run()`：半份賽程回成功並只輸出白名單一場；兩頁失敗時亦回成功並輸出兩場。正常 orchestrator 另有完整賽程閘，但直接入口仍受影響。
- #3 模擬熔斷有效時，schedule 照發兩次模擬請求、extractor 一次，均無查 breaker。
- #4 HTML 賽前抓取，group API 剛好開波完成：仍輸出 HTML 雙邊盤，捕捉時間等於開波；完整寫檔未模擬。
- #5 執行 extractor 主流程，短字串 LA 隨兩場賽程排序選中不同場。orchestrator 同樣有鬆散配對，源碼已確認但未完整模擬。重複縮寫表已由共用 `TEAM_ALIASES` 反轉產生，測試確認原有映射完全相同。
- #6 模擬 extract_single_game 兩次名單抓取結果矛盾，舊球員標為 Not On Verified Roster；真實發生頻率未知。
- #7 固定 UTC 2026-06-30 14:30、系統本地為 UTC 時，悉尼已 7 月 1 日，但 CLI 查 6 月 29／30 日，無效日期 fallback 用 2025-26。預設日期及球季仍保留待評估；metadata 改為帶悉尼時區，固定時鐘測試涵蓋冬夏令；現有研究時間解析器支援帶時區時間，歷史不回寫。

上表中「未實測」與「未模擬」如同以上補充有衝突，以補充為準。另需在總指揮評估時將 orchestrator 手動選場、重試、空賽程、缺值及同名碰撞一併納入，並比較正確輸入不被誤拒。
