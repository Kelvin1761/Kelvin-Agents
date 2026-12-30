# EXP-20261230-01 網球 A 重新凍結（I496／I476／K272）

**覆核後作廢：以下結果只可重算，不能支持時點有效性或改善判決。** 賽事編號跨月重用曾令後期賽果倒灌；修復後身份、賽果及歷史特徵未證明於當日可用。封包及判官暫停，須先建立有證據嘅逐日資料和身份版本，再重新建表、封包及評估。

預先登記 2026-12-30（草稿 12-29，判法冇改；登記時未訓練、未見任何候選結果）。輸入係身份修復後副本，正式庫未寫入（等 Kelvin D29）。比較單位係同一場、同一方向、同一批修復後輸入。身份診斷同封存精選紙上帳獨立保存。本單唔以精選盈虧揀欄、年份、樹數或門檻。

- 母體用 12 月 29 日修復後副本。兩份本機表都由 2021-07-01 開始，沿用原版雙方賽果配對、來源去重、13 日排除、雜湊揀方向、7 位有效數字。2026 年沿用 EXP-20261224-35 嘅賽事開始日截點，TennisExplorer 只協助核對日期，唔做目標行。訓練保留原研究缺 v2 用原評分嘅行。比較正式 A 勝率只計有 v2、場地同支援級別嘅行。按現有 dev 閘至 2026-11-30；12 月保留期唔做訓練、比較或上載。
- 只交修復後嘅 A 原始欄、賽事條件、場號、開始日同標籤。Colab 寫 job 前逐份過現行網球 CSV 守門，封每份檔嘅 SHA256。舊模型留本機，以正式 manifest 指紋核對。兩個 DB、帳、球員識別對照同賠率唔入包。
- 固定 EXP-20261227-02 A 原有 28 欄、雙向擴增、反對稱 logit、補值、LightGBM 4.6.0、600 棵及全部 LGB 參數。最終 12 月 29 日凍結使用全部合資格 dev 賽果（開始日 ≤ 凍結日減 14 日）。欄序、樹數錯或原版純 Python 對 LightGBM 最大偏差超過 1e-9，就停止判決。
- **主要比較**用 2026 全部合資格 dev 日。舊臂係現行已封存 A（訓練最後一日 2025-12-17），新臂係同一套訓練程式喺每個計分日重新凍結，訓練最後一日 ≤ 計分日減 14 日。兩邊都喺同一份修復後表上計，同一開始日內唔更新。新臂只按賽事日期限制訓練段；資料當時可用未獲證實。
- **按年凍結考驗**再用原版 annual_predictions，每年 1 月 1 日減 14 日（含）截訓練，每年只訓練一次。逐年列訓練場數、最後訓練日、計分範圍同最長相距日數。正式舊模型已睇過 2025 及之前嘅資料，可同舊模型判高低嘅完整曆年窗只用 2026 dev。結果唔足以證明超過已測模型年齡仍有效。
- 同一批逐場配對計 log-loss（新減舊），按賽事開始日聚類 95% CI、四段、場數。按日同按年各做原值同兩邊向 0.5 收縮 12% 嘅敏感度。四項上界全部 <0 先列「值得再驗」，任何一項跨零就列「樣本分唔到」。主要比較下界 >0 列不支持更換。兩邊用同一列集合，漏場、重複場號、日期／標籤矛盾、模型／輸入指紋不符、分段不足或非有限數就拒判。無功效就如實報 CI。
- 最終凍結全樣本模型只准做序列化、特徵同計分逐行一致核對；佢自己嘅訓練行唔畀判官當作新舊表現。呢張單只產生候選同方法嘅歷史證據。原 EXP 啟用閘、正式重播、撤回監察、獨立覆核同 Kelvin 決定全部仍適用。

- **判官讀檔更正（12-30 11:40，未見任何比較數字之前）**：首次執行喺輸入一致核對就停咗（match 162447），冇計過 log-loss。pandas 預設讀數對約 1e-17 嘅值有捨入，163 場同 `float()` 最大差 6.2e-33；改用 `float_precision="round_trip"` 後 60,626 場完全相等。完全相等呢個要求、母體、比較同判法都冇改。判官雜湊喺封條入面，所以唔改舊封條、唔用舊結果：重新封包（六份輸入同訓練程式逐位元一樣，淨係判官雜湊唔同），先登記判官再重跑做 `tennis-refreeze-202612b`；第一次嘅結果作廢。

## 重現同交接

用有 NumPy、pandas 嘅 Python。實際訓練同合成端到端測試另外用 LightGBM 4.6.0。兩個 DB 順次跑，每次用獨立程序由唯讀來源按頁讀入記憶體（每份約 2.6 GB），保留已壓縮排名收據同原庫索引；所有訓練行仍按 dev 截點篩。打包只產生本機檔案。

```bash
patch=docs/experiments/patches/tennis_refreeze_20261229
scratch='/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch'
src="$scratch/tennis-ident-20261229"
out="$(mktemp -d "$scratch/tennis-refreeze-20261229-rebuild.XXXXXXXX")" || exit 1
export TMPDIR="$out" PYTHONDONTWRITEBYTECODE=1

for side in before after; do
  db="$src/copy.db"
  if [ "$side" = before ]; then db="$src/receipt.json.sqlite3"; fi
  python "$patch/build.py" "$db" "$out/$side" || exit 1
  python "$patch/build.py" "$db" "$out/$side" --verify || exit 1
  python "$patch/impact.py" inventory "$db" "$out/$side-inventory.json" || exit 1
  python "$patch/impact.py" upcoming "$db" "$src/receipt.json" "$out/$side-upcoming.json" || exit 1
done
python "$patch/impact.py" book "$src/receipt.json.sqlite3" "$src/copy.db" "$src/receipt.json" "$out/sealed-book.json"
python "$patch/impact.py" report "$out" "$src/receipt.json" --original-table "$scratch/dim-confirm-20261226/tennis2"
python "$patch/pack.py" "$out/after/table.csv" "$out/job-b"  # 目前因時點證據不足而拒絕
```

由總指揮決定立項、封判官同提交嘅時間。判官參數依次係修復後本機 `table.csv`、`job-b/seal.json` 同結果目錄（內含 `candidate.json`、`predictions.csv`、`receipt.json`）。判官搬到封存目錄後用 `WC_REPO_ROOT` 指返經覆核版本。重建時要用同一個正式 A 檔同相同 code。

## 已作廢的舊結果（2026-12-30，`tennis-refreeze-202612b`）

共同 2026 dev 5,492 場／105 個賽事開始日（另剔 134 場冇 v2 或者唔支援）。Δ = 新減舊 log-loss，負數係好。

| 比較 | Δ | 95% CI | 四段方向 |
|---|---|---|---|
| 每日用最新資料重新凍結（主要） | −0.00072 | [−0.00123, −0.00021] | 4/4 |
| 同上，向 0.5 收縮 12% | −0.00064 | [−0.00107, −0.00020] | 4/4 |
| 每年一次（截到 2025-12-17，同舊模型同一截止） | −0.00016 | [−0.00058, +0.00027] | 2/4 |
| 同上，收縮 12% | −0.00010 | [−0.00045, +0.00026] | 2/4 |

- 預先寫死四項上界全部 <0 先算「值得再驗」；按年兩項跨零，所以判「樣本分唔到」，唔事後改判法。
- 描述：按年臂同舊模型資料截止一樣，差別主要係身份修復，未見到明顯幫助；每日臂嘅好處似係嚟自「用到較新賽果」。每日重訓唔等於一次過重新凍結，唔可以攞 −0.00072 當單次更新嘅預期改善。
- 冇計盈虧，未證明贏莊家。評分冇改。候選凍結模型逐場計分同正式純 Python 完全一致（最大差 0）。
- 判官由 Astra 寫、總指揮改讀檔精度；未經獨立覆核。
