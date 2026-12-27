"""外隊馬標籤（決定 4）：烙號數字 ≥ 800 先算外隊馬；純顯示、唔入分。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from hkjc_racing_engine import tags  # noqa: E402


def test_foreign_detection_and_tag():
    assert tags.is_foreign({"horse_code": "J816"}) and not tags.is_foreign({"horse_code": "J216"})
    assert not tags.is_foreign({})
    assert tags.is_foreign({"hkjc_horse_id": "HK_2025_J816"})
    out = tags._foreign_tag({"horse_code": "H821"})
    assert len(out) == 1 and out[0]["label"] == "外隊馬・資料不足，排名參考性低" and out[0]["scored"] is False
    assert tags._foreign_tag({"horse_code": "K503"}) == []


def test_tag_shows_paper_rank_and_covers_zero_start_pp():
    pp = {"horse_code": "M186", "foreign_assessment": {"import_category": "PP"}}
    out = tags._foreign_tag(pp, {"paper_rank": 4, "neutral_rank": 9})
    assert len(out) == 1 and out[0]["scored"] is False and out[0]["impact"] is None
    for text in ("用中性分", "第 4 名", "第 9 名", "約 0.8 位", "未入分", "樣本細"):
        assert text in out[0]["why"]
    assert "冇紙上海外往績名次" in tags._foreign_tag(pp)[0]["why"]
    assert tags._foreign_tag({**pp, "hk_starts": 3}) == []


def test_official_category_takes_priority_over_legacy_code():
    assert tags.is_foreign({"horse_code": "P411", "import_category": "VIS"})
    assert not tags.is_foreign({"horse_code": "M901", "import_category": "PP"})
    assert not tags.is_foreign({"_data": {"pdf_overseas_races": [{"rank": "1"}]}})


def test_withdrawn_foreign_result_not_presented_as_fact():
    root = next(p for p in Path(__file__).resolve().parents if (p / 'AGENTS.md').is_file())
    files = [
        root / '.agents/skills/hkjc_racing/hkjc_daily_auto/hkjc_forward_tracker.py',
        root / '.agents/skills/shared_racing/scripts/explain_model.py',
        root / 'Wong Choi 模型說明/HKJC Wong Choi 模型說明.md',
        root / 'Wong Choi 模型說明/HKJC Wong Choi 模型說明.html',
    ]
    texts = [tags._foreign_tag({'horse_code': 'H821'})[0]['why']]
    texts += [path.read_text(encoding='utf-8') for path in files]
    assert all('約 0.9 位' not in text for text in texts)
