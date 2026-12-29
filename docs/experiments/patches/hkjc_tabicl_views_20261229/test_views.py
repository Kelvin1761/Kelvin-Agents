import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import numpy as np
import pandas as pd
import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import pack
import judge


def fixtures():
    """Four smaller seasons, a dead heat, missing ranks and legal empty pre-race history."""
    rng = np.random.default_rng(953)
    rows = []
    race = 0
    for season in range(2020, 2024):
        for i in range(24):
            # Include the registered lower/upper date edges.
            day = f"{season}-09-{i+1:02d}" if i != 23 else f"{season+1}-07-31"
            for size in (6, 8):
                race += 1
                strength = rng.normal(size=size)
                pos = np.argsort(np.argsort(rng.normal(size=size) + strength * .5)) + 1
                if i == 12:
                    pos[pos == 2] = 1
                    pos[pos == size] = 99
                for j in range(size):
                    s = strength[j]
                    row = {c: rng.normal() for c in pack.FIELDS}
                    row.update(date=day, race=race, n=j+1, pos=pos[j], raw=58+s,
                               sd_raw=58+s+rng.normal(), x_field=size, x_hv=i%2, x_awt=0,
                               x_dist=1200+200*(i%3), x_l2_lbw=np.nan, f_jockey_score=60+4*s)
                    rows.append(row)
    frame = pd.DataFrame(rows)
    old = []
    for lo, hi in pack.SEASONS:
        days = sorted(frame.loc[frame.date < lo, "date"].unique())
        cut = days[int(.7 * len(days))]
        g = frame.loc[frame.date.between(cut, hi), [*pack.RUNNER_COLUMNS, "raw", "pos"]].copy()
        g["season"], g["group"] = int(lo[:4]), "F2"
        g["part"] = np.where(g.date < lo, "oof", "test")
        g["p"] = 1 / (1 + np.exp(-(g.raw-58)*.3 + .7 + rng.normal(0, .4, len(g))))
        old.append(g)
    return frame, pd.concat(old, ignore_index=True)


def command(*args):
    return subprocess.run([sys.executable, *map(str, args)], capture_output=True, text=True,
                          env={**os.environ, "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1",
                               "PYTHONDONTWRITEBYTECODE": "1"}, timeout=80)


@pytest.fixture(scope="module")
def exercise(tmp_path_factory):
    root = tmp_path_factory.mktemp("dual")
    frame, old = fixtures()
    pack.stage(frame, old, root, synthetic=True)
    outputs = []
    for fold in judge.FOLDS:
        stage = root / str(fold)
        target = root / f"results-{fold}"
        kernel_args = ["-f", "kernel.json"] if fold == 2021 else ["-f=kernel.json", "--HistoryManager.hist_file=:memory:"]
        result = command(stage/"run.py", "--root", stage, "--out", target, "--fake", *kernel_args)
        assert result.returncode == 0, result.stderr
        assert "train" in result.stdout
        outputs.append(target)
    return root, outputs


def test_full_smoke_bootstrap_and_stdlib_judge(exercise):
    root, outputs = exercise
    cmd = ("-S", HERE/"judge.py", "--pack", root, "--results", *outputs, "--synthetic")
    run = command(*cmd)
    assert run.returncode == 0, run.stderr + run.stdout
    result = json.loads(run.stdout.splitlines()[0])
    assert result["m"] == 1 and result["synthetic"] and "未作研究判決" in result["verdict"]
    assert result["comparisons"]["views"]["days"] == 3*24
    assert result["comparisons"]["views"]["pairs"] == 3*(24*14-2)
    assert all(c["iterations"] == 2000 for c in result["comparisons"].values())
    assert command(*cmd).stdout == run.stdout
    assert json.loads(command(*cmd[:-1]).stdout.splitlines()[0])["error"]
    df = pd.read_csv(outputs[-1]/"pred.csv")
    assert (abs((df.relative + df.absolute)/2 - df.pooled) > 1e-6).any()
    assert set(result["comparisons"]) == set(judge.CONTRASTS)


def test_blind_periods_known_target_and_relative_transform(exercise):
    root, outputs = exercise
    frame, _ = fixtures()
    for (lo, hi), dest in zip(pack.SEASONS, outputs):
        folder = root / lo[:4]
        assert len(list(folder.iterdir())) <= 20 and max(p.stat().st_size for p in folder.iterdir()) <= 10**7
        data = pd.concat([pd.read_csv(q) for q in folder.glob("dev_*.csv")], ignore_index=True)
        assert list(data) == pack.COLUMNS
        assert data.date.max() <= hi
        assert data.loc[data.date >= lo, "pos"].isna().all()
        expect = frame.loc[frame.date <= hi].sort_values(pack.RUNNER_COLUMNS).reset_index(drop=True)
        assert np.array_equal(data.loc[data.date < lo, "pos"].isna(), expect.loc[expect.date < lo, "pos"].eq(99))
        col = "f_jockey_score"
        assert data[col].iloc[0] == float("%.7g" % expect[col].iloc[0])
        assert not any(pack.colab_queue.PRICE_PARTS.search(c) for c in data)
        pred = pd.read_csv(dest/"pred.csv")
        days = sorted(set(expect.loc[expect.date < lo, "date"]))
        cut = days[int(.7 * len(days))]
        assert set(pred[pred.part == "oof"].date) == {d for d in days if d >= cut}
        assert set(pred[pred.part == "test"].date) == set(expect[expect.date >= lo].date)


@pytest.mark.parametrize("defect", ["duplicate", "wrong_field", "date_conflict", "missing_top2", "outside",
                                    "bad_date", "inf", "missing_id", "wrong_score", "missing_oof", "future_oof"])
def test_reject_bad_sources(defect, tmp_path):
    f, old = fixtures()
    ix = old.index[0]
    if defect == "duplicate":
        f = pd.concat([f, f.iloc[[0]]])
    elif defect == "wrong_field":
        f.loc[0, "x_field"] += 1
    elif defect == "date_conflict":
        f.loc[0, "date"] = f.loc[20, "date"]
    elif defect == "missing_top2":
        f.loc[(f.race == 1) & (f.pos == 2), "pos"] = 99
    elif defect == "outside":
        f.loc[0, "date"] = "2024-08-01"
    elif defect == "bad_date":
        f.loc[0, "date"] = "2022-02-30"
    elif defect == "inf":
        f.loc[0, "x_wt"] = np.inf
    elif defect == "missing_id":
        f.loc[0, "n"] = np.nan
    elif defect == "wrong_score":
        old.loc[ix, "raw"] += .1
    elif defect == "missing_oof":
        old = old.drop(ix)
    else:
        old.loc[ix, "part"] = "test"
    with pytest.raises(ValueError):
        pack.stage(f, old, tmp_path, synthetic=True)


def test_checkpoint_reuse_and_shard_tamper(exercise, tmp_path):
    root, outputs = exercise
    stage = shutil.copytree(root/"2021", tmp_path/"stage")
    out = shutil.copytree(outputs[0], tmp_path/"result")
    args = (stage/"run.py", "--root", stage, "--out", out, "--fake")
    stamp = (out/"pred.csv").stat().st_mtime_ns
    run = command(*args)
    assert run.returncode == 0 and "validated completed fold" in run.stdout
    assert (out/"pred.csv").stat().st_mtime_ns == stamp
    with (out/"pred.csv").open("a") as stream:
        stream.write("broken")
    assert "checkpoint" in command(*args).stderr
    with (stage/"dev_0.csv").open("a") as stream:
        stream.write("broken")
    assert "changed input shard" in command(*args).stderr


@pytest.mark.parametrize("defect", ["missing", "repeated", "wrong_period", "missing_row", "bad_p", "fake", "cut"])
def test_wrong_results_never_judged(exercise, tmp_path, defect):
    root, outputs = exercise
    changed = shutil.copytree(outputs[0], tmp_path/"result")
    paths = [changed, *outputs[1:]]
    if defect == "missing":
        paths.pop()
    elif defect == "repeated":
        paths[-1] = paths[0]
    else:
        pred, meta = changed/"pred.csv", changed/"summary.json"
        s = json.loads(meta.read_text())
        if defect == "fake":
            s["fake"] = False
        elif defect == "cut":
            s["cut"] = "2022-09-01"
        else:
            rows = pd.read_csv(pred)
            if defect == "wrong_period":
                rows.loc[0, "part"] = "test"
            elif defect == "bad_p":
                rows.loc[0, "absolute"] = np.inf
            else:
                rows = rows.iloc[1:]
            rows.to_csv(pred, index=False)
            s["pred"] = hashlib.sha256(pred.read_bytes()).hexdigest()
        meta.write_text(json.dumps(s))
    with pytest.raises(ValueError):
        judge.checked_rows(root, paths, True)


def test_field_calibration_matches_contract():
    rng = np.random.default_rng(23)
    xs = [(1., float(rng.normal()), float(rng.normal())) for _ in range(400)]
    ys = rng.uniform(size=len(xs)) < .3
    from sklearn.linear_model import LogisticRegression
    ref = LogisticRegression(C=1e6, max_iter=5000, tol=1e-10).fit(np.array(xs)[:, 1:], ys)
    assert np.allclose(judge.fit_predict(list(zip(xs, ys)), xs), ref.predict_proba(np.array(xs)[:,1:])[:,1], atol=1e-6)


def test_cached_summary_must_match_even_on_retry(exercise, tmp_path):
    root, outputs = exercise
    out = shutil.copytree(outputs[0], tmp_path/"result")
    meta = out/"summary.json"
    s = json.loads(meta.read_text())
    s["counts"]["oof"] -= 1
    meta.write_text(json.dumps(s))
    stage = root/"2021"
    cmd = command(stage/"run.py", "--root", stage, "--out", out, "--fake")
    assert cmd.returncode != 0


def test_no_training_row_at_or_after_target_and_same_features(exercise, monkeypatch, tmp_path):
    import importlib.util
    folder = exercise[0]/"2022"
    spec = importlib.util.spec_from_file_location("generated_fold_2022", folder/"run.py")
    cloud = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cloud)
    trained, predicted = [], []

    class Recorder:
        def fit(self, x, y):
            trained.append((x, y))

        def predict_proba(self, x):
            predicted.append(x)
            return np.tile([.7, .3], (len(x), 1))

    monkeypatch.setattr(cloud, "classifier", lambda _: Recorder())
    cloud.run(folder, tmp_path, True)
    df = pd.concat([pd.read_csv(folder/name) for name in cloud.PLAN["files"]], ignore_index=True)
    combined = pack.feats(df)
    width = len(pack.FIELDS)
    cut, lo = cloud.PLAN["cut"], cloud.PLAN["lo"]
    for j, (stop, end) in enumerate(((cut, lo), (lo, "2023-09-01"))):
        tr = (df.date < stop) & df.pos.notna()
        te = df.date.between(stop, end, inclusive="left")
        assert df[tr].date.max() < df[te].date.min()
        for k, view in enumerate((combined, combined[:, :width], combined[:, width:])):
            x, y = trained[3*j+k]
            np.testing.assert_equal(x, view[tr])
            np.testing.assert_equal(y, df.loc[tr, "pos"].le(3))
            np.testing.assert_equal(predicted[3*j+k], view[te])


def test_guarded_pack_cannot_run_on_real_or_fake_gpu(monkeypatch, tmp_path):
    # Re-stage as a real pack through the real registry lookup. A missing HKJC entry closes the job.
    monkeypatch.delitem(pack.colab_queue.DOMAIN_COLUMNS, "hkjc")
    f, old = fixtures()
    m = pack.stage(f, old, tmp_path, synthetic=False)
    assert not m["cleared"] and m["missing_domain"] == "hkjc"
    with pytest.raises(ValueError, match="domain gate"):
        judge.checked_rows(tmp_path, [], False)
    path = tmp_path/"2021"
    for args in ([], ["--fake"]):
        res = command(path/"run.py", "--root", path, "--out", tmp_path/"out", *args)
        assert res.returncode != 0 and "domain gate" in res.stderr
    assert not (tmp_path/"out").exists()


def test_paired_power_depends_on_dispersion_not_observed_gain():
    from power import shifted_power
    daily = pd.DataFrame({"sum": [.06, -.12, .24], "count": [100, 200, 300]})
    a = shifted_power(daily)
    daily["sum"] += .02 * daily["count"]
    assert a["runners"] == 600 and a["days"] == 3
    assert a["power"] == shifted_power(daily)["power"]
    with pytest.raises(ValueError):
        shifted_power(daily.iloc[:1])


def test_sealed_judge_uses_followup_repo_location(tmp_path, monkeypatch):
    sealed = tmp_path/"judges"/"hk"/"judge.py"
    sealed.parent.mkdir(parents=True)
    shutil.copy(HERE/"judge.py", sealed)
    monkeypatch.setenv("WC_REPO_ROOT", str(pack.REPO))
    proc = command("-S", sealed, "--help")
    assert proc.returncode == 0, proc.stderr


def test_staged_script_passes_sensitive_scan(exercise):
    root, _ = exercise
    for fold in judge.FOLDS:
        script = root / str(fold) / "run.py"
        pack.colab_queue.colab_job.scan_sensitive_file(script)


def test_blended_design_matches_v5_race_with_unknown_finisher():
    sys.path.insert(0, str(pack.REPO / ".agents/skills/hkjc_racing/hkjc_reflector/scripts"))
    from hkjc_replay_compare_v5 import race_x2
    params = judge.model_blend.frozen()
    rows = [(n, n if n < 7 else 99, float(53+n), .05*n, .06*n, .07*n, .06*n) for n in range(1,8)]
    designs = judge.designs(rows, params)
    raw = {n: r for n, _, r, *_ in rows}
    prob = {n: old for n, _, _, old, *_ in rows}
    delta = judge.model_blend.deltas(raw, prob, params)
    race = {"horses": [{"n": n, "pos": pos if pos < 99 else None, "raw": raw[n]+delta[n]} for n, pos, *_ in rows]}
    xy, _ = race_x2(race)
    np.testing.assert_allclose(xy, [v[1:] for v in designs["old_frozen"].values()], atol=1e-10)


def test_local_reference_preserves_archived_probability_and_is_checked(exercise, tmp_path):
    root, outputs = exercise
    _, old = fixtures()
    path = root/"reference.jsonl"
    with path.open() as stream:
        row = json.loads(next(stream))
    match = old[(old.season == row["season"]) & (old.part == row["part"])
                & (old.race == row["race"]) & (old.n == row["n"])]
    assert row["p"] == match.p.item()
    shutil.copy(root/"manifest.json", tmp_path)
    (tmp_path/"reference.jsonl").write_text("{}")
    with pytest.raises(ValueError, match="reference"):
        judge.checked_rows(tmp_path, outputs, True)


def test_index_points_to_registered_d26_experiment():
    docs = pack.REPO / "docs/experiments"
    (entry,) = (line for line in (docs / "INDEX.md").read_text().splitlines()
                if "[EXP-20261229-03]" in line)
    (record,) = docs.glob("EXP-20261229-03-*.md")
    assert f"]({record.name})" in entry and "D26" in record.read_text()
    assert "等香港欄名守門" not in entry


def test_real_pack_checks_approved_members_before_writing_manifest(tmp_path):
    frame, old = fixtures()
    with pytest.raises(ValueError, match="sealed EXP-20261229-03"):
        pack.stage(frame, old, tmp_path, synthetic=False)
    assert not (tmp_path / "manifest.json").exists()
