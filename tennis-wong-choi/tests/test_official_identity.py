import pytest

from conftest import configure_test_db
from tennis_wc.sources import ingest_rankings as ranks
from tennis_wc.sources.entity_mapping import get_or_create_player
from tennis_wc.sources.identity import ensure_identity_schema
from tennis_wc.store.db import get_connection
from tennis_wc.store.migrations import init_db


@pytest.fixture
def db(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    init_db()
    with get_connection() as c:
        ensure_identity_schema(c)
    return get_connection


def publish(monkeypatch, name, tour="WTA", key="wta:123", day="2026-10-29", numeric=123):
    from types import SimpleNamespace
    raw = {"source": "wta_ranked_players_api", "source_ranking_date": day, "player_id": numeric}
    row = dict(player_name=name, player_id=key, ranking_date=day, tour=tour, rank=10, raw=raw)
    monkeypatch.setattr(ranks, "get_tennis_provider", lambda: SimpleNamespace(
        provider_name="composite", fetch_rankings=lambda *_: [row]))
    return ranks.ingest_rankings(tour, day)


def test_unknown_does_not_erase_known_tour(db):
    pid = get_or_create_player("feed", "one", "Taylor Fritz", "ATP", 0)
    get_or_create_player("feed", "one", "Taylor Fritz", "UNKNOWN", 0)
    with db() as c:
        assert c.execute("SELECT tour FROM players WHERE id=?", (pid,)).fetchone()[0] == "ATP"


@pytest.mark.parametrize("blocked", [None, "opposite", "missing_id", "surname_only"])
def test_tour_correction_requires_official_identity(db, monkeypatch, blocked):
    pid = get_or_create_player("composite", "wta:123", "Lea Nilsson", "ATP", 0)
    if blocked == "opposite":
        with db() as c:
            c.execute("INSERT INTO rankings_history(player_id,ranking_date,tour,rank,source_provider,raw_response_id,created_at) "
                      "VALUES (?,'2026-10-28','ATP',11,'atp_official_numeric_pdf',0,'old')", (pid,))
    if blocked:
        with pytest.raises(ranks.RankingIdentityHoldError):
            publish(monkeypatch, "Another Nilsson" if blocked == "surname_only" else "Lea Nilsson",
                    numeric=None if blocked == "missing_id" else 123)
    else:
        for _ in range(2):
            assert publish(monkeypatch, "Lea Nilsson") == 1
    with db() as c:
        assert tuple(c.execute("SELECT name,tour FROM players WHERE id=?", (pid,)).fetchone()) == (
            "Lea Nilsson", "ATP" if blocked else "WTA")


def test_numeric_rename_preserves_alias_across_retry_and_older_publication(db, monkeypatch):
    pid = get_or_create_player("composite", "wta:123", "Ayla Aksu", "WTA", 0)
    publish(monkeypatch, "Ayla Aksu", day="2026-10-27")
    for _ in range(2):
        assert publish(monkeypatch, "Ayla Aksu Kahraman") == 1
    try:
        publish(monkeypatch, "Ayla Aksu", day="2026-10-28")
    except ranks.RankingIdentityHoldError:
        pass
    with db() as c:
        assert c.execute("SELECT name FROM players WHERE id=?", (pid,)).fetchone()[0] == "Ayla Aksu Kahraman"
        assert c.execute("SELECT canonical_player_id FROM player_aliases WHERE alias_norm='ayla aksu'").fetchone()[0] == pid


def test_existing_other_full_name_cannot_overwrite_shorter_identity(db):
    from tennis_wc.sources.entity_mapping import PlayerIdentityConflict
    first = get_or_create_player("feed", "one", "Joao Silva", "ATP", 0)
    get_or_create_player("feed", "two", "Joao Lucas Reis Da Silva", "ATP", 0)
    with pytest.raises(PlayerIdentityConflict):
        get_or_create_player("feed", "one", "Joao Lucas Reis Da Silva", "ATP", 0)
    with db() as c:
        assert c.execute("SELECT name FROM players WHERE id=?", (first,)).fetchone()[0] == "Joao Silva"


def test_merge_planner_respects_separate_official_entries(db):
    from tennis_wc.sources.identity import plan_merges
    ids = {get_or_create_player("composite", key, name, "ATP", 0) for key, name in (
        ("atp_pdf:joao-silva", "Joao Silva"), ("atp_pdf:joao-lucas-reis-da-silva", "Joao Lucas Reis Da Silva"))}
    with db() as c:
        assert not any(ids.issubset({p.canonical_id, *p.duplicate_ids}) for p in plan_merges(c))


def test_merge_tour_keeps_official_publication_over_old_nonofficial_majority(db):
    from tennis_wc.sources.identity import ranking_tour
    pid = get_or_create_player("feed", "one", "Lea Nilsson", "WTA", 0)
    with db() as c:
        for i, (tour, source) in enumerate([("ATP", "legacy")] * 5 + [("WTA", "wta_ranked_players_api")]):
            c.execute("INSERT INTO rankings_history(player_id,ranking_date,tour,rank,source_provider,raw_response_id,created_at) "
                      "VALUES (?,?,?,20,?,0,'old')", (pid, f"2026-10-{i+10}", tour, source))
        assert ranking_tour(c, pid) == "WTA"


def test_published_name_cannot_be_enlarged_by_recycled_key(db):
    from tennis_wc.sources.entity_mapping import PlayerIdentityConflict
    pid = get_or_create_player("composite", "atp_pdf:joao-silva", "Joao Silva", "ATP", 0)
    get_or_create_player("history", "actor", "Joao Silva", "ATP", 0)
    with pytest.raises(PlayerIdentityConflict):
        get_or_create_player("history", "actor", "Joao Lucas Reis Da Silva", "ATP", 0)
    with db() as c:
        assert c.execute("SELECT name FROM players WHERE id=?", (pid,)).fetchone()[0] == "Joao Silva"


def test_embedded_player_without_tour_keeps_verified_wta(db):
    from tennis_wc.sources.ingest_matches import _ensure_player
    pid = get_or_create_player("feed", "one", "Lea Nilsson", "WTA", 0)
    assert _ensure_player("feed", "one", 0, {"name":"Lea Nilsson"}) == pid


def test_regular_source_can_reuse_previous_official_name(db, monkeypatch):
    pid = get_or_create_player("other", "original", "Ayla Aksu", "WTA", 0)
    publish(monkeypatch, "Ayla Aksu", day="2026-10-27")
    publish(monkeypatch, "Ayla Aksu Kahraman")
    assert get_or_create_player("other", "original", "Ayla Aksu", "WTA", 0) == pid
    assert get_or_create_player("newfeed", "new", "Ayla Aksu", "WTA", 0) == pid


def test_second_numeric_id_in_a_later_issue_is_not_same_person(db, monkeypatch):
    publish(monkeypatch, "Lea Nilsson", day="2026-10-27")
    with pytest.raises(ranks.RankingIdentityHoldError):
        publish(monkeypatch, "Lea Nilsson", key="wta:456", numeric=456)
    with db() as c:
        assert c.execute("SELECT COUNT(*) FROM provider_entities").fetchone()[0] == 1


def test_conflicting_merged_given_name_is_held_despite_same_wta_number(db, monkeypatch):
    pid = get_or_create_player("composite", "wta:123", "Sunam Jeong", "WTA", 0)
    publish(monkeypatch, "Sunam Jeong", day="2026-10-27")
    with db() as c:
        child = c.execute("INSERT INTO players(name,tour,source_provider,created_at,updated_at,canonical_player_id) "
                          "VALUES ('Hyojoo Jeong','WTA','old','old','old',?)", (pid,)).lastrowid
        c.execute("UPDATE provider_entities SET internal_entity_id=? WHERE provider_entity_id='wta:123'", (child,))
        c.execute("INSERT INTO player_merge_log(canonical_player_id,canonical_name,duplicate_id,duplicate_name,merged_at) "
                  "VALUES (?,'Sunam Jeong',?,'Sunam Jeong','2026-10-26')", (pid,child))
        c.execute("INSERT INTO player_aliases(alias_norm,canonical_player_id,source) VALUES ('sunam jeong',?,'merge')", (pid,))
    with pytest.raises(ranks.RankingIdentityHoldError):
        publish(monkeypatch, "Hyojoo Jeong")
    with db() as c:
        assert c.execute("SELECT name FROM players WHERE id=?", (pid,)).fetchone()[0] == "Sunam Jeong"
        assert c.execute("SELECT COUNT(*) FROM rankings_history").fetchone()[0] == 1


def test_correction_does_not_authorize_unverified_merge_pointer(db, monkeypatch):
    pid = get_or_create_player("composite", "wta:123", "Lea Nilsson", "WTA", 0)
    with db() as c:
        target = c.execute("INSERT INTO players(name,tour,source_provider,created_at,updated_at) "
                           "VALUES ('Lea Nilsson','ATP','old','old','old')").lastrowid
        c.execute("UPDATE players SET canonical_player_id=? WHERE id=?", (target,pid))
    with pytest.raises(ranks.RankingIdentityHoldError):
        publish(monkeypatch, "Lea Nilsson")
    with db() as c:
        assert c.execute("SELECT tour FROM players WHERE id=?", (target,)).fetchone()[0] == "ATP"


def test_cached_old_tour_cannot_write_a_rank_after_correction(db):
    pid = get_or_create_player("feed", "one", "Lea Nilsson", "WTA", 0, current_rank=40)
    ranks._refresh_current_ranks_from_cached_rows([
        {"internal_player_id":pid, "player_name":"Lea Nilsson", "tour":"ATP", "rank":808}])
    with db() as c:
        assert c.execute("SELECT current_rank FROM players WHERE id=?", (pid,)).fetchone()[0] == 40


def test_replayed_older_source_does_not_become_latest_official_list(db, monkeypatch):
    from tennis_wc.sources.official_identity import latest_publication
    from tennis_wc.store.ranking_reads import RankingReader
    publish(monkeypatch, "Lea Nilsson", day="2026-10-29")
    publish(monkeypatch, "Lea Nilsson", day="2026-10-27")
    with db() as c:
        reader = RankingReader(c)
        assert latest_publication(c, reader, "WTA", "2026-10-30")[2][0]["ranking_date"] == "2026-10-29"
        assert latest_publication(c, reader, "WTA", "2026-10-28")[2][0]["ranking_date"] == "2026-10-27"


def test_stale_source_label_on_correctly_named_player_still_holds(db):
    from tennis_wc.sources.entity_mapping import PlayerIdentityConflict
    pid = get_or_create_player("history", "S0TM", "Toby Samuel", "ATP", 0)
    with db() as c:
        c.execute("UPDATE provider_entities SET entity_name='Inaki Montes-De La Torre'")
    with pytest.raises(PlayerIdentityConflict):
        get_or_create_player("history", "S0TM", "Toby Samuel", "ATP", 0, current_rank=1)
    with db() as c:
        assert c.execute("SELECT current_rank FROM players WHERE id=?", (pid,)).fetchone()[0] is None


def test_invalid_old_issue_cannot_prove_a_numeric_rename(db, monkeypatch):
    import json
    pid = get_or_create_player("composite", "wta:123", "Ayla Aksu", "WTA", 0)
    publish(monkeypatch, "Ayla Aksu", day="2026-10-27")
    with db() as c:
        rid, text = c.execute("SELECT id,response_json FROM raw_api_responses WHERE endpoint='/rankings'").fetchone()
        rows = json.loads(text)
        rows[0]["raw"]["source_ranking_date"] = "2026-10-28"
        c.execute("UPDATE raw_api_responses SET response_json=? WHERE id=?", (json.dumps(rows),rid))
    with pytest.raises(ranks.RankingIdentityHoldError):
        publish(monkeypatch, "Ayla Aksu Kahraman")
    with db() as c:
        assert c.execute("SELECT name FROM players WHERE id=?", (pid,)).fetchone()[0] == "Ayla Aksu"


def test_rename_preflight_holds_if_old_alias_belongs_to_someone_else(db, monkeypatch):
    import json
    from tennis_wc.store.ranking_reads import RankingReader
    publish(monkeypatch, "Ayla Aksu", day="2026-10-27")
    other = get_or_create_player("feed", "other", "Other Person", "WTA", 0)
    with db() as c:
        c.execute("INSERT INTO player_aliases(alias_norm,canonical_player_id,source) VALUES ('ayla aksu',?,'merge')", (other,))
    with pytest.raises(ranks.RankingIdentityHoldError):
        publish(monkeypatch, "Ayla Aksu Kahraman")
    with db() as c:
        rid, text = c.execute("SELECT id,response_json FROM raw_api_responses WHERE endpoint='/rankings' ORDER BY id DESC LIMIT 1").fetchone()
        assert 0 in ranks.ranking_holds(c, "composite", json.loads(text), RankingReader(c), rid)


@pytest.mark.parametrize("captured,accepted", [("2026-10-28T07:00:00Z",True), ("2026-10-29T07:00:00Z",False)])
def test_legacy_numeric_name_observed_before_new_publication(db, monkeypatch, captured, accepted):
    import json
    publish(monkeypatch, "Maria Kalyakina", day="2026-10-27")
    with db() as c:
        rid, text = c.execute("SELECT id,response_json FROM raw_api_responses WHERE endpoint='/rankings'").fetchone()
        rows = json.loads(text)
        rows[0]["raw"].pop("source_ranking_date")
        c.execute("UPDATE raw_api_responses SET fetched_at=?,response_json=? WHERE id=?", (captured,json.dumps(rows),rid))
    if accepted:
        assert publish(monkeypatch, "Maria Pankratova") == 1
        with db() as c:
            assert c.execute("SELECT source FROM player_aliases WHERE alias_norm='maria kalyakina'").fetchone()[0] == "official_ranking"
    else:
        with pytest.raises(ranks.RankingIdentityHoldError):
            publish(monkeypatch, "Maria Pankratova")


def test_stale_provider_already_showing_long_name_cannot_overwrite_official_short_name(db):
    from tennis_wc.sources.entity_mapping import PlayerIdentityConflict
    pid = get_or_create_player("composite", "atp_pdf:joao-silva", "Joao Silva", "ATP", 0)
    get_or_create_player("feed", "actor", "Joao Silva", "ATP", 0)
    with db() as c:
        c.execute("UPDATE provider_entities SET entity_name='Joao Lucas Reis Da Silva' WHERE provider_name='feed'")
    with pytest.raises(PlayerIdentityConflict):
        get_or_create_player("feed","actor","Joao Lucas Reis Da Silva","ATP",0)
    with db() as c:
        assert c.execute("SELECT name FROM players WHERE id=?", (pid,)).fetchone()[0] == "Joao Silva"


def test_two_distinct_official_numbers_block_same_name_merge_and_rename(db, monkeypatch):
    from tennis_wc.sources.identity import plan_merges
    pid = get_or_create_player("composite","wta:123","Ayla Aksu","WTA",0)
    publish(monkeypatch,"Ayla Aksu",day="2026-10-27")
    other = get_or_create_player("composite","wta:456","Ayla Aksu Kahraman","WTA",0)
    with pytest.raises(ranks.RankingIdentityHoldError):
        publish(monkeypatch,"Ayla Aksu Kahraman")
    with db() as c:
        c.execute("UPDATE players SET name='Ayla Aksu' WHERE id=?", (other,))
        assert not any({pid,other} <= {p.canonical_id,*p.duplicate_ids} for p in plan_merges(c))


def test_regular_duplicate_merge_preserves_certified_old_name(db, monkeypatch):
    from tennis_wc.sources.identity import MergePlan, apply_merges
    pid = get_or_create_player("composite","wta:123","Ayla Aksu","WTA",0)
    publish(monkeypatch,"Ayla Aksu",day="2026-10-27")
    publish(monkeypatch,"Ayla Aksu Kahraman")
    with db() as c:
        other = c.execute("INSERT INTO players(name,tour,source_provider,created_at,updated_at) "
                          "VALUES ('Ayla Aksu','WTA','legacy','old','old')").lastrowid
        apply_merges(c,[MergePlan(pid,"Ayla Aksu Kahraman",[other])])
        assert tuple(c.execute("SELECT canonical_player_id,source FROM player_aliases WHERE alias_norm='ayla aksu'").fetchone()) == (pid,"official_ranking")


def test_replaying_an_older_issue_or_cache_keeps_the_current_official_rank(db, monkeypatch):
    from types import SimpleNamespace
    pid = get_or_create_player("composite","wta:123","Lea Nilsson","WTA",0)
    for day, rank in [("2026-10-29",10),("2026-10-27",77)]:
        row = dict(player_name="Lea Nilsson",player_id="wta:123",tour="WTA",ranking_date=day,rank=rank,
                   raw=dict(source="wta_ranked_players_api",player_id=123,source_ranking_date=day))
        monkeypatch.setattr(ranks, "get_tennis_provider", lambda: SimpleNamespace(
            provider_name="composite", fetch_rankings=lambda *_: [row]))
        assert ranks.ingest_rankings("WTA", day) == 1
    ranks._refresh_current_ranks_from_cached_rows([dict(internal_player_id=pid,player_name="Lea Nilsson",
                                                       tour="WTA",ranking_date="2026-10-27",rank=77)])
    with db() as c:
        assert c.execute("SELECT current_rank FROM players WHERE id=?", (pid,)).fetchone()[0] == 10
        assert [r[0] for r in c.execute("SELECT rank FROM rankings_history ORDER BY ranking_date")] == [77,10]


def test_unknown_tour_with_opposing_official_evidence_cannot_take_a_wta_rank(db, monkeypatch):
    pid = get_or_create_player("composite","wta:123","Lea Nilsson","UNKNOWN",0)
    with db() as c:
        c.execute("INSERT INTO rankings_history(player_id,ranking_date,tour,rank,source_provider,raw_response_id,created_at) "
                  "VALUES (?,'2026-10-28','ATP',11,'atp_official_numeric_pdf',0,'old')", (pid,))
    with pytest.raises(ranks.RankingIdentityHoldError):
        publish(monkeypatch,"Lea Nilsson")


def test_normal_full_name_does_not_override_a_contradictory_official_number(db, monkeypatch):
    publish(monkeypatch,"Lea Nilsson",day="2026-10-27")
    with pytest.raises(ranks.RankingIdentityHoldError):
        publish(monkeypatch,"Lea Nilsson",numeric=456)
    with db() as c:
        assert c.execute("SELECT COUNT(*) FROM rankings_history").fetchone()[0] == 1


@pytest.mark.parametrize("feed", ["season","history"])
def test_history_rebuild_cannot_replace_a_later_official_rank(db, monkeypatch, feed):
    from types import SimpleNamespace
    from tennis_wc.sources import ingest_matches, ingest_sackmann
    publish(monkeypatch,"Lea Nilsson",day="2026-10-29")
    if feed == "season":
        row = dict(tourney_date="20261029",tourney_id="2026-test",match_num="1",round="R32",winner_id="A",
                   winner_name="Lea Nilsson",winner_rank="700",loser_id="B",loser_name="Other Player")
        result = ingest_sackmann._ingest_rows("WTA",[row],raw_id=0)
        assert result["matches"] == 1
    else:
        row = dict(tour="WTA",match_date="2026-10-28",tournament_id="2026-test",id="1",round="R32",
                   won=True,player_id="A",player_name="Lea Nilsson",player_current_rank=700,
                   opponent_id="B",opponent_name="Other Player")
        monkeypatch.setattr(ingest_matches,"get_tennis_provider",lambda: SimpleNamespace(
            provider_name="history",fetch_historical_matches=lambda *_:[row]))
        assert ingest_matches.ingest_historical_matches("2026-10-28","2026-10-28") == 1
    with db() as c:
        assert c.execute("SELECT current_rank FROM players WHERE name='Lea Nilsson'").fetchone()[0] == 10
