# EXP-20261212-04 — HKJC J1 鎖頭二（只重排第 3–6 名）試上線

- 日期：2026-12-12｜狀態：**唔上線（開關保持關，見文末）**｜決定：Opus（Kelvin 12-12「有量度改善先上線、forward 監察、唔達標就撤」＋「深挖 J1」）
- 來源：EXP-20261117-05（J1：13 個未入分訊號一齊 refit）。J1 原版 forward（2026-11-18 起 69 場）Good −4.35pp［−8.0, −1.4］顯著差、
  頭三捕捉@5 +2.9pp［+0.9, +5.1］顯著好 → REJECT 原版。

## 做法
保持現行排名第 1、2 名同第 7 名以後不變，只用 J1 最終分數重排原第 3–6 名；第 3–6 名內任何同分（或 2＝3、6＝7）成場保持原序。
Good 由構造保證不變（逐場斷言）。實作：`hkjc_racing_engine/joint_lock2.py`＋`hkjc_auto_orchestrator.score_logic_data` 最終排序前；
開關 `joint_lock2.ENABLED`／`WC_HKJC_J1_LOCK2`。chip「J1 試上線 · 第 N→M」。規格：handover/2026-12-12-astra-hkjc-lock2-impl-spec.md。

## 證據
| 指標（forward 69 場、7 賽日、harness fixed_rule） | Δ | 95% CI |
|---|---:|---:|
| Good | 0 | [0, 0] |
| Gold | +4.35pp | [0, +10.77] |
| 頭三捕捉@5 | +2.42pp | [+0.89, +4.48] |
| NDCG@5 | +0.0186 | [+0.0067, +0.0306] |

- 正式路徑 ON 對 arm 對封存推介：69/69 場排序一致（scratchpad j1lock2/equivalence.json）。OFF 逐字節同改動前一致（test_joint_lock2_off_parity）。
- **限制（照實寫）**：J1 係數 fit 喺 2019/20–2025/26，forward（26/27）對係數係樣本外；但「鎖頭二」構想係睇完同一批 69 場先提出，
  屬事後揀結構（冇 fit 參數）。dev 唔可以獨立驗（係數樣本內，且 harness PIT loader 會讀全季）。所以係「先上線＋forward 撤回監察」，
  唔係 KEEP 判決；市場尺 m3 未跑。

## 撤回監察（預先登記）
`hkjc_forward_tracker.FORWARD_TESTS["joint_lock2_post_live"]`：由首個實際啟用賽日起，ON 對 OFF（revert arm）配對 156 場判一次：
頭三捕捉@5（ON−OFF）CI 下界 ≤ 0 或 Gold Δ < 0 → 建議撤回（等 Kelvin）。功效：+2pp 約 156 場（Astra 估）。
## 決定（2026-12-12 夜）：唔開開關
Kelvin 質疑 69 場太細 → EXP-20261212-05 dev 四季 walk-forward 回放（3,323 場／352 賽日，對 J1 係數樣本外）：capture@5 +0.10pp［−0.21,+0.42］、
Gold 0、Good 0 → 69 場嘅 +2.42pp 係事後揀結構嘅高估。預期效應 ≈0.1pp，156 場撤回監察判唔到。Kelvin 同意 Opus 建議：**`joint_lock2.ENABLED` 保持 False**；
接駁 code 留喺 main（OFF 逐字節一致，冇影響）；`joint_lock2_post_live` tracker 冇啟用日期就唔計數。J1 原 shadow 照跑到 150 場。
