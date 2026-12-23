# AI Trader con Docker en tu computadora

Con Docker, AI Trader **arranca solo** cuando enciendes la computadora. Ya no necesitas la Terminal cada día. Las alertas de Discord se revisan mientras la computadora esté encendida.

> Solo PAPER: AI Trader nunca envía órdenes a ningún exchange ni bróker.

## 1. Primera vez (unos 10 minutos)

1. Abre **Docker Desktop** y espera a que diga que está funcionando (la ballena arriba, sin moverse).
2. En Docker Desktop: **Settings → General →** activa **«Start Docker Desktop when you sign in to your computer»**. Así arranca solo.
3. Abre la **Terminal** y entra en la carpeta del proyecto:

   ```sh
   cd ~/ai-trader
   git pull
   ```

4. Crea tu archivo de ajustes y pon una contraseña:

   ```sh
   cp .env.example .env
   open -e .env
   ```

   Se abre en TextEdit. En la línea `AI_TRADER_PASSWORD=` escribe una contraseña de al menos 8 caracteres, por ejemplo `AI_TRADER_PASSWORD=MiClaveLarga2027`. Guarda (Cmd + S) y cierra. Este archivo nunca se sube a GitHub.

5. Arranca AI Trader dentro de Docker:

   ```sh
   docker compose up -d --build
   ```

   La primera vez tarda unos minutos. Las siguientes es casi inmediato.

6. Abre **http://localhost:8000/dashboard/**. El navegador te pide usuario y contraseña: usuario `trader` y la contraseña que pusiste en el paso 4.

7. Si antes ya tenías AI Trader en la Terminal con `uvicorn`, ciérralo (Ctrl + C). Los dos usan el puerto 8000 y no pueden funcionar a la vez.

## 2. Que el Mac no se duerma

Si la computadora entra en reposo, AI Trader se para y las alertas también.

- **Ajustes del Sistema → Batería → Opciones →** activa **«Evitar el reposo automático con el adaptador de corriente cuando la pantalla esté apagada»** (en un Mac de mesa: **Ajustes del Sistema → Energía**).
- La pantalla sí se puede apagar. En un portátil, déjalo enchufado y **no cierres la tapa** (al cerrarla se duerme).

## 3. Día a día

- **Nada que hacer:** al encender la computadora, Docker arranca AI Trader solo.
- **Actualizar** cuando haya cambios nuevos:

  ```sh
  cd ~/ai-trader
  git pull
  docker compose up -d --build
  ```

- **Ver si está funcionando:** en Docker Desktop, en **Containers**, `ai-trader` debe estar en verde.
- **Apagarlo:** `docker compose down` (o el botón de parar en Docker Desktop).
- **Tus alertas y tu Discord** se guardan en la carpeta `data` del proyecto. No se pierden al actualizar.

## 4. Abrirlo desde el móvil (opcional, con Tailscale)

Tailscale es una app gratuita que une tu móvil y tu computadora en una red privada solo tuya. Así abres AI Trader desde cualquier sitio, aunque no estés en casa. Nadie más puede verlo.

1. Instala **Tailscale** en la computadora (tailscale.com/download) y en el móvil (App Store o Google Play).
2. Entra en las dos con **la misma cuenta** (por ejemplo, tu Google).
3. En la Terminal de la computadora:

   ```sh
   tailscale serve --bg 8000
   ```

   Aparece una dirección parecida a `https://tu-mac.tu-red.ts.net`. Si dice que no encuentra `tailscale`, en la app de Tailscale del Mac busca la opción para instalar la herramienta de línea de comandos (CLI) y vuelve a probar.

4. En el móvil, con Tailscale encendido, abre esa dirección y añade `/dashboard/` al final. Te pide el usuario `trader` y tu contraseña.

Consejo: en el móvil, «Añadir a pantalla de inicio» desde el navegador. Así lo tienes como una app.

## Si algo falla

- **«port is already allocated»**: hay otro AI Trader funcionando en el puerto 8000. Ciérralo (Ctrl + C en su Terminal) y vuelve a ejecutar `docker compose up -d`.
- **Ver los mensajes del programa:** `docker compose logs --tail 50`.
- **Olvidé la contraseña:** cámbiala en `.env` y ejecuta `docker compose up -d`.
