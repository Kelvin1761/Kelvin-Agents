#!/usr/bin/env python3
"""C7 TML receipt audit. Identity candidates are not identity confirmations."""
import argparse
import collections
import json
import os
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from tennis_wc.sources.name_matching import normalise_player_name

SCRATCH = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/tennis-c7')


def audit(receipts):
    """Counts are candidate ID/name discrepancies, not confirmed people changes."""
    versions = collections.defaultdict(list)
    observations = set()
    rows_count = 0
    for rid, key, body in receipts:
        try:
            kind, year = key.rsplit('-', 1)
            if not year.isdigit():
                raise ValueError(key)
            rows = json.loads(body)
            if not isinstance(rows, list):
                raise ValueError('not a list')
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValueError(f'invalid receipt {rid}: {exc}') from exc
        names = collections.defaultdict(set)
        rows_count += len(rows)
        for row in rows:
            for role in ('winner', 'loser'):
                pid = str(row.get(role + '_id') or '').strip()
                name = str(row.get(role + '_name') or '').strip()
                if pid and name:
                    names[pid].add(normalise_player_name(name))
                    observations.add((rid, kind, year, pid, name, normalise_player_name(name)))
        versions[(kind, year)].append((rid, names))
    same_file = []
    revisions = []
    cross = []
    multi = []
    by_id = collections.defaultdict(lambda: collections.defaultdict(set))
    by_name = collections.defaultdict(set)
    for scope, files in sorted(versions.items()):
        for rid, names in sorted(files):
            for pid, ns in names.items():
                by_id[pid][scope].update(ns)
                for n in ns:
                    if n:
                        by_name[n].add(pid)
                if len(ns) > 1:
                    same_file.append([*scope, rid, pid, sorted(ns)])
        # Compare each pair of versions; disjoint names indicate a candidate replacement.
        for i, (rid, names) in enumerate(sorted(files)):
            for rid2, names2 in sorted(files)[i + 1:]:
                for pid in names.keys() & names2.keys():
                    if names[pid].isdisjoint(names2[pid]):
                        revisions.append([*scope, rid, rid2, pid, sorted(names[pid]), sorted(names2[pid])])
    for pid, scopes in sorted(by_id.items()):
        keys = sorted(scopes)
        for i, scope in enumerate(keys):
            for other in keys[i + 1:]:
                if scopes[scope] != scopes[other] and len(scopes[scope] | scopes[other]) > 1:
                    cross.append([pid, list(scope), list(other), sorted(scopes[scope]), sorted(scopes[other])])
    for name, ids in sorted(by_name.items()):
        if len(ids) > 1:
            multi.append([name, sorted(ids)])
    cases = {'same_file': same_file, 'version_replacement': revisions,
             'cross_file': cross, 'same_name_multiple_ids': multi}
    return {'receipt_count': sum(map(len, versions.values())), 'raw_match_rows_all_versions': rows_count,
            'scope_versions': {f'{k[0]}-{k[1]}': [x[0] for x in sorted(v)] for k, v in sorted(versions.items())},
            'counts': {k: len(v) for k, v in cases.items()}, 'cases': cases,
            'ambiguous_observations': len(observations)}, sorted(observations)


def write_table(conn, observations):
    # Append-only: retain any existing decisions and stable person IDs on reruns.
    with conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS person_identity_v1 (
          receipt_id INTEGER NOT NULL, kind TEXT NOT NULL, year TEXT NOT NULL,
          provider_id TEXT NOT NULL, raw_name TEXT NOT NULL, candidate_name TEXT NOT NULL,
          status TEXT NOT NULL CHECK(status IN ('ambiguous','confirmed')),
          person_id TEXT, evidence TEXT,
          CHECK((status='ambiguous' AND person_id IS NULL) OR
                (status='confirmed' AND person_id IS NOT NULL AND evidence IS NOT NULL)),
          PRIMARY KEY(receipt_id, provider_id, raw_name))''')
        conn.executemany('''INSERT OR IGNORE INTO person_identity_v1
          (receipt_id,kind,year,provider_id,raw_name,candidate_name,status,person_id,evidence)
          VALUES (?,?,?,?,?,?, 'ambiguous',NULL,NULL)''', observations)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--db', required=True)
    ap.add_argument('--output', required=True)
    ap.add_argument('--write', action='store_true')
    ap.add_argument('--latest-only', action='store_true', help='audit latest receipt per file only')
    args = ap.parse_args()
    if Path(args.output).resolve() == Path(args.db).resolve():
        ap.error('output must not overwrite the database')
    if args.write and (not os.path.ismount('/Volumes/Kelvin Hardisk 1') or
                       not Path(args.db).resolve().is_relative_to(SCRATCH.resolve())):
        ap.error('--write requires a database copy in mounted tennis-c7 scratch')
    conn = sqlite3.connect(Path(args.db).resolve().as_uri() + ('?mode=rw' if args.write else '?mode=ro'), uri=True)
    query = """SELECT id, entity_external_id, response_json FROM raw_api_responses
               WHERE provider_name='tennismylife_history' AND entity_type='match_history'
               AND response_json != '' ORDER BY id"""
    if args.latest_only:
        query = '''SELECT id, entity_external_id, response_json FROM raw_api_responses
                   WHERE id IN (SELECT MAX(id) FROM raw_api_responses
                   WHERE provider_name='tennismylife_history' AND entity_type='match_history'
                   AND response_json != '' GROUP BY entity_external_id) ORDER BY id'''
    receipts = conn.execute(query)
    result, observations = audit(receipts)
    if args.write:
        write_table(conn, observations)
    conn.close()
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({k: v for k, v in result.items() if k not in ('cases', 'scope_versions')}, ensure_ascii=False))


if __name__ == '__main__':
    main()
