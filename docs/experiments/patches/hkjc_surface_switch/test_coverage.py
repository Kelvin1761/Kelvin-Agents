from coverage import history, surface


def test_unknown_and_surface():
    assert surface('沙田全天候') == 'awt'
    assert surface('跑馬地草地') == 'turf'
    assert surface('沙田') is None
    assert history([], '2023-01-01', 'turf') == 'unknown'


def test_strict_date_and_unknown_surface():
    runs = [dict(date='01/01/2023', venue_track='草地'),
            dict(date='02/01/2023', venue_track='草地'),
            dict(date='31/12/2022', venue_track='沙田'),
            dict(date='30/12/2022', venue_track='全天候')]
    assert history(runs, '2023-01-01', 'turf') == 'unknown'
    assert history([runs[0], runs[1], runs[3]], '2023-01-01', 'turf') == 'turf_from_awt'


def test_mixed_and_same():
    runs = [dict(date='01/12/2022', venue_track='草地'),
            dict(date='02/12/2022', venue_track='全天候')]
    assert history(runs, '2023-01-01', 'turf') == 'mixed'
    assert history(runs[:1], '2023-01-01', 'turf') == 'same'
