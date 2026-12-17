# EXP-20261218-01 AU 真步速對市場殘差（dev 預先登記）

- 假設：`pace_figure_score` 越高，控制市場勝率後獨贏機率仍越高。
- 語料：EXP-20261217-03 同一 AU dev replay（2026-08-05 至 11-23）、同一 10:30 前 Sportsbet FixedWin 去水價及篩選；禁止讀 holdout。
- 兩臂預先指定：原值、場內平均秩百分位（高分較高；平手平均）；中性 60 當缺值代理，按場內有／冇中性值作描述分層，並報馬匹覆蓋；60 可能亦係真值，不能斷言實際缺失。
- 尺：沿用 EXP-20261217-03 條件 logit、log 去水市場概率 offset、L2 0.5×係數²；比較獨立校準純市場，頭 20 有價賽日暖身，之後每 7 日擴窗；按賽日 bootstrap 2,000 次、seed 20261217，重擬並報係數及 Δlog-loss（候選減市場）95% CI。
- 每臂探索性 PASS 須同時 Δlog-loss CI 上界 < 0、正方向係數 CI 下界 > 0；兩臂 Holm／LORD++ 5% 另報探索性，相關資料下 LORD 條件未確立。缺值分層只作診斷。
- 先跑 power_precheck；該工具使用排名尺，與市場殘差尺不同，不能當作本研究功效證明。若原 replay 冇特徵，不能用事後數據冒充原語料，判唔確定。

## 結果
有價 2,880 場／105 日，排除無同日快照 484、價同馬匹不匹配 807、賽果無效 9、缺價／去水失敗 33；暖身後 2,447 場／85 日。27,722 馬次中 1,472 次（5.31%）值為 60（包含暖身；不能等同真缺值）。

| 臂／評估分層 | 場 | Δlog-loss | 95% CI | 係數 | 係數 95% CI |
|---|---:|---:|---|---:|---|
| 原值／全體 | 2447 | +0.000501 | [−0.002226, +0.002555] | −0.002061 | [−0.006553, +0.002814] |
| 原值／場內有 60 | 507 | +0.000252 | [−0.007434, +0.006580] | −0.002071 | [−0.006590, +0.002898] |
| 原值／場內無 60 | 1940 | +0.000566 | [−0.002516, +0.002854] | −0.002058 | [−0.006547, +0.002825] |
| 百分位／全體 | 2447 | +0.000429 | [−0.002342, +0.002303] | −0.077562 | [−0.222741, +0.085976] |
| 百分位／場內有 60 | 507 | −0.000010 | [−0.007490, +0.006421] | −0.078551 | [−0.227877, +0.087318] |
| 百分位／場內無 60 | 1940 | +0.000544 | [−0.002748, +0.002731] | −0.077303 | [−0.221891, +0.086330] |

**判決：兩臂 FAIL**（未達預登記門檻；CI 跨零，不代表證明完全沒有訊號）。全體單邊 bootstrap p 原值 0.7656、百分位 0.7766；兩臂 Holm 均 1.0，LORD++ 按登記次序門檻 0.01094、0.00361，均不拒絕。共用歷史樣本令 LORD 條件未確立，僅作探索。結果 JSON：`docs/experiments/patches/au_pace_residual/results.json`。

## 功效預估
在研究結果之前執行 `power_precheck.py`（dev replay；假設入頭三差 1.4pp、覆蓋 0.5，純示例，並非真步速效應估計；3 seeds、50 null）：PASS 2/3，估計屬邊緣。此工具使用 AU 排名尺及其內部分割，並非本實驗市場獨贏尺，因此不能推斷市場殘差功效或取代其 MDE。

## 執行及限制
- 工作樹 HEAD `e471524e90a8fbad1d89acbdb3e7472a3eb2c859`；輸入 `/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/au-colab-dev/job/au_dev_replay_rerun.json`，SHA256 `344bffdee2cae4e7bd0c633507356efb3f6c64ee5d1d226fa8b8b7d9c44aee90`；該檔 4,213 場，日期全部在 dev 2026-08-05 至 11-23。
- 市場價格由本機 AU 根目錄對應 dev 場次 `Odds.json` 讀取，與原研究一樣；來源為可變資料，重跑可能變動。前推日期及樣本與原研究可對照。
- Replay 事後以完賽馬匹配對，未知開跑時間保留；不能證明價格和步速資料均於賽前可得，也不證明可交易收益。60 僅是缺值代理；分層模型用全體場次訓練，分層只報評估表現，非因果或獨立驗證。兩臂 CI 門檻按原文作探索性移用，原文並無對一般殘差臂定正式 PASS。
- 本機執行，未使用 Colab，CU 0。未讀正式 holdout。`./檢查.sh --quick` 包含近期真實場次 data_contract，為遵守禁讀 holdout 未跑；不可宣稱 quick 通過。

### 研究與驗證命令
```bash
TMPDIR='/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/edge1217/au/tmp' OPENBLAS_NUM_THREADS=1 python3 .agents/skills/shared_racing/scripts/power_precheck.py --platform au '/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/au-colab-dev/job/au_dev_replay_rerun.json' --gap-pp 1.4 --coverage 0.5 --seeds 3 --null 50
TMPDIR='/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/au-pace-resid-20261218' PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 python3 docs/experiments/patches/au_pace_residual/pace_residual.py
PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -q -p no:cacheprovider .agents/skills/au_racing/tests/test_au_early_prices.py .agents/skills/au_racing/au_wong_choi_auto/tests/test_pace_figure_individualised.py
```
相關 pytest 11 passed；裸 `pytest` 不在 PATH，改用 `python3 -m pytest`。第一次研究試跑到 96 次後因估計耗時而手動中斷；重新估算在本機數分鐘內可完成，之後完整重跑。

研究腳本 lint：`PYTHONDONTWRITEBYTECODE=1 python3 -m ruff check --select F821,F811,F823,F701,F702,F706,F707,E9 docs/experiments/patches/au_pace_residual/pace_residual.py`，通過。研究運算期間只移除一個重複 import，無改計算。
