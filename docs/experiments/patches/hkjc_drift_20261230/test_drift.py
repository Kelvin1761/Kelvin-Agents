import json
from datetime import date, timedelta
from pathlib import Path
import sys

import numpy as np
import pandas as pd
import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import data
from calendar_days import stale_cutoff, comparison_days


def test_age_calendar():
    days = [(date(2020, 9, 1) + timedelta(days=n)).isoformat() for n in range(20)]
    days += ["2022-09-20", "2022-09-21", "2024-02-29"]
    assert stale_cutoff("2024-02-29") == "2022-02-28"
    assert comparison_days(reversed(days + days)) == ["2022-09-21", "2024-02-29"]


def tiny_reference():
    return pd.DataFrame(dict(date=["2020-09-06"] * 4, race=[1] * 4, n=[1, 2, 3, 4],
                             pos=[1, 2, 3, 99], status=["1", "2", "3", "DNF"],
                             id=["A", "B", "C", "D"], sp=[3., 5., 6., np.nan],
                             meeting=["2020-09-06_ShaTin"] * 4, number=[1] * 4, engine=["test"] * 4,
                             x_hv=[0] * 4, x_field=[4] * 4, blend_raw=[70., 66., 65., 60.]))


@pytest.mark.parametrize("col,value", [("x_hv", 1), ("x_field", 3), ("pos", 2),
                                       ("id", "D"), ("engine", "other"), ("blend_raw", np.nan), ("meeting", None)])
def test_reference_rejects_conflicts(col, value):
    frame = tiny_reference()
    frame.loc[0, col] = value
    with pytest.raises(ValueError):
        data.validate_reference(frame)


def test_valid_result_and_missing_price_are_kept_for_ranking():
    frame = tiny_reference()
    data.validate_reference(frame)
    assert list(data.engine_races(frame))[0]["picks"] == [1, 2, 3, 4]


def test_pack_private_tables_and_verified_retry(tmp_path, monkeypatch):
    import drift_pack
    f = tiny_reference()
    columns = [*data.KEY, "pos", "x_hv", "x_field"]
    monkeypatch.setattr(data.study, "approved_views_columns", lambda: columns)
    dest = tmp_path / "local"
    drift_pack.write(f, dest)
    drift_pack.write(f, dest)
    assert list(pd.read_csv(dest / "context.csv.gz")) == columns
    assert set(pd.read_csv(dest / "reference.csv.gz").columns) >= {"blend_raw", "sp"}
    (dest / "context.csv.gz").write_bytes(b"bad")
    with pytest.raises(ValueError):
        drift_pack.write(f, dest)


def test_three_decisions_and_holm_padding():
    import drift_judge as judge
    def decision(ci, p, gap=0., rank="PASS"):
        return judge.conclusions({"control": dict(ci=ci, p=p, gap=gap, rank=rank)})["control"]
    assert decision([-.02, -.001], .004)["verdict"] == "過關"
    assert decision([-.02, -.001], .02)["verdict"] == "樣本分唔到"
    assert decision([.001, .02], .99, rank="REJECT")["verdict"] == "明顯變差"
    assert decision([0., .02], .99)["verdict"] == "樣本分唔到"
    assert decision([-.02, -.01], .001, gap=.001)["verdict"] == "樣本分唔到"
    with pytest.raises(ValueError):
        decision([-.02, -.01], float("nan"))


def test_same_underlying_engine_and_pair_completeness():
    import drift_judge as judge
    f = tiny_reference()
    p = f[data.KEY].assign(left=.25, right=.25)
    by_key = judge.paired_scores(f, p, set(f.date))
    assert by_key.left_raw.equals(by_key.right_raw)
    assert np.allclose(by_key.left_raw, f.blend_raw)
    for bad in (p.iloc[:-1], pd.concat([p, p.iloc[:1]]), p.assign(right=np.nan),
                p.assign(blend_raw=70.), p.assign(date="2025-01-01")):
        with pytest.raises(ValueError):
            judge.paired_scores(f, bad, set(f.date))


def test_dev_only_date_withdrawal_and_lost_runner():
    frame = tiny_reference()
    for bad in (frame.assign(date="2024-09-01", meeting="2024-09-01_ShaTin"),
                frame.assign(status="WXNR"), frame.iloc[:-1], pd.concat([frame, frame.iloc[:1]])):
        with pytest.raises(ValueError):
            data.validate_reference(bad)


def test_sealed_source_excludes_wxnr_and_rejects_replacement(tmp_path, monkeypatch):
    f = tiny_reference()
    extra = f.assign(race=941, number=2)
    rows = pd.concat([f, extra, f.assign(race=1254, number=3)], ignore_index=True)
    columns = [*data.KEY, "pos", "x_hv", "x_field"]
    monkeypatch.setattr(data.study, "OUT", tmp_path)
    monkeypatch.setattr(data.study, "source", lambda arm: {"clean": f[columns]}[arm])
    monkeypatch.setattr(data.study, "exclusions", lambda: {941, 1254})
    stamps = {}
    for name, filename, fields in [
        ("tables", "runner_keys.csv.gz", [*data.KEY, "meeting", "number", "id", "status", "sp"]),
        ("clean", "blend_raw.csv.gz", [*data.KEY, "blend_raw"]),
    ]:
        folder = tmp_path / name
        folder.mkdir()
        path = folder / filename
        rows[fields].to_csv(path, index=False)
        stamp = folder / "manifest.json"
        stamp.write_text(json.dumps(dict(engine="test", sha256={filename: data.study.digest(path)})))
        stamps[name + "/manifest.json"] = data.study.digest(stamp)
    monkeypatch.setattr(data, "SOURCE_MANIFESTS", stamps)
    verified = data.reference()
    assert len(verified) == 4 and set(verified.race) == {1}
    assert verified.engine.eq("test").all()
    (tmp_path / "clean/manifest.json").write_text("{}")
    with pytest.raises(ValueError, match="manifest changed"):
        data.reference()


def test_unchanged_engine_baseline_and_random_control(tmp_path):
    import drift_judge as judge
    rng = np.random.default_rng(judge.SEED)
    blocks = []
    for year in range(2020, 2024):
        for i in range(24):
            day = (date(year, 9, 1) + timedelta(days=i)).isoformat()
            venue = "HappyValley" if i % 2 else "ShaTin"
            pos = rng.permutation([1, 2, 3, 4])
            score = np.array([65., 62., 63., 64.]) + rng.normal(size=4)
            blocks.append(tiny_reference().assign(
                date=day, meeting=day + "_" + venue, number=1, race=len(blocks) + 1,
                pos=pos, status=pos.astype(str), x_hv=i % 2, sp=[4., 3., 6., 5.], blend_raw=score))
    ref = pd.concat(blocks, ignore_index=True)
    days = set(comparison_days(ref.date))
    pred = ref.loc[ref.date.isin(days), data.KEY].copy()
    pred["left"], pred["right"] = rng.random((2, len(pred)))
    out = judge.paired_scores(ref, pred, days)
    assert out.loc[~out.date.isin(days), "left_raw"].equals(out.loc[~out.date.isin(days), "right_raw"])
    result = judge.report(out, tmp_path)
    assert result["paired_races"] == len(days)
    assert result["result"]["verdict"] != "過關"
    assert result["strata"]["ST"]["days"] + result["strata"]["HV"]["days"] == len(days)


def test_paired_labels_must_still_have_an_official_top_three():
    f = tiny_reference()
    bad = f.assign(pos=[1, 2, 4, 99], status=["1", "2", "4", "DNF"])
    with pytest.raises(ValueError, match="top three"):
        data.validate_reference(bad)
    tied = f.assign(pos=[1, 1, 3, 99], status=["1DH", "1DH", "3", "DNF"])
    data.validate_reference(tied)
