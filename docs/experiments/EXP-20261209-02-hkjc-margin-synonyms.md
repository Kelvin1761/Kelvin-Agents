# EXP-20261209-02：HKJC 頭馬距離同義詞（預先登記）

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

`hkjc_history_replay_eval.py`／`hkjc_history_replay_prun.py` 及 jchange3 的 `run_on_colab.py` 對現成 `Race_*_Logic.json` 評分；不會重跑 `inject_hkjc_fact_anchors.py` 生成 Facts。回放用的 `hkjc_history_replay_profile.py::_archive` 從已解析馬匹存檔重組 entries，只取日期、場地、距離、名次等，**沒有傳入 lbw／margin**；因此單改候選 parser 不會重建 Facts 或 margin trend。bundle 的 `horses_dev.jsonl.gz` 往績有 `lbw` 原文字串欄位，惟目前評分 adapter 丟棄它；不能因為欄位存在便聲稱候選已被測試。

另一個 `hkjc_history_replay_run.py` 可由原始 HTML 經真 scraper、inject、skeleton 重建，但現有 dev bundle 建立腳本只封裝已生成的回放檔及已解析馬匹存檔，沒有封裝 raw horse HTML。要做有效 A/B，先建立只含截至 dev 截止日、可驗證賽前截斷的原始資料輸入及隔離重建流程（或經驗證保留 `lbw` 原文字串的等價 adapter），兩臂分別重新生成 Facts／Logic，核對同一馬的同義詞解析差異、其餘欄位及樣本一致，再執行預登記的功效、leakage 和配對比較。原始 HTML 可能含未來往績，不能原樣上載，須先證明逐仗嚴格截斷及資料授權。尚未證明該 adapter 與 live 等價，亦未估算重建時間。

沒有 dev 表現、SP 差距變化或 dev 實際受影響比例；功效預估和判決均未執行。既有 27.61% 只係另一批近期 Facts 可見標籤比例，不能代替本實驗數字。
