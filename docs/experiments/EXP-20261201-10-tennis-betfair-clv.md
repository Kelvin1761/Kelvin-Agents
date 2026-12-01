# EXP-20261201-10 — 停 Sportsbet 對 Betfair 紙上測試；Betfair 價做精選診斷基準

日期：2026-11-30｜平台：Tennis｜決定者：Kelvin｜性質：**診斷，唔改模型、唔擇參**

## 1. 停 EXP-20261116-23

Kelvin 2026-11-30 決定停。原因：71 場已決定，只出咗 1 注 —— 扣咗 Betfair 佣金之後，
Sportsbet 價對 Betfair 公平價嘅 EV > 0 幾乎唔會出現，設計本身冇樣本（300／1,000 注判決唔可能達到）。
唔係「模型輸」，係「冇數據可判」，所以冇判決（唔記 REJECT）。

落實：
- `select/sharp_forward.py`：`STOPPED = True`，`record()` 唔再寫新決定；舊 `sharp_forward_picks` 保留；
- 15 分鐘 tick（`scripts/tennis_betfair_tick.py`）**只抓 Betfair 價**（`betfair_markets`、`betfair_price_snapshots`），唔再做決定；
- `sharp_forward_milestone` 唔再推 Telegram；
- forward 總板該行狀態 `stop`，備註「Kelvin 2026-11-30 停：條件近乎冇樣本」。

## 2. 新診斷：精選 vs Betfair（`select/betfair_clv.py`，表 `betfair_clv`）

### 基準點揀（睇過數據先揀）
精選 6 個 family（`player_game_handicap`、`first_set_winner`、`player_win_a_set`、`player_first_set_game_handicap`、
`player_set_handicap`、`player_total_games`）**冇一個**係「邊個贏場波」，`prop_tracker` 都冇定價 match winner，
所以 **「我哋賠率對 Betfair 收市賠率」嘅逐注 CLV 唔能夠老實咁計**（唔同市場，強行換算會造出假 CLV）。
改用同一場比賽嘅 Betfair MATCH_ODDS 做基準：

| 欄位 | 定義 |
|---|---|
| `bf_pick_p_a` | 落注（`featured_at`）時或之前最近一個非走地價，仲喺 30 分鐘內仍見到；back／lay 中位去水 |
| `bf_close_p_a` | 開賽（我哋 `start_time_utc` 同 Betfair 開市時間較早者）前最後一個非走地價，30 分鐘內仍見到；**絕不用開賽後價** |
| `move_subject` | 所押球員（`prop_tracker.subject_player_id`）嘅 close − pick。正數 = 銳利市場向我哋所押球員移動（方向性 CLV 代理）；總局數冇球員方向 = 空 |
| `model_minus_close_subject` | 模型賽前 match-win（`predictions`，只取 `featured_at` 或之前出嘅）減 Betfair 收市，同一球員 |
| `winner_a` | 結算後填；用嚟比較模型同 Betfair 收市嘅 log loss |

限制：移動係代理（讓分／贏一盤同贏場唔係一回事）；Betfair 收市價唔係盤口真實收市；冇 Betfair 價嘅比賽（11-16 前、冇配到市場）唔入。

### 現時數字（Opus 2026-12-01 12:20，Sol FIX 修正後重算；正式 DB 線上備份去外置碟 `scratch/tennis-clv-20261201/clv.db` 跑，正式 DB 未寫）
修正：收市同落注價共用「兩個開賽時間較早者」截點、新鮮度要截點前實際觀測、快照時間取 RPC 回應之後；讓分盤按實際選項（over=A／under=B）定方向；總局數唔計球員方向。
104 場有 Betfair 收市（66 場有球員方向）；111 場配唔到市場（多數係 11-16 開始收價之前）、21 場冇可靠收市價。
平均移動 +0.08%，正數 50.0%（W47 −0.06%／W48 +0.16%／W49 n=4 +0.43%）。模型減 Betfair 收市平均 +9.62%；
104 場已結算：log loss 模型 0.6663 對 Betfair 收市 0.5894（Betfair 明顯好啲；同修正前 0.6462 對 0.5929 結論一樣）。
（修正前數字：103 場、85 場有方向、平均移動 +0.03%、正數 38.8%、模型減收市 +5.3%。）

### 規矩
診斷只出數，**唔准用嚟調權重、揀 leaf 或者改精選規則**（同失手體檢一樣：EXP-20261013-01）。要改模型照走 `model-regression-gate`。
排程：`tennis_daily_schedule.daily`（18:00 覆盤後）呼叫 `betfair_clv.record`，冪等；手動：
`python -m tennis_wc.cli betfair-clv --since YYYY-MM-DD`（n、平均移動、正數 %、逐週）。
