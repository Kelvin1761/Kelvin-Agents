# 香港：混合模型有效版本＋發佈收據（I278）

設計來源：第七輪工作單 A（Astra 設計，本機已點算）。雲端只有合成資料，冇跑過真場次。

## 一、有效模型版本（校準分開純引擎／混合）

- `scoring_contract_id` 照舊係基礎版本。邊個模型真正出分，只由 `model_blend.effective_model_id()` 決定：
  純引擎或者退回 = 基礎版本；混合 = 基礎版本＋`blend1:<凍結參數 hash>`。
- 新評分會喺 `python_auto_model_blend.version` 寫低混合版本；之前嘅封存檔冇呢欄，當首個上線版本，唔回寫。
- 旗標、逐匹 delta／p、基礎版本有矛盾 = 成場唔入任何一套校準。
- `HKJC_Prob_Calibration.json`：頂層 = 純引擎，`blended` = 混合。兩套各自計 20 個賽日暖身。混合未夠就係
  `insufficient`，頁面寫「校準樣本不足」，唔會用純引擎參數頂上。兩套都有 `calibration: effective_model` 記號；冇記號 = 分拆之前嘅舊檔，全部地方拒用。
- 組合對照（`HKJC_Exotic_Shadow.json`）：成個賽日同一個模型兼夠校準先封；否則寫
  `HKJC_Exotic_Shadow_Skipped.json` 講原因，`健康.sh` 照讀。舊封印唔重封。
- 退出馬對照：比較前核對有效版本。佢本身喺混合之前行，所以用純引擎校準。

### 冇改（已登記 forward）

Benter WIN v2、PLA v2 嘅封印、係數同 evaluator **一個字都冇改**，仍然用基礎版本，舊帳重驗結果唔變。
只有「賽前預覽」畫面嘅基本面機率改用同一個有效模型嘅往績，未夠就留空。

### 要本機拍板：Benter 點分版本

12-23 有 9 場 WIN 用混合分，同 12-20 嘅純引擎場當咗同一版本。暖身期 α=0、β=1，所以合併機率仍然等於市場，未有錯誤判決；
但繼續累積就會混住計。建議（未做）：

1. 舊帳凍結，註明版本混用，唔作正式判決；舊 evaluator 同讀法保留。
2. WIN 開新協議版本、切換日同 tracker key，由頭累積 60 個有效賽日，只收混合場，退回場另列。
3. PLA v2 喺登記時未有樣本，可以喺第一次封印之前補登「只收混合」。12-26 已經係起計日，要先睇有冇封咗。
4. 混合要自己夠 20 個賽日先有基本面機率，所以新帳頭 20 日封唔到印，或者要預先寫明暖身期點計。

## 二、發佈收據

問題：快照係部署之前封存。12 點封咗但合約／證據／部署失敗，舊揀法都會當 12 點嗰份係「賽前版本」，但板上其實係 11 點嗰份。

- 模組：`shared_racing/race_reflector/scripts/hkjc_publication_receipt.py`。
- **寫**：`hkjc_daily_schedule.py` 部署成功之後、mirror 之前，喺 `<場次>/HKJC_Publication_Receipts/` 加一個新檔
  （賽日、場地、快照名、manifest hash、部署成功時間、準備記錄 ID、run ID、dashboard 內容 hash）。只加唔改；同一快照重發就多一張。
- **寫之前核對**：評分檔部署前後都同封存版本逐檔同 hash；`deploy.sh` 報嘅 hash 同今次真正部署嗰份 JSON 一致；
  入面有齊呢個賽日所有場次，而且逐匹馬號、馬名、分數（容差 .005）、排名同封存 Logic 一樣。為此 `deploy.sh` 多咗一句：有 `WC_DASHBOARD_JSON_COPY` 就抄一份部署內容出嚟，核對完即刪。
- **揀**：`select_prerace_snapshot` 由切換日起只認收據，要完整全日、immutable、hash 吻合、
  `封存 ≤ 發佈 < 首場`，揀最後成功發佈嗰份。最後嗰張驗唔到、時間矛盾或者同時有兩份，就成日唔評，**唔會退去再早一張**。
- **冇合資格版本**：正式覆盤停止計分，唔再用場次目錄現行檔。賽果照入庫，Telegram（primary）報一次，唔會日日重試。失手體檢標 `unverifiable`。
- `model_probability` 分開 `created_at` 同 `published_at`，並標 `publication_evidence`（`receipt`／`created_at`）。
- AU、外置碟離線報錯、`required_glob`、10-07 排除、逐場快照規則冇變；Benter 逐場報價截點冇變。

### 切換日：香港 2027-01-01（`RECEIPT_CUTOVER`）

之前嘅賽日全部照舊規則，歷史判決唔變，亦冇補造收據。切換日前收據已經會寫，寫唔到只記 log，方便先睇幾日。
**上線要早過切換日；如果遲咗，發佈前要將日期推後**，唔係嗰幾日會因為冇收據而唔計入覆盤。
混合撤回監察嘅場數、CI 同公式冇改，但切換日之後嘅新場次要有收據先收到入去。

### 已知限制

- 部署成功但收據寫唔到、之後重試又一直失敗：嗰日成日唔入正式覆盤、校準同 forward（見第四節 H1），賽果照入庫。
- 人手直接行 orchestrator 或者 `cloudflare_deploy_hook.py` 發佈，唔會有收據（排程入面呢條路本身關咗）。
- 未做歷史對照索引：要讀本機 run 記錄，雲端冇。10-11、10-28、11-22 三日 31 場維持舊口徑，冇剔除。

## 三、第二位獨立審查必改項：逐項處理

| 必改項 | 結果 |
|---|---|
| 1 舊 Benter 帳連校準口徑凍結 | `current_model_races` 保留舊讀法（只睇基礎版本），WIN v2、PLA 舊帳重驗照用；新口徑係另一個 function。測試用改動前 `b2bdccfdc` 喺同一批假檔計出嚟嘅 `f` 對數，相差 ≤1e-9。**今次冇切換 Benter 新 ID**：真係要換，新 ID、`code_version`、`since` 要喺同一個改動一齊換，等本機／Kelvin 拍板 |
| 2 收據同 immutable 檢查放喺共用揀法 | 喺 `select_prerace_snapshot` 本身，HKJC 限定兼有切換日；所有點名嘅 caller（DSL forward、覆盤、pair autopsy、調查員、健康巡查、fix1213、L200C、shadow monitor）一齊轉。測試跨切換日核對 L200C 一日都冇跌 |
| 3 冇合資格快照要停 | 切換日起 `SystemExit`，唔再用場次目錄現行檔；切換日之前照舊，避免追溯改 |
| 4 `walk_forward` | **維持現狀，唔改**：純引擎同混合照舊一齊計，fix1213 同 L200C 每次由頭重算都係同一個口徑。要分開就要另開切換點 |
| 5 兩個 shadow 封印時間 | 切換日（香港 2027-01-01）起，組合 shadow 要部署成功兼收據寫好先封，只封有收據嗰份。L200C 第九輪改返部署前封（見第四節 H2）。之前嘅賽日照舊次序 |
| 6 測試 | `test_frozen_forward_reading.py`、`test_publication_receipt_wiring.py`、`test_exotic_shadow.py` |

注意：`hkjc_registered_forward.collect_snapshot` 指明 `snapshot_sha256` 時（重驗已封記錄）唔行共用揀法，所以唔查收據；
Benter 封印（`hkjc_benter_stage2.py:441`）自己按報價截點揀快照，亦冇查收據。兩樣都係已登記口徑，今次冇郁。

## 四、第二輪獨立覆核（第九輪）：逐項處理

| 項 | 結果 |
|---|---|
| H1 收據寫唔到，覆盤當舊版係最後版本 | 部署前先寫 `HKJC_Publication_Receipts/attempts/<ID>.json`；成功嘅收據帶返呢個 ID。部署清楚失敗先寫 `<ID>.failed`；過鐘、俾人停、或者輸出已經有「Deployment complete」都當未核實。最後收據之後（首場前）仲有未核實嘅部署 = 成日拒絕判定，直到重發成功。準備記錄寫唔到：切換日起唔部署、會再試；之前只記 log |
| H2 砌板讀唔到今次快照 | 砌板用 `for_board=True` 讀今次準備發佈嗰份；正式覆盤照要收據。L200C 每份快照各自一份、forward 只讀已發佈嗰份，所以改返部署前封，今次塊板即刻有。組合對照成日得一份，照舊部署後先封，所以**要下一次部署先會上板** |
| H3 舊快取留低跨版本機率 | 機率帶校準記號；未開跑嘅香港場只要有冇記號或者已退役模型嘅機率，就清走並重砌，本機搵唔到場次都照清。舊組合封印冇記號，佢嘅校準同聯合擬合都唔再用 |
| H4 收據冇綁內容 | 見上面「寫之前核對」 |
| M1 一日冇收據卡死退出馬 forward | 切換日起嗰日記入 `excluded`（`publication_unverified`），其他日照計；外置碟離線照停。切換日前照舊 |
| M2 入庫失敗仍報成功 | 未入庫就唔標、唔通知，回 `EXIT_TEMPORARY` 再試。入咗庫先標記，並照做網站、段速、重 fit 收尾；唔會報「覆盤完成」 |
| M3 開跑後先封印 | 落盤前再核對一次，過咗首場回 `too_late_to_seal` |
| M4 退出馬對照收舊校準 | 同頁面共用 `is_split_calibration`；舊檔即停，要先重 fit |
| L1 run ID 對唔返 | 收據嘅 `run_id` 同時寫入中央 run 結果嘅 `publication_run_id`。冇改 control plane |
| L2 分數同時間分兩次讀 | 改用同一次選擇回傳嘅快照、封存時間同發佈時間 |

Benter 正式協議、已封印記錄同已登記判決冇改。重現測試喺第九輪改動前嘅 code 全部紅。

## 上線次序（本機）

1. 獨立 B 級覆核。
2. `golden_scoring.py --platform hkjc` 會報 5 個 `model_blend.py` 常數／骨架變咗（加咗版本 helper）；120 匹分數一致。
   覆核後先行 `--record-constants`。雲端冇代你記錄，所以 `檢查.sh --quick` 呢一項暫時係紅。
3. 上線後即刻跑 `model_probability.py --platform hkjc` 重 fit。舊校準檔係兩個模型混住計，新 code 會拒用，重 fit 之前香港機率會暫時唔顯示。
4. 切換日前揀一個真賽日，核對場次目錄有收據，而且 log 冇「發佈收據未核實」。
5. 預期：純引擎 208 場／21 日 `ok`；混合 9 場／1 日 `insufficient`（12-23 之前點算，之後有新賽果會多）。
