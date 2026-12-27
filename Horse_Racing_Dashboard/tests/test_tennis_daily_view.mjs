// K253 第 4 點：網球每日頁分開「今日預測」同「值得考慮嘅注」；數字、級別、零注原因全部由 exporter（tennis_wc.publish.daily_view）出，前端唔重計。
import assert from "node:assert/strict";
import fs from "node:fs";
import test from "node:test";

const html = fs.readFileSync(new URL("../static_template.html", import.meta.url), "utf8");
const source = html.slice(html.indexOf("function tennisDailyView("), html.indexOf("// 精選 shadow arms"));
const esc = (v) => String(v ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");

function load(views) {
  return new Function("sportsFeedSnapshot", "esc", `${source}\nreturn {tennisPredictions, tennisNoPickText};`)(
    () => (views === undefined ? {} : { daily_views: views }), esc);
}

const DAY = "2099-01-01";
const VIEW = {
  match_date: DAY, status: "ok", picks: 0, low_tier_matches: 3,
  low_tier_text: "另有 3 場低級別賽事（UTR／ITF），模型冇資料，唔列。",
  no_pick_reason: "no_edge", no_pick_text: "主要賽事 2 場、資料齊 1 場，模型冇優勢（冇一個盤口過模型優勢門檻）。",
  predictions: [
    { match_id: 1, player_a: "Ann <Long>", player_b: "Bea", tournament: "WTA Brisbane", tier_label: "巡迴賽",
      start_time_utc: "2099-01-01T01:00:00Z", selection_name: "Ann <Long>", model_probability: 0.6123,
      market_probability: 0.5502, edge: 0.0412, has_market: true, picked: false },
    { match_id: 2, player_a: "Cat", player_b: "Dee", tournament: "Challenger Noumea", tier_label: "挑戰賽",
      start_time_utc: null, selection_name: "Cat", model_probability: 0.58, market_probability: null,
      edge: null, has_market: false, picked: true },
    { match_id: 3, player_a: "Eve", player_b: "Fay", tournament: "Colina", tier_label: "WTA125",
      start_time_utc: null, selection_name: null, model_probability: null, has_market: false, picked: false },
  ],
};

test("今日預測列引擎數字，唔重計，低級別只寫場數", () => {
  const out = load({ [DAY]: VIEW }).tennisPredictions(DAY);
  assert.match(out, /<h2>今日預測<\/h2><span>2099-01-01 · 紙上、未證實賺錢 · 主要賽事 3 場/);
  assert.match(out, /模型 Ann &lt;Long&gt; <b>61\.2%<\/b>/);
  assert.match(out, /莊家（去水）<b>55\.0%<\/b>/);
  // 差距係引擎存低嘅 0.0412，唔係 61.23−55.02
  assert.match(out, /差距 <b>\+4\.1<\/b> 百分點/);
  assert.doesNotMatch(out, /6\.2/);
  assert.match(out, /模型 Cat <b>58\.0%<\/b><\/span><span>未有盤口/);
  assert.match(out, /Eve vs Fay[\s\S]*未有預測/);
  assert.match(out, /WTA125/);
  assert.match(out, /有精選/);
  assert.match(out, /另有 3 場低級別賽事（UTR／ITF），模型冇資料，唔列。/);
  assert.doesNotMatch(out, /<table/);
});

test("零注原因照寫；讀唔到同未匯出唔當冇賽事", () => {
  assert.equal(load({ [DAY]: VIEW }).tennisNoPickText(DAY), `${DAY} 零注：${VIEW.no_pick_text}`);
  const missing = load(undefined);
  assert.match(missing.tennisPredictions(DAY), /讀唔到 2099-01-01 嘅預測資料（未有匯出），唔代表冇賽事/);
  assert.match(missing.tennisNoPickText(DAY), /讀唔到零注原因/);
  const bad = { match_date: DAY, status: "unreadable", predictions: [], no_pick_reason: "unreadable",
    no_pick_text: "讀唔到 2099-01-01 嘅資料（OperationalError: locked），唔代表冇賽事。" };
  const out = load({ [DAY]: bad }).tennisPredictions(DAY);
  assert.match(out, /OperationalError: locked/);
  assert.doesNotMatch(out, /冇主要賽事/);
  const none = { ...VIEW, predictions: [], no_pick_reason: "no_fixtures", no_pick_text: "未有 2099-01-01 嘅賽程資料（未抓到或者未出），唔代表冇賽事。" };
  assert.match(load({ [DAY]: none }).tennisPredictions(DAY), /未有 2099-01-01 嘅賽程資料/);
});

test("今日投注頁：預測喺值得考慮嘅注之前，零注用 exporter 原因", () => {
  const fn = html.slice(html.indexOf("function renderTennisWorkspace()"), html.indexOf("function renderSportsWorkspace("));
  const predictions = fn.indexOf("tennisPredictions(tennisCurrentDay())");
  assert.ok(predictions > 0 && predictions < fn.indexOf("'值得考慮嘅注'"));
  assert.match(fn, /esc\(tennisNoPickText\(tennisCurrentDay\(\)\)\)/);
  assert.doesNotMatch(fn, /暫未有精選；每晚 23:00 出聽日精選。/);
});

test("預測樣式：字體只用共用字級，細而精緻，手機唔准橫向溢出", () => {
  const rules = [...html.matchAll(/(\.tennis-pred[\w-]*[^{]*)\{([^}]*)\}/g)].map((m) => [m[1].trim(), m[2]]);
  assert.ok(rules.length >= 8);
  for (const [selector, body] of rules) {
    for (const size of body.matchAll(/font-size:([^;]+)/g)) {
      assert.match(size[1].trim(), /^var\(--text-(?:3xs|2xs|xs|sm)\)$/, `${selector} 字體 ${size[1]}`);
    }
    assert.doesNotMatch(body, /white-space:\s*nowrap|min-width:\s*[1-9]|(?<![-\w])width:\s*\d/, `${selector} 可能橫向溢出`);
  }
  assert.match(html, /\.tennis-pred\{display:grid;grid-template-columns:minmax\(0,1fr\) auto/);
  assert.match(html, /@media\(max-width:600px\)\{\.tennis-pred\{grid-template-columns:minmax\(0,1fr\)/);
  assert.match(html, /\.tennis-pred__who\{min-width:0;[^}]*overflow-wrap:anywhere/);
});

test("今日頁：預測同注排最頂，規則同前向測試收埋喺下面", () => {
  const fn = html.slice(html.indexOf("function renderTennisWorkspace()"), html.indexOf("function renderSportsWorkspace("));
  const picks = fn.indexOf("'值得考慮嘅注'"), rules = fn.indexOf("揀注規則同前向測試");
  assert.ok(fn.indexOf("tennisPredictions(tennisCurrentDay())") < picks && picks < rules);
  assert.ok(html.includes("p.data_complete===false?''"));
});

test("聽日已揀完（就算零注）就轉去聽日，唔會俾今日精選卡住", () => {
  const src = html.match(/function tennisCurrentDay\(\)\{.*\n/)[0];
  const pick = (rows, views) => new Function("sydneyToday", "tennisRows", "tennisDailyView", src + "return tennisCurrentDay();")(
    () => "2026-12-31", () => rows, (d) => views[d] || null);
  const today = [{ kind: "featured", day: "2026-12-31" }];
  assert.equal(pick(today, { "2027-01-01": { selected: true } }), "2027-01-01");
  assert.equal(pick(today, { "2027-01-01": { selected: false } }), "2026-12-31");
  assert.equal(pick([], {}), "2026-12-31");
});
