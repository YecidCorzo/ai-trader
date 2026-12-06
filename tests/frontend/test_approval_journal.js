const test = require("node:test");
const assert = require("node:assert/strict");
const A = require("../../frontend/approval_journal.js");

const NOW = new Date("2026-12-06T10:00:00Z");
const buy = { market: "stock", ticker: "AAPL", name: "Apple", currency: "USD", aiDecision: "COMPRAR",
              direction: "LONG", entry: 100, stop: 95, target: 110, size: "10 acciones" };
const short = { market: "crypto", ticker: "BTCUSDT", aiDecision: "SHORT", direction: "SHORT", entry: 50000 };

test("approving and rejecting a ticket builds a stored record", () => {
  const ok = A.createDecision(buy, "approved", null, NOW);
  assert.equal(ok.userAction, "approved");
  assert.equal(ok.reason, null);
  assert.equal(ok.createdAt, NOW.toISOString());
  const no = A.createDecision(short, "rejected", "miedo_noche", NOW);
  assert.equal(no.reason, "miedo_noche");
  assert.equal(no.market, "crypto");
});

test("invalid decisions are refused", () => {
  assert.throws(() => A.createDecision({ ...buy, aiDecision: "ESPERAR" }, "approved", null, NOW));
  assert.throws(() => A.createDecision(buy, "rejected", "", NOW), /motivo/);
  assert.throws(() => A.createDecision(buy, "maybe", null, NOW));
  assert.throws(() => A.createDecision({ ...buy, entry: 0 }, "approved", null, NOW));
  assert.throws(() => A.createDecision({ ...buy, direction: null }, "approved", null, NOW));
});

test("move is measured in the ticket direction", () => {
  assert.equal(A.movePercent({ entry: 100, direction: "LONG" }, 110), 10);
  assert.equal(A.movePercent({ entry: 100, direction: "SHORT" }, 110), -10);
  assert.equal(A.movePercent({ entry: 100, direction: "LONG" }, null), null);
});

test("scoreboard compares approving everything with the person's decisions", () => {
  let records = [
    A.createDecision(buy, "approved", null, NOW),                                   // +10
    A.createDecision({ ...buy, ticker: "TSLA" }, "rejected", "no_entiendo", NOW),   // -20, avoided
    A.createDecision({ ...buy, ticker: "SAP.DE" }, "approved", null, NOW)           // no price yet
  ];
  records = A.withPrice(records, "AAPL", 110, NOW);
  records = A.withPrice(records, "TSLA", 80, NOW);
  const s = A.scoreboard(records);
  assert.equal(s.ai, -10);
  assert.equal(s.you, 10);
  assert.equal(s.diff, 20);
  assert.equal(s.counted, 2);
  assert.equal(s.pending, 1);
  assert.match(s.text, /20\.00 puntos % por delante/);
});

test("empty scoreboard explains what to do", () => {
  assert.match(A.scoreboard([]).text, /Todavía no hay fichas/);
});

test("one decision per ticker per day", () => {
  const records = [A.createDecision(buy, "approved", null, NOW)];
  assert.equal(A.alreadyDecidedToday(records, "AAPL", NOW), true);
  assert.equal(A.alreadyDecidedToday(records, "AAPL", new Date("2026-12-07T10:00:00Z")), false);
  assert.equal(A.alreadyDecidedToday(records, "MSFT", NOW), false);
});

test("reason summary and stored data parsing are safe", () => {
  const records = [
    A.createDecision(buy, "rejected", "no_entiendo", NOW),
    A.createDecision({ ...buy, ticker: "X" }, "rejected", "no_entiendo", NOW),
    A.createDecision({ ...buy, ticker: "Y" }, "rejected", "otro", NOW)
  ];
  assert.deepEqual(A.reasonSummary(records).map((r) => [r.reason, r.count]), [["no_entiendo", 2], ["otro", 1]]);
  assert.deepEqual(A.parseStored("not json"), []);
  assert.deepEqual(A.parseStored('{"a":1}'), []);
  assert.equal(A.parseStored(JSON.stringify(records)).length, 3);
});

test("contrarian buy: the person buys although the AI said no", () => {
  const no = { ...buy, ticker: "COIN", aiDecision: "NO COMPRAR", direction: null };
  const record = A.createDecision(no, "contrarian", null, NOW);
  assert.equal(record.direction, "LONG");
  assert.equal(A.isContrarian(record), true);
  assert.throws(() => A.createDecision(buy, "contrarian", null, NOW), /Aprobar/);
  assert.throws(() => A.createDecision({ ...no, aiDecision: "LONG" }, "contrarian", null, NOW), /Aprobar/);
  const againstShort = A.createDecision({ ...no, ticker: "SOLUSDT", aiDecision: "SHORT", tfLabel: "15m" }, "contrarian", null, NOW);
  assert.equal(againstShort.direction, "LONG");   // buying although the AI expects a fall
  assert.equal(againstShort.tf, "15m");
  let records = [record, A.createDecision(buy, "rejected", "otro", NOW)];
  records = A.withPrice(records, "COIN", 130, NOW);   // +30 for you, AI stayed out
  records = A.withPrice(records, "AAPL", 95, NOW);    // -5 for the AI, you rejected it
  const s = A.scoreboard(records);
  assert.equal(s.ai, -5);
  assert.equal(s.you, 30);
  assert.equal(s.contrarian, 1);
  assert.equal(A.parseStored(JSON.stringify(records)).length, 2);
});

test("plan of three entries fills step by step and stops for good", () => {
  const ladder = { entries: [{ price: 100, units: 3 }, { price: 80, units: 4 }, { price: 60, units: 6 }], stop: { price: 50 } };
  let plan = A.createLadder({ ticker: "COIN", market: "stock", currency: "USD" }, ladder, NOW);
  assert.deepEqual(plan.filled, [true, false, false]);
  plan = A.updateLadder(plan, 79, NOW);
  assert.deepEqual(plan.filled, [true, true, false]);
  let r = A.ladderResult(plan);
  assert.equal(r.entriesFilled, 2);
  assert.equal(r.average, 88.57);                  // (300 + 320) / 7
  plan = A.updateLadder(plan, 90, NOW);           // a bounce never "unfills"
  assert.deepEqual(plan.filled, [true, true, false]);
  plan = A.updateLadder(plan, 45, NOW);
  assert.equal(plan.stopped, true);
  r = A.ladderResult(plan);
  assert.equal(r.status, "Cerrado en el stop");
  assert.equal(r.pnl, 13 * 50 - (300 + 320 + 360));   // exits at the stop, not at 45
  assert.equal(A.updateLadder(plan, 120, NOW), plan);  // closed plans do not change
});

test("invalid plans are refused and stored data is filtered", () => {
  const bad = { entries: [{ price: 100, units: 1 }, { price: 40, units: 1 }, { price: 30, units: 1 }], stop: { price: 50 } };
  assert.throws(() => A.createLadder({ ticker: "X" }, bad, NOW), /stop/);
  const empty = { entries: [{ price: 100, units: 0 }, { price: 80, units: 0 }, { price: 60, units: 0 }], stop: { price: 50 } };
  assert.throws(() => A.createLadder({ ticker: "X" }, empty, NOW), /nada/);
  assert.deepEqual(A.parseLadders("nope"), []);
  assert.deepEqual(A.parseLadders('[{"ticker":"X"}]'), []);
});

test("buying against an AI SHORT keeps the AI's SHORT in the score", () => {
  const short = { ticker: "SOLUSDT", market: "crypto", aiDecision: "SHORT", direction: "SHORT", entry: 100, tfLabel: "15m" };
  let records = [A.createDecision(short, "contrarian", null, NOW)];
  records = A.withPrice(records, "SOLUSDT", 95, NOW);   // fell 5%
  const s = A.scoreboard(records);
  assert.equal(s.you, -5);
  assert.equal(s.ai, 5);
});
