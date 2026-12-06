"""Static checks for the "Modo Montrose" page and the dashboard's left icon bar."""
from pathlib import Path
import re
import unittest

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"


class MontrosePageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dashboard = (FRONTEND / "index.html").read_text(encoding="utf-8")
        cls.page = (FRONTEND / "montrose.html").read_text(encoding="utf-8")

    def test_dashboard_links_to_the_new_page_from_the_left_bar(self):
        nav = re.search(r'<nav class="side-nav".*?</nav>', self.dashboard, re.DOTALL)
        self.assertIsNotNone(nav)
        self.assertIn('href="/dashboard/montrose.html"', nav.group(0))
        self.assertIn("Modo Montrose", nav.group(0))

    def test_page_links_back_and_loads_its_logic(self):
        self.assertIn('href="/dashboard/"', self.page)
        self.assertIn('src="/dashboard/approval_journal.js"', self.page)
        self.assertIn("/api/stocks/plan", self.page)
        self.assertIn("/api/trend-signals", self.page)

    def test_page_never_sends_orders_or_injects_html(self):
        self.assertIn("NO SE ENVÍAN ÓRDENES", self.page)
        self.assertNotIn("innerHTML", self.page)
        self.assertNotRegex(self.page, r"method\s*:\s*['\"](POST|PUT|DELETE)")
        self.assertNotIn("/api/paper", self.page)


if __name__ == "__main__":
    unittest.main()
