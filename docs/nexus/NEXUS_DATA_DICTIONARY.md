# NEXUS — Diccionario de datos

Base: `data/nexus_research.sqlite3` (o `NEXUS_DB_PATH`). `PRAGMA application_id = 0x4E585553` ("NXUS"). Esquema v3: migraciones `0001_nexus_core.sql`, `0002_datasets_not_empty.sql` y `0003_datasets_quality_ok.sql` en `backend/nexus/storage/migrations/`. Fechas en ISO-8601 UTC. JSON canónico (claves ordenadas, sin NaN/infinito).

## nexus_schema_migrations
| Columna | Tipo | Descripción |
|---|---|---|
| version | INTEGER PK | Número de migración |
| name | TEXT | Archivo |
| sha256 | TEXT | Hash del archivo; si cambia tras aplicarse, la base no abre |
| applied_at | TEXT | Fecha de aplicación |

## experiments (inmutable)
| Columna | Descripción |
|---|---|
| experiment_id | `NX-0000` |
| title | Título |
| created_at / created_by | Creación |

## experiment_versions (inmutable, versiones consecutivas)
| Columna | Descripción |
|---|---|
| experiment_id, version | Clave |
| created_at, created_by, change_reason | Quién, cuándo y por qué |
| status_at_creation | Estado del experimento al crear la versión |
| research_question, hypothesis, rationale | Pregunta, hipótesis, fundamento matemático |
| variables_json, equations_json | Variables y ecuaciones |
| parameters_json, config_json, config_sha256 | Parámetros, configuración y su hash |
| data_sources_json, dataset_versions_json | Procedencia y versiones de datasets (`DS-0001@1`) |
| period_start, period_end | Periodo de desarrollo |
| holdout_start, holdout_end | Hold-out final sellado (fijo) |
| expected_outcome | Resultado esperado, escrito antes de ejecutar |
| seeds_json | Semillas aleatorias |
| results_json, metrics_json | Resultados y métricas (vacíos en el pre-registro) |
| limitations_json, refutation_attempts_json, decision | Limitaciones, intentos de refutación, decisión final |
| code_commit, environment_json | Commit y entorno (versión de NEXUS y de Python) |
| content_sha256 | SHA-256 de todas las columnas anteriores |

Campos **congelados** tras la aprobación: pregunta, hipótesis, fundamento, variables, ecuaciones, parámetros, configuración, fuentes, datasets, periodo, hold-out, resultado esperado y semillas.

## experiment_status_events (inmutable)
| Columna | Descripción |
|---|---|
| event_id | Secuencia |
| from_status → to_status | Transición (estados del protocolo) |
| actor, actor_type | `human`, `system` o `agent` |
| reason | Motivo obligatorio |
| approval_reference | Obligatoria para aprobar, validar y `PAPER_CANDIDATE` |
| created_at | Fecha |

El estado actual es el último evento. La fecha de aprobación es la del último paso a `APPROVED_FOR_EXPERIMENT`.

## datasets (inmutable, versiones consecutivas; solo datos de investigación válidos)

Solo entran datos que superaron todas las comprobaciones de calidad: `quality_json.ok` debe ser exactamente `true` (código y trigger `datasets_quality_ok`). Los datos defectuosos que se quieran conservar para diagnóstico irán a un almacén separado (Fase 2), nunca a esta tabla, y los experimentos no podrán citarlos.
| Columna | Descripción |
|---|---|
| dataset_id, version | `DS-0000`, versión |
| source, venue, instrument_type, symbol, interval | Origen y tipo (`spot`, `perpetual`, `stock`, `index`, `news`, `other`) |
| period_start, period_end, row_count | Cobertura. `row_count ≥ 1`: una serie vacía nunca es un dataset válido (comprobado en código y por el trigger `datasets_not_empty`) |
| content_sha256 | Hash de las velas normalizadas |
| provenance_json | Endpoint, fecha de lectura, parámetros |
| quality_json | Informe de calidad (`ok`, `empty`, duplicados, huecos, velas abiertas, valores inválidos…). Cero velas ⇒ `ok=false`, `empty=true` y problema «sin datos». Velas de otro intervalo ⇒ `interval_mismatch > 0` y `ok=false` |

## audit_log (inmutable, encadenado)
| Columna | Descripción |
|---|---|
| seq | Secuencia |
| created_at, actor, action, entity_type, entity_id | Qué se hizo y sobre qué |
| payload_json | Detalle |
| prev_hash | `entry_hash` anterior (génesis: 64 ceros) |
| entry_hash | `sha256(prev_hash + JSON canónico de la entrada)` |

## Vela normalizada (`nexus.normalization.candles.Candle`)
`venue, instrument_type, symbol, interval, open_time_ms, close_time_ms (UTC ms), open, high, low, close, volume, taker_buy_base_volume (Binance campo 9, aproximación de delta por barra), trades`.
