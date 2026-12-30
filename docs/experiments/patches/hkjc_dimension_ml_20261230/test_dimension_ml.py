import json
from pathlib import Path
import sys

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hkdim_panel as panel
import dimension_audit as audit


def test_claim_and_identity():
    card = "班次: 4\n馬號: 1\n馬名: Test\nHKJC馬匹ID: HK_2020_A001\n負磅: 130\n騎師: Rider (-5)\n"
    entry = audit.card_rows([json.dumps(["2021-09-01_ShaTin", 2, card])])
    rows = pd.DataFrame([dict(date="2021-09-01", meeting="2021-09-01_ShaTin", number=2, n=1,
                              id="HK_2020_A001", x_wt=125)])
    assert audit.with_riders(rows, entry).iloc[0].claim == 5
    assert audit.with_riders(rows, entry).iloc[0].jockey == "Rider"
    for bad in [rows.assign(id="bogus"), rows.assign(x_wt=120), rows.assign(number=3)]:
        with pytest.raises(ValueError):
            audit.with_riders(bad, entry)
    with pytest.raises(ValueError):
        audit.card_rows([json.dumps(["2024-09-01_ShaTin", 2, card])])


def test_starters_and_clean_positions():
    assert panel.result_position("1 DH") == 1
    assert panel.is_valid_start("WXNR") is False


def test_frozen_pack_rejects_substitute(tmp_path):
    import baseline_pack
    (tmp_path / "manifest.json").write_text("{}")
    with pytest.raises(ValueError, match="manifest"):
        baseline_pack.copy_clean(tmp_path, tmp_path / "stage")


def test_one_clean_base_and_runner_keys():
    import dimension_judge as judge
    frame, left, right = judge.random_fixture()
    base, other = judge.paired_scores(frame, left, right)
    assert base.blend_raw.equals(other.blend_raw)
    assert base.score.notna().all() and not base.score.equals(other.score)
    assert base.loc[base.date < "2021-09-01", "score"].equals(
        base.loc[base.date < "2021-09-01", "blend_raw"])
    for bad in (right.iloc[1:], pd.concat([right, right.iloc[:1]]),
                right.assign(blend_raw=999), right.assign(p=1.01), right.assign(date="2024-09-01")):
        with pytest.raises(ValueError):
            judge.paired_scores(frame, left, bad)
    with pytest.raises(ValueError):
        judge.paired_scores(frame.assign(date="2024-09-01"), left, right)


def test_family_three_way_and_holm():
    import dimension_judge as judge
    def row(low, high, p=.001, gap=-.001, rank="PASS"):
        return dict(ranking=dict(dlogloss=[(low+high)/2, low, high], verdict=rank),
                    p=p, market=dict(delta=gap))
    cases = {"stability": row(-.3, -.1), "horse_health": row(.01, .02, .99),
             "distance_fit": row(-.01, .02, .1), "race_shape": row(-.2, -.01, .03)}
    result = judge.family(cases)
    assert [result[k]["decision"] for k in cases] == [
        "過關", "REJECT（明顯變差）", "樣本分唔到", "樣本分唔到"]
    assert result["stability"]["p_holm"] == pytest.approx(.009)
    for kwargs in [dict(gap=.001), dict(rank="REJECT")]:
        assert judge.family({"stability": row(-.3, -.1, **kwargs)})["stability"]["decision"] == "樣本分唔到"


def test_seeded_random_predictions_end_to_end(tmp_path):
    import dimension_judge as judge
    result = judge.null_run(tmp_path)
    assert result["decision"] != "過關"
    assert result["ranking"]["races"] > 0
    assert result["market"]["races"] > 0


def test_power_never_counts_execution_errors():
    from qualification import power_result
    def run(verdicts):
        return power_result(dict(runs=[dict(verdict=v) for v in verdicts]), .5)
    assert not run(["PASS"]*2 + ["REJECT"]*3)["qualifies"]
    assert run(["PASS"]*3 + ["REJECT"]*2)["qualifies"]
    for invalid in (["PASS", "PASS", "PASS", "REJECT", "ERROR"], ["PASS"]*4):
        with pytest.raises(ValueError):
            run(invalid)


def test_dimension_changes_only_one_component_and_warmup():
    import dimension_judge as judge
    frame, left, right = judge.random_fixture()
    frame = frame.assign(m_stability=60., debut=0)
    scores = left[panel.study.KEY].assign(dimension_score=60.)
    a, b = judge.paired_scores(frame, left, dimension="stability", replacement=scores)
    assert a.score.equals(b.score)
    scores.loc[scores.index[0], "dimension_score"] += 5
    a, b = judge.paired_scores(frame, left, dimension="stability", replacement=scores)
    diff = b.engine_score-a.engine_score
    assert (diff.abs() > 1e-10).sum() == 1
    assert (a.score != b.score).any()
    with pytest.raises(ValueError):
        judge.paired_scores(frame, left, right, dimension="stability", replacement=scores)


def test_mixed_power_requires_real_f2_output(tmp_path):
    from qualification import clean_probabilities
    with pytest.raises(FileNotFoundError):
        clean_probabilities([tmp_path / str(year) for year in (2021, 2022, 2023)])


def test_judge_rejects_conflicting_local_race_number():
    import dimension_judge as judge
    frame, left, right = judge.random_fixture()
    duplicated = frame.copy()
    duplicated.loc[duplicated.race.eq(2), ["date", "meeting"]] = frame.loc[0, ["date", "meeting"]].tolist()
    with pytest.raises(ValueError, match="identity"):
        judge.paired_scores(duplicated, left, right)


@pytest.mark.parametrize("column", ["blend_raw", "number", "pos", "sp"])
def test_rejudge_refuses_mismatched_baseline_before_writing(tmp_path, column):
    import dimension_judge as judge
    frame, left, right = judge.random_fixture()
    a, b = judge.paired_scores(frame, left, right)
    b.loc[0, column] += 1
    with pytest.raises(ValueError, match="paired"):
        judge.measure((a, b), tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_dev_boundary_and_wxnr_only_exclude_the_disputed_race():
    import dimension_judge as judge
    frame = judge.random_fixture()[0].iloc[:10].copy()
    def card(day, number):
        return frame.assign(date=day, meeting=day+"_ShaTin", number=number)
    for day in ("2020-09-01", "2024-07-31"):
        panel.validate_roster(card(day, 1))
    for day in ("2020-08-31", "2024-08-01"):
        with pytest.raises(ValueError):
            panel.validate_roster(card(day, 1))
    panel.validate_roster(card("2022-02-12", 4))
    with pytest.raises(ValueError, match="WXNR"):
        panel.validate_roster(card("2022-02-12", 5))


def test_both_arms_always_use_pretrial_and_ignore_missing_price_for_scoring():
    import dimension_judge as judge
    import numpy as np
    frame, left, right = judge.random_fixture()
    original = judge.paired_scores(frame, left, right)
    altered = judge.paired_scores(frame.assign(raw=111., trial_score_delta=10., sp=np.nan), left, right)
    for a, b in zip(original, altered):
        assert a.score.equals(b.score)
    with pytest.raises(ValueError, match="market support"):
        judge.market_pair(altered, "score")


def test_random_dimension_forecast_uses_identical_f2_in_both_arms(tmp_path):
    import dimension_judge as judge
    result = judge.null_run(tmp_path, shuffle_dimension=True)
    assert result["decision"] != "過關"
    assert result["ranking"]["races"] == 72
