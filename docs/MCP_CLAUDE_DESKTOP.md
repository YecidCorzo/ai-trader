# MCP local: tu AI Trader dentro de Claude Desktop

Con este «cable» (servidor MCP), Claude Desktop en tu Mac puede consultar tu AI Trader mientras hablas con él. Por ejemplo:

- «¿Qué dice mi AI Trader de SOL en 4H?»
- «Estoy en LONG de SOL desde 62,63 con SL en 60,50 en 1H. ¿Qué hago?»
- «¿La estrategia validada de BTC está en LONG o en SHORT?»

## Qué puede hacer (y qué no)

| Herramienta | Qué te da |
|---|---|
| `plan_trading` | La ficha de Trading Faro: decisión, motivos, entrada, SL a 2 ATR, TP y tamaño con riesgo del 1 % |
| `estrategia_validada` | LONG o SHORT de BTC/ETH en 1D y el cierre que lo haría cambiar |
| `estructura_mercado` | HH/HL/LH/LL, soportes y resistencias, consolidación |
| `comparar_crisis` | La caída actual frente a 2000, 2008, 2020, 2022…, la fase del ciclo y el plan de 3 entradas |
| `buscar_accion` | El ticker de una empresa por su nombre |
| `revisar_posicion` | «Mi posición abierta»: mantener, proteger, asegurar o cerrar |

- **Solo lectura y solo PAPER.** No hay ninguna herramienta que envíe, cambie o cancele órdenes, y no usa claves de ningún exchange.
- **Solo en tu Mac.** Claude Desktop arranca el servidor en tu ordenador y habla con él directamente. No se abre nada a internet.
- **No hace falta arrancar el dashboard.** El servidor usa los mismos cálculos por dentro.
- **El Mac tiene que estar encendido y Claude Desktop abierto.** No funciona desde el iPhone ni desde claude.ai.
- **No ve tu marcador «Tú vs. la IA»**, porque se guarda en tu navegador.

## Cómo activarlo (una sola vez)

1. **Actualiza el proyecto e instala lo nuevo.** En la Terminal:

   ```bash
   cd ~/Projects/ai-trader
   source .venv/bin/activate
   git pull
   pip install -r requirements.txt
   ```

2. **Copia la ruta de tu carpeta.** En la misma Terminal escribe `pwd`. Saldrá algo como `/Users/tu-nombre/Projects/ai-trader`.

3. **Abre la configuración de Claude Desktop.** En Claude Desktop, busca en los ajustes la sección de desarrollador y la opción para editar la configuración. Se abre el archivo `claude_desktop_config.json`, que está en `~/Library/Application Support/Claude/`.

4. **Pega esto,** cambiando `/Users/tu-nombre/Projects/ai-trader` por la ruta del paso 2 en los dos sitios:

   ```json
   {
     "mcpServers": {
       "ai-trader": {
         "command": "/Users/tu-nombre/Projects/ai-trader/.venv/bin/python",
         "args": ["/Users/tu-nombre/Projects/ai-trader/backend/mcp_server.py"]
       }
     }
   }
   ```

   Si el archivo ya tenía otros servidores dentro de `"mcpServers"`, añade solo el bloque `"ai-trader": { ... }` separado con una coma.

5. **Cierra Claude Desktop del todo (⌘Q) y ábrelo otra vez.** En un chat nuevo deberían aparecer las herramientas de `ai-trader`. La primera vez que Claude use una, te pedirá permiso.

## Si algo falla

- **No aparecen las herramientas:** revisa que las dos rutas del paso 4 son correctas y que el JSON no tiene comas de más. Reinicia Claude Desktop.
- **Error «No module named mcp»:** te faltó `pip install -r requirements.txt` con el entorno `.venv` activado (paso 1).
- **Errores como «Datos de Binance no disponibles», «Velas no disponibles» o «Datos de acciones no disponibles»:** Binance o Yahoo no responden, o no hay internet. Prueba en unos minutos.

Recuerda: lo que diga Claude con estos datos no es una recomendación de inversión. La decisión, y mover tu SL en el exchange, siguen siendo cosa tuya.
