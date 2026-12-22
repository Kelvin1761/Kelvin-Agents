import io
import json
import re
import tokenize
from pathlib import Path

import score

HERE = Path(__file__).resolve().parent

def test_score_fake_predictions():
    cases = {'p': {'snippet': 'x = 5\n'}, 'n': {'snippet': 'return 1\n'}, 'p2': {'snippet': 'y = 3\n'}}
    answers = {'p': {'has_bug': True, 'category': 'unit', 'anchors': ['x = 5']},
               'p2': {'has_bug': True, 'category': 'path', 'anchors': ['y = 3']},
               'n': {'has_bug': False}}
    predictions = {'p': {'seconds': 1.0, 'response': {'has_bug': True, 'category': 'unit', 'line_quote': 'x = 5'}},
                   'p2': {'seconds': 2.0, 'response': {'has_bug': True, 'category': 'path', 'line_quote': 'invented'}},
                   'n': {'seconds': 3.0, 'response': {'has_bug': True, 'category': 'path', 'line_quote': 'return 1'}}}
    for prediction in predictions.values():
        prediction['response'].update(why='test', repro_test_idea='test')
    result = score.score(cases, answers, predictions)
    assert result['recall'] == 0.5
    assert result['nomination_precision'] == 1/3
    assert result['false_positive_rate'] == 1.0
    assert len(result['manual_review']) == 2
    assert result['gate'] == 'incomplete'
    assert result['seconds_by_case']['p'] == 1.0

def test_incomplete_and_duplicate(tmp_path):
    path = tmp_path / 'x.jsonl'
    path.write_text('{"id":"x"}\n{"id":"x"}\n')
    try:
        score.read_rows(path)
    except ValueError:
        pass
    else:
        assert False, 'duplicate ID was not rejected'
    assert score.score({'x': {}}, {'x': {'has_bug': True}}, {})['missing'] == ['x']

def test_no_labels_comments_or_sensitive_material():
    cases = score.read_rows(HERE / 'cases.jsonl')
    answers = score.read_rows(HERE / 'answers.jsonl')
    assert cases.keys() == answers.keys()
    for case in cases.values():
        assert set(case) == {'id', 'snippet'}
        snippet = case['snippet']
        assert len(snippet.splitlines()) <= 180
        assert not re.search(r'/Users/|WongChoiData|(?i:password|api[_-]?key|bearer\s+\S+|secret[_-]?key)', snippet)
        assert not any(t.type == tokenize.COMMENT for t in tokenize.generate_tokens(io.StringIO(snippet).readline))
        assert not re.search(r'(?i)\bbug\b|修正', snippet)
    for ident, answer in answers.items():
        assert all(anchor in cases[ident]['snippet'] for anchor in answer['anchors'])






def test_watchdog_returns_partial_when_child_hangs(tmp_path):
    import sys
    import run_blind
    marker = tmp_path / 'results.jsonl'
    script = tmp_path / 'worker.py'
    script.write_text('import time\nfrom pathlib import Path\nPath(' + repr(str(marker)) + ').write_text("{\\"id\\":\\"one\\"}\\n")\ntime.sleep(30)\n')
    code, partial = run_blind.supervise([sys.executable, str(script)], 1)
    assert (code, partial) == (0, True)
    assert json.loads(marker.read_text())['id'] == 'one'


def test_bank_is_complete():
    answers = score.read_rows(HERE / 'answers.jsonl')
    cases = score.read_rows(HERE / 'cases.jsonl')
    assert len(cases) == 40 and sum(a['has_bug'] for a in answers.values()) == 20
    for key, a in answers.items():
        if a['has_bug']:
            assert any(anchor in cases[key]['snippet'] for anchor in a['anchors'])
