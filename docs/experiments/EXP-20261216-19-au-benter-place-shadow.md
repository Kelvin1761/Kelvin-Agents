# EXP-20261216-19 AU Benter 入位 shadow 協議

Kelvin 於 2026-12-16 批准勝率、入位率分開兩行及開入位 arm。只記錄 shadow，未入分，不改排名、投注或 ROI；上線由 Kelvin 決定。

## 預測及截點

兩臂獨立：`bf_place_t10` 用 Betfair PLACE 開跑前至少 10 分鐘最後 OPEN 非走地快照，按 WIN 的 event ID 和開跑時間配對；`sb_place_early` 用悉尼 10:30 前最後 Sportsbet 固定位賠。完整 runner 身分、價格、賽前預測及來源 hash 必須可驗證，缺漏不估算。Betfair 以市場 winners 定 K；Sportsbet 依現有 places_paid 定 K。兩臂用 odds-ratio 去水至總和 K。

模型 f 用 ability 與嚴格過往資料獨立校準 top-2 或 top-3；不足 20 個歷史校準賽日不產生預測。`p = sigmoid(α logit(f) + β logit(π) + δ)`，δ 令每場 p 總和為 K。每臂獨立以過往結算賽日擬合場均二元 log-loss，頭 20 個合資格歷史日暖身用 p=π，其後每 7 日重擬；同日結果不得進擬合。預測及結果分開封存；相同賽事及 arm 重跑不覆寫。退出、重名、缺價或結果配對不完整需排除；死熱上名數可超過 K。

## 預先登記判決

兩臂各自首次滿 60 個合資格賽日凍結一次。合資格賽日須有至少一場完整、已結算及證據可驗證的賽事，預測與結果 K 一致。每場對所有 runner 平均二元 log-loss，以 ΔLL = LL(π) − LL(p) 衡量；全部合資格場等權，按賽日整組 bootstrap 2,000 次，雙側 95% 區間下界嚴格大於 1e−9 才 PASS，否則 FAIL。首次夠數通知一次並更新 forward 總板；暖身同價不應判勝。

勝位分開擬合可能令個別馬入位率低於勝率，須監測及顯示，不可假設自然一致。此協議不是實盤授權。
