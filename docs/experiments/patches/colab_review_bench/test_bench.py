import json
from pathlib import Path
import build_pack as b
import score

def test_redaction_and_truncation(tmp_path):
    root = tmp_path / 'reviews'; d = root / 'au'; d.mkdir(parents=True)
    (d / '2026-12-01.ai.json').write_text(json.dumps({'status':'ok','writer':'hydrogen'}))
    (d / '2026-12-01.json').write_text(json.dumps({'token':'secret', 'text':'/Users/alice/file ' + '中'*60000}))
    pack = tmp_path / 'pack.jsonl'; stats = b.build(root, pack)
    item = json.loads(pack.read_text()); assert stats['au'] == ['2026-12-01']
    assert len(item['review']) == 55000 and 'secret' not in item['review'] and '/Users/' not in item['review']
    assert item['reduction']['original_chars'] > item['reduction']['kept_chars']

def test_score_counts_dropped_and_leak():
    review = {'summary': {'races': 12}, 'cohorts': [{'cohort':'tag:fast'}, {'cohort':'model:sp'}]}
    data = {'narrative':'12場。', 'dropped_sentences':['999場。'], 'hypotheses':[{'cohort':['tag:fast'],'direction':'model_under'}], 'rejected_hypotheses':[{'cohort':['model:sp'],'direction':'model_over'}]}
    r = score.evaluate(data, review, 'au', True)
    assert (r['sentences'],r['dropped'],r['valid_hypotheses'],r['rejected'],r['leaks']) == (2,1,1,1,1)

def test_invalid_and_max_hyp():
    assert score.ai._json_from('{"x":1,"x":2}', strict=True) is None
    r = score.evaluate({'hypotheses':[None, None, None, None]}, {'cohorts':[]}, 'au')
    assert r['unassessed'] == 4
