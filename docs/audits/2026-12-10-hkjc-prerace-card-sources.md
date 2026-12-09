# HKJC 歷史賽前排位表來源初查（2026-12-10）

**結論：未找到可證明抓取於開跑前的 dev 排位表及負磅，亦未能核實官方舊網址是否仍保存。不能據此補齊四季，也不能推論官方或其他存檔不存在。** 此為受網絡及搜尋範圍限制的初查，不是完整覆蓋普查。沒有讀取 2024-08 以後的 HKJC 賽果。

## 官方來源

| 來源 | 格式及已知內容 | 歷史深度、退出／後補、時間性 | dev 可用性 |
|---|---|---|---|
| [舊 RaceCard.aspx](https://racing.hkjc.com/racing/information/Chinese/Racing/RaceCard.aspx?RaceDate=2020/09/06&Racecourse=ST&RaceNo=1) | HTML，接受日期、場地、場次的候選網址 | 2020-09-06、2024-07-14 均未能連線；最舊日期、退出馬及負磅版本未知 | 未證實 |
| [現行 RaceCard](https://racing.hkjc.com/en-us/local/information/racecard) | HTML；現行頁有 Wt.、後備馬 | 搜尋索引顯示現行頁；兩個 dev 日期直接下載因 DNS 失敗；最舊日期及舊版本未知。頁面可能更新，不能假設下載時內容就是賽前版本 | 未證實 |
| [節目 PDF](https://racing.hkjc.com/racing/content/PDF/RaceCard/20260621_starter_all.pdf) | PDF；官方說明 Weight 為讓磅，並標示預計超磅；有退出代碼說明 | 現行檔案格式不能證明四季保留或每次下載的版本時間；兩個 dev 中文 PDF 候選網址均未連線，退出／後補內容未核實 | 未證實 |
| [宣佈出賽馬匹](https://racing.hkjc.com/racing/info/mcs/English/List/dstr) | 官方索引列有發佈時間；[個別文件](https://racing.hkjc.com/Racing/Info/MCS/English/racing/prerace/dstr/20261129_S30000_S_DSTR.xml.zip) 的索引顯示退出和後補頂上；XML/ZIP 候選路徑 | 兩個 dev 日期候選網址均未連線；歷史深度、負磅及是否保留每次修訂未知。索引發佈時間與實際文件版本仍須逐份核對 | 未證實 |
| 退出／後補公告、負磅表、賽事資料 | 後補規則見 [2021–22 官方賽事規例](https://racing.hkjc.com/racing/english/racing-info/rules_pdf/2021-22/instr.pdf)；尚未定位可按 dev 日期抓取的獨立公告及負磅歷史檔 | 深度、格式、退出完整性及截點未知 | 未測，不能當成不存在 |

官方現行資料及規例只用於了解格式；不是 dev 樣本或賽前快照證據。最舊可取得日期全部**未知**，不能以搜尋索引推斷保留期限。

## 兩日測試與限制

選 2020-09-06 ST、2024-07-14 ST，每日測舊 HTML、現行 HTML、`YYYYMMDD_starter_all_chi.pdf`、`YYYYMMDD_ST0000_S_DSTR.xml.zip` 四種候選，順序間隔一秒，共 8 次本機嘗試；全部 DNS `NameResolutionError`，沒有收到網站回應，因此沒有樣本內容或 HTTP 狀態。`/private/tmp/terra-precard/` 已建立但沒有樣本。另以網頁工具開舊 HTML、PDF、DSTR 六個候選，均返回工具無法存取，不能視作 404。未遇驗證頁，沒有繞過。獨立公告及負磅表未定位，故未完成每來源兩日測試。

## 本地盤點

只按路徑／檔名尋找 dev 日期及 `racecard`、`排位表`、`starter.*pdf`、`dstr`；排除 2024-08 後日期目錄，不讀取賽果內容。已掃資料根 `HK_Racing`、外置 `hkjc-history`、`gdrive-export-20261121`、`prediction-snapshots/hkjc` 和 repo HKJC skill；沒有掃完整外置 archive、無日期檔名或壓縮包內容。這方法會漏掉日期只在檔內的快照，亦沒有逐場比對可信開跑時間與抓取時間。

| 賽季 | 既有 dev 場數 | 找到的有日期候選檔 | 已核實抓取早於開跑的真賽前場數 |
|---|---:|---:|---:|
| 2020/21 | 835 | 835 | 0（已核實下限；不代表實際為零） |
| 2021/22 | 836 | 836 | 0（同上） |
| 2022/23 | 829 | 829 | 0（同上） |
| 2023/24 | 823 | 823 | 0（同上） |

候選全在 `hkjc-history/replay_all`，與 [既有審計](2026-12-10-hkjc-dev-pack-coverage.md) 的賽後重建檔相符，不能作賽前證據。其他上述已掃位置沒有帶 dev 日期的匹配檔；repo 的 `racecard_3.txt` 等無可驗證 dev 抓取時間，不能計入。mtime 可被複製、重建或修改，單靠早於開跑也不足以證明抓取時間及原始內容。

## 建議及估算

1. 在有正常 DNS 的授權環境重試以上網址，以及定位獨立退出／後補和負磅公告；逐次保存原始 bytes、URL、HTTP 狀態、伺服器時間、UTC 抓取時間和 SHA-256，尊重網站限制。需要每來源兩個 dev 日，涵蓋確知退出及後補的個案；以原始公告或其他可信記錄驗證，不能以賽果篩選名單。舊內容即使存在，現在抓到亦不能自動證明歷史賽前版本。
2. 對 archive 未掃位置、壓縮包及無日期檔做唯讀索引，逐場用可信抓取紀錄、原始文件版本及開跑時間交叉驗證；分別記錄截點、退出／後補及負磅來源。先得合資格逐場清單才算覆蓋。
3. 現有 `batch_extract.py` 產生現行 RaceCard URL，`extract_starter_pdf.py` 只下載並轉文字後刪 PDF；若來源及歷史版本獲證實，估計 2–4 工程日擴充原始檔封存、元資料、版本去重、後備／退出事件解析與測試；再加 1–3 日做逐場核對及回放接合。只是粗估，未包含官方來源不可用、舊版格式差異及大規模修復。若無可信賽前版本，不應把現時下載或賽果重建當作 as-of 輸入。

## 2026-12-10 Opus 補測（本機有網絡）同結論

- `racing.hkjc.com/racing/information/Chinese/Racing/RaceCard.aspx?RaceDate=2023/01/01…` 302 → `zh-hk/local/information/racecard?…`，頁面顯示「沒有相關資料」；同日 `localresults` 有賽果（名次）。即係**官網只保留當期排位表，唔保留歷史**。
- 出賽表 PDF `racing/content/PDF/RaceCard/<YYYYMMDD>_starter_all_chi.pdf`：2022-01-05、2022-12-31、2023-01-01、2023-01-04 全部 404。
- Wayback（web.archive.org CDX，2020–2024，舊 RaceCard.aspx）：235 個成功快照，其中喺賽日或之前抓嘅只覆蓋 **11 個賽日**（2021-10-31 … 2024-04-28）—— 遠低於 30 賽日門檻。
- **結論**：dev 四季冇可補嘅賽前名單＋負磅來源。HKJC 自學 arm 改為 **forward-only**：只用 live 賽前封存快照（SL-PR4a-1 已有見證鏈）累積同判決，唔做 dev 功效預估（power 報「dev 不可用，forward 盲累積」）。四大模型 HKJC 回放繼續帶「賽果篩馬」已知偏差，報告要列明。
