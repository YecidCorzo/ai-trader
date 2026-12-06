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
  assert.match(s.text, /ahorraron 20\.00/);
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
