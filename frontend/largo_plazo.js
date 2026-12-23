/* "Inversiones a largo plazo" page (AI Trader, PAPER only). The DOM is built with textContent only. */
"use strict";

const VERDICT_CLASS = { buy: "buy", wait: "wait", no: "no" };

function fmtMoney(value, currency) {
  const n = Number(value);
  if (!Number.isFinite(n)) return "sin dato";
  const abs = Math.abs(n);
  const text = abs >= 1e9 ? fmt(n / 1e9, 1) + " mil M" : abs >= 1e6 ? fmt(n / 1e6, 1) + " M" : fmt(n, 0);
  return text + (currency ? " " + currency : "");
}

function pct(value, digits) {
  if (value === null || value === undefined || !Number.isFinite(Number(value))) return "–";
  return (value > 0 ? "+" : "") + fmt(value, digits ?? 1) + " %";
}

function tone(value) {
  if (value === null || value === undefined) return "";
  return value > 0 ? "pos" : value < 0 ? "neg" : "";
}

function scoreBar(score) {
  const box = el("div", { class: "lt-bar", role: "img", "aria-label": score === null ? "sin dato" : "puntos " + score + " de 2" });
  if (score === null || score === undefined) { box.appendChild(el("span", { class: "muted small", text: "sin dato" })); return box; }
  const fill = el("span", { class: "lt-bar-fill " + (score > 0 ? "pos" : score < 0 ? "neg" : "zero") });
  const width = Math.abs(score) / 2 * 50;
  fill.style.width = (score === 0 ? 2 : width) + "%";
  fill.style.left = score >= 0 ? "50%" : (50 - width) + "%";
  box.appendChild(fill);
  box.appendChild(el("span", { class: "lt-bar-mid" }));
  return box;
}

function card(title, children) {
  return el("section", { class: "card" }, [el("h2", { text: title })].concat(children));
}

function verdictCard(data) {
  const v = data.verdict;
  const cur = data.currency || "";
  const children = [
    el("div", { class: "lt-head" }, [
      el("div", {}, [
        el("strong", { text: (data.name || data.label) + " · " + data.symbol }),
        el("div", { class: "muted small", text: "Datos hasta el " + (data.as_of || "–") + " · usa " + v.components_used + " de " + v.components_total + " partes del análisis" })
      ]),
      el("div", { class: "lt-score", text: v.score + "/100" })
    ]),
    el("div", { class: "decision " + (VERDICT_CLASS[v.tone] || "wait"), text: v.verdict }),
    el("p", { class: "explain", text: data.entry.text })
  ];
  const facts = el("div", { class: "plan" }, [
    plainCell("Precio de cierre semanal", fmtPrice(data.entry.last) + " " + cur),
    plainCell("Caída desde su máximo de 3 años", pct(data.current.drawdown_pct, 0)),
    plainCell("Primera señal de giro (temprana)", data.entry.early_trigger ? fmtPrice(data.entry.early_trigger.price) + " " + cur : "ya la superó"),
    plainCell("Confirmación fuerte (tardía)", data.entry.trigger ? fmtPrice(data.entry.trigger.price) + " " + cur : "sin dato")
  ]);
  children.push(facts);
  if (data.entry.early_trigger) children.push(el("p", { class: "muted small", text: data.entry.early_trigger.text }));
  if (data.entry.trigger) children.push(el("p", { class: "muted small", text: data.entry.trigger.text }));
  if (data.entry.crisis_zone) children.push(el("p", { class: "muted small", text: data.entry.crisis_zone.text }));
  return card("Veredicto de la IA", children);
}

function plainCell(label, value) {
  return el("div", {}, [el("div", { class: "muted small", text: label }), el("div", { class: "value", text: value })]);
}

function bottomCard(data) {
  const b = data.entry.bottom;
  if (!b) return null;
  const cur = data.currency || "";
  const rows = el("tbody");
  b.entries.forEach((e) => rows.appendChild(el("tr", {}, [
    el("td", { text: e.n + ".ª compra" }),
    el("td", { text: fmtPrice(e.price) + " " + cur }),
    el("td", { text: pct(e.drawdown_pct, 0) }),
    el("td", { text: fmt(e.amount, 2) + " " + cur }),
    el("td", { class: "small", text: e.source })
  ])));
  rows.appendChild(el("tr", {}, [
    el("td", { class: "neg", text: "Stop" }), el("td", { class: "neg", text: fmtPrice(b.stop.price) + " " + cur }),
    el("td", { text: pct(b.stop.drawdown_pct, 0) }), el("td", { text: "vender todo" }), el("td", { class: "small", text: b.stop.source })
  ]));
  const outcomes = el("tbody");
  b.outcomes.forEach((o) => outcomes.appendChild(el("tr", {}, [
    el("td", { text: o.label + " (" + fmtPrice(o.price) + " " + cur + ")" }),
    el("td", { class: tone(o.result), text: (o.result > 0 ? "+" : "") + fmt(o.result, 2) + " " + cur + " (" + pct(o.result_pct) + ")" })
  ])));
  return card("🎯 Intentar comprar el fondo", [
    el("p", { class: "explain", text: b.text }),
    el("div", { class: "table-wrap" }, [el("table", {}, [
      el("thead", {}, [el("tr", {}, ["", "Precio", "Caída desde máximo", "Dinero", "Por qué ahí"].map((t) => el("th", { text: t })))]),
      rows
    ])]),
    el("p", { class: "explain", text: "Si entran las 3 compras, tu precio medio sería " + fmtPrice(b.average_if_all) + " " + cur +
      ". Si solo entra la 1.ª y salta el stop, perderías " + fmt(Math.abs(b.only_first.loss_at_stop), 2) + " " + cur + "." }),
    el("div", { class: "table-wrap" }, [el("table", {}, [
      el("thead", {}, [el("tr", {}, ["Con las 3 compras hechas, si el precio…", "Resultado"].map((t) => el("th", { text: t })))]),
      outcomes
    ])]),
    el("p", { class: "muted small", text: "Consejo: crea alertas de Discord en la 2.ª y 3.ª compra y en el stop (Trading Faro → Mis alertas en Discord), así no tienes que vigilarlo. Las crisis pasadas orientan, pero esta caída puede ser más profunda que todas ellas." })
  ]);
}

function componentsCard(data) {
  const rows = data.components.map((c) => el("div", { class: "lt-comp" }, [
    el("div", { class: "lt-comp-head" }, [
      el("strong", { text: c.name }),
      el("span", { class: "muted small", text: "peso " + fmt(c.weight, 1) + " · " + (c.score === null ? "sin dato" : (c.score > 0 ? "+" : "") + fmt(c.score, 1) + " puntos") })
    ]),
    scoreBar(c.score),
    el("p", { class: "small", text: c.text })
  ]));
  return card("Cómo llegó a esta conclusión", [
    el("p", { class: "muted small", text: "Cada parte puntúa de −2 (muy mala) a +2 (muy buena). Las que tienen más peso cuentan más. Las que no tienen datos no cuentan." })
  ].concat(rows));
}

function pathChart(current, ranking) {
  const lines = [{ name: "Hoy", color: "#ffffff", path: current.path || [] }]
    .concat(ranking.slice(0, 2).map((r, i) => ({ name: r.name, color: i === 0 ? "#f0c674" : "#7da7ff", path: r.path || [] })));
  const maxW = Math.max(26, Math.min(260, Math.round((current.weeks_since_peak || 0) * 1.6) + 10));
  const pts = lines.flatMap((l) => l.path.filter((p) => p.w <= maxW));
  if (!pts.length) return null;
  const minPct = Math.min(-10, ...pts.map((p) => p.pct));
  const maxPct = Math.max(10, ...pts.map((p) => p.pct));
  const W = 720, H = 260, L = 44, R = 12, T = 12, B = 28;
  const x = (w) => L + (w / maxW) * (W - L - R);
  const y = (v) => T + ((maxPct - v) / (maxPct - minPct)) * (H - T - B);
  const svg = svgEl("svg", { viewBox: "0 0 " + W + " " + H, class: "lt-chart", role: "img",
    "aria-label": "Caída de hoy comparada con las crisis más parecidas, en % desde el máximo" });
  [0, -25, -50, -75].filter((v) => v >= minPct).forEach((v) => {
    svg.appendChild(svgEl("line", { x1: L, x2: W - R, y1: y(v), y2: y(v), stroke: "#263047", "stroke-width": 1 }));
    const label = svgEl("text", { x: 4, y: y(v) + 4, fill: "#96a4bc", "font-size": 11 });
    label.textContent = v + "%";
    svg.appendChild(label);
  });
  const now = svgEl("line", { x1: x(current.weeks_since_peak), x2: x(current.weeks_since_peak), y1: T, y2: H - B,
    stroke: "#4a5b7a", "stroke-dasharray": "4 4" });
  svg.appendChild(now);
  const axis = svgEl("text", { x: W - R, y: H - 8, fill: "#96a4bc", "font-size": 11, "text-anchor": "end" });
  axis.textContent = "semanas desde el máximo →";
  svg.appendChild(axis);
  lines.forEach((l) => {
    const p = l.path.filter((q) => q.w <= maxW);
    if (p.length < 2) return;
    svg.appendChild(svgEl("polyline", { points: p.map((q) => x(q.w).toFixed(1) + "," + y(q.pct).toFixed(1)).join(" "),
      fill: "none", stroke: l.color, "stroke-width": l.name === "Hoy" ? 2.6 : 1.8 }));
  });
  const legend = el("div", { class: "lt-legend" }, lines.map((l) => el("span", {}, [
    el("i", { style: "background:" + l.color }), document.createTextNode(l.name)])));
  return el("div", {}, [svg, legend]);
}

function crisisCard(data) {
  const children = [];
  const comp = data.components.find((c) => c.id === "crisis");
  children.push(el("p", { class: "explain", text: comp ? comp.text : "" }));
  if (data.crisis_ranking.length) {
    const chart = pathChart(data.current, data.crisis_ranking);
    if (chart) children.push(chart);
    const body = el("tbody");
    data.crisis_ranking.forEach((r) => body.appendChild(el("tr", {}, [
      el("td", { text: r.name }),
      el("td", { text: r.similarity_pct + " %" }),
      el("td", { text: pct(r.pct_at_same_week, 0) }),
      el("td", { text: pct(r.bottom_pct, 0) + " (semana " + r.weeks_to_bottom + ")" }),
      el("td", { text: r.weeks_to_recover === null ? "no en 5 años" : r.weeks_to_recover + " semanas" })
    ])));
    children.push(el("div", { class: "table-wrap" }, [el("table", {}, [
      el("thead", {}, [el("tr", {}, ["Crisis", "Parecido", "Caída a estas alturas", "Fondo", "Recuperó su máximo en"].map((t) => el("th", { text: t })))]),
      body
    ])]));
    children.push(el("p", { class: "muted small", text: "Parecido: cuánto se parece, semana a semana, la caída de hoy a la de cada crisis desde su máximo. Las crisis del S&P 500 caen menos que una acción o una cripto, así que el parecido es aproximado." }));
  }
  return card("¿A qué crisis pasada se parece?", children);
}

function companyCard(data) {
  const comp = data.components.find((c) => c.id === "empresa");
  const f = data.company;
  if (!f) return card("La empresa (números oficiales)", [el("p", { class: "explain", text: comp ? comp.text : "Sin dato." })]);
  const years = (f.annual.revenue || []).map((r) => r.end.slice(0, 4));
  const row = (label, key, money) => {
    const series = f.annual[key] || [];
    return el("tr", {}, [el("td", { text: label })].concat(years.map((y) => {
      const item = series.find((r) => r.end.slice(0, 4) === y);
      return el("td", { class: item ? tone(item.value) : "", text: item ? (money ? fmtMoney(item.value) : fmt(item.value, 2)) : "sin dato" });
    })));
  };
  const r = f.ratios;
  const children = [
    el("p", { class: "explain", text: comp.text }),
    el("div", { class: "table-wrap" }, [el("table", {}, [
      el("thead", {}, [el("tr", {}, [el("th", { text: "Año fiscal (USD)" })].concat(years.map((y) => el("th", { text: y }))))]),
      el("tbody", {}, [row("Ventas", "revenue", true), row("Beneficio neto", "net_income", true),
        row("Resultado operativo", "operating_income", true), row("Caja de las operaciones", "operating_cash_flow", true),
        row("Beneficio por acción", "eps_diluted", false)])
    ])]),
    el("div", { class: "plan" }, [
      plainCell("Crecimiento de ventas", pct(r.revenue_growth_pct)),
      plainCell("Margen neto", r.net_margin_pct === null ? "sin dato" : fmt(r.net_margin_pct, 1) + " %"),
      plainCell("Efectivo menos deuda", fmtMoney(r.cash_minus_debt, "USD")),
      plainCell("PER (precio / beneficio)", r.price_to_earnings === null ? "sin dato" : fmt(r.price_to_earnings, 1))
    ]),
    el("p", { class: "muted small" }, [
      document.createTextNode("Fuente: " + f.source + " · " + f.company + ". Valor en bolsa aproximado: " + fmtMoney(r.market_cap, "USD") + ". "),
      el("a", { href: f.filings_url, target: "_blank", rel: "noopener", text: "Ver los informes en la SEC" })
    ])
  ];
  return card("La empresa (números oficiales)", children);
}

function planCard(data) {
  const plan = data.entry.plan;
  if (!plan) return null;
  const cur = data.currency || "";
  const body = el("tbody");
  plan.scenarios.forEach((s) => body.appendChild(el("tr", {}, [
    el("td", { text: (s.change_pct > 0 ? "sube un " : s.change_pct < 0 ? "baja un " : "acaba igual: ") + (s.change_pct ? Math.abs(s.change_pct) + " %" : "") + " (" + fmtPrice(s.final_price) + " " + cur + ")" }),
    el("td", { class: tone(s.result_pct), text: fmt(s.value, 2) + " " + cur + " (" + pct(s.result_pct) + ")" }),
    el("td", { class: tone(s.all_at_once_pct), text: pct(s.all_at_once_pct, 0) })
  ])));
  return card("Plan: comprar poco a poco", [
    el("p", { class: "explain", text: plan.text }),
    el("div", { class: "plan" }, [
      plainCell("Total", fmt(plan.capital, 2) + " " + cur), plainCell("Cada mes", fmt(plan.monthly, 2) + " " + cur),
      plainCell("Meses", String(plan.months)), plainCell("Precio de hoy", fmtPrice(data.entry.last) + " " + cur)
    ]),
    el("div", { class: "table-wrap" }, [el("table", {}, [
      el("thead", {}, [el("tr", {}, ["Si al final del plan el precio…", "Tu dinero comprando cada mes", "Si lo compras todo hoy"].map((t) => el("th", { text: t })))]),
      body
    ])]),
    el("p", { class: "muted small", text: "Simulación sencilla: el precio va en línea recta de hoy al precio final. Sin comisiones. Solo para ver el riesgo antes de empezar." })
  ]);
}

function newsCard(data) {
  const comp = data.components.find((c) => c.id === "noticias");
  const list = el("ul", { class: "lt-news" }, data.news.map((n) => el("li", {}, [
    el("a", { href: n.link, target: "_blank", rel: "noopener", text: n.title }),
    el("span", { class: "muted small", text: " · " + (n.publisher || "") + (n.date ? " · " + n.date : "") })
  ])));
  return card("Noticias recientes", [el("p", { class: "muted small", text: comp ? comp.text : "" }), list]);
}

function render(data) {
  const box = document.getElementById("lt-result");
  box.replaceChildren();
  [verdictCard(data), bottomCard(data), componentsCard(data), crisisCard(data), companyCard(data), planCard(data), newsCard(data),
    card("Importante", data.notes.map((n) => el("p", { class: "muted small", text: n })))]
    .filter(Boolean).forEach((node) => box.appendChild(node));
}

async function runResearch(event) {
  if (event) event.preventDefault();
  const symbol = document.getElementById("lt-symbol").value.trim();
  const capital = Number(document.getElementById("lt-capital").value);
  const months = document.getElementById("lt-months").value;
  const status = document.getElementById("lt-status");
  const button = document.getElementById("lt-run");
  if (!symbol) return;
  if (!(capital > 0)) { status.className = "error"; status.textContent = "Escribe cuánto dinero invertirías"; return; }
  button.disabled = true;
  status.className = "muted";
  status.textContent = "La IA está haciendo el research de " + symbol + " (precios de 10 años, crisis, empresa y noticias)… puede tardar unos segundos.";
  try {
    const data = await getJson("/api/longterm/research?symbol=" + encodeURIComponent(symbol) + "&capital=" +
      encodeURIComponent(capital) + "&months=" + encodeURIComponent(months));
    status.textContent = "";
    render(data);
    loadJournal();
  } catch (error) {
    status.className = "error";
    status.textContent = error.message;
  } finally {
    button.disabled = false;
  }
}

async function loadJournal() {
  const status = document.getElementById("lt-journal-status");
  try {
    const data = await getJson("/api/longterm/journal");
    document.getElementById("lt-lesson").textContent = data.lesson;
    const verdicts = document.getElementById("lt-verdict-rows");
    verdicts.replaceChildren();
    Object.entries(data.by_verdict).forEach(([label, v]) => {
      const cell = (h) => el("td", { class: h ? tone(h.avg_pct) : "", text: h ? pct(h.avg_pct) + " de media · " + h.positive_pct + " % subió (" + h.n + ")" : "–" });
      verdicts.appendChild(el("tr", {}, [el("td", { text: label }), el("td", { text: String(v.count) }),
        cell(v.horizons["1m"]), cell(v.horizons["3m"]), cell(v.horizons["6m"]), cell(v.horizons["12m"])]));
    });
    const learning = document.getElementById("lt-learning-rows");
    learning.replaceChildren();
    data.learning.forEach((x) => learning.appendChild(el("tr", {}, [
      el("td", { text: x.name }), el("td", { text: String(x.checked) }),
      el("td", { text: x.hit_rate_pct === null ? "aún sin datos" : x.hit_rate_pct + " %" })])));
    const rows = document.getElementById("lt-records");
    rows.replaceChildren();
    data.records.forEach((r) => {
      const del = el("button", { type: "button", class: "secondary", text: "Borrar" });
      del.addEventListener("click", async () => {
        await fetch("/api/longterm/journal/" + encodeURIComponent(r.id), { method: "DELETE" });
        loadJournal();
      });
      const ret = (v) => el("td", { class: tone(v), text: pct(v) });
      rows.appendChild(el("tr", {}, [
        el("td", { text: r.date }), el("td", { text: r.label }), el("td", { text: r.verdict + " (" + r.score + ")" }),
        el("td", { text: fmtPrice(r.price) + (r.currency ? " " + r.currency : "") }),
        ret(r.returns["1m"]), ret(r.returns["3m"]), ret(r.returns["6m"]), ret(r.returns["12m"]), ret(r.return_to_date),
        el("td", {}, [del])
      ]));
    });
    status.textContent = data.records.length ? "" : "Todavía no hay análisis guardados.";
  } catch (error) {
    status.className = "error";
    status.textContent = "No se pudo cargar el historial: " + error.message;
  }
}

async function runIdeas(refresh) {
  const status = document.getElementById("lt-ideas-status");
  const box = document.getElementById("lt-ideas");
  const buttons = [document.getElementById("lt-ideas-run"), document.getElementById("lt-ideas-refresh")];
  const capital = Number(document.getElementById("lt-capital").value) || 1000;
  const months = document.getElementById("lt-months").value;
  buttons.forEach((b) => { b.disabled = true; });
  status.className = "muted";
  status.textContent = "La IA está analizando 27 mercados (10 años de precios, crisis, empresas y noticias). La primera vez puede tardar 1 o 2 minutos…";
  try {
    const data = await getJson("/api/longterm/ideas?capital=" + encodeURIComponent(capital) + "&months=" +
      encodeURIComponent(months) + (refresh ? "&refresh=true" : ""));
    status.className = "muted small";
    status.textContent = "Calculado el " + data.generated_at.replace("T", " ").slice(0, 16) + " UTC" +
      (data.failed.length ? " · sin datos: " + data.failed.map((f) => f.symbol).join(", ") : "");
    const body = el("tbody");
    data.items.forEach((it, i) => {
      const cur = it.currency ? " " + it.currency : "";
      const open = el("button", { type: "button", class: "secondary", text: "Ver research" });
      open.addEventListener("click", () => {
        document.getElementById("lt-symbol").value = it.symbol;
        runResearch();
        document.getElementById("lt-new").scrollIntoView({ behavior: "smooth" });
      });
      body.appendChild(el("tr", {}, [
        el("td", { text: String(i + 1) }),
        el("td", { text: (it.name || it.label) + " · " + it.label }),
        el("td", { class: it.tone === "buy" ? "pos" : it.tone === "no" ? "neg" : "", text: it.verdict }),
        el("td", { text: it.score + "/100" }),
        el("td", { text: fmtPrice(it.price) + cur }),
        el("td", { text: pct(it.drawdown_pct, 0) }),
        el("td", { text: it.early_trigger ? fmtPrice(it.early_trigger.price) + cur : "ya la superó" }),
        el("td", {}, [open])
      ]));
    });
    box.replaceChildren(
      el("p", { class: "explain" }, [el("strong", { text: data.headline })]),
      el("div", { class: "table-wrap" }, [el("table", {}, [
        el("thead", {}, [el("tr", {}, ["#", "Mercado", "Veredicto", "Puntos", "Precio", "Caída desde máximo", "Primera señal de giro", ""].map((t) => el("th", { text: t })))]),
        body
      ])]),
      ...data.notes.map((n) => el("p", { class: "muted small", text: n }))
    );
    loadJournal();
  } catch (error) {
    status.className = "error";
    status.textContent = error.message;
  } finally {
    buttons.forEach((b) => { b.disabled = false; });
  }
}
document.getElementById("lt-ideas-run").addEventListener("click", () => runIdeas(false));
document.getElementById("lt-ideas-refresh").addEventListener("click", () => runIdeas(true));

document.getElementById("lt-form").addEventListener("submit", runResearch);
document.querySelectorAll("button.chip").forEach((chip) => chip.addEventListener("click", () => {
  document.getElementById("lt-symbol").value = chip.dataset.symbol;
  runResearch();
}));
(function openFromLink() {
  const symbol = new URLSearchParams(window.location.search).get("symbol");
  if (symbol && /^[A-Za-z0-9.\-=&]{1,40}$/.test(symbol)) {
    document.getElementById("lt-symbol").value = symbol;
    runResearch();
  }
})();
loadJournal();
