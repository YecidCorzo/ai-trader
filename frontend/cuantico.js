/* Lab Cuantitativo, fase 1 (PAPER, experimental). Builds every node with createElement and textContent. */
(function () {
  "use strict";

  var SVG_NS = "http://www.w3.org/2000/svg";
  var COLORS = { alcista: "#22c55e", lateral: "#f0c674", bajista: "#ef4444", incierto: "#96a4bc" };
  var NAMES = { alcista: "Tendencia alcista", lateral: "Lateral", bajista: "Tendencia bajista", incierto: "Incierto" };
  var currentSymbol = "BTCUSDT";

  function $(id) { return document.getElementById(id); }

  function el(tag, attrs, children) {
    var node = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (key) {
      if (key === "text") node.textContent = attrs[key];
      else node.setAttribute(key, attrs[key]);
    });
    (children || []).forEach(function (child) { node.appendChild(child); });
    return node;
  }

  function svg(tag, attrs) {
    var node = document.createElementNS(SVG_NS, tag);
    Object.keys(attrs || {}).forEach(function (key) {
      if (key === "text") node.textContent = attrs[key];
      else node.setAttribute(key, attrs[key]);
    });
    return node;
  }

  function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); }

  function pct(value, digits) {
    var d = digits === undefined ? 1 : digits;
    var sign = value > 0 ? "+" : "";
    return sign + Number(value).toLocaleString("es-ES", { minimumFractionDigits: d, maximumFractionDigits: d }) + " %";
  }

  function price(value) {
    var digits = value >= 1000 ? 0 : value >= 10 ? 2 : 4;
    return Number(value).toLocaleString("es-ES", { maximumFractionDigits: digits });
  }

  function longDate(iso) {
    var parts = iso.split("-");
    var months = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
      "septiembre", "octubre", "noviembre", "diciembre"];
    return Number(parts[2]) + " de " + months.at(Number(parts[1]) - 1) + " de " + parts[0];
  }

  function renderToday(data) {
    var today = data.today;
    $("today-meta").textContent = data.label + " · cierre del " + longDate(data.as_of) + ": " + price(today.close) + " USDT";
    var name = $("today-name");
    name.textContent = today.name;
    name.className = "regime-name regime-" + today.regime;
    $("today-action").textContent = "El régimen permitiría: " + today.action;
    $("today-reason").textContent = today.reason;
    var bars = $("today-bars");
    clear(bars);
    ["alcista", "lateral", "bajista"].forEach(function (key) {
      var value = today.probabilities[key] || 0;
      var fill = el("span", { class: "fill-" + key });
      fill.style.width = Math.max(0, Math.min(100, value)) + "%";
      bars.appendChild(el("div", { class: "bar-row" }, [
        el("span", { text: NAMES[key] }),
        el("div", { class: "bar", role: "img", "aria-label": NAMES[key] + ": " + value + " %" }, [fill]),
        el("span", { class: "n-right", text: Math.round(value) + " %" })
      ]));
    });
    $("today-card").hidden = false;
  }

  function renderChart(timeline) {
    var box = $("history-chart");
    clear(box);
    if (!timeline.length) return;
    var W = 1000, H = 320, left = 64, right = 16, top = 14, bottom = 30;
    var logs = timeline.map(function (p) { return Math.log(p.close); });
    var lo = Math.min.apply(null, logs), hi = Math.max.apply(null, logs);
    if (hi === lo) hi = lo + 1;
    var X = function (i) { return left + (i / Math.max(timeline.length - 1, 1)) * (W - left - right); };
    var Y = function (v) { return top + (1 - (v - lo) / (hi - lo)) * (H - top - bottom); };
    var root = svg("svg", { viewBox: "0 0 " + W + " " + H, role: "img",
      "aria-label": "Precio diario coloreado por la fase del mercado" });

    // regime bands: one rectangle per run of equal regime
    var start = 0;
    for (var i = 1; i <= timeline.length; i++) {
      if (i === timeline.length || timeline[i].regime !== timeline[start].regime) {
        var x0 = X(start), x1 = X(Math.min(i, timeline.length - 1));
        root.appendChild(svg("rect", { x: x0, y: top, width: Math.max(x1 - x0, 1), height: H - top - bottom,
          fill: COLORS[timeline[start].regime] || COLORS.incierto, "fill-opacity": "0.22" }));
        start = i;
      }
    }
    // horizontal grid and price labels (log scale)
    for (var g = 0; g <= 4; g++) {
      var v = lo + (hi - lo) * g / 4, y = Y(v);
      root.appendChild(svg("line", { x1: left, x2: W - right, y1: y, y2: y, stroke: "#263047" }));
      root.appendChild(svg("text", { x: left - 8, y: y + 4, "text-anchor": "end", "font-size": "12",
        fill: "#96a4bc", text: price(Math.exp(v)) }));
    }
    // year ticks
    var lastYear = null;
    timeline.forEach(function (p, idx) {
      var year = p.date.slice(0, 4);
      if (year !== lastYear) {
        if (lastYear !== null) {
          root.appendChild(svg("line", { x1: X(idx), x2: X(idx), y1: H - bottom, y2: H - bottom + 5, stroke: "#4a5b7a" }));
          root.appendChild(svg("text", { x: X(idx), y: H - 8, "text-anchor": "middle", "font-size": "12",
            fill: "#96a4bc", text: year }));
        }
        lastYear = year;
      }
    });
    var d = timeline.map(function (p, idx) { return (idx ? "L" : "M") + X(idx).toFixed(1) + " " + Y(logs[idx]).toFixed(1); }).join("");
    root.appendChild(svg("path", { d: d, fill: "none", stroke: "#e8edf8", "stroke-width": "1.4" }));
    box.appendChild(root);
  }

  function renderCrises(crises) {
    var body = $("crisis-table").tBodies[0];
    clear(body);
    if (!crises.length) {
      body.appendChild(el("tr", {}, [el("td", { colspan: "3", class: "muted", text: "Este mercado no tiene datos de esas crisis." })]));
      return;
    }
    crises.forEach(function (c) {
      body.appendChild(el("tr", {}, [
        el("td", { text: c.name }),
        el("td", { text: longDate(c.date) }),
        el("td", { class: "regime-" + c.regime, text: c.regime_name })
      ]));
    });
  }

  function renderHoldout(holdout) {
    var card = $("holdout-card");
    var body = $("holdout-table").tBodies[0];
    clear(body);
    if (!holdout) {
      $("holdout-intro").textContent = "Este mercado aún no tiene historia suficiente para guardar un año como examen.";
      $("holdout-verdict").textContent = "Sin prueba por ahora.";
      card.hidden = false;
      return;
    }
    $("holdout-intro").textContent = "El modelo se entrenó con los datos anteriores al " + longDate(holdout.start) +
      " y se probó del " + longDate(holdout.start) + " al " + longDate(holdout.end) + " (" + holdout.days +
      " días), con " + Number(holdout.cost_per_side_pct).toLocaleString("es-ES") + " % de comisión por lado.";
    holdout.strategies.forEach(function (s) {
      body.appendChild(el("tr", {}, [
        el("td", { text: s.name }),
        el("td", { class: "n-right", text: pct(s.total_return_pct) }),
        el("td", { class: "n-right", text: pct(s.max_drawdown_pct) }),
        el("td", { class: "n-right", text: Number(s.sharpe).toLocaleString("es-ES", { minimumFractionDigits: 2 }) }),
        el("td", { class: "n-right", text: String(s.changes) })
      ]));
    });
    $("holdout-verdict").textContent = holdout.verdict;
    card.hidden = false;
  }

  function renderStats(data) {
    var body = $("stats-table").tBodies[0];
    clear(body);
    data.regimes.forEach(function (r) {
      var stay = data.transitions[r.key] ? data.transitions[r.key][r.key] : null;
      body.appendChild(el("tr", {}, [
        el("td", { class: "regime-" + r.key, text: r.name }),
        el("td", { class: "n-right", text: r.share_days_pct.toLocaleString("es-ES") + " %" }),
        el("td", { class: "n-right", text: r.avg_duration_days.toLocaleString("es-ES") + " días" }),
        el("td", { class: "n-right", text: r.annual_vol_pct.toLocaleString("es-ES") + " %" }),
        el("td", { class: "n-right", text: stay === null ? "—" : stay.toLocaleString("es-ES") + " %" })
      ]));
    });
    $("stats-card").hidden = false;
  }

  function load(symbol) {
    currentSymbol = symbol;
    var status = $("lab-status");
    status.textContent = "Calculando las fases con toda la historia diaria…";
    fetch("/api/quant/regime?symbol=" + encodeURIComponent(symbol))
      .then(function (response) {
        return response.json().then(function (body) {
          if (!response.ok) throw new Error(body && body.detail ? body.detail : "Error " + response.status);
          return body;
        });
      })
      .then(function (data) {
        if (symbol !== currentSymbol) return;
        status.textContent = "";
        renderToday(data);
        renderChart(data.timeline);
        renderCrises(data.crises);
        $("history-card").hidden = false;
        renderHoldout(data.holdout);
        renderStats(data);
      })
      .catch(function (error) {
        if (symbol !== currentSymbol) return;
        status.textContent = "No se pudo calcular: " + error.message;
      });
  }

  document.querySelectorAll("button.tab[data-symbol]").forEach(function (button) {
    button.addEventListener("click", function () {
      document.querySelectorAll("button.tab[data-symbol]").forEach(function (b) {
        b.setAttribute("aria-selected", b === button ? "true" : "false");
      });
      load(button.getAttribute("data-symbol"));
    });
  });

  var requested = (new URLSearchParams(window.location.search).get("symbol") || "").toUpperCase();
  var allowed = ["BTCUSDT", "ETHUSDT", "SOLUSDT"];
  var first = allowed.indexOf(requested) >= 0
    ? document.querySelector('button.tab[data-symbol="' + requested + '"]') : null;
  if (first) first.click(); else load(currentSymbol);
})();
