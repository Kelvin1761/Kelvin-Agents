import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from hkjc_racing_engine import gear  # noqa: E402


def test_no_gear_marker_is_not_a_removal():
    assert gear.removed(["--", "-", " -- ", "", None]) == []
    assert gear.removed(["B-", "tt-", "CP1", "--"]) == ["B-", "tt-"]
    assert gear.removed(None) == []


def test_first_time_gear_unchanged():
    assert gear.first(["B1", "TT2", "--", "V"]) == ["B1"]


def test_empty_gear_does_not_consume_sire_line(tmp_path):
    from hkjc_racing_engine.tags import load_gear
    card = tmp_path / '測試 Race 1 排位表.md'
    card.write_text('馬號: 1\n配備: \n父系: 父親\n\n馬號: 2\n配備: B/TT\n父系: 另一匹\n', encoding='utf-8')
    assert load_gear(tmp_path, 1) == {'1': [], '2': ['B', 'TT']}
    assert load_gear(tmp_path, 1) == load_gear(tmp_path, 1)
