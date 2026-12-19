"""Synthetic only: document tracker projection and notification transitions."""
import importlib.util
from pathlib import Path
import sys

P=Path(__file__).resolve().parents[4]/'.agents/skills/hkjc_racing/hkjc_daily_auto/hkjc_forward_tracker.py'
spec=importlib.util.spec_from_file_location('hkjc_forward_audit_tracker',P)
tracker=importlib.util.module_from_spec(spec)
sys.modules[spec.name]=tracker
spec.loader.exec_module(tracker)


def item(key):
    return next(t for t in tracker.FORWARD_TESTS if t.key==key)


class FakeBoard:
    def __init__(self):self.rows=[]
    def row(self,key,label,experiment,**kw):return {'key':key,'label':label,**kw}
    def publish(self,domain,rows):self.rows=rows


def test_legacy_ready_and_frozen_verdict_not_replayed_on_migration(tmp_path,monkeypatch):
    test=item('energy_off')
    monkeypatch.setattr(tracker,'FORWARD_TESTS',(test,))
    monkeypatch.setattr(tracker,'_registered_tests',lambda *a,**kw:())
    board=FakeBoard();monkeypatch.setattr(tracker,'_forward_board',lambda:board)
    state={'forward_tracker':{'paired':{test.key:79}}}
    sent=[]
    def notify(message):sent.append(message);return True
    tracker.remind(state,root=tmp_path,ledger_path=None,notify=notify)
    assert len(sent)==1 and board.rows[0]['status']=='ready'
    assert board.rows[0]['note']=='已核實兩臂配對（上次評估）'
    state['forward_tracker']['judged']={test.key:{'line':'建議拎走能量（等你決定）',
        'count':60,'decided_at':'synthetic','passed':True,'first_enough_notify':True}}
    assert tracker.progress(test,root=tmp_path,ledger={},state=state)['status']=='decided'
    tracker.remind(state,root=tmp_path,ledger_path=None,notify=notify)
    assert len(sent)==1  # No reliable record that legacy decisions need replay.
    assert board.rows[0]['review_stage']=='awaiting_choice'
    assert board.rows[0]['status']=='ready'  # means frozen but awaiting human
    assert board.rows[0]['verdict'] is None  # regular harness stores passed/line, not verdict
    assert '建議' in board.rows[0]['note']


def test_both_keys_have_same_unjudged_ready_projection(tmp_path):
    for key,n in [('energy_off',79),('thin_shrink_post_live',70)]:
        test=item(key)
        assert test.minimum==60 and test.kind=='harness_ab' and not test.decided
        state={'forward_tracker':{'paired':{key:n}}}
        out=tracker.progress(test,root=tmp_path,ledger={},state=state)
        assert out['status']=='ready' and out['count']==n
        assert out['note']=='已核實兩臂配對（上次評估）'
        assert 'verdict' not in out


def test_compare_failure_leaves_above_threshold_paired_without_judgment(tmp_path,monkeypatch):
    test=item('thin_shrink_post_live')
    monkeypatch.setattr(tracker,'FORWARD_TESTS',(test,))
    monkeypatch.setattr(tracker,'_harness_count',lambda *args:70)
    monkeypatch.setattr(tracker,'_eligible_keys',lambda *args:set(range(70)))
    calls=[]
    def fake_cmd(cmd,**kwargs):
        calls.append(cmd)
        return (1,'synthetic failure') if cmd[2]=='compare' else (0,'ok')
    state={}
    lines=tracker.judge_ready(state,root=tmp_path,run_cmd=fake_cmd,harness=tmp_path/'harness.py',
                              python='python',out_dir=tmp_path/'out',stamp=lambda:'synthetic')
    assert len(calls)==3
    assert any('自動判失敗' in line for line in lines)
    assert test.key not in state['forward_tracker']['judged']
    assert state['forward_tracker']['paired'][test.key]==70
    out=tracker.progress(test,root=tmp_path,ledger={},state=state)
    assert out['status']=='ready' and out['review_stage']=='retry'
    assert '未有判決' in out['note'] and 'synthetic failure' not in out['note']
    report = tracker.section(state, root=tmp_path, ledger_path=None)
    assert '下次週檢重試' in report and 'synthetic failure' not in report


def test_newly_frozen_verdict_has_own_receipt_even_after_first_ready(tmp_path, monkeypatch):
    import json
    test=item('energy_off')
    monkeypatch.setattr(tracker,'FORWARD_TESTS',(test,))
    monkeypatch.setattr(tracker,'_registered_tests',lambda *a,**kw:())
    monkeypatch.setattr(tracker,'_harness_count',lambda *args:79)
    keys={('a',n) for n in range(79)}
    monkeypatch.setattr(tracker,'_eligible_keys',lambda *args:keys)
    board=FakeBoard()
    monkeypatch.setattr(tracker,'_forward_board',lambda:board)
    state={'forward_tracker':{'paired':{test.key:79}}}
    meta=state['forward_tracker']
    sent=[]
    def send(ok):
        return tracker.remind(state,root=tmp_path,ledger_path=None,notify=lambda m: sent.append(m) or ok)
    assert len(send(True))==1
    assert board.rows[0]['review_stage']=='verification'
    meta['paired_pending'][test.key]={'message':'obsolete'}
    def run(cmd,**kwargs):
        d={'races':79,'races_with_ranking_change':1,'verdict':{'detail':{
            'primary':{'gold':{'delta':0},'good_positional':{'delta':0}},
            'ranking':{'ndcg_at5':{'delta':0}}}}}
        Path(cmd[cmd.index('--out')+1]).write_text(json.dumps(d) if cmd[2]=='compare' else 'ok')
        return 0,'done'
    kwargs=dict(root=tmp_path,run_cmd=run,harness=tmp_path/'harness.py',
                python='python',out_dir=tmp_path/'out',stamp=lambda:'synthetic')
    tracker.judge_ready(state,**kwargs)
    assert meta['judged'][test.key]['verdict']=='tie'
    assert not send(False)
    assert test.key not in meta.get('verdict_notified',{})
    assert len(send(True))==1 and not send(True)
    assert len(sent)==3 and sent[1]==sent[2] and '打和' in sent[-1] and 'obsolete' not in sent[-1]
    assert test.key not in meta['paired_pending']
    assert board.rows[0]['status']=='decided'
    assert tracker.judge_ready(state,**kwargs)==[]


def test_comparison_malformed_or_unchanged_never_frozen(tmp_path,monkeypatch):
    import json
    test=item('thin_shrink_post_live')
    monkeypatch.setattr(tracker,'FORWARD_TESTS',(test,))
    monkeypatch.setattr(tracker,'_harness_count',lambda *args:70)
    monkeypatch.setattr(tracker,'_eligible_keys',lambda *args:{('a',i) for i in range(70)})
    state={}
    def run(cmd,**kwargs):
        out=Path(cmd[cmd.index('--out')+1])
        if cmd[2]!='compare':out.write_text('ok')
        elif payload is not None:out.write_text(payload)
        return 0,'irrelevant'
    def report(gold):
        return json.dumps({'races':70,'races_with_ranking_change':3,'verdict':{'detail':{
            'primary':{'gold':{'delta':gold},'good_positional':{'delta':0}},
            'ranking':{'ndcg_at5':{'delta':0}}}}})
    opts=dict(root=tmp_path,run_cmd=run,harness=tmp_path/'harness.py',python='python',
              out_dir=tmp_path/'out',stamp=lambda:'synthetic')
    path=tmp_path/'out'/test.experiment/test.key/'compare.json'
    path.parent.mkdir(parents=True)
    path.write_text(report(0.2))
    for payload in (None,'{','[]',report(True),report(float('nan')),report('0.1')):
        tracker.judge_ready(state,**opts)
        meta=state['forward_tracker']
        assert test.key not in meta['judged'] and test.key in meta['comparison_issues']
    payload=report(0.2)
    tracker.judge_ready(state,**opts)
    assert meta['judged'][test.key]['passed'] and test.key not in meta['comparison_issues']
