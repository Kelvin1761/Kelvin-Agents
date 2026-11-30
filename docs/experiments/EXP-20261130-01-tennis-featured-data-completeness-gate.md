# EXP-20261130-01 — 網球精選數據完整度門檻（live）＋舊規則 shadow

- 日期：2026-11-30｜Domain：Tennis｜決定：Kelvin（「數據完整度唔夠就一定唔可以上」）
- 改動：`select/featured.py` `candidates()` 由賽日 2026-12-01 起要求兩位球員嘅發球 profile 都「可用」
  （引擎自己嘅定義：`model/serve.py` `MIN_SAMPLES`＝5 場、有 `hold_rate`），讀賽前定價證據 `profiles.serve_return`。
  唔另立門檻；唔用賽事級別（WTA 125／ITF 冇免費逐場發球數據，自然被排除）。
- Shadow：`featured_shadow` 新 arm `no_data_gate`＝舊規則（冇門檻），紙上記錄「冇門檻會揀咩」。現有 cap3／no_game_hcp／
  max_disagree20 嘅候選池維持舊規則（佢哋預先登記係「舊規則＋自己篩選」），唔隨 live 改變。
- 理由（原則，唔係結果驅動）：定價輸入唔齊，模型 edge 冇根據。描述性背景（只記錄，唔用嚟判）：11-06 起已結算精選，
  兩人 profile 齊 184 注 −34.0u（−18.5%）；唔齊 17 注 −8.7u（−51.4%）；冇 profile 12 注 −2.9u（−24.4%）。
- 對 EXP-20261105-10（精選 600 注前向測試）嘅影響：12-01 起 live 規則多咗門檻。判決時要分開報「切換前 live＋切換後
  `no_data_gate`」（舊規則連續序列）同「切換後 live」（新規則）。
- 判法（`no_data_gate` vs live 同日）：同其他 shadow arm 一樣 600 注；比較冇門檻多揀嗰批（只喺 no_data_gate 出現嘅注）嘅 ROI，
  按日 bootstrap；CI 上限 < 0 = 門檻有用，CI 下限 > 0 = 門檻令我哋錯過賺錢注（交 Kelvin 決定）。
- 已凍結嘅精選（包括 12-01 21:00 已揀）唔會追溯剔走。
- 測試：`tennis-wong-choi/tests/test_featured_data_gate.py`。覆核：Codex 停派期間由 Opus 覆核，Sol 喺 Codex 重置後補審。
