"""Synthetic fixtures only, including the orchestrator gate."""
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest
from scipy.special import expit, logit

import sources as s
import study


def book():
    return dict(Winner="Rune H.", Loser="Rublev A.", Tournament="Monte Carlo Masters", Location="Monaco",
                Date=date(2023, 4, 16), Surface="Clay", Comment="Completed", Round="The Final",
                PSW=2.3, PSL=1.8, AvgW=2.1, AvgL=1.7, MaxW=2.5, MaxL=1.9, B365W=2.2, B365L=1.8,
                W1=6, L1=3, W2=6, L2=2)


def fixture():
    return s.Identity("ATP", date(2023, 4, 10), "clay",
                      (s.name_key("Holger Rune"), s.name_key("Andrey Rublev")), ("Monte Carlo",),"F")


def test_swapping_sheet_columns_preserves_pair_and_all_probabilities():
    row = book()
    first = s.book_row(row, "ATP", score=True)
    other = {**row, "Winner": row["Loser"], "Loser": row["Winner"]}
    for prefix in s.BOOKS:
        other[prefix+"W"], other[prefix+"L"] = row[prefix+"L"], row[prefix+"W"]
    flipped = s.book_row(other, "ATP", score=True)
    expected = s.link({17: fixture()}, [first.identity])
    assert expected == s.link({17: fixture()}, [flipped.identity]) == {17: 0}
    assert first.identity == flipped.identity and first.prices == flipped.prices
    assert s.aligned_prices(first, fixture()) == s.aligned_prices(flipped, fixture())
    assert first.winner != flipped.winner
    assert s.check_settlement(first, fixture(), 1) == 1
    with pytest.raises(ValueError, match="settlement"):
        s.check_settlement(flipped, fixture(), 1)


def test_bidirectional_unique_and_inclusive_dates():
    m = fixture()
    b = s.book_row(book(), "ATP", score=False).identity
    for offset, ok in [(-2, False), (-1, True), (16, True), (17, False)]:
        assert bool(s.link({17: m}, [replace(b, day=m.day+timedelta(days=offset))])) is ok
    assert s.link({17: m, 18: m}, [b]) == {}
    assert s.link({17: m}, [b, b]) == {}
    for other in [replace(b, events=("Other Cup",)), replace(b, tour="WTA"), replace(b, surface="hard"),
                  replace(b, names=(b.names[0], b.names[0])), replace(b, events=("",))]:
        assert s.link({17: m}, [other]) == {}


def test_missing_prices_status_and_coverage_projection():
    raw = dict(book(), PSW=float("nan"), B365L=1, MaxW=float("inf"))
    b = s.book_row(raw, "ATP", score=True)
    p = s.aligned_prices(b, fixture())
    assert s.primary(p) == ("Avg", p["Avg"])
    assert p["B365"] is None and p["Max"] is None
    blind = s.book_row(raw, "ATP", score=False)
    assert blind.winner is None and blind.scoreline is None and blind.prices is None
    assert blind.available == b.available and blind.identity == b.identity
    for tag in ("Retired", "Walkover", None):
        assert not s.book_row(dict(raw, Comment=tag), "ATP", score=False).completed
    assert s.primary({k:None for k in s.BOOKS}) == (None, None)


def test_study_metrics_and_repeatability():
    assert [study.band(x) for x in (0,.02499,.025,.05,.09999,.1)] == [0,0,1,2,2,3]
    assert study.verdict([-0.2,-0.01]) == "過關"
    assert study.verdict([0.01,0.1]) == "明顯變差"
    assert study.verdict([-0.01,0]) == "分唔到"
    days=["2023-01-01"]*3+["2023-01-02"]
    r=study.interval(days,[1,1,1,-1])
    assert r == study.interval(days,[1,1,1,-1])
    assert r["mean"] == .5 and r["ci95"] == [-1,1]


def test_forward_only_and_incremental_signal():
    rng=np.random.default_rng(15)
    zs=rng.normal(size=(2400,2))
    y=rng.binomial(1,expit(zs @ [1.3,.4]))
    days=np.repeat(["2021-05-12","2022-05-12","2023-01-31","2023-02-01"],600)
    fold, mix, cal=study.forward(days,zs,y,4)
    assert not fold[:600].any() and fold[600:].all()
    assert np.mean(study.loss(mix[fold],y[fold])-study.loss(cal[fold],y[fold])) < -.04
    y[600:1200]=1-y[600:1200]
    assert np.allclose(mix[600:1200],study.forward(days,zs,y,4)[1][600:1200])
    assert not study.forward(days[-1200:],zs[-1200:],y[-1200:],4)[0].any()
    mask, _, _=study.forward(days[-1200:],zs[-1200:],y[-1200:],7)
    assert mask.sum() == 600


def test_window_guard_and_book_selection(tmp_path):
    assert s.in_window(date(2023,12,31),"dev") and not s.in_window(date(2024,1,1),"dev")
    assert not s.in_window(date(2023,12,31),"holdout") and s.in_window(date(2025,12,31),"holdout")
    with pytest.raises(SystemExit):
        study.authorize("holdout",False)
    with pytest.raises(FileExistsError):
        study.claim(tmp_path/"receipt")
        study.claim(tmp_path/"receipt")
    for dirname, name in [("f03-f09/price-official-prefix","WTA-2021.xlsx"),
                          ("f03-f09/price-mirror-wta","WTA-2021.xlsx"),
                          ("books-2020-2025","tennisdata_wta_2021.xlsx")]:
        path=tmp_path/dirname/name
        path.parent.mkdir(parents=True)
        path.touch()
        assert s.book_path(tmp_path,"WTA",2021) == path



def test_identity_repair_quarantines_changed_side_without_loading_outcomes():
    import sqlite3
    c=sqlite3.connect(":memory:")
    c.row_factory=sqlite3.Row
    c.executescript("""
      CREATE TABLE player_match_history(id,match_date,player_id,opponent_id,tour,surface,
        provider_match_id,raw_response_id,tournament_external_id,source_provider,round);
      CREATE TABLE players(id,name);
      CREATE TABLE tournaments(source_provider,external_id,name);
      INSERT INTO players VALUES(1,'Holger Rune'),(2,'Andrey Rublev'),(3,'Other Man');
      INSERT INTO tournaments VALUES('src','e1','Monte Carlo');
      INSERT INTO player_match_history VALUES
        (10,'2023-04-10',1,2,'ATP','clay','r1',1,'e1','src','F'),
        (11,'2023-04-10',1,3,'ATP','clay','r2',1,'e1','src','F');""")
    data={i:dict(day=date(2023,4,10),tour="ATP",surface="clay",sides=s.gate.match_sides(i,1,2))
          for i in (10,11)}
    assert set(s.identities(c,data,False)) == {10}
    c.close()


def test_qualifier_rematch_in_main_draw_is_independent_of_settlement():
    book_main = replace(s.book_row(book(),"ATP",score=False).identity,stage="R1",draw=32)
    qualifier = replace(fixture(),stage="Q2")
    main = replace(fixture(),stage="R32")
    assert s.link({8:qualifier},[book_main]) == {}
    assert s.link({8:qualifier,9:main},[book_main]) == {9:0}
    assert s.link({8:replace(main,stage="R16")},[book_main]) == {}
    assert s.link({9:main},[replace(book_main,draw=0)]) == {}


def test_fixed_coefficients_flat_stakes_and_missing_book():
    # Both sides in model order, including an underdog backed below 50%.
    rows=[]
    for day, pa, quotes, y, b365 in [
        ("2023-01-01", .45, (3.,1.5), 1, (2.8,1.4)),
        ("2023-01-02", .55, (1.5,3.), 1, None),
        ("2023-01-03", .50, (2.,2.), 0, (2.,2.))]:
        rows.append(dict(day=day,a=logit(pa),p=0.,y=y,tour="ATP",tier="ATP_250",surface="clay",
                         quotes=dict(PS=quotes,Avg=None,Max=quotes,B365=b365)))
    result=study.summary(rows,"primary",None,frozen=[0,1])
    assert result["verdict"] == "分唔到" and result["frozen_vs_market"]["mean"] == 0
    hi=result["bands"][3]
    assert hi["A"]["mean"] == pytest.approx(.45) and hi["hit"]["mean"] == .5
    assert hi["Max"]["n"] == 2 and hi["Max"]["mean"] == .5
    assert hi["B365"]["n"] == 1 and hi["B365"]["mean"] == pytest.approx(1.8)
    assert result["ties"] == 1 and result["n"] == 3


def test_blind_mode_never_uses_results_or_logits(monkeypatch):
    class Projected(dict):
        def __getitem__(self,key):
            if key in ("y","z_walk_forward","z_rating_model"):
                raise AssertionError(key)
            return super().__getitem__(key)
    row=Projected(date="2024-01-01",match_id="7",subject_id="1",other_id="2",tour="ATP",
                  surface="clay",tier="UNKNOWN",has_v2="1")
    ref=s.json.loads((s.PATCHES/"tennis_event_reuse_20261230/incumbent.json").read_text())
    monkeypatch.setattr(s.gate,"verified_inputs",lambda _: (["fake"],ref["table_sha256"]))
    monkeypatch.setattr(s,"sha",lambda p:ref["prediction_sha256"] if p.name.startswith("walk") else ref["pre_repair_table_sha256"])
    monkeypatch.setattr(s.gate,"csv_rows",lambda _: iter([row]))
    m=s.sealed("holdout",False)[7]
    assert set(m)=={"day","tour","tier","surface","v2","sides"}
    with pytest.raises(PermissionError):
        s.collect("holdout",score=True)
    class NoScores(dict):
        def get(self,key,*args):
            if key in ("W1","L1","W2","L2"):
                raise AssertionError(key)
            return super().get(key,*args)
    assert s.book_row(NoScores(book()),"ATP",score=False).scoreline is None


def test_round_inference_requires_contiguous_draw_and_quarterfinal():
    def season(rounds):
        return [s.book_row(dict(book(),Round=r),"ATP",score=False) for r in rounds]
    good=season(["1st Round","2nd Round","Quarterfinals"])
    s.resolve_draws(good)
    assert all(b.identity.draw==32 for b in good)
    for rounds in [["1st Round"], ["2nd Round","Quarterfinals"]]:
        unknown=season(rounds)
        s.resolve_draws(unknown)
        assert all(b.identity.draw==0 for b in unknown)


def test_cluster_power_and_holm():
    day=np.repeat(["a","b","c"],2)
    effects=np.array([-.1,-.1,.02,.02,-.08,-.08])
    assert study.cluster_se(day,effects) == pytest.approx(np.std([-.1,.02,-.08],ddof=1)/np.sqrt(3))
    small=study.power(day,effects,6)
    large=study.power(day,effects,24)
    assert large["minimum_gain_80pct"] == pytest.approx(small["minimum_gain_80pct"]/2)
    assert large["pass_probability"] > small["pass_probability"]
    rows=[dict(tour="ATP",surface="clay",tier="250")]*6
    subs=study.strata(day,rows,np.array([.4]*6),effects,np.array([1]*6))
    assert len(subs)==4
    assert all(v["p_holm"] == pytest.approx(min(1,4*v["p"])) for v in subs.values())
