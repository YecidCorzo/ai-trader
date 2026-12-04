(function (root, factory) {
  const api = factory();
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  if (root) root.AITraderDemoJournal = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  // Manual demo-account journal. Pure functions only; the page stores trades in
  // the browser. Nothing here places, changes or closes any real order.
  const DEFAULT_FEE_RATE = 0.0006; // Bitunix VIP 0 taker, per side
  const STORAGE_KEY = "aiTraderDemoJournal.v1";
  const LATE_ENTRY_DISTANCE = 0.25; // exit 25% or more away from the last close

  function positive(value, label) {
    const number = Number(value);
    if (!Number.isFinite(number) || number <= 0) throw new Error(label + " debe ser un número mayor que 0");
    return number;
  }

  function round2(value) {
    return Math.round(value * 100) / 100;
  }

  function validateOpen(trade) {
    if (!trade || !["LONG", "SHORT"].includes(trade.direction)) throw new Error("Dirección inválida");
    positive(trade.entryPrice, "El precio de entrada");
    positive(trade.cost, "La cantidad (Cost)");
    return true;
  }

  // Net result of a closed linear USDT perpetual trade at 1X.
  // quantity = cost / entry; fees charged on entry and exit notional.
  function computeResult(trade, exitPrice, options) {
    validateOpen(trade);
    const exit = positive(exitPrice, "El precio de cierre");
    const feeRate = options && options.feeRate != null ? Number(options.feeRate) : DEFAULT_FEE_RATE;
    if (!Number.isFinite(feeRate) || feeRate < 0 || feeRate > 0.01) throw new Error("Comisión inválida");
    const funding = options && options.funding != null && options.funding !== "" ? Number(options.funding) : 0;
    if (!Number.isFinite(funding)) throw new Error("Funding inválido");
    const entry = Number(trade.entryPrice);
    const cost = Number(trade.cost);
    const quantity = cost / entry;
    const sign = trade.direction === "LONG" ? 1 : -1;
    const gross = sign * quantity * (exit - entry);
    const fees = cost * feeRate + quantity * exit * feeRate;
    const net = gross - fees + funding;
    return {
      quantity,
      gross: round2(gross),
      fees: round2(fees),
      funding: round2(funding),
      net: round2(net),
      percentOfCost: round2((net / cost) * 100),
      priceMovePercent: round2(((exit - entry) / entry) * 100)
    };
  }

  function summarize(history) {
    const closed = Array.isArray(history) ? history : [];
    const total = closed.reduce((sum, trade) => sum + Number(trade.result.net || 0), 0);
    const winners = closed.filter(trade => trade.result.net > 0).length;
    return {
      trades: closed.length,
      winners,
      losers: closed.length - winners,
      totalNet: round2(total),
      winRatePercent: closed.length ? round2((winners / closed.length) * 100) : null
    };
  }

  // What to do after closing: the rule is always LONG or SHORT, so the owner
  // may re-enter its current direction at any time (agreed 2026-12-03), or
  // switch side when the rule changed.
  function nextAction(closedTrade, ruleDirection, ruleCost) {
    if (!["LONG", "SHORT"].includes(ruleDirection)) {
      return { action: "WAIT", text: "No hay señal disponible ahora. Vuelve a mirar después de la 01:00." };
    }
    if (closedTrade && closedTrade.direction === ruleDirection) {
      return {
        action: "OPEN",
        direction: ruleDirection,
        cost: ruleCost,
        text: "La regla sigue en " + ruleDirection + ". Si quieres seguir, puedes abrir otro " + ruleDirection +
          (Number.isFinite(ruleCost) ? " con " + round2(ruleCost) + " USDT de Cost" : "") +
          " (Isolated, 1X). Mira antes el aviso del RSI: si el precio ya se movió mucho, entra con la mitad."
      };
    }
    return {
      action: "OPEN",
      direction: ruleDirection,
      cost: ruleCost,
      text: "La regla ahora dice " + ruleDirection + ". Nueva operación: abre " + ruleDirection +
        (Number.isFinite(ruleCost) ? " con " + round2(ruleCost) + " USDT de Cost" : "") + " (Isolated, 1X)."
    };
  }

  // One direct instruction for today, combining the rule with the trade the
  // owner recorded in the journal. Informational: it never places orders.
  function directAction(input) {
    const rule = input && input.ruleDirection;
    const coin = (input && input.coin) || "";
    const cost = input && Number(input.cost);
    const open = input && input.openTrade;
    const exit = input && input.exitLevel;
    const money = value => Number(value).toLocaleString("es-ES", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    const exitText = exit ? " Sal solo si un cierre diario queda " + (rule === "LONG" ? "por debajo" : "por encima") +
      " de " + money(exit) + "." : "";
    if (!["LONG", "SHORT"].includes(rule)) {
      return { kind: "wait", title: "ESPERA", detail: "No hay señal disponible ahora. Vuelve a mirar después de la 01:00." };
    }
    if (open && open.direction === rule) {
      return { kind: "hold", title: "MANTÉN tu " + rule + " de " + coin + ". No hagas nada.", detail: exitText.trim() };
    }
    if (input.exitAlreadyCrossed) {
      return { kind: "wait", title: "ESPERA",
        detail: "El último cierre ya está al otro lado del nivel de salida: la regla puede cambiar mañana. Mira después de la 01:00." };
    }
    if (!Number.isFinite(cost) || cost <= 0) {
      return { kind: "wait", title: "Escribe cuánto dinero tienes en tu demo", detail: "Así te digo cuánto poner." };
    }
    // Late-entry guard (display guidance, not part of the tested rule): if the
    // move is already extended (RSI extreme in the rule's direction) or the
    // exit is far away (>= LATE_ENTRY_DISTANCE), suggest half size or waiting.
    const distance = Number(input.exitDistance);
    const farExit = Number.isFinite(distance) && distance >= LATE_ENTRY_DISTANCE;
    const rsi = Number(input.rsi);
    const rsiExtreme = Boolean(input.caution);
    const late = rsiExtreme || farExit;
    const reasons = [];
    if (farExit) reasons.push("la salida está a un " + (distance * 100).toFixed(1).replace(".", ",") + "% del precio");
    if (rsiExtreme && Number.isFinite(rsi)) reasons.push("el RSI está en " + Math.round(rsi) + " (el precio ya se movió mucho)");
    else if (rsiExtreme) reasons.push("el precio ya se movió mucho (RSI extremo)");
    const waitHint = rsiExtreme
      ? " Si prefieres esperar, entra cuando el RSI vuelva " + (rule === "SHORT" ? "por encima de 30." : "por debajo de 70.")
      : " Si prefieres esperar, entra cuando el precio rebote y la salida quede más cerca.";
    const button = "botón «" + (rule === "LONG" ? "Open Long" : "Open Short") + "»";
    if (open && open.direction !== rule) {
      const size = late ? cost / 2 : cost;
      return { kind: "switch", title: "CIERRA tu " + open.direction + " y ABRE " + rule + " de " + coin + " con " +
        money(size) + " USDT", detail: "Isolated · 1X · Market." +
        (late ? " Mitad del tamaño porque " + reasons.join(" y ") + "." : "") + exitText };
    }
    if (late) {
      return { kind: "careful", title: "ENTRA CON LA MITAD: " + rule + " " + coin + " con " + money(cost / 2) + " USDT, o ESPERA",
        detail: "Entrada tardía: " + reasons.join(" y ") + ". Con todo el tamaño (" + money(cost) +
          " USDT) arriesgas demasiado." + waitHint + " Isolated · 1X · Market · " + button + "." + exitText +
          " (Consejo de prudencia, no forma parte de la regla probada.)" };
    }
    return { kind: "enter", title: "ENTRA YA: " + rule + " " + coin + " con " + money(cost) + " USDT",
      detail: "Isolated · 1X · Market · " + button + "." + exitText };
  }

  function emptyState() {
    return { version: 1, open: {}, history: [] };
  }

  function parseState(text) {
    try {
      const state = JSON.parse(text);
      if (!state || state.version !== 1 || typeof state.open !== "object" || !Array.isArray(state.history)) {
        return emptyState();
      }
      return state;
    } catch (error) {
      return emptyState();
    }
  }

  function toCsv(history) {
    const header = ["symbol", "direction", "opened_at", "entry_price", "cost_usdt", "closed_at", "exit_price",
      "reason", "gross_usdt", "fees_usdt", "funding_usdt", "net_usdt", "net_percent_of_cost"];
    const escape = value => {
      const text = String(value == null ? "" : value);
      return /[",\n]/.test(text) ? '"' + text.replace(/"/g, '""') + '"' : text;
    };
    const rows = (history || []).map(t => [t.symbol, t.direction, t.openedAt, t.entryPrice, t.cost, t.closedAt,
      t.exitPrice, t.reason, t.result.gross, t.result.fees, t.result.funding, t.result.net,
      t.result.percentOfCost].map(escape).join(","));
    return [header.join(",")].concat(rows).join("\n") + "\n";
  }

  return { DEFAULT_FEE_RATE, STORAGE_KEY, LATE_ENTRY_DISTANCE, validateOpen, computeResult, summarize, nextAction, directAction,
    emptyState, parseState, toCsv };
});
