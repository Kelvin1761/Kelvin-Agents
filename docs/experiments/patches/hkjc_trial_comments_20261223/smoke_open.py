"""假開封：dev 最後一季日期推後 364 日，扮確認窗，行晒 confirm.py open（唔掂真確認窗、唔寫真標記）。"""
import datetime as dt, json, sys, tempfile
from pathlib import Path

import confirm as c

T = Path(tempfile.mkdtemp()); rd = lambda p: [json.loads(l) for l in open(p)]
wr = lambda p, rows: p.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows))
early = lambda r: r['date'] < '2023-08-01'; push = lambda r: {**r, 'date': (dt.date.fromisoformat(r['date']) + dt.timedelta(364)).isoformat()}
main = rd(c.H / 'main-dev.jsonl'); late = [push(r) for r in main if not early(r)]; half = len(late) // 2
(T / 'h').mkdir(); wr(T / 'h/main-dev.jsonl', filter(early, main)); wr(T / 'a.jsonl', late[:half]); wr(T / 'b.jsonl', late[half:])
for f in ('base_dev.jsonl', 'cand_dev.jsonl'):
    wr(T / f, filter(early, rd(c.OUT / f)))
c.H, c.OUT, c.BASES, c.MARK, c.EXPECT = T / 'h', T, [T / 'a.jsonl', T / 'b.jsonl'], T / 'MARK', T / 'expect.json'
c.seal = lambda: {'假': 1}; c.check_dev = lambda: None
c.EXPECT.write_text(json.dumps({'seal': {'假': 1}, 'races': len(late), 'scored_races': len(c.scoreable(late))}))
sys.argv = ['confirm.py', 'open']; c.main(); print('=== 再開一次')
try:
    c.main()
except SystemExit as e:
    print('拒絕：', e)
