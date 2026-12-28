"""V2 dev-pack staging and queue triage; no model or holdout access.

The existing sealed racing exports are accepted only as inputs; a matched date
index does not establish race-level completeness or point-in-time provenance.
Consequently this module cannot issue dev_supported/dev_rejected verdicts yet.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import learning_split
import learning_specificity
from learning_chain import canonical, atomic_replace

DOMAINS = ('au', 'hkjc', 'nba', 'tennis')
MIN_SAMPLE = {'days': 20, 'subgroup_runners': 100}


def racing_pack(root, domain):
    """Copy a verified sealed dev export, checking every frozen date is present."""
    if domain not in ('au', 'hkjc'):
        raise ValueError('racing pack unavailable for domain')
    split = learning_split.read_split(root, domain)
    rows, digest = learning_split.read_dev(root, domain, with_digest=True)
    expected = set(split['keys'])
    if not expected or {row.get('date') for row in rows} != expected:
        raise ValueError('sealed dev export does not cover every frozen dev date')
    identities = []
    for row in rows:
        meeting, race = row.get('meeting'), row.get('race')
        if not isinstance(meeting, str) or not meeting or race is None or isinstance(race, (dict, list, bool)):
            raise ValueError('missing racing identity')
        identities.append((row['date'], meeting, str(race)))
    if len(identities) != len(set(identities)):
        raise ValueError('duplicate racing identity')
    return {'schema_version': 2, 'domain': domain,
            'created_at': datetime.now(timezone.utc).isoformat(),
            'source': {'kind': 'sealed_dev_export', 'sha256': digest,
                       'split_manifest_sha256': split['manifest_sha256']},
            'coverage': 'all sealed dates present; race completeness and PIT provenance unverified',
            'records': rows}


def write_pack(root, domain):
    """Build from verified inputs and write once without altering older splits."""
    pack = racing_pack(root, domain)
    target = learning_split._reject_symlinks(Path(root) / 'learning' / 'splits_v2' / (domain + '.dev.json'))
    target.parent.mkdir(parents=True, exist_ok=True)
    raw = (canonical(pack) + '\n').encode()
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, 'wb') as out:
            out.write(raw)
            out.flush()
            os.fsync(out.fileno())
        from learning_chain import fsync_dir
        fsync_dir(target.parent)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return hashlib.sha256(raw).hexdigest()


def triage(rows):
    """Preserve research drafts: neither unsupported packs nor drafts get judged."""
    seen = set()
    output = []
    for original in rows:
        row = dict(original)
        identity, domain = row.get('id'), row.get('domain')
        if not isinstance(identity, str) or not identity or identity in seen or domain not in DOMAINS:
            raise ValueError('invalid or duplicate queue identity/domain')
        seen.add(identity)
        if row.get('state') in ('pending_review', 'pending_pack'):
            if domain in ('nba', 'tennis'):
                row['state'] = 'pending_pack'
                row['dev_blocker'] = 'full historical dev pack builder unavailable'
            else:
                reason = learning_specificity.validate(row, domain)
                if reason is None:
                    row['state'] = 'queued'
                    row['dev_blocker'] = 'racing provenance, preregistration and paired evaluator unverified'
                else:
                    row['state'] = 'pending_review'
                    row['dev_blocker'] = 'specificity: ' + reason
        output.append(row)
    return output


def run_queue(path, *, dry_run=True, limit=None):
    path = Path(path)
    if not path.exists():
        return []
    # The factory and this writer share one lock; never truncate the lock file.
    def process():
        rows = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]
        if limit is not None and (type(limit) is not int or limit < 1):
            raise ValueError('limit must be positive')
        count = len(rows) if limit is None else min(limit, len(rows))
        updated = triage(rows[:count])
        # Detect duplicate IDs across the entire queue before any write.
        ids = [r.get('id') for r in rows]
        if len(set(ids)) != len(ids):
            raise ValueError('duplicate queue identity')
        if not dry_run:
            atomic_replace(path, ''.join(canonical(r) + '\n' for r in updated + rows[count:]).encode())
        return updated
    if dry_run:
        return process()
    with path.with_name('hypothesis_queue.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return process()


def select_structured(rows, per_domain=3):
    """Select eligible drafts deterministically; selection is not a judgment."""
    if type(per_domain) is not int or per_domain < 1:
        raise ValueError('invalid selection count')
    seen = set()
    eligible = {'au': [], 'hkjc': []}
    for row in rows:
        identity, domain = row.get('id'), row.get('domain')
        if not isinstance(identity, str) or not identity or identity in seen or domain not in DOMAINS:
            raise ValueError('invalid or duplicate queue identity/domain')
        seen.add(identity)
        score = row.get('priority_score')
        if domain not in eligible or row.get('state') != 'pending_review':
            continue
        if type(score) not in (int, float) or not __import__('math').isfinite(score):
            raise ValueError('invalid priority score')
        if learning_specificity.validate(row, domain) is None:
            eligible[domain].append(row)
    selected = []
    for domain in ('au', 'hkjc'):
        ranked = sorted(eligible[domain], key=lambda row: (-row['priority_score'], row['id']))
        if len(ranked) < per_domain:
            raise ValueError('insufficient eligible ' + domain + ' drafts')
        selected.extend(ranked[:per_domain])
    return selected


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--control-root', type=Path)
    parser.add_argument('--queue', type=Path, help='explicit queue path')
    parser.add_argument('--limit', type=int)
    parser.add_argument('--select-structured', action='store_true', help='read-only priority selection of three AU and three HKJC drafts')
    parser.add_argument('--build-pack', choices=('au', 'hkjc'))
    parser.add_argument('--apply', action='store_true', help='write pending states or pack; default is read-only')
    args = parser.parse_args(argv)
    if args.build_pack:
        if args.control_root is None:
            parser.error('--build-pack requires --control-root')
        pack = racing_pack(args.control_root, args.build_pack)
        summary = {k: v for k, v in pack.items() if k != 'records'}
        summary['record_count'] = len(pack['records'])
        if args.apply:
            summary['pack_sha256'] = write_pack(args.control_root, args.build_pack)
        print(json.dumps(summary, ensure_ascii=False))
        return 0
    if args.queue is None and args.control_root is None:
        parser.error('provide --queue or --control-root')
    path = args.queue if args.queue is not None else args.control_root / 'learning' / 'hypothesis_queue.jsonl'
    if not path.exists():
        print(json.dumps({'error': 'queue missing', 'path': str(path)}))
        return 2
    if args.select_structured:
        if args.apply or args.limit is not None:
            parser.error('--select-structured is read-only and cannot use --limit')
        rows = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]
        print(json.dumps(select_structured(rows), ensure_ascii=False))
        return 0
    print(json.dumps(run_queue(path, dry_run=not args.apply, limit=args.limit), ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())


def walk_forward_probabilities(records, *, allowed_dates):
    """Fit the market ruler's pure ability model on strictly earlier dev days."""
    import sys
    from collections import defaultdict
    import numpy as np
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'shared_racing' / 'scripts'))
    import market_ruler
    allowed = set(allowed_dates)
    if not allowed or any(r.get('date') not in allowed for r in records):
        raise ValueError('date outside dev whitelist')
    by_day = defaultdict(list)
    identities = set()
    for race in records:
        key = (race['date'], race['meeting'], str(race['race']))
        if key in identities:
            raise ValueError('duplicate race')
        identities.add(key)
        rows = race['rows']
        abilities = [row.get('ability', row.get('raw')) for row in rows]
        if len(rows) < 2 or any(type(x) not in (int, float) or not np.isfinite(x) for x in abilities):
            continue
        winners = [i for i, row in enumerate(rows) if row.get('pos') == 1]
        if len(winners) != 1:
            continue
        a = np.asarray(abilities, dtype=float)
        z = (a - a.mean()) / a.std() if a.std() else np.zeros(len(a))
        by_day[race['date']].append((race, {'z': z, 'logp': np.zeros(len(a)), 'win': winners[0]}))
    days = sorted(by_day)
    training = []
    output = []
    theta = None
    for j, day in enumerate(days):
        if j >= market_ruler.WARMUP_DAYS:
            if theta is None or (j - market_ruler.WARMUP_DAYS) % market_ruler.REFIT_EVERY == 0:
                theta = market_ruler._fit(market_ruler._win_nll, [0., 0.], training, True)
            for race, model in by_day[day]:
                logits = theta[1] * model['z']
                weights = np.exp(logits - logits.max())
                probabilities = weights / weights.sum()
                output.append({**race, 'rows': [dict(row, win_probability=float(p))
                                               for row, p in zip(race['rows'], probabilities)]})
        training.extend(model for _, model in by_day[day])
    return output


def judge(records, proposal, *, allowed_dates, state, seed=20261215, simulations=200, bootstrap_iterations=2000, rule=None, preregistration=None):
    if rule == SCORE_RULE:
        return judge_score(records, proposal, allowed_dates=allowed_dates, state=state, seed=seed, preregistration=preregistration)
    if rule == SCORE_RULE_V2:
        return judge_score_v2(records, proposal, allowed_dates=allowed_dates, state=state, seed=seed, preregistration=preregistration)
    if rule is not None:
        raise ValueError('unknown rule')
    _verify_preregistration(proposal, preregistration, 'racing_fixed_tilt_v1')
    return _judge_fixed(records, proposal, allowed_dates=allowed_dates, state=state, seed=seed, simulations=simulations, bootstrap_iterations=bootstrap_iterations)


def _judge_fixed(records, proposal, *, allowed_dates, state, seed=20261215, simulations=200, bootstrap_iterations=2000, preflight_only=False):
    """Exploratory fixed tilt; caller is responsible for preregistration."""
    import numpy as np
    import dev_paired
    day_bootstrap = dev_paired.day_bootstrap
    import lord
    if simulations < 1 or bootstrap_iterations < 100:
        raise ValueError('insufficient simulation or bootstrap iterations')
    dev_paired.validate_selection(proposal)
    try:
        dev_paired.validate_comparator(proposal)
    except ValueError:
        return {'n_races': None, 'n_subgroup_runners': None, 'power': None, 'delta': None, 'ci': None, 'p': None, 'lord': {'status': 'unsupported_comparator'}}, state
    identity = lord.fingerprint(proposal)
    if identity in state['fingerprints']:
        raise ValueError('duplicate hypothesis fingerprint')
    fitted = walk_forward_probabilities(records, allowed_dates=allowed_dates)
    candidates = []
    for race in fitted:
        candidate = dev_paired.candidate_distribution(race, proposal)
        if candidate is not None:
            candidates.append((race, *candidate))
    days = sorted({race['date'] for race, _, _ in candidates})
    subgroup_runners = sum(sum(mask) for _, mask, _ in candidates)
    if len(days) < MIN_SAMPLE['days'] or subgroup_runners < MIN_SAMPLE['subgroup_runners']:
        return {'n_races': len(candidates), 'n_days': len(days), 'n_subgroup_runners': subgroup_runners,
                'power': None, 'delta': None, 'ci': None, 'p': None,
                'lord': {'status': 'underpowered', 'reason': 'min_sample'}}, state
    alpha = lord.next_alpha(state)
    bootstrap_iterations = day_bootstrap.resolution_iterations(alpha, bootstrap_iterations)
    if bootstrap_iterations is None:
        return {'n_races': len(candidates), 'n_days': len(days), 'n_subgroup_runners': subgroup_runners,
                'power': None, 'delta': None, 'ci': None, 'p': None,
                'lord': {'status': 'compute_budget', 'reason': 'bootstrap_resolution', 'alpha': alpha}}, state
    day_idx = {day: i for i, day in enumerate(days)}
    day_ids = np.array([day_idx[race['date']] for race, _, _ in candidates])
    rng = np.random.default_rng(seed)
    indices = rng.integers(0, len(days), size=(bootstrap_iterations, len(days)))
    losses = [np.log(np.array([row['win_probability'] for row in race['rows']]) / q)
              for race, _, q in candidates]
    power_hits = 0
    for _ in range(simulations):
        values = np.array([v[rng.choice(len(q), p=q)] for (_, _, q), v in zip(candidates, losses)])
        _, simulated_p = day_bootstrap.bootstrap_samples(day_ids, values, indices)
        power_hits += int(simulated_p <= alpha)
    power = power_hits / simulations
    if power < lord.MIN_POWER or preflight_only:
        return {'n_races': len(candidates), 'n_days': len(days), 'n_subgroup_runners': subgroup_runners,
                'power': power, 'delta': None, 'ci': None, 'p': None,
                'lord': {'status': 'underpowered', 'reason': 'power'} if power < lord.MIN_POWER else {'status': 'eligible'},
                'simulations': simulations, 'bootstrap_iterations': bootstrap_iterations}, state
    observed = np.array([v[next(i for i, row in enumerate(race['rows']) if row.get('pos') == 1)]
                         for (race, _, _), v in zip(candidates, losses)])
    boot, p = day_bootstrap.bootstrap_samples(day_ids, observed, indices)
    state, decision = lord.advance(state, power_at_dev=power, p_value=p, proposal=proposal)
    return {'n_races': len(candidates), 'n_days': len(days), 'n_subgroup_runners': subgroup_runners,
            'power': power, 'delta': float(observed.mean()), 'ci': [float(x) for x in np.quantile(boot, [.025, .975])],
            'p': p, 'lord': decision, 'simulations': simulations, 'bootstrap_iterations': bootstrap_iterations}, state


SCORE_RULE = 'racing_dev_score_v1'


def score_design(fitted, proposal):
    """Construct the frozen binary subgroup; missing inputs exclude the race."""
    import math
    import statistics
    import dev_paired
    dev_paired.validate_selection(proposal)
    if proposal.get('comparator') != {'op': 'gt', 'value': '同場賽前中位數'}:
        raise ValueError('unsupported_comparator')
    if proposal.get('direction') not in ('model_under', 'model_over'):
        raise ValueError('invalid direction')
    candidates, missing, invariant = [], 0, 0
    for race in fitted:
        try:
            values = [dev_paired._value(race, row, proposal['field']) for row in race['rows']]
            conditions = [[dev_paired._value(race, row, k) for k in proposal['condition']] for row in race['rows']]
            if any(type(v) not in (int, float) or not math.isfinite(v) for v in values) or any(v is None for row in conditions for v in row):
                raise ValueError('missing input')
        except (ValueError, KeyError, TypeError):
            missing += 1
            continue
        median = statistics.median(values)
        mask = [v > median and all(actual == expected for actual, expected in zip(c, proposal['condition'].values())) for v, c in zip(values, conditions)]
        if not any(mask) or all(mask):
            invariant += 1
            continue
        probs = [row['win_probability'] for row in race['rows']]
        if any(type(p) not in (int, float) or not math.isfinite(p) or p < 0 for p in probs) or not math.isclose(sum(probs), 1, abs_tol=1e-6):
            raise ValueError('invalid frozen win probabilities')
        mass = sum(p for p, selected in zip(probs, mask) if selected)
        if mass <= 0 or mass >= 1:
            invariant += 1
            continue
        candidates.append((race, mask, mass))
    return candidates, {'missing_fields': missing, 'invariant_subgroup': invariant}


def score_preflight(fitted, proposal, alpha):
    import math
    from statistics import NormalDist
    candidates, excluded = score_design(fitted, proposal)
    days = len({r['date'] for r, _, _ in candidates})
    runners = sum(sum(mask) for _, mask, _ in candidates)
    info = sum(m * (1 - m) for _, _, m in candidates)
    power = NormalDist().cdf(.10 * math.sqrt(info) - NormalDist().inv_cdf(1 - alpha))
    return candidates, {'n_races': len(candidates), 'n_days': days, 'n_subgroup_runners': runners,
                        'information': info, 'power': power, 'excluded': excluded,
                        'min_sample': days >= MIN_SAMPLE['days'] and runners >= MIN_SAMPLE['subgroup_runners']}


def wild_score_pvalue(day_scores, iterations, seed=20261215, batch_size=512):
    import numpy as np
    scores = np.asarray(day_scores, dtype=float)
    if scores.ndim != 1 or not len(scores) or not np.all(np.isfinite(scores)):
        raise ValueError('invalid daily scores')
    if type(iterations) is not int or iterations < 1 or type(batch_size) is not int or batch_size < 1:
        raise ValueError('invalid bootstrap settings')
    if not np.any(scores):
        return 1.0
    rng = np.random.default_rng(seed)
    observed = scores.sum()
    hits = 0
    for start in range(0, iterations, batch_size):
        count = min(batch_size, iterations - start)
        signs = rng.integers(0, 2, size=(count, len(scores)), dtype=np.int8) * 2 - 1
        hits += int(np.count_nonzero(signs @ scores >= observed - 1e-12))
    return (1 + hits) / (iterations + 1)


def _verify_preregistration(proposal, registration, rule):
    import lord
    if not isinstance(registration, tuple) or len(registration) != 2:
        raise ValueError('sealed preregistration required: (ledger path, id)')
    path, identity = registration
    rows = [json.loads(line) for line in Path(path).read_text(encoding='utf-8').splitlines() if line.strip()]
    matches = [row for row in rows if row.get('id') == identity]
    if len(matches) != 1 or matches[0].get('source', {}).get('kind') != 'v2-preregistration':
        raise ValueError('sealed preregistration required')
    registration = matches[0]
    frozen_rule = registration.get('frozen_rule', lord.DEFAULT_RULE)
    if frozen_rule != rule:
        raise ValueError('preregistered rule mismatch')
    frozen = registration.get('frozen_proposal')
    digest = registration.get('frozen_fingerprint')
    if not isinstance(frozen, dict) or not digest or lord.fingerprint(frozen) != digest:
        raise ValueError('sealed preregistration fingerprint missing or invalid')
    current = {k: proposal[k] for k in ('domain', 'field', 'condition', 'comparator', 'direction')}
    if rule in (SCORE_RULE, SCORE_RULE_V2):
        current['rule'] = rule
    if proposal.get('rule', rule) != rule or lord.fingerprint(current) != digest:
        raise ValueError('preregistered hypothesis mismatch')
    return registration


def score_iterations(alpha, max_iterations=2000000):
    """Required score bootstrap count, bounded by the hard compute limit."""
    import math
    if type(max_iterations) is not int or max_iterations < 1:
        raise ValueError('invalid resource limit')
    required = max(9999, math.ceil(10 / alpha))
    return required if required <= min(max_iterations, 2000000) else None


def _score_duplicate(proposal, state):
    import itertools
    import lord
    condition = proposal['condition']
    alternatives = []
    for value in condition.values():
        if type(value) is bool:
            alternatives.append((value, int(value)))
        elif type(value) in (int, float) and value in (0, 1):
            alternatives.append((value, bool(value)))
        else:
            alternatives.append((value,))
    if sum(len(x) == 2 for x in alternatives) > 12:
        # 組合太多唔展開等值；照舊 v1 行為，只檢原樣指紋，唔 raise
        return lord.fingerprint(proposal) in state['fingerprints']
    if lord.fingerprint(proposal) in state['fingerprints']:
        return True
    other_rule = SCORE_RULE_V2 if proposal['rule'] == SCORE_RULE else SCORE_RULE
    return any(lord.fingerprint({**proposal, 'condition': dict(zip(condition, values)), 'rule': other_rule})
               in state['fingerprints'] for values in itertools.product(*alternatives))


def judge_score(records, proposal, *, allowed_dates, state, seed=20261215, max_iterations=2000000, preregistration=None):
    """Preregistered score rule; never changes the input LORD state."""
    import math
    from collections import defaultdict
    import lord
    _verify_preregistration(proposal, preregistration, SCORE_RULE)
    proposal = {**proposal, 'rule': SCORE_RULE}
    if _score_duplicate(proposal, state):
        raise ValueError('duplicate hypothesis fingerprint')
    alpha = lord.next_alpha(state)
    fitted = walk_forward_probabilities(records, allowed_dates=allowed_dates)
    try:
        candidates, result = score_preflight(fitted, proposal, alpha)
    except ValueError as exc:
        if str(exc) == 'unsupported_comparator':
            return {'rule': SCORE_RULE, 'p': None, 'lord': {'status': 'unsupported_comparator'}}, state
        raise
    result.update(rule=SCORE_RULE, p=None)
    if not result.pop('min_sample'):
        result['lord'] = {'status': 'underpowered', 'reason': 'min_sample'}
        return result, state
    if result['power'] < lord.MIN_POWER:
        result['lord'] = {'status': 'underpowered', 'reason': 'power'}
        return result, state
    iterations = score_iterations(alpha, max_iterations)
    if iterations is None:
        result['lord'] = {'status': 'compute_budget', 'reason': 'bootstrap_resolution', 'alpha': alpha}
        return result, state
    daily = defaultdict(float)
    sign = 1 if proposal['direction'] == 'model_under' else -1
    for race, mask, mass in candidates:
        winners = [i for i, row in enumerate(race['rows']) if row.get('pos') == 1]
        if len(winners) != 1:
            raise ValueError('race must have exactly one winner')
        daily[race['date']] += sign * (int(mask[winners[0]]) - mass)
    scores = [daily[d] for d in sorted(daily)]
    denom = math.sqrt(sum(x*x for x in scores))
    result['statistic'] = sum(scores) / denom if denom else 0.0
    result['p'] = wild_score_pvalue(scores, iterations, seed)
    result['bootstrap_iterations'] = iterations
    new_state, result['lord'] = lord.advance(state, power_at_dev=result['power'], p_value=result['p'], proposal=proposal)
    return result, new_state


# ---------------------------------------------------------------- racing_dev_score_v2
# 同 v1 一樣嘅子組、score、按賽日 sign-flip 零假設、LORD++ 帳、γ、α、功效閘；唯一分別係 p 值點計：
# 當前 α 下 MC 次數夠預算（≤ 2,000,000）就照 v1 跑 MC；唔夠就用 Rademacher 次高斯（Hoeffding）尾界，
# 唔再記 compute_budget。固定 seed MC 已有反保守反例，唔可以聲稱 v2 有效；須另設新 rule 修正。
# v2 只供研究；正式新登記仍用 v1。v1 原樣保留，已封印嘅 v1 預登記只可以用 v1 判。

SCORE_RULE_V2 = 'racing_dev_score_v2'
SCORE_RULES = (SCORE_RULE, SCORE_RULE_V2)
SCORE_V2_MAX_ITERATIONS = 2000000
SCORE_V2_GAMMA_STAR = .10
# 浮點捨入只可以令 p 變大：指數乘 (1 - slack)，遠大過 fsum 嘅相對誤差（~1e-15）
SCORE_V2_BOUND_SLACK = 1e-9
MC_PATH = 'sign_flip_monte_carlo'
BOUND_PATH = 'subgaussian_bound'
SCORE_V2_METHOD = {
    'rule': SCORE_RULE_V2,
    'null': '賽日 score 喺 |s_d| 已知下逐日獨立、對 0 對稱（同 v1 sign-flip 同一個 null）',
    'statistic': 'T = Σs_d / √Σs_d²（按賽日合計，方向已入 s_d）',
    'path_rule': 'max(9999, ceil(10/α)) ≤ 2,000,000 → MC；否則 → 尾界；只睇 α 同固定上限',
    'monte_carlo': {'p': '(1+hits)/(B+1)，hits = #{翻號和 ≥ 觀察和 − 1e-12}', 'batch_size': 512,
                    'max_iterations': SCORE_V2_MAX_ITERATIONS, 'power': 'Φ(0.10√I − z_{1−α})（同 v1）'},
    'bound': {'p': 'exp(−(1−1e-9)·T²/2)，T ≤ 0 或全零 → 1', 'proof': 'Hoeffding：P(Σε_d|s_d| ≥ t) ≤ exp(−t²/2Σs_d²)',
              'power': 'Φ(0.10√I − √(2 ln(1/α)))'},
    'gamma_star': SCORE_V2_GAMMA_STAR,
}


def score_v2_path(alpha, max_iterations=SCORE_V2_MAX_ITERATIONS):
    """(path, MC iterations)；只靠判決前已知嘅 α 同固定上限決定。"""
    import math
    if type(alpha) not in (int, float) or not math.isfinite(alpha) or not 0 < alpha < 1:
        raise ValueError('invalid alpha')
    iterations = score_iterations(alpha, max_iterations)
    return (MC_PATH, iterations) if iterations is not None else (BOUND_PATH, None)


def bound_power(information, alpha):
    """尾界路嘅功效規劃：臨界值 √(2 ln(1/α)) 一定大過 z_{1−α}，所以只會比 v1 更嚴。

    注意：呢個係高估嘅近似，只用總 information，冇反映每日 score 同時入統計量分母；
    合成模擬實際支持率明顯偏低（日數少時可近 0）。只供研究，算法刻意唔改。
    """
    import math
    from statistics import NormalDist
    if type(information) not in (int, float) or not math.isfinite(information) or information < 0:
        raise ValueError('invalid information')
    return NormalDist().cdf(SCORE_V2_GAMMA_STAR * math.sqrt(information) - math.sqrt(-2 * math.log(alpha)))


def subgaussian_score_pvalue(day_scores):
    """單側 sign-flip p 嘅保守上界，唔使抽樣；回傳 (p, log p)。

    H0：已知 a_d=|s_d| 下，正負號係獨立 Rademacher。Chernoff＋cosh(x) ≤ exp(x²/2) 得
    P(Σε_d a_d ≥ t) ≤ exp(−t²/(2Σa_d²))。所以 p = exp(−T²/2)（T>0）：
    1. 一定 ≥ 精確 sign-flip p（亦即 ≥ MC 估緊嗰個數）；
    2. P_H0(p ≤ u) = P(T ≥ √(2 ln 1/u)) ≤ u，即 super-uniform（有效 p 值）。
    """
    import math
    scores = [float(x) for x in day_scores]
    if not scores or not all(math.isfinite(x) for x in scores):
        raise ValueError('invalid daily scores')
    total = math.fsum(scores)
    squares = math.fsum(x * x for x in scores)
    if squares == 0 or total <= 0:
        return 1.0, 0.0
    log_p = -(total * total / squares) / 2 * (1 - SCORE_V2_BOUND_SLACK)
    return min(1.0, math.exp(log_p)), log_p


def _daily_scores_v2(candidates, direction):
    from collections import defaultdict
    daily = defaultdict(float)
    sign = 1 if direction == 'model_under' else -1
    for race, mask, mass in candidates:
        winners = [i for i, row in enumerate(race['rows']) if row.get('pos') == 1]
        if len(winners) != 1:
            raise ValueError('race must have exactly one winner')
        daily[race['date']] += sign * (int(mask[winners[0]]) - mass)
    return [daily[d] for d in sorted(daily)]


def score_preflight_v2(fitted, proposal, alpha, max_iterations=SCORE_V2_MAX_ITERATIONS):
    """v1 預檢＋按實際會用嘅 p 路計功效（只用賽前 mass，冇睇賽果）。"""
    import math
    path, iterations = score_v2_path(alpha, max_iterations)
    # v1 uses 1-alpha, which rounds to 1 for tiny alpha. Only v2 needs
    # its result overridden on the bound path; keep v1 itself unchanged.
    candidates, result = score_preflight(fitted, proposal, max(alpha, 1e-15))
    if path == BOUND_PATH:
        result['power'] = bound_power(result['information'], alpha)
        # Even identical positive daily scores cannot exceed T² = n_days.
        if result['n_days'] * (1 - SCORE_V2_BOUND_SLACK) < -2 * math.log(alpha):
            result['power'] = 0.0
    # MC 路嘅功效沿 v1 公式（score_preflight 已計），兩條路都唔放寬 0.5 門檻
    result.update(p_method=path, bootstrap_iterations=iterations)
    return candidates, result


def preflight_for_rule(rule):
    if rule == SCORE_RULE:
        return score_preflight
    if rule == SCORE_RULE_V2:
        return score_preflight_v2
    raise ValueError('unknown rule')


def judge_for_rule(rule):
    if rule == SCORE_RULE:
        return judge_score
    if rule == SCORE_RULE_V2:
        return judge_score_v2
    raise ValueError('unknown rule')


def judge_score_v2(records, proposal, *, allowed_dates, state, seed=20261215,
                   max_iterations=SCORE_V2_MAX_ITERATIONS, preregistration=None):
    """預登記 score v2；跳過（樣本／功效不足）唔計觀察 p、唔郁帳。"""
    import math
    import lord
    if type(seed) is not int or seed < 0 or max_iterations != SCORE_V2_MAX_ITERATIONS:
        raise ValueError('preregistered v2 settings mismatch')
    registration = _verify_preregistration(proposal, preregistration, SCORE_RULE_V2)
    if type(registration.get('seed')) is not int or registration['seed'] != seed:
        raise ValueError('preregistered settings seed mismatch')
    proposal = {**proposal, 'rule': SCORE_RULE_V2}
    if _score_duplicate(proposal, state):
        raise ValueError('duplicate hypothesis fingerprint')
    alpha = lord.next_alpha(state)
    fitted = walk_forward_probabilities(records, allowed_dates=allowed_dates)
    try:
        candidates, result = score_preflight_v2(fitted, proposal, alpha, max_iterations)
    except ValueError as exc:
        if str(exc) == 'unsupported_comparator':
            return {'rule': SCORE_RULE_V2, 'p': None, 'lord': {'status': 'unsupported_comparator'}}, state
        raise
    result.update(rule=SCORE_RULE_V2, p=None)
    if not result.pop('min_sample'):
        result['lord'] = {'status': 'underpowered', 'reason': 'min_sample'}
        return result, state
    if result['power'] < lord.MIN_POWER:
        result['lord'] = {'status': 'underpowered', 'reason': 'power'}
        return result, state
    scores = _daily_scores_v2(candidates, proposal['direction'])
    denom = math.sqrt(math.fsum(x * x for x in scores))
    result['statistic'] = math.fsum(scores) / denom if denom else 0.0
    if result['p_method'] == MC_PATH:
        result['p'] = wild_score_pvalue(scores, result['bootstrap_iterations'], seed)
    else:
        result['p'], result['log_p'] = subgaussian_score_pvalue(scores)
    new_state, result['lord'] = lord.advance(state, power_at_dev=result['power'], p_value=result['p'], proposal=proposal)
    return result, new_state
