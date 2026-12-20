"""Local UTR evidence audit. Match tie-breaks cannot stand in for games."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, date
import hashlib
import re
from typing import NamedTuple

from bs4 import BeautifulSoup
from public_itf import _pair, _text, complete, normalise_player_name

EVENT = re.compile(r"https://www\.tennis\.com/tournaments/(utr-ptt-([a-z-]+)-(men|women)-[0-9]{2})"
                   r"\?date=(\d{4}-\d\d-\d\d)")
# Exact source labels only. Melbourne and Craigieburn are NOT assumed interchangeable.
CITIES = {'boca-raton': 'Boca Raton USA', 'newport-beach': 'Newport Beach USA',
          'carvoeiro': 'Carvoeiro POR', 'phan-thiet': 'Phan Thiet VIE'}
MONTHS = 'January February March April May June July August September October November December'.split()


class UtrRow(NamedTuple):
    day: date
    event: str | None
    pair: tuple[str, str] | None
    score_type: str
    winner: str
    sets: tuple[tuple[int, int], ...]


def _class(tag, label):
    return any(s.endswith('__' + label) for s in tag.get('class', []))


def _side(name):
    if name.count(',') != 1:
        return None
    family, first = (s.strip() for s in name.split(','))
    given = normalise_player_name(first)
    if not given or not normalise_player_name(family):
        return None
    short = normalise_player_name(given[0] + '. ' + family)
    # The site's links omit apostrophes and hyphenate other name components.
    slug = normalise_player_name(given[0] + ' ' + family.replace("'", "").replace("’", ""))
    return short, slug.replace(' ', '-')


def _extract(article, names):
    if [_text(n) for n in article.select('[class*="__statusRow"]')] != ['Completed']:
        return "unfinished_or_exception", None
    rows = [x for x in article.find_all("div") if _class(x, "competitorRow")]
    if len(rows) != 2:
        return "layout", None
    identities = [_side(name) for name in names]
    if (not all(identities) or len({s for s, _ in identities}) != 2
            or len({slug for _, slug in identities}) != 2):
        return "ambiguous_names", None
    link = article.select_one('a[aria-label^="Match details: "]')['href']
    if link.split('/matches/')[1][:-11] != '-vs-'.join(slug for _, slug in identities):
        return "link_order", None
    side = []
    for tag, (short, _) in zip(rows, identities):
        labels = [_text(q) for q in tag.find_all("span") if _class(q, "name")]
        if len(labels) != 1:
            return "layout", None
        if normalise_player_name(labels[0]) != short:
            return "player_order", None
        grids = tag.select('[aria-label="Set scores"]')
        if len(grids) != 1:
            return "layout", None
        games = [_text(x) for x in grids[0].find_all('span') if _class(x, "games")]
        if len(games) not in (2, 3) or any(not re.fullmatch(r"(?:0|[1-9]\d?)", v) for v in games):
            return "layout", None
        side.append(tuple(map(int, games)))
    losers = [i for i, tag in enumerate(rows) if _class(tag, 'loser')]
    if len(losers) != 1 or len(side[0]) != len(side[1]):
        return 'layout', None
    winner = 1 - losers[0]
    grid = tuple(zip(side[winner], side[1-winner]))
    if len(grid) == 3 and max(grid[-1]) >= 10:
        # Retain separate diagnostics only. Never turn breaker points into games.
        return "match_tiebreak", None
    if not complete(" ".join(f"{x}-{y}" for x, y in grid)):
        return "score_unverified", None
    return 'ordinary_sets', (normalise_player_name(names[winner]), grid)


def parse(page, receipt, cutoff):
    if not isinstance(page, bytes) or not 0 < len(page) <= 6_000_000:
        raise ValueError("size")
    if hashlib.sha256(page).hexdigest() != receipt['sha']:
        raise ValueError("changed bytes")
    stamp = datetime.fromisoformat(receipt["at"])
    match = EVENT.fullmatch(receipt["url"])
    if not match or stamp.tzinfo is None or cutoff.tzinfo is None or stamp > cutoff:
        raise ValueError("source or time")
    slug, city, field, target = match.groups()
    day = date.fromisoformat(target)
    if stamp.date() < day:
        raise ValueError('future board')
    title = 'UTR PTT ' + slug.removeprefix('utr-ptt-').replace('-', ' ').title()
    soup = BeautifulSoup(page.decode('utf-8', 'strict'), 'html.parser')
    if ([_text(t) for t in soup.select("title")] != [
            f"{title} - {MONTHS[day.month-1]} {day.day}, {day.year} | Tennis.com"]
            or {_text(t) for t in soup.select("h1")} != {title}
            or [x.get('href') for x in soup.select("link[rel=canonical]")] != [receipt["url"]]):
        raise ValueError("event metadata")
    links = soup.select('a[aria-label^="Match details: "]')
    if not links:
        raise ValueError('no scoreboard')
    observed = []
    event = ('UTR ' + field.title() + ' ' + CITIES[city]) if city in CITIES else None
    for link in links:
        article = link.parent
        if article.name != 'article' or len(article.select('a[href*="/matches/"]')) != 1:
            raise ValueError('ambiguous match link')
        href = link.get('href', '')
        if not re.fullmatch(r'/tournaments/' + re.escape(slug) + r'/matches/[a-z0-9-]+-vs-[a-z0-9-]+-\d{4}-\d\d-\d\d', href):
            raise ValueError('match link')
        when = date.fromisoformat(href[-10:])
        if abs((when-day).days) > 1:
            raise ValueError("date range")
        names = link['aria-label'].removeprefix('Match details: ').split(' vs ')
        headings = [_text(n) for n in article.select('span[class*="__label"]')]
        if len(names) != 2 or field.title()+"'s Singles" not in headings:
            raise ValueError("singles identity")
        reason, data = _extract(article, names)
        observed.append(UtrRow(when, event, _pair(*names), reason, *(data or ('', ()))))
    return observed, dict(Counter(r.score_type for r in observed))
