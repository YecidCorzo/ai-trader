# NEXUS — Hoja de ruta

No se pasa de fase sin aprobación explícita de arquitectura y del Product Owner. Cada fase: rama propia, PR, code review, suite completa (original + nueva) en verde.

| Fase | Estado | Criterios de aceptación |
|---|---|---|
| 0 Auditoría | **Aprobada con cambios** (2026-12-12) | Documento de auditoría y decisiones |
| 1 Fundación | **Arquitectura aprobada**; correcciones finales de la 3.ª revisión aplicadas, pendiente de verificación (PR #208) | 690 tests originales + nuevos en verde en 3.11/3.13; 10 requisitos de aislamiento probados; sin dependencias nuevas; documentación; NX-0001 pre-registrado |
| 2 Datos | Autorizada tras el cierre de la Fase 1. Etapa 1: Binance spot y perpetuo. Etapa 2: Coinbase y Bitunix. Yahoo fuera de alcance | Adaptadores de solo lectura (Binance spot/perp con funding, Coinbase, Bitunix, Yahoo); cobertura y calidad por fuente registradas; datasets versionados con hash; sin red en tests |
| 3 Dashboard | Pendiente | `laboratorio.{html,js,css}`; entrada «Laboratorio de Trading» en las 3 barras; test rígido de 3 iconos sustituido por comprobaciones de elementos; secciones vacías marcadas como «aún no implementado»; sin botones de acciones inexistentes |
| 4 Primeros motores | Pendiente | `requirements-nexus.txt`; NX-0001 ejecutado con hold-out fijo, K∈{2,3,4}, 20 semillas, calibración; HAR-RV/GARCH/change-point como experimentos; purged CV + embargo; tests de leakage |
| 5 Noticias | Pendiente | Eventos con fuente y hora verificadas; estudios de evento; correlación ≠ predicción ≠ causalidad |
| 6 Alpha discovery | Pendiente | Generación de hipótesis; regresión simbólica/GP; contador de ensayos; PBO; penalización de complejidad |
| 7 Agentes | Pendiente | Orquestador por eventos con presupuestos; 7 tipos de tarea auditados; sin poder de aprobación |
| 8 Predicción | Pendiente | Probabilidades e intervalos calibrados fuera de muestra; «datos insuficientes» explícito |
| 9 Evolución | Pendiente | Degradación; reproducción automática desde commit + config + hash de datos |

## Pendientes de decisión

1. ~~¿Añadir NX-0001 al registro de hipótesis de AI Trader para el DSR?~~ **Decidido (2026-12-12):** NX-0001 se queda solo en el Knowledge Core de NEXUS; es un experimento de clasificación y no cuenta como ensayo de estrategia para el DSR. No se modifica `docs/research/hypotheses-registry.md`.
2. Cierre del PR #206: solo tras verificar la migración en la Fase 4.
3. Fase 2: diseño técnico preparado en `NEXUS_PHASE2_DATA_DESIGN.md`; implementación pendiente de aprobación.
