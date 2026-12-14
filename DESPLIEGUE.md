# Publicar Gool al 90 en Ubuntu

1. Crea un VPS con Ubuntu 24.04, acceso SSH por clave y almacenamiento persistente. Abre los puertos TCP 80 y 443 y conserva el acceso a SSH. El generador y la web comparten memoria durante las actualizaciones.
2. En la gestión DNS de Spaceship, crea un registro A para `@` y otro para `www` con la IPv4 pública del servidor. Añade AAAA a ambos nombres solo si el servidor recibe tráfico por esa IPv6. Caddy solicitará los certificados cuando los nombres resuelvan al VPS.
3. Conéctate por SSH y prepara Docker Compose.

   ```sh
   sudo apt update
   sudo apt install -y docker.io docker-compose-v2 git
   sudo systemctl enable --now docker
   sudo docker compose version
   ```

4. Clona el proyecto y prepara los directorios. Los procesos de aplicación usan el UID 10001.

   ```sh
   git clone https://github.com/JesusD-10/gool_al_90.git
   cd gool_al_90
   mkdir -p persistencia/privado
   cp .env.produccion.example .env.produccion
   chmod 600 .env.produccion
   ```

5. En tu equipo, exporta los datos con `python exportar_historico.py --respaldo RUTA.dump`. Transfiere el histórico y la suma que genera. Si has preparado las variables de producción localmente, copia ese archivo al servidor. Sustituye USUARIO y SERVIDOR en estos comandos.

   ```sh
   scp historico.sqlite historico.sqlite.sha256 USUARIO@SERVIDOR:gool_al_90/persistencia/
   scp .env.produccion USUARIO@SERVIDOR:gool_al_90/.env.produccion
   ```

   En el VPS, completa los campos que correspondan en `.env.produccion`. Para migrar usuarios existentes, usa una copia consistente de `privado/` y `vivo.sqlite` obtenida con el procedimiento de respaldo. El histórico por sí solo permite un arranque nuevo. El directorio compartido contiene también catálogo, noticias y pesos mensuales. Montar el directorio permite reemplazar el catálogo atómicamente.

6. En el VPS, desde el repositorio, comprueba la suma y genera el primer catálogo antes de abrir la web.

   ```sh
   (cd persistencia && sha256sum -c historico.sqlite.sha256)
   sudo chown -R 10001:10001 persistencia
   sudo chmod 700 persistencia/privado
   sudo docker compose config --quiet
   sudo docker compose build
   sudo docker compose run --rm actualizador python generar.py --historico /datos/historico.sqlite
   sudo docker compose up -d
   ```

7. Visita `https://gool-al-90.online/salud`. Espera HTTP 200 y `ok: true`. Un 503 indica que el catálogo falta o supera las 12 horas. Comprueba también la redirección desde www y el inicio de sesión por HTTPS.
8. Comprueba los procesos y consulta sus registros.

   ```sh
   sudo docker compose ps
   sudo docker compose logs --tail 100 web actualizador caddy
   ```

9. Para instalar una actualización, ejecuta `git pull --ff-only` y `sudo docker compose up -d --build`. Conserva `persistencia/`, los volúmenes de Caddy y el archivo de variables.
10. Para programar la copia diaria abre `sudo crontab -e`. Sustituye la ruta absoluta del repositorio en esta entrada.

    ```cron
    10 3 * * * cd /ruta/gool_al_90 && /usr/bin/docker compose exec -T actualizador sh /app/respaldar.sh
    ```

    La copia de cada día se publica al terminar en `persistencia/respaldos/AAAA-MM-DD/` y conserva siete días. Copia también estos respaldos fuera del VPS. Para recuperar una fecha, detén ambos procesos, aparta los datos actuales en un directorio nuevo y restaura todo el conjunto. Ejecuta estos comandos como administrador desde el repositorio, indicando una fecha existente.

    ```sh
    set -eu
    copia=persistencia/respaldos/AAAA-MM-DD
    test -s "$copia/vivo.sqlite" && test -d "$copia/privado"
    docker compose stop actualizador web
    anterior=$(mktemp -d persistencia/antes-de-restaurar.XXXXXXXX)
    mv persistencia/privado "$anterior/"
    for f in persistencia/vivo.sqlite*; do [ ! -e "$f" ] || mv "$f" "$anterior/"; done
    cp -a "$copia/privado" "$copia/vivo.sqlite" persistencia/
    chown -R 10001:10001 persistencia/privado persistencia/vivo.sqlite
    docker compose run --rm actualizador python generar.py --historico /datos/historico.sqlite
    docker compose up -d
    ```

## Antes de pedir AdSense

Verifica el dominio propio con HTTPS, las páginas de contacto, privacidad, términos y juego responsable. Completa los datos marcados para revisión del titular y publica contenido original suficiente. Configura los identificadores de AdSense y abre `/ads.txt` para cotejar el editor con tu cuenta. Comprueba el aviso de consentimiento en una sesión nueva.

Google restringe la publicidad relacionada con apuestas. La aprobación depende de su revisión. Si rechaza el sitio, los espacios propios admiten patrocinios directos de operadores autorizados por MINCETUR y enlaces de afiliados identificados como publicidad.
