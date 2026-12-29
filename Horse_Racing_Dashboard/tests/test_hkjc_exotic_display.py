import json
import sys
from pathlib import Path
from types import SimpleNamespace

_SCRIPTS = Path(__file__).resolve().parents[2] / '.agents/skills/hkjc_racing/hkjc_daily_auto'
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))
_BACKEND = Path(__file__).resolve().parents[1] / 'backend'
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))
from services.hkjc_exotic_display import attach_exotic


def test_attach_sealed_and_settled_shadow(tmp_path):
    folder = tmp_path / '2026-12-16_ShaTin'
    folder.mkdir()
    meeting = SimpleNamespace(folder_paths={'Kelvin': str(folder)})
    horses = [{'horse_number': n, 'horse_name': f'Horse {n}'} for n in (1, 2)]
    race = {'race_number': 1, 'horses': [h.copy() for h in horses]}
    data = {'races_by_analyst': {'Kelvin': [race]}}
    row = {'combination': [1, 2], 'model_probability': .2, 'market_probability': None, 'odds': None, 'ev': None}
    from hkjc_exotic_shadow import _digest
    prediction = {'races': {'1': {'start_at': '2026-12-16T15:00:00+08:00', 'horse_numbers': [1, 2],
        'horse_names': {str(h['horse_number']): h['horse_name'] for h in horses},
        'pools': {'Q': [row], 'QP': [], 'TRIO': []}}}}
    doc = {'schema_version': 1, 'meeting': folder.name, 'prediction': prediction,
           'prediction_sha256': _digest(prediction), 'price_seals': {},
           'settlement': {'rows': [{'race': 1, 'pool': 'Q', 'combo': [2, 1], 'hit': True, 'dividend': 30}]}}
    (folder / 'HKJC_Exotic_Shadow.json').write_text(json.dumps(doc))
    (folder / 'Race_1_Logic.json').write_text(json.dumps({
        'race_analysis': {'race_number': 1}, 'horses': {str(h['horse_number']): h for h in horses}}))
    card = "日期: 2026-12-16\n地點: 沙田\n場次: 第1場\n時間: 15:00\n"
    card += "".join(f"馬號: {h['horse_number']}\n馬名: {h['horse_name']}\n" for h in horses)
    (folder / '12-16 Race 1 排位表.md').write_text(card)
    attach_exotic(meeting, data)
    assert race['exotic_shadow']['Q'][0]['dividend'] == 30
    assert race['exotic_shadow']['Q'][0]['hit'] is True
    assert race['horses'] == horses
    source = folder / 'HKJC_Exotic_Shadow.json'
    source.write_text('{"params": null, "params": {},' + json.dumps(doc)[1:])
    for _ in range(2):
        assert attach_exotic(meeting, data) == {}
        assert 'exotic_shadow' not in race
    doc['meeting'] = 'wrong'
    (folder / 'HKJC_Exotic_Shadow.json').write_text(json.dumps(doc))
    attach_exotic(meeting, data)
    assert 'exotic_shadow' not in race


def test_partial_unnamed_field_cannot_attach_even_settled_shadow(tmp_path):
    folder = tmp_path / '2026-12-16_ShaTin'
    folder.mkdir()
    meeting = SimpleNamespace(folder_paths={'Kelvin': str(folder)})
    race = {'race_number': 1, 'horses': [{'horse_number': 1}]}
    data = {'races_by_analyst': {'Kelvin': [race]}}
    row = {'combination': [1, 2], 'model_probability': .2, 'market_probability': None, 'odds': None, 'ev': None}
    from hkjc_exotic_shadow import _digest
    prediction = {'races': {'1': {'start_at': '2026-12-16T15:00:00+08:00', 'horse_numbers': [1, 2],
        'pools': {'Q': [row], 'QP': [], 'TRIO': []}}}}
    doc = {'schema_version': 1, 'meeting': folder.name, 'prediction': prediction,
           'prediction_sha256': _digest(prediction), 'price_seals': {},
           'settlement': {'rows': [{'race': 1, 'pool': 'Q', 'combo': [2, 1], 'hit': True, 'dividend': 30}]}}
    (folder / 'HKJC_Exotic_Shadow.json').write_text(json.dumps(doc))
    race['exotic_shadow'] = {'Q': [{'dividend': 30}]}
    attach_exotic(meeting, data)
    assert 'exotic_shadow' not in race
    assert race['horses'] == [{'horse_number': 1}]
