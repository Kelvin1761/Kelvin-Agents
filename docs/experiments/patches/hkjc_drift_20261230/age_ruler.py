"""Canonical dev v5.2, restricted to dates with the registered two-year context."""
import sys
from pathlib import Path
from calendar_days import comparison_days

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / ".agents/skills/hkjc_racing/hkjc_reflector/scripts"))
import hkjc_replay_compare_v5 as v52

official_scored = v52.dev_scored_keys


def age_scored(baseline, keys):
    dates = set(comparison_days(r["date"] for r in baseline.values()))
    return [k for k in official_scored(baseline, keys) if baseline[k]["date"] in dates]


if __name__ == "__main__":
    if sys.argv[sys.argv.index("--window") + 1] != "dev":
        raise ValueError("dev only")
    v52.dev_scored_keys = age_scored
    v52.main()
