#!/usr/bin/env python3
"""Search local experiment descriptions; no persistent index or model changes."""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import numpy as np

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import linear_kernel

ROOT = Path(__file__).resolve().parents[2]
EXPERIMENTS = ROOT / 'docs' / 'experiments'
SYNONYMS = Path(__file__).resolve().parent / 'resources' / 'experiment_search_synonyms.json'
ID = re.compile(r'EXP-(\d{4})(\d{2})(\d{2})-\d+', re.I)
DOMAINS = ('HKJC', 'AU', 'NBA', 'Tennis')
VERDICT = re.compile(r'\b(REJECT|KEEP|SHIPPED|PASS|FAIL|PENDING)\b|未上線|已上線|上線|待定|待 Kelvin', re.I)
FIELD = re.compile(r'^\s*[-*]\s*\**(起因|假設|判決|結論|決定|平台|旺財)\**\s*[：:]\s*(.*)')


def clean(s: str) -> str:
    return re.sub(r'\s+', ' ', re.sub(r'[*`#\[\]]', '', s)).strip()


def expand(text: str, synonyms: list[list[str]]) -> str:
    text = text.lower()
    # A shared marker for every matched concept avoids multiplying long aliases.
    markers = [chr(0xE000 + i) * 4 for i, group in enumerate(synonyms)
               if any(term.lower() in text for term in group)]
    return text + ''.join(markers)


def read_record(path: Path) -> dict | None:
    match = ID.match(path.name)
    if not match:
        return None
    title = ''
    fields: list[str] = []
    section_lines: list[str] = []
    verdicts: list[str] = []
    in_summary = False
    with path.open(encoding='utf-8', errors='replace') as stream:
        for line in stream:
            s = line.strip()
            if not title and s.startswith('# '):
                title = clean(s[2:])
                continue
            # Never inspect or index lines containing holdout results or tables.
            if 'holdout' in s.lower() or s.startswith('|'):
                continue
            if s.startswith('## '):
                heading = clean(s)
                in_summary = bool(re.search(r'結論|判決|摘要', heading))
                if in_summary:
                    verdicts.append(heading)
                # Other section headings provide searchable topic context.
                fields.append(heading)
                continue
            field = FIELD.match(s)
            if field:
                value = clean(field.group(2))
                fields.append(value)
                if field.group(1) in ('判決', '結論', '決定'):
                    verdicts.append(value)
            elif s and not s.startswith(('```', '#')) and not re.search(r'\d', s):
                section_lines.append(clean(s))
    identifier = match.group(0).upper()
    title = title or identifier
    all_text = ' '.join([title, *fields, *section_lines])
    domain_match = re.search(r'(?<![a-z])(?:hkjc|tennis|nba|au)(?![a-z])',
                             path.name + ' ' + title + ' ' + ' '.join(fields[:4]), re.I)
    domain = next((d for d in DOMAINS if domain_match and d.lower() == domain_match.group().lower()), '未知')
    # Explicit verdicts and conclusion take priority over the title; mixed verdicts remain visible.
    found = []
    for item in [*verdicts, title]:
        for hit in VERDICT.finditer(item):
            v = hit.group(0)
            v = v.upper() if v.isascii() else v
            if v not in found:
                found.append(v)
    return {'id': identifier, 'date': '-'.join(match.group(i) for i in (1, 2, 3)),
            'domain': domain, 'verdict': ' / '.join(found) if found else '未列明',
            'summary': re.sub(r'^EXP-\d{8}-\d+\s*[—:：-]*\s*', '', title, flags=re.I),
            'link': path.relative_to(ROOT).as_posix(), '_text': all_text}


def search(query: str, domain: str | None = None, limit: int = 10) -> list[dict]:
    synonyms = json.loads(SYNONYMS.read_text(encoding='utf-8'))
    records = []
    for path in sorted(EXPERIMENTS.glob('*.md')):
        record = read_record(path)
        if record and (not domain or record['domain'].lower() == domain.lower()):
            records.append(record)
    if not records or not query.strip():
        return []
    texts = [expand(r['_text'], synonyms) for r in records]
    vectorizer = TfidfVectorizer(analyzer='char', ngram_range=(2, 4), sublinear_tf=True, dtype=np.float32)
    matrix = vectorizer.fit_transform(texts)
    scores = linear_kernel(vectorizer.transform([expand(query, synonyms)]), matrix).ravel()
    ranked = sorted(zip(scores, records), key=lambda pair: (-pair[0], pair[1]['link']))
    return [{**{k: v for k, v in record.items() if k != '_text'}, 'score': round(float(score), 6)}
            for score, record in ranked[:limit] if score > 0]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('query', help='假設或研究問題')
    parser.add_argument('--domain', type=str.upper, choices=['AU', 'HKJC', 'NBA', 'TENNIS'])
    parser.add_argument('--json', action='store_true')
    parser.add_argument('--limit', type=int, default=10)
    args = parser.parse_args()
    if args.limit < 1:
        parser.error('--limit 必須大於零')
    results = search(args.query, args.domain, args.limit)
    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        for r in results:
            print(f"{r['score']:.4f}  {r['id']}  {r['date']}  {r['domain']}  {r['verdict']}\n  {r['summary']}\n  {r['link']}")
        if not results:
            print('沒有相似記錄。')


if __name__ == '__main__':
    main()
