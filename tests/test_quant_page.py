"""Static checks for the separate "Lab Cuantitativo" page."""
from pathlib import Path
import re
import unittest

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
PAGES = ("index.html", "montrose.html", "noticias.html", "cuantico.html")


class QuantPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.page = (FRONTEND / "cuantico.html").read_text(encoding="utf-8")
        cls.script = (FRONTEND / "cuantico.js").read_text(encoding="utf-8")

    def test_every_sidebar_links_to_the_lab(self):
        for name in PAGES:
            html = (FRONTEND / name).read_text(encoding="utf-8")
            nav = re.search(r'<nav class="side-nav".*?</nav>', html, re.DOTALL).group(0)
            self.assertIn('href="/dashboard/cuantico.html"', nav, name)
            self.assertIn("Lab Cuantitativo", nav, name)
        self.assertIn('href="/dashboard/cuantico.html" aria-current="page"', self.page)

    def test_page_is_paper_only_and_experimental(self):
        self.assertIn("PAPER · NO SE ENVÍAN ÓRDENES", self.page)
        self.assertIn("EXPERIMENTAL", self.page)
        self.assertIn('src="/dashboard/cuantico.js"', self.page)
        self.assertIn('href="/dashboard/faro.css"', self.page)
        for symbol in ("BTCUSDT", "ETHUSDT", "SOLUSDT"):
            self.assertIn(f'data-symbol="{symbol}"', self.page)

    def test_script_uses_the_regime_api_and_never_injects_html(self):
        self.assertIn("/api/quant/regime?symbol=", self.script)
        self.assertNotIn("innerHTML", self.script)
        self.assertNotIn("insertAdjacentHTML", self.script)
        self.assertIn("if (symbol !== currentSymbol) return;", self.script)

    def test_page_does_not_load_the_other_pages_logic(self):
        for other in ("noticias.js", "montrose_panel.js", "approval_journal.js", "trade_alert.js"):
            self.assertNotIn(other, self.page)
