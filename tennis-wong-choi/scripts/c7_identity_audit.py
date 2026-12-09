#!/usr/bin/env python3
"""C7 research only: classify latest saved TML receipts. Never writes the source DB."""
import argparse
import collections
import json
import os
import re
import sqlite3
import unicodedata


def fold(s):
    return ' '.join(''.join(c for c in unicodedata.normalize('NFKD', s.casefold())
                            if not unicodedata.combining(c)).split())


def classify(names):
    if len({s.casefold() for s in names}) == 1:
        return 'case'
    if len({fold(s) for s in names}) == 1:
        return 'accent_or_spacing'
    if any(re.search(r'\b\w\.(?:\s|$)', s) for s in names):
        return 'abbreviation_possible'
    return 'different_names_unresolved'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--db', required=True)
    ap.add_argument('--output', required=True)
    ap.add_argument('--write-evidence', action='store_true')
    args = ap.parse_args()
    scratch = '/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/tennis-c7/'
    if args.write_evidence and (not os.path.ismount('/Volumes/Kelvin Hardisk 1')
                                or not os.path.realpath(args.db).startswith(scratch)):
        ap.error('write requires the mounted disk and tennis-c7 scratch copy')
    conn = sqlite3.connect('file:' + args.db + '?mode=ro', uri=True)
    latest = {}
    query = """SELECT id, entity_external_id, response_json FROM raw_api_responses
               WHERE provider_name='tennismylife_history' AND entity_type='match_history'
               AND response_json != '' ORDER BY id"""
    for rid, key, body in conn.execute(query):
        if key:
            latest[key] = (rid, body)
    names = collections.defaultdict(set)
    count = 0
    for rid, body in latest.values():
        rows = json.loads(body)
        if not isinstance(rows, list):
            continue
        count += len(rows)
        for row in rows:
            for role in ('winner', 'loser'):
                pid = str(row.get(role + '_id') or '').strip()
                name = str(row.get(role + '_name') or '').strip()
                if pid and name:
                    names[pid].add(name)
    cases = [{'provider_id': pid, 'names': sorted(ns), 'category': classify(ns),
              'identity_status': 'ambiguous', 'reason': 'no independent date-of-birth evidence'}
             for pid, ns in sorted(names.items()) if len(ns) > 1]
    result = {'receipt_count': len(latest), 'raw_match_rows': count,
              'cases': cases, 'categories': dict(collections.Counter(x['category'] for x in cases))}
    with open(args.output, 'w', encoding='utf-8') as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
        f.write('\n')
    if args.write_evidence:
        conn.close()
        conn = sqlite3.connect('file:' + args.db + '?mode=rw', uri=True)
        with conn:
            conn.execute('CREATE TABLE IF NOT EXISTS c7_identity_evidence (provider_id TEXT NOT NULL, raw_name TEXT NOT NULL, format_key TEXT NOT NULL, category TEXT NOT NULL, status TEXT NOT NULL, PRIMARY KEY(provider_id, raw_name))')
            conn.execute('DELETE FROM c7_identity_evidence')
            conn.executemany('INSERT INTO c7_identity_evidence VALUES (?,?,?,?,?)',
                             [(case['provider_id'], name, fold(name), case['category'], case['identity_status'])
                              for case in cases for name in case['names']])
    print(json.dumps({k: v for k, v in result.items() if k != 'cases'}, ensure_ascii=False))


if __name__ == '__main__':
    main()
