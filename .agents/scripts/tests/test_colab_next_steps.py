import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import colab_next_steps as ns

NOW = 2_000_000_000


@pytest.fixture
def env(tmp_path, monkeypatch):
    root, learning, asked = tmp_path / 'q', tmp_path / 'learning', []
    learning.mkdir()
    monkeypatch.setattr(ns, 'ask', lambda items, folder: asked.append([i['id'] for i in items]) or {})
    return root, learning, asked


def put(path, doc, age=9000):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc))
    os.utime(path, (NOW - age, NOW - age))


def judged(root, ident, text, status='judged', age=9000):
    put(root / 'judges' / ident / 'state.json', dict(id=ident, title='題目 ' + ident, status=status, text=text), age)


def book(learning):
    return json.loads((learning / 'colab_next_steps.json').read_text())


@pytest.mark.parametrize('text,kind', [
    ('判決：REJECT', 'drop'), ('判決：值得再驗', 'confirm'), ('判決：樣本分唔到（冇開真結果）', 'more'),
    ('v5.2 判決：REJECT（log-loss CI 上界<0 ✅｜好過 95% null ✅）', 'drop'),
    ('v5.2 判決：PASS（log-loss CI 上界<0 ✅）', 'confirm'), ('判決：NEEDS MORE TESTING', 'more'),
    ('判決：冇過關', 'drop'), ('判決：PASS（初篩），最終未能過關', 'read'), ('判決：PASS（a），最終未能過關（b）', 'read'), ('判決：PASS（初篩），最終 REJECT', 'drop'), ('判決：未有過關', 'drop'), ('判決：唔算 KEEP', 'read'),
    ('正＝拆走之後變差\nx +0.1', 'read'), ('呢度講過 PASS 但唔係判決', 'read')])
def test_next_step_follows_the_sealed_verdict(text, kind):
    assert ns.verdict(text) == kind


def test_first_run_only_remembers_old_results_then_each_result_is_told_once(env):
    root, learning, asked = env
    judged(root, 'au-old', '判決：REJECT')
    sent = []
    assert ns.run(root, learning, lambda t: sent.append(t) or True, NOW) == 0 and not sent
    judged(root, 'au-new', '判決：值得再驗')
    assert ns.run(root, learning, lambda t: sent.append(t) or True, NOW) == 1
    assert ns.run(root, learning, lambda t: sent.append(t) or True, NOW) == 0
    assert len(sent) == 1 and 'au-old' not in sent[0] and '總指揮設計確認實驗' in sent[0] and asked == [['au-new']]


def test_failed_telegram_is_retried_without_asking_again(env):
    root, learning, asked = env
    ns.run(root, learning, lambda t: True, NOW)
    judged(root, 'hkjc-a', '', status='error')
    sent = []
    assert ns.run(root, learning, lambda t: sent.append(t) or False, NOW) == 0
    assert ns.run(root, learning, lambda t: sent.append(t) or True, NOW) == 1
    assert sent[0] == sent[1] and len(asked) == 1 and book(learning)['outbox'] == []


def test_results_are_batched_and_capped(env):
    root, learning, asked = env
    ns.run(root, learning, lambda t: True, NOW)
    judged(root, 'au-1', '判決：REJECT', age=60)
    assert ns.run(root, learning, lambda t: True, NOW) == 0                # 等埋同一批
    for i in range(2, 9):
        judged(root, f'au-{i}', '判決：REJECT', age=60)
    sent = []
    assert ns.run(root, learning, lambda t: sent.append(t) or True, NOW) == ns.BATCH and '仲有 2 項' in sent[0]


def test_ai_crash_uses_template_and_broken_book_is_not_a_first_run(env, monkeypatch):
    root, learning, _ = env
    ns.run(root, learning, lambda t: True, NOW)
    judged(root, 'nba-a', '判決：REJECT')
    monkeypatch.setattr(ns, 'ask', lambda *a: 1 / 0)
    sent = []
    assert ns.run(root, learning, lambda t: sent.append(t) or True, NOW) == 1 and '過唔到預先定好嘅標準' in sent[0]
    (learning / 'colab_next_steps.json').write_text('{壞')
    with pytest.raises(ValueError):
        ns.run(root, learning, lambda t: True, NOW)


def test_dimension_result_gives_concrete_work_for_each_passed_check(env):
    root, learning, _ = env
    checks = {'weight': {'passes': True}, 'shape': {'passes': False}, 'venue': None}
    base = dict(round='r', dimension='d', label='路程', conclusion='有線索', checks=checks)
    put(learning / 'dimension_checks/au_daily/r/d.json', {**base, 'status': 'candidate', 'passed': True})
    put(learning / 'dimension_checks/au_daily/r/e.json', {**base, 'dimension': 'e', 'status': 'failed', 'passed': False})
    put(learning / 'dimension_checks/au_daily/r/_last.json', base)
    a, b = ns.collect(root, learning)
    assert (a['next'], a['step'], a['domain']) == ('confirm', ns.PLAN['weight'], 'au') and (b['next'], b['step']) == ('fix', '')


def test_ai_words_are_checked(tmp_path, monkeypatch):
    sys.path.insert(0, str(Path(ns.__file__).resolve().parents[1] / 'skills'))
    from shared_wong_choi import review_ai
    said = {'a': '試過，未見分別。', 'b': '準咗 37.5%。', 'c': '結果通過，立即加分。', 'd': '試過，準確度明顯提升。', 'zz': '唔存在'}
    seen = {}

    def fake(domain, packet, **kw):
        seen.update(kw, packet=json.loads(packet.read_text()))
        return {'items': [{'id': k, 'meaning': v} for k, v in said.items()] + ['壞'], '_writer': 'x'}, ''
    monkeypatch.setattr(review_ai, 'run_gemini', fake)
    items = [dict(id=k, domain='au', title='t', text='判決：REJECT', next='drop') for k in 'abcd']
    assert ns.ask(items, tmp_path) == {'a': {'meaning': said['a'], 'by': 'x'}}
    assert 'colab' in seen['skip'] and seen['packet']['items'][0]['next'] == ns.NEXT['drop'] and not list(tmp_path.iterdir())
    seen['task'].format(domain_zh='', review_json='', max_hyp=1)


def test_result_judged_inside_the_very_first_tick_is_told(env):
    root, learning, _ = env
    judged(root, 'au-old', '判決：REJECT')
    ns.baseline(root, learning)                    # 隊列開工之前
    judged(root, 'au-new', '判決：REJECT')         # 同一轉先判好
    sent = []
    assert ns.run(root, learning, lambda t: sent.append(t) or True, NOW) == 1 and 'au-new' in sent[0]


def test_old_judge_failure_is_redacted_on_each_read(env):
    root, learning, _ = env
    judged(root, 'au-retry', 'upload failed: auth=fixture_private', status='error')
    state = root / 'judges/au-retry/state.json'
    saved = state.read_bytes()
    for _ in range(2):
        item, = ns.collect(root, learning)
        assert 'upload failed' in item['text'] and 'fixture_private' not in item['text']
        assert state.read_bytes() == saved
