"""C4 diagnostic: read archived post-holdout inputs only; never writes data or config."""
import copy
import json
import os
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills/nba'))
from nba_engine.legs import build_legs, _clean_history, _injury, _verified_roster_ids, _departed


def main():
    os.environ['WC_NBA_MINUTES_MODEL'] = 'm3'
    root = Path(os.environ.get('WC_NBA_ANALYSIS_ROOT', Path.home() / 'WongChoiData/Wong Choi NBA Analysis'))
    end = date.fromisoformat(os.environ.get('C4_AS_OF', '2026-12-09'))
    cutoff = end - timedelta(days=29)
    diffs = []
    games = eligible = missing = pairs = with_history = 0
    for folder in sorted(root.glob('* NBA Analysis')):
        try:
            day = date.fromisoformat(folder.name[:10])
        except ValueError:
            continue
        # Pre-registered NBA holdout is excluded, including from enumeration of input contents.
        if day <= date(2026, 11, 3) or day > end:
            continue
        for odds_file in sorted(folder.glob('Sportsbet_Odds_*.json')):
            package_file = folder / odds_file.name.replace('Sportsbet_Odds_', 'nba_game_data_')
            if not package_file.exists():
                missing += 1
                continue
            try:
                odds = json.loads(odds_file.read_text())
                package = json.loads(package_file.read_text())
                pairs += 1
                with_history += isinstance((package.get('minutes_context') or {}).get('m3_history'), dict)
                altered = copy.deepcopy(package)
                histories = (altered.get('minutes_context') or {}).get('m3_history') or {}
                affected = set()
                for team, history in histories.items():
                    roster = (package.get('players') or {}).get(team) or []
                    valid = _clean_history(history)
                    on_roster = _verified_roster_ids(package, team, roster)
                    for p in roster:
                        pid = str(p.get('player_id'))
                        status = _injury(package.get('injuries'), team, p.get('name', '')) or p.get('status') or ''
                        if ('questionable' in str(status).lower() and pid in valid and valid[pid][1] >= 3
                                and pid in on_roster and not _departed(package, team, p, status)):
                            history.pop(pid, None)
                            affected.add(team)
                if not affected:
                    continue
                base, _ = build_legs(odds, package)
                alt, _ = build_legs(odds, altered)
                by_key = {(x.player, x.team, x.stat, x.line): x for x in alt}
                games += 1
                for leg in base:
                    if leg.team not in affected or leg.p_ms4 is None:
                        continue
                    other = by_key.get((leg.player, leg.team, leg.stat, leg.line))
                    if other is not None and other.p_final is not None and leg.p_final is not None:
                        eligible += 1
                        diffs.append((day.isoformat(), abs(leg.p_final - other.p_final)))
            except (ValueError, KeyError, TypeError, OSError) as exc:
                missing += 1
                print(f'跳過 {package_file}: {exc}', file=sys.stderr)
    def summary(rows):
        vals = sorted(v for _, v in rows)
        if not vals:
            return {'n': 0, 'mean_abs': None, 'p95_abs': None, 'max_abs': None}
        import math
        return {'n': len(vals), 'mean_abs': sum(vals)/len(vals), 'p95_abs': vals[math.ceil(.95*len(vals))-1], 'max_abs': max(vals)}
    print(json.dumps({'scope': '可用 post-holdout 已存 odds/extractor；同隊腿；Questionable 排除池作敏感度，不代表實際有否上陣',
        'input_pairs': pairs, 'pairs_with_m3_history': with_history, 'affected_games': games, 'all': summary(diffs), 'recent_30d': summary([x for x in diffs if x[0] >= cutoff.isoformat()]),
        'missing_or_invalid_pairs': missing,
        'p1b': 'M2 corpus pickle 未提供；原 corpus 欄位不含時間戳及開賽時刻，無法判斷或安全 refit'}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
