# EXP-20261216-18：退出唔計出賽

**狀態：Kelvin 2026-12-16 批准作正確性修正試上線，前提係 forward 撤回監察；實作未完成，未部署、未開始計數。**

## 問題及修正

舊 Facts／Logic 可能將退出記錄當出賽，影響生涯分類及相關輸入。候選統一使用 `hkjc_racing_engine.starts.is_valid_start`：非空、唔以 W 開頭、亦唔係 VOID 或「退出」才計出賽；顯示用退出分類另有較嚴格定義。Opus 確認 SCR／TNP 按 replay 定義計入屬刻意設計；這是已知限制，不能聲稱所有退出代碼均已剔除。replay `_ran` 錯誤計「退出」為出賽，今次保留原樣以免改動 dev 基線。

## 證據及限制

[dev 排查](../reports/2026-12-16-hkjc-scratched-dev-impact.md)記錄現成 dev 回放預先過濾大部分退出紀錄，不能代表 live 舊版輸入。上輪 dev 包 65,547 條往績對照舊 `_ran` 定義零差異；中文「退出」屬明文例外，指定 dev 日期範圍出現 0 次，統計命令見下。這並非完整模型配對回放。live 分數、排名及表現影響未量度，亦未證實改善。golden 只測已凍結 feature，不能驗證上游影響。

```bash
python3 -c 'import gzip,json,datetime; p="/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/hkjc-1213-fix-20261216/colab/work/data/horses_dev.jsonl.gz"; rows=(r for line in gzip.open(p,"rt",encoding="utf-8") for r in json.loads(line).get("runs",[])); print(sum(1 for r in rows if r.get("pos","").strip()=="退出" and "2020-09-01" <= datetime.datetime.strptime(r["date"],"%d/%m/%Y").date().isoformat() <= "2024-07-31"))'
```

Backlog：replay `_ran` 將「退出」計作出賽須另開單修正，因會改 dev 基線，需 Kelvin 決定及重新 calibrate。

### 2026-12-16 代碼逐值等價驗證

按 Opus 指示，只比較同一輸入下 main `40c0b81f` 與工作分支 Facts → Logic → auto 輸出，沒有讀取當日賽果檔或計算表現。三日獨立臨時複本、同一份騎練統計（排除賽果明細）、同一環境、禁部署；測試固定 `time.time()`，讓隨機驗證 nonce 亦能逐值比較，浮點絕對容差 `1e-9`。CSV 按場次及馬號對欄，同時比較原行序。

| 賽日 | main vs legacy=1 差異值 | main vs legacy=0 差異值 |
| --- | ---: | ---: |
| 2026-12-13 沙田 | 0 | 2,001 |
| 2026-12-09 跑馬地 | 0 | 231 |
| 2026-12-06 沙田 | 0 | 3,563 |

新版差異包括 `starts`、`_data.total_starts`、`hk_starts`、初出／生涯分類及其衍生資訊；12-13、12-06 亦有能力分、排名、標籤及其他衍生欄位差異，並非全部只限出賽數。完整逐值清單及可重跑腳本見 [差異清單](~/WongChoiData/WongChoiControl/learning/evidence/20261216-hkjc-scratched-legacy-equivalence-differences.json)、[腳本](patches/hkjc_scratched_starts/legacy_equivalence.py)。初步測試發現分支缺少 main 的 `formline_cutoff_verified`，已補回；nonce 以固定測試時鐘比較，沒有忽略欄位。三日 Facts 均有 WV 往績；本批未觀察到 legacy 原始名次合併導致差異，不能推論其他輸入亦等價。

**覆蓋限制：**隔離環境禁止網絡刷新，指定賽日既有 profile cache 未覆蓋所有馬；main 日誌分別有 97、91、109 次 profile 抓取失敗，兩邊均採離線後備。測試只證明這批不完整輸入等價，不能當作完整 profile 資料或 live 輸入之等價證明。統計檔係隔離副本，並非歷史 point-in-time 重建；比較不是模型表現評估。

## 預先登記嘅撤回監察

由完成部署後嘅賽日開始，逐場凍結新舊兩版賽前模型勝率，舊版以完整 legacy Facts → Logic → 評分重建；只記錄有退出往績且計數確實改變嘅馬所在場次，兩版配對同一組實際參賽馬及頭馬。只計有至少一場受影響及可配對嘅已完成賽日；影子缺失或 SHA 不符嘅賽日排除並記錄，其他未能配對、離線或時間證據不足不得當作無影響。Opus 12-16 改口徑：forward 未開始前改，唔係事後。

封存選用現有不可變 prediction snapshot：scheduler 先完成影子重建，再建立快照，manifest 記錄影子 SHA；失敗或逾時不收錄該輪影子。讀取沿用現有賽前快照選取及 offload 路徑機制。

首 30 個合資格已完成賽日，受影響場次逐場計 `Δ = −log(p新頭馬) + log(p舊頭馬)`，按場平均；以賽日為單位 bootstrap 2,000 次，95% 雙側百分位區間。下界 > 0（新版 log-loss 顯著增加）建議撤回；否則保留；樣本不足以計區間時不判。首次夠數及可判決時以現有 tracker 通知 primary，撤回由 Kelvin 決定。

**尚欠：** 賽前完整 legacy 雙路重建及凍結、受影響標記、賽果配對與缺失覆蓋檢查、tracker 登記及通知、dashboard 標籤。獨立統計函數及合成測試並不代表監察已接通。開始日期以部署及監察完整啟用後為準，不能追填已看過嘅資料。
