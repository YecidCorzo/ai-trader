(function (root, factory) {
  const api = factory();
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  if (root) root.AITraderAlert = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  // "Alerta de trading": the AI's ticket summarised in 8 numbered lines.
  // Pure functions only. Nothing here places, changes or closes any order.

  const LEGEND = [
    ["Activo", "La acción o criptomoneda que se analiza."],
    ["Estado", "Por empezar: aún no decidiste. En proceso: la aprobaste o guardaste en papel. Cancelada: la rechazaste o saltó el stop."],
    ["Temporalidad", "Cuánto tiempo representa cada vela que usa la IA. 1D = una vela por día."],
    ["Tipo (Long / Short)", "LONG: apuestas a que el precio subirá. SHORT: apuestas a que caerá. SIN SEÑAL: la IA no abriría nada; se muestra tu plan por si compras igual."],
    ["Entrada", "El rango de precio donde abrir la posición. En el plan escalonado, los 3 precios donde comprar cada parte."],
    ["SL / Stop Loss", "El precio donde se cierra todo para limitar la pérdida."],
    ["TP1 · TP2 · TP3 / Take Profit", "Objetivos de ganancia donde ir cerrando la operación por partes. Si hay resistencias (o soportes en un SHORT) en el camino, se usan como objetivos; si no, 1, 2 y 3 veces lo arriesgado."],
    ["Comentario", "Por qué la IA ve así la operación."]
  ];

  function positive(value) {
    const n = Number(value);
    return Number.isFinite(n) && n > 0 ? n : null;
  }

  // Three take-profit levels at 1, 2 and 3 times the risk (entry to stop), in the trade's direction.
  function takeProfits(entry, stop, direction) {
    const e = positive(entry), s = positive(stop);
    if (e === null || s === null || e === s) return [];
    const risk = Math.abs(e - s);
    const sign = direction === "SHORT" ? -1 : 1;
    return [1, 2, 3].map(function (n) { return e + sign * n * risk; }).filter(function (v) { return v > 0; });
  }

  // Targets at the support/resistance zones in the way of the trade, completed with 1R/2R/3R.
  function zoneTargets(entry, direction, zones, fallback) {
    const list = zones || [];
    const short = direction === "SHORT";
    let levels = short
      ? list.filter(function (z) { return z.kind === "soporte" && z.high < entry * 0.998; }).map(function (z) { return z.high; })
          .sort(function (a, b) { return b - a; })
      : list.filter(function (z) { return z.kind === "resistencia" && z.low > entry * 1.002; }).map(function (z) { return z.low; })
          .sort(function (a, b) { return a - b; });
    levels = levels.slice(0, 3);
    const fromZones = levels.length;
    (fallback || []).forEach(function (f) {
      if (levels.length >= 3) return;
      const edge = levels.length ? levels[levels.length - 1] : entry;
      // Skip a multiple sitting right next to a zone target; never compare with a gap against the entry or another multiple.
      const gap = levels.length && levels.length === fromZones ? entry * 0.01 : 0;
      if (short ? f < edge - gap : f > edge + gap) levels.push(f);
    });
    return { levels: levels, fromZones: fromZones };
  }

  function nearestZoneText(structure, direction) {
    if (!structure) return null;
    const zone = direction === "SHORT" ? structure.nearest_resistance : structure.nearest_support;
    if (!zone) return null;
    const es = function (v) { return Number(v).toLocaleString("es-ES", { maximumFractionDigits: v >= 1 ? 2 : 6 }); };
    return (direction === "SHORT" ? "resistencia cercana " : "soporte cercano ") + es(zone.low) + "–" + es(zone.high) +
      " (" + zone.touches + " toques)";
  }

  function statusFor(records, ticker, now) {
    const today = (now || new Date()).toISOString().slice(0, 10);
    const mine = (records || []).filter(function (r) { return r.ticker === ticker && String(r.createdAt).slice(0, 10) === today; });
    if (!mine.length) return "Por empezar";
    const last = mine[mine.length - 1];
    return last.userAction === "rejected" ? "Cancelada" : "En proceso";
  }

  function ladderStatus(plans, ticker) {
    const mine = (plans || []).filter(function (p) { return p.ticker === ticker; });
    if (!mine.length) return "Por empezar";
    const last = mine[mine.length - 1];
    return last.stopped ? "Cancelada" : "En proceso";
  }

  // Alert for a normal ticket (stock or crypto).
  function ticketAlert(ticket, options) {
    const opts = options || {};
    const proposes = ["COMPRAR", "LONG", "SHORT"].includes(ticket.aiDecision);
    const own = !proposes && ticket.ownPlan ? ticket.ownPlan : null;
    const direction = proposes ? ticket.direction : (own ? "LONG" : null);
    const entry = positive(own ? own.entry : ticket.entry);
    const stop = positive(own ? own.stop : ticket.stop);
    const band = ticket.market === "crypto" ? (entry || 0) * 0.005 : (positive(ticket.atr) || 0) * 0.25;
    const multiples = direction ? takeProfits(entry, stop, direction) : [];
    const zoned = direction && entry !== null && ticket.structure
      ? zoneTargets(entry, direction, ticket.structure.zones, multiples) : { levels: multiples, fromZones: 0 };
    const tps = zoned.levels;
    let type, typeTone;
    if (proposes) { type = direction; typeTone = direction === "SHORT" ? "neg" : "pos"; }
    else { type = "SIN SEÑAL"; typeTone = "wait"; }
    return {
      ticker: ticket.ticker,
      rows: [
        { label: "Activo", value: ticket.name && ticket.name !== ticket.ticker ? ticket.ticker + " · " + ticket.name : ticket.ticker },
        { label: "Estado", value: statusFor(opts.records, ticket.ticker, opts.now), status: true },
        { label: "Temporalidad", value: ticket.tfLabel || "1D", note: ticket.tfStyle || null },
        { label: "Tipo", value: type, tone: typeTone },
        { label: "Entrada", value: entry === null ? null : (band > 0 ? [entry - band, entry + band] : [entry]), note: own ? "tu plan si compras igual" : null },
        { label: "SL", value: stop === null ? null : [stop], tone: "neg",
          note: direction ? nearestZoneText(ticket.structure, direction) : null },
        { label: "TP1 · TP2 · TP3", value: tps.length ? tps : null, tone: "pos",
          note: zoned.fromZones ? zoned.fromZones + (direction === "SHORT" ? " en soportes" : " en resistencias") +
            (zoned.fromZones < tps.length ? ", el resto en 1R/2R/3R" : "") : null },
        { label: "Comentario", value: ticket.comment || ticket.headline || "" }
      ]
    };
  }

  // Alert for the plan of three entries: targets are the way back towards the previous peak.
  function ladderAlert(info, ladder, peak, comment, options) {
    const opts = options || {};
    const first = positive(ladder.entries[0].price);
    const top = positive(peak);
    const tps = first !== null && top !== null && top > first
      ? [first, first + (top - first) / 3, first + 2 * (top - first) / 3] : [];
    return {
      ticker: info.ticker,
      rows: [
        { label: "Activo", value: info.ticker },
        { label: "Estado", value: ladderStatus(opts.plans, info.ticker), status: true },
        { label: "Temporalidad", value: "1D · 1S" },
        { label: "Tipo", value: "LONG escalonado", tone: "pos" },
        { label: "Entrada", value: ladder.entries.map(function (e) { return e.price; }), joiner: " · ", note: "E1 · E2 · E3" },
        { label: "SL", value: [ladder.stop.price], tone: "neg" },
        { label: "TP1 · TP2 · TP3", value: tps.length ? tps : null, tone: "pos",
          note: "volver a la 1.ª entrada, 1/3 y 2/3 del camino al máximo" },
        { label: "Comentario", value: comment || "" }
      ]
    };
  }

  return { LEGEND: LEGEND, takeProfits: takeProfits, zoneTargets: zoneTargets, statusFor: statusFor, ladderStatus: ladderStatus,
           ticketAlert: ticketAlert, ladderAlert: ladderAlert };
});
