# NEXUS — Arquitectura maestra

**Estado:** Fase 1 (fundación) · **Versión:** 0.1.0 · **Modo:** solo investigación (`RESEARCH_ONLY`)

NEXUS («Laboratorio de Trading») es un módulo independiente de AI Trader para investigación cuantitativa reproducible. No opera, no toca el motor PAPER y no escribe en la base de datos de AI Trader.

## 1. Vista general

```
                        AI Trader (sin cambios de lógica)
  ┌───────────────────────────────────────────────────────────────────┐
  │ backend/main.py ── _mount_optional_nexus() ──► nexus.integration   │
  │      │                                         │ NEXUS_ENABLED?    │
  │      │ (rutas existentes intactas)             ▼                   │
  │      │                               api/nexus_routes.py (solo GET)│
  │      │                                         │ mode=ro           │
  │ services/market_services.py ◄── ReadOnlyView ──┤                   │
  └─────────────────────────────────────────────── │ ──────────────────┘
                                                    ▼
                                   data/nexus_research.sqlite3 (propia)
                                                    ▲
                                   scripts/nexus/nexus_cli.py (única vía de escritura)
```

- **Lectura web:** las rutas `/api/nexus/*` abren la base de NEXUS en modo SQLite `mode=ro`. Físicamente no pueden escribir.
- **Escritura:** solo la herramienta de línea de comandos y el código de investigación (por ahora, tests), a través de `KnowledgeCore`.
- **Datos de mercado:** adaptadores que usan los clientes existentes de AI Trader a través de `ReadOnlyView` (lista de permisos de diseño, no un sandbox), sin guardar ni exponer el servicio, y que entregan solo datos.

## 2. Árbol de archivos (Fase 1)

```
backend/
  main.py                         (+18 líneas: montaje opcional)
  api/nexus_routes.py             rutas GET /api/nexus/*
  nexus/
    __init__.py                   versión y modo; sin efectos al importar
    errors.py                     jerarquía de errores esperados
    config.py                     NEXUS_ENABLED, NEXUS_DB_PATH (validación estricta)
    integration.py                mount_nexus(): opcional y a prueba de fallos
    logging_setup.py              logger "nexus.*", formato JSON para CLI
    reproducibility.py            JSON canónico, SHA-256, commit, entorno
    domain/
      states.py                   ciclo de vida y transiciones permitidas
      models.py                   ExperimentDesign (pre-registro + resultados)
    storage/
      db.py                       conexiones rw/ro, migraciones con checksum
      knowledge_core.py           registro científico append-only
      migrations/0001…0004 (0004: dataset_snapshots + data_diagnostics)
    datasets/                     (Fase 2) canonical.py, store.py (inmutable: O_EXCL + os.link, sin os.replace;
                                  validación completa de manifiestos), records.py, pipeline.py
    normalization/candles.py      Candle normalizada + informe de calidad
    ingestion/
      base.py                     ReadOnlyView y contrato de fuentes
      binance_spot.py             adaptador sobre MarketService (fetch_period para datasets)
      binance_perp.py             (Fase 2) adaptador sobre data.binance.vision (velas + funding)
      registry.py                 (Fase 2) fichas de las fuentes
scripts/nexus/nexus_cli.py        init-db, propose, add-version, transition, list, show, verify
tests/nexus_lab/                  62 tests (unitarios, integración, aislamiento)
docs/nexus/                       esta documentación + experiments/
```

Carpetas previstas para fases posteriores (no creadas todavía para no dejar código vacío): `features/`, `volatility_models/`, `market_microstructure/`, `latent_representation/`, `news_intelligence/`, `alpha_discovery/`, `validation/`, `prediction/`, `research_agents/`, `orchestration/`, y `frontend/laboratorio.{html,js,css}`.

## 3. Integración con AI Trader

| Punto | Cambio | Justificación |
|---|---|---|
| `backend/main.py` | Función `_mount_optional_nexus()` llamada tras registrar los routers existentes | La app FastAPI se define ahí; es el único modo de servir `/api/nexus/*` en el mismo servidor (opción preferida por arquitectura frente a un segundo puerto) |

Comportamiento:

| Situación | Resultado | AI Trader |
|---|---|---|
| `NEXUS_ENABLED` ausente o `false` | No se monta nada (`disabled`) | Igual que antes |
| Valor no válido (`quizas`) | Error registrado (`config_error`) | Sigue funcionando |
| Base de NEXUS ausente, corrupta, de otro sistema o sin migrar | Error registrado (`init_error`) | Sigue funcionando |
| Módulo de NEXUS que no se puede importar | Error registrado | Sigue funcionando |
| Error de programación (TypeError, AttributeError…) | **No se oculta**: falla en tests y CI | — |

La web **nunca crea ni migra** la base de NEXUS: hay que ejecutar `init-db` antes. Así un despliegue no genera archivos inesperados.

## 4. Knowledge Core

Ver `NEXUS_DATA_DICTIONARY.md` (esquema) y `NEXUS_RESEARCH_METHODOLOGY.md` (protocolo). Resumen:

1. **Pre-registro:** `propose` guarda la versión 1 del diseño (pregunta, hipótesis, fundamento, variables, ecuaciones, parámetros, configuración, fuentes, periodo, hold-out sellado, semillas, resultado esperado). No admite resultados.
   Tampoco se aceptan resultados ni métricas en `APPROVED_FOR_EXPERIMENT` ni en `NEEDS_MORE_DATA`: solo a partir de `RUNNING`.
2. **Aprobación humana:** pasar a `APPROVED_FOR_EXPERIMENT`, `VALIDATED_RESEARCH` o `PAPER_CANDIDATE` exige actor humano y referencia de aprobación.
3. **Diseño congelado:** tras la aprobación, cualquier cambio en los campos pre-registrados se rechaza; un diseño nuevo es un experimento nuevo.
4. **Versiones:** los resultados, métricas, refutaciones y decisión se añaden como versiones nuevas, consecutivas y con motivo. Nada se sobrescribe.
5. **Inmutabilidad:** triggers SQLite impiden `UPDATE` y `DELETE` en todas las tablas de investigación.
6. **Trazabilidad:** cada versión guarda commit de código, hash de configuración, entorno y hash de contenido; cada escritura añade una entrada a un log de auditoría encadenado por SHA-256. `verify` detecta ediciones hechas fuera de NEXUS.
7. **Resultados negativos:** `REJECTED` es terminal y permanente.

## 5. Ejecución local

```sh
# desde la raíz del repositorio, con el entorno virtual de AI Trader
PYTHONPATH=backend python scripts/nexus/nexus_cli.py init-db
PYTHONPATH=backend python scripts/nexus/nexus_cli.py propose \
    --file docs/nexus/experiments/NX-0001.json --actor "Product Owner"
PYTHONPATH=backend python scripts/nexus/nexus_cli.py list
PYTHONPATH=backend python scripts/nexus/nexus_cli.py verify

NEXUS_ENABLED=true PYTHONPATH=backend python -m uvicorn main:app --host 127.0.0.1 --port 8000
# http://127.0.0.1:8000/api/nexus/health · /api/nexus/status · /api/nexus/experiments
```

`NEXUS_DB_PATH` permite usar otra ruta (nunca la de AI Trader). Tests: `pytest -q tests/nexus_lab`.

## 6. Decisiones de diseño

- **Python puro en Fase 1:** sin dependencias nuevas; las científicas irán en `requirements-nexus.txt` (Fase 4).
- **SQLite propio** con `application_id` = `NXUS`: NEXUS se niega a abrir archivos que no sean suyos.
- **Escritura solo por CLI:** la API web es de lectura; reduce superficie y evita que una petición HTTP altere el registro científico.
- **Paquete de tests `tests/nexus_lab`** (no `tests/nexus`) para no ocultar el paquete `nexus` cuando CI ejecuta `unittest discover -s tests`.
