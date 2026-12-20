"""Synthetic client contract; no browser, network, odds or real records."""
import os
from pathlib import Path
import subprocess
import textwrap

ROOT = Path(__file__).resolve().parents[1]


def node(check):
    script = r'''
const fs = require('node:fs');
const assert = require('node:assert/strict');
const src = fs.readFileSync(process.argv[1], 'utf8');
const renderSource = src.match(/function renderMeetingJackpots\(meeting, now = dashboardNow\(\)\) \{[\s\S]*?\n\}/)[0];
const timerSource = src.match(/function refreshFixedReceipts\(root = document, now = Date.now\(\)\) \{[\s\S]*?\n\}/)[0];
const formatVenueDisplay = v => ({ShaTin:'Sha Tin',HappyValley:'Happy Valley'}[v] || v);
const raceClock = () => '10:00';
const dashboardNow = () => 0;
let fixedReceiptTimer;
const readMicros = src.match(/function receiptMicros\(value\) \{[\s\S]*?\n\}/)[0];
const receiptMicros = eval('(' + readMicros + ')');
const render = eval('(' + renderSource + ')');
const refresh = eval('(' + timerSource + ')');
const first = Date.parse('2026-12-20T12:30:00+08:00');
const row = (legs, amount, extra={}) => ({ordinal:1, legs, jackpot_hkd:amount, estimated_dividend_hkd:9876543, ...extra});
const item = {region:'hkjc', venue:'ShaTin', date:'2026-12-20', first_start:first/1000,
 jackpot_summary:{date:'2026-12-20', venue:'沙田', races:6, first_race_at:'2026-12-20T12:30:00+08:00',
 observed_at:'2026-12-20T10:00:00+08:00', estimated_not_guaranteed:true,
 pools:{'三T':[row([3,4,5],3000000)],'孖T':[row([1,2],200000)],
 '六環彩':[row([1,2,3,4,5,6],400000,{dividend_kind:'six_up_all_winners'})]}}};
''' + textwrap.dedent(check)
    env = {**os.environ, 'TZ': 'Asia/Hong_Kong'}
    result = subprocess.run(['node', '-e', script, str(ROOT / 'static_template.html')],
                            text=True, capture_output=True, env=env, timeout=10)
    assert result.returncode == 0, result.stderr


def test_client_boundaries_pool_labels_and_open_page_expiry():
    node(r'''
const html = render(item, first-1000);
assert.match(html, /三T[\s\S]*HK\$300 萬/);
assert.match(html, /六寶獎[\s\S]*六關全勝[\s\S]*HK\$40 萬/);
assert.doesNotMatch(html, /9876543|9,876,543|可買|保證回報/);
assert.equal(render(item,first), '');
assert.equal(render({...item, venue:'HappyValley'},first-1),'');
assert.equal(render({...item, date:'2026-12-21'},first-1),'');
const bad = structuredClone(item);
bad.jackpot_summary.pools['六環彩'][0].dividend_kind='ordinary';
assert.equal(render(bad,first-1),'');
const node = {dataset:{receiptExpires:String(first),receiptFallback:'已收起'}, textContent:'old',
 removeAttribute: function(){delete this.dataset.receiptExpires;}};
refresh({querySelectorAll:()=>[node]},first);
assert.equal(node.textContent,'已收起');
''')


def test_unzoned_receipt_times_must_never_render():
    node(r'''
for (const key of ['first_race_at','observed_at']) {
  const bad=structuredClone(item);
  bad.jackpot_summary[key] = bad.jackpot_summary[key].replace('+08:00','');
  assert.equal(render(bad,first-1),'');
}
''')
