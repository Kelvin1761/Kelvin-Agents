#!/usr/bin/env python3
"""Read-only inventory for TML identity review; no repair is authorized here.

Hashes identify the UTF-8 response_json stored in SQLite, not original downloaded
file bytes. No name similarity or repeated same-source row proves identity.
"""
import argparse
import collections
import hashlib
import json
import sqlite3
import sys
from pathlib import Path


def digest(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def run(path):
    db = Path(path).resolve(strict=True)
    conn = sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)
    conn.execute('PRAGMA query_only=ON')
    conn.execute('BEGIN')
    links = conn.execute("""SELECT e.id, e.provider_entity_id, e.entity_name,
        p.id, p.name, p.tour, p.canonical_player_id
        FROM provider_entities e JOIN players p ON p.id=e.internal_entity_id
        WHERE e.provider_name='tennismylife_history' AND e.entity_type='player'
        ORDER BY e.id""").fetchall()
    mismatches = [r for r in links if r[2].lower() != r[4].lower()]
    print('Reading latest cached TML responses; this can take several minutes.', file=sys.stderr)
    cache = conn.execute("""SELECT id, entity_external_id, response_json FROM raw_api_responses
        WHERE id IN (SELECT MAX(id) FROM raw_api_responses
        WHERE provider_name='tennismylife_history' AND entity_type='match_history'
        GROUP BY entity_external_id) ORDER BY id""")
    by_id = collections.defaultdict(lambda: collections.defaultdict(list))
    sources = []
    for rid, external, body in cache:
        try:
            rows = json.loads(body)
        except (ValueError, TypeError):
            continue
        if not isinstance(rows, list):
            continue
        sha = digest(body)
        sources.append({'raw_response_id': rid, 'external_id': external,
                        'stored_response_sha256': sha, 'rows': len(rows)})
        for index, row in enumerate(rows):
            if not isinstance(row, dict):
                continue
            for side in ('winner', 'loser'):
                ident = str(row.get(side + '_id') or '').strip()
                name = str(row.get(side + '_name') or '').strip()
                if ident and name:
                    by_id[ident][name].append({'raw_response_id': rid,
                        'cache_external_id': external, 'stored_response_sha256': sha,
                        'row_index_zero_based': index,
                        'side': side, 'tour': row.get('tour'),
                        'tournament': row.get('tourney_name'), 'tournament_id': row.get('tourney_id'),
                        'date': row.get('tourney_date'), 'round': row.get('round'),
                        'match_num': row.get('match_num'), 'score': row.get('score'),
                        'winner_name': row.get('winner_name'), 'winner_id': row.get('winner_id'),
                        'loser_name': row.get('loser_name'), 'loser_id': row.get('loser_id')})
    multi = {k: v for k, v in by_id.items() if len(v) > 1}
    link_by_external = collections.defaultdict(list)
    for link in links:
        link_by_external[link[1]].append(link)

    def link_evidence(link):
        eid, ext, source_name, pid, player_name, tour, canonical = link
        other = conn.execute('SELECT provider_name, provider_entity_id, entity_name FROM provider_entities WHERE entity_type=? AND internal_entity_id=? ORDER BY provider_name, id', ('player', pid)).fetchall()
        merges = conn.execute('SELECT canonical_player_id, canonical_name, duplicate_id, duplicate_name FROM player_merge_log WHERE canonical_player_id=? OR duplicate_id=?', (pid, pid)).fetchall()
        return {'provider_entity_row_id': eid, 'provider_entity_id': ext,
                'old_value': {'entity_name': source_name, 'internal_entity_id': pid,
                              'player_name': player_name, 'tour': tour, 'canonical_player_id': canonical},
                'other_provider_links_unverified': other, 'merge_log': merges,
                'new_value': None, 'expected_rows': 0}

    def case(ext, names, related):
        return {'provider_entity_id': ext, 'classification': 'insufficient_evidence',
                'reason': 'Independent contemporaneous identity verification and unique event ownership not established.',
                'source_names': names, 'linked_entities': [link_evidence(x) for x in related],
                'expected_changes': {'provider_entities': 0, 'players': 0, 'history': 0},
                'held_matches_released': 0}

    result = {'mode': 'read-only dry-run; no changes proposed', 'database': str(db),
              'database_size_bytes': db.stat().st_size,
              'database_mtime_ns': db.stat().st_mtime_ns,
              'script_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
              'source_hash_note': 'SHA-256 of SQLite response_json UTF-8, not original file bytes',
              'limitations': ['No independent ranking or Sportsbet identity verification performed.',
                              'Composite links are unverified and are not independent evidence.',
                              'Zero planned changes does not estimate all potentially repairable rows.'],
              'sources': sources,
              'multi_name_cases': [case(k, dict(v), link_by_external[k]) for k, v in sorted(multi.items())],
              'link_mismatch_cases': [case(r[1], dict(by_id.get(r[1], {})), [r]) for r in mismatches],
              'planned_changes': {'provider_entities': 0, 'players': 0, 'history': 0, 'held_matches_released': 0}}
    result['counts'] = {'multi_name_cases': len(multi), 'link_mismatch_cases': len(mismatches),
                        'unique_case_ids': len(set(multi) | {r[1] for r in mismatches}),
                        'classification': {'spelling_variation_proven': 0, 'mismatch_proven': 0,
                                           'insufficient_evidence_unique_ids': len(set(multi) | {r[1] for r in mismatches})}}
    conn.rollback()
    conn.close()
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', required=True, help='Path to an explicitly selected SQLite copy')
    args = parser.parse_args()
    json.dump(run(args.db), sys.stdout, ensure_ascii=False, indent=2)
    print()


if __name__ == '__main__':
    main()
