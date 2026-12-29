"""Prepare frozen HKJC TabICL paper inputs from a local pre-race meeting."""
import argparse
import csv
import datetime as dt
import hashlib
import json
import math
import os
import tempfile
import fcntl
from contextlib import contextmanager
import shutil
import uuid
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILLS = HERE.parents[1]
sys.path.insert(0, str(HERE.parents[2] / 'scripts'))
sys.path.insert(0, str(SKILLS))
sys.path.insert(0, str(SKILLS / 'hkjc_racing/hkjc_wong_choi_auto/scripts'))
from shared_wong_choi.learning_racing_time import parse_hkjc_card
from hkjc_racing_engine.tags import load_profiles, _entry_date
from hkjc_tabicl_features import CLEAN_VERSION, LEGACY_DELTAS, is_valid_start, card_current, feature_values, lbw, engine_values, num, surface
from hkjc_auto_orchestrator import _parse_racecard_meta, _is_withdrawn_runner, _profile_entry_date

FROZEN = HERE / 'resources/hkjc_tabicl_frozen.json'
# 新模型訓練之後先加入引擎嘅後置加減分：送入新模型之前一律扣返。新增後置組件要加落呢度。
UNTRAINED_DELTAS = LEGACY_DELTAS
RESULT_NAMES = {'pos', 'position', 'placing', 'place', 'finish', 'result', 'results', 'win_odds', 'odds', '賽果', '名次', '獨贏賠率'}


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def no_duplicates(pairs):
    d = {}
    for k, v in pairs:
        if k in d:
            raise ValueError(f'duplicate JSON key: {k}')
        d[k] = v
    return d


def card_class(text):
    cm = re.search(r'第([一二三四五1-5])班|([一二三])級賽', text)
    # 訓練檔班次 = 馬會往績代碼嘅數字（G1→1、3→3、新馬賽→空白）；級際賽同其他照同一口徑
    key = (cm[1] or cm[2]) if cm else ''
    return {'一': 1, '二': 2, '三': 3, '四': 4, '五': 5}.get(key, int(key) if key.isdigit() else float('nan'))


def card_conditions(info):
    sm = surface(info['場地'])
    dm = re.fullmatch(r'(\d+)\s*(?:米|m)', info['路程'], re.I)
    if not sm or not dm:
        raise ValueError('unknown surface or distance')
    return sm, float(dm[1])


def card_data(path, meeting, race, *, clean=False):
    raw = path.read_bytes()
    start = parse_hkjc_card(raw, meeting.name, race)
    text = raw.decode('utf-8')
    lines = text.splitlines()
    info, horses, current = {}, {}, None
    for line in lines:
        m = re.match(r'^([^:：]+)[:：]\s*(.*?)\s*$', line)
        if not m:
            continue
        key, value = m.groups()
        if key.strip().lower() in RESULT_NAMES:
            raise ValueError(f'result field in card: {key}')
        if key == '馬號':
            if not value.isdigit() or int(value) < 1 or int(value) in horses:
                raise ValueError(f'invalid or duplicate horse number: {value}')
            current = {}
            horses[int(value)] = current
        else:
            target = info if current is None else current
            if key in target:
                raise ValueError(f'duplicate card field: {key}')
            target[key] = value
    for k in ('日期', '地點', '場地', '路程', '班次'):
        if not info.get(k) and not (clean and k == '班次' and k in info):
            raise ValueError(f'missing race field: {k}')
    sm, distance = card_conditions(info)
    cls = card_class(info['班次'])
    horses = {n: h for n, h in horses.items()
              if not _is_withdrawn_runner({'horse_name': h.get('馬名')})}
    for n, h in horses.items():
        for k in ('HKJC馬匹ID', '評分', '負磅', '檔位'):
            if k not in h or not h[k]:
                raise ValueError(f'missing card field R{race} #{n}: {k}')
    if not horses or len({h['HKJC馬匹ID'] for h in horses.values()}) != len(horses):
        raise ValueError('empty card or duplicate horse IDs')
    return info, horses, start.isoformat(), sm, distance, cls


def positive(value):
    v = num(value)
    return v if v > 0 else float('nan')


def profile_runs(profile, *, clean=False):
    out = []
    for r in profile.get('entries') or []:
        if clean:
            dates = [_profile_entry_date(r[k]) for k in ('date', 'race_date_full') if r.get(k)]
            if not dates:
                continue
            if None in dates or len(set(dates)) > 1:
                raise ValueError('invalid or conflicting profile date')
            d = dates[0].isoformat()
        else:
            d = _entry_date(r)
            try:
                dt.date.fromisoformat(d)
            except ValueError:
                continue
        status = r.get('placing_raw') or r.get('placing')
        label = status if clean else r.get('placing_raw')
        pos = num(''.join(c for c in str(label or '') if c.isdigit()))
        out.append(dict(d=d, status=status, local=str(r.get('venue_track') or '').startswith(('沙田', '跑馬地')),
                        s=surface(r.get('venue_track')), dist=num(r.get('distance')),
                        pos=pos, lbw=lbw(r.get('margin_raw'), pos), odds=num(r.get('_win_odds')),
                        rating=positive(r.get('rating')), wt=positive(r.get('weight_carried')),
                        draw=positive(r.get('barrier')), cls=positive(''.join(c for c in str(r.get('class_grade') or '') if c.isdigit()))))
    return sorted(out, key=lambda x: x['d'])


def prepare(meeting, out, *, allow_paper_root=False, clean=None):
    meeting, out = meeting.resolve(), out.resolve()
    if out == meeting or meeting in out.parents or (not allow_paper_root and (Path.home() / 'WongChoiData').resolve() in out.parents):
        raise ValueError('output must be outside the meeting and production data root')
    frozen = json.loads(FROZEN.read_text())
    selected = frozen.get('feature_version')
    if selected not in (None, CLEAN_VERSION):
        raise ValueError('unknown frozen F2 feature version')
    if clean is None:
        clean = selected == CLEAN_VERSION
    elif selected and not clean:
        raise ValueError('feature version disagrees with frozen context')
    if clean:
        from engine_fingerprint import local
        from hkjc_history_replay_pit import GAP_DAYS
        engine = local()
        if selected and frozen.get('engine') != engine:
            raise ValueError('frozen context engine differs from prerace engine')
    columns = frozen['input_columns']
    if len(columns) != len(set(columns)) or set(columns) & RESULT_NAMES:
        raise ValueError('invalid frozen columns or result column')
    logic_paths = {}
    for p in meeting.glob('Race_*_Logic.json'):
        m = re.fullmatch(r'Race_(\d+)_Logic.json', p.name)
        if m:
            n = int(m[1])
            if n in logic_paths: raise ValueError('duplicate race number')
            logic_paths[n] = p
    cards = {}
    for p in meeting.glob('* Race * 排位表.md'):
        m = re.search(r' Race (\d+) 排位表\.md$', p.name)
        if not m: raise ValueError('invalid card name')
        n = int(m[1])
        if n in cards: raise ValueError('duplicate race card')
        cards[n] = p
    if not cards or set(cards) != set(logic_paths):
        raise ValueError('missing race card or logic')
    snapshots = sorted((meeting.parent / 'HKJC_Entries').glob(meeting.name[:10] + '_*.json'))
    if not snapshots:
        raise ValueError('missing published entries snapshot')
    entries_path = snapshots[-1]
    entries = json.loads(entries_path.read_text(), object_pairs_hook=no_duplicates)
    published = [r['no'] for r in entries['races']]
    if entries['date'] != meeting.name[:10] or published != list(range(1, len(published) + 1)) or set(cards) != set(published):
        raise ValueError('cards do not match published race list')
    profile_path = meeting / '.hkjc_cache/profile_cache.json'
    if not profile_path.is_file(): raise ValueError('missing profile cache')
    profiles = load_profiles(meeting)
    if not profiles: raise ValueError('empty or invalid profile cache')
    rows, races = [], {}
    for race in sorted(cards):
        info, card, start, surf, distance, cls = card_data(cards[race], meeting, race, clean=clean)
        _, card_meta = _parse_racecard_meta(cards[race].read_text(encoding='utf-8'))
        logic = json.loads(logic_paths[race].read_text(encoding='utf-8'), object_pairs_hook=no_duplicates)
        if clean:
            proof = logic.get('clean_tabicl_source') or {}
            if (proof.get('engine') != engine or proof.get('market_version') != 2
                    or set(proof.get('recovered_days', ())) != GAP_DAYS
                    or set(proof.get('style_recovered_days', ())) != GAP_DAYS):
                raise ValueError('clean F2 needs matching scoring engine and v2 market history')
            market_through = dt.date.fromisoformat(proof.get('market_through') or '').isoformat()
        hs = logic.get('horses')
        if not isinstance(hs, dict) or set(hs) != {str(n) for n in card}:
            raise ValueError(f'R{race}: card/logic horses mismatch')
        raw_scores = {}
        for n, h in card.items():
            ident = h['HKJC馬匹ID']
            if ident not in profiles: raise ValueError(f'R{race} #{n}: missing profile {ident}')
            entry = hs[str(n)]
            if entry.get('hkjc_horse_id') != ident: raise ValueError(f'R{race} #{n}: horse ID mismatch')
            a = entry.get('python_auto') or {}
            horse = engine_values(a, columns, clean=clean)
            raw = horse['raw']
            actual = num(entry.get('weight'))
            parsed = num(card_meta.get(str(n), {}).get('weight'))
            if not math.isfinite(actual) or actual != parsed:
                raise ValueError(f'R{race} #{n}: actual weight mismatch')
            current = {'rating': num(h['評分']), 'wt': actual, 'draw': num(h['檔位']), 'cls': cls}
            if clean:
                current = card_current(card_meta[str(n)], cls)
            runs = profile_runs(profiles[ident], clean=clean)
            if clean and any(r['local'] and market_through < r['d'] < info['日期']
                             and is_valid_start(r['status']) for r in runs):
                raise ValueError(f'R{race} #{n}: market history predates a confirmed local start')
            vals = feature_values(horse, current, runs, info['日期'], surf, distance, info['地點'], len(card), clean=clean)
            row = {'date': info['日期'], 'n': n, 'race': race, **vals}
            # Individual leaf scores can be absent in the historical schema; emit empty cells.
            for key in columns:
                if key.startswith('f_') and key not in row: row[key] = float('nan')
            missing = set(columns) - row.keys()
            if missing: raise ValueError(f'missing feature columns: {sorted(missing)}')
            rows.append({k: row[k] for k in columns})
            raw_scores[str(n)] = raw
        races[str(race)] = {'start_utc': start, 'engine_raw': raw_scores}
    if len({r['date'] for r in rows}) != 1: raise ValueError('multiple meeting dates')
    if any(start_time(r['start_utc']) < start_time(races['1']['start_utc']) for r in races.values()):
        raise ValueError('race starts before R1')
    out.mkdir(parents=True, exist_ok=True)
    csvpath, manifest = out / 'prerace.csv', out / 'manifest.json'
    if csvpath.exists() or manifest.exists(): raise FileExistsError('output already exists')
    with csvpath.open('x', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: '' if isinstance(v, float) and math.isnan(v) else v for k, v in row.items()})
    sources = [profile_path, FROZEN, entries_path, *cards.values(), *logic_paths.values()]
    data = {'date': rows[0]['date'], 'meeting': str(meeting), 'races': races, 'prerace_sha256': digest(csvpath),
            'source_sha256': {str(p): digest(p) for p in sources}}
    if clean:
        data.update(feature_version=CLEAN_VERSION, engine=engine,
                    context_sha256=training_context(frozen) if selected else None)
    with manifest.open('x', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write('\n')
    return data



DEFAULT_TRAIN = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/hkjc-tabicl-paper/')
CLOUD = HERE / 'hkjc_tabicl_cloud.py'


def now_utc():
    return dt.datetime.now(dt.timezone.utc)


def start_time(text):
    value = dt.datetime.fromisoformat(text)
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError('race start must include timezone')
    return value


def write_once(path, data, before_publish=None):
    """Publish complete bytes with exclusive link; never replace an existing seal."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.parent / ('.' + uuid.uuid4().hex + '.tmp')
    try:
        with temp.open('x', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, sort_keys=True, allow_nan=False)
            f.write('\n')
            f.flush()
            os.fsync(f.fileno())
        try:
            if before_publish is not None:
                before_publish()
            os.link(temp, path)
            return True
        except FileExistsError:
            return False
    finally:
        temp.unlink(missing_ok=True)


def record_failure(root, ident, race, reason, clock):
    tag = hashlib.sha256(reason.encode()).hexdigest()[:16]
    write_once(root / 'failures' / ident / (race + '-' + tag + '.json'),
               {'reason': reason, 'time': clock().isoformat()})


def softmax(values):
    maximum = max(values)
    e = [math.exp(x - maximum) for x in values]
    total = sum(e)
    return [x / total for x in e]


def remove_withdrawals(seal, withdrawn):
    """Return the two frozen distributions with the same withdrawals removed."""
    withdrawn = {str(n) for n in withdrawn}
    horses = seal['horses']
    if not withdrawn <= set(horses):
        raise ValueError('unknown withdrawn horse')
    remaining = {n: dict(h) for n, h in horses.items() if n not in withdrawn}
    if not remaining:
        raise ValueError('no remaining horses')
    for key in ('engine', 'blend'):
        total = sum(h[key] for h in remaining.values())
        if not math.isfinite(total) or total <= 0:
            raise ValueError('invalid distribution')
        for h in remaining.values():
            h[key] /= total
    return remaining


def copy_verified(source, dest, sha):
    """暫存→核對→原子替換；上次中斷留低嘅壞檔會重抄，唔會永久卡住。"""
    if dest.is_file() and digest(dest) == sha:
        return
    temp = dest.with_name(f'.{dest.name}.{os.getpid()}.tmp')
    try:
        shutil.copyfile(source, temp)
        if digest(temp) != sha:
            raise ValueError(f'upload copy differs: {dest.name}')
        os.replace(temp, dest)
    finally:
        temp.unlink(missing_ok=True)


def training_context(frozen):
    context = json.dumps(frozen['training_sha256'], sort_keys=True, separators=(',', ':')).encode()
    return hashlib.sha256(context).hexdigest()


def paper_root(root, frozen):
    root = Path(root).resolve()
    version = frozen.get('feature_version')
    if version is None:
        return root
    if version != CLEAN_VERSION:
        raise ValueError('unknown frozen F2 feature version')
    return root / 'versions' / version / training_context(frozen)


def submit(meeting, root, train_dir=DEFAULT_TRAIN, queue=None, clock=now_utc, upload_dir=None, timeout=1800):
    import colab_queue
    frozen = json.loads(FROZEN.read_text())
    root = paper_root(root, frozen)
    train_dir = Path(train_dir)
    upload_dir = Path(upload_dir) if upload_dir is not None else train_dir / 'uploads'
    archive_volume = Path('/Volumes/Kelvin Hardisk 1')
    if (archive_volume in upload_dir.parents and not os.path.ismount(archive_volume)) or not train_dir.is_dir() or not upload_dir.parent.is_dir():
        raise FileNotFoundError(f'upload archive offline or unavailable: {upload_dir}')
    paths = [train_dir / f'features_{i}.csv' for i in range(3)]
    for path in paths:
        if not path.is_file():
            raise FileNotFoundError(f'frozen training file unavailable (archive offline?): {path}')
        if digest(path) != frozen['training_sha256'][path.name]:
            raise ValueError(f'training hash mismatch: {path.name}')
    root.mkdir(parents=True, exist_ok=True)
    temp = Path(tempfile.mkdtemp(prefix='.prepare-', dir=root))
    try:
        manifest = prepare(Path(meeting), temp, allow_paper_root=True)
        key = manifest['prerace_sha256']
        manifest_key = digest(temp / 'manifest.json')
        identity = hashlib.sha256((key + manifest_key).encode('ascii')).hexdigest()
        if any(clock() >= start_time(r['start_utc']) for r in manifest['races'].values()):
            raise ValueError('a race has already started')
        if any((root / 'seals' / manifest['date'] / (r + '.json')).exists() for r in manifest['races']):
            raise ValueError('meeting already has a sealed race')
        q = queue or colab_queue.Queue()
        with q.lock():
            for state in colab_queue.STATES:
                for _, job in q.items(state):
                    if job.get('args', {}).get('job_category') == 'hkjc_tabicl_prerace':
                        if job.get('args', {}).get('input_sha256') == key:
                            record_path = root / 'submissions' / (job['id'] + '.json')
                            if not record_path.is_file():
                                other = job['args'].get('manifest_sha256')
                                if isinstance(other, str) and re.fullmatch('[a-f0-9]{64}', other) and other != manifest_key:
                                    continue
                                raise ValueError('identical job already exists in another paper root')
                            record = json.loads(record_path.read_text())
                            if record.get('manifest_sha256') == manifest_key and state != 'failed':
                                return job['id']
            dest = root / 'inputs' / key / manifest_key
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists():
                if digest(dest / 'prerace.csv') != key or digest(dest / 'manifest.json') != digest(temp / 'manifest.json'):
                    raise ValueError('existing input or manifest differs')
            else:
                os.rename(temp, dest)
            upload = upload_dir / key
            upload.mkdir(parents=True, exist_ok=True)
            upload_csv = upload / 'prerace.csv'
            copy_verified(dest / 'prerace.csv', upload_csv, key)
            # 清單唔會上傳，只供隊列核對雜湊；但上傳閘唔接受資料根（WongChoiData）入面嘅路徑，所以放喺上傳資料夾一份副本。
            check_manifest = upload / manifest_key / 'manifest.json'
            check_manifest.parent.mkdir(exist_ok=True)
            copy_verified(dest / 'manifest.json', check_manifest, manifest_key)
            first = manifest['races']['1']['start_utc']
            args = {'script': str(CLOUD), 'input': [*(str(p.resolve()) for p in paths), str(upload_csv)],
                    'job_category': 'hkjc_tabicl_prerace', 'first_race_start': first,
                    'prepare_manifest': str(check_manifest), 'input_sha256': key, 'manifest_sha256': manifest_key,
                    'gpu': 'T4', 'timeout': timeout, 'pip': ['tabicl==2.2.1'],
                    'output': ['/content/pred.csv', '/content/pred_meta.json']}
            ident = 'hkt-' + identity
            if any((p / (ident + '.json')).exists() for p in [q.root / 'failed']):
                ident = 'hkt-' + identity[:48] + '-' + uuid.uuid4().hex[:12]
            record = {'id': ident, 'input_sha256': key, 'manifest_sha256': digest(dest / 'manifest.json'),
                      'frozen_sha256': digest(FROZEN), 'date': manifest['date']}
            record_path = root / 'submissions' / (ident + '.json')
            if record_path.exists() and json.loads(record_path.read_text()) != record:
                raise ValueError('submission record mismatch')
            write_once(record_path, record)
            q.add(args, 'HKJC TabICL paper ' + manifest['date'], 0, 1.0, 1, ident=ident)
            return ident
    finally:
        if temp.exists():
            shutil.rmtree(temp)


def read_predictions(path):
    predictions = {}
    with path.open(encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        if reader.fieldnames != ['race', 'n', 'p']:
            raise ValueError('prediction columns mismatch')
        for row in reader:
            race, n = row['race'], row['n']
            if not race.isdigit() or not n.isdigit() or int(race) < 1 or int(n) < 1:
                raise ValueError('invalid prediction identity')
            race, n = str(int(race)), str(int(n))
            p = float(row['p'])
            if not math.isfinite(p) or not 0 <= p <= 1 or n in predictions.setdefault(race, {}):
                raise ValueError('invalid or duplicate prediction')
            predictions[race][n] = p
    return predictions


@contextmanager
def collect_lock(root):
    root.mkdir(parents=True, exist_ok=True)
    with (root / '.collect.lock').open('a') as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try: yield
        finally: fcntl.flock(f, fcntl.LOCK_UN)


def collect(root, queue=None, clock=now_utc):
    import colab_queue
    root = paper_root(root, json.loads(FROZEN.read_text()))
    q = queue or colab_queue.Queue()
    results = []
    with collect_lock(root):
        jobs = {}
        for state in colab_queue.STATES:
            try:
                items = q.items(state)
            except FileNotFoundError:
                # A running job can move atomically between directories.
                items = []
            for _, job in items:
                jobs[job['id']] = (state, job)
        for record_path in sorted((root / 'submissions').glob('*.json')):
            record = json.loads(record_path.read_text())
            ident = record['id']
            dest = root / 'inputs' / record['input_sha256']
            if (dest / record['manifest_sha256']).is_dir():
                dest = dest / record['manifest_sha256']
            try:
                if digest(FROZEN) != record['frozen_sha256'] or digest(dest / 'manifest.json') != record['manifest_sha256'] or digest(dest / 'prerace.csv') != record['input_sha256']:
                    raise ValueError('input, manifest or frozen hash mismatch')
                manifest = json.loads((dest / 'manifest.json').read_text(), object_pairs_hook=no_duplicates)
                if manifest['prerace_sha256'] != record['input_sha256'] or manifest['date'] != record['date']:
                    raise ValueError('manifest identity mismatch')
                state, job = jobs.get(ident, ('missing', {}))
                preds, error = {}, None
                if state == 'done':
                    outputs = job['attempt_outputs']
                    files = {Path(x.partition(':')[0]).name: Path(x.partition(':')[2]) for x in outputs}
                    if set(files) != {'pred.csv', 'pred_meta.json'}:
                        raise ValueError('queue outputs mismatch')
                    expected_dir = q.root / 'results' / ident / f"attempt-{job['attempt_serial']}"
                    if any(p.parent != expected_dir or p.resolve() != p for p in files.values()):
                        raise ValueError('unsafe output path')
                    meta = json.loads(files['pred_meta.json'].read_text(), object_pairs_hook=no_duplicates)
                    frozen = json.loads(FROZEN.read_text())
                    model_data = {'model': frozen['model'], 'script_sha256': frozen['cloud_sha256'],
                                  'training_sha256': [frozen['training_sha256'][f'features_{i}.csv'] for i in range(3)]}
                    model_hash = hashlib.sha256(json.dumps(model_data, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
                    if any(meta.get(k) != v for k, v in model_data.items()) or meta.get('model_sha256') != model_hash or meta.get('input_sha256') != record['input_sha256'] or meta.get('output_sha256') != digest(files['pred.csv']):
                        raise ValueError('prediction provenance hash mismatch')
                    preds = read_predictions(files['pred.csv'])
                    if set(preds) - set(manifest['races']):
                        raise ValueError('unexpected prediction race')
                elif state in ('failed', 'missing'):
                    error = 'queue ' + state + ': ' + str(job.get('error', 'no job'))
                for race, data in manifest['races'].items():
                    seal = root / 'seals' / manifest['date'] / (race + '.json')
                    if seal.exists():
                        results.append((ident, race, 'sealed'))
                        continue
                    reason = error
                    if clock() >= start_time(data['start_utc']):
                        reason = 'race already started'
                    elif state in ('pending', 'running'):
                        results.append((ident, race, state))
                        continue
                    elif not reason and set(preds.get(race, {})) != set(data['engine_raw']):
                        reason = 'missing or mismatched horses'
                    if reason:
                        record_failure(root, ident, race, reason, clock)
                        results.append((ident, race, reason))
                        continue
                    numbers = sorted(data['engine_raw'], key=int)
                    raw = [float(data['engine_raw'][n]) for n in numbers]
                    if not all(math.isfinite(v) for v in raw):
                        raise ValueError('non-finite engine score')
                    p = [min(1 - 1e-4, max(1e-4, preds[race][n])) for n in numbers]
                    a, b = frozen['blend_weights']
                    engine = softmax([frozen['engine_weight'] * x / 10 for x in raw])
                    blend = softmax([a * x / 10 + b * math.log(y / (1-y)) for x, y in zip(raw, p)])
                    timestamp = clock()
                    if timestamp >= start_time(data['start_utc']):
                        record_failure(root, ident, race, 'race already started', clock)
                        results.append((ident, race, 'race already started'))
                        continue
                    doc = {'date': manifest['date'], 'race': race, 'start_utc': data['start_utc'], 'sealed_at': timestamp.isoformat(),
                           'input_sha256': record['input_sha256'], 'manifest_sha256': record['manifest_sha256'],
                           'prediction_sha256': meta['output_sha256'], 'model_sha256': model_hash,
                           'horses': {n: {'engine': e, 'blend': m, 'tabicl_p': preds[race][n]} for n, e, m in zip(numbers, engine, blend)}}
                    if manifest.get('feature_version'):
                        doc.update(feature_version=manifest['feature_version'], context_sha256=manifest['context_sha256'])
                    def check_start():
                        if clock() >= start_time(data['start_utc']):
                            raise ValueError('race already started')
                    try:
                        write_once(seal, doc, before_publish=check_start)
                    except ValueError as exc:
                        record_failure(root, ident, race, str(exc), clock)
                        results.append((ident, race, str(exc)))
                        continue
                    results.append((ident, race, 'sealed'))
            except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
                reason = f'{type(exc).__name__}: {exc}'
                record_failure(root, ident, '_job', reason, clock)
                results.append((ident, '*', reason))
    return results


def status(root, queue_root=None):
    import codex_delegate
    root = paper_root(root, json.loads(FROZEN.read_text()))
    queue_root = Path(queue_root) if queue_root else codex_delegate.control_root() / 'colab_queue'
    result = {name: [str(p.relative_to(root)) for p in sorted((root / name).rglob('*.json'))]
              for name in ('submissions', 'seals', 'failures')}
    result['queue'] = {}
    for item in result['submissions']:
        ident = Path(item).stem
        states = [state for state in ('pending', 'running', 'done', 'failed')
                  if (queue_root / state / (ident + '.json')).is_file()]
        result['queue'][ident] = states[0] if len(states) == 1 else ('missing' if not states else 'ambiguous')
    return result


def main():
    import codex_delegate
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('prepare')
    p.add_argument('--meeting', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--clean', action='store_true', default=None, help='研究版輸入，獨立於正式 forward')
    for name in ('submit', 'collect', 'status'):
        p = sub.add_parser(name)
        p.add_argument('--root', type=Path, default=codex_delegate.control_root() / 'hkjc_tabicl_paper')
        if name == 'submit':
            p.add_argument('--meeting', type=Path, required=True)
            p.add_argument('--train-dir', type=Path, default=DEFAULT_TRAIN)
            p.add_argument('--upload-dir', type=Path)
    a = parser.parse_args()
    if a.command == 'prepare':
        result = prepare(a.meeting, a.out, clean=a.clean)
    elif a.command == 'submit':
        result = submit(a.meeting, a.root, a.train_dir, upload_dir=a.upload_dir)
    elif a.command == 'collect':
        result = collect(a.root)
    else:
        result = status(a.root)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
