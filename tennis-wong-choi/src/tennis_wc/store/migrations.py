from __future__ import annotations

from tennis_wc.store.db import get_connection


SCHEMA = """
CREATE TABLE IF NOT EXISTS raw_api_responses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider_name TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    request_url_hash TEXT NOT NULL,
    request_params_json TEXT NOT NULL,
    response_json TEXT NOT NULL,
    status_code INTEGER NOT NULL,
    fetched_at TEXT NOT NULL,
    entity_type TEXT,
    entity_external_id TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS provider_entities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider_name TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    provider_entity_id TEXT NOT NULL,
    internal_entity_id INTEGER NOT NULL,
    entity_name TEXT NOT NULL,
    confidence_score REAL NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(provider_name, entity_type, provider_entity_id)
);

CREATE TABLE IF NOT EXISTS players (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    tour TEXT NOT NULL,
    current_rank INTEGER,
    overall_elo REAL,
    surface_elo_json TEXT,
    source_provider TEXT NOT NULL,
    raw_response_id INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_players_lower_name_tour
ON players(lower(trim(name)), tour);

CREATE TABLE IF NOT EXISTS tournaments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    tour TEXT NOT NULL,
    external_id TEXT NOT NULL,
    source_provider TEXT NOT NULL,
    raw_response_id INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(source_provider, external_id)
);

CREATE TABLE IF NOT EXISTS matches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider_match_id TEXT NOT NULL,
    market_event_id TEXT,
    tour TEXT NOT NULL,
    match_date TEXT NOT NULL,
    tournament_id INTEGER NOT NULL,
    player_a_id INTEGER NOT NULL,
    player_b_id INTEGER NOT NULL,
    round TEXT NOT NULL,
    source_provider TEXT NOT NULL,
    raw_response_id INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(source_provider, provider_match_id)
);

CREATE TABLE IF NOT EXISTS odds_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL,
    match_id INTEGER,
    bookmaker TEXT NOT NULL,
    market TEXT NOT NULL,
    player_a_odds REAL NOT NULL,
    player_b_odds REAL NOT NULL,
    player_a_open_odds REAL,
    player_b_open_odds REAL,
    source_provider TEXT NOT NULL,
    raw_response_id INTEGER NOT NULL,
    fetched_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS market_odds_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL,
    match_id INTEGER,
    bookmaker TEXT NOT NULL,
    market_key TEXT NOT NULL,
    market_name TEXT NOT NULL,
    selection_name TEXT NOT NULL,
    selection_side TEXT,
    line REAL,
    odds REAL NOT NULL,
    source_provider TEXT NOT NULL,
    raw_response_id INTEGER NOT NULL,
    fetched_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS player_match_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider_match_id TEXT NOT NULL,
    player_id INTEGER NOT NULL,
    opponent_id INTEGER NOT NULL,
    tour TEXT NOT NULL,
    match_date TEXT NOT NULL,
    surface TEXT,
    tournament_external_id TEXT NOT NULL,
    tournament_level TEXT NOT NULL,
    round TEXT NOT NULL,
    format TEXT NOT NULL,
    won INTEGER NOT NULL,
    opponent_elo REAL,
    hold_rate REAL,
    break_rate REAL,
    ace_count REAL,
    service_games_played REAL,
    double_fault_count REAL,
    break_points_saved REAL,
    break_points_faced REAL,
    break_points_converted REAL,
    break_points_chances REAL,
    first_serve_points_won_pct REAL,
    second_serve_points_won_pct REAL,
    return_points_won_pct REAL,
    tiebreak_won INTEGER,
    deciding_set_won INTEGER,
    lost_first_set INTEGER,
    comeback_after_losing_first_set INTEGER,
    source_provider TEXT NOT NULL,
    raw_response_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(source_provider, provider_match_id, player_id)
);

CREATE TABLE IF NOT EXISTS rankings_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    player_id INTEGER NOT NULL,
    ranking_date TEXT NOT NULL,
    tour TEXT NOT NULL,
    rank INTEGER NOT NULL,
    ranking_points INTEGER,
    source_provider TEXT NOT NULL,
    raw_response_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(player_id, ranking_date, tour, source_provider)
);

CREATE INDEX IF NOT EXISTS idx_player_match_history_player_date
ON player_match_history(player_id, match_date);

CREATE INDEX IF NOT EXISTS idx_player_match_history_player_surface_date
ON player_match_history(player_id, surface, match_date);

CREATE INDEX IF NOT EXISTS idx_player_match_history_player_level_surface_date
ON player_match_history(player_id, tournament_level, surface, match_date);

CREATE INDEX IF NOT EXISTS idx_player_match_history_player_round_level_surface_date
ON player_match_history(player_id, round, tournament_level, surface, match_date);

CREATE INDEX IF NOT EXISTS idx_player_match_history_player_format_surface_date
ON player_match_history(player_id, format, surface, match_date);

CREATE INDEX IF NOT EXISTS idx_player_match_history_pair_date
ON player_match_history(player_id, opponent_id, match_date);

CREATE INDEX IF NOT EXISTS idx_rankings_history_player_date
ON rankings_history(player_id, ranking_date);

CREATE INDEX IF NOT EXISTS idx_market_odds_snapshots_match_market_selection
ON market_odds_snapshots(match_id, market_key, selection_name, line, id);

CREATE TABLE IF NOT EXISTS tournament_levels (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tournament_id INTEGER NOT NULL,
    tour TEXT NOT NULL,
    level TEXT NOT NULL,
    surface TEXT,
    indoor_outdoor TEXT,
    source_provider TEXT NOT NULL,
    raw_response_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    meta_changed_at TEXT,
    UNIQUE(tournament_id, tour, source_provider)
);

CREATE TABLE IF NOT EXISTS historical_fixture_surfaces (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tournament_id INTEGER NOT NULL,
    tour TEXT NOT NULL,
    season TEXT NOT NULL,
    match_date TEXT,
    competition_name TEXT,
    surface TEXT NOT NULL,
    raw_response_id INTEGER NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS player_opponent_rank_bucket_stats (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    player_id INTEGER NOT NULL,
    tour TEXT NOT NULL,
    surface TEXT,
    bucket TEXT NOT NULL,
    time_window TEXT NOT NULL,
    matches INTEGER NOT NULL,
    wins INTEGER NOT NULL,
    losses INTEGER NOT NULL,
    win_rate REAL,
    shrinked_win_rate REAL,
    avg_opponent_rank REAL,
    median_opponent_rank REAL,
    avg_opponent_elo REAL,
    source_match_count INTEGER NOT NULL,
    calculated_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(player_id, tour, surface, bucket, time_window)
);

CREATE TABLE IF NOT EXISTS player_tournament_level_stats (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    player_id INTEGER NOT NULL,
    tour TEXT NOT NULL,
    surface TEXT,
    tournament_level TEXT NOT NULL,
    time_window TEXT NOT NULL,
    matches INTEGER NOT NULL,
    wins INTEGER NOT NULL,
    losses INTEGER NOT NULL,
    win_rate REAL,
    shrinked_win_rate REAL,
    hold_rate REAL,
    break_rate REAL,
    first_serve_points_won_pct REAL,
    second_serve_points_won_pct REAL,
    return_points_won_pct REAL,
    tiebreak_win_rate REAL,
    deciding_set_win_rate REAL,
    avg_opponent_rank REAL,
    avg_opponent_elo REAL,
    calculated_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(player_id, tour, surface, tournament_level, time_window)
);

CREATE TABLE IF NOT EXISTS player_round_stats (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    player_id INTEGER NOT NULL,
    tour TEXT NOT NULL,
    surface TEXT,
    round TEXT NOT NULL,
    tournament_level TEXT,
    time_window TEXT NOT NULL,
    matches INTEGER NOT NULL,
    wins INTEGER NOT NULL,
    losses INTEGER NOT NULL,
    win_rate REAL,
    shrinked_win_rate REAL,
    avg_opponent_rank REAL,
    avg_opponent_elo REAL,
    tiebreak_win_rate REAL,
    deciding_set_win_rate REAL,
    calculated_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(player_id, tour, surface, round, tournament_level, time_window)
);

CREATE TABLE IF NOT EXISTS player_big_match_stats (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    player_id INTEGER NOT NULL,
    tour TEXT NOT NULL,
    surface TEXT,
    time_window TEXT NOT NULL,
    matches INTEGER NOT NULL,
    wins INTEGER NOT NULL,
    losses INTEGER NOT NULL,
    win_rate REAL,
    avg_opponent_rank REAL,
    avg_opponent_elo REAL,
    deciding_set_win_rate REAL,
    tiebreak_win_rate REAL,
    calculated_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(player_id, tour, surface, time_window)
);

CREATE TABLE IF NOT EXISTS player_bo_format_stats (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    player_id INTEGER NOT NULL,
    tour TEXT NOT NULL,
    surface TEXT,
    format TEXT NOT NULL,
    time_window TEXT NOT NULL,
    matches INTEGER NOT NULL,
    wins INTEGER NOT NULL,
    losses INTEGER NOT NULL,
    win_rate REAL,
    vs_top_50_matches INTEGER NOT NULL,
    vs_top_50_wins INTEGER NOT NULL,
    vs_top_50_win_rate REAL,
    deciding_set_matches INTEGER NOT NULL,
    deciding_set_wins INTEGER NOT NULL,
    deciding_set_win_rate REAL,
    comeback_after_losing_first_set_matches INTEGER NOT NULL,
    comeback_after_losing_first_set_wins INTEGER NOT NULL,
    comeback_after_losing_first_set_rate REAL,
    calculated_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(player_id, tour, surface, format, time_window)
);

CREATE TABLE IF NOT EXISTS feature_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id INTEGER NOT NULL,
    player_id INTEGER NOT NULL,
    feature_set_version TEXT NOT NULL,
    features_json TEXT NOT NULL,
    provenance_json TEXT NOT NULL,
    data_quality_score INTEGER NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_feature_snapshots_match_quality
ON feature_snapshots(match_id, data_quality_score);

CREATE TABLE IF NOT EXISTS predictions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id INTEGER NOT NULL,
    feature_set_version TEXT NOT NULL,
    selection_player_id INTEGER,
    selection_name TEXT,
    model_probability REAL,
    fair_odds REAL,
    current_market_odds REAL,
    market_implied_probability REAL,
    no_vig_market_probability REAL,
    edge REAL,
    minimum_acceptable_odds REAL,
    decision TEXT NOT NULL,
    stake_units REAL NOT NULL,
    confidence INTEGER NOT NULL,
    risk TEXT NOT NULL,
    pricing_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS market_predictions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id INTEGER NOT NULL,
    market_odds_snapshot_id INTEGER,
    market_key TEXT NOT NULL,
    market_name TEXT NOT NULL,
    selection_name TEXT NOT NULL,
    selection_side TEXT,
    line REAL,
    odds REAL NOT NULL,
    model_status TEXT NOT NULL,
    model_probability REAL,
    no_vig_market_probability REAL,
    edge REAL,
    minimum_acceptable_odds REAL,
    decision TEXT NOT NULL,
    banker_eligible INTEGER NOT NULL,
    confidence INTEGER NOT NULL,
    risk TEXT NOT NULL,
    reason TEXT,
    pricing_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS closing_odds_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id INTEGER NOT NULL,
    event_id TEXT,
    bookmaker TEXT NOT NULL,
    market TEXT NOT NULL,
    player_a_closing_odds REAL,
    player_b_closing_odds REAL,
    source_provider TEXT NOT NULL,
    raw_response_id INTEGER,
    fetched_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS match_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id INTEGER NOT NULL,
    winner_player_id INTEGER NOT NULL,
    score_json TEXT,
    source_provider TEXT NOT NULL,
    raw_response_id INTEGER,
    created_at TEXT NOT NULL,
    UNIQUE(match_id, source_provider)
);

CREATE TABLE IF NOT EXISTS bet_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    prediction_id INTEGER NOT NULL,
    match_id INTEGER NOT NULL,
    selection_player_id INTEGER,
    selection_name TEXT NOT NULL,
    market_key TEXT,
    market_name TEXT,
    tier TEXT,
    model_probability REAL,
    edge REAL,
    confidence INTEGER,
    odds_taken REAL NOT NULL,
    stake_units REAL NOT NULL,
    status TEXT NOT NULL,
    closing_odds REAL,
    clv REAL,
    profit_loss_units REAL,
    recorded_at TEXT NOT NULL,
    settled_at TEXT
);

CREATE TABLE IF NOT EXISTS clv_tracker (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recommendation_type TEXT NOT NULL,
    source_id INTEGER NOT NULL,
    match_id INTEGER NOT NULL,
    match_date TEXT NOT NULL,
    selection_name TEXT NOT NULL,
    selection_side TEXT,
    market_key TEXT NOT NULL,
    market_name TEXT NOT NULL,
    market_line REAL,
    tier TEXT NOT NULL,
    model_probability REAL,
    edge REAL,
    confidence INTEGER,
    odds_taken REAL NOT NULL,
    closing_odds REAL,
    clv REAL,
    result_status TEXT NOT NULL,
    profit_loss_units REAL,
    recorded_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(recommendation_type, source_id)
);

CREATE TABLE IF NOT EXISTS combo_tracker (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    combo_key TEXT NOT NULL,
    match_id INTEGER NOT NULL,
    match_date TEXT NOT NULL,
    match_label TEXT NOT NULL,
    tier TEXT NOT NULL,
    legs_json TEXT NOT NULL,
    combo_odds REAL NOT NULL,
    adjusted_confidence INTEGER,
    adjusted_edge REAL,
    stake_units REAL NOT NULL,
    result_status TEXT NOT NULL,
    profit_loss_units REAL,
    recorded_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    settled_at TEXT,
    UNIQUE(combo_key)
);

CREATE TABLE IF NOT EXISTS backtest_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    summary_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS prop_tracker (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    prop_key TEXT NOT NULL,
    match_id INTEGER NOT NULL,
    match_date TEXT NOT NULL,
    match_label TEXT NOT NULL,
    market_key TEXT NOT NULL,
    line REAL NOT NULL,
    selection TEXT NOT NULL,
    side TEXT NOT NULL DEFAULT 'over',
    prop_scope TEXT NOT NULL DEFAULT 'match',
    subject_player_id INTEGER,
    decimal_odds REAL NOT NULL,
    model_prob REAL,
    model_prob_raw REAL,
    temper_strength REAL,
    market_prob_fair REAL,
    blended_prob REAL,
    edge REAL,
    ev REAL,
    predicted_mean REAL,
    stake_units REAL NOT NULL,
    is_value INTEGER NOT NULL DEFAULT 0,
    result_status TEXT NOT NULL DEFAULT 'PENDING',
    actual_value REAL,
    profit_loss_units REAL,
    recorded_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    settled_at TEXT,
    UNIQUE(prop_key)
);

CREATE INDEX IF NOT EXISTS idx_prop_tracker_status_value
ON prop_tracker(result_status, is_value, stake_units);

CREATE TABLE IF NOT EXISTS prop_live_bets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    prop_id INTEGER NOT NULL UNIQUE,
    odds_taken REAL NOT NULL,
    stake_units REAL NOT NULL,
    unit_value_aud REAL NOT NULL,
    stake_aud REAL NOT NULL,
    currency TEXT NOT NULL DEFAULT 'AUD',
    placed_at TEXT NOT NULL,
    notes TEXT,
    recorded_at TEXT NOT NULL,
    FOREIGN KEY(prop_id) REFERENCES prop_tracker(id)
);

CREATE INDEX IF NOT EXISTS idx_prop_live_bets_placed
ON prop_live_bets(placed_at, prop_id);
"""


def init_db() -> None:
    from tennis_wc.select.featured import ensure_schema as ensure_featured

    with get_connection() as conn:
        conn.executescript(SCHEMA)
        _ensure_compat_columns(conn)
        ensure_featured(conn)


def _ensure_compat_columns(conn) -> None:
    surface_columns = {row["name"] for row in conn.execute("PRAGMA table_info(historical_fixture_surfaces)")}
    if "match_date" not in surface_columns:
        conn.execute("ALTER TABLE historical_fixture_surfaces ADD COLUMN match_date TEXT")
    if "competition_name" not in surface_columns:
        conn.execute("ALTER TABLE historical_fixture_surfaces ADD COLUMN competition_name TEXT")
    level_columns = {row["name"] for row in conn.execute("PRAGMA table_info(tournament_levels)")}
    if "meta_changed_at" not in level_columns:
        conn.execute("ALTER TABLE tournament_levels ADD COLUMN meta_changed_at TEXT")
    conn.execute("UPDATE tournament_levels SET meta_changed_at = COALESCE(updated_at, created_at) WHERE meta_changed_at IS NULL")
    history_columns = {row["name"] for row in conn.execute("PRAGMA table_info(player_match_history)").fetchall()}
    for name, ddl in {
        "ace_count": "ALTER TABLE player_match_history ADD COLUMN ace_count REAL",
        "service_games_played": (
            "ALTER TABLE player_match_history ADD COLUMN service_games_played REAL"
        ),
        "double_fault_count": "ALTER TABLE player_match_history ADD COLUMN double_fault_count REAL",
        "break_points_saved": "ALTER TABLE player_match_history ADD COLUMN break_points_saved REAL",
        "break_points_faced": "ALTER TABLE player_match_history ADD COLUMN break_points_faced REAL",
        "break_points_converted": "ALTER TABLE player_match_history ADD COLUMN break_points_converted REAL",
        "break_points_chances": "ALTER TABLE player_match_history ADD COLUMN break_points_chances REAL",
    }.items():
        if name not in history_columns:
            conn.execute(ddl)
    from tennis_wc.store.history_observations import ensure_history_schema
    ensure_history_schema(conn)
    result_columns = {row["name"] for row in conn.execute("PRAGMA table_info(match_results)").fetchall()}
    if "score_json" not in result_columns:
        conn.execute("ALTER TABLE match_results ADD COLUMN score_json TEXT")
    match_cols = {row["name"] for row in conn.execute("PRAGMA table_info(matches)").fetchall()}
    if match_cols and "start_time_utc" not in match_cols:
        # The provider has always sent it -- `start_time_utc` is in both the
        # listing and the per-event payload -- and we never stored it. Without
        # it there is no way to say which snapshot is the CLOSE: 2,919 of
        # 120,004 snapshots (2.4%) were fetched after the match date and 257
        # selections swing by more than 3x within their own history (1.19 ->
        # 67.00), which is in-running, not drift. `weekly_review` already
        # disables CLV as a gate for exactly this reason.
        conn.execute("ALTER TABLE matches ADD COLUMN start_time_utc TEXT")
    prop_cols = {row["name"] for row in conn.execute("PRAGMA table_info(prop_tracker)").fetchall()}
    for name, ddl in {
        "side": "ALTER TABLE prop_tracker ADD COLUMN side TEXT NOT NULL DEFAULT 'over'",
        "prop_scope": "ALTER TABLE prop_tracker ADD COLUMN prop_scope TEXT NOT NULL DEFAULT 'match'",
        "subject_player_id": "ALTER TABLE prop_tracker ADD COLUMN subject_player_id INTEGER",
        # 2026-07-25: model_prob had been silently overwritten with the TEMPERED
        # probability, so the model-vs-market scorecard was grading a number that
        # had already been pulled 15% toward 0.5 -- and the temper strength was in
        # turn chosen from that same scorecard. Circular: the raw model's skill was
        # never measured. model_prob_raw is the odds-blind model output; model_prob
        # keeps its historical (tempered) meaning so old rows stay interpretable.
        "model_prob_raw": "ALTER TABLE prop_tracker ADD COLUMN model_prob_raw REAL",
        "temper_strength": "ALTER TABLE prop_tracker ADD COLUMN temper_strength REAL",
        # 2026-08-11: the FEED's own identifiers for the market this prop was
        # priced from. `market_key` is synthesised (`player_win_a_set_7`,
        # `first_set_winner_12`) and `selection` is our word for the side
        # ("Yes", a player name), neither of which can be looked up in
        # market_odds_snapshots -- so there was no way to find the CLOSING price
        # of a prop we had bet, and closing-line value existed for the
        # match-winner and market-leg paths (420 and 307 rows) and for zero
        # props. Props are the only thing being staked.
        #
        # Recorded at pricing time rather than re-derived later, because
        # re-deriving the feed's key from ours is the same guessing game that
        # made `winner_related` resolve to no family at all.
        "feed_market_key": "ALTER TABLE prop_tracker ADD COLUMN feed_market_key TEXT",
        "feed_selection_name": "ALTER TABLE prop_tracker ADD COLUMN feed_selection_name TEXT",
        "feed_line": "ALTER TABLE prop_tracker ADD COLUMN feed_line REAL",
        # The key alone is NOT unique. Sportsbet reuses `winner_related`
        # across several markets -- which is why family_for_market needs the
        # name -- so a closing-price lookup on (match_id, key, selection)
        # matched a different market and produced a +74.66% CLV on a bet
        # that had not moved. Same defect as every other "several rows per
        # entity" bug here: the identifier was not identifying.
        "feed_market_name": "ALTER TABLE prop_tracker ADD COLUMN feed_market_name TEXT",
    }.items():
        if prop_cols and name not in prop_cols:
            conn.execute(ddl)
    for name in ('pricing_evidence_json','priced_at'):
        if prop_cols and name not in prop_cols:
            conn.execute(f'ALTER TABLE prop_tracker ADD COLUMN {name} TEXT')
    if prop_cols and "is_point_in_time" not in prop_cols:
        # 2026-08-26: the track record was not a track record. A single run on
        # 2026-08-10 wrote 9,594 of the 13,658 rows, covering match dates from
        # 2026-05-10 to 08-11 -- three months priced after the results were
        # known. Split on it, the same corpus reads +6.05% ROI (backfill) and
        # -15.45% (genuinely pre-match); pooled it published +2.86%.
        #
        # 1 = provably pre-match, 0 = provably post-start, NULL = no
        # start_time_utc so unknowable. See evaluation/corpus.py for why the
        # date is not usable as the test (335 rows look pre-match by date and
        # were written after the start) and why NULL is excluded rather than
        # assumed innocent.
        conn.execute("ALTER TABLE prop_tracker ADD COLUMN is_point_in_time INTEGER")
        conn.execute(
            """
            UPDATE prop_tracker SET is_point_in_time = (
                SELECT CASE
                    WHEN m.start_time_utc IS NULL OR m.start_time_utc = '' THEN NULL
                    WHEN prop_tracker.recorded_at < m.start_time_utc THEN 1
                    ELSE 0
                END
                FROM matches m WHERE m.id = prop_tracker.match_id
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_prop_tracker_point_in_time "
            "ON prop_tracker(is_point_in_time, result_status)"
        )
    from tennis_wc.sources.fixture_versions import ensure_fixture_schema

    ensure_fixture_schema(conn)
    from tennis_wc.store.result_observations import ensure_result_observations

    ensure_result_observations(conn)
    conn.execute('CREATE INDEX IF NOT EXISTS idx_predictions_match_id ON predictions(match_id,id)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_odds_snapshots_match_id ON odds_snapshots(match_id,id)')
    ensure_close_audit_schema(conn)
    from tennis_wc.store.markets import ensure_market_captures

    ensure_market_captures(conn)


def ensure_close_audit_schema(conn) -> None:
    """Columns/table that make a CLOSE auditable. Idempotent.

    `closing_odds_snapshots.close_status` / `close_reason` (2026-10-14): the
    match-winner close used to be the newest odds snapshot with no pre-start
    bound. Measured read-only that day, 1,105 of 5,556 matches (19.9%) had an
    effective close fetched AFTER the start -- in-running prices. A close is now
    the last snapshot strictly before `start_time_utc`; when none exists the row
    is written with NULL odds, `close_status = 'NO_CLOSE'` and the reason, so
    "no close" is visible instead of silently filled with a post-start price.
    Legacy rows keep NULL status; readers re-check the start time themselves.

    `prop_price_log` (2026-10-14): `_sync_prop_clv` only puts STAKED value
    props into clv_tracker, so the market's movement against everything the
    model looked at and passed on was never recorded. One row per evaluated
    prop (prop_tracker.id) holding the earliest pre-start price and the
    pre-start close. Pure logging -- nothing reads it to choose or stake bets.
    """
    close_cols = {row["name"] for row in conn.execute("PRAGMA table_info(closing_odds_snapshots)").fetchall()}
    if close_cols:
        if "close_status" not in close_cols:
            conn.execute("ALTER TABLE closing_odds_snapshots ADD COLUMN close_status TEXT")
        if "close_reason" not in close_cols:
            conn.execute("ALTER TABLE closing_odds_snapshots ADD COLUMN close_reason TEXT")
    # Preclose capture tables (2026-10-14). Same columns as odds_snapshots /
    # market_odds_snapshots, filled ONLY by the scheduled near-start refresh
    # and read ONLY by the close readers. Kept out of the live tables so the
    # card (newest snapshot) and every replay (earliest snapshot) cannot see a
    # price that was not on offer at card time.
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS preclose_odds_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_id TEXT NOT NULL,
            match_id INTEGER,
            bookmaker TEXT NOT NULL,
            market TEXT NOT NULL,
            player_a_odds REAL NOT NULL,
            player_b_odds REAL NOT NULL,
            player_a_open_odds REAL,
            player_b_open_odds REAL,
            source_provider TEXT NOT NULL,
            raw_response_id INTEGER NOT NULL,
            fetched_at TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS preclose_market_odds_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_id TEXT NOT NULL,
            match_id INTEGER,
            bookmaker TEXT NOT NULL,
            market_key TEXT NOT NULL,
            market_name TEXT NOT NULL,
            selection_name TEXT NOT NULL,
            selection_side TEXT,
            line REAL,
            odds REAL NOT NULL,
            source_provider TEXT NOT NULL,
            raw_response_id INTEGER NOT NULL,
            fetched_at TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_preclose_odds_match "
        "ON preclose_odds_snapshots(match_id, fetched_at)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_preclose_market_odds_match "
        "ON preclose_market_odds_snapshots(match_id, market_key, fetched_at)"
    )
    # `clv_tracker.close_reason` (2026-10-14): why a tracked row has no close
    # (no_start_time / no_pre_start_snapshot / ...). NULL when a close exists.
    tracker_cols = {row["name"] for row in conn.execute("PRAGMA table_info(clv_tracker)").fetchall()}
    if tracker_cols and "close_reason" not in tracker_cols:
        conn.execute("ALTER TABLE clv_tracker ADD COLUMN close_reason TEXT")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS prop_price_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            prop_id INTEGER NOT NULL UNIQUE,
            match_id INTEGER NOT NULL,
            match_date TEXT NOT NULL,
            market_key TEXT NOT NULL,
            is_value INTEGER,
            stake_units REAL,
            odds_evaluated REAL,
            start_time_utc TEXT,
            earliest_pre_start_odds REAL,
            earliest_pre_start_fetched_at TEXT,
            close_pre_start_odds REAL,
            close_pre_start_fetched_at TEXT,
            pre_start_snapshots INTEGER NOT NULL DEFAULT 0,
            clv_vs_close REAL,
            status TEXT NOT NULL,
            reason TEXT,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_prop_price_log_date "
        "ON prop_price_log(match_date, status)"
    )
