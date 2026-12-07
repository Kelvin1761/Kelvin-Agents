# NBA 重建階段 0 / PTS shadow 骨架（未評估）

## 範圍與時間

設計沒有凍結本次專屬 dev 窗。為避免觸碰任何已知舊 holdout，只使用舊 `nba_rebuild/evaluate.py` 的 dev 終日 2026-10-28 或以前；本機 analysis 資料由 10-21 開始。這是保守子集，**不是**已批准的新重建 dev 定義，其他實驗的保留窗仍須由總指揮核實。完全沒有讀取或計算 holdout。卡日期採用系統既有 target_date：悉尼前一天 21:00，例如 10-28 卡 = 10-27 10:00 UTC。若業務對「當晚」有別的定義，要先修正然後重跑。

`audit.py` 只讀 analysis 快照和 market ledger，按每場選 cutoff 前最新 snapshot；價格必須 captured 和 recorded 均不晚於 cutoff、且早於 tip。傷停只把 sidecar 內 ESPN `availability.meta.availability` 標 verified、又有早於 cutoff 的 `captured_at` 算為可驗證；非有時間戳的原始報告不假設可用。sidecar 同時驗 manifest hash 及 report hash；版本是 schema，prediction model ID 在 smoke 逐腿列出。ID 透過球隊及大小寫不敏感的完全同名在快照 package 一對一配對，沒有模糊配對。已配對 ID 不等於已跨來源證實身份正確。價格分母只包括 ledger 記錄了 `ou_line` 的半分盤；不是整個 Sportsbet 可開盤母體，100% 只指已記錄該類行裏的雙邊比例，不能宣稱全市場 100% 覆蓋。

| 卡日 | 截點有價場 | 截點快照場 | 已驗傷停場 | PTS / REB / AST / 3PM 雙邊半分盤數 | PTS sidecar ID 配對 |
|---|---:|---:|---:|---|---|
| 10-21 | 3 | 0 | 0 | 41 / 39 / 28 / 32 | — |
| 10-22 | 11 | 0 | 0 | 41 / 42 / 29 / 32 | — |
| 10-23 | 2 | 2 | 0 | 28 / 24 / 18 / 24 | 225 / 233 |
| 10-24 | 12 | 0 | 0 | 28 / 26 / 21 / 23 | — |
| 10-25 | 8 | 8 | 8 | 15 / 14 / 12 / 12 | 248 / 260 |
| 10-26 | 7 | 0 | 0 | 48 / 45 / 30 / 37 | — |
| 10-27 | 9 | 9 | 9 | 81 / 76 / 50 / 63 | 759 / 787 |
| 10-28 | 4 | 4 | 4 | 35 / 33 / 25 / 27 | 325 / 336 |

快照存在的 23 場 sidecar 皆通過上述兩層 hash；schema 都是 `nba-market-eval-legs/v1`。已記錄的 PTS OU 行有 317 條去重雙邊半分盤；日內比例分母局限如上。場數以 ledger 已記錄過至少一條截點前價格作分母，並非官方賽程總場數。逐日數據、UTC 截點、各場最新 snapshot 時間範圍及四項盤數見 `audit_dev.json`。snapshot 的 UTC 時間顯示時間範圍，不保證 21:00 恰有新一輪生成。

10-22、10-26 的 ledger 有賽後 DNP，而此方法找不到同日已驗傷停；只可標示為 **已查來源中只有賽後 DNP**，不是證明其他存檔都沒有。10-21、10-23、10-24 同樣沒有已驗傷停，無論有沒有偵測到 DNP，均不可當作可訓練傷停重分配。其餘日期已驗傷停指當時來源可得，不代表其完整或正確。23 場舊 package 全無 `minutes_context.m3_history`；M3 直到之後才推出，不能當作當晚 M3 輸入。

## 程式與限制

- `shadow.py` 三 arm 共用顯式提供的 M3 分鐘及區間。季度率為分鐘 × 每分鐘得分；分解版將每類 2PA/3PA/FTA 的全隊總量乘按分鐘及歷史出手率正規化的份額，再乘各人命中率；傷停版僅使用 cutoff 前傷停事件排除 out 再重分配。三類各自隊內份額和為一。這只是未擬合的計算骨架，必須有 caller 明確確認 roster 完整，缺欄不默認為零。當前 NB 尾概率與明示 `nb_k` 是佔位；並非已擬合季度率、正式命中分佈或可拿來作績效推斷的模型。傷停 out 分配方式只作示意；球員轉會、DTD 情境、時間點合法的歷史比賽、隊伍總出手與全部輪換人員，都須實作及驗證。
- `test_shadow.py` 覆核每類份額守恒、完整 roster gate、缺失及邊界；有非空概率的合成案例注入 cutoff 後傷停，對整個輸出 dict 逐值相等，cutoff 當刻變更則應有影響。這不證明 production pipeline 或所有資訊來源無洩漏。
- `smoke.py` 僅讀 2026-10-28 舊 dev 卡；在 sidecar 找同球員 PTS 及半分線向上取整的 milestone，6/35 有唯一舊 `p_final`，該 6 條的雙邊價來源 hash 與選中 snapshot 相同。milestone 的 `p_final` 不是已證實按同一 OU 報價計出的 probability。全部 35 可算去水價，29 沒有唯一 p_final；6 條因無 M3 分鐘與區間而無候選概率。此真實 smoke 的遲到消息注入逐值一致，但候選概率全空，所以只是輸入選取/空值路徑檢查，**不是有效 M3 預測的時間洩漏證明**。
- 暫未實作從真實資料安全重建 M3、球隊出手與逐球員 interval 的 adapter；未做擬合、完整 dev 回測、訓練、模型表現或校準判決。要先取得可信 PIT 輸入及確定完整 dev 範圍，方可做下一步。不得將空預測當通過。

重跑（全部只讀資料根）：

```sh
PYTHONDONTWRITEBYTECODE=1 python3 docs/experiments/patches/nba_rebuild2/audit.py --out /private/tmp/nba-rebuild2-audit.json
PYTHONDONTWRITEBYTECODE=1 python3 docs/experiments/patches/nba_rebuild2/smoke.py --out /private/tmp/nba-rebuild2-smoke.json
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s docs/experiments/patches/nba_rebuild2 -p 'test_*.py' -v
```
