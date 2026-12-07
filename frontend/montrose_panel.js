// "Vista Trading Faro" on the main crypto dashboard: one mini alert per BTC, ETH and SOL for the
// chosen timeframe, with a link that opens the full ticket on the Trading Faro page.
// Read-only and PAPER only: it calls GET /api/plan and never sends any order.
(function () {
  "use strict";
  const SYMBOLS = [["BTCUSDT", "BTC / USDT"], ["ETHUSDT", "ETH / USDT"], ["SOLUSDT", "SOL / USDT"]];
  const root = document.getElementById("montrose-panel");
  if (!root) return;
  let tf = "4h";

  function el(tag, attrs, children) {
    const node = document.createElement(tag);
    Object.entries(attrs || {}).forEach(([key, value]) => {
      if (key === "text") node.textContent = value;
      else if (key === "class") node.className = value;
      else node.setAttribute(key, value);
    });
    (children || []).forEach((child) => node.appendChild(child));
    return node;
  }

  function fmt(value) {
    const n = Number(value);
    return Number.isFinite(n) ? n.toLocaleString("es-ES", { maximumFractionDigits: n >= 100 ? 0 : 2 }) : "–";
  }

  function line(label, value, tone) {
    return el("div", { class: "mp-line" }, [el("span", { class: "muted", text: label }), el("strong", { class: tone || "", text: value })]);
  }

  function card(symbol, name, data) {
    const decision = data.decision;
    const tone = decision === "LONG" ? "mp-pos" : decision === "SHORT" ? "mp-neg" : "mp-wait";
    const plan = data.plan;
    const cons = data.structure && data.structure.consolidation;
    const zones = data.structure || {};
    const children = [
      el("div", { class: "mp-head" }, [el("strong", { text: name }), el("span", { class: "mp-tag " + tone, text: decision })]),
      el("p", { class: "mp-headline", text: data.headline })
    ];
    if (plan) {
      children.push(line("Entrada", fmt(plan.entry)), line("SL", fmt(plan.stop), "mp-neg"), line("Objetivo (2R)", fmt(plan.target), "mp-pos"));
    } else {
      children.push(line("Precio", fmt(data.indicators.last_close)));
    }
    if (zones.nearest_resistance) children.push(line("Resistencia", fmt(zones.nearest_resistance.low) + "–" + fmt(zones.nearest_resistance.high)));
    if (zones.nearest_support) children.push(line("Soporte", fmt(zones.nearest_support.low) + "–" + fmt(zones.nearest_support.high)));
    children.push(el("p", { class: "mp-cons " + (cons && cons.active ? "on" : ""), text: cons && cons.active
      ? "📦 Consolidación " + cons.kind + " entre " + fmt(cons.range_low) + " y " + fmt(cons.range_high)
      : "Sin consolidación clara" }));
    children.push(el("a", { class: "mp-open", href: "/dashboard/montrose.html?symbol=" + encodeURIComponent(symbol) + "&tf=" + encodeURIComponent(tf),
      text: "Abrir ficha completa →" }));
    return el("div", { class: "mp-card" }, children);
  }

  async function load() {
    const grid = root.querySelector(".mp-grid");
    grid.replaceChildren(el("p", { class: "muted", text: "Analizando BTC, ETH y SOL…" }));
    const cards = await Promise.all(SYMBOLS.map(async ([symbol, name]) => {
      try {
        const response = await fetch("/api/plan?symbol=" + symbol + "&tf=" + tf + "&capital=1000");
        const data = await response.json();
        if (!response.ok) throw new Error(data && data.detail ? data.detail : "Error " + response.status);
        return card(symbol, name, data);
      } catch (error) {
        return el("div", { class: "mp-card" }, [el("strong", { text: name }), el("p", { class: "muted", text: "Sin datos: " + error.message })]);
      }
    }));
    grid.replaceChildren(...cards);
  }

  root.querySelectorAll("button[data-tf]").forEach((button) => button.addEventListener("click", () => {
    tf = button.dataset.tf;
    root.querySelectorAll("button[data-tf]").forEach((b) => b.setAttribute("aria-pressed", String(b === button)));
    load();
  }));
  load();
})();
