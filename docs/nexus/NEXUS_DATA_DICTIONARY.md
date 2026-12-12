# NEXUS — Diccionario de datos

Base: `data/nexus_research.sqlite3` (o `NEXUS_DB_PATH`). `PRAGMA application_id = 0x4E585553` ("NXUS"). Esquema v4: migraciones `0001_nexus_core.sql`, `0002_datasets_not_empty.sql`, `0003_datasets_quality_ok.sql` y `0004_dataset_snapshots.sql` en `backend/nexus/storage/migrations/`. Fechas en ISO-8601 UTC. JSON canónico (claves ordenadas, sin NaN/infinito).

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

## dataset_snapshots (inmutable; Fase 2)
Instantánea almacenada que respalda cada versión de dataset. Se inserta en la misma transacción y **antes** que la fila de `datasets`; el trigger `datasets_require_snapshot` impide un dataset sin instantánea (mismo id, versión, `content_sha256` y nº de filas).

| Columna | Descripción |
|---|---|
| dataset_id, version | Clave (igual que en `datasets`) |
| content_sha256 | SHA-256 del JSONL canónico **sin comprimir** (identidad científica del dato) |
| file_sha256 | SHA-256 del `.jsonl.gz` (gzip nivel 9, `mtime=0`) |
| manifest_sha256 | SHA-256 del manifiesto |
| relative_path | `objects/<h[:2]>/<h>.jsonl.gz` dentro de `NEXUS_SNAPSHOT_DIR` |
| serialization, compression | `nexus-jsonl-v1`, `gzip-l9-mtime0` |
| row_count | ≥ 1 |

## data_diagnostics (inmutable; Fase 2)
Datos defectuosos guardados **solo para diagnóstico** (`DG-0000`), en un almacén separado (`NEXUS_DIAGNOSTICS_DIR`). Mismas columnas de hash y ruta, más `reason`, `quality_json` y `provenance_json`. Los experimentos no pueden citar `DG-*` (validación del modelo + comprobación de existencia de `DS-*@n`).

## Contenido de una instantánea (`nexus-snapshot-content-v1`)
La primera línea es una cabecera `{"nexus_header": {"format": "nexus-snapshot-content-v1", "kind": "dataset"|"diagnostic", "dataset": {…identidad…}}}`, seguida de un registro por línea. La identidad (fuente, venue, instrumento, símbolo, intervalo y periodo) forma parte del contenido sobre el que se calcula `content_sha256`: no se puede cambiar sin cambiar el hash, y los mismos registros con otra identidad son otro objeto. `row_count` cuenta los registros, sin la cabecera.

## Registros canónicos de las instantáneas
- **Vela (spot y perpetuo):** `open_time_ms`, `close_time_ms` (UTC ms), `open`, `high`, `low`, `close`, `volume` (activo base), `quote_volume` (USDT), `taker_buy_base_volume`, `taker_buy_quote_volume`, `trades`. Precios y volúmenes con el **texto decimal exacto** de la fuente.
- **Funding:** `funding_time_ms` (hora real del evento, UTC ms) y `rate` (texto decimal).

## Manifiesto (`<h>.manifest.json`)
`format`, `kind` (`dataset`/`diagnostic`), `dataset` (fuente, venue, instrumento, símbolo, intervalo, periodo), `provenance` (endpoint, parámetros, archivos con su SHA-256 verificado, hora de lectura), `quality`, `content_sha256`, `file_sha256`, `row_count`, `serialization`, `compression`, `nexus_version`, `code_commit`, `stored_at`. Si el mismo contenido se vuelve a leer, se conserva el primer manifiesto, siempre que sea válido. **Validación** (`SnapshotStore.manifest_problems`): debe estar en forma canónica; tener exactamente esos campos; `format` y `kind` deben coincidir con el almacén; `content_sha256` con el contenido; `file_sha256` con los bytes; `row_count` con las filas reales; `data_file` con `<content_sha256>.jsonl.gz`; la serialización y la compresión deben ser las soportadas; `dataset` debe tener sus 7 campos con tipos válidos y fechas ISO; `provenance` no puede estar vacía; `quality.ok` debe ser booleano y `quality.rows` igual a `row_count`; en datasets, `quality.ok = true`. No se admiten valores no finitos (`NaN`, `Infinity`, `-Infinity`). Un manifiesto que no cumpla todo esto nunca produce un registro.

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
