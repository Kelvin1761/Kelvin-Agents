"""Offline NBA early-dev coverage audit, descriptive only; no verdict or model access.

This accepts only the legacy pre-2026-10-29 pack, before all registered NBA
holdout dates. The pack is eligible settled model legs, not the full dev universe.
"""
from collections import defaultdict
from datetime import date, datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re

import learning_split
from learning_chain import Chain

EARLIEST_ALLOWED = date(2026, 10, 16)
LATEST_ALLOWED = date(2026, 10, 28)
MAX_FILE = 20 * 1024 * 1024
MAX_LINE = 16384


def _stamp(value):
    stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if stamp.tzinfo is None:
        raise ValueError('unzoned timestamp')
    return stamp


def _read_legs(path, expected_hash, allowed_end, as_of):
    """Read only the date prefix before reading/decoding the remainder of a row."""
    digest = hashlib.sha256()
    days = defaultdict(lambda: {'legs': 0, 'outcomes': 0, 'sum_p': 0.0, 'sum_y': 0, 'sum_brier': 0.0})
    markets = defaultdict(lambda: {'legs': 0, 'sum_p': 0.0, 'sum_y': 0, 'sum_brier': 0.0})
    games, identities = set(), set()
    with path.open('rb') as src:
        while True:
            prefix = b''
            match = None
            while len(prefix) < 128:
                char = src.read(1)
                if not char:
                    break
                prefix += char
                match = re.fullmatch(rb'\s*\{\s*"target_date"\s*:\s*"(\d{4}-\d{2}-\d{2})"', prefix)
                if match or char == b'\n':
                    break
            if not prefix:
                break
            if not match:
                raise ValueError('row must begin with dev target_date')
            day = date.fromisoformat(match.group(1).decode('ascii'))
            if day < EARLIEST_ALLOWED or day > allowed_end or day > LATEST_ALLOWED or day > as_of.date():
                raise ValueError('non-dev date: stopped before decoding row')
            rest = src.readline(MAX_LINE + 1)
            if len(prefix) + len(rest) > MAX_LINE or not rest.endswith(b'\n'):
                raise ValueError('invalid or oversized row')
            raw = prefix + rest
            digest.update(raw)
            row = json.loads(raw)
            if row.get('target_date') != day.isoformat():
                raise ValueError('date mismatch')
            market = row.get('market')
            p, y, actual, line = row.get('p_final'), row.get('y'), row.get('actual'), row.get('line')
            if (market not in ('pts', 'reb', 'ast', 'fg3m') or row.get('side') not in ('over', 'under') or
                    type(y) is not int or y not in (0, 1) or any(type(v) not in (int, float) or not math.isfinite(v) for v in (p, actual, line)) or
                    not 0 < p < 1 or actual == line or int(actual > line if row['side'] == 'over' else actual < line) != y):
                raise ValueError('invalid or inconsistent settled leg')
            if not row.get('game_tag') or not row.get('player'):
                raise ValueError('missing game or player identity')
            key = (day.isoformat(), row['game_tag'], row['player'], market, line, row['side'])
            if key in identities:
                raise ValueError('duplicate leg identity')
            identities.add(key)
            games.add((day.isoformat(), row['game_tag']))
            for bucket in (days[day.isoformat()], markets[market]):
                bucket['legs'] += 1
                bucket['sum_p'] += p
                bucket['sum_y'] += y
                bucket['sum_brier'] += (p - y) ** 2
    if digest.hexdigest() != expected_hash:
        raise ValueError('dev pack SHA mismatch')
    def render(source):
        return {key: {'legs': value['legs'], 'mean_probability': round(value['sum_p'] / value['legs'], 5),
                      'hit_rate': round(value['sum_y'] / value['legs'], 5),
                      'brier_descriptive': round(value['sum_brier'] / value['legs'], 5)}
                for key, value in sorted(source.items())}
    return {'legs': len(identities), 'game_tags': len(games), 'days': len(days),
            'by_day': render(days), 'by_market': render(markets)}


def run(control_root, pack_root, output_root, *, as_of=None):
    as_of = as_of or datetime.now(timezone.utc)
    if as_of.tzinfo is None or as_of > datetime.now(timezone.utc):
        raise ValueError('invalid as-of')
    pack_root = Path(pack_root)
    manifest_path = pack_root / 'pack_manifest.json'
    manifest_stat = manifest_path.stat()
    if manifest_stat.st_size > 65536:
        raise ValueError('manifest too large')
    if manifest_stat.st_mtime > as_of.timestamp():
        raise ValueError('manifest modified after as-of')
    raw = manifest_path.read_bytes()
    manifest = json.loads(raw)
    end = date.fromisoformat(manifest['dev_end'])
    if end < EARLIEST_ALLOWED or end > LATEST_ALLOWED or end > as_of.date():
        raise ValueError('pack extends beyond permitted early-dev boundary')
    source = pack_root / 'dev_legs.jsonl'
    info = manifest['files']['dev_legs.jsonl']
    digest = info['sha256']
    source_stat = source.stat()
    if source_stat.st_mtime > as_of.timestamp():
        raise ValueError('pack modified after as-of')
    if (not re.fullmatch('[0-9a-f]{64}', digest) or source_stat.st_size != info['bytes'] or
            info['bytes'] > MAX_FILE):
        raise ValueError('invalid pack metadata or size')
    split = learning_split.read_split(control_root, 'nba')
    # This split contains selected pick IDs; it does not represent all games.
    frozen_days = {key.split(':')[1] for key in split['keys'] if key.startswith('nba:') and len(key.split(':')) > 1}
    result = _read_legs(source, digest, end, as_of)
    if result['legs'] != manifest['legs']['legs']:
        raise ValueError('pack leg count mismatch')
    result.update({'version': 1, 'status': 'descriptive_incomplete_dev', 'research_only': True,
                   'formal_screening_ready': False, 'dev_end': end.isoformat(),
                   'manifest_sha256': hashlib.sha256(raw).hexdigest(), 'legs_sha256': digest,
                   'algorithm_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                   'frozen_split_sha256': split['manifest_sha256'], 'frozen_split_days': len(frozen_days),
                   'overlap_with_frozen_split_days': len(frozen_days & set(result['by_day'])),
                   'source': 'legacy nba-stat-sweep early dev filtered settled model legs',
                   'limitations': ['filtered settled model legs only; no full-game or full-dev denominator',
                                   'snapshot witness and point-in-time provenance not independently verified',
                                   'descriptive rates only; correlated legs, no significance or model verdict',
                                   'manifest digest proves byte integrity, not authenticity; file mtime is not proof of historical availability'],
                   'next_step': '建立全歷史 ESPN game ID 清單，逐場對封存賽前快照、結果與凍結 dev 清單。'})
    chain = Chain(output_root, 'research_nba_coverage')
    with chain.locked():
        rows = chain.verify()
        key = (result['manifest_sha256'], result['legs_sha256'], result['frozen_split_sha256'], result['algorithm_sha256'])
        old = next((row for row in rows if (row.get('manifest_sha256'), row.get('legs_sha256'), row.get('frozen_split_sha256'), row.get('algorithm_sha256')) == key), None)
        if old:
            if _stamp(old['recorded_at']) > as_of:
                raise ValueError('cached result is newer than as-of')
            return {k: v for k, v in old.items() if k not in ('seq', 'hash', 'prev_hash', 'recorded_at')}
        chain.append(rows, {**result, 'recorded_at': as_of.astimezone(timezone.utc).isoformat()})
    return result
