# NEXUS — Metodología de investigación

## Protocolo y estados

| Paso del protocolo | Dónde queda registrado |
|---|---|
| 1. Detectar un fenómeno | Pregunta de investigación |
| 2. Formular una hipótesis (H1 y H0) | `hypothesis` |
| 3. Fundamento matemático | `rationale`, `equations` |
| 4. Variables y resultado esperado | `variables`, `expected_outcome` |
| 5. Diseño del experimento | `parameters`, `config`, `period_*`, `seeds` |
| 6. Registrar antes de ejecutar | `propose` → `PROPOSED` (no admite resultados) |
| 7. Separar entrenamiento, validación y prueba | `config` (esquema walk-forward, embargo) + hold-out sellado `holdout_*` |
| — Aprobación del diseño | `APPROVED_FOR_EXPERIMENT` (humano + referencia); el diseño queda congelado |
| 8. Ejecutar | `RUNNING`; resultados como nuevas versiones |
| 9–12. Refutar, leakage, validación temporal, costes | `refutation_attempts`, `metrics`, `limitations` → `VALIDATION_PENDING` |
| 13. Documentar positivos y negativos | Todas las versiones se conservan; `REJECTED` es permanente |
| 14. Decidir | `decision` + `VALIDATED_RESEARCH` (humano), `NEEDS_MORE_DATA` o `REJECTED` |

Niveles de evidencia: **exploración** (no se registra como descubrimiento) → **descubrimiento** (`PROPOSED`/`RUNNING`) → **confirmación** (`VALIDATION_PENDING`) → **validación** (`VALIDATED_RESEARCH`) → **candidato PAPER** (`PAPER_CANDIDATE`, decisión humana; no conecta con nada).

## Reglas

1. **Pre-registro obligatorio.** Sin hipótesis registrada no hay experimento.
2. **Diseño congelado.** Cambiar hipótesis, variables, periodo, parámetros, semillas u hold-out tras aprobar exige un experimento nuevo (y cuenta como ensayo adicional).
3. **Hold-out sellado por fechas fijas.** Nunca una ventana móvil relativa a "hoy". En Fase 4 se añadirá un contador de accesos.
4. **Clasificar ≠ operar.** Un modelo (p. ej. de régimen) se evalúa como modelo probabilístico; una estrategia basada en él es otro experimento.
5. **Contar todos los ensayos.** El número de experimentos de una familia alimenta el Deflated Sharpe Ratio (`services/deflated_sharpe.py`, reutilizable).
6. **Cálculo determinista.** Los números salen de código versionado con semillas; los LLM pueden redactar, nunca calcular.
7. **Un backtest positivo no demuestra rentabilidad futura.**

## Experimentos registrados

Ver `docs/nexus/experiments/`. El primero es **NX-0001** (migración del HMM del PR #206).
