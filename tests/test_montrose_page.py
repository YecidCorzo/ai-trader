"""Static checks for the "Trading Faro" page and the dashboard's left icon bar."""
from pathlib import Path
import re
import unittest

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"


class MontrosePageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dashboard = (FRONTEND / "index.html").read_text(encoding="utf-8")
        cls.page = (FRONTEND / "montrose.html").read_text(encoding="utf-8")
        cls.news = (FRONTEND / "noticias.html").read_text(encoding="utf-8")
        cls.news_js = (FRONTEND / "noticias.js").read_text(encoding="utf-8")
        cls.common_js = (FRONTEND / "faro_common.js").read_text(encoding="utf-8")

    def test_dashboard_links_to_the_new_page_from_the_left_bar(self):
        nav = re.search(r'<nav class="side-nav".*?</nav>', self.dashboard, re.DOTALL)
        self.assertIsNotNone(nav)
        self.assertIn('href="/dashboard/montrose.html"', nav.group(0))
        self.assertIn("Trading Faro", nav.group(0))
        # Line icons: a coin for crypto, a stock chart for shares and a newspaper for the
        # Noticias page (crises, cycles, plan of 3 entries, headlines and documentation).
        self.assertEqual(nav.group(0).count('class="nav-icon"'), 5)
        self.assertIn('href="/dashboard/mi-plan.html"', nav.group(0))
        self.assertIn('href="/dashboard/largo-plazo.html"', nav.group(0))
        self.assertIn("Cripto", nav.group(0))
        self.assertIn("Acciones", nav.group(0))

    def test_both_pages_share_the_same_icons(self):
        icons = [re.findall(r'<svg class="nav-icon".*?</svg>', html, re.DOTALL)
                 for html in (self.dashboard, self.page, self.news,
                              (FRONTEND / "largo-plazo.html").read_text(encoding="utf-8"),
                              (FRONTEND / "mi-plan.html").read_text(encoding="utf-8"))]
        self.assertEqual(icons[0], icons[1])
        self.assertEqual(icons[0], icons[2])
        self.assertEqual(icons[0], icons[3])
        self.assertEqual(icons[0], icons[4])

    def test_page_links_back_and_loads_its_logic(self):
        self.assertIn('href="/dashboard/"', self.page)
        self.assertRegex(self.page, r'src="/dashboard/approval_journal.js(\?v=\w+)?"')
        self.assertIn("/api/stocks/plan", self.page)
        self.assertIn("/api/trend-signals", self.page)
        self.assertIn("Yo compraría igual", self.page)
        self.assertIn("renderStructure", self.page)
        self.assertRegex(self.page, r'src="/dashboard/faro_common.js(\?v=\w+)?"')
        self.assertRegex(self.page, r'href="/dashboard/faro\.css(\?v=\w+)?"')
        self.assertRegex(self.page, r'src="/dashboard/trade_alert.js(\?v=\w+)?"')
        self.assertIn("/api/plan?symbol=", self.page)
        self.assertIn('value="SOLUSDT"', self.page)
        for tf in ("5m", "15m", "1h", "4h", "1d", "1w"):
            self.assertIn(f'data-tf="{tf}"', self.page)

    def test_main_dashboard_has_the_montrose_panel_with_deep_links(self):
        self.assertIn('id="montrose-panel"', self.dashboard)
        self.assertIn('src="/dashboard/montrose_panel.js"', self.dashboard)
        panel = (FRONTEND / "montrose_panel.js").read_text(encoding="utf-8")
        self.assertIn("/dashboard/montrose.html?symbol=", panel)
        self.assertNotIn("innerHTML", panel)
        self.assertIn("openFromLink", self.page)

    def test_noticias_page_has_its_own_icon_on_every_sidebar(self):
        for page in (self.dashboard, self.page, self.news):
            nav = re.search(r'<nav class="side-nav".*?</nav>', page, re.DOTALL).group(0)
            self.assertIn('href="/dashboard/noticias.html"', nav)
            self.assertNotIn("docs.html", nav)
        self.assertIn('href="/dashboard/noticias.html" aria-current="page"', self.news)

    def test_crises_cycle_ladder_news_and_docs_live_in_noticias(self):
        for name in ("buildPriceChart", "buildCrisisBars", "renderPhase", "renderLadder", "historyTable"):
            self.assertIn("function " + name + "(", self.news_js)
            self.assertNotIn("function " + name + "(", self.page)
        self.assertIn("/api/history/compare?symbol=", self.news_js)
        self.assertIn("Noticias de ahora", self.news_js)
        self.assertIn("Guardar este plan en papel", self.news_js)
        self.assertIn('id="documentacion"', self.news)
        self.assertIn("1. Reglas que usa la IA", self.news)
        self.assertIn("3. Diagrama de flujo del proyecto", self.news)
        for src in ("approval_journal.js", "trade_alert.js", "faro_common.js", "noticias.js"):
            self.assertRegex(self.news, rf'src="/dashboard/{re.escape(src)}(\?v=\w+)?"')
        # The ticket links to Noticias for its market; the old documentation address redirects there.
        self.assertIn('"/dashboard/noticias.html?symbol="', self.page)
        docs = (FRONTEND / "docs.html").read_text(encoding="utf-8")
        self.assertIn("url=/dashboard/noticias.html#documentacion", docs)
        self.assertNotIn("<script", docs)

    def test_new_scripts_never_inject_html(self):
        for code in (self.news_js, self.common_js):
            self.assertNotIn("innerHTML", code)
            self.assertNotIn("insertAdjacentHTML", code)
        self.assertIn('n.link.startsWith("https://")', self.news_js)

    def test_validated_btc_eth_daily_ticket_uses_a_real_stop(self):
        # The trend-change level is a note, the SL comes from /api/plan (2 ATR) with the validated direction.
        self.assertNotIn("cryptoTicket", self.page)
        self.assertIn('"&direction="', self.page)
        self.assertIn("exit_level", self.page)

    def test_page_is_called_trading_faro_everywhere(self):
        panel = (FRONTEND / "montrose_panel.js").read_text(encoding="utf-8")
        for text in (self.page, self.dashboard, self.news, self.news_js, panel):
            self.assertNotIn("Montrose", re.sub(r"montrose[\w.-]*", "", text))
        self.assertIn("<title>AI TRADER · Trading Faro</title>", self.page)
        self.assertIn("Vista Trading Faro", self.dashboard)

    def test_open_position_section(self):
        self.assertIn("Mi posición abierta", self.page)
        self.assertIn('id="position-form"', self.page)
        self.assertIn("/api/position/review?", self.page)
        self.assertIn('id="pos-from-journal"', self.page)
        self.assertIn("Nunca te dirá que alejes el SL", self.page)
        self.assertIn('["BTC", "ETH", "SOL"].includes(coin) ? coin + "USDT"', self.page)

    def test_page_never_sends_orders_or_injects_html(self):
        self.assertIn("NO SE ENVÍAN ÓRDENES", self.page)
        self.assertNotIn("innerHTML", self.page)
        self.assertNotRegex(self.page, r"method\s*:\s*['\"](POST|PUT|DELETE)")
        self.assertNotIn("/api/paper", self.page)


if __name__ == "__main__":
    unittest.main()
