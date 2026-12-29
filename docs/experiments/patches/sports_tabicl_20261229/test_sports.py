"""EXP-20261229-02 research packaging, inference and judging."""
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def test_entry_points():
    import pack
    import remote
    import judge
    assert callable(pack.main) and callable(remote.main) and callable(judge.main)

import csv
import json
import os
import subprocess
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest
import pack
import remote
import judge

ENV = dict(os.environ, OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1', PYTHONDONTWRITEBYTECODE='1')


def test_identical_thresholds_have_identical_tails():
    # Adjacent bin has no possible outcome when the two cutoffs coincide.
    got = remote.survival(np.array([[.1,.2,.3,.4],[.2,.1,.2,.5]]), np.array([[1,1,2],[1,1,1]]))
    assert got[0,0] == got[0,1] and got[0,1] >= got[0,2]
    assert len(set(got[1])) == 1


def test_bad_line_feature():
    with pytest.raises(ValueError, match='average'):
        remote.cuts(pd.DataFrame({'z_minutes_m5':[20],'z_rate_e5_pts':[np.nan]}),'PTS')


def test_14_day_boundary():
    dates=pd.date_range('2025-01-01',periods=61)
    warm=remote.warm_dates(dates,'2025-03-01')
    assert warm.max()==pd.Timestamp('2025-02-15')
    assert not any(warm>pd.Timestamp('2025-02-15'))


def test_domain_gate(tmp_path):
    path=tmp_path/'trial.csv'
    head='game_id,date,player_id,stat,y'
    for h,row in [(head,'1,2026-12-01,4,PTS,1'),(head,'1,2026-10-29,4,PTS,1'),
                  (head+',odds','1,2025-01-01,4,PTS,1,2.5')]:
        path.write_text(h+'\n'+row+'\n')
        with pytest.raises(ValueError):
            pack.check_inputs([path],'nba')
    path.write_text(head+'\n1,2026-11-30,4,PTS,1\n')
    assert path.name in pack.check_inputs([path],'nba')
    with pytest.raises(ValueError,match='20'):
        pack.check_inputs([path]*21,'nba')


def test_packed_precision_and_size(tmp_path,monkeypatch):
    monkeypatch.setattr(pack,'LIMIT',90)
    f=pd.DataFrame(dict(game_id=range(20),date='2025-01-01',z_rate_e5_pts=1.23456789))
    paths=pack.split_csv(f,tmp_path,'part')
    import gzip
    data=[gzip.decompress(p.read_bytes()) for p in paths]
    assert len(paths)>1 and max(map(len,data))<=90
    assert all(b'1.234568' in chunk for chunk in data)
    assert sum(len(pd.read_csv(p)) for p in paths)==20


def tennis_fixture(scratch,queue):
    base=scratch/'dim-confirm-20261226/tennis2'
    base.mkdir(parents=True)
    # Only read the repository's registered column names from code.
    fields=['match_id','date','tour','surface','tier','y','z_rating_model','z_rating_surface',
            'z_rating_overall','z_serve_edge','z_form_edge','z_rank_edge','z_level_edge','z_round_edge',
            'z_pressure_edge','z_pressure_big','z_h2h_edge','z_rating_rank_gap','z_rating_has_rank',
            'z_h2h_n','z_serve_first','z_serve_second','z_serve_return','z_serve_ace','z_form_n90',
            'z_form_win10','z_form_opponent','z_level_n','z_level_surface_n','z_rank_top_n',
            'z_pressure_tiebreak','z_pressure_saved','z_rating_n']
    # Some unlabeled matches and missing prespecified tennis inputs are legitimate.
    data=[]
    for i in range(120):
        row={k:(i%5-2)/3 for k in fields}
        row.update(match_id=i+1,date=str(date(2024,1,1)+timedelta(days=7*(i//4))),
                   tour='ATP',tier='ATP_250',surface='hard',y='' if i%37==0 else i%2,
                   z_serve_first='' if i%3==0 else .4)
        data.append(row)
    frame=pd.DataFrame(data)
    frame.to_csv(base/'tennis.00.csv',index=False,float_format='%.7g')
    rows=pack.tennis_ref.read_rows([base/'tennis.00.csv'])
    cohort=pack.tennis_ref.scoring_rows(rows)
    sums,counts,walk={}, {}, []
    for mid,day in cohort.items():
        r=rows[mid]
        z=(int(mid)%3-1)*.2
        y=int(r['y'])
        sums[day]=sums.get(day,0.)+pack.tennis_ref.loss(y,z)
        counts[day]=counts.get(day,0)+1
        walk.append(dict(match_id=mid,date=r['date'],y=y,z_walk_forward=z))
    path=scratch/'tennis-live-20261228/out'
    path.mkdir(parents=True)
    pd.DataFrame(walk).to_csv(path/'walk_forward_pred.csv',index=False)
    days=sorted(sums)
    ref=queue/'results/tennis-alone-20261227-a/attempt-1'
    ref.mkdir(parents=True)
    (ref/'alone.json').write_text(json.dumps(dict(days=days,n=[counts[d] for d in days],
        part=[i*4//len(days) for i in range(len(days))],sums={'A':[sums[d] for d in days]})))


def nba_fixture(scratch,queue,python):
    root=scratch/'nba-model-20261224'
    table=root/'table'
    table.mkdir(parents=True)
    up=root/'up'
    up.mkdir()
    parts=[]
    for year in (2024,2025,2026):
        rows,labels=[],[]
        for i in range(192):
            day=str(date(year-1,10,1)+timedelta(days=i//8))
            key=dict(game_id=year*100+i//8,date=day,player_id=100+i%8)
            values=[(3,8,12,16,19,22,26,28,32,34,38,42)[i%12],
                    i%24,i%11,i%9,i%5]
            row=dict(**key,team_id=1,z_minutes_s=25.,z_minutes_m5=24.)
            for k,s in enumerate(remote.STATS,1):
                row['z_rate_s_'+s.lower()]=max(1.,8/k)
                row['z_rate_k_'+s.lower()]=3.
                row['z_rate_e5_'+s.lower()]=(.5,.24,.15,.08)[k-1]
            rows.append(row)
            for stat,value in zip(('MIN',*remote.STATS),values):
                labels.append(dict(**key,stat=stat,y=value))
        df=pd.DataFrame(rows)
        cols=[c for c in df if c.startswith('z_')]
        df.to_csv(table/f'feat.{year}.csv',index=False,float_format='%.5g')
        pd.DataFrame(labels).to_csv(table/f'label.{year}.csv',index=False)
        parts.append(pack.nba_season(table,year,cols,True))
    pd.concat(parts[::-1]).to_csv(up/'nba.00.csv.gz',index=False,float_format='%.7g')
    result=queue/'results/nba-stat-model-20261224/attempt-1'
    result.mkdir(parents=True)
    # Generate independent reference rows via the unmodified registered trainer.
    subprocess.run([python, str(HERE.parent/'nba_player_distribution_20261224/train.py')],
                   env={**ENV,'SMOKE':'1','XDEV':'cpu','NBA_ROOT':str(up)},check=True,capture_output=True)
    for name in ('model.json','pred.csv.gz'):
        (up/name).replace(result/name)
    return table,cols


@pytest.fixture(scope='module')
def artifacts(tmp_path_factory):
    folder=tmp_path_factory.mktemp('gpu-sports')
    # A separate CPU interpreter is optional when XGBoost lives in its own environment.
    python = os.environ.get('NBA_RESEARCH_PYTHON', sys.executable)
    scratch,queue=folder/'source',folder/'queue'
    table,cols=nba_fixture(scratch,queue,python)
    tennis_fixture(scratch,queue)
    out=folder/'pack'
    pack.build(out,scratch,queue,'both',fixture=True)
    result=folder/'out'
    result.mkdir()
    manifests=json.loads((out/'manifest.json').read_text())
    for name,spec in manifests['jobs'].items():
        script=out/(name+'.py')
        data=json.loads((out/(name+'.job.json')).read_text())
        cmd=[python if spec['kind']=='ref' else sys.executable,str(script),'--root',
             str(Path(data['input'][0]).parent),'--out',str(result),'-f','kernel.json']
        subprocess.run(cmd,env=ENV,check=True,capture_output=True)
        before=(result/(name+'.csv.gz')).read_bytes()
        subprocess.run(cmd,env=ENV,check=True,capture_output=True)
        assert before==(result/(name+'.csv.gz')).read_bytes()
    return out,result,table,cols


def test_end_to_end_system_python(artifacts,tmp_path):
    out,result,_,_=artifacts
    pred=tmp_path/'pairs.csv'
    cmd=['/usr/bin/python3','-I',str(HERE/'judge.py'),str(out),str(result)]
    real=subprocess.run(cmd,capture_output=True,text=True)
    assert real.returncode==2 and 'fixture' in json.loads(real.stdout)['error']
    success=subprocess.run(cmd+['--fixture','--tennis-pred',str(pred)],check=True,capture_output=True,text=True)
    data=json.loads(success.stdout.splitlines()[0])
    assert data['family']==3 and set(data['comparisons'])=={'NBA','T1','T2'}
    assert data['comparisons']['NBA']['rows']==192*4
    pairs=pd.read_csv(pred)
    assert len(pairs)==data['comparisons']['T2']['rows'] and pairs.match_id.is_unique
    assert not np.allclose(pairs.T1, pairs.A)
    assert np.allclose(pairs.T2,pairs.A+pairs.weight_T1*(pairs.T1-pairs.A))
    assert '模擬' in success.stdout.splitlines()[-1]


def test_reference_missing_and_conflicting(artifacts,tmp_path):
    _,_,table,cols=artifacts
    df=pd.read_csv(table/'label.2026.csv')
    (tmp_path/'feat.2026.csv').write_bytes((table/'feat.2026.csv').read_bytes())
    path=tmp_path/'label.2026.csv'
    for damaged in (df.iloc[1:],pd.concat([df,df.iloc[:1]]),df.assign(date='2020-01-01')):
        damaged.to_csv(path,index=False)
        with pytest.raises(ValueError):
            pack.nba_season(tmp_path,2026,cols,True)


def test_partial_duplicate_and_wrong_control(artifacts,tmp_path):
    out,result,_,_=artifacts
    from shutil import copytree
    copytree(result,tmp_path/'bad')
    bad=tmp_path/'bad'
    name='ref-2026'
    state=json.loads((bad/(name+'.json')).read_text())
    path=bad/(name+'.csv.gz')
    original=pd.read_csv(path)
    for change in ('missing','repeat','line','old','time','nonfinite'):
        f=original.copy()
        if change=='missing': f=f.iloc[1:]
        if change=='repeat': f=pd.concat([f,f.iloc[:1]])
        if change=='line': f.loc[0,'l1']+=1
        if change=='old': f.loc[0,'old_p']+=.01
        if change=='time': f.loc[0,'date']='2025-01-01'
        if change=='nonfinite': f.loc[0,'p1']=np.inf
        f.to_csv(path,index=False,compression='gzip')
        (bad/(name+'.json')).write_text(json.dumps(dict(state,sha256=judge.digest(path))))
        with pytest.raises(ValueError):
            judge.evaluate(out,[bad],'nba',True)
    with pytest.raises(ValueError,match='ambiguous'):
        judge.evaluate(out,[result,result],'tennis',True)


def test_nba_fit_sees_only_previous_season(monkeypatch):
    frame=pd.DataFrame(dict(date=['2020-08-01','2020-10-01','2021-08-31','2021-09-01','2022-06-01'],
                            game_id=range(5),player_id=range(5),z_minutes_m5=20,
                            z_rate_marker=range(5),y=['25|1|1|1|1']*5))
    for stat in remote.STATS:
        frame['z_rate_e5_'+stat.lower()]=.2
    def inspect(x,y,tests,n,model):
        assert set(x[:,1])=={1,2} and set(tests[:,1])=={3,4}
        return np.full((len(tests),n),1/n)
    monkeypatch.setattr(remote,'probabilities',inspect)
    folds=[]
    remote.nba(dict(season=2022,fake=True),frame,lambda k,r:folds.append((k,len(r))),set())
    assert folds==[(s,2) for s in remote.STATS]


def test_tennis_fit_respects_14_day_embargo(monkeypatch):
    frame=pd.DataFrame(dict(date=pd.date_range('2024-01-01',periods=40).strftime('%Y-%m-%d'),
                            match_id=range(40),y=[0,1]*20))
    te=frame.match_id.eq(30).to_numpy()
    helpers=dict(prepare=lambda x:x,setup=lambda x:dict(folds=[(frame.match_id.le(16).to_numpy(),te)]),
                 alone_inputs=lambda x,s:(x.y.to_numpy(),x[['match_id']].to_numpy(),[False],[]),
                 mirror=lambda x,d:x)
    def inspect(x,y,tests,n,model):
        assert set(x[:,0])==set(range(17))  # day 16 allowed, day 17 too recent
        assert set(tests[:,0])=={30}
        return np.tile([.2,.8],(len(tests),1))
    monkeypatch.setattr(remote,'probabilities',inspect)
    rows=[]
    remote.tennis(dict(helpers=helpers,folds=['2024-01-31'],fake=True),frame,lambda _,r:rows.append(r),set())
    assert rows[0].match_id.tolist()==[30]


def test_blending_uses_mature_oof_only(monkeypatch):
    # At day 14 and 27 the many losses from day 14 are not mature yet.
    start=date(2024,1,1)
    groups=[(0,1,1),(14,0,15),(27,0,1),(28,0,1)]
    raw=[]
    for offset,y,n in groups:
        for i in range(n):
            raw.append(dict(match_id=f'{offset}-{i}',date=str(start+timedelta(days=offset)),
                            y=y,a=.2,warm='True' if offset==0 else 'False'))
    monkeypatch.setattr(judge,'read',lambda _:iter(raw))
    monkeypatch.setattr(judge,'records',lambda *_:(({},dict(r,p=.8,a=.2 if r['warm']=='True' else '',
        fold='warm' if r['warm']=='True' else r['date'])) for r in raw))
    class Output(list):
        writerow=list.append
    o=Output()
    monkeypatch.setattr(judge,'interval',lambda *a:{})
    judge.tennis(Path('.'),{},[] ,o,None)
    assert {day:w for _,day,_,_,_,w,_ in o}=={start+timedelta(days=14):1.,
        start+timedelta(days=27):1.,start+timedelta(days=28):0.}


def test_torn_checkpoint_recovery_and_changed_input(artifacts,tmp_path):
    out,result,_,_=artifacts
    from shutil import copyfile
    name='tennis-1'
    job=json.loads((out/(name+'.job.json')).read_text())
    script=out/(name+'.py')
    copyfile(result/(name+'.csv.gz'),tmp_path/(name+'.csv.gz'))
    copyfile(result/(name+'.json'),tmp_path/(name+'.pending'))
    source=tmp_path/'input'
    source.mkdir()
    for p in job['input']:
        copyfile(p,source/Path(p).name)
    cmd=[sys.executable,str(script),'--root',str(source),'--out',str(tmp_path)]
    subprocess.run(cmd,env=ENV,check=True,capture_output=True)
    assert (tmp_path/(name+'.json')).read_bytes()==(result/(name+'.json')).read_bytes()
    next(source.iterdir()).write_text('changed')
    fail=subprocess.run(cmd,env=ENV,capture_output=True,text=True)
    assert fail.returncode and 'signature mismatch' in fail.stderr


def test_challenger_uses_registered_feature_precision(tmp_path):
    table = pd.DataFrame({
        'date': ['2025-01-01', '2025-01-02'], 'game_id': [1, 2],
        'player_id': [3, 3], 'team_id': [4, 4], 'stat': ['MIN|PTS|REB|AST|FG3M'] * 2,
        'y': ['25|10|2|1|0'] * 2, 'z_minutes_season': [34.667, 27.123],
    })
    registered = table.assign(z_minutes_season=[34.7, 27.1]).iloc[::-1]
    keys = ['date', *remote.NBA_KEYS]
    source = registered.set_index(keys)
    actual = pack.registered_features(table, source)
    assert actual.game_id.tolist() == [1, 2]
    assert actual.z_minutes_season.tolist() == [34.7, 27.1]
    for column, value in [('z_minutes_season', 36), ('team_id', 8), ('y', '25|9|2|1|0')]:
        with pytest.raises(ValueError):
            pack.registered_features(table.assign(**{column: value}), source)
    with pytest.raises(ValueError):
        pack.registered_features(table, source.iloc[:1])


def test_reference_at_the_same_cutoff_must_agree(monkeypatch):
    base = dict(game_id='1', player_id='3', stat='PTS', fold='PTS', y='8',
                date='2025-10-01', l0='4', l1='7', l2='9', old_line='7', old_p='.6')
    monkeypatch.setattr(judge, 'read', lambda _: iter([base]))
    rows = dict(base, p0='.8', p1='.5', p2='.3')
    monkeypatch.setattr(judge, 'records', lambda *args: [(None, rows)])
    manifest = dict(fixture=True, jobs={'nba-2026': dict(kind='nba', season=2026)})
    with pytest.raises(ValueError, match='parity'):
        judge.nba(Path('.'), manifest, [], lambda *args, **kwargs: {})


def test_rejudging_same_paired_csv(tmp_path, monkeypatch):
    def evaluate(packdir, dirs, domain, fixture, emit):
        emit.writerow(['abc', '2025-04-01', 1, .4, .7, .5, .55])
        return dict(comparisons={'T1': {'candidate': False}})
    monkeypatch.setattr(judge, 'evaluate', evaluate)
    path = tmp_path / 'pairs.csv'
    args = [str(tmp_path), str(tmp_path), '--tennis-pred', str(path)]
    assert judge.main(args) == 0
    content = path.read_bytes()
    assert judge.main(args) == 0 and path.read_bytes() == content
    path.write_text('previous unrelated content')
    assert judge.main(args) == 2 and path.read_text() == 'previous unrelated content'


def test_context_order_is_independent_of_input_order(monkeypatch):
    frame = pd.DataFrame(dict(
        date=['2023-10-01'] * 8200 + ['2024-10-02'], game_id=range(8201),
        player_id=range(8201), z_minutes_m5=20., z_rate_marker=range(8201),
        y=['22|11|4|3|1'] * 8201,
    ))
    for stat in remote.STATS:
        frame['z_rate_e5_' + stat.lower()] = .2
    observed = []

    def capture(x, y, query, classes, fake):
        observed.append(x[:, 1].copy())
        return np.full((len(query), classes), 1 / classes)
    monkeypatch.setattr(remote, 'probabilities', capture)
    for table in (frame, frame.sample(frac=1, random_state=7).reset_index(drop=True)):
        remote.nba(dict(season=2025, fake=True), table, lambda *args: None, set())
    assert len(observed[0]) == len(set(observed[0])) == 8192
    assert all(np.array_equal(x, observed[0]) for x in observed)


def test_judge_reports_losses_for_the_same_rows():
    import runpy
    shared = pack.ROOT / '.agents/skills/shared_wong_choi/day_bootstrap.py'
    bootstrap = runpy.run_path(str(shared))['paired_bootstrap']
    pairs = [('m1', '2025-01-01', .3, .2), ('m2', '2025-01-01', .6, .5),
             ('m3', '2025-01-02', .9, .8)]
    result = judge.interval(pairs, bootstrap)
    assert result['baseline_loss'] == pytest.approx(.6)
    assert result['candidate_loss'] == pytest.approx(.5)
    assert result['delta'] == pytest.approx(result['candidate_loss'] - result['baseline_loss'])


def test_nba_distribution_summary_uses_all_registered_lines(artifacts):
    out, result, _, _ = artifacts
    report = judge.evaluate(out, [result], 'nba', True)['comparisons']['NBA']
    reference = pd.read_csv(result / 'ref-2026.csv.gz')
    candidate = pd.read_csv(result / 'nba-2026.csv.gz')
    for stat in remote.STATS:
        for k in range(3):
            item = report['descriptive_lines'][stat][k]
            for field, frame in [('baseline_loss', reference), ('candidate_loss', candidate)]:
                part = frame[frame.stat == stat]
                values = [judge.loss(hit, p) for hit, p in
                          zip(part.y >= part[f'l{k}'], part[f'p{k}'])]
                assert item[field] == pytest.approx(sum(values) / len(values))
                assert item['rows'] == len(values)


def test_partial_fold_resumes_at_next_fold(artifacts, tmp_path):
    import runpy
    out, complete, _, _ = artifacts
    name = 'tennis-0'
    script = out / (name + '.py')
    namespace = runpy.run_path(str(script))
    root = Path(json.loads((out / (name + '.job.json')).read_text())['input'][0]).parent
    job = namespace['JOB']
    execute = namespace['execute']
    original = namespace['tennis']

    def stop_after_warm(job, frame, save, done):
        def interrupt(fold, rows):
            save(fold, rows)
            raise InterruptedError(fold)
        original(job, frame, interrupt, done)

    execute.__globals__['tennis'] = stop_after_warm
    with pytest.raises(InterruptedError, match='warm'):
        execute(job, root, tmp_path, script)
    state = json.loads((tmp_path / (name + '.json')).read_text())
    assert state['folds'] == ['warm'] and state['complete'] is False
    execute.__globals__['tennis'] = original
    execute(job, root, tmp_path, script)
    assert json.loads((tmp_path / (name + '.json')).read_text())['complete']
    path = name + '.csv.gz'
    pd.testing.assert_frame_equal(pd.read_csv(tmp_path / path), pd.read_csv(complete / path), check_exact=True)


def test_standalone_tennis_job_has_one_entry_point(artifacts):
    import ast
    out, _, _, _ = artifacts
    body = ast.parse((out / 'tennis-0.py').read_text()).body
    functions = [n.name for n in body if isinstance(n, ast.FunctionDef)]
    assert functions.count('main') == 1 and len(functions) == len(set(functions))
    assert {'prepare', 'alone_inputs', 'pick_rounds'} <= set(functions)
