# EXP-20261202-02：NBA 精選失手三條假設 —— ledger 回測（預先登記）

- **日期**：2026-12-02（喺任何計算之前 commit）
- **狀態**：進行中（回測）
- **起因**：Kelvin 12-02 貼一注失手分析（MEM @ PHI，Murray 籃板細 3.5：模型估 2.7、實際 7；上場預計 22.8 對實際 30.3；自己模型 70.5% 對去水市場 47.9%）。**單注唔係證據**；只用嚟出假設。
- **相關舊實驗**：EXP-20261109-04 T（21:00 後主力臨場缺陣，接手出手／助攻嘅隊友被低估）forward **唔成立** CI [−0.10, +0.05]；籃板未測過。minutes_v2（EXP-20261111-03）已用半衰期分鐘、上場正選等特徵。

## 母體同機率
- ledger `model_obs`：2026-11-12 起（有 `p_s2`）至最新已結算日；每腿（日、場、球員、market、line）取第一個 `snapshot_role == production`、`post_tip` 唔係真、`late_write` 唔係真嘅觀測；要有價、`p_s2`、核實結算（hit／miss；void 唔計）。
- 機率 p = **凍結 MS2**（EXP-20261111-05 係數：β 0.6514、γ 0.3494、四個 stat 截距；clip 0.02–0.98）全期一致計，唔用混咗 MS／MS2 嘅 `p_final`。殘差 r = y − p（y = 腿中＝1）。腿全部係 milestone over。

## 三條假設（凍結）
- **H1 分鐘突變**：球員賽前近 3 場平均分鐘 − 近 10 場平均分鐘 ≥ 6，或者比例 ≥ 1.25（只用目標日之前 ledger settlement 嘅實際分鐘；近 10 場要 ≥ 6 場）。預期方向：被低估 → flagged 腿平均 r > 0。
- **H2 模型同市場分歧**：|p_s2 − p_market| ≥ 0.15（p_market = 1／價，含水）。預期方向：MS2 過度自信 → `r × sign(p_s2 − p_market)` 平均 < 0。
- **H3 前場主力缺陣（籃板）**：REB 腿；同隊有球員 ESPN 狀態 `Out`（同日 production 前 availability_obs），而佢賽前籃板 settlement 平均 ≥ 7（≥ 5 場）。預期方向：被低估 → flagged 腿平均 r > 0。

## 判決（凍結）
- 主指標：每條假設 flagged 腿平均方向殘差，按日 cluster bootstrap 2,000 次（seed 20261202），單邊 p；三條 Holm（α 0.05）。同時報 flagged 對 unflagged 嘅差同 CI。
- **支持** = Holm 後顯著而且方向啱、flagged ≥ 200 腿。支持嘅假設**唔直接改模型**：下一步開精選紙上 shadow arm（新 RULE，例如剔走 H1／H2 flagged 嘅細盤），forward 判，Kelvin 決定。
- 唔准事後改門檻（6 分鐘、1.25、0.15、7 板）、改窗或改機率去救。
- 次要（只報）：精選重播（H1／H2 剔走後）注數同 ROI；逐 stat 分解。
- 腳本：`docs/experiments/patches/nba_miss_hyp/evaluate.py`。
