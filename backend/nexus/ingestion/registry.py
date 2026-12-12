"""Catalogue of NEXUS data sources (stage 1: Binance spot and USDT-M perpetual).

Static facts only. Historical coverage is *measured* with real data by
``scripts/nexus/measure_coverage.py`` and recorded in
``docs/nexus/sources/``; nothing here claims a coverage that was not measured.
"""
from __future__ import annotations

SOURCES = {
    "binance_spot_klines": {
        "venue": "binance", "instrument_type": "spot",
        "endpoint": "https://data-api.binance.vision/api/v3/klines",
        "via": "services.market_services.MarketService (solo lectura)",
        "symbols": ["BTCUSDT", "ETHUSDT", "SOLUSDT"],
        "intervals_supported_by_nexus": ["1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "8h", "12h", "1d"],
        "timezone": "UTC; tiempos en milisegundos epoch; las velas diarias abren a las 00:00 UTC",
        "volume": "volume = activo base; quote_volume = USDT; taker_buy_* = parte con comprador agresor "
                  "(aproximación de delta por barra, no CVD tick a tick); trades = nº de operaciones",
        "limitations": "solo velas cerradas; máximo 5000 velas por lectura desde hoy; huecos por mantenimiento "
                       "se informan y no se rellenan; API sin SLA",
        "revisions": "una vela cerrada no debería cambiar, sin garantía formal: contenido distinto = versión nueva",
        "coverage": "medida: ver docs/nexus/sources/",
    },
    "binance_perp_klines": {
        "venue": "binance", "instrument_type": "perpetual",
        "endpoint": "https://data.binance.vision/data/futures/um/monthly/klines",
        "via": "services.binance_vision_data / binance_vision_intraday (checksum SHA-256, ZIP)",
        "symbols": ["BTCUSDT", "ETHUSDT", "SOLUSDT"],
        "intervals_supported_by_nexus": ["1d", "6h"],
        "timezone": "UTC; milisegundos epoch (los archivos con microsegundos se convierten)",
        "volume": "volume = activo base del contrato; quote_volume = USDT; taker_buy_* = comprador agresor; "
                  "no comparable directamente con el volumen spot",
        "limitations": "solo meses ya publicados (archivo mensual); cada archivo verificado con su .CHECKSUM",
        "revisions": "Binance puede republicar un archivo: checksum de origen y hash de contenido cambian, "
                     "se crea una versión nueva",
        "coverage": "medida: ver docs/nexus/sources/",
    },
    "binance_perp_funding": {
        "venue": "binance", "instrument_type": "perpetual",
        "endpoint": "https://data.binance.vision/data/futures/um/monthly/fundingRate",
        "via": "services.binance_vision_data.parse_funding_csv (checksum SHA-256, ZIP)",
        "symbols": ["BTCUSDT", "ETHUSDT", "SOLUSDT"],
        "intervals_supported_by_nexus": ["funding"],
        "timezone": "UTC; hora real de cada evento en milisegundos epoch",
        "volume": "no aplica; rate = tasa por intervalo de funding (texto decimal)",
        "limitations": "el intervalo entre eventos se registra tal como se observa, no se supone",
        "revisions": "igual que las velas de perpetuo",
        "coverage": "medida: ver docs/nexus/sources/",
    },
}
