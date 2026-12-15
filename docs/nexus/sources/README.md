# NEXUS — Fichas de fuentes (Fase 2, etapa 1)

**Cobertura medida con datos reales** por el workflow `NEXUS fase 2 · evidencia con datos reales` (`scripts/nexus/phase2_evidence.py`), ejecución [48986822322](https://github.com/YecidCorzo/ai-trader/actions/runs/48986822322) del 2026-12-12 sobre el commit `ecf7298`, y confirmada por una ejecución anterior ([48985989372](https://github.com/YecidCorzo/ai-trader/actions/runs/48985989372), commit `5bb27b7`). Los valores que no se han medido llevan la marca **«no medido»**.

---

## 1. Binance spot — `binance_spot_klines`

| Aspecto | Valor |
|---|---|
| Endpoint | `https://data-api.binance.vision/api/v3/klines`, a través de `services.market_services.MarketService` (solo lectura, `closed_only=True`) |
| Intervalos servidos (medido) | 1m, 3m, 5m, 15m, 30m, 1h, 2h, 4h, 6h, 8h, 12h, 1d: los 12 responden |
| Zona horaria | UTC; `open_time`/`close_time` en milisegundos epoch; las velas diarias abren a las 00:00 UTC |
| Volumen | `volume` = activo base; `quote_volume` = USDT; `taker_buy_*` = parte con comprador agresor (aproximación de delta por barra, **no** CVD tick a tick); `trades` = nº de operaciones |
| Precisión | Precios y volúmenes guardados con el texto decimal exacto de la API |

**Cobertura diaria medida (1d, hasta la última vela cerrada del 2026-12-11):**

| Símbolo | Primera vela | Última vela | Filas | Huecos | Duplicadas | Inicio real alcanzado |
|---|---|---|---|---|---|---|
| BTCUSDT | 2017-08-17 | 2026-12-11 | 3404 | 0 | 0 | sí |
| ETHUSDT | 2017-08-17 | 2026-12-11 | 3404 | 0 | 0 | sí |
| SOLUSDT | 2020-08-11 | 2026-12-11 | 2314 | 0 | 0 | sí |

Cobertura intradía histórica: **no medida** (solo se comprobó que cada intervalo responde).

**Limitaciones:**
- Máximo 5000 velas por lectura desde hoy hacia atrás: unos 13 años en 1d, pero solo unos 208 días en 1h.
- La API no tiene SLA y tiene límites de peticiones.
- Los posibles huecos por mantenimiento se informan y no se rellenan.

**Revisiones:** una vela cerrada no debería cambiar, pero no hay garantía formal. Si una relectura produce contenido distinto, se crea una versión nueva del dataset y se conserva la anterior.

---

## 2. Binance USDT-M perpetuo, velas — `binance_perp_klines`

| Aspecto | Valor |
|---|---|
| Fuente | `https://data.binance.vision/data/futures/um/monthly/klines`; cada ZIP se verifica con su `.CHECKSUM` SHA-256 (`services.binance_vision_data`). NEXUS lee las 11 columnas |
| Intervalos en NEXUS | 1d y 6h |
| Zona horaria | UTC; milisegundos epoch (los archivos con microsegundos se convierten) |
| Volumen | `volume` = activo base del contrato; `quote_volume` = USDT; `taker_buy_*`; no es comparable directamente con el volumen spot |

**Archivos mensuales publicados (medido, búsqueda sobre los `.CHECKSUM`):**

| Símbolo | 1d | 6h |
|---|---|---|
| BTCUSDT | 2020-01 → 2026-11 | 2020-01 → 2026-11 |
| ETHUSDT | 2020-01 → 2026-11 | 2020-01 → 2026-11 |
| SOLUSDT | 2020-09 → 2026-11 | 2020-09 → 2026-11 |

**Historial diario completo cargado y verificado:**

| Símbolo | Primera vela | Última vela | Filas | Huecos |
|---|---|---|---|---|
| BTCUSDT | 2020-01-01 | 2026-11-30 | 2526 | 0 |
| ETHUSDT | 2020-01-01 | 2026-11-30 | 2526 | 0 |
| SOLUSDT | 2020-09-14 | 2026-11-30 | 2264 | **2** |

**Huecos reales en SOLUSDT (archivos de Binance):**
- Faltan 3 velas después del 2022-02-25 (del 26 al 28 de febrero de 2022).
- Faltan 2 velas después del 2022-03-31 (1 y 2 de abril de 2022).

NEXUS no los rellena: un dataset que incluya esas fechas no supera la calidad y va al almacén de diagnóstico.

**Limitaciones:**
- Los archivos mensuales de data.binance.vision empiezan en 2020-01 (BTC y ETH), aunque los contratos pudieron cotizar antes. Esto último no está medido.
- Solo se leen meses ya publicados.
- Solo BTC, ETH y SOL.

**Revisiones:** si Binance vuelve a publicar un archivo, cambian el checksum de origen (guardado en la procedencia) y el hash de contenido, y se crea una versión nueva del dataset.

---

## 3. Binance USDT-M perpetuo, funding — `binance_perp_funding`

| Aspecto | Valor |
|---|---|
| Fuente | `https://data.binance.vision/data/futures/um/monthly/fundingRate`, verificado con `.CHECKSUM` |
| Archivos publicados (medido) | BTCUSDT y ETHUSDT 2020-01 → 2026-11; SOLUSDT 2020-09 → 2026-11 |
| Zona horaria | UTC; **hora real** de cada evento (incluye milisegundos de desfase, p. ej. `16:00:00.004`), sin redondear |
| Contenido | `rate` = tasa por intervalo de funding (texto decimal) |

**Historial medido:**

| Símbolo | Eventos | Días sin funding | Intervalos observados (horas: nº) |
|---|---|---|---|
| BTCUSDT | 7578 | 0 | 8 h: 7577 |
| ETHUSDT | 7578 | 0 | 8 h: 7577 |
| SOLUSDT | 6883 | 0 | 8 h: 6781 · 4 h: 3 · 2 h: 98 |

**Intervalos distintos de 8 h en SOLUSDT:**
- Cada 4 h desde el 2022-11-09 16:00 hasta el 2022-11-10 04:00 UTC.
- Cada 2 h desde el 2022-11-10 04:00 hasta el 2022-11-18 08:00 UTC.

Las fechas coinciden con la quiebra de FTX (noviembre de 2022), pero la causa no se ha verificado. NEXUS registra el intervalo observado y nunca supone 8 h.

---

## 4. Datasets de referencia (reproducibilidad demostrada)

Formato de contenido `nexus-snapshot-content-v1`: la identidad del dataset va en una cabecera dentro del contenido con hash. Cada ejecución construye los datasets dos veces, desde dos lecturas independientes en dos espacios vacíos. Ejecución [48993431266](https://github.com/YecidCorzo/ai-trader/actions/runs/48993431266) sobre el commit `03b6fd4` (intentos 1 y 2):

| Dataset | Filas | content_sha256 | file_sha256 |
|---|---|---|---|
| Spot BTCUSDT 1d 2024 | 366 | `c5bc2871fffd623fc80e96c55e354093e415c4a96f9769efb3dd6d7af311e7ab` | `2ced3ed550874c0f96ddd825900fde49d051ef882468c2f8118fb67bcf47c3ea` |
| Perpetuo BTCUSDT 1d 2024 | 366 | `d1fa1da4b31ac8d11090770ca07537231205fb755d7282ce382ca0ea3ca122f9` | `27c23cae455f4a73714bfa78b95e72ac11f412dd3d92bb41c98724330ac73cc4` |
| Funding BTCUSDT 2024 | 1098 | `a41bc00e37f32b2e5e18b3c7ddcac5e81ceac5d41710a2d6eff16f07fa023ce8` | `87be75f88bbba5c9fcbadf316ba4b2ac9857dae0c2f4f46709e6af271640fb64` |

Con el formato anterior, sin cabecera, las mismas series dieron hashes estables en las ejecuciones de los commits `5bb27b7`, `ecf7298`, `f22b789` y `d73f312`. El cambio de hash se debe únicamente al cambio de formato.

Para comprobarlo, cualquiera puede volver a ejecutar el workflow o hacer en local:

```sh
PYTHONPATH=backend python scripts/nexus/nexus_cli.py init-db
PYTHONPATH=backend python scripts/nexus/nexus_cli.py snapshot --source binance_spot_klines --symbol BTCUSDT --interval 1d --start 2024-01-01 --end 2024-12-31
PYTHONPATH=backend python scripts/nexus/nexus_cli.py datasets          # content_sha256 debe coincidir con la tabla
PYTHONPATH=backend python scripts/nexus/nexus_cli.py dataset-verify
```
