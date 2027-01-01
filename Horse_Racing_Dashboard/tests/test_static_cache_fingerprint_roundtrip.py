import copy
import importlib.util
import sys
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[2]
P=ROOT/'Horse_Racing_Dashboard/generate_static.py'
spec=importlib.util.spec_from_file_location('fingerprint_collector',P)
G=importlib.util.module_from_spec(spec)
sys.modules[spec.name]=G
spec.loader.exec_module(G)

class Clock(datetime):
    @classmethod
    def now(cls,tz=None):
        return cls(2026,10,12,12,0,0)

def test_fingerprint_survives_actual_json_cache_roundtrip(tmp_path):
    source=tmp_path/'Race_1_Auto_Analysis.md'
    source.write_text('Unchanged report\n')
    meeting=G._au_meeting_from_directory(tmp_path/'2026-08-05 Fixture Race 1-1')
    meeting.folder_paths={'Kelvin':str(tmp_path)}
    fingerprint=G._source_fingerprint(meeting)
    cache=tmp_path/'cache.json'
    G._write_cache(cache,{'fixture':{'fingerprint':fingerprint}})
    loaded=G._load_cache(cache)['entries']['fixture']['fingerprint']
    assert loaded==fingerprint==G._source_fingerprint(meeting)

def test_actual_collector_reuses_unchanged_and_refreshes_changed_inputs(tmp_path):
    folder=tmp_path/'2026-08-05 Fixture Race 1-1'
    folder.mkdir()
    source=folder/'Race_1_Auto_Analysis.md'
    source.write_text('MAIDEN')
    meeting=G._au_meeting_from_directory(folder)
    cache=tmp_path/'cache.json'
    calls=[]
    def collect(m):
        calls.append(source.read_text())
        metadata={'date':m.date,'venue':m.venue,'region':m.region.value,'analysts':['Kelvin']}
        key=f'{m.date}|{m.venue}'
        races={'meeting':metadata,'races_by_analyst':{'Kelvin':[{'race_number':1,'race_class':source.read_text(),'going':'Heavy 8','horses':[]}]}}
        return metadata,key,races,{}
    with patch.object(G,'discover_meetings',return_value=[meeting]), \
         patch.object(G,'_collect_meeting',side_effect=collect), \
         patch.object(G,'_attach_track_geometry',side_effect=lambda m:m), \
         patch.object(G,'datetime',Clock):
        cold=G.collect_all_data(cache)
        warm=G.collect_all_data(cache)
        assert calls==['MAIDEN']
        assert cold==warm
        source.write_text('GROUP 2 CHANGED')
        changed=G.collect_all_data(cache)
        assert calls==['MAIDEN','GROUP 2 CHANGED']
        assert changed['races']['2026-08-05|Fixture']['races_by_analyst']['Kelvin'][0]['race_class']=='GROUP 2 CHANGED'
    assert copy.deepcopy(cold)==warm

def test_hkjc_scoring_csv_changes_invalidate_fingerprint_and_old_version(tmp_path):
    from types import SimpleNamespace
    meeting = SimpleNamespace(folder_paths={'Kelvin': str(tmp_path)}, region=G.Region.HKJC)
    before = G._source_fingerprint(meeting)
    csv = tmp_path / 'Race_1_Auto_Scoring.csv'
    csv.write_text('horse_number,rank\n1,1\n')
    after = G._source_fingerprint(meeting)
    assert after != before
    assert G._source_fingerprint(meeting) == after
    csv.unlink()
    assert G._source_fingerprint(meeting) == before
    cache = tmp_path / 'cache.json'
    cache.write_text('{"version": 15, "entries": {"old": {}}}')
    assert G._load_cache(cache)['entries'] == {}



def test_hkjc_csv_change_invalidates_fingerprint(tmp_path):
    from types import SimpleNamespace
    meeting = SimpleNamespace(region=G.Region.HKJC, folder_paths={'Kelvin': str(tmp_path)})
    csv = tmp_path / 'Race_1_Auto_Scoring.csv'
    before = G._source_fingerprint(meeting)
    csv.write_text('horse_number,horse_name\n1,新星\n')
    assert G._source_fingerprint(meeting) != before


def test_full_build_cache_contains_only_parser_output(tmp_path, monkeypatch):
    folder = tmp_path / '2026-08-05 Fixture Race 1-1'
    folder.mkdir()
    meeting = G._au_meeting_from_directory(folder)
    cache = tmp_path / 'cache.json'
    cache.write_text('{"version":18,"entries":{"old":{"fingerprint":[]}}}')
    assert not G._load_cache(cache)["entries"]
    monkeypatch.setattr(G, 'discover_meetings', lambda: [meeting])
    meta = {'date': meeting.date, 'venue': meeting.venue, 'region': meeting.region.value}
    key = G._cache_key(meeting)
    race = {'race_number': 1}
    calls = []
    def collect(m):
        calls.append(m)
        return meta, key, {'meeting': meta, 'races_by_analyst': {'Kelvin': [race]}}, {}
    def attach(m, metadata, races):
        metadata['first_start'] = 100
        races['races_by_analyst']['Kelvin'][0]['start_time'] = 100
    monkeypatch.setattr(G, '_collect_meeting', collect)
    monkeypatch.setattr(G, '_attach_meeting_context', attach)
    for _ in range(2):
        built = G.collect_all_data(cache)
        assert built['races'][key]['races_by_analyst']['Kelvin'][0]['start_time'] == 100
        assert built['races'][key]['meeting']['first_start'] == 100
        entry = G._load_cache(cache)['entries'][key]
        assert 'first_start' not in entry['meeting']
        assert 'start_time' not in entry['races_data']['races_by_analyst']['Kelvin'][0]
    assert calls == [meeting]
