**判決：FIX。** v3 主結果可信度有提高，值得準備賽前封存紙上 forward，但未足以簽署 leakage PASS。未發現直接將當場賽果餵入模型嘅證據。

### 1. P1｜S2、WinningTime 時點唔安全

- **S2**：`sb_full_time.py:98–107,123–146` 用事件最早 `first_seen`，但馬匹時間可被後來資料覆寫，衝突亦按全期決定。`replay_features.py:685–704` 只截事件日期，未修版本問題。
- **WinningTime**：`winning_time_speed.py:73–100,199–219` 掃全部 Formguide 重建參考表，只按往績日期截斷，冇首次可見日期。`colab_replay.py:550–565` 同樣只截賽事日期。
- 影響 `f_pace_figure_score`、`m_pace_perf`、`ability`。後者亦包含 WinningTime（`engine_core.py:866–870`）。實際污染幅度未證明。

### 2. P1｜逐類特徵審計

| 判定 | 特徵及出處 |
|---|---|
| 安全（計法） | barrier、weight、distance、field_size、pace_map、race_shape，來自鎖定名單及賽程。`replay_features.py:479–486,554–555,589–604` |
| 安全（計法） | health 純出賽間隔，實數亦只有三值。`engine_core.py:2429–2445,3306–3317` |
| 未證明 | form、consistency、class、rating、weight、track、distance、confidence，讀存檔近績、官方評分、生涯統計及場地狀況，未逐場核實抓取時間。`engine_core.py:2028–2052,2614–2644,2795–2833,2987–3039,3226–3264` |
| 未證明 | formline 用對手後續成績，writer 有日期閘，但抽唔到日期仍繼續。`inject_fact_anchors.py:1096–1097,2544–2547,2622–2626` |
| 未證明 | trial、trial_speed、preparation、form_quality、sectional、performance_quality。部分重建有嚴格往績日期，但存檔 fallback、補填來源及 L600 標準表版本未核實。`data_prep.py:361,1914–2012`、`engine_core.py:321–322,3162–3215` |
| 未證明 | jockey、trainer、horse_fit。tier、獎金、剩餘表現有早於賽日閘，但 LY 快照及歷史重建版本未證實。`engine_core.py:1717–1795,1832–1923`、`people_overlays.py:170–179,199–209` |

其餘矩陣分及場內去平均繼承來源風險（`dimensions.py:81–96`、`run_tabicl.py:62–75`）。四個識別欄冇入模型。

### 3. P1｜正式 null 同頭三主尺未完成

`evaluate.py:238–243,282–286,367–451,1063–1068` 嘅頭三混合用 `p_top3`，實際主候選用 `p_win`。洗牌亦係打亂頭馬 logit 再擬合，p=0.004975 只支持呢個測試。

合約 `docs/model-evaluation-contract.md:176–181` 要同一候選 raw Δ 場內洗牌、逐匹頭三 log-loss、20 日 warmup、每 7 日重擬合。應用現有預測另交正式尺，毋須重播引擎。

### 4. P2｜去重、主結果、護欄及 m3

獨立核對 4,748 場、46,702 匹、22,680 行預測，日期及覆蓋吻合。用已報四位小數權重重算 1,600 場，Δll **+0.019301**、AUC **+0.005339**、頭二多中 22 場，吻合報告。

去重成功處理已知 Gold Coast 重複，但仍靠共同馬名及名次推斷，未真正保存 result ID 雙向唯一（`build_v3.py:253–263,288–291`）。

m3 調用及方向正確，−0.02076，620 場／16 日，B FAIL。Stage 4 RANKING_WIN 係假設 leakage 通過嘅診斷，正式仍 REJECT（`eval_summary_v3.json:711–718,800–819,1116–1129`）。

### 5. P2｜S2 敏感度

已做免重播極端測試。固定預測及權重，剔走改善最大 16 場仍有 **+0.01271**，要剔走最大 **57 場**先抹平改善。少數孤立錯值似乎不足解釋全部，但 1/1,035 唔等於受影響場次比例，亦未涵蓋共用標準及訓練傳導。建議另做標記受影響事件及關聯場次後剔除重算 CI。

### 6. P1｜紙上 forward 開始條件

建議總指揮先凍結模型、訓練截止、校準、判決日及樣本門檻，賽前封存全名單、特徵、參考表版本、預測、時間戳及 hash，禁止賽後補寫。取得 Kelvin 新 arm 批准並登記 tracker（`AGENTS.md:69,114–119`）後，可開獨立紙上驗證，維持唔入分。

**全程唯讀，冇改檔、冇重播、冇跑檢查、冇接觸 holdout。**