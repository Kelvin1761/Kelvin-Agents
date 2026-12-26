"""舊快照同新一輪合併：逐場判斷同正式核銷都要贏過「保留已發佈」規則。"""
import copy
import json
import sys
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[1] / "backend")]
from generate_static import _merge_sports_feed
from services.multisport_exporter import export_nba_snapshot, nba_no_firewall
from services.nba_tracking import build_tracking
from test_multisport_exporter import write_nba_report

DAY = "2026-10-26"
A, B = "CHI_WAS", "BOS_DET"


def _game(folder, tag, combos=True):
    folder.mkdir(exist_ok=True)
    (folder / f"Sportsbet_Odds_{tag}.json").write_text(json.dumps({
        "target_analysis_date": DAY, "game_tag": tag, "source": "sportsbet.com.au",
        "player_props": {"PTS": {"Zach LaVine": {"line": "24+", "odds": 1.72}}}}))
    report = write_nba_report(folder, tag, price=3.2)
    if not combos:
        path = Path(str(report) + ".market_legs.json")
        path.write_text(json.dumps({**json.loads(path.read_text()), "combos": []}))
    return report


def _export(root, firewall=nba_no_firewall):
    return export_nba_snapshot(root, target_date=DAY, firewall=firewall)


def _merge(old, new, today=DAY):
    return _merge_sports_feed({"sports": {"nba": copy.deepcopy(old)}}, {"sports": {"nba": new}}, today=today)["sports"]["nba"]


@pytest.fixture
def day(tmp_path):
    """兩場都有舊 BET；之後兩場重做，都冇合格組合。"""
    folder = tmp_path / f"{DAY} NBA Analysis"
    for tag in (A, B):
        _game(folder, tag)
    old = _export(tmp_path)
    assert old["validation_status"] == "valid" and len(old["recommendations"]) == 2
    for tag in (A, B):
        _game(folder, tag, combos=False)
    return tmp_path, folder, old


def _tags(feed):
    return [row["id"].split(":")[2] for row in feed["recommendations"]]


def test_one_mismatched_report_does_not_revive_the_old_bets(day):
    root, folder, old = day
    assert _tags(_merge(old, _export(root))) == []
    (folder / f"Game_{A}_Full_Analysis.md").write_text("換咗報告，同 sidecar 對唔上")
    new = _export(root)
    assert new["game_status"] == {A: "rejected", B: "no_combo"}
    merged = _merge(old, new)
    assert _tags(merged) == [] and merged["validation_status"] == "blocked"
    assert {g["game_tag"] for g in merged["latest_analysis"]["games"]} == {A, B}


def test_only_the_game_without_a_source_keeps_its_published_bet(day):
    root, folder, old = day
    _game(folder, A)
    (folder / f"Sportsbet_Odds_{A}.json").unlink()
    new = _export(root)
    assert new["game_status"] == {A: "source_missing", B: "no_combo"}
    merged = _merge(old, new)
    assert _tags(merged) == [A] and merged["validation_status"] == "partial"
    assert any(w.startswith("preserved_from_live_snapshot") for w in merged["warnings"])
    # 賽日過咗就唔可以再保留。
    assert _tags(_merge(old, new, today="2026-10-27")) == []


def test_a_new_bet_and_a_missing_source_are_both_shown(day):
    root, folder, old = day
    _game(folder, B)
    _game(folder, A)
    (folder / f"Sportsbet_Odds_{A}.json").unlink()
    assert sorted(_tags(_merge(old, _export(root)))) == [B, A]


def test_zero_combos_remain_authoritative_without_firewall(day):
    root, _, old = day
    new = _export(root, firewall=lambda *a: (None, ["validator_not_found"]))
    assert set(new["game_status"].values()) == {"no_combo"}
    assert _tags(_merge(old, new)) == []


def _tracking(root, tag):
    (root / f"{DAY} NBA Analysis").mkdir(exist_ok=True)
    (root / "ledger").mkdir(exist_ok=True)
    (root / "ledger" / f"{DAY}.jsonl").write_text(json.dumps({"row_type": "no_prediction", "target_date": DAY, "game_tag": tag}) + "\n")
    return build_tracking([root], root, lambda *a, **kw: (True, []))


@pytest.mark.parametrize("scope, kept", [(None, []), (A, [B])])
def test_written_off_predictions_do_not_come_back(tmp_path, scope, kept):
    def rows(kind):
        return [{"id": f"nba:{d}:{t}:{kind}", "day": d, "game_tag": t} for d, t in (("2026-10-25", A), (DAY, A), (DAY, B))]

    old = {"tracking": {"status": "valid", "records": rows("combo:1"), "featured_records": rows("featured")}}
    merged = _merge(old, {"tracking": _tracking(tmp_path, scope)})["tracking"]
    assert merged["status"] == "valid"
    for field in ("records", "featured_records"):
        assert [r["game_tag"] for r in merged[field] if r["day"] == DAY] == kept, field
        assert [r["game_tag"] for r in merged[field] if r["day"] != DAY] == [A], "其他日子嘅歷史唔受影響"


@pytest.mark.parametrize('change', ['empty', 'wrong_date', 'wrong_source', 'broken_json'])
def test_invalid_existing_source_never_revives_bet(day, change):
    root, folder, old = day
    path = folder / f'Sportsbet_Odds_{A}.json'
    payload = json.loads(path.read_text())
    if change == 'empty': payload['player_props'] = {}
    if change == 'wrong_date': payload['target_analysis_date'] = '2026-10-27'
    if change == 'wrong_source': payload['source'] = 'other'
    path.write_text('{broken' if change == 'broken_json' else json.dumps(payload))
    new = _export(root)
    assert new['game_status'][A] == 'rejected'
    assert _tags(_merge(old, new)) == []


def test_validator_error_is_not_missing_validator(day):
    root, _, old = day
    new = _export(root, firewall=lambda report, odds: (None, ['validator_error:ValueError']) if A in report.name else (True, []))
    assert new['game_status'][A] == 'rejected'
    assert _tags(_merge(old, new)) == []


def test_writeoff_survives_repeated_merge_with_contradictory_fresh_records():
    def row(tag, kind):
        return {'id': f'nba:{DAY}:{tag}:{kind}', 'day': DAY, 'game_tag': tag}
    rows = [row(A, 'combo:1'), row(B, 'combo:1')]
    featured = [row(A, 'featured'), row(B, 'featured')]
    old = {'tracking': {'status': 'valid', 'records': rows, 'featured_records': featured}}
    first = _merge(old, {'tracking': {'status': 'valid', 'records': [], 'featured_records': [], 'no_prediction': [[DAY, A]]}})
    second = _merge(first, {'tracking': {'status': 'valid', 'records': rows, 'featured_records': featured}})['tracking']
    assert second['no_prediction'] == [[DAY, A]]
    assert [r['game_tag'] for r in second['records']] == [B]
    assert [r['game_tag'] for r in second['featured_records']] == [B]


def test_ledger_writeoff_read_without_analysis_folder(tmp_path):
    (tmp_path / '2026-10-27 NBA Analysis').mkdir()
    (tmp_path / 'ledger').mkdir()
    (tmp_path / 'ledger' / f'{DAY}.jsonl').write_text(json.dumps({'row_type': 'no_prediction', 'target_date': DAY, 'game_tag': None}) + '\n')
    tracking = build_tracking([tmp_path], tmp_path, lambda *a, **kw: (True, []))
    assert [DAY, None] in tracking['no_prediction']
    old = {'tracking': {'status': 'valid', 'records': [{'id': 'a', 'day': DAY, 'game_tag': A}], 'featured_records': [{'id': 'b', 'day': DAY, 'game_tag': A}]}}
    result = _merge(old, {'tracking': tracking})['tracking']
    assert result['records'] == [] and result['featured_records'] == []


def test_rejected_game_does_not_restore_old_analysis():
    old = {'validation_status': 'valid', 'analysis_run_id': f'nba:{DAY}', 'recommendations': [], 'latest_analysis': {'event_date': DAY, 'games': [{'game_tag': A, 'status': 'analysed', 'analysis_time': '10:00', 'formal_sgm_count': 1}]}}
    new = {'validation_status': 'blocked', 'analysis_run_id': f'nba:{DAY}', 'recommendations': [], 'game_status': {A: 'rejected'}, 'latest_analysis': {'event_date': DAY, 'games': [{'game_tag': A, 'status': 'data_insufficient', 'formal_sgm_count': 0}]}}
    result = _merge(old, new)['latest_analysis']['games'][0]
    assert result['status'] == 'data_insufficient' and result['formal_sgm_count'] == 0


def test_rejected_game_does_not_restore_old_analysis_when_new_list_empty():
    old = {'validation_status': 'valid', 'analysis_run_id': f'nba:{DAY}', 'recommendations': [], 'latest_analysis': {'event_date': DAY, 'games': [{'game_tag': A, 'status': 'analysed'}]}}
    new = {'validation_status': 'blocked', 'analysis_run_id': f'nba:{DAY}', 'recommendations': [], 'game_status': {A: 'rejected'}, 'latest_analysis': {'event_date': DAY, 'games': []}}
    assert _merge(old, new)['latest_analysis']['games'] == []


def test_writeoff_filters_ladbrokes_even_if_fresh_rows_contradict():
    row = {'id': f'nba:{DAY}:{A}:ladbrokes_sgm', 'day': DAY, 'game_tag': A}
    old = {'tracking': {'status': 'valid', 'records': [], 'featured_records': [], 'no_prediction': [[DAY, A]], 'ladbrokes_records': [row]}}
    fresh = {'tracking': {'status': 'valid', 'records': [], 'featured_records': [], 'ladbrokes_records': [row]}}
    assert _merge(old, fresh)['tracking']['ladbrokes_records'] == []


def test_missing_odds_does_not_hide_broken_report(day):
    root, folder, old = day
    (folder / f'Sportsbet_Odds_{A}.json').unlink()
    (folder / f'Game_{A}_Full_Analysis.md').write_text('mismatched')
    new = _export(root)
    assert new['game_status'][A] == 'rejected'
    assert _tags(_merge(old, new)) == []


def test_wrong_odds_identity_is_rejected(day):
    root, folder, old = day
    path = folder / f'Sportsbet_Odds_{A}.json'
    payload = json.loads(path.read_text())
    payload['game_tag'] = 'OTHER_GAME'
    path.write_text(json.dumps(payload))
    assert _export(root)['game_status'][A] == 'rejected'


def test_missing_report_is_unjudged_per_game(day):
    root, folder, old = day
    (folder / f'Game_{A}_Full_Analysis.md').unlink()
    (folder / f'Game_{B}_Full_Analysis.md').write_text('mismatched')
    new = _export(root)
    assert new['game_status'][A] == 'source_missing'
    assert _tags(_merge(old, new)) == [A]


def test_ledger_only_day_is_not_scanned(tmp_path):
    (tmp_path / '2026-12-26 NBA Analysis').mkdir()
    (tmp_path / 'ledger').mkdir()
    (tmp_path / 'ledger' / '2026-12-25.jsonl').write_text(json.dumps({'row_type': 'no_prediction', 'target_date': '2026-12-25', 'game_tag': A}) + '\n')
    tracking = build_tracking([tmp_path], tmp_path, lambda *a, **kw: (True, []))
    assert '2026-12-25' not in tracking['ladbrokes_scanned_days']


def test_written_off_only_fresh_rows_do_not_replace_other_games():
    def rows(kind):
        return [{'id': f'nba:{DAY}:{tag}:{kind}', 'day': DAY, 'game_tag': tag} for tag in (A, B)]
    fields = ('records', 'featured_records', 'ladbrokes_records', 'ladbrokes_activity')
    old = {'tracking': {'status': 'valid', **{k: rows(k) for k in fields}}}
    first = _merge(old, {'tracking': {'status': 'valid', 'no_prediction': [[DAY, A]]}})
    fresh = {'status': 'valid', **{k: rows(k)[:1] for k in fields}}
    result = _merge(first, {'tracking': fresh})['tracking']
    for field in fields:
        assert [r['game_tag'] for r in result[field]] == [B], field


def test_only_ledger_preserves_other_tracking_as_stale(tmp_path):
    (tmp_path / 'ledger').mkdir()
    (tmp_path / 'ledger' / f'{DAY}.jsonl').write_text(json.dumps({'row_type': 'no_prediction', 'target_date': DAY, 'game_tag': A}) + '\n')
    tracking = build_tracking([tmp_path], tmp_path, lambda *a, **kw: (True, []))
    old = {'tracking': {'status': 'valid', 'records': [{'id': 'a', 'day': DAY, 'game_tag': A}], 'sgm_buffer_records': [{'id': 'b', 'day': '2026-10-25'}]}}
    result = _merge(old, {'tracking': tracking})['tracking']
    assert result['status'] == 'stale' and result['records'] == []
    assert result['sgm_buffer_records'] == old['tracking']['sgm_buffer_records']


def test_malformed_props_does_not_crash_latest_analysis(day):
    root, folder, _ = day
    path = folder / f'Sportsbet_Odds_{A}.json'
    payload = json.loads(path.read_text())
    payload['player_props'] = ['bad']
    path.write_text(json.dumps(payload))
    assert _export(root)['game_status'][A] == 'rejected'


def test_sidecar_change_during_firewall_is_rejected(day):
    root, folder, old = day
    _game(folder, A)
    def firewall(report, odds):
        if A in report.name:
            path = Path(str(report) + '.market_legs.json')
            path.write_text(json.dumps({**json.loads(path.read_text()), 'combos': []}))
        return True, []
    result = _export(root, firewall)
    assert result['game_status'][A] == 'rejected'
    assert _tags(_merge(old, result)) == []


def test_zero_combos_without_odds_is_a_verdict(day):
    root, folder, old = day
    (folder / f'Sportsbet_Odds_{A}.json').unlink()
    new = _export(root)
    assert new['game_status'][A] == 'no_combo'
    assert _tags(_merge(old, new)) == []


def test_stale_tracking_applies_ledger_and_keeps_it_on_retry():
    row = {'id': 'a', 'day': DAY, 'game_tag': A}
    old = {'tracking': {'status': 'stale', 'records': [row], 'featured_records': [row], 'ladbrokes_records': [row], 'ladbrokes_activity': [row]}}
    first = _merge(old, {'tracking': {'status': 'unavailable', 'no_prediction': [[DAY, None]]}})
    for field in ('records', 'featured_records', 'ladbrokes_records', 'ladbrokes_activity'):
        assert first['tracking'][field] == []
    second = _merge(first, {'tracking': {'status': 'valid', 'records': [row], 'featured_records': [row]}})
    assert second['tracking']['records'] == []
    assert second['tracking']['no_prediction'] == [[DAY, None]]


def test_written_off_pick_is_excluded_from_selection():
    day = '2026-12-23'
    chosen = {'day': day, 'game_tag': A, 'source': 'ou', 'ticket_id': 'a', 'price': 3, 'ev_return': .4, 'state': 'pending'}
    alternative = {'day': day, 'game_tag': B, 'source': 'ou', 'ticket_id': 'b', 'price': 3, 'ev_return': .3, 'state': 'pending'}
    old = {'tracking': {'status': 'valid', 'bet_return_picks': [chosen], 'ou_sgm_over_records': [chosen, alternative]}}
    new = {'tracking': {'status': 'valid', 'no_prediction': [[day, A]], 'bet_return_picks': [], 'ou_sgm_over_records': [chosen, alternative]}}
    picks = _merge(old, new)['tracking']['bet_return_picks']
    assert len(picks) == 1 and picks[0]['game_tag'] == B


def test_wrong_odds_identity_is_not_analysed(day):
    root, folder, _ = day
    path = folder / f'Sportsbet_Odds_{A}.json'
    payload = json.loads(path.read_text())
    payload['game_tag'] = 'OTHER_GAME'
    path.write_text(json.dumps(payload))
    game = next(g for g in _export(root)['latest_analysis']['games'] if g['game_tag'] == A)
    assert game['status'] != 'analysed'


def test_changed_odds_during_validation_is_rejected(day):
    root, folder, old = day
    _game(folder, A)
    def firewall(report, odds):
        if A in report.name and odds:
            payload = json.loads(odds.read_text())
            payload['game_tag'] = 'OTHER_GAME'
            odds.write_text(json.dumps(payload))
        return True, []
    assert _export(root, firewall)['game_status'][A] == 'rejected'


def test_null_combos_does_not_crash_analysis(day):
    root, folder, _ = day
    path = folder / f'Game_{A}_Full_Analysis.md.market_legs.json'
    payload = json.loads(path.read_text())
    payload['combos'] = None
    path.write_text(json.dumps(payload))
    game = next(g for g in _export(root)['latest_analysis']['games'] if g['game_tag'] == A)
    assert game['formal_sgm_count'] == 0


@pytest.mark.parametrize('scope', [None, A])
@pytest.mark.parametrize('status', ['valid', 'unavailable'])
def test_written_off_milestone_never_reenters_pool(scope, status):
    day = '2026-12-23'
    leg = {'player': 'A', 'market': 'pts', 'line': 15., 'p_final': .78}
    milestone = {'rule': 'bet_return_sgm_v1', 'platform': 'Sportsbet', 'leg_count': 3,
                 'game_tag': A, 'odds': 2.5, 'p_win': .5, 'p_one_miss': .36,
                 'ev_bonus': .5, 'legs': [leg] * 3}
    days = [{'target_date': day, 'picks': [milestone]}]
    old = {'tracking': {'status': 'valid', 'bet_return_days': days, 'bet_return_picks': [], 'ou_sgm_over_records': []}}
    fresh = {'tracking': {'status': status, 'no_prediction': [[day, scope]], 'bet_return_days': days,
                          'bet_return_picks': [], 'ou_sgm_over_records': []}}
    assert _merge(old, fresh)['tracking']['bet_return_picks'] == []


def test_real_firewall_accepts_zero_combos_without_odds(day):
    from services.multisport_exporter import nba_publication_firewall
    root, folder, _ = day
    (folder / f'Sportsbet_Odds_{A}.json').unlink()
    result = _export(root, nba_publication_firewall)
    assert result['game_status'][A] == 'no_combo'
    assert result['validation_status'] == 'blocked'


def test_higher_ev_candidate_wins_over_settled_old_pick():
    day = '2026-12-23'
    old_pick = {'day': day, 'game_tag': A, 'source': 'ou', 'ticket_id': 'a', 'price': 3, 'ev_return': .4, 'state': 'pending'}
    settled = {**old_pick, 'state': 'won', 'profit': 2, 'leg_outcomes': [{'outcome': 'won'}]}
    alternative = {**old_pick, 'ticket_id': 'b', 'game_tag': B, 'ev_return': .9}
    old = {'tracking': {'status': 'valid', 'bet_return_picks': [old_pick]}}
    fresh = {'tracking': {'status': 'valid', 'bet_return_picks': [], 'ou_sgm_over_records': [settled, alternative], 'bet_return_days': []}}
    pick = _merge(old, fresh)['tracking']['bet_return_picks'][0]
    assert (pick['ticket_id'], pick['state'], pick['profit']) == ('b', 'pending', None)


def test_build_tracking_filters_written_off_candidates_without_snapshot(tmp_path, monkeypatch):
    from services import nba_tracking as t
    day = '2026-12-23'
    (tmp_path / f'{day} NBA Analysis').mkdir()
    (tmp_path / 'ledger').mkdir()
    (tmp_path / 'ledger' / f'{day}.jsonl').write_text(json.dumps({'row_type': 'no_prediction', 'target_date': day, 'game_tag': None}) + '\n')
    candidate = {'day': day, 'game_tag': A, 'ticket_id': 'a', 'price': 3, 'ev_return': .4, 'state': 'pending'}
    monkeypatch.setattr(t, '_ou_sgm_records', lambda *args: [candidate])
    monkeypatch.setattr(t, '_with_ou_leg_why', lambda rows, reports: rows)
    monkeypatch.setattr(t, '_with_ladbrokes_price', lambda rows, roots: rows)
    result = t.build_tracking([tmp_path], tmp_path, lambda *a, **kw: (True, []))
    assert result['bet_return_picks'] == []
    assert result['ou_sgm_over_records'] == []


def test_null_review_candidates_does_not_abort(day):
    root, folder, _ = day
    path = folder / f'Game_{A}_Full_Analysis.md.market_legs.json'
    payload = json.loads(path.read_text())
    payload['review_candidates'] = None
    path.write_text(json.dumps(payload))
    assert _export(root)['latest_analysis']['games']


def test_writeoff_recalculates_featured_clv():
    from services.nba_tracking import featured_clv_summary as summary
    row = {'id': 'x', 'day': DAY, 'game_tag': A, 'clv': {'status': 'same_line', 'pp': 2}}
    old = {'tracking': {'status': 'valid', 'featured_records': [row], 'featured_clv': summary([row])}}
    fresh = {'tracking': {'status': 'valid', 'no_prediction': [[DAY, None]], 'featured_records': []}}
    result = _merge(old, fresh)['tracking']
    assert result['featured_clv'] == summary([])


def test_preserved_milestone_settlement_and_rerun():
    from services.nba_tracking import _milestone_ticket
    day = '2026-12-23'
    leg = {'player': 'A', 'market': 'pts', 'line': 15., 'p_final': .78}
    raw = {'rule': 'bet_return_sgm_v1', 'platform': 'Sportsbet', 'leg_count': 3, 'game_tag': A,
           'odds': 3, 'p_win': .5, 'p_one_miss': .3, 'ev_bonus': .4, 'legs': [leg] * 3}
    old_pick = _milestone_ticket(day, raw)
    settled = {**raw, 'state': 'won', 'legs': [{**leg, 'state': 'won', 'actual': 20}] * 3}
    fresh = {'tracking': {'status': 'valid', 'bet_return_picks': [], 'ou_sgm_over_records': [],
                          'bet_return_days': [{'target_date': day, 'picks': [settled]}]}}
    result = _merge({'tracking': {'status': 'valid', 'bet_return_picks': [old_pick]}}, fresh)
    pick = result['tracking']['bet_return_picks'][0]
    assert (pick['state'], pick['profit'], pick['leg_outcomes'][0]['actual']) == ('won', 2, 20)
    assert _merge(result, fresh)['tracking']['bet_return_picks'][0] == pick


def test_preserved_milestone_reverts_to_pending_with_current_ledger():
    from services.nba_tracking import _milestone_ticket
    day = '2026-12-23'
    leg = {'player': 'A', 'market': 'pts', 'line': 15., 'p_final': .78}
    raw = {'rule': 'bet_return_sgm_v1', 'platform': 'Sportsbet', 'leg_count': 3, 'game_tag': A,
           'odds': 3, 'p_win': .5, 'p_one_miss': .3, 'ev_bonus': .4, 'legs': [leg] * 3}
    old_pick = {**_milestone_ticket(day, raw), 'state': 'won', 'profit': 2,
                'leg_outcomes': [{'outcome': 'won'}] * 3, 'settled_at': '2026-12-24'}
    fresh = {'tracking': {'status': 'valid', 'bet_return_picks': [], 'ou_sgm_over_records': [],
                          'bet_return_days': [{'target_date': day, 'picks': [raw]}]}}
    result = _merge({'tracking': {'status': 'valid', 'bet_return_picks': [old_pick]}}, fresh)
    pick = result['tracking']['bet_return_picks'][0]
    assert pick['state'] == 'pending' and pick['profit'] is None
    assert pick['leg_outcomes'] == [{'outcome': None, 'actual': None}] * 3
    assert not pick.get('settled_at')
    assert _merge(result, fresh)['tracking']['bet_return_picks'][0] == pick


def test_zero_combos_without_odds_or_validator(day):
    root, folder, old = day
    (folder / f'Sportsbet_Odds_{A}.json').unlink()
    result = _export(root, firewall=lambda *a: (None, ['validator_not_found']))
    assert result['game_status'][A] == 'no_combo'
    assert _tags(_merge(old, result)) == []


@pytest.mark.parametrize('scope, expected', [(None, []), (A, []), (B, [A])])
def test_fresh_tracking_filters_milestone_candidates(tmp_path, monkeypatch, scope, expected):
    from services import nba_tracking as t
    day = '2026-12-23'
    (tmp_path / f'{day} NBA Analysis').mkdir()
    (tmp_path / 'ledger').mkdir()
    (tmp_path / 'ledger' / f'{day}.jsonl').write_text(json.dumps({'row_type': 'no_prediction', 'target_date': day, 'game_tag': scope}) + '\n')
    leg = {'player': 'A', 'market': 'pts', 'line': 15., 'p_final': .78}
    candidate = {'rule': 'bet_return_sgm_v1', 'platform': 'Sportsbet', 'leg_count': 3, 'game_tag': A,
                 'odds': 3, 'p_win': .5, 'p_one_miss': .3, 'ev_bonus': .4, 'legs': [leg] * 3}
    monkeypatch.setattr(t, '_bet_return_days', lambda *a: [{'target_date': day, 'picks': [candidate]}])
    result = t.build_tracking([tmp_path], tmp_path, lambda *a, **kw: (True, []))
    assert [p['game_tag'] for p in result['bet_return_picks']] == expected


def test_changed_zero_combo_report_during_missing_validator_is_rejected(day):
    root, folder, old = day
    (folder / f'Sportsbet_Odds_{A}.json').unlink()
    def firewall(report, odds):
        if A in report.name:
            report.write_text('changed during validation')
            return None, ['validator_not_found']
        return True, []
    new = _export(root, firewall=firewall)
    assert new['game_status'][A] == 'rejected'
    assert _tags(_merge(old, new)) == []


def test_writeoff_applies_to_live_recommendations(day):
    _, _, old = day
    fresh = {'validation_status': 'unavailable', 'tracking': {'status': 'unavailable', 'no_prediction': [[DAY, A]]}}
    assert _tags(_merge(old, fresh)) == [B]


def test_late_milestone_is_compared_and_selected():
    day = '2026-12-23'
    pick = {'day': day, 'game_tag': A, 'source': 'ou', 'ticket_id': 'a', 'price': 3, 'ev_return': .4, 'state': 'pending', 'provisional': True, 'compared': ['ou']}
    legs = [{'player': str(i), 'market': 'pts', 'line': 10, 'p_final': .8} for i in range(3)]
    milestone = {'rule': 'bet_return_sgm_v1', 'platform': 'Sportsbet', 'leg_count': 3, 'game_tag': B, 'odds': 3, 'p_win': .5, 'p_one_miss': .3, 'ev_bonus': .8, 'state': 'pending', 'legs': legs}
    fresh = {'tracking': {'status': 'valid', 'bet_return_picks': [], 'ou_sgm_over_records': [pick], 'bet_return_days': [{'target_date': day, 'picks': [milestone]}]}}
    result = _merge({'tracking': {'status': 'valid', 'bet_return_picks': [pick]}}, fresh)['tracking']['bet_return_picks'][0]
    assert result['ticket_id'] == f'milestone:{B}' and result['provisional'] is False
    assert result['compared'] == ['milestone', 'ou']


def test_full_rebuild_preserves_published_ticket():
    day = '2026-12-23'
    a = {'day': day, 'game_tag': A, 'source': 'ou', 'ticket_id': 'a', 'price': 3, 'ev_return': .4, 'state': 'pending', 'legs': []}
    b = {**a, 'game_tag': B, 'ticket_id': 'b', 'ev_return': .8}
    fresh = {'tracking': {'status': 'valid', 'bet_return_picks': [], 'ou_sgm_over_records': [a, b], 'bet_return_days': []}}
    incremental = _merge({'tracking': {'status': 'valid', 'bet_return_picks': [a]}}, fresh)
    rebuilt = _merge({}, fresh)
    assert incremental['tracking']['bet_return_picks'][0]['ticket_id'] == rebuilt['tracking']['bet_return_picks'][0]['ticket_id']


def test_unshown_older_candidate_is_not_frozen():
    day = '2026-12-23'
    a = {'day': day, 'game_tag': A, 'source': 'ou', 'ticket_id': 'a', 'price': 3, 'ev_return': .4, 'state': 'pending', 'legs': []}
    b = {**a, 'game_tag': B, 'ticket_id': 'b', 'ev_return': .8}
    later = {**a, 'day': '2026-12-24', 'ticket_id': 'later'}
    old = {'tracking': {'status': 'valid', 'bet_return_picks': [a, later]}}
    fresh = {'tracking': {'status': 'valid', 'bet_return_picks': [], 'ou_sgm_over_records': [a, b, later], 'bet_return_days': []}}
    result = _merge(old, fresh)['tracking']['bet_return_picks']
    assert next(p for p in result if p['day'] == day)['ticket_id'] == 'b'


def test_null_legs_does_not_abort_latest_analysis(day):
    root, folder, _ = day
    path = folder / f'Game_{A}_Full_Analysis.md.market_legs.json'
    data = json.loads(path.read_text())
    data['legs'] = None
    path.write_text(json.dumps(data))
    assert _export(root)['latest_analysis']['games']


def test_writeoff_filters_live_recommendations_on_first_build(day):
    _, _, old = day
    old['tracking'] = {'status': 'valid', 'no_prediction': [[DAY, None]]}
    fresh = {'sports': {'nba': old}}
    result = _merge_sports_feed(None, fresh, today=DAY)
    assert result['sports']['nba']['recommendations'] == []


def test_first_build_ledger_only_keeps_fresh_candidates():
    day = '2026-12-23'
    row = {'day': day, 'game_tag': B, 'ticket_id': 'b', 'price': 3, 'ev_return': .5, 'state': 'pending', 'legs': []}
    fresh = {'sports': {'nba': {'tracking': {'status': 'unavailable', 'no_prediction': [[day, A]], 'bet_return_picks': [row], 'ou_sgm_over_records': [row], 'bet_return_days': []}}}}
    tracking = _merge_sports_feed(None, fresh, today=day)['sports']['nba']['tracking']
    assert [p['ticket_id'] for p in tracking['bet_return_picks']] == ['b']
    assert tracking['status'] != 'stale'


def test_writeoff_updates_game_status(day):
    root, _, old = day
    _game(root / f'{DAY} NBA Analysis', A)
    _game(root / f'{DAY} NBA Analysis', B)
    fresh = _export(root)
    fresh['tracking'] = {'status': 'unavailable', 'no_prediction': [[DAY, A]]}
    result = _merge(old, fresh)
    assert _tags(result) == [B]
    assert result['game_status'][A] == 'written_off'
    assert result['game_status'][B] == 'recommended'


def test_late_higher_ev_milestone_replaces_previous_pick():
    day = '2026-12-23'
    old = {'day': day, 'game_tag': A, 'source': 'ou', 'ticket_id': 'a', 'price': 3, 'ev_return': .54, 'state': 'pending', 'legs': [], 'provisional': True, 'compared': ['ou']}
    legs = [{'player': str(i), 'market': 'pts', 'line': 10, 'p_final': .8} for i in range(3)]
    milestone = {'rule': 'bet_return_sgm_v1', 'platform': 'Sportsbet', 'leg_count': 3, 'game_tag': B, 'odds': 3, 'p_win': .5, 'p_one_miss': .3, 'ev_bonus': .78, 'state': 'pending', 'legs': legs}
    fresh = {'tracking': {'status': 'valid', 'bet_return_picks': [], 'ou_sgm_over_records': [old], 'bet_return_days': [{'target_date': day, 'picks': [milestone]}]}}
    result = _merge({'tracking': {'status': 'valid', 'bet_return_picks': [old]}}, fresh)['tracking']['bet_return_picks'][0]
    assert result['ticket_id'] == f'milestone:{B}' and not result.get('preserved_pick')


def test_unavailable_candidate_was_not_published():
    day = '2026-12-23'
    a = {'day': day, 'game_tag': A, 'source': 'ou', 'ticket_id': 'a', 'price': 3, 'ev_return': .54, 'state': 'pending', 'legs': []}
    b = {**a, 'game_tag': B, 'ticket_id': 'b', 'ev_return': .78}
    old = {'tracking': {'status': 'unavailable', 'bet_return_picks': [a], 'ou_sgm_over_records': [a]}}
    fresh = {'tracking': {'status': 'valid', 'bet_return_picks': [b], 'ou_sgm_over_records': [a, b], 'bet_return_days': []}}
    pick = _merge(old, fresh)['tracking']['bet_return_picks'][0]
    assert pick['ticket_id'] == 'b' and not pick.get('preserved_pick')


def test_malformed_clv_does_not_abort_new_verdict(day):
    root, _, old = day
    old['tracking'] = {'status': 'valid', 'featured_records': [
        {'id': 'x', 'day': DAY, 'game_tag': A, 'clv': {'status': 'same_line'}}]}
    fresh = _export(root)
    fresh['tracking'] = {'status': 'valid', 'featured_records': []}
    result = _merge(old, fresh)
    assert _tags(result) == []
    assert result['tracking']['featured_clv']['n'] == 0


def test_unavailable_pick_is_not_locked_after_stale_fallback():
    day = '2026-12-23'
    a = {'day': day, 'game_tag': A, 'source': 'ou', 'ticket_id': 'a', 'price': 3, 'ev_return': .54, 'state': 'pending', 'legs': []}
    b = {**a, 'game_tag': B, 'ticket_id': 'b', 'ev_return': .78}
    old = {'tracking': {'status': 'unavailable', 'bet_return_picks': [a], 'ou_sgm_over_records': [a]}}
    intermediate = _merge(old, {'tracking': {'status': 'unavailable'}})
    fresh = {'tracking': {'status': 'valid', 'bet_return_picks': [b], 'ou_sgm_over_records': [a, b], 'bet_return_days': []}}
    assert _merge(intermediate, fresh)['tracking']['bet_return_picks'][0]['ticket_id'] == 'b'


def test_clv_summary_keeps_valid_values_and_ignores_incomplete_values():
    from services.nba_tracking import featured_clv_summary
    rows = [{'clv': c} for c in ({'status': 'same_line', 'pp': 0},
            {'status': 'same_line', 'pp': 2}, {'status': 'same_line'},
            {'status': 'same_line', 'pp': float('nan')},
            {'status': 'line_moved'}, {'status': 'line_moved', 'our_way': True},
            {'status': 'line_moved', 'our_way': False}, None)]
    result = featured_clv_summary(rows)
    assert (result['n'], result['mean_pp'], result['our_way'], result['against']) == (2, 1, 1, 1)
