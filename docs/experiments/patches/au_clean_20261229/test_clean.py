import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rebuild
import withdrawals
import prepare
import judge
from scratch_fields import active_roster

DAY = '2026-10-13'
RID = DAY+'|'+DAY+' Kilmore Race 1-7|2'
PED = ('sire','dam')


def obs(day='2026-09-10',venue='Belmont',finish=1):
    return dict(date=day,venue=venue,finish=finish,partial=False,**{'class':'省賽'})


def section(followups, opponent='Jadzia', cutoff=DAY):
    row = dict(source_race_date='2026-09-01', venue='Bendigo', race_no='2', own_finish=4,
               own_margin=1.0,opponent=opponent,opponent_finish=1,followups=followups)
    evidence = json.dumps(dict(schema='au/formline-evidence-v1',as_of=cutoff,rows=[row]))
    return ('- **🔗 賽績線:**\n  - **綜合評估:** ✅ 強 (1/1)\n'
            f'| 1 | 2026-09-01 | Bendigo R2 | 4 | [1] {opponent} (頭馬) | 省賽 | 出 1 次: 1 勝 | ✅ 強組 |\n'
            f'<!-- AU_FORMLINE_EVIDENCE:{evidence} -->\n- **🔧 引擎與距離:**\nKEEP')


def repair(text,idx=None,**kwargs):
    return rebuild.repaired_section(text,DAY,idx or {},trials=kwargs.get('trials',True),identity=kwargs.get('identity',False))


def test_opponent_trial_invalid_window_and_idempotence():
    normal = section([obs()])
    assert repair(normal) == (normal,{})
    assert repair('no formline') == ('no formline',{})
    s = section([obs(venue='First Start Barrier Trial'),obs(finish=0),obs(day=DAY),
                 obs(day='2026-09-01'),obs(day='2026-10-14'),obs(finish=2)])
    cleaned,stats = repair(s)
    assert stats == {'trial_or_invalid':2,'outside_window':3}
    assert '出 1 次: 0 勝' in cleaned and cleaned.endswith('- **🔧 引擎與距離:**\nKEEP')
    assert repair(cleaned) == (cleaned,{})
    assert repair(section([obs()],cutoff='2026-10-12'))[1] == {'wrong_as_of':1}
    assert repair(section([obs()]).split('<!--')[0])[1] == {'unverifiable_summary':1}


@pytest.mark.parametrize('name',['All Business','No Drama'])
def test_pedigree_priors_and_ambiguous_followup(name):
    slug = rebuild.build_slug(name)
    source = (slug,'2026-09-01','bendigo')
    follow = (slug,'2026-09-10','belmont')
    t = section([obs()],name)
    idx = {source:{('2',1,PED):'2026-09-02'},follow:{('6',1,PED):'2026-10-12'}}
    assert repair(t,idx,identity=True) == (t,{})
    idx[follow] = {('6',1,('other','dam')):'2026-10-12'}
    proof = []
    fixed,counts = rebuild.repaired_section(t,DAY,idx,identity=True,trials=False,proof=proof)
    assert counts == {'other_pedigree':1} and '未有出賽' in fixed
    assert [(r['opponent'],r['status']) for r in proof] == [(slug,'other_pedigree')]
    assert proof[0]['source_pedigrees']==[PED] and proof[0]['followup_pedigrees']==[('other','dam')]
    assert repair(fixed,idx,identity=True,trials=False) == (fixed,{})
    # Same-day observation cannot establish identity before scoring.
    idx[follow] = {('6',1,PED):DAY}
    assert repair(t,idx,identity=True)[1] == {'unresolved_pedigree':1}
    idx[follow][('6',1,('other','dam'))] = '2026-10-10'
    idx[follow][('6',1,PED)] = '2026-10-11'
    assert repair(t,idx,identity=True)[1] == {'unresolved_pedigree':1}


def test_scratch_clock_and_roster():
    def snapshot(ts,status,inplay=False):
        return dict(ts=ts,status='OPEN',inplay=inplay,runners=[dict(id=7,status=status)])
    snaps = [snapshot(1,'ACTIVE'),snapshot(4,'REMOVED'),snapshot(5,'ACTIVE',True)]
    assert withdrawals.at_cutoff(snaps,3,10)[7][1] == 'ACTIVE'
    assert withdrawals.at_cutoff(snaps,4,10)[7] == (4,'REMOVED')
    assert withdrawals.at_cutoff(snaps,None,10) == withdrawals.at_cutoff(snaps,10,10) == {}
    with pytest.raises(ValueError,match='conflicting'):
        withdrawals.at_cutoff(snaps+[snapshot(4,'ACTIVE')],4,10)
    assert active_roster({'1':{},'2':{},'3':{}},{2}) == {'1':{},'3':{}}
    with pytest.raises(ValueError):
        active_roster({'1':{}},{2})


def test_market_identity_legacy_named_and_conflicting():
    field = pd.DataFrame(dict(race_id=[RID]*2,horse=['A','B'],horse_no=[1,2]))
    m = dict(name='R2 1200m',market='M',venue='Kilmore',start=DAY+'T01:00:00Z',
             runners=[dict(id=10,name='1. A'),dict(id=11,name='B')])
    assert withdrawals.choose_market(field,[m])[1] == {1:('a',10),2:('b',11)}
    assert withdrawals.choose_market(field,[m,{**m,'market':'N'}]) is None
    assert withdrawals.choose_market(field,[{**m,'venue':'Kilmore East'}]) is None
    assert withdrawals.choose_market(field,[{**m,'runners':[dict(id=10,name='1. B')]}]) is None


def inputs():
    cols = prepare.FROZEN['input_columns']
    f = pd.DataFrame([[RID,DAY,n,'horse'+str(n),*([float(n)]*(len(cols)-4))] for n in range(1,6)],columns=cols)
    f.field_size = 5
    l = f[prepare.KEY].assign(finish_pos=[1.,2.,3.,np.nan,np.nan],sp=[3.,4.,5.,6.,7.])
    return f,l


def test_66_align_missing_labels_removed_and_pack(tmp_path):
    f,l = inputs()
    np.testing.assert_array_equal(prepare.aligned(f,f.iloc[::-1],set()).horse_no,f.horse_no)
    with pytest.raises(ValueError,match='roster'):
        prepare.aligned(f,f.iloc[:-1],set())
    with pytest.raises(ValueError,match='horse/date'):
        prepare.aligned(f,f.assign(horse='bad'),set())
    new = prepare.aligned(f,f.iloc[:-1],{(RID,5)})
    result = prepare.difference(f,new,l,tmp_path/'diff.csv')
    assert result['labelled_changed'] == 3 and result['raw'] == 0 and result['removed'] == 1
    assert len(result['per_column']) == 66
    assert prepare.difference(f,f,l,tmp_path/'aa.csv')['relative_or_raw'] == 0
    hashes = prepare.pack(new,l,tmp_path/'pack')
    assert prepare.pack(new,l,tmp_path/'pack') == hashes
    staged = pd.read_csv(tmp_path/'pack/rows_0.csv')
    assert staged.horse_no.tolist() == [1,2,3,4] and pd.isna(staged.finish_pos.iloc[-1])
    assert not {'horse','sp','settled','prior'} & set(staged)
    with pytest.raises(ValueError):
        prepare.pack(f.assign(date='2026-11-24'),l,tmp_path/'bad')
    with pytest.raises(ValueError,match='missing label key'):
        prepare.pack(f,l.iloc[:-1],tmp_path/'missing')


def test_judge_lock_folds_and_pairing():
    f,l = inputs()
    days = pd.date_range(end=DAY,periods=61).strftime('%Y-%m-%d').tolist()
    pred = f[prepare.KEY+['date']].assign(fold=0,p_win=.2,p_top3=.6)
    panel = judge.paired_panel(f,l,pred,days)
    with pytest.raises(ValueError,match='incomplete'):
        judge.paired_panel(f,l,pred.iloc[:-1],days)
    with pytest.raises(ValueError,match='misdated'):
        judge.paired_panel(f,l,pred.assign(fold=1),days)
    with pytest.raises(ValueError,match='probability'):
        judge.paired_panel(f,l,pred.assign(p_win=np.nan),days)
    scored,_ = judge.score(judge.eligible(panel,set()),'fixed')
    assert len(scored) == 5
    aa = judge.compare(scored,scored,market=False)
    assert aa['nll']['mean'] == aa['first']['mean'] == aa['four']['mean'] == 0
    revised = judge.eligible(scored,{(RID,5)})
    assert len(revised) == 4 and revised.finish_pos.isna().sum() == 1
    assert judge.compare(scored,revised,market=False)['nll']['mean'] > 0


def test_fixed_probability_component_uses_only_keyed_engine_scores():
    f,l=inputs()
    days=pd.date_range(end=DAY,periods=61).strftime('%Y-%m-%d').tolist()
    pred=f[prepare.KEY+['date']].assign(fold=0,p_win=.2,p_top3=.6)
    panel=judge.paired_panel(f,l,pred,days)
    new=f.copy()
    new.loc[0,'ability']+=1
    a=judge.fixed_probability_component(panel,f)
    b=judge.fixed_probability_component(panel,new.iloc[::-1])
    assert a.p_win.equals(b.p_win) and a['lt'].equals(b['lt'])
    np.testing.assert_allclose((b.score-a.score).values,[judge.FROZEN['blend_weights'][0]/10,0,0,0,0])
    with pytest.raises(ValueError,match='unmatched'):
        judge.fixed_probability_component(panel,new.iloc[1:])


def test_separate_verified_trials_and_unavailable_rows():
    base,_ = inputs()
    modified = base.copy()
    modified.loc[[0,1],'ability'] = 60
    audit = [{'race_id':RID,'horse_no':1,'arm':'trial','counts':{'unverifiable_summary':1}},
             {'race_id':RID,'horse_no':2,'arm':'trial','counts':{'trial_or_invalid':2}}]
    verified, unknown = prepare.split_evidence_controls(base,modified,audit)
    assert verified.ability.tolist() == [1,60,3,4,5]
    assert unknown.ability.tolist() == [60,2,3,4,5]


def test_cloud_runner_normal_entrypoint_and_manifest(tmp_path, monkeypatch):
    import types
    import importlib.metadata
    import runpy
    from sklearn.dummy import DummyClassifier
    class Stub(DummyClassifier):
        def __init__(self,random_state,n_estimators):
            self.n_estimators = n_estimators
            super().__init__(strategy='prior',random_state=random_state)
    monkeypatch.setitem(sys.modules,'tabicl',types.SimpleNamespace(TabICLClassifier=Stub))
    monkeypatch.setitem(sys.modules,'torch',types.SimpleNamespace(cuda=types.SimpleNamespace(is_available=lambda:False)))
    monkeypatch.setattr(importlib.metadata,'version',lambda _: '2.2.1')
    frames, labels = [], []
    for d in pd.date_range('2026-08-05',periods=62).strftime('%Y-%m-%d'):
        f,l = inputs()
        f['date'] = d
        f['race_id'] = l['race_id'] = RID.replace(DAY,d)
        l['finish_pos'] = [1,2,3,4,np.nan]
        frames.append(f)
        labels.append(l)
    pack = tmp_path/'job'
    hashes = prepare.pack(pd.concat(frames),pd.concat(labels),pack)
    path = pack/'run.py'
    # Redirect only the worker filesystem root. The staged runner calls its ordinary main.
    path.write_text(path.read_text().replace("Path('/content')",f"Path({str(pack)!r})"))
    runpy.run_path(str(path),run_name='__main__')
    receipt = json.loads((pack/'receipt.json').read_text())
    assert receipt['runtime']['device']=='cpu'
    assert receipt['inputs'] == hashes and receipt['pred_sha256'] == prepare.digest(pack/'pred.csv')
    preds = pd.read_csv(pack/'pred.csv')
    assert len(preds) == 10 and preds.fold.eq(0).all()
    (pack/'rows_0.csv').write_text('wrong')
    with pytest.raises(ValueError,match='checksum mismatch'):
        runpy.run_path(str(path),run_name='__main__')


def test_refit_uses_prior_folds_and_refits_three_weights():
    f,l = inputs()
    days = pd.date_range('2026-08-05',periods=91).strftime('%Y-%m-%d').tolist()
    frames, labs, predictions = [], [], []
    for k,(_,test) in enumerate(judge.folds(days)):
        for d in test:
            rid = RID.replace(DAY,d)
            frames.append(f.assign(race_id=rid,date=d))
            labs.append(l.assign(race_id=rid))
            predictions.append(pd.DataFrame(dict(race_id=rid,date=d,fold=k,horse_no=f.horse_no,
                                                 p_win=[.2,.35,.1,.25,.1],p_top3=.6)))
    panel = judge.paired_panel(pd.concat(frames),pd.concat(labs),pd.concat(predictions),days)
    scored,fit = judge.score(panel,'refit')
    assert scored.fold.min() == 1 and set(fit['prior_fold']) == {1,2}
    assert len(fit['all_dev_for_future_only']['blend_weights']) == 2
    assert np.isfinite(fit['all_dev_for_future_only']['engine_weight'])
    altered = panel.copy()
    altered.loc[altered.fold>0,'finish_pos'] = 6-altered.loc[altered.fold>0,'finish_pos'].fillna(5)
    _,other = judge.score(altered,'refit')
    assert fit['prior_fold'][1] == other['prior_fold'][1]


def test_status_join_keeps_unknown_and_rejects_contradictory_result(tmp_path):
    f,l = inputs()
    day_dir = tmp_path/'log'/DAY
    day_dir.mkdir(parents=True)
    meet = tmp_path/RID.split('|')[1]
    meet.mkdir()
    stamp = DAY+'T01:00:00Z'
    (meet/'Race_2_Logic.json').write_text(json.dumps({'race_analysis':{'full_time_speed':{'prediction_at':stamp}}}))
    market = dict(name='R2 1200m',market='M',venue='Kilmore',start=DAY+'T02:00:00Z',
                  runners=[dict(id=n,name='horse'+str(n)) for n in range(1,6)])
    (day_dir/'catalogue.jsonl').write_text(json.dumps(market))
    settled = dict(market='M',status='CLOSED',runners=[dict(id=n,status=status) for n,status in enumerate(
        ['WINNER','LOSER','LOSER','LOSER','REMOVED'],1)])
    (day_dir/'settle.jsonl').write_text(json.dumps(settled))
    late = {'market':'M','ts':withdrawals.timestamp(stamp)+1,'inplay':False,'status':'OPEN','runners':[{'id':5,'status':'REMOVED'}]}
    (day_dir/'snapshots.jsonl').write_text(json.dumps(late))
    def build():
        return withdrawals.build(f,l,root=tmp_path/'log',au=tmp_path)
    got = build()
    assert got.prior.isna().all() and got.settled.eq('REMOVED').sum() == 1
    assert got.loc[got.horse_no==4,'settled'].iloc[0] == 'LOSER'
    pd.testing.assert_frame_equal(got, build())
    l.loc[4,'finish_pos'] = 5
    with pytest.raises(ValueError,match='removed with finish'):
        build()


def test_suite_distinguishes_missing_forecast_from_incomplete_receipt(tmp_path):
    (tmp_path/'prediction_aliases.json').write_text(json.dumps({'official':'dec24','scratch':'dec24'}))
    assert judge.missing_contexts(('official','scratch'),tmp_path) == []
    assert judge.missing_contexts(('official','combined'),tmp_path) == ['combined']
    directory = tmp_path/'predictions'/'combined'
    directory.mkdir(parents=True)
    (directory/'pred.csv').write_text('partial')
    with pytest.raises(ValueError,match='incomplete'):
        judge.missing_contexts(('combined',),tmp_path)
    (directory/'receipt.json').write_text('{}')
    assert judge.missing_contexts(('combined',),tmp_path) == []


def test_exposure_reconciles_individual_cases_by_key(tmp_path):
    f,l = inputs()
    observations = l[prepare.KEY+['finish_pos']].assign(evidence=True,observations=[1,2,0,1,2],
                                                         trials=[1,0,0,1,1],fit=[True,True,True,False,True])
    observations.to_csv(tmp_path/'exposure_local.csv.gz',index=False)
    verified = f.copy()
    verified.loc[0,'f_formline_score'] += 4.0
    prepare.verify_exposure({'v3':f,'official':f,'verified':verified.iloc[::-1]},
                            [{'arm':'identity','race_id':RID,'horse_no':1,'counts':{'other_pedigree':2}}],tmp_path)
    j = json.loads((tmp_path/'case_verification.json').read_text())
    assert j['only_trial']==2 and j['only_trial_changed']==1 and j['only_trial_range']==[0,4]
    assert j['other_pedigree']==dict(observations=2,rows=1,labelled=1,fit=1)
    observations.iloc[1:].to_csv(tmp_path/'exposure_local.csv.gz',index=False)
    with pytest.raises(ValueError,match='missing archived evidence'):
        prepare.verify_exposure({'official':f},[],tmp_path)


def test_no_prerace_withdrawals_preserves_source_file_exactly(tmp_path,monkeypatch):
    import scratch_fields
    f,_ = inputs()
    f.loc[0,'ability'] = 0.12345678901234566
    for arm in ('official','clean'):
        f.to_csv(tmp_path/(arm+'.csv.gz'),index=False)
    pd.DataFrame(columns=prepare.KEY+['prior']).to_csv(tmp_path/'status_local.csv.gz',index=False)
    monkeypatch.setattr(scratch_fields,'OUT',tmp_path)
    for _ in range(2):
        scratch_fields.main()
        for base,candidate in [('official','scratch'),('clean','combined')]:
            assert (tmp_path/(base+'.csv.gz')).read_bytes() == (tmp_path/(candidate+'.csv.gz')).read_bytes()


def test_rejected_repack_cannot_leave_a_published_job(tmp_path):
    f,l = inputs()
    prepare.pack(f,l,tmp_path)
    with pytest.raises(ValueError):
        prepare.pack(f.assign(date='2026-11-24'),l,tmp_path)
    assert not (tmp_path/'job.json').exists()
    assert not (tmp_path/'manifest.json').exists()
    prepare.pack(f,l,tmp_path)
    assert json.loads((tmp_path/'manifest.json').read_text())['inputs']['rows_0.csv'] == prepare.digest(tmp_path/'rows_0.csv')


def test_identity_only_preserves_an_unrelated_stale_summary():
    original = section([obs()],cutoff='2026-10-12')
    assert repair(original,trials=False,identity=True) == (original,{})


def test_opponent_table_disagreement_cannot_move_one_horses_strength_to_another():
    s = section([obs(venue='Barrier Trial')])
    entry = json.loads(rebuild.EVIDENCE.search(s)[1])
    entry['rows'].append({**entry['rows'][0],'opponent':'Second Horse','opponent_finish':2,'followups':[obs(finish=4)]})
    s = rebuild.EVIDENCE.sub(lambda _: '<!-- AU_FORMLINE_EVIDENCE:'+json.dumps(entry)+' -->',s)
    line = next(line for line in s.splitlines() if '[1] Jadzia' in line)
    s = s.replace(line,line.replace('[1] Jadzia','[2] Second Horse')+'\n'+line)
    cleaned,stats = repair(s)
    assert stats['table_mismatch'] == 1
    assert '[2] Second Horse (亞軍) | 省賽 | 出 1 次: 0 勝 | ❌ 弱組' in cleaned


def test_sealed_card_requires_both_number_and_name():
    card = '2. Another Horse (7)\n3. No Drama - status:Scratched\n'
    assert withdrawals.card_state(card,2,'Another Horse') == 'listed'
    assert withdrawals.card_state(card,3,'No Drama') == 'removed'
    assert withdrawals.card_state(card,3,'Another Horse') == 'name_mismatch'
    assert withdrawals.card_state(card,4,'No Drama') == 'absent'
    with pytest.raises(ValueError,match='duplicate'):
        withdrawals.card_state(card+card,3,'No Drama')


def test_dev_card_roster_scan_keeps_unknown_results_separate(tmp_path):
    f,_=inputs()
    folder=tmp_path/RID.split('|')[1]
    folder.mkdir()
    assert withdrawals.card_rosters(f,tmp_path)['scratched_runners']==0
    (folder/'10-13 Race 2 Racecard.md').write_text('1. horse1\n2. horse2 - status:Scratched\n8. Extra - status:Scratched\n')
    result=withdrawals.card_rosters(f,tmp_path)
    assert result['cards_with_scratches']==1 and result['scratched_runners']==2
    assert result['roster_intersection']==[{'race_id':RID,'horse_no':2}]
    assert withdrawals.card_rosters(f,tmp_path)==result


def test_unmatched_opponent_profile_cannot_silently_drop_a_row():
    with pytest.raises(ValueError,match='profiles'):
        rebuild.anchors.render_form_lines([{}],[],DAY)


def test_archived_table_checks_evidence_length_as_well_as_opponent_keys():
    import inventory
    b = rebuild.BLOCK.search(section([obs()]))[0]
    e = json.loads(rebuild.EVIDENCE.search(b)[1])
    lines = rebuild.opponent_lines(b)
    assert inventory.table_issues(lines,e,DAY) == []
    assert 'source_row_count' in inventory.table_issues([],e,DAY)
    assert 'different_cutoff_or_schema' in inventory.table_issues(lines,e,'2026-10-14')


def test_status_uses_archive_only_with_identical_d11_ability_and_context(tmp_path,monkeypatch):
    monkeypatch.setattr(judge,'OUT',tmp_path)
    aliases={'official':'dec24','scratch':'dec24'}
    (tmp_path/'prediction_aliases.json').write_text(json.dumps(aliases))
    (tmp_path/'context_manifest.json').write_text(json.dumps({'same_d11_context':{'official':'dec24'}}))
    (tmp_path/'judge-dec24-dec24-paired-fixed.json').write_text('{}')
    judge.main(['--status'])
    status=json.loads((tmp_path/'suite_status.json').read_text())
    assert status['dec24-official-paired-fixed']['identical_d11_inputs']==['dec24','dec24']
    assert status['official-scratch-paired-fixed']=={'ready_to_evaluate':True}
    assert status['v3-combined-paired-fixed']=={'missing_predictions':['combined']}


def test_suite_covers_same_runtime_entrypoint_and_proven_noop(tmp_path,monkeypatch):
    monkeypatch.setattr(judge,'OUT',tmp_path)
    aliases={'scratch':'official'}
    (tmp_path/'prediction_aliases.json').write_text(json.dumps(aliases))
    (tmp_path/'context_manifest.json').write_text(json.dumps({'same_d11_context':aliases}))
    judge.main(['--status'])
    status=json.loads((tmp_path/'suite_status.json').read_text())
    assert status['v3_control-official-paired-fixed']['missing_predictions']==['official','v3_control']
    assert status['official-combined-paired-fixed']['missing_predictions']==['combined','official']
    same=status['official-scratch-paired-fixed']
    assert same['missing_predictions']==['official']
    assert same['fixed_score_delta_from_identical_inputs']==0
    assert 'fixed_score_delta_from_identical_inputs' not in status['official-official-change-fixed']
    stages=[k.rsplit('-',1)[1] for k in status]
    assert max(i for i,s in enumerate(stages) if s=='fixed') < min(i for i,s in enumerate(stages) if s!='fixed')


def test_materialize_rechecks_every_arm_and_preserves_the_last_complete_result(tmp_path):
    source=tmp_path/'shards'
    source.mkdir()
    f,_=inputs()
    meeting=RID.split('|')[1]
    part={arm:f.to_dict('records') for arm in rebuild.ARMS}
    part['audit']=[]
    file=source/(meeting+'.json')
    file.write_text(json.dumps(part))
    roster=f.assign(meeting=meeting)
    rebuild.materialize(source,roster,tmp_path)
    for arm in rebuild.ARMS:
        pd.testing.assert_frame_equal(pd.read_csv(tmp_path/(arm+'.csv.gz')),f,check_dtype=False)
    saved=(tmp_path/'clean.csv.gz').read_bytes()
    part['clean'][0]['horse']='wrong'
    file.write_text(json.dumps(part))
    with pytest.raises(ValueError,match='incomplete meeting'):
        rebuild.materialize(source,roster,tmp_path)
    assert (tmp_path/'clean.csv.gz').read_bytes()==saved
