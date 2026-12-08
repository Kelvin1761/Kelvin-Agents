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


def test_postponed_verdict_overrides_rescheduled_final(tmp_path, monkeypatch):
    from services import settlement_exporter
    folder = tmp_path / '2026-04-15 NBA Analysis'
    folder.mkdir()
    (folder / 'Postponed_Voids.json').write_text(json.dumps({'CHI_WAS': {
        'void_reason': 'postponed_no_result', 'rule': '48h',
        'tip_utc': '2026-04-14T00:00:00+00:00', 'decided_at_utc': '2026-04-16T00:00:00+00:00'}}))
    (folder / 'Results_Brief_2026-04-14.json').write_text(json.dumps({'games': [{
        'status': 'Final', 'away': {'team': 'CHI'}, 'home': {'team': 'WAS'},
        'players': [{'name': 'A', 'pts': 30}]}]}))
    monkeypatch.setattr(settlement_exporter, 'export_nba_snapshot', lambda *a, **kw: {
        'recommendations': [{'id': 'nba:test', 'event_name': 'CHI @ WAS', 'bet_type': 'single'}]})
    result = settlement_exporter.export_nba_settlements(folder)
    proposal = result['settlements'][0]
    assert proposal['status'] == 'void'
    assert proposal['source_ref'] == 'Postponed_Voids.json'
    assert len(proposal['evidence_sha256']) == 64
