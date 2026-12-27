"""AU：正式 Auto 報告優先；退出馬唔做首選（排名照舊）。用真實報告格式，經真解析器。"""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services import meeting_detector as detector  # noqa: E402
from models.race import Region  # noqa: E402

HORSES = {1: 'Shadow Strike', 2: 'Coastal Breeze', 3: 'Iron Duchess'}


def report(numbers, order):
    blocks = ''.join(
        f'### 【No.{n}】 {HORSES[n]} | 騎師: J | 練馬師: T | 負重: 56 | 檔位: {n}\n'
        f'⭐ 最終評級: **B** | 綜合戰力分: **{70 + n}.0** | 排名: **{order.index(n) + 1}**\n\n'
        for n in numbers)
    rows = ''.join(f'{n},{HORSES[n]},B\n' for n in order)
    return f'RACE 1 — 1200m\n{blocks}```csv\nHorse Number,Horse Name,Grade\n{rows}```\n'


def meeting(folder):
    return SimpleNamespace(region=Region.AU, date='2026-12-26', folder_paths={'Kelvin': str(folder)})


def test_official_auto_wins_over_older_report_with_scratched_horse(tmp_path):
    sub = tmp_path / 'Race Analysis'
    sub.mkdir()
    (sub / 'Race_1_Analysis.md').write_text(report([1, 2, 3], [3, 1, 2]), encoding='utf-8')
    (tmp_path / 'Race_1_Auto_Analysis.md').write_text(report([1, 2], [2, 1]), encoding='utf-8')
    race = detector.load_meeting_races(meeting(tmp_path))['Kelvin'][0]
    assert [h.horse_number for h in race.horses] == [1, 2]
    assert race.top_picks[0].horse_number == 2


def test_official_report_read_once(tmp_path, monkeypatch):
    (tmp_path / 'Race_1_Auto_Analysis.md').write_text(report([1, 2], [2, 1]), encoding='utf-8')
    calls, real = [], detector.parse_au_analysis
    monkeypatch.setattr(detector, 'parse_au_analysis', lambda path, race_date: calls.append(path) or real(path, race_date=race_date))
    detector.load_meeting_races(meeting(tmp_path))
    assert len(calls) == 1


def test_scratched_horse_is_not_a_top_pick_and_ranking_kept(tmp_path):
    (tmp_path / 'Race_1_Auto_Analysis.md').write_text(report([1, 2, 3], [3, 1, 2]), encoding='utf-8')
    (tmp_path / 'Odds.json').write_text(json.dumps({'snapshots': [
        {'captured_at': '2026-12-26T10:00:00', 'field': {'1': {'runners': [1, 2, 3], 'scratched': []}}},
        {'captured_at': '2026-12-26T11:00:00', 'field': {'1': {'runners': [1, 2, 3], 'scratched': [3]}}},
    ]}), encoding='utf-8')
    race = detector.load_meeting_races(meeting(tmp_path))['Kelvin'][0]
    assert [p.horse_number for p in race.top_picks] == [1, 2]
    assert [(p.horse_number, p.rank) for p in race.top_picks] == [(1, 2), (2, 3)]
    assert len(race.horses) == 3


def test_scratches_do_not_promote_lower_ranks_or_leave_divergence(tmp_path):
    from generate_static import _build_au_consensus_payload, _serialize_race
    text = report([1, 2, 3], [3, 1, 2])
    text += '\n> **📊 市場分歧：🚨 大分歧**（首選 #3 Iron Duchess 喺最早賽前盤排第 5/12，$17.00）\n'
    (tmp_path / 'Race_1_Auto_Analysis.md').write_text(text, encoding='utf-8')
    (tmp_path / 'Odds.json').write_text(json.dumps({'snapshots': [{'captured_at': '2026-12-26T11:00:00', 'field': {'1': {'runners': [1, 2, 3], 'scratched': [3, 1]}}}]}))
    race = detector.load_meeting_races(meeting(tmp_path))['Kelvin'][0]
    assert [(p.horse_number, p.rank) for p in race.top_picks] == [(2, 3)]
    payload = _build_au_consensus_payload(meeting(tmp_path), race)
    assert payload['consensus']['consensus_horses'] == []
    assert payload['betting_suggestions'] == []
    assert _serialize_race(race)['market_divergence'] is None


def test_api_does_not_promote_third_place(tmp_path, monkeypatch):
    from api import races as api
    (tmp_path / 'Race_1_Auto_Analysis.md').write_text(report([1, 2, 3], [3, 1, 2]), encoding='utf-8')
    (tmp_path / 'Odds.json').write_text(json.dumps({'snapshots': [{'captured_at': '2026-12-26T11:00:00', 'field': {'1': {'scratched': [3, 1]}}}]}))
    card = meeting(tmp_path)
    card.venue = 'Kerang'
    races = detector.load_meeting_races(card)
    monkeypatch.setattr(api, '_get_meetings', lambda: [card])
    monkeypatch.setattr(api, '_get_races_cached', lambda _: races)
    output = api.get_consensus(card.date, card.venue, 1)
    assert output['consensus']['consensus_horses'] == []
    assert output['betting_suggestions'] == []


def test_divergence_is_cleared_only_when_its_pick_is_scratched(tmp_path):
    text = report([1, 2, 3], [3, 1, 2]) + '\n> **📊 市場分歧：🚨 大分歧**（首選 #3 Iron Duchess 喺最早賽前盤排第 5/12，$17.00）\n'
    (tmp_path / 'Race_1_Auto_Analysis.md').write_text(text, encoding='utf-8')
    odds = tmp_path / 'Odds.json'
    def load(scratched):
        odds.write_text(json.dumps({'snapshots': [{'captured_at': '2026-12-26T11:00:00', 'field': {'1': {'scratched': scratched}}}]}))
        return detector.load_meeting_races(meeting(tmp_path))['Kelvin'][0]
    assert load([]).market_divergence['top_pick'] == 3
    assert load([1]).market_divergence['top_pick'] == 3
    assert load([3]).market_divergence is None
    assert load([]).market_divergence['top_pick'] == 3
