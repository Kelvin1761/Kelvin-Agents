import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from check_dist_privacy import check_dist


def test_dist_checks_json_html_and_unexpected_files(tmp_path):
    (tmp_path / 'dashboard-data.json').write_text(json.dumps({'roi': {'hkjc_race_meta': {}}}))
    html = tmp_path / 'index.html'
    html.write_text('<script>const DASHBOARD_DATA = {"roi": {"hkjc_race_meta": {}}};</script>')
    check_dist(tmp_path)
    html.write_text('<script>const DASHBOARD_DATA = {"roi": {"bets": []}};</script>')
    with pytest.raises(ValueError):
        check_dist(tmp_path)
    html.unlink()
    (tmp_path / 'guard-live.json').write_text('{}')
    with pytest.raises(ValueError):
        check_dist(tmp_path)


def test_recursive_private_tennis_fields_are_rejected_and_removed(tmp_path):
    from generate_static import pack_for_transport, load_snapshot
    data = {'races': {}, 'nested': [{'actual_bets': [{'fake': 1}], 'actual_stats': {'count': 1}, 'live_stakes_placed': 1}]}
    (tmp_path / 'dashboard-data.json').write_text(json.dumps(data))
    with pytest.raises(ValueError):
        check_dist(tmp_path)
    packed = pack_for_transport(data)
    (tmp_path / 'dashboard-data.json').write_text(json.dumps(packed))
    assert load_snapshot(tmp_path / 'dashboard-data.json')['nested'] == [{}]
    check_dist(tmp_path)


def test_invalid_roi_shape_is_rejected(tmp_path):
    (tmp_path / 'dashboard-data.json').write_text(json.dumps({'roi': ['private']}))
    with pytest.raises(ValueError):
        check_dist(tmp_path)


@pytest.mark.parametrize('field', ['actual_bets', 'actual_stats', 'prop_live_bets', 'live_stakes_placed'])
def test_each_private_field_blocks_dist(tmp_path, field):
    (tmp_path / 'dashboard-data.json').write_text(json.dumps({'nested': {field: 1}}))
    with pytest.raises(ValueError):
        check_dist(tmp_path)


def test_paper_roi_numbers_stay_public(tmp_path):
    from generate_static import pack_for_transport, load_snapshot
    data = {'races': {}, 'roi': {'bets': [1], 'hkjc_race_meta': {'k': 1}},
            'shadow': {'roi': 0.22, 'arms': [{'roi': {'roi_pct': 3}}, {'roi': {'bets': [{'fake': 1}]}}, {'roi': {'bets': 0}}, {'roi': {'bets': 12}}]}}
    (tmp_path / 'dashboard-data.json').write_text(json.dumps(pack_for_transport(data)))
    check_dist(tmp_path)
    got = load_snapshot(tmp_path / 'dashboard-data.json')
    assert got['roi'] == {'hkjc_race_meta': {'k': 1}}
    assert got['shadow'] == {'roi': 0.22, 'arms': [{'roi': {'roi_pct': 3}}, {'roi': {}}, {'roi': {'bets': 0}}, {'roi': {'bets': 12}}]}
