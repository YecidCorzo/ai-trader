// EMA 5/13/21/55/200 chart for the dashboard (read-only, visual only).
// Nothing here changes the daily rule, opens trades or talks to the PAPER API.
(function (root, factory) {
  const api = factory();
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  if (root) root.AITraderEmaChart = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const LINES = [
    { period: 5, color: "#ef4444", label: "roja" },
    { period: 13, color: "#3b82f6", label: "azul" },
    { period: 21, color: "#facc15", label: "amarilla" },
    { period: 55, color: "#22c55e", label: "verde" },
    { period: 200, color: "#f8fafc", label: "blanca" }
  ];
  const INTERVALS = ["1h", "4h", "6h", "1d"];
  const DEFAULT_INTERVAL = "6h";
  const REFRESH_MS = 60000;

  // On narrow screens the arrows go without text so they do not pile up.
  function crossMarkers(crosses, compact) {
    return (crosses || []).map(cross => cross.direction === "UP"
      ? { time: cross.time, position: "belowBar", color: "#22c55e", shape: "arrowUp", text: compact ? "" : "5↑21" }
      : { time: cross.time, position: "aboveBar", color: "#ef4444", shape: "arrowDown", text: compact ? "" : "5↓21" });
  }

  // Start zoomed on the latest candles, like a trading app; older ones stay a scroll away.
  function visibleRange(candleCount, width) {
    const show = width < 700 ? 70 : 140;
    return { from: Math.max(0, candleCount - show), to: candleCount + 3 };
  }

  function volumeBars(candles) {
    return (candles || []).map(c => ({
      time: c.time,
      value: c.volume,
      color: c.close >= c.open ? "rgba(34,197,94,0.35)" : "rgba(239,68,68,0.35)"
    }));
  }

  function formatCountdown(ms) {
    if (!Number.isFinite(ms) || ms < 0) return "";
    const total = Math.floor(ms / 1000);
    const pad = n => String(n).padStart(2, "0");
    const days = Math.floor(total / 86400);
    const clock = pad(Math.floor((total % 86400) / 3600)) + ":" + pad(Math.floor((total % 3600) / 60)) + ":" + pad(total % 60);
    return days > 0 ? days + " d " + clock : clock;
  }

  function describeOrder(order) {
    switch (order) {
      case "ALCISTA_ORDENADO":
        return "Medias ordenadas al alza (roja > azul > amarilla > verde > blanca): tendencia alcista en esta temporalidad.";
      case "BAJISTA_ORDENADO":
        return "Medias ordenadas a la baja (roja < azul < amarilla < verde < blanca): tendencia bajista en esta temporalidad.";
      case "MIXTO":
        return "Medias mezcladas: no hay una tendencia clara en esta temporalidad.";
      default:
        return "Todavía no hay historia suficiente para todas las medias.";
    }
  }

  function describeLastCross(crosses) {
    const list = crosses || [];
    const last = list[list.length - 1];
    if (!last) return "Sin cruces de la roja (EMA 5) con la amarilla (EMA 21) en el periodo mostrado.";
    const when = new Date(last.time * 1000).toLocaleString("es-ES", {
      timeZone: "Europe/Stockholm", day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit"
    });
    return last.direction === "UP"
      ? "Último cruce: la roja cruzó por ENCIMA de la amarilla (" + when + ", vela cerrada)."
      : "Último cruce: la roja cruzó por DEBAJO de la amarilla (" + when + ", vela cerrada).";
  }

  function normalizeInterval(value) {
    return INTERVALS.includes(value) ? value : DEFAULT_INTERVAL;
  }

  // Wires the chart into the page. Loads only while the dropdown is open.
  function mount(options) {
    const doc = options.document || document;
    const details = doc.getElementById(options.detailsId);
    const container = doc.getElementById(options.containerId);
    const status = doc.getElementById(options.statusId);
    const summary = options.summaryId ? doc.getElementById(options.summaryId) : null;
    const buttons = Array.from(doc.querySelectorAll(options.buttonSelector || "[data-ema-interval]"));
    const charts = options.LightweightCharts || (typeof window !== "undefined" ? window.LightweightCharts : null);
    if (!details || !container || !charts) return null;

    let interval = DEFAULT_INTERVAL;
    try { interval = normalizeInterval(window.localStorage.getItem("aiTraderEmaInterval")); } catch (error) { /* ignore */ }
    let chart = null, candles = null, volume = null, markers = null;
    const lines = {};
    let timer = null, tick = null, closeAt = null, requestId = 0, candleCount = 0;

    function setStatus(text) { if (status) status.textContent = text; }

    function markButtons() {
      buttons.forEach(button => {
        const active = button.dataset.emaInterval === interval;
        button.classList.toggle("active", active);
        button.setAttribute("aria-pressed", active ? "true" : "false");
      });
    }

    function build() {
      chart = charts.createChart(container, {
        width: container.clientWidth || 600,
        height: container.clientHeight || 460,
        layout: { background: { color: "#111827" }, textColor: "#d1d5db" },
        grid: { vertLines: { color: "#1f2a3c" }, horzLines: { color: "#1f2a3c" } },
        rightPriceScale: { borderColor: "#273244" },
        timeScale: { timeVisible: true, secondsVisible: false, rightOffset: 4, borderColor: "#273244" },
        localization: {
          timeFormatter: ts => new Date(ts * 1000).toLocaleString("sv-SE", {
            timeZone: "Europe/Stockholm", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit"
          })
        }
      });
      candles = chart.addSeries(charts.CandlestickSeries, {
        upColor: "#22c55e", downColor: "#ef4444", borderVisible: false,
        wickUpColor: "#22c55e", wickDownColor: "#ef4444"
      });
      volume = chart.addSeries(charts.HistogramSeries, {
        priceScaleId: "ema-volume", priceFormat: { type: "volume" },
        priceLineVisible: false, lastValueVisible: false
      });
      chart.priceScale("ema-volume").applyOptions({ visible: false, scaleMargins: { top: 0.82, bottom: 0 } });
      LINES.forEach(line => {
        lines[line.period] = chart.addSeries(charts.LineSeries, {
          color: line.color, lineWidth: 2, priceLineVisible: false,
          lastValueVisible: true, crosshairMarkerVisible: false, title: ""
        });
      });
      window.addEventListener("resize", () => chart && chart.applyOptions({ width: container.clientWidth }));
    }

    function startCountdown(msToClose) {
      if (tick) clearInterval(tick);
      tick = null;
      closeAt = Number.isFinite(msToClose) ? Date.now() + msToClose : null;
      const render = () => {
        if (!summary) return;
        const label = summary.dataset.base || "";
        summary.textContent = closeAt === null ? label
          : label + " · la vela actual cierra en " + formatCountdown(Math.max(0, closeAt - Date.now()));
      };
      render();
      if (closeAt !== null) tick = setInterval(render, 1000);
    }

    async function load() {
      if (!details.open) return;
      const symbol = options.getSymbol();
      const id = ++requestId;
      setStatus("Cargando velas de " + interval + "…");
      try {
        const response = await fetch("/api/chart/ema?symbol=" + encodeURIComponent(symbol) + "&interval=" + interval);
        const data = await response.json();
        if (id !== requestId || !details.open) return;
        if (!response.ok || !data.candles || !data.candles.length) {
          setStatus("No se pudo cargar el gráfico: " + (data.detail || "sin datos") + ".");
          return;
        }
        if (!chart) build();
        candles.setData(data.candles.map(c => ({ time: c.time, open: c.open, high: c.high, low: c.low, close: c.close })));
        volume.setData(volumeBars(data.candles));
        LINES.forEach(line => lines[line.period].setData(data.ema[String(line.period)] || []));
        const marks = crossMarkers(data.crosses, container.clientWidth < 700);
        candleCount = data.candles.length;
        if (typeof charts.createSeriesMarkers === "function") {
          if (!markers) markers = charts.createSeriesMarkers(candles, marks);
          else markers.setMarkers(marks);
        }
        chart.applyOptions({ width: container.clientWidth });
        if (summary) {
          const order = data.last_closed ? data.last_closed.order : null;
          summary.dataset.base = describeOrder(order) + " " + describeLastCross(data.crosses);
        }
        startCountdown(data.forming ? data.forming.ms_to_close : NaN);
        setStatus(data.symbol + " · velas de " + data.interval + " · " + data.candles.length + " velas · se actualiza cada minuto.");
      } catch (error) {
        if (id === requestId) setStatus("No se pudo cargar el gráfico. Revisa la conexión e inténtalo de nuevo.");
      }
    }

    function fit() {
      if (chart && candleCount) chart.timeScale().setVisibleLogicalRange(visibleRange(candleCount, container.clientWidth));
    }

    function refresh(refit) {
      if (!details.open) return Promise.resolve();
      return load().then(() => { if (refit) fit(); });
    }

    details.addEventListener("toggle", () => {
      if (details.open) {
        refresh(true);
        if (!timer) timer = setInterval(() => refresh(false), REFRESH_MS);
      } else {
        if (timer) clearInterval(timer);
        if (tick) clearInterval(tick);
        timer = null; tick = null;
      }
    });
    buttons.forEach(button => button.addEventListener("click", () => {
      const next = normalizeInterval(button.dataset.emaInterval);
      if (next === interval) return;
      interval = next;
      try { window.localStorage.setItem("aiTraderEmaInterval", interval); } catch (error) { /* ignore */ }
      markButtons();
      refresh(true);
    }));
    markButtons();

    return { refresh: () => refresh(true), interval: () => interval };
  }

  return {
    LINES, INTERVALS, DEFAULT_INTERVAL,
    crossMarkers, visibleRange, volumeBars, formatCountdown, describeOrder, describeLastCross, normalizeInterval, mount
  };
});
