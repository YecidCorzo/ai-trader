# NEXUS — Auditoría técnica (Fase 0)

**Proyecto:** AI Trader · **Módulo propuesto:** NEXUS («Laboratorio de Trading»)
**Fecha:** 2026-12-12 · **Commit auditado de `main`:** `53498d0` (#207) · **PR auditado:** #206 (`feat/lab-cuantitativo-regimen`, head `af9943d`, abierto)
**Alcance:** solo lectura. En esta fase no se ha modificado ningún archivo de código, configuración, base de datos ni dependencia. Este documento es el único archivo nuevo.

> Método: se clonó el repositorio, se leyó el código (no solo la documentación), se ejecutó la suite completa en `main` y en el PR #206, y se comprobó si el PR se fusiona sin conflictos. Las afirmaciones marcadas **[verificar en Fase 2]** dependen de servicios externos que no se pudieron consultar desde el entorno de auditoría (sin acceso de red a Binance/Coinbase/Bitunix/Yahoo).

---

## Resumen ejecutivo

1. **AI Trader es un monolito FastAPI pequeño y ordenado** (≈18 000 líneas, 240 archivos), Python puro **sin numpy/pandas/scipy**, SQLite, frontend HTML+JS sin framework y 690 tests que pasan.
2. **No existe ninguna capacidad de ejecución real.** No hay claves de exchange, ni endpoints de órdenes, ni adaptador DEMO/TESTNET. Todo lo que «opera» es un ledger PAPER interno protegido por OIDC.
3. **Hay mucho reutilizable de forma segura y de solo lectura:** cliente Binance spot paginado, históricos de perpetuos verificados por checksum (data.binance.vision) con funding, Coinbase y Bitunix (precio/velas), Yahoo/Stooq para acciones, indicadores, volatilidad descriptiva, Deflated Sharpe Ratio, walk-forward cronológico, Monte Carlo por bootstrap y un registro de hipótesis «append-only».
4. **Lo que falta es casi todo lo científico avanzado:** microestructura real (order book, trades, OI histórico, liquidaciones), noticias con hora precisa y expectativas, GARCH/HAR/change-point, purged CV con embargo, detección de leakage, métricas de calibración, registro de experimentos en base de datos y orquestación.
5. **La integración mínima no es «cero cambios»:** añadir la entrada lateral obliga a tocar 3 HTML existentes, `backend/main.py` (montar el router) y **un test existente** (`tests/test_montrose_page.py`, que exige exactamente 3 iconos). Son 5 archivos, cambios aditivos de 1–3 líneas, y **requieren tu aprobación** (detalle en §E y §H).
6. **PR #206 (Lab Cuantitativo, HMM de régimen)** es técnicamente correcto en lo esencial y se fusiona sin conflictos, pero crearía una segunda página de laboratorio que compite con NEXUS. **Recomiendo no fusionarlo tal cual** y portar su detector HMM a NEXUS como primer experimento registrado (§C.3).
7. **Dependencias científicas:** los motores 2, 4 y 5 necesitan numpy/scipy (y probablemente `arch`, `statsmodels`). Propongo aislarlas en un `requirements-nexus.txt` opcional para no tocar el runtime actual. PySR necesita Julia: aplazar.

---

## A. Estado actual del proyecto

| Aspecto | Estado real comprobado |
|---|---|
| Release | README declara **BLOCKED**: no listo para operar ni rentable demostrado |
| Último commit `main` | `53498d0` — examen EMA cross 6h v1 (hipótesis 5, PAPER) |
| Tests Python | **690 passed** en `main` (34,8 s, Python 3.13 local; CI usa 3.11) |
| Tests frontend (node) | 5/5 archivos OK |
| PR #206 | Abierto, 2 commits, **679 passed** en su rama (base anterior a #204/#207), **fusión sin conflictos** con `main` |
| Estrategias evaluadas | 5 hipótesis en `docs/research/hypotheses-registry.md`: AdvancedStrategy NO_GO ×2, Trend L/S v1 BTC/ETH **GO (margen fino)**, transferencia a SOL NO_GO, EMA cross 6h pendiente |
| Trading real | Prohibido por diseño; no existe código para ello |

## B. Arquitectura real y estructura de archivos

### B.1 Arquitectura

```
Navegador ──► FastAPI (backend/main.py, app única)
               ├─ /dashboard/*  → StaticFiles(frontend/)   (HTML+JS sin framework)
               ├─ /api/*        → rutas de mercado/señales/backtests (main.py, solo GET)
               ├─ /api/coinbase/*  (api/coinbase_routes.py, GET)
               ├─ /api/stocks/*, /api/history/*, /api/plan, /api/position/review (api/stock_routes.py, GET)
               └─ /api/paper/*  (api/paper_routes.py, GET+POST, protegido OIDC, fail-closed)
                       └─ services/paper_* → repositories → SQLite data/ai_trader.sqlite3
Procesos aparte: paper_stop_worker.py (polling de stops), paper_reconciliation_task.py (cron)
MCP local:       backend/mcp_server.py (solo lectura, usa TestClient sobre la app)
CI:              9 workflows GitHub Actions (tests + exámenes pre-registrados)
```

- **Estilo de imports dual:** `try: from backend.x import … except ImportError: from x import …`, porque la app se arranca con `PYTHONPATH=backend`. NEXUS debe seguir el mismo patrón.
- **Sin dependencias numéricas:** todo (HMM incluido en PR #206) está escrito en Python puro a propósito.
- **Estado en memoria:** caches por proceso (dict) en varias rutas; no hay Redis ni cola de tareas.

### B.2 Directorios

```
backend/
  main.py (792 l.)          app FastAPI, ~25 rutas GET, monta /dashboard
  mcp_server.py             MCP local de solo lectura
  api/                      coinbase_routes, paper_routes, stock_routes
  indicators/               ema, rsi, macd, atr, vwap
  strategies/               ema_rsi_strategy, advanced_strategy
  services/ (45 módulos)    mercado, backtests, investigación, PAPER
  repositories/             paper_trading_repository
  infrastructure/           database.py + 9 migraciones SQL
  security/                 OIDC (verifier, principal, dependencies)
  skills/backtest_expert/   evaluador de backtests
  models/                   vacío
frontend/                   index.html (2423 l.), montrose.html, noticias.html, docs.html, *.js, faro.css
docs/ + docs/research/      metodología, pre-registros, resultados (incluidos negativos)
scripts/                    ejecutores de exámenes y acceptance
tests/ (≈70 archivos)       pytest + tests/frontend (node --test)
deploy/cron/                reconciliación PAPER
data/                       (ignorado por git) bases SQLite locales
```

### B.3 Navegación lateral (cómo funciona hoy)

- **No hay plantilla compartida.** El bloque `<nav class="side-nav">` está **copiado a mano** en `index.html`, `montrose.html` y `noticias.html` (3 enlaces con iconos SVG en línea). `docs.html` no tiene barra.
- Los estilos están duplicados: en `<style>` de `index.html` y en `faro.css`.
- `tests/test_montrose_page.py` **exige** que la barra de `index.html` tenga exactamente 3 `nav-icon` y que los iconos sean idénticos en las tres páginas.
- Consecuencia: añadir «Laboratorio de Trading» = 1 línea en cada uno de los 3 HTML + actualizar ese test.

## Auditoría detallada (los 12 puntos solicitados)

### 1. Arquitectura actual
Ver §B. Monolito FastAPI, Python puro, SQLite, sin framework frontend, sin cola de tareas, sin contenedores. Bien probado y con disciplina de investigación (pre-registro, hold-out, registro de ensayos).

### 2. Estructura de directorios
Ver §B.2.

### 3. Servicios de mercado disponibles (comprobados en código)

| Servicio | Archivo | Fuente | Qué ofrece | Solo lectura |
|---|---|---|---|---|
| Binance spot | `services/market_services.py` | `data-api.binance.vision/api/v3` | precio, klines cualquier intervalo, **paginación >1000**, `closed_only` | Sí |
| Binance perpetuos histórico | `services/binance_vision_data.py` | `data.binance.vision` (zips mensuales/diarios) | velas 1d + **historial de funding**, **checksum SHA-256**, falla cerrado ante huecos; solo BTC/ETH/SOL | Sí |
| Binance perpetuos 6h | `services/binance_vision_intraday.py` | idem | velas 6h + funding | Sí |
| Binance funding actual | `services/market_context.py` | `fapi.binance.com/fapi/v1/premiumIndex` | solo el funding **actual** (fail-soft) | Sí |
| Coinbase | `services/coinbase_market_service.py` | `api.exchange.coinbase.com` | productos, precio, velas normalizadas | Sí |
| Bitunix | `services/bitunix_market_service.py` | `fapi.bitunix.com/.../market` | precio, **mark price**, velas de futuros | Sí |
| Comparación entre venues | `services/market_price_comparison.py` | Binance/Coinbase/Bitunix | basis «shadow», `orders_enabled: False` | Sí |
| Acciones | `services/stock_market_service.py` | Yahoo chart + Stooq (fallback) | velas diarias EE. UU./Europa, 2 años | Sí |
| Historia y crisis | `services/market_history.py` | Yahoo | cierres diarios/semanales, caídas, ciclos, soportes | Sí |
| Noticias | `market_history.fetch_news` | Yahoo search | **titulares**: título, editor, enlace, **solo fecha (sin hora)** | Sí |
| Contrato común | `services/market_data_provider.py` | — | `Protocol` de solo lectura (sin métodos de cuenta/orden) | — |

### 4. Fuentes de datos y limitaciones

- **Microestructura:** las klines de Binance incluyen volumen *taker buy*, lo que permite un **delta de volumen por vela** (aproximación de CVD a resolución de barra), pero **no hay order book, ni trades tick a tick, ni open interest histórico, ni liquidaciones** en el código actual. data.binance.vision publica datasets adicionales (aggTrades, bookTicker/bookDepth, métricas con OI) **[verificar en Fase 2 cobertura y fechas]**. Las liquidaciones históricas fiables **no están disponibles** de forma gratuita y verificable: se registrará como «sin fuente».
- **Funding:** histórico disponible y verificado solo para BTC/ETH/SOL perpetuos; el resto, solo valor actual.
- **Noticias:** titulares de Yahoo sin hora, sin texto, sin credibilidad ni expectativas de consenso. **No hay fuente verificable de expectativas** (calendario económico con consenso). El motor 3 debe empezar con lo que exista y marcar «expectativa: no disponible».
- **Acciones:** diario, ~2 años por defecto (10 años en `market_history`), sin intradía ni fundamentales.
- **Spot vs perpetuo:** el dashboard usa spot; los exámenes, perpetuos. Mezclarlos sin normalizar es una fuente de error.
- **Sesgo de supervivencia:** el universo está fijado a mano (BTC/ETH/SOL + 9 pares); no existe un universo histórico con activos deslistados.
- **Red:** todo depende de APIs públicas sin SLA; no existe caché persistente de datos de mercado (salvo artefactos de investigación en `docs/research`).

### 5. Modelos matemáticos existentes
Indicadores (EMA, RSI Wilder, MACD, ATR Wilder, VWAP anclado UTC); volatilidad realizada anualizada, ATR, drawdown (`market_volatility.py`); análisis multi-timeframe; detector de consolidación/soportes/resistencias (`market_history.py`); tendencia L/S con SMA 50/100/200 y volatility targeting (`trend_long_short.py`); cruce EMA 6h (`ema_cross_6h.py`); en PR #206, **HMM gaussiano de 3 estados** con Baum-Welch y filtrado forward. **No existen:** GARCH, HAR-RV, change-point, Hawkes, modelos latentes, regresión simbólica, ni modelos probabilísticos calibrados.

### 6. Infraestructura de backtesting
- `backtest_service.py` / `advanced_strategy_backtest.py`: backtests de estrategia sobre velas.
- `trend_long_short.py` / `ema_cross_6h.py`: simuladores por «sleeve» con ledger, **funding, comisiones, reconciliación del ledger** y puertas de aceptación (gates).
- `backtest_research.py`: **walk-forward cronológico** (train/validation/test sin solapamiento), **Monte Carlo por bootstrap de operaciones**, baseline buy & hold.
- `backtest_reconciliation.py`, `strategy_acceptance.py` (GO/NO_GO), `strategy_journal.py` (incluye `evaluate_degradation`), `losing_streaks.py`, `skills/backtest_expert`.
- Costes: `paper_costs.py` (comisión y slippage PAPER).

### 7. Métodos de validación estadística (comprobados)
| Método | ¿Existe? | Dónde |
|---|---|---|
| Walk-forward | Sí | `backtest_research.chronological_walk_forward_splits` |
| Hold-out pre-registrado | Sí (proceso + CI) | `docs/research/*preregistration*`, workflows |
| Deflated / Probabilistic Sharpe | **Sí** | `services/deflated_sharpe.py` (Bailey & López de Prado), con nº de ensayos del registro |
| Monte Carlo | Sí (bootstrap iid de trades) | `backtest_research.monte_carlo_trade_resampling` |
| Registro de ensayos (multiple testing) | Sí, manual | `hypotheses-registry.md` |
| Detección de degradación | Básica | `strategy_journal.evaluate_degradation` |
| Purged CV / embargo | **No** | — |
| Detección automática de leakage | **No** | — |
| PBO / CSCV | **No** | — |
| Brier, log loss, calibración | **No** | — |
| Stress testing por escenarios | Parcial (tabla de crisis descriptiva) | `market_history.py` |

### 8. Sistema de almacenamiento
- SQLite vía `infrastructure/database.py`; ruta por `AI_TRADER_DB_PATH` o `data/ai_trader.sqlite3`.
- 9 migraciones: finanzas personales (0001–0003) y ledger PAPER inmutable con integridad e idempotencia (0004–0009).
- `data/` y `*.sqlite3` están en `.gitignore`: una base `data/nexus_research.sqlite3` **no se subiría al repo** (correcto para datos; los resultados reproducibles deben ir también a `docs/nexus/experiments/`).

### 9. Seguridad y aislamiento PAPER
- Búsqueda en todo `backend/`: **no hay claves API, firmas HMAC, endpoints de orden ni testnet.** Todos los adaptadores declaran y cumplen ser de solo lectura.
- `/api/paper/*` exige OIDC y falla cerrado sin configuración; ledger inmutable; circuit breaker manual; `RiskLimits` con riesgo ≤1 % por operación.
- Las respuestas de investigación incluyen `live_trading_authorized: False`.
- Riesgo residual: la app es una sola; un router nuevo comparte proceso con las rutas PAPER. El aislamiento de NEXUS debe garantizarse **por código y por tests** (ver §F.5).

### 10. Capacidad de integración de NEXUS
Alta: el patrón «router propio + servicios propios + página estática propia» ya se usa (Coinbase, Stocks, y PR #206 lo replica exactamente). Puntos de integración inevitables: `main.py` (registrar router) y la barra lateral (3 HTML + 1 test).

### 11. Riesgos técnicos
Ver §E.

### 12. Arquitectura propuesta
Ver §F.

---

## C. Componentes reutilizables de forma segura

### C.1 Reutilizar importándolos (sin copiar, sin modificar)
Se envolverán en **adaptadores de solo lectura** dentro de `backend/nexus/ingestion/` para que NEXUS dependa de una interfaz suya y no del detalle interno.

| Componente | Uso en NEXUS |
|---|---|
| `services.market_services.MarketService` | velas spot multi-intervalo (motor 2, 4, 5; delta taker por barra para motor 1) |
| `services.binance_vision_data` / `_intraday` | históricos de perpetuos verificados + funding (motor 1, 2, validación) |
| `services.coinbase_market_service`, `services.bitunix_market_service` | contraste entre venues, calidad de datos |
| `services.stock_market_service` | acciones diarias (fases posteriores) |
| `services.market_history.fetch_news` | punto de partida del motor 3 (titulares) |
| `indicators/*` | features básicas |
| `services.market_volatility` | volatilidad realizada de referencia |
| `services.deflated_sharpe` | **DSR/PSR directamente** en el motor 6 |
| `services.backtest_research` | walk-forward, bootstrap, buy & hold |
| `services.strategy_journal.evaluate_degradation` | motor de evolución (Fase 9) |
| `services.paper_costs` (constantes) | costes por defecto coherentes con AI Trader |

### C.2 NO reutilizar (prohibido importar desde NEXUS)
`services.paper_*`, `repositories.*`, `services.circuit_breaker`, `services.risk_engine`, `services.trade_ledger`, `security.*`, `api.paper_routes`, `infrastructure.database` (NEXUS tendrá su propia conexión). Un test de aislamiento lo hará cumplir.

### C.3 PR #206 — qué aprovechar
**Qué es:** página `cuantico.html` + `GET /api/quant/regime` + HMM gaussiano 3 estados en Python puro (`quant_regime.py`, 426 l.) + 22 tests. Toca `main.py`, los 3 HTML y `test_montrose_page.py` (exactamente los mismos puntos que necesitará NEXUS).

**Bien hecho:** probabilidades **filtradas** (sin mirar el futuro día a día), estandarización ajustada solo con entrenamiento en el test, coste 0,1 % por lado, control con la **estrategia inversa**, umbral de confianza 60 % → «incierto», honestidad en textos.

**Problemas a corregir al portarlo:**
1. **No está en el registro de hipótesis**, aunque evalúa una regla LONG/SHORT con datos → es un ensayo más que debe contarse para el DSR.
2. El «año no visto» es **móvil** (últimos 365 días respecto a hoy) y se recalcula cada hora: no es un hold-out protegido; se mira repetidamente.
3. Un solo hold-out de 1 año; sin walk-forward, sin DSR, sin intervalo de confianza.
4. Simula SHORT sobre **spot** sin coste de funding/préstamo.
5. Mapear régimen → «LONG/SHORT/NO OPERAR» es una regla de trading, no un resultado de investigación; en NEXUS debe ser una hipótesis.
6. Etiquetas por media de retorno (riesgo de *label switching* entre reentrenos); la línea temporal y la tabla de crisis usan el modelo ajustado con toda la historia (ya aclarado en el commit `af9943d`, pero sigue siendo descriptivo).
7. Cache en memoria por proceso; descarga ~3000 velas por símbolo en cada expiración.

**Recomendación:** no fusionar #206 como página independiente. Portar `quant_regime.py` y sus tests a `backend/nexus/volatility_models/hmm_regime.py` en la Fase 4, registrarlo como experimento `NX-0001` con hold-out fijo y walk-forward, y cerrar #206 con referencia. Alternativa: fusionarlo y absorberlo después (más trabajo de retirada y dos iconos de «laboratorio» durante un tiempo). **Decisión tuya.**

## D. Componentes que faltan

| Área | Falta |
|---|---|
| Datos | ingesta de trades/aggTrades, order book, OI histórico, liquidaciones; caché persistente de datos de mercado; registro de cobertura y calidad por fuente |
| Normalización | modelo común de timestamps (UTC ms), activos (spot/perp), intervalos y banderas de calidad |
| Motor 1 | OFI, CVD real, spread, profundidad, impacto (dependen de datos que hoy no se ingieren) |
| Motor 2 | HAR-RV, GARCH/GARCH-X, HSMM, change-point, Hawkes (solo HMM en #206) |
| Motor 3 | eventos con hora exacta, credibilidad, novedad, expectativas, estudios de evento |
| Motor 4 | todo (PCA, tensores, información mutua, entropía) |
| Motor 5 | todo (regresión simbólica, GP, optimización bayesiana, QUBO clásico) |
| Motor 6 | purged k-fold + embargo, detección de leakage, PBO/CSCV, Brier/log loss/ECE, stress testing sistemático, alpha decay |
| Knowledge Core | base de experimentos con estados, versionado de código/datos, hash de configuración |
| Agentes | orquestador por eventos con presupuestos |
| Predicción | todo |
| Frontend | página `laboratorio.*` |
| Infraestructura | numpy/scipy (no instalados), ejecución en segundo plano (hoy solo cron/CI) |

## E. Riesgos de integración

| # | Riesgo | Impacto | Mitigación |
|---|---|---|---|
| R1 | La barra lateral está duplicada y un test exige 3 iconos | Añadir el enlace rompe `test_montrose_page.py` | Modificar ese test (3→4 iconos, incluir `laboratorio.html`) **con aprobación**; no tocar nada más del test |
| R2 | Conflicto con PR #206 (mismas líneas de nav y `main.py`) | Dos laboratorios, conflictos, 5 iconos | Decidir §C.3 antes de la Fase 1 |
| R3 | `main.py` es el único punto de montaje | Un error de import tumbaría toda la app | Import de NEXUS protegido: si falla, se registra en log y la app sigue sin NEXUS; test que lo demuestra |
| R4 | Dependencias científicas pesadas | Cambiar `requirements.txt` afecta CI y Mac local; `pip check` en CI | `requirements-nexus.txt` separado, imports perezosos, motores que dicen «no disponible» si faltan; workflow CI propio |
| R5 | PySR requiere Julia | Instalación frágil | Aplazar; empezar con GP en Python (p. ej. `gplearn`) o implementación propia; decidir en Fase 6 |
| R6 | Cálculos pesados en el proceso web | Bloqueo de la API del dashboard | Experimentos como scripts/CLI o procesos aparte; la API de NEXUS solo lee resultados |
| R7 | Límites de las APIs públicas | Bloqueos o datos incompletos | Caché local en la base de NEXUS, reintentos limitados, cobertura registrada |
| R8 | Multiple testing por automatización | Falsos descubrimientos | Contador global de ensayos en el Knowledge Core alimentando DSR; registro previo obligatorio |
| R9 | Uso repetido del hold-out | Sobreajuste al hold-out | Hold-out sellado por fecha y hash, con contador de accesos; acceso solo en estado `VALIDATION_PENDING` |
| R10 | Leakage temporal (features con datos futuros, velas abiertas) | Resultados falsos | Usar solo `closed_only=True`; tests de leakage (desplazamiento de etiquetas, shuffling) |
| R11 | Mezcla spot/perpetuo y husos horarios | Sesgos sutiles | Capa de normalización con tipo de instrumento explícito y UTC ms |
| R12 | Que una salida de NEXUS se interprete como señal operable | Riesgo financiero | Sin rutas POST hacia PAPER, textos «investigación», estado `PAPER_CANDIDATE` solo es una etiqueta que requiere tu aprobación manual |
| R13 | Python 3.11 en CI vs 3.13 local | Diferencias menores | Probar ambas versiones en el workflow de NEXUS |

## F. Arquitectura definitiva propuesta para NEXUS

### F.1 Principios
1. **Aditiva:** solo archivos nuevos, salvo los 5 puntos de integración aprobados.
2. **Solo lectura hacia AI Trader:** adaptadores sobre servicios existentes; nunca importa módulos PAPER.
3. **Cálculo determinista:** todo número sale de código con semilla fija y tests; los LLM (si se usan) solo redactan hipótesis y resúmenes, nunca calculan.
4. **Ciencia primero:** pre-registro → experimento → refutación → validación; los negativos se guardan.
5. **Degradación elegante:** si falta un dato o una librería, el motor responde «no disponible / datos insuficientes», nunca inventa.

### F.2 Estructura (ajustada al repo real)

```
backend/nexus/
  __init__.py
  config.py                 # rutas, límites, semillas, versión de NEXUS
  logging_setup.py
  storage/
    db.py                   # conexión propia: AI_TRADER_NEXUS_DB_PATH o data/nexus_research.sqlite3
    migrations/0001_nexus_core.sql
    repository.py           # experimentos, hipótesis, datasets, auditoría
  domain/
    models.py               # dataclasses: Experiment, Hypothesis, DataSource, ... + estados
    states.py               # máquina de estados y transiciones permitidas
  ingestion/                # adaptadores de solo lectura (Fase 2)
  normalization/            # UTC ms, instrumento, intervalo, calidad (Fase 2)
  features/
  volatility_models/        # HMM (portado de #206), HAR-RV, GARCH, change-point (Fase 4)
  market_microstructure/    # Fase 4, condicionado a datos
  latent_representation/    # Fase 4
  news_intelligence/        # Fase 5
  alpha_discovery/          # Fase 6
  validation/               # motor 6: splits purgados, DSR (reutiliza), calibración, leakage
  prediction/               # Fase 8
  research_agents/          # Fase 7: funciones deterministas por tipo de tarea
  orchestration/            # Fase 7: cola de tareas en SQLite con presupuestos
backend/api/nexus_routes.py # APIRouter(prefix="/api/nexus"), solo GET en Fases 1–3
frontend/laboratorio.html | laboratorio.js | laboratorio.css
scripts/nexus/              # ejecutores CLI de experimentos (fuera del proceso web)
tests/nexus/                # tests propios (unitarios, integración, aislamiento)
docs/nexus/                 # documentación + experiments/
requirements-nexus.txt      # opcional, desde Fase 4
```

### F.3 Knowledge Core (esquema inicial, base propia)
Tablas: `experiments` (id `NX-####`, fechas, pregunta, hipótesis, variables, fuente, periodo, modelo/ecuación, parámetros JSON, **commit git**, **hash de config**, **hash de datos**, resultados JSON, métricas JSON, limitaciones, refutaciones, estado, decisión), `experiment_events` (historial inmutable de transiciones, solo INSERT), `hypotheses`, `data_sources` (cobertura, calidad, última lectura), `holdouts` (rango sellado, hash, contador de accesos), `trial_counter` (para DSR). Estados: `PROPOSED → APPROVED_FOR_EXPERIMENT → RUNNING → {REJECTED | NEEDS_MORE_DATA | VALIDATION_PENDING} → VALIDATED_RESEARCH → PAPER_CANDIDATE`, más `DEGRADED`. No hay borrado (trigger que impide `DELETE`).

### F.4 Agentes
No son chatbots continuos: son **tipos de tarea** en una cola SQLite (`orchestration`), lanzados por eventos (dato nuevo, experimento terminado, degradación detectada) con presupuesto de CPU/tiempo/nº de ensayos por día. Cada ejecución queda registrada. El Skeptic y el motor 6 tienen poder de veto (transición a `REJECTED`).

### F.5 Aislamiento verificable (tests obligatorios desde Fase 1)
1. Escaneo AST: ningún módulo de `backend/nexus` ni `nexus_routes.py` importa `paper_*`, `repositories`, `risk_engine`, `circuit_breaker`, `trade_ledger`, `security`.
2. `nexus_routes` no declara métodos POST/PUT/PATCH/DELETE (Fases 1–3).
3. La ruta de base de datos de NEXUS nunca coincide con la de AI Trader.
4. No existen en NEXUS cadenas de endpoints de orden (`/order`, `/api/v3/order`, `/fapi/v1/order`) ni variables de entorno de claves.
5. La app arranca y todas las rutas existentes responden igual con NEXUS montado y con NEXUS roto (import fallido simulado).
6. Suite completa antes/después: mismo número de tests existentes pasando (690 + los nuevos).

## G. Plan de fases con criterios de aceptación

| Fase | Entregable | Criterios de aceptación (todos obligatorios) |
|---|---|---|
| **0 Auditoría** | este documento | Revisión y aprobación tuya / de ChatGPT; decisión sobre #206 y sobre los 5 puntos de integración |
| **1 Fundación** | paquete `backend/nexus` (config, storage, modelos, estados, logging), router con `GET /api/nexus/health` y `GET /api/nexus/status`, tests | 690 tests existentes siguen pasando; tests nuevos (estados, migración, inmutabilidad, aislamiento F.5) pasan en 3.11 y 3.13; cero dependencias nuevas; base creada solo en su ruta |
| **2 Datos** | adaptadores solo lectura + normalización + tabla de cobertura/calidad | Cada fuente reporta cobertura real; huecos detectados y no rellenados; tests con datos simulados; ninguna llamada a módulos PAPER |
| **3 Dashboard** | `laboratorio.*` + entrada lateral «Laboratorio de Trading» | 10 secciones; las vacías dicen «aún no implementado»; sin botones de acciones inexistentes; hipótesis / resultados / modelos validados separados visualmente; test de nav actualizado y aprobado |
| **4 Motores 2 (+1, 4 si hay datos)** | HMM portado, HAR-RV, GARCH, change-point; `requirements-nexus.txt` | Cada modelo registrado como experimento; evaluación fuera de muestra y estabilidad; motores degradan sin numpy; workflow CI propio verde |
| **5 Noticias** | eventos con fuente, hora, calidad; estudios de evento | Campos no verificables marcados como tales; separación correlación / predicción / causalidad explícita en los resultados |
| **6 Alpha discovery** | generación de hipótesis, regresión simbólica/GP, contador de ensayos | Todo candidato pasa por el motor 6; penalización por complejidad; DSR con el número total de ensayos |
| **7 Agentes** | orquestador + 7 tipos de tarea | Presupuestos respetados (tests); cada ejecución auditada; ningún agente puede cambiar estados a `PAPER_CANDIDATE` sin aprobación humana registrada |
| **8 Predicción** | probabilidades, intervalos, régimen, calidad del dato | Calibración (Brier, log loss, ECE) fuera de muestra publicada; «datos insuficientes» explícito |
| **9 Evolución** | degradación, reproducción automática de experimentos | Cualquier experimento validado se reproduce desde su commit + config + hash de datos |

No se pasa de fase sin aprobación explícita. Cada fase en su propia rama y PR (`nexus/fase-N-…`), con code review antes de pedir tu «sí».

## H. Archivos exactos de la Fase 1 (Fundación)

### H.1 Nuevos (no afectan a nada existente)
```
backend/nexus/__init__.py
backend/nexus/config.py
backend/nexus/logging_setup.py
backend/nexus/domain/__init__.py
backend/nexus/domain/models.py
backend/nexus/domain/states.py
backend/nexus/storage/__init__.py
backend/nexus/storage/db.py
backend/nexus/storage/repository.py
backend/nexus/storage/migrations/0001_nexus_core.sql
backend/api/nexus_routes.py
tests/nexus/__init__.py
tests/nexus/test_nexus_states.py
tests/nexus/test_nexus_storage.py
tests/nexus/test_nexus_routes.py
tests/nexus/test_nexus_isolation.py
docs/nexus/NEXUS_MASTER_ARCHITECTURE.md
docs/nexus/NEXUS_SECURITY_MODEL.md
docs/nexus/NEXUS_ROADMAP.md
docs/nexus/NEXUS_DATA_DICTIONARY.md        (esqueleto)
docs/nexus/NEXUS_RESEARCH_METHODOLOGY.md   (esqueleto)
docs/nexus/NEXUS_VALIDATION_FRAMEWORK.md   (esqueleto)
docs/nexus/experiments/README.md
```
Nota: `tests/nexus/` necesita `__init__.py` y que `pytest.ini` lo descubra; `testpaths = tests` ya lo cubre, así que **no hay que tocar `pytest.ini`**.

### H.2 Modificado en Fase 1 (requiere aprobación)
| Archivo | Cambio | Por qué es imprescindible |
|---|---|---|
| `backend/main.py` | +≈8 líneas: import protegido de `nexus_routes` y `app.include_router(...)` solo si el import funcionó | La app FastAPI se define ahí; es el único modo de exponer `/api/nexus/*` en el mismo servidor |

Alternativa sin tocar `main.py`: ejecutar NEXUS como **segunda app en otro puerto** (`uvicorn nexus_app:app --port 8001`). Aislamiento total, pero dos procesos y CORS entre páginas. Recomiendo el montaje protegido.

### H.3 Modificados en Fase 3 (requieren aprobación)
| Archivo | Cambio |
|---|---|
| `frontend/index.html` | +1 línea `<a href="/dashboard/laboratorio.html" …>Laboratorio de Trading</a>` en la barra |
| `frontend/montrose.html` | +1 línea idéntica |
| `frontend/noticias.html` | +1 línea idéntica |
| `tests/test_montrose_page.py` | 3→4 iconos e incluir `laboratorio.html` en la comparación (o 4→5 si se fusiona #206) |

Ningún otro archivo existente se modifica. `requirements.txt` **no** se toca; las dependencias científicas irán en `requirements-nexus.txt` en la Fase 4, con aprobación.

## I. Confirmación explícita

- **AI Trader permanecerá intacto.** NEXUS no modifica estrategias, algoritmos, APIs existentes, esquemas ni bases de datos, configuraciones de trading ni dependencias globales. Los únicos cambios en archivos existentes son los 5 aditivos listados en §H.2–H.3 y no se harán sin tu aprobación.
- **NEXUS no tendrá capacidad de operar en real.** No contendrá claves, firmas, endpoints de órdenes ni conexión a cuentas; no importará el motor PAPER; no tendrá rutas de escritura hacia PAPER. Esto se verificará con tests de aislamiento en cada PR (§F.5). Ningún descubrimiento pasa a PAPER sin tu aprobación explícita y registrada; a real, nunca dentro de este proyecto.
- **En esta Fase 0 no se ha cambiado código.** Solo se ha creado este documento.

## Decisiones pendientes antes de la Fase 1

1. **PR #206:** ¿cerrarlo y portar el HMM a NEXUS (recomendado) o fusionarlo?
2. **`backend/main.py`:** ¿apruebas el montaje protegido del router de NEXUS (recomendado) o prefieres una app separada en otro puerto?
3. **Barra lateral:** ¿apruebas modificar los 3 HTML y `tests/test_montrose_page.py` en la Fase 3?
4. **Dependencias (Fase 4):** ¿apruebas un `requirements-nexus.txt` opcional con numpy/scipy (y `arch`/`statsmodels` cuando se justifique)?

---

## Adenda — Decisiones de arquitectura (ChatGPT, 2026-12-12)

Resultado de la revisión de la Fase 0: **APROBADO CON CAMBIOS**. Se autoriza la Fase 1.

| Punto | Decisión | Cómo se aplica |
|---|---|---|
| PR #206 | Aprobado con cambios: preservar código y resultados, no fusionarlo, migrar a NX-0001, hold-out fijo, sin cortos sobre spot como evidencia, múltiples inicializaciones, comparar nº de estados, calibración, separar régimen de estrategia. No cerrarlo hasta verificar la migración | Fase 1: NX-0001 pre-registrado en `docs/nexus/experiments/` con todas esas condiciones. El PR sigue abierto. La implementación del modelo es Fase 4 |
| `backend/main.py` | Aprobado con cambios: router propio, `NEXUS_ENABLED=false` por defecto, AI Trader sigue si NEXUS falla, errores registrados, sin `except Exception` genérico | `backend/nexus/integration.py` + función `_mount_optional_nexus` en `main.py` |
| Barra lateral | Aprobado: 3 HTML + tests; sustituir el test rígido de 3 iconos por comprobaciones de elementos esperados | Se hará en la Fase 3 (dashboard), que es donde existe la página |
| Dependencias | Aprobado: `requirements-nexus.txt` separado, evaluar NumPy/SciPy/Statsmodels/Arch progresivamente; PySR aplazado | Fase 1 no añade dependencias. El archivo se crea en la Fase 4 cuando haya un primer uso justificado |

### Segunda revisión (PR #208, 2026-12-12): APROBADO CON CAMBIOS

| Corrección pedida | Aplicada |
|---|---|
| Sin resultados ni métricas antes de `RUNNING` (también en `APPROVED_FOR_EXPERIMENT`) | `RESULTS_FORBIDDEN_STATES` en `states.py`; test `test_results_and_metrics_only_from_running_on` |
| Serie vacía: `ok=False`, problema explícito, no registrable como dataset | `quality_report`, `require_quality`, `register_dataset`, migración `0002_datasets_not_empty.sql`; tests de regresión |
| `ReadOnlyView` descrito como lista de permisos, no sandbox; servicio encapsulado; agentes solo con datos serializados | Docstrings, `to_serializable`, `NEXUS_SECURITY_MODEL.md`; tests de encapsulación y serialización |
| NX-0001 solo en el registro de NEXUS, sin contar para el DSR; PR #206 como exploración previa | `NX-0001.json` (`experiment_kind`, `dsr_trial_accounting`), metodología y roadmap |

### Tercera revisión (PR #208, 2026-12-12): arquitectura de la Fase 1 aprobada, dos correcciones finales

| Corrección pedida | Aplicada |
|---|---|
| Intervalos incompatibles deben invalidar la serie | Contador `interval_mismatch` incluido en `ok`; test `test_mixed_intervals_are_never_valid` |
| Solo datasets con `quality.ok == true` | `register_dataset` exige `ok is True`; migración `0003_datasets_quality_ok.sql` (trigger); tests en código y en base |

La Fase 2 queda autorizada tras el cierre formal de la Fase 1, con el alcance y los requisitos de `NEXUS_PHASE2_DATA_DESIGN.md` (versión revisada).
