# ruff: noqa: F821 - pack.py composes this entry point with the original freeze engine.
def refreeze(folder, output):
    import hashlib
    import lightgbm as lgb

    def digest(p):
        return hashlib.sha256(p.read_bytes()).hexdigest()

    files = sorted(folder.glob("tennis.*.csv"))
    if {p.name: digest(p) for p in files} != SPEC["inputs"] or lgb.__version__ != "4.6.0":
        raise ValueError("input or LightGBM fingerprint mismatch")
    raw = pd.concat([pd.read_csv(p, float_precision="round_trip") for p in files], ignore_index=True)
    if (
        len(raw) != SPEC["rows"]
        or raw.match_id.duplicated().any()
        or not raw.y.isin([0, 1]).all()
        or raw.date.max() > SPEC["dev_end"]
    ):
        raise ValueError("invalid training population")
    # prepare() also computes unused V/pressure components. A's exact 28 columns are asserted below.
    raw = raw.assign(z_rating_model=1.0, z_pressure_edge=np.nan, z_pressure_big=np.nan)
    t = prepare(raw)
    s = setup(t)
    y, Z, diff, names = alone_inputs(raw, s)
    filled = [*s["fill"], "z_serve_edge"]
    if names != SPEC["columns"] or filled != SPEC["filled"] or list(np.array(names)[~diff]) != CONTEXT:
        raise ValueError("A input contract changed")
    days = np.array(raw.date, dtype="datetime64[D]")
    final = days <= np.datetime64(SPEC["as_of"]) - np.timedelta64(14, "D")
    if not final.all():
        raise ValueError("ineligible final training date")
    blob, frozen = freeze_payload(globals(), raw, y, Z, diff, names, final, SPEC["rounds"], filled)
    test = days >= np.datetime64("2026-01-01")
    if not test.any():
        raise ValueError("no post-incumbent validation year")
    annual, years = annual_predictions(globals(), y, Z, diff, days, test, SPEC["rounds"])
    yearly = np.full(len(y), np.nan)
    for i, z in annual.items():
        yearly[i] = z
    daily = np.full(len(y), np.nan)
    for d in np.unique(days[test]):
        train = days <= d - np.timedelta64(14, "D")
        mask = days == d
        daily[mask] = odd(booster(y, Z, diff, train, SPEC["rounds"]), Z[mask], diff)
    if not (np.isfinite(frozen).all() and np.isfinite(yearly[test]).all() and np.isfinite(daily[test]).all()):
        raise ValueError("non-finite predictions")
    output.mkdir(exist_ok=True, parents=True)
    (output / "candidate.json").write_bytes(blob)
    pd.DataFrame(
        dict(match_id=raw.match_id, date=raw.date, y=y, z_frozen=frozen, z_daily=daily, z_annual=yearly)
    ).to_csv(output / "predictions.csv", index=False, float_format="%.17g")
    receipt = dict(
        spec=SPEC,
        script_sha256=digest(Path(__file__)),
        years=years,
        model_sha256=digest(output / "candidate.json"),
        pred_sha256=digest(output / "predictions.csv"),
    )
    (output / "receipt.json").write_text(json.dumps(receipt, allow_nan=False))


if __name__ == "__main__":
    refreeze(Path("/content"), Path("/content"))
