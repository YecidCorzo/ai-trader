# Lab Cuantitativo · Fase 1: detector de régimen

Página separada (`/dashboard/cuantico.html`, icono de tres nodos en la barra izquierda) y ruta de solo lectura `GET /api/quant/regime?symbol=BTCUSDT|ETHUSDT|SOLUSDT`. Solo PAPER y experimental: no abre operaciones ni cambia ninguna otra página o estrategia.

## Qué hace

1. Descarga hasta 3000 velas diarias cerradas de Binance (spot).
2. Calcula dos pistas por día: el retorno logarítmico de 20 días y el logaritmo de la volatilidad realizada de 20 días.
3. Ajusta un modelo oculto de Markov gaussiano de 3 estados (covarianza diagonal, Baum-Welch determinista, Python puro) con las pistas estandarizadas.
4. Nombra los estados por su retorno medio de 20 días: `alcista`, `lateral`, `bajista`.
5. Calcula para cada día la probabilidad **filtrada** (algoritmo forward): solo usa datos hasta ese día.
6. Si ninguna fase llega al 60 %, el día es `incierto`.

Lo que permitiría el régimen: `alcista` → LONG, `bajista` → SHORT, `lateral` o `incierto` → NO OPERAR.

## Prueba con datos no vistos

- El modelo de prueba se entrena con todo menos los últimos 365 días.
- En esos 365 días se comparan, con 0,1 % de comisión por lado: comprar y mantener, el filtro de régimen y su **inverso** (control de calidad).
- Si el inverso iguala o supera al filtro, el régimen no tiene ventaja.
- Mercados con menos de 500 días de entrenamiento (SOL al principio) no tienen prueba.

## Puerta para pasar a la fase 2

Las fases deben tener sentido en las crisis pasadas (tabla de la página) y el filtro debe superar a su inverso en el año no visto. Un solo año no basta: la fase 3 añade walk-forward y Sharpe deflactado.

## Límites

- La fase llega con retraso: usa 20 días de historia.
- Las estadísticas por fase y la tabla de crisis son descriptivas (modelo con toda la historia).
- No es una recomendación de inversión.
