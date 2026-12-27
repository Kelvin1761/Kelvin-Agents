"""Research-only queue preflight. Never advances the real LORD ledger or changes models."""
import argparse
from collections import Counter, defaultdict
import json
import math
from pathlib import Path

import dev_judge
import dev_paired
import learning_split
import lord

DOMAINS = ('au', 'hkjc', 'nba', 'tennis')


def observed_values(names, fitted):
    """Use the same dev-pack lookup and nonempty rule for generation and preflight."""
    values = Counter()
    for race in fitted:
        for row in race['rows']:
            for name in names:
                try:
                    val = dev_paired._value(race, row, name)
                except ValueError:
                    continue
                if val is not None and val != '':
                    values[name] += 1
    return values


def preflight(proposal, fitted, *, rule=None, state=None):
    state = lord.initial_state() if state is None else state
    alpha = lord.next_alpha(state)
    if rule is not None and rule not in (*dev_judge.SCORE_RULES, 'racing_fixed_tilt_v1'):
        return {'status': 'unmapped', 'missing_fields': [], 'power_at_dev': 'unknown', 'n_races': None, 'n_subgroup_runners': None}
    names = [proposal['field'], *proposal['condition']]
    observed = observed_values(names, fitted)
    missing = [name for name in names if not observed[name]]
    if missing:
        return {'status': 'needs_data', 'missing_fields': missing, 'power_at_dev': 'needs_data', 'n_races': None, 'n_subgroup_runners': None}
    try:
        dev_paired.validate_selection(proposal)
        dev_paired.validate_comparator(proposal)
    except (ValueError, KeyError, TypeError):
        return {'status': 'unmapped', 'missing_fields': [], 'power_at_dev': 'unknown', 'n_races': None, 'n_subgroup_runners': None}
    # P2 evaluator requires each input field to exist for every runner in a race.
    usable = []
    for race in fitted:
        try:
            for row in race['rows']:
                for name in names:
                    dev_paired._value(race, row, name)
        except ValueError:
            continue
        usable.append(race)
    if rule in dev_judge.SCORE_RULES:
        try:
            _, result = dev_judge.preflight_for_rule(rule)(fitted, proposal, alpha)
        except ValueError:
            return {'status': 'unmapped', 'missing_fields': [], 'power_at_dev': 'unknown', 'n_races': None, 'n_subgroup_runners': None}
        minimum = result['min_sample']
        out = {'status': 'estimated' if minimum else 'underpowered', 'missing_fields': [],
               'power_at_dev': result['power'] if minimum else 'underpowered',
               'n_races': result['n_races'], 'n_days': result['n_days'],
               'n_subgroup_runners': result['n_subgroup_runners'], 'information': result['information'],
               'excluded': result['excluded'], 'rule': rule,
               'alpha_assumption': alpha}
        if 'p_method' in result:  # v2：功效按實際會用嘅 p 路（MC／尾界）計
            out['p_method'] = result['p_method']
        return out
    original = dev_judge.walk_forward_probabilities
    try:
        dev_judge.walk_forward_probabilities = lambda records, **kwargs: usable
        result, _ = dev_judge._judge_fixed(usable, proposal, allowed_dates={r['date'] for r in usable}, state=state, preflight_only=True)
    finally:
        dev_judge.walk_forward_probabilities = original
    power = result['power']
    min_sample = result['lord'].get('reason') == 'min_sample'
    return {'status': 'underpowered' if min_sample else ('estimated' if power is not None else 'insufficient_data'),
            **({'reason': 'min_sample', 'min_sample': dev_judge.MIN_SAMPLE} if min_sample else {}), 'missing_fields': [],
            'power_at_dev': power if power is not None else ('underpowered' if min_sample else 'unknown'), 'n_races': result['n_races'],
            'n_days': result.get('n_days'),
            'n_subgroup_runners': result['n_subgroup_runners'], 'usable_races': len(usable),
            'excluded_races_missing_fields': len(fitted)-len(usable),
            'alpha_assumption': alpha, 'simulations': 200 if power is not None else 0, 'seed': 20261215}


def prioritise(rows, fitted_by_domain, *, rule=None, state=None):
    state = lord.initial_state() if state is None else state
    lord._validate(state)
    ids = [r['id'] for r in rows]
    if len(ids) != len(set(ids)):
        raise ValueError('duplicate queue ID')
    output = []
    for row in rows:
        row = dict(row)
        domain = row['domain']
        if domain not in DOMAINS:
            raise ValueError('unknown domain')
        # 只凍結排序（priority_score／diversity_excess）；預檢每次重算，資料補齊就唔再報 needs_data（Astra r2）
        frozen = all(k in row for k in ('priority_score', 'diversity_excess'))
        if domain not in fitted_by_domain or fitted_by_domain[domain] is None:
            pre = {'status': 'needs_data', 'reason': 'no_dev_pack', 'missing_fields': ['dev_pack:' + domain], 'power_at_dev': 'needs_data', 'n_races': None, 'n_subgroup_runners': None}
        else:
            pre = preflight(row, fitted_by_domain[domain], rule=row.get('rule') if row.get('rule') is not None else rule, state=state)
        row['power_preflight'] = pre
        row['power_at_dev'] = pre['power_at_dev']
        if not frozen:
            row['priority_score'] = pre['power_at_dev'] if isinstance(pre['power_at_dev'], (int, float)) else 0.0
        output.append(row)
    distribution = {}
    for domain in DOMAINS:
        group = [r for r in output if r['domain'] == domain]
        counts = Counter(tuple(sorted(r['condition'])) for r in group)
        cap = math.floor(len(group) * .3)
        ranked = sorted(group, key=lambda r: (-(r['priority_score'] + (1.0 if r.get('diversity_excess') else 0.0)), r['id']))
        seen = Counter()
        for r in ranked:
            key = tuple(sorted(r['condition']))
            seen[key] += 1
            if 'diversity_excess' not in r:
                r['diversity_excess'] = seen[key] > cap
                if r['diversity_excess']:
                    r['priority_score'] -= 1.0
        distribution[domain] = {'total': len(group), 'cap_count': cap,
            'condition_keys': [{'keys': list(k), 'count': n, 'fraction': n / len(group)} for k, n in sorted(counts.items())],
            'penalised': sum(r['diversity_excess'] for r in group),
            'after_condition_keys': [{'keys': list(k), 'count': n, 'fraction': n / len(group)} for k, n in sorted(counts.items())],
            'note': 'Reordering cannot change the composition of the retained queue.'}
    output = round_robin(output, start=rotation_start(state))
    return output, distribution


def rotation_start(state):
    lord._validate(state)
    if not state['tested']:
        return 0
    domain = state.get('last_domain')
    if domain is None and state.get('gamma_version', 'harmonic_pair_v0') == 'harmonic_pair_v0':
        # 舊版帳（P2／P2.5 試判，全部 exploratory）冇記上次判決 domain：由固定次序第一個開始（Opus 2026-12-16）
        return 0
    if domain not in DOMAINS:
        raise ValueError('last judged domain missing or invalid in LORD ledger')
    return (DOMAINS.index(domain) + 1) % len(DOMAINS)


def round_robin(rows, *, start=0):
    groups = {d: sorted((r for r in rows if r['domain'] == d),
                        key=lambda r: (-r['priority_score'], r['id'])) for d in DOMAINS}
    if sum(map(len, groups.values())) != len(rows):
        raise ValueError('unknown domain')
    order = DOMAINS[start:] + DOMAINS[:start]
    return [groups[d][i] for i in range(max(map(len, groups.values()), default=0))
            for d in order if i < len(groups[d])]


def judge_first_eligible(rows, state, evaluate):
    """Evaluate in fixed rotation; caller persists result and state under one lock."""
    import copy
    lord.next_alpha(state)
    for row in round_robin(rows, start=rotation_start(state)):
        before = copy.deepcopy(state)
        result, after = evaluate(row, copy.deepcopy(state))
        status = result['lord']['status']
        if status in ('dev_supported', 'dev_rejected'):
            if after['tested'] != before['tested'] + 1:
                raise ValueError('invalid judge advancement')
            if after.get('last_domain') != row['domain']:
                raise ValueError('judge did not record judged domain')
            lord.next_alpha(after)
            return {'status': status, 'id': row['id'], 'result': result}, after
        if after != before:
            raise ValueError('ineligible candidate changed ledger')
    return {'status': 'blocked_no_eligible'}, state


def scorecard(rows):
    sources = defaultdict(Counter)
    missing = defaultdict(Counter)
    for row in rows:
        source = row.get('source')
        source = source.get('kind', 'unknown') if isinstance(source, dict) else (source or 'unknown')
        c = sources[source]; c['total'] += 1
        state = row.get('state')
        if state in ('dev_supported', 'supported', 'dev_rejected', 'rejected', 'underpowered', 'unmapped'):
            c['judged'] += 1
        if state in ('dev_supported', 'supported'): c['supported'] += 1
        if state == 'underpowered': c['underpowered'] += 1
        if state == 'unmapped' or row['power_preflight']['status'] == 'unmapped': c['unmapped'] += 1
        pre = row['power_preflight']
        if pre['status'] == 'needs_data': c['needs_data'] += 1
        if pre['status'] == 'underpowered': c['min_sample_underpowered'] += 1
        if pre['status'] == 'estimated' and pre['power_at_dev'] < lord.MIN_POWER: c['estimated_underpowered'] += 1
        if pre['status'] == 'unmapped': c['preflight_unmapped'] += 1
        for field in pre['missing_fields']: missing[row['domain']][field] += 1
    by_source = {s: {**dict(c), 'rates': {'needs_data': c['needs_data'] / c['total'], **{k: c[k] / c['judged'] if c['judged'] else None for k in ('supported', 'underpowered')}, 'unmapped_preflight_or_judged': c['unmapped'] / c['total']}} for s, c in sources.items()}
    gaps = {d: [{'field': f, 'source': 'learning_preflight', 'fill_rate': None, 'weak_rate': None, 'n': n,
                 'why': f'{n} 條假設缺少 dev pack 或欄位'} for f, n in sorted(counts.items(), key=lambda x: (-x[1], x[0]))] for d, counts in missing.items()}
    return {'research_only': True, 'sources': by_source, 'domains': {d: {'gaps': g, 'gaps_total': len(g)} for d, g in gaps.items()}}


def load_fitted(pack_dir, au_dev_dates, control_root):
    fitted = {}
    for domain in ('au', 'hkjc'):
        pack_path = pack_dir / (domain + '.p2g.dev.json')
        if not pack_path.exists():
            continue
        allowed = set(json.loads(au_dev_dates.read_text())) if domain == 'au' else set(learning_split.read_split(control_root, domain)['keys'])
        pack = json.loads(pack_path.read_text())
        if pack.get('domain') != domain or not allowed or {r.get('date') for r in pack['records']} != allowed:
            raise ValueError('pack domain or frozen dev dates mismatch')
        fitted[domain] = dev_judge.walk_forward_probabilities(pack['records'], allowed_dates=allowed)
    return fitted


def main():
    p = argparse.ArgumentParser(); p.add_argument('--queue', type=Path, required=True); p.add_argument('--pack-dir', type=Path, required=True)
    p.add_argument('--au-dev-dates', type=Path, required=True); p.add_argument('--control-root', type=Path, required=True); p.add_argument('--out', type=Path, required=True)
    p.add_argument('--rule', choices=dev_judge.SCORE_RULES)
    p.add_argument('--ledger', type=Path, help='existing global LORD ledger; omit for initial-alpha dry run')
    a = p.parse_args()
    rows = [json.loads(x) for x in a.queue.read_text().splitlines() if x.strip()]
    fitted = load_fitted(a.pack_dir, a.au_dev_dates, a.control_root)
    state = json.loads(a.ledger.read_text()) if a.ledger else lord.initial_state()
    out, diversity = prioritise(rows, fitted, rule=a.rule, state=state)
    card = scorecard(out)
    card['dry_run'] = a.ledger is None
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / 'hypothesis_queue.jsonl').write_text(''.join(json.dumps(r, ensure_ascii=False, allow_nan=False) + '\n' for r in out))
    (a.out / 'source_scorecard.json').write_text(json.dumps(card, ensure_ascii=False, indent=2) + '\n')
    power = Counter(str(r['power_at_dev']) for r in out)
    (a.out / 'report.json').write_text(json.dumps({'dry_run': a.ledger is None, 'power_distribution': dict(power), 'power_by_condition_count': {str(n): dict(Counter(str(r['power_at_dev']) for r in out if len(r['condition']) == n)) for n in (0, 1, 2)}, 'diversity_before_after': diversity, 'missing_fields': card['domains']}, ensure_ascii=False, indent=2) + '\n')


if __name__ == '__main__': main()
