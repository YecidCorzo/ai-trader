const test = require("node:test");
const assert = require("node:assert/strict");
const T = require("../../frontend/trade_alert.js");

const NOW = new Date("2026-12-06T10:00:00Z");
const row = (alert, label) => alert.rows.find((r) => r.label === label);

test("take profits are 1R, 2R and 3R in the trade direction", () => {
  assert.deepEqual(T.takeProfits(100, 95, "LONG"), [105, 110, 115]);
  assert.deepEqual(T.takeProfits(100, 110, "SHORT"), [90, 80, 70]);
  assert.deepEqual(T.takeProfits(100, 160, "SHORT"), [40]);   // never below zero
  assert.deepEqual(T.takeProfits(100, 100, "LONG"), []);
});

test("a buy ticket becomes an 8-line LONG alert with an entry range around the price", () => {
  const ticket = { ticker: "COIN", name: "Coinbase", market: "stock", aiDecision: "COMPRAR", direction: "LONG",
                   entry: 100, stop: 90, atr: 4, headline: "Buen momento" };
  const alert = T.ticketAlert(ticket, { records: [], now: NOW });
  assert.equal(alert.rows.length, 8);
  assert.equal(row(alert, "Tipo").value, "LONG");
  assert.deepEqual(row(alert, "Entrada").value, [99, 101]);
  assert.deepEqual(row(alert, "SL").value, [90]);
  assert.deepEqual(row(alert, "TP1 · TP2 · TP3").value, [110, 120, 130]);
  assert.equal(row(alert, "Estado").value, "Por empezar");
});

test("no signal shows the person's own plan, crypto SHORT gets targets below", () => {
  const no = { ticker: "CRCL", market: "stock", aiDecision: "NO COMPRAR", direction: null, entry: 44.7,
               ownPlan: { entry: 44.7, stop: 38.7 } };
  const a = T.ticketAlert(no, {});
  assert.equal(row(a, "Tipo").value, "SIN SEÑAL");
  assert.equal(row(a, "Entrada").note, "tu plan si compras igual");
  assert.equal(row(a, "TP1 · TP2 · TP3").value.length, 3);
  const bare = T.ticketAlert({ ...no, ownPlan: null }, {});
  assert.equal(row(bare, "SL").value, null);
  const short = T.ticketAlert({ ticker: "BTCUSDT", market: "crypto", aiDecision: "SHORT", direction: "SHORT",
                                entry: 50000, stop: 60000 }, {});
  assert.deepEqual(row(short, "TP1 · TP2 · TP3").value, [40000, 30000, 20000]);
  assert.deepEqual(row(short, "Entrada").value, [49750, 50250]);
});

test("status follows today's decision", () => {
  const records = [{ ticker: "COIN", createdAt: "2026-12-06T09:00:00Z", userAction: "approved" }];
  assert.equal(T.statusFor(records, "COIN", NOW), "En proceso");
  assert.equal(T.statusFor([{ ...records[0], userAction: "rejected" }], "COIN", NOW), "Cancelada");
  assert.equal(T.statusFor(records, "COIN", new Date("2026-12-07T10:00:00Z")), "Por empezar");
});

test("ladder alert: three entries, one stop and targets back towards the peak", () => {
  const ladder = { entries: [{ price: 90 }, { price: 60 }, { price: 45 }], stop: { price: 40 } };
  const a = T.ladderAlert({ ticker: "COIN" }, ladder, 300, "Caída", { plans: [] });
  assert.deepEqual(row(a, "Entrada").value, [90, 60, 45]);
  assert.deepEqual(row(a, "TP1 · TP2 · TP3").value, [90, 160, 230]);
  assert.equal(T.ladderStatus([{ ticker: "COIN", stopped: true }], "COIN"), "Cancelada");
  assert.equal(T.ladderStatus([{ ticker: "COIN", stopped: false }], "COIN"), "En proceso");
  assert.equal(T.LEGEND.length, 8);
});
