# HKJC 頭馬距離同義詞：覆蓋計數及換算表（2026-12-09）

純描述性計數，沒有用任何結果調參、改權重或作 KEEP／REJECT。`candidate.patch` 保存同義詞及練馬師來源改動和相應測試，未套用；前者會影響段速及健康評分，後者在缺排位表時可能影響騎練分，需分開評估和 model-regression-gate。

## 覆蓋與方法

只讀 `~/WongChoiData/Wong Choi Horse Race Analysis/HK_Racing` 現有賽日資料夾，按日期倒序取最多 60 個不同日期；實際只有 **59 日**（2026-03-29 至 2026-12-09），其中 **54 日、539 個 Facts 檔**有可解析的馬匹區塊；2026-03-29、04-01、04-04、04-06、07-15 沒有符合 `* Facts.md` 的頂層檔案，故不能納入分母。這是現存 Facts 的覆蓋，不代表完整 60 個賽日，也未檢索其他資料根或重抓原始 formguide。

每個 Facts 馬匹區塊只讀「完整賽績檔案」表的近六仗頭馬距離，不數較舊歷史；同一匹馬在不同賽事／賽日重複計作不同出賽紀錄。計算每條紀錄是否至少有舊 `scrape_hkjc_horse_profile.parse_margin` 未辨識、候選 patch 新增的精確字串「頭位、馬頭位、頸位、短馬頭位、鼻位」。Facts 是已生成檔，並非獨立保存的原始馬匹頁面；缺失的原始欄位無法由此恢復。樣本亦可能包含退出馬；因此結果只反映**可見標籤的潛在影響**，不等於實際會郁分的馬匹比例或去重馬匹比例。

- 6,724 條馬匹出賽紀錄中 1,761 條至少一次出現上述字串：**26.19%**；其中 345 條沒有可識別的近六仗表標題，若排除這些未知紀錄，為 1,761／6,379 = **27.61%**。共讀取 39,569 條近仗表行；有標題亦不保證資料完整。
- 受影響紀錄分別為：頸位 918、短馬頭位 678、頭位 285、鼻位 181、馬頭位 0；一條可有多種，不能相加。相應行數為 1,038、718、292、181、0。
- 52 個賽日有至少一條匹配；無匹配亦可能是抽取資料缺漏。原始 2024-09-01 後數據只用於計數，沒有調參。

## repo 內換算定義（搜尋 Python 的馬位字串、margin／length maps）

| 位置 | 換算／用途 |
|---|---|
| `.agents/scripts/scrape_hkjc_horse_profile.py` `MARGIN_MAP` | 鼻 .05、短頭 .1、頭 .2、頸 .25；舊版缺上述後綴同義詞 |
| `.agents/scripts/hkjc_profile_scraper.py` `MARGIN_CN_MAP` | 鼻 .05、短馬頭 .1、頭 .2、頸 .25；已有部分中文同義詞 |
| `.agents/scripts/inject_hkjc_fact_anchors.py` `direct` | 鼻 .05、短頭 .1、頭 .2、頸 .25 |
| `hkjc_racing_engine/barrier_trial.py` `abbr` 及文字表 | 鼻 .05、短頭 .1、頭 .2、頸 .3 |
| `hkjc_racing_engine/trainer_patterns.py` `_CLOSE` | 鼻 .05、短頭 .1、頭 .2、頸 .3 |
| `hkjc_racing_engine/_facts.py` `_margin_to_float` | 短馬頭 .05、頭 .1、頸 .25；亦處理平頭及多個馬位 |
| `hkjc_reflector/scripts/review_auto_weighting.py` `_margin_to_float` | 短馬頭 .05、頭 .1、頸 .25；與上項重複 |
| `.agents/scripts/hkjc_overseas_formsheet.py` | 中文轉英文代碼，非數值換算 |
| `hkjc_reflector/scripts/hkjc_expanded_corpus.py` | 頭／頸／鼻分類，非數值換算 |

建議先確認各來源的馬位語義（尤其頭馬距離對勝馬與試閘的含義）和權威換算，再建立一份共用常數及統一解析器，caller 明確保留需要的特殊語義；不要直接假定 .25 或 .30 是官方標準。改動會影響評分／歷史分析，須先做影響及回歸評估，今次沒有修改任何換算值。
