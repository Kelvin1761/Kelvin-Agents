# EXP-20261222-08：NBA 大細高緩衝 SGM Ladbrokes 紙上版（預先登記）

- 日期：2026-12-22（首個賽日 2026-12-24 之前登記）｜Kelvin：「Focus on sportsbet 但係我有想你做埋 ladbrokes」
- 規則 `nba-ou-sgm-buffer-ladbrokes-v1`：揀腳、三腳、同場腳唔重複、普通 EV > 0、唔限張數、普通損益全部同 [EXP-20261222-07](EXP-20261222-07-nba-bet-return-pick-and-value-stop.md) v2 一樣（同一份 code），只係換 Ladbrokes 條線、兩邊價同真 SGM 報價。模型機率嚟自同一份 21:00 封存。
- **用 Ladbrokes 自己條線同自己兩邊價砌腳**（Kelvin 12-22：「盤口有少少唔同，可能要獨立一個 section」；首個賽日之前改，未有任何紀錄）。12-22 十場計：合資格腳由「同 Sportsbet 同線先用」嘅 21 隻升到 33 隻，可問價組合由 2 組升到 5 組。撞名、得一邊價、sidecar 冇對應里程碑機率嘅線都唔用。**三分大細唔用**：12-22 實測 Ladbrokes 任何夾三分大細嘅組合都冇 SGM 報價（POR@BKN、SAC@ORL 兩腿逐對試），得分／籃板／助攻就有。
- 抓價離 21:00 快照唔超過兩小時，報價一定要早過開波。
- 另外記 `cross_quote`：Sportsbet 已出嘅單喺 Ladbrokes 同線同腳真報價，dashboard 直接顯示，畀 Kelvin 揀高價嗰邊；只描述，唔影響入選。
- 結算：ESPN 核實數據，任一腳作廢 = 成張作廢，錯一腳 = −1。**Ladbrokes 退款條款未核實**，所以冇「Bet Return 精選」，`ev_return` 只係欄位。
- 判決：首次累積 100 張已結算非作廢單報 ROI 同 95% CI（賽日 bootstrap 2,000 次、seed 20261221），唔提早停；缺場／缺日照計其餘單另外報數；由 Kelvin 決定。獨立近似可能忽略同場相關，100 張對細差異功效有限。

## 賽前真報價實測（12-22 10:46，未開賽，唔涉及賽果）

`patches/nba_ou_sgm_ladbrokes/real_quote_probe.txt`：10 場（改用自己條線之前），剔三分後砌到 4 組，4 組都有真報價；÷單腳乘積中位 0.84（0.75–0.92），同日 Sportsbet 12 組中位 0.905。冇一組普通 EV > 0。即係 Ladbrokes SGM 抽水睇落更重，預計單會好少；樣本細，唔下定論。
