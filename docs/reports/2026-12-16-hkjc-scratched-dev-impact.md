# HKJC 退出不計出賽：dev 量度阻礙與資料排查

## 結論

未完成 baseline（origin/main）對候選的配對回放，故受影響馬匹、頭四變化、Gold／Good 差異與賽日 bootstrap CI、market_ruler 差異全部**未能量度**；不能當作零影響或模型表現證據。沒有讀取 holdout 作本次分析。沒有改評分程式。

## 為何現有回放不能直接量度

- 現用工作樹 HEAD 和本地 origin/main 均為 `18596403c1f031a0e3838a585fe1c7450a114f05`，候選包含未提交的 Facts／Logic 修正。
- 參考的 dev 回放包 `hkjc-1213-fix-20261216/colab` 標記源碼為 `5a8c77ab52d54921db7b2eee02b9e5c5e066b59c`，不是上述 baseline。其 `run_on_colab.py` 對已生成的 `Race_*_Logic.json` 執行 `score_race`，不重新執行本次修改的 Facts 與 skeleton；直接切換兩版程式不能代表修正影響。
- 歷史輸入生成器 `hkjc_history_replay_build.py` 的 `_ran` 先排除所有 W 開頭及 VOID，然後最多輸出七仗。原始馬匹檔雖有退出紀錄，已生成的 formguide 卻不保留大部分這些記錄；因此回放無法重現 live 舊版將退出計作出賽的觸發條件。TNP 等非 W 代碼另須逐一核實，不能假設全部已排除。
- replay profile adapter 把原始 `pos` 轉成整數 `placing`，沒有傳 `placing_raw`；非數字狀態因而流失。單靠替換 Facts／Logic 亦不足以復原完整的退出與已出賽未完成分類。

## 已做的 dev 歷史暴露統計（不是影響估計）

資料僅取上述包內 `horses_dev.jsonl.gz`、`pit_rows_dev.csv.gz`：馬匹存檔每條往績日期檢查不超過 2024-07-31；目標只取 2020-09-01 至 2024-07-31，馬匹編號精確配對，退出日期必須早於目標賽日。退出代碼採候選的 WV、WV-A、WX、WX-A、SCR、WXNR、TNP、VOID。目標資料按每匹參賽紀錄計，場次按日期及 RaceNo 計；未檢驗身份異常、存檔覆蓋、或該退出是否曾出現在當日 live Facts。

| 範圍 | 目標參賽紀錄 | 目標場次 | 曾有退出紀錄的不同馬匹 | 涉及參賽紀錄 | 涉及場次 |
|---|---:|---:|---:|---:|---:|
| 2020/21 dev 首季（至 2021-07-31） | 10,185 | 835 | 257 | 1,902 | 772 |
| dev 四季（至 2024-07-31） | 39,963 | 3,323 | 562 | 6,881 | 2,967 |

存檔可用的往績及輸入生成有截斷，以上只表示存檔中觀察到賽前退出，並不等於候選修正改變的馬匹、分數或場次；同一匹馬可在多場出現。

## 下一步

需在隔離的外置 scratch 重建 dev 四季逐場原始輸入，保留每匹賽前退出及未完成代碼，核對 horse ID、歷史覆蓋、與 live formguide／profile 合併規則，再分別用精確 origin/main 及候選重跑 Facts → skeleton → 同一評分器。需逐場配對、記錄排除與失敗、檢查防洩漏，才可計受影響匹數、頭四、Gold／Good 配對賽日 bootstrap CI 和 market_ruler。使用先前生成的 base.jsonl 直接比較會得出不可靠結論；是否投入重建由總指揮判斷。

## 檢查及日期範圍事故

相關 pytest：19 passed；`./檢查.sh --quick` 通過。**但 quick 內置 HKJC 數據合約檢查，自動讀取 2026-10-25 起最近 60 場（屬禁用的 forward holdout）**；我執行前未確認其資料範圍，違反了不准郁 holdout 的限制。該檢查屬欄位健康，並非 baseline／候選績效比較；沒有將其資料用作上述 dev 統計或模型判決。之後不應再執行會讀取該區間的檢查。
