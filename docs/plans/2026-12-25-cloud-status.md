# 雲端總指揮狀態（2026-12-25）

雲端冇本機資料：以下全部只代表 code 同測試，未用真資料驗證、未發佈。

| # | 工作單 | 分支 | 狀態 | 測試 |
|---|---|---|---|---|
| 1a | review-fixes：鎖檔撞車 | `claude-fix-lockrace-cloud-20261225` | 完成；macOS 未實跑 | 普通用戶 43 passed（root 有 1 條假紅，main 一樣） |
| 1b | review-fixes：自動維修後備 | `claude-fix-srbackup-cloud-20261225` | 完成；Sonnet 寫手停用；未用真 Codex／Gemini 試，未做正式獨立覆核 | 716 passed、3 failed（雲端冇 `agy`，main 一樣紅；總指揮重跑） |
| 1c | review-fixes：NBA 盤口帳 | `claude-fix-i208-cloud-20261225` | 完成；真帳本未對 | 448 passed；1,500 份隨機帳本新舊 0 份唔同 |
| 2 | dash-merge | `claude-dash-merge-cloud-20261225` | 完成；只用合成資料睇過畫面，真資料未對、未做正式獨立覆核 | node 310 passed；Dashboard pytest 688 passed、18 skipped（總指揮重跑） |
| 3 | nba-sgm-eval | `claude-nba-sgm-eval-cloud-20261225` | 工具完成；未用真資料跑，新模型好唔好仍然未知 | 36 passed（總指揮重跑） |
| 4 | colab-detached | `claude-colab-detached-cloud-20261225` | 做完，預設關，未接隊列；未喺真 Colab 行過 | 432 passed、ruff 過（總指揮重跑） |
| 5 | small-fixes | `claude-small-fixes-cloud-20261225` | 完成；真 log／真帳未對，健康監察同排程部分要獨立覆核 | 相關測試檔 377 passed、0 failed（總指揮重跑） |
| 6a | infra-prereview：生產自動更新 | `claude-cloud-selfupd-20261225` | 預檢做完，修咗 5 樣；macOS 查鎖未驗，未做正式獨立覆核 | 66 passed、2 failed（1 條因 root，1 條 main 一樣紅） |
| 6b | infra-prereview：每週成績單（第 4 批） | `claude-cloud-rota-20261225` | 後端預檢做完；**dashboard 頁面未放入，未可以發佈**，要等 dash-merge 落 main 先補；未做正式獨立覆核 | 同 i207 一齊跑（見下） |
| 6c | infra-prereview：Colab 壞單隔離（第 5 批，疊喺第 4 批） | `claude-cloud-i207-20261225` | 預檢做完，修咗 6 樣；未用真隊列試，未做正式獨立覆核 | 463 passed、0 failed（總指揮重跑，三組相關測試） |
| 7 | au-blend：澳洲混合排名 | `claude-au-blend-cloud-20261225` | 接駁做完，**開關預設關**；真場次未逐匹對分、未開過真 Colab、未做正式獨立覆核；評分基準未重錄（唔准改），所以有 1 條測試故意紅 | AU 評分 2064 passed、6 failed（main 一樣紅）；AU 排程 1129 passed；共用 605 passed、2 failed（1 條 main 一樣紅，1 條係評分基準）；ruff 過 |

## 第五輪：照獨立覆核再修（12-26，四份全部做完，以呢節為準）
四條都已合併 main `b2bdccfdc`，未上 main、未發 Telegram、冇用 holdout、冇改檢查門檻。

| 分支 | 最新 SHA | 測試（總指揮重跑） |
|---|---|---|
| `claude-fix-srbackup-cloud-20261225` | `1ac37bbd0` | 派工 152 過／3 紅（冇 `agy`）；維修員 219 過／2 紅；紅嘅 main 一樣 |
| `claude-small-fixes-cloud-20261225` | `fd0f2d4f4` | 改過嘅測試檔 361 過；全組另有 2 紅（main 一樣） |
| `claude-dash-merge-cloud-20261225` | `57a7e73e2` | Dashboard 相關 816 過、18 跳過；網頁 312 過；`./檢查.sh --quick` 全過 |
| `claude-au-blend-cloud-20261225` | `10f5afe9a` | AU 排程 1168 過；AU 評分 2069 過／7 紅（main 一樣）；共用自動化 3534 過／16 紅（main 一樣）；共用賽馬 575 過／1 紅（評分基準，故意）；Dashboard 673 過、網頁 306 過 |

### srbackup（`review-sr3.md`）
| 點 | 結果 |
|---|---|
| 1 中：額度唔算壞 | 修咗。429、Codex usage limit 唔計入模型健康，真崩潰照記；探測成功時同一模型其他 effort 一齊恢復；`PROBES` 加 Neon 最低 effort |
| 2 低 | 修咗。一單中途冇額度唔再停晒全日。附帶嗰點（途中被標壞報成冇額度）成立但冇改，好罕見兼之後會再試 |
| 3 低 | 修咗。用 `time.monotonic()`；逾時後唔再起 Hydrogen，亦唔轉 Codex |
| 4 低 | 測試改行真路徑 |
| 5 低 | 修咗。冇替身嘅角色中途 429 一律回 3；覆核員欄壞咗當唔獨立 |

### small-fixes（`review-small3.md`）
| 點 | 結果 |
|---|---|
| 1 中：夜班告警指紋 | 修咗。四個時間點舊 code 發 4 條，而家 1 條 |
| 2 中：`giving up` | 修咗，用 `started_at` 比較兼驗證。多加一條：揸鎖嗰班自己失敗，放棄嗰行唔可以遮住佢 |
| 3 中：退款測試隔離 | 修咗，用假正式班 log 重現過 |
| 4、5、7 低 | 修咗 |
| 6 低：快照標記有 NUL | **唔成立**：Python 3.9 至 3.13 實測，本來就會拋 `SnapshotArchiveOffline`；只補守護測試 |

### dash-merge（`review-dash1.md`；前端第二角度覆核未返）
九點全部成立，全部修咗，逐點寫喺該分支 `docs/plans/2026-12-25-dash-merge.md`。最要知：
- 港馬精選第一關照保留原始分差 3.0，頁面寫「約 6.8 分」。以前寫「3 分」係錯尺。
- 位置 Q 過關只用 7 匹或以上場次。港馬賽卡同試驗資料唔同版唔判。冇開跑時間唔判，亦唔清舊紀錄。
- 退出名單讀唔到，澳洲未開跑嘅精選唔判，會喺 log 出聲。
- 轉 code 版本嗰朝冇舊校準可以借，澳洲組合要等當日校準計好先出。
- I260：有馬退出未重評，寫「有馬退出，等重評」。

### au-blend（`au-blend.md`）
| 點 | 結果 |
|---|---|
| 1 讀純引擎分 | 修咗。假設前向測試、Sportsbet 對 Betfair、假設判決、覆盤全部扣返混合部分；濕地好手測試（265／4,107 匹，本機核實未完）唔會夾雜新分 |
| 2 早更封存 | 修咗。新分析場次先混合、再封存；離開跑少過 30 分鐘或者時間不明就唔混合 |
| 3 逐場、退出碼、舊檔 | 修咗。只處理要嗰幾場；本機錯同停機未核實有各自退出碼；抓取失敗唔用舊檔 |
| 4 撤回監察 | 修咗，要同時夠 1,000 場同 10 日。入面「缺逐場截點核對」**唔成立**：標記已套用，本身就要求評分早過該場開跑 |
| 5 回滾、Colab、時限 | 修咗。只還原未開跑場次；停機未核實即報，今次唔再開；時間唔夠就唔開 |
| 6 負分、壞混合數 | 修咗。壞數嗰場剔走，唔會當冇混合 |
| 7 兩套校準 | 修咗。混合同純引擎分開；混合未夠 20 日只出獨贏，寫明未用賽果校準 |

- 核對：假設測試喺舊 main、開關關住、開住三種情況，300 個組合輸出逐 byte 一樣。`EXP-20261201-05`、`-08` 用合成場次行唔到，要本機真快照補。
- 評分基準嗰條測試照舊故意紅，等本機覆核後重錄。
- 建議 diff 一已落。**diff 二未落**：要等 dash-merge 同 au-blend 都上咗先落。喺臨時合併版落過，Dashboard 744 過、網頁 313 過。
- 有混合嘅場次冇組合預覽（位置 Q、三重彩），因為嗰套數係用純引擎擬合；要有就要另外擬合。

### 第五輪途中發現，未做（要入 I 表）
1. `refresh_fill_today_odds` 用重抓到嘅場次蓋過 `per_race_refreshed`，新分析場次其餘場可能漏封存。main 本身都係咁，只係睇 code，未證實。
2. `agy_opus`、`agy_sonnet` 冇每朝探測，真崩潰標壞之後唔會自動恢復。
3. 額度記錄檔寫唔到時，Neon 中途 429 會俾維修員當崩潰。
4. 卡死嘅夜班之後行程先死，會由「卡死」變「行程唔喺度」，多發一條。
5. 本機要行一次 `codex_delegate.py health --probe`，睇 Neon 係咪 `ok`，同 Codex 撞額度嘅真字眼。
6. dash-merge 用真場次對一次：港馬合併分換算後，同賽卡係咪逐匹一樣；唔一樣，港馬精選會全部唔判。

## 第二輪：照 Neon 覆核修正（12-26，四份全部做完）
總指揮逐份讀咗改動同重跑測試。以下仍然只係 code 同測試，未用真資料驗，等 Neon 再覆核。

| 分支 | 最新 SHA | 做咗乜 | 測試 |
|---|---|---|---|
| `claude-cloud-selfupd-20261225` | `c1c1d526c` | 7 點全部成立，全部改咗。澳洲 wrapper 改用共用更新程式，一次揸鎖做晒；強追後會清延後記錄 | 更新程式 55 過；發佈 19 過／1 紅（main 一樣）；真 wrapper 用假 repo 行咗六種情況都啱 |
| `claude-fix-srbackup-cloud-20261225` | `658d8a467` | 第 1 至 5 項全部改咗，第 6 項收緊。真崩潰照報崩潰，其他單照做 | 851 過／5 紅（3 條冇 `agy`，2 條 main 本身紅） |
| `claude-small-fixes-cloud-20261225` | `0d5d97e29` | 「等開盤」成套拆走，只留「正式班寫冇賽事 → 退款班都寫 `dormant`」；網球狀態檔、空日期、例外類型照修 | 2557 過／2 紅（main 一樣） |
| `claude-nba-sgm-eval-cloud-20261225` | `62c9c2e82` | 改做 `EXP-20261226-01`；亂數種子保留，計法冇變 | 36 過 |

- 用新版再試合併十一條：冇文字衝突；重跑受影響嘅測試，冇新增紅。`notice_intake.py` 兩邊改動都喺度。
- NBA 退款班：main 嘅 I226 已經處理咗大部分冇賽事情況，今次實際只多咗 `dormant` 呢個講法，同賽程源斷咗嗰陣用正式班紀錄頂住。本機要核對 12-24 晚 21:00 正式班 log 有 `freshness_role: production` 同 `reason: no_nba_games`。
- selfupd 仍然要喺 Mac 跑兩個測試檔（macOS 查鎖嗰段雲端行唔到）。
- srbackup 未用真 Codex／Gemini 行過；同一模型連續兩次 429 會被舊有健康規則標做壞，到下次探測前可能報 `error`。

## 第三輪（12-26）
| 工作單 | 分支 | 狀態 | 測試 |
|---|---|---|---|
| 香港賽前班霸鎖（I220） | `claude-cloud-hkjc-lock-20261226` `bb9fa80d4` | 做完第 1 同第 4 項；**冇搬任何步驟出鎖**，所以霸鎖時間未縮短 | 香港排程 691 過、2 跳過；共用自動化相關組 263 過／1 紅（main 一樣）；ruff 過 |
| 澳洲夜更重試重做（I241） | `claude-cloud-au-retry-20261226` `182d81c89`（由 main `a96595ea7` 開） | 完成 | AU 排程 1152 過；啟動程式相關 86 過、1 跳過；ruff、快速檢查過 |

- 唔搬嘅原因：發佈程式靠呢把鎖避開換版；狀態檔成份覆寫，兩班會互相蓋；上載最多佔 8 至 15 分鐘，搬走之後其他班等 15 分鐘多數一樣入唔到。
- 每班輸出多咗 `lock`（等咗幾耐、邊班霸住、自己揸幾耐），發佈分開砌資料同上載兩段計時。
- 本機跟進：行一個星期睇真數。若退出馬對照真係成日行到 900 秒，由嗰度慳最多，但改佢幾時跑要本機決定。步驟表同其他建議喺該分支 `docs/plans/2026-12-26-hkjc-schedule-lock.md`。
- 鎖檔真名係 `hkjc_daily_state.lock`，工作單寫錯咗。

## 第四輪（12-26）
| 工作單 | 分支 | 狀態 | 測試 |
|---|---|---|---|
| A 發佈生效攞更新鎖 | `claude-cloud-activation-lock-20261226` `2505b58b9`（疊喺 selfupd） | 完成 | 發佈＋自更新 273 過；健康檢查相關 163 過；ruff 過 |
| B GPU 單時限過長即拒 | `claude-cloud-gpu-limit-20261226` `b893c1cce`（由 main 開） | 完成 | Colab 全部 400 過；相關共用 51 過；ruff 過 |
| C NBA 帳本半截行 | `claude-cloud-append-rows-20261226` `fa0d14862`（由 main 開） | 完成 | NBA 排程 1069 過、1 跳過；相關覆盤 122 過；ruff 過 |
| D 混合排名讀分位 | `claude-au-blend-cloud-20261225` `04a0f44e0` | 完成；兩個 diff 只寫建議 | Dashboard 313 過；AU 排程 1129 過；ruff 過 |

**A**：同步同退版各自攞同一把更新鎖，等最多 150 秒，攞唔到就報錯、當失敗。未換過 code 就唔會報退版失敗。`index.lock` 過 10 分鐘先報（年齡、有冇進程揸住、查唔查到），健康檢查同發佈失敗訊息都有，冇刪。
- 同步完會放鎖先驗證，所以驗證期間自更新仍可能換版本；原有版本核對會令發佈失敗，唔會當成功。
- 本機：Mac 跑兩份發佈測試；手動放一個舊 `index.lock` 喺測試 checkout，睇 `lsof` 結果啱唔啱。

**B**：上限由保留時段計出嚟，而家最長空檔 9.5 個鐘，扣 20 分鐘，時限最多 32,999 秒。入隊即拒；已排隊嘅會連原因移去失敗，唔阻其他單。冇改保留時段或者上限數值。
- 本機：先列一次真 `pending/`，睇有冇舊單過長，免得合併後突然報失敗。

**C**：追加前睇尾字元，唔係換行就補返；冇刪舊行、冇改讀取閘。另外新行改用純 ASCII 寫（中文同特別字母用跳脫碼，讀返一樣），否則半截行斷喺一個字中間，成份檔都會讀唔到。
- 限制：舊檔如果已經有斷開嘅半個字，仍然會讀唔到；本機可以查一次現有帳本。

**D**：詳情、讀分位清單同兩個 diff 喺該分支 `docs/plans/2026-12-25-au-blend-live.md`。
- 只改咗一處顯示用 code：有混合分先多附純引擎機率。關住時同改之前逐 byte 一樣（400 場合成）。
- 假設測試（冇改）同精選三關（code 喺 dash-merge）只寫 diff。兩個都實試過：關住時輸出一樣，開咗之後結果同關住時一樣。
- 未驗：`EXP-20261201-05`、`-08` 要真封存見證；精選卡「開咗」嘅樣未有專門測試；全部係合成場次。
- Sportsbet 對 Betfair 紙上測試同假設判決會夾雜新舊兩段：第五輪已修，全部讀純引擎分。

**試合併**（main `547839053`＋全部分支）：只有 B 撞 i207，其他冇衝突。合併版（未包 B）Colab＋NBA 1544 過、發佈相關 257 過。B＋i207 解法已試，隊列測試 235 過：`gpu_reserved` 用 i207 版本，`return` 嗰行改做
`return not gpu_limit_problem(job['args']) and touches_reserved(now, timeout)`；測試檔兩邊都留。

全部未有獨立覆核。A 要喺 selfupd 之後發佈；D 嘅 diff 一第五輪已落，diff 二要喺開 `WC_AU_MODEL_BLEND_LIVE` 之前落。

## 澳洲夜更重試（I241）詳情
重試時仍然逐場重抓賽事頁。退出馬、後備入替、騎師、檔位、場地全部冇變，先沿用今晚嗰份分析，只補賠率；封存、發佈、落注單照行。log 每個場次寫「reuse／redo」同原因。

**以下任何一樣都會重做：**
- 唔係重試，或者啟動程式傳落嚟嘅「第幾次」同「今晚第一次開工時間」缺咗、壞咗、過咗 12 個鐘（全部場次重做）。
- 場數未齊、分析檔早過今晚開工、有未完成或者預熱標記、之前嗰次失敗或者俾發佈拒收。
- 名單、騎師、檔位、場地有變，或者頁面攞唔到、有欄位係空。
- 評分程式版本變咗；分析之後有新賽果入表、入分用嘅表更新失敗、練馬師表換版（全部場次重做）。
- 嗰次騎練資料或者官方評分未齊；有新段速位置資料。

**測試包括**工作單要求嘅四種情況（全齊、欠賠率、退出馬、分析失敗），另加環境變數壞、第三次重試、合成跑道等。獨立子代理覆核搵到四點，全部已修；仍要本機做正式獨立覆核。
冇改入分、排程時間、launchd；「等網絡」同中途被殺留記錄嗰部分冇掂過。

**未驗證（雲端冇真資料）：**
- 真係慳到幾多時間未知。頁面照樣要重抓，每頁預設隔 25 秒；慳嘅係抽取、騎練頁、評分。
- 第一次開工之後先有夜場賽果入表，嗰晚就會全部重做，慳唔到。本機睇幾晚 `evening-retry` 嘅原因，先決定使唔使放寬。
- 今晚補到嘅價只入 `odds_history.json`（網頁同落注單用呢份），Formguide 入面嗰欄仍然空。早更「賠率飛起」比較可能睇唔到嗰幾場。
- 負磅同練馬師改動冇比較，同早更核對一樣。
- 未用真頁面行過一次重試；本機要抄一晚真 log 同場次資料夾去臨時資料根試。

**順手發現（未改）：**合成跑道評分時會將官方「Good」寫成「Synthetic」，但早更核對直接比較兩個字，可能每朝都當場地有變而重評。只係睇 code，未用真 log 證實，建議另開單。

**試合併：**同 append-rows、au-blend、small-fixes、i207、activation-lock、dash-merge、srbackup 逐條試過，冇文字衝突。

## 等 Kelvin 決定
- NBA 22:15／22:45 加正式班：**理由唔成立，建議唔加。**Kelvin 12-25 話等對完真 log 先決定；本機對咗 12-24 晚，失敗係因為冇賽事，唔係遲開盤。請本機將結果話返畀佢知。
- NBA 換底：有真結果先問（唔換／只顯示／影子單／試上線），選擇寫喺嗰條分支嘅 `docs/plans/2026-12-25-nba-model-swap-decision.md`。

## Kelvin 已決定
- 澳洲精選卡並排三個數（合併獨贏｜原有獨贏｜原有入位）：Kelvin 12-25 喺雲端對話答「三個數並排得」。本機請補入決定清單。

## 本機要跟進
- dash-merge：用真資料砌一次，對精選三關、退款首選、NBA 盈虧、綵衣同 Sportsbet 連結。香港發佈後要重跑一次先出位置 Q 過關。
- dash-merge：馬會收唔收位置 Q 過關仍未核實，落注前要查。
- selfupd：喺 Mac 跑 `test_release_automation.py` 同 `test_scheduler_self_update.py`。發佈啟用未攞更新鎖嗰樣，第四輪 A 已做。
- lockrace：喺 Mac 連跑 `test_dev_pack_verifier.py` 幾次。
- i208：用真帳本對新舊 `build_tracking` 輸出。
- srbackup：用真 Neon 審一份約 5 萬字假 diff，確認讀得晒；升級前已喺 `self_repair/ready/` 嘅候選會轉做 `needs_opus`；`notice_intake.py` 同 rota 分支都有改，合併要睇。
- small-fixes：第一晚睇 `tennis_night_status.json` 有冇寫到；確認本機 sqlite 有 `json_valid`；用真帳跑一次三分評估。網球夜班監察嚴咗，部分失敗會報紅。
- nba-sgm-eval：砌候選腳同報價檔（雲端冇 ledger，未寫砌檔程式），先跑 `run.py power`，填晒〔待填〕、獨立覆核、登記，之後先跑。12 月建議打完先開封。唔好再行 `nba_model_profit_20261224` 嘅 `profit.py confirm`／`lines.py … confirm`，佢哋唔識呢把 12 月鎖。
- rota／i207：抄一份真 `colab_queue/pending/` 去臨時目錄逐張行 `job_problem()`，確認冇好單俾人當壞單；用 control root 副本出一張真成績單。
- GPU 研究單時限太長會永遠排緊：第四輪 B 已做。

- au-blend：照 `docs/plans/2026-12-25-au-blend-live.md` 次序驗：真場次逐匹對分 → 真 Colab 一次 → 計重評時間 → 獨立覆核 → 重錄評分基準 → 先開 `WC_AU_MODEL_BLEND_LIVE=1`。
- au-blend：開開關之前要落建議 diff 二（精選三關），睇第五輪。

## 十一條分支試合併（只喺雲端臨時做，冇推）
由 main `e00924094` 照下面次序逐條合併，**冇文字衝突**。合併版測試：AU 評分 2064 過／6 紅、AU 排程 1129 過、共用賽馬 615 過／2 紅、香港排程 685 過、共用自動化 3574 過／49 紅、Agent scripts 1567 過／47 紅、Dashboard pytest 710 過、node 310 過、ruff 過。未跑香港評分、網球同 heavy 組。
- 紅嗰啲同 main 對過：多數係雲端環境（冇 `agy`、時區唔係悉尼、用 root、套件版本），main 一樣紅。`test_process_runner` 有一條喺四組同時跑時紅過一次，單獨跑三次全過。
- 捉到一條真問題兼修咗：成績單分支改咗 `post_review.py`，但冇重出自學因子目錄，`test_generated_catalogue_matches_golden` 會紅。已補落 rota（`1a2b881cc`）同 i207（`f435d38b9`），分組冇變。
- 只剩 AU 評分基準（`test_golden_constants`）一條係改動引起，等本機覆核後重錄。
- au-blend ＋ dash-merge 開開關之前要改：`featured_picks.judge` 會攞已發佈首選同封存時嘅純引擎首選比；混合換咗首選就會拋 `official leader changed after sealing`，嗰場精選三關判唔到。要改用扣返 `model_blend_delta` 嘅分先比。

## 建議發佈次序
lockrace、selfupd、第四輪 A 已上 main。之後：srbackup → dash-merge → rota（補返 dashboard 頁面）→ i207。i207 唔可以單獨先上。
i208、small-fixes、nba-sgm-eval、au-blend 獨立，次序冇所謂；每批都要本機真資料驗證同獨立覆核先發佈。

## 補記本機跟進
- colab-detached：先用 CPU 同合成數據開細單，拔網 20 分鐘再 `resume`；再試 90 分鐘以上；`--hold-seconds 60` 試自動收機。未知：冇人連住時 Colab 會唔會提早收機。隊列 `recover()` 會殺咗背景單，未改之前唔好經隊列用。
- dash-merge：香港賽事頁有馬退出但未重評時，仍會顯示舊名單機率（main 本身都係）。
- selfupd：git 中途俾人殺會留低 `.git/index.lock`，之後更新會一直失敗，健康檢查報告：第四輪 A 已做。
- i208：`append_rows` 半截行會黏住下一行，係舊問題，第四輪 C 已做。

## 要抄入本機要求總表（雲端冇 `KELVIN-REQUESTS.md`，未對過）
K 表（Kelvin 原話）：
1. 「三個數並排得，繼續做埋其餘幾份」→ 澳洲精選並排合併獨贏、原有獨贏、原有入位，已批。亦要入決定清單。
2. 「等對完真 log 先決定，繼續做埋其餘幾份」→ NBA 22:15／22:45 加正式班；真 log 顯示當晚係冇賽事，建議唔加，要話返畀佢知。
3. 雲端總指揮六份工作單，加澳洲混合排名：狀態睇上面表。

I 表：第五輪「途中發現，未做」六點，加上面「本機要跟進」同「補記本機跟進」每一點各開一行。
