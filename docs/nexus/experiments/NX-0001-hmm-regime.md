# NX-0001 — Régimen de mercado con HMM gaussiano

**Estado:** PROPOSED (pre-registro; no ejecutado) · **Especificación:** [`NX-0001.json`](NX-0001.json)
**Origen:** PR #206 (`feat/lab-cuantitativo-regimen`, head `af9943d`, abierto y sin fusionar)

## Preservación del PR #206
- El PR sigue abierto y su rama intacta. Código original: `backend/services/quant_regime.py` (426 líneas), `backend/api/quant_routes.py`, `frontend/cuantico.{html,js}`, 22 tests, `docs/QUANT_LAB_REGIME.md`.
- Resultado previo: 679 tests pasaron en su rama; fusión sin conflictos con `main` (comprobado el 2026-12-12).
- Se cerrará solo cuando la migración a NEXUS esté implementada y verificada (Fase 4).

## Cambios exigidos por arquitectura y cómo se recogen

| Condición | En el pre-registro |
|---|---|
| Registrar formalmente la hipótesis | H1/H0 explícitas en `hypothesis` |
| Corregir el hold-out móvil | Hold-out **fijo** 2025-06-01 → 2026-11-30, congelado tras la aprobación |
| No usar cortos sobre spot como evidencia | Fuera de alcance; anotado en `limitations` |
| Múltiples inicializaciones y estabilidad | 20 semillas por K; ARI entre semillas ≥ 0,8 |
| Comparar número de estados | K ∈ {2, 3, 4}; BIC y log-verosimilitud fuera de muestra |
| Métricas de calibración | Brier, log loss, ECE (10 bins), QLIKE |
| Separar clasificación y estrategia | `config.strategy_evaluation`: cualquier regla LONG/SHORT será otro experimento |

## Diseño
- **Datos:** Binance spot 1d, BTC/ETH/SOL, velas cerradas, vía `MarketService` (solo lectura). Dataset a registrar con hash antes de ejecutar.
- **Features:** retorno log de 20 días; log de la volatilidad realizada de 20 días; estandarizadas con estadísticos del entrenamiento.
- **Modelo:** HMM gaussiano diagonal, Baum-Welch, probabilidades filtradas (forward).
- **Validación:** walk-forward expansivo, reajuste cada 90 días, embargo de 20 días; hold-out final evaluado una sola vez.
- **Referencias:** persistencia de la volatilidad de 20 días; frecuencia histórica del signo.

## Exploración previa y DSR
- El PR #206 ya observó un resultado en un hold-out móvil de 365 días. Se conserva como **exploración previa no pre-registrada** y como **limitación metodológica**; no se usa como evidencia.
- NX-0001 es un experimento de **clasificación de regímenes**, no una estrategia: queda registrado en el Knowledge Core de NEXUS, pero **no cuenta automáticamente como ensayo de estrategia** para el Deflated Sharpe Ratio. Si en el futuro una estrategia usa estos regímenes, será un experimento nuevo que sí contará.
