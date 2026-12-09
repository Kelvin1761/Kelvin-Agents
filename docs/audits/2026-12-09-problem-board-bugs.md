# 問題板核實：AU／HKJC（2026-12-09）

**狀態：部分完成，未可當 272 條逐案結論。** 輸入為 findings 790 行（首行為統計）；AU extraction_error 253、HKJC 19。以下「線索命中」係文字搜尋而非經核實根因、可重疊；不可相加當成 272 條分類。未讀完每條原始證據，未有足夠依據列出線索以外的已確證 bug 或聲稱 HKJC 已完成。所有數據均為目前存檔，未等同賽前凍結版本。

| 根因／線索 | 類型 | 次數／範圍 | file:line | 建議修法 | 會唔會郁評分 |
|---|---|---|---|---|---|
| Facts 步速圖 going 空，Logic 後來有值 | 真 bug（上游展示／傳遞）；時間點待查 | 以下逐場次；目前每份 Facts 的 going 行均空；每份 Logic speed_map.going 均非空 | `.agents/scripts/inject_fact_anchors.py:1857,1940,1983`；`au_wong_choi/scripts/au_orchestrator.py:341` | 將可用地況帶入 Facts builder，保留來源及時間，無資料明確標未知；勿覆蓋歷史快照 | 若引擎已有地況，純補展示不改排名；如之前引擎真的空，補值可能改分，須 regression gate |
| 空 going 會套用濕地調整 | AI 誤判 | 邏輯分析；未能重播每個當時快照 | `au_racing_engine/track_going.py:45,56,138,167`；`engine_core.py:2315,2797` | 來源標籤同實際套用分開顯示 | 空字串歸好地 bucket；track_score 只計同場項、濕地項為空；wet_overlay 返回 None。合成場例外由 normalise_synthetic_going 處理；不能只靠固定 provenance 字串推斷加了濕地 |
| 對手後續試閘、異常名次、First Start 重複 | 真 bug | 現存 Facts 證據掃描：試閘 16,465 筆／2,646 馬次；First Start 2,740 筆／1,075 馬次；同日、去 First Start 前綴後同場重複 2,701 筆／1,066 馬次；非正數名次 86 筆／82 馬次。按每匹 Facts 證據區塊計，重複馬跨場次重算，類別可重疊；同日同場不能保證全部同一場 | `.agents/skills/au_racing/sb_horse_index.py:105,140,193`；`.agents/scripts/inject_fact_anchors.py:953,1050,1108` | 建索引時保存正式／試閘、賽事 ID、有效名次；標準化場名並按賽事身份去重；partial 僅表達已觀察，不當完整出賽 | formline 顯示及參考分會變；`scoring.py:129,374` form_line 非排名維度，但其他引用與總分間接路徑需逐一核對，不能斷言全部無影響 |
| 班次欄其實係相鄰賽事獎金變化，原始班次另列 | 真 bug（欄名誤導）；並非原始班次完全遺失 | 下例 1 馬多仗；全量未統計 | `.agents/scripts/inject_fact_anchors.py:840,878,2324,2352,2435`；`claw_sportsbet_form.py:858` | 明確命名「獎金推算升降」；原始班次維持獨立顯示；欲入模型必須先預登記及過 gate | 純改標籤不改分；以原始班次取代現有特徵屬模型變更 |
| 強組比例係加權分／對手數，可能大於 1 | 真 bug（Facts 標籤）；大於分母本身非算術錯誤 | 未統計所有馬；見下例 | `.agents/scripts/inject_fact_anchors.py:1108,1167,2483`；`au_racing_engine/narrative.py:1016` | 在 Facts 源頭叫「對手強度分／有效對手數」並解釋權重；注意 parser 依賴舊字串 | 單純改字需兼容 parser，否則可能影響；不得隨意改閾值 |

## 對照證據

- 12-01 Narromine R8 Facts 第 17 行 going 空；現存 R7 Logic 的 speed_map.going 和 meeting_intelligence.going 都是 Soft 6。兩者並非同場對比；逐場表下面已對每份 Facts／Logic 各自統計。Sportsbet 程式 `claw_sportsbet_form.py:493-511` 提取 track_condition，`au_daily_schedule.py:984-987` 從 NextEvents 的 trackStatus 補充；Racenet 當日原始頁未核實，不能聲稱其有或沒有。PRE_race.md 檔案未定位，無法統計。
- 12-02 Launceston R8 Facts #1 Vortistar 的 evidence：對手 Geegees Downpour 後續包含 2026-09-22 Barrier Trial Longford 第 1；表將其計入「見前三 4 次、3 勝（另有完整出賽 7 次記錄）」，標超強組。Taroona 包含 11-05 試閘第 3。這是真實存檔重現，不表示試閘扣除後一定改排名。
- 12-09 Launceston R3 Facts 的對手 Climbeverymountain 同日同場以 Launceston 與 First Start Launceston 分別出現；另有 Halen 負名次 -3。12-09 Strathalbyn R1 Facts 的對手 Trade Game 含 Gawler 2026-04-24 名次 -4。`_merge` 用原始 `(date, venue)`，未剔 First Start；`compute_form_lines_via_api` 只驗日期並累加，沒有排除試閘或非正數。partial 上名有明確分開上名率分母，但勝數仍加入強度判定。
- 12-02 Launceston R4 #1 Sh'bourne Power Facts：2026-11-20 CL3 $31,000 與 10-30 BM68 $27,000，在「班次」列均為 `=`，原始班次列分別 CL3、BM68；獎金比 1.148 不達 1.3 升班門檻。`=` 是獎金代理，不能解讀為兩場正式班次相同。
- 同 R4 #1 Facts 寫「強組比例 5.5/8」；分子為超強 2、強 1、中 0.5 之和，非強組數。narrative 有替換，但 Facts 源頭仍用舊名。

## 每個場次：Facts／Logic 的 going

數字 `空/檔案數`；Facts 使用 `- **going:**` 原行，Logic 使用 `race_analysis.speed_map.going`。只掃 AU_Racing 根目錄及 Archive 直接場次，不含 snapshot；缺檔不計入分母。資料可經賽後／早更改寫，不能當預測當時值。

| 場次 | Facts 空／總 | Logic 空／總 |
|---|---:|---:|
| 2026-12-09 Ascot Race 1-8 | 8/8 | 0/8 |
| 2026-12-09 Ipswich Race 1-8 | 8/8 | 0/8 |
| 2026-12-09 Launceston Race 1-9 | 9/9 | 0/9 |
| 2026-12-09 Sandown Race 1-7 | 7/7 | 0/7 |
| 2026-12-09 Strathalbyn Race 1-7 | 7/7 | 0/7 |
| 2026-12-09 Wagga Race 1-6 | 6/6 | 0/6 |
| 2026-12-09 Wyong Race 1-6 | 6/6 | 0/6 |
| 2026-12-01 Bendigo Race 1-8 | 8/8 | 0/8 |
| 2026-12-01 Mackay Race 1-7 | 7/7 | 0/7 |
| 2026-12-01 Narromine Race 1-8 | 8/8 | 0/8 |
| 2026-12-01 Taree Race 1-7 | 7/7 | 0/7 |
| 2026-12-02 Balaklava Race 1-7 | 7/7 | 0/7 |
| 2026-12-02 Belmont Race 1-8 | 8/8 | 0/8 |
| 2026-12-02 Ipswich Race 1-7 | 7/7 | 0/7 |
| 2026-12-02 Launceston Race 1-8 | 8/8 | 0/8 |
| 2026-12-02 Sandown Race 1-8 | 8/8 | 0/8 |
| 2026-12-02 Warwick Farm Race 1-7 | 7/7 | 0/7 |
| 2026-12-03 Albany Race 1-7 | 7/7 | 0/7 |
| 2026-12-03 Coffs Harbour Race 1-7 | 7/7 | 0/7 |
| 2026-12-03 Geelong Race 1-8 | 8/8 | 0/8 |
| 2026-12-03 Gosford Race 1-7 | 7/7 | 0/7 |
| 2026-12-03 Townsville Race 1-7 | 7/7 | 0/7 |
| 2026-12-04 Canberra Race 1-7 | 7/7 | 0/7 |
| 2026-12-04 Cranbourne Race 1-8 | 8/8 | 0/8 |
| 2026-12-04 Darwin Race 1-5 | 5/5 | 0/5 |
| 2026-12-04 Esperance Race 1-7 | 7/7 | 0/7 |
| 2026-12-04 Gatton Race 1-8 | 8/8 | 0/8 |
| 2026-12-04 Mornington Race 1-8 | 8/8 | 0/8 |
| 2026-12-04 Mudgee Race 1-8 | 8/8 | 0/8 |
| 2026-12-04 Port Lincoln Race 1-9 | 9/9 | 0/9 |
| 2026-12-04 Randwick-Kensington Race 1-6 | 6/6 | 0/6 |
| 2026-12-04 Sunshine Coast Race 1-8 | 8/8 | 0/8 |
| 2026-12-05 Albury Race 1-7 | 7/7 | 0/7 |
| 2026-12-05 Alice Springs Race 1-8 | 8/8 | 0/8 |
| 2026-12-05 Ascot Race 1-10 | 10/10 | 0/10 |
| 2026-12-05 Ballarat Race 1-10 | 10/10 | 0/10 |
| 2026-12-05 Doomben Race 1-10 | 10/10 | 0/10 |
| 2026-12-05 Geraldton Race 1-8 | 8/8 | 0/8 |
| 2026-12-05 Gold Coast Race 1-8 | 8/8 | 0/8 |
| 2026-12-05 Gunnedah Race 1-7 | 7/7 | 0/7 |
| 2026-12-05 Morphettville Race 1-8 | 8/8 | 0/8 |
| 2026-12-05 Newcastle Race 1-9 | 9/9 | 0/9 |
| 2026-12-05 Rosehill Race 1-10 | 10/10 | 0/10 |
| 2026-12-05 Toowoomba Race 1-8 | 8/8 | 0/8 |
| 2026-12-05 Wangaratta Race 1-8 | 8/8 | 0/8 |
| 2026-12-06 Armidale Race 1-7 | 7/7 | 0/7 |
| 2026-12-06 Hawkesbury Race 1-7 | 7/7 | 0/7 |
| 2026-12-06 Murray Bridge Race 1-7 | 7/7 | 0/7 |
| 2026-12-06 Pinjarra Race 1-8 | 8/8 | 0/8 |
| 2026-12-06 Rockhampton Race 1-7 | 7/7 | 0/7 |
| 2026-12-06 Werribee Race 1-8 | 8/8 | 0/8 |
| 2026-12-07 Hamilton Race 1-8 | 8/8 | 0/8 |
| 2026-12-07 Tuncurry Race 1-7 | 7/7 | 0/7 |
| 2026-12-08 Ballina Race 1-7 | 7/7 | 0/7 |
| 2026-12-08 Cairns Race 1-8 | 8/8 | 0/8 |
| 2026-12-08 Newcastle Race 1-7 | 7/7 | 0/7 |
| 2026-12-08 Stony Creek Race 1-7 | 7/7 | 0/7 |

## 問題板文字線索，並非已核實根因

272 條 extraction_error 中，賽績線／formline／對手後續字眼 162、試閘 109、距離／路程 46、步速 19、班次 11、段速 4、騎師 2；同一條可以命中多類。距離、步速等不能憑關鍵字判定根因；未完成逐條分組，不能將這些數字作根因次數。

375 條 AU＋HKJC data_gap 文字線索前五（可重疊，並非已驗證缺失）：地況 125、步速 96、段速 80、試閘 79、騎師 45。免費補法依次：Sportsbet／官方 trackStatus；免費 racecard／歷史定位；Sportsbet 公開段速；Sportsbet 公開試閘；免費 racecard 及官方人馬歷史。實際覆蓋率、授權、時點及資料質素均未驗證。

136 條 model_misuse 中按字眼初步分組、非互斥：賽績線 40、步速 33、段速 29、試閘 19、班次 17。五個可預先登記嘅假設：①賽績線按樣本量與時效收縮；②步速與跑法交互是否有增量；③段速缺失與離群值處理；④試閘證據按質量與時效處理；⑤原始班次相對獎金代理有否增量。全部只係待定假設，不代表現行模型用錯；先凍結方向、樣本及指標，僅用出生後 forward 數據評估，不使用 holdout 或自動改模型。

未完成：272 條逐案對照及互斥根因計數、HKJC 獨立核實、PRE_race 追溯、Racenet 原頁、舊預測快照與上游流轉時點、線索以外具體真 bug；上列次數不能替代這些工作。
