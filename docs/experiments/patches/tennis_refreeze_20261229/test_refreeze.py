import csv
import importlib.util
import json
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build
from impact import compare_book, compare_tables, elo_report
from pack import pack, sha
import freeze


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_readonly_and_uncheckpointed_snapshot(tmp_path):
    db = tmp_path / "a #1.db"
    with sqlite3.connect(db) as c:
        c.execute("create table sample(x)")
    direct = build.official.Conn(db)
    assert not list(direct.execute("select * from sample"))
    direct.raw.close()
    for module, name, table in [
        (build.official.base, "read_db", "player_match_history"),
        (
            load(HERE.parent / "dimension_pair_20261224/build_tables.py", "dimension_tables"),
            "tennis",
            "match_results",
        ),
    ]:
        with pytest.raises(sqlite3.OperationalError, match="no such table: " + table):
            getattr(module, name)(db)
    assert list(tmp_path.iterdir()) == [db]
    c = sqlite3.connect(build.readonly(db), uri=True)
    assert not list(c.execute("select * from sample"))
    with pytest.raises(sqlite3.OperationalError):
        c.execute("insert into sample values (1)")
    c.close()
    Path(str(db) + "-wal").write_bytes(b"pending")
    with pytest.raises(ValueError, match="uncheckpointed"):
        build.readonly(db)


def test_research_cache_reads_retained_ranking_receipts(tmp_path):
    from tennis_wc.store.payload_archive import compact_payloads, read_payload

    db = tmp_path / "retained.db"
    body = '{"ranking_date":"2026-02-16"}'
    with sqlite3.connect(db) as c:
        c.execute("create table raw_api_responses(id integer primary key, response_json)")
        c.execute("insert into raw_api_responses values(1,?)", (body,))
        compact_payloads(c, "raw_response", "id=1")
        for t, cols in (
            ("player_match_history", "player_id,opponent_id,match_date,history_status"),
            ("player_elo_history", "player_id,surface,as_of_date"),
            ("player_elo_history_v2", "player_id,surface,as_of_date"),
            ("rankings_history", "id,player_id,ranking_date"),
            ("players", "id"),
        ):
            c.execute(f"create table {t}({cols})")
    conn = build.ResearchDB(db)
    conn.prepare_indexes()
    stored = conn.execute("select response_json from raw_api_responses where id=1").fetchone()[0]
    assert stored == "" and read_payload(conn, "raw_response", 1, stored) == body
    with pytest.raises(sqlite3.OperationalError):
        conn.execute("delete from main.raw_api_responses")
    conn.raw.close()


def test_population_valid_missing_conflict_boundaries():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.execute("""create table player_match_history(id integer primary key,provider_match_id,canonical_event_key,
        player_id,opponent_id,match_date,tour,surface,tournament_level,tournament_external_id,round,format,won,source_provider,history_status)""")

    def side(i, a, b, day, event, win, source="jeff_sackmann", tour_id="AA"):
        c.execute(
            "insert into player_match_history values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                i,
                event,
                event,
                a,
                b,
                day,
                "ATP",
                "hard",
                "CHALLENGER",
                tour_id,
                "QF",
                "BO3",
                win,
                source,
                "ACTIVE",
            ),
        )

    def pair(i, a, b, day, event, win=0, **kw):
        side(i, a, b, day, event, 1, **kw)
        side(i + 1, b, a, day, event, win, **kw)

    pair(1, 1, 2, "2026-11-29", "a")
    pair(3, 3, 4, "2026-11-30", "b")
    pair(5, 5, 6, "2026-12-01", "blocked")
    pair(7, 7, 8, "2026-11-29", "bad", win=1)
    side(9, 9, 10, "2026-11-29", "orphan", 1)
    pair(10, 11, 12, "2026-11-30", "no_event", tour_id=None)

    def run():
        return [(p[0]["id"], p[0]["match_date"]) for p, _ in build.target_pairs(c, "2026-11-30")]

    assert run() == run() == [(1, "2026-11-29"), (3, "2026-11-29")]


def test_elo_missing_active_and_same_values():
    def source(rates):
        return dict(latest={k: rates for k in ("v1", "v2")}, activity={"1": "2026-10-01", "2": "2026-11-01"})

    report = elo_report(
        source([(1, "", 1400, "2025-12-17"), (2, "", 1500, "2025-12-17"), (4, "", 1450, "2025-12-17")]),
        source([(1, "", 1450, "2025-12-17"), (2, "", 1500, "2025-12-17"), (3, "", 1450, "2025-12-17")]),
    )
    assert report["v1"]["all"]["overall"]["before_only"] == report["v1"]["all"]["overall"]["after_only"] == 1
    assert report["v2"]["2026-10-01"]["overall"]["changed"] == 1
    assert report["v2"]["2026-11-01"]["overall"]["changed"] == 0


def test_rating_inventory_cutoff_activity_and_repeat():
    from impact import rating_inventory

    with sqlite3.connect(":memory:") as c:
        for t in ("player_elo_history", "player_elo_history_v2"):
            c.execute(
                f"create table {t}(player_id,surface,rating,as_of_date,primary key(player_id,as_of_date,surface))"
            )
            c.executemany(
                f"insert into {t} values(1,'',?,?)",
                [(1400, "2026-10-01"), (1500, "2026-12-29"), (1700, "2026-12-30")],
            )
        c.execute(
            "create table player_match_history(id integer primary key,player_id,opponent_id,history_status,match_date)"
        )
        c.executemany(
            "insert into player_match_history values(null,?,?,?,?)",
            [
                (1, 2, "ACTIVE", "2026-10-01"),
                (1, 3, "DISPUTED", "2026-12-28"),
                (2, 2, "ACTIVE", "2026-12-27"),
                (3, 1, "ACTIVE", "2026-12-30"),
                (4, 1, "ACTIVE", "2026-09-30"),
            ],
        )
        got = rating_inventory(c, build.DAY)
        assert got == rating_inventory(c, build.DAY)
        assert got == ({v: [[1, "", 1500, "2026-12-29"]] for v in ("v1", "v2")}, {1: "2026-10-01"})


def test_book_exposure_is_not_a_reselection():
    receipt = dict(
        tours=[dict(player_id=8)], rankings=[], replays=[], splits=[], fixtures=[], fixture_held=[]
    )
    picks = [
        dict(
            id=i,
            prop_id=i,
            match_id=i,
            match_date="2026-11-29",
            selection="Yes",
            odds=2.5,
            result_status=s,
            unit_profit=u,
        )
        for i, s, u in [(1, "WON", 1.5), (2, "PENDING", None), (3, "VOID", 0.0)]
    ]
    facts = {str(i): dict(a=i, b=8, probability=0.6, overall=[1500] * 4) for i in (1, 2, 3)}
    x = dict(picks=picks, post_dev_picks=[], facts=facts)
    y = dict(
        x,
        facts={
            **facts,
            "1": dict(facts["1"], a=8, b=1, probability=0.4),
            "3": dict(a=3, b=8, reason="missing v2", overall=[1500] * 4),
        },
    )
    report = compare_book(x, y, receipt)
    assert report["direct"] == dict(picks=3, unresolved=1, booked_u=1.5, hypothetical_skip_delta_u=-1.5)
    assert report["a_probability"]["n"] == 2 and report["a_changed"]["picks"] == 0
    with pytest.raises(ValueError, match="book differs"):
        compare_book(x, dict(y, picks=picks[:1]), receipt)


def synthetic():
    dates = ["2025-01-01", "2025-12-18", "2025-12-19", "2026-01-01", "2026-01-15", "2026-02-01", "2026-11-30"]
    rng = np.random.default_rng(146)
    rows = []
    for i, d in enumerate(dates):
        for j in range(300):
            vals = {k: format(rng.normal(), ".7g") for k in build.RAW}
            vals["z_serve_first"] = "" if j % 3 == 0 else vals["z_serve_first"]
            rows.append(
                dict(
                    vals,
                    match_id=i * 1000 + j + 1,
                    date=d,
                    y=int(rng.random() < 0.5),
                    tour="ATP",
                    surface="hard",
                    tier="CHALLENGER",
                    has_v2="1",
                    subject_id="1",
                    other_id="2",
                )
            )
    return rows


def save(folder, rows, extra=()):
    folder.mkdir(exist_ok=True)
    path = folder / "table.csv"
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, build.FIELDS + ["subject_id", "other_id", "has_v2", *extra])
        w.writeheader()
        w.writerows(rows)
    build.write_json(
        folder / "build.json", dict(rows=len(rows), dev_end=build.DEV.isoformat(), sha256=sha(path))
    )
    return path


@pytest.fixture
def old_model(monkeypatch):
    man = build.MAN
    model = {
        **man,
        "trees": [{"leaf_value": 0.0}] * man["rounds"],
        "diff": {c: c not in build.ml_alone.CONTEXT for c in man["columns"]},
    }
    monkeypatch.setattr(build.ml_alone, "load", lambda: (model, None))


def test_row_diff_counts_actual_features_and_identity(tmp_path, old_model):
    rows = synthetic()[:5]
    x = save(tmp_path / "before", rows)
    new = [dict(r) for r in rows[1:]]
    new[0]["z_serve_first"] = ""  # a real raw input becomes missing
    new[1]["subject_id"] = "3"  # same numeric features, incomparable subject
    new.append(dict(rows[0], match_id=999))
    report = compare_tables(x, save(tmp_path / "after", new), tmp_path, frozen_inputs=[x])
    assert report["before_only"] == report["after_only"] == 1
    assert report["paired"] == 4 and report["changed_inputs"] == 1 and report["changed_fraction"] == 0.25
    assert report["paired_A"]["n"] == 3
    assert report["original_freeze"] == dict(
        rows=5, not_in_both_rebuilds=1, paired=4, changed_inputs=1, old_inputs_match_before_repair=1
    )


@pytest.mark.parametrize("bad", ["odds", "duplicate", "holdout"])
def test_pack_rejects_unfit_inputs(tmp_path, bad, monkeypatch):
    monkeypatch.setattr(build, "require_historical_availability", lambda: None)
    rows = synthetic()[:5]
    if bad == "duplicate":
        rows.append(rows[0])
    if bad == "holdout":
        rows[0]["date"] = "2026-12-01"
    table = save(tmp_path, rows, ["odds"] if bad == "odds" else ())
    with pytest.raises(ValueError):
        pack(table, tmp_path / "job")
    assert not (tmp_path / "job").exists()


def test_pack_worker_judge_and_retry(tmp_path, old_model, monkeypatch):
    monkeypatch.setattr(build, "require_historical_availability", lambda: None)
    rows = synthetic()
    job = tmp_path / "job"
    table = save(tmp_path, rows)
    pack(table, job)
    pack(table, job)
    script = job / "refreeze.py"
    worker = load(script, "generated_refreeze")
    output = tmp_path / "result"
    worker.refreeze(job, output)
    judge = load(HERE / "judge.py", "december_judge").judge
    result = judge(table, job / "seal.json", output)
    assert result["annual"]["last_training_day"] == "2025-12-18"
    assert result["annual"]["train_rows"] == 600
    assert result["eligible"] == 1200
    assert result["frozen_max_logit_gap"] <= freeze.TOL_PY
    assert set(result["stats"]) == {"daily", "annual", "daily_shrink", "annual_shrink"}
    receipt = json.loads((output / "receipt.json").read_text())
    receipt["years"]["2026"]["last_training_day"] = "2025-12-19"
    build.write_json(output / "receipt.json", receipt)
    with pytest.raises(ValueError, match="annual training"):
        judge(table, job / "seal.json", output)
    pred = output / "predictions.csv"
    pred.write_text(pred.read_text().splitlines()[0] + "\n")
    with pytest.raises(ValueError, match="fingerprint"):
        judge(table, job / "seal.json", output)


def test_upcoming_exact_instants_missing_kickoff_and_retry(tmp_path, monkeypatch):
    import impact

    src = tmp_path / "week.db"
    with sqlite3.connect(src) as c:
        c.execute("create table players(id integer primary key,name)")
        c.executemany("insert into players values(?,?)", [(1, "one"), (2, "two")])
        c.execute(
            "create table matches(id integer primary key,provider_match_id,match_date,player_a_id,player_b_id,start_time_utc,fixture_status)"
        )
        for i, (start, status) in enumerate(
            [
                ("2026-12-29T00:41:38Z", "ACTIVE"),
                ("2026-12-29T00:41:39Z", "ACTIVE"),
                ("2027-01-05T00:41:38Z", "ACTIVE"),
                ("2027-01-05T00:41:39Z", "ACTIVE"),
                (None, "ACTIVE"),
                ("2026-12-30T12:00:00Z", "DISPUTED"),
            ]
        ):
            c.execute(
                "insert into matches values(?,?,?,?,?,?,?)",
                (i, str(i), (start or "2026-12-30")[:10], 1, 2, start, status),
            )

    class Connection:
        raw = type("Raw", (), {"close": lambda self: None})()

    monkeypatch.setattr(
        impact, "fixture_scorer", lambda *args: (Connection(), lambda *_: dict(a=1, b=2, probability=0.5))
    )
    path = tmp_path / "future.json"
    impact.upcoming(src, "2026-12-29T00:41:39Z", path)
    saved = path.read_bytes()
    impact.upcoming(src, "2026-12-29T00:41:39Z", path)
    assert saved == path.read_bytes()
    r = json.loads(saved)
    assert [x["match_id"] for x in r["matches"]] == [1, 2] and r["missing_start"] == [4]
    assert impact.future_pairs(r, r)["paired_A"]["changed"] == 0
    with pytest.raises(ValueError, match="different seven-day windows"):
        impact.future_pairs(r, dict(r, as_of="2026-12-30"))


def test_sealed_accounting_unknown_settlement_and_changed_book():
    from impact import book_totals

    rows = [
        dict(id=1, unit_profit=-1.0, receipt_exposed=True),
        dict(id=2, unit_profit=None, receipt_exposed=True),
    ]
    assert book_totals(rows, rows)["receipt_exposed"] == dict(
        picks=2, unresolved=1, booked_u=-1.0, hypothetical_skip_delta_u=1.0
    )
    with pytest.raises(ValueError, match="accounting entry changed"):
        book_totals(rows, [dict(rows[0], unit_profit=2.0), rows[1]])


def test_cross_source_result_conflict_at_tournament_start():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.execute("""create table player_match_history(id integer primary key,provider_match_id,canonical_event_key,
        player_id,opponent_id,match_date,tour,surface,tournament_level,tournament_external_id,round,format,won,source_provider,history_status)""")
    for i, day, a, b, source in [
        (1, "2026-06-01", 20, 21, "jeff_sackmann"),
        (3, "2026-06-01", 30, 31, "tennismylife_history"),
        (5, "2026-06-06", 21, 20, "tennismylife_history"),
    ]:
        for offset, (me, them, won) in enumerate([(a, b, 1), (b, a, 0)]):
            c.execute(
                "insert into player_match_history values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    i + offset,
                    str(i),
                    str(i),
                    me,
                    them,
                    day,
                    "ATP",
                    "hard",
                    "CHALLENGER",
                    "event",
                    "QF",
                    "BO3",
                    won,
                    source,
                    "ACTIVE",
                ),
            )
    pairs = list(build.target_pairs(c, "2026-11-30"))
    assert [p[0]["id"] for p, _ in pairs] == [3]


def test_reused_event_id_is_not_backdated():
    c = sqlite3.connect(':memory:')
    c.execute('create table player_match_history(id,match_date,source_provider,tournament_external_id,player_id,opponent_id,tour,won,history_status)')
    c.executemany('insert into player_match_history values(?,?,?,?,?,?,?,?,?)', [
        (1, '2026-01-26', 'jeff_sackmann', '2971', 1, 2, 'ATP', 1, 'ACTIVE'),
        (2, '2026-09-21', 'jeff_sackmann', '2971', 3, 4, 'ATP', 1, 'ACTIVE')])
    starts, _ = build.tournament_dates(c, '2026-11-30')
    assert 1 not in starts and 2 not in starts


def test_unverified_historical_availability_blocks_judgment(tmp_path):
    judge = load(HERE / "judge.py", "refreeze_judge")
    with pytest.raises(ValueError, match='availability'):
        judge.judge(tmp_path / 'table', tmp_path / 'seal', tmp_path / 'result')


def test_normalized_date_rechecks_13_day_exclusion():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.execute("""create table player_match_history(id integer primary key,provider_match_id,canonical_event_key,
        player_id,opponent_id,match_date,tour,surface,tournament_level,tournament_external_id,round,format,won,source_provider,history_status)""")
    for i, a, b, day, event in [(1, 1, 2, '2026-01-01', 'a'), (3, 3, 4, '2026-01-14', 'b'), (5, 1, 2, '2026-01-20', 'b'), (7, 5, 6, '2026-02-04', 'c')]:
        for offset, (x, y, won) in enumerate(((a, b, 1), (b, a, 0))):
            c.execute('insert into player_match_history values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                      (i + offset, str(i), str(i), x, y, day, 'ATP', 'hard', 'CHALLENGER', event, 'QF', 'BO3', won, 'jeff_sackmann', 'ACTIVE'))
    def result():
        return [p[0]['id'] for p, _ in build.target_pairs(c, '2026-11-30')]
    assert result() == result() == [1, 3, 7]


def test_unverified_availability_blocks_pack_and_retry(tmp_path):
    for _ in range(2):
        with pytest.raises(ValueError, match='availability'):
            pack(tmp_path / 'table.csv', tmp_path / 'job')
    assert not (tmp_path / 'job').exists()


def test_remote_reads_float_with_round_trip():
    import inspect
    remote = load(HERE / 'remote.py', 'refreeze_remote')
    assert 'float_precision="round_trip"' in inspect.getsource(remote.refreeze)


@pytest.mark.parametrize('existing', ['sealed', 'partial', 'empty'])
def test_build_never_overwrites_existing_evidence(tmp_path, monkeypatch, existing):
    out = tmp_path / 'after'
    out.mkdir()
    table = out / 'table.csv'
    if existing != 'empty':
        table.write_text('sealed old evidence')
    if existing == 'sealed':
        (out / 'build.json').write_text('old metadata')

    class Conn:
        raw = None
        def prepare_indexes(self):
            pass

    class Reader:
        def __init__(self, conn):
            pass
        def select(self):
            pass

    monkeypatch.setattr(build, 'ResearchDB', lambda db: Conn())
    monkeypatch.setattr(build.official, 'patch', lambda conn: None)
    monkeypatch.setattr(build, 'RankingReader', Reader)
    monkeypatch.setattr(build, 'target_pairs', lambda conn, end: iter([(None, {})]))
    monkeypatch.setattr(build, 'training_record', lambda *args: {
        **{k: '' for k in build.FIELDS}, 'subject_id': 1, 'other_id': 2, 'has_v2': 1
    })
    with pytest.raises(FileExistsError):
        build.make_table(tmp_path / 'snapshot.db', out)
    if existing != 'empty':
        assert table.read_text() == 'sealed old evidence'
    if existing == 'sealed':
        assert (out / 'build.json').read_text() == 'old metadata'


def test_build_new_directory_and_reject_rerun(tmp_path, monkeypatch):
    class Conn:
        raw = sqlite3.connect(':memory:')
        def prepare_indexes(self):
            pass

    class Reader:
        def __init__(self, conn):
            pass
        def select(self):
            pass

    monkeypatch.setattr(build, 'ResearchDB', lambda db: Conn())
    monkeypatch.setattr(build.official, 'patch', lambda conn: None)
    monkeypatch.setattr(build, 'RankingReader', Reader)
    monkeypatch.setattr(build, 'target_pairs', lambda conn, end: iter([(None, {})]))
    monkeypatch.setattr(build, 'training_record', lambda *args: {
        **{k: '' for k in build.FIELDS}, 'subject_id': 1, 'other_id': 2, 'has_v2': 1
    })
    out = tmp_path / 'new'
    build.make_table(tmp_path / 'snapshot.db', out)
    original = (out / 'table.csv').read_bytes()
    assert json.loads((out / 'build.json').read_text())['rows'] == 1
    with pytest.raises(FileExistsError):
        build.make_table(tmp_path / 'snapshot.db', out)
    assert (out / 'table.csv').read_bytes() == original
