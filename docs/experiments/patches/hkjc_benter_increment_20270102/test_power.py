import math

import pytest

from benter_design_power import design


def race(day, number=1, field=12):
    return dict(date=day, race=number, field=field, meeting=day + "_ShaTin")


SAMPLE = [
    race("2020-09-01"), race("2021-07-31"), race("2021-09-01", field=6),
    race("2022-09-01", field=10), race("2024-07-31", field=14),
]


def test_exposure_and_rerun():
    result = design(SAMPLE)
    assert result == design(reversed(SAMPLE))
    assert result["races"] == result["days"] == 3
    assert result["mean_log_field"] == pytest.approx(math.log(6*10*14)/3)
    assert result["power"]["0.0178"] > result["power"]["0.0002"]
    assert result["power"]["0.0178"] < .5   # Tiny design must stop.


@pytest.mark.parametrize("bad", [
    race("2020-08-31"), race("2024-08-01"), race("2024-02-30"),
    race("2023-02-12", field=None), race("2023-02-12", field=0),
    {**race("2023-02-12"), "meeting": "2023-02-11_ShaTin"},
    SAMPLE[-1], {**SAMPLE[-1], "field": 8},
])
def test_bad_covariates(bad):
    with pytest.raises(ValueError):
        design([*SAMPLE, bad])


def test_missing_season():
    with pytest.raises(ValueError):
        design(SAMPLE[:-1])
