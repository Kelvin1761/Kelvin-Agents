# EXP-20261209-02：HKJC 頭馬距離同義詞（預先登記）

> 2026-12-26 由舊分支 `terra-hkjc-margin-ab-20261209` 原文補返（最後改動 2026-12-09）；當時冇入 main，同之後嘅記錄有出入時以較新嘅為準。文中提到嘅 code 或證據檔可能只喺嗰條分支。

狀態：待確認回放輸入；未跑 A/B，未判決。只用 dev，holdout 禁止開啟；KEEP／REJECT、holdout 同上線由 Claude 決定。

## 假設及範圍

馬匹頁「頭位／馬頭位／頸位／短馬頭位／鼻位」未被現行解析器識別；補上同義詞可恢復過往距離，可能改變 Facts、段速及健康分。候選只取 `terra-hkjc-facts-bugs-20261209` 的 `hkjc_margin_synonyms/candidate.patch` 同義詞部分，排除練馬師來源及其測試。原 patch SHA256 `a55914466dae22fa99f9c2f79ddd660d3c2121e42cfaf964479ba73bb078e3db`。沿候選原有鼻 0.05、短頭 0.1、頭 0.2、頸 0.25；其他換算表統一另開，今次不改。單一改動，毋須 ablation。

舊記錄：EXP-20260904-03 指出勝馬距離符號及 margin trend 曾有顯示問題，trend 已移出排名；EXP-20261118-03 修正評分回放缺馬匹往績；EXP-20261209-01 使用同一 dev 回放及 v5.2。近 59 日影響估計屬另一語料的描述，不可當 dev 實測覆蓋。

## 數據及規則

- dev 2020-09-01 至 2024-07-31，2019/20 只作暖機；兩臂完全相同語料、賽事、日期及設定，記錄來源與樣本 hash。必先證明原始中文距離會被兩臂分別重新解析並生成 Facts／Logic；否則停止，不能以現存解析後輸入冒充測試。賽前資料、同日及未來隔離須核對，不能依靠已含未來資料的快照作為賽前證據。
- 排名尺 `hkjc_replay_compare_v5.py` v5.2：逐季 walk-forward 校準、按賽日配對 bootstrap 2,000；入頭三 log-loss 差（候選減 baseline）95% CI 上界 < 0、場內 AUC 差 CI 下界 > −0.0015、Gold／Good 點估計各 > −1pp、頭二 PL 損失差 CI 下界不大於 0，並好過 95% 場內洗牌 null；依工具既定多重比較規則。另報 Gold、Good、capture@5、頭二入頭三匹數差、首選贏差及 CI。
- m3 雙軌：追市場軌需排名尺 PASS 且市場差距變化點估計 ≤ 0；贏市場軌需市場尺 B dev PASS、排名 log-loss 差 CI 下界 ≤ 0 且 v5.2 護欄 2、4 通過，最終需 holdout 確認。報 SP 市場差距變化及 CI；dev 結果不等於最終 KEEP。預先聲明馬群大小、場地及地況 cohort，報實質退步；leakage audit 必做。
- 功效預估：未跑；候選覆蓋及預期效應未經 dev 量度，不能杜撰 `power_precheck.py` 輸入或 PASS。開跑 A/B 前須預先固定有理據的 gap／coverage、執行並記錄結果；<50% 預設不開，50–80% 須記理由。按合約 §6 預先量部件預算及 MDE，不能事後選尺。
- 報受影響出賽馬比例、分母及實際分數變動比例；同義詞覆蓋不等於分數變動。禁止讀 holdout、調參、golden record、部署及通知。

## 輸入核對（停止，未做 A/B）

2026-12-09 第二階段盤點：外置碟已掛載。`hkjc-history/raw/horse` 有 4,526 個 HTML gzip、`horse_all` 有 224 個（224 個 ID 均已在前者），按檔名與已隔離 dev 存檔交叉，2,840 個有 dev 往績的馬匹 ID 全有對應 raw 檔。這是**檔名覆蓋**，不是 HTML 的 dev 日期、完整度或可用性核證；馬頁按馬匹儲存，可能包含 holdout 往績，今次沒有打開原始馬頁。資料根 `HK_Racing` 的頂層賽日資料夾可見由 2026 年開始；未對其他所有子資料夾或外置碟全部封存做窮盡搜尋，不能斷言沒有其他 dev HTML。

`scratch/jchange3-colab/horses_dev.jsonl.gz` 的 3,334 馬中，2,840 馬有 dev 往績；2020-09-06 至 2024-07-14 共 361 日、40,836 條 dev 往績，`lbw` 全非空及非 `-`。目標原字串共 2,589 條、涉及 1,246 馬：頭位 353、頸位 1,314、鼻位 176、短馬頭位 746；馬頭位 0。這是往績條數，不是受影響出賽或分數比例。該檔的產生程式按日期剔除截止日後的 runs，但 3,334 筆均保留抓取當日 `snapshot`，不能直接視為賽前整份資料，更不可直接打包上載。

原始 `lbw` 足以重新執行同義詞解析，卻未證明足以等價重建 live Facts：已解析存檔不保留 live scraper 的賽果 URL／race number／racecourse 等所有欄位及原始頁面內容。`filter_profile_as_of` 對可解析日期嚴格取賽日前，未知日期丟棄；但現有回放先讀及解析完整 raw，且保留其他 profile 欄位，不能單憑這個過濾宣稱整個流程無前視或符合不開 holdout。須先建立只含 dev／必要暖機往績、去除時變 snapshot 的隔離輸入，證明 adapter 同 live 等價及所有輸入按賽日前截斷；如無法證明，再評估只從 HKJC 官方免費頁限速重抓。重抓請求數及時間目前未估，因尚未確定所需頁面與完整覆蓋；今次沒有爬網。

因此未建立兩臂重建、未試三個賽日、未量重建時間或分數變動，亦未執行功效預估或準備 Colab 包；不應以檔名匹配或原字串數量充當 A/B 證據。下一步由總指揮決定如何建立符合 holdout 限制的隔離輸入及等價性驗證。

`hkjc_history_replay_eval.py`／`hkjc_history_replay_prun.py` 及 jchange3 的 `run_on_colab.py` 對現成 `Race_*_Logic.json` 評分；不會重跑 `inject_hkjc_fact_anchors.py` 生成 Facts。回放用的 `hkjc_history_replay_profile.py::_archive` 從已解析馬匹存檔重組 entries，只取日期、場地、距離、名次等，**沒有傳入 lbw／margin**；因此單改候選 parser 不會重建 Facts 或 margin trend。bundle 的 `horses_dev.jsonl.gz` 往績有 `lbw` 原文字串欄位，惟目前評分 adapter 丟棄它；不能因為欄位存在便聲稱候選已被測試。

另一個 `hkjc_history_replay_run.py` 可由原始 HTML 經真 scraper、inject、skeleton 重建，但現有 dev bundle 建立腳本只封裝已生成的回放檔及已解析馬匹存檔，沒有封裝 raw horse HTML。要做有效 A/B，先建立只含截至 dev 截止日、可驗證賽前截斷的原始資料輸入及隔離重建流程（或經驗證保留 `lbw` 原文字串的等價 adapter），兩臂分別重新生成 Facts／Logic，核對同一馬的同義詞解析差異、其餘欄位及樣本一致，再執行預登記的功效、leakage 和配對比較。原始 HTML 可能含未來往績，不能原樣上載，須先證明逐仗嚴格截斷及資料授權。尚未證明該 adapter 與 live 等價，亦未估算重建時間。

沒有 dev 表現、SP 差距變化或 dev 實際受影響比例；功效預估和判決均未執行。既有 27.61% 只係另一批近期 Facts 可見標籤比例，不能代替本實驗數字。

## 2026-12-09 第三階段：隔離 adapter 初步驗證（未完成）

總指揮指定以隔離往績逐場嚴格截斷作輸入。外置 scratch `hkjc-margin-ab/pit_adapter.py` 建立實驗性 adapter：先按往績日期 `< 賽事日期` 且 `< 2024-09-01` 篩選，再解析欄位；不使用 snapshot。`test_pit_adapter.py` 以合成資料測試，在一個例子附加同日、未來、2024-09-01 及無效日期後，baseline／candidate 的 adapter 輸出逐位元不變；亦檢查「頭位」由 baseline 的 None 變成 candidate 的 0.2。這只測 adapter，**不等於 Facts／Logic 不變性通過**；亦未證明 adapter 與 live 同等。

現有 `hkjc_history_replay_run.py` 會先從整頁解析往績才過濾，不能直接符合本次先截斷要求。其 `run_meeting` 沒有傳 `--horse-ids`；抽樣的 2022-09-11 formguide 沒有馬匹編號，不能假定已啟用馬匹頁 enrichment。隔離存檔欠缺 live 賽果連結等欄位；adapter 目前亦只接了 profile 的 margin parser，未接候選 patch 的 `parse_margin_cn`／賽績線分支。因此尚未得到合格兩臂 Facts／Logic，未跑三日、計分、完整未來附加測試、功效或估算全程時間；沒有 Colab 包。`power_precheck` 的 gap 是預期入前三率差，並非分數變動幅度或覆蓋比例，不能從後者直接推算；需合理來源及固定假設。

交總指揮：須完成賽前 ID 配對、兩個 parser 分支和賽績線資料接駁，驗證缺失欄位對 live 等價性影響，以及完整 Facts／Logic 逐位元不變性後，才可進行三日試跑；adapter 草稿不能作 A/B 成績證據。

## 2026-12-09 Astra 設計覆核＋總指揮決定（Opus）

- 入分路徑：實際只經 `finish_time_adj_level`（段速／健康）；`margin_trend_score` 已退出排名，`distance_suitability_v2` 只入 shadow，賽績線強度唔用對手 margin。
- dev 隔離包實查（352 日、3,323 場、40,036 馬次）：36,309 條序列對得返；3,921 馬次最近有效仗有非勝同義詞；即使當每個詞最大增幅 0.04 秒，**最多 132 馬次（110 賽日）有機會跨分級界線**（寬鬆上限）。另 64 條名次 0 差異未解。
- **決定：暫停，唔重建全歷史。** 預期最多 0.36% 馬次改分，閘門量唔到（MDE 遠大過效應）。下一步（低優先）：按 Astra 5 步只喺 Logic 層覆寫 `finish_time_adj_level`，量實際改分馬次；如果 ≈0 就當正確性修正交 Kelvin 決定，唔扮有排名改善。
- 狀態：PAUSED（未判決，非 REJECT）。
