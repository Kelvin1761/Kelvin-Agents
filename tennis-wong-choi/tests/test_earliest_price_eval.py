from tennis_wc.select import earliest_price_eval as ep


def row(month="2026-12", **kw):
    data = dict(card_date=month + "-15", decision_id=2, early_id=1,
                p_dec=.6, p_early=.5, winner_a=1, match_week=month, settled_at=month + "-20T00:00:00+00:00")
    data.update(kw)
    return data


def test_missing_denominator_and_same_snapshot():
    rows = [row(decision_id=None), row(early_id=None), row(early_id=2),
            row("2027-01"), row()]
    out = ep.evaluate(rows)
    assert (out["denominator"], out["missing"], out["missing_rate"], out["evaluable"]) == (4, 2, .5, 1)
    assert out["verdict"] is None


def test_first_month_training_only_and_unestimable_falls_back():
    assert ep._fit([row()] * 99) == 0
    train = [row() for _ in range(100)]  # completely separated
    assert ep._fit(train) == 0
    out = ep.evaluate(train + [row("2027-01") for _ in range(1540)])
    assert out["evaluable"] == 1540
    assert out["overall"]["mean"] == 0
    assert out["verdict"] == "REJECT"


def test_prior_months_only(monkeypatch):
    seen = []
    def fit(rows):
        seen.append({r["card_date"][:7] for r in rows})
        return 0
    monkeypatch.setattr(ep, "_fit", fit)
    ep.evaluate([row()] * 100 + [row("2027-01")] * 770 + [row("2027-02")] * 770)
    assert seen == [{"2026-12"}, {"2026-12", "2027-01"}]
    assert ep._fit([]) == 0


def test_training_excludes_results_settled_after_month_start(monkeypatch):
    seen = []
    monkeypatch.setattr(ep, '_fit', lambda rows: seen.append(rows) or 0)
    rows = [row(settled_at='2027-01-01T00:00:00+11:00'),
            row(settled_at='2027-01-01T00:00:00+00:00'),
            row(settled_at=None)] + [row('2027-01')] * 1540
    ep.evaluate(rows)
    assert len(seen[0]) == 1


def test_training_month_boundary_is_utc(monkeypatch):
    seen = []
    monkeypatch.setattr(ep, '_fit', lambda rows: seen.append(rows) or 0)
    before = row(settled_at='2027-01-01T10:59:59+11:00')
    at = row(settled_at='2027-01-01T11:00:00+11:00')
    ep.evaluate([before, at] + [row('2027-01')] * 1540)
    assert seen[0] == [before]
