# EXP-20261212-02 — NBA 3PM 出手×命中 beta-binomial shadow —— 預先登記

- 日期：2026-12-12｜Kelvin「go ahead」（批 Astra 設計第一步）｜寫於任何 forward 結果之前（Opus）
- 設計來源：`<WongChoiControl>/handover/2026-12-12-astra-nba-per-stat-design.md`（第一步）
- 舊證據：EXP-20261111-06 三分「出手率×命中率」改**均值** Δll −0.0002 [−0.0049, +0.0041]（冇改善）→ 今次**唔改均值**，只改分布形狀。

## 假設
同一個現役均值 μ 下，將三分入球數拆成「出手數 A（按分鐘、角色收縮）× 給定 A 嘅命中 beta-binomial」，
尾部機率 P(3PM ≥ N) 比現役 `p_final` 嘅尾部更準。

## 候選（固定，唔調）
- `p_3pm_bb`：μ = 現役同一條腿嘅預期入球；A 由賽前已完場 ESPN 3PA／MIN（剔 MIN ≤ 0、剔空白欄）估每分鐘出手率，
  向角色組收縮（先驗強度寫死喺 code）；給定 A，命中 ~ beta-binomial，p 令 E[A]·p = μ；計唔到 → null＋原因碼。
- 只寫 sidecar／評估帳，**唔入 `p_final`、唔影響精選**。

## 主指標同判決
- 對象：每條 3PM 大細盤線（同一線只計一次，方向統一向 Over）；ESPN 終場結算；DNP／void 剔除；兩邊都有機率先計。
- 主指標：配對平均 log-loss（`p_3pm_bb` − 當時封存 `p_final`），負數 = 改善。按美國比賽日 block bootstrap 1,000 次，95% 百分位 CI。
- 目標：2,000 條配對腿判一次（冇中期偷睇）。
- **按 Kelvin 2026-12-12 先上線政策**：CI 上界 < 0 → 建議將 3PM 腿 `p_final` 換成 `p_3pm_bb` 上線，同時開撤回 forward（再 2,000 腿，CI 下界 > 0 即撤回）；
  點估計 < 0 但 CI 跨零 → 交 Kelvin 決定試上線（附撤回條件）；點估計 ≥ 0 → REJECT。
- 同時報（只描述）：命中率校準表、Over／Under 分開、精選有冇變。

## 唔做
- 唔改 PTS／REB／AST；唔用今場賠率做輸入（μ 已經係現役 MS2，佢本身用市場價，呢個係現役結構，唔係新增）。
