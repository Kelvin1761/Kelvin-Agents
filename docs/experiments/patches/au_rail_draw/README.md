# AU 欄位、檔位及跑法：dev 探索（未完成）

## 邊界同盤點

沿用 2026-12-14 已封存嘅 AU replay pack：乾淨日期 2026-08-05 至 2026-11-23（110 個 dev 日期），2026-11-24 起唔入 pack。封存日期由既有 `date_partitions` 按整日尾 15% 切出，唔係固定按場數切；唔應將呢個已凍結日期範圍誤當最新語料重新切分。當前排除表有 32 場場次，封存 replay 同排除表交集為零。

2026 年 replay 4,213 場，Logic 欄位位置 0/4,213。額外掃過同一 dev pack 全部 4,752 Logic 及 4,752 Racecard，欄位位置亦全部空；尚未證明其他外部 cache 無資料。本 worktree 預設 Sportsbet／RA cache 目錄不存在。不要將 unknown 當作相同欄位位置。冇安全證據分類細場州份／類型：暫時其他場地統合 `other_state_unknown`，呢個係研究限制。

現行 `draw.py` 已有 ≥8 匹嘅實驗性 live 檔位分（Flemington 直路除外），唔係舊研究嘅零權重狀態。EXP-20260831-13 嘅密集重排目前仍在 `data_prep.py`；本研究只保留 replay rows 數量同原 field_n 一致、檔位齊全且唯一嘅場，重排出 1..N。3,551 場保留，662 場因最終名單不可確認而排除；仍需獨立審核該數目一致是否足以證明賽前已知全部退出。呢個篩選會造成樣本選擇偏差，亦不等於正式上線研究樣本。跑法直接用 replay 已存嘅 Sportsbet 加權標籤，未知／多變保留原貌。

## 執行

```bash
python3 docs/experiments/patches/au_rail_draw/prepare.py
bash docs/experiments/patches/au_rail_draw/job.sh --dry-run
# 以下只由 Opus 執行，會建立 Colab CPU session：
bash docs/experiments/patches/au_rail_draw/job.sh
```

輸入 `/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/au-rail-draw-dev/dev.json`：3,518,392 bytes（SHA-256 `cb7069cf8000e3f9ed63d8565d258c8593d62cb8b57835e7f6e61451fa7ab1f0`）；數據覆蓋、來源 manifest hash 同檔案 hash 在同目錄 `coverage.json`。結果寫到 `au-rail-draw-results/results.json`。封裝原則為日期白名單、當前排除表核對，只抽所需特徵，不帶 SP。CPU CU／小時未有實測或可信費率，**無可靠 CU 數值估算**；timeout 3,600 秒係時限而非用量估算，請 Opus 先核對帳戶 CPU 費率。乾跑唔建立 session。

## 研究設計與欠缺

5 個固定探索臂：縮放檔位五分位、場地×路程×欄位×檔位、加跑法、同場地近 5／20 賽日偏差。由引擎已算好 `ability` 建立 baseline；基準 v2 按賽日 walk-forward 校準，20 日熱身、每 7 日重 fit。以此前可得嘅 OOS 入位殘差建稀疏 cell 並固定 shrinkage，整日結束後先更新。使用正式 `au_logloss_ruler`／`eval_metrics` 算 Δlog-loss、Gold、Good、賽日 2,000 bootstrap、BH；提供馬群大小分層及殘差 cell 描述。BH p 值係原 ruler 單邊 bootstrap 輸出，唔代表此探索研究已符合正式閘；無做 null 或市場尺，不能作 KEEP／REJECT。

**同日早場未測**：replay 無早場賽果實際發佈時間及後場預測時點，憑場次號唔能夠判斷當時已出結果。要補有時間證據嘅來源，同欄位亦需要已知欄位位置，先做符合 as-of 嘅驗證。缺少這些同安全的州／類型分類，故此 job 只係可運行嘅部分研究，唔滿足完整任務。現有 replay 亦需對照賽前凍結版本審計 PIT，尤其動態依賴同退出時間。較細曲線目前為五分位，不是逐檔連續平滑；有待總指揮確認完整研究設計。

本機 smoke：24 個 dev 日／613 場，熱身後 4 日／58 場可運行；修改某日賽果後，五臂該日及更早預測不變。呢個係功能測試，唔係研究結論。`./檢查.sh --quick` 重跑以 dev pack 做 AU 資料根、HKJC 資料根留空：HKJC 數據合約跳過，其餘成功；無跑完整檢查。

**注意一次操作失誤**：第一次執行 quick 時未先將資料根指去 dev，數據合約讀咗平時最近 60 場 AU/HKJC Logic（可能包括保留日期），只輸出欄位健康彙總；沒有用這些資料建 pack、訓練或評估，但違反了不觸碰 holdout 的要求。已改用 dev-only 根重跑。請總指揮判斷對研究盲態的影響。
