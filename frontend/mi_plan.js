/* "Mi plan" page (AI Trader, PAPER only). One answer a day. The DOM is built with textContent only. */
"use strict";

let plan = null;

function signedMoney(value, cur) {
  if (value === null || value === undefined) return "–";
  return (value > 0 ? "+" : "") + fmt(value, 2) + (cur ? " " + cur : "");
}

function toneOf(value) {
  return value > 0 ? "pos" : value < 0 ? "neg" : "";
}

// The brain at the top: only says what the AI has really done with this answer.
function setBrain(state, title, line, detail) {
  if (window.AIBrain) window.AIBrain.set(state);
  document.getElementById("mp-brain-state").textContent = title;
  document.getElementById("mp-brain-line").textContent = line;
  document.getElementById("mp-brain-detail").textContent = detail;
}

function renderBrain(data) {
  const entries = data.items.filter((item) => item.entry);
  if (!entries.length) {
    setBrain("error", "SIN DATOS", "No he podido analizar tu lista.", "Inténtalo de nuevo en unos minutos.");
    return;
  }
  const names = (verdict) => entries.filter((i) => i.entry.verdict === verdict).map((i) => i.label).join(", ");
  const enter = names("entrar"), order = names("orden"), watch = names("vigilar");
  const line = enter ? "Entrada de suelo en " + enter + "." : order ? "Prepara la orden de " + order + "."
    : watch ? "Sin entrada todavía. Vigilo de cerca " + watch + "." : "Sin señal de suelo en tu lista.";
  // When the month's pick IS the waiting order, calling it separate could make the person buy twice.
  const picked = data.pick && entries.find((i) => i.symbol === data.pick.symbol);
  const apart = data.pick && !(picked && ["entrar", "orden"].includes(picked.entry.verdict));
  const checks = entries.reduce((sum, item) => sum + item.entry.total, 0);
  setBrain(enter ? "entry" : "done", "ANÁLISIS LISTO", line, "He comprobado " + checks + " señales en " + entries.length
    + (entries.length === 1 ? " mercado" : " mercados") + " de tu lista."
    + (apart ? " La compra de este mes va aparte: " + data.pick.label + "." : ""));
}

function renderFed(data) {
  const fed = data.fed || {};
  document.getElementById("mp-fed-label").textContent = fed.label || "🏦 Viento de la Fed: sin dato";
  document.getElementById("mp-fed-text").textContent = fed.text || "";
  const press = document.getElementById("mp-fed-press");
  press.replaceChildren(...(fed.press || []).map((p) => el("li", {}, [
    el("a", { href: p.link, target: "_blank", rel: "noopener", text: p.title }),
    el("span", { class: "muted small", text: p.date ? " · " + p.date : "" })
  ])));
  document.getElementById("mp-fed-note").textContent = (fed.note || "") + (fed.sources ? " Fuentes: " + fed.sources.join("; ") + "." : "");
}

function renderMonth(data) {
  const box = document.getElementById("mp-month");
  box.replaceChildren();
  const pick = data.pick;
  if (!pick) {
    box.appendChild(el("p", { class: "explain", text: "No hay datos de ningún mercado de tu lista ahora mismo. Revisa la lista o inténtalo más tarde." }));
    return;
  }
  const cur = pick.currency || "";
  const e = pick.estimate;
  box.append(
    el("div", { class: "decision buy", text: "Compra " + fmt(pick.amount, 0) + " " + (cur || "") + " de " + pick.label }),
    el("p", { class: "explain" }, [el("strong", { text: pick.how })]),
    el("p", { class: "explain", text: pick.why }),
    el("div", { class: "plan" }, [
      plainCell("Precio de hoy", fmtPrice(e.last) + " " + cur),
      plainCell("Fondo probable", fmtPrice(e.zone.low) + " – " + fmtPrice(e.zone.high)),
      plainCell("¿Llega en 3 meses?", e.inside ? "ya está dentro" : "~" + Math.round(e.probability_3m * 100) + " %"),
      plainCell("Señales de fondo", e.signs_ok + " de 4")
    ]),
    el("p", { class: "muted small", text: e.why + " " + e.note })
  );
  const note = el("button", { type: "button", class: "secondary", text: "Anotar esta compra cuando la hagas" });
  note.addEventListener("click", () => {
    document.getElementById("mp-buy-symbol").value = pick.symbol;
    document.getElementById("mp-buy-amount").value = String(pick.amount);
    document.getElementById("mp-buy-price").value = String(e.last);
    document.getElementById("mp-buy-date").value = new Date().toISOString().slice(0, 10);
    document.getElementById("mp-buy").scrollIntoView({ behavior: "smooth" });
  });
  box.appendChild(el("div", { class: "decide" }, [note]));
}

function plainCell(label, value) {
  return el("div", {}, [el("div", { class: "muted small", text: label }), el("div", { class: "value", text: value })]);
}

function renderEntries(data) {
  const box = document.getElementById("mp-entries");
  const order = { entrar: 0, orden: 1, vigilar: 2, esperar: 3 };
  const items = data.items.filter((item) => item.entry).sort((a, b) => order[a.entry.verdict] - order[b.entry.verdict]);
  box.replaceChildren();
  if (!items.length) {
    box.appendChild(el("p", { class: "explain", text: "Sin datos ahora mismo para buscar entradas." }));
    return;
  }
  items.forEach((item) => {
    const entry = item.entry;
    const signal = entry.signal;
    const cur = item.currency ? " " + item.currency : "";
    const card = el("article", { class: "mp-entry " + entry.verdict }, [
      el("div", { class: "mp-entry-head" }, [el("h3", { text: item.label }), el("strong", { text: entry.label })]),
      el("p", { class: "explain", text: entry.text })
    ]);
    if (entry.verdict === "entrar" || entry.verdict === "orden") {
      card.appendChild(el("div", { class: "plan" }, [
        plainCell("Entrada", fmtPrice(signal.entry) + cur),
        plainCell("Stop", fmtPrice(signal.stop) + " (−" + fmt(signal.risk_pct, 1) + " %)"),
        plainCell("Objetivo", fmtPrice(signal.target) + cur),
        plainCell("Por cada 1 que arriesgas", "ganarías " + fmt(signal.reward, 1))
      ]));
    }
    card.appendChild(el("p", { class: "muted small", text: (entry.unproven ? "🧪 En prueba. " : "") + entry.record.text }));
    card.appendChild(el("details", {}, [
      el("summary", { text: "Lo que ha mirado la IA: " + entry.ok + " de " + entry.total + " a favor" }),
      el("ul", { class: "mp-checks" }, entry.checks.map((c) => el("li", {
        text: (c.ok === null ? "– " : c.ok ? "✓ " : "✗ ") + c.name + (c.ok === null ? " (sin dato suficiente)" : "")
      })))
    ]));
    box.appendChild(card);
  });
}

function renderList(data) {
  const body = document.getElementById("mp-list");
  body.replaceChildren();
  data.items.forEach((item) => {
    const remove = el("button", { type: "button", class: "secondary", text: "Quitar" });
    remove.addEventListener("click", () => saveSettings({ markets: data.settings.list.filter((s) => s !== item.symbol) }));
    const links = el("span", { class: "small" }, [
      el("a", { href: "/dashboard/montrose.html?symbol=" + encodeURIComponent(item.symbol), text: "Ficha" }),
      document.createTextNode(" · "),
      el("a", { href: "/dashboard/largo-plazo.html?symbol=" + encodeURIComponent(item.symbol), text: "Research" })
    ]);
    if (!item.estimate) {
      body.appendChild(el("tr", {}, [el("td", { text: item.label }), el("td", { colspan: "5", class: "muted", text: "Sin datos: " + item.error }), el("td", {}, [remove])]));
      return;
    }
    const e = item.estimate;
    const cur = item.currency ? " " + item.currency : "";
    const signs = el("td", { title: e.signs.map((s) => (s.ok ? "✓ " : "✗ ") + s.name).join("\n"), text: e.signs_ok + " de 4" });
    body.appendChild(el("tr", {}, [
      el("td", {}, [el("strong", { text: item.label }), el("br"), links]),
      el("td", { text: e.status_label }),
      el("td", { text: fmtPrice(e.last) + cur }),
      el("td", { text: fmtPrice(e.zone.low) + " – " + fmtPrice(e.zone.high) + (e.zone.source === "volatilidad" ? " (por volatilidad)" : "") }),
      el("td", { text: e.inside ? "ya está dentro" : "~" + Math.round(e.probability_3m * 100) + " %" }),
      signs,
      el("td", {}, [remove])
    ]));
  });
  document.getElementById("mp-monthly").value = String(data.settings.monthly);
}

function renderTrading(data) {
  const box = document.getElementById("mp-trade");
  box.replaceChildren();
  data.trading.forEach((t) => {
    if (!t.direction) {
      box.appendChild(el("div", {}, [el("div", { class: "muted small", text: t.label }), el("div", { class: "muted", text: t.error })]));
      return;
    }
    box.appendChild(el("div", {}, [
      el("div", { class: "muted small", text: t.label + (t.new_today ? " · 🆕 ENTRADA NUEVA HOY" : " · sin cambios") }),
      el("div", { class: "value " + (t.direction === "LONG" ? "pos" : "neg"), text: t.direction }),
      el("div", { class: "small", text: t.exit_rule })
    ]));
  });
}

function renderPortfolio(data) {
  const p = data.portfolio;
  document.getElementById("mp-port-head").textContent = p.headline;
  const findings = document.getElementById("mp-findings");
  findings.replaceChildren();
  const icon = { alerta: "⚠️", aviso: "📌", oportunidad: "🟢", info: "ℹ️" };
  p.findings.forEach((f) => findings.appendChild(el("p", { class: "explain", text: icon[f.level] + " " + f.text })));
  const body = document.getElementById("mp-positions");
  body.replaceChildren();
  p.positions.forEach((pos) => body.appendChild(el("tr", {}, [
    el("td", { text: pos.symbol }), el("td", { text: String(pos.buys) }), el("td", { text: fmt(pos.invested, 2) }),
    el("td", { text: fmtPrice(pos.average) }), el("td", { text: pos.price ? fmtPrice(pos.price) : "sin dato" }),
    el("td", { text: pos.value === null ? "–" : fmt(pos.value, 2) }),
    el("td", { class: toneOf(pos.result), text: pos.result === null ? "–" : signedMoney(pos.result) + " (" + (pos.result_pct > 0 ? "+" : "") + fmt(pos.result_pct, 1) + " %)" }),
    el("td", { text: fmt(pos.weight_pct, 0) + " %" })
  ])));
  const purchases = document.getElementById("mp-purchases");
  purchases.replaceChildren();
  data.purchases.forEach((r) => {
    const del = el("button", { type: "button", class: "secondary", text: "Borrar" });
    del.addEventListener("click", async () => {
      await fetch("/api/myplan/portfolio/" + encodeURIComponent(r.id), { method: "DELETE" });
      load();
    });
    purchases.appendChild(el("tr", {}, [el("td", { text: r.date }), el("td", { text: r.symbol }), el("td", { text: fmt(r.amount, 2) }),
      el("td", { text: fmtPrice(r.price) }), el("td", { text: fmt(r.units, 6) }), el("td", {}, [del])]));
  });
}

async function sendJson(method, url, body) {
  const response = await fetch(url, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  let data = null;
  try { data = await response.json(); } catch (error) { data = null; }
  if (!response.ok) throw new Error(data && typeof data.detail === "string" ? data.detail : "Error " + response.status);
  return data;
}

async function saveSettings(change) {
  const status = document.getElementById("mp-settings-status");
  status.className = "muted small";
  status.textContent = "Guardando…";
  try {
    await sendJson("PUT", "/api/myplan/settings", change);
    status.textContent = "Guardado.";
    load();
  } catch (error) {
    status.className = "error";
    status.textContent = error.message;
  }
}

const LOAD_LIMIT_SECONDS = 45;   // the server answers in about 20 s even when a source hangs
let loadId = 0;

async function load() {
  const status = document.getElementById("mp-status");
  const mine = ++loadId;
  const started = Date.now();
  let timeout = null;
  setBrain("thinking", "IA PENSANDO", "Analizando tu lista…", "Precios, RSI, zonas de fondo, divergencias y la Fed.");
  const clock = setInterval(() => {
    const seconds = Math.round((Date.now() - started) / 1000);
    if (mine === loadId && seconds >= 5) {
      status.textContent = "Cargando tu plan… " + seconds + " s. La primera vez descarga años de precios.";
    }
  }, 1000);
  try {
    const limit = new Promise((_, reject) => {
      timeout = setTimeout(() => reject(new Error("el servidor no ha respondido en " + LOAD_LIMIT_SECONDS
        + " segundos. Comprueba que Docker sigue abierto y recarga la página.")), LOAD_LIMIT_SECONDS * 1000);
    });
    const answer = await Promise.race([getJson("/api/myplan"), limit]);
    if (mine !== loadId) return;
    plan = answer;
    clearInterval(clock);
    status.className = "muted small";
    status.textContent = "Actualizado el " + plan.generated_at.replace("T", " ").slice(0, 16) + " UTC"
      + (plan.late && plan.late.length ? ". ⏳ Aún no ha respondido: " + plan.late.join(", ")
        + ". El plan está incompleto: recarga la página en un minuto." : "");
    renderBrain(plan);
    renderFed(plan);
    renderMonth(plan);
    renderEntries(plan);
    renderList(plan);
    renderTrading(plan);
    renderPortfolio(plan);
    document.getElementById("mp-notes").replaceChildren(...plan.notes.map((n) => el("p", { class: "muted small", text: n })));
  } catch (error) {
    if (mine !== loadId) return;
    status.className = "error";
    status.textContent = "No se pudo cargar tu plan: " + error.message;
    setBrain("error", "SIN CONEXIÓN", "No he podido terminar el análisis.", "Inténtalo de nuevo en unos minutos.");
  } finally {
    clearInterval(clock);
    clearTimeout(timeout);
  }
}

document.getElementById("mp-settings").addEventListener("submit", (event) => {
  event.preventDefault();
  const add = document.getElementById("mp-add").value.trim();
  const monthly = Number(document.getElementById("mp-monthly").value);
  const change = { monthly: monthly > 0 ? monthly : undefined };
  if (add && plan) change.markets = plan.settings.list.concat([add]);
  document.getElementById("mp-add").value = "";
  saveSettings(change);
});

document.getElementById("mp-buy").addEventListener("submit", async (event) => {
  event.preventDefault();
  const status = document.getElementById("mp-buy-status");
  try {
    await sendJson("POST", "/api/myplan/portfolio", {
      symbol: document.getElementById("mp-buy-symbol").value.trim(),
      date: document.getElementById("mp-buy-date").value,
      amount: Number(document.getElementById("mp-buy-amount").value),
      price: Number(document.getElementById("mp-buy-price").value)
    });
    status.className = "ok";
    status.textContent = "Compra anotada. La IA la vigilará.";
    event.target.reset();
    load();
  } catch (error) {
    status.className = "error";
    status.textContent = error.message;
  }
});

document.getElementById("mp-buy-date").value = new Date().toISOString().slice(0, 10);
load();
