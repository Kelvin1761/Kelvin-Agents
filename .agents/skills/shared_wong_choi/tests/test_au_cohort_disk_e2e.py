"""Synthetic AU snapshots exercised through the real on-disk witness chain."""
import hashlib
import json
import random
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import generate_learning_cohort_atoms as catalogue
import learning_sealed_extract as extract
import learning_snapshot_observer as observer


def _bytes(obj):
    return (json.dumps(obj, ensure_ascii=False, sort_keys=True) + '\n').encode()


def _make_day(base, day, rng):
    ds = day.isoformat()
    meeting = f'{ds} Randwick Race 1-2'
    folder = base / 'Wong Choi Horse Race Analysis' / 'AU_Racing' / meeting
    snap = folder / '_prediction_snapshots' / 'production'
    snap.mkdir(parents=True)
    starts = {'1': ds + 'T04:00:00Z', '2': ds + 'T05:00:00Z'}
    files = {'Race_Start_Times.json': _bytes({'venue': 'Randwick', 'races': starts})}
    files['Race_Start_Times.sealed.json'] = _bytes({
        'decision_at': ds + 'T02:00:00Z', 'missing': [], 'races': starts,
        'source': {'name': 'Race_Start_Times.json', 'sha256': hashlib.sha256(files['Race_Start_Times.json']).hexdigest()},
        'tz_basis': {'timezone': 'Australia/Sydney', 'state': 'NSW', 'source': 'venue_state_exact'}})
    for race in (1, 2):
        horses = {}
        for n in range(1, 7):
            starts_count = (0, 1, 3, 4, 5, 6)[n - 1]
            sources = {'jockey_score': 'fallback' if n == 3 else 'observed',
                       'sectional_score': 'fallback' if n == 4 else 'observed', 'pace_figure_score': 'observed'}
            horses[str(n)] = {'horse_number': n, 'career_race_starts': starts_count,
                              '_data': {'career_record_line': f'{starts_count}: 0-0-0'},
                              'python_auto': {'score_provenance': sources, 'feature_evidence_state': {k: 'observed' for k in sources}}}
        info = {'race_number': race, 'race_date': ds, 'meeting_intelligence': {'date': ds, 'venue': 'Randwick'},
                'speed_map': {'official_settle': {str(n): n for n in range(1, 7)},
                              'our_settle': {str(n): n + (4 if n == 5 else 0) for n in range(1, 7)}}}
        files[f'Race_{race}_Logic.json'] = _bytes({'race_analysis': info, 'horses': horses})
        order = list(range(1, 7)); rng.shuffle(order)
        (folder / f'Race_{race}_Results.json').write_bytes(_bytes({'race': race, 'finish_order': order}))
    for name, raw in files.items():
        (snap / name).write_bytes(raw)
    manifest = {'schema_version': 'wong-choi-prediction-snapshot/v1', 'domain': 'au', 'event_id': meeting,
                'created_at': ds + 'T02:00:00Z', 'append_only': True,
                'files': [{'name': name, 'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw)} for name, raw in files.items()]}
    (snap / 'manifest.json').write_bytes(_bytes(manifest))
    return meeting, snap


def test_au_disk_witness_extract_and_catalogue(tmp_path, monkeypatch):
    base, witness = tmp_path / 'data', tmp_path / 'control'
    monkeypatch.setattr(observer, 'WITNESS_ROOT', witness)
    for name in ('HK_Racing',):
        (base / 'Wong Choi Horse Race Analysis' / name).mkdir(parents=True)
    (base / 'Wong Choi Tennis Analysis').mkdir(parents=True)
    (base / 'Wong Choi NBA Analysis').mkdir(parents=True)
    rng = random.Random(1234)
    days = []
    for i in range(22):
        day = date(2026, 1, 1) + timedelta(days=i)
        days.append(_make_day(base, day, rng))
        assert observer.observe(root=witness, data_root=base, now=datetime.combine(day, datetime.min.time(), timezone.utc) + timedelta(hours=3)) == 1
    atoms = set(extract.AU_NEW_ATOMS)
    assert atoms <= set(catalogue.generate()['atoms']['au'])
    generated = tmp_path / 'catalogue.json'
    generated.write_text(catalogue.render(), encoding='utf-8')
    assert atoms <= set(json.loads(generated.read_bytes())['atoms']['au'])
    expected = {1: 'career:初出', 2: 'career:一至兩仗', 3: 'source:騎師 fallback',
                4: 'source:段速缺失', 5: 'pace:官方同自家走位相差≥4'}

    def read_day(item):
        meeting, snap = item
        manifest = (snap / 'manifest.json').read_bytes()
        for entry in json.loads(manifest)['files']:
            raw = (snap / entry['name']).read_bytes()
            assert hashlib.sha256(raw).hexdigest() == entry['sha256']
            assert len(raw) == entry['bytes']
        rows = []
        for race in (1, 2):
            names = [f'Race_{race}_Logic.json', 'Race_Start_Times.json', 'Race_Start_Times.sealed.json']
            sources = {name: (snap / name).read_bytes() for name in names}
            for horse in range(1, 7):
                key = {'meeting': meeting, 'race': race, 'horse_no': horse}
                for atom in sorted(atoms):
                    ok, reasons, ev = extract.validate_sealed_extract('au', atom, key, manifest_bytes=manifest,
                        sources=sources, extractor_id='au-v1', observation_root=witness)
                    if atom == expected.get(horse):
                        assert ok, (key, atom, reasons)
                        assert ev['entity_key'] == key and ev['manifest_sha256'] == hashlib.sha256(manifest).hexdigest()
                        rows.append((key, atom))
                    else:
                        assert not ok and reasons == ['atom_mismatch'], (key, atom, reasons)
        return _bytes(rows)

    assert observer.observe(root=witness, data_root=base) == 0
    before = read_day(days[0])
    output = tmp_path / 'extracted.json'
    output.write_bytes(before)
    assert observer.observe(root=witness, data_root=base) == 0
    assert output.read_bytes() == read_day(days[0])
    future = date(2026, 2, 1)
    _make_day(base, future, rng)
    assert observer.observe(root=witness, data_root=base, now=datetime(2026, 2, 1, 3, tzinfo=timezone.utc)) == 1
    assert observer.observe(root=witness, data_root=base) == 0
    assert output.read_bytes() == read_day(days[0])
