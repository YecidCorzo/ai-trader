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

test("too late: only wait, no half-size option", () => {
  const base = { ruleDirection: "SHORT", coin: "BTC", cost: 1000, exitLevel: 71025.89 };
  // Exit 56% away and RSI 12.5, as on 5-dec-2026.
  const wait = J.directAction({ ...base, exitDistance: 0.562, rsi: 12.5, caution: true });
  assert.equal(wait.kind, "wait");
  assert.equal(wait.size, 0);
  assert.match(wait.title, /^ESPERA: hoy no abras nada en BTC$/);
  assert.match(wait.detail, /56,2%/);
  assert.match(wait.detail, /RSI está en 13/);
  assert.doesNotMatch(wait.title + wait.detail, /MITAD|500/);
  // Far exit alone (40%+) is enough, even without a typed capital.
  assert.equal(J.directAction({ ...base, cost: 0, exitDistance: 0.41 }).kind, "wait");
  // RSI alone below 20 is enough.
  assert.equal(J.directAction({ ...base, exitDistance: 0.1, rsi: 19, caution: true }).kind, "wait");
  // Between 25% and 40%, RSI 20+: still half or wait.
  assert.equal(J.directAction({ ...base, exitDistance: 0.39, rsi: 25, caution: true }).kind, "careful");
  // LONG mirror: RSI above 80.
  assert.equal(J.directAction({ ...base, ruleDirection: "LONG", exitDistance: 0.1, rsi: 81, caution: true }).kind, "wait");
  assert.equal(J.directAction({ ...base, ruleDirection: "LONG", exitDistance: 0.1, rsi: 79, caution: true }).kind, "careful");
  // Holding the rule's direction is never touched.
  assert.equal(J.directAction({ ...base, exitDistance: 0.6, rsi: 10, openTrade: { direction: "SHORT" } }).kind, "hold");
  // Opposite trade open: close it, but do not open the new side yet.
  const sw = J.directAction({ ...base, exitDistance: 0.6, rsi: 10, openTrade: { direction: "LONG" } });
  assert.equal(sw.kind, "switch");
  assert.equal(sw.size, 0);
  assert.match(sw.title, /^CIERRA tu LONG de BTC\. No abras SHORT todavía: ESPERA$/);
});

test("rsi missing does not count as extreme", () => {
  const base = { ruleDirection: "SHORT", coin: "BTC", cost: 1000, exitLevel: 71025.89, exitDistance: 0.1 };
  assert.equal(J.directAction({ ...base, rsi: null }).kind, "enter");
  assert.equal(J.directAction({ ...base }).kind, "enter");
});

test("beginner explanations use today's numbers", () => {
  const items = J.explainToday({ coin: "BTC", direction: "SHORT", price: 45474.3, exit: 71025.89, rsi: 12.5,
    action: { kind: "wait" }, since: "2026-11-16",
    smas: [{ days: 50, value: 70663.85, vote: "SHORT" }, { days: 100, value: 75940.83, vote: "SHORT" },
           { days: 200, value: 71054.76, vote: "SHORT" }] });
  const text = items.map(item => item.title + " " + item.text).join("\n");
  assert.match(text, /ganas si el precio BAJA/);
  assert.match(text, /0 votan LONG y 3 votan SHORT/);
  assert.match(text, /EMA/);
  assert.match(text, /Hoy está en 13: BTC BAJÓ muy rápido/);
  assert.match(text, /56,2%/);
  assert.match(text, /pierdes unos 56 USDT/);
  assert.match(text, /1X/);
  assert.equal(items[0].title, "¿Por qué hoy dice ESPERA?");
  assert.match(items[0].text, /56,2%.*RSI está en 13/);
  assert.match(text, /¿Por qué SHORT y no LONG\?/);
  assert.match(text, /fondo rojo indica que la regla está en SHORT desde el 16\/11/);
  assert.match(text, /salida \(71\.?025,89\)/);
  const enter = J.explainToday({ coin: "ETH", direction: "LONG", price: 100, exit: 90, action: { kind: "enter" } });
  assert.equal(enter[0].title, "¿Por qué hoy dice ENTRA YA?");
  assert.match(enter[0].text, /salida está cerca \(10,0%\)/);
  assert.deepEqual(J.explainToday({ direction: null }), []);
  const noRsi = J.explainToday({ coin: "ETH", direction: "LONG", price: 100, exit: 90, rsi: null, smas: [] });
  assert.ok(!noRsi.some(item => /RSI/.test(item.title)));
  assert.match(noRsi.map(i => i.text).join(" "), /tendría que BAJAR ETH/);
});

test("volatility chart data and rule exposure", () => {
  assert.equal(J.volLevel(39.9).name, "baja");
  assert.equal(J.volLevel(40).name, "media");
  assert.equal(J.volLevel(80).name, "alta");
  const data = J.volatilityChartData([
    { time: 1, vol_30d: 35, move: -2.5 }, { time: 2, vol_30d: null, move: 1 }, { time: 3, vol_30d: 90, move: 3 }]);
  assert.deepEqual(data.vol.map(p => [p.time, p.value, p.color]), [[1, 35, "#22c55e"], [3, 90, "#ef4444"]]);
  assert.deepEqual(data.moves.map(p => p.value), [-2.5, 3]);
  assert.match(data.moves[0].color, /239, 68, 68/);
  assert.deepEqual(J.volatilityChartData(null), { vol: [], moves: [] });
  assert.equal(J.ruleExposure(57), 20 / 57);
  assert.equal(J.ruleExposure(10), 1);
  assert.equal(J.ruleExposure(0), null);
  assert.equal(J.ruleExposure(null), null);
});

test("volatility explained for a beginner", () => {
  const items = J.explainVolatility(76.5, "BTC");
  const text = items.map(item => item.title + " " + item.text).join("\n");
  assert.match(text, /¿Qué significa 76,5% para BTC\?/);
  assert.match(text, /un 4,0% arriba o abajo/);       // 76.5 / sqrt(365)
  assert.match(text, /en un mes normal, un 22,1%/);   // 76.5 / sqrt(12)
  assert.match(text, /Hoy BTC está en MEDIA/);
  assert.match(text, /más riesgo, no más ganancia/);
  assert.match(text, /usaría más o menos un 26%/);
  assert.match(text, /una línea y no velas/);
  assert.deepEqual(J.explainVolatility(null, "BTC"), []);
});

test("live price already past the exit: wait, never enter", () => {
  const base = { ruleDirection: "LONG", coin: "BTC", cost: 1000, exitLevel: 90000, exitDistance: 0.0056, rsi: 55 };
  const action = J.directAction({ ...base, liveCrossed: true });
  assert.equal(action.kind, "wait");
  assert.equal(action.reason, "exit_crossed");
  assert.match(action.detail, /por debajo de la salida \(90\.?000,00\)/);
  assert.equal(J.directAction({ ...base, liveCrossed: false }).kind, "enter");
  // An open trade in the rule's direction is still held: the rule decides at the close.
  assert.equal(J.directAction({ ...base, liveCrossed: true, openTrade: { direction: "LONG" } }).kind, "hold");
  // Opposite trade open: do not tell them to switch on an intraday cross.
  assert.equal(J.directAction({ ...base, liveCrossed: true, openTrade: { direction: "SHORT" } }).kind, "wait");
  const learn = J.explainToday({ coin: "BTC", direction: "LONG", price: 89500, exit: 90000, action });
  assert.match(learn[0].text, /ya ha cruzado la salida/);
});

// ---- plan adherence (#178) ----
const current = { direction: "LONG", since_execute_on: "2026-12-02", entry_price: "100" };
const events = [
  { execute_on: "2026-11-01", direction: "SHORT", execution_open: "120" },
  { execute_on: "2026-12-02", direction: "LONG", execution_open: "100" },
  { execute_on: "2026-12-20", direction: "SHORT", execution_open: "130" }
];

test("rule snapshot keeps what the rule said at open", () => {
  assert.deepEqual(J.ruleSnapshot(current, 1000),
    { direction: "LONG", since: "2026-12-02", entryPrice: 100, suggestedCost: 1000 });
  assert.equal(J.ruleSnapshot(null, 1000), null);
  assert.equal(J.ruleSnapshot({ ...current, since_execute_on: "antes del…" }, 0).since, null);
});

test("rule exit is the first direction change after the rule's entry", () => {
  const rule = J.ruleSnapshot(current, 1000);
  assert.deepEqual(J.ruleExit(rule, events), { day: "2026-12-20", price: 130 });
  assert.equal(J.ruleExit(rule, events.slice(0, 2)), null);
});

test("late entry and early exit are split into entry, exit and cost effects", () => {
  const trade = { symbol: "BTCUSDT", direction: "LONG", entryPrice: 110, cost: 1100, openedAt: "2026-12-05T10:00:00Z",
    exitPrice: 120, closedAt: "2026-12-10T10:00:00Z", reason: "take_profit",
    rule: J.ruleSnapshot(current, 1000), result: { fees: 1.37, funding: -0.5, net: 97.13 } };
  const c = J.ruleComparison(trade, events);
  assert.equal(c.status, "closed");
  assert.deepEqual(c.flags, ["late", "early_exit"]);   // 1.1x the rule size is still within ±10%
  assert.equal(c.lateDays, 3);
  assert.equal(c.entryEffect, -100);          // 10 units bought 10 higher than the rule
  assert.equal(c.exitEffect, -100);           // closed at 120, the rule exited at 130
  assert.equal(c.costEffect, Math.round((1100 * 0.0015 + 10 * 120 * 0.0015 - 1.37) * 100) / 100);
  assert.equal(c.pending, false);
});

test("short effects have the right sign and pending exits are reported", () => {
  const rule = J.ruleSnapshot({ direction: "SHORT", since_execute_on: "2026-12-02", entry_price: "100" }, 1000);
  const trade = { symbol: "ETHUSDT", direction: "SHORT", entryPrice: 95, cost: 950, openedAt: "2026-12-02T08:00:00Z",
    exitPrice: 90, closedAt: "2026-12-04T08:00:00Z", reason: "manual", rule, result: { fees: 1, funding: 0, net: 49 } };
  const c = J.ruleComparison(trade, [{ execute_on: "2026-12-02", direction: "SHORT", execution_open: "100" }]);
  assert.equal(c.entryEffect, -50);           // sold 5 lower than the rule, 10 units
  assert.equal(c.exitEffect, null);
  assert.equal(c.pending, true);
  assert.ok(!c.flags.includes("late"));
});

test("adherence summary counts deviations and skips old trades without rule data", () => {
  const rule = J.ruleSnapshot(current, 1000);
  const history = [
    { symbol: "BTCUSDT", direction: "LONG", entryPrice: 100, cost: 1000, openedAt: "2026-12-02T01:00:00Z",
      exitPrice: 130, closedAt: "2026-12-20T02:00:00Z", reason: "rule_changed", rule, result: { fees: 1.38, funding: 0, net: 298.62 } },
    { symbol: "BTCUSDT", direction: "SHORT", entryPrice: 100, cost: 1000, openedAt: "2026-12-03T01:00:00Z",
      exitPrice: 90, closedAt: "2026-12-04T02:00:00Z", reason: "manual", rule, result: { fees: 1, funding: 0, net: 99 } },
    { symbol: "BTCUSDT", direction: "LONG", entryPrice: 1, cost: 1, openedAt: "x", exitPrice: 1, closedAt: "y",
      reason: "manual", result: { fees: 0, funding: 0, net: 0 } }
  ];
  const s = J.adherenceSummary(history, { BTCUSDT: events });
  assert.equal(s.tracked, 2);
  assert.equal(s.untracked, 1);
  assert.equal(s.followed, 1);
  assert.equal(s.against, 1);
  assert.equal(s.againstResult, 99);
  assert.equal(s.exitEffect, 0);
  assert.ok(J.explainAdherence().length >= 4);
  assert.match(J.toCsv(history), /rule_direction/);
});

test("missing rule events for a coin are not reported as pending", () => {
  const rule = J.ruleSnapshot(current, 1000);
  const trade = { symbol: "ETHUSDT", direction: "LONG", entryPrice: 100, cost: 1000, openedAt: "2026-12-02T01:00:00Z",
    exitPrice: 110, closedAt: "2026-12-04T01:00:00Z", reason: "manual", rule, result: { fees: 1, funding: 0, net: 99 } };
  const c = J.ruleComparison(trade, undefined);
  assert.equal(c.pending, false);
  assert.equal(c.eventsMissing, true);
  assert.equal(c.exitEffect, null);
  const s = J.adherenceSummary([trade], { BTCUSDT: events });
  assert.equal(s.pending, 0);
  assert.equal(s.eventsMissing, 1);
});
