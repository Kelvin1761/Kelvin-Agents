# EXP-20261111-15 HKJC 換配備訊號：逐個配備分開量

- **日期**：2026-11-11
- **平台**：HKJC
- **假設**：某啲配備嘅變動（初戴／除去／重戴）會令馬匹表現好過「冇換配備」嘅同類馬。
- **搜索過嘅舊記錄**：EXP-20261010-05（除去配備 −3 剷走，所有配備夾埋量）、EXP-20260826-07（AU 配備變更，同 form 重複）。
  HKJC 之前冇逐個配備分開量過；`hkjc_expanded_corpus.py` 寫明賽果庫重建唔到配備。
- **改到嘅檔案／組件**：`docs/experiments/patches/hkjc_gear_events/gear_events.py`（新，純診斷）。冇郁引擎。

## 配置
- **baseline**：main `82322418`。配備喺 live 只做顯示，唔入分。
- **candidate**：冇。呢個係量度，唔係模型改動。

## 數據
- **語料**：排程 cache 嘅逐駒往績頁（`<場次>/.hkjc_cache/profile_cache.json` 46 份 + `wongchoi-scheduler/.hkjc_cache`），
  合併後 2,442 匹、36,831 仗。HKJC 喺配備欄自己標變動：`B1` 初戴、`B-` 除去、`B2` 重戴
  （實測：`1` 3,207 次全部之前冇戴過；`-` 3,503/3,554 上仗有戴；`2` 1,093/1,270 以前戴過但上仗冇戴）。
- **樣本**：33,987 仗非初出（2020-11 → 2026-11-08）；control = 冇任何變動標記 28,310 仗（入位 29.8%、勝 10.0%）。
- **三把尺**（全部對 control）：
  1. 對市場：今仗入位 − 同賠率段（25 段）control 入位率。
  2. 對自己：今仗輸距 − 「上仗輸距相同嘅 control」今仗輸距（處理均值回歸）。
  3. 原始入位／勝率（參考）。
- CI = 以馬匹做 cluster 嘅 bootstrap 4,000 次；逐格 p 做 Holm（每種變動 × 每個配備，n ≥ 40）。

## 結果（全期；完整表喺 `patches/hkjc_gear_events/result_all.txt`）

| 變動 | n | 上仗入位 | 今仗入位 | 對市場入位 | 對自己輸距（馬位） |
|---|---|---|---|---|---|
| 任何初戴 | 2,972 | 13.4% | 24.2% | −0.3pp [−1.7,+1.2] | +0.3 [+0.1,+0.4]（差咗） |
| 任何除去 | 3,199 | 8.3% | 24.1% | +0.4pp [−0.9,+1.8] | −0.1 [−0.2,+0.1] |
| 任何重戴 | 1,243 | 7.5% | 19.8% | **−3.8pp [−5.8,−1.7]** | +0.1 [−0.2,+0.3] |

逐個配備，CI 唔跨零嘅格（Holm 後全部 ≥ 0.05，除咗註明）：

| 格 | n | 對市場入位 | Holm | 前段（≤2025-08） | 後段（≥2025-09） |
|---|---|---|---|---|---|
| 除去 TT 綁繫舌帶 | 401 | +6.0pp [+2.0,+9.9] | 0.09 | +4.9 [−1.6,+11.5] | +6.8 [+2.0,+11.7] |
| 除去 H 頭罩 | 376 | +5.3pp [+1.0,+9.5] | 0.49 | +3.6 [−2.3,+9.9] | +6.5 [+0.6,+12.4] |
| 除去 SR 鼻箍 | 150 | −8.5pp [−13.0,−4.0] | 0.06 | n<60 | −7.6 [−13.1,−1.8] |
| 初戴 SR 鼻箍 | 99 | −6.5pp [−12.6,−0.2] | 1.00 | n<60 | −7.7 [−14.9,−0.1] |
| 重戴 B 眼罩 | 552 | −3.5pp [−6.5,−0.3] | 1.00 | −2.3 [−7.6,+3.5] | −3.9 [−7.3,−0.2] |
| 重戴 PC | 40 | −12.8pp [−19.6,−5.6] | 0.09 | — | — |
| 初戴 TT 後第二仗 | 353 | −6.1pp [−10.0,−2.0] | 0.15 | −8.2 [−13.7,−2.6] | −4.1 [−9.7,+2.0] |

對自己輸距 Holm < 0.05 嘅格：除去 PC −1.0 馬位（n 138，但前段 −1.6、後段 −0.3 跨零）、除去 E 耳塞 −1.5（n 40）。
初戴 P 防沙眼罩 +1.3 馬位（差咗，Holm 0.05）。

主力配備初戴（B 808、CP 651、TT 501、V 296、H 238、XB 232）對市場全部跨零；對自己輸距冇一個係進步
（V −0.5 [−0.9,−0.1] 係唯一負數，Holm 0.43）。

## 檢查
- **leakage-audit**：PASS —— 變動標記喺排位表已印，賽前拎得到。賠率只做 benchmark，冇入任何特徵。
- **golden_scoring**：冇郁（冇改引擎）。
- **限制**：
  - 存活者偏差：cache 只有 2026 年出過賽嘅馬，佢哋舊年嘅仗係「留得低」嘅馬。對市場嗰把尺受影響較細，原始入位率受影響。
  - 終盤獨贏賠率係 benchmark，唔係賽前拎到嘅價。
  - 「對自己」只按上仗輸距配對，冇控制班次／路程變動。
  - 33 格一齊睇，Holm 之後對市場冇一格 < 0.05。

## 結論
原始數字睇落換配備之後大進步（初戴上仗入位 13% → 今仗 24%），但呢個係均值回歸：換配備嘅馬上仗跑得差，
同上仗輸距一樣而冇換配備嘅馬比，初戴反而差 0.3 馬位，市場亦已經完全計咗（−0.3pp）。
**冇任何一個配備嘅初戴有可靠嘅正面效果。** 兩段時間方向一致嘅只有：除去綁繫舌帶／除去頭罩（市場低估約 5–6pp）、
重戴（市場高估約 4pp）、鼻箍任何變動（差）。全部係對市場嘅 cohort 差距，Holm 後唔顯著，亦未驗證喺模型之上有冇剩餘訊號。

**決定**：MEASUREMENT（唔改模型；配備維持只做顯示）
**commit**：727afa6d（記錄＋一次性腳本）；每週追蹤見下面。

## 已接入每週 review（2026-11-11，Kelvin 要求）
- 量度邏輯搬咗去 `.agents/skills/hkjc_racing/hkjc_daily_auto/hkjc_gear_tracking.py`（純 Python，冇 numpy；
  路徑經 `wongchoi_paths.HK_RACING`，另加排程 worktree 自己嗰份 `.hkjc_cache`；壞 JSON 會跳過）。
- `hkjc_daily_schedule.run_weekly` 尾多一段「🔧 配備變動追蹤」：三種變動合計，再列 CI 唔跨零嘅配備格（最多 6 個）。
  失敗只少一段。每週結果寫入 `<HK_RACING>/HKJC_Gear_Events.jsonl`（同日重跑覆蓋）。
- 每週段用 1,000 次 bootstrap、冇做 Holm，所以「CI 唔跨零」只係提示，唔係判決。
- **只做診斷**：呢啲數字唔准用嚟加規則或者調權重；要入分就另開實驗行 model-regression-gate。
- `patches/hkjc_gear_events/gear_events.py` 留低做呢份記錄嘅重跑腳本（有 Holm、對自己輸距、分段）。

## 重跑
```bash
python3 .agents/skills/hkjc_racing/hkjc_daily_auto/hkjc_gear_tracking.py           # 每週 review 嗰段
python3 .agents/skills/hkjc_racing/hkjc_daily_auto/hkjc_gear_tracking.py --table   # 完整逐格表
S=docs/experiments/patches/hkjc_gear_events
PYTHONDONTWRITEBYTECODE=1 python3 $S/gear_events.py --json $S/result_all.json
PYTHONDONTWRITEBYTECODE=1 python3 $S/gear_events.py --until 2025-08-31 --min-n 60
PYTHONDONTWRITEBYTECODE=1 python3 $S/gear_events.py --since 2025-09-01 --min-n 60
```
