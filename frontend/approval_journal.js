(function (root, factory) {
  const api = factory();
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  if (root) root.AITraderApproval = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  // "Modo Montrose": the AI prepares a ticket and the person approves or rejects it.
  // Pure functions only; the page keeps decisions in this browser.
  // Nothing here places, changes or closes any order.
  const STORAGE_KEY = "aiTraderApproval.v1";
  const ACTIONABLE = ["COMPRAR", "LONG", "SHORT"];
  // "Yo compraría igual": the person buys (on paper) although the AI said not to.
  const CONTRARIAN_ALLOWED = ["NO COMPRAR", "ESPERAR"];
  const REJECT_REASONS = {
    no_entiendo: "No entiendo la señal",
    miedo_noche: "Me da miedo dejarla abierta de noche",
    mercado_cerrado: "El mercado está cerrado",
    no_me_gusta: "No me gusta esta empresa o moneda",
    otro: "Otro motivo"
  };

  function positiveOrNull(value) {
    const number = Number(value);
    return Number.isFinite(number) && number > 0 ? number : null;
  }

  function isActionable(record) {
    return Boolean(record) && ACTIONABLE.includes(record.aiDecision) &&
      ["LONG", "SHORT"].includes(record.direction) && positiveOrNull(record.entry) !== null;
  }

  function isContrarian(record) {
    return Boolean(record) && record.userAction === "contrarian" && CONTRARIAN_ALLOWED.includes(record.aiDecision) &&
      record.direction === "LONG" && positiveOrNull(record.entry) !== null;
  }

  // Records the scoreboard follows: tickets the AI proposed, and the person's own contrarian buys.
  function isTracked(record) {
    return isActionable(record) || isContrarian(record);
  }

  function dayOf(iso) {
    return String(iso).slice(0, 10);
  }

  // Build the record saved when the person decides on a ticket.
  function createDecision(ticket, userAction, reason, now) {
    if (!ticket || typeof ticket.ticker !== "string" || !ticket.ticker) throw new Error("Ficha sin ticker");
    if (!["approved", "rejected", "contrarian"].includes(userAction)) throw new Error("Decisión inválida");
    if (userAction === "contrarian") {
      if (!CONTRARIAN_ALLOWED.includes(ticket.aiDecision)) throw new Error("La IA ya propone esta compra: usa Aprobar");
    } else if (!ACTIONABLE.includes(ticket.aiDecision)) {
      throw new Error("Esta ficha no propone ninguna operación");
    }
    if (userAction === "rejected" && !Object.prototype.hasOwnProperty.call(REJECT_REASONS, reason)) {
      throw new Error("Elige un motivo para rechazar");
    }
    const record = {
      id: ticket.ticker + "-" + (now || new Date()).toISOString(),
      createdAt: (now || new Date()).toISOString(),
      market: ticket.market === "crypto" ? "crypto" : "stock",
      ticker: ticket.ticker,
      name: ticket.name || ticket.ticker,
      currency: ticket.currency || "",
      aiDecision: ticket.aiDecision,
      direction: userAction === "contrarian" ? "LONG" : ticket.direction,
      entry: positiveOrNull(ticket.entry),
      stop: positiveOrNull(ticket.stop),
      target: positiveOrNull(ticket.target),
      size: ticket.size || "",
      userAction: userAction,
      reason: userAction === "rejected" ? reason : null,
      lastPrice: null,
      lastPriceAt: null
    };
    if (!isTracked(record)) throw new Error("La ficha no tiene dirección o precio de entrada");
    return record;
  }

  function alreadyDecidedToday(records, ticker, now) {
    const today = dayOf((now || new Date()).toISOString());
    return (records || []).some(function (r) { return r.ticker === ticker && dayOf(r.createdAt) === today; });
  }

  // Percent move in the ticket's direction from the entry to a price.
  function movePercent(record, price) {
    const entry = positiveOrNull(record.entry);
    const p = positiveOrNull(price);
    if (entry === null || p === null) return null;
    const raw = (p - entry) / entry * 100;
    return Math.round((record.direction === "SHORT" ? -raw : raw) * 100) / 100;
  }

  // "Tú vs. la IA": following every AI proposal vs. what the person actually did.
  // Each ticket counts its % move to the latest known price. The AI earns it on the tickets it
  // proposed; the person earns it on the ones they approved or bought anyway (contrarian).
  function scoreboard(records) {
    let ai = 0, you = 0, counted = 0, pending = 0, approved = 0, rejected = 0, contrarian = 0;
    (records || []).forEach(function (r) {
      if (!isTracked(r)) return;
      const move = movePercent(r, r.lastPrice);
      if (move === null) { pending += 1; return; }
      counted += 1;
      if (isContrarian(r)) { contrarian += 1; you += move; return; }
      ai += move;
      if (r.userAction === "approved") { approved += 1; you += move; } else { rejected += 1; }
    });
    ai = Math.round(ai * 100) / 100;
    you = Math.round(you * 100) / 100;
    const diff = Math.round((you - ai) * 100) / 100;
    let text;
    if (counted === 0) {
      text = "Todavía no hay fichas con precio actualizado. Decide algunas fichas y vuelve en unos días.";
    } else if (diff > 0) {
      text = "Vas " + diff.toFixed(2) + " puntos % por delante de la IA. Por ahora decides mejor tú.";
    } else if (diff < 0) {
      text = "Vas " + Math.abs(diff).toFixed(2) + " puntos % por detrás de la IA. Por ahora la IA va mejor.";
    } else {
      text = "Empate: tus decisiones dieron lo mismo que seguir a la IA.";
    }
    return { ai: ai, you: you, diff: diff, counted: counted, pending: pending,
             approved: approved, rejected: rejected, contrarian: contrarian, text: text };
  }

  // Which rejection reasons repeat most: helps the person see their own pattern.
  function reasonSummary(records) {
    const counts = {};
    (records || []).forEach(function (r) {
      if (r.userAction === "rejected" && r.reason) counts[r.reason] = (counts[r.reason] || 0) + 1;
    });
    return Object.keys(counts).sort(function (a, b) { return counts[b] - counts[a]; })
      .map(function (key) { return { reason: key, label: REJECT_REASONS[key] || key, count: counts[key] }; });
  }

  function withPrice(records, ticker, price, now) {
    const p = positiveOrNull(price);
    if (p === null) return records;
    return records.map(function (r) {
      return r.ticker === ticker ? Object.assign({}, r, { lastPrice: p, lastPriceAt: (now || new Date()).toISOString() }) : r;
    });
  }

  function parseStored(text) {
    try {
      const value = JSON.parse(text || "[]");
      return Array.isArray(value) ? value.filter(isTracked) : [];
    } catch (error) {
      return [];
    }
  }

  return {
    STORAGE_KEY: STORAGE_KEY,
    REJECT_REASONS: REJECT_REASONS,
    isActionable: isActionable,
    isContrarian: isContrarian,
    isTracked: isTracked,
    createDecision: createDecision,
    alreadyDecidedToday: alreadyDecidedToday,
    movePercent: movePercent,
    scoreboard: scoreboard,
    reasonSummary: reasonSummary,
    withPrice: withPrice,
    parseStored: parseStored
  };
});
