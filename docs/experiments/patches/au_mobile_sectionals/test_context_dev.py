from collections import defaultdict
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import context_dev as dev  # noqa: E402


def test_missing_same_strength_and_collinearity():
    ability = np.arange(6, dtype=float)
    rank = [1, .25, .5, .25, .2, None]
    constant = [8, 8, 8, 8, 8, None]
    out, n = dev.projections(ability, (rank, constant, rank), [.8] * 5 + [0])
    assert n == 5 and np.all(out[:, -1] == out[0, -1])
    np.testing.assert_allclose(out[2:], out[[1, 1]])
    out, n = dev.projections(ability, (rank, constant, rank), [.5] * 3 + [0] * 3)
    assert n == 3 and np.all(out == out[0])


def test_only_past_dates_and_no_same_day_rows(monkeypatch):
    cut = "2026-10-12"
    def check(events, target):
        assert [e["date"] for e in events] == ["2026-10-11"]
        assert target == cut
        return {}, len(events)
    monkeypatch.setattr(dev.ft, "context_lookup", check)
    assert dev.history([{"date": d} for d in ("2026-10-11", cut, "2026-10-13")], cut)[2] == 1


def test_no_result_or_price_in_predictor_and_reliable_missing_handling():
    race = {"date": "2026-09-01", "field": 5, "rows": [
        {"name": "horse " + str(i), "ability": 60 + i, "going": "Good 4", "distance": "1200m"}
        for i in range(5)]}
    hist = defaultdict(list)
    tables = [{}, {}, {}]
    for i in range(4):
        for date in ("2026-08-30", "2026-08-25"):
            name = dev._norm(race["rows"][i]["name"])
            key = ("TEST", date, 1, 1200)
            hist[name].append(key)
            for j, table in enumerate(tables):
                table[key, name] = {"A": (i+1)**(2+j), "going": "good"}
    original, n = dev.predict(race, (hist, tables))
    assert n == 4 and np.all(original[:, 4] == original[0, 4])
    assert not np.allclose(original[1], original[3])
    for i, r in enumerate(race["rows"]):
        r.update(pos=5-i, sp=5)
    np.testing.assert_array_equal(original, dev.predict(race, (hist, tables))[0])
    assert dev.evaluate(race, original)[1, 0] == 1
    race["rows"][0]["pos"] = 1
    assert dev.evaluate(race, original) is None
    hist[name].append(("TEST", race["date"], 2, 1200))
    with pytest.raises(ValueError, match="future evidence"):
        dev.predict(race, (hist, tables))


def test_blind_finish_uses_accepted_roster_size_not_an_unbound_variable(tmp_path):
    import ft_rerun_b2 as blind
    path = tmp_path / "synthetic.csv"
    names = ["Alpha", "Bravo", "Charlie", "Delta"]
    day = "2026-09-09"
    key = (day, blind.venue_key("Randwick"), 1)
    roster = {key: {blind._norm(n) for n in names}}
    csv_data = ("Date,Track,Race,Horse,Time,Pos,Distance,Condition,Time_Source\n" +
                "".join(f"{day},Randwick,1,{name},1:1{i}.00,{i},1200,Good 4,\n"
                        for i, name in enumerate(names, 1)))
    path.write_text(csv_data)
    rows, meta = blind.build_fin(path, roster)
    assert meta["rows"] == 4 and meta["accepted_fields"] == 1
    assert all(k[-1] == 4 for k in rows)
    assert all(set(x) == {"fin", "fin_unflagged"} for x in rows.values())
    assert sum(x["fin"] for x in rows.values()) == pytest.approx(0)
    path.write_text(csv_data.replace("Alpha", "Bravo"))
    rows, meta = blind.build_fin(path, roster)
    assert not rows and meta["excluded_fields"] == 1
