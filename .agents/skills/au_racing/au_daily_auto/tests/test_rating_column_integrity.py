"""Synthetic input-only guards for official rating blank diagnosis."""
from pathlib import Path
import sys

import pytest

HERE = Path(__file__).resolve()
sys.path[:0] = [str(HERE.parents[1]), str(HERE.parents[2])]
import ra_fields as ra
import ra_rating_diagnostic as diag


class Fetch:
    def __init__(self, body):
        self.body = body
    def get(self, *_args, **_kwargs):
        return self.body


def parse(*, title='Maiden, Set Weights', header=('No', 'Horse', 'Hcp Rating'),
          rows=(('1', 'Alpha', '-'), ('2', 'Beta', '-'))):
    def row(cells, tag='td'):
        return '<tr>' + ''.join(f'<{tag}>{v}</{tag}>' for v in cells) + '</tr>'
    body = '<table>' + row(['Race 1 - 1:00 PM Race']) + row([f'Of $50,000 {title}'])
    body += row(header, 'th') + ''.join(row(cells) for cells in rows) + '</table>'
    body += '<table>' + row(['Race 2 - 1:30 PM Open']) + row(['Of $50,000 Open'])
    body += row(('No', 'Horse', 'Hcp Rating'), 'th') + row(('1', 'Other', '65')) + '</table>'
    return ra.acceptances('synthetic', Fetch(body), force=True)


def card(first='Alpha', second='Beta'):
    return f'RACE 1\n1. {first} (1)\nTrainer: A | Rating: -\n2. {second} (2)\nTrainer: B | Rating: -\n'


def test_clean_real_parser_and_card_agree():
    result = diag.diagnose(parse(), {1: card()}, {1})[1]
    assert result['status'] == 'official_no_rating_observed'
    assert result['source_blank_verified'] is True


@pytest.mark.parametrize('header, rows', [
    (('No', 'Horse', 'Hcp Rating', 'Hcp Rating'), (('1', 'Alpha', '-', '-'), ('2', 'Beta', '-', '-'))),
    (('No', 'Horse', 'Hcp Rating', 'Other'), (('1', 'Alpha', '-'), ('2', 'Beta', '-'))),
    (('No', 'Horse', 'Hcp Rating'), (('1', 'Alpha', 'N/A'), ('2', 'Beta', '-'))),
    (('No', 'Horse', 'Hcp Rating'), (('1', 'Alpha', '—'), ('2', 'Beta', '-'))),
])
def test_duplicate_truncated_or_invalid_rating_never_verified(header, rows):
    races = parse(header=header, rows=rows)
    assert diag.diagnose(races, {1: card()}, {1})[1]['status'] != 'official_no_rating_observed'


def test_missing_official_header_never_verified():
    races = parse(header=('No', 'Horse', 'Handicap'), rows=(('1', 'Alpha', '-'), ('2', 'Beta', '-')))
    assert diag.diagnose(races, {1: card()}, {1})[1]['status'] == 'unverified'


def test_numeric_rating_not_misread_as_blank():
    races = parse(rows=(('1', 'Alpha', '0'), ('2', 'Beta', '-')))
    assert diag.diagnose(races, {1: card()}, {1})[1]['status'] == 'ratings_present'


def test_withdrawn_and_misnumbered_or_duplicate_horse():
    races = parse()
    text = 'RACE 1\n1. Alpha (1) - status:Scratched\n2. Beta (2)\nTrainer: B | Rating: -\n'
    out = diag.diagnose(races, {1: text}, {1})[1]
    assert out['status'] == 'official_no_rating_observed' and out['active'] == 1
    assert diag.diagnose(races, {1: card('Beta', 'Alpha')}, {1})[1]['status'] == 'mismatch'
    assert diag.diagnose(races, {1: card('Alpha', 'ALPHA')}, {1})[1]['status'] == 'unverified'
    races[1]['runners'][1]['horse'] = 'ALPHA'
    assert diag.diagnose(races, {1: card()}, {1})[1]['status'] == 'unverified'


@pytest.mark.parametrize('prefix', ['Non-', 'Non ', 'Not ', 'Other than ', 'Excluding '])
def test_non_maiden_conditions_cannot_validate_as_maiden(prefix):
    races = parse(title=prefix + 'Maiden, Set Weights')
    assert diag.diagnose(races, {1: card()}, {1})[1]['status'] != 'official_no_rating_observed'


@pytest.mark.parametrize('header,rows', [
    (('No', 'No', 'Horse', 'Hcp Rating'), (('9', '1', 'Alpha', '-'), ('8', '2', 'Beta', '-'))),
    (('No', 'Horse', 'Horse', 'Hcp Rating'), (('1', 'Wrong', 'Alpha', '-'), ('2', 'Different', 'Beta', '-'))),
])
def test_conflicting_duplicate_identity_columns_cannot_prove_coverage(header, rows):
    races = parse(header=header, rows=rows)
    assert diag.diagnose(races, {1: card()}, {1})[1]['status'] != 'official_no_rating_observed'


def test_maiden_handicap_is_a_separate_observation_and_never_both():
    races = parse(title='Maiden, Handicap, Minimum Weight 55kg')
    assert races[1]['is_maiden_handicap'] and not races[1]['is_maiden_set_weights']
    assert diag.diagnose(races, {1: card()}, [1])[1]['reason'] == 'matched_maiden_handicap'
    races[1]['is_maiden_set_weights'] = True
    assert diag.diagnose(races, {1: card()}, [1])[1]['status'] == 'unverified'
    for title in ('Non-Maiden, Handicap', 'Maiden, Handicap Trial', 'Maiden, Set Weights. Maiden, Handicap'):
        assert not diag.diagnose(parse(title=title), {1: card()}, [1])[1].get('source_blank_verified')
