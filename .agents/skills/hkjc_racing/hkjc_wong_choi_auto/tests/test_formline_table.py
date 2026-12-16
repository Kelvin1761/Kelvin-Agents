"""賽績線表唔准丟續行。

個表係「一場一對手一行」：每場第一個對手嗰行帶住 `#`／日期／賽事／我嘅名次，
亞軍／季軍嘅續行呢四欄空白。`parse_formline_table` 曾經用 `int(cols[1])` 做
「係唔係數據行」嘅測試，於是**每一條續行都被丟掉** —— 實測 37,265 條對手行
只有 14,580 條（39.1%）入到 Logic，跌 60.9%。而
`engine_core._formline_summary()` 個 docstring 寫住「EVERY notable past
opponent」，佢驅動 FL2 60 分封頂同賽績線敘述。

2026-09-06 R3 嘉應高昇：11 條對手行剩 5 條，而丟掉嗰批正正係兩隻
✅✅ 超強組（金鑽貴人、舉步生風），留低嘅係睇落最弱嘅亞軍。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT / ".agents" / "skills" / "hkjc_racing" / "hkjc_wong_choi" / "scripts"))

from create_hkjc_logic_skeleton import parse_formline_table


# 真實形狀，抄自 2026-09-06 R3 嘉應高昇 Facts.md
BLOCK = """### 馬號 1 — 嘉應高昇 | 騎師: 潘頓

🔗 **賽績線:**
  **綜合評估:** ✅✅ 極強 (強組比例: 8/9)

| # | 日期 | 賽事 | 我嘅名次 | 對手 | 後續比賽Class | 對手後續成績 | 強度評估 |
|---|------|------|----------|------|---------------|--------------|----------|
| 1 | 26/04/26 | 田 R5 | 1 (-4-1/4) | [2] 里見夢境 (亞軍) | - | 未有出賽 | - |
|  |  |  |  | [3] 精算暴雪 (季軍) | 三級賽 | 出 2 次: 0 勝 | ⚠️ 中組 |
| 2 | 06/04/26 | 田 R7 | 1 (-4-1/4) | [2] 驕陽明駒 (亞軍) | 一級賽 | 出 1 次: 0 勝 | ❌ 弱組 |
|  |  |  |  | [3] 金鑽貴人 (季軍) | 一級賽 二級賽 | 出 2 次: 1 勝 | ✅✅ 超強組 |

💡 **LLM 指示:** 引用此「完整賽績檔案」。
"""


class ContinuationRowsSurvive(unittest.TestCase):
    def test_every_opponent_row_is_kept(self):
        rows = parse_formline_table(BLOCK)
        self.assertEqual(len(rows), 4, [r['opponents'] for r in rows])

    def test_continuation_rows_inherit_the_race(self):
        rows = parse_formline_table(BLOCK)
        self.assertEqual([r['race_num'] for r in rows], ['1', '1', '2', '2'])
        self.assertEqual([r['date'] for r in rows],
                         ['26/04/26', '26/04/26', '06/04/26', '06/04/26'])
        self.assertEqual([r['race_id'] for r in rows],
                         ['田 R5', '田 R5', '田 R7', '田 R7'])
        self.assertEqual([r['my_finish'] for r in rows],
                         ['1 (-4-1/4)', '1 (-4-1/4)', '1 (-4-1/4)', '1 (-4-1/4)'])

    def test_the_strong_opponents_are_the_ones_that_used_to_be_dropped(self):
        """呢個係 bug 嘅實際後果：留低最弱嘅亞軍，丟掉 ✅✅ 超強組嘅季軍。"""
        rows = parse_formline_table(BLOCK)
        by_opp = {r['opponents']: r['strength'] for r in rows}
        self.assertIn('[3] 金鑽貴人 (季軍)', by_opp)
        self.assertEqual(by_opp['[3] 金鑽貴人 (季軍)'], '✅✅ 超強組')
        self.assertIn('[3] 精算暴雪 (季軍)', by_opp)

    def test_class_is_carried_through(self):
        """對手其後參賽嘅班次要入到 Logic —— 呢個係 2026-09-04 量度嘅基礎：
        59.7% 其後跑過分級賽嘅對手被評「弱組／中組」。班次入分試過，REJECT。"""
        rows = parse_formline_table(BLOCK)
        graded = [r for r in rows if '級賽' in r['next_class']]
        self.assertEqual(len(graded), 3)

    def test_header_and_separator_are_not_rows(self):
        rows = parse_formline_table(BLOCK)
        self.assertTrue(all(r['opponents'] not in ('對手', '') for r in rows))

    def test_no_table_returns_empty(self):
        self.assertEqual(parse_formline_table("### 馬號 1 — 測試\n冇賽績線。\n"), [])

    def test_a_leading_continuation_row_is_not_invented(self):
        """未見過任何一場之前嘅續行冇賽事可以承繼，唔可以砌一個出嚼。"""
        orphan = BLOCK.replace('| 1 | 26/04/26 | 田 R5 | 1 (-4-1/4) | [2] 里見夢境 (亞軍) | - | 未有出賽 | - |\n', '')
        rows = parse_formline_table(orphan)
        self.assertTrue(all(r['race_num'] for r in rows), rows)


if __name__ == "__main__":
    unittest.main()


def test_facts_summary_recalculates_latest_opponent(tmp_path, monkeypatch):
    sys.path.insert(0, str(ROOT / ".agents" / "skills" / "hkjc_racing" / "hkjc_wong_choi_auto" / "scripts"))
    import hkjc_auto_orchestrator as orch
    facts = tmp_path / 'facts.md'
    facts.write_text('''### 馬號 1 — 測試
🔗 **賽績線:**
  **綜合評估:** ✅ 強 (強組比例: 2/2)
  **後續賽績截點（不含）:** 2023-01-20

| # | 日期 | 賽事 | 我嘅名次 | 對手 | 後續比賽Class | 對手後續成績 | 強度評估 |
|---|------|------|----------|------|---------------|--------------|----------|
| 1 | 01/01/2023 | 田 R1 | 4 | [1] 甲 (頭馬) | 第三班 | 出 2 次: 2 勝 | ✅✅ 超強組 |
| 2 | 10/01/2023 | 田 R2 | 5 | [2] 甲 (亞軍) | 第四班 | 出 1 次: 0 勝 | ❌ 弱組 |
| | | | | [3] 乙 (季軍) | 第四班 | 出 1 次: 1 勝 | ✅ 強組 |
''', encoding='utf-8')
    monkeypatch.setattr(orch, '_facts_path_for_logic', lambda *_: facts)
    result = orch._load_formline_opponent_summaries(tmp_path / 'logic.json', {'race_class': '第四班', 'race_date': '2023-01-20'}, {'1': {}})['1']
    assert len(result['formline_table']) == 2
    assert result['formline_table'][0]['date'] == '10/01/2023'
    assert '1/2' in result['formline_strength']
    assert result['formline_cutoff_verified'] is True
    from hkjc_racing_engine.renderer import _matrix_fact_lines
    assert '已核實' in '\n'.join(_matrix_fact_lines('form_line', {'_data': result}))
    assert result['formline_higher_win_count'] == 0
    assert result['formline_same_win_count'] == 1


def test_identity_cutoff_and_legacy_facts(tmp_path, monkeypatch):
    sys.path.insert(0, str(ROOT / ".agents" / "skills" / "hkjc_racing" / "hkjc_wong_choi_auto" / "scripts"))
    import hkjc_auto_orchestrator as orch
    facts = tmp_path / 'facts.md'
    header = """### 馬號 1 — 測試
🔗 **賽績線:**
  **後續賽績截點（不含）:** 2023-01-20

| # | 日期 | 賽事 | 我嘅名次 | 對手 | 後續比賽Class | 對手後續成績 | 強度評估 |
|---|---|---|---|---|---|---|---|
"""
    rows = """| 1 | 2023/01/01 | 田 R1 | 4 | [1] 甲 [ID:A] (頭馬) | 第四班 | 出 1 次: 1 勝 | ✅ 強組 |
| 2 | 2023/01/02 | 田 R2 | 4 | [1] 甲 [ID:B] (頭馬) | 第四班 | 出 1 次: 1 勝 | ✅ 強組 |
| 3 | 2023/01/20 | 田 R3 | 4 | [1] 甲 [ID:A] (頭馬) | 第四班 | 出 1 次: 0 勝 | ❌ 弱組 |
| 4 | 2023/01/21 | 田 R4 | 4 | [1] 乙 (頭馬) | 第四班 | 出 1 次: 1 勝 | ✅ 強組 |
| 5 | 壞日期 | 田 R5 | 4 | [1] 丙 (頭馬) | 第四班 | 出 1 次: 1 勝 | ✅ 強組 |
"""
    facts.write_text(header + rows, encoding='utf-8')
    monkeypatch.setattr(orch, '_facts_path_for_logic', lambda *_: facts)
    context = {'race_date': '2023-01-20', 'race_class': '第四班'}
    result = orch._load_formline_opponent_summaries(tmp_path / 'logic', context, {'1': {}})['1']
    assert len(result['formline_table']) == 2
    assert '2/2' in result['formline_strength']
    assert result['formline_same_win_count'] == 2
    facts.write_text(header.replace('  **後續賽績截點（不含）:** 2023-01-20\n', '') + rows, encoding='utf-8')
    assert not orch._load_formline_opponent_summaries(tmp_path / 'logic', context, {'1': {}})
    legacy = orch._load_formline_opponent_summaries(tmp_path / 'logic', context, {'1': {}}, trust_legacy=True)['1']
    assert legacy['formline_cutoff_verified'] is False
    from hkjc_racing_engine.renderer import _matrix_fact_lines
    assert '未提供可核實證明' in '\n'.join(_matrix_fact_lines('form_line', {'_data': legacy}))


def test_production_ignores_legacy_trust_env(monkeypatch):
    """Sol B7 r2：正式入口就算有 env 都唔信冇截點嘅舊 Facts。"""
    import hkjc_auto_orchestrator as orch
    monkeypatch.setenv("WC_HKJC_FORMLINE_TRUST_LEGACY", "1")
    assert orch.TRUST_LEGACY_FORMLINE_FACTS is False
