"""Static regression tests for the read-only dashboard integration."""

from pathlib import Path
import re
import unittest


FRONTEND_PATH = Path(__file__).resolve().parents[1] / "frontend" / "index.html"


def _inline_scripts(markup):
    scripts = re.findall(
        r"<script\b[^>]*>(.*?)</script\s*>",
        markup,
        flags=re.IGNORECASE | re.DOTALL,
    )
    return "\n".join(script for script in scripts if script.strip())


def _load_signal_body(script):
    match = re.search(
        r"async\s+function\s+loadSignal\s*\(\s*\)\s*\{"
        r"(.*?)"
        r"\n\}\s*\n\s*loadSignal\(\);",
        script,
        flags=re.DOTALL,
    )
    if not match:
        raise AssertionError("Could not locate the single loadSignal implementation")
    return match.group(1)


class DashboardReadOnlyIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.markup = FRONTEND_PATH.read_text(encoding="utf-8")
        cls.script = _inline_scripts(cls.markup)

    def test_dashboard_has_one_real_signal_refresh_control(self):
        self.assertRegex(
            self.markup,
            r'<button[^>]*id="refresh-signal"[^>]*onclick="loadSignal\(\)"',
        )
        self.assertEqual(
            len(re.findall(r"async\s+function\s+loadSignal\s*\(", self.script)),
            1,
        )
        self.assertNotRegex(self.markup, r"onclick\s*=\s*['\"]signal\(")
        self.assertNotRegex(self.script, r"function\s+signal\s*\(")

    def test_signal_is_loaded_once_and_refreshed_on_a_single_interval(self):
        self.assertEqual(
            len(re.findall(r"^\s*loadSignal\(\);\s*$", self.script, re.MULTILINE)),
            1,
        )
        self.assertEqual(
            len(re.findall(r"setInterval\(\s*loadSignal\s*,", self.script)),
            1,
        )

    def test_dashboard_api_requests_use_the_current_origin(self):
        self.assertNotRegex(
            self.script,
            r"https?://(?:127\.0\.0\.1|localhost):\d+/api/",
        )
        self.assertNotRegex(self.script, r"file://")

    def test_signal_panel_uses_only_the_read_only_analysis_endpoint(self):
        body = _load_signal_body(self.script)
        self.assertIn('fetch(withSymbol("/api/signal/v2"))', body)
        self.assertNotRegex(body, r"method\s*:\s*['\"]POST['\"]")
        self.assertNotIn("/api/paper/", body)
        self.assertNotIn("/api/orders", body)
        self.assertIn("Análisis PAPER de solo lectura", body)

    def test_failed_signal_request_is_shown_as_unavailable_not_a_fake_signal(self):
        body = _load_signal_body(self.script)
        self.assertIn("!response.ok || data.error || !data.signal", body)
        self.assertIn("Análisis no disponible:", body)
        self.assertNotIn('data.signal || "NEUTRAL"', body)

    def test_signal_panel_renders_risk_levels_and_cost_context(self):
        body = _load_signal_body(self.script)
        for expected in (
            "data.signal",
            "data.score",
            "data.entry",
            "data.stop_loss",
            "data.take_profit_1",
            "data.take_profit_2",
            "data.invalidation?.price",
            "regime.cost_in_r",
            "data.reasons",
        ):
            with self.subTest(field=expected):
                self.assertIn(expected, body)


if __name__ == "__main__":
    unittest.main()


class DashboardMarketSelectorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.markup = FRONTEND_PATH.read_text(encoding="utf-8")
        cls.script = _inline_scripts(cls.markup)

    def test_selector_offers_only_supported_markets(self):
        options = re.findall(r'<option value="([A-Z]+USDT)">', self.markup)
        self.assertEqual(set(options) & {"SOLUSDT", "BTCUSDT", "ETHUSDT"}, {"SOLUSDT", "BTCUSDT", "ETHUSDT"})
        self.assertIn('id="market-symbol"', self.markup)

    def test_market_data_requests_carry_the_selected_symbol(self):
        for path in ("/api/price", "/api/candles", "/api/signal/v2", "/api/signal/multi-timeframe",
                     "/api/volatility"):
            self.assertIn(f'fetch(withSymbol("{path}"))', self.script)
        self.assertIn("symbol: currentSymbol", self.script)
        self.assertNotRegex(self.script, r'fetch\("/api/(price|candles|signal/v2)"\)')

    def test_stale_responses_for_a_previous_symbol_are_ignored(self):
        self.assertGreaterEqual(self.script.count("if (requested !== currentSymbol) return;"), 5)

    def test_volatility_panel_states_it_is_not_a_profit_signal(self):
        self.assertIn("No significa más ganancia", self.markup)
        self.assertIn("No dice qué mercado será más rentable", self.markup)


class DashboardTrendPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.markup = FRONTEND_PATH.read_text(encoding="utf-8")

    def test_panel_shows_entries_exits_and_warnings(self):
        self.assertIn('id="trend-chart"', self.markup)
        self.assertIn('id="trend-events"', self.markup)
        self.assertIn("/api/trend-signals?symbol=", self.markup)
        self.assertIn("nunca con dinero real", self.markup)
        self.assertIn("90 días de práctica en demo", self.markup)
        self.assertIn("10X → 1X", self.markup)
        self.assertIn("Cross-Multi → Isolated", self.markup)
        self.assertIn('id="bitunix-steps"', self.markup)
        self.assertIn("Cuánto podrías perder", self.markup)
        self.assertNotIn("/api/paper/", self.markup.split('id="trend-heading"')[1].split("</section>")[0])

    def test_optional_take_profit_is_labelled_as_user_choice(self):
        self.assertIn('id="trend-tp-box"', self.markup)
        self.assertIn('id="trend-tp-entry"', self.markup)
        self.assertIn('id="trend-tp-pct"', self.markup)
        self.assertIn("no forma parte de la regla y no está probada en el backtest", self.markup)
        self.assertIn('Deja ", { b: "Stop Loss" }, " vacío', self.markup)

    def test_market_context_is_labelled_informational(self):
        self.assertIn('id="trend-context"', self.markup)
        self.assertIn("solo información, no cambia la regla", self.markup)

    def test_demo_journal_is_local_and_never_trades(self):
        self.assertIn('<script src="/dashboard/demo_journal.js"></script>', self.markup)
        for element in ("journal-open", "journal-close", "journal-export", "journal-rows"):
            self.assertIn(f'id="{element}"', self.markup)
        self.assertIn("no envía ni cierra órdenes en Bitunix", self.markup)
        journal_js = (FRONTEND_PATH.parent / "demo_journal.js").read_text(encoding="utf-8")
        self.assertNotIn("fetch(", journal_js)

    def test_plan_adherence_box_is_wired(self):
        self.assertIn('id="adherence-box"', self.markup)
        self.assertIn("Journal.ruleSnapshot(", self.markup)
        self.assertIn("Journal.adherenceSummary(", self.markup)
        self.assertIn("renderAdherence(history);", self.markup)

    def test_panel_says_whether_there_is_a_new_entry_today(self):
        self.assertIn('id="trend-entry-flag"', self.markup)
        self.assertIn("ENTRADA NUEVA HOY", self.markup)
        self.assertIn("Sin entrada nueva hoy", self.markup)

    def test_direct_action_banner(self):
        self.assertIn('id="action-banner"', self.markup)
        self.assertIn("Journal.directAction(", self.markup)

    def test_chart_draws_rule_smas_and_rsi(self):
        self.assertIn("drawTrendIndicators(data.indicators)", self.markup)
        self.assertIn('id="sma-legend"', self.markup)

    def test_chart_shows_position_bands_and_trade_lines(self):
        for snippet in ("drawPositionBands(data);", "function updateTradeLines()", "Entrada regla", "Tu entrada", "Take Profit"):
            self.assertIn(snippet, self.markup)


class DashboardSimpleLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.markup = FRONTEND_PATH.read_text(encoding="utf-8")

    def test_decision_and_three_facts_come_first(self):
        hero = self.markup.split('id="trend-heading"')[1]
        order = [hero.index(marker) for marker in (
            'id="action-banner"', 'id="simple-facts"', 'id="bitunix-howto"', 'id="demo-journal"', 'id="more-details"')]
        self.assertEqual(order, sorted(order))
        for fact in ("fact-now", "fact-exit", "fact-mine"):
            self.assertIn(f'id="{fact}"', self.markup)

    def test_details_and_chart_are_collapsed(self):
        more = self.markup.split('id="more-details"')[1].split("</details>\n    </section>")[0]
        for inner in ('id="trend-chart"', 'id="trend-tp-box"', 'id="trend-context"', "Cuánto podrías perder"):
            self.assertIn(inner, more)
        self.assertNotIn('<details class="simple-more" id="more-details" open', self.markup)
        self.assertIn('id="market-tools"', self.markup)
        self.assertIn('more.addEventListener("toggle"', self.markup)

    def test_steps_follow_the_action(self):
        self.assertIn("function renderSteps(action, coin)", self.markup)
        self.assertIn("No uses la barra deslizante", self.markup)
        self.assertIn('cámbialo a ", { b: "Market" }', self.markup)

    def test_learn_box_is_collapsed_topic_by_topic(self):
        hero = self.markup.split('id="trend-heading"')[1]
        self.assertLess(hero.index('id="simple-facts"'), hero.index('id="learn-box"'))
        self.assertLess(hero.index('id="learn-box"'), hero.index('id="bitunix-howto"'))
        self.assertNotIn('id="learn-box" open', self.markup)
        self.assertIn("Journal.explainToday(", self.markup)
        self.assertIn('document.createElement("details")', self.markup)
        self.assertIn("No son una recomendación de inversión", self.markup)

    def test_volatility_charts_live_in_the_collapsed_market_section(self):
        section = self.markup.split('id="market-tools"')[1].split('id="advanced-tools"')[0]
        self.assertIn('id="volatility-chart"', section)
        self.assertIn('id="comparison-charts"', section)
        self.assertIn("moneda por moneda", section)
        self.assertIn('id="volatility-learn"', section)
        self.assertIn('id="volatility-chart-box"', section)
        self.assertIn('box.className = "learn-item coin-chart"', self.markup)
        self.assertIn('section.addEventListener("toggle"', self.markup)
        self.assertIn('node.tagName !== "DETAILS"', self.markup)
        self.assertIn("Journal.volatilityChartData(", self.markup)
        self.assertIn("menos dinero pone", self.markup)

    def test_switching_coin_never_shows_the_previous_coin(self):
        # Every block that shows BTC/ETH strategy numbers is hidden for SOL.
        for block in ('id="simple-facts"', 'id="learn-box"', 'id="bitunix-howto"', 'id="demo-journal"', 'id="more-details"'):
            tag = self.markup.split(block)[1].split(">")[0]
            self.assertIn("data-trend-only", tag, block)
        self.assertIn("sin señal. No abras nada en", self.markup)
        self.assertNotIn("se muestra BTC", self.markup)
        # The coin switch forgets the old signal before loading the new one.
        switch = self.markup.split("function changeSymbol(symbol) {")[1].split("\n}\n")[0]
        self.assertLess(switch.index("resetTrendView();"), switch.index("loadTrend]"))
        self.assertIn("trendCurrentSymbol === trendSymbol()", self.markup)
        self.assertNotIn("!trendCurrent)", self.markup)
        # A failed volatility load clears the previous coin's chart.
        self.assertIn("if (volLine) volLine.setData([]);", self.markup)

    def test_coin_switch_clears_size_risk_and_take_profit(self):
        reset = self.markup.split("function resetTrendView() {")[1].split("\n}\n")[0]
        for field in ("trend-cost", "trend-exit", "trend-risk", "trend-tp", "trend-meaning", "trend-entry-flag"):
            self.assertIn(f'"{field}"', reset)
        self.assertIn("liveCrossed:", self.markup)

    def test_hidden_attribute_wins_over_display_classes(self):
        # .simple-facts sets display:grid; without this rule SOL still showed empty boxes.
        self.assertIn("[hidden] { display: none !important; }", self.markup)
