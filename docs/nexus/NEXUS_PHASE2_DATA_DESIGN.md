# NEXUS — Diseño técnico de la Fase 2: integración de datos

**Estado:** dirección técnica **aprobada** (2026-12-12). **Etapa 1 implementada** en el PR #209 (rama `feature/nexus-fase-2-binance`), pendiente de revisión. Cobertura medida con datos reales: `docs/nexus/sources/README.md`.

**Criterio fundamental:** cada dato que use NEXUS debe poder rastrearse hasta su fuente, reconstruirse desde una instantánea y verificarse mediante su hash.

## 1. Alcance

| Etapa | Fuente | Estado |
|---|---|---|
| 1 | Binance spot (`binance_spot_klines`) | A implementar |
| 1 | Binance perpetuo USDT-M (`binance_perp_klines` + `binance_perp_funding`) | A implementar |
| 2 | Coinbase spot | Solo después de validar la etapa 1 |
| 2 | Bitunix perpetuo | Solo después de validar la etapa 1 |
| — | Yahoo | Fuera del primer alcance |

Sin motores matemáticos ni agentes. Se mantienen `RESEARCH_ONLY`, `NEXUS_ENABLED=false` por defecto, solo lectura, sin órdenes ni PAPER, y AI Trader intacto.

## 2. Ficha de cada fuente (etapa 1)

Los valores de cobertura son **los esperados**. La cobertura real se **medirá** al implementar, leyendo los datos, y se guardará en el catálogo de fuentes y en cada informe de calidad. Lo que no se pueda medir se marcará como «no verificado».

### Binance spot — `services.market_services.MarketService` (`data-api.binance.vision/api/v3/klines`)
| Aspecto | Descripción |
|---|---|
| Cobertura esperada | BTCUSDT y ETHUSDT desde agosto de 2017; SOLUSDT desde agosto de 2020 (a medir) |
| Intervalos | 1m, 3m, 5m, 15m, 30m, 1h, 2h, 4h, 6h, 8h, 12h, 1d (NEXUS no usará 1s, 3d, 1w ni 1M en la etapa 1) |
| Zona horaria | UTC; `open_time`/`close_time` en milisegundos epoch; las velas diarias abren a 00:00 UTC |
| Volumen | `volume` = activo base; `quote_volume` = activo de cotización (USDT); `taker_buy_base_volume` = parte del volumen en la que el comprador fue agresor (aproximación de delta por barra, **no** un CVD tick a tick); `trades` = nº de operaciones |
| Limitaciones | Solo velas cerradas (`closed_only=True`); paginación de 1000 velas por petición; huecos por mantenimiento del exchange (se informan, no se rellenan); API sin SLA; límites de peticiones |
| Revisiones | Una vela cerrada no debería cambiar, pero no hay garantía formal: si una relectura produce otro hash, se crea una versión nueva y se conserva la anterior |

### Binance perpetuo USDT-M — `services.binance_vision_data` / `binance_vision_intraday` (`data.binance.vision`)
| Aspecto | Descripción |
|---|---|
| Cobertura esperada | BTCUSDT desde septiembre de 2019, ETHUSDT desde finales de 2019, SOLUSDT desde septiembre de 2020 (a medir). Los archivos mensuales se publican después de cerrar el mes; los recientes, en archivos diarios |
| Intervalos | Los servicios existentes leen 1d y 6h; otros intervalos de data.binance.vision quedan fuera de la etapa 1 salvo aprobación |
| Zona horaria | UTC, milisegundos epoch |
| Volumen | Volumen del contrato en activo base, volumen en USDT y volumen taker. No es comparable sin más con el volumen spot |
| Funding | Eventos con su hora real (normalmente cada 8 h; el intervalo puede cambiar por símbolo y época: se registra el observado, no se asume) |
| Integridad de origen | Cada zip se verifica con su `.CHECKSUM` SHA-256 publicado (ya implementado en AI Trader); el checksum del archivo de origen se guarda en la procedencia |
| Limitaciones | Solo BTC/ETH/SOL en los servicios actuales; meses sin publicar = `NotPublishedError`; huecos y duplicados hacen fallar la carga (sin interpolación) |
| Revisiones | Binance puede volver a publicar un archivo; la relectura compara el checksum de origen y el hash de contenido y, si cambian, crea una versión nueva |

## 3. Instantáneas reproducibles

1. **Serialización canónica JSONL:** una vela por línea, claves ordenadas, separadores fijos, UTF-8, `\n` final, números como en la fuente (precios en cadena decimal para no perder precisión), orden por `open_time_ms`.
2. **Hash sobre el contenido canónico sin comprimir:** `content_sha256 = sha256(bytes JSONL canónicos)`. Es el identificador científico del dato. Mismo contenido ⇒ mismo hash, sea cual sea la compresión.
3. **Compresión determinista:** gzip con `mtime=0` y sin nombre de archivo, para que también el archivo comprimido sea idéntico byte a byte. Se guarda además `file_sha256` del `.gz`.
4. **Manifiesto** junto a la instantánea: fuente, endpoint, parámetros, hora de lectura UTC, checksums de origen (perpetuos), versión de NEXUS, commit, nº de filas y ambos hashes.
5. **`dataset-verify`** descomprime, recalcula `content_sha256` y `file_sha256`, y los compara con la base y con el manifiesto. Cualquier modificación, truncado o archivo ausente se informa como fallo.

## 4. Integridad entre archivos y SQLite (escritura atómica y recuperación)

Las instantáneas se guardan **direccionadas por contenido**: `data/nexus_snapshots/<content_sha256>.jsonl.gz` + `<content_sha256>.manifest.json`. Nunca se sobrescriben. Las versiones anteriores se conservan siempre.

Orden de escritura (implementado):
1. Crear un temporal en el **mismo directorio** (`.tmp-<uuid>`) con creación exclusiva (`O_EXCL`), `flush` + `fsync`.
2. Verificar el hash del temporal.
3. Publicar con `os.link` (atómico, **falla si el nombre ya existe**, de modo que nunca se sobrescribe, ni siquiera con escritores concurrentes); borrar el nombre temporal; `fsync` del directorio. **No hay alternativa con `os.replace`**: sin enlaces duros, la escritura falla de forma segura y el temporal queda para `dataset-recover`.
4. Solo entonces, en **una transacción** SQLite: insertar la instantánea y el dataset (o el diagnóstico) con su entrada de auditoría.
5. Todo manifiesto se valida campo a campo contra el objeto y contra sus datos antes de escribir, al reutilizarlo, al verificar y al recuperar: estructura, compresión canónica, identidad incluida en el contenido, periodo y registros, y calidad recalculada (`manifest_problems` + `semantics.py`).

Consecuencias:
- **Nunca hay registros sin archivo**, porque el archivo existe antes que el registro. Si alguien lo borra después, `dataset-verify` lo detecta.
- **Fallo entre 3 y 4:** queda un archivo **huérfano recuperable**, con nombre = hash y manifiesto completo. `nexus_cli.py dataset-recover` lista los huérfanos y permite registrarlos (tras verificar el hash) o moverlos a `data/nexus_snapshots/quarantine/`. No se borra nada automáticamente.
- **Fallo antes de 3:** solo quedan temporales `.tmp-*`, que `dataset-recover` limpia.
- Si la transacción falla, el archivo queda como huérfano recuperable.

## 5. Datos defectuosos: almacén de diagnóstico separado

- La tabla `datasets` solo admite `quality.ok == true` (ya aplicado en la Fase 1 con código y trigger).
- Los datos defectuosos que merezca la pena conservar van a `data/nexus_diagnostics/` y a una tabla separada `data_diagnostics` con identificadores `DG-0000`, con el mismo esquema de hash y manifiesto.
- Los experimentos **no pueden citar** `DG-*`: el pre-registro solo acepta `DS-*@n` existentes.

## 6. Componentes (etapa 1)

```
backend/nexus/ingestion/binance_perp.py   adaptador sobre binance_vision_data / _intraday
backend/nexus/ingestion/registry.py       catálogo de fuentes con su ficha (sección 2) y cobertura medida
backend/nexus/datasets/canonical.py       JSONL canónico, hashes, gzip determinista
backend/nexus/datasets/store.py           escritura atómica sin sobrescritura (os.link), verificación, cuarentena
backend/nexus/datasets/records.py         registros canónicos (texto decimal exacto) y calidad del funding
backend/nexus/datasets/pipeline.py        instantánea → registro, verify, reconstruct, recover
backend/nexus/storage/migrations/0004_*   rutas/hashes de archivo en datasets + tabla data_diagnostics
scripts/nexus/nexus_cli.py                sources, snapshot, datasets, dataset-verify, dataset-recover
```

Cada adaptador crea el servicio dentro de la llamada, usa solo su lista blanca y devuelve datos serializables.

## 7. Controles de riesgo

| Riesgo | Control |
|---|---|
| Datos incompletos, vacíos o con intervalos mezclados | Informe de calidad; solo `ok=true` es dataset |
| Diferencias temporales entre exchanges | Alineación entre venues en la etapa 2 (UTC ms, desfase máximo, velas no comunes) |
| Datos revisados retrospectivamente | Hash de contenido y checksum de origen; versión nueva si cambian |
| Pérdida o alteración de archivos | Direccionamiento por contenido, `dataset-verify` |
| Fallos a mitad de escritura | Orden archivo → base; huérfanos recuperables |
| Costes y límites de APIs | Instantáneas reutilizables; lecturas solo por CLI |
| Look-ahead | Solo velas cerradas; funding con su hora real |

## 8. Tests previstos
- Adaptadores con servicios simulados (sin red): lista blanca, servicio no retenido, salida serializable.
- JSONL canónico: mismo contenido ⇒ mismo hash y mismo `.gz`; contenido distinto ⇒ hash distinto.
- `dataset-verify` detecta un byte alterado, un archivo truncado y un archivo ausente.
- Fallo simulado entre archivo y base ⇒ huérfano recuperable; nunca un registro sin archivo.
- Relectura con contenido distinto ⇒ versión nueva, la anterior se conserva.
- Datos defectuosos ⇒ almacén de diagnóstico, nunca `datasets`.
- Los 10 requisitos de aislamiento con los adaptadores nuevos; base de AI Trader intacta.
- Suite completa en Python 3.11, frontend, `pip check`, `compileall`.

## 9. Criterios de aceptación (etapa 1)
- Ficha de Binance spot y perpetuo con la cobertura **medida**.
- Al menos un dataset por fuente creado, verificado y reconstruido desde su instantánea con el mismo hash.
- Sin dependencias nuevas; ningún import nuevo de AI Trader fuera de `market_services`, `binance_vision_data` y `binance_vision_intraday`.
- 690 tests originales + todos los de NEXUS en verde; CI en verde.

## 10. Archivos existentes que se modificarían
Ninguno del sistema principal. Solo archivos de NEXUS, y la lista de módulos permitidos del test de aislamiento (añadir los dos servicios de data.binance.vision).
