import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from hkjc_racing_engine._facts import HorseFacts


class Facts(HorseFacts):
    def __init__(self, rows):
        self.data = {"hk_history": rows}
        self.horse_data = {"jockey": "陳"}
        self.race_context = {"race_date": "2023-10-01"}

    def _clean(self, value):
        return str(value or "").strip()

    def _recent_jockey_horse_record(self, jockey):
        return None

    def _recent_jockey_history_rows(self):
        return [{"jockey": "其他", "finish": "1"}]


def test_c1_off_by_default_and_on(monkeypatch):
    facts = Facts([{"date": "2023-09-01", "jockey": "陳", "placing": 1},
                   {"date": "2023-06-01", "jockey": "陳", "placing": 3}])
    monkeypatch.delenv("WC_HKJC_JT_C1", raising=False)
    assert facts._current_jockey_horse_record() is None
    monkeypatch.setenv("WC_HKJC_JT_C1", "1")
    assert facts._current_jockey_horse_record()["place_rate"] == 100


def test_c1_future_same_day_ambiguity_and_season():
    rows = [{"date": "2023-09-01", "jockey": "陳", "placing": 2},
            {"date": "2022-08-31", "jockey": "陳", "placing": 1}]
    facts = Facts(rows)
    before = facts._profile_jockey_horse_record("陳")
    rows.extend([{"date": "2023-10-01", "jockey": "陳", "placing": 1},
                 {"date": "2024-01-01", "jockey": "陳", "placing": 1},
                 {"date": "bad", "jockey": "陳", "placing": 1}])
    assert facts._profile_jockey_horse_record("陳") == before
    rows.append({"date": "2023-09-01", "jockey": "陳", "placing": 2})
    assert facts._profile_jockey_horse_record("陳") is None
