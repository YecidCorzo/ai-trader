const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {
  LINES,
  INTERVALS,
  DEFAULT_INTERVAL,
  crossMarkers,
  visibleRange,
  volumeBars,
  formatCountdown,
  describeOrder,
  describeLastCross,
  normalizeInterval
} = require("../../frontend/ema_chart.js");

test("the five lines use the colours of the reference chart", () => {
  assert.deepEqual(LINES.map(line => [line.period, line.color]), [
    [5, "#ef4444"], [13, "#3b82f6"], [21, "#facc15"], [55, "#22c55e"], [200, "#f8fafc"]
  ]);
});

test("intervals default to six hours and reject anything else", () => {
  assert.deepEqual(INTERVALS, ["1h", "4h", "6h", "1d"]);
  assert.equal(DEFAULT_INTERVAL, "6h");
  assert.equal(normalizeInterval("4h"), "4h");
  assert.equal(normalizeInterval("1m"), "6h");
  assert.equal(normalizeInterval(null), "6h");
});

test("crosses become arrows below (up) or above (down) the candle", () => {
  const markers = crossMarkers([
    { time: 10, direction: "UP", close: 1 },
    { time: 20, direction: "DOWN", close: 1 }
  ]);
  assert.equal(markers[0].shape, "arrowUp");
  assert.equal(markers[0].position, "belowBar");
  assert.equal(markers[1].shape, "arrowDown");
  assert.equal(markers[1].position, "aboveBar");
  assert.deepEqual(crossMarkers(undefined), []);
  assert.equal(crossMarkers([{ time: 1, direction: "UP" }], true)[0].text, "");
});

test("the chart opens zoomed on the latest candles", () => {
  assert.deepEqual(visibleRange(300, 1200), { from: 160, to: 303 });
  assert.deepEqual(visibleRange(300, 390), { from: 230, to: 303 });
  assert.deepEqual(visibleRange(50, 1200), { from: 0, to: 53 });
});

test("volume bars are coloured by candle direction", () => {
  const bars = volumeBars([
    { time: 1, open: 1, close: 2, volume: 5 },
    { time: 2, open: 2, close: 1, volume: 7 }
  ]);
  assert.equal(bars[0].value, 5);
  assert.match(bars[0].color, /34,197,94/);
  assert.match(bars[1].color, /239,68,68/);
});

test("countdown formats like the reference chart", () => {
  assert.equal(formatCountdown((2 * 3600 + 22 * 60 + 10) * 1000), "02:22:10");
  assert.equal(formatCountdown(0), "00:00:00");
  assert.equal(formatCountdown(26 * 3600 * 1000), "1 d 02:00:00");
  assert.equal(formatCountdown(-1), "");
  assert.equal(formatCountdown(NaN), "");
});

test("explanations are in Spanish and cover every state", () => {
  assert.match(describeOrder("ALCISTA_ORDENADO"), /alcista/);
  assert.match(describeOrder("BAJISTA_ORDENADO"), /bajista/);
  assert.match(describeOrder("MIXTO"), /no hay una tendencia clara/);
  assert.match(describeOrder("INCOMPLETO"), /historia suficiente/);
  assert.match(describeLastCross([]), /Sin cruces/);
  assert.match(describeLastCross(undefined), /Sin cruces/);
  assert.match(describeLastCross([{ time: 1765000000, direction: "UP" }]), /ENCIMA/);
  assert.match(describeLastCross([{ time: 1765000000, direction: "DOWN" }]), /DEBAJO/);
});

test("the dashboard loads the module and keeps the chart read-only", () => {
  const html = fs.readFileSync(path.join(__dirname, "../../frontend/index.html"), "utf8");
  assert.match(html, /<script src="\/dashboard\/ema_chart\.js"><\/script>/);
  assert.match(html, /<details class="advanced" id="ema-tools">/);
  for (const interval of INTERVALS) assert.match(html, new RegExp('data-ema-interval="' + interval + '"'));
  const source = fs.readFileSync(path.join(__dirname, "../../frontend/ema_chart.js"), "utf8");
  assert.doesNotMatch(source, /\/api\/paper/);
  assert.doesNotMatch(source, /method:\s*["']POST/i);
});
