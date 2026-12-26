"""wongchoi_roi：所有旺財同一個 ROI 格式（Kelvin 2026-11-05）。"""
from __future__ import annotations

import sys
import pytest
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


@pytest.mark.parametrize("content", ["{not json", "{}", '{"domains":{"au":{}}}',
                                     '{"domains":{"au":{"day":"x","latest":{},"cumulative":{}}}}'])
def test_corrupt_ledger_stops_update_and_preserves_original(tmp_path, content):
    path = tmp_path / "roi_board.json"
    path.write_text(content)
    before = path.read_bytes()
    with pytest.raises(ValueError, match="ROI ledger"):
        roi.record_days("nba", {}, day="2026-11-05", path=path)
    assert path.read_bytes() == before


def test_merge_reads_only_after_lock(tmp_path, monkeypatch):
    import contextlib
    path = tmp_path / "roi_board.json"
    _seed(path)
    locked = False
    original_lock, original_load = roi._locked, roi.load_board

    @contextlib.contextmanager
    def checked_lock(p):
        nonlocal locked
        with original_lock(p):
            locked = True
            try:
                yield
            finally:
                locked = False

    def checked_load(p=None):
        assert locked, "read before acquiring ledger lock"
        return original_load(p)

    monkeypatch.setattr(roi, "_locked", checked_lock)
    monkeypatch.setattr(roi, "load_board", checked_load)
    roi.record_days("au", {"2026-11-05": roi.make_row(1)}, day="2026-11-05", path=path, merge=True)


def test_concurrent_merges_preserve_both_updates(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    path = tmp_path / "roi_board.json"
    _seed(path)
    tennis = roi.load(path)["domains"]["tennis"]
    gate = Barrier(2)

    def update(day):
        gate.wait(timeout=5)
        roi.record_days("au", {day: roi.make_row(1, 1, pnl=0.5)},
                        day=day, path=path, merge=True)

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(update, ("2026-11-05", "2026-11-06")))
    data = roi.load(path)["domains"]
    assert set(data["au"]["days"]) == {"2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06"}
    assert data["tennis"] == tennis


def test_full_update_cannot_drop_existing_days(tmp_path):
    path = tmp_path / "roi_board.json"
    _seed(path)
    before = path.read_bytes()
    with pytest.raises(ValueError, match="history"):
        roi.record_days("au", {"2026-11-04": roi.make_row(1)}, day="2026-11-04", path=path)
    assert path.read_bytes() == before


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


def test_missing_daily_history_cannot_be_used_as_empty(tmp_path):
    path = tmp_path / 'board.json'
    _seed(path)
    import json
    data = json.loads(path.read_text())
    del data['domains']['au']['days']
    path.write_text(json.dumps(data))
    before = path.read_bytes()
    with pytest.raises(ValueError, match='history'):
        roi.known_days('au', path)
    with pytest.raises(ValueError, match='history'):
        roi.record_days('au', {'2026-11-05': roi.make_row(1)}, day='2026-11-05', path=path, merge=True)
    assert path.read_bytes() == before
    assert roi.render(path=path)  # cumulative-only entries remain readable


@pytest.mark.parametrize('field', ['since', 'updated_at'])
def test_missing_metadata_rejected(tmp_path, field):
    import json
    path = tmp_path / 'board.json'
    _seed(path)
    data = json.loads(path.read_text())
    del data['domains']['au'][field]
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match='ROI ledger'):
        roi.load(path)


@pytest.mark.parametrize(('field', 'value'), [('bets', 2.75), ('hits', 0.5), ('pnl', float('nan')), ('stake', float('inf'))])
def test_invalid_existing_numbers_stop_update(tmp_path, field, value):
    import json
    path = tmp_path / 'board.json'
    _seed(path)
    data = json.loads(path.read_text())
    data['domains']['au']['days']['2026-11-03'][field] = value
    path.write_text(json.dumps(data))
    before = path.read_bytes()
    with pytest.raises(ValueError, match='ROI ledger'):
        roi.record_days('au', {}, day='2026-11-05', path=path, merge=True)
    assert path.read_bytes() == before


def test_read_changed_during_load_rejected(tmp_path, monkeypatch):
    path = tmp_path / 'board.json'
    _seed(path)
    original = Path.read_text
    def changed(p, *args, **kwargs):
        content = original(p, *args, **kwargs)
        if p == path:
            p.write_text(content + ' ')
        return content
    monkeypatch.setattr(Path, 'read_text', changed)
    with pytest.raises(ValueError, match='changed'):
        roi.record_days('au', {}, day='2026-11-05', path=path, merge=True)


def test_older_merge_does_not_regress_latest_or_total(tmp_path):
    path = tmp_path / 'board.json'
    roi.record_days('au', {'2026-11-06': roi.make_row(2, 1, pnl=1)}, day='2026-11-06', since='2026-11-01', path=path)
    before = roi.load(path)['domains']['au']
    result = roi.record_days('au', {'2026-11-05': roi.make_row(1)}, day='2026-11-05', path=path, merge=True)
    assert result['day'] == '2026-11-05'
    assert result['latest']['bets'] == 1
    assert roi.load(path)['domains']['au']['latest'] == before['latest']
    assert result['cumulative']['bets'] == 3


def test_external_update_before_write_is_not_overwritten(tmp_path, monkeypatch):
    import json
    path = tmp_path / 'board.json'
    _seed(path)
    original = roi._write
    def external_write(p, data, *args, **kwargs):
        existing = json.loads(p.read_text())
        existing['domains']['tennis']['latest']['pnl'] = 99
        p.write_text(json.dumps(existing))
        return original(p, data, *args, **kwargs)
    monkeypatch.setattr(roi, '_write', external_write)
    with pytest.raises(ValueError, match='changed'):
        roi.record_days('au', {'2026-11-05': roi.make_row(1)}, day='2026-11-05', path=path, merge=True)
    assert json.loads(path.read_text())['domains']['tennis']['latest']['pnl'] == 99


@pytest.mark.parametrize(('field', 'value'), [('bets', 1.5), ('pnl', float('nan'))])
def test_invalid_incoming_row_rejected_without_writing(tmp_path, field, value):
    path = tmp_path / 'board.json'
    _seed(path)
    before = path.read_bytes()
    row = roi.make_row(1)
    row[field] = value
    with pytest.raises(ValueError):
        roi.record_days('au', {'2026-11-05': row}, day='2026-11-05', path=path, merge=True)
    assert path.read_bytes() == before


def test_disappearing_file_during_read_is_not_empty(tmp_path, monkeypatch):
    path = tmp_path / 'board.json'
    _seed(path)
    original = Path.read_text
    def removed(p, *args, **kwargs):
        if p == path:
            p.unlink()
        return original(p, *args, **kwargs)
    monkeypatch.setattr(Path, 'read_text', removed)
    with pytest.raises(ValueError, match='ROI ledger'):
        roi.load(path)

@pytest.mark.parametrize('removed', ['all', 'one'])
def test_inconsistent_daily_history_stops_reads_and_merges(tmp_path, removed):
    import json
    path = tmp_path / 'board.json'
    _seed(path)
    data = json.loads(path.read_text())
    days = data['domains']['au']['days']
    if removed == 'all':
        days.clear()
    else:
        del days['2026-11-03']
    path.write_text(json.dumps(data))
    before = path.read_bytes()
    with pytest.raises(ValueError, match='history'):
        roi.known_days('au', path)
    with pytest.raises(ValueError, match='history'):
        roi.record_days('au', {'2026-11-05': roi.make_row(1)}, day='2026-11-05', path=path, merge=True)
    assert path.read_bytes() == before


def test_older_merge_returns_requested_day_for_caller(tmp_path):
    path = tmp_path / 'board.json'
    roi.record_days('au', {'2026-11-06': roi.make_row()}, day='2026-11-06', path=path)
    result = roi.record_days('au', {'2026-11-05': roi.make_row(2)}, day='2026-11-05', path=path, merge=True)
    assert result['latest']['bets'] == 2
    assert roi.load(path)['domains']['au']['day'] == '2026-11-06'


def test_incomplete_daily_row_and_blank_day_preserve_board(tmp_path):
    path = tmp_path / 'board.json'
    _seed(path)
    before = path.read_bytes()
    with pytest.raises(ValueError):
        roi.record_days('au', {'2026-11-04': {}}, day='2026-11-04', path=path, merge=True)
    assert path.read_bytes() == before
    with pytest.raises(ValueError):
        roi.record('nba', day='', latest={}, cumulative={}, path=path)
    assert path.read_bytes() == before


def test_add_rows_uses_default_stake():
    assert roi.add_rows([{'bets': 2}]) == roi.make_row(2)


def test_reverse_order_without_since_keeps_both_days(tmp_path):
    path = tmp_path / 'board.json'
    roi.record_days('au', {'2026-11-06': roi.make_row(1)}, day='2026-11-06', path=path, merge=True)
    roi.record_days('au', {'2026-11-05': roi.make_row(1)}, day='2026-11-05', path=path, merge=True)
    assert roi.load(path)['domains']['au']['cumulative']['bets'] == 2


def test_explicit_since_boundary_and_reverse_zero_day_are_preserved(tmp_path):
    path = tmp_path / 'board.json'
    start = '2026-11-06'
    roi.record_days('au', {start: roi.make_row(2)}, day=start, since=start, path=path, merge=True)
    for _ in range(2):
        result = roi.record_days('au', {'2026-11-05': roi.make_row()}, day='2026-11-05',
                                 path=path, merge=True)
        assert result['latest']['bets'] == 0
    entry = roi.load(path)['domains']['au']
    assert entry['since'] == start
    assert entry['cumulative']['bets'] == 2
    assert set(entry['days']) == {'2026-11-05', start}


def test_existing_latest_contradiction_is_rejected(tmp_path):
    import json
    path = tmp_path / 'board.json'
    _seed(path)
    data = json.loads(path.read_text())
    data['domains']['au']['latest'] = roi.make_row()
    path.write_text(json.dumps(data))
    before = path.read_bytes()
    with pytest.raises(ValueError, match='history'):
        roi.known_days('au', path)
    assert path.read_bytes() == before

@pytest.mark.parametrize('content', ['{"domains":{}}', '{"domains":{"au":{}},"domains":{}}'])
def test_empty_or_duplicate_domains_rejected(tmp_path, content):
    path = tmp_path / 'board.json'
    path.write_text(content)
    with pytest.raises(ValueError):
        roi.record_days('nba', {}, day='2026-11-05', path=path)
    assert path.read_text() == content


def test_full_update_legacy_history_cannot_shrink_without_override(tmp_path):
    import json
    path = tmp_path / 'board.json'
    roi.record_days('nba', {'2026-11-05': roi.make_row(3)}, day='2026-11-05', path=path)
    board = json.loads(path.read_text())
    del board['domains']['nba']['days']
    path.write_text(json.dumps(board))
    before = path.read_bytes()
    with pytest.raises(ValueError, match='history'):
        roi.record_days('nba', {'2026-11-06': roi.make_row(1)}, day='2026-11-06', path=path)
    assert path.read_bytes() == before
    roi.record_days('nba', {'2026-11-06': roi.make_row(1)}, day='2026-11-06', path=path, allow_history_change=True)


def test_since_explicit_survives_reordered_updates(tmp_path):
    for order in [('2026-11-05', '2026-11-07'), ('2026-11-07', '2026-11-05')]:
        path = tmp_path / (order[0] + '.json')
        roi.record_days('au', {'2026-11-06': roi.make_row(2)}, day='2026-11-06', since='2026-11-06', path=path)
        for day in order:
            roi.record_days('au', {day: roi.make_row(1)}, day=day, merge=True, path=path)
        entry = roi.load(path)['domains']['au']
        assert entry['since'] == '2026-11-06'
        assert entry['cumulative']['bets'] == 3


@pytest.mark.parametrize(('day', 'row'), [('', roi.make_row(1)), ('2026-02-30', roi.make_row(1)), ('2026-11-05', {'bets': 1, 'hits': 0, 'pnl': 0, 'note': 'x'})])
def test_invalid_merge_input_never_writes(tmp_path, day, row):
    path = tmp_path / 'board.json'
    _seed(path)
    before = path.read_bytes()
    with pytest.raises(ValueError):
        roi.record_days('au', {'2026-11-05': row}, day=day, merge=True, path=path)
    assert path.read_bytes() == before


def test_full_update_older_day_does_not_regress(tmp_path):
    path = tmp_path / 'board.json'
    rows = {'2026-11-05': roi.make_row(1), '2026-11-06': roi.make_row(2)}
    roi.record_days('au', rows, day='2026-11-06', path=path)
    roi.record_days('au', rows, day='2026-11-05', path=path)
    assert roi.load(path)['domains']['au']['day'] == '2026-11-06'


def test_nba_recorded_history_cannot_change_even_on_older_replay(tmp_path):
    path = tmp_path / 'board.json'
    rows = {'2026-12-23': roi.make_row(1, 1, pnl=.9), '2026-12-24': roi.make_row(2, 1, pnl=-.1)}
    roi.record_days('nba_featured', rows, day='2026-12-24', path=path)
    before = path.read_bytes()
    for modified, day in (({**rows, '2026-12-23': roi.make_row(1, 0, pnl=-1)}, '2026-12-24'),
                          ({**rows, '2026-12-24': roi.make_row(1, 0, pnl=-1)}, '2026-12-23')):
        with pytest.raises(ValueError, match='changed nba_featured history'):
            roi.record_days('nba_featured', modified, day=day, path=path)
        assert path.read_bytes() == before
    roi.record_days('nba_featured', rows, day='2026-12-23', path=path)   # 原樣補跑照行，唔倒退
    assert roi.load(path)['domains']['nba_featured']['day'] == '2026-12-24'
    roi.record_days('nba_featured', {**rows, '2026-12-23': roi.make_row(1)}, day='2026-12-24',
                    path=path, allow_history_change=True)


def test_nba_future_days_not_frozen(tmp_path):
    path = tmp_path / 'board.json'
    rows = {'2026-12-24': roi.make_row(1, 1, pnl=1), '2026-12-26': roi.make_row(1)}
    roi.record_days('nba', rows, day='2026-12-24', path=path)
    assert set(roi.load(path)['domains']['nba']['days']) == {'2026-12-24'}
    roi.record_days('nba', {**rows, '2026-12-26': roi.make_row(2, 1, pnl=0)}, day='2026-12-26', path=path)
    assert roi.load(path)['domains']['nba']['cumulative']['bets'] == 3


def test_batch_is_all_or_nothing(tmp_path):
    path = tmp_path / 'board.json'
    old, day = '2026-12-24', '2026-12-26'
    for k in ('nba', 'nba_featured'):
        roi.record_days(k, {old: roi.make_row(1)}, day=old, path=path)
    before = path.read_bytes()
    with pytest.raises(ValueError, match='nba_featured'):
        roi.record_days_batch({'nba': ({old: roi.make_row(1), day: roi.make_row(1)}, None),
                               'nba_featured': ({day: roi.make_row(1)}, None)}, day=day, path=path)
    assert path.read_bytes() == before
    result = roi.record_days_batch({k: ({old: roi.make_row(1), day: roi.make_row(1)}, old)
                                    for k in ('nba', 'nba_featured')}, day=day, path=path)
    assert {k: v['cumulative']['bets'] for k, v in result.items()} == {'nba': 2, 'nba_featured': 2}
    assert roi.load(path)['domains']['nba_featured']['day'] == day


def test_recovery_rejects_incomplete_row(tmp_path):
    path = tmp_path / 'board.json'
    roi.record_days('nba', {'2026-11-05': roi.make_row(1)}, day='2026-11-05', path=path)
    before = path.read_bytes()
    with pytest.raises(ValueError):
        roi.recover_missing_day('2026-11-06', {'nba': {'2026-11-05': roi.make_row(1), '2026-11-06': {'bets': 3}}}, path=path)
    assert path.read_bytes() == before
