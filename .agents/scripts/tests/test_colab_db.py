import importlib.util
import json
import sys
from pathlib import Path

spec = importlib.util.spec_from_file_location('colab_db', Path(__file__).resolve().parents[1] / 'colab_db.py')
db = importlib.util.module_from_spec(spec)
spec.loader.exec_module(db)

def test_incremental_and_missing(tmp_path):
    p = tmp_path / 'colab_queue/done/a.json'
    p.parent.mkdir(parents=True)
    p.write_text(json.dumps({'id': 'a', 'title': '測試', 'args': {}}))
    target = tmp_path / 'db.sqlite'
    db.update(tmp_path, target)
    before = db.rows(target)
    db.update(tmp_path, target)
    assert db.rows(target) == before
    p.unlink()
    db.update(tmp_path, target)
    assert db.rows(target)[0]['source_missing']

def test_bad_json_and_statuses_and_export(tmp_path):
    q = tmp_path / 'colab_queue'
    for folder in ('done', 'failed'):
        (q / folder).mkdir(parents=True)
    (q / 'done/bad.json').write_text('{')
    (q / 'done/old.json').write_text(json.dumps({'id':'old', 'title':'old', 'args':{}, 'superseded_by':'new'}))
    (q / 'failed/a.json').write_text(json.dumps({'id':'a', 'title':'test', 'args':{'script':'/Users/secret/x'}}))
    judge = q / 'judges/a/state.json'
    judge.parent.mkdir(parents=True)
    judge.write_text('{"status":"waiting"}')
    target = tmp_path / 'db.sqlite'
    db.update(tmp_path, target)
    records = {r['id']:r for r in db.rows(target)}
    assert records['old']['followup'] == '已被取代'
    assert records['a']['followup'] == '掛住'
    assert '/Users/secret' not in json.dumps(db.export(target), ensure_ascii=False)

def test_corrupt_database_preserved(tmp_path):
    path = tmp_path / 'bad.db'
    path.write_bytes(b'broken database')
    db.update(tmp_path, path)
    assert path.with_name('bad.db.corrupt-1').read_bytes() == b'broken database'
    assert db.rows(path) == []

def test_rebuild_same_as_incremental(tmp_path):
    p = tmp_path / 'colab_queue/done/a.json'
    p.parent.mkdir(parents=True)
    p.write_text('{"id":"a","title":"test","args":{}}')
    first, rebuilt = tmp_path / 'first.db', tmp_path / 'rebuilt.db'
    db.update(tmp_path, first)
    db.update(tmp_path, first)
    db.update(tmp_path, rebuilt)
    assert db.rows(first) == db.rows(rebuilt)

def test_dimension_manual_decision_and_retained_rebuild(tmp_path, monkeypatch):
    index = tmp_path / 'INDEX.md'
    index.write_text('| [EXP-20261226-02](record.md) | date | NBA | test | **已判** |\n')
    monkeypatch.setattr(db, 'INDEX', index)
    q = tmp_path / 'colab_queue/done'
    q.mkdir(parents=True)
    (q / 'a.json').write_text(json.dumps({'id':'a', 'title':'EXP-20261226-02', 'args':{}}))
    judge = tmp_path / 'colab_queue/judges/a/state.json'
    judge.parent.mkdir(parents=True)
    judge.write_text('{"status":"error"}')
    (q / 'dim.json').write_text('{"id":"dim-a","args":{}}')
    dim = tmp_path / 'learning/dimension_checks/nba_daily/run/a.json'
    dim.parent.mkdir(parents=True)
    dim.write_text('{"job":"dim-a","conclusion":"自判"}')
    path = tmp_path / 'db.sqlite'
    db.update(tmp_path, path)
    found = {r['id']: r for r in db.rows(path)}
    assert found['a']['followup'] == '已人手判'
    assert found['a']['exp_link'] == 'docs/experiments/record.md'
    assert found['dim-a']['followup'] == '維度自判'
    (q / 'a.json').unlink()
    db.update(tmp_path, path, rebuild=True)
    assert {r['id']: r for r in db.rows(path)}['a']['source_missing']

def test_review_regressions(tmp_path, monkeypatch):
    index = tmp_path / 'index.md'
    index.write_text('- [EXP-20261223-27](record.md) — HKJC test：REJECT\n- [EXP-20261224-21 至 -31](range.md) — mixed\n')
    monkeypatch.setattr(db, 'INDEX', index)
    q = tmp_path / 'colab_queue/done'; q.mkdir(parents=True)
    out = tmp_path / 'result'; out.write_text('x')
    (q / 'a.json').write_text(json.dumps({'id':'a','title':'HKJC EXP-20261223-27 ~/secret/a ' + 'a'*64,'args':{},'outputs':[{'path':str(out)}]}))
    (q / 'bad.json').write_text('{"id":"bad","args":[1]}')
    judge = tmp_path / 'colab_queue/judges/a/state.json'; judge.parent.mkdir(parents=True); judge.write_text('{"status":"error"}')
    steps = tmp_path / 'learning/colab_next_steps.json'; steps.parent.mkdir(); steps.write_text(json.dumps({'items':[{'id':'a','meaning':'new','step':'具體','next_text':'概要','at':'2026-12-26'}, {'id':'a','meaning':'old','at':'2026-12-25'}]}))
    path = tmp_path / 'db'; db.update(tmp_path, path)
    a = {r['id']:r for r in db.rows(path)}['a']
    assert (a['domain'],a['followup'],a['meaning']) == ('hkjc','已人手判','new')
    assert '具體' in a['next_step'] and db.index_entries()['EXP-20261224-25']['link'].endswith('range.md')
    steps.write_text('{"items":[]}'); (q / 'a.json').unlink(); out.unlink(); db.update(tmp_path, path, rebuild=True)
    a = {r['id']:r for r in db.rows(path)}['a']
    assert a['meaning'] == 'new' and a['output_exists'] == [False]
    exported = json.dumps(db.export(path), ensure_ascii=False)
    assert '~/secret' not in exported and 'a'*64 not in exported

def test_lock_is_not_corruption(tmp_path):
    import sqlite3
    import pytest
    path = tmp_path / 'db'; db.update(tmp_path, path)
    with sqlite3.connect(path) as con:
        con.execute('BEGIN EXCLUSIVE')
        with pytest.raises(sqlite3.OperationalError): db.update(tmp_path, path)
    assert not list(tmp_path.glob('*.corrupt-*'))

def test_judged_failed_and_dimension_failure(tmp_path):
    q = tmp_path / 'colab_queue/failed'; q.mkdir(parents=True)
    (q / 'a.json').write_text('{"id":"a"}')
    judge = tmp_path / 'colab_queue/judges/a/state.json'; judge.parent.mkdir(parents=True); judge.write_text('{"status":"judged","text":"REJECT"}')
    done = tmp_path / 'colab_queue/done'; done.mkdir(); (done / 'dim.json').write_text('{"id":"dim"}')
    dim = tmp_path / 'learning/dimension_checks/nba_daily/run/x.json'; dim.parent.mkdir(parents=True); dim.write_text('{"job":"dim","status":"failed","conclusion":"未有結果"}')
    path = tmp_path / 'db'; db.update(tmp_path, path)
    records = {r['id']:r for r in db.rows(path)}
    assert records['a']['followup'] == '已判' and records['dim']['followup'] == '判唔到'
    assert db.export(path)['rows'][0]['result'] != '已判'

def test_rebuild_matches_incremental_after_source_changes(tmp_path):
    q = tmp_path / 'colab_queue/done'; q.mkdir(parents=True)
    a = q / 'a.json'; a.write_text('{"id":"a","title":"one"}')
    path = tmp_path / 'db'; db.update(tmp_path, path)
    a.write_text('{"id":"a","title":"two","dir_manifest":{"sha256":"abc"}}')
    db.update(tmp_path, path); expected = db.rows(path)
    db.update(tmp_path, path, rebuild=True)
    assert db.rows(path) == expected and expected[0]['dir_manifest']['sha256'] == 'abc'

def test_sydney_date_and_export_filters(tmp_path):
    import sqlite3
    path = tmp_path / 'db'
    data = {'id':'a','title':'safe','followup':'等判','started':1798205400,'next_step':'/opt/local/test','meaning':'a'*64}
    with sqlite3.connect(path) as con:
        con.execute('create table jobs (id text primary key, data text not null)')
        con.execute('insert into jobs values (?,?)', ('a', json.dumps(data)))
    item = db.export(path)['rows'][0]
    assert item['started'] == '2026-12-26' and item['next_step'] == ''

def test_concurrent_updates_preserve_missing_history(tmp_path):
    import multiprocessing
    q = tmp_path / 'colab_queue/done'; q.mkdir(parents=True)
    (q / 'a.json').write_text('{"id":"a"}')
    path = tmp_path / 'db'; db.update(tmp_path, path)
    (q / 'a.json').unlink(); (q / 'b.json').write_text('{"id":"b"}')
    # 用獨立程序；macOS 喺多線程父程序 fork 會當機
    import subprocess
    code = 'import sys; sys.path.insert(0, sys.argv[1]); import colab_db; colab_db.update(sys.argv[2], sys.argv[3], True)'
    jobs = [subprocess.Popen([sys.executable, '-c', code, str(Path(db.__file__).parent), str(tmp_path), str(path)]) for _ in range(2)]
    assert [job.wait(30) for job in jobs] == [0, 0]
    assert {r['id'] for r in db.rows(path)} == {'a', 'b'}

def test_review_result_steps_and_superseded(tmp_path, monkeypatch):
    index = tmp_path / 'index'; index.write_text('| [EXP-20261226-03](x.md) | d | NBA | x | **已登記，等結果** |\n')
    monkeypatch.setattr(db, 'INDEX', index)
    q = tmp_path / 'colab_queue/done'; q.mkdir(parents=True)
    (q / 'a.json').write_text('{"id":"a","title":"EXP-20261226-03"}')
    (q / 'old.json').write_text('{"id":"old","superseded_by":"a","title":"EXP-20261226-03"}')
    judge = tmp_path / 'colab_queue/judges/a/state.json'; judge.parent.mkdir(parents=True); judge.write_text('{"status":"judged","text":"判決：值得再驗"}')
    steps = tmp_path / 'learning/colab_next_steps.json'; steps.parent.mkdir(); steps.write_text('{"items":[{"id":"a","next":"confirm","step":"設計確認實驗"}]}')
    path = tmp_path / 'db'; db.update(tmp_path, path)
    rows = {r['id']: r for r in db.export(path)['rows']}
    assert rows['a']['result'] == '判決：值得再驗' and rows['a']['next_step'] == '設計確認實驗'
    assert '已被取代' in rows['old']['result']

def test_dimension_rerun_uses_actual_job(tmp_path):
    q = tmp_path / 'colab_queue/done'; q.mkdir(parents=True)
    (q / 'old.json').write_text('{"id":"dim-n1-opp","superseded_by":"dim-n1-opp2"}')
    (q / 'new.json').write_text('{"id":"dim-n1-opp2"}')
    dim = tmp_path / 'learning/dimension_checks/nba_daily/run/opp.json'; dim.parent.mkdir(parents=True)
    dim.write_text('{"job":"dim-n1-opp2","round":"n1","dimension":"opp","conclusion":"值得跟"}')
    step = tmp_path / 'learning/colab_next_steps.json'; step.write_text('{"items":[{"id":"dim-n1-opp","meaning":"值得跟","step":"再驗"}]}')
    path = tmp_path / 'db'; db.update(tmp_path, path)
    rows = {r['id']:r for r in db.rows(path)}
    assert rows['dim-n1-opp2']['meaning'] == '值得跟' and not rows['dim-n1-opp']['meaning']

def test_index_requires_decision_and_latest_wins(tmp_path, monkeypatch):
    index = tmp_path / 'index'; index.write_text('- [EXP-20261224-37](new.md) — 收集中\n- [EXP-20261224-37](old.md) — REJECT\n')
    monkeypatch.setattr(db, 'INDEX', index)
    q = tmp_path / 'colab_queue/done'; q.mkdir(parents=True); (q / 'a.json').write_text('{"id":"a","title":"EXP-20261224-37"}')
    j = tmp_path / 'colab_queue/judges/a/state.json'; j.parent.mkdir(parents=True); j.write_text('{"status":"error"}')
    path = tmp_path / 'db'; db.update(tmp_path, path)
    row = db.rows(path)[0]
    assert row['followup'] == '判唔到' and row['exp_link'].endswith('new.md')

def test_bad_sources_and_missing_index_preserve_judgement(tmp_path, monkeypatch):
    index = tmp_path / 'index'; index.write_text('| [EXP-20261226-02](r.md) | d | NBA | x | **REJECT** |\n')
    monkeypatch.setattr(db, 'INDEX', index)
    q = tmp_path / 'colab_queue/done'; q.mkdir(parents=True); (q / 'a.json').write_text('{"id":"a","title":"EXP-20261226-02"}')
    j = tmp_path / 'colab_queue/judges/a/state.json'; j.parent.mkdir(parents=True); j.write_text('{"status":"judged","text":"判決：REJECT"}')
    path = tmp_path / 'db'; db.update(tmp_path, path)
    index.unlink(); j.write_text('{')
    step = tmp_path / 'learning/colab_next_steps.json'; step.parent.mkdir(); step.write_text('{"items":null}')
    dim = tmp_path / 'learning/dimension_checks/nba_daily/run/x.json'; dim.parent.mkdir(parents=True); dim.write_text('{"job":["bad"]}')
    db.update(tmp_path, path)
    row = db.rows(path)[0]
    assert row['followup'] == '已判' and row['judge_text'] == '判決：REJECT' and row['exp_link'].endswith('r.md')

def test_export_masks_embedded_sha(tmp_path):
    import sqlite3
    path = tmp_path / 'db'; sha = 'a' * 64
    with sqlite3.connect(path) as con:
        con.execute('create table jobs (id text primary key, data text not null)')
        con.execute('insert into jobs values (?,?)', ('a', json.dumps({'id':'a','followup':'等判','title':'中文'+sha,'next_step':'foo_'+sha})))
    assert sha not in json.dumps(db.export(path), ensure_ascii=False)

def test_long_verdict_and_ratio_export(tmp_path):
    import sqlite3
    path = tmp_path / 'db'
    row = {'id':'a','followup':'已判','judge_text':'說明'*350+'\nv5.2 判決：REJECT，1218/1218 場\n','next_step':'純分析，冇過關判決','step_kind':'read'}
    with sqlite3.connect(path) as con:
        con.execute('create table jobs (id text primary key, data text not null)')
        con.execute('insert into jobs values (?,?)', ('a', json.dumps(row)))
    item = db.export(path)['rows'][0]
    assert 'REJECT' in item['result'] and '1218/1218' in item['result'] and item['next_step'] == ''

def test_dimension_stale_failure_step(tmp_path):
    q = tmp_path / 'colab_queue/done'; q.mkdir(parents=True)
    (q / 'new.json').write_text('{"id":"dim-n1-opp2"}')
    dim = tmp_path / 'learning/dimension_checks/nba_daily/run/opp.json'; dim.parent.mkdir(parents=True)
    dim.write_text('{"job":"dim-n1-opp2","round":"n1","dimension":"opp","conclusion":"有線索"}')
    step = tmp_path / 'learning/colab_next_steps.json'; step.write_text('{"items":[{"id":"dim-n1-opp","next":"fix","meaning":"未能跑出","step":"查原因再補跑"}]}')
    path = tmp_path / 'db'; db.update(tmp_path, path)
    row = db.rows(path)[0]
    assert row['followup'] == '維度自判' and not row['meaning'] and not row['next_step']

def test_missing_judgement_sources_preserved(tmp_path):
    q = tmp_path / 'colab_queue/done'; q.mkdir(parents=True)
    (q / 'a.json').write_text('{"id":"a"}')
    (q / 'd.json').write_text('{"id":"dim"}')
    j = tmp_path / 'colab_queue/judges/a/state.json'; j.parent.mkdir(parents=True); j.write_text('{"status":"judged","text":"REJECT"}')
    dim = tmp_path / 'learning/dimension_checks/nba_daily/run/x.json'; dim.parent.mkdir(parents=True); dim.write_text('{"job":"dim","conclusion":"有線索"}')
    path = tmp_path / 'db'; db.update(tmp_path, path)
    j.unlink(); dim.unlink(); db.update(tmp_path, path)
    found = {r['id']:r for r in db.rows(path)}
    assert found['a']['followup'] == '已判' and found['a']['judge_text'] == 'REJECT'
    assert found['dim']['followup'] == '維度自判' and found['dim']['judge_text'] == '有線索'

def test_unstarted_index_not_manual_decision():
    assert not db.has_decision('未開（功效不足）：理想訊號 PASS 0.2')

def test_missing_queue_still_refreshes_other_sources(tmp_path, monkeypatch):
    index = tmp_path / 'index'; index.write_text('- [EXP-20261226-01](x.md) — 等結果\n'); monkeypatch.setattr(db, 'INDEX', index)
    q = tmp_path / 'colab_queue/done'; q.mkdir(parents=True); p = q / 'a.json'; p.write_text('{"id":"a","title":"EXP-20261226-01"}')
    j = tmp_path / 'colab_queue/judges/a/state.json'; j.parent.mkdir(parents=True); j.write_text('{"status":"error"}')
    path = tmp_path / 'db'; db.update(tmp_path, path); p.unlink()
    index.write_text('- [EXP-20261226-01](x.md) — REJECT\n')
    step = tmp_path / 'learning/colab_next_steps.json'; step.parent.mkdir(exist_ok=True); step.write_text('{"items":[{"id":"a","meaning":"新解讀"}]}')
    db.update(tmp_path, path, rebuild=True)
    row = db.rows(path)[0]
    assert row['source_missing'] and row['followup'] == '已人手判' and row['meaning'] == '新解讀'

def test_cards_and_show_reconcile_formal_decisions(tmp_path, monkeypatch):
    import importlib.util
    index = tmp_path / 'index'; index.write_text('- [EXP-20261226-01](x.md) — REJECT 只留兩組\n'); monkeypatch.setattr(db, 'INDEX', index)
    q = tmp_path / 'colab_queue/done'; q.mkdir(parents=True)
    (q / 'a.json').write_text('{"id":"a"}')
    (q / 'b.json').write_text('{"id":"b","title":"EXP-20261226-01"}')
    for ident, data in [('a', {'status':'judged','text':'判決：PASS'}), ('b', {'status':'error'})]:
        p = tmp_path / 'colab_queue/judges' / ident / 'state.json'; p.parent.mkdir(parents=True); p.write_text(json.dumps(data))
    p = tmp_path / 'learning/colab_next_steps.json'; p.parent.mkdir(); p.write_text(json.dumps({'items':[{'id':'a','title':'A','next':'read','next_text':'純分析，冇過關判決','step':'冇過關判決'}, {'id':'b','title':'B','next':'fix','next_text':'結果判唔到','step':'查原因再補跑'}]}))
    path = tmp_path / 'learning/colab_experiments.db'; db.update(tmp_path, path)
    script = Path(__file__).resolve().parents[3] / 'Horse_Racing_Dashboard/backend/services/learning_board_export.py'
    spec = importlib.util.spec_from_file_location('board_test', script); board = importlib.util.module_from_spec(spec); spec.loader.exec_module(board)
    cards = board.colab_next_steps(tmp_path)
    assert cards[0]['next_text'] == '判決：PASS' and not cards[0]['step']
    assert 'REJECT' in cards[1]['next_text'] and not cards[1]['step']
    assert 'PASS' in db.export(path)['rows'][0]['result'] and not db.export(path)['rows'][0]['next_step']

def test_analysis_without_formal_verdict_keeps_next_step(tmp_path):
    import sqlite3
    path = tmp_path / 'db'
    with sqlite3.connect(path) as con:
        con.execute('create table jobs (id text primary key, data text not null)')
        con.execute('insert into jobs values (?,?)', ('a', json.dumps({'id':'a','followup':'已判','judge_text':'分析結果供參考','next_step':'純分析，冇過關判決','step_kind':'read'})))
    assert db.export(path)['rows'][0]['next_step'] == '純分析，冇過關判決'

def test_unopened_with_formal_decision_is_manual():
    assert db.has_decision('做揀注用 REJECT（12 月未開）')
    assert db.has_decision('PASS（另一個 arm 未開）')
    assert not db.has_decision('未開（功效不足）：理想訊號 PASS 0.2')

def test_empty_database_rebuild(tmp_path):
    import sqlite3
    path = tmp_path / 'db'; sqlite3.connect(path).close()
    q = tmp_path / 'colab_queue/done'; q.mkdir(parents=True); (q / 'a.json').write_text('{"id":"a"}')
    db.update(tmp_path, path, rebuild=True)
    assert db.rows(path)[0]['id'] == 'a'

def test_review_cards_alias_and_sensitive_verdict(tmp_path):
    q = tmp_path / 'colab_queue/done'; q.mkdir(parents=True)
    (q / 'new.json').write_text('{"id":"dim-n1-opp2"}')
    dim = tmp_path / 'learning/dimension_checks/nba_daily/run/opp.json'; dim.parent.mkdir(parents=True)
    dim.write_text('{"job":"dim-n1-opp2","round":"n1","dimension":"opp","conclusion":"判決 /Users/private/file ' + 'a'*64 + '"}')
    steps = tmp_path / 'learning/colab_next_steps.json'
    steps.write_text('{"items":[{"id":"dim-n1-opp","next":"fix","next_text":"結果判唔到","step":"補跑"}]}')
    path = tmp_path / 'learning/colab_experiments.db'; db.update(tmp_path, path)
    script = Path(__file__).resolve().parents[3] / 'Horse_Racing_Dashboard/backend/services/learning_board_export.py'
    spec = importlib.util.spec_from_file_location('board_review', script); board = importlib.util.module_from_spec(spec); spec.loader.exec_module(board)
    card = board.colab_next_steps(tmp_path)[0]
    assert not card['step'] and '結果判唔到' not in card['next_text']
    assert '/Users/private' not in json.dumps(card) and 'a'*64 not in json.dumps(card)
    assert db.export(path)['rows'][0]['next_step'] == ''

def test_review_decision_word_order_and_power():
    assert db.has_decision('未開嗰組留待後續，另一組 PASS')
    assert not db.has_decision('理想訊號 PASS 0.2，功效不足未開')
    assert db.has_decision('REJECT_DEV')
    assert not db.has_decision('未開，等待資料')

def test_formal_verdict_replaces_read_step():
    verdict, stale = db.verdict_and_stale({'followup':'已判', 'judge_text':'判決：PASS', 'step_kind':'read', 'next_step':'純分析，冇過關判決'})
    assert verdict and stale
    assert not db.verdict_and_stale({'followup':'已判', 'judge_text':'分析', 'step_kind':'read'})[1]
    assert not db.has_decision('未開（功效不足）：理想訊號 PASS < 50%') and not db.has_decision('未開（功效不足）：理想訊號 PASS＝0.2')

def test_review_same_id_sensitive_judgement_filtered(tmp_path):
    q = tmp_path / 'colab_queue/done'; q.mkdir(parents=True)
    (q / 'a.json').write_text('{"id":"a"}')
    judge = tmp_path / 'colab_queue/judges/a/state.json'; judge.parent.mkdir(parents=True)
    judge.write_text(json.dumps({'status':'judged', 'text':'判決：PASS /Users/private/file ' + 'b'*64}))
    step = tmp_path / 'learning/colab_next_steps.json'; step.parent.mkdir(exist_ok=True)
    step.write_text('{"items":[{"id":"a","next":"fix","step":"重跑"}]}')
    path = tmp_path / 'learning/colab_experiments.db'; db.update(tmp_path, path)
    script = Path(__file__).resolve().parents[3] / 'Horse_Racing_Dashboard/backend/services/learning_board_export.py'
    spec = importlib.util.spec_from_file_location('board_sensitive', script); board = importlib.util.module_from_spec(spec); spec.loader.exec_module(board)
    text = json.dumps([board.colab_next_steps(tmp_path), db.export(path)])
    assert '/Users/private' not in text and 'b'*64 not in text


def test_shared_judge_covers_all_jobs(tmp_path):
    q = tmp_path / 'colab_queue'
    (q / 'done').mkdir(parents=True)
    for ident in ('a', 'b'):
        (q / 'done' / f'{ident}.json').write_text(json.dumps({'id': ident, 'args': {}}))
    state = q / 'judges/b/state.json'
    state.parent.mkdir(parents=True)
    state.write_text(json.dumps({'status': 'judged', 'args': ['{result:a}', '{result:b}']}))
    target = tmp_path / 'index.db'
    db.update(tmp_path, target)
    assert {r['followup'] for r in db.rows(target)} == {'已判'}


def test_shared_judge_ignores_drafts_and_bad_args(tmp_path):
    q = tmp_path / 'colab_queue'
    (q / 'done').mkdir(parents=True)
    for ident in ('a', 'b'):
        (q / 'done' / f'{ident}.json').write_text(json.dumps({'id': ident, 'args': {}}))
    for folder, state in [('.b.123', {'status': 'waiting', 'args': ['{result:a}']}),
                          ('broken', {'status': 'waiting', 'args': None}),
                          ('b', {'status': 'judged', 'args': ['{result:a}', '{result:b}']})]:
        p = q / 'judges' / folder / 'state.json'; p.parent.mkdir(parents=True); p.write_text(json.dumps(state))
    target = tmp_path / 'index.db'
    db.update(tmp_path, target)
    assert {r['followup'] for r in db.rows(target)} == {'已判'}


def test_shared_judge_with_failed_dependency_is_stuck(tmp_path):
    q = tmp_path / 'colab_queue'
    for folder, ident in [('done', 'a'), ('failed', 'b')]:
        p = q / folder / f'{ident}.json'; p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({'id': ident, 'args': {}}))
    p = q / 'judges/b/state.json'; p.parent.mkdir(parents=True)
    p.write_text(json.dumps({'status': 'waiting', 'args': ['{result:a}', '{result:b}']}))
    target = tmp_path / 'index.db'; db.update(tmp_path, target)
    assert {r['followup'] for r in db.rows(target)} == {'掛住'}


def test_shared_judge_implicit_owner_failure(tmp_path):
    q = tmp_path / 'colab_queue'
    for folder, ident in [('done', 'a'), ('failed', 'b')]:
        p = q / folder / f'{ident}.json'; p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({'id': ident, 'args': {}}))
    p = q / 'judges/b/state.json'; p.parent.mkdir(parents=True)
    p.write_text(json.dumps({'status': 'waiting', 'args': ['{result}/dimpit.json', '{result:a}/dimpit.json']}))
    target = tmp_path / 'index.db'; db.update(tmp_path, target)
    assert {r['followup'] for r in db.rows(target)} == {'掛住'}
