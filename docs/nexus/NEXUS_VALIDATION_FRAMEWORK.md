# NEXUS — Marco de validación y registro de riesgos

El motor 6 (validación científica) tiene autoridad para rechazar cualquier descubrimiento. En la Fase 1 existe su base: estados, pre-registro, diseño congelado, hold-out fijo e inmutabilidad. Los métodos estadísticos llegan en la Fase 4 y siguientes.

## Métodos previstos

| Método | Estado | Fase |
|---|---|---|
| Walk-forward cronológico | Reutilizable (`services/backtest_research.py`) | 4 |
| Purged k-fold + embargo | Por implementar | 4 |
| Detección de leakage (desplazamiento de etiquetas, permutación) | Por implementar | 4 |
| Deflated / Probabilistic Sharpe | Reutilizable (`services/deflated_sharpe.py`) | 4 |
| PBO / CSCV | Por implementar | 6 |
| Brier, log loss, ECE, QLIKE | Por implementar | 4 |
| Monte Carlo / bootstrap | Reutilizable (bootstrap iid) + bloques por implementar | 4 |
| Costes, slippage, impacto, funding | Constantes de `paper_costs` + funding histórico | 4–6 |
| Estabilidad entre semillas y activos | Por implementar | 4 |
| Penalización de complejidad (BIC, nº de parámetros) | Por implementar | 4–6 |
| Degradación / alpha decay | `strategy_journal.evaluate_degradation` como base | 9 |

## Registro de riesgos y controles

| Riesgo | Control | Estado |
|---|---|---|
| Datos históricos incompletos | Informe de calidad: cobertura, huecos, velas faltantes; nunca se rellenan; serie vacía o con intervalos mezclados = `ok=false`; solo datos con `ok=true` se registran como datasets | **Implementado (F1)**; cobertura por fuente en F2 |
| Diferencias temporales entre exchanges | Tiempos en UTC ms y venue/instrumento explícitos en cada vela | Base **F1**; comparación de desfases en F2 |
| Velas duplicadas o ausentes | Detección de duplicados, huecos, orden y desalineación | **Implementado (F1)** |
| Look-ahead bias | Solo velas cerradas (`closed_only=True` y detección de velas abiertas); filtrado forward en NX-0001 | **F1** (datos); modelos en F4 |
| Data leakage | Hold-out fijo pre-registrado y congelado; embargo en config | **F1** (registro); tests de leakage en F4 |
| Sobreajuste por múltiples experimentos | Todos los ensayos registrados y permanentes; diseño congelado; DSR con nº de ensayos | **F1** (registro); DSR en F4 |
| Cambios de régimen | Evaluación por subperiodos y activos; estado `DEGRADED` | Estados **F1**; análisis F4/F9 |
| Noticias con timestamps incorrectos | Fuente, hora de publicación y hora de ingesta separadas; marca de "no verificable" | F5 |
| Datos revisados retrospectivamente | Dataset versionado con hash: un cambio en el origen produce una versión nueva | **Implementado (F1)** |
| Costes y límites de APIs | Sin caché web; lecturas explícitas por CLI; límites de `limit` | Base **F1**; caché local y presupuestos en F2/F7 |
| Incompatibilidad de dependencias | F1 sin dependencias; `requirements-nexus.txt` separado; CI 3.11 | **F1** |
| Consumo de recursos | Cálculos fuera del proceso web (CLI/scripts); presupuestos por tarea | Base **F1**; presupuestos F7 |
| Pérdida de reproducibilidad | Commit, hash de config, entorno, semillas, hash de datos y de versión; `verify` | **Implementado (F1)** |
| Dependencia excesiva de LLM | Cálculos solo en código determinista; LLM sin permisos de aprobación | Regla **F1**; aplicación F7 |
| Falsa confianza en predicciones | Avisos `live_trading_authorized: false`; predicciones con intervalos y calibración | Avisos **F1**; motor F8 |
