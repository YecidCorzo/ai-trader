# NEXUS — Diseño técnico de la Fase 2: integración de datos

**Estado: PROPUESTA. No implementada.** Requiere la aprobación definitiva de la Fase 1 y la autorización de la Fase 2.

## 1. Objetivo
Obtener datos de mercado reales de forma **reproducible, de solo lectura y auditada**: cada serie que use un experimento queda registrada como dataset versionado, con procedencia, hash y un informe de calidad, y puede volver a obtenerse y compararse.

## 2. Fuentes (reutilizando AI Trader, sin modificarlo)

| ID de fuente | Servicio existente | Instrumento | Contenido | Notas |
|---|---|---|---|---|
| `binance_spot_klines` | `services.market_services.MarketService` | spot | velas cerradas, volumen taker | Ya existe en F1 |
| `binance_perp_daily` | `services.binance_vision_data` | perpetuo | velas 1d + funding histórico, checksum SHA-256 | BTC/ETH/SOL |
| `binance_perp_6h` | `services.binance_vision_intraday` | perpetuo | velas 6h + funding | BTC/ETH/SOL |
| `coinbase_spot` | `services.coinbase_market_service` | spot | velas normalizadas | Contraste entre venues |
| `bitunix_perp` | `services.bitunix_market_service` | perpetuo | velas, mark price | Contraste entre venues |
| `yahoo_daily` | `services.stock_market_service` | acciones/índices | velas diarias | Más adelante |

Fuera de alcance en F2 (se registran como «sin fuente»): order book histórico, trades tick a tick, open interest histórico, liquidaciones. Se evaluarán datasets adicionales de data.binance.vision en una propuesta aparte, después de comprobar su cobertura real.

## 3. Componentes

```
backend/nexus/ingestion/
  binance_perp.py      adaptador sobre binance_vision_data / _intraday (funding incluido)
  coinbase_spot.py     adaptador sobre CoinbaseMarketService
  bitunix_perp.py      adaptador sobre BitunixMarketService
  registry.py          catálogo de fuentes (SourceDescription), cobertura conocida y límites
backend/nexus/normalization/
  candles.py           (F1) + conversión desde cada formato
  funding.py           eventos de funding normalizados (UTC ms, tasa como Decimal → str)
  alignment.py         alineación entre venues: desfase de cierres, velas comunes, diferencias de precio
backend/nexus/datasets/
  snapshot.py          lectura → normalización → calidad → archivo de instantánea → registro DS-xxxx
  store.py             instantáneas en data/nexus_snapshots/<DS-id>/<versión>.jsonl.gz con hash
scripts/nexus/nexus_cli.py   comandos nuevos: sources, snapshot, datasets, dataset-verify
```

Reglas de diseño (heredadas de F1):
- Cada adaptador crea el servicio dentro de la llamada, solo llama a métodos de su lista blanca y devuelve datos serializables. Ningún objeto de servicio sale del adaptador.
- Nada se repara ni se interpola: los problemas se informan. Una serie vacía o con `ok=false` no se registra como dataset válido (las series con problemas se guardan solo como diagnóstico, marcadas así).
- La web sigue siendo de solo lectura: las instantáneas se crean por CLI.

## 4. Reproducibilidad de los datos
1. `snapshot` guarda las filas normalizadas en un archivo comprimido y su SHA-256.
2. El dataset (`DS-0001@1`) registra: fuente, endpoint, parámetros, hora de lectura, periodo, nº de filas, hash, informe de calidad y versión de NEXUS.
3. Si se vuelve a leer la misma fuente y el contenido cambia (datos revisados por el proveedor), se crea una **versión nueva**; la anterior se conserva.
4. `dataset-verify` recalcula el hash del archivo guardado.
5. Los experimentos citan `DS-xxxx@n`; desde la Fase 4, el pre-registro exige citar datasets existentes.

## 5. Controles de riesgo de la Fase 2

| Riesgo | Control |
|---|---|
| Datos incompletos / vacíos | Informe de calidad obligatorio; vacíos rechazados |
| Diferencias temporales entre exchanges | `alignment.py`: tiempos UTC ms, desfase máximo configurable, informe de velas no comunes |
| Velas duplicadas o ausentes | Ya cubierto (F1) |
| Datos revisados retrospectivamente | Hash por instantánea + versiones |
| Costes y límites de APIs | Instantáneas locales reutilizables; límites de filas por llamada; sin lecturas desde la web |
| Look-ahead | Solo velas cerradas; funding con su marca de tiempo real |

## 6. Tests previstos
- Adaptadores con servicios simulados (sin red): lista blanca respetada, servicio no retenido, salida serializable.
- Normalización de cada formato, incluidos valores malformados.
- Alineación entre venues con desfases conocidos.
- Instantánea → hash estable; cambio de contenido → nueva versión; verificación detecta archivos alterados.
- Aislamiento: los mismos 10 requisitos de la Fase 1 con los adaptadores nuevos; la base de AI Trader intacta.
- Suite completa en Python 3.11, tests de frontend y `pip check`.

## 7. Criterios de aceptación
- Cobertura y calidad reales registradas para cada fuente soportada.
- Al menos un dataset por fuente creado, verificado y reproducible desde su instantánea.
- Ningún import nuevo de AI Trader fuera de los servicios de datos de mercado listados.
- Sin dependencias nuevas.
- 690 tests originales + todos los de NEXUS en verde; CI en verde.

## 8. Archivos existentes que se modificarían
Ninguno del sistema principal. Solo archivos de NEXUS (y la lista de módulos permitidos en el test de aislamiento, que se ampliaría con los servicios de mercado listados arriba).
