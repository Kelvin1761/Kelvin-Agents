from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from generate_static import _merge_sports_feed


def feed(tracking, status="valid"):
    return {
        "schema_version": 2,
        "sports": {
            "tennis": {
                "validation_status": status,
                "analysis_run_id": "tennis:2026-10-27",
                "recommendations": [],
                "tracking": tracking,
            }
        },
    }


def test_other_domain_publish_preserves_tennis_history_as_stale():
    old = feed({"status": "valid", "records": [{"id": "a", "day": "2026-10-25"}], "actual_bets": [{"id": "live"}]})
    result = _merge_sports_feed(old, {"schema_version": 2, "sports": {}})
    assert result["sports"]["tennis"]["tracking"]["records"] == [{"id": "a", "day": "2026-10-25"}]
    assert result["sports"]["tennis"]["tracking"]["status"] == "stale"


def test_partial_local_dates_cannot_erase_saved_history():
    old = feed(
        {
            "status": "valid",
            "records": [{"id": "old", "day": "2026-10-25"}, {"id": "replace", "day": "2026-10-26"}],
            "actual_bets": [{"id": "live"}],
        }
    )
    new = feed(
        {
            "status": "valid",
            "records": [{"id": "new", "day": "2026-10-26"}],
            "covered_dates": ["2026-10-26"],
            "source_counts": {},
            "actual_bets": [],
        }
    )
    result = _merge_sports_feed(old, new)["sports"]["tennis"]["tracking"]
    assert {r["id"] for r in result["records"]} == {"old", "new"}
    assert result["actual_bets"] == [{"id": "live"}]


def test_authoritative_native_actual_table_can_report_no_actual_bets():
    old = feed({"status": "valid", "records": [], "actual_bets": [{"id": "live"}]})
    new = feed({"status": "valid", "records": [], "actual_bets": [], "source_counts": {"prop_live_bets": 0}})
    assert _merge_sports_feed(old, new)["sports"]["tennis"]["tracking"]["actual_bets"] == []


def test_stale_history_cannot_restore_a_withdrawn_trial_label():
    old = feed({"status": "valid", "records": [{"id": "a", "day": "2026-12-28"}],
                "ml_alone_trial": {"label": "試上線・forward 監察中"}})
    for status in ("valid", "unavailable"):
        new = feed({"status": status, "records": []})
        result = _merge_sports_feed(old, new)["sports"]["tennis"]["tracking"]
        assert result["records"] == old["sports"]["tennis"]["tracking"]["records"]
        assert "ml_alone_trial" not in result
    # 新匯出仍可核實模型開住，就算要沿用舊注，仍顯示今次嘅標籤。
    new = feed({"status": "unavailable", "ml_alone_trial": {"label": "最新試行標籤"}})
    result = _merge_sports_feed(old, new)["sports"]["tennis"]["tracking"]
    assert result["status"] == "stale"
    assert result["ml_alone_trial"] == new["sports"]["tennis"]["tracking"]["ml_alone_trial"]
