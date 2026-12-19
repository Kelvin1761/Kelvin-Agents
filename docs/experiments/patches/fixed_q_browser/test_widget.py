"""Isolated Chromium DOM test: synthetic ticket, no real data or network."""
import json
import re
from pathlib import Path

import pytest
sync_playwright = pytest.importorskip('playwright.sync_api').sync_playwright

ROOT = Path(__file__).resolve().parents[4]
TEMPLATE = ROOT / 'Horse_Racing_Dashboard/static_template.html'
CHROME = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'


def ticket(at='2026-12-19T01:00:00Z'):
    row = {'numbers': [2, 4], 'p': .15, 'fair': 1/.15, 'at': at, 'price': 7, 'ev': .05}
    return {'ticket_preview': {'fixed': True, 'start_at': '2026-12-19T01:05:00Z',
            'pools': {'Q': {'rows': [row]}, 'QP': {'rows': []}, 'Trifecta': {'rows': []}},
            'fixed_q_evidence': {'status': 'verified', 'numbers': [2, 4], 'captured_at': at,
                                 'diagnostic_only': True, 'price': 7},
            'bonus': {**row, 'pool': 'Q', 'compared': 1, 'conversion': .9,
                      'market': {'harville': .1, 'snr': .6, 'relative_gap': .3, 'fair': 10,
                                 'cash': -.3, 'stress5': -.335, 'stress8': -.356}}}}


def isolated_script():
    text = TEMPLATE.read_text(encoding='utf-8')
    start, end = text.index('function wcNumbers('), text.index('function calibSvg(')
    assert start < end
    script = text[start:end]
    # Links are not exercised; remove all external addresses from this fixture.
    script = re.sub(r'https://[^"\s]+', 'about:blank', script)
    match = re.search(r"document\.addEventListener\('visibilitychange', \(\) => \{\s*"
                      r"if \(document\.visibilityState === 'visible'\) \{ refreshFixedReceipts\(\); checkForNewSnapshot\(\); \}\s*\}\);", text)
    assert match, 'production visibility handler changed'
    return ("const esc = s => String(s); const wcChance = x => (100*x).toFixed(1)+'%'; "
            "function checkForNewSnapshot() {}\n" + script + '\n' + match.group(0))


@pytest.fixture
def page():
    if not Path(CHROME).is_file():
        pytest.skip('local Chromium executable unavailable')
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, headless=True,
                                    args=['--disable-background-networking', '--disable-sync', '--no-first-run',
                                          '--host-resolver-rules=MAP * ~NOTFOUND', '--proxy-server=127.0.0.1:9'])
        ctx = browser.new_context(service_workers='block')
        ctx.route('**/*', lambda route: route.abort())
        page = ctx.new_page()
        page.clock.install(time='2026-12-19T01:00:00Z')
        page.clock.pause_at('2026-12-19T01:00:01Z')
        page.set_content('<!doctype html><html><body><main id="root"></main></body></html>')
        page.add_script_tag(content=isolated_script())
        yield page
        ctx.close(); browser.close()


def mount(page, value):
    page.evaluate('x => { document.querySelector("#root").innerHTML = renderTicketPreview(x); refreshFixedReceipts(); }', value)
    page.locator('.wc-bonus summary').click()


def test_active_receipt_visible_and_expires_without_reload(page):
    mount(page, ticket())
    assert page.get_by_text('已對照當時獨贏盤').is_visible()
    assert page.get_by_text('每 $10 獎金', exact=False).is_visible()
    assert page.get_by_text('$6.00', exact=True).is_visible()
    page.clock.fast_forward(59000)
    assert page.get_by_text('已對照當時獨贏盤').is_visible()
    page.clock.fast_forward(1)
    assert page.get_by_text('報價已過期，等候新嘅固定價。').is_visible()
    assert page.get_by_text('已對照當時獨贏盤').count() == 0
    assert page.get_by_text('每 $10 獎金', exact=False).count() == 0


def test_stale_at_render_never_shows_active_receipt(page):
    page.clock.fast_forward(61000)
    mount(page, ticket())
    assert page.get_by_text('已對照當時獨贏盤').count() == 0
    assert page.get_by_text('每 $10 獎金', exact=False).count() == 0
    assert page.get_by_text('只供回看', exact=False).is_visible()


def test_visibility_return_rechecks_after_throttled_timer(page):
    mount(page, ticket())
    assert page.get_by_text('已對照當時獨贏盤').is_visible()
    # Simulate a throttled background timer; production visibility handler is
    # extracted verbatim and runs with a stubbed non-network snapshot check.
    page.evaluate('clearTimeout(fixedReceiptTimer)')
    page.clock.fast_forward(61000)
    assert page.get_by_text('已對照當時獨贏盤').is_visible()
    page.evaluate("Object.defineProperty(document, 'visibilityState', {configurable:true, value:'visible'}); document.dispatchEvent(new Event('visibilitychange'))")
    assert page.get_by_text('報價已過期，等候新嘅固定價。').is_visible()
    assert page.get_by_text('已對照當時獨贏盤').count() == 0
