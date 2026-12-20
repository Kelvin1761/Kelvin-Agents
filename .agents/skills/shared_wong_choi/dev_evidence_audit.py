"""Read-only HKJC dev evidence gap audit; never certifies or judges a candidate.

Result filenames are a discovery index, not proof of official completeness.
The historical replay pack is not point-in-time evidence. This report deliberately
keeps both caveats even when every discovered race is matched.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re

import learning_split
import learning_snapshot_observer

MAX_RECORD_CHARS = 2_000_000
HEADER_LIMIT = 65536


def _pack_records(path, split):
    """Stream one record at a time from the known dev-only replay-pack format."""
    decoder = json.JSONDecoder()
    with Path(path).open(encoding='utf-8') as handle:
        header = handle.read(HEADER_LIMIT)
        marker = '"records":['
        pos = header.find(marker)
        if pos < 0:
            raise ValueError('missing bounded records header')
        prefix = header[:pos].rstrip()
        if not prefix.endswith(','):
            raise ValueError('invalid pack header')
        metadata = json.loads(prefix[:-1] + '}')
        if (metadata.get('domain') != 'hkjc' or
                metadata.get('schema') != 'learning-v2-replay-dev-research/v1' or
                metadata.get('split_manifest_sha256') != split['manifest_sha256']):
            raise ValueError('pack is not bound to sealed HKJC dev split')
        buffer = header[pos + len(marker):]
        while True:
            buffer = buffer.lstrip()
            if buffer.startswith(']'):
                tail = buffer[1:] + handle.read(65536)
                if tail.strip() != '}' or handle.read(1):
                    raise ValueError('unexpected pack suffix')
                break
            if buffer.startswith(','):
                buffer = buffer[1:].lstrip()
            # Inspect the identity prefix before decoding any race features or results.
            while len(buffer) < 80:
                chunk = handle.read(65536)
                if not chunk:
                    break
                buffer += chunk
            day_match = re.match(r'^\{\s*"date"\s*:\s*"(\d{4}-\d{2}-\d{2})"', buffer)
            if not day_match or day_match.group(1) not in split['keys']:
                raise ValueError('pack contains non-dev or invalid race identity')
            while True:
                try:
                    row, end = decoder.raw_decode(buffer)
                    break
                except json.JSONDecodeError as exc:
                    if len(buffer) > MAX_RECORD_CHARS:
                        raise ValueError('pack record too large') from exc
                    chunk = handle.read(65536)
                    if not chunk:
                        raise ValueError('truncated pack') from exc
                    buffer += chunk
            if not isinstance(row, dict):
                raise ValueError('invalid pack record')
            yield row
            buffer = buffer[end:]


def _sha(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def audit_hkjc(root, pack_path, results_dir, *, witness_root=None):
    """Reconcile filename-discovered race IDs against sealed dev-only replay IDs."""
    split = learning_split.read_split(root, 'hkjc')
    days = set(split['keys'])
    if not days or set(learning_split.hkjc_dev_dates(days)) != days:
        raise ValueError('invalid HKJC dev dates')
    results_dir = Path(results_dir)
    if not results_dir.is_dir():
        raise FileNotFoundError('HKJC results inventory directory unavailable')
    expected = set()
    for path in results_dir.iterdir():
        match = re.fullmatch(r'(\d{4}-\d{2}-\d{2})_([1-9][0-9]*)\.html\.gz', path.name)
        if match and match.group(1) in days and path.is_file():
            expected.add((match.group(1), int(match.group(2))))
    actual = set()
    for row in _pack_records(pack_path, split):
        day, race = row.get('date'), row.get('race')
        if day not in days or type(race) is not int or race < 1:
            raise ValueError('pack contains non-dev or invalid race identity')
        key = (day, race)
        if key in actual:
            raise ValueError('duplicate race identity')
        actual.add(key)
    if not actual:
        raise ValueError('empty dev pack')
    witness = {'status': 'unavailable', 'hkjc_observations': None, 'earliest_observed_at': None}
    try:
        observations = learning_snapshot_observer.verified_observations(root=witness_root or root)
        stamps = []
        for row in observations:
            if row.get('domain') != 'hkjc' or row.get('event') != 'observe':
                continue
            stamp = datetime.fromisoformat(row['observed_at'].replace('Z', '+00:00'))
            if stamp.tzinfo is None:
                raise ValueError('unzoned observation')
            stamps.append(stamp.astimezone(timezone.utc))
        witness = {'status': 'chain_verified', 'hkjc_observations': len(stamps),
                   'earliest_observed_at': min(stamps).isoformat() if stamps else None}
    except (OSError, ValueError, KeyError, TypeError, learning_snapshot_observer.WitnessOffline) as exc:
        witness['reason'] = type(exc).__name__
    def fmt(values):
        return [{'date': d, 'race': n} for d, n in sorted(values)]
    return {'domain': 'hkjc', 'research_only': True, 'formal_screening_ready': False,
            'split_manifest_sha256': split['manifest_sha256'], 'pack_sha256': _sha(pack_path),
            'dev_dates': len(days), 'result_index_dates': len({d for d, _ in expected}),
            'replay_dates': len({d for d, _ in actual}),
            'result_index_missing_dates': sorted(days - {d for d, _ in expected}),
            'discovered_index_sha256': hashlib.sha256(json.dumps(sorted(expected), separators=(',', ':')).encode()).hexdigest(),
            'discovered_results_races': len(expected),
            'replay_races': len(actual), 'results_absent_from_replay': fmt(expected - actual),
            'replay_absent_from_results': fmt(actual - expected), 'witness': witness,
            'verified_prerace_races': 0, 'unverified_prerace_races': len(actual),
            'limitations': ['result filenames are discovery only; coverage and contents are not verified',
                            'historical replay records are not sealed prerace snapshots',
                            'witness observations not matched to race, tip and snapshot bytes',
                            'no formal decision, model change or holdout access']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('root', 'pack', 'results-dir', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    args = parser.parse_args()
    report = audit_hkjc(args.root, args.pack, args.results_dir)
    args.output.write_text(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({k: v for k, v in report.items() if not isinstance(v, (list, dict))}))


if __name__ == '__main__':
    main()
