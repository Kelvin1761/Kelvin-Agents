import hashlib
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path


DASHBOARD_DIR = Path(__file__).resolve().parents[1]
BACKEND_DIR = DASHBOARD_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from services.multisport_exporter import (  # noqa: E402
    nba_no_firewall,
    nba_publication_firewall,
    _export_tennis_reference_singles,
    _find_nba_analysis_dir,
    export_nba_snapshot,
    export_tennis_snapshot,
    validate_multisport_feed,
)


def write_nba_report(analysis_dir, tag, price=2.12):
    """A Full Analysis report plus the bound sidecar the exporter reads."""
    report = Path(analysis_dir) / f"Game_{tag}_Full_Analysis.md"
    text = "# 🏀 NBA Wong Choi\n人睇嘅報告；exporter 只讀 sidecar。\n"
    report.write_text(text, encoding="utf-8")
    legs = [("Zach LaVine", "CHI", "pts", 24.0, 1.72, 0.74, 0.8), ("Jordan Poole", "WAS", "ast", 4.0, 1.23, 0.82, 0.9)]
    sidecar = {
        "schema_version": "nba-market-eval-legs/v1",
        "report_sha256": hashlib.sha256(text.encode()).hexdigest(),
        "legs": [{"player": p, "team": t, "market": m, "line": line, "price": o, "p_final": q,
                  "p_l10_base_rate": l10, "cov": 0.2} for p, t, m, line, o, q, l10 in legs],
        "combos": [{"combo_id": "1", "heading": f"🛡️ 組合 1: 穩膽 SGM (Low Risk) — 組合賠率 @{price}",
                    "product_of_leg_prices": price,
                    "legs": [{"player": p, "team": t, "market": m, "line": line, "price": o, "p_final": q,
                              "desc": f"{p} ({t}) {m.upper()} {line:g}+"} for p, t, m, line, o, q, _ in legs]}],
    }
    Path(str(report) + ".market_legs.json").write_text(json.dumps(sidecar), encoding="utf-8")
    return report


class MultiSportExporterTests(unittest.TestCase):
    def test_nba_exporter_requires_verified_sportsbet_source_and_parses_combo_legs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            analysis_dir = root / "2026-04-15 NBA Analysis"
            analysis_dir.mkdir()
            (analysis_dir / "Sportsbet_Odds_CHI_WAS.json").write_text(
                json.dumps(
                    {
                        "target_analysis_date": "2026-04-15",
                        "game_tag": "CHI_WAS",
                        "source": "sportsbet.com.au",
                        "player_props": {
                            "PTS": {
                                "Zach LaVine": {"line": "24+", "odds": 1.72}
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            write_nba_report(analysis_dir, "CHI_WAS")

            snapshot = export_nba_snapshot(root, target_date="2026-04-15", firewall=nba_no_firewall)

            self.assertEqual(snapshot["validation_status"], "valid")
            self.assertEqual(snapshot["analysis_run_id"], "nba:2026-04-15")
            self.assertEqual(len(snapshot["recommendations"]), 1)
            recommendation = next(
                row for row in snapshot["recommendations"] if row["bet_type"] == "combo"
            )
            self.assertTrue(all(row["bet_type"] == "combo" and row["id"].endswith(":combo:1")
                                for row in snapshot["recommendations"]))
            banker_leg = recommendation["legs"][0]
            self.assertEqual(recommendation["odds"], 2.12)
            self.assertEqual(recommendation["odds_status"], "independent_leg_estimate")
            self.assertEqual(recommendation["bet_type"], "combo")
            self.assertEqual(len(recommendation["legs"]), 2)
            self.assertEqual(recommendation["legs"][0]["odds"], 1.72)
            self.assertIn("Sportsbet_Odds_CHI_WAS.json", recommendation["source_files"])
            self.assertEqual(banker_leg["selection"], "Zach LaVine (CHI) PTS 24+")
            self.assertEqual((banker_leg["player"], banker_leg["stat"], banker_leg["line"]), ("Zach LaVine", "PTS", 24.0))
            self.assertEqual(banker_leg["metrics"]["model_probability"], 0.74)
            self.assertEqual(banker_leg["metrics"]["expected_value"], 0.2728)
            self.assertEqual(banker_leg["metrics"]["l10_hit_rate"], 0.8)
            self.assertEqual(banker_leg["metrics"]["coefficient_of_variation"], 0.2)
            self.assertEqual(recommendation["risk"], "Low")

    def test_nba_report_whose_sidecar_does_not_match_is_not_exported(self):
        # The sidecar is the only machine interface; an edited report (or a
        # sidecar from another run) must never be read as this report's data.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_nba_day(root, "2026-10-21")
            report = root / "2026-10-21 NBA Analysis" / "Game_CHI_WAS_Full_Analysis.md"
            report.write_text(report.read_text(encoding="utf-8") + "edited\n", encoding="utf-8")

            snapshot = export_nba_snapshot(root, today="2026-10-21", firewall=nba_no_firewall)

            self.assertEqual(snapshot["recommendations"], [])
            self.assertIn("nba_report_validation_failed:CHI_WAS", snapshot["warnings"])

    def test_nba_exporter_blocks_analysis_without_matching_sportsbet_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            analysis_dir = Path(tmp) / "2026-04-15 NBA Analysis"
            analysis_dir.mkdir()
            (analysis_dir / "Game_CHI_WAS_Full_Analysis.md").write_text(
                "# NBA\n**odds_source**: SPORTSBET_LIVE ✅\nPython Auto-Selection\n",
                encoding="utf-8",
            )

            snapshot = export_nba_snapshot(Path(tmp), target_date="2026-04-15")

            self.assertEqual(snapshot["validation_status"], "blocked")
            self.assertEqual(snapshot["recommendations"], [])
            self.assertIn("missing_matching_sportsbet_json", snapshot["warnings"])

    @staticmethod
    def _write_nba_day(root, day, tag="CHI_WAS", event_start_time=None):
        analysis_dir = root / f"{day} NBA Analysis"
        analysis_dir.mkdir()
        odds = {
            "target_analysis_date": day, "game_tag": tag, "source": "sportsbet.com.au",
            "player_props": {"PTS": {"Zach LaVine": {"line": "24+", "odds": 1.72}}},
        }
        if event_start_time:
            odds["event_start_time"] = event_start_time
        (analysis_dir / f"Sportsbet_Odds_{tag}.json").write_text(
            json.dumps(odds), encoding="utf-8",
        )
        write_nba_report(analysis_dir, tag)

    def test_nba_report_blocked_by_the_publication_firewall_is_not_exported(self):
        # 2026-10-21: all three opening-night reports were BLOCKED by FW-04 and the
        # live dashboard still served 13 picks from them.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_nba_day(root, "2026-10-21")

            snapshot = export_nba_snapshot(
                root, today="2026-10-21",
                firewall=lambda report, sportsbet: (False, ["FW-04 ❌ BLOCK: x"]),
            )

            self.assertEqual(snapshot["recommendations"], [])
            self.assertEqual(snapshot["validation_status"], "blocked")
            self.assertIn("nba_firewall_blocked:CHI_WAS", snapshot["warnings"])

    def test_nba_firewall_that_cannot_run_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_nba_day(root, "2026-10-21")

            snapshot = export_nba_snapshot(
                root, today="2026-10-21", firewall=lambda report, sportsbet: (None, ["x"])
            )

            self.assertEqual(snapshot["recommendations"], [])
            self.assertIn("nba_firewall_unavailable:CHI_WAS", snapshot["warnings"])

    def test_real_publication_firewall_is_loaded_and_blocks_an_incomplete_report(self):
        # Exercises the real validator import, not a stub: a truncated report with
        # no tables, no combos and no engine markers must come back BLOCKED with
        # reasons -- and not as "unavailable" (None), which would mean the import
        # path silently broke.
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "Game_AAA_BBB_Full_Analysis.md"
            report.write_text("# NBA\n一份太短而且冇組合嘅報告。\n", encoding="utf-8")

            passed, blocks = nba_publication_firewall(report, None)

            self.assertIs(passed, False)
            self.assertTrue(any("BLOCK" in item for item in blocks), blocks)

    def test_nba_recommendations_carry_the_tip_off_time_in_utc(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_nba_day(root, "2026-10-21", event_start_time="2026-10-21T06:00:00+11:00")

            snapshot = export_nba_snapshot(root, today="2026-10-21", firewall=nba_no_firewall)

            self.assertTrue(snapshot["recommendations"])
            self.assertEqual(
                {rec["start_time_utc"] for rec in snapshot["recommendations"]},
                {"2026-10-20T19:00:00Z"},
            )

    def test_nba_missing_or_unparseable_tip_off_leaves_the_field_out(self):
        for value in (None, "not a time", "2026-10-21T06:00:00"):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                self._write_nba_day(root, "2026-10-21", event_start_time=value)

                snapshot = export_nba_snapshot(root, today="2026-10-21", firewall=nba_no_firewall)

                self.assertTrue(snapshot["recommendations"])
                self.assertTrue(all("start_time_utc" not in rec for rec in snapshot["recommendations"]))

    def test_nba_auto_select_skips_newest_folder_without_analysis(self):
        # 2026-10-20: the scheduler made 10-16/10-17 folders (odds only, player
        # markets not open).  Picking the newest blindly blocked the feed.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_nba_day(root, "2026-10-21")
            (root / "2026-10-22 NBA Analysis").mkdir()

            snapshot = export_nba_snapshot(root, today="2026-10-21", firewall=nba_no_firewall)

            self.assertEqual(snapshot["analysis_run_id"], "nba:2026-10-21")
            self.assertEqual(snapshot["validation_status"], "valid")
            self.assertTrue(snapshot["recommendations"])

    def test_nba_auto_selected_past_analysis_is_expired_not_republished(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_nba_day(root, "2026-10-15")

            snapshot = export_nba_snapshot(root, today="2026-10-20", firewall=nba_no_firewall)

            self.assertEqual(snapshot["validation_status"], "expired")
            self.assertEqual(snapshot["recommendations"], [])
            self.assertIn("nba_latest_analysis_expired:2026-10-15", snapshot["warnings"])

    def test_nba_auto_select_sees_archived_days_over_a_stranded_live_folder(self):
        # 2026-11-04: 10-23's postgame never archived it, every later day was
        # archived, so the page called a 10-23 card the latest analysis.
        with tempfile.TemporaryDirectory() as live, tempfile.TemporaryDirectory() as archive:
            self._write_nba_day(Path(live), "2026-10-23")
            self._write_nba_day(Path(archive), "2026-11-03")

            snapshot = export_nba_snapshot(
                Path(live), today="2026-11-04", firewall=nba_no_firewall,
                archive_root=Path(archive),
            )

            self.assertEqual(snapshot["validation_status"], "expired")
            self.assertIn("nba_latest_analysis_expired:2026-11-03", snapshot["warnings"])

    def test_nba_auto_select_prefers_live_folder_when_archive_has_same_date(self):
        with tempfile.TemporaryDirectory() as live, tempfile.TemporaryDirectory() as archive:
            self._write_nba_day(Path(live), "2026-10-21")
            self._write_nba_day(Path(archive), "2026-10-21")

            found, analysis_date = _find_nba_analysis_dir(Path(live), None, Path(archive))

            self.assertEqual(analysis_date, "2026-10-21")
            self.assertEqual(found.parent, Path(live))

    def test_tennis_reference_picks_come_from_model_edge_bets_not_recommendations(self):
        connection = sqlite3.connect(":memory:")
        connection.executescript(
            """
            CREATE TABLE players (id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE tournaments (id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE matches (id INTEGER PRIMARY KEY, match_date TEXT, tour TEXT,
                round TEXT, tournament_id INTEGER, player_a_id INTEGER,
                player_b_id INTEGER, start_time_utc TEXT);
            CREATE TABLE market_predictions (id INTEGER PRIMARY KEY, match_id INTEGER);
            CREATE TABLE combo_tracker (id INTEGER PRIMARY KEY, match_date TEXT);
            CREATE TABLE odds_snapshots (id INTEGER PRIMARY KEY, match_id INTEGER,
                source_provider TEXT, fetched_at TEXT, event_id TEXT);
            CREATE TABLE predictions (id INTEGER PRIMARY KEY, match_id INTEGER,
                selection_name TEXT, current_market_odds REAL, model_probability REAL,
                no_vig_market_probability REAL, edge REAL, minimum_acceptable_odds REAL,
                decision TEXT, stake_units REAL, confidence INTEGER, risk TEXT);
            INSERT INTO players VALUES (1, 'Talia Gibson'), (2, 'Mai Hontama'),
                (3, 'A'), (4, 'B');
            INSERT INTO tournaments VALUES (1, 'WTA 125');
            INSERT INTO matches VALUES
                (10, '2026-10-19', 'WTA', 'R32', 1, 1, 2, '2026-10-19T04:00:00Z'),
                (11, '2026-10-19', 'WTA', 'R32', 1, 3, 4, '2026-10-19T05:00:00Z');
            INSERT INTO odds_snapshots VALUES
                (1, 10, 'sportsbet', '2026-10-18T22:00:00Z', 'e10'),
                (2, 11, 'sportsbet', '2026-10-18T22:00:00Z', 'e11');
            -- match 10: an older BET superseded by NO_BET must not leak through
            INSERT INTO predictions VALUES
                (1, 10, 'Talia Gibson', 1.72, 0.65, 0.58, 0.07, 1.6, 'BET', 1, 71, 'Low'),
                (2, 10, 'Talia Gibson', 1.60, 0.60, 0.61, -0.01, 1.7, 'NO_BET', 0, 50, 'Low'),
                (3, 11, 'A', 2.40, 0.50, 0.40, 0.10, 2.1, 'BET', 1, 75, 'Low');
            """
        )
        connection.commit()
        connection.row_factory = sqlite3.Row

        picks = _export_tennis_reference_singles(connection, "2026-10-19")
        connection.close()

        self.assertEqual([pick["selection"] for pick in picks], ["A"])
        self.assertEqual(picks[0]["category"], "reference_model_edge")
        self.assertEqual(picks[0]["start_time_utc"], "2026-10-19T05:00:00Z")
        self.assertEqual(picks[0]["odds"], 2.40)

    def test_tennis_reference_picks_tolerate_older_predictions_schema(self):
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        connection.execute("CREATE TABLE predictions (id INTEGER, match_id INTEGER)")
        self.assertEqual(_export_tennis_reference_singles(connection, "2026-10-19"), [])
        connection.close()

    def test_tennis_exporter_emits_only_validated_props_and_preserves_combo_legs(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "tennis.db"
            self._create_tennis_database(db_path)

            snapshot = export_tennis_snapshot(db_path, target_date="2026-07-25")

            self.assertEqual(snapshot["validation_status"], "valid")
            self.assertEqual(snapshot["analysis_run_id"], "tennis:2026-07-25")
            self.assertEqual(len(snapshot["recommendations"]), 2)
            single = next(row for row in snapshot["recommendations"] if row["bet_type"] == "single")
            combo = next(row for row in snapshot["recommendations"] if row["bet_type"] == "combo")
            self.assertEqual(single["selection"], "Over 7.5")
            self.assertEqual(single["odds"], 1.8)
            self.assertEqual(single["odds_status"], "sportsbet_extracted")
            self.assertEqual(single["metrics"]["model_probability"], 0.62)
            self.assertEqual(single["metrics"]["expected_value"], 0.116)
            self.assertEqual(single["metrics"]["stake_units"], 1.5)
            self.assertEqual(single["outcome"], "pending")
            self.assertEqual(combo["odds"], 3.42)
            self.assertEqual(len(combo["legs"]), 2)
            self.assertEqual(combo["legs"][1]["selection"], "Under 18.5")
            self.assertEqual(combo["metrics"]["stake_units"], 1.0)
            self.assertEqual(snapshot["strategy"]["status"], "VALIDATED_SINGLE")
            self.assertEqual(snapshot["strategy"]["enabled_families"], ["player_aces"])
            self.assertEqual(snapshot["coverage"]["fixtures_found"], 1)
            self.assertEqual(snapshot["coverage"]["sportsbet_priced_matches"], 1)
            self.assertEqual(snapshot["coverage"]["singles_candidates"], 1)
            self.assertEqual(snapshot["coverage"]["modelled_matches"], 1)
            self.assertEqual(snapshot["coverage"]["unmodelled_priced_matches"], 0)
            self.assertEqual(snapshot["coverage"]["priced_ratio"], 1.0)
            self.assertEqual(
                snapshot["coverage"]["latest_sportsbet_scrape"],
                "2026-07-25T03:53:40Z",
            )

    def test_feed_validator_rejects_duplicate_ids_and_missing_live_odds(self):
        recommendation = {
            "id": "duplicate",
            "sport": "tennis",
            "event_date": "2026-07-25",
            "event_name": "A vs B",
            "market": "Match Betting",
            "selection": "A",
            "odds": None,
            "decision": "BET",
            "validation_status": "valid",
        }
        feed = {
            "schema_version": 2,
            "generated_at": "2026-07-25T00:00:00Z",
            "sports": {
                "nba": {"recommendations": []},
                "tennis": {"recommendations": [recommendation, dict(recommendation)]},
            },
        }

        errors = validate_multisport_feed(feed)

        self.assertIn("duplicate_recommendation_id:duplicate", errors)
        self.assertIn("missing_live_odds:duplicate", errors)

    def test_tennis_dashboard_limits_validated_singles_to_one_per_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "tennis.db"
            self._create_tennis_database(db_path)
            connection = sqlite3.connect(db_path)
            connection.execute(
                "INSERT INTO matches VALUES (11,'2026-07-25','ATP','R16',1,1,2)"
            )
            connection.execute("INSERT INTO feature_snapshots VALUES (71,11,0.93)")
            # Stronger same-match prop must replace, not sit beside, the
            # existing match-10 recommendation.
            connection.execute(
                "INSERT INTO prop_tracker VALUES "
                "(1001,10,'2026-07-25','A vs B','total_a_aces_8_5',8.5,"
                "'Over 8.5','over',1.9,0.70,0.52,0.64,0.08,0.216,1,1,'PENDING',NULL)"
            )
            connection.execute(
                "INSERT INTO prop_tracker VALUES "
                "(1002,11,'2026-07-25','A vs B','total_b_aces_6_5',6.5,"
                "'Over 6.5','over',1.8,0.68,0.54,0.61,0.07,0.098,1,1,'PENDING',NULL)"
            )
            connection.commit()
            connection.close()

            snapshot = export_tennis_snapshot(db_path, target_date="2026-07-25")
            singles = [
                row for row in snapshot["recommendations"]
                if row["bet_type"] == "single"
            ]
            self.assertEqual(len(singles), 2)
            self.assertEqual(
                {row["context"]["match_id"] for row in singles}, {10, 11}
            )
            match_ten = next(row for row in singles if row["context"]["match_id"] == 10)
            self.assertEqual(match_ten["selection"], "Over 8.5")

    def test_tennis_strategy_state_excludes_future_settlements(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "tennis.db"
            self._create_tennis_database(db_path)
            connection = sqlite3.connect(db_path)
            connection.executemany(
                """
                INSERT INTO prop_tracker VALUES (
                    ?, 10, '2026-07-26', 'Future A vs B',
                    'total_otto_virtanen_aces_7_5', 7.5, 'Over 7.5', 'over',
                    1.80, 0.10, 0.60, 0.20, 0.01, -0.64, 1.0, 1,
                    'WON', 0.80
                )
                """,
                [(3000 + index,) for index in range(120)],
            )
            connection.commit()
            connection.close()

            snapshot = export_tennis_snapshot(db_path, target_date="2026-07-25")

            assert snapshot["strategy"]["enabled_families"] == ["player_aces"]
            assert snapshot["strategy"]["families"]["player_aces"][
                "scorecard_settled"
            ] == 120

    def test_tennis_strategy_state_ignores_rows_written_after_the_start(self):
        """The mirror must read the same corpus as the gate it mirrors: only
        rows written before the match started (`is_point_in_time = 1`)."""
        def state(pit_value):
            with tempfile.TemporaryDirectory() as tmp:
                db_path = Path(tmp) / "tennis.db"
                self._create_tennis_database(db_path)
                connection = sqlite3.connect(db_path)
                connection.execute(
                    "ALTER TABLE prop_tracker ADD COLUMN is_point_in_time INTEGER"
                )
                connection.execute(
                    "UPDATE prop_tracker SET is_point_in_time = ?", (pit_value,)
                )
                connection.commit()
                connection.close()
                return export_tennis_snapshot(db_path, target_date="2026-07-25")["strategy"]

        pre_match = state(1)
        post_start = state(0)
        unverifiable = state(None)
        self.assertGreater(
            pre_match["families"]["player_aces"]["scorecard_settled"], 0
        )
        for strategy in (post_start, unverifiable):
            self.assertEqual(
                strategy["families"]["player_aces"]["scorecard_settled"], 0
            )
            self.assertEqual(strategy["enabled_families"], [])

    def test_tennis_dashboard_promotes_early_main_with_half_unit_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "tennis.db"
            self._create_tennis_database(db_path)
            connection = sqlite3.connect(db_path)
            connection.execute(
                "DELETE FROM prop_tracker WHERE id >= 2055 AND id < 3000"
            )
            connection.commit()
            connection.close()

            snapshot = export_tennis_snapshot(db_path, target_date="2026-07-25")

            self.assertEqual(snapshot["strategy"]["status"], "EARLY_MAIN")
            self.assertEqual(
                snapshot["strategy"]["early_main_families"], ["player_aces"]
            )
            single = next(
                row for row in snapshot["recommendations"]
                if row["bet_type"] == "single"
            )
            combo = next(
                row for row in snapshot["recommendations"]
                if row["bet_type"] == "combo"
            )
            self.assertEqual(single["category"], "early_main_prop")
            self.assertEqual(single["metrics"]["stake_units"], 0.5)
            self.assertEqual(combo["category"], "early_main_prop_combo")
            self.assertEqual(combo["metrics"]["stake_units"], 0.5)

    @staticmethod
    def _create_tennis_database(path):
        connection = sqlite3.connect(path)
        connection.executescript(
            """
            CREATE TABLE players (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
            CREATE TABLE tournaments (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
            CREATE TABLE matches (
                id INTEGER PRIMARY KEY,
                match_date TEXT NOT NULL,
                tour TEXT NOT NULL,
                round TEXT NOT NULL,
                tournament_id INTEGER NOT NULL,
                player_a_id INTEGER NOT NULL,
                player_b_id INTEGER NOT NULL
            );
            CREATE TABLE market_predictions (
                id INTEGER PRIMARY KEY,
                match_id INTEGER NOT NULL,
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
            CREATE TABLE odds_snapshots (
                id INTEGER PRIMARY KEY,
                event_id TEXT NOT NULL,
                match_id INTEGER,
                source_provider TEXT NOT NULL,
                fetched_at TEXT NOT NULL
            );
            CREATE TABLE predictions (
                id INTEGER PRIMARY KEY,
                match_id INTEGER NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE combo_tracker (
                id INTEGER PRIMARY KEY,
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
                settled_at TEXT
            );
            CREATE TABLE clv_tracker (
                id INTEGER PRIMARY KEY,
                recommendation_type TEXT NOT NULL,
                source_id INTEGER NOT NULL,
                match_id INTEGER NOT NULL,
                match_date TEXT NOT NULL,
                closing_odds REAL,
                clv REAL,
                result_status TEXT NOT NULL,
                profit_loss_units REAL
            );
            CREATE TABLE prop_tracker (
                id INTEGER PRIMARY KEY,
                match_id INTEGER NOT NULL,
                match_date TEXT NOT NULL,
                match_label TEXT NOT NULL,
                market_key TEXT NOT NULL,
                line REAL NOT NULL,
                selection TEXT NOT NULL,
                side TEXT NOT NULL,
                decimal_odds REAL NOT NULL,
                model_prob_raw REAL,
                market_prob_fair REAL,
                blended_prob REAL,
                edge REAL,
                ev REAL,
                stake_units REAL NOT NULL,
                is_value INTEGER NOT NULL,
                result_status TEXT NOT NULL,
                profit_loss_units REAL
            );
            CREATE TABLE feature_snapshots (
                id INTEGER PRIMARY KEY,
                match_id INTEGER NOT NULL,
                data_quality_score REAL NOT NULL
            );
            INSERT INTO players VALUES (1, 'Maks Kasnikowski'), (2, 'Otto Virtanen');
            INSERT INTO tournaments VALUES (1, 'ATP Tampere Challenger');
            INSERT INTO matches VALUES (10, '2026-07-25', 'ATP', 'UNKNOWN', 1, 1, 2);
            INSERT INTO odds_snapshots VALUES (
                50, 'sportsbet-50', 10, 'sportsbet', '2026-07-25T03:53:40Z'
            );
            INSERT INTO predictions VALUES (60, 10, '2026-07-25T03:53:50Z');
            INSERT INTO market_predictions VALUES (
                100, 10, 'match_winner', 'Match Betting', 'Otto Virtanen',
                'player_b', NULL, 1.56, 'MODELLED', 0.779823, 0.590551,
                0.189272, 1.3426, 'BET', 1, 85, 'Low',
                'core_banker', '{"tier":"CORE_BANKER"}', '2026-07-25T03:53:50Z'
            );
            INSERT INTO market_predictions VALUES (
                101, 10, 'total_games', 'Total Games', 'Over 22.5',
                'over', 22.5, 1.90, 'MODELLED', 0.52, 0.50,
                0.02, 1.85, 'NO_BET', 0, 55, 'Medium',
                'edge_too_small', '{}', '2026-07-25T03:53:50Z'
            );
            INSERT INTO clv_tracker VALUES (
                1, 'MARKET_LEG', 100, 10, '2026-07-25',
                1.50, 0.04, 'WON', 0.56
            );
            INSERT INTO prop_tracker VALUES (
                1000, 10, '2026-07-25', 'Maks Kasnikowski vs Otto Virtanen',
                'total_otto_virtanen_aces_7_5', 7.5, 'Over 7.5', 'over',
                1.80, 0.68, 0.55, 0.62, 0.07, 0.116, 1.0, 1, 'PENDING', NULL
            );
            INSERT INTO feature_snapshots VALUES (70, 10, 0.92);
            """
        )
        connection.executemany(
            """
            INSERT INTO prop_tracker VALUES (
                ?, 10, '2026-07-24', 'Maks Kasnikowski vs Otto Virtanen',
                'total_otto_virtanen_aces_7_5', 7.5, 'Over 7.5', 'over',
                1.80, 0.90, 0.60, 0.70, 0.10, 0.26, 1.0, 1, 'WON', 0.80
            )
            """,
            [(2000 + index,) for index in range(120)],
        )
        legs = [
            {
                "id": "prop:9:total_alex_aces_7_5:over:7.5",
                "match_id": 9,
                "match_label": "Alex vs Bob",
                "market_key": "total_alex_aces_7_5",
                "market_name": "Total Alex Aces",
                "selection_name": "Over 7.5",
                "line": 7.5,
                "odds": 1.8,
                "confidence": 62,
                "confidence_score": 82,
                "hit_probability": 0.62,
                "edge": 0.06,
                "data_quality": 0.91,
            },
            {
                "id": "prop:10:total_otto_virtanen_aces_18_5:under:18.5",
                "match_id": 10,
                "match_label": "Maks Kasnikowski vs Otto Virtanen",
                "market_key": "total_otto_virtanen_aces_18_5",
                "market_name": "Total Otto Virtanen Aces",
                "selection_name": "Under 18.5",
                "line": 18.5,
                "odds": 1.9,
                "confidence": 60,
                "confidence_score": 80,
                "hit_probability": 0.60,
                "edge": 0.05,
                "data_quality": 0.92,
            },
        ]
        connection.execute(
            """
            INSERT INTO combo_tracker VALUES (
                200, 'combo-key', 10, '2026-07-25',
                'Alex vs Bob', 'PROP_2_LEG_TRIAL', ?, 3.42,
                37, 0.055, 1.0, 'PENDING', NULL,
                '2026-07-25T03:53:51Z', '2026-07-25T03:53:51Z', NULL
            )
            """,
            (json.dumps(legs),),
        )
        connection.commit()
        connection.close()


if __name__ == "__main__":
    unittest.main()


class TennisHonestPanelTests(unittest.TestCase):
    """The panel showed a family scorecard and archived July props and no
    overall figure, while the tracker's own provably pre-match rows read
    -23.38% ROI. A page that omits that is misleading, not neutral.
    """

    def _db(self, tmp: str, *, with_columns: bool = True) -> Path:
        db = Path(tmp) / "tennis-panel.db"
        conn = sqlite3.connect(db)
        rank_cols = ", current_rank INTEGER, overall_elo REAL" if with_columns else ""
        conn.executescript(
            f"""
            CREATE TABLE players (id INTEGER PRIMARY KEY, name TEXT{rank_cols});
            CREATE TABLE matches (id INTEGER PRIMARY KEY, match_date TEXT,
                player_a_id INTEGER, player_b_id INTEGER, tournament_id INTEGER);
            CREATE TABLE prop_tracker (
                id INTEGER PRIMARY KEY, stake_units REAL, profit_loss_units REAL,
                result_status TEXT, is_value INTEGER, is_point_in_time INTEGER);
            CREATE TABLE prop_live_bets (prop_id INTEGER);
            CREATE TABLE tournaments (id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE rankings_history (player_id INTEGER, ranking_date TEXT, rank INTEGER);
            -- As-of rows, published BEFORE the fixture date. Player C has none,
            -- so fixture 2 is unranked exactly as the model sees it.
            INSERT INTO rankings_history VALUES (1,'2026-08-01',10),(2,'2026-08-01',20),
                                                (4,'2026-08-01',40);
            INSERT INTO tournaments VALUES (1,'ATP Test'),(2,'ATP Test Doubles');
            """
        )
        if with_columns:
            conn.executescript(
                """
                INSERT INTO players VALUES (1,'A',10,1800.0),(2,'B',20,1750.0),
                                           (3,'C',NULL,NULL),(4,'D',40,1700.0),
                                           (5,'E/F',NULL,NULL),(6,'G/H',NULL,NULL);
                """
            )
        else:
            conn.executescript(
                "INSERT INTO players VALUES (1,'A'),(2,'B'),(3,'C'),(4,'D'),"
                "(5,'E/F'),(6,'G/H');"
            )
        conn.executescript(
            """
            INSERT INTO matches VALUES (1,'2026-08-27',1,2,1),(2,'2026-08-27',3,4,1);
            -- A doubles fixture must not count against input completeness: it
            -- never enters the singles pipeline, and a pair label has no rank
            -- by definition. 413 of the 1,636 unranked priced players are pairs.
            INSERT INTO matches VALUES (3,'2026-08-27',5,6,2);
            -- two pre-match bets (one won, one lost) and one post-start winner
            INSERT INTO prop_tracker VALUES
                (1, 1.0,  0.9, 'WON',  1, 1),
                (2, 1.0, -1.0, 'LOST', 1, 1),
                (3, 1.0,  5.0, 'WON',  1, 0);
            """
        )
        conn.commit()
        conn.close()
        return db

    def test_the_record_counts_only_provably_pre_match_bets(self):
        from backend.services.multisport_exporter import _tennis_verified_record

        with tempfile.TemporaryDirectory() as tmp:
            conn = sqlite3.connect(self._db(tmp))
            conn.row_factory = sqlite3.Row
            record = _tennis_verified_record(conn)
            conn.close()
        self.assertEqual(record["point_in_time_settled"], 2)
        self.assertEqual(record["point_in_time_won"], 1)
        # (0.9 - 1.0) / 2.0 staked. The post-start +5.0 must not appear.
        self.assertAlmostEqual(record["point_in_time_roi"], -0.05, places=4)
        self.assertEqual(record["excluded_from_judgement"], 1)
        self.assertEqual(record["live_stakes_placed"], 0)

    def test_rank_completeness_is_measured_as_of_not_from_the_mutable_column(self):
        """`players.current_rank` has no date. Counting it overstated this
        number -- 58.8% against the model's own 31.2% on the same fixtures --
        and a progress indicator that flatters what it tracks is worse than
        none. Here player 3 carries a `current_rank` but no as-of row."""
        from backend.services.multisport_exporter import _tennis_input_completeness

        with tempfile.TemporaryDirectory() as tmp:
            db = self._db(tmp)
            conn = sqlite3.connect(db)
            conn.execute("UPDATE players SET current_rank = 900 WHERE id = 3")
            conn.commit()
            conn.row_factory = sqlite3.Row
            cov = _tennis_input_completeness(conn, "2026-08-27")
            conn.close()
        # Fixture 2 must stay uncounted: player 3 has a rank today and had none
        # before the match.
        self.assertEqual(cov["both_players_ranked"], 1)

    def test_input_completeness_reports_both_sides_present(self):
        from backend.services.multisport_exporter import _tennis_input_completeness

        with tempfile.TemporaryDirectory() as tmp:
            conn = sqlite3.connect(self._db(tmp))
            conn.row_factory = sqlite3.Row
            cov = _tennis_input_completeness(conn, "2026-08-27")
            conn.close()
        # Fixture 1 has both ranked; fixture 2 has player C with no rank;
        # fixture 3 is doubles and must be out of the denominator entirely --
        # otherwise this number sits permanently low against fixtures the model
        # is right to ignore.
        self.assertEqual(cov["both_players_ranked"], 1)
        self.assertAlmostEqual(cov["both_players_ranked_ratio"], 0.5, places=4,
                               msg="denominator must be 2 singles, not 3 fixtures")
        self.assertEqual(cov["both_players_elo"], 1)

    def test_a_database_without_the_columns_degrades_quietly(self):
        """An OperationalError here is swallowed upstream and turns the whole
        tennis panel into "unavailable" -- a diagnostic taking down the thing
        it describes."""
        from backend.services.multisport_exporter import _tennis_input_completeness

        with tempfile.TemporaryDirectory() as tmp:
            conn = sqlite3.connect(self._db(tmp, with_columns=False))
            conn.row_factory = sqlite3.Row
            self.assertEqual(_tennis_input_completeness(conn, "2026-08-27"), {})
            conn.close()

    def test_a_tracker_without_the_point_in_time_column_reports_nothing(self):
        """Better to show no record than to average a real loss with an
        artefact, which is what the whole-table figure did (+2.86%)."""
        from backend.services.multisport_exporter import _tennis_verified_record

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "old.db"
            conn = sqlite3.connect(db)
            conn.executescript(
                "CREATE TABLE prop_tracker (id INTEGER PRIMARY KEY, stake_units REAL,"
                " profit_loss_units REAL, result_status TEXT, is_value INTEGER);"
                "INSERT INTO prop_tracker VALUES (1, 1.0, 0.9, 'WON', 1);"
            )
            conn.commit()
            conn.row_factory = sqlite3.Row
            self.assertEqual(_tennis_verified_record(conn), {})
            conn.close()


class TennisRunWindowTests(unittest.TestCase):
    """`run_daily_source_errors` is written at the END of a Tennis run (after its predictions).
    Counting predictions `>= latest marker` gave 0 modelled matches every day, so the live feed
    froze on tennis:2026-11-20 and recovery alerted twice a day (Kelvin 2026-11-29)."""

    def test_latest_run_predictions_are_between_previous_and_latest_marker(self):
        from backend.services.multisport_exporter import _tennis_coverage

        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.executescript(
            "CREATE TABLE tournaments (id INTEGER PRIMARY KEY, name TEXT);"
            "CREATE TABLE matches (id INTEGER PRIMARY KEY, match_date TEXT, tournament_id INTEGER);"
            "CREATE TABLE odds_snapshots (match_id INTEGER, fetched_at TEXT, source_provider TEXT);"
            "CREATE TABLE predictions (match_id INTEGER, created_at TEXT);"
            "CREATE TABLE raw_api_responses (id INTEGER PRIMARY KEY, provider_name TEXT, entity_type TEXT,"
            " entity_external_id TEXT, fetched_at TEXT);"
            "INSERT INTO tournaments VALUES (1, 'ATP Test');"
            "INSERT INTO matches VALUES (1, '2026-11-29', 1), (2, '2026-11-29', 1), (3, '2026-11-29', 1);"
            "INSERT INTO odds_snapshots VALUES (1,'2026-11-28T22:00:00Z','sportsbet'),"
            " (2,'2026-11-28T22:00:00Z','sportsbet'), (3,'2026-11-28T22:00:00Z','sportsbet');"
            # run 1 (ends 12:40) priced match 3; run 2 (ends 22:47) priced matches 1 and 2 just before its marker
            "INSERT INTO predictions VALUES (3,'2026-11-28T12:40:00Z'), (1,'2026-11-28T22:44:00Z'),"
            " (2,'2026-11-28T22:46:59Z');"
            "INSERT INTO raw_api_responses VALUES"
            " (1,'tennis_wc_pipeline','run_daily_source_errors','2026-11-29','2026-11-28T12:40:54Z'),"
            " (2,'tennis_wc_pipeline','run_daily_source_errors','2026-11-29','2026-11-28T22:47:08Z');"
        )
        cov = _tennis_coverage(conn, "2026-11-29")
        conn.close()
        # all three: match 3 was modelled by the earlier run and is still modelled (Sol: a rerun that
        # skips started matches must not shrink coverage to the latest run's subset)
        self.assertEqual(cov["modelled_matches"], 3)
        self.assertEqual(cov["latest_run_started"], "2026-11-28T22:47:08Z")

    def test_prediction_newer_than_latest_marker_waits_for_its_run(self):
        from backend.services.multisport_exporter import _tennis_coverage

        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.executescript(
            "CREATE TABLE tournaments (id INTEGER PRIMARY KEY, name TEXT);"
            "CREATE TABLE matches (id INTEGER PRIMARY KEY, match_date TEXT, tournament_id INTEGER);"
            "CREATE TABLE odds_snapshots (match_id INTEGER, fetched_at TEXT, source_provider TEXT);"
            "CREATE TABLE predictions (match_id INTEGER, created_at TEXT);"
            "CREATE TABLE raw_api_responses (id INTEGER PRIMARY KEY, provider_name TEXT, entity_type TEXT,"
            " entity_external_id TEXT, fetched_at TEXT);"
            "INSERT INTO tournaments VALUES (1, 'ATP Test');"
            "INSERT INTO matches VALUES (1, '2026-11-29', 1), (2, '2026-11-29', 1);"
            "INSERT INTO odds_snapshots VALUES (1,'2026-11-28T12:00:00Z','sportsbet'), (2,'2026-11-28T12:00:00Z','sportsbet');"
            "INSERT INTO predictions VALUES (1,'2026-11-28T12:40:00Z'), (2,'2026-11-28T23:30:00Z');"
            "INSERT INTO raw_api_responses VALUES"
            " (1,'tennis_wc_pipeline','run_daily_source_errors','2026-11-29','2026-11-28T12:40:54Z');"
        )
        cov = _tennis_coverage(conn, "2026-11-29")
        conn.close()
        self.assertEqual(cov["modelled_matches"], 1)
