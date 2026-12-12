# NEXUS — Modelo de seguridad

## Garantías

| # | Garantía | Mecanismo | Evidencia (tests) |
|---|---|---|---|
| G1 | Ninguna orden real ni de prueba | NEXUS no importa clientes de red; no contiene endpoints de órdenes, claves ni firmas; no hay funciones de tipo order/buy/sell/execute | `R05CannotSendOrders` |
| G2b | Solo servicios de datos de mercado de AI Trader | Lista cerrada de módulos importables: `market_services`, `binance_vision_data`, `binance_vision_intraday` (lectura pública) | `R04…only_allowed_ai_trader_modules…` |
| G2 | Sin acceso a ejecución PAPER | Prohibido importar `paper_*`, `repositories`, `risk_engine`, `circuit_breaker`, `trade_ledger`, `security`, `strategies`, `infrastructure` | `R03…test_nexus_code_never_imports…`, `R04…only_allowed…` |
| G3 | Solo rutas GET bajo `/api/nexus/` | Router sin métodos de escritura; comparación de rutas con NEXUS activado y desactivado | `R06NoExecutionEndpoints`, `test_write_methods_do_not_exist` |
| G4 | Almacenamiento independiente | `NEXUS_DB_PATH` validado contra la ruta de AI Trader; `application_id` propio; la web abre en `mode=ro` | `R07IndependentStorage` |
| G5 | AI Trader intacto | Base de AI Trader idéntica byte a byte tras actividad de NEXUS; archivos de estrategias, servicios e indicadores sin cambios | `R03…byte_identical`, `R04…unchanged` |
| G6 | Adaptadores de solo lectura | El servicio de AI Trader vive solo dentro de cada llamada del adaptador (no se guarda ni se devuelve); los adaptadores entregan solo datos (`to_serializable`); siempre `closed_only=True`. `ReadOnlyView` es una lista de permisos de diseño (ver abajo), no un sandbox | `ReadOnlyAdapterTests` |
| G7 | Fallo de NEXUS no tumba AI Trader | `mount_nexus` captura solo errores esperados (configuración, almacenamiento, import) y los registra | `R02AppSurvivesNexusInitialisationErrors` |
| G8 | Errores de programación visibles | No hay `except Exception`; un TypeError se propaga | `test_programming_errors_are_not_hidden` |
| G9 | Registro científico inalterable | Triggers anti UPDATE/DELETE, versiones consecutivas, cadena de hashes | `ImmutabilityAndAuditTests` |
| G10 | Decisiones críticas humanas | Aprobar, validar y marcar `PAPER_CANDIDATE` exige actor humano y referencia | `test_agents_cannot_approve_or_promote`, `StateMachineTests` |

## Garantías de los datasets (Fase 2)

| # | Garantía | Mecanismo | Evidencia |
|---|---|---|---|
| D1 | Inmutabilidad: un objeto nunca se sobrescribe | Temporal creado con `O_EXCL` → `fsync` → publicación con `os.link` (atómica; falla si el nombre existe). **Sin `os.replace`/`rename`**: si el sistema de archivos no admite enlaces duros, la escritura **falla de forma segura** y no publica nada. La cuarentena también usa `link` + `unlink` | `ImmutabilityTests` (sin enlaces duros, sobrescritura, 8 escritores concurrentes, mismo y distinto contenido) |
| D2 | Integridad verificable | `content_sha256` (contenido canónico), `file_sha256` (bytes), `manifest_sha256`; `dataset-verify` relee y recalcula todo, y compara el registro con el manifiesto | `StoreTests`, test byte a byte, `test_registered_dataset_and_manifest_must_agree` |
| D3 | Manifiestos validados campo a campo y contra los datos | **Estructura** (`manifest_problems`): forma canónica, campos exactos, formato, tipo de almacén, ambos hashes contra el objeto, `row_count` contra las filas reales, `data_file`, serialización y compresión soportadas; además, la compresión debe ser **byte a byte la canónica**. **Semántica** (`semantics.py`): la identidad del dataset va **dentro del contenido con hash** (cabecera) y debe coincidir con el manifiesto; cada registro tiene la estructura de su tipo y cae dentro del periodo (`inicio ≤ fin`); en datasets, `quality` se **recalcula a partir de los registros** y debe ser idéntico; `quality` y `provenance` con estructura y tipos válidos. Los JSON con `NaN`, `Infinity` o `-Infinity` (que `json.loads` acepta) se rechazan como no canónicos. Se valida antes de escribir, al reutilizar, al verificar y al recuperar | `ManifestValidationAndRecoveryTests` (30 daños + 4 manifiestos ilegibles o no canónicos), `ReviewRegressionTests`, `NonFiniteManifestTests` |
| D4 | Recuperación segura | `recover --register` solo registra huérfanos que superan D2+D3, y registra exactamente lo que dice el manifiesto almacenado; un rechazo no detiene la recuperación de los demás; lo rechazado va a cuarentena (nunca se borra; las notas se crean en exclusiva) | Mismos tests y evidencia real (`5a`, `5b`) |
| D5 | Ningún dataset sin archivo | Archivos antes que la base; trigger `datasets_require_snapshot` | `dangling_records` vacío en tests y evidencia |
| D6 | Datos defectuosos separados | Almacén y tabla de diagnóstico (`DG-*`), que los experimentos no pueden citar | `DefectiveDataTests` |
| D7 | CI con mínimo privilegio | El job que ejecuta código del PR es de solo lectura y sin credenciales persistidas; el comentario lo publica otro job sin código del PR | `nexus-phase2-evidence.yml` |

Límite conocido: la `provenance` de un huérfano todavía **no registrado** es una afirmación que solo se valida en su estructura, porque nada fuera del manifiesto la ancla. Una vez registrado, el manifiesto queda anclado por `manifest_sha256` en la base.

## Lo que NEXUS no hará nunca en este proyecto

- Conectarse a una cuenta de exchange, real o de pruebas.
- Modificar límites de riesgo, estrategias o configuración de trading.
- Pasar un descubrimiento a producción. `PAPER_CANDIDATE` es solo una etiqueta: no existe código que conecte NEXUS con el motor PAPER. Hacerlo exigiría un PR específico, aprobado explícitamente.

## Límites de `ReadOnlyView` (no es un sandbox)

`ReadOnlyView` es una **lista de permisos de diseño**: documenta qué métodos de un servicio usa NEXUS y convierte en `PermissionError` cualquier llamada accidental fuera de esa lista. **No es una frontera de seguridad frente a código no confiable**: en Python, cualquier código puede llegar al objeto original (`_target`, introspección). Por eso:

1. El servicio original queda encapsulado dentro del adaptador: se crea para una llamada, se usa a través de la vista y nunca se guarda, devuelve ni expone (test `test_adapter_keeps_no_service_and_returns_only_data`).
2. Los adaptadores entregan solo datos; `to_serializable` rechaza cualquier objeto que no sea dato (test `test_serializer_refuses_non_data_objects`).
3. Los futuros agentes (Fase 7) recibirán **datos serializados y herramientas autorizadas explícitamente**, nunca objetos de servicio ni adaptadores.
4. Las garantías duras (G1–G5) se basan en lo que NEXUS importa y contiene, verificado por los tests de aislamiento, no en este proxy.

Un sandbox real (procesos separados, permisos del sistema operativo) no forma parte de la Fase 1; se evaluará si en el futuro se ejecuta código generado por agentes.

## Superficie y amenazas consideradas

| Amenaza | Control |
|---|---|
| Un cambio futuro en un servicio de AI Trader añade un método peligroso | El adaptador solo llama a métodos de la lista blanca (error explícito si se intenta otro); tests de imports |
| Configurar por error NEXUS sobre la base de AI Trader | Validación de rutas + `application_id` |
| Activar NEXUS por un typo en la variable | Parseo estricto: valores desconocidos = error, nunca `true` |
| Editar resultados directamente en SQLite | Triggers + `verify` (hashes de versión y cadena de auditoría) |
| Petición web que modifica el registro | Conexión `mode=ro`; no hay rutas de escritura |
| Un agente (Fase 7) se auto-aprueba | Transiciones críticas reservadas a humanos |
| Secretos en el repositorio | NEXUS no usa credenciales; test que busca marcadores de claves |

## Riesgo residual conocido

NEXUS comparte proceso con la app cuando está activado. Un error de programación en el montaje detendría el arranque con `NEXUS_ENABLED=true` (por decisión: no ocultar errores). Mitigación: desactivado por defecto y cubierto por tests en CI.
