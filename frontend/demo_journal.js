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
  // Beyond these the panel says only "wait" (no half-size option): the exit is so far away,
  // or the move so stretched, that even half the size risks a large loss before the rule exits.
  const WAIT_ENTRY_DISTANCE = 0.40;
  const WAIT_RSI_LOW = 20;   // SHORT: RSI below this = fall too extreme to chase
  const WAIT_RSI_HIGH = 80;  // LONG: RSI above this = rise too extreme to chase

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
      return { kind: "wait", reason: "close_crossed", title: "ESPERA",
        detail: "El último cierre ya está al otro lado del nivel de salida: la regla puede cambiar mañana. Mira después de la 01:00." };
    }
    if (input.liveCrossed) {
      // The live price is already past the exit: if the day closes there, the rule exits or flips.
      return { kind: "wait", size: 0, reason: "exit_crossed", title: "ESPERA: hoy no abras nada en " + coin,
        detail: "El precio de ahora ya está " + (rule === "LONG" ? "por debajo" : "por encima") + " de la salida (" +
          money(exit) + "). Si el día cierra así, la regla cambia a la 01:00. Vuelve a mirar después de la 01:00." };
    }
    // Late-entry guard (display guidance, not part of the tested rule): if the
    // move is already extended (RSI extreme in the rule's direction) or the
    // exit is far away (>= LATE_ENTRY_DISTANCE), suggest half size or waiting;
    // if it is very extended (>= WAIT_ENTRY_DISTANCE or RSI beyond 20/80), say only wait.
    const distance = Number(input.exitDistance);
    const farExit = Number.isFinite(distance) && distance >= LATE_ENTRY_DISTANCE;
    const rsi = Number(input.rsi);
    const rsiVeryExtreme = input.rsi != null && Number.isFinite(rsi) &&
      (rule === "SHORT" ? rsi < WAIT_RSI_LOW : rsi > WAIT_RSI_HIGH);
    const rsiExtreme = Boolean(input.caution) || rsiVeryExtreme;
    const late = rsiExtreme || farExit;
    const tooLate = (Number.isFinite(distance) && distance >= WAIT_ENTRY_DISTANCE) || rsiVeryExtreme;
    const reasons = [];
    if (farExit) reasons.push("la salida está a un " + (distance * 100).toFixed(1).replace(".", ",") + "% del precio");
    if (rsiExtreme && Number.isFinite(rsi) && input.rsi != null) reasons.push("el RSI está en " + Math.round(rsi) + " (el precio ya se movió mucho)");
    else if (rsiExtreme) reasons.push("el precio ya se movió mucho (RSI extremo)");
    const wentWord = rule === "SHORT" ? "rebota" : "corrige";
    const comeBack = " El panel te volverá a proponer entrar cuando la salida quede a menos de un " + (WAIT_ENTRY_DISTANCE * 100).toFixed(0) +
      "% y el RSI vuelva " + (rule === "SHORT" ? "por encima de " + WAIT_RSI_LOW : "por debajo de " + WAIT_RSI_HIGH) +
      ". Vuelve a mirar mañana después de la 01:00. (Consejo de prudencia, no forma parte de la regla probada.)";
    if (tooLate && open && open.direction !== rule) {
      return { kind: "switch", size: 0, title: "CIERRA tu " + open.direction + " de " + coin + ". No abras " + rule + " todavía: ESPERA",
        detail: "La regla ya está en " + rule + ", pero " + reasons.join(" y ") + ". Si entras ahora y " + coin + " " + wentWord +
          ", perderías mucho antes de que la regla diga «sal»." + comeBack };
    }
    if (tooLate && !open) {
      return { kind: "wait", size: 0, title: "ESPERA: hoy no abras nada en " + coin,
        detail: "La regla sigue en " + rule + ", pero " + reasons.join(" y ") + ". Si entras ahora y " + coin + " " + wentWord +
          ", perderías mucho antes de que la regla diga «sal»." + comeBack };
    }
    if (!Number.isFinite(cost) || cost <= 0) {
      return { kind: "wait", title: "Escribe cuánto dinero tienes en tu demo", detail: "Así te digo cuánto poner." };
    }
    const waitHint = rsiExtreme
      ? " Si prefieres esperar, entra cuando el RSI vuelva " + (rule === "SHORT" ? "por encima de 30." : "por debajo de 70.")
      : " Si prefieres esperar, entra cuando el precio rebote y la salida quede más cerca.";
    const button = "botón «" + (rule === "LONG" ? "Open Long" : "Open Short") + "»";
    if (open && open.direction !== rule) {
      const size = late ? cost / 2 : cost;
      return { kind: "switch", size, title: "CIERRA tu " + open.direction + " y ABRE " + rule + " de " + coin + " con " +
        money(size) + " USDT", detail: "Isolated · 1X · Market." +
        (late ? " Mitad del tamaño porque " + reasons.join(" y ") + "." : "") + exitText };
    }
    if (late) {
      return { kind: "careful", size: cost / 2, title: "ENTRA CON LA MITAD: " + rule + " " + coin + " con " + money(cost / 2) + " USDT, o ESPERA",
        detail: "Entrada tardía: " + reasons.join(" y ") + ". Con todo el tamaño (" + money(cost) +
          " USDT) arriesgas demasiado." + waitHint + " Isolated · 1X · Market · " + button + "." + exitText +
          " (Consejo de prudencia, no forma parte de la regla probada.)" };
    }
    return { kind: "enter", size: cost, title: "ENTRA YA: " + rule + " " + coin + " con " + money(cost) + " USDT",
      detail: "Isolated · 1X · Market · " + button + "." + exitText };
  }

  // Beginner explanations with today's numbers. Pure text, for the "Aprende" box.
  function explainToday(input) {
    const coin = (input && input.coin) || "la moneda";
    const rule = input && input.direction;
    if (!["LONG", "SHORT"].includes(rule)) return [];
    const isLong = rule === "LONG";
    const num = (value, digits) => Number(value).toLocaleString("es-ES",
      { minimumFractionDigits: digits == null ? 2 : digits, maximumFractionDigits: digits == null ? 2 : digits });
    const price = Number(input.price);
    const exit = Number(input.exit);
    const rsi = input.rsi == null ? NaN : Number(input.rsi);
    const items = [];
    const action = input.action || {};
    const away = Number.isFinite(price) && price > 0 && Number.isFinite(exit) && exit > 0
      ? Math.abs(exit - price) / price * 100 : NaN;
    const verdict = {
      wait: ["¿Por qué hoy dice ESPERA?",
        "La tendencia sigue siendo " + rule + ", pero el precio ya se movió tanto que entrar ahora es arriesgado" +
        (Number.isFinite(away) ? ": la salida está a un " + num(away, 1) + "%" : "") +
        (Number.isFinite(rsi) ? " y el RSI está en " + num(rsi, 0) : "") +
        ". Es como subirse a un tren que ya ha salido: puedes, pero si frena de golpe te caes. Esperar puede hacerte " +
        "perder parte del movimiento, pero evita la peor entrada."],
      careful: ["¿Por qué hoy dice ENTRA CON LA MITAD?",
        "La tendencia es " + rule + ", pero el precio ya se ha movido bastante" +
        (Number.isFinite(away) ? " (la salida está a un " + num(away, 1) + "%)" : "") +
        ". Con la mitad del dinero participas, pero si el precio se da la vuelta pierdes la mitad."],
      enter: ["¿Por qué hoy dice ENTRA YA?",
        "La tendencia es " + rule + " y la salida está cerca" + (Number.isFinite(away) ? " (" + num(away, 1) + "%)" : "") +
        ": si la regla se equivoca, sabes cuánto perderías y no es mucho. Es el tipo de entrada que se probó en el backtest."],
      hold: ["¿Por qué hoy dice MANTÉN?",
        "Ya tienes una operación en la misma dirección que la regla. Mientras el cierre diario no cruce la salida, " +
        "la tendencia sigue y no hay nada que hacer. Lo más difícil en trading es no tocar lo que funciona."],
      switch: ["¿Por qué hoy dice CIERRA?",
        "Tu operación va en contra de lo que dice ahora la regla (" + rule + "). Cuando la tendencia cambia, la regla " +
        "sale de la operación antigua para no seguir perdiendo."]
    }[action.kind];
    if (action.kind === "wait" && action.reason === "close_crossed") {
      items.push({ title: "¿Por qué hoy dice ESPERA?",
        text: "El último cierre diario ya quedó al otro lado de la salida, así que la regla está a punto de cambiar. " +
          "Mañana después de la 01:00 verás la nueva dirección; entrar ahora sería ir en contra de ese cambio." });
    } else if (action.kind === "wait" && action.reason === "exit_crossed") {
      items.push({ title: "¿Por qué hoy dice ESPERA?",
        text: "El precio ya ha cruzado la salida de la regla. Si el día cierra así, a la 01:00 la regla sale o cambia de " +
          "dirección. Entrar ahora sería apostar justo cuando la tendencia puede estar terminando." });
    } else if (verdict) items.push({ title: verdict[0], text: verdict[1] });
    items.push({ title: "LONG y SHORT",
      text: "LONG = ganas si el precio SUBE. SHORT = ganas si el precio BAJA. Hoy la regla dice " + rule +
        ": apuesta a que " + coin + (isLong ? " sube." : " baja.") });
    const smas = (input.smas || []).filter(item => Number.isFinite(Number(item.value)));
    if (smas.length) {
      const below = smas.filter(item => item.vote === "SHORT").length;
      const lines = smas.map(item => "media de " + item.days + " días = " + num(item.value) + " → el precio está " +
        (item.vote === "SHORT" ? "por DEBAJO (vota SHORT)" : "por ENCIMA (vota LONG)"));
      items.push({ title: "¿Por qué " + rule + " y no " + (isLong ? "SHORT" : "LONG") + "? Las medias móviles",
        text: "Una media de 50 días es el precio promedio de los últimos 50 cierres diarios. Suaviza los saltos y enseña " +
          "hacia dónde va el precio a medio plazo: si el precio está por debajo de su media, la tendencia de ese plazo es " +
          "bajista; si está por encima, alcista. Hoy, con " + coin + " a " + num(price) + ": " + lines.join("; ") + ". " +
          (smas.length - below) + " votan LONG y " + below + " votan SHORT, y gana la mayoría (2 de 3): " + rule + ". " +
          "Quizá has oído hablar de la EMA: es parecida, pero da más peso a los últimos días. Esta regla usa la media " +
          "simple (SMA), que es la que se probó en el backtest." });
    }
    if (Number.isFinite(rsi)) {
      const state = rsi < 30 ? "BAJÓ muy rápido (se llama «sobrevendido»)"
        : rsi > 70 ? "SUBIÓ muy rápido (se llama «sobrecomprado»)" : "no se ha movido de forma extrema";
      const against = (isLong && rsi > 70) || (!isLong && rsi < 30);
      items.push({ title: "El RSI (la línea morada de abajo en la gráfica)",
        text: "Es un número de 0 a 100 que mide lo fuerte y rápido que se ha movido el precio en los últimos 14 días. " +
          "Por debajo de 30: ha bajado muy rápido. Por encima de 70: ha subido muy rápido. No dice hacia dónde irá, " +
          "pero después de un movimiento extremo a menudo hay un respiro o un rebote, aunque no siempre. Hoy está en " +
          num(rsi, 0) + ": " + coin + " " + state + "." +
          (against ? " Entrar ahora en " + rule + " sería «perseguir» un movimiento que ya ocurrió; por eso el panel " +
            "pide prudencia." : "") +
          " La regla no usa el RSI para decidir LONG o SHORT; el panel solo lo usa para aconsejarte cuándo entrar." });
    }
    if (Number.isFinite(away)) {
      const loss = away + 0.12;
      items.push({ title: "El % hasta la salida = cuánto podrías perder",
        text: "Es cuánto tendría que " + (isLong ? "BAJAR" : "SUBIR") + " " + coin + " para que la regla diga «sal». Hoy: " +
          num(away, 1) + "%. Ejemplo: si entras con 100 USDT en " + rule + " a 1X y el precio llega a la salida, pierdes " +
          "unos " + num(loss, 0) + " USDT (con comisiones). Cuanto más lejos esté la salida, más arriesgas. Por eso, con " +
          "más de un 40%, el panel te dice ESPERA. La salida está lejos cuando el precio se ha alejado mucho de sus medias, " +
          "porque las medias van «detrás» del precio." });
    }
    const since = /^\d{4}-\d{2}-\d{2}$/.test(input.since || "") ? input.since.slice(8, 10) + "/" + input.since.slice(5, 7) : null;
    items.push({ title: "Cómo leer la gráfica de hoy",
      text: "Cada vela es un día: verde si cerró más alto que abrió, roja si cerró más bajo. El fondo " +
        (isLong ? "verde" : "rojo") + " indica que la regla está en " + rule + (since ? " desde el " + since : "") + ". " +
        "La flecha " + (isLong ? "verde ▲" : "roja ▼") + " marca el día en que cambió. La línea azul es el precio al que " +
        "entró la regla ese día (no es tu entrada si no tienes nada abierto). La línea naranja discontinua es la salida" +
        (Number.isFinite(exit) && exit > 0 ? " (" + num(exit) + ")" : "") + ". Las tres líneas de medias se pintan " +
        "de rojo si votan SHORT y de verde si votan LONG. Abajo, la línea morada es el RSI, con dos rayas en 30 y 70." });
    items.push({ title: "¿Por qué 1X y no 10X?",
      text: "Con 1X solo arriesgas el dinero que pones. Con 10X mueves 10 veces más dinero: un movimiento de cerca " +
        "del 10% en tu contra te liquida, es decir, pierdes todo lo que pusiste en esa operación." });
    items.push({ title: "El cierre diario (la 01:00)",
      text: "La regla solo mira el precio una vez al día, al cierre de la vela diaria (01:00 hora de Suecia). Lo que " +
        "pase durante el día no cuenta. Así evitas reaccionar a cada subida o bajada." });
    return items;
  }

  // Volatility chart data: the 30-day line coloured by level, and each day's move as a bar.
  const VOL_LEVELS = [[40, "#22c55e", "baja"], [80, "#f59e0b", "media"], [Infinity, "#ef4444", "alta"]];
  function volLevel(value) {
    const level = VOL_LEVELS.find(([limit]) => Number(value) < limit) || VOL_LEVELS[2];
    return { color: level[1], name: level[2] };
  }
  function volatilityChartData(history) {
    const points = (Array.isArray(history) ? history : []).filter(point =>
      Number.isFinite(Number(point.time)) && point.vol_30d != null && Number.isFinite(Number(point.vol_30d)));
    return {
      vol: points.map(point => ({ time: Number(point.time), value: Number(point.vol_30d),
        color: volLevel(point.vol_30d).color })),
      moves: points.filter(point => point.move != null && Number.isFinite(Number(point.move))).map(point => ({
        time: Number(point.time), value: Number(point.move),
        color: Number(point.move) >= 0 ? "rgba(34, 197, 94, 0.7)" : "rgba(239, 68, 68, 0.7)" }))
    };
  }
  // Share of capital the trend rule would use at a given volatility (20% target, capped at 1x).
  function ruleExposure(volPercent) {
    const vol = Number(volPercent);
    if (!Number.isFinite(vol) || vol <= 0) return null;
    return Math.min(1, 20 / vol);
  }

  // Beginner explanation of a volatility number, with the coin's own figure.
  function explainVolatility(volPercent, coin) {
    const vol = Number(volPercent);
    if (!Number.isFinite(vol) || vol <= 0) return [];
    const name = coin || "la moneda";
    const day = vol / Math.sqrt(365);
    const month = vol / Math.sqrt(12);
    const fmt = value => value.toFixed(1).replace(".", ",");
    const level = volLevel(vol);
    const exposure = ruleExposure(vol);
    return [
      { title: "¿Qué es la volatilidad?",
        text: "Es cuánto sube y baja el precio, en cualquier dirección. No dice si va a subir o a bajar: solo lo " +
          "«nervioso» que está el mercado. Se mide con los movimientos de los últimos 30 días y se expresa como un % " +
          "al año para poder comparar monedas." },
      { title: "¿Qué significa " + fmt(vol) + "% para " + name + "?",
        text: "Un día normal, " + name + " se mueve más o menos un " + fmt(day) + "% arriba o abajo; en un mes normal, un " +
          fmt(month) + "%. Con 100 USDT eso es ±" + fmt(day) + " USDT en un día normal y ±" + fmt(month) +
          " USDT en un mes. Hay días mucho peores que el normal: mira las barras grandes del gráfico." },
      { title: "Baja, media o alta",
        text: "Baja (menos del 40%): el precio se mueve poco; las operaciones van despacio. Media (40–80%): lo normal en " +
          "cripto. Alta (80% o más): movimientos grandes y rápidos en los dos sentidos; puedes ganar o perder mucho en " +
          "pocos días. Hoy " + name + " está en " + level.name.toUpperCase() + "." },
      { title: "¿Alta volatilidad es buena o mala?",
        text: "Ni una cosa ni otra: significa más riesgo, no más ganancia. Con volatilidad alta, la misma cantidad de " +
          "dinero puede ganar o perder más en menos tiempo. Por eso los traders profesionales ponen MENOS dinero cuando " +
          "la volatilidad sube." +
          (exposure != null ? " Tu regla hace justo eso: con " + fmt(vol) + "% usaría más o menos un " +
            Math.round(exposure * 100) + "% de tu dinero." : "") },
      { title: "¿Por qué una línea y no velas?",
        text: "Las velas sirven para el PRECIO: cada una muestra cómo abrió, el máximo, el mínimo y el cierre de un día. " +
          "La volatilidad es un solo número por día, así que se dibuja como una línea. Las velas de " + name +
          " las tienes en la gráfica de «Ver más», y las barras de debajo de la línea enseñan lo que se movió cada día." }
    ];
  }

  // ---- Plan adherence (issue #178): my result versus the v1 rule ----
  // v1 cost model per side (0.10% fee + 0.05% slippage), used only for comparison.
  const MODEL_COST_PER_SIDE = 0.0015;

  function dayOf(iso) {
    return typeof iso === "string" ? iso.slice(0, 10) : null;
  }

  function daysBetween(fromDay, toDay) {
    const a = Date.parse(fromDay + "T00:00:00Z");
    const b = Date.parse(toDay + "T00:00:00Z");
    return Number.isFinite(a) && Number.isFinite(b) ? Math.round((b - a) / 86400000) : null;
  }

  // What the rule said when the trade was opened (stored with the trade).
  function ruleSnapshot(current, suggestedCost) {
    if (!current || !["LONG", "SHORT"].includes(current.direction)) return null;
    const since = /^\d{4}-\d{2}-\d{2}$/.test(current.since_execute_on || "") ? current.since_execute_on : null;
    const entry = Number(current.entry_price);
    return {
      direction: current.direction,
      since,
      entryPrice: Number.isFinite(entry) && entry > 0 ? entry : null,
      suggestedCost: Number.isFinite(Number(suggestedCost)) && Number(suggestedCost) > 0 ? Number(suggestedCost) : null
    };
  }

  // The rule's own exit: the first direction change after the rule's entry day.
  function ruleExit(rule, events) {
    if (!rule || !rule.since || !Array.isArray(events)) return null;
    const next = events.find(event => event && event.execute_on > rule.since && event.direction !== rule.direction);
    if (!next || next.execution_open == null) return null;
    const price = Number(next.execution_open);
    return Number.isFinite(price) && price > 0 ? { day: next.execute_on, price } : null;
  }

  // Splits "my result - the rule's result" into entry, exit and cost effects (USDT, same size as mine).
  // Positive = better than the rule. Informational only.
  function ruleComparison(trade, events) {
    const rule = trade && trade.rule;
    if (!rule) return { status: "no_rule", flags: [] };
    const entry = Number(trade.entryPrice);
    const cost = Number(trade.cost);
    const quantity = cost / entry;
    const sign = trade.direction === "LONG" ? 1 : -1;
    const flags = [];
    if (trade.direction !== rule.direction) {
      flags.push("against_rule");
      return { status: "against_rule", flags, deviation: trade.result ? trade.result.net : null };
    }
    const openedDay = dayOf(trade.openedAt);
    const lateDays = rule.since && openedDay ? daysBetween(rule.since, openedDay) : null;
    if (lateDays != null && lateDays > 0) flags.push("late");
    const sizeRatio = rule.suggestedCost ? cost / rule.suggestedCost : null;
    if (sizeRatio != null && (sizeRatio > 1.1 || sizeRatio < 0.9)) flags.push("size");
    const entryEffect = rule.entryPrice ? round2(sign * quantity * (rule.entryPrice - entry)) : null;
    let exitEffect = null;
    let ruleExitInfo = null;
    let pending = false;
    if (trade.result && trade.exitPrice != null) {
      const exitPrice = Number(trade.exitPrice);
      const modelFees = cost * MODEL_COST_PER_SIDE + quantity * exitPrice * MODEL_COST_PER_SIDE;
      const costEffect = round2(modelFees - trade.result.fees);
      if (trade.reason !== "rule_changed") flags.push(trade.reason === "liquidation" ? "liquidated" : "early_exit");
      // Without this coin's rule events loaded, the exit is unknown (not "pending").
      const eventsMissing = !Array.isArray(events);
      ruleExitInfo = eventsMissing ? null : ruleExit(rule, events);
      if (ruleExitInfo) exitEffect = round2(sign * quantity * (exitPrice - ruleExitInfo.price));
      else if (!eventsMissing) pending = true;
      return { status: "closed", flags, lateDays, sizeRatio, entryEffect, exitEffect, costEffect,
        funding: trade.result.funding, ruleExit: ruleExitInfo, pending, eventsMissing };
    }
    return { status: "open", flags, lateDays, sizeRatio, entryEffect };
  }

  function adherenceSummary(history, eventsBySymbol) {
    const rows = (Array.isArray(history) ? history : []).map(trade => ({
      trade, comparison: ruleComparison(trade, (eventsBySymbol || {})[trade.symbol])
    }));
    const tracked = rows.filter(row => row.comparison.status !== "no_rule");
    const sum = key => round2(tracked.reduce((total, row) => total + (Number(row.comparison[key]) || 0), 0));
    const followed = tracked.filter(row => !row.comparison.flags.some(flag =>
      ["against_rule", "late", "early_exit", "liquidated"].includes(flag))).length;
    return {
      rows,
      tracked: tracked.length,
      untracked: rows.length - tracked.length,
      followed,
      against: tracked.filter(row => row.comparison.flags.includes("against_rule")).length,
      late: tracked.filter(row => row.comparison.flags.includes("late")).length,
      earlyExits: tracked.filter(row => row.comparison.flags.includes("early_exit")).length,
      pending: tracked.filter(row => row.comparison.pending).length,
      eventsMissing: tracked.filter(row => row.comparison.eventsMissing).length,
      entryEffect: sum("entryEffect"),
      exitEffect: sum("exitEffect"),
      costEffect: sum("costEffect"),
      againstResult: round2(tracked.filter(row => row.comparison.status === "against_rule")
        .reduce((total, row) => total + (Number(row.comparison.deviation) || 0), 0))
    };
  }

  function explainAdherence() {
    return [
      { title: "¿Para qué sirve comparar con la regla?",
        text: "Si tu resultado es distinto del de la regla, puede ser por dos cosas: la ejecución (comisiones, entrar a " +
          "otro precio, entrar días tarde) o la disciplina (cerrar antes, ir en contra, cambiar el tamaño). Separarlas " +
          "te dice si lo que falla es la estrategia o cómo la sigues." },
      { title: "Entrada: tu precio frente al de la regla",
        text: "La regla entra a la apertura del día después de la señal. Si tú entras más tarde o a otro precio, ganas " +
          "o pierdes la diferencia. En verde: entraste a mejor precio que la regla; en rojo, a peor." },
      { title: "Salida: cerrar antes de la señal",
        text: "La regla solo sale cuando cambia de dirección. Si cerraste antes (Take Profit o a mano), se compara tu " +
          "precio de cierre con el precio al que salió la regla. Si la regla todavía no ha salido, queda «pendiente»." },
      { title: "El efecto disposición: por qué cerramos pronto lo que gana",
        text: "A casi todo el mundo le pasa: cuando una operación gana, da miedo perder esa ganancia y se cierra pronto; " +
          "cuando pierde, se aguanta esperando que vuelva. En una estrategia de tendencia, que gana con pocas " +
          "operaciones grandes, cerrar pronto las ganadoras es justo lo que más daño hace." },
      { title: "Comisiones frente al modelo",
        text: "El backtest supone un 0,10% de comisión más un 0,05% de deslizamiento por lado. Si tus comisiones reales " +
          "son menores, sale en verde. El funding se muestra aparte porque el modelo usa el funding real de Binance." }
    ];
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
      "reason", "gross_usdt", "fees_usdt", "funding_usdt", "net_usdt", "net_percent_of_cost",
      "rule_direction", "rule_since", "rule_entry_price", "rule_suggested_cost"];
    const escape = value => {
      const text = String(value == null ? "" : value);
      return /[",\n]/.test(text) ? '"' + text.replace(/"/g, '""') + '"' : text;
    };
    const rows = (history || []).map(t => [t.symbol, t.direction, t.openedAt, t.entryPrice, t.cost, t.closedAt,
      t.exitPrice, t.reason, t.result.gross, t.result.fees, t.result.funding, t.result.net,
      t.result.percentOfCost, t.rule && t.rule.direction, t.rule && t.rule.since, t.rule && t.rule.entryPrice,
      t.rule && t.rule.suggestedCost].map(escape).join(","));
    return [header.join(",")].concat(rows).join("\n") + "\n";
  }

  return { DEFAULT_FEE_RATE, STORAGE_KEY, LATE_ENTRY_DISTANCE, WAIT_ENTRY_DISTANCE, WAIT_RSI_LOW, WAIT_RSI_HIGH, validateOpen, computeResult, summarize, nextAction, directAction, explainToday, volLevel, volatilityChartData, ruleExposure, explainVolatility,
    ruleSnapshot, ruleExit, ruleComparison, adherenceSummary, explainAdherence, MODEL_COST_PER_SIDE,
    emptyState, parseState, toCsv };
});
