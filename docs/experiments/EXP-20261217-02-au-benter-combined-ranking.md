# EXP-20261217-02 AU Benter 合併勝率做排名（方案 A）—— dev PASS、holdout PASS（追市場軌）

- 日期：2026-12-17　平台：AU　類型：評估（未郁生產 code）
- 起因：Kelvin 12-17：「best if the odds under Benter's theory can help 入分 not just for reference」（AU 優先，HKJC 之後跟）。
- 設計：Astra（`WongChoiControl/handover/2026-12-17-astra-benter-scoring-design.md`）。Opus 揀方案 A，即係用 `p = softmax(α·log f + β·log π)` 決定排名同 Gold／Good。
- 預先登記（睇結果前寫低）：
  - 決策時點：賽日悉尼 10:30。價用同日嚴格早過 10:30 嘅最後一張 Sportsbet FixedWin，用 stage2 嘅 power 去水。
  - 冇價或者名單對唔上嘅場，用回現行模型排名。
  - α、β：walk-forward，首 20 個賽日 α=0、β=1，之後每 7 日用嚴格早過嘅日子 MLE。
  - 比三臂：現行模型、A、純市場。賽日 bootstrap 2,000 次。
  - 判 PASS 要三樣同時成立：Δll(A − 現行) CI 上界 < 0；Gold／Good 各唔跌多過 1pp；SP 差距收窄。
  - 冇跑 power_precheck（工具係為二元訊號而設；模型同市場每場 nll 差約 0.24，效應遠大過雜訊）。
- 腳本：`/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/benter-score-eval-1217/eval.py`。
  - dev：`--corpus au_dev_replay_rerun.json`
  - holdout：`--corpus <dev> --corpus au_holdout_replay.json --eval-from 2026-11-24`

## 結果

| 窗 | 場 | 獨贏 nll 現行 → A | Δll(A−現行) 95% CI | Gold | Good | 對 SP 差距 |
|---|---:|---|---|---|---|---|
| dev 08-05..11-23 | 4,204 | 1.986 → 1.821 | −0.164 [−0.183, −0.147] | 22.2% → 28.0% | 28.2% → 33.3% | +0.237 → +0.072 |
| holdout 11-24..12-16（Opus 單次） | 814 | 1.936 → 1.771 | −0.165 [−0.206, −0.122] | 25.2% → 32.2% | 31.4% → 36.1% | +0.244 → +0.079 |

- A 對純市場（有價場）：dev −0.000003 [−0.0011, +0.0011]；holdout −0.0001 [−0.0026, +0.0024]。即係 A 同純早更市場冇分別。
- 有價覆蓋：dev 84.7%，holdout 82.3%。holdout 期 β 約 1.05，α 約 0。

## 結論
兩個窗都係 PASS（追市場軌）。排名準確度同 Gold／Good 大幅改善，但改善全部嚟自市場：模型喺早更價之上冇額外資訊，同 EXP-20261125-05 一致。所以呢個係「分析排名追到市場」，**唔係投注優勢**，市場尺 B 唔會過，真錢唔可以用呢條軌。

## 限制
- 歷史 replay 冇開跑時間，冇辦法剔走 10:40 前開跑嘅場（T−10 未驗證）。
- replay 只包含已完成賽事嘅馬，可能有退出馬同發佈時間偏差。
- AUC 冇計。
- 第一日校準用預設值。
- holdout replay 用 origin/main e60171e1 重建，證明唔到同 dev Colab bundle 係同一版本。

## 下一步（等 Kelvin 拍板）
照「先上線再 forward 監察」試上線。AU 排名同 Gold／Good 跟 A；落注單（`au_betting.top_two`）同 ROI 隔離，唔跟住變。dashboard／Telegram 標「試上線・forward 監察中」。同一個改動改 AGENTS.md 嗰條 Benter「唔准回流評分」，並預先登記 forward 撤回準則。

## Kelvin 決定（2026-12-17）：唔上線
Kelvin 一度批「試上線」，之後撤回，理由係「模型權重近乎零」：α 約 0、β 約 1.05，即係合併排名約等於早更市場排名，排名唔再代表模型自己嘅判斷。
- 生產冇改動，AGENTS.md「Benter 第二階段唔准回流評分」照舊有效。
- 做咗一半嘅 code 已擱置：分支 `terra-au-benter-ranking-20261217`（核心＋鎖價／renderer 半成品）同 `terra-au-benter-ranking-tracker-20261217`（forward tracker），兩個都未覆核、未入 main。
- 往後方向：模型要先喺早更價之上有獨立資訊，例如市場未有嘅新資料、價差同時機，用市場尺 B 判。做到之後，合併排名先有意義。
