# NBA 注單統一架構＋SGM 復興方案

**建議統一引擎，保留各策略嘅獨立身份同 forward 證據。SGM 可以優先研究復出，現階段未夠證據恢復正式推薦。**

唯讀核對本機 `origin/main@702736f8`、ROI 板、forward 總板及 Bet Return 逐腿結算。主 checkout HEAD 較舊，以下以 origin/main 為準。

## 一、核實現況

截至 12-14，ROI 板數字同 Kelvin 提供嘅一致。

| 策略 | 11-27 起 | 盈虧 | ROI |
|---|---:|---:|---:|
| Sportsbet SGM | 92 注／40 中 | −2.49u | −2.7% |
| 大細盤精選 | 50 注／24 中 | −7.86u | −15.7% |

**Bet Return 實際有兩條獨立策略**，已有紙上 Telegram 同 Dashboard。六張日卡包括 12-15 未結算。

| 已結算 | 全中 | 失一腿 | 純收益 | Bonus 七折收益 |
|---|---:|---:|---:|---:|
| Sportsbet 3 腿 | 2/5 | 3 | −0.95u | **+1.15u** |
| Ladbrokes 4 腿 | 0/4 | 4 | −4.00u | **−1.20u** |

另有 LB 一注 void。兩邊合計七折收益 −0.05u。Kelvin 觀察到嘅退注保護確實有作用，尤其 SB，但盈利能力仍未確立。

## 二、統一架構

建議新增 `.agents/skills/nba/nba_engine/slips/`，以下路徑以 NBA skill 根目錄為準。

| 模組 | 唯一責任 |
|---|---|
| `probability.py` | 沿用 `legs.Leg.p_final`，凍結逐腿 model ID、來源、時間、精度。OU X.5 對應 ceil(X.5) milestone，Under 取補數。 |
| `joint.py` | 統一輸出全中、恰失一腿、失兩腿以上機率。v1 保留獨立乘積，v2 研究相關性。 |
| `pricing.py` | 沿用 `books.py`，SB/LB adapter 負責身份匹配、腿價、真組合報價、時間及有效性。 |
| `selection.py` | 共用資格篩選、組合枚舉、限制、排名、報價、每日上限、固定 tie-break。 |
| `payout.py` | 唯一定義普通、bonus、cash refund 嘅 EV 及實際盈虧。 |
| `ledger.py`／`settlement.py` | 凍結決定、證據核實、冪等結算、狀態及 ROI 投影。 |
| `presentation.py` | 一份結構化卡片供 Dashboard、Telegram、報告使用。 |

現行 `p_final` 已經預設 M3 分鐘模型，按可用性退回 M2、MS2、MS、C。唔應硬編碼成 `p_ms2`。LB 換價繼續保留 SB 模型機率。

### Policy 設定

用 `policies/*.json`，共用 defaults＋版本化覆寫。

| Policy | 選注規則 |
|---|---|
| `featured_ou` | 去水 edge ≥5pp、價 ≤3、每場1、每日10 |
| `banker_c_sb/lb` | 同一 C 池、2–4 腿、最高聯合機率、真價 ≥2 |
| `return_sb3/lb4` | 固定3／4腿，各自每日最高 bonus EV 一張 |

共用欄位包括 `pool、legs、price_band、min_edge、min_ev、buffer、rank、game_cap、daily_cap、refund、publish、roi_scope`。

注意現有 C 用頭25腿枚舉，Bet Return 用排序後首個相容組合，兩者算法有別。遷移先保留。精選緩衝沿用 `featured_strategy_shadow.py`，未驗證前唔加入正式門檻。

**統一收益公式**（每注1u）

- 普通 EV＝`P(win) × 真價 − 1`
- 退注 EV＝普通 EV＋`r × P(恰失一腿)`
- `r=0／0.7／1` 分別代表純收益、bonus 折算、現金退款。實際失一腿盈虧為 `−1+r`。

Schema 至少包含 `slip_id、policy/version/hash、book、event、snapshot、model_ids、legs、quote/time、joint_version、p0/p1、decision/reason、stake、refund_terms、state、pnl、evidence_hash`。決定與結算分開 append-only。保留 void、pending、unpriced，唔當輸。正式 ROI 只計指定版本、生效日起合資格結算，避免重複計入同一張注單。

### 細 PR 次序及驗收

1. **建立 golden replay**。四類歷史決定、真報價、失敗原因、結算、每日 ROI 固化 fixtures。
2. **抽 probability／pricing／joint**。逐腿機率、組合、精度及報價身份完全一致。
3. **抽 policy selector**。逐場比較選中腿、次序、NO BET、日卡及 fallback，要求零差異。
4. **共用 ledger／settlement**。雙讀舊資料、shadow 雙寫新格式，逐注及逐日對帳。測 void＋pending、重跑、撤盤、遲報價。
5. **共用渲染及 ROI**。比較 Dashboard JSON、Telegram 卡片、ROI 合計及 forward 入樣名單；一致先逐策略切換。
6. **另開模型 PR**。相關性、EV 門檻、緩衝改善全部獨立 shadow、預登記、過 regression gate。

舊 sidecar、JSONL、凍結 evaluator 保留。歷史缺少候選真報價嘅部分只能驗證既有決定，唔可以假設新策略有同樣價格。

主要接駁點為 `nba_daily_auto/{nba_bonus_sgm,nba_ladbrokes,nba_combo_roi,nba_daily_schedule}.py`、`Horse_Racing_Dashboard/backend/services/nba_tracking.py`、`shared_racing/scripts/wongchoi_roi.py`。

## 三、SGM 復出門檻

已有預登記，建議沿用，避免重開有利窗口。

| 測試 | 目前進度 | 凍結門檻 |
|---|---:|---|
| SR：SB C 絕對 ROI | 64 注 | 30 有注日＋100 注 |
| LS：LB C 絕對 ROI | 36 注 | 30 有注日＋100 注 |
| SC：C 對 B2 | 13日／64注 | 60日＋150注 |
| BR3／BR4 | 5／4注 | 各200注 |

來源 `nba_daily_auto/nba_forward_tracker.py`、`docs/experiments/patches/{nba_sgm_return,nba_sgm_c,nba_ladbrokes,nba_bet_return_sgm}/evaluate.py`。

按日 cluster bootstrap 2,000 次，95% ROI CI 下限 >0 才建議相應策略復出；跨零未定，上限 <0 維持追蹤。SC 量度相對改善，不能代替絕對盈利。保留 C 停損及 Kelvin 拍板。

**發現兩項要先處理：**

- SR `progress()` 會計入 `live=[]` 日，可能同協議「有注日」不符。建議判決前記錄勘誤及雙算影響。
- BR evaluator `_used()` 未按 rule 過濾，將來 v2 共用紀錄可能污染 v1，應先隔離版本。

「last big update」可能係 11-27 MS2、11-30 C、12-04 M3。ROI 板 11-30 起77注 −0.02u，12-05 起43注 −5.67u。窗口敏感，亦同 SR production 母體不同。原 SR 登記時已知早段盈利，建議另報登記後新樣本作獨立確認，禁止每日重判、揀最佳起點。

新增 CLV 診斷先登記同一莊、同一組腿、最後開波前真價，量度 `1/close−1/open`、覆蓋率及 `P(win)−1/open`；退注另報有效 EV。組合單邊價含水，唔當公平機率。CLV 暫不改動既有判決。

## 四、Stat sweep 擴展

**第一層｜腿**：沿用 Terra dev-only walk-forward、`Y−p_final`、BH FDR。milestone 多線按球員場次分組，避免同一場重複放大。優先分鐘波動、先發變動、隊友缺陣、FGA／FTA／3PA、助攻與失誤、攻防籃板、犯規、休息及節奏。

**第二層｜聯合命中**：研究 `(Yᵢ−pᵢ)(Yⱼ−pⱼ)`，區分同隊／對手、PTS×AST、PTS×PTS、REB競爭、3PM×AST、共同分鐘及大炒風險。用收縮相關模型或 Gaussian copula，保持邊際機率，直接估全中及失一腿。比較獨立基準嘅 log-loss、校準及真價收益。沿用 `nba_daily_auto/nba_sgm_value.py`，注意目前只抽 C 池頭五腿配對。

**第三層｜退注**：比較獨立與相關模型嘅三分類校準、失一腿概率、七折 EV、純收益及退款敏感度。平台、腿數分開，保留同日配對。所有新增測試登記 tracker，首次夠數通知一次。

**交付狀態**：唯讀設計及實際紀錄核對，零改檔，未跑 replay、測試或模型評估，未觸碰 holdout。建議總指揮先批准統一架構及兩項 evaluator 勘誤，復出決定留待凍結門檻。