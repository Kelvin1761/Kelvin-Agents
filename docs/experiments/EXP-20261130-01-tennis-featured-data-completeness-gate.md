# EXP-20261130-01 — 網球精選數據完整度門檻（live）＋舊規則 shadow

- 日期：2026-11-30｜Domain：Tennis｜決定：Kelvin（「數據完整度唔夠就一定唔可以上」）
- 改動：`select/featured.py` `candidates()` 由賽日 2026-12-01 起要求兩位球員嘅發球 profile 都「可用」
  （引擎自己嘅定義：`model/serve.py` `MIN_SAMPLES`＝5 場、有 `hold_rate`），讀賽前定價證據 `profiles.serve_return`。
  唔另立門檻；唔用賽事級別（WTA 125／ITF 冇免費逐場發球數據，自然被排除）。
- 統一規則（Sol 覆核後）：**所有 family** 都要求兩位球員嘅 serve profile 可用。定價端 `pricing/props.py` `_Match` 建立時
  就為每場必寫雙方 profile 入證據（唔再靠 `holds()` 觸發），所以一個玩法有冇資格唔受同場其他盤口影響。
  畸形 `profiles`／`serve` → 該候選被拒，唔拋錯。（注意：令舊證據同重播多咗 profile 欄位。）
- Shadow：`featured_shadow` 新 arm `no_data_gate`＝舊規則（冇門檻），紙上記錄「冇門檻會揀咩」，**同 `DATA_GATE_SINCE`
  一齊由 2026-12-01 起**（之前冇紀錄）。現有 cap3／no_game_hcp／max_disagree20 嘅候選池維持舊規則（預先登記係
  「舊規則＋自己篩選」），唔隨 live 改變；佢哋對同期 live 嘅差距包含門檻差異，要睇自己篩選嘅效果就對同期 `no_data_gate`。
- 理由（原則，唔係結果驅動）：定價輸入唔齊，模型 edge 冇根據。描述性背景（只記錄，唔用嚟判）：11-06 起已結算精選，
  兩人 profile 齊 184 注 −34.0u（−18.5%）；唔齊 17 注 −8.7u（−51.4%）；冇 profile 12 注 −2.9u（−24.4%）。
- 對 EXP-20261105-10（精選 600 注前向測試）嘅影響：該試驗延續**舊規則序列** = 切換前（賽日 < 12-01）live 精選 ＋ 12-01 起
  `no_data_gate` 紙上注（`featured_shadow.old_rule_series`）；里程碑（250／600）、總板、card 進度都用呢個序列，
  已凍結嘅判決唔變。門檻後 live 精選另列為獨立序列（總板 `featured_gated`、card 加一行）。
- 判法（EXP-20261130-01，`featured.gate_comparison`）：**同日整個 arm 盈虧比較**，唔係只比較獨有注。分母 = 門檻後 live
  已結算注數，夠 600 先判。日差 = 當日 live 盈虧（單位）− 當日 `no_data_gate` 盈虧；只計兩邊當日全部已結算嘅日子；
  平均日差按日 cluster bootstrap（4000 次、seed 同精選一致、至少 10 日）。95% CI 上限 < 0 ＝ `GATE_HURTS`（門檻蝕底）；
  下限 > 0 ＝ `GATE_HELPS`；否則 `UNDECIDED`。夠 600 第一次推 Telegram（`gate_forward_milestone`），唔自動改規則，由 Kelvin 決定。
- 已凍結嘅精選（包括 12-01 21:00 已揀）唔會追溯剔走。
- 測試：`tennis-wong-choi/tests/test_featured_data_gate.py`。覆核：Codex 停派期間由 Opus 覆核；Sol 補審後按佢嘅發現改（本版）。
