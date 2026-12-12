# NEXUS — Modelo de seguridad

## Garantías

| # | Garantía | Mecanismo | Evidencia (tests) |
|---|---|---|---|
| G1 | Ninguna orden real ni de prueba | NEXUS no importa clientes de red; no contiene endpoints de órdenes, claves ni firmas; no hay funciones de tipo order/buy/sell/execute | `R05CannotSendOrders` |
| G2 | Sin acceso a ejecución PAPER | Prohibido importar `paper_*`, `repositories`, `risk_engine`, `circuit_breaker`, `trade_ledger`, `security`, `strategies`, `infrastructure` | `R03…test_nexus_code_never_imports…`, `R04…only_allowed…` |
| G3 | Solo rutas GET bajo `/api/nexus/` | Router sin métodos de escritura; comparación de rutas con NEXUS activado y desactivado | `R06NoExecutionEndpoints`, `test_write_methods_do_not_exist` |
| G4 | Almacenamiento independiente | `NEXUS_DB_PATH` validado contra la ruta de AI Trader; `application_id` propio; la web abre en `mode=ro` | `R07IndependentStorage` |
| G5 | AI Trader intacto | Base de AI Trader idéntica byte a byte tras actividad de NEXUS; archivos de estrategias, servicios e indicadores sin cambios | `R03…byte_identical`, `R04…unchanged` |
| G6 | Adaptadores de solo lectura | `ReadOnlyView`: lista blanca de métodos `get_*`, rechaza nombres con order/account/position/trade/…; siempre `closed_only=True` | `ReadOnlyAdapterTests` |
| G7 | Fallo de NEXUS no tumba AI Trader | `mount_nexus` captura solo errores esperados (configuración, almacenamiento, import) y los registra | `R02AppSurvivesNexusInitialisationErrors` |
| G8 | Errores de programación visibles | No hay `except Exception`; un TypeError se propaga | `test_programming_errors_are_not_hidden` |
| G9 | Registro científico inalterable | Triggers anti UPDATE/DELETE, versiones consecutivas, cadena de hashes | `ImmutabilityAndAuditTests` |
| G10 | Decisiones críticas humanas | Aprobar, validar y marcar `PAPER_CANDIDATE` exige actor humano y referencia | `test_agents_cannot_approve_or_promote`, `StateMachineTests` |

## Lo que NEXUS no hará nunca en este proyecto

- Conectarse a una cuenta de exchange, real o de pruebas.
- Modificar límites de riesgo, estrategias o configuración de trading.
- Pasar un descubrimiento a producción. `PAPER_CANDIDATE` es solo una etiqueta: no existe código que conecte NEXUS con el motor PAPER. Hacerlo exigiría un PR específico, aprobado explícitamente.

## Superficie y amenazas consideradas

| Amenaza | Control |
|---|---|
| Un cambio futuro en un servicio de AI Trader añade un método peligroso | `ReadOnlyView` solo expone la lista blanca |
| Configurar por error NEXUS sobre la base de AI Trader | Validación de rutas + `application_id` |
| Activar NEXUS por un typo en la variable | Parseo estricto: valores desconocidos = error, nunca `true` |
| Editar resultados directamente en SQLite | Triggers + `verify` (hashes de versión y cadena de auditoría) |
| Petición web que modifica el registro | Conexión `mode=ro`; no hay rutas de escritura |
| Un agente (Fase 7) se auto-aprueba | Transiciones críticas reservadas a humanos |
| Secretos en el repositorio | NEXUS no usa credenciales; test que busca marcadores de claves |

## Riesgo residual conocido

NEXUS comparte proceso con la app cuando está activado. Un error de programación en el montaje detendría el arranque con `NEXUS_ENABLED=true` (por decisión: no ocultar errores). Mitigación: desactivado por defecto y cubierto por tests en CI.
