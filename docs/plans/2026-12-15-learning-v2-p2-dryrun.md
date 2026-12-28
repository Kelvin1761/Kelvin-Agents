# 自學 v2 P2 真資料試跑：未完成

凍結來源：`~/WongChoiData/WongChoiControl/learning/splits/`。HKJC replay pack 寫喺外置碟 `scratch/learning-v2-p2-dryrun/hkjc.dev.json`：352/352 日期、3,323 場，SHA-256 `b4d4b0b81e49ad60cbf07141f3db392c1af258c1f93a6c4819922b3fc8f58c62`；日期齊不代表場次完整或賽前資料來源已核實。模型、結果和功能只是歷史重播，唔係上線依據。

AU log-loss 尺係全語料逐週 walk-forward，冇獨立 holdout 日期。dev_inventory 嘅 AU 截止改為對齊回放資料（到 2026-11-23），唔再要求同 sealed split 一模一樣。研究 pack 110/110 日期、4,213 場，SHA-256 `ae46cff91b01338ef3eaa04d13be7af9cdcf45caee24c3bd56211a98605918c4`，存於同一 scratch。日期齊不代表場次完整或賽前資料來源已核實。

新結構化隊列選取六條（同分 0，以 ID 排序）：AU `HQ-0093a5f1ad168335ebea`、`HQ-0ed06ea3ec6bced7f48b`、`HQ-124f3b96d203e2223170`；HKJC `HQ-0a94b10022ce8ce96093`、`HQ-16fe73ac68d7e6e0b60b`、`HQ-1964882a2c1313b7a2b7`。本機選取試跑完成；全部功效未知、比較規則屬草稿，未有預登記候選模型或 paired losses，不能推斷 underpowered，亦不能產生 p 值、判決或消耗 LORD alpha。現有 LORD 單元測試涵蓋確定 underpowered 不消耗 alpha；本次未進行六條假設嘅全 dev 判決。

**盲測事件**：之前格式檢查讀過 AU 11-20～11-23 回放，冇用嚟評估或擇參。首次 quick 誤指向同一較寬日期 pack，進入 AU 數據合約時已中斷，不能排除亦有讀取該段。盲態影響由總指揮判斷。

## Colab 命令（未執行；目前未具備輸入）

只有待獨立審查、預登記、檢查 PIT 與完整性，並產出 dev-only paired losses `pairs.json` 後，才可由 Opus 檢查並運行以下命令；這個只是既有 paired bootstrap 的運算，不會從 pack 構建候選或寫 LORD，不代表正式判決。`pairs.json` 每列需有唯一 `id`、`date`、`baseline_loss`、`candidate_loss`；截至日期按所用凍結 split 核實。以下示 HKJC：

```bash
S='/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/learning-v2-p2-dryrun'
python3 .agents/scripts/colab_job.py run \
  --script .agents/skills/shared_wong_choi/colab_paired_job.py \
  --repo-bundle .agents/skills/shared_wong_choi/day_bootstrap.py \
  --input "$S/pairs.json" --holdout-after 2024-07-31 --gpu none --timeout 3600 \
  --output "/content/paired-results.json:$S/paired-results.json" \
  --title 'HKJC preregistered dev paired calculation'
```

該命令和雲端上傳尚未測試；不得使用 holdout、未審核 pack 或臆造 paired losses。

## 2026-12-15 第六片：草稿及輸入核查，判決受阻

六條完整草稿已在 `scratch/learning-v2-p1/hypothesis_queue.jsonl` 找到；方法已依 Opus 指示更新。逐行檢查已產生的 dev pack：AU 40,409 行的 `trip_change_from_runs` 均不存在，兩條速度假設的 `timing_same_dist_600m_speed` 亦全無；第三條的 `days_since_last` 有 38,321 行。HKJC 40,036 行均沒有檔位／檔位段，雖然 field、venue、distance 均存在。已抽看兩個原始 replay 的首筆記錄，亦無以上所需欄位；未核查原始 replay 全部記錄是否有其他欄位。馬號或 draw_score 不能代替檔位。引擎既有 `rail_draw_context._draw_group` 可處理真實檔位，但 pack 無檔位供其使用。

| 假設 | n_races | n_subgroup_runners | power | Δ | 95% CI | p | LORD |
|---|---:|---:|---:|---:|---|---:|---|
| HQ-0093a5f1ad168335ebea | — | — | — | — | — | — | blocked |
| HQ-0ed06ea3ec6bced7f48b | — | — | — | — | — | — | blocked |
| HQ-124f3b96d203e2223170 | — | — | — | — | — | — | blocked |
| HQ-0a94b10022ce8ce96093 | — | — | — | — | — | — | blocked |
| HQ-16fe73ac68d7e6e0b60b | — | — | — | — | — | — | blocked |
| HQ-1964882a2c1313b7a2b7 | — | — | — | — | — | — | blocked |

`judgements.json` 寫在同一 dryrun scratch，保留逐欄覆蓋數；全部 null 是未知，不是零。未跑 baseline walk-forward、模擬功效或統計判決，相應新流程仍待實作及測試；舊 `colab_job.paired_bootstrap` 的 p 值定義與本次預登記不同，不能直接用。沒有消耗 LORD alpha。須找回可核實賽前來源和連接鍵，重建 dev pack 後再試；資料完整性與 PIT 仍未核實。

相關 pytest 12 passed。`./檢查.sh --quick` 使用空資料根以避免讀入非 dev 資料，ruff、golden、說明檢查通過；兩項數據合約因無資料跳過，不能視作已通過。

## 2026-12-15 第七片：重建及研究試算

兩份新檔與舊檔並存於 `scratch/learning-v2-p2-dryrun/`：AU `au.p2g.dev.json`，110 日／4,213 場，SHA-256 `ed7ec2631276f59034ec503eec4184301c6f669a43fa51154f60a03a5ce46cea`；HKJC `hkjc.p2g.dev.json`，352 日／3,323 場，SHA-256 `eee607252cf832ec702e910514a2b8d8c468b658f2890428b0c7074799ef7eb6`。HKJC 截 2024-07-31、AU 截 2026-11-23；未打開 holdout。HKJC 由本機官方歷史賽果按日期、場次、馬號及名次配檔位，引擎 `_draw_group` 轉換，30,861／40,036 馬次配到；其餘未知。AU Formguide 排除試閘、同日及未來紀錄，以最近正式賽事及引擎 `trip_change_from_runs` 算路程變化，38,383／40,409 馬次有紀錄；空字串是引擎的未達大幅轉程門檻，不等同缺值。`stage` 對應 `prep_stage`。AU 兩個 timing 欄在 replay 未有，`timing_same_dist_600m_speed` 的現有引擎摘要本身亦固定為 None；Formguide／timing 其他來源仍需調查。資料完整性與賽前可取得性尚未獨立證實，缺值會影響子組和估計，以下不是正式判決。

按 priority／ID 排序，揀欄位可計且至少兩個評分日有子組的前三條；以純模型 walk-forward 作 baseline，候選固定傾側，模擬 200 次、bootstrap 2,000 次。結果存 `judgements.p2g.json`，沒有寫正式帳本。

| 假設 | n_races | 子組馬次 | power | Δ | 95% CI | p | LORD |
|---|---:|---:|---:|---:|---|---:|---|
| HQ-124f3b96d203e2223170 | 130 | 154 | 0.050 | -0.00118 | [-0.00610, 0.00414] | 0.319 | underpowered |
| HQ-154b0fd1422d0261c11a | 15 | 15 | 0.005 | 0.00107 | [-0.01220, 0.00880] | 0.649 | underpowered |
| HQ-3ed8697ed8371c1c96ec | 130 | 154 | 0.030 | 0.00190 | [-0.00291, 0.00639] | 0.792 | underpowered |
| HQ-0a94b10022ce8ce96093 | 344 | 719 | 0.075 | -0.00053 | [-0.00496, 0.00400] | 0.399 | underpowered |
| HQ-16fe73ac68d7e6e0b60b | 343 | 689 | 0.045 | -0.00045 | [-0.00503, 0.00390] | 0.419 | underpowered |
| HQ-1964882a2c1313b7a2b7 | 397 | 798 | 0.085 | -0.00299 | [-0.00617, 0.00048] | 0.0445 | underpowered |

六條功效均低於 0.5，LORD 時間及 alpha 沒有推進；p 值不能作通過結論。共用歷史資料及 bootstrap p 值下，LORD++ 不保證 5% FDR。六條均遠少於單條十分鐘，毋須 Colab。合成測試覆蓋已知傾側、null p 分佈的粗略校準及不扣 alpha，但不能證明所有資料條件下統計有效。HKJC 檔位以賽果表回填，雖本身為賽前資訊，歷史連接與快照仍須獨立審核；缺失不能當作已知不屬子組而作正式裁決。

### 自學嘅自學

工廠生成多樣性不足：HKJC 60 條全部使用檔位段，AU 48 條全部使用備戰階段×距離變化；列入 P2.5 meta-learning 修正，本片未更改工廠輸出。

## 2026-12-15 Astra FIX 重跑（研究用途）

HKJC 以頂層日期作 dev 邊界，嵌套日期不符的場次剔除計數；本次 0 場。AU 上仗按試閘旗標及班別／類型剔除有獎金試閘。新 AU pack `au.p2fix.dev.json`：110 日、4,213 場，SHA-256 `b9c78f3526a70274e801f3b1eebbed99ca3e45f6eccf6e5321d9db647f9cae80`；HKJC `hkjc.p2fix-final.dev.json`：352 日、3,323 場，SHA-256 `aec9346a568d333c7e7ef1a410f36c1766cb4a1ee6c0d3c64e98a6f124590eea`。資料完整性與 PIT 仍未確認。

選馬限制賽前目錄白名單（另容許 ability／raw）；名次只用來計 loss。兩個 paired bootstrap 均用 Δ*≥0 比例加有限次數修正；功效模擬用當次 LORD α，按解析度增 bootstrap 至最多 50,000，不能達到則記 `alpha_below_resolution`、不扣 alpha。LORD 實際扣 alpha 的測試記正規化假設指紋；重複指紋拒絕，檔案記帳介面在同一鎖內讀、查重、原子替換。研究試算使用本機記憶體狀態，沒有寫正式帳本。underpowered 不推進時間。

固定原六條、每條模擬 200 次、bootstrap 2,000 次，α 均為 0.0125；結果 `judgements.p2fix.json`：

| 假設 | 場數 | 子組馬次 | 功效 | Δ | 95% CI | p | LORD |
|---|---:|---:|---:|---:|---|---:|---|
| HQ-124f3b96d203e2223170 | 130 | 154 | 0.025 | -0.00118 | [-0.00610, 0.00414] | 0.319 | underpowered |
| HQ-154b0fd1422d0261c11a | 15 | 15 | 0.000 | 0.00107 | [-0.01220, 0.00880] | 0.649 | underpowered |
| HQ-3ed8697ed8371c1c96ec | 130 | 154 | 0.020 | 0.00190 | [-0.00291, 0.00639] | 0.792 | underpowered |
| HQ-0a94b10022ce8ce96093 | 344 | 719 | 0.035 | -0.00053 | [-0.00496, 0.00400] | 0.399 | underpowered |
| HQ-16fe73ac68d7e6e0b60b | 343 | 689 | 0.025 | -0.00045 | [-0.00503, 0.00390] | 0.419 | underpowered |
| HQ-1964882a2c1313b7a2b7 | 397 | 798 | 0.050 | -0.00299 | [-0.00617, 0.00048] | 0.0445 | underpowered |

六條均未扣 alpha，並非正式判決；模擬功效只有 200 次，估計有抽樣誤差。共用歷史資料和 bootstrap p 值未建立 LORD++ 所需條件，不能聲稱 5% FDR 有保證。原盲測事件仍待總指揮判斷。

## 盲測事件判斷（Opus，2026-12-15）

AU log-loss 尺係全語料逐週 walk-forward，冇獨立 holdout 日期；格式檢查／quick 讀過 AU 11-20～11-23 回放，冇用嚟擇參、揀假設或設定傾側倍數（倍數 ×1.10／×0.90 喺見數據前已預登記）。判定：唔算 holdout 外洩，AU dev 範圍截 2026-11-23。HKJC holdout（2024-08 之後）全程未開。

## Astra 覆核收尾（Opus，2026-12-15）

三輪：r1 四點、r2 兩點、r3 一點（等值數字指紋 `gt 2`／`gt 2.0`、`op=[]` 拋錯）。r3 屬「不斷出新格式反例」，照規則收窄：寫成規則「指紋入面所有數字以最短十進制正規化，等值數字同一指紋；op 必須係字串」，加 200 例 property test 同非字串 op 測試，由 Opus 拍板，唔開第四輪。剩低假設性情況（例如字串數字 "2" 同數字 2 當唔同假設）接受：兩者選馬行為本身就唔同（字串門檻會被 validate_comparator 拒絕）。

## Score v1（探索性實作，待驗證）

`racing_dev_score_v1` 明確以條件及同場中位數以上的二元組為對象，使用既有純模型 walk-forward，按日合計勝出殘差，Rademacher 符號翻轉估單邊 p；蒙地卡羅次數為 `max(9999, ceil(10/alpha))`，資源上限不足不判。功效規劃使用 0.10、當前 LORD alpha 及資訊量，低於 0.5 或最低樣本不足不推進。舊固定傾側保持原樣，指紋不含規則版本。缺欄場次及無變異場次不計並列明數目。研究試算不可當正式預登記；共用 dev、資料驅動選擇與相依 p 值均令 LORD++ 只屬近似控制，不能保證 5%。真實 pack 模擬及跨家族覆核未完成前不可視為驗證或上線。
