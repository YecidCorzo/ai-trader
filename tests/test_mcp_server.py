"""The local MCP server: read-only tools only, answers from the same routes (PAPER only)."""
import asyncio
import json
import unittest
from unittest import mock

from mcp.server.mcpserver.exceptions import ToolError

from backend import mcp_server
from backend.api import stock_routes
from tests.test_timeframe_plan import candles, wave_closes


def call(name, **arguments):
    result = asyncio.run(mcp_server.server.call_tool(name, arguments))
    payload = result.structured_content
    if payload is None and result.content:
        try:
            payload = json.loads(result.content[0].text)
        except (ValueError, AttributeError):
            payload = result.content[0].text
    return result, payload


class McpServerTests(unittest.TestCase):
    def setUp(self):
        stock_routes._tf_cache.clear()

    def test_only_read_only_tools_and_no_order_tools(self):
        tools = asyncio.run(mcp_server.server.list_tools())
        names = {t.name for t in tools}
        self.assertEqual(names, {"plan_trading", "estrategia_validada", "estructura_mercado",
                                 "comparar_crisis", "buscar_accion", "revisar_posicion"})
        for tool in tools:
            self.assertTrue(tool.annotations.read_only_hint, tool.name)
            self.assertFalse(tool.annotations.destructive_hint, tool.name)
        for word in ("order", "orden", "buy", "sell", "comprar_ahora", "trade_execute"):
            self.assertFalse(any(word in n for n in names))
        self.assertIn("No existe ninguna herramienta para enviar órdenes", mcp_server.INSTRUCTIONS)

    def test_plan_for_sol_uses_the_plan_route_and_drops_long_series(self):
        with mock.patch.object(stock_routes, "binance_candles", return_value=candles(wave_closes(), minutes=60)):
            result, data = call("plan_trading", mercado="SOL", temporalidad="1h")
        self.assertFalse(result.is_error)
        self.assertEqual(data["ticker"], "SOLUSDT")
        self.assertEqual(data["decision"], "LONG")
        self.assertIn("stop", data["plan"])
        self.assertNotIn("structure", data)
        self.assertFalse(data["live_trading_authorized"])

    def test_btc_daily_ticket_survives_a_trend_data_outage(self):
        real_get = mcp_server._get

        def fake_get(path, **params):
            if path == "/api/trend-signals":
                raise mcp_server.AITraderError("Binance public market-data service is unavailable")
            return real_get(path, **params)
        with mock.patch.object(stock_routes, "binance_candles", return_value=candles(wave_closes(), minutes=1440)), \
                mock.patch.object(mcp_server, "_get", side_effect=fake_get):
            _, data = call("plan_trading", mercado="BTC")
        self.assertEqual(data["ticker"], "BTCUSDT")

    def test_structure_without_candles(self):
        with mock.patch.object(stock_routes, "binance_candles", return_value=candles(wave_closes(), minutes=240)):
            _, data = call("estructura_mercado", mercado="ETH", temporalidad="4h")
        self.assertEqual(data["ticker"], "ETHUSDT")
        self.assertNotIn("candles", data)
        self.assertIn("consolidation", data)

    def test_review_position(self):
        with mock.patch.object(stock_routes, "binance_candles", return_value=candles(wave_closes(), minutes=60)):
            _, data = call("revisar_posicion", mercado="SOLUSDT", direccion="LONG", entrada=200, sl=190)
        self.assertEqual(data["action"], "MANTENER")
        self.assertEqual(data["mode"], "paper")

    def test_errors_come_back_as_tool_errors(self):
        with self.assertRaises(ToolError) as caught:
            call("revisar_posicion", mercado="AAPL", direccion="LONG", entrada=-5)
        self.assertIn("entry", str(caught.exception))

    def test_short_names_map_to_usdt_pairs(self):
        self.assertEqual(mcp_server._symbol("btc"), "BTCUSDT")
        self.assertEqual(mcp_server._symbol("AAPL"), "AAPL")
        self.assertEqual(mcp_server._slim({"a": 1, "candles": [1], "b": [{"points": 2, "c": 3}]}), {"a": 1, "b": [{"c": 3}]})


if __name__ == "__main__":
    unittest.main()
