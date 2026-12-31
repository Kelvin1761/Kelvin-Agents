"""EXP-20261231-02 打包（本機）：新底表（EXP-20261224-47 build.py 出嘅 feat／label）＋ build.py 新欄，用 game_id＋player_id 接，
砌 Colab 上載檔、每張單嘅腳本、job JSON 同判官登記。冇賠率、冇盤口。

用法：
  python -I pack.py --base <EXP-47 表資料夾> --adv <adv 資料夾> --base27 <feat.2027.csv> --adv27 <adv.2027.csv> \
    --power <power.json> --first <FIRST> --out <新資料夾>
規則：
- 訓練／測試季 = FIRST 至 2026，每季 feat／label／adv 三個檔都要有，缺一季就停（唔會靜靜漏季）；全部放唔落 18 個檔都停，唔會剷季。
- 測試季 = FIRST+2 至 2026（最少 3 季）。
- 開邊幾臂由 power.json 定（功效 ≥ 50%）；主判家族 FAMILY 寫死，唔開嘅當 p = 1。all 開咗先加只報嘅逐組拿走同 known。
- 今場真正選 K 欄只入 known 嗰張單嘅歷史檔（inputs/hist_k）；其他單同 final（連 2027 dev 檔）全部冇 K 欄。
- 2027 dev 行：美國比賽日同翌日悉尼日都唔係留底日、翌日悉尼日 ≤ 2026-11-30（build.us_day_ok）。
輸出：
  <out>/inputs/hist/nba.NN.csv.gz      歷史（冇 K 欄）       <out>/inputs/hist_k/nba.NN.csv.gz  歷史（有 K 欄，只畀 known 單）
  <out>/inputs/dev27/nba27.NN.csv.gz   2026-27 dev 日（冇答案、冇 K 欄），只畀 final
  <out>/<單>.py、<單>.json、inputs_<單>.txt（嗰張單上載檔，一行一個）   <out>/judge.py（已填）
  <out>/final_arms.txt（base＋開咗嘅臂，一行一個，盈利尺用）  <out>/manifest.json  <out>/commands.txt（第 1 行登記判官，之後逐張入隊）
"""
import argparse, gzip, json, shlex, sys
from pathlib import Path
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))                                   # -I 唔會自動加腳本資料夾
import build  # noqa: E402

CAP, HIST_FILES, FILES_27, MAX_FILES = 9_900_000, 18, 2, 20
LAB = ['MIN', 'PTS', 'REB', 'AST', 'FG3M']
LAST = 2026
FAMILY = ('all', 'B', 'O', 'D', 'A')                            # 主判家族：功效之前寫死，之後唔准縮細
REPORT = ('no_O', 'no_D', 'no_B', 'no_A', 'known')              # 只報；all 開咗先跑
PER_JOB = 4                                                     # 每張單最多 4 臂（另加自己嘅 base）
POWER_MIN = .5
H_ARM_SEASON, H_ARM_FINAL = .1, .13                             # 估計 T4 鐘數（每臂每測試季／final 每臂；未實測，SMOKE 後改）
CU_PER_HOUR = 2.0                                               # 假設：T4 每鐘約 2 CU（未核實，睇 colab_queue.py stats）
TAG = '20261231'


def fmt(f):
    exact = [c for c in f if c.startswith(('z_rate_s_', 'z_rate_k_')) or c == 'z_minutes_s']
    for c in f.select_dtypes('float'):
        f[c] = f[c].map(('%.5g' if c in exact else '%.3g').__mod__)
    return f


def merge(base, adv):
    adv = adv.drop_duplicates()
    if adv.duplicated(['game_id', 'player_id']).any():
        raise ValueError('新欄同一球員同一場兩行')
    m = base.merge(adv.rename(columns={'date': 'date_adv', 'team_id': 'team_adv'}), on=['game_id', 'player_id'], how='left', validate='1:1')
    if m.date_adv.isna().any():
        raise ValueError(f'{int(m.date_adv.isna().sum())} 行新底樣本搵唔到新欄')
    if (m.date_adv != m.date).any() or (m.team_adv != m.team_id).any():
        raise ValueError('新底同新欄日期或者球隊對唔上')
    return m.drop(columns=['date_adv', 'team_adv'])


def chunk(head, rows, cap):
    files, cur, size = [], [], len(head) + 1
    for r in rows:
        if cur and size + len(r) + 1 > cap:
            files.append(cur)
            cur, size = [], len(head) + 1
        cur.append(r)
        size += len(r) + 1
    files.append(cur)
    return files


def write_gz(folder, stem, head, files):
    folder.mkdir(parents=True)
    paths = []
    for i, c in enumerate(files):
        p = folder / f'{stem}.{i:02d}.csv.gz'
        with gzip.GzipFile(p, 'wb', mtime=0) as g:
            g.write(('\n'.join([head, *c]) + '\n').encode())
        paths.append(p.resolve())
    return paths


def sub(s, a, b):
    assert s.count(a) == 1, a
    return s.replace(a, b)


def open_arms(path, first):
    """power.json → 開咗嘅臂（照 FAMILY 次序）。數字重新對門檻，唔信 open 欄。"""
    p = json.loads(Path(path).read_text(encoding='utf-8'))
    if tuple(p['family']) != FAMILY or set(p['arms']) != set(FAMILY):
        raise ValueError('power.json 家族同寫死嘅唔一樣')
    if p['first'] != first or p['tests'] != list(range(first + 2, LAST + 1)):
        raise ValueError('power.json 嘅 FIRST／測試季同今次唔一樣')
    opened = [a for a in FAMILY if p['arms'][a]['power'] >= POWER_MIN]
    if opened != p['open']:
        raise ValueError('power.json open 欄同功效數字唔一致')
    return opened, p


def plan(opened):
    """回傳 {單: 臂}（逐季向前）同 final 臂。known 一定喺最尾一張。"""
    grid = list(opened) + (list(REPORT) if 'all' in opened else [])
    jobs = {f'j{i // PER_JOB + 1}': tuple(grid[i:i + PER_JOB]) for i in range(0, len(grid), PER_JOB)}
    return jobs, tuple(opened)


def ident(job):
    return f'nba-oppadv-{job}-{TAG}'


def main(argv=None):
    ap = argparse.ArgumentParser()
    for k in ('--base', '--adv', '--base27', '--adv27', '--power', '--out'):
        ap.add_argument(k, required=True)
    ap.add_argument('--first', type=int, required=True)
    a = ap.parse_args(argv)
    first = a.first
    if not 2021 <= first <= LAST - 4:
        raise SystemExit('FIRST 要 2021–2022（測試季最少 3 季）')
    years, tests = list(range(first, LAST + 1)), list(range(first + 2, LAST + 1))
    base_dir, adv_dir = Path(a.base), Path(a.adv)
    missing = [str(f) for y in years for f in (base_dir / f'feat.{y}.csv', base_dir / f'label.{y}.csv', adv_dir / f'adv.{y}.csv') if not f.exists()]
    if missing:
        raise SystemExit('訓練季唔齊，唔打包：' + '、'.join(missing))
    opened, power = open_arms(a.power, first)
    if not opened:
        raise SystemExit('功效全部 < 50%：唔開任何 Colab 單（實驗記錄寫「功效不足，未開」）')
    jobs, final_arms = plan(opened)
    known_job = next((j for j, arms in jobs.items() if 'known' in arms), None)
    out = Path(a.out)
    out.mkdir(parents=True)                                     # 一定要新資料夾

    head, rows, per = None, [], {}
    for y in years:
        f = merge(pd.read_csv(base_dir / f'feat.{y}.csv'), pd.read_csv(adv_dir / f'adv.{y}.csv'))
        lab = pd.read_csv(base_dir / f'label.{y}.csv').pivot(index=['game_id', 'player_id'], columns='stat', values='y')[LAB]
        f = f.merge(lab.reset_index(), on=['game_id', 'player_id'], how='left', validate='1:1')
        if f[LAB].isna().any().any():
            raise ValueError('特徵同答案對唔齊')
        f['stat'] = '|'.join(LAB)
        f['y'] = f[LAB].astype(int).astype(str).agg('|'.join, axis=1)
        f = fmt(f.drop(columns=LAB))
        h, body = f.to_csv(index=False).split('\n', 1)
        assert head in (None, h), '各季欄名唔同'
        head = h
        rows += body.splitlines()
        per[y] = len(f)
        print(y, len(f), '行', f.shape[1], '欄', flush=True)
    cols_k = head.split(',')
    drop = [i for i, c in enumerate(cols_k) if c in build.K_COLS]
    assert len(drop) == len(build.K_COLS), 'K 欄唔齊'
    keep_i = [i for i in range(len(cols_k)) if i not in drop]
    head_n = ','.join(cols_k[i] for i in keep_i)
    assert all(r.count(',') == len(cols_k) - 1 and '"' not in r for r in rows), '有引號或者欄數唔齊，唔可以咁拆欄'
    rows_n = [','.join(r.split(',')[i] for i in keep_i) for r in rows]          # 全部係數字、日期、a|b 字串，冇逗號
    files_k, files_n = chunk(head, rows, CAP), chunk(head_n, rows_n, CAP)
    if len(files_k) > HIST_FILES:
        raise SystemExit(f'{len(files_k)} 個歷史檔 > {HIST_FILES}：放唔落 FIRST–2026，唔准剷季，返總指揮')
    hist_n = write_gz(out / 'inputs' / 'hist', 'nba', head_n, files_n)
    hist_k = write_gz(out / 'inputs' / 'hist_k', 'nba', head, files_k) if known_job else []

    b27 = pd.read_csv(a.base27)
    b27 = b27[b27.date.map(build.us_day_ok)]
    adv27 = pd.read_csv(a.adv27)
    if not adv27.date.map(build.us_day_ok).all():
        raise ValueError('adv.2027 有留底相關日或者截止後嘅美國日：用新 build.py 重砌')
    f27 = fmt(merge(b27, adv27).drop(columns=build.K_COLS))
    assert f27.date.map(build.us_day_ok).all() and not any(c in f27 for c in build.K_COLS)
    h27, body27 = f27.to_csv(index=False).split('\n', 1)
    assert h27.split(',') == [c for c in head_n.split(',') if c not in ('stat', 'y')], '2027 欄名同歷史唔同'
    parts27 = chunk(h27, body27.splitlines(), CAP)
    assert len(parts27) <= FILES_27
    dev27 = write_gz(out / 'inputs' / 'dev27', 'nba27', h27, parts27)

    at = cols_k.index('date')
    dates = [r.split(',')[at] for r in rows]
    span = (min(dates), max(dates))
    expect = {False: (len(rows), len(head_n.split(',')), *span, len(f27)), True: (len(rows), len(cols_k), *span, len(f27))}
    train = (HERE / 'train.py').read_text(encoding='utf-8')
    judge = (HERE / 'judge.py').read_text(encoding='utf-8')
    for k, v in (('ROWS', {y: per[y] for y in tests}), ('TESTS', tests), ('JOB_ARMS', jobs), ('OPEN', tuple(opened)), ('KNOWN_JOB', known_job)):
        judge = sub(judge, f'{k} = None', f'{k} = {v!r}')
    (out / 'judge.py').write_text(judge, encoding='utf-8')

    adds, specs = [], {}
    for job, arms in [*jobs.items(), ('final', final_arms)]:
        k = job == known_job
        s = train
        for key, v in (('JOB', job), ('ARMS', ('base', *arms)), ('TESTS', tests), ('EXPECT', expect[k]), ('KNOWN', k)):
            s = sub(s, f'{key} = None', f'{key} = {v!r}')
        (out / f'{job}.py').write_text(s, encoding='utf-8')
        files_in = (hist_k if k else hist_n) + (dev27 if job == 'final' else [])
        assert len(files_in) <= MAX_FILES
        (out / f'inputs_{job}.txt').write_text(''.join(f'{p}\n' for p in files_in), encoding='utf-8')
        hours = round((len(arms) + 1) * (H_ARM_FINAL if job == 'final' else H_ARM_SEASON * len(tests)), 1)
        outs = (['/content/pred27.npz'] if job == 'final' else ['/content/pred.csv.gz']) + ['/content/model.json']
        title = f'EXP-20261231-02 NBA 對手／正選／進階 {job}'
        spec = dict(domain='nba', gpu='T4', script=str((out / f'{job}.py').resolve()), input=[str(p) for p in files_in], output=outs,
                    pip=[], timeout=int(hours * 3600 * 1.8), title=title, workdir='/content/repo', holdout_after=build.DEV_END, holdout_dates=[])
        (out / f'{job}.json').write_text(json.dumps(spec, ensure_ascii=False, indent=1), encoding='utf-8')
        specs[job] = dict(arms=['base', *arms], hours=hours, files=len(files_in), known=k)
        adds.append(f'python3 .agents/scripts/colab_queue.py add --job-json {shlex.quote(str((out / f"{job}.json").resolve()))} '
                    f'--title {shlex.quote(title)} --est-cu {round(hours * CU_PER_HOUR, 1)} --id {ident(job)}')
    names = list(jobs)
    args = ' '.join(f"--arg '{{result:{ident(j)}}}'" for j in names[:-1]) + " --arg '{result}'"
    register = (f'python3 .agents/scripts/colab_followup.py register --id {ident(names[-1])} --judge {shlex.quote(str((out / "judge.py").resolve()))} '
                f'--title {shlex.quote("EXP-20261231-02 NBA 對手／正選／進階（判官）")} {args}')
    (out / 'commands.txt').write_text('\n'.join([register, *adds]) + '\n', encoding='utf-8')
    (out / 'final_arms.txt').write_text(''.join(f'{x}\n' for x in ('base', *final_arms)), encoding='utf-8')
    meta = dict(first=first, seasons=years, tests=tests, rows=len(rows), cols=dict(no_k=len(head_n.split(',')), k=len(cols_k)),
                span=list(span), per_season=per, rows27=len(f27), days27=sorted(set(f27.date)), files=dict(hist=len(hist_n), hist_k=len(hist_k), dev27=len(dev27)),
                open=opened, power={x: power['arms'][x]['power'] for x in FAMILY}, jobs=specs, judge_on=ident(names[-1]))
    (out / 'manifest.json').write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding='utf-8')
    print(json.dumps(meta, ensure_ascii=False), '\n' + (out / 'commands.txt').read_text(encoding='utf-8'))


if __name__ == '__main__':
    main()
