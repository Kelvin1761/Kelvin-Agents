import assert from "node:assert/strict";
import fs from "node:fs";
import test from "node:test";


async function loadModule(relativePath) {
  const url = new URL(relativePath, import.meta.url);
  url.searchParams.set("testRun", `${Date.now()}-${Math.random()}`);
  return import(url.href);
}


function memoryKv(initial = {}) {
  const values = new Map(Object.entries(initial));
  return {
    get: async (key) => values.get(key) ?? null,
    put: async (key, value) => values.set(key, String(value)),
    read: (key) => values.get(key),
  };
}


test("sync API rejects a cross-origin browser request", async () => {
  const sync = await loadModule("../functions/api/sync.js");
  const response = await sync.onRequestGet({
    request: new Request("https://dashboard.example/api/sync", {
      headers: { Origin: "https://attacker.example", "Sec-Fetch-Site": "cross-site" },
    }),
    env: { WC_STATE: memoryKv() },
  });

  assert.equal(response.status, 401);
});


test("sync API merges bet records by updatedAt", async () => {
  const sync = await loadModule("../functions/api/sync.js");
  const meeting = "betting_state_2026-07-15_HappyValley";
  const betKey = "bet|2026-07-15|HappyValley|1|3";
  const kv = memoryKv({
    GLOBAL_BETS: JSON.stringify({ [meeting]: { [betKey]: { odds: 2, updatedAt: 200 } } }),
  });
  const response = await sync.onRequestPost({
    request: new Request("https://dashboard.example/api/sync", {
      method: "POST",
      headers: { "Content-Type": "application/json", "Sec-Fetch-Site": "same-origin" },
      body: JSON.stringify({ [meeting]: { [betKey]: { odds: null, updatedAt: 100 } } }),
    }),
    env: { WC_STATE: kv },
  });

  assert.equal(response.status, 200);
  const body = await response.json();
  assert.equal(body.state[meeting][betKey].odds, 2);
  assert.equal(JSON.parse(kv.read("GLOBAL_BETS"))[meeting][betKey].odds, 2);
});


test("configured sync token is required for writes", async () => {
  const sync = await loadModule("../functions/api/sync.js");
  const kv = memoryKv();
  const request = (authorization) => new Request("https://dashboard.example/api/sync", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...(authorization ? { Authorization: authorization } : {}),
    },
    body: "{}",
  });

  const rejected = await sync.onRequestPost({
    request: request(),
    env: { WC_STATE: kv, WC_SYNC_TOKEN: "internal-secret" },
  });
  assert.equal(rejected.status, 401);

  const accepted = await sync.onRequestPost({
    request: request("Bearer internal-secret"),
    env: { WC_STATE: kv, WC_SYNC_TOKEN: "internal-secret" },
  });
  assert.equal(accepted.status, 200);
});


test("ROI API edits a settled result and recalculates financial fields", async () => {
  const roi = await loadModule("../functions/api/roi.js");
  const key = "2026-07-15|HappyValley|1|3";
  const kv = memoryKv({
    ROI_LEDGER: JSON.stringify({
      [key]: {
        date: "2026-07-15",
        venue: "HappyValley",
        region: "hkjc",
        race_number: 1,
        horse_number: 3,
        horse_name: "Test Horse",
        stake: 1,
        odds: 2.5,
        result_position: null,
        payout: 0,
        net_profit: 0,
        status: "pending",
      },
    }),
  });

  const response = await roi.onRequestPatch({
    request: new Request("https://dashboard.example/api/roi", {
      method: "PATCH",
      headers: { "Content-Type": "application/json", "Sec-Fetch-Site": "same-origin" },
      body: JSON.stringify({
        key,
        updates: { odds: 2.5, result_position: 2, horse_name: "Test Horse" },
      }),
    }),
    env: { WC_STATE: kv },
  });

  assert.equal(response.status, 200);
  const body = await response.json();
  assert.equal(body.record.status, "won");
  assert.equal(body.record.payout, 2.5);
  assert.equal(body.record.net_profit, 1.5);
  assert.equal(JSON.parse(kv.read("ROI_LEDGER"))[key].result_position, 2);
});


test("ROI API delete writes a tombstone so snapshot records stay hidden", async () => {
  const roi = await loadModule("../functions/api/roi.js");
  const key = "2026-07-15|HappyValley|1|3";
  const kv = memoryKv({
    ROI_LEDGER: JSON.stringify({
      [key]: {
        date: "2026-07-15",
        venue: "HappyValley",
        region: "hkjc",
        race_number: 1,
        horse_number: 3,
        horse_name: "Test Horse",
        stake: 1,
        odds: 2.5,
        result_position: 2,
        payout: 2.5,
        net_profit: 1.5,
        status: "won",
      },
    }),
  });

  const response = await roi.onRequestDelete({
    request: new Request("https://dashboard.example/api/roi", {
      method: "DELETE",
      headers: { "Content-Type": "application/json", "Sec-Fetch-Site": "same-origin" },
      body: JSON.stringify({ key }),
    }),
    env: { WC_STATE: kv },
  });

  assert.equal(response.status, 200);
  const stored = JSON.parse(kv.read("ROI_LEDGER"));
  assert.equal(stored[key]._deleted, true);
  assert.equal(stored[key].date, "2026-07-15");
});


test("ROI API can adopt and edit a pre-baked snapshot record", async () => {
  const roi = await loadModule("../functions/api/roi.js");
  const key = "2026-07-15|HappyValley|1|3";
  const baseRecord = {
    date: "2026-07-15",
    venue: "HappyValley",
    region: "hkjc",
    race_number: 1,
    horse_number: 3,
    horse_name: "Snapshot Horse",
    stake: 1,
    odds: 2.5,
    result_position: null,
  };
  const kv = memoryKv();

  const response = await roi.onRequestPatch({
    request: new Request("https://dashboard.example/api/roi", {
      method: "PATCH",
      headers: { "Content-Type": "application/json", "Sec-Fetch-Site": "same-origin" },
      body: JSON.stringify({
        key,
        base_record: baseRecord,
        updates: { result_position: 1 },
      }),
    }),
    env: { WC_STATE: kv },
  });

  assert.equal(response.status, 200);
  const stored = JSON.parse(kv.read("ROI_LEDGER"));
  assert.equal(stored[key].horse_name, "Snapshot Horse");
  assert.equal(stored[key].status, "won");
  assert.equal(stored[key].net_profit, 1.5);
});

test("sports bet API snapshots a recommendation and derives settled profit", async () => {
  const sports = await loadModule("../functions/api/sports-bets.js");
  const kv = memoryKv();
  const response = await sports.onRequestPost({
    request: new Request("https://dashboard.example/api/sports-bets", {
      method: "POST",
      headers: { "Content-Type": "application/json", "Sec-Fetch-Site": "same-origin" },
      body: JSON.stringify({
        id: "tennis-halys-navone-aces",
        sport: "tennis",
        source_id: "tennis-2026-07-23-halys-navone-aces",
        event_date: "2026-07-23",
        event_name: "Quentin Halys vs Mariano Navone",
        market: "Total Aces",
        selection: "Over 5.5",
        odds: 1.7,
        stake: 2,
        status: "won",
        analysis_snapshot: {
          model_probability: 0.7484,
          edge: 0.1531,
        },
      }),
    }),
    env: { WC_STATE: kv },
  });

  assert.equal(response.status, 200);
  const body = await response.json();
  assert.equal(body.record.payout, 3.4);
  assert.equal(body.record.profit, 1.4);
  assert.equal(body.record.analysis_snapshot.edge, 0.1531);
  assert.equal(JSON.parse(kv.read("SPORTS_BET_LEDGER"))[body.record.id].selection, "Over 5.5");
});

test("sports bet API edits and tombstones a record without changing its analysis snapshot", async () => {
  const sports = await loadModule("../functions/api/sports-bets.js");
  const id = "nba-brunson-25";
  const original = {
    id,
    sport: "nba",
    source_id: "nba-nyk-atl-brunson-25",
    event_date: "2026-04-24",
    event_name: "NYK @ ATL",
    market: "Player Points",
    selection: "Jalen Brunson 25+",
    odds: 1.9,
    stake: 1,
    status: "pending",
    analysis_snapshot: { monte_carlo: 0.229, factor_model: 0.81 },
  };
  const kv = memoryKv({ SPORTS_BET_LEDGER: JSON.stringify({ [id]: original }) });
  const edited = await sports.onRequestPatch({
    request: new Request("https://dashboard.example/api/sports-bets", {
      method: "PATCH",
      headers: { "Content-Type": "application/json", "Sec-Fetch-Site": "same-origin" },
      body: JSON.stringify({ id, updates: { status: "lost", odds: 2.1, note: "manual settlement" } }),
    }),
    env: { WC_STATE: kv },
  });

  assert.equal(edited.status, 200);
  const editedBody = await edited.json();
  assert.equal(editedBody.record.profit, -1);
  assert.deepEqual(editedBody.record.analysis_snapshot, original.analysis_snapshot);

  const removed = await sports.onRequestDelete({
    request: new Request("https://dashboard.example/api/sports-bets", {
      method: "DELETE",
      headers: { "Content-Type": "application/json", "Sec-Fetch-Site": "same-origin" },
      body: JSON.stringify({ id }),
    }),
    env: { WC_STATE: kv },
  });
  assert.equal(removed.status, 200);
  assert.equal(JSON.parse(kv.read("SPORTS_BET_LEDGER"))[id]._deleted, true);
});

test("sports bet API edits combo legs while preserving the original recommendation snapshot", async () => {
  const sports = await loadModule("../functions/api/sports-bets.js");
  const id = "tennis-combo-live";
  const original = {
    id,
    sport: "tennis",
    source_id: "tennis:combo:live",
    event_date: "2026-07-25",
    event_name: "2-match Combo",
    market: "Tennis Multi",
    selection: "A + B",
    bet_type: "combo",
    legs: [
      { selection: "A", market: "Match Betting", odds: 1.5 },
      { selection: "B", market: "Match Betting", odds: 1.6 },
    ],
    odds: 2.4,
    stake: 1,
    status: "pending",
    analysis_snapshot: {
      legs: [
        { selection: "A", odds: 1.5 },
        { selection: "B", odds: 1.6 },
      ],
    },
  };
  const kv = memoryKv({ SPORTS_BET_LEDGER: JSON.stringify({ [id]: original }) });
  const updatedLegs = [
    { selection: "A Over", market: "Match Betting", odds: 1.55 },
    { selection: "B", market: "Match Betting", odds: 1.65 },
  ];

  const response = await sports.onRequestPatch({
    request: new Request("https://dashboard.example/api/sports-bets", {
      method: "PATCH",
      headers: { "Content-Type": "application/json", "Sec-Fetch-Site": "same-origin" },
      body: JSON.stringify({
        id,
        updates: { legs: updatedLegs, selection: "A Over + B", odds: 2.55 },
      }),
    }),
    env: { WC_STATE: kv },
  });

  assert.equal(response.status, 200);
  const body = await response.json();
  assert.deepEqual(
    body.record.legs,
    updatedLegs.map((leg) => ({ ...leg, status: "pending" })),
  );
  assert.equal(body.record.analysis_snapshot.legs[0].selection, "A");
});

test("sports bet create is idempotent when the same idempotency key is retried", async () => {
  const sports = await loadModule("../functions/api/sports-bets.js");
  const kv = memoryKv();
  const payload = {
    id: "tennis-idempotent-create",
    sport: "tennis",
    source_id: "tennis:market:42",
    event_date: "2026-07-25",
    event_name: "A vs B",
    market: "Match Betting",
    selection: "A",
    odds: 2.1,
    stake: 1,
    status: "pending",
  };
  const request = () => new Request("https://dashboard.example/api/sports-bets", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "Sec-Fetch-Site": "same-origin",
      "Idempotency-Key": "create-tennis-42",
    },
    body: JSON.stringify(payload),
  });

  const first = await sports.onRequestPost({ request: request(), env: { WC_STATE: kv } });
  const second = await sports.onRequestPost({ request: request(), env: { WC_STATE: kv } });

  assert.equal(first.status, 200);
  assert.equal(second.status, 200);
  assert.equal((await second.json()).idempotent, true);
});

test("combo settlement supports a won leg plus a void leg using effective odds", async () => {
  const sports = await loadModule("../functions/api/sports-bets.js");
  const id = "tennis-partial-void";
  const original = {
    id,
    sport: "tennis",
    source_id: "tennis:combo:partial-void",
    event_date: "2026-07-25",
    event_name: "2-match Combo",
    market: "Tennis Multi",
    selection: "A + B",
    bet_type: "combo",
    legs: [
      { selection: "A", market: "Match Betting", odds: 2.0, status: "pending" },
      { selection: "B", market: "Match Betting", odds: 1.5, status: "pending" },
    ],
    odds: 3.0,
    stake: 2,
    status: "pending",
    analysis_snapshot: {},
  };
  const kv = memoryKv({ SPORTS_BET_LEDGER: JSON.stringify({ [id]: original }) });

  const response = await sports.onRequestPatch({
    request: new Request("https://dashboard.example/api/sports-bets", {
      method: "PATCH",
      headers: {
        "Content-Type": "application/json",
        "Sec-Fetch-Site": "same-origin",
        "Idempotency-Key": "settle-partial-void",
      },
      body: JSON.stringify({
        id,
        updates: {
          legs: [
            { selection: "A", market: "Match Betting", odds: 2.0, status: "won" },
            { selection: "B", market: "Match Betting", odds: 1.5, status: "void" },
          ],
          settlement_source: "tennis_wc.db",
          settlement_ref: "combo_tracker#partial-void",
        },
      }),
    }),
    env: { WC_STATE: kv },
  });

  assert.equal(response.status, 200);
  const body = await response.json();
  assert.equal(body.record.status, "won");
  assert.equal(body.record.settlement_odds, 2);
  assert.equal(body.record.payout, 4);
  assert.equal(body.record.profit, 2);
});

test("D1 migration defines the unified ledger, leg, settlement and audit contracts", () => {
  const schema = fs.readFileSync(
    new URL("../migrations/0001_unified_bet_ledger.sql", import.meta.url),
    "utf8",
  );
  for (const table of ["analysis_runs", "recommendations", "bets", "bet_legs", "settlements", "audit_log"]) {
    assert.match(schema, new RegExp(`CREATE TABLE IF NOT EXISTS ${table}`));
  }
  assert.match(schema, /UNIQUE \(bet_id, leg_index\)/);
  assert.match(schema, /idempotency_key TEXT NOT NULL UNIQUE/);
});

test("portfolio splits horse bets into HKJC and AU rows", async () => {
  const portfolio = await loadModule("../functions/api/portfolio.js");
  const summary = portfolio.buildPortfolio({
    hk: { sport: "horses", status: "won", stake: 1, profit: 2, analysis_snapshot: { region: "hkjc" } },
    au: { sport: "horses", status: "lost", stake: 1, profit: -1, analysis_snapshot: '{"region":"au"}' },
    old: { sport: "horses", status: "lost", stake: 1, profit: -1 },
    nba: { sport: "nba", status: "won", stake: 1, profit: 1 },
  });
  assert.equal(summary.horses_by_region.hkjc.profit, 2);
  assert.equal(summary.horses_by_region.au.profit, -1);
  assert.equal(summary.horses_by_region.unknown.bets, 1);
  assert.equal(summary.by_sport.horses.bets, 3);
});

test("portfolio days bucket settled won/lost bets per board key and event date", async () => {
  const portfolio = await loadModule("../functions/api/portfolio.js");
  const days = portfolio.buildDailyBoard({
    a: { sport: "horses", status: "won", stake: 1, profit: 1.95, event_date: "2026-11-04", analysis_snapshot: { region: "hkjc" } },
    b: { sport: "horses", status: "lost", stake: 1, profit: -1, event_date: "2026-11-04", analysis_snapshot: { region: "hkjc" } },
    pending: { sport: "horses", status: "pending", stake: 1, profit: 0, event_date: "2026-11-04", analysis_snapshot: { region: "hkjc" } },
    voided: { sport: "horses", status: "void", stake: 1, profit: 0, event_date: "2026-11-04", analysis_snapshot: { region: "hkjc" } },
    noRegion: { sport: "horses", status: "won", stake: 1, profit: 1, event_date: "2026-11-04" },
    nba: { sport: "nba", status: "lost", stake: 2, profit: -2, event_date: "2026-11-05" },
    deleted: { sport: "nba", status: "won", stake: 1, profit: 1, event_date: "2026-11-05", _deleted: true },
  });
  assert.deepEqual(days.hkjc, { "2026-11-04": { bets: 2, hits: 1, stake: 2, pnl: 0.95 } });
  assert.deepEqual(days.nba, { "2026-11-05": { bets: 1, hits: 0, stake: 2, pnl: -2 } });
  assert.deepEqual(days.au, {});
  assert.ok(portfolio.buildPortfolio({}).days);
});

test("portfolio summary separates realised ROI from pending exposure by sport", async () => {
  const portfolio = await loadModule("../functions/api/portfolio.js");
  const summary = portfolio.buildPortfolio({
    horseWon: { sport: "horses", status: "won", stake: 1, profit: 1.5 },
    nbaLost: { sport: "nba", status: "lost", stake: 2, profit: -2 },
    tennisVoid: { sport: "tennis", status: "void", stake: 1, profit: 0 },
    tennisPending: { sport: "tennis", status: "pending", stake: 3, profit: 0 },
  });

  assert.equal(summary.total.pending_exposure, 3);
  assert.equal(summary.total.realised_stake, 4);
  assert.equal(summary.total.profit, -0.5);
  assert.equal(summary.total.roi, -0.125);
  assert.equal(summary.by_sport.tennis.pending, 1);
  assert.equal(summary.by_sport.horses.wins, 1);
});

test("results-backed settlement preserves actual odds and stake while grading a single", async () => {
  const settlements = await loadModule("../functions/api/settlements.js");
  const existing = {
    id: "nba-user-bet-1",
    sport: "nba",
    source_id: "nba:2026-04-15:chi-was:banker",
    event_date: "2026-04-15",
    event_name: "CHI @ WAS",
    market: "Player PTS",
    selection: "Zach LaVine 24+ PTS",
    bet_type: "single",
    odds: 1.85,
    stake: 3,
    status: "pending",
    payout: 0,
    profit: 0,
    analysis_snapshot: { edge: 0.051 },
    version: 1,
    created_at: 100,
    updated_at: 100,
    legs: [],
  };
  const proposal = {
    source_id: existing.source_id,
    sport: "nba",
    status: "won",
    source: "nba_reflector",
    source_ref: "Results_Brief_2026-04-15.json",
    reason: "box score",
    idempotency_key: "nba-result-1",
  };

  const record = settlements.applySettlementProposal(existing, proposal, 200);

  assert.equal(record.odds, 1.85);
  assert.equal(record.stake, 3);
  assert.equal(record.payout, 5.55);
  assert.equal(record.profit, 2.55);
  assert.equal(record.analysis_snapshot.edge, 0.051);
  assert.equal(record.settlement_source, "nba_reflector");
});

test("results-backed combo settlement preserves leg prices and supports partial void", async () => {
  const settlements = await loadModule("../functions/api/settlements.js");
  const existing = {
    id: "tennis-user-combo-1",
    sport: "tennis",
    source_id: "tennis:combo:42",
    event_date: "2026-07-25",
    event_name: "A + B",
    market: "Tennis Multi",
    selection: "A + B",
    bet_type: "combo",
    odds: 3,
    stake: 2,
    status: "pending",
    payout: 0,
    profit: 0,
    analysis_snapshot: {},
    version: 1,
    created_at: 100,
    updated_at: 100,
    legs: [
      { selection: "A", odds: 2, status: "pending" },
      { selection: "B", odds: 1.5, status: "pending" },
    ],
  };
  const proposal = {
    source_id: existing.source_id,
    sport: "tennis",
    status: "won",
    source: "tennis_wc.db",
    source_ref: "combo_tracker#42",
    reason: "per-leg results",
    idempotency_key: "tennis-result-42",
    legs: [
      { selection: "ignored", odds: 99, status: "won", result_value: 2 },
      { selection: "ignored", odds: 99, status: "void" },
    ],
  };

  const record = settlements.applySettlementProposal(existing, proposal, 200);

  assert.equal(record.status, "won");
  assert.equal(record.settlement_odds, 2);
  assert.equal(record.payout, 4);
  assert.equal(record.profit, 2);
  assert.equal(record.legs[0].odds, 2);
  assert.equal(record.legs[1].odds, 1.5);
  assert.deepEqual(record.legs.map((leg) => leg.status), ["won", "void"]);
});

test("settlement endpoint contract only trusts native tennis and NBA reflector sources", async () => {
  const settlements = await loadModule("../functions/api/settlements.js");
  const base = {
    source_id: "source:1",
    sport: "tennis",
    status: "won",
    source: "tennis_wc.db",
    source_ref: "clv_tracker#1",
    idempotency_key: "result:1",
  };
  assert.equal(settlements.validateSettlementProposal(base), "");
  assert.equal(
    settlements.validateSettlementProposal({ ...base, source: "browser_form" }),
    "untrusted settlement source",
  );
});

test("auto-settlement never rewrites a settled bet and grades manual tennis bets at their own odds/stake", async () => {
  const { applySettlementProposal, isOpenForAutoSettlement } = await loadModule("../functions/api/settlements.js");
  assert.equal(isOpenForAutoSettlement({ status: "pending" }), true);
  assert.equal(isOpenForAutoSettlement({}), true);
  for (const status of ["won", "lost", "void"]) assert.equal(isOpenForAutoSettlement({ status }), false);
  const existing = {
    id: "manual-1", sport: "tennis", source_id: "tennis:featured:563234", bet_type: "single",
    odds: 1.5, stake: 10, status: "pending", version: 1, legs: [],
  };
  const base = { sport: "tennis", source_id: existing.source_id, source: "tennis_wc.db",
    source_ref: "prop_tracker#563234", reason: "Tennis prop_tracker official settlement", idempotency_key: "k" };
  const won = applySettlementProposal(existing, { ...base, status: "won" }, 200);
  assert.equal(won.payout, 15);
  assert.equal(won.profit, 5);
  const lost = applySettlementProposal(existing, { ...base, status: "lost" }, 200);
  assert.equal(lost.profit, -10);
  const voided = applySettlementProposal(existing, { ...base, status: "void" }, 200);
  assert.equal(voided.payout, 10);
  assert.equal(voided.profit, 0);
});

// Fake D1 on node:sqlite with the real migration schema, so the conditional
// SQL actually runs.  `hooks.beforeBatch` simulates a manual edit landing
// between the endpoint's read and its write.  Skips on Node without node:sqlite.
async function sqliteD1() {
  let DatabaseSync;
  try {
    ({ DatabaseSync } = await import("node:sqlite"));
  } catch {
    return null;
  }
  const sqlite = new DatabaseSync(":memory:");
  sqlite.exec(fs.readFileSync(new URL("../migrations/0001_unified_bet_ledger.sql", import.meta.url), "utf8"));
  const hooks = { beforeBatch: null };
  const clean = (params) => params.map((value) => (value === undefined ? null : value));
  const statement = (sql, params = []) => ({
    bind: (...args) => statement(sql, args),
    all: async () => ({ success: true, results: sqlite.prepare(sql).all(...clean(params)) }),
    first: async () => sqlite.prepare(sql).get(...clean(params)) ?? null,
    run: async () => {
      const result = sqlite.prepare(sql).run(...clean(params));
      return { success: true, meta: { changes: Number(result.changes) } };
    },
  });
  const db = {
    prepare: (sql) => statement(sql),
    batch: async (statements) => {
      const hook = hooks.beforeBatch;
      hooks.beforeBatch = null;
      if (hook) hook(sqlite);
      sqlite.exec("BEGIN");
      try {
        const results = [];
        for (const item of statements) results.push(await item.run());
        sqlite.exec("COMMIT");
        return results;
      } catch (error) {
        sqlite.exec("ROLLBACK");
        throw error;
      }
    },
  };
  const seed = (bet) => {
    const row = {
      bet_type: "single", odds: 1.5, stake: 10, status: "pending", payout: 0, profit: 0,
      analysis_snapshot: "{}", version: 1, created_at: 100, updated_at: 100,
      event_date: "2027-01-01", event_name: "A v B", market: "Match", selection: "A", ...bet,
    };
    const columns = Object.keys(row);
    sqlite.prepare(
      `INSERT INTO bets (${columns.join(", ")}) VALUES (${columns.map(() => "?").join(", ")})`,
    ).run(...columns.map((column) => row[column]));
  };
  const bet = (id) => sqlite.prepare("SELECT * FROM bets WHERE id = ?").get(id);
  const count = (table, where = "1 = 1", ...params) =>
    Number(sqlite.prepare(`SELECT COUNT(*) AS n FROM ${table} WHERE ${where}`).get(...params).n);
  return { db, sqlite, hooks, seed, bet, count };
}

// Same shape as settlement_exporter._prop_tracker_settlements output.
function tennisProposal(sourceId, status, stamp = "2027-01-01T10:00:00Z") {
  const propId = sourceId.split(":").pop();
  return {
    source_id: sourceId, sport: "tennis", status, source: "tennis_wc.db",
    source_ref: `prop_tracker#${propId}`,
    reason: `Tennis prop_tracker official settlement (${status.toUpperCase()})`,
    settled_at: stamp, idempotency_key: `${sourceId}:${stamp}:${status}`,
  };
}

async function postSettlements(fake, settlements) {
  const api = await loadModule("../functions/api/settlements.js");
  const response = await api.onRequestPost({
    request: new Request("https://dashboard.example/api/settlements", {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: "Bearer t" },
      body: JSON.stringify({ settlements }),
    }),
    env: { WC_LEDGER: fake.db, WC_STATE: memoryKv(), WC_SYNC_TOKEN: "t" },
  });
  return { status: response.status, body: await response.json() };
}

test("POST: manual void/delete racing an auto-settle is skipped, never overwritten", async (t) => {
  const fake = await sqliteD1();
  if (!fake) return t.skip("node:sqlite unavailable");
  fake.seed({ id: "b1", sport: "tennis", source_id: "tennis:featured:11" });
  fake.seed({ id: "b2", sport: "tennis", source_id: "tennis:prop:12" });
  fake.hooks.beforeBatch = (sqlite) => sqlite.prepare(
    "UPDATE bets SET status = 'void', payout = 10, profit = 0, version = version + 1, updated_at = 150 WHERE id = 'b1'",
  ).run();
  const voided = await postSettlements(fake, [tennisProposal("tennis:featured:11", "won")]);
  assert.equal(voided.status, 200);
  assert.deepEqual(voided.body.applied, []);
  assert.equal(voided.body.skipped[0].reason, "changed concurrently");
  assert.ok(voided.body.warnings.includes("tennis_settle_race:tennis:featured:11:b1"));
  const b1 = fake.bet("b1");
  assert.equal(b1.status, "void");
  assert.equal(b1.payout, 10);
  assert.equal(b1.version, 2);
  assert.equal(fake.count("settlements"), 0);
  assert.equal(fake.count("audit_log"), 0);

  fake.hooks.beforeBatch = (sqlite) => sqlite.prepare(
    "UPDATE bets SET deleted_at = 160, version = version + 1 WHERE id = 'b2'",
  ).run();
  const deleted = await postSettlements(fake, [tennisProposal("tennis:prop:12", "lost")]);
  assert.equal(deleted.body.skipped[0].reason, "changed concurrently");
  assert.equal(fake.bet("b2").deleted_at, 160);  // not resurrected
  assert.equal(fake.bet("b2").status, "pending");
  assert.equal(fake.count("settlements"), 0);
  assert.equal(fake.count("audit_log"), 0);
});

test("POST: repeated tennis runs settle once, then leave the settled bet alone", async (t) => {
  const fake = await sqliteD1();
  if (!fake) return t.skip("node:sqlite unavailable");
  fake.seed({ id: "b1", sport: "tennis", source_id: "tennis:prop:11" });
  const first = await postSettlements(fake, [tennisProposal("tennis:prop:11", "won")]);
  assert.equal(first.body.applied.length, 1);
  let row = fake.bet("b1");
  assert.equal(row.status, "won");
  assert.equal(row.payout, 15);   // user's own odds 1.5 x stake 10
  assert.equal(row.profit, 5);
  assert.equal(row.version, 2);
  assert.equal(fake.count("settlements", "bet_id = ?", "b1"), 1);
  assert.equal(fake.count("audit_log", "entity_id = ?", "b1"), 1);

  const again = await postSettlements(fake, [tennisProposal("tennis:prop:11", "won")]);
  assert.deepEqual(again.body.applied, []);
  assert.equal(again.body.skipped[0].reason, "already settled");
  const changed = await postSettlements(fake, [tennisProposal("tennis:prop:11", "lost", "2027-01-02T00:00:00Z")]);
  assert.equal(changed.body.skipped[0].reason, "already settled");
  row = fake.bet("b1");
  assert.equal(row.status, "won");
  assert.equal(row.version, 2);
  assert.equal(fake.count("settlements", "bet_id = ?", "b1"), 1);
  assert.equal(fake.count("audit_log", "entity_id = ?", "b1"), 1);
});

test("POST: same tennis id with different results in one batch applies neither", async (t) => {
  const fake = await sqliteD1();
  if (!fake) return t.skip("node:sqlite unavailable");
  fake.seed({ id: "b1", sport: "tennis", source_id: "tennis:prop:11" });
  fake.seed({ id: "b2", sport: "tennis", source_id: "tennis:prop:12" });
  const result = await postSettlements(fake, [
    tennisProposal("tennis:prop:11", "won"),
    tennisProposal("tennis:prop:11", "lost"),
    tennisProposal("tennis:prop:12", "won"),
    tennisProposal("tennis:prop:12", "won"),
  ]);
  assert.equal(result.status, 200);
  assert.deepEqual(result.body.applied.map((row) => row.id), ["b2"]);
  assert.deepEqual(
    result.body.skipped.map((row) => row.reason),
    ["conflicting results in batch", "conflicting results in batch", "duplicate proposal in batch"],
  );
  assert.ok(result.body.warnings.includes("tennis_batch_conflict:tennis:prop:11:lost/won"));
  assert.equal(fake.bet("b1").status, "pending");
  assert.equal(fake.bet("b1").version, 1);
  assert.equal(fake.bet("b2").status, "won");
  assert.equal(fake.count("settlements"), 1);
});

test("POST: NBA correction of an already-settled bet still applies (contract unchanged)", async (t) => {
  const fake = await sqliteD1();
  if (!fake) return t.skip("node:sqlite unavailable");
  fake.seed({
    id: "n1", sport: "nba", source_id: "nba:2026-04-15:chi-was:banker", odds: 1.85, stake: 3,
    status: "lost", profit: -3, version: 2, settlement_source: "nba_reflector",
  });
  const result = await postSettlements(fake, [{
    source_id: "nba:2026-04-15:chi-was:banker", sport: "nba", status: "won", source: "nba_reflector",
    source_ref: "Results_Brief_2026-04-15.json", reason: "corrected box score",
    idempotency_key: "nba:2026-04-15:nba:2026-04-15:chi-was:banker:won",
  }]);
  assert.equal(result.status, 200);
  assert.equal(result.body.applied.length, 1);
  assert.deepEqual(result.body.warnings, []);
  const row = fake.bet("n1");
  assert.equal(row.status, "won");
  assert.equal(row.payout, 5.55);
  assert.equal(fake.count("settlements", "bet_id = ? AND previous_status = 'lost'", "n1"), 1);
});

test("POST: late result and is_value-0 props settle by exact id like any other", async (t) => {
  // Exporter side (window ignores --date and is_value) is covered in
  // tests/test_settlement_exporter.py; here the same proposal shape must apply.
  const fake = await sqliteD1();
  if (!fake) return t.skip("node:sqlite unavailable");
  fake.seed({ id: "late", sport: "tennis", source_id: "tennis:featured:663373", event_date: "2026-12-07" });
  fake.seed({ id: "repriced", sport: "tennis", source_id: "tennis:prop:77" });
  const result = await postSettlements(fake, [
    tennisProposal("tennis:featured:663373", "lost", "2026-12-08T12:29:00Z"),
    tennisProposal("tennis:prop:77", "void"),
  ]);
  assert.deepEqual(result.body.applied.map((row) => row.status), ["lost", "void"]);
  assert.equal(fake.bet("late").profit, -10);
  assert.equal(fake.bet("repriced").payout, 10);
});

test("NBA void proposals refund postponed and DNP combos without deriving a win", async () => {
  const { applySettlementProposal, validateSettlementProposal } = await loadModule("../functions/api/settlements.js");
  const existing = {
    id: "nba-combo", sport: "nba", source_id: "nba:combo", bet_type: "combo",
    odds: 3, stake: 2, status: "pending", version: 1,
    legs: [{ odds: 2, status: "pending" }, { odds: 1.5, status: "pending" }],
  };
  const base = {
    sport: "nba", source_id: existing.source_id, status: "void", source: "nba_reflector",
    source_ref: "results.json", idempotency_key: "result:1",
  };
  assert.equal(validateSettlementProposal(base), "missing void reason");
  const postponed = applySettlementProposal(existing, { ...base, reason: "game_postponed", legs: [] }, 200);
  assert.equal(postponed.status, "void");
  assert.equal(postponed.settlement_reason, "game_postponed");
  assert.equal(postponed.payout, 2);
  assert.equal(postponed.profit, 0);
  assert.deepEqual(postponed.legs, existing.legs);
  const dnp = applySettlementProposal(existing, { ...base, void_reason: "dnp", legs: [{ status: "won" }, { status: "void" }] }, 200);
  assert.equal(dnp.status, "void");
  assert.equal(dnp.settlement_reason, "dnp");
  assert.equal(dnp.settlement_odds, 1);
  assert.equal(dnp.payout, 2);
  assert.deepEqual(dnp.legs.map(leg => leg.status), ["won", "void"]);
  const lost = applySettlementProposal(existing, { ...base, status: "lost", legs: [{ status: "won" }, { status: "lost" }] }, 200);
  assert.equal(lost.status, "lost");
  assert.equal(lost.profit, -2);
  assert.throws(() => applySettlementProposal(existing, { ...base, status: "won", legs: [{ status: "won" }, { status: "lost" }] }), /combo status does not match/);
});

test('decision API fails closed, authenticates, locks, and validates', async () => {
  const api = await loadModule('../functions/api/decisions.js');
  const kv = memoryKv();
  const req = (pin, body, origin) => new Request('https://dashboard.example/api/decisions', {method:'POST', headers:{'Content-Type':'application/json','CF-Connecting-IP':'1.2.3.4', ...(pin ? {Authorization:'Bearer '+pin}:{}), ...(origin ? {Origin:origin}:{})}, body:JSON.stringify(body)});
  const body = {n:1,digest12:'abcdef123456',action:'yes'};
  assert.equal((await api.onRequestPost({request:req('123456',body),env:{WC_STATE:kv}})).status,503);
  assert.equal((await api.onRequestPost({request:req('1234',body),env:{WC_STATE:kv,WC_DECISION_PIN:'1234'}})).status,503);
  const env = {WC_STATE:kv, WC_DECISION_PIN:'123456'};
  assert.equal((await api.onRequestPost({request:req('123456',body,'https://evil.example'),env})).status,403);
  assert.equal((await api.onRequestPost({request:req('123456',{...body,extra:1}),env})).status,400);
  assert.equal((await api.onRequestPost({request:req('123456',body),env})).status,200);
  for (let i=0;i<4;i++) assert.equal((await api.onRequestPost({request:req('wrong',body),env})).status,401);
  assert.equal((await api.onRequestPost({request:req('wrong',body),env})).status,429);
  assert.equal((await api.onRequestPost({request:req('123456',body),env})).status,429);
});
