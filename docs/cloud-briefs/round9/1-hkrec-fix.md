# 第九輪：1-hkrec-fix

由最新 origin/main開工，分支名用 `claude-cloud-1-hkrec-fix-20261226`（講明續做就照推返原分支）。唔開 release、唔 push main、唔判決。每項有會捉到佢嘅測試，只跑相關測試。做完一份就 push 同更新狀態檔。

續做 `claude-cloud-hk-receipt-20261226`。以下係第二輪獨立覆核，高同中全部要修，低順手修；Benter 正式協議照舊唔改。

## 覆核結論

**有 4 項高、4 項中、2 項低風險，建議修正後再發佈。** 舊 Benter 封印逐匹重驗成功，但切換日後嘅發佈、顯示同部分 forward 有缺口。

已覆核 `b2bdccfdc...b2a8a22cd` 全部 28 個改動檔案，對照第七輪工作單及本機已發佈紀錄。

## 高風險

**H1｜收據寫入失敗，正式覆盤仍可能當舊版本係最後成功版本**

`hkjc_daily_schedule.py:1856–1863`、`hkjc_publication_receipt.py:159–178`

11 點 A 成功上板有收據，12 點 B 成功上板但寫收據失敗，13 點開跑前重試未成功。排程正確回傳 `EXIT_TEMPORARY`，但 selector 只見到 A，正式覆盤、校準、forward 照計 A。實際最後上板係 B。

設計文件已承認呢個限制。建議部署前先持久化待核實紀錄，部署成功後完成收據。較新部署未核實時，正式 selector 必須拒絕判定。

**H2｜切換後首次部署攞唔到自己嘅快照，重評亦可能讀上一版**

`generate_static.py:542–575,592–594`、`hkjc_shadow_monitor.py:86–91`、`hkjc_daily_schedule.py:1848–1865`

砌 dashboard 時已經用收據版 selector，但今次收據要部署完成先寫。首次部署冇快照，重評就攞上次已發佈快照。新舊分數唔同時，`ticket_display.py:140–145` 會拒絕，連「校準樣本不足」都顯示唔到。L200C 亦係部署後先封印，今次板讀唔到。

已用 12-26 真場次喺記憶體模擬切換，首次讀取確實拋 `RuntimeError`。建議砌板明確傳入今次待部署嘅 immutable snapshot，正式覆盤繼續要求收據。

**H3｜舊 dashboard 完整快取仍保留跨版本機率**

`generate_static.py:631–680,734–740`、`ticket_display.py:373–382`

`needs()` 只檢查組合資料完整性同時間，冇檢查有效模型 ID。舊 ticket 已齊就完全唔重建，新加嘅清除邏輯冇機會執行。另外 `stored` 仍可優先採用分拆前嘅舊校準。

已用 12-26 真 dashboard 資料、模擬開跑前時間執行 `_upgrade_open_projections`。11 場全部係混合，11 場舊組合、147 匹舊機率全部保留，仍標基礎版本、217 場／22 日校準。

**H4｜收據未真正綁定部署嘅評分內容**

`hkjc_publication_receipt.py:82–112,121–129`

部署前後核對目錄 hash，加上部署 JSON digest，只證明兩邊各自完整。JSON 內容只驗場號同有馬，冇逐匹對照身份、分數及排名。

已用真場次 JSON 喺記憶體將第一匹馬分數改成 `-99`，重新計正確 payload digest，`_deployed_digest()` 仍接受。未證實生產曾發生錯版。建議加入逐場、逐匹綁定驗證。

## 中風險

**M1｜一日冇收據可以卡死退出馬 forward**

`hkjc_scratched_starts_forward.py:18–26`、`hkjc_forward_tracker.py:1412–1434`

`collect()` 冇逐日處理 `_prerace_snapshot()` 嘅 `RuntimeError`。任何一個有賽果但冇合資格收據嘅賽日，都會令全段評估失敗，以後每次重跑再撞同一日。已用 12-23 真場次模擬重現。應逐日記入 `excluded`，保留其他合資格賽日。

**M2｜冇收據時，賽果入庫失敗仍報成功兼停止重試**

`hkjc_daily_schedule.py:1190–1196,2241–2242,2392–2399,2564–2570`

`store_meeting_results()` 會將例外轉成 `stored.status=failed`，新分支冇檢查就寫 `review_unverified`、通知「賽果已照入庫」，最後可以回傳 `succeeded`。之後 pending 永久跳過。段速更新、dashboard 收尾亦冇經正常完成路徑。應分開覆盤不可核實同賽果入庫狀態。

**M3｜組合對照有機會開跑後先封印**

`hkjc_exotic_shadow.py:699–702,718–757,795–800`

只喺收集歷史及擬合前檢查時間。假設 12:59:50 開始、13:00 開跑、13:00:15 完成擬合，仍會寫出開跑後嘅 `sealed_at`。改成部署後先封令時間更緊。屬靜態確認嘅風險，未證實真場發生。落盤前要再次核對截止時間。

**M4｜退出馬對照仍接受分拆前舊校準**

`hkjc_scratched_shadow.py:120–126,181–185`

只核對頂層 `model_id`，冇好似 `model_prob_display.py:45–46` 拒絕缺少 `blended` 嘅舊檔。上線後未重 fit，或者重 fit 失敗，純引擎仍可用混入 9 場混合分嘅舊 `beta_win` 封印。建議共用校準版本驗證。

## 低風險

- **L1** `hkjc_daily_schedule.py:2268–2269`，`run_id` 係即場新建 UUID，冇綁定中央 run manifest，日後難以直接對帳。
- **L2** `model_probability.py:327–340`，先經 selector 揀快照，再讀一次 `last_published()` 只取時間。如果兩次之間有新收據，可能將 A 嘅分數配 B 嘅發佈時間。未重現競態，建議同一次選擇回傳完整資料。

## 已核實相容性

| 項目 | 結果 |
|---|---|
| WIN v2 舊封印 | 20 場、256 個 `f`，最大絕對差 **0** |
| PLA v1 舊封印 | 17 場、216 個 `f`，最大絕對差 **0** |
| 今季已發佈樣本 | 295 場，現行純引擎 208、混合 9、其他舊版本 78 |
| 混合撤回監察 | 12-23 保留 8 場，拒絕 1 場 |
| 切換前後 selector | 記憶體模擬下，reflector、shadow monitor、校準揀中同一份有收據快照，建立及發佈時間分開 |
| 程式結構 | 24 個改動 Python 檔 AST 解析成功，`git diff --check` 冇報問題 |

舊封印重算有核對 manifest、Logic hash 同逐匹 `f`。未跑完整結算 evaluator、會寫檔嘅單元測試、`檢查.sh`、實際部署或排程。

## 要總指揮判斷

Benter 正式 WIN／PLA 仍然沿用基礎版本，舊帳可以重驗，但新封印仍會混合兩種模型。預覽已經分拆基本面往績，正式封印未分拆。呢點符合今次保留已登記口徑嘅決定，仍需同 I281 一齊處理新協議、切換日及 tracker key。

**改動檔案零。** 全程只讀，冇接觸 holdout，冇發訊息或執行排程。

FIX