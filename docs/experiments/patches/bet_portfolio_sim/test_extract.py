import importlib.util
import json
from pathlib import Path
import pytest

spec = importlib.util.spec_from_file_location('bet_extract', Path(__file__).with_name('extract.py'))
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)


def test_au_filters_and_preserves_price(tmp_path):
    p = tmp_path/'paper.json'
    p.write_text(json.dumps({'day':'2026-12-20','rows':[
        {'type':'Q','priced':True,'result':'win','price':3},
        {'type':'Q','priced':True,'result':'void','price':3},
        {'type':'Q','priced':False,'result':'loss','price':3},
        {'type':'Exacta','priced':True,'result':'win','price':8}]}))
    assert list(m.extract_au(p)) == [{'category':'AU Fixed Q','date':'2026-12-20','odds':3,'gross_return':3}]


def test_nba_partial_refund_and_pending(tmp_path):
    p = tmp_path/'paper.jsonl'
    rows = [{'day':'2026-12-22','ticket_id':'a','row_type':'decision','status':'selected','price':4},
            {'day':'2026-12-22','ticket_id':'a','row_type':'settlement','outcome':'miss','pnl':-.3},
            {'day':'2026-12-22','ticket_id':'b','row_type':'decision','status':'selected','price':3}]
    p.write_text(''.join(json.dumps(r)+'\n' for r in rows))
    result = list(m.extract_nba(p, 'NBA'))
    assert len(result) == 1
    assert result[0]['gross_return'] == pytest.approx(.7)
    p.write_text(p.read_text()+json.dumps(rows[0])+'\n')
    with pytest.raises(ValueError, match='duplicate'):
        list(m.extract_nba(p, 'NBA'))
