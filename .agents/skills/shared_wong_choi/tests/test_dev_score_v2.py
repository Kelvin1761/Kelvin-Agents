"""racing_dev_score_v2：MC 夠預算用 MC，唔夠用次高斯尾界；null 下唔可以反保守。

統計部分分三層：
1. 窮舉（冇抽樣誤差）：喺 sign-flip null 下逐個翻號組合計，證明尾界 p super-uniform，而且一定 ≥ 精確 sign-flip p。
2. 模擬：對稱重尾 null、同「頭馬按模型機率抽」嘅真實 null（score 偏斜、唔對稱），量拒絕率。
3. 整條判官（judge_score_v2）喺 null 下兩條 p 路嘅拒絕率。
模擬只驗證實作同假設敏感度，唔代替數學保證；共用 dev 下多假設之間嘅相依問題唔喺呢度解決。
"""
import hashlib
import json
import math
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import dev_judge as judge  # noqa: E402
import lord  # noqa: E402

P = {'domain': 'au', 'field': 'ability', 'condition': {}, 'comparator': {'op': 'gt', 'value': '同場賽前中位數'},
     'direction': 'model_under'}


def binomial_upper(alpha, n):
    """拒絕次數嘅寬鬆上限：期望 + 3 個標準差（有效 p 值下超過嘅機會 < 0.2%）。"""
    return alpha * n + 3 * math.sqrt(alpha * (1 - alpha) * n)


def all_sign_sums(magnitudes):
    """全部 2^D 個翻號組合嘅 Σε_d a_d（每個組合喺 H0 下機率相同）。"""
    sums = np.zeros(1)
    for a in magnitudes:
        sums = np.concatenate([sums + a, sums - a])
    return sums


def all_sign_vectors(d):
    idx = np.arange(2 ** d)[:, None]
    return ((idx >> np.arange(d)) & 1) * 2 - 1


def strong_races(days, per_day=1):
    """每場 10 匹、機率 0.1；子組 = ability 5–9（mass 0.5），頭馬永遠係 9 號（子組）。"""
    out = []
    for d in range(days):
        for n in range(per_day):
            rows = [{'ability': i, 'pos': 1 if i == 9 else 2, 'win_probability': .1} for i in range(10)]
            out.append({'date': str(date(2024, 1, 1) + timedelta(days=d)), 'meeting': 'm', 'race': n, 'rows': rows})
    return out


def null_races(rng, days=40, per_day=3, runners=10):
    """真實 null：頭馬按凍結嘅模型機率抽，子組（ability > 中位數）冇任何真效應。"""
    out = []
    for d in range(days):
        for n in range(per_day):
            ability = rng.normal(size=runners)
            logits = .5 * ability
            prob = np.exp(logits - logits.max())
            prob /= prob.sum()
            winner = int(rng.choice(runners, p=prob))
            rows = [{'ability': float(ability[i]), 'pos': 1 if i == winner else 2, 'win_probability': float(prob[i])}
                    for i in range(runners)]
            out.append({'date': str(date(2024, 1, 1) + timedelta(days=d)), 'meeting': 'm', 'race': n, 'rows': rows})
    return out


def registration(tmp_path, proposal=P, rule=judge.SCORE_RULE_V2, name='queue.jsonl'):
    frozen = {k: proposal[k] for k in ('domain', 'field', 'condition', 'comparator', 'direction')}
    if rule in judge.SCORE_RULES:
        frozen['rule'] = rule
    record = {'id': 'h', 'seed': 20261215, 'source': {'kind': 'v2-preregistration'}, 'frozen_rule': rule,
              'frozen_proposal': frozen, 'frozen_fingerprint': lord.fingerprint(frozen)}
    path = tmp_path / name
    path.write_text(json.dumps(record))
    return (path, 'h')


def ledger_without_rejections(n):
    """連續 n 次冇支持之後嘅合法帳（直接構造；n=25 有 test 同逐次 advance 對數）。"""
    state = lord.initial_state()
    spent = 0.0
    for t in range(1, n + 1):
        spent += lord.INITIAL_WEALTH * lord.gamma(t)
    state.update(tested=n, spent=spent, wealth=lord.INITIAL_WEALTH - spent,
                 fingerprints=[hashlib.sha256(f'prior-{i}'.encode()).hexdigest() for i in range(n)],
                 last_domain='hkjc' if n else None)
    if not n:
        state.pop('last_domain')
    lord._validate(state)
    return state


@pytest.fixture
def identity_fit(monkeypatch):
    monkeypatch.setattr(judge, 'walk_forward_probabilities', lambda records, **kw: records)


@pytest.fixture
def forced_power(monkeypatch, identity_fit):
    """兩條 p 路都強制功效 0.9，專門測 p 值同帳（功效閘另有 test）。"""
    original = judge.score_preflight

    def wrapped(*args):
        candidates, result = original(*args)
        result['power'] = .9
        return candidates, result
    monkeypatch.setattr(judge, 'score_preflight', wrapped)
    monkeypatch.setattr(judge, 'bound_power', lambda information, alpha: .9)


# ---------------------------------------------------------------- 版本同登記

def test_rule_registry_consistent_and_fingerprint_distinct():
    import hypothesis_factory
    assert hypothesis_factory.SCORE_RULES == judge.SCORE_RULES == ('racing_dev_score_v1', 'racing_dev_score_v2')
    assert judge.SCORE_RULE == 'racing_dev_score_v1'  # 舊版本原名照留
    assert lord.fingerprint(dict(P, rule=judge.SCORE_RULE)) != lord.fingerprint(dict(P, rule=judge.SCORE_RULE_V2))
    assert judge.preflight_for_rule(judge.SCORE_RULE) is judge.score_preflight
    assert judge.judge_for_rule(judge.SCORE_RULE) is judge.judge_score
    with pytest.raises(ValueError):
        judge.judge_for_rule(None)


def test_cross_version_registration_is_refused(tmp_path, forced_power):
    data = strong_races(20)
    with pytest.raises(ValueError, match='rule mismatch'):
        judge.judge_score_v2(data, P, allowed_dates=set(), state=lord.initial_state(),
                             preregistration=registration(tmp_path, rule=judge.SCORE_RULE))
    with pytest.raises(ValueError, match='rule mismatch'):
        judge.judge_score(data, P, allowed_dates=set(), state=lord.initial_state(),
                          preregistration=registration(tmp_path, rule=judge.SCORE_RULE_V2))
    with pytest.raises(ValueError, match='preregistration'):
        judge.judge_score_v2(data, P, allowed_dates=set(), state=lord.initial_state())
    _, state = judge.judge_score_v2(data, P, allowed_dates=set(), state=lord.initial_state(),
                                    preregistration=registration(tmp_path))
    with pytest.raises(ValueError, match='duplicate'):
        judge.judge_score_v2(data, P, allowed_dates=set(), state=state, preregistration=registration(tmp_path))
    # judge() 分派：raw 欄喺白名單但合成資料冇 → 全部缺欄 → min_sample，唔計 p
    result, _ = judge.judge(data, dict(P, field='raw'), allowed_dates=set(), state=lord.initial_state(),
                            rule=judge.SCORE_RULE_V2,
                            preregistration=registration(tmp_path, dict(P, field='raw'), name='o.jsonl'))
    assert result['rule'] == judge.SCORE_RULE_V2 and result['lord']['reason'] == 'min_sample' and result['p'] is None


def test_factory_treats_v1_and_v2_as_one_mechanism(tmp_path):
    """舊 v1 假設唔可以換做 v2 再登記一次（換版本唔係新證據）。"""
    import hypothesis_factory as factory
    from learning_chain import canonical
    now = datetime.now(timezone.utc)
    data = {'text': 'source'}
    source = {'kind': 'knowledge', 'domain': 'au', 'as_of': now.isoformat(),
              'data': data, 'sha256': hashlib.sha256(canonical(data).encode()).hexdigest()}
    proposal = {'title': 'rest', 'cohort': ['tag:rest'], 'direction': 'model_under',
                'baseline': 'frozen', 'metric': 'score', 'power': 'TBD', 'fold': 'chronological',
                'seed': 7, 'stopping': 'fixed N', 'family': 'rest', 'domain': 'au', 'field': 'days_since_last_run',
                'condition': {'stage': 'first_up'}, 'comparator': {'op': 'gt', 'value': 20},
                'mechanism': 'fatigue', 'pit_safe': True}
    old, created = factory.preregister(tmp_path, 'au', dict(proposal, rule=judge.SCORE_RULE), [source], as_of=now)
    assert created and old['frozen_rule'] == judge.SCORE_RULE
    again, created = factory.preregister(tmp_path, 'au', dict(proposal, rule=judge.SCORE_RULE_V2), [source], as_of=now)
    assert not created and again['id'] == old['id'] and again['frozen_rule'] == judge.SCORE_RULE
    # 新 v2 假設照常登記，frozen 指紋包含 v2
    fresh, created = factory.preregister(tmp_path, 'au', dict(proposal, rule=judge.SCORE_RULE_V2, cohort=['tag:new']),
                                         [source], as_of=now)
    assert not created and fresh['id'] == old['id']
    fresh, created = factory.preregister(tmp_path, 'au', dict(proposal, rule=judge.SCORE_RULE_V2, cohort=['tag:new'], direction='model_over'), [source], as_of=now)
    assert created and fresh['frozen_rule'] == judge.SCORE_RULE_V2
    assert lord.fingerprint(fresh['frozen_proposal']) == fresh['frozen_fingerprint']


# ---------------------------------------------------------------- 尾界本身

def test_bound_edge_cases():
    assert judge.subgaussian_score_pvalue([0, 0, 0]) == (1.0, 0.0)
    assert judge.subgaussian_score_pvalue([-1] * 30) == (1.0, 0.0)
    assert judge.subgaussian_score_pvalue([1, -1]) == (1.0, 0.0)  # T = 0 → 1
    p, log_p = judge.subgaussian_score_pvalue([1] * 30)
    assert math.isclose(log_p, -15, rel_tol=1e-8) and log_p > -15  # slack 只會令 p 變大
    assert p == math.exp(log_p) and p > math.exp(-15)
    p, log_p = judge.subgaussian_score_pvalue([1] * 4000)  # exp 下溢：p=0 仍然 ≤ 任何 α，log p 照記
    assert p == 0.0 and math.isfinite(log_p) and log_p < -1999
    for bad in ([], [float('nan')], [float('inf'), 1]):
        with pytest.raises(ValueError):
            judge.subgaussian_score_pvalue(bad)
    # 尺度不變：成組乘正數唔改 p
    assert judge.subgaussian_score_pvalue([.3, .1, .5])[0] == pytest.approx(judge.subgaussian_score_pvalue([3, 1, 5])[0], rel=1e-12)


def test_bound_never_below_exact_sign_flip_p():
    """窮舉 2^D 個翻號：尾界 p ≥ 精確 sign-flip p（MC 估緊嘅就係呢個數）。"""
    rng = np.random.default_rng(20261226)
    checked = 0
    for trial in range(400):
        d = int(rng.integers(1, 15))
        kind = trial % 4
        if kind == 0:
            a = rng.integers(0, 4, size=d).astype(float)  # 整數、零、大量同分
        elif kind == 1:
            a = rng.lognormal(0, 1.5, size=d)  # 重尾
        elif kind == 2:
            a = np.r_[50.0, np.ones(d - 1)]  # 一日主導
        else:
            a = rng.uniform(0, 1, size=d)
        signs = rng.choice([-1, 1], size=d, p=[.3, .7])
        observed = signs * a
        sums = all_sign_sums(a)
        exact = float(np.mean(sums >= observed.sum() - 1e-9))  # 容差只會令精確 p 變大，測試更嚴
        bound, _ = judge.subgaussian_score_pvalue(observed)
        assert bound >= exact, (a, signs, bound, exact)
        checked += bound < 1
    assert checked > 100  # 唔係淨係測 p=1 嘅情況


@pytest.mark.parametrize('magnitudes', [
    [1.0] * 12,
    [10.0] + [1.0] * 11,
    [.7 ** k for k in range(12)],
    [0.0, 0.0, 2.0, 1.0, 1.0, 3.0, .5, .5, 4.0, 1.0],
    list(np.random.default_rng(7).lognormal(0, 1, size=12)),
])
def test_bound_exactly_super_uniform_under_sign_flip_null(magnitudes):
    """用真函數逐個組合計：對每個 u，P_H0(p ≤ u) ≤ u（冇抽樣誤差）。"""
    a = np.asarray(magnitudes, dtype=float)
    ps = np.array([judge.subgaussian_score_pvalue(row * a)[0] for row in all_sign_vectors(len(a))])
    ordered = np.sort(ps)
    cdf = np.searchsorted(ordered, ordered, side='right') / len(ordered)
    assert np.all(cdf <= ordered + 1e-12)


@pytest.mark.parametrize('kind', ['equal', 'dominant', 'lognormal'])
def test_bound_super_uniform_exhaustive_d20(kind):
    """D=20（1,048,576 個組合）窮舉，覆蓋到 u ≈ 4.5e-5；向量化公式先同真函數逐點對數。"""
    rng = np.random.default_rng(11)
    d = 20
    a = {'equal': np.ones(d), 'dominant': np.r_[8.0, np.ones(d - 1)], 'lognormal': rng.lognormal(0, 1, d)}[kind]
    sums = all_sign_sums(a)
    squares = float(np.sum(a * a))
    log_p = np.where(sums > 0, -(sums * sums / squares) / 2 * (1 - judge.SCORE_V2_BOUND_SLACK), 0.0)
    ps = np.minimum(1.0, np.exp(log_p))
    # 抽 500 個組合同真函數對數（all_sign_sums 第 d 個重量喺第 d 個 bit，0 = 正號）
    for index in rng.integers(0, len(sums), size=500):
        signs = np.where((index >> np.arange(d)) & 1, -1.0, 1.0)
        assert judge.subgaussian_score_pvalue(signs * a)[0] == pytest.approx(ps[index], rel=1e-12, abs=1e-300)
    ordered = np.sort(ps)
    cdf = np.searchsorted(ordered, ordered, side='right') / len(ordered)
    assert np.all(cdf <= ordered * (1 + 1e-12))
    if kind == 'equal':
        assert ordered[0] < 1e-4  # 真係測到細 u（exp(−10)）


def test_symmetric_heavy_tailed_null_rejection_rate():
    """sign-flip null（對稱、重尾、每日大細唔同）：拒絕率唔超過 α。"""
    rng = np.random.default_rng(3)
    n, d = 4000, 40
    scale = rng.lognormal(0, 1, size=(n, d))
    scores = scale * rng.standard_t(2, size=(n, d))
    ps = np.array([judge.subgaussian_score_pvalue(row)[0] for row in scores])
    for alpha in (.2, .05, .01, .001):
        assert np.sum(ps <= alpha) <= binomial_upper(alpha, n), alpha


@pytest.mark.parametrize('direction', ['model_under', 'model_over'])
@pytest.mark.parametrize('mass_range', [(.3, .7), (.15, .35)])
def test_model_null_skewed_scores_rejection_rate(direction, mass_range):
    """真實 null：每場子組頭馬 ~ Bernoulli(mass)，score 偏斜、唔對稱（sign-flip 條件只係近似成立）。
    呢個係敏感度檢查：偏斜程度喺呢個範圍內，尾界嘅保守幅度足夠蓋過。"""
    rng = np.random.default_rng([len(direction), int(mass_range[0] * 100)])
    n, d, races = 4000, 40, 4
    mass = rng.uniform(*mass_range, size=(n, d, races))
    win = rng.uniform(size=mass.shape) < mass
    sign = 1 if direction == 'model_under' else -1
    daily = sign * (win - mass).sum(axis=2)
    ps = np.array([judge.subgaussian_score_pvalue(row)[0] for row in daily])
    for alpha in (.05, .01):
        assert np.sum(ps <= alpha) <= binomial_upper(alpha, n), alpha


# ---------------------------------------------------------------- 功效閘

def test_bound_power_never_looser_than_v1():
    from statistics import NormalDist
    for alpha in (.05, 4.4643e-6, 3.8e-8, 2.6e-10, 1e-20):
        assert math.sqrt(2 * math.log(1 / alpha)) > -NormalDist().inv_cdf(alpha)  # 尾界臨界值一定大過 z
        for info in (0, 10, 500, 2000, 5000, 20000):
            v1 = NormalDist().cdf(.10 * math.sqrt(info) + NormalDist().inv_cdf(alpha))
            assert judge.bound_power(info, alpha) <= v1 + 1e-12
    # 50% 功效所需資訊量 = (10·√(2 ln 1/α))²，隨 ln(1/α) 慢慢升，冇硬牆
    for alpha in (4.4643e-6, 2.6e-10):
        need = (10 * math.sqrt(2 * math.log(1 / alpha))) ** 2
        assert judge.bound_power(need, alpha) == pytest.approx(.5, abs=1e-9)
    assert lord.MIN_POWER == .5


def test_preflight_v2_power_follows_path(identity_fit):
    data = strong_races(40)
    _, v1 = judge.score_preflight(data, dict(P, rule=judge.SCORE_RULE_V2), .00425)
    _, mc = judge.score_preflight_v2(data, dict(P, rule=judge.SCORE_RULE_V2), .00425)
    assert mc['p_method'] == judge.MC_PATH and mc['power'] == v1['power'] and mc['bootstrap_iterations'] == 9999
    _, bound = judge.score_preflight_v2(data, dict(P, rule=judge.SCORE_RULE_V2), 4.4643e-6)
    assert bound['p_method'] == judge.BOUND_PATH and bound['bootstrap_iterations'] is None
    assert bound['power'] == judge.bound_power(bound['information'], 4.4643e-6)


def test_underpowered_and_min_sample_skip_without_p(tmp_path, identity_fit):
    state = ledger_without_rejections(30)
    result, after = judge.judge_score_v2(strong_races(20), P, allowed_dates=set(), state=state,
                                         preregistration=registration(tmp_path))
    assert result['lord'] == {'status': 'underpowered', 'reason': 'power'} and result['p'] is None and after == state
    assert result['p_method'] == judge.BOUND_PATH
    result, after = judge.judge_score_v2(strong_races(19), P, allowed_dates=set(), state=state,
                                         preregistration=registration(tmp_path))
    assert result['lord']['reason'] == 'min_sample' and result['p'] is None and after == state


# ---------------------------------------------------------------- 路徑同長期帳

def test_path_switches_exactly_where_v1_hit_the_wall():
    state = lord.initial_state()
    for i in range(25):
        state, _ = lord.advance(state, p_value=1.0, power_at_dev=.9, proposal=dict(P, field=f'prior_{i}'))
        if i == 23:
            assert lord.next_alpha(state) == pytest.approx(lord.next_alpha(ledger_without_rejections(24)), rel=1e-12)
    assert lord.next_alpha(state) == pytest.approx(lord.next_alpha(ledger_without_rejections(25)), rel=1e-12)
    alpha25 = lord.next_alpha(ledger_without_rejections(24))
    alpha26 = lord.next_alpha(ledger_without_rejections(25))
    assert alpha25 == pytest.approx(5.9524e-6, rel=1e-4) and alpha26 == pytest.approx(4.4643e-6, rel=1e-4)
    path, iterations = judge.score_v2_path(alpha25)
    assert path == judge.MC_PATH and iterations == math.ceil(10 / alpha25) and 1679999 <= iterations <= 2000000
    assert judge.score_v2_path(alpha26) == (judge.BOUND_PATH, None)
    assert judge.score_iterations(alpha26) is None  # v1 就係喺呢度變 compute_budget
    with pytest.raises(ValueError):
        judge.score_v2_path(0.0)


def test_mc_path_is_v1_unchanged(tmp_path, forced_power):
    """α 夠大時 v2 同 v1 用同一個 MC、同一個 seed，p 完全一樣。"""
    data = strong_races(20)
    data[3]['rows'][9]['pos'], data[3]['rows'][0]['pos'] = 2, 1  # 加少少雜音，p 唔係極端值
    data[7]['rows'][9]['pos'], data[7]['rows'][1]['pos'] = 2, 1
    old, _ = judge.judge_score(data, P, allowed_dates=set(), state=lord.initial_state(),
                               preregistration=registration(tmp_path, rule=judge.SCORE_RULE, name='v1.jsonl'))
    new, _ = judge.judge_score_v2(data, P, allowed_dates=set(), state=lord.initial_state(),
                                  preregistration=registration(tmp_path))
    assert new['p_method'] == judge.MC_PATH and new['p'] == old['p'] and new['lord'] == old['lord']
    assert new['bootstrap_iterations'] == old['bootstrap_iterations'] == 9999


@pytest.mark.parametrize('prior', [25, 40, 100, 999])
def test_long_run_without_support_never_hits_compute_wall(tmp_path, forced_power, prior):
    """連續 25／40／100／999 次冇支持：v1 卡 compute_budget；v2 照判，帳啱啱推進一步。"""
    state = ledger_without_rejections(prior)
    alpha = lord.next_alpha(state)
    data = strong_races(60)  # 每日 score +0.5 → T = √60，log p ≈ −30
    v1, unchanged = judge.judge_score(data, P, allowed_dates=set(), state=state,
                                      preregistration=registration(tmp_path, rule=judge.SCORE_RULE, name='v1.jsonl'))
    assert v1['lord']['status'] == 'compute_budget' and unchanged == state
    result, after = judge.judge_score_v2(data, P, allowed_dates=set(), state=state,
                                         preregistration=registration(tmp_path))
    assert result['p_method'] == judge.BOUND_PATH and result['p'] < alpha
    assert result['lord'] == {'status': 'dev_supported', 'alpha': alpha}
    assert after['tested'] == prior + 1 and after['rejection_times'] == [prior + 1]
    assert after['wealth'] == pytest.approx(state['wealth'] - alpha + lord.ALPHA - lord.INITIAL_WEALTH, rel=1e-12)
    lord._validate(after)
    # 冇效應嘅方向：p=1 → dev_rejected，照扣 α、照推進時間，唔會卡
    over = dict(P, direction='model_over')
    result, after = judge.judge_score_v2(data, over, allowed_dates=set(), state=state,
                                         preregistration=registration(tmp_path, over, name='over.jsonl'))
    assert result['p'] == 1.0 and result['lord']['status'] == 'dev_rejected'
    assert after['tested'] == prior + 1 and after['wealth'] == pytest.approx(state['wealth'] - alpha, rel=1e-12)


# ---------------------------------------------------------------- 整條判官喺 null 下

@pytest.mark.parametrize('max_iterations,path', [(1, judge.BOUND_PATH), (judge.SCORE_V2_MAX_ITERATIONS, judge.MC_PATH)])
def test_judge_v2_null_rejection_rate_both_paths(tmp_path, forced_power, monkeypatch, max_iterations, path):
    """頭馬按模型機率抽（真 null），經 judge_score_v2 全程：兩條 p 路喺 α=0.05 都唔反保守。
    max_iterations=1 強制尾界路（判決前固定，唔睇資料）。"""
    alpha = .05
    monkeypatch.setattr(lord, 'next_alpha', lambda state: alpha)
    rng = np.random.default_rng(20261226)
    reg = registration(tmp_path)
    original_preflight = judge.score_preflight_v2
    if path == judge.BOUND_PATH:
        monkeypatch.setattr(judge, 'score_preflight_v2', lambda fitted, proposal, alpha, limit: original_preflight(fitted, proposal, alpha, 1))
    reps, supported = 200, 0
    for rep in range(reps):
        result, _ = judge.judge_score_v2(null_races(rng), P, allowed_dates=set(), state=lord.initial_state(),
                                         preregistration=reg)
        assert result['p_method'] == path and result['lord']['status'] in ('dev_supported', 'dev_rejected')
        supported += result['lord']['status'] == 'dev_supported'
    assert supported <= binomial_upper(alpha, reps)


def test_v2_full_preflight_tiny_alpha():
    _, result = judge.score_preflight_v2([], P, 1e-20)
    assert result['p_method'] == judge.BOUND_PATH
    assert result['power'] == 0 and not result['min_sample']


def test_judge_rejects_cross_version_prior_fingerprint(tmp_path):
    state = lord.initial_state()
    state, _ = lord.advance(state, proposal=dict(P, rule=judge.SCORE_RULE), power_at_dev=1, p_value=1)
    with pytest.raises(ValueError, match='duplicate'):
        judge.judge_score_v2([], P, allowed_dates=set(), state=state, preregistration=registration(tmp_path))


def test_v2_rejects_changed_sealed_settings(tmp_path):
    reg = registration(tmp_path)
    for settings in ({'seed': 0}, {'max_iterations': 1}):
        with pytest.raises(ValueError, match='settings'):
            judge.judge_score_v2([], P, allowed_dates=[], state=lord.initial_state(),
                                 preregistration=reg, **settings)


def test_bound_preflight_rejects_impossible_day_count(monkeypatch):
    candidates = [({'date': str(i)}, [True], .5) for i in range(20) for _ in range(500)]
    monkeypatch.setattr(judge, 'score_design', lambda fitted, proposal: (candidates, {}))
    _, result = judge.score_preflight_v2([], P, 4.4643e-6)
    assert result['power'] == 0


def test_v2_rejects_seed_that_disagrees_with_registration(tmp_path):
    reg = registration(tmp_path)
    path, _ = reg
    row = json.loads(path.read_text())
    row['seed'] = 7
    path.write_text(json.dumps(row))
    with pytest.raises(ValueError, match='seed'):
        judge.judge_score_v2([], P, allowed_dates=set(), state=lord.initial_state(), preregistration=reg)


def test_factory_preserves_old_fixed_reregistration(tmp_path):
    import hypothesis_factory as factory
    from learning_chain import canonical
    now = datetime.now(timezone.utc)
    data = {'text': 'source'}
    source = {'kind': 'knowledge', 'domain': 'au', 'as_of': now.isoformat(),
              'data': data, 'sha256': hashlib.sha256(canonical(data).encode()).hexdigest()}
    proposal = {'title': 'rest', 'cohort': ['tag:rest'], 'direction': 'model_under',
                'baseline': 'frozen', 'metric': 'score', 'power': 'TBD', 'fold': 'chronological',
                'seed': 7, 'stopping': 'fixed N', 'family': 'rest', 'domain': 'au', 'field': 'days_since_last_run',
                'condition': {'stage': 'first_up'}, 'comparator': {'op': 'gt', 'value': 20},
                'mechanism': 'fatigue', 'pit_safe': True}
    old, created = factory.preregister(tmp_path, 'au', proposal, [source], as_of=now)
    assert created
    ledger = tmp_path / 'learning' / 'hypothesis_queue.jsonl'
    old['state'] = 'dev_rejected'
    ledger.write_text(json.dumps(old) + '\n')
    new, created = factory.preregister(tmp_path, 'au', dict(proposal, cohort=['tag:new']), [source], as_of=now)
    assert created and new['id'] != old['id']


def test_v2_rejects_boolean_numeric_equivalent_prior(tmp_path):
    old = dict(P, condition={'_is_jockey_changed': True}, rule=judge.SCORE_RULE)
    new = dict(old, condition={'_is_jockey_changed': 1}, rule=judge.SCORE_RULE_V2)
    state, _ = lord.advance(lord.initial_state(), p_value=1, power_at_dev=1, proposal=old)
    with pytest.raises(ValueError, match='duplicate'):
        judge.judge_score_v2([], new, allowed_dates=set(), state=state,
                             preregistration=registration(tmp_path, new))


def test_score_duplicate_many_ambiguous_conditions_falls_back_to_exact():
    """13 個以上 0／1 條件唔 raise，照舊 v1：只檢原樣指紋，唔檢等值。"""
    cond = {f'c{i}': 1 for i in range(13)}
    proposal = dict(P, condition=cond, rule=judge.SCORE_RULE)
    state, _ = lord.advance(lord.initial_state(), p_value=1, power_at_dev=1, proposal=proposal)
    assert judge._score_duplicate(proposal, state)
    other = dict(proposal, condition=dict(cond, c0=True))
    assert not judge._score_duplicate(other, state)
    assert not judge._score_duplicate(proposal, lord.initial_state())


def test_factory_score_equiv_normalises_bool_numeric():
    import hypothesis_factory as factory
    a = factory._score_equiv(dict(P, condition={'x': True, 'y': 0.0, 'z': 'a'}, rule=judge.SCORE_RULE))
    b = factory._score_equiv(dict(P, condition={'x': 1, 'y': False, 'z': 'a'}, rule=judge.SCORE_RULE))
    assert lord.fingerprint(a) == lord.fingerprint(b)
    assert factory._score_equiv({'condition': {'x': 2}})['condition'] == {'x': 2}


def test_v2_accepts_matching_nondefault_sealed_seed(tmp_path, identity_fit):
    reg = registration(tmp_path)
    path, _ = reg
    row = json.loads(path.read_text())
    row['seed'] = 7
    path.write_text(json.dumps(row))
    result, state = judge.judge_score_v2([], P, allowed_dates=set(), state=lord.initial_state(), seed=7, preregistration=reg)
    assert result['lord']['reason'] == 'min_sample'
    assert state['tested'] == 0


def test_v1_same_version_bool_numeric_keeps_original_fingerprint_semantics():
    old = dict(P, condition={'flag': True}, rule=judge.SCORE_RULE)
    state, _ = lord.advance(lord.initial_state(), p_value=1, power_at_dev=1, proposal=old)
    assert judge._score_duplicate(old, state)
    assert not judge._score_duplicate(dict(old, condition={'flag': 1}), state)
    assert judge._score_duplicate(dict(old, condition={'flag': 1}, rule=judge.SCORE_RULE_V2), state)
