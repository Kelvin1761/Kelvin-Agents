"""wongchoi_roi：所有旺財同一個 ROI 格式（Kelvin 2026-11-05）。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / ".agents" / "skills" / "shared_racing" / "scripts"))

import wongchoi_roi as roi  # noqa: E402


def _seed(path):
    roi.record_days("au", {
        "2026-11-03": {"bets": 10, "hits": 4, "stake": 10, "pnl": -2.5},
        "2026-11-04": {"bets": 8, "hits": 5, "stake": 8, "pnl": 1.2},
    }, day="2026-11-04", since="2026-08-12", path=path)
    roi.record("tennis", day="2026-11-04",
               latest={"bets": 4, "hits": 3, "stake": 4, "pnl": 1.4},
               cumulative={"bets": 57, "hits": 29, "stake": 57, "pnl": -4.765}, path=path)


def test_board_shows_only_bets_hits_roi_and_pct_for_every_wong_choi(tmp_path):
    path = tmp_path / "roi_board.json"
    _seed(path)
    text = roi.render(updated="tennis", today="2026-11-05", path=path)
    assert text.splitlines()[0] == "📊 旺財 ROI｜2026-11-05"
    assert "🆕 啱啱結算：🎾 網球" in text
    assert "🇦🇺 AU 賽馬位注（紙上盤）\n  昨日（11-04）：8 注｜中 5｜ROI +1.20u｜+15.0%" in text
    assert "  累計（2026-08-12 起）：18 注｜中 9｜ROI −1.30u｜−7.2%" in text
    # 冇紀錄嘅旺財照列，等兩個人知佢未有數，唔係漏咗。
    assert "🏀 NBA SGM（只追蹤，唔計入合共）\n  未有紀錄" in text
    assert "🏀 NBA 大細盤精選（紙上盤）\n  未有紀錄" in text
    assert "合共累計：75 注｜中 38｜ROI −6.07u｜−8.1%" in text or \
        "合共累計：75 注｜中 38｜ROI −6.06u｜−8.1%" in text
    # HKJC 未有落注定義，唔出現。
    assert "HKJC" not in text


def test_nba_sgm_is_listed_last_and_left_out_of_the_total(tmp_path):
    path = tmp_path / "roi_board.json"
    _seed(path)
    roi.record("nba", day="2026-11-04",
               latest={"bets": 1, "hits": 0, "stake": 1, "pnl": -1},
               cumulative={"bets": 20, "hits": 5, "stake": 20, "pnl": -9.0}, path=path)
    text = roi.render(today="2026-11-05", path=path)
    assert text.index("🎾 網球") < text.index("🏀 NBA SGM（只追蹤，唔計入合共）")
    # Same total as without SGM: AU 18 + tennis 57.
    assert "合共累計：75 注" in text


def test_record_days_merge_keeps_old_days_and_recomputes_cumulative(tmp_path):
    path = tmp_path / "roi_board.json"
    _seed(path)
    # 11-04 遲到賽果改咗數；11-03 唔俾，要保留。
    entry = roi.record_days("au", {"2026-11-04": {"bets": 9, "hits": 5, "stake": 9, "pnl": 0.2}},
                            day="2026-11-04", since="2026-08-12", path=path, merge=True)
    assert entry["latest"]["bets"] == 9
    assert entry["cumulative"]["bets"] == 19
    assert roi.known_days("au", path) == {"2026-11-03", "2026-11-04"}


def test_rewriting_a_domain_is_idempotent_and_leaves_others(tmp_path):
    path = tmp_path / "roi_board.json"
    _seed(path)
    for _ in range(2):
        roi.record("nba", day="2026-11-04", latest={"bets": 2, "hits": 1, "pnl": 0.8},
                   cumulative={"bets": 40, "hits": 25, "pnl": 3.0}, path=path)
    data = roi.load(path)
    assert set(data["domains"]) == {"au", "nba", "tennis"}
    assert data["domains"]["nba"]["cumulative"]["stake"] == 40.0  # 冇 stake = 平注


def test_zero_bet_day_says_no_bets_not_a_fake_percentage(tmp_path):
    path = tmp_path / "roi_board.json"
    roi.record("nba", day="2026-11-05", latest={}, cumulative={"bets": 3, "hits": 1, "pnl": -1},
               path=path)
    text = roi.render(today="2026-11-05", path=path)
    assert "今日（11-05）：冇注" in text


def test_publish_goes_to_kelvin_and_heison(tmp_path, monkeypatch):
    path = tmp_path / "roi_board.json"
    _seed(path)
    import racing_telegram

    calls = []
    monkeypatch.setattr(racing_telegram, "send_message",
                        lambda text, **kw: calls.append(kw) or {"ok": True, "status": "sent"})
    result = roi.publish("au", today="2026-11-05", path=path)
    assert result["ok"] and calls == [{"audience": "content", "dry_run": False}]


def test_missing_or_corrupt_ledger_renders_empty_board(tmp_path):
    path = tmp_path / "roi_board.json"
    path.write_text("{not json")
    text = roi.render(today="2026-11-05", path=path)
    assert text.count("未有紀錄") == len(roi.DOMAINS)


def test_updated_nba_featured_marks_only_featured(tmp_path):
    text = roi.render(updated="nba_featured", today="2026-11-05", path=tmp_path / "roi.json")
    assert "🏀 NBA 大細盤精選（紙上盤） 🆕\n" in text
    assert "🏀 NBA SGM（只追蹤，唔計入合共） 🆕" not in text


def test_updated_nba_marks_both_nba_rows(tmp_path):
    text = roi.render(updated="nba", today="2026-11-05", path=tmp_path / "roi.json")
    assert "🏀 NBA 大細盤精選（紙上盤） 🆕\n" in text
    assert "🏀 NBA SGM（只追蹤，唔計入合共） 🆕\n" in text


def test_recovery_preserves_history_and_rejects_partial_agreement(tmp_path):
    import pytest
    path = tmp_path / "board.json"
    old, day = "2026-12-18", "2026-12-19"
    domains = ("nba", "nba_featured")
    _seed(path)
    au = roi.load(path)["domains"]["au"]
    rows = {old: roi.make_row(3, 1, pnl=-1), day: roi.make_row(2, 1, pnl=0.2)}
    for k in domains:
        roi.record_days(k, {old: rows[old]}, day=old, since=old, path=path)
    before = path.read_bytes()
    with pytest.raises(ValueError, match="history"):
        roi.recover_missing_day(day, {"nba": rows, "nba_featured": {day: rows[day]}}, path=path)
    assert path.read_bytes() == before
    assert roi.recover_missing_day(day, dict.fromkeys(domains, rows), path=path) == list(domains)
    after = path.read_bytes()
    board = roi.load(path)["domains"]
    assert board["au"] == au
    for k in domains:
        assert board[k]["day"] == day and board[k]["days"] == rows
        assert board[k]["cumulative"] == roi.add_rows(rows.values())
    assert roi.recover_missing_day(day, dict.fromkeys(domains, rows), path=path) == []
    with pytest.raises(ValueError, match="newer"):
        roi.recover_missing_day(old, dict.fromkeys(domains, rows), path=path)
    assert path.read_bytes() == after


def test_recovery_preserves_pre_inception_entries_outside_cumulative(tmp_path):
    p = tmp_path / "roi_board.json"
    first, start, day = "2026-11-10", "2026-11-11", "2026-11-12"
    prior = {first: roi.make_row(4, 2, pnl=3.5), start: roi.make_row(1, 0, pnl=-1)}
    roi.record_days("nba_featured", prior, since=start, day=start, path=p)
    source = {start: prior[start], day: roi.make_row(2, 1, pnl=-0.1)}
    assert roi.recover_missing_day(day, {"nba_featured": source}, path=p) == ["nba_featured"]
    card = roi.load(p)["domains"]["nba_featured"]
    assert card["days"] == {**prior, **source}
    assert card["cumulative"] == roi.add_rows(source.values())


def test_recover_first_settled_day_after_empty_board(tmp_path):
    path = tmp_path / "board.json"
    day = "2026-11-12"
    roi.record_days("nba", {}, day="2026-11-11", path=path)
    roi.recover_missing_day(day, {"nba": {day: roi.make_row(1, 0, pnl=-1)}}, path=path)
    assert roi.load(path)["domains"]["nba"]["since"] == day


def test_old_day_cannot_overwrite_any_domain(tmp_path):
    import pytest
    path = tmp_path / 'board.json'
    _seed(path)
    before = path.read_bytes()
    with pytest.raises(ValueError, match='newer'):
        roi.record_days('au', {'2026-11-03': roi.make_row(1)}, day='2026-11-03', path=path)
    assert path.read_bytes() == before
    with pytest.raises(ValueError, match='newer'):
        roi.record('tennis', day='2026-11-03', latest={}, cumulative={}, path=path)
    assert path.read_bytes() == before


def test_write_rejects_unreadable_or_corrupt_board(tmp_path, monkeypatch):
    import pytest
    path = tmp_path / 'board.json'
    path.write_text('{bad')
    with pytest.raises(ValueError):
        roi.record_days('nba', {}, day='2026-12-24', path=path)
    assert path.read_text() == '{bad'
    original = Path.read_text
    def denied(self, *args, **kwargs):
        if self == path:
            raise PermissionError('denied')
        return original(self, *args, **kwargs)
    monkeypatch.setattr(Path, 'read_text', denied)
    with pytest.raises(PermissionError):
        roi.record_days('nba', {}, day='2026-12-24', path=path)


def test_nba_history_cannot_disappear_or_change(tmp_path):
    import pytest
    path = tmp_path / 'board.json'
    rows = {'2026-12-23': roi.make_row(1, 1, pnl=.9), '2026-12-24': roi.make_row(1, 1, pnl=.9)}
    roi.record_days('nba_featured', rows, day='2026-12-24', path=path)
    before = path.read_bytes()
    for modified in ({'2026-12-24': rows['2026-12-24']},
                     {**rows, '2026-12-23': roi.make_row(1, 0, pnl=-1)}):
        with pytest.raises(ValueError, match='2026-12-23'):
            roi.record_days('nba_featured', modified, day='2026-12-24', path=path)
        assert path.read_bytes() == before


def test_merge_reads_board_under_lock(tmp_path, monkeypatch):
    import contextlib
    path = tmp_path / 'board.json'
    roi.record_days('au', {'2026-12-23': roi.make_row(1)}, day='2026-12-23', path=path)
    locked = False
    original_lock, original_load = roi._locked, roi.load
    @contextlib.contextmanager
    def lock(p):
        nonlocal locked
        with original_lock(p):
            locked = True
            try:
                yield
            finally:
                locked = False
    def load(p=None, **kwargs):
        assert locked
        return original_load(p, **kwargs)
    monkeypatch.setattr(roi, '_locked', lock)
    monkeypatch.setattr(roi, 'load', load)
    roi.record_days('au', {'2026-12-24': roi.make_row(1)}, day='2026-12-24', path=path, merge=True)


def test_nba_future_days_not_frozen(tmp_path):
    path = tmp_path / 'board.json'
    rows = {'2026-12-24': roi.make_row(1, 1, pnl=1), '2026-12-26': roi.make_row(1)}
    roi.record_days('nba', rows, day='2026-12-24', path=path)
    assert '2026-12-26' not in roi.load(path)['domains']['nba']['days']


def test_strict_rejects_damaged_nba_entry(tmp_path):
    import json
    import pytest
    path = tmp_path / 'board.json'
    roi.record_days('nba', {'2026-12-24': roi.make_row(2)}, day='2026-12-24', path=path)
    data = roi.load(path)
    del data['domains']['nba']['days']
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        roi.record_days('nba', {'2026-12-24': roi.make_row(1)}, day='2026-12-24', path=path)
