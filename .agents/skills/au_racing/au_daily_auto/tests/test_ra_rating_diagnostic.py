from pathlib import Path
import sys
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import ra_rating_diagnostic as d


def setup():
    races = {1: {'is_maiden_set_weights': True, 'runners': [
        {'no': '1', 'horse': 'Alpha One', 'hcp_rating': None, 'hcp_rating_blank': True},
        {'no': '2', 'horse': 'BETA', 'hcp_rating': None, 'hcp_rating_blank': True}]},
        2: {'runners': [{'no': '1', 'horse': 'Sibling', 'hcp_rating': 65.0}]}}
    cards = {1: 'RACE 1\n1. Alpha One (2)\nT: X | Rating: -\n2. Beta (1)\nT: X | Rating: -\n'}
    return races, cards


def test_confirmed_sibling_and_allowed_races():
    races, cards = setup()
    result = d.diagnose(races, cards, {1})
    assert result[1]['status'] == 'official_no_rating_observed'
    assert result[1]['source_blank_verified'] is True and set(result) == {1}
    assert d.diagnose(races, cards, set()) == {}


@pytest.mark.parametrize('mutation', ['no_sibling', 'maiden_absent', 'non_maiden', 'invalid_rating'])
def test_incomplete_or_nonmaiden_never_certifies(mutation):
    races, cards = setup()
    if mutation == 'no_sibling': del races[2]
    if mutation == 'maiden_absent': del races[1]['is_maiden_set_weights']
    if mutation == 'non_maiden': races[1]['is_maiden_set_weights'] = False
    if mutation == 'invalid_rating': races[1]['runners'][0]['hcp_rating'] = 'bad'
    assert d.diagnose(races, cards, {1})[1]['status'] == 'unverified'


@pytest.mark.parametrize('card', [
    '1. Alpha One (2)\n2. Different (1)',
    '1. Beta (2)\n2. Alpha One (1)',
    '1. Alpha One (2)\n2. Beta (1)\n3. Extra (3)',
    '1. Alpha One (2)\n2. Beta (1)\nT: X | Rating: 65',
])
def test_mismatch_or_card_rating_conflict(card):
    races, _ = setup()
    assert d.diagnose(races, {1: card}, {1})[1]['status'] == 'mismatch'


def test_duplicate_name_and_partial_ratings():
    races, cards = setup()
    races[1]['runners'][1]['horse'] = 'alpha-one'
    assert d.diagnose(races, cards, {1})[1]['status'] == 'unverified'
    races, cards = setup()
    races[1]['runners'][1]['hcp_rating'] = 61
    assert d.diagnose(races, cards, {1})[1] == {'status': 'ratings_present', 'reason': 'partial', 'runners': 2, 'official_ratings': 1}


def test_another_meeting_cannot_supply_sibling():
    races, cards = setup()
    other_meeting = {2: races.pop(2)}
    assert d.diagnose(races, cards, {1})[1]['reason'] == 'same_meeting_rated_sibling_missing'
    assert other_meeting[2]['runners'][0]['hcp_rating'] == 65


def test_reserve_suffix_and_scratched_card_count_are_independent():
    races, cards = setup()
    races[1]['runners'][1]['no'] = '2e'
    cards[1] = '1. Alpha One - status:Scratched\n2. Beta (1)\nT: X | Rating: -'
    result = d.diagnose(races, cards, {1})[1]
    assert result['source_blank_verified'] and result['active'] == 1 and result['runners'] == 2
    races[1]['runners'][1]['no'] = '1e'
    assert d.diagnose(races, cards, {1})[1]['status'] == 'unverified'


def test_parsed_none_needs_explicit_blank_proof():
    races, cards = setup()
    row = races[1]['runners'][0]
    row.pop('hcp_rating_blank')
    for value in (None, False, 1):
        row['hcp_rating_blank'] = value
        assert d.diagnose(races, cards, {1})[1]['reason'] == 'official_blank_unverified'


def test_maiden_must_be_in_conditions_and_field_blank_not_malformed():
    import ra_fields
    class Page:
        def get(self, *args, **kwargs):
            return ('<table><tr><td>Race 1 - 1:00PM Sponsor Plate</td></tr>'
                    '<tr><td>Of $50,000. Maiden, Set Weights, Apprentices</td></tr>'
                    '<tr><th>No</th><th>Horse</th><th>Hcp Rating</th></tr>'
                    '<tr><td>1</td><td>Alpha One</td><td></td></tr>'
                    '<tr><td>2</td><td>Beta</td><td>bad</td></tr>'
                    '<tr><td>3</td><td>Gamma</td></tr></table>'
                    '<table><tr><td>Race 2 - 1:30PM Maiden, Set Weights Sponsor</td></tr>'
                    '<tr><td>Of $50,000. Benchmark 68, Handicap</td></tr>'
                    '<tr><th>No</th><th>Horse</th><th>Hcp Rating</th></tr>'
                    '<tr><td>1</td><td>Sibling</td><td>57</td></tr></table>')
    out = ra_fields.acceptances('2026Dec20,VIC,Moe', Page())
    assert out[1]['is_maiden_set_weights'] and not out[2]['is_maiden_set_weights']
    assert [r['hcp_rating_blank'] for r in out[1]['runners']] == [True,False,False]
    assert out[2]['runners'][0]['hcp_rating'] == 57


@pytest.mark.parametrize('corrupted', [
    'T: A | Rating: 61 | Rating: -',
    'T: A | Rating: -\nT: A | Rating: 61',
    'extra corrupted runner\nT: A | Rating: -',
    'T: A | Rating: -\n3.',
    'T: A | Rating: -\n3. - status:Scratched',
])
def test_no_certification_if_extra_or_damaged_card_data(corrupted):
    races, cards = setup()
    cards[1] = cards[1].replace('T: X | Rating: -', corrupted, 1)
    assert not d.diagnose(races, cards, [1])[1].get('source_blank_verified')


def test_ra_row_without_official_heading_is_not_blank_proof():
    import ra_fields
    class Page:
        def get(self, *args, **kwargs):
            return ('<table><tr><td>Race 1 - 1:00PM Maiden Race</td></tr>'
                    '<tr><td>Of $50,000. Maiden, Set Weights, Apprentices</td></tr>'
                    '<tr><th>No</th><th>Horse</th><th>Wgt</th></tr>'
                    '<tr><td>1</td><td>Alpha One</td><td></td></tr>'
                    '<tr><td>2</td><td>Beta</td><td></td></tr></table>')
    races, cards = setup()
    official = ra_fields.acceptances('2026Dec20,VIC,Moe', Page())
    races[1] = official.get(1, {})
    assert not d.diagnose(races, cards, [1])[1].get('source_blank_verified')
