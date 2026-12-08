#!/usr/bin/env python3
"""Freeze date-only development splits without opening meeting data."""
from __future__ import annotations

import argparse
import csv
import fcntl
from contextlib import contextmanager
from datetime import date, datetime, timezone
import hashlib
import inspect
import importlib.util
import re
import json
import os
import sqlite3
from pathlib import Path
import sys
import tempfile

_AU_SCRIPTS = Path(__file__).resolve().parents[1] / 'au_racing' / 'au_wong_choi_auto' / 'scripts'
sys.path.insert(0, str(_AU_SCRIPTS))
from au_eval import HOLDOUT, date_partitions  # noqa: E402
from au_dump_engine_leaves import MIN_LOADED_RUNNERS  # noqa: E402

_SHARED_RACING = Path(__file__).resolve().parents[1] / "shared_racing" / "scripts"
sys.path.insert(0, str(_SHARED_RACING))
import corpus_paths  # noqa: E402


def _dates(meeting_dirs):
    dates = set()
    for path in meeting_dirs:
        prefix = Path(path).name[:10]
        try:
            parsed = date.fromisoformat(prefix)
        except ValueError:
            continue
        if parsed.isoformat() == prefix:
            dates.add(prefix)
    return sorted(dates)


def au_dev_dates(meeting_dirs):
    dates = [day for day in _dates(meeting_dirs) if day >= '2026-08-05']
    indexes, _ = date_partitions([{'date': day} for day in dates])
    return [dates[i] for i in indexes]


def hkjc_dev_dates(meeting_dirs):
    return [d for d in _dates(meeting_dirs) if '2020-09-01' <= d <= '2024-07-31']



_HKJC_VOLUME = Path('/Volumes/Kelvin Hardisk 1')
_HKJC_ROOT = _HKJC_VOLUME / 'WongChoi-Archive/hkjc-history/replay_all'


def _eligibility_logic(path):
    """Stream JSON, retaining only fields used by the official matching rule."""
    def wanted(parts):
        if not parts:
            return True
        if parts[0] == 'race_analysis':
            return len(parts) == 1 or (len(parts) == 2 and parts[1] in
                    ('race_number', 'venue', 'meeting_intelligence', 'track_profile')) or (
                    len(parts) == 3 and parts[1] in ('meeting_intelligence', 'track_profile') and parts[2] == 'venue')
        if parts[0] == 'horses':
            return len(parts) <= 2 or (len(parts) == 3 and parts[2] in ('horse_name', 'name', '_data')) or (
                    len(parts) == 4 and parts[2:] == ('_data', 'facts_section'))
        return False

    with path.open(encoding='utf-8') as stream:
        def char():
            return stream.read(1)
        def string(keep):
            buf = ['"'] if keep else None
            escaped = False
            while True:
                c = char()
                if not c:
                    raise ValueError('unterminated JSON string')
                if keep:
                    buf.append(c)
                if c == '"' and not escaped:
                    break
                if c == '\\' and not escaped:
                    escaped = True
                else:
                    escaped = False
            return json.loads(''.join(buf)) if keep else None
        def whitespace():
            c = char()
            while c and c.isspace():
                c = char()
            return c
        def value(c, parts, keep):
            if c == '"':
                return string(keep), None
            if c in ('{', '['):
                obj = {} if c == '{' else []
                end = '}' if c == '{' else ']'
                c = whitespace()
                while c != end:
                    if not c:
                        raise ValueError('unterminated JSON container')
                    if end == '}':
                        if c != '"':
                            raise ValueError('invalid JSON object')
                        key = string(keep)
                        if whitespace() != ':':
                            raise ValueError('invalid JSON object separator')
                        child = parts + (key,) if keep else ()
                        retain = keep and wanted(child)
                        result, _ = value(whitespace(), child, retain)
                        if retain:
                            obj[key] = result
                    else:
                        result, _ = value(c, (), False)
                    c = whitespace()
                    if c == ',':
                        c = whitespace()
                    elif c != end:
                        raise ValueError('invalid JSON container separator')
                return obj if keep else None, None
            token = [] if keep else None
            while c and c not in ',}]' and not c.isspace():
                if keep:
                    token.append(c)
                c = char()
            if c:
                stream.seek(stream.tell() - 1)
            return json.loads(''.join(token)) if keep else None, None
        result, _ = value(whitespace(), (), True)
        return result


def contract_dates(domain, root, *, win=None):
    """Read HKJC replay dates or enumerate AU directory names."""
    root = Path(root)
    if domain == 'hkjc':
        if win is None:
            path = _REPO / '.agents/skills/hkjc_racing/hkjc_reflector/scripts/hkjc_replay_compare_v5.py'
            spec = importlib.util.spec_from_file_location('learning_hkjc_split_ruler', path)
            ruler = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(ruler)
            win = ruler.WIN['dev']
        if (root == _HKJC_VOLUME or _HKJC_VOLUME in root.parents) and not os.path.ismount(_HKJC_VOLUME):
            raise OSError(f'HKJC external volume is not mounted: {_HKJC_VOLUME}')
        try:
            with os.scandir(root) as entries:
                names = [entry.name for entry in entries
                         if entry.is_dir(follow_symlinks=False) and re.fullmatch(r'\d{4}-\d{2}-\d{2}_.+', entry.name)]
        except OSError as exc:
            raise OSError(f'cannot scan HKJC meeting root {root}: {exc}') from exc
        keys = [day for day in hkjc_dev_dates(names) if win[0] <= day <= win[1]]
        return keys, {'split_version': 'replay-directory-date-v1', 'source_root': str(root.absolute()),
                      'date_index_sha256': _keys_hash(keys), 'source_function_sha256': _SOURCE_HASHES[domain],
                      'dev_date_count': len(keys)}
    if domain != 'au':
        raise ValueError('unsupported racing domain')
    from au_archive_calibrator import (detect_meeting_date,
        detect_meeting_track, parse_int, choose_track_rows, normalize_horse_name,
        get_true_horse_name, load_historical_results)
    results = load_historical_results(root / 'AU_Historical_Raw_Race_Results.csv', eligibility_only=True)
    dates = set()
    for meeting in sorted(corpus_paths.meeting_dirs(root)):
        day = detect_meeting_date(meeting)
        if not day or day < '2026-08-05':
            continue
        files = sorted(meeting.glob('Race_*_Logic.json'),
                       key=lambda p: parse_int(p.stem.split('_')[1], 999))
        if not files:
            continue
        sample = _eligibility_logic(files[0])
        track = detect_meeting_track(meeting, sample)
        if not track:
            continue
        for path in files:
            logic = _eligibility_logic(path)
            number = parse_int(logic.get('race_analysis', {}).get('race_number')) or parse_int(path.stem.split('_')[1])
            rows = choose_track_rows(results.get((day, number), []), track)
            names = {normalize_horse_name(row['horse_slug']) for row in rows}
            if sum(normalize_horse_name(get_true_horse_name(horse)) in names
                   for horse in logic.get('horses', {}).values()) >= MIN_LOADED_RUNNERS:
                dates.add(day)
                break
    dates = sorted(dates)
    keys = au_dev_dates(dates)
    return keys, {'split_version': 'official-race-date-v1',
                  'source_roots': [str(p) for p in corpus_paths.corpus_roots(root)],
                  'source_function_sha256': _SOURCE_HASHES[domain],
                  'clean_from': '2026-08-05',
                  'eligibility_read': 'minimal fields for official loader rule; holdout content not retained',
                  'date_index_sha256': _keys_hash(keys),
                  'dev_date_count': len(keys)}

_SOURCE_HASHES = {domain: hashlib.sha256((inspect.getsource(contract_dates) + inspect.getsource(_eligibility_logic) + inspect.getsource(_dates)
    + inspect.getsource(fn) + (inspect.getsource(date_partitions) if domain == 'au' else '')).encode()).hexdigest()
    for domain, fn in (('au', au_dev_dates), ('hkjc', hkjc_dev_dates))}

_CUTOFF = '2026-12-01'
_REPO = Path(__file__).resolve().parents[3]


def _dev_day(value):
    try:
        return isinstance(value, str) and date.fromisoformat(value).isoformat() == value and value < _CUTOFF
    except ValueError:
        return False


def _settled_before(value, cutoff):
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return stamp.tzinfo is not None and stamp <= cutoff
    except (AttributeError, TypeError, ValueError):
        return False


def nba_dev_ids(records, cutoff):
    keys = set()
    for row in records:
        day = row.get('day')
        if not _dev_day(day) or row.get('state') not in ('won', 'lost') or not _settled_before(row.get('settled_at'), cutoff):
            continue
        identity = row.get('id')
        if identity is None or identity == '':
            legs = row.get('legs') or []
            leg = legs[0] if len(legs) == 1 else row
            fields = (day, row.get('game_tag'), leg.get('player'), leg.get('market'),
                      leg.get('ou_line', leg.get('line')), leg.get('side'))
            if any(v is None or v == '' or '|' in str(v) for v in fields):
                raise ValueError('missing or ambiguous NBA identity')
            identity = '|'.join(map(str, fields))
        keys.add(str(identity))
    return sorted(keys)


def tennis_dev_ids(rows, cutoff):
    return sorted({str(row['id']) for row in rows
                   if _dev_day(row.get('match_date'))
                   and _settled_before(row.get('settled_at'), cutoff)
                   and row.get('result_status') in ('WON', 'LOST')
                   and row.get('id') is not None})


def _tennis_rows(path):
    # SQL restricts the returned data to development dates before it leaves SQLite.
    uri = Path(path).resolve().as_uri() + '?mode=ro'
    with sqlite3.connect(uri, uri=True) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute(
            "SELECT f.id, f.match_date, p.result_status, p.settled_at FROM featured_picks f "
            "JOIN prop_tracker p ON p.id = f.prop_id "
            "WHERE f.match_date < ? AND p.result_status IN ('WON', 'LOST')", (_CUTOFF,))]


def _nba_records(cutoff=None):
    # Reuse tracking's publication/settlement rules, restricted before opening a day.
    sys.path.insert(0, str(_REPO / 'Horse_Racing_Dashboard'))
    from backend.services import nba_tracking as tracking
    from backend.services.multisport_exporter import nba_report_sidecar
    folders = {}
    for root in tracking._tracking_roots(_REPO):
        for folder in Path(root).glob('????-??-?? NBA Analysis*'):
            day = folder.name[:10]
            if _dev_day(day) and day >= tracking.FEATURED_START_DATE:
                folders.setdefault(day, []).append(folder)
    ledger = Path(os.environ.get('WONGCHOI_NBA_MARKET_LEDGER_ROOT') or
                  Path.home() / 'WongChoiData' / 'NBA_Market_Eval')
    records = []
    for day, sources in sorted(folders.items()):
        actuals, excluded = {}, set()
        try:
            with (ledger / 'ledger' / f'{day}.jsonl').open(encoding='utf-8') as stream:
                for line in stream:
                    row = json.loads(line)
                    if row.get('target_date') != day:
                        continue
                    if row.get('row_type') == 'no_prediction':
                        excluded.add(row.get('game_tag'))
                    elif (row.get('row_type') == 'settlement' and row.get('outcome') in {'hit', 'miss', 'void'}
                          and tracking._verified_settlement(row)
                          and (cutoff is None or _settled_before(row.get('settled_at'), cutoff))):
                        actuals.setdefault(tracking._key(row.get('game_tag'), row)[:3], row)
        except FileNotFoundError:
            continue
        if None in excluded:
            continue
        publications = []
        for folder in sources:
            publications.extend(tracking.verified_published_reports(folder, day, tracking._firewall(), all_publications=True))
        seen, picks = set(), []
        for tag, report, odds_path, published in sorted(
                publications, key=lambda r: (datetime.fromisoformat(r[3].replace('Z', '+00:00')), str(r[1]))):
            if tag in excluded or tag in seen:
                continue
            sidecar = json.loads(Path(str(report) + '.market_legs.json').read_text())
            odds = json.loads(odds_path.read_text())
            if nba_report_sidecar(report):
                seen.add(tag)
                picks.extend((pick, tag, report, odds, published) for pick in sidecar.get('featured') or []
                             if tracking._valid_pick(pick))
        records.extend(tracking._featured_records(day, picks, actuals, sources))
    return records


def _tennis_db():
    pointer = Path.home() / '.wongchoi_tennis_db'
    if pointer.exists():
        return Path(pointer.read_text(encoding='utf-8').strip()).expanduser()
    return _REPO / 'tennis-wong-choi' / 'tennis_wc.db'


def _path(control_root, domain, version=None):
    if domain not in ('au', 'hkjc', 'nba', 'tennis'):
        raise ValueError('unsupported domain')
    if version is not None and (type(version) is not int or version != 1):
        raise ValueError('rotation not supported yet')
    suffix = ''
    return _reject_symlinks(Path(control_root) / 'learning' / 'splits' / f'{domain}{suffix}.json')


def _keys_hash(keys):
    return hashlib.sha256(json.dumps(keys, ensure_ascii=False, separators=(',', ':')).encode('utf-8')).hexdigest()


def _manifest_hash(manifest):
    content = {k: v for k, v in manifest.items() if k != "manifest_sha256"}
    return hashlib.sha256(json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _reject_symlinks(path):
    path = Path(path)
    if ".." in path.parts:
        raise OSError("split path traversal rejected")
    path = Path(os.path.abspath(path))
    for part in reversed((path, *path.parents)):
        if part.is_symlink():
            raise OSError("split path symlink rejected")
    return path


def _exempt_proposals(control_root, domain):
    """Inventory valid sealed proposals already present at split freeze."""
    root = _reject_symlinks(Path(control_root) / 'learning' / 'proposals')
    digests = set()
    for path in root.glob('*/' + domain + '/*.json'):
        _reject_symlinks(path)
        seal = path.with_suffix('.sha256')
        _reject_symlinks(seal)
        try:
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), 'rb') as f:
                raw = f.read()
            with os.fdopen(os.open(seal, os.O_RDONLY | os.O_NOFOLLOW), encoding='ascii') as f:
                sealed = f.read().strip()
        except FileNotFoundError:
            continue
        digest = hashlib.sha256(raw).hexdigest()
        if sealed != digest:
            raise ValueError('proposal seal mismatch during freeze')
        digests.add(digest)
    return sorted(digests)


def optional_split(control_root, domain):
    target = _path(control_root, domain)
    _reject_symlinks(target)
    if (not os.path.lexists(target) and not os.path.lexists(target.with_suffix('.sha256'))
            and not any(target.parent.glob(domain + '.v*.json'))
            and not any(target.parent.glob(domain + '.v*.sha256'))):
        return None
    return read_split(control_root, domain)


@contextmanager
def _split_lock(target):
    target.parent.mkdir(parents=True, exist_ok=True)
    lock = _reject_symlinks(target.parent / '.split.lock')
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def freeze_split(control_root, domain, keys, rule, source_summary, *, generated_at=None, new_version=False):
    if new_version:
        raise ValueError('rotation not supported yet')
    target = _path(control_root, domain)
    with _split_lock(target):
        return _freeze_locked(control_root, domain, keys, rule, source_summary, generated_at=generated_at)


def _freeze_locked(control_root, domain, keys, rule, source_summary, *, generated_at=None):
    target = _path(control_root, domain)
    sorted_keys = sorted(keys)
    if os.path.lexists(target.with_suffix('.sha256')):
        existing = read_split(control_root, domain)
        if (existing['keys'] == sorted_keys and existing['rule'] == rule
                and existing['source_summary'] == source_summary):
            return existing
        raise FileExistsError('split differs; rotation not supported yet')
    if os.path.lexists(target):
        _reject_symlinks(target).unlink()
    manifest = {'domain': domain, 'rule': rule, 'keys': sorted_keys,
                'keys_sha256': _keys_hash(sorted_keys),
                'generator_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                'generated_at': (generated_at or datetime.now(timezone.utc)).isoformat(),
                'source_summary': source_summary,
                'exempt_proposals': _exempt_proposals(control_root, domain)}
    _reject_symlinks(target)
    manifest['manifest_sha256'] = _manifest_hash(manifest)
    target.parent.mkdir(parents=True, exist_ok=True)
    _reject_symlinks(target)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=target.parent, delete=False) as f:
            tmp = f.name
            json.dump(manifest, f, ensure_ascii=False, indent=2)
            f.write('\n')
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, target)
        tmp = None
        directory_fd = os.open(target.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
        seal = target.with_suffix('.sha256')
        _reject_symlinks(seal)
        with tempfile.NamedTemporaryFile(mode='w', encoding='ascii', dir=target.parent, delete=False) as f:
            tmp = f.name
            f.write(hashlib.sha256(target.read_bytes()).hexdigest() + '\n')
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, seal)
        tmp = None
        directory_fd = os.open(target.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if tmp is not None:
            os.unlink(tmp)
    return manifest


def read_split(control_root, domain, *, version=None):
    return _read_split_file(control_root, domain, version)


def _read_split_file(control_root, domain, version):
    target = _path(control_root, domain, version)
    _reject_symlinks(target)
    fd = os.open(target, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, 'rb') as f:
        raw = f.read()
    seal = target.with_suffix('.sha256')
    _reject_symlinks(seal)
    try:
        fd = os.open(seal, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError as exc:
        raise ValueError('split manifest seal missing') from exc
    with os.fdopen(fd, encoding='ascii') as f:
        if f.read().strip() != hashlib.sha256(raw).hexdigest():
            raise ValueError('split manifest seal mismatch')
    manifest = json.loads(raw)
    if not isinstance(manifest, dict):
        raise ValueError('invalid split manifest')
    for field in ('rule', 'generated_at', 'source_summary'):
        if field not in manifest:
            raise ValueError('missing split manifest field: ' + field)
    if manifest.get('manifest_sha256') != _manifest_hash(manifest):
        raise ValueError('split manifest digest mismatch')
    exempt = manifest.get('exempt_proposals', [])
    if (not isinstance(exempt, list) or exempt != sorted(set(exempt))
            or any(not isinstance(x, str) or len(x) != 64 or any(c not in '0123456789abcdef' for c in x) for x in exempt)):
        raise ValueError('invalid exempt proposals')
    keys = manifest['keys']
    if (manifest['domain'] != domain or not isinstance(keys, list)
            or not all(isinstance(key, str) for key in keys)
            or keys != sorted(keys) or manifest['keys_sha256'] != _keys_hash(keys)
            or not isinstance(manifest['generator_sha256'], str)
            or len(manifest['generator_sha256']) != 64
            or any(c not in '0123456789abcdef' for c in manifest['generator_sha256'])):
        raise ValueError('invalid split manifest')
    return manifest



def _valid_day(day):
    try:
        return date.fromisoformat(day).isoformat() == day
    except (TypeError, ValueError):
        return False


def valid_au_meeting(name, day):
    return (isinstance(name, str) and isinstance(day, str) and _valid_day(day)
            and name.startswith(day) and '/' not in name and '\\' not in name
            and '..' not in name and name not in ('.', '..'))


def _record_key(record, domain, manifest):
    if domain == 'au' and not valid_au_meeting(record.get('meeting'), record.get('date')):
        return None
    if domain in ('au', 'hkjc'):
        return record.get('date')
    cutoff = datetime.fromisoformat(manifest.get('source_summary', {}).get('settlement_cutoff', manifest['generated_at']).replace('Z', '+00:00'))
    if cutoff.tzinfo is None:
        raise ValueError('invalid settlement cutoff')
    ids = (nba_dev_ids if domain == 'nba' else tennis_dev_ids)([record], cutoff)
    return ids[0] if ids else None


def split_version(control_root, domain, manifest):
    if read_split(control_root, domain, version=1)['manifest_sha256'] != manifest['manifest_sha256']:
        raise ValueError('split manifest mismatch')
    return 1


def dev_path(control_root, domain, version):
    suffix = '' if version == 1 else f'.v{version}'
    return _path(control_root, domain).with_name(domain + suffix + '.dev.json')


def export_dev(control_root, domain, raw_bytes):
    """Seal a write-once JSON array containing only frozen development keys."""
    manifest = read_split(control_root, domain)
    if domain == 'au':
        records = json.loads(raw_bytes)['races']
    else:
        records = [json.loads(line) for line in raw_bytes.decode('utf-8').splitlines() if line.strip()]
    keys = set(manifest['keys'])
    selected = [row for row in records if _record_key(row, domain, manifest) in keys]
    if not selected:
        raise ValueError('empty dev corpus')
    raw = json.dumps(selected, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
    digest = hashlib.sha256(raw).hexdigest()
    target = dev_path(control_root, domain, split_version(control_root, domain, manifest))
    seal = target.with_suffix('.sha256')
    _reject_symlinks(target)
    _reject_symlinks(seal)
    target.parent.mkdir(parents=True, exist_ok=True)
    with _split_lock(target):
        if os.path.lexists(seal):
            raise FileExistsError('dev corpus already sealed')
        if os.path.lexists(target):
            _reject_symlinks(target).unlink()
        _atomic_publish(target, raw, digest)
    return digest


def _atomic_publish(target, raw, digest):
    for path, data in ((target, raw), (target.with_suffix('.sha256'), (digest + '\n').encode('ascii'))):
        _reject_symlinks(path)
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(mode='wb', dir=target.parent, delete=False) as f:
                tmp = f.name
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
            tmp = None
            fd = os.open(target.parent, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            if tmp is not None:
                os.unlink(tmp)


def read_dev(control_root, domain, *, with_digest=False, version=None):
    """Read and verify the sealed dev-only record array."""
    manifest = read_split(control_root, domain, version=version)
    target = dev_path(control_root, domain, split_version(control_root, domain, manifest))
    seal = target.with_suffix('.sha256')
    _reject_symlinks(target)
    _reject_symlinks(seal)
    with os.fdopen(os.open(target, os.O_RDONLY | os.O_NOFOLLOW), 'rb') as f:
        raw = f.read()
    with os.fdopen(os.open(seal, os.O_RDONLY | os.O_NOFOLLOW), encoding='ascii') as f:
        if f.read().strip() != hashlib.sha256(raw).hexdigest():
            raise ValueError('dev corpus seal mismatch')
    records = json.loads(raw)
    keys = set(manifest['keys'])
    if not isinstance(records, list) or not records or any(not isinstance(r, dict) or _record_key(r, domain, manifest) not in keys for r in records):
        raise ValueError('invalid dev corpus')
    return (records, hashlib.sha256(raw).hexdigest()) if with_digest else records


def dev_baseline(records, domain):
    """Encode dev records in the baseline format consumed by existing runners."""
    if domain == 'au':
        return json.dumps({'races': records}, ensure_ascii=False, sort_keys=True).encode()
    return ''.join(json.dumps(row, ensure_ascii=False, sort_keys=True) + '\n' for row in records).encode()

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    freeze = sub.add_parser('freeze')
    freeze.add_argument('--domain', choices=('au', 'hkjc', 'nba', 'tennis'), required=True)
    freeze.add_argument('--control-root', type=Path, required=True)
    source = freeze.add_mutually_exclusive_group()
    source.add_argument('--source-control-root', type=Path, help='control root containing the sealed official split')
    source.add_argument('--from-contract', action='store_true')
    freeze.add_argument('--meeting-root', type=Path, default=_HKJC_ROOT, help='HKJC replay meeting directory')
    freeze.add_argument('--cutoff-utc', help='explicit timezone-aware ISO settlement cutoff')
    freeze.add_argument('--new-version', action='store_true')
    freeze.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    if args.new_version:
        parser.error('rotation not supported yet')
    if args.domain in ('nba', 'tennis'):
        if not args.cutoff_utc and not args.dry_run:
            parser.error('--cutoff-utc is required for sports freezes')
        try:
            cutoff = (datetime.fromisoformat(args.cutoff_utc.replace('Z', '+00:00'))
                      if args.cutoff_utc else datetime(2026, 12, 1, tzinfo=timezone.utc))
            if cutoff.tzinfo is None or cutoff.utcoffset() is None:
                raise ValueError('cutoff must include a timezone')
            cutoff = cutoff.astimezone(timezone.utc)
            rows = _nba_records(cutoff) if args.domain == 'nba' else _tennis_rows(_tennis_db())
            keys = (nba_dev_ids if args.domain == 'nba' else tennis_dev_ids)(rows, cutoff)
            if not keys:
                raise ValueError('no eligible records')
        except (OSError, ValueError, TypeError, KeyError, sqlite3.Error, ImportError) as exc:
            print(f'power_profile_missing: {exc}', file=sys.stderr)
            return 1
        print(f'{args.domain}: {len(keys)} dev ids')
        if not args.dry_run:
            freeze_split(args.control_root, args.domain, keys,
                         'settled non-void picks; date before 2026-12-01',
                         {'source': 'nba_tracking' if args.domain == 'nba' else 'featured_picks',
                          'settlement_cutoff': cutoff.isoformat()}, generated_at=cutoff, new_version=args.new_version)
        return 0
    if args.from_contract:
        try:
            sys.path.insert(0, str(_REPO))
            import wongchoi_paths
            root = wongchoi_paths.AU_RACING if args.domain == 'au' else args.meeting_root
            keys, summary = contract_dates(args.domain, root)
            if not keys:
                raise ValueError('no development dates')
        except (OSError, ValueError, ImportError) as exc:
            print(f'power_profile_missing: {exc}', file=sys.stderr)
            return 1
        print(f'{args.domain}: {len(keys)} dev dates')
        if not args.dry_run:
            freeze_split(args.control_root, args.domain, keys, summary['split_version'], summary,
                         new_version=args.new_version)
        return 0
    if args.source_control_root is None:
        parser.error('--source-control-root is required for au and hkjc')
    official = read_split(args.source_control_root, args.domain)
    keys = official['keys']
    try:
        valid_dates = all(date.fromisoformat(k).isoformat() == k for k in keys)
    except (TypeError, ValueError):
        valid_dates = False
    if not keys or not valid_dates:
        raise ValueError('invalid official development date index')
    if args.domain == 'hkjc' and any(not '2020-09-01' <= k <= '2024-07-31' for k in keys):
        raise ValueError('HKJC key outside development window')
    print(f'{args.domain}: {len(keys)} dev dates')
    if not args.dry_run:
        freeze_split(args.control_root, args.domain, keys, 'official sealed split keys',
                     {'source_manifest_sha256': official['manifest_sha256']}, new_version=args.new_version)
    return 0


if __name__ == '__main__':
    sys.exit(main())
