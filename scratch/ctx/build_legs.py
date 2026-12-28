"""EXP-20261226-01：砌開發段候選腳檔（本機）。用法：build_legs.py <repo> <ledger 夾（只准有 10–11 月）> <out.csv> <日 日 …>
p_s4／p_ms4 由當時封存快照用現行正式 code 重算（方法同 EXP-20261203-01 修訂 7）；唔讀 12 月。新模型機率另一步加。"""
import csv, json, sys
from collections import Counter, defaultdict
from pathlib import Path
repo, led, out, days = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4:]
assert all(f.stem < '2026-12' for f in led.glob('*.jsonl')) and all('2026-10-21' <= d <= '2026-11-30' for d in days)
sys.path.insert(0, str(repo / 'docs/experiments/patches/nba_m3_study'))
import season_b as B
from nba_engine import legs as L
B.install_offline_history()
snaps, n = B.snapshot_index(), Counter()
from services.nba_tracking import _verified_settlement as B_ok
B_STAT = {v: k for k, v in B.MARKET.items()}
def rows_of(day):
    obs, res = {}, {}
    for line in open(led / f'{day}.jsonl'):
        if '"settlement"' not in line and '"production"' not in line: continue
        r = json.loads(line)
        if r.get('target_date') != day: continue
        k = (r.get('game_tag'), r.get('player'), r.get('market'), r.get('line'), r.get('side') or 'over')
        if r['row_type'] == 'settlement': res.setdefault(k, r)
        elif r['row_type'] == 'model_obs' and r.get('snapshot_role') == 'production' and r.get('post_tip') is False and not r.get('late_write') and r.get('tip_unknown') is not True:
            if k not in obs or r['recorded_at'] < obs[k]['recorded_at']: obs[k] = r
    return obs, res
F = ['date','game','player','player_id','stat','line','team','price','p_s','p_s2','p_s4','p_ms4','p_c','p_final_live','decision_at','inputs_asof','tip_at','settled_at','outcome','why']
with open(out, 'w', newline='') as h:
    w = csv.DictWriter(h, F); w.writeheader()
    for day in days:
        obs, res = rows_of(day); by = defaultdict(list)
        for k, r in obs.items(): by[r.get('snapshot_id'), r['game_tag']].append((k, r))
        for (sid, tag), items in sorted(by.items(), key=str):
            snap, built, why = snaps.get(sid), {}, ''
            try:
                pp, op = snap / f'nba_game_data_{tag}.json', snap / f'Sportsbet_Odds_{tag}.json'
                src = ((items[0][1].get('prop_training') or {}).get('source') or {}).get('sha256')
                if src and B.sha256(pp) != src: raise ValueError('快照 sha 唔啱')
                pkg = json.loads(pp.read_text()); ctx = B.reconstruct_context(pkg)
                worst, _, miss = B.teams_agreement(pkg, ctx); n['重建最大差>1e-9'] += worst > 1e-9; n['重建缺球員'] += miss; n['場'] += 1
                hist = B.with_history(pkg, ctx)
                if not (hist['minutes_context'].get('teams')):   # 11-12 前封存包未存呢欄；同一函數重建（有存嘅日子零誤差）
                    hist['minutes_context']['teams'] = ctx['teams']; n['teams 由重建補'] += 1
                ids = {}
                for t in pkg.get('players', {}).values() if isinstance(pkg.get('players'), dict) else []:
                    for p in (t if isinstance(t, list) else []): ids[p.get('name')] = p.get('player_id')
                legs, _ = L.build_legs(json.loads(op.read_text()), hist)
                for g in legs: built[g.player, B.MARKET[g.stat], float(g.line)] = g
            except Exception as e: why = type(e).__name__ + ':' + str(e)[:60]; n['場失敗 ' + why] += 1
            for k, r in items:
                g, s = built.get((r['player'], r['market'], float(r['line']))), res.get(k)
                y = s.get('outcome') if s and (s.get('outcome') == 'void' or B_ok(s)) else '' if s is None else 'bad'
                reason = why or ('' if g else 'leg_not_rebuilt') or ('' if g.p_s4 is not None and g.p_ms4 is not None else 'no_m3')
                n[reason or 'ok'] += 1; n['結果 ' + str(y)] += 1
                w.writerow(dict(date=day, game=tag, player=r['player'], player_id=getattr(g, 'player_id', '') or '', stat=B_STAT[r['market']], line=r['line'], team=r.get('team'),
                    price=r.get('price_at_model'), p_s=r.get('p_s'), p_s2=r.get('p_s2'), p_s4=g and g.p_s4, p_ms4=g and g.p_ms4, p_c=r.get('p_c'), p_final_live=r.get('p_final'),
                    decision_at=r.get('snapshot_created_at'), inputs_asof=r.get('odds_captured_at'), tip_at=r.get('tip_off'), settled_at=s and s.get('settled_at'), outcome=y, why=reason))
print(days[0], days[-1], dict(n))
