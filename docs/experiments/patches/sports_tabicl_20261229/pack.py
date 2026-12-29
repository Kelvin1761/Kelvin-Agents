"""Build immutable local judging manifests and standalone Colab jobs. Never submits."""
import argparse
import ast
from datetime import date
import gzip
import io
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT / '.agents/scripts'))
sys.path.insert(0, str(HERE.parent / 'tennis_mlalone_20261227'))
sys.path.insert(0, str(HERE))
import colab_queue as queue
import vs_production as tennis_ref
import remote

ROWS = {2022: 20439, 2023: 20086, 2024: 20000, 2025: 20201, 2026: 20753}
SCRATCH = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch')
QUEUE = Path.home() / 'WongChoiData/WongChoiControl/colab_queue'
LIMIT = 10_000_000


def write(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1, allow_nan=False))


def check_inputs(paths, domain):
    if not 0 < len(paths) <= 20:
        raise ValueError('need 1–20 input files')
    cutoff = queue.domain_dev_end(domain)
    import dev_inventory
    blocked = {date.fromisoformat(s) for s in dev_inventory.NBA_HOLDOUT_DAYS} if domain == 'nba' else set()
    for p in paths:
        if p.stat().st_size > LIMIT:
            raise ValueError('input exceeds size limit')
        if p.suffix == '.gz':
            with gzip.open(p, 'rb') as f:
                if len(f.read(LIMIT+1)) > LIMIT:
                    raise ValueError('uncompressed input exceeds size limit')
        queue.validate_domain_csv(p, domain, cutoff, blocked)
    return {p.name: remote.digest(p) for p in paths}


def trainer():
    p = HERE.parent / 'nba_player_distribution_20261224/train.py'
    if remote.digest(p) != 'e8e9cfe48e2bfda46b396e20bdc838cb669bad297a2b24f592eaa1183f760253':
        raise ValueError('registered trainer changed')
    # Adapt the old top-level program at its I/O boundaries only.
    src = p.read_text().split('pd.concat(rows).to_csv(')[0]
    edits = {
        "bool(os.environ.get('SMOKE')), os.environ.get('XDEV', 'cuda')": "FIXTURE, ('cpu' if FIXTURE else 'cuda')",
        "os.environ.get('NBA_ROOT', '/content')": "REFERENCE_ROOT",
        "[2026] if SMOKE else [2022, 2023, 2024, 2025, 2026]": "[SEASON]",
        "    for s in STATS:": "    for s in STATS:\n        if s in FINISHED:\n            continue",
        "rows.append(g)": "emit(g, D['avg'], t.iloc[te], s)",
        "sorted(glob.glob(f'{ROOT}/nba.*.csv*'))": "REFERENCE_FILES",
    }
    for old, new in edits.items():
        if src.count(old) != 1:
            raise ValueError('registered trainer interface changed')
        src = src.replace(old, new)
    return src


def tennis_helpers():
    """Bundle just the registered A definitions used for features, dates and OOF."""
    shared = ROOT / '.agents/skills/shared_wong_choi'
    sources = (
        (shared / 'dimension_deep_remote.py', 'LGB losses'),
        (shared / 'dimension_deep_tennis.py', 'DIMS prepare'),
        (HERE.parent / 'tennis_tree_20261226/remote.py', 'PARTS daily_folds setup'),
        (HERE.parent / 'tennis_mlalone_20261227/remote.py',
         'GRID SERVE CONTEXT alone_inputs mirror booster odd selection_split pick_rounds'),
    )
    blocks = []
    for path, names in sources:
        source = path.read_text()
        lines = source.splitlines(keepends=True)
        definitions = {}
        for node in ast.parse(source).body:
            if isinstance(node, ast.FunctionDef):
                name = node.name
            elif isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
                name = node.targets[0].id
            else:
                continue
            definitions[name] = node
        for name in names.split():
            node = definitions[name]
            blocks.append(''.join(lines[node.lineno-1:node.end_lineno]))
    return '\n\n'.join(blocks)


def job(out, final, manifest, paths, hashes, name, kind, folds, *, schema='', season=None, fixture=False):
    timeout = {'nba':9000, 'ref':2100, 'tennis':5400}[kind]
    config = dict(timeout=timeout,name=name, kind=kind, inputs=hashes, folds=folds, season=season, fake=fixture)
    prefix = ''
    deps = ['tabicl==2.2.1']
    if kind == 'tennis':
        prefix = schema
        deps += ['lightgbm==4.6.0']
    elif kind == 'ref':
        config['trainer'] = trainer()
        deps = ['xgboost']  # 用返 EXP-47 嘅 Colab 預裝版；釘 3.5.0 會重現唔到舊線（I512）
    path = out / (name + '.py')
    raw = '\n' + (HERE/'remote.py').read_text() + (('\n' + prefix) if prefix else '') + '\nJOB = ' + repr(config) + '\n'
    if prefix:
        raw += "JOB['helpers'] = globals()\n"
    path.write_text(raw + "if __name__ == '__main__':\n    main(JOB)\n")
    local_inputs = [str(final / p.relative_to(out)) if p.is_relative_to(out) else str(p) for p in paths]
    write(out/(name+'.job.json'), dict(script=str(final/path.name), input=local_inputs,
          domain='tennis' if kind == 'tennis' else 'nba', gpu='L4', gpu_fallbacks=['T4'], pip=deps,
          timeout=timeout, output=['/content/'+name+s for s in ('.csv.gz', '.json')]))
    manifest['jobs'][name] = dict(script=remote.digest(path), kind=kind, folds=folds, season=season)


def split_csv(frame, out, prefix):
    # Preserve complete rows; count UTF-8 bytes including the repeated header.
    data = frame.to_csv(index=False, float_format='%.7g', lineterminator='\n').encode()
    head, *rows = data.splitlines(keepends=True)
    paths, buf = [], io.BytesIO(head)
    buf.seek(0, 2)
    def flush():
        path = out / f'{prefix}.{len(paths):02d}.csv.gz'
        path.write_bytes(gzip.compress(buf.getvalue(), mtime=0))
        paths.append(path)
    for row in rows:
        if len(head)+len(row) > LIMIT:
            raise ValueError('row exceeds input limit')
        if buf.tell()+len(row) > LIMIT:
            flush()
            buf = io.BytesIO()
            buf.write(head)
        buf.write(row)
    if not rows:
        raise ValueError('empty input')
    flush()
    return paths


def nba_season(table, year, columns, fixture):
    keys = ['date', *remote.NBA_KEYS]
    f = pd.read_csv(table/f'feat.{year}.csv')
    lab = pd.read_csv(table/f'label.{year}.csv')
    if list(f) != ['game_id','date','player_id','team_id', *columns] or set(lab) != {*keys,'stat','y'}:
        raise ValueError('unexpected input schema')
    if (f.empty or f.isna().any().any() or lab.isna().any().any() or
            not np.isfinite(f[columns]).all().all() or f.duplicated(remote.NBA_KEYS).any() or
            set(lab.stat) != {'MIN', *remote.STATS} or not (lab.y >= 0).all() or not (lab.y % 1 == 0).all()):
        raise ValueError('invalid features, labels or duplicate player')
    wide = lab.pivot(index=keys, columns='stat', values='y')[['MIN', *remote.STATS]]
    f = f.merge(wide, on=keys, validate='1:1', how='outer', indicator=True)
    if not f._merge.eq('both').all() or f.isna().any().any() or not (f.MIN > 0).all():
        raise ValueError('missing or conflicting player/date/stat labels')
    if f.groupby('game_id').date.nunique().max() != 1 or not f.date.between(f'{year-1}-09-01',f'{year}-08-31').all():
        raise ValueError('conflicting game date or season')
    if not fixture and year in ROWS and len(f) != ROWS[year]:
        raise ValueError('incomplete registered NBA test season')
    f['stat'] = 'MIN|PTS|REB|AST|FG3M'
    f['y'] = f[['MIN',*remote.STATS]].astype(int).astype(str).agg('|'.join, axis=1)
    return f.drop(columns=['_merge','MIN',*remote.STATS])


def registered_features(table, registered):
    """Pair source rows with exactly the values seen by the frozen XGBoost trainer."""
    keys = ['date', *remote.NBA_KEYS]
    source = table.set_index(keys, verify_integrity=True)
    same = registered.reindex(source.index)
    if same.isna().any().any() or list(same.columns) != list(source.columns):
        raise ValueError('missing registered NBA row or feature')
    for column in source:
        changed = source[column] != same[column]
        if not changed.any():
            continue
        # The old pack rounded ordinary floating features to three figures.
        # Preserve identity, outcomes and the high-precision baseline inputs exactly.
        if (not column.startswith('z_') or column == 'z_minutes_s'
                or column.startswith(('z_rate_s_', 'z_rate_k_'))):
            raise ValueError('registered NBA data conflict: ' + column)
        rounded = source.loc[changed, column].map(lambda v: float('%.3g' % v))
        if not rounded.eq(same.loc[changed, column]).all():
            raise ValueError('registered NBA feature conflict: ' + column)
    return same.reset_index()[table.columns]


def build_nba(out, final, scratch, qroot, manifest, fixture):
    root = scratch/'nba-model-20261224'
    table = root/'table'
    archived = sorted((root/'up').glob('nba.*.csv.gz'))
    original = {p.name: remote.digest(p) for p in archived}
    if not fixture and remote.hashlib.sha256(json.dumps(original,sort_keys=True).encode()).hexdigest() != 'd495498668a94420dad3b992123f4e25b4521e01464d33056d0c6a0da666c973':
        raise ValueError('reference training files differ from -47')
    # Re-serialize the exact registered training values and row order at %.7g.
    # In particular, do not add precision the published baseline never received.
    paths, recent = [], []
    seasons = [2026] if fixture else list(ROWS)
    for i, source in enumerate(archived):
        frame = pd.read_csv(source)
        pieces = split_csv(frame, out, f'reference-{i:02d}')
        reread = pd.concat([pd.read_csv(p) for p in pieces], ignore_index=True)
        pd.testing.assert_frame_equal(frame, reread, check_exact=True, check_dtype=False)
        paths.extend(pieces)
        subset = frame[frame.date >= f'{seasons[0]-2}-09-01']
        if not subset.empty:
            recent.append(subset)
    hashes = check_inputs(paths, 'nba')
    registered = pd.concat(recent, ignore_index=True).set_index(
        ['date', *remote.NBA_KEYS], verify_integrity=True)
    del recent
    result = qroot/'results/nba-stat-model-20261224/attempt-1'
    cols = json.loads((result/'model.json').read_text())['columns']
    if not fixture and (remote.digest(result/'model.json') != 'a92f7d1d0b1284a2488e901e6f7c719b388c43f38a472556b06cb48bd804b315' or
                        remote.digest(result/'pred.csv.gz') != 'bc85ff161006fcfc76d363017d5e638f236fe9bed28371b2b22c386a8e9cf290'):
        raise ValueError('reference predictions or schema differ from -47')
    keys = ['date', *remote.NBA_KEYS, 'stat', 'y']
    old = pd.read_csv(result/'pred.csv.gz', usecols=[*keys,'season','l1','p1_avg'])
    old = old.rename(columns=dict(l1='old_line',p1_avg='old_p'))
    inputs = {}
    for year in [seasons[0]-1,*seasons]:
        frame = registered_features(nba_season(table, year, cols, fixture), registered)
        packed = split_csv(frame, out, f'features-{year}')
        inputs[year] = (packed,check_inputs(packed,'nba'))
        if year not in seasons:
            continue
        truth = []
        counts = frame.y.str.split('|', expand=True).astype(int)
        for j, stat in enumerate(remote.STATS, 1):
            r = frame[['date',*remote.NBA_KEYS]].assign(stat=stat,y=counts[j])
            lines = remote.cuts(frame, stat)
            for k in range(3):
                r[f'l{k}'] = lines[:,k]
            truth.append(r)
        pairs = pd.concat(truth).merge(old[old.season.eq(year)], on=keys, how='outer', validate='1:1', indicator=True)
        if not pairs._merge.eq('both').all():
            raise ValueError('reference player/date/outcome mismatch')
        truth_name = f'truth-{year}.csv.gz'
        pairs.drop(columns='_merge').to_csv(out/truth_name, index=False, float_format='%.17g')
        manifest['truth'][truth_name] = remote.digest(out/truth_name)
        paths1,h1 = inputs[year-1]
        paths2,h2 = inputs[year]
        if len(paths1+paths2)>20:
            raise ValueError('season pair exceeds 20 inputs')
        job(out,final,manifest,paths1+paths2,{**h1,**h2},f'nba-{year}','nba',list(remote.STATS),season=year,fixture=fixture)
        job(out,final,manifest,paths,hashes,f'ref-{year}','ref',list(remote.STATS),season=year,fixture=fixture)
        print(year, len(frame), 'NBA test players',flush=True)


def build_tennis(out, final, scratch, qroot, manifest, fixture):
    table = scratch/'dim-confirm-20261226/tennis2'
    paths = sorted(table.glob('tennis.*.csv')) if fixture else tennis_ref.verified_inputs(table)[0]
    for p in paths:
        (out/p.name).write_bytes(p.read_bytes())
    paths = [out/p.name for p in paths]
    hashes = check_inputs(paths, 'tennis')
    rows = tennis_ref.read_rows(paths)
    cohort = tennis_ref.scoring_rows(rows)
    ref = qroot/'results/tennis-alone-20261227-a/attempt-1/alone.json'
    walk = scratch/'tennis-live-20261228/out/walk_forward_pred.csv'
    if not fixture:
        model = json.loads(tennis_ref.MANIFEST.read_text())
        if remote.digest(ref) != model['colab_result_sha256'] or remote.digest(walk) != model['vs_production']['walk_forward_sha256']:
            raise ValueError('tennis baseline differs from published manifest')
    z, gap, _ = tennis_ref.verified_walk_forward(rows,cohort,walk,json.loads(ref.read_text()))
    if not fixture and len(z) != 34398:
        raise ValueError('incomplete tennis cohort')
    dates = sorted({rows[m]['date'] for m in cohort})
    warm = {d.date().isoformat() for d in remote.warm_dates([r['date'] for r in rows.values()], dates[0])}
    actual = []
    for mid,r in rows.items():
        if mid in cohort or (r['date'] in warm and r['y'] != ''):
            actual.append(dict(match_id=mid,date=r['date'],y=int(float(r['y'])),warm=mid not in cohort,
                               a=1/(1+np.exp(-z[mid])) if mid in cohort else np.nan))
    truth_name='truth-tennis.csv.gz'
    pd.DataFrame(actual).to_csv(out/truth_name,index=False,float_format='%.17g')
    manifest['truth'][truth_name] = remote.digest(out/truth_name)
    schema = tennis_helpers()
    for i,folds in enumerate(np.array_split(dates, min(8, len(dates)) if not fixture else 2)):
        parts = (['warm'] if i==0 else []) + folds.tolist()
        job(out,final,manifest,paths,hashes,f'tennis-{i}','tennis',parts,schema=schema,fixture=fixture)
    print(len(z),'paired matches, maximum day-sum difference',gap,flush=True)


def build(dest,scratch,qroot,domain,fixture=False):
    dest, scratch, qroot = dest.resolve(), scratch.resolve(), qroot.resolve()
    if dest.exists():
        raise FileExistsError('choose a fresh pack directory')
    dest.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=dest.parent) as td:
        stage=Path(td)/'pack'
        stage.mkdir()
        helper = stage/'day_bootstrap.py'
        helper.write_bytes((ROOT/'.agents/skills/shared_wong_choi/day_bootstrap.py').read_bytes())
        manifest=dict(fixture=fixture,jobs={},truth={},bootstrap=remote.digest(helper))
        for d,fn in [('nba',build_nba),('tennis',build_tennis)]:
            if domain in (d,'both'):
                fn(stage,dest,scratch,qroot,manifest,fixture)
        write(stage/'manifest.json',manifest)
        os.rename(stage,dest)


def power(qroot):
    """Preflight against old paired differences only, before generating any candidate."""
    root = qroot/'results'
    nba_path = root/'nba-stat-model-20261224/attempt-1/pred.csv.gz'
    tennis_path = root/'tennis-alone-20261227-a/attempt-1/alone.json'
    if (remote.digest(nba_path) != 'bc85ff161006fcfc76d363017d5e638f236fe9bed28371b2b22c386a8e9cf290' or
        remote.digest(tennis_path) != json.loads(tennis_ref.MANIFEST.read_text())['colab_result_sha256']):
        raise ValueError('power proxy input changed')
    f = pd.read_csv(nba_path, usecols=['date', 'y', 'l1', 'p1_avg', 'p1_base'])
    hit = f.y >= f.l1
    def errors(p):
        p = p.clip(.0001, .9999)
        return -np.log(np.where(hit, p, 1-p))
    nba = pd.Series(errors(f.p1_avg)-errors(f.p1_base)).groupby(f.date).agg(['sum','count'])
    t = json.loads(tennis_path.read_text())
    pairs = dict(nba=(nba['sum'].to_numpy(), nba['count'].to_numpy()),
                 tennis=(np.array(t['sums']['A'])-t['sums']['M'], np.array(t['n'])))
    result = {}
    for name,(delta, n) in pairs.items():
        idx = np.random.default_rng(20261229).integers(0, len(n), (5000,len(n)))
        noise = delta[idx].sum(axis=1)/n[idx].sum(axis=1) - delta.sum()/n.sum()
        upper = np.quantile(noise, 1-.05/3)
        result[name] = dict(days=len(n), rows=int(n.sum()), se=float(noise.std()),
                            power=float(np.mean(noise-.001+upper < 0)))
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('out',type=Path,nargs='?')
    ap.add_argument('--power',action='store_true')
    ap.add_argument('--domain', choices=['nba','tennis','both'],default='both')
    ap.add_argument('--scratch',type=Path,default=SCRATCH)
    ap.add_argument('--queue-root',type=Path,default=QUEUE)
    args = ap.parse_args()
    if args.power:
        print(json.dumps(power(args.queue_root)))
    elif args.out is None:
        ap.error('supply an output directory')
    else:
        build(args.out,args.scratch,args.queue_root,args.domain)


if __name__ == '__main__':
    main()
