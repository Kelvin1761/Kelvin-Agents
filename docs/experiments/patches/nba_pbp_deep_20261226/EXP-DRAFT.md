# EXP-YYYYMMDD-XX：NBA 逐球深入：出手質素、輪換形狀、同隊配搭（Colab）

> **草稿（未登記、未封存、未開跑）**。正式登記前總指揮須：
> 1. 跑 `python3 .agents/scripts/next_experiment.py` 攞正式編號，取代 `EXP-YYYYMMDD-XX` 同檔名，搬去 `docs/experiments/` 並更新 `INDEX.md`。
> 2. 跑完 `all.sh`、`report_pbpdeep.py`、`vq.py`、`smoke_train_judge.py` 後，將所有 `TODO` 換成真實數字與 sha256。
> 3. 完成 B 級獨立覆核後先開 Colab 單。

狀態：**待登記／待跑**。來源：K207；接 EXP-20261225-01、EXP-20261226-02、EXP-20261226-03（EXP-20261226-03 正式判決過關：−0.00036，齊 23 個較淨低 12 個再好 +0.00008，底固定用齊 23 個 `BASE_SET='full'`）。

## 問題
喺已過關嘅 129 欄底表（102 欄逐場＋齊 23 欄舊逐球 `_pb_`，全部只用 `deep.py` 同一份 `games.<季>.csv` 嘅 `ok` 場重砌）之上，
再加三組共 19 個深入逐球特徵，各自對底有冇穩定改善？

- **出手質素（`shotq`，6 欄）**：`z_rate_sq_xpts`、`z_rate_sq_luck`、`z_rate_sq_fd`、`z_rate_sq_and1`、`z_rate_sq_catch3`、`z_rate_sq_blocked`
- **輪換形狀（`rot`，9 欄）**：`z_rate_ro_pf`、`z_minutes_ro_foulsit`、`z_minutes_ro_q2/q3/q4`、`z_minutes_ro_up/dn`、`z_minutes_ro_trend`、`z_minutes_ro_depth`
- **同隊配搭（`mate`，4 欄）**：`z_minutes_mt_star`、`z_rate_mt_dfga`、`z_rate_mt_dast`、`z_minutes_mt_samepos`

## 數據同洩漏護欄
- 三張公開表（ESPN 同源）經 `deep.py` 統一核對：附加賽、非常規賽、表演賽、缺表、缺值、日期矛盾、球隊不足、同場重複身份、缺節、截斷、正選問題、陣容衝突、換人ID0、名單外球員、官方出手／三分對唔上、官方分鐘差 >12 分鐘一律剔場；常規賽剔場 >3% 成季停。
- 底表 102 欄（`build_base.py`）、舊 23 欄 `_pb_`（`agg.<季>.parquet` → `basefeat.py`）、新 19 欄（`deep.<季>.parquet`／`pair.<季>.parquet` → `deepfeat.py`）全部只讀同一批 `ok` 場；禁日（`2026-10-29`、`2026-11-01..03` 及 `> 2026-11-30`）唔入表。
- 禁用 `game_spread`、`home_team_spread`、`home_favorite`、`game_spread_available` 同今場缺陣資料（`z_minutes_vacated`、`z_minutes_vacpos` 僅計上一場）。
- `shotq`/`rot`/`mate` 全部只用日期嚴格早過今場嘅賽事，收縮目標只用上一季；`mt_star`/`mt_dfga`/`mt_dast` 按（球員, 球隊）衰減。
- 分兩包上載（唔截季、唔減底欄精度）：`up_a`＝底＋出手質素＋同隊配搭（139 欄＋`y`），`up_b`＝底＋輪換形狀（138 欄＋`y`）；冇 `stat` 欄。
- 底表新舊行數對比：TODO（填 `report_pbpdeep.py` 實測值）
- 逐季常規賽／季後賽剔場率：TODO（填 `games.<季>.csv` 實測值）
- `up_a`／`up_b` 檔數與大細：TODO（填 `report_pbpdeep.py` 同 `vq.py` 輸出）
- 截止日核對（2014、2020、2026 季頭／中／尾）：TODO（填 `check_base.log`／`check_deep.log`）

## 判決規則（跑之前寫死，唔准改，照 `README.md`／`judge5.py`）
主指標係平均過盤 log-loss，加一組減自己嗰單嘅底（`ll_<組> − ll_base_<組>`），按日 bootstrap 10,000 次。三組分開判，每組過關要齊：
1. 單邊 p 三組 Holm 5% 過；總差 95% CI 上界 `< 0`。
2. 五季（2022–2026）至少四季係負。
3. 四項（PTS、REB、AST、FG3M）冇一項顯著變差（95% CI 下界 `<= 0`），亦冇一項點估計差過 `+0.0005`（照 `judge4.py`）。

多過一組過關，入最終模型前要合埋再對底跑一次。唔准逐個特徵揀，唔准換指標。過關亦唔會自動改正式推介。

## 限制
- Holm 只調整本次三組；2022–2026 測試季同底嘅選擇曾用於先前實驗，解讀結果要計及重複使用。
- 換隊後 `shotq` 同 `rot` 嘅個人衰減往績仍包含舊隊角色（K207 只要求 `mate` 按新隊重計）。
- 兩單各自 GPU 練一次底（共五個版本），因浮點尾差每組只同自己嗰單嘅底比。
- 2002–2010 無逐球核對表，僅用於 `build_base.py` 嘅 `z_minutes_career` 計次。

## 封存指紋（跑完 `all.sh` 兼更新清單後填）
- `deep.py` sha256：TODO
- `build_base.py` sha256：TODO
- `basefeat.py` sha256：TODO
- `deepfeat.py` sha256：TODO
- `pack_d.py` sha256：TODO
- `train_d.py` sha256：TODO（先填入實測總行數同日期）
- `judge5.py` sha256：TODO（先填入實測 `ROWS`）
- `up_a`／`up_b` 各檔 sha256：TODO
- Colab 單號：TODO（`up_a`）、TODO（`up_b`）

## 結果
TODO（等 Colab 兩單完成後由 `judge5.py pred.shotq_mate.csv.gz pred.rot.csv.gz` 填入）
