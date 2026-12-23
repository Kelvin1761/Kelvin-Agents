"""正式試閘模組對研究版 R2（EXP-20261223-10）逐匹核對。

python3 hkjc_trial_score_parity.py table <封存頁資料夾> <表.json>            # 由封存頁砌 dev 期試閘表
python3 hkjc_trial_score_parity.py check <表.json> <base_dev> <cand_dev> <corpus>
"""
import datetime as dt, glob, gzip, json, os, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / '.agents/skills/hkjc_racing' / p) for p in ('hkjc_wong_choi_auto/scripts', 'hkjc_race_extractor/scripts')]
from hkjc_racing_engine import barrier_trial as bt  # noqa: E402
UNTIL = '2024-07-31'


def table(pages, out):
    import extract_barrier_trials as ex
    t = {'trials': {}, 'scraped': [], 'empty': []}
    for f in sorted(glob.glob(os.path.join(pages, '20??-??-??.html.gz'))):
        if os.path.basename(f)[:10] <= UNTIL:
            with gzip.open(f, 'rt', encoding='utf-8') as fh:
                ex.add_day(t, os.path.basename(f)[:10], fh.read(), live=False)
    Path(out).parent.mkdir(parents=True, exist_ok=True); Path(out).write_text(json.dumps(t, ensure_ascii=False))
    print('日', len(t['scraped']), '紀錄', sum(map(len, t['trials'].values())))


def check(tab, base, cand, corpus):
    sys.path.insert(0, '/private/tmp/wc-trialtxt/docs/experiments/patches/hkjc_trial_comments_20261223')
    from run import racecard
    t = json.load(open(tab)); worst, n, hit, bad = 0.0, 0, 0, []
    for a, b in zip(map(json.loads, open(base)), map(json.loads, open(cand))):
        assert (a['meeting'], a['race']) == (b['meeting'], b['race'])
        card, = (Path(corpus) / a['meeting']).glob(f"* Race {a['race']} 排位表.md"); ids = racecard(card)
        want = {h['n']: h['raw'] for h in b['horses']}
        for h in a['horses']:
            _, code, days = ids[int(h['n'])]
            gap = int(days) if days and days.isdigit() and int(days) > 0 else 0
            last = None if h['debut'] else dt.date.fromisoformat(a['date']) - dt.timedelta(days=gap)
            row = bt.choose(code, a['date'], last, t)
            d = bt.score(row, bt.trial_figures(t).get((code, row[0])), h['debut'])[0] if row else 0.0
            e = abs(d - (want[h['n']] - h['raw'])); n += 1; hit += row is not None; worst = max(worst, e)
            if e > 1e-4: bad.append((a['date'], a['race'], h['n'], code, round(d, 4), round(want[h['n']] - h['raw'], 4)))
    print('匹', n, '有試閘', hit, '最大差', round(worst, 6), '超過 0.0001：', len(bad), bad[:10])


if __name__ == '__main__':
    {'table': table, 'check': check}[sys.argv[1]](*sys.argv[2:])
