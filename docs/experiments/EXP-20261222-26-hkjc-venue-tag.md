# EXP-20261222-26：HKJC 轉場提示（純顯示）

## 預先規定
只恢復既有引擎定義嘅場地提示，同泥草提示合併；沿用既有初跑路程判斷，唔改分數、權重、排名或 golden。主指標係固定測試案例嘅顯示正確性及 golden 不變，唔係模型表現；不做歷史效果估計、選參或 holdout。功效預估不適用：呢項係確定性功能修正，冇計劃做統計推斷；樣本數及賽日 cluster bootstrap 95% CI 對固定單元測試亦不適用。若日後聲稱預測效果，先按合約登記、做功效預估及使用合約切分。

舊研究：EXP-20261117-06 定義轉場及初次場地；EXP-20261222-02 補泥草提示；EXP-20261007-03 記錄完整同程往績。唔重做模型研究。

## 發現及改動
`surface_move.ENABLED=False` 令舊轉場標籤直接返回空；初跑路程 `first_distance` 仍然存在，沿用完整歷史保護。新增純顯示提示，谷草／田草轉換及初次田草／泥地沿用 `surface_move.flags`；初次跑馬地沿用原標籤嘅場地歷史判斷，初次提示要求香港歷史完整。泥草提示若同時存在就合併成一個 chip，tooltip 註明未入分。依賴引擎已建立嘅 `hk_history`；舊資料冇呢個欄位就唔猜。

## 驗證
跑過 `./檢查.sh --quick` 同相關 pytest／node 測試。`--quick` 成功，HKJC 及 AU golden 各 120 匹一致；AU 數據合約有既存 stale-baseline 警告，相關比較不可信。HKJC／dashboard 指定 pytest 共 63 項成功；dashboard static template Node 測試 251 項成功。以上係功能測試案例數，並非抽樣推斷，賽日 bootstrap CI 不適用。

另曾直接跑 `Horse_Racing_Dashboard/test_render.js`，因 package 設定 ESM 而該檔使用 `require` 失敗；未修改該獨立舊測試。未跑完整檢查、release 整合測試、歷史模型效果或 holdout；未實機檢查 dashboard。資料、評分、排名同 golden 檔冇改。
