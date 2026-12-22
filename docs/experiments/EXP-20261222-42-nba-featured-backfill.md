# EXP-20261222-42：NBA 大細盤精選補位

**Kelvin 2026-12-22 批**：「優勢最大俾我哋飛走咗，即係唔係優勢最大啦，咁我哋應該搵優勢最大嗰注。」睇過下面歷史結果之後再答：「我覺得照補位先，今晚個注補番入去。」

- 規則 `nba-featured-ou-backfill-v1`：同場 edge 最高嗰注俾 v2 剔走時，用同一套 v2 門檻篩剩低嘅注，再揀 edge 最高。同場最多一注；要喺當日 v1 頭十場之內。紙上盤。
- **計入正式精選、ROI 板、21:00 card 同覆盤**，卡面標「補位・forward 監察中」。sidecar 寫 `featured_backfill`，tracking 用 `tracking_kind = featured_backfill`；
  已凍結嘅 F250／F1000、disagree、v2 對 v1 撤回監察照舊只讀 `featured`，組成不變。
- 歷史（EXP-20261220-01 同一次回測，2026-11-11 至 12-19，缺三日）：換注版 107 注中 60、ROI −1.2%；唔換版 73 注中 44、ROI +5.4%。
  相減即補位嗰批約 34 注中 16、ROI 約 −15%。樣本細，唔證明補位差，亦冇證據支持會賺；上線係 Kelvin 知情決定，唔係量度改善。
- **撤回監察（預先登記）**：`patches/nba_featured_backfill/evaluate.py`，首 100 注已結算判一次；ROI 低於 −5% 建議撤走補位，由 Kelvin 決定；唔提早停。
- **2026-12-23 賽日人手補記一注**：規則喺 21:00 之後先批，已封存快照唔改。補記寫入 `forward/featured_backfill_manual_v1.jsonl`（只認呢一日、開波前、對得上快照）：
  DET @ OKC John Collins 得分細 14.5 @1.80（21:25 悉尼再抓盤核實仍然係 1.80；開波 12:10）。
- 同一改動：紙上 SGM 改為主 deploy 之前喺背景問價（以前排喺兩次 deploy 之後）；揀注規則冇改。大細 SGM 同 Bet Return 每隻腳加「點解揀」（只顯示）。

狀態：試上線、forward 監察中。
