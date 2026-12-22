"""Resolve previously established card/result candidates; no data is read here.

A result's score is the fraction of a card's roster present in that result.
Only a unique highest score can win. A card claiming multiple results is
ambiguous and receives none; all other competing cards are dropped entirely.
This helper does not generate candidates or write corrected data.
"""
from collections import defaultdict
from fractions import Fraction


def resolve_candidates(candidates):
    """Input: (card_id, result_id, matched, roster_size); return assignments, drops."""
    by_result = defaultdict(dict)
    for card, result, matched, size in candidates:
        if size <= 0 or matched < 0 or matched > size:
            raise ValueError('invalid overlap')
        score = Fraction(matched, size)
        if card in by_result[result] and by_result[result][card] != score:
            raise ValueError('conflicting duplicate candidate')
        by_result[result][card] = score
    claims = defaultdict(list)
    dropped = set()
    for result, cards in by_result.items():
        best = max(cards.values())
        winners = [c for c, score in cards.items() if score == best]
        if len(winners) != 1:
            dropped.update(cards)
            continue
        winner = winners[0]
        claims[winner].append(result)
        dropped.update(c for c in cards if c != winner)
    # Do not rematch a loser or allow a card to consume multiple result races.
    assignments = {c: results[0] for c, results in claims.items()
                   if len(results) == 1 and c not in dropped}
    dropped.update(c for c, results in claims.items() if len(results) != 1)
    return assignments, dropped
