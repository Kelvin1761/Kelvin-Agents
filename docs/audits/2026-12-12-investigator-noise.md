# 調查員噪音審計（初步，未完成）

範圍：2026-11-22 至 2026-12-12（含首尾）；只計四類 findings_kept，每條算一項，不展開 count 欄。下表以 domain、原類型、field、claim 第一個命中的粗略關鍵詞分組；同一組可能包含不同機制，**不可以直接當重標規則**。例子按日期取首兩條；單例只列一條。7 日為 12-06 至 12-12。未逐項核對引文及現行實作，未分類不代表真 bug 或模型假設。

讀到的日期：
- au: 2026-11-29, 2026-11-30, 2026-12-01, 2026-12-02, 2026-12-03, 2026-12-04, 2026-12-05, 2026-12-06, 2026-12-07, 2026-12-08, 2026-12-09, 2026-12-10, 2026-12-11
- hkjc: 2026-11-29, 2026-12-02, 2026-12-06, 2026-12-09
- nba: 2026-11-30, 2026-12-01, 2026-12-02, 2026-12-04, 2026-12-05, 2026-12-06, 2026-12-07, 2026-12-08, 2026-12-09, 2026-12-11, 2026-12-12
- tennis: 2026-12-09, 2026-12-10, 2026-12-11

## 已核對的設計／限制

- HKJC 晨操評分關閉：`scoring.py:674`，`_leaves.py:450`；只代表關閉評分係設計，不能推論所有晨操相關聲稱都無問題。
- HKJC 場地分 policy_neutral：`_leaves.py:203`。
- AU 強組分子是加權分，可能超過分母：`au_racing_engine/narrative.py:1016`；不能因此否定另外聲稱嘅重複賽事。
- 既有調查員只喺 `pre_race_hint` 且缺 devig 時過濾 NBA 未去水比較（`review_investigator.py:1014`）；舊記錄仍有 model_misuse。歷史記錄不代表現行版本重跑結果。

## 待審分組（未作最終 verdict）

| 領域 | 原類型 | 欄位 | 粗略聲稱模式 | 21日 | 7日 | 例子 1 | 例子 2 |
|---|---|---|---|---:|---:|---|---|
| au | data_gap | class_score | 其他 | 1 | 0 | #10 唯一正式賽為 $45,000 2Y-SW，但表內班次欄缺比較標記（-），class_score 僅得 61.28。 | — |
| au | data_gap | class_score | 分數比較／差異 | 4 | 2 | 兩駒 Formguide 班次欄同為 Class: -，PRE_race 亦缺今仗班次，令只跑過 Maiden 嘅 #5 同跑慣 BM64／CL2 嘅 #8 同獲 class_score 60.0。 | #4 長期跑 BM60–BM70／HCP（50 戰 6 勝、獎金 $204,275）而 #5 只贏過 MDN-SW 及跑 CL1／0-58（7 戰 1 勝），但兩駒 class_score 均同為 60.0。 |
| au | data_gap | class_score | 場地／going | 2 | 0 | 賽前資料缺今仗場地狀況(going)及今仗班次(Class: -)，兩駒上仗班次對比均只顯示「=」，#3班次分停於60.0、#4僅62.1。 | 賽前排位表兩駒Class欄皆為「-」且步速圖going欄空白，兩駒class_score同樣得出中性分60.0，未能區分班次升降。 |
| au | data_gap | class_score | 強組／賽績線 | 1 | 1 | 兩駒賽績表 Class 欄均為「-」，模型 class_score 齊退返 60.0 且同現 class_drop_strong_formline，未能分辨 #11 近仗跑 HCP/BM70 獲季軍同 #7 贏 0-55 嘅班次差距。 | — |
| au | data_gap | class_score | 缺數據／中性後備 | 10 | 7 | 兩駒class_score與weight_score均退返中性60.0，近3仗走位消耗亦全屬「未知」而退返中等2.5/5.0。 | 兩駒 Formguide 均缺失今仗班次（Class: -），令兩駒 class_score 同退返中性 60.0，即使 #4 有 class_drop_strong_formline 旗標。 |
| au | data_gap | distance_score | 其他 | 1 | 0 | #7 未跑過 1400m，亦冇相近距離（±100m）近績。distance_score 55.0 靠推算，唔係實際往績。 | — |
| au | data_gap | distance_score | 分數比較／差異 | 2 | 0 | 兩駒從未跑過1900m(同程0:0-0-0)，因distance_score僅查精確同程紀錄，兩駒即使1800m及≥2000m表現截然不同，俱退返相同預設分55.0。 | 兩駒同程 1500m 均為 0 出賽，distance_score 僅靠精確同程紀錄同給 55.0，未有計入兩駒喺鄰近 1400m/1600m 嘅表現（#12 1400m 2戰1亞、#3 1400–1650m 4戰全上名）。 |
| au | data_gap | distance_score | 缺數據／中性後備 | 4 | 0 | #14 今仗 1100m 未跑過、冇相近近績，但 distance_score 仍有 60.57（標示 derived），等於冇數據都畀咗接近中性偏高嘅分。 | #9 全部往績都係 1250m 或以下，今仗 1312m 冇近似路程紀錄，distance_score 只係中性 55.0，路程適應係數據缺口。 |
| au | data_gap | feature_evidence_state | 小樣本／初出 | 1 | 1 | #14 係初出馬（生涯 0 場），form_score、sectional_score、form_quality_score 等多項缺實賽數據並退返 60.0（fallback/missing），confidence_score 仍達 66 | — |
| au | data_gap | form_quality_score | 小樣本／初出 | 5 | 3 | 9號生涯僅1場，form_quality_score無實測數據而退回composite fallback，卻拎到67.15高分，高過8號實測嘅50.79。 | #5係初出馬（生涯0場），缺正式賽績令form_quality_score退返60.0（fallback），反而高過有實績嘅#6（54.24）。 |
| au | data_gap | form_quality_score | 缺數據／中性後備 | 11 | 7 | #10 生涯僅得 1 場正式賽，缺乏近期質素樣本，令 form_quality_score 退用綜合後備分 58.68（fallback）。 | #1 生涯僅得 1 場正式賽事屬數據不足，performance_quality_score 與 form_quality_score 退返後備綜合分 72.46 及 73.984。 |
| au | data_gap | form_quality_score | 試閘／重複 | 2 | 0 | #4 初出馬，正式賽績 0 場，只得 1 次試閘。模型多項欄位用 fallback 或中性 60，近績質素分 60 係冇數據墊底，唔係真實表現。 | #6屬DEBUT初出馬，只有7場試閘、0場正式賽事，且試閘欠缺L600/PF數據；模型因此將form_quality_score、form_score、formline_score及pace_figure_score等多項欄位退回預設60. |
| au | data_gap | form_score | 小樣本／初出 | 8 | 4 | 兩匹馬均屬初出 0 場正式賽事，模型多項賽績與段速特徵（如 form_score、sectional_score）屬 fallback 或 missing，只能退返 60.0 中性分。 | #11 同 #13 均為初出馬（0 場正式賽事），form_score 與 sectional_score 因欠正式賽績分別以 fallback／missing 退返 60.0。 |
| au | data_gap | form_score | 缺數據／中性後備 | 1 | 0 | #3 生涯 0 場正式賽事，form_score 因 debut_form_neutral 退返中性分 60.0（fallback），高過已有 1 場正式賽賽績嘅 #6（55.59814，observed）。 | — |
| au | data_gap | formline_score | 強組／賽績線 | 1 | 0 | #13 賽績線大部分對手「未有出賽」，只有兩個零星後續（一弱一強），但 formline_score 仍有 83。數據好薄，卻畀咗偏高分數。 | — |
| au | data_gap | formline_score | 缺數據／中性後備 | 1 | 1 | #5 僅 1 場正式賽績，同場前兩名對手「未有出賽」，賽績線強組比例 0/0（待驗證），formline_score 因欠缺後續出賽數據退返中性分 60.0。 | — |
| au | data_gap | jockey_horse_fit_score | 場地／going | 1 | 0 | PRE_race.md嘅going欄位完全空白，賽前欠缺今仗場地軟硬資料；另兩駒jockey_horse_fit_score均因從未同騎師合作而退返58.0。 | — |
| au | data_gap | jockey_horse_fit_score | 缺數據／中性後備 | 49 | 25 | #8 賽績表明確列出今仗騎師 William Stanley 人馬合作 2 戰 1 勝（J/H: 2: 1-0-0），但模型仍標記 fallback 並退返 58.0。 | #10 與騎師 Melissa Julius 過往合作紀錄為 J/H 0: 0-0-0，模型欄位 jockey_horse_fit_score 證據狀態顯示為 fallback 並只給 58.0 分。 |
| au | data_gap | jockey_horse_fit_score | 試閘／重複 | 9 | 4 | #9 配騎師 Tash Faithfull 從未於正式賽或試閘策騎該駒（J/H 0:0-0-0），jockey_horse_fit_score 標為 fallback 退返 58.0 分。 | #5 今仗騎師 Luke Dempsey 曾於 11 月 5 日 Launceston 試閘策騎該駒，但 jockey_horse_fit_score 仍標記為 fallback（58.0 分），未計及該次早期試閘配搭紀錄。 |
| au | data_gap | jockey_score | 缺數據／中性後備 | 6 | 4 | 賽前排位表未提供#14及#15嘅騎師資料，兩駒嘅jockey_score及jockey_horse_fit_score均退返中性後備分（60.0及58.0）。 | #14 賽前排位未有申報騎師資料，導致模型嘅 jockey_score 退返預設中性分 60.0（jockey_missing_neutral / fallback）。 |
| au | data_gap | pace_figure_score | 場地／going | 1 | 1 | #4 復出兩仗中 Balranald R5 缺 RaceL600 及 PF L600 Delta，其餘多為休前軟/重地數值（如 2.6、4.17），風險提示指休前應分開睇，但 pace_figure_score 只得 39.27。 | — |
| au | data_gap | pace_figure_score | 小樣本／初出 | 6 | 2 | #5 唯一 1200m 亞軍仗完全冇 RaceL600 同 PF 數據，pace_figure_score (81.50) 只靠 1000m 初出跑第 5 嗰場撐起。 | #3 係初出馬（0 場正式賽事），欠缺正式賽段速數據，pace_figure_score 因 missing_neutral 退返 60.0，反而大幅高過有正式賽數據嘅 #6（36.856268）。 |
| au | data_gap | pace_figure_score | 缺數據／中性後備 | 6 | 2 | #2 近六場正式賽全跑膠沙地，Formguide 欠缺 RaceL600 與 PF L600 Delta，致 pace_figure_score 標示 missing 並退返 missing_neutral（60.384675）。 | #10 冇 L600 步速數據，pace_figure_score 用中性值（缺失），正式賽績欄 L600/RT 全空。#12 就有 PF 數據。兩匹馬喺呢項唔係同一標準比較，#10 嘅段速強弱冇被量度到。 |
| au | data_gap | pace_figure_score | 試閘／重複 | 3 | 2 | #8為初出馬僅有5課試閘而無正式賽績，pace_figure_score因缺正式賽數據標記missing並退返60.0（missing_neutral），sectional_score亦缺數據退返60.0。 | #7 初出無正式賽績且三場試閘均無 L600/PF 數據，導致 pace_figure_score 及 trial_speed_score 缺數退返中性 60.0。 |
| au | data_gap | pace_figure_score | 跑法／步速 | 3 | 2 | #1 六場正式賽有兩場合成地（Devonport Synthetic）冇 L600／PF 數據。pace_figure_score 47.38 建基於殘缺資料，卻標示 observed。 | 兩駒賽績表所有場次嘅 L600/RT 均為「-」，而 #5 上仗 Bong Bong 亦無 PF L600 Delta，pace_figure_score（73.90 對 45.32）純靠賽事級 L600 Delta 估算。 |
| au | data_gap | pace_map_score | 場地／going | 14 | 5 | 賽前步速圖缺數據：predicted_pace 未明、leaders 同 pressers 都係空，going 欄冇填。步速同場地相關欄位冇可靠根據。 | 全場步速未明、無領放馬、場地狀況空白，步速同場地相關分數缺乏可靠基礎。 |
| au | data_gap | pace_map_score | 缺數據／中性後備 | 9 | 5 | 同場全數 9 匹馬跑法均未分類且預計步速未明，our_settle 亦為空，令 pace_map_score 缺乏實際走位數據，只能純按檔位排序。 | 今場 9 匹中有 5 匹（含 #10）未分類，predicted_pace 為未明且信心 Low，#10 pace_map_score 停留中性 60.0。 |
| au | data_gap | pace_map_score | 試閘／重複 | 1 | 0 | 全場步速圖缺數據：predicted_pace 未明、pace_confidence 低、領先馬 0 匹、5 匹未分類。pace_map_score 只靠檔位排名，試閘分數亦係 missing／中性 60。 | — |
| au | data_gap | pace_map_score | 跑法／步速 | 9 | 3 | 步速圖顯示同場leaders=0、pressers=[4,8]、closers=[3,6]且pace_confidence=Clear，但predicted_pace仍為「未明」，兩駒pace_map_score齊退返60.0。 | 步速圖預測步速「未明」、冇領放馬同跟前馬，#4 屬未分類，#3 屬後上。賽前冇清晰步速劇本，模型 pace 相關欄位只可以靠不確定嘅分類。 |
| au | data_gap | performance_quality_score | 缺數據／中性後備 | 7 | 5 | #10 嘅 performance_quality_score 因缺乏有效同場相對表現樣本，退用 consistency_fallback（64.6）。 | 9號performance_quality_score因數據缺口進入fallback並照搬consistency_score嘅72.46，遠高於8號實測嘅58.05。 |
| au | data_gap | performance_quality_score | 跑法／步速 | 1 | 1 | 兩匹近3仗走位消耗均標示未知，相關消耗資訊缺失，可能限制對跑程消耗的判斷。 | — |
| au | data_gap | preparation_score | 試閘／重複 | 5 | 4 | 兩駒近10場均「0 試閘」，trial_score 缺數據退返 60.0（missing），但同試閘相關嘅 preparation_score 同 trial_speed_score 亦全退返 60.0 卻標成 observed，#9 久休 | #3 久休 129 日復出前無任何近期試閘（唯一試閘已是 2025-12-29），備戰分退回中性 60.0 卻仍標記為 observed。 |
| au | data_gap | race_shape | 跑法／步速 | 1 | 1 | 步速圖已將全部 5 駒分類（unclassified=0）且信心為 Clear，惟 predicted_pace 仍報「未明」，兩駒 race_shape 同為 60.0。 | — |
| au | data_gap | rating_score | 其他 | 1 | 0 | #7 嘅 rating_score 係 48.0（似係底值），但 PRE 檔案睇唔到 racecard rating，evidence_state 卻標「observed」。呢個差距令 #1 對 #7 喺 Rating 分上多 4.8 分。 | — |
| au | data_gap | rating_score | 場地／going | 1 | 0 | 兩駒均為處女馬且 Class 空白，rating_score 雙雙退返 fallback (61.815)；步速圖今仗場地 going 亦空白。 | — |
| au | data_gap | rating_score | 小樣本／初出 | 1 | 1 | #5同#11生涯都只出賽1場且未有評分基礎，兩駒嘅rating_score均無法讀取實質評分而進入fallback狀態（僅以class_proxy替代）。 | — |
| au | data_gap | rating_score | 缺數據／中性後備 | 19 | 6 | #5 及 #8 兩駒均缺乏評分數據，rating_score 同樣退返 fallback 值 60.0。 | #1 缺少排位評分，rating_score 退返 60.0（狀態 fallback、class_proxy），而 #5 則有 observed 評分 66.22。 |
| au | data_gap | sectional_score | 其他 | 1 | 0 | 兩匹馬嘅 sectional_score 都係 67.75，rating_score 都係 62.571584，完全一樣。但 #4 同 #5 嘅 PI 走勢明顯唔同，睇落似係共用預設值，冇反映個別馬匹嘅差異。 | — |
| au | data_gap | sectional_score | 場地／going | 1 | 0 | #13 上仗重地跑第 2 及唯一頭馬場次均缺走位及分段 PI 數據，令段速趨勢只計其餘 8 場並判為衰退，sectional_score 亦停喺 60.0。 | — |
| au | data_gap | sectional_score | 小樣本／初出 | 1 | 0 | #4 係初出馬，冇正式賽績，段速同步速數據缺失，模型用中性60填補。排第4靠嘅係填補值，唔係馬匹本身表現。 | — |
| au | data_gap | sectional_score | 缺數據／中性後備 | 19 | 9 | #5 生涯僅跑過 2 場正式賽事，段速趨勢標記為「數據不足」，令 sectional_score 維持中性分 60.0。 | #10 只有 1 場正式賽，段速趨勢顯示「數據不足」，sectional_score 退返預設 60.0（但狀態仍標為 observed）。 |
| au | data_gap | sectional_score | 試閘／重複 | 3 | 1 | 兩駒戰績表 L600/RT、消耗及試閘 L600 皆缺失，sectional_score 與 trial_speed_score 皆退返 60.0。 | #3 近四仗有三場冇段速（標「未知」），sectional_score 剛好係中性 60.0，等於冇數據就退返 60。#2 嘅試閘分亦因 disabled 而用中性 60，兩者都冇真正區分力。 |
| au | data_gap | sectional_score | 跑法／步速 | 12 | 6 | 兩駒早段步速、L600/RT、走位消耗、Video 及 Stewards 全數空白，近 3 仗消耗未知卻預設為 2.5/5.0，兩駒 sectional_score 皆退返 60.0 惟仍標 observed。 | 兩駒賽績表均欠缺個人 L600/RT 及走位消耗數據（近 3 仗消耗均為「未知」），令兩駒 sectional_score 同時退返中位數 60.0，未能區分 #5 近仗 PI 趨勢「衰退中 ⚠️」。 |
| au | data_gap | track_score | 場地／going | 105 | 46 | 賽前場地狀況(going)欄位空白，無法區分好地/軟地適應力（#2軟地7戰2勝、#11軟地2戰0勝），兩駒track_score同為59.19。 | 賽事檔 going 欄位留空造成數據缺口；#5 好地 12 戰 0 勝（兩勝全在軟地），但 track_score 仍依賴 going_stats 俾到 81.57 分。 |
| au | data_gap | track_score | 缺數據／中性後備 | 1 | 0 | #5 從未跑過 Gatton 同 860m（同場及同程均 0:0-0-0），track_score 缺數據退返 60.0；相反 #13 同場同程 2 戰 1 冠 1 亞，但距離分佈只按 ≤1100m 歸類反被標註「⚠️」。 | — |
| au | data_gap | track_score | 試閘／重複 | 1 | 0 | 賽前場地狀況(going)留空且兩駒同場0戰，試閘亦無L600分段時間，導致兩駒track_score及trial_speed_score全數退返中性60.0分，但模型仍將該兩欄標記為observed。 | — |
| au | data_gap | trainer_score | 缺數據／中性後備 | 6 | 3 | #5 練馬師近一年僅得 2 次出賽紀錄（LY: 2:0-0-1），數據不足導致 trainer_score 處於 fallback 狀態（42.88）。 | #2 練馬師 B & A Tindale 賽前欠近一年統計（LY: -），模型 trainer_score 無數據退返中性 60.0（fallback）。 |
| au | data_gap | trial_score | 試閘／重複 | 59 | 20 | #4賽績表明明有3場試閘記錄(包括11月9日Belmont 1000米試閘第1)，但模型trial_score標記為disabled_neutral／missing並退返60.0分，而#3則有計入trial_table得68.0分。 | #10 賽績表雖列有兩場試閘（2026-09-23 跑第3及 2026-09-10 跑第6），但模型 trial_score 顯示為 missing（disabled_neutral）並退返預設 60.0；而 #3 則為 observed  |
| au | data_gap | trial_speed_score | 試閘／重複 | 38 | 22 | #8 同 #9 嘅試閘紀錄都只有 WinningTime 而無 L600／PF 分段速度數據，令兩駒 trial_speed_score 齊退返 60.0 中性分。 | 兩駒所有試閘均無RaceL600/PF數據，trial_speed_score只係退返中性分60.0（trial_score亦標missing並退返60.0），但feature_evidence_state仍誤標trial_speed_sc |
| au | data_gap | weight_score | 場地／going | 7 | 4 | PRE_race.md嘅going欄位留空，令wet_track及場地/負重調整缺關鍵場地輸入；兩駒負重各有變動（#4 59.0kg、#7 58.5kg），但weight_score同告退返60.0。 | PRE_race.md 今仗場地狀況 going 欄空白，令模型無法分辨 #15（重地 5 戰 1 冠 2 亞）同 #6（軟地 3 戰全不入圍）嘅場地差異，兩駒 weight_score 均退返 60.0。 |
| au | data_gap | weight_score | 缺數據／中性後備 | 1 | 1 | #6負磅由前兩仗59.5kg大減4.5kg至今仗55.0kg，但兩駒weight_score同為中性60.0且標記observed，未反映減磅差異。 | — |
| au | data_gap | — | 其他 | 1 | 0 | #1 Formguide 有一行冇日期、冇路程、冇班次嘅賽績（18 匹出 8 名），完整賽績表冇列入，來源唔明。 | — |
| au | data_gap | — | 場地／going | 32 | 13 | #1 同 #5 均為初出馬（生涯 0 場），多項賽績與場地欄位（如 form_score、track_score、sectional_score）因缺數據退返 60.0 或 fallback／missing，步速圖全場 9 匹亦未分類。 | 賽前賽事檔案場地狀況（going）留空，且 10 駒中有 5 匹跑法未分類（unclassified），導致步速預測為「未明」、信心為 Low。 |
| au | data_gap | — | 小樣本／初出 | 8 | 5 | #11 係初出馬，form_score、sectional_score、formline_score 及 performance_quality_score 因無數據退返 60.0。 | #4 屬初出馬（生涯 0 場），數據不足令 form_score、form_quality_score、sectional_score、pace_figure_score 等多項欄位退返中性分 60.0（fallback/missing）。 |
| au | data_gap | — | 缺數據／中性後備 | 4 | 1 | 賽前步速圖 predicted_pace 係「未明」，兩匹馬過往賽事嘅早段步速、L600/RT 及近 3 仗走位消耗全部缺失（顯示「-」或「未知」），加權累積消耗退返中性預設值 2.5/5.0。 | 兩匹馬近 3 仗走位消耗全部「未知」，但仍出「加權累積消耗 2.5/5.0 中等」，等於冇數據就用中性值，唔係真實觀察。 |
| au | data_gap | — | 試閘／重複 | 3 | 0 | 兩匹皆為0場初出馬且無試閘段速/L600及場地狀況數據，21項特徵中有10項屬fallback或missing（8項退返60.0）。 | 今仗場地狀況 going 留空；兩駒均無試閘資料致 trial_score 為 missing 退返 60.0，近 3 仗走位消耗亦全數「未知」而退回中性 2.5/5.0。 |
| au | data_gap | — | 跑法／步速 | 15 | 6 | 兩駒近3仗走位消耗俱標示為「未知」，加權累積消耗同樣退返預設值「2.5/5.0 → 等級: 中等」。 | 兩匹馬近 3 仗走位消耗全部「未知」，但都填 2.5/5.0「中等」，係預設值，唔係真數據。 |
| au | data_gap | 濕地往績調整 | 場地／going | 1 | 0 | 今仗 going 欄空白，冇場地狀況。但模型仍然俾 #1 濕地調整加分（#1 有 1 場 Heavy 勝，#12 軟地 0-0-0）。濕地優勢冇今仗場地資料支持。 | — |
| au | extraction_error | class_score | 其他 | 4 | 2 | #11 上仗由 CTRY MDN-SW（$40,000）轉戰 BM58（$27,000），由處女馬賽升入評分賽卻被賽績表標記為「↓降班」。 | #8 由 2026-07-17 處女馬賽（MDN-SW，獎金42500）轉戰 2026-10-20 基準56分賽（F&M BM56，獎金27000），實屬升班卻被抽取標記為「↓降班」，原因碼亦出現 class_drop_strong_for |
| au | extraction_error | consistency_score | 跑法／步速 | 1 | 0 | #2 引擎分佈寫「中4/後1」共 5 場，但生涯只有 4 場正式賽，跑法行又寫守中 3/4 場。跑法場數自相矛盾，疑似重複計。 | — |
| au | extraction_error | distance_score | 其他 | 30 | 6 | #5 事實錨點與 Formguide 顯示同程 3 戰 0 上名（3:0-0-0），但引擎距離摘要因只睇近 8 仗而寫成「今仗 1430m: 未跑過」，前後矛盾。 | #4事實摘要只計近8仗，誤寫「頭馬距離序列: 未有頭馬紀錄」及標「今仗 ❌」，同Formguide生涯4勝及同場同程1亞矛盾。 |
| au | extraction_error | distance_score | 試閘／重複 | 1 | 1 | #11「≤1100m」僅列3場，但正式賽績表有1000、975、1100米三場；現有數字同時包含兩場試閘以外仍可吻合，惟同程欄與摘要口徑不清，未能確認錯誤。 | — |
| au | extraction_error | form_line | 強組／賽績線 | 4 | 0 | #8 賽績線綜合評估寫「強組比例 7/6」，分子大過分母，數字自相矛盾，疑似重複計。模型 form_line 因而拿滿分 100。 | #12 賽績線強組比例寫成 8.5/8，分子大過分母，比例唔可能超過 100%。呢個自相矛盾嘅數字好可能令 formline 評分偏高。 |
| au | extraction_error | form_score | 其他 | 2 | 2 | #7 近績趨勢摘要把八個 PI 值標為「近7場正式賽事」，但檔案列出只有7場正式賽；摘要數值與場數標籤不一致。 | #1 近績錨點把最近的11名寫成10th，與賽績表11/14不一致。 |
| au | extraction_error | formline_score | 強組／賽績線 | 51 | 19 | #11 賽績線強組比例出現「8.5/7」（分子大過分母超過100%），同表中包含弱組及中組對手矛盾，令 formline_score 頂滿 100.0。 | #3 賽績線「強組比例: 15.5/13」分子大過分母，數字自相矛盾，應係重複計算或抽取錯誤。formline_score 因此滿分 100，但佢近five仗名次係 7、10、11、7、8。 |
| au | extraction_error | formline_score | 試閘／重複 | 171 | 71 | #8 賽績線將試閘勝仗（如 2026-09-29）及「First Start」重複場次計入對手勝場，令 He's A Machino 1 場正式賽勝仗被計成 4 勝，強組比例高達 19/15。 | #9 賽績線同樣將「First Start Pinjarra Scarpside」重複計入 Countersunk 後續戰績，令 1 場正式賽頭馬被重複計成 2 勝。 |
| au | extraction_error | jockey_horse_fit_score | 缺數據／中性後備 | 1 | 1 | #2 賽績明示人馬合拍 J/H: 1: 1-0-0，且上仗由今仗騎師 Olivia East (A2) 勝出，但模型仍標為 fallback 僅得 58.0 分。 | — |
| au | extraction_error | pace_figure_score | 跑法／步速 | 1 | 0 | #1 York R7 嘅 L600 Delta 係 -2.318，遠離其餘各仗(約 ±1 內)，似離群值。pace_figure_score 81.6 或被單一異常值拉高，同佢上仗 11/12 唔夾。 | — |
| au | extraction_error | pace_map_score | 小樣本／初出 | 1 | 1 | 步速圖預測 predicted_pace 寫「未明」，但 pace_confidence 卻標示「Clear」；同時 #10 久休 232 日初出（初出 2 戰 0 上名）仍被排 blended_settle 第 1。 | — |
| au | extraction_error | pace_map_score | 跑法／步速 | 11 | 0 | #8 近 8 仗從未領放（近三仗 settled 5、7、6）且系統高信心評為「守中/守中(高)」，但 SpeedPos 寫 1 令 official_settle 變 8:1，被誤歸入 on_pace。 | 8匹馬賽事中步速圖official_settle出現10、11、13、15等超出出賽馬匹數之數值，#3(10)及#14(13)實與檔位／SpeedPos相同，且predicted_pace「未明」與pace_confidence「Clear |
| au | extraction_error | pace_perf | 其他 | 1 | 0 | #12 段速 PI 序列由最新排起，最新一仗係 +8，之後逐步轉差。但趨勢標籤寫「衰退中」，同序列方向自相矛盾，似係反咗時間次序。 | — |
| au | extraction_error | performance_quality_score | 跑法／步速 | 1 | 0 | #5 上仗 2026-11-03 贏對手 3.84L，但 formguide 抽成 margin:0L 及缺走位段速（F1、PI:-、段速未知），近 9 場段速趨勢亦漏計該場，其 performance_quality_score 僅得 4 | — |
| au | extraction_error | sectional_score | 其他 | 2 | 1 | #12 復出近 3 仗 L400 PI 逐場升 (+1→+4→+5)、PI 亦見回升 (+2→0→+5)，但摘要仍將整體趨勢標為「衰退中 ⚠️」（4 月休前 Fernhill 錄 -8）。 | #3近三仗PI及L400 PI均由+6/+7連跌至上仗0，但趨勢仍標「上升軌 ✅」，sectional_score更與上仗PI飆至+6嘅#4同得67.75。 |
| au | extraction_error | trial_score | 試閘／重複 | 5 | 1 | #6於2026-11-16 Cranbourne R14 1000m試閘被重複抽取兩次（分列Southside Cranbourne及Cranbourne），令試閘數誤計為7場並流入trial_score。 | #5於2026-09-02試閘Formguide出現「starters:7 finish:8/7」嘅矛盾名次，摘要表名次欄位亦因此變空白「-」。 |
| au | extraction_error | trial_speed_score | 試閘／重複 | 2 | 2 | #7 並無任何試閘紀錄（0 試閘），但 trial_speed_score 退返中性值 60.0 卻在證據狀態被標記為 observed，與無試閘事實自相矛盾。 | #7 三場試閘在賽績表同 Formguide 均無 RaceL600 或 PF 數據，但模型將 trial_speed_score 退返 60.0 之餘仍誤標為 observed。 |
| au | extraction_error | — | 其他 | 38 | 16 | #8 近績序列解讀只列 4 場「10-7-4-4（0=10th）」，與賽績表上仗實為 11/13 矛盾，亦漏咗 2025-12-20 Ascot 5/11 一仗。 | #8 同 #9 嘅「今仗 1200m」分別寫 3 場同 2 場，將 1300m 賽事計入 1200m，與事實錨點「同程」2 場及 1 場矛盾。 |
| au | extraction_error | — | 分數比較／差異 | 1 | 0 | #2 距離分佈自相矛盾：事實錨點與 Formguide 同程皆為 3:0-1-1、生涯 9:0-2-2，但摘要卻寫 1200m 5 場 (0-3-2) 及 1400m 3 場 (0-1-2)，亞季次數高於生涯總數。 | — |
| au | extraction_error | — | 場地／going | 4 | 3 | #6舊4仗無日期場地路程被踢出賽績表（包括1/5頭馬），令頭馬距離序列誤報無頭馬，又將5場1300m併入1200m(0-2-4)，同WinRange及11:1-3-1矛盾 | PRE_race.md 步速圖欄位 going 寫「未知」，但緊接下面顯示今仗場地狀況為 Soft 5，兩者自相矛盾。 |
| au | extraction_error | — | 強組／賽績線 | 1 | 0 | #6 賽績線追蹤的 7 個對手實有 3 個屬「❌ 弱組」、1 個「⚠️ 中組」、3 個「✅✅ 超強組」，但綜合評估將超強組雙倍計成「強組比例: 6.5/7」。 | — |
| au | extraction_error | — | 試閘／重複 | 5 | 4 | #13於2026-05-18 Wodonga試閘紀錄自相矛盾：賽績表及名次列寫第1名，Formguide同一行卻寫4駒出賽跑5th@800m及finish:2/4。 | #8賽前資料數字自相矛盾：事實錨點列生涯出賽9場，但完整賽績檔案標題聲稱「全數列出」卻只有7場正式賽事（另3場試閘），欠缺2場正式賽績。 |
| au | extraction_error | — | 跑法／步速 | 25 | 10 | 步速圖將#8歸類前置/跟前(#8近仗2nd@Settled)，但official_settle照取SpeedPos:9（7駒賽排第9），拉低#8 blended_settle至第4、反落後於後上馬#6(第2)。 | PRE_race.md 步速圖將 #2 歸入 on_pace，但同檔 our_settle 為 6.7、blended_settle 排第 10 位且跑法屬多變（低），分類自相矛盾。 |
| au | model_misuse | class_score | 分數比較／差異 | 1 | 0 | #1近7場正式賽全為MDN-SW且剛開齋，#7近仗跑BM56/BM58/BM62，模型卻將#1標為class_drop且class_score(62.1)高於#7(60.0) | — |
| au | model_misuse | class_score | 強組／賽績線 | 2 | 1 | #14上仗於Sandown Hillside大幅升班跑BM74僅負2.43L，且模型reason_codes明確標記class_drop_strong_formline，但其class_score仍與無降班標記嘅#3同為62.1。 | #1跑過$1M及$400k大賽並有class_drop_strong_formline標籤，#11只跑過$32k鄉鎮處女馬，但模型#11嘅class_score(62.31)高過#1(61.28)。 |
| au | model_misuse | class_score | 缺數據／中性後備 | 7 | 4 | 模型已為 #3 標記 class_drop_strong_formline 及 top_weight，惟 #3 與剛勝處女馬賽嘅 #5 之 class_score 與 weight_score 均同為中性 60.0。 | #2 近仗出戰 BM62–BM70 且 reason_codes 標記 class_drop_strong_formline，#10 近況主要跑 0-56/BM56；但兩駒 class_score 同為中性 60.0，未反映級數差。 |
| au | model_misuse | confidence_score | 分數比較／差異 | 1 | 1 | #4僅4戰(EARLY_CAREER)、無同場同程經驗且帶「久休162日後首仗；本輪尚未有正式賽表現可驗證狀態」風險旗標，但confidence_score仍給83.0，同11戰且近16日上陣嘅#9(83.0)完全相同。 | — |
| au | model_misuse | confidence_score | 強組／賽績線 | 1 | 1 | #5 僅 1 場賽績、跑法未分類（信心「低」）、賽績線強組比例 0/0 且新配騎師 J/H 0: 0-0-0，四項 provenance 皆屬缺口或低信心，但 confidence_score 仍達 82.0（僅低 #6 3 分）。 | — |
| au | model_misuse | consistency_score | 其他 | 1 | 0 | #6 引擎信心只係「低」，Type A/B 混合型，但 consistency_score 高達 88.18，confidence_score 亦有 86。穩定度同信心分同賽前文字訊號唔夾。 | — |
| au | model_misuse | consistency_score | 分數比較／差異 | 1 | 1 | #4 上名率僅 17% 且近兩仗大敗兼段速衰退中，但 consistency_score 達 69.46，高過上名率 33% 嘅 #9（55.96）。 | — |
| au | model_misuse | consistency_score | 缺數據／中性後備 | 3 | 2 | 9號得1場正式賽事，段速趨勢標明「數據不足」且跑法信心「低」，但consistency_score仍計出72.46，高過8號嘅69.76。 | #7 得 1 場正式賽績，段速趨勢數據不足且跑法信心低，模型仍以 run_style+sectional_trend+repeatability 衍生出 64.6 分 consistency_score。 |
| au | model_misuse | distance_score | 其他 | 1 | 0 | 今仗 1300m，#1 有 3 場 1300m 賽績（含 1 勝），但引擎行將今仗當 1200m，用 1200m 6 場紀錄做「最佳／今仗」，同程紀錄用錯。 | — |
| au | model_misuse | distance_score | 分數比較／差異 | 1 | 1 | #3 的 distance_score 僅依精確同程（0:0-0-0）評 55.0，未反映其 WinRange 1950m-2400m 及 ≥2000m 5場(2-1-2)⭐最佳的長途實績，反低於唯一2200m跑 7/9 的 #8（57.6 | — |
| au | model_misuse | distance_score | 缺數據／中性後備 | 1 | 0 | #11 有 3 場 ≥2000m 往績（0-1-2），而且同程 Distance 係 0 場。distance_score 只睇「同程紀錄」，所以只係攞中性 55，冇用到相近長途往績。 | — |
| au | model_misuse | form_line | 強組／賽績線 | 2 | 0 | #12 同 #1 嘅 form_line 都係 81.2，但兩者賽績線內容唔同(4.5/7 對 3.5/6)。#12 上仗又 13/15，賽績線其中兩行係弱組，分數似偏高或有統一預設值。 | #7 近 3 仗名次 10、3、10，PI 趨勢衰退，form_quality 得 47.02，但 form_line 矩陣高達 90.7。模型過度倚重呢條可疑賽績線，同本身近績嚴重背離。 |
| au | model_misuse | form_quality_score | 其他 | 5 | 1 | 模型自己標記 #4 係久休後首仗、冇正式賽可驗證狀態，但 form_quality 仍然用休前賽績計到 86，推高排名。休前表現同復出狀態冇分開處理。 | #1 被標「form_flattered」，仲係 137 日久休後首仗、未有正式賽驗證狀態。模型仍然用 78.88 嘅近績質素分做最大加分項，近績其實係 7、6、10、5 名。 |
| au | model_misuse | form_quality_score | 分數比較／差異 | 1 | 0 | #1模型已標記form_flattered風險旗且9戰僅1勝(MDN-SW $19冷勝)，form_quality_score仍高達94.73(遠高於#7的70.14) | — |
| au | model_misuse | form_quality_score | 強組／賽績線 | 1 | 0 | #6 風險標記明言休202日後復出要分開睇，但模型仍靠休前1400至1600米賽績推高近績質素分至79.75及標示強賽績線，未反映復出首仗同場同程大敗 | — |
| au | model_misuse | form_quality_score | 缺數據／中性後備 | 4 | 1 | #12 只有 2 場正式賽，生涯標記係 EARLY_CAREER，上仗 9/11 輸 2.11L，近績質素分仍高達 72.55（#10 得 55.6），成為排高佢嘅最大推力。樣本太少，數據自己都話段速趨勢「數據不足」。 | #9 僅得 1 場正式賽（EARLY_CAREER），form_quality_score 退返 fallback composite 卻高達 79.73，高於 #2 實測嘅 39.36。 |
| au | model_misuse | form_score | 分數比較／差異 | 1 | 0 | 近績序列 #1 係 6-2-4-3-6、#2 係 1-3-4-2-2，#2 明顯好啲，但 form_score 反而 #1 (73.18) 高過 #2 (71.63)。 | — |
| au | model_misuse | formline_score | 強組／賽績線 | 27 | 8 | #5 休 94 日復出首仗大敗 5.51L 且二出 1:0-0-0，risk_flags 亦明言休前休後要分開睇，但模型仍靠休前賽績線畀滿分 100.0。 | #1 的 formline_score 高達 99.7 兼標示 class_drop_strong_formline，但強組全來自 14 個月前 Geelong 負 4.85L 跑第 4 一仗，近三仗零強組且 class_score 僅 6 |
| au | model_misuse | formline_score | 試閘／重複 | 1 | 0 | #6 賽績線對手後續成績混入 Barrier Trial（試閘）並當「省賽」計，例如 Parting The Seas 同 Shaft Attack 嘅試閘出賽，令對手強度被高估。 | — |
| au | model_misuse | jockey_horse_fit_score | 試閘／重複 | 1 | 1 | #5 過往 6 仗全配 William Pike，今改配無正式賽合作(J/H 0:0-0-0)且唯一試閘只跑 7/9(-7.68L) 嘅 Fred Kersley，jockey_horse_fit_score 仍獲 62.0 高過 #1 嘅 | — |
| au | model_misuse | jockey_score | 其他 | 1 | 0 | #12 模型自己標咗 form_flattered，而且今仗距離 ≥2000m 戰績 0-0-3（標 ❌），但仍排第 4。jockey_score 84.66 嘅比重蓋過咗呢兩個警示。 | — |
| au | model_misuse | pace_figure_score | 其他 | 1 | 0 | #3 L600 環境分達 89.23（#2 僅 53.30），但 #3 近 3 仗無 L600 數據，高分僅源自半年前 1000m 低班賽；且 L600 Delta 屬賽事環境值而非馬匹自身段速。 | — |
| au | model_misuse | pace_figure_score | 場地／going | 8 | 4 | pace_figure_score 僅用未作場地／班次調整嘅賽事級 RaceL600 Delta，#5 與 #6 相差逾 24 分。 | #1與#7個人L600均缺如，模型只用未作場地軟硬校正嘅RaceL600 Delta，將#1軟地賽事當成慢段速（49.83分 vs #7 74.10分），其實同場軟地1200m #1比#7更快。 |
| au | model_misuse | pace_figure_score | 試閘／重複 | 1 | 1 | #6 pace_figure_score（67.70）高於 #10（60.70），惟 #6 正式賽 L600 Delta 均為正數（0.32 及 1.37），唯一負數（-0.57）屬 3 月試閘；#10 上仗正式賽為 -0.78（算法未明） | — |
| au | model_misuse | pace_figure_score | 跑法／步速 | 13 | 7 | #4 上仗只跑 11/13 大敗 8.46L 且沿途跌位（PI -3），但 pace_figure_score 仍憑該仗賽事整體 L600 Delta -1.726 畀高分 68.82。 | #4 無個人 L600/RT 令 sectional_score 停在 60.0，pace_figure_score 卻用賽事級 L600 Delta 畀到 83.35（#11 得 53.95），無視 #4 近3場均段速「極慢」跑第6。 |
| au | model_misuse | pace_map_score | 其他 | 1 | 0 | 全場只有 8 匹，但檔位分用 barrier_rank_big_field（大場次）邏輯。#3 檔6 扣 -0.93，#6 檔1 加 2.18，細場用大場次檔位影響可能被放大。 | — |
| au | model_misuse | pace_map_score | 場地／going | 1 | 1 | 賽前步速圖列#16為後上馬，場地資料指Doomben 1110米偏利前置及箱位；值得核對排名是否低估此戰術與場地的配合。 | — |
| au | model_misuse | pace_map_score | 缺數據／中性後備 | 2 | 1 | 賽前步速圖預測「快」，#5 係領放馬而 #2 係居中。但 pace_map_score 來源只係檔位排名（barrier_rank_big_field），冇用步速情境，兩匹都近乎中性 60 分。 | 步速圖指極快、#7屬追前馬，並明言高早段壓力有利追馬；但 pace_map_score 為中性60，可能未反映此賽形。 |
| au | model_misuse | pace_map_score | 跑法／步速 | 28 | 7 | #3實測早段留放均值2.6快過#4嘅3.7，但步速圖將#3歸類未明、#4列前領，且pace_map_score僅以大場次檔位排位，#4排1檔得62.29分高過#3排10檔嘅58.86分。 | #2同#11跑法均被評為unclassified（多變/低信心），同場已有leaders [10, 6]；但pace_map_score仍按barrier_rank_big_field對稱只計檔位（#11 1檔62.2363 vs #2 1 |
| au | model_misuse | performance_quality_score | 其他 | 2 | 0 | #11 performance_quality_score 得 19.7，主因係最近一仗 1600m 大幅升班、輸 24.54L。同一匹馬較早一仗喺 BM50 贏過，模型似乎過分倚重單一離群賽績。 | #9 近三仗跑第 8、11、6，PI 又係衰退趨勢。但模型 performance_quality_score 有 72.5，同近績走勢唔配。 |
| au | model_misuse | performance_quality_score | 缺數據／中性後備 | 2 | 0 | #9 少於 2 場正式賽且段速趨勢與信心均為數據不足／低，consistency_score 仍計出 72.46，並被 performance_quality_score 當成 fallback 照抄。 | #5有正式賽9/9(-9.60L、$45000 MDN-SW)數據，但performance_quality_score仍退返consistency_fallback(61.9)，遠高於#4實測嘅30.98308。 |
| au | model_misuse | preparation_score | 試閘／重複 | 2 | 2 | #2雖已有trial_score「disabled_neutral」，但preparation_score（trial_preparation）仍憑10月初舊試閘畀63.38分（#1為60.0），其後已跑4場正式賽。 | #11最後一仗喺2026-10-29跑第5/6名，之後40日內完全冇試閘，所有試閘都係該仗前嘅舊紀錄，但模型仍將舊試閘當成備戰表現，畀出trial_score 80.0同preparation_score 63.38。 |
| au | model_misuse | rating_score | 缺數據／中性後備 | 1 | 0 | #12 標記 class_drop_strong_formline 且跑過 $50k–$400k，但 rating_score fallback 僅 58.37（#3 為 63.71），令 class_weight (59.18) 低於 # | — |
| au | model_misuse | reason_codes | 強組／賽績線 | 4 | 3 | #6 risk_flags 警告休 156 日後需將休前後表現分開睇；復出兩仗對手均未再出，模型仍只靠休前 5–6 月敗仗賽績線觸發 class_drop_strong_formline。 | #9 的 reason_codes 標示 class_drop_strong_formline，惟近兩仗同跑 MDN-SW 班次為「=」且 class_score 僅 60.0，近三仗亦無真實贏馬對手。 |
| au | model_misuse | reason_codes | 缺數據／中性後備 | 1 | 0 | #6 原因碼標示降班強賽績線，但 class_score 僅為中性 60.0，且上仗已屬大幅降班至 BM58 仍於1175米大敗 6.17 馬位 | — |
| au | model_misuse | risk_flags | 其他 | 6 | 2 | #4 賽前已於 Darwin 同場跑過3仗取得2冠1亞，但模型 risk_flags 仍誤標「surface_transfer_unverified」。 | #5 已有 15 場 Turf 賽績、1 場同場同程，且上仗剛跑 Beaudesert 1400m Soft，模型 risk_flags 仍誤標為 surface_transfer_unverified。 |
| au | model_misuse | sectional_score | 其他 | 2 | 2 | #4 風險標籤註明「休前往績需與復出後表現分開睇」，但近 8 仗 PI 趨勢仍將復出兩仗正數（+1、+3）與休前長途負數混計為「微跌」，sectional_score 為 60.0。 | #7 PI 與 L400 PI 均呈「上升軌 ✅」（近四仗 PI 0/+6/+2/+4），sectional_score 卻只得 60.0；反觀 #8 兩項均「衰退中 ⚠️」（0/-4/+3/+2）卻獲 67.75。 |
| au | model_misuse | sectional_score | 分數比較／差異 | 1 | 1 | #6 近兩仗 950m 前置（S3→F2）僅負 0.1L 及 0.07L，因早段靠前令 PI 只得 +1 而被判「衰退中」，sectional_score 僅 67.75，低過 #7 留後（S8→F3）負 1.91L 嘅 80.09。 | — |
| au | model_misuse | sectional_score | 跑法／步速 | 1 | 1 | #9 近 4 仗有 3 仗無中途走位（段速: 未知）且 PI 趨勢為「衰退中」，卻得 sectional_score 67.75；#6 六仗齊走位兼 PI「上升軌」，反只得 60.0。 | — |
| au | model_misuse | track_score | 分數比較／差異 | 1 | 1 | #2 同場及同場同程均為 6:2-1-2（勝率 33%、入位 83%），遠勝 #6 嘅同場 13:1-1-1 及同場同程 10:1-1-0，但 #6 嘅 track_score（76.77）反而高過 #2（70.6）。 | — |
| au | model_misuse | track_score | 場地／going | 1 | 0 | 賽前 going 欄空白，但模型 track_score 用咗 wet_track 成份；#3 軟地 6 戰 2 勝，#4 軟地 9 戰未贏。濕地調整喺場地未明下仍然拉開兩馬差距。 | — |
| au | model_misuse | trial_score | 試閘／重複 | 11 | 4 | #6 兩場 1000m 好地試閘勝出（trial_score 78.0），但 preparation_score 與 #5 同為 63.38，試閘表現未反映。 | #2 That's Sid 係初出馬，兩次試閘都包尾（6/6），分別輸 5.62L 同 14.08L。模型仍然俾 trial_score 62，加上「maiden_debut_trial_boost」，排第 2。賽前試閘證據係負面，唔支持呢 |
| au | model_misuse | trial_speed_score | 試閘／重複 | 11 | 2 | trial_speed_score 直接對比唔同場地試閘（#1 Hobart 對 #5 Launceston）嘅 L600，令 #1 僅得 37.62 分低於 #5 嘅 59.00 分，無視 #1 頭馬時間更快（49.020 對 49.18 | 兩駒所有試閘均無L600/RT數據（全為「-」），但模型仍將trial_speed_score（60.0）標示為observed而非missing。 |
| au | model_misuse | weight_score | 缺數據／中性後備 | 3 | 2 | #3由上仗54.0kg大幅加磅至58.5kg，#14則由57.5kg減磅至54.0kg，兩駒今仗負重相差4.5kg，但模型weight_score俱完全相同並停留在中性分60.0，未能反映負重及磅位變動。 | #4 負重 61.5kg 並觸發 top_weight 風險旗標，但 weight_score 仍得中性 60.0，同負 59.0kg 嘅 #9 完全一樣。 |
| au | model_misuse | — | 其他 | 1 | 1 | #4 risk_flags 提示休前往績需與復出後分開睇，但段速趨勢將休前 2025 年數據與復出兩仗混計，將復出後由 PI -1（-2.75L）升至 +2（-0.57L）判成「衰退中」。 | — |
| au | model_misuse | — | 場地／going | 1 | 0 | #8 生涯已有 9 場草地賽並 3 次上名(Turf: 9: 0-0-3)，且上仗 Pakenham R5 已跑過軟地草地，但模型 risk_flags 仍標註 surface_transfer_unverified。 | — |
| au | model_misuse | — | 跑法／步速 | 2 | 1 | 步速圖顯示 #6 的 our_settle 為 5.5、跑法為「守中/守中(高)」（6/6場守中，近3仗settled為6、5、6），但 blended_settle 仍照 official_settle 取 2 並歸類為 on_pace。 | PRE_race.md 步速圖將 #4 列為 unclassified（跑法未知／無走位證據），但 official_settle 同 blended_settle 仍將 #4 排第 1（4:1）視作領放馬。 |
| au | pre_race_hint | class_score | 其他 | 1 | 0 | #5 生涯4仗全屬2歲讓賽及3歲處女馬賽，唯一勝仗為上仗1200米3歲處女馬險勝，今仗縮程1000米且從未跑過陽光海岸；反觀#1曾於3&4歲BM64及CL1入三甲，但#5班次分反較#1高。 | — |
| au | pre_race_hint | class_score | 分數比較／差異 | 6 | 4 | #6 近7仗全屬MDN-SW（15戰1勝），上仗亞季未再出且標記form_flattered，惟class_score（62.1）高於近3仗跑BM56的#8（60.0），ability_score與final_rank_score同為76. | #4 近八仗跑 Pinjarra/Bunbury $25,000 處女馬賽，級數同獎金高過 #3 近三仗 Geraldton $20,000 處女馬賽，但兩駒 class_score 同樣係 60.0 冇區分。 |
| au | pre_race_hint | class_score | 強組／賽績線 | 5 | 0 | #8賽前由$3.5萬至$4.5萬級賽事降班（reason_codes亦標示class_drop_strong_formline），但class_score仍只得60.0，與長期跑$2.2萬未贏的18戰處女馬#10相同。 | #7近仗跑2.2萬-2.7萬BM56（近兩仗第5及第7），過往跑BM62大敗第8；反觀#4屬降班(class_drop_strong_formline)，但#7 class_score仍停喺60.0無升班扣減。 |
| au | pre_race_hint | class_score | 缺數據／中性後備 | 2 | 1 | #7模型reason_codes已標記class_drop_strong_formline（降班強賽績線），但class_score仍維持中性60.0，未反映降班訊號。 | #3 獲 reason_codes 標註 class_drop_strong_formline，但 class_score 仍僅得中性 60.0，反低於上仗升班跑 7/9 的 #8（62.1）。 |
| au | pre_race_hint | consistency_score | 其他 | 5 | 2 | #10屬生涯18戰0勝(Win% 0%)嘅5歲處女馬，近仗屢次入位未能出頭，但模型risk_flags為空且consistency_score高達98.74。 | #4近5仗PI趨勢顯示「衰退中⚠️」且L400 PI「微跌」，復出後兩仗Newcastle俱見PI -2（較慢）並失位，生涯5戰0勝且三出1:0-0-0；惟模型consistency_score仍達83.32。 |
| au | pre_race_hint | consistency_score | 分數比較／差異 | 1 | 1 | #9上仗守中(S5)1600m入Q3負1.5L(PI +2)，同程3次上名皆守中(S5/S8)，大敗(PI -7)源於領放(S1)，惟段速仍標「衰退中」，令consistency_score(70.06)低於#4(80.32)。 | — |
| au | pre_race_hint | consistency_score | 小樣本／初出 | 1 | 0 | #5 跑法多變、PI 趨勢「衰退中 ⚠️」、初出 2:0-0-0 且唯一頭馬在 1400m（今仗縮程 1250m），但其 consistency_score 高達 96.34，遠高於 PI 上升軌嘅 #8（69.76）。 | — |
| au | pre_race_hint | consistency_score | 跑法／步速 | 3 | 1 | #2 賽前跑法明確標示為「多變／低信心」（近三仗 settled 為 6、3、11），但依賴 run_style 嘅 consistency_score 卻高達 99.04，反高於「守中／高信心」嘅 #5（80.32）。 | #11 賽前引擎信心「低」、跑法信心「中」（近三仗 settled 1→5→1 波動）且 PI 及 L400 PI 段速趨勢均為「衰退中 ⚠️」（上仗 PI -4 極慢），但 consistency_score 卻高達 98.74。 |
| au | pre_race_hint | distance_score | 其他 | 26 | 14 | #11從未跑過1500m以上並被標記今仗1705m無相近近績，#2則曾於1600m及2100m上名；但模型只睇同程紀錄(0-0-0)，兩駒distance_score同給55.0，#11 risk_flags亦為空。 | #5 唯一頭馬喺 1200m，唯一 1000m 戰績為 6/8（負 10.56L），但 distance_score 合併 ≤1100m 計得 60.57。 |
| au | pre_race_hint | distance_score | 分數比較／差異 | 7 | 2 | 今仗跑 1900m，#3 生涯 5 仗全跑 1600–1623m，系統亦標示「未跑過且無相近近績 (±100m) ⚠️」；反觀 #10 已跑過 1715m 及 2050m，但兩匹馬的 distance_score 卻同為 55.0，未有區分 | #9 同程 13 場未贏過（0-3-1），今仗相近 1200m 亦只係 0-0-2。模型 distance_score 仍有 60.2，高過 #11 嘅 57.8。 |
| au | pre_race_hint | distance_score | 場地／going | 2 | 1 | #11 兩場生涯勝仗全在 1400m-1430m，且同場同程 2:1-0-1、同程 19:2-3-3，但距離分佈只計近3場濕地1400m標為「❌」，distance_score 亦同冇同場同程往績嘅 #4 同得 64.0。 | #4近績距離以1901米以上為主，1550米帶僅1仗未上名；今場1550米及Canterbury同場同程往績均未上名，屬距離／場地疑慮。 |
| au | pre_race_hint | distance_score | 小樣本／初出 | 1 | 1 | #7 今仗 1300m 屬初出兼無相近路程近績（±100m）且抽外檔 15 檔，risk_flags 卻為空，distance_score 更與曾跑 1200m 嘅 #4 同得 55.0。 | — |
| au | pre_race_hint | distance_score | 強組／賽績線 | 1 | 0 | #3 今仗 2100m 屬 ≥2000m 組，賽前紀錄 0-2-1 已標示為最佳距離，賽績線亦評「極強」(7/8)，仲有降班強賽績線 reason code。呢啲正面線索喺最終排名 20 入面幾乎冇反映。 | — |
| au | pre_race_hint | distance_score | 缺數據／中性後備 | 1 | 0 | #8 今仗 1300m，但自己標明最佳係 ≤1100m，1200m 組別只有 1 場(0-0-1)，而且 0 勝、生涯 3 場。模型 distance_score 只係中性 55，仍排第 1，並帶 form_flattered 風險旗。 | — |
| au | pre_race_hint | final_rank_score | 其他 | 3 | 1 | #2 生涯僅兩戰草地零上名且草地轉場未驗證，加上久休 126 日，雖已觸發兩項 risk_flags，track_score 仍保持 60.0 且 final_rank_score 未見任何折讓。 | #2 賽前市場價 $4.20，#12 係 $12.00。#2 近 3 仗有 2 次入季軍，市場睇好 #2 多過 #12。模型排 #2 第 6、#12 第 4，冇反映呢個市場訊號。 |
| au | pre_race_hint | final_rank_score | 小樣本／初出 | 1 | 0 | #3賽前新閹割(Gelded)、初出1:0-0-0兼休243日，模型亦標記form_flattered及未有正式賽驗證，但health_score僅spell_only得59.0，final_rank_score仍等於ability_sco | — |
| au | pre_race_hint | form_quality_score | 其他 | 23 | 13 | #4 近3仗全數前列轉弱跑第6（負3.21至6.1L、PI -4/-5/-5、段速極慢），但段速趨勢仍標「穩定」，consistency_score 達 86.03、form_quality_score 達 77.19，高估近況穩定度。 | #3 上仗跑第 8，輸 6.7L，近兩仗 PI 轉負（-2、-1），段速趨勢標示衰退。模型仍俾佢 form_quality 87.5，近況轉差呢條賽前線索冇反映。 |
| au | pre_race_hint | form_quality_score | 分數比較／差異 | 3 | 1 | #8 今仗跑2015m，生涯唯一勝仗正是2000m（1戰1勝）；近3仗6-6-6全屬1218m–1600m較短途且段速較快（PI +2/+4/+4），但form_quality_score僅54.40，遠低於#6的98.27。 | #7 近仗全跑 $80,000 RTG 66+ 至 72+（曾贏 72+，Ascot 72+ 復出僅負 2.36L）且二出 3:1-0-1，但 form_quality_score 僅 60.05，遠低於近勝僅 $40k–$60k 級別及外 |
| au | pre_race_hint | form_quality_score | 場地／going | 3 | 1 | #7 風險標記寫明休前 2 歲重地及膠沙敗績要同復出後分開睇，但模型仍將該兩仗拉低 form_quality_score 至 70.58，未反映復出 1100m 僅負 0.4L 兼 PI +2 升勢。 | #4上仗6萬Ascot 1800m跑第4(-2.12L)，前仗1400m短於勝程(1570-2000m)及軟地(0-0-0)8萬賽均標[-]，近績質素分僅51.37。 |
| au | pre_race_hint | form_quality_score | 小樣本／初出 | 2 | 1 | #2 上仗係休 269 日復出即大幅升班跑 BM70 2100m 兼初出 4 戰 0 勝，今仗降班返勝程，賽前 form_quality_score 僅 34.31（#4 為 67.02）。 | #3 生涯贏馬路程 1400–1812m、今仗 1100m 同程 2:0-0-0 且無相近近績，加上初出 3:0-0-0，但 form_quality_score 仍達 87.74，risk_flags 亦未標記大幅縮程風險。 |
| au | pre_race_hint | form_quality_score | 強組／賽績線 | 4 | 2 | #5 生涯僅 2 仗且賽績線評估為弱 (強組比例 0/2)，上仗 $21 跑第 2 嘅冠季軍亦未再出賽，但 risk_flags 空白且 form_quality_score 高達 96.89。 | #15生涯20戰僅1勝（5%勝率）兼近10仗全屬處女馬賽，上仗險勝0.06L；#14曾於BM66入季且賽績線強（7/13），但class_score同為60，form_quality_score大幅偏向#15。 |
| au | pre_race_hint | form_quality_score | 試閘／重複 | 4 | 4 | #5 久休 129 日無復出賽績且試閘負 7.68L，form_quality_score 仍高達 98.69；#1 剛跑 2/7(-0.40L) 兼三出 1:1-0-0 僅 80.92，兩駒 preparation_score 亦同為 6 | #4休161日復出且最近800米試閘包尾6/6，上仗2350米MDN HWGT大敗12.5L兼L600 Delta慢至+4.028，風險旗標亦警告form_flattered，但form_quality_score仍高企78.53。 |
| au | pre_race_hint | form_quality_score | 跑法／步速 | 2 | 1 | #14 上仗 1000m 跑第 3，只差 0.72L，路程同今仗 1007m 接近，而且班次同上仗一樣。呢個近期近距離表現可能未被模型充分反映。不過佢生涯 18 仗未贏過，賽前步速圖又預測極快而佢係領放馬，所以只屬弱線索。 | #4 近兩仗名次雖只第5及第6，但僅負2.26L及1.90L且同場同程錄L600 Delta -0.81與PI +3；其form_score卻低至48.0（惟pace_figure_score達66.31）。 |
| au | pre_race_hint | form_score | 其他 | 12 | 8 | #1上仗CL1跑第7（負3.1L）拉低form_score（56.78 vs #7 61.33），但該仗屬休102日後復出首戰、縮程1100m且首跑好地；今返主場同程1200m（2戰1勝）。 | #6 久休後首仗，Last 10 同段速趨勢均見衰退，上仗 9/9 大敗，首出紀錄 0-1-0。模型 form_line 99.7 同 risk_flag 都未能反映狀態未經驗證嘅風險。 |
| au | pre_race_hint | form_score | 分數比較／差異 | 2 | 2 | #13 上仗都會 1350m 領放僅負 1.17L 跑第 5，今仗減至 55.0kg 縮程返強項 1200m（曾負 0.21L 得亞軍），但模型 form_score(58.47) 及 class_score(59.18) 低於 60，we | #2 生涯勝率 43% 且剛於 11-26 贏馬（#1 上仗 7/12 大敗 6.82L、勝率 29%），但模型 form_score 竟給 #1（67.82）高過 #2（59.28）。 |
| au | pre_race_hint | form_score | 場地／going | 2 | 1 | #13風險標籤提示休前往績須與復出後分開睇：休前Heavy重地大敗（負7.1及9.09馬位），復出後兩仗轉Good好地追近至第5（僅負2.17及4.0馬位），惟form_score仍僅55.65。 | #8 賽前有強軟地及中距離往績：軟地8戰4勝，1301–1500米近績2戰全勝；可作正面提示，但模型分數仍偏低。 |
| au | pre_race_hint | form_score | 小樣本／初出 | 1 | 1 | #2 上仗 8 名（負 3.05L）屬休 133 日後初出跑嫌短 1250m 省賽 $55000 CL2，今仗二出增程至 1350m 最佳途程並有同場同程亞軍，但 form_score 僅 65.15，遠低於 #1 的 78.67。 | — |
| au | pre_race_hint | formline_score | 其他 | 1 | 1 | #11對手強度分6.5/6中有4.5分嚟自2026-04-16 Echuca R2，但該仗#11其實大敗11.66個馬位得10/12，強敵往績難以反映#11自身實力。 | — |
| au | pre_race_hint | formline_score | 強組／賽績線 | 3 | 2 | #7 近仗上季 Balaklava 1050m 跑第 5（-4.58L）。模型自己都標 class_drop_strong_formline，但最終只排第 6。賽績線有被重複計數嘅問題，呢條線索只算輕度。 | #4上仗同場同程僅負Wounded Eagle 0.3L，#3上仗卻大敗4.96L予同一頭馬；騎師Anthony Darmanin亦轉騎#4，但兩駒formline_score同為90.7。 |
| au | pre_race_hint | health_score | 其他 | 2 | 0 | #11 賽前顯示首次加佩前腳棒蹄鐵（Bar Plates (Front) FIRST TIME）及綁舌帶，但模型 health_score 只睇 spell_only 給 60.0，risk_flags 亦為空，未反映裝備警號。 | #5 距離上仗僅隔 4 日（Days: 4）匆匆再出，但 health_score 標示為 spell_only 並保持 60.0，risk_flags 亦無任何急出恢復風險提示。 |
| au | pre_race_hint | health_score | 分數比較／差異 | 1 | 0 | #2 久休 154 日首仗並由 1600m 縮程跑未勝過嘅 1200m，尚無正式賽驗證狀態；#6 同樣曾休 154 日但 14 日前已復出贏 2.25L 證明狀態，惟兩駒 health_score 僅差 2 分。 | — |
| au | pre_race_hint | health_score | 場地／going | 1 | 1 | #10 久休 233 日復出且初出 2:0-0-0、生涯 15 仗全跑好地未曾跑軟地（今仗 Soft 5），risk_flags 亦標記狀態未驗證，惟 health_score 為 59.0，final_rank_score 與 abili | — |
| au | pre_race_hint | health_score | 小樣本／初出 | 6 | 4 | #3賽前首次佩戴眼罩(Winkers FIRST TIME)兼卸除交叉鼻帶，且生涯三戰全屬初出(3:0-1-1)兩度上名；但模型無裝備欄位，health_score只計久休日數同#4一樣得59分。 | #9 生涯兩場頭馬全數來自初出（1st Up 5: 2-1-1），但 health_score 僅計 spell_only 俾 59 分，忽略其極強初出往績。 |
| au | pre_race_hint | health_score | 試閘／重複 | 3 | 2 | #2 生涯 3 捷有 2 捷來自初出（1st Up: 5: 2-0-0），賽前亦有 11-26 1300m 試閘跑 2/3；health_score 僅依 spell_only 扣至 59.0，忽略初出往績及試閘。 | #1 Formguide 顯示有新變動「Changes: Gelded」，閹後十一月兩試閘分別大勝 3.05L 及 4.13L；惟模型 health_score 只標「spell_only」（59.0），並將久休 141 日單純列為風險。 |
| au | pre_race_hint | jockey_horse_fit_score | 其他 | 1 | 1 | #4係全場唯一前領馬兼人馬合拍7戰3冠2亞，#7則從未跑過Ballina及1300m、近12個月0勝兼預計包尾守第8，但騎師人馬夾分僅差2.16。 | — |
| au | pre_race_hint | jockey_horse_fit_score | 小樣本／初出 | 1 | 1 | #11 上仗屬休後初出（6770x9），今仗係二出；佢二出戰績為 8:2-1-0（生涯 3 勝佔 2 場），遠勝初出 10:0-0-1，但包含 stage_stats 嘅 jockey_horse_fit_score 退返 fallback | — |
| au | pre_race_hint | jockey_horse_fit_score | 試閘／重複 | 1 | 1 | #1 騎師 Nathan Punch 曾策騎該駒出賽（J/H 1:0-0-0）兼試閘贏過 1 課，相反 #10 騎師屬首次執韁（J/H 0:0-0-0），但兩駒 jockey_horse_fit_score 同為 60.0。 | — |
| au | pre_race_hint | pace_figure_score | 場地／going | 2 | 0 | #6 嘅 pace_figure_score 遠低於 #2（45.83 對 69.95），因欄位依據全場 RaceL600 嘅 L600 Delta；#6 較慢正值出現於軟重地，唯一好地仗為 -1.66。 | #13休後兩戰好地末段L600 Delta為0.1及0.82（勝過#3好地1.12及1.405），但pace_figure_score反低於#3，疑受休前重地敗績拖累。 |
| au | pre_race_hint | pace_figure_score | 跑法／步速 | 3 | 3 | #9 近 6 仗有 5 仗跑 Soft/Heavy 令 L600 Delta 偏慢（3.72），唯一 Good 地跑 0.04 其實快過 #4 上仗 Good 地 0.06，卻令 pace_figure_score 僅得 47.07。 | #10 嘅 pace_figure_score 高達 84.700798，但賽績表所有 L600 Delta 均來自 2025-12-28 至 2026-04-21 嘅 2000m–2500m 賽事，距今逾 232 日且今仗縮程跑 1856 |
| au | pre_race_hint | pace_map_score | 缺數據／中性後備 | 3 | 2 | 步速圖預計 #7 官方走位排第 1（跟前），而且冇領放馬。模型嘅 pace_map_score 只係用「大場檔位」邏輯俾咗中性 60，冇反映 7 匹小場、檔位 1 嘅前置優勢。 | 步速圖顯示今場零領放馬，#12係唯一跟前馬（blended_settle排第1），反觀#8排15檔守中；惟模型pace_map_score只計大場次檔位而給予#12中性60.0分，忽略其單騎領放戰術優勢。 |
| au | pre_race_hint | pace_map_score | 跑法／步速 | 49 | 24 | 今場只得 1 匹領放及 0 匹跟前馬，#9 近三仗前置（settled=2, 1, 4；blended_settle=3），但 pace_map_score 只按檔位排名僅俾 59.45 分。 | 賽前步速圖明確預測「極快」步速且 3 駒前領（含 #5），並指前領易受壓；但模型 pace_map_score 只用檔位計（barrier_rank_big_field），忽略步速壓力。 |
| au | pre_race_hint | pace_perf | 跑法／步速 | 1 | 1 | 賽前速度圖預測步速「極快」、指出高速早段會利好後上馬；#10 列作後上，呢個條件性優勢未見反映喺偏低嘅 pace_perf。 | — |
| au | pre_race_hint | performance_quality_score | 其他 | 2 | 2 | #9 雖已標註 risk_flags: form_flattered（唯一頭馬屬 4 駒 10k 處女馬賽、上仗 10k 0-50 大敗 5.42L 兼 L600 Delta 2.64），performance_quality_score  | #13 慣常後上（信心高）且 1400m 曾僅負 2.77L，唯一大敗 18.5L 係 1600m Soft 違常前置（3rd@800m），拉低 performance_quality_score 至 28.87。 |
| au | pre_race_hint | performance_quality_score | 分數比較／差異 | 2 | 2 | #10 風險旗標已警告休前往績需與復出後分開睇（復出兩仗俱第 6 輸逾 4 馬位），但 performance_quality_score 仍高達 76.45，大幅高於上仗亞軍 #3。 | 兩駒同場同程同地對賽績顯示：#5於11月8日以同磅負Wax On Wax Off 2.12馬位，而#9於11月29日僅負同一對手0.71馬位，但#9表現質素分(37.45)遠低於#5(59.25)。 |
| au | pre_race_hint | performance_quality_score | 小樣本／初出 | 1 | 0 | #2 上月同場同程負 57.5kg 跑第 2 擊敗 #3；另兩場大敗屬初出（二出 8:2-5-0）及大幅升班至 15 萬蚊賽，但寬恕欄全為[-]，拖低表現質素分至 30.61。 | — |
| au | pre_race_hint | preparation_score | 其他 | 3 | 3 | #1今仗首次除去Winkers且屬休後第二仗增程至1400m（上仗1200m僅負4.33L、L600 Delta -0.14），但模型preparation_score維持60.0且reason_codes為空。 | #6 近 12 個月五仗全未上名，且末段追前趨勢標為衰退；模型 preparation_score 仍有 63.38，或未充分呈現近期狀態風險。 |
| au | pre_race_hint | preparation_score | 缺數據／中性後備 | 1 | 1 | #5今仗屬休後第二仗（二出），Formguide顯示佢生涯「二出」往績達3戰2冠1亞（100%上名）；但模型風險提示只警告休後表現未定，preparation_score仍停喺中性60.0，未有計入強勁二出往績。 | — |
| au | pre_race_hint | preparation_score | 試閘／重複 | 5 | 3 | #6屬休後第二仗（二出4:0-1-1），上仗復出從10檔後上+4個位兼段速較快，但preparation_score只睇試閘而給中性60.0。 | #4久休140日後復出且休後零試閘（最近試閘為2026-05-12），未有賽績或試閘驗證狀態，但preparation_score仍得60.0。 |
| au | pre_race_hint | race_shape | 跑法／步速 | 1 | 0 | 步速圖顯示今場0頭馬領放（leaders=0）而#13排blended_settle第2並為唯一on_pace，惟模型race_shape僅等於大場次檔位分(61.91)，不過6匹馬未分類致步速預測未明。 | — |
| au | pre_race_hint | reason_codes | 其他 | 4 | 1 | #2 賽前裝備有變：Bubble Cheeker 首次除去。模型 reason_codes 係空，冇反映呢個裝備變動。 | #5 賽前有「Blinkers OFF FIRST TIME」（首次除眼罩）配備變動，且上仗僅負 0.06L 跑亞軍，但模型 reason_codes 未反映此變動。 |
| au | pre_race_hint | risk_flags | 其他 | 6 | 4 | #1 生涯11戰0勝、近8場正式賽全跑≤1100m（同程1戰未上名），賽前已標示1230m「未跑過且無相近近績 ⚠️」，但模型 risk_flags 為空。 | #7 今仗首次增程跑 1600m 且無 ±100m 相近近績，上仗 1400m 更見末段 PI -7 極慢衰退，但模型風險標記為空且信心分達 85.0。 |
| au | pre_race_hint | risk_flags | 小樣本／初出 | 1 | 1 | #5 賽前資料明示「今仗 1300m: 未跑過且無相近近績 (±100m) ⚠️」，但模型 risk_flags 欄完全留空（[]），未反映距離與初出風險。 | — |
| au | pre_race_hint | risk_flags | 試閘／重複 | 2 | 2 | #3 未跑過今仗 1200m 亦無 ±100m 相近近績（四次試閘全在 850–1050m 且 0 勝），兼首次加配三項配備，但模型 risk_flags 仍為空陣列。 | #5 有 138 日未出賽，近期試閘第二；模型風險旗亦記錄久休，但未見其影響排名的證據，故只能視為賽前需留意因素。 |
| au | pre_race_hint | risk_flags | 跑法／步速 | 1 | 0 | #11 僅出賽 2 場且從未跑 1400m（亦無 ±100m 近績）、排 12 檔且步速圖料列尾位（blended_settle 9），但模型 risk_flags 為空。 | — |
| au | pre_race_hint | sectional_score | 其他 | 9 | 5 | #8上仗1000m大熱$1.75領放潰敗包尾7/7（PI -6、段速極慢），今仗增程至1221m無相近近績，但sectional_score仍給60.0且無risk_flags。 | #6 早段留後時 PI 達 +2 至 +7（較快／極快），近 3 仗轉用領放（S1）令 PI 變 0/-9/-3 並標為「衰退中」，sectional_score 僅 60.0。 |
| au | pre_race_hint | sectional_score | 分數比較／差異 | 8 | 2 | #2近3仗PI全為正數(+3/+2/+4、較快)且段速趨勢上升，包括同場Ascot R1後上擊敗領放轉弱嘅#11(PI -1)；#11整體趨勢衰退中卻獲sectional_score 67.75，高過#2嘅60.0。 | #3 近3仗敗7.2至11.5馬位，PI 與 L400 PI 皆警告「趨勢: 衰退中 ⚠️」，L600 偏慢；惟模型仍給 #3 高於 #10 的 sectional_score（62.74 vs 60.0）及 consistency_sco |
| au | pre_race_hint | sectional_score | 缺數據／中性後備 | 11 | 8 | #8有PI及L400 PI衰退中警告，上仗1600m大敗12/15(-11.63L)兼首次加眼罩，但sectional_score仍維持中性60.0，未反映段速衰退。 | #1近3仗PI(+3,+2,+2)及段速趨勢均屬「微升」，但sectional_score僅得中性60.0；反觀#4趨勢「衰退中 ⚠️」卻獲67.75。 |
| au | pre_race_hint | sectional_score | 試閘／重複 | 1 | 1 | #1因上仗越級1400m百萬大賽大敗(PI -11)令段速被判「衰退中」及sectional_score只得60.0；其實同級1200m僅負0.06L(+4)，復出兩試閘全勝兼初配Norton Bit。 | — |
| au | pre_race_hint | sectional_score | 跑法／步速 | 2 | 0 | #3 近兩仗 PI 回升至 +1/+1 且上仗 1595m L600 Delta 達 -0.657（pace_figure_score 82.30），惟段速趨勢仍標「衰退中」，sectional_score 僅 60.0 低於 #5 的 6 | #5 PI 趨勢屬「衰退中 ⚠️」且僅隔 4 日出賽，今仗步速預計極快又將佢列為前領（高壓利後追），但 sectional_score 與 health_score 均停喺 60.0。 |
| au | pre_race_hint | stability | 其他 | 1 | 0 | #1 近績 PI 同 L400 PI 都係衰退中，上仗升班 1800m только跑第 7（-5.37L）。但 stability 93.55、form_quality 93.55 偏高，仲帶 form_flattered 風險旗，賽前已 | — |
| au | pre_race_hint | track_score | 其他 | 1 | 1 | #6 同場 2 戰皆敗實為 1000m 短途（同場同程 0 戰），反而近 1250–1300m 同程 3 戰兩度入季（3:0-0-2），同場敗績受路程太短影響而拉低 track_score。 | — |
| au | pre_race_hint | track_score | 分數比較／差異 | 1 | 0 | #7 同場 Ascot 10 戰 3 勝 3 季（上名率 60%），高於 #4 嘅 5 戰 1 勝 1 亞（40%，近兩次跑 Ascot 分別第 13 及第 7），但模型 track_score 反而將 #4（75.97）排高過 #7（74 | — |
| au | pre_race_hint | track_score | 場地／going | 4 | 3 | #6同場同程11戰1勝3亞1季，#7只跑過1次達爾文1200m輸5個馬位（同場同程0戰、上名僅見軟地），但track_score只差4分（69對65） | 今仗掛牌 Soft 5，#10 生涯 15 戰全跑好地、軟重地 0 出賽，但 track_score 達 65.0（高於有軟重地勝仗嘅 #2 56.56），亦無軟地風險標記。 |
| au | pre_race_hint | track_score | 小樣本／初出 | 1 | 0 | #10 同場（Ascot）8 戰 4 冠 1 季、同場同程 4 戰 2 冠 1 季且初出 5 戰 1 冠 2 位，同場同程往績明顯優於 #4（5 戰 1 冠 1 亞、4 戰 1 冠 1 亞），但兩駒 track_score 同為 75.97 | — |
| au | pre_race_hint | track_score | 試閘／重複 | 2 | 0 | 今仗於 Hobart 舉行，#1 曾於 Hobart 試閘（6 匹跑第 2）而 #5 只曾於 Longford 及 Launceston 試閘；Chloe Wells 亦曾試閘策騎 #5 及 #1 後今仗揀騎 #1，但 #1 之 track | #6近兩場試閘皆跑第2且負0.00L，曾4次於Mornington及4度由騎師Zac Spain試閘，trial_score達80；惟欠正式賽及PF數據，track_score與trial_speed_score均為60。 |
| au | pre_race_hint | trial_score | 試閘／重複 | 16 | 8 | #11 三場試閘有兩場跑第 8（最近 11-16 好地 8/10 輸 3.83L，10-19 400m 8/9 輸 5.93L），僅 11-02 軟地 0.01L 險勝，模型卻給 trial_score 71.0 並觸發試閘加分。 | 同日同程（2026-11-16 Lark Hill 950m Good）試閘，#6 負 2.70L 嘅組別頭馬時間 58.690 比 #3 負 0.52L 嘅 59.060 快 0.37 秒，且 #6 曾勝 950m 試閘，但 trial_ |
| au | pre_race_hint | trial_speed_score | 試閘／重複 | 2 | 2 | #13 有三場試閘，近兩場分別得第2及第3；模型 trial_score 89，但 trial_speed_score 仍係中性60，未見有把試閘名次直接納入速度評分。 | #9最近試閘1000米得第2，PF L600 Delta為0.43；模型trial_speed_score逾82，或未充分區分其與更早1050米試閘表現。 |
| au | pre_race_hint | weight_score | 其他 | 2 | 0 | #15 上仗升班負 60.0kg 敗陣前曾連奪 3 場前三（含同場 Gatton 季軍），今仗減磅至 55.5kg 但 weight_score 仍得 60.0，且首度加裝前蹄防震墊。 | #5前仗1600m高磅賽負70.0kg跑第3，今仗大減10.5kg至59.5kg，但weight_score只得60.0（同負60.0kg有top_weight旗嘅#1一樣）；上仗同場同程抽11檔蝕位大敗仍交+2較快PI，今仗轉4檔。 |
| au | pre_race_hint | weight_score | 分數比較／差異 | 8 | 3 | #6 同 #12 同場跑 Wagga R2 時，#6 負 62.5kg 僅輸 55.0kg 嘅 #12 0.96L（2.33L 對 1.37L）；今仗 #6 減磅至 55.5kg 對 55.0kg，兩駒 weight_score 仍同為 6 | #1 負 61.0kg 並觸發 risk_flags「top_weight」，#8 只負 55.5kg（輕 5.5kg），但兩駒 weight_score 同為 60.0，負磅差異未有喺該欄反映。 |
| au | pre_race_hint | weight_score | 場地／going | 1 | 0 | #1 負頂磅 60.5kg（標記 top_weight）而 #4 只負 56.0kg 輕 4.5kg，但兩駒 weight_score 同為中性 60.0（PRE_race going 欄亦空白）。 | — |
| au | pre_race_hint | weight_score | 缺數據／中性後備 | 4 | 1 | #14 上仗同程負 60.0kg 僅敗 1.13L，今仗大幅減磅至 57.0kg（-3kg）；#11 則由 57.5kg 加至 58.5kg（+1kg），惟兩駒模型 weight_score 均為中性 60.0，未有反映。 | #6上仗復出負重61.5kg跑1100m僅負0.49L得第3，今仗大幅減磅6kg至55.5kg兼進入二出(3:1-1-0)，但weight_score與僅減0.5kg嘅#9同得中性60分。 |
| au | pre_race_hint | — | 其他 | 26 | 11 | #9 賽前 Formguide 顯示首次戴眼罩（Blinkers FIRST TIME），但模型特徵 provenance 同 reason_codes 均無配備轉變提示。 | #4近四仗三度跑第二全屬1300至1600米並靠前競跑，而1000至1200米三戰全敗(第6、4、7)且早段多守中後(S8、S5、S3)，今仗縮回1200米卻被當作前領馬。 |
| au | pre_race_hint | — | 小樣本／初出 | 1 | 1 | #3風險標籤僅警示休後第二仗及需分開睇休前往績，但忽略其生涯二出往績為5戰1冠2亞(顯著好過初出6戰0冠)，且復出首仗已跑第3僅負0.6馬位。 | — |
| au | pre_race_hint | — | 試閘／重複 | 2 | 2 | #7 今仗屬生涯次仗（2nd Up）並首次加配眼罩（Blinkers FIRST TIME），但賽前模型 preparation_score 只睇試閘且 reason_codes 留空。 | #5 賽前重戴綁舌帶（Tongue Tie AGAIN）且近仗 2026-11-09 試閘 1/7 贏馬，兩場 2YO 正式賽分別遇重地及 8 萬 2YO SWP 外檔，但模型未見配備變動欄位。 |
| au | pre_race_hint | — | 跑法／步速 | 1 | 0 | #9 兩場正式賽早段守 2 及 4 位，步速圖 our_settle 亦排 3.2（比 #8 嘅 3.3 更前），但仍被歸入 unclassified 同「多變」。 | — |
| hkjc | data_gap | distance_fit | 分數比較／差異 | 1 | 0 | 兩匹馬路程紀錄唔同：12號1800m只跑過1場，8號有2場，但 distance_fit 同為53.1998，似係冇足夠樣本而用咗預設值，路程適性欠缺實質數據。 | — |
| hkjc | data_gap | distance_fit | 缺數據／中性後備 | 2 | 1 | #4 冇 1400m 同程賽績，distance_fit 因 missing_neutral 退返 61.5，高於有同程實績嘅 #1（53.1998）；distance_score 亦改用最佳路程計。 | #2 未跑過 1000 米同程且目標有效樣本為 0，路程適性退返中性來源，模型 distance_fit_score 標記 missing_neutral 並給 61.5。 |
| hkjc | data_gap | distance_fit_score | 缺數據／中性後備 | 4 | 2 | #3從未出賽今仗1600米（同程0-0-0-0），路程適性V2因目標有效樣本為0.0而退回neutral 60.00分，模型score_provenance亦標記distance_fit_score為missing_neutral。 | #7 從未跑過 1400m（同程 0 場），路程適性 V2 因目標樣本為 0 退返中性 60.00 分，distance_fit_score 標記為 missing_neutral，distance_score 只能改用最佳路程估算。 |
| hkjc | data_gap | formline_strength_score | 場地／going | 1 | 0 | #8 在港出賽 0 場（DEBUT），無本地段速、場地、路程及賽績線樣本，多項指標（formline_strength_score、margin_trend_score、consistency_score 等）全部退回 60.0 中性分。 | — |
| hkjc | data_gap | horse_health | 缺數據／中性後備 | 1 | 0 | 2號馬賽績短評有兩宗健康紀錄：氣管有血、右前腿不良於行。模型卻標「medical_record_unknown」，horse_health 只係中性60，健康資料冇入到模型。 | — |
| hkjc | data_gap | margin_trend_score | 小樣本／初出 | 2 | 1 | #12在港僅跑兩場，頭馬距離趨勢標註「數據不足」，margin_trend_score 直接退返中性分 60.0。 | #12僅出賽2場，頭馬距離、評分及走位趨勢均屬「數據不足」且無今仗配備數據，margin_trend_score退返60.0。 |
| hkjc | data_gap | margin_trend_score | 缺數據／中性後備 | 3 | 1 | #6 在港僅出賽 2 場，頭馬距離趨勢顯示「數據不足」，加上沙田草地有效樣本為 0，令 margin_trend_score 退返中性 60.0 分。 | #12 得兩場出賽紀錄，頭馬距離趨勢標示「數據不足」令 margin_trend_score 退返 60.0，但模型嘅 confidence_score 仍給 83.0，同出賽13場嘅 #6 完全一樣。 |
| hkjc | data_gap | risk_score | 其他 | 2 | 1 | #6 模型出現「medical_record_unknown」數據缺口，令 risk_score 同 horse_health 降至 55.0，但賽績檔其實已記錄 09/05/2026「氣管有血」健康問題。 | #4 上仗賽後報告已列明患有喘鳴症並標記健康問題，但模型 risk_flags 仍顯示 medical_record_unknown，反映結構化健康數據缺口。 |
| hkjc | data_gap | risk_score | 缺數據／中性後備 | 1 | 0 | 9號模型標記medical_record_unknown（risk_score 62.0），顯示缺乏獨立醫療紀錄欄位，相關健康事件僅見於13/06賽事短評「（氣管有血。）」。 | — |
| hkjc | data_gap | track_going_score | 場地／going | 3 | 2 | 兩駒track_going_score因policy_neutral同設60.0分且Shadow暫不入分，令模型未能計及9號沙田草地63.9分表現及12號往績集中跑馬地嘅場地差異。 | #8 從未出戰沙田全天候 1200 米（同場同程 0-0-0-0、有效樣本 0.0），場地性能與路程適性 V2 因無數據退返中性 60 分，track_going_score 亦為 policy_neutral 60.0。 |
| hkjc | data_gap | trackwork_trend_score | 晨操 | 2 | 1 | 晨操摘要顯示#5「操練加壓中」(體能85/復刻96)而#12「操練放緩」(復刻57)，但兩駒 trackwork_trend_score 皆為 60.0，未反映差異。 | #2 同 #9 晨操 digest 均已提取且數據明顯有別（備戰程度 45 對 70、復刻信號 56 對 84），但兩駒模型 trackwork_trend_score 同 trackwork 統一退返 60.0。 |
| hkjc | data_gap | trackwork_trend_score | 缺數據／中性後備 | 1 | 0 | 兩駒晨操雖標示已提取且備戰程度(90 vs 70)與復刻信號(94 vs 76)有別，但模型晨操分同退返60.0中性值，未反映差異。 | — |
| hkjc | data_gap | — | 其他 | 1 | 0 | #10 賽績檔案顯示「無今仗配備數據」，存在賽前配備資料缺口。 | — |
| hkjc | data_gap | — | 小樣本／初出 | 1 | 1 | 3號為初出馬，缺乏班次、路程及往績數據，模型多項欄位（form_score、speed_score、class_score、distance_fit 等）退返中性 60.0。 | — |
| hkjc | extraction_error | distance_score | 其他 | 1 | 0 | #8 海外 1200m 有 1 冠 3 亞 1 季，摘要卻錯判未有頭馬及最佳距離 0m，令 distance_score 僅 56.0 兼標 distance_unproven。 | — |
| hkjc | extraction_error | form_line | 強組／賽績線 | 2 | 0 | 8號賽績線標「強 5/9」，但表內9個有評級對手只有3個係強組／超強組（靖哥哥、魅力知福、竣誠駒），另有3個弱組。強組比例被高估，form_line 因而得86。 | 2號馬賽績線「強組比例: 15/13」分子大過分母，不合邏輯。表內只有7個超強組，卻評為「極強」。form_line 因而被推高到96。 |
| hkjc | extraction_error | formline_strength_score | 強組／賽績線 | 10 | 8 | #12 賽績線表列 9 匹後續出賽對手實為 3 超強、1 中、5 弱組（跑第 2 該仗兩對手皆弱組），卻誤計為「強組比例 6/9」極強，令賽績線強度分推高至 93.0。 | #8 賽績線綜合評估顯示「強組比例: 18/15」，分子高過總對手數 15 匹（超過 100%），存在明顯數字自相矛盾或重複計算錯誤。 |
| hkjc | extraction_error | margin_trend_score | 其他 | 7 | 4 | 6號頭馬距離趨勢以左新右舊排列（剛戰勝4-1/2馬位排最左），卻錯標為「📉擴大中」並令margin_trend_score跌至48.0，與剛戰大勝4-1/2馬位矛盾 | #8 近六場應有6個頭馬距離，但頭馬距離趨勢僅列5項，漏計第3場贏「頸位」一仗，疑因文字距離未轉成數字。 |
| hkjc | extraction_error | margin_trend_score | 分數比較／差異 | 1 | 1 | 兩駒近仗亞軍嘅中文頭馬距離（#12「短馬頭位」、#8「頭位」）喺頭馬距離趨勢抽取時被漏計，只保留數字場次，#12 因而顯示為「擴大中」，兩駒 margin_trend_score 同為 48.0。 | — |
| hkjc | extraction_error | speed_score | 其他 | 1 | 0 | 6號剛戰同場同程跑1.07.66(-1.29s)、能量106、L400 22.92均屬近6戰最佳（亦快過11號剛戰1.08.40），但摘要竟標為衰退/下降/退步中，疑受見競賽事件一戰拖累，speed_score僅58.65 | — |
| hkjc | extraction_error | trainer_score | 晨操 | 1 | 0 | 賽前資料對 #8 練馬師記載自相矛盾：馬匹檔案寫「呂健威」，晨操檔案卻寫「巫偉傑」，存在提取不一致或未同步問題。 | — |
| hkjc | extraction_error | — | 其他 | 26 | 15 | #14 近兩仗短評明言「出閘時勒避及失地」及「出閘笨拙…須等待空位出現」，但寬恕認定均留空「[-]」，未能抽取明顯受阻藉口。 | #1 歷史資料警告已註明 18/03/26 屬退出（WV、名次 0），但「近6場騎師歷史」第 6 場仍計入 18/03/26（名次 0），漏計 04/03/2026 亞軍紀錄。 |
| hkjc | extraction_error | — | 場地／going | 3 | 1 | #12較舊賽績清楚列出沙田1600米賽績，路程適性V2亦寫明沙田場地基準原始樣本為5，但個別場地性能(Shadow)卻顯示沙田草地有效樣本0.0/原始0，數字自相矛盾。 | 12號Shadow場地性能寫沙田草地「有效樣本0.0/原始0」，但同檔較舊歷史明列其365日內曾跑4場沙田1400至1600米（均不入前四），漏計該批沙田賽績。 |
| hkjc | extraction_error | — | 小樣本／初出 | 9 | 0 | 11號香港已出賽8場屬ESTABLISHED馬匹，但晨操摘要正面訊號卻出現「初出備戰完備」矛盾標籤 | 兩駒分別已在港出賽35場及17場（ESTABLISHED），但晨操報告仍錯標「初出備戰完備」，屬抽取標籤錯誤。 |
| hkjc | extraction_error | — | 強組／賽績線 | 3 | 2 | PRE_horse_11.md 賽績線綜合評估寫「強組比例: 14/15」，但下方15個對手紀錄已有5個標為「❌ 弱組」（非弱組最多10/15），摘要比例與明細表自相矛盾。 | #6 賽績線摘要寫「強組比例: 2/10」，但下表十條已出賽紀錄全屬 0 勝（3 中組、7 弱組），並無任何強組或超強組，摘要比例與表格紀錄矛盾。 |
| hkjc | extraction_error | — | 晨操 | 2 | 1 | #14 晨操明細表將 2026-11-11 跑馬地草地 1200M（奧璇璧、4/12）正式賽事誤抽入晨操紀錄並標為「其他」，與賽績表第 1 場重複計入。 | #2 威利金箭嘅練馬師喺賽績檔寫桂福特，但晨操檔卻寫方嘉柏，兩份賽前資料練馬師欄位自相矛盾。 |
| hkjc | model_misuse | class_score | 分數比較／差異 | 1 | 0 | #9近6仗取勝及上名皆來自四班谷草1650m，三班上仗負113磅跑泥地第6、同程0-0-0-2；#5曾勝三班沙田1600m且同程2-3-1-7，但#9的class_score反高於#5且只有#5被標class_edge_unproven。 | — |
| hkjc | model_misuse | distance_fit | 其他 | 2 | 1 | 今場屬沙田 AWT 1200m，#12 沙田 AWT 樣本為 0（同場同程 0 場）且 1200m 6 戰 0 勝，模型卻直接用同程草地紀錄將 distance_fit 評至 82.92（distance_score 72.0），亦無風險標 | #5 同程 0-0-1-5、同場同程 0-0-0-1 且被標「今仗 ❌」（最佳距離 1400m），路程適性 V2 僅 60.00 分，但模型仍給 distance_fit 82.92 及 distance_score 72.0。 |
| hkjc | model_misuse | distance_fit | 分數比較／差異 | 2 | 1 | #1 同程 20 戰 5 勝（路程適性 V2 62.32 分），#9 同程僅 2 戰 0 勝（V2 59.95 分），但兩駒模型 distance_fit 同 distance_score 竟完全相同（82.92 同 72.0）。 | #1同程5勝2亞1季、同場同程4勝，遠勝#12同程0勝（0-0-2-6）及同場同程1戰未上名，但兩駒模型distance_fit同為82.92、distance_score同為72.0，未有區分實績差距。 |
| hkjc | model_misuse | draw_score | 分數比較／差異 | 1 | 0 | 賽前檔位統計顯示 #1 檔13上名率 27.0%（高於平均 22.1%），#4 檔8上名率僅 19.0%；但模型反而畀 #1 draw_score 49.98 兼標記 draw_pressure，#4 則有 63.39。 | — |
| hkjc | model_misuse | draw_score | 缺數據／中性後備 | 6 | 3 | #6 抽 7 檔屬不利檔位（上名率 15.0%），#8 抽 5 檔屬中性（上名率 32.0%），但兩駒嘅 draw_score 同樣畀 64.15 分，未有反映 #6 排外不利。 | #5檔13統計上名率27.0%(中性)而#12檔9僅14.0%(不利)，但兩駒模型 draw_score 均完全相同地給出 49.98。 |
| hkjc | model_misuse | formline_strength_score | 強組／賽績線 | 5 | 2 | #11 巨靈神賽績線綜合評估為「✅✅ 極強」，但模型 form_line 與 formline_strength_score 僅得60.0；反觀 #1 可靠大師賽績線評估為「中弱 (2/10)」，模型卻給81.0，兩者相反。 | 12號賽績線綜合評估明確為「❌ 弱 (強組比例: 0/10)」，但模型仍給其78.0分，僅比「中強 (強組比例: 4/9)」嘅9號（80.0分）低2分，評分與賽績線評估矛盾。 |
| hkjc | model_misuse | formline_strength_score | 缺數據／中性後備 | 2 | 1 | #5賽績線評估為「弱 (強組比例: 1/9)」，模型卻畀77.0高分；相反#12賽績線為「極強 (強組比例: 2/3)」，模型僅退返中性60.0，強弱完全倒掛。 | 賽績線評估 #8 屬「強 (10/15)」，模型卻只給中性 60.0 分；相反 #6 僅評「中弱 (2/10)」，模型卻給 78.0 分，兩駒賽績線分數明顯倒置或未正確套用。 |
| hkjc | model_misuse | jockey_score | 分數比較／差異 | 1 | 0 | 兩匹馬同樣只有1次人馬組合紀錄（0勝1入Q、均名2.0），騎師分卻相差23分（#7 83.33 對 #12 60.35）。賽前資料入面冇任何騎師數據可以解釋呢個差距。 | — |
| hkjc | model_misuse | risk_flags | 其他 | 1 | 0 | #1 近六仗全跑第三班（包括 01/10/2026 沙田1400m 第5負1馬位），過往跑第四班亦有冠亞季佳績，今仗降入 C4 卻仍被模型標記為 class_edge_unproven。 | — |
| hkjc | model_misuse | trackwork_trend_score | 晨操 | 7 | 4 | 兩駒晨操均已提取且屬操練加壓中（#1 備戰程度=90、復刻信號=94，#4 分別為 70、84），但模型將兩駒 trackwork 同 trackwork_trend_score 一律評為 60.0。 | #1 同 #9 晨操已提取且訊號有別（#1 操練穩定、備戰90；#9 操練加壓中、快操遞增至54.7），但兩駒模型 trackwork 及 trackwork_trend_score 均同停於 60.0。 |
| hkjc | model_misuse | trackwork_trend_score | 缺數據／中性後備 | 8 | 4 | 11號及6號晨操摘要均顯示「狀態: 已提取」，備戰程度分別為100及60，來源亦標明trackwork_digest，但兩駒嘅trackwork與trackwork_trend_score全退返60.0中性值 | #6 同 #8 晨操均顯示「操練加壓中」及備戰程度 85 分，但兩駒嘅 trackwork_trend_score 同 trackwork 同樣只得中性 60.0 分，未有用到晨操摘要。 |
| hkjc | model_misuse | trackwork_trend_score | 試閘／重複 | 3 | 2 | 兩駒晨操摘要均顯示「已提取」，#2 操練放緩但備戰程度=95且有艾道拿試閘，#10 操練加壓中且備戰程度=70，但兩駒嘅 trackwork 同 trackwork_trend_score 全部係 60.0，未有區分。 | #5同#7嘅晨操摘要均標明已提取（如備戰程度80對70、#5有試閘），但模型兩駒嘅trackwork及trackwork_trend_score俱停喺中性60.0，未有採用已提取晨操訊號。 |
| hkjc | pre_race_hint | class_score | 其他 | 1 | 0 | #12海外PDF顯示澳洲3yo G3亞軍及G2季軍佳績，但模型僅計在港2仗，給出 class_score 54.0 及「class_edge_unproven」標籤。 | — |
| hkjc | pre_race_hint | class_score | 分數比較／差異 | 1 | 1 | #8 評分由58跌至50（降班中，過往三班1000m曾跑第2及第3），#4 評分則由50升至56（穩定），但模型 #8 class_score（64.0）反低於 #4（66.39）。 | — |
| hkjc | pre_race_hint | class_score | 缺數據／中性後備 | 2 | 1 | #2 近四仗全跑第三班，今仗降入第四班作賽，但模型 class_score 只得 58.0（低於中性 60），亦低過只贏過四、五班嘅 #10（60.0），未有反映降班優勢。 | #7 曾於四班 1200m 跑第 4，現降至五班兼評分跌至 37，同時今仗「除去 XB」轉配，但模型 class_score 停於中性 60.0 並只標記 class_edge_unproven。 |
| hkjc | pre_race_hint | distance_fit | 分數比較／差異 | 1 | 1 | #14 唯一同程 1400m 敗仗（17/05）賽前已標「受阻蝕位」，且其「路程適性 V2」達 63.44 分高於 #12 的 60.96 分，但模型仍因該仗判 distance_record_weak 及 distance_fit 僅 5 | — |
| hkjc | pre_race_hint | draw_score | 分數比較／差異 | 1 | 1 | #10排1檔（勝率22.0%/上名40.0%），#1排2檔（勝率10.0%/上名36.0%），但兩駒模型draw_score同為77.05，1檔明顯更高勝率優勢未有拉開差距。 | — |
| hkjc | pre_race_hint | draw_score | 缺數據／中性後備 | 2 | 1 | 6號排10檔於沙田AWT1200m上名率26.0%高於場均25.6%且屬中性，同場同程曾自11檔以1W1W低消耗領放得亞，但模型仍給draw_score 49.06並觸發檔位風險旗標 | #2 排9檔屬中性（上名24.0%，不利檔為10-12檔），且過往谷草1200米曾喺9檔留前鬥後（8-6-3）跑第3及11檔贏馬，但模型仍標示 draw_position_mismatch 並將 draw_score 壓低至 49.41。 |
| hkjc | pre_race_hint | form_score | 其他 | 10 | 6 | #8 休後 161 日降班至評分 55 分、體重轉輕 14 磅兼觸發大幅配備變動（+B/-CP），但模型 reason_codes 為空，form_score 僅計近六場 1600/1650m 敗績。 | #9近兩季上名率高度依賴潘頓（7戰2勝5上名）及最佳途程1650m，今仗轉配希威森（曾策四班沙田1600m第7負6馬位）並跑0-0-0-2的1600m，但form_score(59.9)未反映騎師與途程落差而大幅領先#5(46.8)。 |
| hkjc | pre_race_hint | form_score | 場地／going | 1 | 0 | #7 form_score（47.65）只計近六仗名次，未扣減近兩仗谷草 12 檔極高消耗及沙田 14 檔受阻蝕位；今仗回師較佳嘅沙田草地（62.6分，惟 track_going_score 鎖定 60.0）兼初戴 CP 並已草閘試戴。 | — |
| hkjc | pre_race_hint | form_score | 強組／賽績線 | 1 | 0 | #5 form_score（66.46）主要由第四班弱組勝仗支撐（強組比例僅 1/9），上仗初升第三班負 124 磅已於 250 米處再無餘力（L400 24.45、後段比標準慢 1.30s），今仗加磅至 128 磅。 | — |
| hkjc | pre_race_hint | form_score | 跑法／步速 | 4 | 2 | #2 觸發大幅配備變動（上仗 B/TT 轉今仗 CP/TT，過往最佳第四正係戴 CP1），加上近四仗有受阻蝕位及步速極端寬恕，但模型只靠 last_6_finishes 評 form_score 為 48.18。 | #12上仗(22/11)屬「極慢步速/步速極端」，實際步速修正偏差由+0.89s改善至+0.68s且末段造22.86，但受第8名次影響 form_score 僅得 46.12。 |
| hkjc | pre_race_hint | horse_health | 缺數據／中性後備 | 1 | 0 | #3 君達得上仗（25/10/2026）賽後報告明言「氣管內有很多血」且末段轉弱，但模型健康風險標記仍為 medical_record_unknown，horse_health 亦給 63.0（高於中性 60），明顯忽略該賽前健康警號。 | — |
| hkjc | pre_race_hint | jockey_score | 分數比較／差異 | 2 | 1 | 6號配黃智弘人馬合作3戰2冠1亞100%入Q且親操9次，勝過11號配潘頓合作1戰0冠0位，惟jockey_score僅源自th01_trainer_context而給6號64.46分（低於11號81.92分） | #10今仗換回唯一曾策騎入三甲嘅金誠剛（1戰1季，上名率100%），但騎師分只計th01_trainer_context，致#10低於#6（53.69 vs 60.58）。 |
| hkjc | pre_race_hint | margin_trend_score | 跑法／步速 | 1 | 0 | #9 上仗 01/11/2026 走位 (5W3W4W)、極高消耗兼「走外疊，沒有遮擋」負 8-1/4 馬位，寬恕認定仍為 [-] 未獲寬恕，令頭馬距離趨勢壓低至 48.0（#1 為 76.0）。 | — |
| hkjc | pre_race_hint | reason_codes | 其他 | 1 | 1 | #8 過去五仗一直戴 B，今仗觸發 SIP-HV2「大幅配備變動 (+PC / -B)」轉用 PC，但模型 reason_codes 為空陣列，未有標示轉配備線索。 | — |
| hkjc | pre_race_hint | reason_codes | 試閘／重複 | 1 | 0 | #1 今仗由無配備改配 B/TT（觸發 SIP-HV2 大幅配備變動）且 17/11 曾戴眼罩 B 試閘 1200m（1.09.92），但模型 reason_codes 為空、trackwork 僅 60.0。 | — |
| hkjc | pre_race_hint | risk_flags | 其他 | 4 | 0 | #8 過往三場同程 1200m 雖只得 0-0-0-3，但全數抽中不利檔位（12、9、7 檔），當中兩場屬第三班（一次僅負 1-1/2 馬位），四班一仗負重 135 磅；模型僅標記 distance_record_weak。 | #6 從未出戰沙田草地（同場同程 0-0-0-0），賽前體重急劇增加 21 磅兼排不利 7 檔，但模型 risk_flags 完全空白。 |
| hkjc | pre_race_hint | risk_flags | 晨操 | 1 | 1 | #3 今仗負磅由上仗勝出時 126 磅加至 135 磅、馬體重顯著轉重 +13lb 至 1130 磅、完成時間偏差退步（上仗 +1.95s）且晨操放緩，但 risk_flags 為空。 | — |
| hkjc | pre_race_hint | speed_score | 其他 | 3 | 2 | 兩駒上仗（11/11谷草1650米）同場跑，9號第5名（1-1/4馬位、L400 23.39、能量103）明顯優於第11名嘅12號（7-1/2馬位、L400 24.62、能量92），但模型speed_score反給12號較高。 | #10近期同程L400均快過#6（22.99受阻跑第3贏#6、22.73極高消耗仍有餘力），但近3仗平均偏差混入1650米(+1.70s)拉低速度分至63.55（#6為77.95）。 |
| hkjc | pre_race_hint | speed_score | 分數比較／差異 | 1 | 0 | #2 完成時間偏差改善中，近 3 仗平均 +0.60s（剛戰 +0.21s）；#10 偏差退步中，近 3 仗平均 +0.75s（剛戰 +1.42s）兼 1200-1600m 後段衰退，但 #10 speed_score（63.55）仍高過  | — |
| hkjc | pre_race_hint | speed_score | 跑法／步速 | 1 | 1 | #9剛戰1400m步速偏慢（修正偏差+0.13s）且直路受阻至二百米始望空、能量升至100，但段速剖面仍被判「後段衰退」。 | — |
| hkjc | pre_race_hint | track_going_score | 場地／going | 4 | 1 | 今仗沙田AWT 1200m，#11 巨靈神海外泥地/膠沙4戰全勝（含兩場1200m大勝），Shadow計出65.1分但暫不入分，track_going_score以policy_neutral給60.0。 | #12跑馬地草地Shadow 63.0分(原始7)且沙田路程基準原始5場；#3沙田草地Shadow 62.3分(原始4)。但兩駒track_going_score同取policy_neutral 60.0，未計入個別場地性能。 |
| hkjc | pre_race_hint | trackwork_trend_score | 晨操 | 7 | 4 | 兩匹馬雖已提取晨操 digest 且狀態明顯分歧（#14 操練加壓中、體能維持 85；#3 操練放緩、體能維持 60 且有風險訊號），但兩者模型欄位 trackwork 及 trackwork_trend_score 均同為 60.0，未反 | #3賽前晨操顯示「操練加壓中」（體能維持=85、備戰程度=70、復刻信號=84），#12則為「操練放緩」（復刻信號=57）；但模型兩駒trackwork_trend_score同為60.0，未反映晨操差異。 |
| hkjc | pre_race_hint | trackwork_trend_score | 缺數據／中性後備 | 5 | 4 | 8號近21日冇快操，只踱步同游水，備戰程度得45、復刻信號25，晨操有「純水療無快操」風險訊號。模型 trackwork 仍給中性60，冇扣分。 | #11 晨操摘要顯示「操練加壓中」（體能維持85、備戰70、復刻84），#8 則為「操練放緩」（復刻57），但模型兩駒 trackwork 同 trackwork_trend_score 均只得中性 60.0，未反映晨操強弱差異。 |
| hkjc | pre_race_hint | trackwork_trend_score | 試閘／重複 | 1 | 0 | #12 晨操明確標示「操練放緩」為風險訊號、正面訊號為無、復刻信號僅 57，兼無試閘及今仗騎師巴度從未策騎操練；但模型 trackwork 與 trackwork_trend_score 仍保持中性 60.0。 | — |
| hkjc | pre_race_hint | weight_score | 其他 | 2 | 0 | 同場同程(21/06/26) #14走外疊僅負#8 1-1/4馬位，今負115磅對131磅反蝕20磅變受讓，惟weight_score只計rating_gap反低10分。 | #11 巨靈神評分由60連降至46，並由10戰0勝嘅巫顯東換配減7磅嘅黃寶妮（上仗曾策 #1 跑第3），負磅118磅比 #1（135磅）輕17磅；但 weight_score 按 rating_gap 只給54.0（#1 得70.0）。 |
| hkjc | pre_race_hint | weight_score | 跑法／步速 | 1 | 1 | #1今仗負磅由上仗124磅大增至132磅（過往負134至135磅兩仗皆不入前四），同時體重較上仗顯著轉輕14磅、L400及走位PI亦標示衰退中，但weight_score僅以rating_gap計得70.0。 | — |
| hkjc | pre_race_hint | — | 其他 | 2 | 2 | #4 今仗除去眼罩改回單戴 TT 並重返沙田三班 1000 米（同場同程 1-1-1-1，先前戴 TT 跑同班同程獲 1 冠 1 亞 1 季），近六仗評分未反映此配備與途程配合。 | #6今仗初戴眼罩(B)，且賽前兩課戴B快操造49.7及51.5，但模型欄位與reason_codes均無反映此配備變動訊號。 |
| hkjc | pre_race_hint | — | 晨操 | 1 | 0 | 9號今仗配備變動為「初戴 CP」，賽前自11月23日起快操亦已配CP/XB操練，但模型欄位與reason_codes均無反映配備變動訊號。 | — |
| hkjc | pre_race_hint | — | 跑法／步速 | 1 | 1 | 7號休出189日，近仗能量由84跌至78、步速修正偏差轉慢（+0.30s→+0.98s），且賽日騎師霍宏聲並無參與近期晨操。 | — |
| nba | data_gap | exp_minutes | 其他 | 2 | 0 | 賽前資料得單一 leg 檔案，只有 l10_rate 同 exp_minutes。冇對手、傷兵、角色或近期板數分佈，所以模型 p 嘅支持度無法覆核。 | 賽前封包得一個 leg 檔，只有 l10_rate 同預計上陣分鐘。冇樣本場數、對手防守、傷病或陣容資料，所以睇唔到 exp_minutes 同 l10_rate 有幾可靠。 |
| nba | data_gap | l10_rate | 其他 | 2 | 0 | 封包只有 l10_rate 同預計上陣分鐘，冇對手防守、籃板環境或傷兵等賽前資料，12+ 籃板呢條線嘅支持基礎單薄。 | PRE_leg.json 得 L10 命中率 0.8 同預計上場 27.2 分鐘，冇對手防守、樣本場次明細、角色或傷病資料，冇辦法核實 model_p 同 L10 嘅差距（0.6837 對 0.8）。 |
| nba | model_misuse | model_p | 分數比較／差異 | 4 | 0 | 賽前模型機率 model_p (0.6386) 低過賠率 1.42 嘅隱含機率 implied_p (0.7042)，即預期價值為負（邊際 -6.56%），但仍被選入 SGM 組合。 | 賽前 model_p (0.7393) 低過賠率 1.28 嘅 implied_p (0.7812) 達 0.0419（期望值 0.9463 < 1），而 l10_rate 為 0.8；模型已顯示此腿為負 EV，納入組合屬錯用模型信號。 |
| nba | pre_race_hint | model_p | 分數比較／差異 | 9 | 4 | 賽前模型預測勝率 model_p (0.6263) 低於賠率 1.58 嘅隱含勝率 implied_p (0.6329)，未開賽已呈負期望值，顯示欠缺正優勢嘅賽前信號被忽略。 | 賽前模型預測命中率 model_p（0.657）低於賠率 1.47 嘅隱含機率 implied_p（0.6803），賽前已顯示負期望值（edge 約 -2.33%），但呢個負邊際線索被忽略而仍將該腿放入組合。 |
| tennis | data_gap | data_quality_score | 分數比較／差異 | 1 | 1 | 整體及兩名球員（1306、3298）嘅 data_quality_score 均為 65，快照內亦未見球員近況或技術統計特徵，顯示賽前數據可能唔完整（未見評分標準）。 | — |
| tennis | data_gap | data_quality_score | 缺數據／中性後備 | 1 | 1 | 整場及兩位球員（1209、1242）賽前 data_quality_score 均為 0，缺乏有效特徵數據，但模型仍給出 0.7813 原始概率。 | — |
| tennis | data_gap | odds_status | 其他 | 1 | 1 | 賽前快照標示 odds_status 為「賠率時點未核實」，缺少已核實嘅賠率時點數據。 | — |
| tennis | data_gap | — | 其他 | 1 | 1 | 資料夾只見模型揀選快照，冇賽前馬手資料或特徵明細可供覆核。 | — |

## 未完成

上述分組尚未逐條判斷真 bug、已知設計或假設，亦未計任何重標後數字。需要檢查引文、現行 code 與歷史修復；不可將整個粗組自動重新標籤。現工作環境 `.agents` 為唯讀，未改調查員或 Dashboard，亦未跑測試。

## Round 2 補充核對（仍未完成）

- 寫入探針 `touch .agents/.write_probe && rm .agents/.write_probe` 成功。此前「`.agents` 唯讀」的陳述不適用於今次探針。
- AU 練馬師：`au_racing_engine/engine_core.py:1067` 按來源標記 fallback；`:1767` 小樣本先試資料庫，兩者均不適用才以 60 起步；`:1011` 其後可能混入獎金分。因此不能把「fallback 一定等於 60」或整個小樣本聲稱視為同一種設計。相應 21 日粗組有 6 項、7 日 3 項，須逐條核對資料。
- HKJC 晨操：`hkjc_racing_engine/_leaves.py:449` 在開關非 on 時回傳中性 60，`scoring.py:674` 現為 off；惟歷史個案仍須辨認同一 claim 有沒有包含其他疑點。粗組 7／5／1 項（其中 7 日 4／4／0），不可直接整組改標。
- 審計仍未完成：以上只驗證部分設計，未能逐組判決、確認真 bug、建立安全規則或計算重標後數字。現有表格係粗分組而非已核實 verdict。
