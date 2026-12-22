#!/usr/bin/env python3
"""Score completed blind results conservatively; ambiguous nominations require review."""
import argparse
import json
from pathlib import Path

RECALL_GATE = 0.50
PRECISION_GATE = 0.30

def read_rows(path):
    rows = {}
    with Path(path).open(encoding='utf-8') as stream:
        for line in stream:
            row = json.loads(line)
            if row['id'] in rows:
                raise ValueError('duplicate id: ' + row['id'])
            rows[row['id']] = row
    return rows

def valid_response(value):
    return (isinstance(value, dict) and type(value.get('has_bug')) is bool
            and all(isinstance(value.get(key), str) for key in
                    ('category', 'line_quote', 'why', 'repro_test_idea')))


def quote_lines(text):
    return [line.strip() for line in text.splitlines() if line.strip()]


def score(cases, answers, results):
    if cases.keys() != answers.keys() or not results.keys() <= cases.keys():
        raise ValueError('case, answer and result ids do not match')
    positives = sum(a['has_bug'] is True for a in answers.values())
    negatives = len(answers) - positives
    hits = fp = nominations = 0
    review = []
    seconds = {}
    for case_id, result in results.items():
        seconds[case_id] = result.get('seconds')
        response = result.get('response')
        if not valid_response(response):
            review.append({'id': case_id, 'reason': 'invalid or failed response'})
            continue
        if not response['has_bug']:
            continue
        nominations += 1
        answer = answers[case_id]
        quote = response.get('line_quote', '')
        valid_quote = isinstance(quote, str) and bool(quote.strip()) and quote.strip() in cases[case_id]['snippet']
        if not answer['has_bug']:
            fp += 1
            review.append({'id': case_id, 'reason': 'clean-case nomination: verify potential unknown defect'})
        elif not valid_quote:
            review.append({'id': case_id, 'reason': 'quote missing or not in snippet'})
        elif (str(response.get('category', '')).strip().casefold() == answer['category'].casefold()
              or any(len(q) >= 8 and (q in a or a in q) for q in quote_lines(quote) for a in quote_lines(chr(10).join(answer.get('anchors', []))))):
            hits += 1
        else:
            review.append({'id': case_id, 'reason': 'valid quote but category/anchor unclear'})
    missing = sorted(cases.keys() - results.keys())
    recall = hits / positives if positives else None
    precision = hits / nominations if nominations else None
    fp_rate = fp / negatives if negatives else None
    complete = positives == 20 and negatives == 20 and not missing and all(valid_response(r.get('response')) for r in results.values())
    return {'positive_total': positives, 'negative_total': negatives, 'completed': len(results),
            'hits': hits, 'nominations': nominations, 'false_positives': fp,
            'recall': recall, 'false_positive_rate': fp_rate, 'nomination_precision': precision,
            'seconds_by_case': seconds, 'missing': missing, 'manual_review': review,
            'gate': ('pass' if recall is not None and precision is not None and recall >= RECALL_GATE and precision >= PRECISION_GATE else 'fail') if complete else 'incomplete'}

def main():
    p = argparse.ArgumentParser()
    p.add_argument('cases'); p.add_argument('answers'); p.add_argument('results')
    args = p.parse_args()
    print(json.dumps(score(read_rows(args.cases), read_rows(args.answers), read_rows(args.results)), ensure_ascii=False, indent=2))

if __name__ == '__main__':
    main()
