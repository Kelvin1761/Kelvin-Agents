# EXP-20261216-10 HKJC L200C shadow forward（實作未完成）

- 來源：EXP-20261214-02 C 臂；歷史 dev 按原規則 REJECT，未證實改善。此項只監察，不改分數。
- 候選：凍結賽前快照 raw 加 `l200c_delta`；基線 raw 不變。有效上仗特徵欠缺者 delta 為零。
- 目標：1,000 場完成且兩臂配對的 forward 場次；逐賽日 bootstrap，Δ 為候選減基線。Δlog-loss ≥ 0 或場內 AUC 差 95% 下界 ≤ −0.0015：唔上線；任何建議仍由 Kelvin 決定。
- 資料必須使用已核實賽前快照及其對應 shadow，配對官方賽果。不得以賽後資料重建預測。
- **未完成**：forward tracker、賽日配對及評估器未接駁，未有自動判決或夠數通知。HKJC v5 入位機率需要 a、alpha、gamma 校準參數；現有 shadow 快照並無儲存這些參數，資料來源及 as-of 凍結方法須先確認，不能拿賽後參數冒充賽前機率。
- Dashboard 顯示為 shadow，並不入分。現階段未量度 forward 效果。
