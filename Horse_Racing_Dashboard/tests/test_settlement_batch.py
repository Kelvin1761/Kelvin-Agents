import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo


DASHBOARD_DIR = Path(__file__).resolve().parents[1]
if str(DASHBOARD_DIR) not in sys.path:
    sys.path.insert(0, str(DASHBOARD_DIR))

import settle_dashboard_bets  # noqa: E402
from settle_dashboard_bets import apply_batch, build_settlement_batch, tennis_warning_lines  # noqa: E402


def _prop_db(path: Path) -> Path:
    today = datetime.now(ZoneInfo("Australia/Sydney")).date().isoformat()
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.executescript(
        f"""
        CREATE TABLE prop_tracker (
            id INTEGER PRIMARY KEY, match_id INTEGER, match_date TEXT, is_value INTEGER,
            result_status TEXT, updated_at TEXT, settled_at TEXT
        );
        INSERT INTO prop_tracker VALUES (5, 1, '{today}', 1, 'WON', 'u', 's');
        """
    )
    connection.commit()
    connection.close()
    return path


class SettlementBatchTests(unittest.TestCase):
    def test_batch_is_empty_and_explains_missing_result_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Keep the developer machine's real ~/.wongchoi_tennis_db out of this test.
            with patch.dict("os.environ", {"WC_TENNIS_DB_PATH": str(Path(tmp) / "missing.db")}):
                payload = build_settlement_batch(Path(tmp))

        self.assertEqual(payload["summary"], {"total": 0, "tennis": 0, "nba": 0})
        self.assertEqual(payload["sources"]["tennis"]["validation_status"], "unavailable")
        self.assertEqual(payload["sources"]["nba"]["validation_status"], "unavailable")

    def test_production_run_finds_live_db_through_home_pointer(self):
        # Mirrors the 18:00 job: repo root (~/wongchoi-scheduler) has no
        # tennis-wong-choi/tennis_wc.db; the live DB is only behind the pointer.
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            home.mkdir()
            scheduler_root = Path(tmp) / "wongchoi-scheduler"
            scheduler_root.mkdir()
            live_db = _prop_db(Path(tmp) / "Antigravity-repo" / "tennis-wong-choi" / "tennis_wc.db")
            (home / ".wongchoi_tennis_db").write_text(f"{live_db}\n", encoding="utf-8")
            with patch.dict("os.environ", {"WC_TENNIS_DB_PATH": ""}):
                with patch.object(Path, "home", return_value=home):
                    payload = build_settlement_batch(scheduler_root)

        self.assertEqual(payload["summary"]["tennis"], 1)
        self.assertEqual(payload["settlements"][0]["source_id"], "tennis:prop:5")
        self.assertNotIn("tennis_database_not_found", payload["sources"]["tennis"]["warnings"])

    def test_production_resolver_is_the_generate_static_one(self):
        from services.tennis_db_location import resolve_tennis_db_path

        self.assertIs(settle_dashboard_bets.resolve_tennis_db_path, resolve_tennis_db_path)
        source = (DASHBOARD_DIR / "generate_static.py").read_text(encoding="utf-8")
        self.assertIn(
            "from services.tennis_db_location import resolve_tennis_db_path as _resolve_tennis_db_path",
            source,
        )

    def test_explicit_env_path_and_missing_pointer_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            live_db = _prop_db(Path(tmp) / "live.db")
            with patch.dict("os.environ", {"WC_TENNIS_DB_PATH": str(live_db)}):
                self.assertEqual(build_settlement_batch(Path(tmp))["summary"]["tennis"], 1)
            with patch.dict("os.environ", {"WC_TENNIS_DB_PATH": str(Path(tmp) / "gone.db")}):
                payload = build_settlement_batch(Path(tmp))
        self.assertIn("tennis_database_not_found", payload["sources"]["tennis"]["warnings"])

    def test_batch_includes_native_tennis_tracker_settlement(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "tennis.db"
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
                INSERT INTO matches VALUES (1, '2026-07-25', 1, 2);
                INSERT INTO match_results VALUES (1, 1, 1, 'official', '{}');
                INSERT INTO clv_tracker VALUES (
                    1, 'MARKET_LEG', 99, 1, '2026-07-25',
                    'WON', 1.1, '2026-07-26T00:00:00Z'
                );
                """
            )
            connection.commit()
            connection.close()

            payload = build_settlement_batch(
                root,
                target_date="2026-07-25",
                tennis_db=db_path,
            )

        self.assertEqual(payload["summary"]["total"], 1)
        self.assertEqual(payload["settlements"][0]["source_id"], "tennis:market:99")
        self.assertEqual(payload["settlements"][0]["status"], "won")


class ApplyBatchTests(unittest.TestCase):
    def test_over_limit_batch_errors_and_is_never_split(self):
        proposals = [{"source_id": f"tennis:prop:{i}"} for i in range(501)]
        with patch.object(settle_dashboard_bets.urllib.request, "urlopen") as urlopen:
            with self.assertRaisesRegex(RuntimeError, "501 proposals"):
                apply_batch({"settlements": proposals}, "https://example.invalid/api/settlements")
        urlopen.assert_not_called()

    def test_within_limit_batch_is_one_post(self):
        class _Response:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                return json.dumps({"success": True, "applied": [], "skipped": []}).encode()

        proposals = [{"source_id": f"tennis:prop:{i}"} for i in range(500)]
        with patch.object(settle_dashboard_bets.urllib.request, "urlopen", return_value=_Response()) as urlopen:
            apply_batch({"settlements": proposals}, "https://example.invalid/api/settlements")
        self.assertEqual(urlopen.call_count, 1)
        sent = json.loads(urlopen.call_args.args[0].data)
        self.assertEqual(len(sent["settlements"]), 500)


class WarningOutputTests(unittest.TestCase):
    def test_only_actionable_prop_featured_warnings_are_listed(self):
        lines = tennis_warning_lines([
            "tennis_result_pending:tennis:prop:1",
            "tennis_result_pending:tennis:featured:1",
            "tennis_result_disputed:tennis:prop:2",
            "tennis_featured_unmatched:tennis:featured:9",
            "tennis_batch_conflict:tennis:prop:3:lost/won",
            "tennis_combo_tracker_disagreement:abc",
            "missing_tennis_table:clv_tracker",
        ])
        self.assertEqual(lines, [
            "⚠️ tennis settlement: tennis_result_disputed:tennis:prop:2",
            "⚠️ tennis settlement: tennis_featured_unmatched:tennis:featured:9",
            "⚠️ tennis settlement: tennis_batch_conflict:tennis:prop:3:lost/won",
            "ℹ️ tennis settlement: 另有 4 條警告（未結算或舊來源），未逐條列出",
        ])
        self.assertEqual(tennis_warning_lines([]), [])


if __name__ == "__main__":
    unittest.main()
