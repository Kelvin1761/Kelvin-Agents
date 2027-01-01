import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import colab_followup as cf


@pytest.fixture
def root(tmp_path):
    (tmp_path / 'done').mkdir()
    return tmp_path


def finish(root, ident, category='', attempt=1, value='42'):
    out = root / 'results' / ident / f'attempt-{attempt}'
    out.mkdir(parents=True)
    (out / 'x.txt').write_text(value)
    (root / 'done' / f'{ident}.json').write_text(json.dumps({'title': ident, 'attempt_serial': attempt, 'args': {'job_category': category}}))


def judge(tmp_path, body='import sys; print("判決", open(sys.argv[1] + "/x.txt").read())'):
    path = tmp_path / 'j.py'
    path.write_text(body)
    return path


def state(root, ident):
    return json.loads((root / 'judges' / ident / 'state.json').read_text())


def test_waits_judges_once_and_retries_telegram(root, tmp_path):
    cf.register(root, 'a', judge(tmp_path), ['{result}'], '題目')
    sent = []
    assert cf.run(root, lambda t: sent.append(t) or False) == 0 and not sent
    finish(root, 'a')
    assert cf.run(root, lambda t: sent.append(t) or False) == 1
    assert '判決 42' in sent[0] and state(root, 'a')['status'] == 'judged' and not state(root, 'a')['sent']
    assert cf.run(root, lambda t: sent.append(t) or True) == 0 and state(root, 'a')['sent']       # 補發但唔重判
    cf.run(root, lambda t: sent.append(t) or True)
    assert len(sent) == 2


def test_rule_cannot_change_or_come_after_result(root, tmp_path):
    cf.register(root, 'a', judge(tmp_path), ['{result}'])
    with pytest.raises(FileExistsError):
        cf.register(root, 'a', judge(tmp_path))
    (root / 'judges/a/judge.py').write_text('print("PASS")')
    finish(root, 'a')
    cf.run(root, lambda t: True)
    assert state(root, 'a')['status'] == 'error'
    finish(root, 'late')
    with pytest.raises(ValueError):
        cf.register(root, 'late', judge(tmp_path))


def test_changed_dependency_or_argument_stops_judging(root, tmp_path):
    dep = tmp_path / 'ruler.txt'
    dep.write_text('old')
    cf.register(root, 'dep', judge(tmp_path), ['{result}'], deps=[str(dep)])
    cf.register(root, 'arg', judge(tmp_path), ['{result}'])
    dep.write_text('new')
    path = root / 'judges/arg/state.json'
    path.write_text(json.dumps({**json.loads(path.read_text()), 'args': ['elsewhere']}))
    finish(root, 'dep')
    finish(root, 'arg')
    cf.run(root, lambda t: True)
    assert {state(root, i)['status'] for i in ('dep', 'arg')} == {'error'}


def test_result_of_other_job_by_id_waits_for_it(root, tmp_path):
    body = 'import sys; print("判決", open(sys.argv[1] + "/x.txt").read(), open(sys.argv[2] + "/x.txt").read())'
    cf.register(root, 'b', judge(tmp_path, body), ['{result}', '{result:a}'])
    finish(root, 'b')
    assert cf.run(root, lambda t: True) == 0 and state(root, 'b')['status'] == 'waiting'   # a 未完成，唔判
    assert state(root, 'b')['tries'] == 0
    finish(root, 'a', attempt=3, value='107')
    assert cf.run(root, lambda t: True) == 1
    assert '判決 42 107' in state(root, 'b')['text']


def test_failed_reference_reports_affected_judgment(root, tmp_path):
    cf.register(root, 'b', judge(tmp_path), ['{result:a}'], 'B 判決')
    finish(root, 'b')
    (root / 'failed').mkdir()
    (root / 'failed/a.json').write_text('{}')
    sent = []
    assert cf.run(root, lambda t: sent.append(t) or True) == 1
    assert state(root, 'b')['status'] == 'error'
    assert state(root, 'b')['tries'] == 0
    assert len(sent) == 1 and 'B 判決' in sent[0] and 'a' in sent[0]


def test_changed_arguments_are_detected_before_waiting_for_reference(root, tmp_path):
    cf.register(root, 'b', judge(tmp_path), ['{result}'])
    path = root / 'judges/b/state.json'
    path.write_text(json.dumps({**json.loads(path.read_text()), 'args': ['{result:typo}']}))
    finish(root, 'b')
    sent = []
    assert cf.run(root, lambda t: sent.append(t) or True) == 1
    assert state(root, 'b')['status'] == 'error'
    assert len(sent) == 1 and '變咗' in sent[0]


def test_job_finished_in_first_tick_is_not_swallowed(root):
    finish(root, 'old')
    cf.baseline(root)
    finish(root, 'orphan')
    sent = []
    cf.run(root, lambda t: sent.append(t) or True)
    assert len(sent) == 1 and 'orphan' in sent[0] and 'old' not in sent[0]


def test_timeout_kills_the_judge(root, tmp_path, monkeypatch):
    monkeypatch.setattr(cf, 'TIMEOUT', 1)
    cf.register(root, 'slow', judge(tmp_path, 'import subprocess; subprocess.run(["sleep", "30"])'))
    finish(root, 'slow')
    cf.run(root, lambda t: True)
    assert '超過' in state(root, 'slow')['text']


def test_timed_out_judge_waits_for_next_tick(root, tmp_path, monkeypatch):
    import colab_queue as cq
    import colab_db
    import colab_next_steps

    ready = tmp_path / 'ready'
    slow = judge(tmp_path, 'from pathlib import Path\nimport sys, time\n'
                          'if not Path(sys.argv[1]).exists(): time.sleep(30)\nprint("done")')
    cf.register(root, 'slow', slow, [str(ready), '{result:dep}'])
    cf.register(root, 'good', judge(tmp_path), ['{result}'])
    monkeypatch.setattr(cf, 'TIMEOUT', 1)
    queue = cq.Queue(root)
    monkeypatch.setattr(cq, 'Queue', lambda: queue)
    monkeypatch.setattr(cq, 'notify', lambda text: True)
    monkeypatch.setattr(colab_next_steps, 'baseline', lambda *args: None)
    monkeypatch.setattr(colab_next_steps, 'run', lambda *args: 0)
    monkeypatch.setattr(colab_db, 'update', lambda *args: None)

    def completions(q):
        finish(root, 'slow')
        q.after_job()
        assert state(root, 'slow')['tries'] == 0
        finish(root, 'dep')
        q.after_job()
        assert '超過 1 秒' in state(root, 'slow')['text']
        ready.touch()
        finish(root, 'good')
        q.after_job()
        return 0

    monkeypatch.setattr(cq, 'tick', completions)
    assert cq.main(['tick']) == 0
    assert state(root, 'good')['status'] == 'judged'
    assert (state(root, 'slow')['tries'], state(root, 'slow')['status']) == (1, 'waiting')
    monkeypatch.setattr(cq, 'tick', lambda q: 0)
    assert cq.main(['tick']) == 0
    assert (state(root, 'slow')['tries'], state(root, 'slow')['status']) == (2, 'judged')


def test_one_bad_judge_does_not_block_others(root, tmp_path):
    cf.register(root, 'bad', judge(tmp_path, 'raise SystemExit("爛咗")'))
    cf.register(root, 'good', judge(tmp_path), ['{result}'])
    finish(root, 'bad')
    finish(root, 'good')
    sent = []
    for _ in range(4):
        cf.run(root, lambda t: sent.append(t) or True)
    assert state(root, 'good')['status'] == 'judged' and state(root, 'bad')['status'] == 'error'
    assert len(sent) == 2 and state(root, 'bad')['tries'] == 3


def test_unjudged_job_is_flagged_once(root, tmp_path):
    finish(root, 'old')
    sent = []
    cf.run(root, lambda t: sent.append(t) or True)
    assert not sent                                   # 舊單唔補發
    finish(root, 'orphan')
    finish(root, 'dim-1-draw')
    finish(root, 'live', 'hkjc_tabicl_prerace')
    cf.run(root, lambda t: sent.append(t) or True)
    cf.run(root, lambda t: sent.append(t) or True)
    assert len(sent) == 1 and 'orphan' in sent[0] and 'dim-' not in sent[0] and 'live' not in sent[0]


def test_group_members_named_by_a_registered_judge_are_not_flagged(root, tmp_path):
    """一組單只喺主單登記；對照單跑完唔可以報「冇人登記判決」（2026-12-27 誤報）。"""
    cf.baseline(root)
    cf.register(root, 'main', judge(tmp_path), ['{result:null00}/x.txt'])
    finish(root, 'null00')
    finish(root, 'stray')
    sent = []
    cf.run(root, lambda text: sent.append(text) or True)
    assert len(sent) == 1 and 'stray' in sent[0] and 'null00' not in sent[0]


def test_draft_judge_does_not_cover_finished_job(root):
    cf.baseline(root)
    draft = root / 'judges/.main.123'
    draft.mkdir(parents=True)
    (draft / 'state.json').write_text(json.dumps({'args': ['{result:orphan}']}))
    finish(root, 'orphan')
    sent = []
    cf.remind(root, root / 'judges', lambda text: sent.append(text) or True)
    cf.remind(root, root / 'judges', lambda text: sent.append(text) or True)
    assert len(sent) == 1 and 'orphan' in sent[0]


def test_judge_registered_under_unknown_id_is_reported(root, tmp_path):
    """主單號打錯，要用嘅結果又齊晒：半日後報一次，唔好永遠靜靜等。"""
    cf.register(root, 'typo', judge(tmp_path), ['{result:main}'], '簡化版')
    finish(root, 'main')
    sent = []
    assert cf.run(root, lambda t: sent.append(t) or True) == 0 and state(root, 'typo')['status'] == 'waiting'
    path = root / 'judges/typo/state.json'
    path.write_text(json.dumps({**state(root, 'typo'), 'registered': 0}))
    assert cf.run(root, lambda t: sent.append(t) or True) == 1
    assert state(root, 'typo')['status'] == 'error' and 'typo' in sent[-1]
    assert cf.run(root, lambda t: sent.append(t) or True) == 0


def test_failed_judge_error_safe_in_retry_and_old_notification(root, tmp_path):
    cf.register(root, 'a', judge(tmp_path, 'raise ValueError("token=fixture_private")'))
    finish(root, 'a')
    folder = root / 'judges/a'
    sent = []
    notify = lambda message: sent.append(message) or False
    for _ in range(cf.MAX_TRIES):
        cf.run(root, notify)
        assert 'fixture_private' not in (folder / 'output.txt').read_text()
        assert 'fixture_private' not in (folder / 'state.json').read_text()
    old = {**state(root, 'a'), 'text': 'old token=fixture_private'}
    (folder / 'state.json').write_text(json.dumps(old))
    cf.run(root, notify)
    assert sent and all('fixture_private' not in text for text in sent)
    assert state(root, 'a') == old


def test_notification_drops_raw_json_and_keeps_verdict():
    """12-30：Kelvin 收到成段 JSON 尾巴。通知只留人話行，原文照留 output.txt。"""
    text = '{"delta": -0.09, "ci": [-0.1, -0.07]}\n' + 'x' * 400 + '\n判決：樣本分唔到'
    assert cf.readable(text) == '詳細數字喺判決檔\n判決：樣本分唔到'
    assert cf.readable('{"a": 1}') == '詳細數字喺判決檔'
    long = '\n'.join(f'第 {i} 行 ' + '字' * 100 for i in range(40)) + '\n判決：REJECT'
    out = cf.readable(long)
    assert len(out) <= 1500 and out.endswith('判決：REJECT') and out.startswith('第 ')


def test_notification_drops_indented_json_numbers():
    """12-30 NBA TabICL：分行印嘅 JSON，`0.011253,` 呢類淨數字行唔係括號開頭，舊版照發畀 Kelvin。
    舊版輸出 '   0.011253,\\n   0.012516\\n判決：樣本分唔到'。"""
    report = {'comparisons': {'NBA': {'delta': 0.011895, 'ci95': [0.011253, 0.012516], 'candidate': False, 'note': None}}}
    out = cf.readable(json.dumps(report, indent=1) + '\n判決：樣本分唔到')
    assert out == '詳細數字喺判決檔\n判決：樣本分唔到'
    mixed = '候選對現行模型\n結果 {"delta": 0.011895}\n判決：樣本分唔到'
    assert cf.readable(mixed) == '候選對現行模型\n判決：樣本分唔到'         # 舊版會留「結果 {"delta": …}」


def test_notification_keeps_last_verdict_even_when_human_lines_follow():
    """舊版由頭減行，判決行印喺前面就會俾人話行擠走；而家淨留最後一行判決，擺最尾。"""
    text = '判決：舊版草稿\n判決：REJECT\n' + '\n'.join(f'第 {i} 行 ' + '字' * 100 for i in range(40))
    out = cf.readable(text)
    assert len(out) <= 1500 and out.endswith('判決：REJECT') and '舊版草稿' not in out


def test_sent_message_has_no_raw_json_but_output_file_keeps_it(root, tmp_path):
    body = ('import json; print(json.dumps({"delta": 0.011895, "ci95": [0.011253, 0.012516]}, indent=1)); '
            'print("NBA 候選變差"); print("判決：樣本分唔到")')
    cf.register(root, 'nba', judge(tmp_path, body), [], 'NBA TabICL')
    finish(root, 'nba')
    sent = []
    cf.run(root, lambda t: sent.append(t) or True)
    assert len(sent) == 1 and sent[0].endswith('NBA TabICL\n\nNBA 候選變差\n判決：樣本分唔到')
    assert '0.0112' not in sent[0] and '0.0118' not in sent[0]
    saved = (root / 'judges/nba/output.txt').read_text()
    assert '0.011253' in saved and '"delta": 0.011895' in saved               # 本機原文唔刪
    assert '0.011253' in state(root, 'nba')['text']


def test_error_notification_keeps_bracketed_reason_on_retry(root, tmp_path):
    cf.register(root, 'err', judge(tmp_path))
    path = root / 'judges/err/state.json'
    path.write_text(json.dumps({**state(root, 'err'), 'status': 'error', 'text': '[Errno 5] Input/output error'}))
    messages = []
    cf.run(root, lambda text: messages.append(text) or False)
    cf.run(root, lambda text: messages.append(text) or True)
    assert len(messages) == 2 and all('[Errno 5] Input/output error' in text for text in messages)


def test_notification_never_falls_back_to_an_earlier_verdict():
    """舊版先刪夾 JSON／超長行再揀判決，會將最後嘅 REJECT 變返前面嘅 PASS。"""
    import colab_next_steps
    for last in ('判決：REJECT {"n": 2}', '判決：REJECT ' + '字' * 400):
        text = '判決：PASS\n' + last
        out = cf.readable(text)
        assert 'PASS' not in out and '判決檔' in out.splitlines()[-1]
        assert colab_next_steps.verdict(text) == 'drop'
