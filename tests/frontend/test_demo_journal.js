const test = require("node:test");
const assert = require("node:assert/strict");
const J = require("../../frontend/demo_journal.js");

const short = { direction: "SHORT", entryPrice: 59586.70, cost: 21834.72 };

test("short profit when price falls, with fees on both sides", () => {
  const r = J.computeResult(short, 53628.03, { feeRate: 0.0006 });
  const qty = 21834.72 / 59586.70;
  const gross = qty * (59586.70 - 53628.03);
  const fees = 21834.72 * 0.0006 + qty * 53628.03 * 0.0006;
  assert.equal(r.gross, Math.round(gross * 100) / 100);
  assert.equal(r.fees, Math.round(fees * 100) / 100);
  assert.equal(r.net, Math.round((gross - fees) * 100) / 100);
  assert.ok(r.net > 2100 && r.net < 2200);
  assert.equal(r.priceMovePercent, -10);
});

test("long loses when price falls and funding is added", () => {
  const long = { direction: "LONG", entryPrice: 100, cost: 1000 };
  const r = J.computeResult(long, 90, { feeRate: 0, funding: -5 });
  assert.equal(r.gross, -100);
  assert.equal(r.net, -105);
  assert.equal(r.percentOfCost, -10.5);
});

test("invalid inputs are rejected", () => {
  assert.throws(() => J.computeResult(short, 0));
  assert.throws(() => J.computeResult(short, "abc"));
  assert.throws(() => J.computeResult({ ...short, direction: "UP" }, 100));
  assert.throws(() => J.computeResult({ ...short, cost: -1 }, 100));
  assert.throws(() => J.computeResult(short, 100, { feeRate: 0.5 }));
});

test("after closing in the rule direction, re-entering the same side is offered", () => {
  const advice = J.nextAction({ direction: "SHORT" }, "SHORT", 1000);
  assert.equal(advice.action, "OPEN");
  assert.equal(advice.direction, "SHORT");
  assert.match(advice.text, /otro SHORT con 1000 USDT/);
  assert.match(advice.text, /mitad/);
});

test("without a rule direction, wait", () => {
  assert.equal(J.nextAction({ direction: "SHORT" }, undefined, 1000).action, "WAIT");
});

test("when the rule changed, suggest the new trade with its size", () => {
  const advice = J.nextAction({ direction: "SHORT" }, "LONG", 1234.567);
  assert.equal(advice.action, "OPEN");
  assert.equal(advice.direction, "LONG");
  assert.match(advice.text, /1234.57 USDT/);
});

test("summary and csv", () => {
  const history = [
    { symbol: "BTCUSDT", direction: "SHORT", openedAt: "a", entryPrice: 1, cost: 1, closedAt: "b", exitPrice: 1,
      reason: "take_profit, test", result: { gross: 10, fees: 1, funding: 0, net: 9, percentOfCost: 9 } },
    { symbol: "BTCUSDT", direction: "LONG", openedAt: "c", entryPrice: 1, cost: 1, closedAt: "d", exitPrice: 1,
      reason: "manual", result: { gross: -4, fees: 1, funding: 0, net: -5, percentOfCost: -5 } }
  ];
  assert.deepEqual(J.summarize(history), { trades: 2, winners: 1, losers: 1, totalNet: 4, winRatePercent: 50 });
  const csv = J.toCsv(history);
  assert.equal(csv.split("\n").length, 4);
  assert.match(csv, /"take_profit, test"/);
});

test("corrupted storage falls back to an empty journal", () => {
  assert.deepEqual(J.parseState("{bad"), J.emptyState());
  assert.deepEqual(J.parseState(JSON.stringify({ version: 2 })), J.emptyState());
  const ok = { version: 1, open: {}, history: [] };
  assert.deepEqual(J.parseState(JSON.stringify(ok)), ok);
});

test("direct action: enter, hold, switch, wait", () => {
  const base = { ruleDirection: "SHORT", coin: "BTC", cost: 22512.83, exitLevel: 71777.32 };
  const enter = J.directAction(base);
  assert.equal(enter.kind, "enter");
  assert.match(enter.title, /^ENTRA YA: SHORT BTC con 22\.512,83 USDT$/);
  assert.match(enter.detail, /Open Short/);
  assert.match(enter.detail, /por encima de 71\.777,32/);
  const prudent = J.directAction({ ...base, caution: true, rsi: 22.4 });
  assert.equal(prudent.kind, "careful");
  assert.match(prudent.title, /^ENTRA CON LA MITAD: SHORT BTC con 11\.256,42 USDT, o ESPERA$/);
  assert.match(prudent.detail, /RSI está en 22/);
  assert.match(prudent.detail, /vuelva por encima de 30/);
  assert.match(prudent.detail, /no forma parte de la regla probada/);
  assert.equal(J.directAction({ ...base, openTrade: { direction: "SHORT" } }).kind, "hold");
  const sw = J.directAction({ ...base, openTrade: { direction: "LONG" } });
  assert.equal(sw.kind, "switch");
  assert.match(sw.title, /CIERRA tu LONG y ABRE SHORT/);
  assert.equal(J.directAction({ ...base, exitAlreadyCrossed: true }).kind, "wait");
  assert.equal(J.directAction({ ...base, cost: 0 }).kind, "wait");
  assert.equal(J.directAction({}).kind, "wait");
});

test("late entry by distance alone, and normal entry when close enough", () => {
  const base = { ruleDirection: "SHORT", coin: "BTC", cost: 17984.72, exitLevel: 71183.30 };
  const far = J.directAction({ ...base, exitDistance: 0.348 });
  assert.equal(far.kind, "careful");
  assert.match(far.title, /8\.?992,36 USDT/);
  assert.match(far.detail, /34,8%/);
  const near = J.directAction({ ...base, exitDistance: 0.12 });
  assert.equal(near.kind, "enter");
  assert.match(near.title, /^ENTRA YA: SHORT BTC con 17\.984,72 USDT$/);
  const sw = J.directAction({ ...base, exitDistance: 0.3, openTrade: { direction: "LONG" } });
  assert.match(sw.title, /8\.?992,36 USDT/);
  assert.equal(J.directAction({ ...base, exitDistance: 0.3, openTrade: { direction: "SHORT" } }).kind, "hold");
});
