"""nba_engine.books：Sportsbet 同 Ladbrokes 穩膽共用嘅門檻／重新定價（Kelvin 2026-12-03）。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from nba_engine import books, run  # noqa: E402
from nba_engine.legs import CATEGORY  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))


def test_threshold_is_shared_and_strict():
    assert run.MIN_SGM_PRICE is books.MIN_SGM_PRICE == 2.0
    assert books.bettable(2.0) and books.bettable(2.23)
    assert not books.bettable(1.99) and not books.bettable(None) and not books.bettable(True) and not books.bettable('2.5')


def test_odds_key_is_inverse_of_engine_category():
    assert books.ODDS_KEY == {v: k for k, v in CATEGORY.items()}
    assert books.ODDS_KEY['FG3M'] == 'threes_made'


def test_reprice_swaps_price_only_and_drops_unpriced():
    from test_engine import leg
    a, b = leg('A', stat='PTS', line=20.0, price=1.5), leg('B', price=1.4)
    out = books.reprice([a, b], lambda x: 1.6 if x.player == 'A' else None)
    assert len(out) == 1 and out[0].price == 1.6 and out[0].player == 'A'
    assert out[0].p_final == a.p_final   # 模型機率唔因莊家改
    assert a.price == 1.5   # 原本嗰條腿唔郁
