#!/usr/bin/env python3
"""A-layer dev-only, season walk-forward Poisson incremental feature diagnostics."""
from pathlib import Path
import json
import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.special import xlogy
from scipy.stats import t as student_t
import stat_sweep as sweep

TARGETS = ['pts', 'reb', 'ast', 'fg3m', 'pra', 'pr', 'pa', 'ra']
COMPONENTS = {'pra': ['pts', 'reb', 'ast'], 'pr': ['pts', 'reb'],
              'pa': ['pts', 'ast'], 'ra': ['reb', 'ast']}
SEASONS = ['2023-24', '2024-25', '2025-26']


def _merge_prior(box, source, keys, features):
    left = box.copy()
    left['_order'] = np.arange(len(left))
    left['_date'] = pd.to_datetime(left.game_date)
    source = source.copy()
    source['_source'] = pd.to_datetime(source.game_date)
    matched = pd.merge_asof(left.sort_values('_date'),
                            source[keys + ['_source'] + features].sort_values('_source'),
                            left_on='_date', right_on='_source', by=keys,
                            direction='backward', allow_exact_matches=False)
    return matched.sort_values('_order').drop(columns=['_order', '_date', '_source']).reset_index(drop=True)


def prepare(box):
    box = sweep.add_raw_features(box).sort_values(['game_date', 'event_id']).reset_index(drop=True)
    if (box.game_date > sweep.DEV_END).any() or box.game_date.isin(sweep.EXCLUDED_DAYS).any():
        raise ValueError('excluded date or forward data in public box')
    box = box[box.player_id != ''].copy().reset_index(drop=True)
    if box.duplicated(['player_id', 'game_date']).any():
        raise ValueError('player has multiple game rows on the same day')
    for name, parts in COMPONENTS.items():
        box[name] = box[parts].sum(axis=1, min_count=len(parts))
        box[name + '_per36'] = 36 * box[name] / box.minutes.where(box.minutes > 0)
    group = box.groupby('player_id', sort=False)
    season_group = box.groupby(['player_id', 'season'], sort=False)
    raw = list(dict.fromkeys(sweep.BASIC + TARGETS + ['ts_pct', 'efg_pct', 'usage_proxy_pct',
           'assist_share_proxy_pct', 'rebound_share_proxy_pct', 'pace_proxy_48',
           'team_ortg_proxy', 'team_drtg_proxy'] + [c + '_per36' for c in sweep.BASIC + TARGETS]))
    features, columns = [], {}
    for col in raw:
        for window in (5, 10):
            name = f'{col}_l{window}'
            columns[name] = group[col].transform(lambda x: x.shift().rolling(window, min_periods=3).mean())
            features.append(name)
        name = f'{col}_season'
        columns[name] = season_group[col].transform(lambda x: x.shift().expanding(min_periods=3).mean())
        features.append(name)
        if col.endswith('_per36') and col[:-6] in TARGETS:
            name = f'{col}_ewma5'
            columns[name] = group[col].transform(lambda x: x.shift().ewm(span=5, adjust=False, min_periods=3).mean())
            features.append(name)
    columns['prior_position'] = group.position.shift().replace('', np.nan)
    columns['prior_starter'] = group.starter.shift()
    delta = (pd.to_datetime(box.game_date) - pd.to_datetime(group.game_date.shift())).dt.days
    columns['rest_days'] = (delta - 1).clip(0, 14)
    columns['back_to_back'] = (delta == 1).astype(float).where(delta.notna())
    columns['home_game'] = box.home_away.map({'home': 1., 'away': 0.})
    # Require three previous meetings and shrink 5 pseudo-games toward the player's
    # earlier career average. All means are shifted before the current game.
    vs = box.groupby(['player_id', 'opponent'], sort=False)
    for col in TARGETS:
        count = vs[col].transform(lambda x: x.shift().expanding().count())
        total = vs[col].transform(lambda x: x.shift().expanding().sum())
        career = group[col].transform(lambda x: x.shift().expanding(min_periods=3).mean())
        name = f'{col}_vs_opponent_shrunk'
        columns[name] = ((total + 5 * career) / (count + 5)).where(count >= 3)
        features.append(name)
    box = pd.concat([box, pd.DataFrame(columns, index=box.index)], axis=1)
    expected_minutes = .5 * (box.minutes_season + box.minutes_l5)
    for target in TARGETS:
        for window in ('season', 'l10', 'l5', 'ewma5'):
            box[f'{target}_expected_{window}'] = box[f'{target}_per36_{window}'] * expected_minutes / 36
    # One observation per opponent game / position, normalized to 100 team
    # possessions. A possession proxy excludes offensive rebounds: disclosed.
    allowed = box[box.position != ''].groupby(['opponent', 'position', 'season', 'game_date', 'event_id'], as_index=False)[TARGETS + ['poss_proxy']].agg({**{c: lambda x: x.sum(min_count=1) for c in TARGETS}, 'poss_proxy': 'first'})
    allowed.sort_values(['game_date', 'event_id'], inplace=True)
    names = []
    for col in TARGETS:
        allowed['_rate'] = 100 * allowed[col] / allowed.poss_proxy.where(allowed.poss_proxy > 0)
        for label, keys in [('l10', ['opponent', 'position']), ('season', ['opponent', 'position', 'season'])]:
            name = f'opponent_position_{col}_per100_allowed_{label}'
            g = allowed.groupby(keys, sort=False)['_rate']
            allowed[name] = g.transform(lambda x: x.rolling(10, min_periods=3).mean() if label == 'l10' else x.expanding(min_periods=3).mean())
            names.append(name)
    allowed.rename(columns={'position': 'prior_position'}, inplace=True)
    l10_names = [name for name in names if name.endswith('_l10')]
    season_names = [name for name in names if name.endswith('_season')]
    box = _merge_prior(box, allowed, ['opponent', 'prior_position'], l10_names)
    box = _merge_prior(box, allowed, ['opponent', 'prior_position', 'season'], season_names)
    features.extend(names)
    # Opponent team context, measured from its own previous games.
    team_games = box.drop_duplicates(['event_id', 'team']).copy()
    team_games['opponent'] = team_games.team
    team_games.sort_values(['game_date', 'event_id'], inplace=True)
    team_names = []
    for col in ('pace_proxy_48', 'team_drtg_proxy', 'team_ortg_proxy'):
        for label in ('l10', 'season'):
            name = f'opponent_{col}_{label}'
            groups = ['opponent'] if label == 'l10' else ['opponent', 'season']
            team_games[name] = team_games.groupby(groups, sort=False)[col].transform(
                lambda x: x.rolling(10, min_periods=3).mean() if label == 'l10' else x.expanding(min_periods=3).mean())
            team_names.append(name)
    box = _merge_prior(box, team_games, ['opponent'], [x for x in team_names if x.endswith('_l10')])
    box = _merge_prior(box, team_games, ['opponent', 'season'], [x for x in team_names if x.endswith('_season')])
    features.extend(team_names)
    # Proxy for likely same-position defender: starters in opponent's last game,
    # using their historical boxscore team defensive rating and player stocks.
    starter = box[box.starter == 1].copy()
    starter['opponent'] = starter.team
    starter['prior_position'] = starter.position
    proxy_names = ['defender_prior_team_drtg', 'defender_prior_stocks_per36']
    starter[proxy_names[0]] = starter.team_drtg_proxy_l10
    starter[proxy_names[1]] = starter.stl_per36_l10 + starter.blk_per36_l10
    proxy = starter.groupby(['opponent', 'prior_position', 'game_date'], as_index=False)[proxy_names].mean()
    box = _merge_prior(box, proxy, ['opponent', 'prior_position'], proxy_names)
    features.extend(proxy_names)
    return box, features


def baseline_columns(target):
    return [f'{target}_expected_{w}' for w in ('season', 'l10', 'l5', 'ewma5')] + [
        'minutes_season', 'minutes_l5', 'prior_starter', 'home_game', 'rest_days', 'back_to_back']


def deviance(y, mu):
    mu = np.maximum(mu, 1e-8)
    return 2 * (xlogy(y, y / mu) - y + mu)


def _design(train, test, columns):
    a, b = train[columns].to_numpy(float), test[columns].to_numpy(float)
    mean = np.mean(a, axis=0)
    scale = np.std(a, axis=0)
    scale[scale < 1e-8] = 1
    return np.column_stack([np.ones(len(a)), (a - mean) / scale]), np.column_stack([np.ones(len(b)), (b - mean) / scale])


def _poisson(x, y, offset=None, penalty=.01):
    no_offset = offset is None
    offset = np.zeros(len(y)) if no_offset else offset
    def objective(beta):
        z = np.clip(offset + x @ beta, -12, 12)
        mu = np.exp(z)
        return np.mean(mu - y * z) + penalty * np.dot(beta[1:], beta[1:]) / 2
    def jac(beta):
        z = np.clip(offset + x @ beta, -12, 12)
        return x.T @ (np.exp(z) - y) / len(y) + penalty * np.r_[0, beta[1:]]
    start = np.zeros(x.shape[1])
    if no_offset:
        start[0] = np.log(max(y.mean(), .01))
    result = minimize(objective, start, jac=jac, method='L-BFGS-B')
    if not result.success or not np.isfinite(result.x).all():
        raise RuntimeError('Poisson fit failed: ' + str(result.message))
    return result.x


def score(box, features, bootstrap=999, seed=42, s_predictions=None):
    rng = np.random.default_rng(seed)
    rows, summaries = [], []
    for target in TARGETS:
        cols = baseline_columns(target)
        eligible = box.dropna(subset=cols + [target, target + '_season']).copy()
        eligible = eligible[eligible[target] >= 0]
        predictions = []
        for index in range(1, len(SEASONS)):
            train = eligible[eligible.season.isin(SEASONS[:index])].copy()
            test = eligible[eligible.season == SEASONS[index]].copy()
            if len(train) < 50 or len(test) < 20:
                continue
            x, xt = _design(train, test, cols)
            coef = _poisson(x, train[target].to_numpy(float))
            train['_eta'] = np.clip(x @ coef, -12, 12)
            test['_eta'] = np.clip(xt @ coef, -12, 12)
            test['_strong'] = np.exp(test._eta)
            test['_base_gain'] = deviance(test[target], test[target + '_season']) - deviance(test[target], test._strong)
            predictions.append((train, test))
        if not predictions:
            continue
        alltest = pd.concat([p[1] for p in predictions])
        season_loss = deviance(alltest[target], alltest[target + '_season']).mean()
        summary = {'target': target, 'oos_n': len(alltest), 'strong_vs_season_deviance': float(alltest._base_gain.mean()),
                   'strong_vs_season_pct': float(100 * alltest._base_gain.mean() / season_loss) if season_loss > 0 else None,
                   's_comparison': 'unavailable: no reconstructed S inputs', 'strong_at_least_s': None}
        if s_predictions is not None and target in s_predictions:
            s = s_predictions[target].reindex(alltest.index)
            valid = s.notna() & (s > 0)
            if valid.any():
                diff = deviance(alltest.loc[valid, target], s[valid]) - deviance(alltest.loc[valid, target], alltest.loc[valid, '_strong'])
                summary.update(s_comparison='reconstructed S mean; context approximation', s_oos_n=int(valid.sum()),
                               strong_vs_s_deviance=float(diff.mean()), s_coverage=float(valid.mean()),
                               strong_at_least_s=bool(diff.mean() >= 0))
        summaries.append(summary)
        # A baseline input cannot be called incremental; discard its direct duplicates.
        for feature in features:
            own_raw = any(feature == f'{target}{suffix}_{window}' for suffix in ('', '_per36') for window in ('season', 'l5', 'l10', 'ewma5'))
            if feature in cols or feature not in box or own_raw:
                continue
            parts = []
            for train, test in predictions:
                tr, te = train.dropna(subset=[feature]), test.dropna(subset=[feature])
                if len(tr) < 50 or len(te) < 20 or tr[feature].std() < 1e-8:
                    continue
                xx, yy = _design(tr, te, [feature])
                co = _poisson(xx, tr[target].to_numpy(float), tr._eta.to_numpy())
                mu = np.exp(np.clip(te._eta.to_numpy() + yy @ co, -12, 12))
                part = te[['season', 'game_date', 'event_id']].copy()
                part['gain'] = deviance(te[target], te._strong) - deviance(te[target], mu)
                parts.append(part)
            if not parts:
                continue
            pred = pd.concat(parts)
            clusters = pred.groupby('game_date').gain.agg(['sum', 'count'])
            if len(clusters) < 3:
                continue
            sizes, totals = clusters['count'].to_numpy(), clusters['sum'].to_numpy()
            draws = rng.multinomial(len(sizes), np.full(len(sizes), 1 / len(sizes)), size=bootstrap)
            distribution = (draws @ totals) / (draws @ sizes)
            mean = pred.gain.mean()
            se = np.sqrt(len(sizes) / (len(sizes) - 1) * np.sum((totals - mean * sizes) ** 2)) / sizes.sum()
            rows.append({'target': target, 'stat': feature, 'oos_n': len(pred), 'oos_days': len(clusters),
                         'oos_games': pred.event_id.nunique(), 'oos_seasons': ','.join(sorted(pred.season.unique())),
                         'incremental_over_strong': mean, 'ci_low': np.quantile(distribution, .025),
                         'ci_high': np.quantile(distribution, .975),
                         'p_value': 2 * student_t.sf(abs(mean / se), len(sizes) - 1) if se > 0 else np.nan})
    ranking = pd.DataFrame(rows)
    if ranking.empty:
        raise ValueError('insufficient public data for walk-forward')
    ranking['q_value'] = sweep.bh(ranking.p_value)
    ranking['statistical_signal'] = (ranking.q_value < .05) & (ranking.ci_low > 0) & (ranking.incremental_over_strong > 0)
    passes_s = {row['target']: row['strong_at_least_s'] is True for row in summaries}
    ranking['signal'] = ranking.statistical_signal & ranking.target.map(passes_s).fillna(False)
    ranking = ranking.sort_values(['q_value', 'incremental_over_strong'], ascending=[True, False], na_position='last')
    ranking.attrs['baselines'] = summaries
    return ranking


def run(box, output, bootstrap=999):
    prepared, features = prepare(box)
    s_predictions = reconstruct_s(prepared)
    ranking = score(prepared, features, bootstrap, s_predictions=s_predictions)
    output = Path(output); output.mkdir(parents=True, exist_ok=True)
    ranking.to_csv(output / 'public_ranking.csv', index=False)
    summary = {'season_games': prepared.groupby('season').event_id.nunique().to_dict(),
               'season_days': prepared.groupby('season').game_date.nunique().to_dict(),
               'tested': int(ranking.p_value.notna().sum()), 'signals': int(ranking.signal.sum()),
               'baseline_comparison': ranking.attrs['baselines'],
               'top_20_incremental_signals': json.loads(ranking[ranking.signal].sort_values('incremental_over_strong', ascending=False).head(20).to_json(orient='records')),
               'notes': ['All fits use prior seasons only; within-season covariates use earlier game days only.',
                         'Poisson deviance is a mean-model diagnostic; not calibrated betting log-loss.',
                         'Opponent prior starters and their previous team defensive rating/stocks are defender proxies, not assignments.',
                         'No pregame injury feed: same-position opponent injury unavailable, never inferred from postgame absence.',
                         'S uses nba_engine.season_fit with reconstructed boxscore contexts; ESPN box lacks season-type metadata, so league regular-season context is approximate.',
                         'BH all target-feature tests, day cluster t p-values and day bootstrap CI; played-only selection.',
                         'Signal requires statistical significance and strong baseline at least reconstructed S; reconstruction does not prove parity with actual S.',
                         'S uses present frozen engine parameters; earlier test seasons are retrospective, not historical production snapshots.']}
    (output / 'public_summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    return summary


def reconstruct_s(box):
    """Call production S with as-of ESPN-derived inputs; context is approximate.

    ESPN pack lacks RS/playoff flags and actual production snapshots. The
    current/previous-season log policy approximates extractor early-season
    behavior. Report this as a reconstruction, never exact production S.
    """
    from nba_engine import model
    team_games = box.groupby(['game_date', 'event_id', 'season', 'team', 'opponent'], as_index=False)[['pts', 'reb', 'ast', 'fg3m']].sum(min_count=1)
    team_games.sort_values('game_date', inplace=True)
    context = {}
    for (season, d), targets in box[box.season.isin(SEASONS[1:])].groupby(['season', 'game_date']):
        cur = team_games[(team_games.season == season) & (team_games.game_date < d)]
        previous = f'{int(season[:4]) - 1}-{int(season[2:4]):02d}'
        league_rows = cur if len(cur) >= 100 else team_games[(team_games.season == previous) & (team_games.game_date < d)]
        if league_rows.empty:
            continue
        league = {c.upper(): float(league_rows[c].mean()) for c in ('pts', 'reb', 'ast', 'fg3m')}
        if any(not np.isfinite(v) or v <= 0 for v in league.values()):
            continue
        for opp in targets.opponent.unique():
            allowed = cur[cur.opponent == opp].sort_values('game_date', ascending=False)
            context[(season, d, opp)] = {'status': 'available', 'league_avg': league,
                                          'allowed': {c.upper(): allowed[c].dropna().tolist() for c in ('pts', 'reb', 'ast', 'fg3m')}}
    result = {t: pd.Series(np.nan, index=box.index, dtype=float) for t in TARGETS}
    fields = {'MIN': 'minutes', **{c.upper(): c for c in ('pts', 'reb', 'ast', 'fg3m', 'fga', 'fg3a', 'fta', 'fgm', 'ftm')}}
    for _, player in box.sort_values('game_date').groupby('player_id', sort=False):
        records = player.to_dict('records')
        indexes = player.index.to_list()
        for i, (row, idx) in enumerate(zip(records, indexes)):
            if row['season'] not in SEASONS[1:] or not i:
                continue
            ctx = context.get((row['season'], row['game_date'], row['opponent']))
            if not ctx:
                continue
            prior = [r for r in records[:i] if r['season'] == row['season']]
            # Previous season in the extractor is used early when <10 games.
            if len(prior) < 10:
                previous = f"{int(row['season'][:4]) - 1}-{int(row['season'][2:4]):02d}"
                prior += [r for r in records[:i] if r['season'] == previous]
            prior = [item[1] for item in sorted((r['game_date'], r) for r in prior)][::-1]
            if len(prior) < 5:
                continue
            log = {'dates': [r['game_date'] for r in prior], 'seasons': [r['season'] for r in prior],
                   'teams': [r['team'] for r in prior]}
            for key, source in fields.items():
                log[key] = [r[source] for r in prior]
            values = {}
            for target in ('pts', 'reb', 'ast', 'fg3m'):
                fit = model.season_fit(log, target.upper(), ctx, row['season'], row['team'])
                if fit is not None:
                    result[target].at[idx] = fit['mu']
                    values[target] = fit['mu']
            for target, parts in COMPONENTS.items():
                if all(c in values for c in parts):
                    result[target].at[idx] = sum(values[c] for c in parts)
    return result
