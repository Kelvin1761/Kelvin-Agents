from datetime import date, timedelta
import inventory


def test_no_heldout_or_straddling_indexes():
    assert inventory.eligible(date(2026, 2, 8))
    assert not inventory.eligible(date(2026, 2, 9))
    for s in inventory.dev_inventory.NBA_HOLDOUT_DAYS:
        day = date.fromisoformat(s)
        assert not inventory.eligible(day)
        assert not (inventory.eligible(day - timedelta(days=1)) and inventory.eligible(day))
    assert not inventory.eligible(inventory.dev_inventory.CUTOFF)
