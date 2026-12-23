/* Noticias page: past crises, cycle phase, the plan of three entries and current headlines.
   AI Trader, PAPER only: nothing is ever sent to a broker. Needs faro_common.js, approval_journal.js
   and trade_alert.js. */
"use strict";
const A = window.AITraderApproval;

const PHASES = ["Caída", "Posible suelo", "Recuperación", "Alcista"];

const PHASE_HELP = {
  "Caída": "El precio sigue marcando mínimos nuevos del último año. Todavía no hay ninguna señal de que haya tocado fondo.",
  "Posible suelo": "Lleva unas 4 semanas (20 sesiones) sin marcar un mínimo nuevo, aunque sigue por debajo de su media de 50 días. Puede estar formando un suelo.",
  "Recuperación": "Vuelve a cerrar por encima de su media de 50 días: los compradores están volviendo.",
  "Alcista": "Está por encima de sus medias de 100 y 200 días: la tendencia de fondo es buena."
};

function phaseNeeds(name, phase, label) {
  const order = PHASES.indexOf(name), now = PHASES.indexOf(phase.phase);
  if (order === now) return label + " está en esta fase ahora mismo.";
  if (order < now) return label + " ya pasó por esta fase.";
  const toPrice = (target) => fmtPrice(target) + " (un " + fmt((target / phase.last - 1) * 100, 0) + "% más que hoy, " + fmtPrice(phase.last) + ")";
  if (name === "Posible suelo") {
    const left = Math.max(0, 20 - phase.days_since_year_low);
    return "Qué le falta a " + label + ": pasar unas " + left + " sesiones más sin marcar un mínimo nuevo por debajo de " + fmtPrice(phase.year_low) + ".";
  }
  if (name === "Recuperación") return "Qué le falta a " + label + ": cerrar por encima de su media de 50 días, " + toPrice(phase.sma50) + ".";
  return "Qué le falta a " + label + ": superar sus medias de 100 y 200 días, es decir, subir por encima de " +
    toPrice(Math.max(phase.sma100, phase.sma200)) + ".";
}

function renderPhase(phase, label) {
  if (!phase) return el("p", { class: "muted", text: "No se pudo calcular la fase del ciclo." });
  const help = el("div", { class: "phase-help", role: "region", "aria-live": "polite", hidden: "" });
  const buttons = PHASES.map((name) => el("button", { type: "button", class: name === phase.phase ? "on" : "", "aria-expanded": "false", text: name }));
  buttons.forEach((button, i) => button.addEventListener("click", () => {
    const open = button.getAttribute("aria-expanded") === "true";
    buttons.forEach((b) => b.setAttribute("aria-expanded", "false"));
    if (open) { help.hidden = true; return; }
    button.setAttribute("aria-expanded", "true");
    help.replaceChildren(el("strong", { text: PHASES[i] + ": " }), el("span", { text: PHASE_HELP[PHASES[i]] }),
      el("p", { class: "explain", text: phaseNeeds(PHASES[i], phase, label) }));
    help.hidden = false;
  }));
  const steps = el("div", { class: "phase-steps", "aria-label": "Fases del ciclo: pulsa una para ver qué significa" }, buttons);
  return el("div", { class: "phase" }, [
    el("div", { class: "phase-name phase-" + phase.phase.replace(" ", "-"), text: phase.phase }),
    el("div", { style: "flex:1; min-width:240px" }, [
      steps,
      el("p", { class: "muted small", text: "Pulsa una fase para ver qué significa y qué le falta para llegar." }),
      help,
      el("p", { class: "explain", text: phase.text }),
      el("p", { class: "explain", text: "Próxima señal: " + phase.next_step }),
      el("p", { class: "muted small", text: "Precio " + fmtPrice(phase.last) + " · media 50 días " + fmtPrice(phase.sma50) +
        " · media 200 días " + fmtPrice(phase.sma200) + " · " + pctText(phase.pct_from_year_low) + " desde el mínimo del año" })
    ])
  ]);
}

function dateEs(iso) {
  const d = String(iso);
  return Number(d.slice(8, 10)) + " " + MONTHS[Number(d.slice(5, 7)) - 1] + " " + d.slice(0, 4);
}

function spreadLabels(items, minGap) {
  // Keep right-hand labels from overlapping: push each one down if it is too close to the previous.
  const sorted = items.slice().sort((a, b) => a.y - b.y);
  for (let i = 1; i < sorted.length; i += 1) {
    if (sorted[i].y - sorted[i - 1].y < minGap) sorted[i].y = sorted[i - 1].y + minGap;
  }
  return sorted;
}

function buildPriceChart(data) {
  const points = (data.price_history || []).map((p) => ({ t: Date.parse(p.date), date: p.date, v: p.close }));
  if (points.length < 2) return el("p", { class: "muted", text: "No hay suficientes precios para el gráfico." });
  const levels = data.ladder ? data.ladder.entries.map((e) => ({ v: e.price, name: e.n + ".ª entrada", color: "#22c55e" }))
    .concat([{ v: data.ladder.stop.price, name: "Stop", color: "#ef4444" }]) : [];
  const W = 820, H = 360, L = 64, R = 150, T = 24, B = 40;
  const lo = Math.min(...points.map((p) => p.v), ...levels.map((l) => l.v));
  const hi = Math.max(...points.map((p) => p.v), ...levels.map((l) => l.v));
  const pad = (hi - lo) * 0.06 || 1;
  const yMin = Math.max(0, lo - pad), yMax = hi + pad;
  const t0 = points[0].t, t1 = points[points.length - 1].t;
  const x = (t) => L + ((t - t0) / (t1 - t0 || 1)) * (W - L - R);
  const y = (v) => T + ((yMax - v) / (yMax - yMin)) * (H - T - B);
  const svg = svgEl("svg", { viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": "Precio de " + data.label + " con fechas, tus entradas y el stop" });
  for (let k = 0; k <= 4; k += 1) {
    const v = yMin + ((yMax - yMin) * k) / 4;
    svg.appendChild(svgEl("line", { x1: L, x2: W - R, y1: y(v), y2: y(v), stroke: "#1f2a40" }));
    const label = svgEl("text", { x: L - 8, y: y(v) + 4, "text-anchor": "end", fill: "#96a4bc", "font-size": 12 });
    label.textContent = fmt(v, v >= 10 ? 0 : 2);
    svg.appendChild(label);
  }
  // Date labels: every month on short charts, every quarter on long ones; the year is always shown.
  const months = (t1 - t0) / (30.4 * 86400000);
  const every = months > 18 ? 3 : months > 8 ? 2 : 1;
  const first = new Date(t0);
  for (let d = new Date(Date.UTC(first.getUTCFullYear(), first.getUTCMonth() + 1, 1)); d.getTime() <= t1; d.setUTCMonth(d.getUTCMonth() + every)) {
    const xx = x(d.getTime());
    svg.appendChild(svgEl("line", { x1: xx, x2: xx, y1: T, y2: H - B, stroke: "#162033" }));
    const label = svgEl("text", { x: xx, y: H - B + 18, "text-anchor": "middle", fill: "#96a4bc", "font-size": 12 });
    label.textContent = MONTHS[d.getUTCMonth()] + " " + String(d.getUTCFullYear()).slice(2);
    svg.appendChild(label);
  }
  svg.appendChild(svgEl("polyline", { points: points.map((p) => x(p.t).toFixed(1) + "," + y(p.v).toFixed(1)).join(" "),
    fill: "none", stroke: "#93b4ff", "stroke-width": 2.5, "stroke-linejoin": "round" }));
  const labels = [];
  levels.forEach((l) => {
    svg.appendChild(svgEl("line", { x1: L, x2: W - R, y1: y(l.v), y2: y(l.v), stroke: l.color, "stroke-width": 1.5, "stroke-dasharray": "6 5" }));
    labels.push({ y: y(l.v), text: l.name + " " + fmtPrice(l.v), color: l.color });
  });
  spreadLabels(labels, 16).forEach((l) => {
    const text = svgEl("text", { x: W - R + 8, y: l.y + 4, fill: l.color, "font-size": 12, "font-weight": 700 });
    text.textContent = l.text;
    svg.appendChild(text);
  });
  const peak = points.reduce((a, b) => (b.v > a.v ? b : a));
  const last = points[points.length - 1];
  [[peak, "Máximo " + fmtPrice(peak.v) + " · " + dateEs(peak.date), "#f0c674", -12], [last, "Hoy " + fmtPrice(last.v), "#ffffff", -12]].forEach(([p, text, color, dy]) => {
    svg.appendChild(svgEl("circle", { cx: x(p.t), cy: y(p.v), r: 5, fill: color }));
    const anchor = x(p.t) > W - R - 120 ? "end" : x(p.t) < L + 120 ? "start" : "middle";
    const label = svgEl("text", { x: x(p.t), y: y(p.v) + dy, "text-anchor": anchor, fill: color, "font-size": 13, "font-weight": 700 });
    label.textContent = text;
    svg.appendChild(label);
  });
  return svg;
}

function buildCrisisBars(data) {
  const today = { name: data.label + " hoy (por ahora)", dd: data.current.drawdown_pct, today: true,
    detail: "lleva " + weeksText(data.current.weeks_since_peak) + " cayendo desde su máximo" };
  const rows = [today].concat(data.episodes.map((e) => ({
    name: e.name, dd: e.max_drawdown_pct, today: false,
    detail: "fondo en " + weeksText(e.weeks_to_bottom) + " · " +
      (e.weeks_to_recover === null ? "no recuperó en 5 años" : "recuperó en " + weeksText(e.weeks_to_recover))
  }))).sort((a, b) => b.dd - a.dd);
  const rowH = 46, W = 860, L = 340, R = 70, T = 34;
  const H = T + rows.length * rowH + 10;
  const x = (dd) => L + (Math.min(100, Math.abs(dd)) / 100) * (W - L - R);
  const svg = svgEl("svg", { viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": "Cuánto cayó cada crisis comparada con la caída de hoy" });
  [0, 25, 50, 75, 100].forEach((v) => {
    svg.appendChild(svgEl("line", { x1: x(v), x2: x(v), y1: T - 6, y2: H - 8, stroke: "#1f2a40" }));
    const label = svgEl("text", { x: x(v), y: T - 12, "text-anchor": "middle", fill: "#96a4bc", "font-size": 11 });
    label.textContent = v === 0 ? "0%" : "−" + v + "%";
    svg.appendChild(label);
  });
  rows.forEach((row, i) => {
    const yy = T + i * rowH;
    const name = svgEl("text", { x: L - 10, y: yy + 17, "text-anchor": "end", fill: row.today ? "#ffffff" : "#e8edf8", "font-size": 13, "font-weight": row.today ? 800 : 600 });
    name.textContent = row.name;
    svg.appendChild(name);
    const detail = svgEl("text", { x: L - 10, y: yy + 33, "text-anchor": "end", fill: "#96a4bc", "font-size": 11 });
    detail.textContent = row.detail;
    svg.appendChild(detail);
    svg.appendChild(svgEl("rect", { x: L, y: yy + 6, width: Math.max(2, x(row.dd) - L), height: 24, rx: 4,
      fill: row.today ? "#ffffff" : "#ef4444", opacity: row.today ? 0.95 : 0.55 }));
    const value = svgEl("text", { x: x(row.dd) + 6, y: yy + 23, fill: row.today ? "#ffffff" : "#fca5a5", "font-size": 13, "font-weight": 700 });
    value.textContent = "−" + fmt(Math.abs(row.dd), 0) + "%";
    svg.appendChild(value);
  });
  if (data.ladder) {
    data.ladder.entries.slice(1).map((e) => [e.drawdown_pct, e.n + ".ª", "#22c55e"])
      .concat([[data.ladder.stop.drawdown_pct, "Stop", "#f87171"]]).forEach(([dd, name, color]) => {
        svg.appendChild(svgEl("line", { x1: x(dd), x2: x(dd), y1: T - 4, y2: H - 8, stroke: color, "stroke-width": 1.5, "stroke-dasharray": "5 4" }));
        const label = svgEl("text", { x: x(dd), y: H - 0, "text-anchor": "middle", fill: color, "font-size": 11, "font-weight": 700 });
        label.textContent = name;
        svg.appendChild(label);
      });
  }
  svg.setAttribute("viewBox", "0 0 " + W + " " + (H + 8));
  return svg;
}

function comparisonSentence(data) {
  const today = data.current;
  const deeper = data.episodes.filter((e) => e.max_drawdown_pct < today.drawdown_pct);
  const recovered = data.episodes.filter((e) => e.weeks_to_recover !== null);
  let text = data.label + " está un " + fmt(Math.abs(today.drawdown_pct), 0) + "% por debajo de su máximo de los últimos 3 años (" +
    fmtPrice(today.peak) + " el " + dateEs(today.peak_date) + "), hace " + weeksText(today.weeks_since_peak) + ". ";
  text += deeper.length
    ? deeper.length + " de las " + data.episodes.length + " caídas comparadas llegaron más abajo que esto. "
    : "Ya cayó más que todas las crisis comparadas. ";
  text += recovered.length + " de " + data.episodes.length + " recuperaron su máximo en menos de 5 años.";
  return text;
}

function historyTable(data) {
  const head = el("tr", {}, ["Caída", "Medido con", "Caída máxima", "Hasta el fondo", "Recuperó el máximo", "Rebote 6 meses", "Rebote 1 año"]
    .map((h) => el("th", { text: h })));
  const rows = [el("tr", {}, [
    el("td", { text: "HOY" }), el("td", { text: data.label }), el("td", { text: pctText(data.current.drawdown_pct) + " (por ahora)" }),
    el("td", { text: weeksText(data.current.weeks_since_peak) + " (sigue)" }), el("td", { text: "–" }), el("td", { text: "–" }), el("td", { text: "–" })
  ])].concat(data.episodes.map((e) => el("tr", {}, [
    el("td", { text: e.name }), el("td", { text: e.measure }), el("td", { text: pctText(e.max_drawdown_pct) }),
    el("td", { text: weeksText(e.weeks_to_bottom) }), el("td", { text: weeksText(e.weeks_to_recover) }),
    el("td", { text: pctText(e.rebound_26w_pct) }), el("td", { text: pctText(e.rebound_52w_pct) })
  ])));
  return el("div", { class: "table-wrap" }, [el("table", {}, [el("thead", {}, [head]), el("tbody", {}, rows)])]);
}

function renderHistory(container, data) {
  container.replaceChildren();
  container.appendChild(el("h3", { text: "¿En qué fase del ciclo está " + data.label + "?" }));
  container.appendChild(renderPhase(data.phase, data.label));

  container.appendChild(el("h3", { text: "El precio de " + data.label + " y tus entradas" }));
  container.appendChild(el("p", { class: "muted small", text: "Precio de cierre de cada semana (últimos 3 años como máximo). Las líneas verdes son tus 3 entradas y la roja el stop del plan de abajo." }));
  container.appendChild(el("div", { class: "chart-wrap" }, [buildPriceChart(data)]));

  container.appendChild(el("h3", { text: "¿Cuánto cayeron otras crisis?" }));
  container.appendChild(el("p", { class: "explain", text: comparisonSentence(data) }));
  container.appendChild(el("div", { class: "chart-wrap" }, [buildCrisisBars(data)]));
  container.appendChild(el("p", { class: "muted small", text: "Cada barra es lo máximo que cayó desde su máximo. La barra blanca es la caída de hoy. Las líneas verticales marcan dónde están tu 2.ª entrada, tu 3.ª entrada y el stop." }));
  container.appendChild(historyTable(data));

  container.appendChild(renderLadder(data));

  const stories = el("details", {}, [el("summary", { text: "¿Qué pasó en cada crisis? (noticias de entonces)" })]);
  stories.appendChild(el("ul", {}, data.episodes.map((e) => el("li", {}, [
    el("strong", { text: e.name + ": " }),
    el("span", { text: e.story + " Máximo el " + dateEs(e.peak_date) + ", fondo el " + dateEs(e.bottom_date) + "." })
  ]))));
  container.appendChild(stories);

  container.appendChild(el("h3", { text: "Noticias de ahora" }));
  const safeNews = (data.news || []).filter((n) => typeof n.link === "string" && n.link.startsWith("https://"));
  if (safeNews.length) {
    container.appendChild(el("ul", { class: "news" }, safeNews.map((n) => {
      const link = el("a", { href: n.link, target: "_blank", rel: "noopener noreferrer", text: n.title });
      return el("li", {}, [link, el("span", { class: "muted small", text: " · " + (n.publisher || "") + (n.date ? " · " + n.date : "") })]);
    })));
  } else {
    container.appendChild(el("p", { class: "muted", text: "No hay titulares disponibles ahora mismo." }));
  }
  (data.notes || []).forEach((note) => container.appendChild(el("p", { class: "muted small", text: note })));
}


function renderLadder(data) {
  const box = el("div", {}, [el("h3", { text: "Plan de 3 entradas y stop" })]);
  const ladder = data.ladder;
  if (!ladder) {
    box.appendChild(el("p", { class: "muted", text: "No se pudo calcular el plan: " + (data.ladder_error || "faltan datos") + "." }));
    return box;
  }
  const cur = data.currency ? " " + data.currency : "";
  const info = data.ticketInfo || { ticker: data.symbol };
  box.appendChild(renderAlert(AITraderAlert.ladderAlert(info, ladder, data.current.peak,
    (data.phase ? "Fase: " + data.phase.phase + ". " : "") + "Compra en 3 partes; si cierra por debajo del SL, se vende todo.",
    { plans: loadLadders() }), "Alerta: plan de 3 entradas", false));
  box.appendChild(el("p", { class: "explain", text: ladder.explanation }));
  const head = el("tr", {}, ["Entrada", "Precio", "Desde el máximo", "Dinero", "Cantidad", "Coste", "De dónde sale"].map((h) => el("th", { text: h })));
  const rows = ladder.entries.map((e) => el("tr", {}, [
    el("td", { text: e.n + ".ª" }), el("td", { text: fmtPrice(e.price) + cur }), el("td", { text: fmt(e.drawdown_pct, 0) + "%" }),
    el("td", { text: e.weight_pct + "%" }),
    el("td", { text: e.units > 0 ? unitsText(e.units, ladder.unit_name) : "0 (no alcanza)" }),
    el("td", { text: fmt(e.cost) + cur }), el("td", { class: "small", text: e.source })
  ])).concat([el("tr", {}, [
    el("td", { class: "neg", text: "Stop" }), el("td", { class: "neg", text: fmtPrice(ladder.stop.price) + cur }),
    el("td", { text: fmt(ladder.stop.drawdown_pct, 0) + "%" }), el("td", { text: "–" }), el("td", { text: "Vender todo" }),
    el("td", { text: "–" }), el("td", { class: "small", text: ladder.stop.source })
  ])]);
  box.appendChild(el("div", { class: "table-wrap" }, [el("table", {}, [el("thead", {}, [head]), el("tbody", {}, rows)])]));

  const sHead = el("tr", {}, ["Si entran…", "Cantidad", "Precio medio", "Dinero usado", "Pérdida si salta el stop", "Ganancia si vuelve a la 1.ª entrada"].map((h) => el("th", { text: h })));
  const sRows = ladder.scenarios.map((sc) => el("tr", {}, [
    el("td", { text: sc.filled === 1 ? "solo la 1.ª" : sc.filled === 2 ? "la 1.ª y la 2.ª" : "las 3" }),
    el("td", { text: unitsText(sc.units, ladder.unit_name) }), el("td", { text: fmtPrice(sc.average) + cur }),
    el("td", { text: fmt(sc.cost) + cur }), el("td", { class: "neg", text: "−" + fmt(sc.loss_at_stop) + cur }),
    el("td", { class: "pos", text: (sc.gain_if_back_to_first >= 0 ? "+" : "") + fmt(sc.gain_if_back_to_first) + cur })
  ]));
  if (sRows.length) box.appendChild(el("div", { class: "table-wrap" }, [el("table", {}, [el("thead", {}, [sHead]), el("tbody", {}, sRows)])]));
  if (!ladder.enough) {
    box.appendChild(el("p", { class: "error", text: ladder.min_capital
      ? "⚠ Con " + fmt(ladder.capital) + cur + " no alcanza para todas las entradas. Escribe arriba, en «Dinero en tu cuenta demo», al menos " +
        fmt(ladder.min_capital, 0) + cur + " y vuelve a pulsar Buscar."
      : "⚠ Con este dinero no alcanza para todas las entradas." }));
  }
  const used = ladder.scenarios.length ? ladder.scenarios[ladder.scenarios.length - 1].cost : 0;
  box.appendChild(el("p", { class: "muted small", text:
    "Usarías " + fmt(used) + cur + " de " + fmt(ladder.capital) + cur + ". Cuanto más lejos está el stop, menos dinero se puede usar para no perder más del " +
    fmt(ladder.risk_percent, 1) + "% del capital." }));
  box.appendChild(el("p", { class: "muted small", text: ladder.warning }));

  const save = el("button", { type: "button", class: "contrarian", text: "📌 Guardar este plan en papel" });
  const message = el("p", { class: "muted", role: "status" });
  save.addEventListener("click", () => {
    try {
      const plans = loadLadders();
      const info = data.ticketInfo || { ticker: data.symbol, market: data.is_crypto ? "crypto" : "stock" };
      if (plans.some((p) => p.ticker === info.ticker && !p.stopped)) throw new Error("Ya tienes un plan abierto para " + info.ticker + ".");
      const plan = A.createLadder(info, ladder, new Date());
      if (!saveLadders(plans.concat([plan]))) throw new Error("No se pudo guardar en este navegador");
      message.className = "ok";
      message.textContent = "Plan guardado. En tu cuenta demo: compra la 1.ª entrada ahora y deja órdenes límite para la 2.ª (" +
        fmtPrice(ladder.entries[1].price) + ") y la 3.ª (" + fmtPrice(ladder.entries[2].price) + "), con stop en " + fmtPrice(ladder.stop.price) + ".";
      refreshLadderStatus();
    } catch (error) {
      message.className = "error";
      message.textContent = error.message;
    }
  });
  if (ladder.scenarios.length) box.appendChild(el("div", { class: "decide" }, [save]));
  box.appendChild(message);
  return box;
}


// ---------- page ----------
function refreshLadderStatus() {
  const plans = loadLadders();
  document.querySelectorAll("[data-alert-status]").forEach((node) => {
    node.textContent = AITraderAlert.ladderStatus(plans, node.getAttribute("data-alert-status"));
  });
}

function marketSymbol(text) {
  const typed = String(text || "").trim();
  const coin = typed.toUpperCase().replace(/-?USD(T)?$/, "");
  return ["BTC", "ETH", "SOL"].includes(coin) ? coin + "USDT" : typed;
}

async function loadNews(symbolText, capitalValue) {
  const symbol = marketSymbol(symbolText);
  const capital = Number(capitalValue) > 0 ? Number(capitalValue) : 1000;
  const status = document.getElementById("news-status");
  const container = document.getElementById("history");
  const button = document.getElementById("news-run");
  if (!symbol) { status.textContent = "Escribe una acción (AAPL, Coinbase) o BTC, ETH o SOL."; return; }
  document.getElementById("news-symbol").value = symbol;
  document.getElementById("news-capital").value = String(capital);
  button.disabled = true;
  status.textContent = "Buscando caídas históricas, fase del ciclo y noticias de " + symbol + "…";
  container.replaceChildren();
  try {
    const data = await getJson("/api/history/compare?symbol=" + encodeURIComponent(symbol) + "&capital=" + encodeURIComponent(capital));
    data.ticketInfo = { ticker: data.is_crypto ? symbol.toUpperCase() : (data.symbol || symbol), market: data.is_crypto ? "crypto" : "stock", currency: data.currency };
    renderHistory(container, data);
    refreshLadderStatus();
    status.textContent = "";
    try { window.history.replaceState(null, "", "?symbol=" + encodeURIComponent(symbol) + "&capital=" + encodeURIComponent(capital)); } catch (error) { /* only the address bar */ }
  } catch (error) {
    status.textContent = "No se pudo cargar: " + error.message;
  } finally {
    button.disabled = false;
  }
}

document.getElementById("news-form").addEventListener("submit", (event) => {
  event.preventDefault();
  loadNews(document.getElementById("news-symbol").value, document.getElementById("news-capital").value);
});
document.querySelectorAll("button.chip").forEach((chip) => chip.addEventListener("click", () => {
  loadNews(chip.dataset.symbol, document.getElementById("news-capital").value);
}));

(function openFromLink() {
  const params = new URLSearchParams(window.location.search);
  const symbol = params.get("symbol");
  if (symbol && symbol.length <= 40) loadNews(symbol, params.get("capital"));
})();
