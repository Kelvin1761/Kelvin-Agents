from run import card_identities


def test_official_id_and_brand_map_to_same_horse():
    assert card_identities('馬號: 1\n烙號: C233\nHKJC馬匹ID: HK_2018_C233\n') == {1: 'C233'}
    assert card_identities('馬號: 1\n烙號: C233\n') == {1: 'C233'}


def test_conflicting_id_or_duplicate_number_are_rejected():
    assert card_identities('馬號: 1\n烙號: C234\nHKJC馬匹ID: HK_2018_C233\n') == {}
    assert card_identities('馬號: 1\n烙號: C233\n馬號: 1\n烙號: C234\n') == {}
