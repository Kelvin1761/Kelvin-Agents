from datetime import datetime, timezone
import hashlib
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from public_utr import parse
from public_itf import coverage
from test_public_itf import fixture

URL = 'https://www.tennis.com/tournaments/utr-ptt-phan-thiet-men-05?date=2026-12-17'
AT = datetime(2026, 12, 20, tzinfo=timezone.utc)


def player(name, scores, lost):
    cls = 'abc__competitorRow' + (' zz__loser' if lost else '')
    cells = ''.join(f'<span class="x__games">{s}</span>' for s in scores)
    return (f'<div class="{cls}"><span class="tag__name">{name}</span>'
            f'<div aria-label="Set scores">{cells}</div></div>')


def make(a=(6, 1, 3), b=(3, 6, 6)):
    return f"""<title>UTR PTT Phan Thiet Men 05 - December 17, 2026 | Tennis.com</title>
    <h1>UTR PTT Phan Thiet Men 05</h1><link rel="canonical" href="{URL}">
    <article><a href="/tournaments/utr-ptt-phan-thiet-men-05/matches/s-second-vs-j-first-2026-12-17"
     aria-label="Match details: Second, Sam vs First, Jane"></a>
    <span class="tag__label">Men's Singles</span><div class="head__statusRow">Completed</div>
    {player("S. Second", a, True)}{player("J. First", b, False)}</article>"""


def read(html, **updates):
    raw = html.encode()
    receipt = dict(url=URL, at=AT.isoformat(), sha=hashlib.sha256(raw).hexdigest())
    return parse(raw, {**receipt, **updates}, AT)[0][0]


def test_normal_sets_are_oriented_winner_first():
    r = read(make())
    assert r.sets == ((3, 6), (6, 1), (6, 3)) and r.winner == 'jane first'
    assert r.event == 'UTR Men Phan Thiet VIE' and r.pair == ('jane first', 'sam second')
    assert read(make((4, 6), (6, 7))).score_type == 'ordinary_sets'


@pytest.mark.parametrize('a,b,kind', [
    ((6, 1, 8), (3, 6, 10), 'match_tiebreak'), ((6, 1, 11), (3, 6, 13), 'match_tiebreak'),
    ((6, 1, 2), (3, 6, 3), 'score_unverified'), ((6, 6), (4, 2), 'score_unverified'),
    ((6,), (4,), 'layout'), ((6, 4), (4, 6, 6), 'layout')])
def test_no_breaker_points_or_incomplete_games_as_ordinary_sets(a, b, kind):
    r = read(make(a, b))
    assert r.score_type == kind and not r.sets and r.winner == ''


@pytest.mark.parametrize(('old', 'new', 'kind'), [
    ('Completed', 'Completed Retired', 'unfinished_or_exception'),
    ('Completed', 'Completed Walkover', 'unfinished_or_exception'),
    ('Completed', 'Live', 'unfinished_or_exception'),
    ('S. Second', 'J. First', 'player_order'),
    ('zz__loser', 'zz__other', 'layout')])
def test_inconsistent_or_retired_cannot_carry_a_score(old, new, kind):
    r = read(make().replace(old, new))
    assert r.score_type == kind and not r.sets


@pytest.mark.parametrize(('old', 'new'), [
    ("Men's Singles", "Men's Doubles"), ("December 17", "December 18"),
    ('j-first-2026-12-17', 'j-first-2026-12-19'), ('/matches/', '/upcoming/'),
    ('Match details:', 'Predictions:'), ('canonical', 'other')])
def test_invalid_metadata_is_rejected(old, new):
    with pytest.raises(ValueError):
        read(make().replace(old, new))


def test_future_receipt_and_ambiguous_city_do_not_resolve():
    with pytest.raises(ValueError):
        read(make(), at='2026-12-20T10:00:00Z')
    with pytest.raises(ValueError):
        read(make(), sha='0'*64)
    src = make().replace('Phan Thiet', 'Melbourne').replace('phan-thiet', 'melbourne')
    assert read(src, url=URL.replace('phan-thiet', 'melbourne')).event is None


def test_utr_provider_never_clears_disagreed_dates_duplicate_or_breaker():
    db = fixture()
    db.rollback()
    db.execute('pragma query_only=off')
    db.execute("UPDATE tournaments SET name='UTR Men Phan Thiet VIE'")
    db.commit()
    db.execute('pragma query_only=on')
    db.execute('BEGIN')
    a = read(make())
    b = read(make((6,1,10), (3,6,12)))
    for rows, code in (([a], 'possible_adjacent_day'), ([a,a], 'ambiguous'), ([b], 'match_tiebreak')):
        result = coverage(db, '2026-12-18', rows, tour_kind='UTR')
        assert result['rows'] == {code: 2} and not result["allow_settlement"]
    db.close()


@pytest.mark.parametrize(('old', 'new', 'kind'), [
    ('s-second-vs-j-first', 'j-first-vs-s-second', 'link_order'),
    ('s-second-vs-j-first', 's-second-vs-j-other', 'link_order'),
    ('S. Second', 'S. Other Second', 'player_order'),
    ('Second, Sam', 'First, Julia', 'ambiguous_names'),
    ('Second, Sam', 'Sam Second', 'ambiguous_names')])
def test_same_initial_or_unverifiable_match_link_cannot_become_evidence(old, new, kind):
    row = read(make().replace(old, new))
    assert row.score_type == kind and row.winner == '' and not row.sets


def test_full_multi_token_family_name_and_apostrophe_required():
    s = make().replace("Second, Sam", "O'Neil Cruz, Sam").replace(
        "S. Second", "S. O'Neil Cruz").replace("s-second-vs", "s-oneil-cruz-vs")
    assert read(s).score_type == 'ordinary_sets'
    assert read(s.replace("S. O'Neil Cruz", "S. Cruz")).score_type == 'player_order'
