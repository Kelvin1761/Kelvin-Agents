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

from services.settlement_exporter import (  # noqa: E402
    export_nba_settlements,
    export_tennis_settlements,
)


class SettlementExporterTests(unittest.TestCase):
    def test_tennis_exporter_uses_tracker_status_and_resolves_combo_legs_per_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "tennis.db"
            connection = sqlite3.connect(db_path)
            connection.executescript(
                """
                CREATE TABLE matches (
                    id INTEGER PRIMARY KEY, match_date TEXT,
                    player_a_id INTEGER, player_b_id INTEGER
                );
                CREATE TABLE match_results (
                    id INTEGER PRIMARY KEY, match_id INTEGER,
                    winner_player_id INTEGER, source_provider TEXT, score_json TEXT
                );
                CREATE TABLE clv_tracker (
                    id INTEGER PRIMARY KEY, recommendation_type TEXT,
                    source_id INTEGER, match_id INTEGER, match_date TEXT,
                    result_status TEXT, profit_loss_units REAL, updated_at TEXT
                );
                CREATE TABLE combo_tracker (
                    id INTEGER PRIMARY KEY, combo_key TEXT, match_date TEXT,
                    legs_json TEXT, combo_odds REAL, result_status TEXT,
                    profit_loss_units REAL, settled_at TEXT, updated_at TEXT
                );
                INSERT INTO matches VALUES (10, '2026-07-25', 1, 2);
                INSERT INTO matches VALUES (20, '2026-07-25', 3, 4);
                INSERT INTO match_results VALUES (1, 10, 1, 'official', '{}');
                INSERT INTO match_results VALUES (2, 20, 4, 'official', '{}');
                INSERT INTO clv_tracker VALUES (
                    7, 'MARKET_LEG', 42, 10, '2026-07-25',
                    'WON', 1.1, '2026-07-26T00:00:00Z'
                );
                """
            )
            legs = [
                {
                    "match_id": 10,
                    "selection_name": "Player A",
                    "selection_side": "player_a",
                    "market_key": "match_winner",
                    "market_name": "Match Betting",
                    "odds": 2.1,
                },
                {
                    "match_id": 20,
                    "selection_name": "Player C",
                    "selection_side": "player_a",
                    "market_key": "match_winner",
                    "market_name": "Match Betting",
                    "odds": 1.5,
                },
            ]
            connection.execute(
                "INSERT INTO combo_tracker VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    8,
                    "combo-key",
                    "2026-07-25",
                    json.dumps(legs),
                    3.15,
                    "LOST",
                    -1,
                    "2026-07-26T00:00:00Z",
                    "2026-07-26T00:00:00Z",
                ),
            )
            connection.commit()
            connection.close()

            payload = export_tennis_settlements(db_path, "2026-07-25")

            self.assertEqual(payload["validation_status"], "valid")
            single = next(row for row in payload["settlements"] if row["source_id"] == "tennis:market:42")
            combo = next(row for row in payload["settlements"] if row["source_id"] == "tennis:combo:combo-key")
            self.assertEqual(single["status"], "won")
            self.assertEqual(combo["status"], "lost")
            self.assertEqual([leg["status"] for leg in combo["legs"]], ["won", "lost"])

    def test_tennis_exporter_reads_prop_tracker_by_exact_dashboard_id(self):
        from datetime import date

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "tennis.db"
            connection = sqlite3.connect(db_path)
            connection.executescript(
                """
                CREATE TABLE matches (
                    id INTEGER PRIMARY KEY, match_date TEXT, player_a_id INTEGER,
                    player_b_id INTEGER, fixture_status TEXT, source_provider TEXT
                );
                CREATE TABLE prop_tracker (
                    id INTEGER PRIMARY KEY, match_id INTEGER, match_date TEXT, is_value INTEGER,
                    result_status TEXT, updated_at TEXT, settled_at TEXT
                );
                CREATE TABLE featured_picks (
                    id INTEGER PRIMARY KEY, prop_id INTEGER, match_id INTEGER, match_date TEXT
                );
                INSERT INTO matches VALUES (1, '2027-01-01', 1, 2, 'OK', 'official');
                INSERT INTO matches VALUES (2, '2027-01-01', 3, 4, 'DISPUTED', 'official');
                INSERT INTO prop_tracker VALUES (11, 1, '2027-01-01', 1, 'WON', 'u', '2027-01-01T10:00:00Z');
                INSERT INTO prop_tracker VALUES (12, 1, '2027-01-01', 1, 'LOST', 'u', 's');
                INSERT INTO prop_tracker VALUES (13, 1, '2027-01-01', 1, 'VOID', 'u', 's');
                INSERT INTO prop_tracker VALUES (14, 1, '2027-01-01', 1, 'PENDING', 'u', NULL);
                INSERT INTO prop_tracker VALUES (15, 2, '2027-01-01', 1, 'WON', 'u', 's');
                INSERT INTO prop_tracker VALUES (16, 1, '2026-12-20', 1, 'WON', 'u', 's');
                INSERT INTO prop_tracker VALUES (17, 1, '2027-01-01', 1, 'WEIRD', 'u', 's');
                INSERT INTO prop_tracker VALUES (18, 1, '2027-01-01', 0, 'WON', 'u', 's');
                INSERT INTO featured_picks VALUES (1, 11, 1, '2027-01-01');
                INSERT INTO featured_picks VALUES (2, 999, 1, '2027-01-01');
                INSERT INTO featured_picks VALUES (3, 12, 7, '2027-01-01');
                INSERT INTO featured_picks VALUES (4, 13, 1, '2027-01-01');
                INSERT INTO featured_picks VALUES (5, 13, 1, '2027-01-01');
                INSERT INTO featured_picks VALUES (6, 16, 1, '2026-12-20');
                """
            )
            connection.commit()
            connection.close()
            before = db_path.read_bytes()

            payload = export_tennis_settlements(db_path, today=date(2027, 1, 2))

            self.assertEqual(db_path.read_bytes(), before)  # read-only
            by_id = {row["source_id"]: row for row in payload["settlements"]}
            self.assertEqual(
                {k: v["status"] for k, v in by_id.items()},
                {
                    "tennis:prop:11": "won",
                    "tennis:prop:12": "lost",
                    "tennis:prop:13": "void",
                    "tennis:prop:18": "won",  # is_value dropped to 0 after repricing
                    "tennis:featured:11": "won",
                },
            )
            self.assertEqual(by_id["tennis:featured:11"]["source_ref"], "prop_tracker#11")
            self.assertTrue(by_id["tennis:prop:13"]["reason"])  # endpoint needs a void reason
            warnings = payload["warnings"]
            self.assertIn("tennis_result_pending:tennis:prop:14", warnings)
            self.assertIn("tennis_result_disputed:tennis:prop:15", warnings)
            self.assertIn("tennis_result_unknown_status:tennis:prop:17:WEIRD", warnings)
            self.assertIn("tennis_featured_unmatched:tennis:featured:999", warnings)
            self.assertIn("tennis_featured_conflict:tennis:featured:12:match_id", warnings)
            self.assertIn("tennis_featured_conflict:tennis:featured:13:duplicate_pick", warnings)
            self.assertNotIn("tennis:prop:16", by_id)       # outside 7-day window
            self.assertNotIn("tennis:featured:16", by_id)

    def _window_db(self, tmp):
        db_path = Path(tmp) / "tennis.db"
        connection = sqlite3.connect(db_path)
        connection.executescript(
            """
            CREATE TABLE matches (
                id INTEGER PRIMARY KEY, match_date TEXT, player_a_id INTEGER,
                player_b_id INTEGER, fixture_status TEXT, source_provider TEXT
            );
            CREATE TABLE match_results (
                id INTEGER PRIMARY KEY, match_id INTEGER,
                winner_player_id INTEGER, source_provider TEXT, score_json TEXT
            );
            CREATE TABLE clv_tracker (
                id INTEGER PRIMARY KEY, recommendation_type TEXT,
                source_id INTEGER, match_id INTEGER, match_date TEXT,
                result_status TEXT, profit_loss_units REAL, updated_at TEXT
            );
            CREATE TABLE combo_tracker (
                id INTEGER PRIMARY KEY, combo_key TEXT, match_date TEXT,
                legs_json TEXT, combo_odds REAL, result_status TEXT,
                profit_loss_units REAL, settled_at TEXT, updated_at TEXT
            );
            CREATE TABLE prop_tracker (
                id INTEGER PRIMARY KEY, match_id INTEGER, match_date TEXT, is_value INTEGER,
                result_status TEXT, updated_at TEXT, settled_at TEXT
            );
            CREATE TABLE featured_picks (
                id INTEGER PRIMARY KEY, prop_id INTEGER, match_id INTEGER, match_date TEXT
            );
            INSERT INTO matches VALUES (1, '2027-01-07', 1, 2, 'OK', 'official');
            -- today = 2027-01-09: window is 2027-01-03 .. 2027-01-09 (seven days)
            INSERT INTO prop_tracker VALUES (1, 1, '2027-01-03', 0, 'WON', 'u', 's1');
            INSERT INTO prop_tracker VALUES (2, 1, '2027-01-02', 1, 'WON', 'u', 's2');
            INSERT INTO prop_tracker VALUES (3, 1, '2027-01-07', 1, 'LOST', 'u', 's3');
            INSERT INTO featured_picks VALUES (1, 3, 1, '2027-01-07');
            INSERT INTO clv_tracker VALUES (7, 'MARKET_LEG', 18706, 1, '2026-06-03', 'LOST', -1, 'old');
            INSERT INTO clv_tracker VALUES (8, 'MARKET_LEG', 42, 1, '2027-01-05', 'WON', 1, 'new');
            """
        )
        connection.commit()
        connection.close()
        return db_path

    def test_prop_window_is_seven_days_and_ignores_date_and_is_value(self):
        from datetime import date

        with tempfile.TemporaryDirectory() as tmp:
            db_path = self._window_db(tmp)
            # The 18:00 run passes yesterday (01-08); prop 3's match was 01-07 and its
            # result only landed later - it must still be proposed.
            payload = export_tennis_settlements(db_path, "2027-01-08", today=date(2027, 1, 9))
            ids = {row["source_id"]: row["status"] for row in payload["settlements"]}
            self.assertEqual(ids.get("tennis:prop:1"), "won")       # today-6, is_value=0
            self.assertEqual(ids.get("tennis:prop:3"), "lost")      # late result
            self.assertEqual(ids.get("tennis:featured:3"), "lost")
            self.assertNotIn("tennis:prop:2", ids)                  # today-7: outside
            # --date narrows only the legacy source: neither clv row is on 01-08.
            self.assertFalse([k for k in ids if k.startswith("tennis:market:")])

    def test_legacy_sources_share_the_window_unless_date_given(self):
        from datetime import date

        with tempfile.TemporaryDirectory() as tmp:
            db_path = self._window_db(tmp)
            full = export_tennis_settlements(db_path, today=date(2027, 1, 9))
            ids = {row["source_id"] for row in full["settlements"]}
            self.assertIn("tennis:market:42", ids)
            self.assertNotIn("tennis:market:18706", ids)  # 2026-06-03 can never be resubmitted
            explicit = export_tennis_settlements(db_path, "2026-06-03", today=date(2027, 1, 9))
            ids = {row["source_id"] for row in explicit["settlements"]}
            self.assertIn("tennis:market:18706", ids)
            self.assertNotIn("tennis:market:42", ids)

    def test_same_source_id_with_different_results_is_dropped_with_warning(self):
        from services.settlement_exporter import _drop_conflicting_proposals

        warnings = []
        rows = [
            {"source_id": "tennis:prop:1", "status": "won"},
            {"source_id": "tennis:prop:1", "status": "lost"},
            {"source_id": "tennis:prop:2", "status": "won"},
            {"source_id": "tennis:prop:2", "status": "won"},
        ]
        kept = _drop_conflicting_proposals(rows, warnings)
        self.assertEqual(kept, [{"source_id": "tennis:prop:2", "status": "won"}])
        self.assertEqual(warnings, ["tennis_batch_conflict:tennis:prop:1:lost/won"])

    def test_nba_exporter_grades_banker_and_combo_from_results_brief(self):
        with tempfile.TemporaryDirectory() as tmp:
            analysis_dir = Path(tmp) / "2026-04-15 NBA Analysis"
            analysis_dir.mkdir()
            (analysis_dir / "Sportsbet_Odds_CHI_WAS.json").write_text(
                json.dumps(
                    {
                        "target_analysis_date": "2026-04-15",
                        "game_tag": "CHI_WAS",
                        "source": "sportsbet.com.au",
                        "player_props": {"PTS": {"Zach LaVine": {"line": "24+", "odds": 1.72}}},
                    }
                ),
                encoding="utf-8",
            )
            text = "# 🏀 NBA Wong Choi — Chicago Bulls @ Washington Wizards\n"
            (analysis_dir / "Game_CHI_WAS_Full_Analysis.md").write_text(text, encoding="utf-8")
            legs = [{"player": "Zach LaVine", "team": "CHI", "market": "pts", "line": 24.0, "price": 1.72,
                     "p_final": 0.74, "desc": "Zach LaVine (CHI) PTS 24+"},
                    {"player": "Jordan Poole", "team": "WAS", "market": "ast", "line": 4.0, "price": 1.23,
                     "p_final": 0.82, "desc": "Jordan Poole (WAS) AST 4+"}]
            (analysis_dir / "Game_CHI_WAS_Full_Analysis.md.market_legs.json").write_text(json.dumps({
                "schema_version": "nba-market-eval-legs/v1",
                "report_sha256": hashlib.sha256(text.encode()).hexdigest(),
                "legs": legs,
                "combos": [{"combo_id": "1", "product_of_leg_prices": 2.12, "legs": legs}],
            }), encoding="utf-8")
            (analysis_dir / "Results_Brief_2026-04-14.json").write_text(
                json.dumps(
                    {
                        "date": "2026-04-14",
                        "games": [
                            {
                                "status": "Final",
                                "away": {"team": "CHI", "score": 110},
                                "home": {"team": "WAS", "score": 105},
                                "players": [
                                    {"name": "Zach LaVine", "pts": 30, "reb": 5, "ast": 4, "fg3m": 3},
                                    {"name": "Jordan Poole", "pts": 20, "reb": 2, "ast": 3, "fg3m": 2},
                                ],
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )

            payload = export_nba_settlements(analysis_dir)

            self.assertEqual(payload["validation_status"], "valid")
            banker = next(row for row in payload["settlements"] if row["source_id"].endswith(":banker"))
            combo = next(row for row in payload["settlements"] if row["source_id"].endswith(":combo:1"))
            self.assertEqual(banker["status"], "won")
            self.assertEqual(combo["status"], "lost")
            self.assertEqual([leg["status"] for leg in combo["legs"]], ["won", "lost"])


class NbaNameMatchingTests(unittest.TestCase):
    """2026-10-22: GSW_LAL combos 1/2/3/X were dropped as 'leg unresolved' because the
    Results Brief spells 'Luka Dončić' and the report 'Luka Doncic'."""

    def test_normalise_name_is_accent_insensitive(self):
        from services.settlement_exporter import _normalise_name
        self.assertEqual(_normalise_name("Luka Dončić"), _normalise_name("Luka Doncic"))
        self.assertEqual(_normalise_name("Nikola Jokić"), _normalise_name("Nikola Jokic"))
        self.assertEqual(_normalise_name("Đorđe Petrović"), _normalise_name("Dorde Petrovic"))
        self.assertEqual(_normalise_name("Jaime Jaquez Jr."), _normalise_name("jaime jaquez jr"))
        self.assertNotEqual(_normalise_name("Luka Doncic"), _normalise_name("Luka Dokic"))

    def test_leg_resolves_against_accented_box_score_name(self):
        from services.settlement_exporter import _settle_nba_leg
        game = {"players": [{"name": "Luka Dončić", "minutes": "29:42", "pts": 28, "reb": 6, "ast": 5}]}
        leg = {"player": "Luka Doncic", "stat": "PTS", "line": 30.0, "selection": "Luka Doncic (LAL) PTS 30+",
               "market": "Player PTS", "odds": 1.48}
        settled = _settle_nba_leg(game, leg, "Results_Brief_x.json")
        self.assertIsNotNone(settled)
        self.assertEqual(settled["status"], "lost")
        self.assertEqual(settled["result_value"], 28)


if __name__ == "__main__":
    unittest.main()


def test_suspended_partial_box_sgm_matches_tracking(tmp_path, monkeypatch):
    from services import settlement_exporter, nba_tracking
    folder = tmp_path / '2026-10-21 NBA Analysis'
    folder.mkdir()
    game = {'status': 'Suspended', 'away': {'team': 'BOS'}, 'home': {'team': 'DET'},
            'players': [{'name': 'Player A', 'pts': 30, 'minutes': '20:00'}]}
    (folder / 'Results_Brief_2026-10-20.json').write_text(json.dumps({'games': [game]}))
    rec = {'id': 'sgm', 'event_name': 'BOS @ DET', 'bet_type': 'combo',
           'legs': [{'player': 'Player A', 'stat': 'pts', 'line': 10, 'selection': 'Player A'}]}
    monkeypatch.setattr(settlement_exporter, 'export_nba_snapshot', lambda *a, **kw: {'recommendations': [rec]})
    proposal = export_nba_settlements(folder)['settlements'][0]
    reason = settlement_exporter.game_void_reason(game)
    tracking_state, _ = nba_tracking.settle_sgm(2.0, ['void' if reason else 'won'])
    assert proposal['status'] == tracking_state == 'void'
    assert proposal['reason'] == 'game_postponed'


def test_nba_combo_dnp_matches_roi(tmp_path, monkeypatch):
    from services import settlement_exporter
    from nba_game_void import combo_outcome
    folder = tmp_path / '2026-10-21 NBA Analysis'
    folder.mkdir()
    game = {'status': 'Final', 'away': {'team': 'BOS'}, 'home': {'team': 'DET'},
            'players': [{'name': 'Player A', 'pts': 30, 'minutes': '20:00'},
                        {'name': 'Player B', 'minutes': '0:00', 'comment': 'DNP'}]}
    (folder / 'Results_Brief_2026-10-20.json').write_text(json.dumps({'games': [game]}))
    legs = [{'player': 'Player A', 'stat': 'pts', 'market': 'pts', 'line': 10, 'selection': 'Player A'},
            {'player': 'Player B', 'stat': 'pts', 'market': 'pts', 'line': 10, 'selection': 'Player B'}]
    rec = {'id': 'sgm', 'event_name': 'BOS @ DET', 'bet_type': 'combo', 'legs': legs}
    monkeypatch.setattr(settlement_exporter, 'export_nba_snapshot', lambda *a, **kw: {'recommendations': [rec]})
    proposal = export_nba_settlements(folder)['settlements'][0]
    assert proposal['status'] == combo_outcome(['hit', 'void']) == 'void'
    assert [leg['status'] for leg in proposal['legs']] == ['won', 'void']


def test_nba_unfinished_game_is_not_settled(tmp_path, monkeypatch):
    from services import settlement_exporter as s
    folder = tmp_path / '2026-12-14 NBA Analysis'
    folder.mkdir()
    (folder / 'Results_Brief_1.json').write_text('{}')
    monkeypatch.setattr(s, 'export_nba_snapshot', lambda *a, **k: {'recommendations': [{'id': 'pick', 'event_name': 'game'}]})
    monkeypatch.setattr(s, '_find_nba_game', lambda *a: {'status': '3rd Quarter'})
    monkeypatch.setattr(s, 'game_void_reason', lambda game: None)
    monkeypatch.setattr(s, '_settle_nba_leg', lambda *a: {'status': 'lost'})
    result = s.export_nba_settlements(folder)
    assert result['settlements'] == []
    assert 'nba_result_unconfirmed:pick' in result['warnings']


def test_alias_identity_reaches_dashboard_proposals(tmp_path, monkeypatch):
    from services import settlement_exporter as s
    from services.multisport_exporter import nba_combos, _build_nba_bankers

    folder = tmp_path / '2026-12-21 NBA Analysis'
    folder.mkdir()
    brief = {'games': [{'away': {'team': 'HOU'}, 'home': {'team': 'TOR'}, 'status': 'Final',
                        'players': [{'name': 'Jabari Smith Jr.', 'team': 'HOU', 'minutes': '25', 'reb': 4}]}]}
    result = folder / 'Results_Brief_2026-12-21.json'
    result.write_text(json.dumps(brief))
    leg = {'player': 'Jabari Smith', 'roster_name': 'Jabari Smith Jr.', 'player_id': '4432639',
           'team': 'HOU', 'market': 'reb', 'line': 6, 'price': 1.5, 'p_final': .8}
    combo = nba_combos({'combos': [{'combo_id': '1', 'sportsbet_sgm_price': 2.1, 'legs': [leg]}]},
                       '2026-12-21', 'HOU_TOR', [])[0]
    banker = _build_nba_bankers([combo])[0]
    monkeypatch.setattr(s, 'export_nba_snapshot', lambda *a, **kw: {'recommendations': [combo, banker]})
    monkeypatch.setattr(s.nba_market_ledger, 'read_rows', lambda *a: [])
    def proposals():
        return s.export_nba_settlements(folder)['settlements']
    assert [p['status'] for p in proposals()] == ['lost', 'lost']
    assert [p['status'] for p in proposals()] == ['lost', 'lost']
    combo['legs'][0]['player_id'] = 'wrong'
    banker['settlement_contract']['player_id'] = 'wrong'
    assert proposals() == []
    combo['legs'][0]['player_id'] = '4432639'
    banker['settlement_contract']['player_id'] = '4432639'
    brief['games'][0]['status'] = 'In Progress'
    result.write_text(json.dumps(brief))
    assert proposals() == []
    brief['games'][0]['status'] = 'Final'
    brief['games'][0]['players'] = []
    result.write_text(json.dumps(brief))
    assert proposals() == []
