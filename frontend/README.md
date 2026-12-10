# AI Trader — frontend

Dashboard web servido por FastAPI en `/dashboard`.

## Funciones disponibles

- Precio público SOL/USDT consultado desde la API del backend.
- Gráfico de velas SOL/USDT.
- Consulta de análisis técnico avanzado mediante `GET /api/signal/v2`.
- Confirmación multi-timeframe 1h/4h mediante `GET /api/signal/multi-timeframe`, con consenso estricto: LONG o SHORT solo cuando ambos intervalos coinciden; discrepancias o datos incompletos producen NEUTRAL.
- Visualización por intervalo de EMA 9/21/50, RSI, MACD, VWAP, ATR, puntuación de reglas, niveles de entrada/salida e invalidación cuando están disponibles.
- Presentación de señal LONG/SHORT/NEUTRAL, puntuación, entrada de referencia, stop loss, take profits, invalidación y motivos.
- Backtest histórico PAPER y validación walk-forward PAPER.
- **Noticias** (`/dashboard/noticias.html`, icono de periódico en la barra izquierda): comparación con crisis históricas, fase del ciclo, plan de 3 entradas con stop, titulares de ahora y, al final, la documentación (reglas de la IA, noticias y ciclos, diagrama del proyecto). La antigua `/dashboard/docs.html` redirige ahí. Comparte estilos (`faro.css`) y utilidades (`faro_common.js`) con Trading Faro.
- Barra de iconos a la izquierda: ◈ panel principal y ✓ **Trading Faro** (`/dashboard/montrose.html`).
- Trading Faro ("la IA propone, tú decides"): eliges una acción de EE. UU. o Europa (`GET /api/stocks/plan`, datos diarios públicos de Yahoo Finance con respaldo Stooq para EE. UU.) o BTC/ETH (`GET /api/trend-signals`). La IA prepara una ficha con decisión (COMPRAR / ESPERAR / NO COMPRAR, o LONG / SHORT en cripto), entrada, stop, objetivo y tamaño; tú la apruebas o rechazas. El marcador "Tú vs. la IA" compara tus decisiones con aprobarlo todo. Todo se guarda solo en el navegador y no se envía ninguna orden. La regla para acciones está **en prueba**: no tiene backtest con acciones.
- En cada ficha, **📉 Comparar con caídas históricas** (`GET /api/history/compare?symbol=`): fase del ciclo (Caída, Posible suelo, Recuperación, Alcista) con la próxima señal, un gráfico de líneas que compara la caída de hoy desde su máximo con la burbuja puntocom (Nasdaq), 2008, Covid y 2022 (S&P 500), Bitcoin 2018 y 2022 y la peor caída anterior de la misma acción, una tabla con profundidad, tiempo al fondo, recuperación y rebote, las historias de cada crisis y los titulares de ahora (Yahoo Finance). Las cifras salen de precios reales; las historias son un resumen fijo.
- **Velas: máximos y mínimos**: gráfico de velas diarias de los últimos ~6 meses con los máximos y mínimos importantes (el más alto o más bajo de 5 velas a cada lado) marcados HH / LH / HL / LL, veredicto de estructura (Alcista, Bajista, Comprimiéndose, Sin dirección) y el nivel clave que la rompería. Si la fase es «Posible suelo» y ya hay un mínimo más alto (HL), la página lo destaca.
- **Temporalidad** (`GET /api/plan?symbol=&tf=5m|15m|1h|4h|1d|1w&capital=`): botones 5m · 15m · 1H · 4H · 1D · 1S con el tipo de trading de cada uno. Cripto BTC, ETH y **SOL** desde Binance (LONG o SHORT, unidades fraccionadas); acciones desde Yahoo (5m/15m: últimos 60 días; 1H/4H: 2 años; 1S a partir de precios diarios). La ficha muestra las velas de esa temporalidad con HH/HL/LH/LL. BTC/ETH en 1D siguen usando la estrategia de tendencia validada; el resto es «en prueba». En fichas SHORT de cripto se puede registrar «Yo compraría igual (LONG)».
- **Consolidación**: en cada gráfico de velas, la IA detecta si las últimas 30 velas forman un rango estrecho (≤ 6 velas medias y volatilidad reciente baja) y su sesgo: alcista (triángulo ascendente o rango con pendiente al alza), bajista o lateral, con niveles de ruptura y objetivo (altura del rango). Se dibuja como un recuadro y se añade al comentario de la alerta.
- **Vista Trading Faro en el panel principal** (`frontend/montrose_panel.js`): mini-alertas de BTC, ETH y SOL en 15m/1H/4H/1D con consolidación, soporte y resistencia, y enlace «Abrir ficha completa» (`montrose.html?symbol=…&tf=…` abre la ficha ya analizada).
- **Soportes y resistencias**: en cada gráfico de velas, bandas rojas (resistencias) y verdes (soportes) donde los máximos/mínimos importantes se repitieron 2 o más veces (agrupados a menos de max(0,5 ATR, 0,8 %)), con número de toques y distancia al precio. La alerta usa esas zonas como TP1–TP3 (resistencias en LONG, soportes en SHORT), completando con 1R/2R/3R, y anota el soporte o resistencia más cercano junto al SL.
- **🔔 Alerta de trading** arriba de cada ficha (`frontend/trade_alert.js`): Activo, Estado (Por empezar / En proceso / Cancelada), Temporalidad (1D), Tipo (LONG / SHORT / SIN SEÑAL), Entrada (rango), SL, TP1 · TP2 · TP3 (1R, 2R, 3R) y Comentario, con la leyenda numerada al lado. El plan de 3 entradas tiene su propia alerta (E1 · E2 · E3, SL y objetivos de vuelta hacia el máximo).
- **Plan de 3 entradas y stop** (campo `ladder` de `/api/history/compare`, con `capital`): 1.ª entrada al precio de hoy, 2.ª en la caída media de las crisis que bajaron más que hoy, 3.ª en la más profunda, stop justo debajo; ajuste a soportes de las velas; reparto 30/30/40 y tamaño para que, con las 3 dentro y el stop tocado, la pérdida no pase del 1% del capital. Se puede guardar en papel y «Actualizar precios» marca qué entradas se activaron o si saltó el stop.
- **🛒 Yo compraría igual**: en fichas NO COMPRAR / ESPERAR puedes registrar tu propia compra en papel (con stop y objetivo) y el marcador la compara con la IA.

## Ejecutar localmente en macOS

Desde la raíz del repositorio, crea el entorno virtual (solo la primera vez) e instala las dependencias:

```sh
python3 -m venv .venv
./.venv/bin/python -m pip install -r requirements.txt
```

Arranca FastAPI desde `backend` usando ese mismo intérprete:

```sh
cd backend
../.venv/bin/python -m uvicorn main:app --reload --host 127.0.0.1 --port 8000
```

Abre:

```
http://127.0.0.1:8000/dashboard/
```

El frontend usa rutas relativas (`/api/...`) para comunicarse con la misma instancia de FastAPI. No abras `index.html` directamente con `file://`.

## Límite actual de integración PAPER

El panel de análisis es de solo lectura. Consultar una señal no abre ni cierra operaciones. El saldo del dashboard general permanece sin configurar porque `/api/dashboard` es un placeholder deliberado; la interfaz no inventa capital ni posiciones.

La API persistente `/api/paper/*` requiere un proveedor OIDC real configurado en el backend y un token Bearer válido. Esta interfaz todavía no implementa inicio de sesión OIDC ni gestión autenticada de cuentas PAPER. Consulta `docs/PAPER_API_OIDC_SETUP.md` para la configuración y las pruebas de aceptación de la API. La secuencia completa de aceptación de release está en `docs/PAPER_RELEASE_ACCEPTANCE.md`.

## Seguridad

- Solo modo PAPER.
- Sin credenciales de exchange, órdenes reales ni endpoints live.
- No introduzcas tokens, secretos ni claves privadas en el código del frontend.
