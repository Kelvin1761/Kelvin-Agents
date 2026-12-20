import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import confidence_days as days


def test_equal_probabilities_survive_and_markets_are_distinct():
    pair = (.4, 2/3)
    full = [pair]*3
    assert days.keep(full) == {'WIN':True, 'PLA':True}
    assert days.keep(full[:2]+[(.400001,.66)]) == {'WIN':False, 'PLA':True}
    assert days.keep(full[:2]+[(.3,.666667)]) == {'WIN':True, 'PLA':False}


@pytest.mark.parametrize('bad', [[], [(0.2,0.6)]*2, [(.3,)]*3, [(True,.1)]*3,
                                  [(.3, float('nan'))]*3, [(.2,1.1)]*3])
def test_no_replacement_when_data_are_incomplete(bad):
    with pytest.raises(ValueError):
        days.keep(bad)


def test_prior_month_is_strict_and_current_results_never_read(monkeypatch):
    class EarlierOnly(dict):
        def __getitem__(self, key):
            assert key[0] < '2022-02-01'
            return super().__getitem__(key)
    pack = EarlierOnly({('2022-01-31',1):({1:5},{'venue':'X','positions':{1:1}}),
                        ('2022-02-01',1):None, ('2023-03-07',1):None})
    def fit(train, cutoff, platform):
        assert [r['date'] for r in train] == ['2022-01-31']
        return {'status':'ok','fit_until':'2022-01-31','n_days':30,'beta_win':1,'a':0.,'alpha':1.,'gamma':1.}
    monkeypatch.setattr(days.model,'params_before',fit)
    monkeypatch.setattr(days.model,'top2_params_before',fit)
    days.fit_prior(pack,'2022-02-01')
    monkeypatch.setattr(days.model,'params_before',lambda *a:dict(fit(*a), fit_until='2022-02-01'))
    with pytest.raises(ValueError):
        days.fit_prior(pack,'2022-02-01')


def test_nominal_budget_and_skipped_days_are_not_counted_as_bets():
    row = [1,0.,2.,1,0.,.5,1,2.,1.5,1,2.,1.75,1,1.,1.75,1,1.,1.125]
    picks = {'WIN':False, 'PLA':True}
    x = days.summarize(['2021-06-01','2022-01-01','2022-01-02'],[None,picks,picks],[row,[0]*18,row])
    assert x['counts']=={'paired':1,'warmup':1,'no_settlement':1}
    assert x['matrix']==[[0]*18,[0]*18,[1,1,2,1,1,.5,1,1,0,1,1.5,1.5,1,1.75,1.75,1,2,2]]
    assert x['segments']['WIN']['active']['mean_net_per_day']['singles'] is None
    assert not x['eligible_for_promotion']


@pytest.mark.parametrize('change', [(0,True),(1,1),(4,None),(7,-1),(8,float('nan')),(16,2)])
def test_unpaired_or_malformed_settlement_is_rejected(change):
    row=[0]*18
    row[change[0]]=change[1]
    with pytest.raises(ValueError):
        days.payout(row)


def test_no_duplicate_races(monkeypatch):
    cards=[{'date':'2021-09-01','race':n} for n in (1,2,3)]
    key='2021-09-01'
    with pytest.raises(ValueError, match='different races'):
        list(days.screen([key],{},cards,{key:[(0,1,1)]*3}))


def test_failed_month_is_missing_and_a_later_month_resumes(monkeypatch):
    calendar = ['2021-09-05','2021-09-15','2021-10-01','2021-10-03']
    cards = [dict(date=d, race=n) for d in calendar for n in [1,2,3]]
    chosen = {d: [(0,n,1) for n in [1,2,3]] for d in calendar}
    fits = []
    def fit(_, month):
        fits.append(month)
        if month == '2021-09-01':
            raise days.NoCalibration()
        return 'available'
    def predict(card,*a):
        if card['date']=='2021-10-01':
            raise days.NoCalibration()
        return (.2,.5)
    monkeypatch.setattr(days,'fit_prior',fit)
    monkeypatch.setattr(days,'predict',predict)
    decisions = list(days.screen(calendar,{},cards,chosen))
    assert decisions == ['no_fit','no_fit','no_probability',{'WIN':True,'PLA':True}]
    assert fits==['2021-09-01','2021-10-01']
    observed = days.summarize(calendar, decisions, [[1]*18]*4)
    assert observed['counts']==dict(no_fit=2,no_probability=1,paired=1)
    assert observed['matrix']==[[0]*18]*3+[[1]*18]
    assert observed['played']==observed['matrix']


def test_different_place_basis_omits_whole_day_without_replacing_the_leg():
    day = '2022-01-01'
    receipt = {(day,1,'X'):dict(starters=6, declared=7, withdrawn=[7])}
    cards = [dict(date=day, race=1, venue='X', horses=[{'n':i} for i in range(1,7)])]
    selected = {day:[(-2,1,5),(-1,3,1),(-1,5,3)]}
    omitted = days.different_place_basis(cards, selected, receipt)
    assert omitted=={day}
    assert not days.different_place_basis(cards, {day:selected[day][1:]}, receipt)
    row = [1,0.,2.,1,0.,.5,1,2.,1.5,1,2.,1.75,1,1.,1.75,1,1.,1.125]
    decisions = [{'WIN':False, 'PLA':True}]
    a = days.summarize([day], decisions, [row])
    assert a['played']==[[0]*9+[1,1.5,1,1,1.75,1,1,2,1]]
    b = days.summarize([day], decisions, [row], omit=omitted)
    assert b['counts']=={'different_place_basis':1} and b['matrix']==b['played']==[[0]*18]
    receipt[day,1,'X']['withdrawn'] = [1]
    with pytest.raises(ValueError):
        days.different_place_basis(cards, selected, receipt)


def test_singular_month_does_not_drop_later_cards(monkeypatch):
    pack = {(f'2021-08-{i:02}', 1):
            ({j:1. for j in range(1,6)}, dict(venue='ST',positions={j:j for j in range(1,6)}))
            for i in range(1,21)}
    original = days.model.params_before
    def fit(records, cutoff, market):
        if cutoff == '2021-09-01':
            return original(records, cutoff, market)
        return dict(status='ok', fit_until='2021-08-20', n_days=20,
                    a=0., alpha=1., gamma=1., beta_win=1.)
    calendar = ['2021-09-05','2021-09-15','2021-10-01']
    cards = [dict(date=d, race=n) for d in calendar for n in [1,2,3]]
    chosen = {d: [(0,n,1) for n in [1,2,3]] for d in calendar}
    monkeypatch.setattr(days.model, 'params_before', fit)
    monkeypatch.setattr(days.model, 'top2_params_before', fit)
    monkeypatch.setattr(days, 'predict', lambda *a:(.2,.5))
    with pytest.raises(days.NoCalibration) as err:
        days.fit_prior(pack,'2021-09-01')
    assert isinstance(err.value.__cause__, days.LinAlgError)
    assert list(days.screen(calendar, pack, cards, chosen)) == [
        'no_fit','no_fit', {'WIN':True,'PLA':True}]


@pytest.mark.parametrize('which', ['params_before','top2_params_before'])
@pytest.mark.parametrize('key', ['alpha','a','gamma'])
def test_nonfinite_place_fit_is_missing(monkeypatch, which, key):
    def fit(*args):
        return dict(status='ok', fit_until='2021-08-20', n_days=20,
                    a=0., alpha=1., gamma=1., beta_win=1.)
    for func in ['params_before','top2_params_before']:
        monkeypatch.setattr(days.model,func,fit)
    monkeypatch.setattr(days.model, which, lambda *a:dict(fit(*a), **{key: float('nan')}))
    with pytest.raises(days.NoCalibration,match='place'):
        days.fit_prior({}, '2021-09-01')


def test_ill_formed_card_is_not_a_monthly_fit_failure():
    with pytest.raises(KeyError):
        days.fit_prior({('2021-08-01',1):({1:82.},dict(venue='ST',positions={}))},'2021-09-01')
