# AU／HKJC 原始欄位訓練設計（2026-12-08）

供 Claude Code 收貨。依據 checkout `12097a7a`。本次做咗唯讀源碼核對同兩個早期日期樣本盤點。以下模型、測試、功效同 CU 都係執行設計，未有本輪實驗結果。

## 1　資料字典同賽前證據

每欄要報兩個分母。內容填充率＝有合法值馬數／截點馬單數；可入模率＝有合法值兼過時間與身份驗證馬數／同一分母。賽事共用欄另按場計。下表數字係檔案內容抽樣，未經全 dev 認證。來源版本同截點配唔到，記 missing reason；0 次出賽、冇戴配備、資料缺失要保留三種語義。

**AU**　抽查本機 AU_Racing/Archive 2026-09-01 至 09-04，16 個 meeting、125 場，1,207 個附詳情馬位，同份 Racecard 另有 281 個無詳情條目（包括退出）。分母同口徑寫喺每行。F 係各場 `MM-DD Race N Formguide.md`，C 係同場 Racecard，Facts 係同場派生檔。C／F 入模前須配返當次決策時間、馬單同雜湊。F 有版本時用 `AU_Formguide_First_Seen.sqlite/formguide_versions` 嘅 captured 版本，核對 observed_at_utc、sha256、history_sha256；後補版另列。SQLite 單獨只證明 F。

| 原始欄及來源 | 已見填充 | 落注時可得性、風險同處理 |
|---|---|---|
| C 標題／會議鍵：日期、場地、場次、距離 m、場名或班別；Track、Weather、Rail | 樣本有 C 125/125；Track 125，Weather、Rail 各 0；正式班別未逐場核實 | 用原公告版本；場名抽班次要保留原文同解析失敗；Going 更新要以截點前最後公告為準 |
| C 馬號、馬名、括號原檔、Trainer、Jockey、Weight kg、Age（年齡／性別）、Rating | 附詳情 1,207 匹：原檔、練馬師、負磅、Age 各 1,207；騎師 1,202；評分 824（68.3%） | 宣布後可得；保留替騎／退出版本。退出後相對檔只由截點名單計；評分用該日公布版本，禁用最新評分補舊日 |
| F Sire、Dam、Foaled、J/H | 父、母各 1,207/1,207；出生日期、人馬配搭未量 | 登記資料按馬匹 ID 對一次，出生日期換算當日馬齡；人馬配搭只認舊賽果或原版 |
| C/F Career、Last 10、Win%、Place%、Track、Distance、Trk/Dist、各 going、1st–3rd Up、12moRec、Prize、Ave $ | Career、Win、Place、Prize 各 1,207/1,207 有 token；其餘逐欄待量 | 只接受已封賽前頁。歷史重計要另命名「可見仗數」等，Sportsbet 最多 10 行含試閘；重計唔到獎金留空。見 AU-1 |
| F 逐仗場地、日期、場次、距離、cond、RaceClass、start/finish、margin、負磅、檔、騎師、沿途 @1200/800/400/Settled、WinningTime、對手 | 至少一條日期／finish 各 1,207；margin 1,197、WinningTime 1,202、Settled 893；其餘待量。包括試閘，正式賽子集另計 | 逐行嚴格早於 D，配對 event、馬、距離、單位，分開 trial/race；WinningTime 係頭馬時間；對手再出只計其結果已在 D 前公布 |
| F 試閘日、距離、名次、對手、時間；配備變更、練習／獸醫／官方試閘（有來源先開） | 含 trial 字樣 976/1,207；逐項有效值及官方配對率未知 | trial 關鍵字只供盤點；保留公開日期、事件類型、缺證據原因，唔將試閘當正式 win/place |
| F 場級 RaceL600／PF source、L600 Delta；逐駒全程官方時間；AU_Mobile_Sectionals 逐駒每 200m 時間、位置 | F 有 L600 Delta 1,158/1,207 匹至少一仗；EXP-20261124-32 舊口徑：場級約 85%、逐駒全程有效約 18%、11-24 有至少一仗手機分段 6%；12-08 正式 dev 未量 | 分開場級與個體、絕對時間與差值；`au_mobile_sectionals.py` 記錄、比賽日同發布時間雙截止；歸一化參考表禁用未來。無 lineage 嘅 PF backfill 關閉 |
| F T/J (LY)；AU_Sportsbet_People_Snapshots.jsonl；AU_{Jockey,Trainer}_Ratings.csv；舊賽果人馬／騎練組合 | LY 練 1,193、騎 1,196／1,207；有合格版本嘅比例未知 | 騎練率、tier 依 AU-2／4；組合只由已公布舊賽果建計數；現成無日期組合表屬 display-only，直接攞去 fit 會改變其用途 |
| Facts 步速、跑法、同場組成；Logic 凍結引擎 ability；SP、BSP | 分列派生／基準／評估；新 dev 配對率待量 | Facts 只作追溯／一致性核對，派生值要可由獲准原始欄重建。相對位置同場均只見截點名單。價、Flucs、ROI、提示文字皆隔離；ability 只用作對照或預登記殘差 offset |

**HKJC**　抽查外置碟 `hkjc-history/replay_all` 2021-09-05 沙田及 09-08 跑馬地，18 場 218 匹回放出賽馬。呢個分母已受賽果選馬影響。上游係 `hkjc_history_replay_build.py`、`parsed/horses.jsonl.gz`、`parsed/sectionals.jsonl.gz`、歷史官方賽果。賽前有機會公布，仍須核對該版本喺指定截點已經可見。

| 原始欄及來源 | 已見填充 | 落注時可得性、風險同處理 |
|---|---|---|
| 排位表／官方公告：日期、場次、場地、草／泥、欄位、途程、班次、going；馬號、名、烙號、HKJC馬匹ID | 18 場有表，馬名、烙號、ID 各 218/218；歷史截點馬單及 going 未認證 | 回放從今場分段頁／賽果起表，`_started(row)` 用名次或退出碼篩人。要搵獨立賽前馬單／公告；未核實場次不能用最終匹數、相對檔或以結果定 softmax 分母做賽前預測 |
| 排位表負磅、騎師、練馬師、檔、排位體重、評分、評分+/-、配備 | 前六欄各 218/218；評分差 209/218；配備有字 175/218 | builder 用當場 results.actual_wt、horse_wt、draw、jockey 及馬頁 today.rating／gear。逐欄核對當日賽前排位、磅重更正與換騎公告；同值或檔名本身唔證明已可得。空 gear 須查係無配備定未知 |
| 馬頁 profile 父系、母系、性別；出生年／年齡、來港／海外往績 | 父母、性別各 218/218；其餘未量 | 父母連固定馬 ID；性別狀態可隨閹割改變，採 dated 版本；海外資料欠缺獨立可見性另記 |
| 賽績.md／horse.runs：舊賽日、場地／途程、評分、班次、騎師、檔、負磅、體重、名次／出馬數、輸距、走位、距上仗日數 | 有往績及休賽日數各 212/218、兩仗 201/218；有舊檔／馬重／名次／舊場匹數各 212/218；輸距等未量 | 日期 < D，逐仗按馬ID、舊場地／場號連結，去除退出／無效，舊馬頁之外嘅馬歷獨立標缺；識別 provider 截斷同真正初出 |
| sectionals.horses[].sections[].time；舊場完成時間、分段位置／末400、場地變體、標準時間 | 至少一仗分段 212/218；逐段完整性、位置同標準覆蓋未量 | 只納較早場已發布段速；用官方路程同距離相應分段數，唔由秒數估距離；標準表只用當時可見舊季，變體只用此前已結束賽日。沿用 pit_sections 語義 |
| 賽績.md 能量／短評、SpeedPRO 疊數、往績事件報告／vet；試閘及晨操 | 樣本能量、短評各 0/218；海外、vet、晨操、試閘未量有效日期覆蓋 | 回放有結構性空欄；短評空白唔代表無事故。官方獸醫紀錄、試閘／晨操按事件兼公開日期核對，隔離事後更正；缺資料唔填「健康」 |
| 逐場賽果：舊騎練、同程、人馬、對手其後名次；排位表＋舊仗：跑法、轉配備、同場 pace | 全 dev 待量；W49 欄位健康「人馬歷史」adjustment 為 50%（252 匹，屬另一口徑） | 計數只用 D 前已結算舊仗，保留 starts 分母及 cutoff；對手下一仗上限一樣係 D。master、tier、draw 表須版本化；跑法及配備沿用引擎 run_style／gear |
| 引擎 raw、上仗最終獨贏、今場最終獨贏、pos | 評分／標籤配對分母由正式 dev manifest 產出 | 既有引擎有已批准、嚴格舊仗嘅 market_history，基準須忠實記錄；純 raw 臂不加任何賠率，殘差臂披露基準已有上仗價。今場價只入市場尺，pos 只入標籤 |

較早研究限制設計範圍：EXP-20260928-02（AU matrix／hybrid）、EXP-20261008-02（HKJC 鎖頭二重排）均無正式改善證據；EXP-20261116-19/22（AU 逐駒分段同完成時間）、EXP-20261203-02（HKJC 路程正確性及排名）提供輸入家族對照。委派提供嘅 2021–23 leaf-GBM 結果只用於排列研究次序，本輪未重現。12-07 gap_report 見 AU W49 零個告警、HKJC 有上述人馬欄；兩邊 Field_Health 主要量引擎輸出。hypotheses.jsonl 例如 AU「同場未上過名」有 born 日期，獨立 forward 驗證，勿搬做歷史揀參。

## 2　七個 future-append 洩漏及入場條件

EXP-20261015-04、EXP-20261015-02 已記錄上游修正。現存兩份 test_*_future_append_invariance.py 仍有歷史 expectedFailure 字樣，唔代表七個 case 仍然 xfail。新 raw reader 繞過引擎，所以要對佢自己嘅行、缺值、馬單、衍生值同封包 hash 驗一次。每項前後共用 D、固定時鐘、模型版本；加入同馬同騎練極端未來 F，同日過截點另試，正對照改一項合資格舊值必須觀察到差異。

| 漏洞 | 修法及阻擋範圍 | 驗收情境 |
|---|---|---|
| AU-1 Sportsbet 只剔未來往績行，仍抄整頁 Career、獎金、勝率等累計 | 只取原捕捉版，或 pit_runner_stats 嚴格舊行重計兼標記下限；隔離無法證明嘅歷史原檔 | 改未來勝負、獎金；同日賽後重抽、可見行超上限、冇獎金來源亦要驗 |
| AU-2 LY 騎練率取最新 cache | 歷史只取悉尼 D 日零時前最後快照，用 sb_people_stats.load_as_of；冇快照為缺 | 插 D 日凌晨、D+1 極端 LY，刪舊版本，兩個下游都不得退返 current |
| AU-3 舊 draw bias 由全份賽果 CSV 算 | 10 月曾用 Date < D sidecar 重建，11 月 EXP-20261102-09 移除舊矩陣；現行 draw.py 用當場檔。只有重新設計「歷史檔位比率」先需要逐場 PIT 聚合 | 插之後外檔全勝，舊 D 嘅原檔、同場相對檔、歷史格均應不變；新 reader 不得讀退休矩陣 |
| AU-4 缺 LY 時跌落無日期騎練 tier | 每行 as_of < D 方可用，缺版本留空；審查所有 fallback | 特意令 LY 缺失，再變動同日／未來 tier，另驗一個真舊 tier 讀得到 |
| HK-1 Formguide 往績無日期閘 | parse_hkjc_formguide(as_of_date)，剔同日、未來、壞日期，重編 idx | 插 F 頭馬及快段速，驗舊仗次序、首仗、末段、缺值均不變 |
| HK-2 master 被擋仍取現時 tier，小樣本 prior 亦受污染 | 歷史 tier_loader 需版本 as_of_date ≤ D，另證明當日已發布；缺版本引擎中性 60，raw 用 null 加原因 | 同時驗無 master 及少樣本 blend，替換未來 tier，真過期同未知日期都唔准入 |
| HK-3 無 race_date 時 temporal_source_is_safe 放行 current master | live_priors 未知日期 fail closed；新表連比賽日期都解唔到即隔離成場 | 冇日期資料夾兼 Logic 冇日期，改 master 勝率，唔可以揀 live；補回合資格日期後先可出行 |

舊記錄另有 **7 個 AU 賽後重抽 meeting**（08-12 五個、09-09 Randwick-Kensington、10-11 Seymour）。EXP-20261016-12 嘅研究曾排除，唔外推到新 manifest。以日期＋場地＋摘要來源逐個做反連接／排除證明。HKJC 最終馬單、實際負磅及今日馬頁狀態係今次額外發現，另設「改今場結果、退出碼、當日新公告，賽前特徵及分母不變」測試。舊引擎測試只證明舊讀徑；docs/audits/WONG_CHOI_STAGE5_HISTORY_READER_2026-10-10.md 亦區分封包完整性同 PIT 證據。

## 3　版本化 as-of 表

兩個平台獨立 reader、單位、詞典同模型；共用欄位審計格式。每個版本／決策政策一行一馬一賽，主鍵 (platform, local_date, venue_id, race_no, runner_id)，記 provider_event_id、horse_id、馬號、decision_at_utc、賽場時區、名單版本。AU 馬名正規化只供配對，撞名／換號要查唯一對應。截點取有憑據嘅正式預測或下注決策，預先寫定版本選擇法；只知賽日或開跑時刻而無法證明當時可見，標 unknown。歷史資料按 event_time < D 及 available_at ≤ decision_at 雙閘。事後下載嘅歷史行若有獨立可追溯發布版本，另記其證據；mtime 唔算。

外置碟 `/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/racing-full-training/<platform>/<version>/`。開工先核實 mount、內置空間 ≥10 GB、TMPDIR 指外置。原件原位，快照用 wongchoi_paths.prediction_snapshot_dir 解讀 offload；無碟報 offline。輸出分 features、prior_runs、lineage、labels、market、folds、OOF。lineage 每個值／來源群存來源 URI、欄、source sha、事件及首次可見時間、證據類型、解析版本、null reason。manifest 記來源與輸出 hash、Git SHA、環境、單位、版本、分區、排除與日／場／馬數。完整校驗後原子發布新版本；重跑相同輸入 hashes 應一致。舊版本保留。

本地可信分區先依正式完整日期索引產生 dev 白名單；AU 按正式 dump 嘅 au_eval.load_races() 結構及 date_partitions() 原有日期次序、最後 ceil(15% 日期) 邊界，再同 2026-08-05 起乾淨日期取交集。沿用已凍結正式 manifest 嘅分割母體，記錄先後順序；唔好對刪場後或 dev-only 檔再切 85/15。無日期觸發 index fallback 直接拒絕。需要完整索引時由總指揮提供純鍵分區 manifest，研究端只開已裁 dev 檔；load_races 會整份 json.loads，禁止用全量混窗檔「讀完先過濾」。HKJC 用 replay 鍵及正式 dev 2020-09-01 至 2024-07-31，2019/20 只作獲准本地歷史暖機。v5 load 及市場價 loader 可能先讀全檔，故先設純 dev staging 同限窗價格索引。

先凍結截點名單及每馬預測，再由本地評估器 join 官方 pos、win、top3、DNF／退出／平頭狀態，跟正式尺嘅既定 eligible／平頭語義；fit loss 另預登記平頭分攤、無效場排除。場內 N 特徵只計截點馬單；官方尺嘅有名次 N 只在評估層。按凍結策略處理退出，唔用最終名單反算場內特徵。每場驗鍵唯一、馬匹次序／標籤／價格完全對齊；整場不匹配另列。缺欄馬仍出分；需要 fallback 則事前鎖定同報比例，唔可以只對有資料馬計分。coverage 同時計分區／月份／馬場／初出馬；附全部正式 dev 場數到合資格子集嘅流失表，同一子集上重算 baseline，覆蓋不足只可報子集診斷。

## 4　模型與共同輸出

輸入按賽事、馬匹排位、歷史表現、騎練、試閘、逐駒段速分組。逐仗留 nested／long 原始列；每 fold 由獲准舊仗取先後次序、近 1/3/6 仗、可見次數、樣本分母與缺值；標準化、類別字典、缺值處理、選欄、早停只 fit 內層歷史。高基數馬／騎練 ID 優先作 join，任何 target encoding 只可用更早已公布結果，禁同日互看。確認家族及小網格先登記，逐組加入／移除作 ablation，舊 leaf-only 同凍結引擎各作對照。

| 臂 | 訓練目標及交付嘅單一 raw ability |
|---|---|
| 條件 logit／多項 softmax | 線性正則化，按 race 對 win share 正規化；交馬匹線性預測值。純場次常數會喺 softmax 抵消，距離等須預定同馬匹特徵交互 |
| GBM win／place | XGBoost、CatBoost 各用相同原始欄與外層 fold；分開 win 及入前三二元 loss，交各自 margin 作兩個候選，記缺值同每場樣本權重。place 定義跟排名尺頭三 |
| LambdaRank／LambdaMART | 每場一個 query，鎖 relevance（例頭馬 3、二 2、三 1、其餘 0）及 truncation；交排序 raw。NDCG 只用作內層診斷 |
| 引擎＋殘差 | 固定 p_base 由早期校準、以 logit(p_base) 為 offset fit 受縮減 raw 修正；交 offset＋修正，另出零修正臂確認 baseline parity。offset 同原始引擎尺度不同時要先定映射並驗排序／校準。引擎或 overlay 有跨 fold fit 來源只可作現行比較尺；作訓練特徵要舊版本或過去資料交叉擬合 |
| 校準 | 原始排序固定；win temperature／place logistic 用過去 OOF，報可靠性、Brier、NLL；校準本身若申報候選，一樣過排名及市場尺。不得直接以自家校準成績替換官方逐窗校準 |
| 市場混合 | 本地 market_ruler 內部按既定模型比較市場＋z 對淨市場；只係評估診斷。唔輸出可部署混合分，唔以當場價選欄／早停／核定超參 |

每個臂同一個 evaluator 接口：預先封一份逐馬 OOF raw，AU 按 baseline 原有 meeting/race/rows 次序換 ability，HKJC 按 meeting/race/horses[].n 換 raw 並由分數重排 picks，同分按凍結馬號序。校驗每場所有馬，不容 evaluator 靜靜交集或缺馬回退。原始單位差異會影響「candidate−base」場內洗牌 null，將新模型分數映到引擎尺度嘅規則只可用較早訓練段預定，輸出雙方分散度同正／負對照，禁止為過 null 再改尺度。

## 5　時間切分、功效與判決

- AU「約 15 個月」須由 manifest 驗證。現有正式尺 CLEAN_SINCE = 2026-08-05，至 2026-12-08 全窗上限約四個月，切 dev 後更短。現階段先用 expanding 月度：首完整可用月 warm-up，之後逐月預測，內層只睇更早完整賽日；缺歷史冷啟規則預登記。將來真有 15 個合資格月才可預登記頭 6 月暖機＋3 個季度 OOS，月度輸出作穩定度。唔用舊賽後頁延長窗。官方兩臂校準頭 20 個賽日只 fit，此後每 7 賽日重 fit；交足暖機 raw 及 training cutoff，禁止事後裁去差月份。
- HKJC 按季 expanding：2019/20 暖機，2020/21 起訓練，正式 OOS 2021/22、2022/23、2023/24，各用之前季。提供更早期合法預測作校準，含各 fold 可見日期、訓練集上限、label availability，唔做隨機逐馬切分。
- 開 fit 前用正式 dev baseline 跑 power_precheck.py，G 用事前合理效應、C 用 PIT 覆蓋。理想訊號 PASS <50% 預設暫緩，50–80% 寫理由。檢查 A/A、日期置換／同場 raw 差洗牌、已知方向正對照、單日重播及 train/serve parity。按平台預登記同一決策家族，保留失敗臂；在外層賽日配對差求單邊 p，Holm step-down 控 family-wise α=.05，報 m、原始及調整 p。探索網格封內層，外層每個被用嚟揀嘅候選計入比較。
- 排名：AU au_logloss_ruler.evaluate(version="v2")、HKJC hkjc_replay_compare_v5.py --window dev（v5.2）。各用自家過去資料校準場內中心 raw 及 logit(3/N)。逐馬 top3 ΔNLL＝候選減引擎，配對賽日 bootstrap 2,000 次，上界 <0；AUC 差下界 >−0.0015；Gold、Good 點估各 >−1pp；勝過 95% 場內洗牌 null。HKJC 爭勝馬頭二 PL 唔可顯著差；額外報頭二揀中入三總匹數差、首選贏差及 CI。AU 另報 v3。列每 fold 場數及方向，bootstrap 用整賽日共享索引同原指標分母。
- 市場：AU 官方 SP，另用 au_bsp 配完整場；缺 BSP 報 n/N、日期、原因，唔代填。EXP-20261124-92 有舊 BSP 配對，本輪覆蓋未知。HKJC 用官方最終獨贏 odds，比對日期、場號、名次與馬匹身份，平頭有歧義剔出市場配對。A＝市場＋模型相對淨市場 Δll 下界 >0；B＝獨贏增量之差 ΔΔ 下界 >0、頭三 ΔΔ 點估 ≥0、三時間塊齊且至少兩塊正、至少 30 計分賽日。gap_change 同 95% CI 必報。
- m3 追市場軌：排名 PASS 且 paired.gap_change ≤0。贏市場軌：B PASS、排名 ΔNLL 下界 ≤0 兼排名護欄；AU SP 要 PASS，BSP 獨贏 ΔΔ 點估 ≥0，完全缺 BSP 就係此軌未確認。HKJC dev 過先交總指揮按家族開一次 holdout 確認，獨贏 ΔΔ 點估 ≥0；其他確認亦依合約／預登記由總指揮掌握。dev 研究唔判最終 KEEP。真錢規則另需相應市場 A 同扣成本 ROI forward。保留可退回嘅 baseline。

## 6　Colab T4 批次

計算預算假設用 repo colab_llm.py 嘅 T4 規劃值 1.5 CU/h，以下係兩平台合計嘅初輪限量估算，未實測樹模型速度。逐 job 記耗時、開始／結束 CU，先做一折再估剩餘成本。

| 次序 | 地點、估算 CU | 輸出 |
|---|---|---|
| ① 截點、白名單、抽取、PIT／配對、功效 | 本地 CPU，0 | 來源字典、coverage、reject ledger、配對 manifest、帶 hash 嘅 dev-only 包 |
| ② 一折 smoke、資料 dtype／group 邊界 | T4 10–20 min，0.25–0.5 | 輸出重播鍵、記憶體／吞吐及修訂預算 |
| ③ 線性／零殘差對照與校準 | 本地 CPU，0 | baseline parity、OOF 索引、校準診斷 |
| ④ GBM win/place 小網格、鎖 early stop | T4 1–3 h，1.5–4.5 | 每 fold 預測、最佳迭代、設定及環境 |
| ⑤ LambdaRank、引擎殘差 | T4 1–2 h，1.5–3 | 逐場排序 raw、零修正對照 |
| ⑥ 已登記 ablation、必要重跑 | T4 1–2 h，1.5–3 | 家族對照、分組增量、重現紀錄 |
| ⑦ 官方尺、bootstrap、Holm、市場配對 | 本地 CPU，0 | dev 報告、未決條件、凍結預測與 hashes |

合計約 4.75–11 CU。以 smoke 實耗重估，batch 完即終止 runtime；GPU 目標不支援或合不攏時 CPU 跑同一目標並記版本。經 ./wongchoi-colab，提交前逐列核對 dev allowlist、日期 min/max、horse/race/fold 唯一性、schema allowlist 及 sha。在本機封裝獲准上傳嘅特徵及 dev 訓練標籤（分表），外層測試標籤／市場價留本機；逐 fold 只上傳早期 train labels，同批可用更早已公布嘅結果必須按 fold 隔離。真資料須符合 repo 已批准指定研究檔範圍，否則 smoke 用合成資料。唔上傳資料根、原頁、個人路徑、帳密、正式 holdout 或 terminal；收回預測先驗 hash、鍵數同 cutoff，再本地合標籤。

## 7　分工、順序、第一個交付

1. **Terra** 先交本地只讀來源審計原型。各平台揀兩個 dev 賽日，輸出名單證據、日期／ID／原檔／上仗日期／上仗名次／休賽日數、一張逐欄 coverage、每個排除原因，以及可重播 manifest。若 HKJC 冇原賽前名單，原型應交被隔離嘅場數同缺證據清單，保持正式訓練集為空。呢個係第一個可驗收交付，0 CU。
2. **Sol** 獨立由原件反算抽樣、驗上面四加三組 mutation、撤馬／同日更改、馬號碰撞、價格／結果反向污染、每個 feature 嘅來源最遲時間，同 dev 邊界；require 生效嘅正對照。抽樣兩套得到相同名單、合法原始值、額外加 F 不改 D，先放行相關欄。未獲證明家族保持隔離，唔阻住已有證據嘅家族。
3. **Terra** 擴展到完整 dev，同正式 keys／baseline 對齊，交日期跨度、分層實際可用率、配對流失、功效後，由總指揮預登記各臂及算力。按表跑 OOF，Sol 再覆核 fold／模型結果隔離及兩把官方尺嘅接口。
4. **Claude／Kelvin** 收 dev 證據、決定要唔要開正式確認、判 KEEP／REJECT 或等待新數據，再決定 forward／部署。今次設計未觸及任何此類操作。

主要依據：AGENTS.md「改模型嘅規矩」、docs/model-evaluation-contract.md、docs/experiments/INDEX.md；兩份 EXP-20261015 PIT 修正與相應 future_append 測試；docs/plans/2026-11-13-hkjc-historic-engine-replay.md、hkjc_history_replay_build.py 的 race_inputs／racecard_md；AU First_Seen、au_eval、au_logloss_ruler，HKJC replay_compare_v5、shared_racing/scripts/market_ruler.py。本輪只量上述日期嘅內容填充；全 dev 可入訓練率、BSP 配對、實際 CU、模型效果均待驗證。
