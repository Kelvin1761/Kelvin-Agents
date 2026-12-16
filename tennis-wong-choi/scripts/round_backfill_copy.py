"""Repair rounds from linked fixture evidence on a disposable scratch DB only."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from tennis_wc.sources.sportsbet_fixture_mapping import sportsbet_round_label


def backfill(conn, start, end):
    """Only unambiguous evidence tied to the same fixture; never infer a draw."""
    conn.row_factory = sqlite3.Row
    changes = []
    matches = conn.execute('SELECT id, source_provider, market_event_id, round FROM matches WHERE match_date BETWEEN ? AND ?', (start, end)).fetchall()
    for match in matches:
        candidates = set()
        for obs in conn.execute("SELECT source_provider, fixture_json, raw_response_id FROM fixture_observations WHERE match_id=? AND observation_kind IN ('CREATED','REFRESH')", (match['id'],)):
            try:
                fixture = json.loads(obs['fixture_json'])
                if obs['source_provider'] != 'sportsbet':
                    label = sportsbet_round_label(fixture.get('round'))
                    if label:
                        candidates.add(label)
                if obs['source_provider'] == 'sportsbet' and obs['raw_response_id']:
                    raw = conn.execute('SELECT response_json FROM raw_api_responses WHERE id=? AND provider_name=?', (obs['raw_response_id'], 'sportsbet')).fetchone()
                    if raw:
                        payload = json.loads(raw[0])
                        if isinstance(payload, list):
                            for item in payload:
                                if isinstance(item, dict) and str(item.get('event_id')) == str(match['market_event_id']):
                                    label = sportsbet_round_label(item.get('round'), item.get('event_name'), item.get('name'))
                                    if label:
                                        candidates.add(label)
            except (TypeError, ValueError):
                continue
        old = str(match['round'] or '').strip()
        if len(candidates) != 1:
            continue
        new = next(iter(candidates))
        if old.upper() in ('', 'UNKNOWN') or (old.upper() == 'F' and new in ('Q1', 'Q2', 'Q3', 'QUALIFYING')):
            conn.execute('UPDATE matches SET round=? WHERE id=?', (new, match['id']))
            changes.append({'match_id': match['id'], 'old': old, 'new': new})
    return changes


def validate_db(db: Path) -> Path:
    """Allow only isolated copies; never trust TMPDIR or follow a symlink into data."""
    db = db.expanduser().resolve(strict=True)
    repo = Path(__file__).resolve().parents[2]
    marker = repo / '.wongchoi_data_root'
    roots = [Path.home() / 'WongChoiData']
    if marker.is_file():
        value = marker.read_text().strip()
        if value:
            roots.append(Path(value).expanduser())
    if os.environ.get('WONGCHOI_DATA_ROOT'):
        roots.append(Path(os.environ['WONGCHOI_DATA_ROOT']).expanduser())
    if any(db.is_relative_to(root.resolve()) for root in roots):
        raise ValueError('DB is inside a production data root')
    from tennis_wc.config import get_settings
    production_dbs = [get_settings().sqlite_path, repo / 'tennis-wong-choi' / 'tennis_wc.db',
                      Path.home() / 'Antigravity-repo' / 'tennis-wong-choi' / 'tennis_wc.db']
    if os.environ.get('WC_TENNIS_RUNTIME_ROOT'):
        production_dbs.append(Path(os.environ['WC_TENNIS_RUNTIME_ROOT']) / 'tennis_wc.db')
    for production in production_dbs:
        production = production.expanduser().resolve()
        if db == production or (production.exists() and db.samefile(production)):
            raise ValueError('DB is the configured production database')
    scratch_roots = [Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch').resolve(), Path('/private/tmp').resolve()]
    if not any(db.is_relative_to(root) for root in scratch_roots):
        raise ValueError('DB must be a disposable copy in an approved scratch directory')
    return db


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--db', required=True, type=Path)
    parser.add_argument('--start', required=True)
    parser.add_argument('--end', required=True)
    args = parser.parse_args()
    try:
        db = validate_db(args.db)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    with sqlite3.connect(db) as conn:
        changes = backfill(conn, args.start, args.end)
    print(json.dumps(changes, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
