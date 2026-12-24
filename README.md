# AI Trader — crypto trading

Plataforma de análisis de mercado cripto con datos públicos reales, señales técnicas explicables, backtesting y simulación interna PAPER.

> **Estado del release: BLOCKED.** Este repositorio todavía no tiene una aceptación de release completa. No presentes esta versión como lista para operar ni como una estrategia rentable.

## Alcance y límites de seguridad

- **Mercado:** Binance se utiliza únicamente para consultar datos públicos de mercado en modo lectura.
- **Análisis:** señales e indicadores técnicos; una señal NEUTRAL también es un resultado válido.
- **Multi-timeframe:** análisis de velas cerradas 1h/4h con consenso LONG/SHORT estricto; discrepancias o datos incompletos producen NEUTRAL.
- **PAPER:** ledger interno con capital ficticio. No representa saldo de un exchange.
- **Ejecución externa:** no se incluye un adaptador de órdenes DEMO/TESTNET verificado.
- **LIVE:** prohibido en este release. No se admiten credenciales de exchange, órdenes live, fondos reales ni endpoints live.

El dashboard de análisis es de solo lectura. Consultar una señal no abre ni cierra una operación. El dashboard todavía no implementa inicio de sesión OIDC ni gestión autenticada de cuentas PAPER.

## Requisitos

- Python 3.11 (misma versión principal utilizada por CI).
- macOS/Linux con un entorno virtual de Python.
- Conexión a Internet para consultar los datos públicos de mercado.

## Instalación rápida (backend + dashboard)

Desde la raíz del repositorio:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
PYTHONPATH=backend python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

Abre:

- Dashboard: http://127.0.0.1:8000/dashboard/
- API y Swagger: http://127.0.0.1:8000/docs
- Health: http://127.0.0.1:8000/health

No abras el HTML directamente con `file://`: el dashboard utiliza rutas relativas servidas por la misma instancia de FastAPI.

En macOS, la guía del frontend también documenta la creación del entorno virtual y el arranque desde `backend`: [frontend/README.md](frontend/README.md).

## Mi plan (empieza aquí)

`/dashboard/mi-plan.html`: una sola pantalla con una respuesta. **Este mes**: a qué mercado de tu lista va tu dinero mensual (orden límite en el borde de su fondo probable o compra directa), **¿Tocó suelo? Entradas** (divergencia RSI + confirmación + vuelta al hueco en velas diarias, con stop, objetivo, resultado histórico de la señal en ese mercado y aviso a Discord; en prueba), **Mi lista** con el fondo probable de hoy de cada mercado (soportes de este mismo mercado + rango de su volatilidad actual a 3 meses, probabilidad de tocarlo y 4 señales de fondo), **Trading de hoy** (LONG/SHORT de la estrategia validada de BTC y ETH) y **Mi cartera**: anotas tus compras reales y la IA las analiza (peso, resultado, fondo roto, oportunidades) y te avisa por Discord. Datos en `data/` (ignorado por git). Solo PAPER.

## Inversiones a largo plazo

Página `/dashboard/largo-plazo.html`: research de años para una acción (EE. UU. o Europa) o cripto. Junta la tendencia de fondo (medias de 52 a 200 semanas), la fase del ciclo, su propia historia, **la crisis pasada que más se parece** (comparación semana a semana de la caída), los **números oficiales de la empresa** (SEC EDGAR, solo EE. UU.) y las noticias. Con reglas fijas «en prueba» da un veredicto (ACUMULAR POCO A POCO / VIGILAR / ESPERAR), el nivel que cambiaría la opinión y un plan de compra mensual con escenarios.

- Cada research se guarda en `data/long_term_journal.json` y se comprueba solo a 1, 3, 6 y 12 meses: la página muestra los aciertos por veredicto y por cada parte del análisis.
- La SEC pide identificarse: pon `SEC_USER_AGENT=AI Trader tu-email@ejemplo.com` en `.env`.
- Nada se inventa: un dato que falta se muestra como «sin dato». Solo PAPER.

## Docker (arranque automático en tu computadora)

Guía paso a paso: [docs/DOCKER.md](docs/DOCKER.md). En resumen: `cp .env.example .env`, pon `AI_TRADER_PASSWORD` y ejecuta `docker compose up -d --build`. Abre http://127.0.0.1:8000/dashboard/. El contenedor arranca solo con Docker, guarda alertas y webhook en `data/` y solo escucha en esta computadora. Para el móvil, usa Tailscale (`tailscale serve --bg 8000`).

## Alertas de precio en Discord

En Trading Faro (`/dashboard/montrose.html`), cada ficha tiene **🔔 Avisarme en Discord**. Crea alertas con la entrada, el SL y los TP que propone la IA. También puedes crear alertas a mano en la sección **Mis alertas en Discord**.

1. En Discord: Ajustes del servidor → Integraciones → Webhooks → Nuevo webhook → «Copiar URL del webhook».
2. Pega la URL en la página, pulsa **Guardar** y después **Enviar mensaje de prueba**.

- Las alertas y el webhook se guardan en `data/` (ignorado por git). La URL del webhook es un secreto: no la subas al repositorio ni la compartas.
- También puedes darla al arrancar: `DISCORD_WEBHOOK_URL=... PYTHONPATH=backend python -m uvicorn main:app`.
- Solo se revisan **mientras el servidor está encendido**, una vez por minuto, con la última vela de 5 minutos cerrada. Cada alerta suena una sola vez. Para apagar la revisión: `ALERTS_WORKER=0`.
- Nunca se envía ninguna orden: es solo un aviso.

## PAPER API: configuración adicional obligatoria

La API persistente `/api/paper/*` está protegida por OIDC y falla de forma cerrada si falta configuración. Ya se completó un smoke test local con Keycloak 26.8.2, realm `ai-trader`, PKCE S256 y acceso autenticado a la API (HTTP 200) el 17-11-2026. Para aceptar el release aún hacen falta pruebas con dos identidades, rotación/fallos de JWKS, política de revocación y recorrido completo PAPER en el entorno controlado.

Sigue la guía completa antes de llamar a las rutas PAPER:

- [Configuración de API PAPER y OIDC](docs/PAPER_API_OIDC_SETUP.md)
- [Límite de autenticación y propiedad de cuentas](docs/PAPER_AUTHORIZATION_BOUNDARY.md)
- [Procedimiento de aceptación PAPER](docs/PAPER_RELEASE_ACCEPTANCE.md)

No hay un emisor local de tokens. No inventes ni compartas secretos, tokens o claves en el repositorio, issues, PRs o logs. Usa exclusivamente capital ficticio en una base de datos de pruebas persistente.

## Pruebas y evidencia

Las dependencias de desarrollo están fijadas en `requirements-dev.txt`. La evidencia de pruebas automatizadas debe consultarse en GitHub Actions para el commit o PR concreto. Un workflow verde no sustituye la aceptación con un proveedor OIDC externo.

La aceptación del release solo es PASS cuando se completan y revisan todos los checks aplicables de `docs/PAPER_RELEASE_ACCEPTANCE.md`. Si no se han ejecutado, deben permanecer pendientes; no se deben marcar como superados por inferencia.

## Limitaciones conocidas

- No hay integración de órdenes de exchange DEMO/TESTNET.
- No hay ejecución LIVE ni se permite añadirla a este release.
- El dashboard no implementa login OIDC ni administración autenticada de cuentas PAPER.
- El smoke test Keycloak + PKCE ya está realizado; siguen pendientes la aceptación con dos identidades, rotación/fallos de TLS/JWKS, política de revocación/sesión y pruebas end-to-end de PAPER.
- El dashboard no implementa todavía login OIDC ni administración autenticada de cuentas PAPER.
- El monitoreo de stops es por polling y no garantiza ejecución durante gaps o caídas del proveedor, worker o base de datos.
- Un backtest o una señal no demuestra rentabilidad futura. Consulta los artefactos de aceptación histórica y conserva visibles los resultados negativos.
- La estrategia actual (AdvancedStrategy) **no tiene ventaja demostrada**: NO_GO en SOLUSDT 1h ([run #788](docs/research/advanced-strategy-acceptance-SOLUSDT-1h-run-788.md)) y NO_GO en 9 símbolos con 399 operaciones fuera de muestra ([multi-símbolo v2, run #14](docs/research/advanced-strategy-acceptance-multi-symbol-v2-run-14.md)). Sus señales son informativas, no recomendaciones.
- La estrategia de tendencia diaria v1 (BTC/ETH) aprobó su examen único fuera de muestra por poco margen ([GO, Sharpe 0,52, 2024–2026](docs/research/trend-long-short-v1-holdout-run.md)). Solo autoriza 90 días de práctica en PAPER/demo; no autoriza dinero real.

## Política de cambios

Trabaja desde `main` mediante ramas de trabajo y pull requests. No hagas commits directamente en `main` ni utilices `feature/financial-platform` como línea de integración. No declares una plataforma compatible sin un adaptador implementado y pruebas satisfactorias.
