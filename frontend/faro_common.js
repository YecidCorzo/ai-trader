/* Shared helpers of Trading Faro and Noticias (AI Trader, PAPER only).
   Plain browser script: the DOM is built with textContent only. */
"use strict";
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

function fmt(value, digits) {
  const number = Number(value);
  if (!Number.isFinite(number)) return "–";
  return number.toLocaleString("es-ES", { minimumFractionDigits: digits ?? 2, maximumFractionDigits: digits ?? 2 });
}

// Prices keep enough decimals to tell entry, stop and targets apart (SEK/EUR is about 0,09).
function fmtPrice(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return "–";
  const abs = Math.abs(number);
  const max = abs >= 20 ? 2 : abs >= 1 ? 4 : 6;
  return number.toLocaleString("es-ES", { minimumFractionDigits: 2, maximumFractionDigits: max });
}

function loadRecords() {
  try { return window.AITraderApproval.parseStored(window.localStorage.getItem(window.AITraderApproval.STORAGE_KEY)); } catch (error) { return []; }
}

function saveRecords(records) {
  try { window.localStorage.setItem(window.AITraderApproval.STORAGE_KEY, JSON.stringify(records)); return true; } catch (error) { return false; }
}

async function getJson(url) {
  const response = await fetch(url);
  let body = null;
  try { body = await response.json(); } catch (error) { body = null; }
  if (!response.ok) {
    const detail = body && typeof body.detail === "string" ? body.detail : "Error " + response.status;
    throw new Error(detail);
  }
  return body;
}

const SVG_NS = "http://www.w3.org/2000/svg";

function svgEl(tag, attrs) {
  const node = document.createElementNS(SVG_NS, tag);
  Object.entries(attrs || {}).forEach(([key, value]) => node.setAttribute(key, String(value)));
  return node;
}

function pctText(value) {
  return value === null || value === undefined ? "–" : (value > 0 ? "+" : "") + fmt(value, 0) + "%";
}

function weeksText(weeks) {
  if (weeks === null || weeks === undefined) return "No (en 5 años)";
  if (weeks < 52) return weeks + (weeks === 1 ? " semana" : " semanas");
  const years = Math.round((weeks / 52) * 10) / 10;
  return (Number.isInteger(years) ? String(years) : fmt(years, 1)) + (years === 1 ? " año" : " años");
}

const MONTHS = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"];

function alertValue(row) {
  if (row.value === null || row.value === undefined || row.value === "") return "–";
  if (!Array.isArray(row.value)) return String(row.value);
  const joiner = row.joiner || (row.value.length === 2 && row.label === "Entrada" ? " – " : " · ");
  return row.value.map((v) => fmtPrice(v)).join(joiner);
}

function renderAlert(alert, title, withLegend = true) {
  const rows = alert.rows.map((row, i) => {
    const value = el("div", { class: "alert-value" + (row.tone ? " " + row.tone : ""), text: alertValue(row) });
    if (row.label === "Comentario" && row.value) value.textContent = "“" + row.value + "”";
    if (row.status) value.setAttribute("data-alert-status", alert.ticker);
    if (row.note) value.appendChild(el("small", { text: row.note }));
    return el("div", { class: "alert-row" }, [el("span", { class: "num", text: String(i + 1) }), el("span", { class: "alert-label", text: row.label }), value]);
  });
  const card = el("div", { class: "alert-card" }, [
    el("div", { class: "alert-title" }, [el("strong", { text: "🔔 " + title }), el("span", { class: "alert-badge", text: "IA · PAPER" })])
  ].concat(rows, [el("p", { class: "muted small", text: "Calculada por la IA con fines educativos. No es una recomendación ni se envía ninguna orden." })]));
  const legend = el("details", { class: "alert-legend", open: "" }, [el("summary", { text: "¿Qué significa cada línea?" })].concat(
    AITraderAlert.LEGEND.map(([name, text], i) => el("div", { class: "item" }, [
      el("span", { class: "num", text: String(i + 1) }), el("div", {}, [el("strong", { text: name }), el("p", { text: text })])
    ]))));
  return withLegend ? el("div", { class: "alert-wrap" }, [card, legend]) : el("div", { class: "alert-wrap", style: "grid-template-columns: minmax(0, 560px)" }, [card]);
}

function loadLadders() {
  try { return window.AITraderApproval.parseLadders(window.localStorage.getItem(window.AITraderApproval.LADDER_KEY)); } catch (error) { return []; }
}

function saveLadders(plans) {
  try { window.localStorage.setItem(window.AITraderApproval.LADDER_KEY, JSON.stringify(plans)); return true; } catch (error) { return false; }
}

function unitsText(units, unitName) {
  if (unitName === "monedas") return fmt(units, 6) + " monedas";
  return units + (units === 1 ? " acción" : " acciones");
}
