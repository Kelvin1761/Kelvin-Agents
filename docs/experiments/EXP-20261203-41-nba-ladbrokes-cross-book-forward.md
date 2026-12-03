# EXP-20261203-41：Ladbrokes 對 Sportsbet（NBA）—— Ladbrokes SGM 紙上追蹤＋交叉比對 forward（預先登記）

- **日期**：2026-12-03（喺任何 Ladbrokes 數據入帳之前 commit）
- **平台**：NBA
- **狀態**：進行中（forward，START = 2026-12-04 賽日）
- **決定人**：Kelvin（12-03：已經喺 Ladbrokes 落注；要 Ladbrokes 版 SGM 分開追蹤、搵 Ladbrokes edge、兩邊價差交叉比對；12-03 批准用 headless 瀏覽器開公開 NBA 頁攞場次）
- **搜索過嘅舊記錄**：EXP-20261106-02（AU Ladbrokes 定額價記錄，已 revert，同 NBA 無關）；EXP-20261129-10／EXP-20261202-01（Sportsbet SGM C 公式，LS 照抄佢嘅結算同判決形狀）；
  EXP-20261110-01（精選大細盤）；記憶「p_final 喺去水市場之上冇資訊」（2026-11-24）—— 所以 LBE 預期係冇 edge，GAP 先係較有機會嘅問題。
- **改到嘅檔案／組件**：`.agents/skills/nba/nba_daily_auto/nba_ladbrokes.py`（新）、`nba_daily_schedule.py`（21:00 production 後加一步，失敗唔影響 pregame）、
  `nba_identity.cross_book_key`、dashboard `nba_tracking.ladbrokes_records`、`nba_forward_tracker.FORWARD_TESTS`。**模型同 Sportsbet 主線冇改。**

## 數據來源（只讀、免費、冇登入）
- 場次：Playwright headless Chromium（老實 UA、冇偽裝）開 `ladbrokes.com.au/sports/basketball/usa/nba`，讀網頁自己載入嘅 `SportingCompetitionScreen` 回應。
  直接叫 GraphQL 會被 Cloudflare 擋（空 body）—— 冇繞、冇扮。網頁載入唔到就成晚冇 Ladbrokes 數據，唔會重試轟。
- 每場盤口：`api.ladbrokes.com.au/v2/sport/event-card?id=…`（公開 GET）。SGM 報價：`…/sport-v2/BatchGetSGMPrices`（公開 GET，一場一次）。
- 21:00 production 快照之後即刻抓一次（write-once）；之後嘅價唔用。
- spike（12-04 三場）：Sportsbet milestone 腿 79% 喺 Ladbrokes 有同一級；同一腿 Ladbrokes 較高價 29%，價差中位 −2.1%，≥10% 差 30%；O/U 抽水中位 SB 6.6%／LB 7.0%。

## Ladbrokes SGM 規則（`banker-c-ms2-ladbrokes-v1`）
同 Sportsbet C 一樣：用 21:00 production 快照嘅 Sportsbet 賠率＋ESPN 包重砌腿（模型機率完全一樣，`p_final` 唔郁），
只留 Ladbrokes 有同一級 milestone 價嘅腿，腿價換做 Ladbrokes 價，再行 `banker.select_c`；Ladbrokes SGM 真報價 ≥2.0 先算一注。
21:00 唯一注單、朝早唔換；只追蹤（唔入 ROI 板、唔發 Telegram、冇停損暫停）。另外記低「Sportsbet C 注單用 Ladbrokes 報價」做對照（只描述）。

## 預先登記嘅測試（判決腳本 `docs/experiments/patches/nba_ladbrokes/evaluate.py`，`status`／`evaluate`）
夠數之後 `nba_forward_tracker` 自動判一次、凍結、Telegram primary。整日截（有未結算嘅日連同之後嘅日都未計），結算 grace 3 日。
唔准提早停、唔准換窗／換門檻救。

| 測試 | 母體 | 指標 | 夠數 | 判決 |
|---|---|---|---|---|
| **LS** | Ladbrokes SGM 注（≥2.0） | $1 平注 ROI；按日 bootstrap 2,000（seed 20261203）95% CI | ≥30 有注日＋≥100 注 | 下限 >0 = profitable（入 ROI 板／細注由 Kelvin 決定）；上限 <0 = losing；跨零 = undecided |
| **BP** | 精選大細盤，Ladbrokes 有同球員同項目同線 | uplift = ROI(max(SB,LB)) − ROI(SB)；按日 bootstrap | ≥30 日＋≥150 注 | 98.75% CI 下限 > +1pp = worth；否則 not_worth |
| **GAP** | milestone 腿兩邊同級有價、SB 價 1.20–5.00、價差 ≥10% | D = mean(y−p_final \| LB≥SB×1.1) − mean(y−p_final \| LB≤SB/1.1)；按場 bootstrap | ≥30 日＋≥150 場 | 98.75% CI 唔包 0 = signal（D<0 = Ladbrokes 較準）；否則 no_signal |
| **LBE** | milestone 腿 p_final×LB−1 ≥ 5%、LB 價 1.20–5.00 | 每腿 $1 平注 ROI（LB 價）；按日 bootstrap | ≥30 日＋≥600 腿 | 98.75% CI 下限 >0 = supported；上限 <0 = rejected；跨零 = undecided |
| **SBE** | milestone 腿 p_final×SB−1 ≥ 5%、SB 價 1.20–5.00、Ladbrokes 有同一級價 | 每腿 $1 平注 ROI（SB 價）；按日 bootstrap | ≥30 日＋≥600 腿 | 同 LBE |

BP／GAP／LBE／SBE 四個研究測試用 Bonferroni（0.05／4 = 98.75%）。

補充（2026-12-03，Sol 覆核後、未有任何數據之前加，屬於母體定義）：
- LS：Ladbrokes 報價 `captured_at` 要早過開波、同 21:00 發佈時間相差 ≤2 個鐘，否則嗰注唔計（dashboard 照顯示但標明）。
- BP：精選母體同精選紀錄一樣 —— 全日先套 `featured.daily_top`（每日上限），Sportsbet 撤盤作廢（`Featured_Availability`）唔計；結算用 ledger milestone 行嘅 y。
- GAP：除咗 ≥150 場，G+ 同 G− 每組都要 ≥300 腿先算夠數。
- 對名：同一個 Ladbrokes 檔有兩個名撞同一個 `cross_book_key` 就成個球員唔配（唔估）。

補充（2026-12-04 00:50，Kelvin：「兩邊都要睇有冇 value bet」；首晚 12-04 已抓價但**未有任何結算／結果**）：
- 加 **SBE**：同 LBE 一模一樣規則，改用 Sportsbet 價（之前只係 LBE 嘅描述數字，而家正式判）。候選池同 LBE 一樣（兩邊都有同一級價嘅腿），
  但係各自按自己嘅價篩 EV ≥5%，所以入選腿可以唔同（一條腿可以喺一邊有 value、另一邊冇 —— 正正係 Kelvin 想睇嘅）；
  兩個測試各自截樣本、各自判。
- 研究測試由三個變四個，Bonferroni 由 98.33% 收緊到 98.75%（四個一齊收緊；未見結果之前改，只會更難過，唔會偏向任何結論）。
- 同日：Ladbrokes SGM 揀注改用 Sportsbet 同一個 `nba_engine.books`（≥2.0 門檻、腿重新定價、項目對照），規則本身冇變。

## 功效預估（寫低先開始；NBA 冇 `power_precheck.py`，用正態近似）
- **LS**：SGM 平均價 ~2.5，每注 SD ≈1.2；100 注 SE ≈0.12 → 只捉到 ROI ≥ ~±24pp。好粗；同 EXP-20261202-01 一樣，係追蹤唔係證明。
- **BP**：每注 uplift 只喺「贏而且 LB 較高」先非零；估計平均 ~1–2pp、SD ~0.10 → 150 注 SE ≈0.008（未計日內相關）。+1pp 門檻勉強量到。
- **GAP**：每場 ~10 條腿入每組、殘差 SD ≈0.45，150 場 SE ≈0.016×設計效應 ~1.5 ≈0.025 → 98.75% 最細可見差 ≈ 6pp。細過 6pp 嘅訊號會報 no_signal。
- **LBE／SBE**：每腿 SD ≈1.0，600 腿 SE ≈0.04 → 98.75% 最細可見 ROI ≈ 10pp。記憶話 p_final 冇市場以外資訊，預期 undecided／rejected。
- 樣本來源：每晚 ~5–12 場，季尾（4 月）前應該夠 LS／BP／GAP；LBE 視乎每晚夠唔夠 EV ≥5% 嘅腿。

## Leakage
- 全部 Ladbrokes 價係 21:00 production 嗰刻抓（captured_at 要早過開波、同發佈時間相差 ≤2 個鐘，否則成場剔）；模型機率係同一份 production 快照。
- 結果只用 ledger 已核實 settlement（同 tracking 一樣）。冇用收市價、冇用走地價。
- BP 嘅「揀較高價」喺落注嗰刻已經知，唔係事後揀。

## 結果
（未有 —— 夠數由 tracker 自動判）

**決定**：進行中
**commit**：見 `./保存.sh` 發佈紀錄
