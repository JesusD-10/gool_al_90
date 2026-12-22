# Gool al 90

Web de análisis de fútbol con estadísticas, modelos de predicción y stake sugerido. Desde la carpeta del proyecto, en PowerShell:

```powershell
python -m pip install --target .deps -r requirements.txt
python -m pip install -r requirements-datos.txt
python generar.py --respaldo ..\sportsdata_db.20261208-completo.dump
python app.py
```

La web local abre en http://127.0.0.1:8090.

## Datos y modelos

### Competiciones y recuperación de agenda

La lista de seguimiento está en `competiciones.py`. Incluye la Conference League (848) y se combina con las ligas que ya envían los proveedores. La consulta de agenda de API-Football trae todas las competiciones del día. Cuando el presupuesto de detalle es limitado, el recolector atiende primero los partidos de prioridad 1. Los escudos y países de los equipos se conservan cuando los entrega el proveedor.

Para recuperar resultados con football-data.org, prueba el recorrido antes de ejecutar las consultas:

```powershell
python vivo.py rellenar --desde 2026-10-01 --hasta 2026-12-10 --presupuesto 30 --simular
python vivo.py rellenar --desde 2026-10-01 --hasta 2026-12-10 --presupuesto 30
python generar.py --respaldo ..\sportsdata_db.20261208-completo.dump
```

El relleno divide las fechas en intervalos inclusivos de hasta diez días por competición. El presupuesto predeterminado es de 30 llamadas por ejecución; la cadencia es como máximo de diez por minuto. Puedes repetir el comando para avanzar a los intervalos históricos pendientes. Escribe en `vivo.sqlite`. El último comando combina el respaldo y esa base propia y **reemplaza el catálogo de la web**. Para inspeccionar los resultados primero, añade `--salida privado/catalogo-revision.sqlite`.

En el plan de API-Football de este proyecto se consulta desde ayer hasta mañana. La Conference League carece de un identificador de football-data.org habilitado en el relleno. Los encuentros guardados se conservan y la cobertura futura crece con `python vivo.py actualizar`. Para recuperar fechas anteriores a esa ventana hace falta cobertura histórica de otro plan o proveedor.

Sportmonks queda como alternativa por evaluar. SportsData AI dispone de un cliente que pagina `fixtures/between/{inicio}/{fin}` y controla la cuota restante. Antes de integrarlo conviene confirmar la cobertura de la competición en la suscripción, mapear sus IDs de liga y equipo y probar un intervalo con un límite de páginas.

`generar.py` crea `catalogo.sqlite`, el archivo que leen la web y la API. Puede leer de dos fuentes:

- **PostgreSQL** del `.env` de la carpeta superior: `python generar.py`.
- **Un respaldo `pg_dump`**: `python generar.py --respaldo RUTA`. Si existe el archivo `.sha256`, verifica la firma antes de leer.

Opciones del generador:
- `--fecha AAAA-MM-DD` fija la fecha de corte. Por defecto se toma del nombre del respaldo, o es el día actual si se lee de PostgreSQL.
- `--salida RUTA` cambia dónde se escribe el catálogo.
- `--completar-con RUTA.dump` combina el histórico y la agenda de PostgreSQL con partidos y lecturas prepartido del respaldo firmado. PostgreSQL tiene preferencia al coincidir un partido o una predicción. Las cuotas se consolidan por casa y selección. El proceso vuelve a ajustar los modelos con el histórico y evalúa los pronósticos por orden de fecha.

Si falta el marcador de un encuentro pasado, el generador busca un resultado final en el histórico del respaldo. Exige la misma competición y edición, ambos clubes en el mismo orden y una fecha que coincida con un margen de un día. Solo incorpora coincidencias únicas. También recupera sus estadísticas disponibles para los análisis de fechas posteriores.

Tarda unos dos minutos. Al terminar imprime las métricas de cada modelo. La web toma el catálogo nuevo sin reiniciar.

Cada partido se analiza solo con información anterior a su fecha. Los modelos son:
- Elo;
- Poisson;
- Dixon-Coles;
- regresión logística;
- Bayes ingenuo;
- una red neuronal de apilamiento que sirve de referencia.

El 1X2 activo combina 95 % de logística y 5 % de Elo desde el corte de julio de 2026. Cada corte mensual usa el histórico anterior. Las publicaciones anteriores al inicio se conservan con su versión. Dixon-Coles da el marcador y los mercados derivados de goles. Dos logísticas directas estiman además más de 2,5 goles y ambos anotan. Los remates se modelan con Poisson, y los córners y tarjetas admiten sobredispersión estimada con el año anterior.

La ficha explica la selección, la cuota y la ventaja si está disponible. La confianza es baja y el stake máximo es de tres unidades. El ROI por mercado y las curvas de calibración se consultan en `/modelos`.

### Reproducir el entrenamiento

Para volver a consultar la cohorte histórica revisada en diciembre, ejecuta `python resultados_pendientes.py --antes-de 2026-12-19 --presupuesto 16` y regenera el catálogo. El límite de fecha es exclusivo. El script consulta football-data.org, comprueba su caché local y guarda en `vivo.sqlite` el resultado de la revisión por partido, fecha y equipos. Un aplazamiento conserva su estado de origen en `resultReview`. Un cambio de fecha permite revisar la nueva jornada por separado.

Desde la raíz, con NumPy instalado y el histórico SQLite firmado disponible, ejecuta el banco y las rondas. El informe indica los cortes y los resultados por familia. Para reproducir ROI y recuentos hay que usar la misma edición del catálogo.

```powershell
python -X utf8 experimentos/correr.py --exp todos
1..5 | ForEach-Object { python -X utf8 experimentos/rondas.py --ronda $_ --catalogo catalogo.sqlite }
1..5 | ForEach-Object { python -X utf8 experimentos/rondas.py --ronda $_ --confirmar --catalogo catalogo.sqlite }
python -X utf8 -m unittest
```

Las rondas 6 a 8 se reproducen con `python experimentos/rondas.py --ronda 6`, cambiando el número en cada ejecución. Las rondas 6 y 7 consultan el histórico PostgreSQL de solo lectura para reconstruir el estado previo de la agenda actual. La ronda 8 lee las cuotas del respaldo firmado más reciente y de PostgreSQL. También admite `--cuotas archivo.csv` con los campos definidos en `experimentos/aperturas.py`.

La ronda 8 también contrasta el ROI de la selección de la ficha con una mezcla congelada y umbral por liga, un filtro de discrepancia con cupo diario y la ejecución 1X2 en la misma casa de apertura.

El CSV recoge cada configuración, corte y muestra. Las cachés locales se guardan en `.qa-nube/experimentos/`. El generador conserva sus pesos por versión en `modelos_entrenados/`. En los 2.686 partidos reservados de abril a junio, la red y la combinación dieron log-loss 1,03656 y 1,03480, Brier 0,62283 y 0,62187, acierto 48,51 % y 48,36 %, y ECE 0,01306 y 0,00942. En el bloque de diciembre el log-loss pasó de 1,00678 a 1,00788. El [informe del ciclo](experimentos/INFORME.md) detalla ambas muestras y la cobertura de los mercados.

Usa `--confirmar` cuando haya nuevos resultados. Conserva las filas originales y evalúa los parámetros elegidos en el catálogo indicado. Para las políticas de selección, repite el recorrido quincenal con la información anterior a cada corte. Para reproducir exactamente la búsqueda inicial de cuotas, pasa al banco la copia del catálogo anterior mediante `--catalogo`.

## Páginas

- `/`: jornada en hora de Lima, buscador de equipos y filtros por liga, estado, favoritas del navegador y disponibilidad de pronóstico.
- `/partido/ID`: ficha con las pestañas Resumen, Análisis IA (incluye probabilidades), H2H, Forma, Estadísticas, Clasificación y Noticias.
- `/ligas`, `/liga/ID` y `/equipo/ID`: clasificación, resultados y próximos partidos. El selector de temporada abre el archivo de resultados completos y la posición y los promedios del equipo durante esa edición.
- `/modelos` muestra la versión, la calibración por deciles, la prueba temporal, la reconstrucción y las publicaciones verificadas antes del inicio.
- `/cuenta`: registro, inicio de sesión y suscripción Pro.

## API para apps móviles

El mismo servidor expone una API JSON en `/api/v1` para las apps Android e iOS, con inicio de sesión por token. Consulta [API.md](API.md).

## Operación

Configura `GOOL_TELEGRAM` con la URL HTTPS oficial del canal.

Durante el lanzamiento, todo el análisis es gratuito. Con `GOOL_PRO_PAGO=1`, el análisis de los modelos queda reservado para Pro: probabilidades, mercados, stake y explicación. La jornada, el H2H, la forma, las estadísticas, la clasificación y las noticias siguen siendo gratuitas.

El editor puede guardar una selección propia por partido:

```powershell
python app.py --seleccion ID_PARTIDO --mercado "Texto del mercado" --motivo "Análisis" --stake 2 --pro
```

El ID está en la dirección de la ficha. Omite `--pro` para las selecciones gratuitas.

Para activar las suscripciones:
1. Coloca el QR real en `privado/yape.png`.
2. Configura `GOOL_PRECIO` en soles y `GOOL_PRO_PAGO=1`.
3. Reinicia la aplicación.

El período configurado es de 30 días. Cada comprobante queda pendiente hasta que el administrador confirme el abono en Yape. Desde la carpeta del servidor:

```powershell
python app.py --pendientes
python app.py --captura ID_PAGO
python app.py --aprobar ID_PAGO
```

Para denegar una solicitud, usa `--rechazar ID_PAGO`.

Las cuentas, los comprobantes, las selecciones y la clave de sesión se guardan en `privado`. Para cambiar esa ubicación, configura `GOOL_DATA`; para usar otro catálogo, `GOOL_CATALOGO`.

El servidor solo publica archivos de `static`. En producción hacen falta almacenamiento persistente, HTTPS, `GOOL_HTTPS=1` y un proxy hacia el proceso local.

## Para agentes de IA

Consulta [AGENTS.md](AGENTS.md).

## Datos al día (API → vivo.sqlite → catálogo)

`sportsdata_db` solo se lee. Lo que llega de las API se guarda en nuestra base `vivo.sqlite` (no se sube a Git):

```powershell
python vivo.py actualizar --presupuesto 60   # agenda, resultados, estadísticas, eventos, alineaciones y cuotas
python vivo.py actualizar --simular          # muestra las llamadas sin hacerlas
python vivo.py estado                        # llamadas de hoy, partidos sin resultado o sin estadísticas
python actualizar_todo.py                    # vivo.py + generar.py + noticias.py, con registro en privado/actualizaciones.log
```

- **API-Football** (plan gratuito, comprobado el 10 de diciembre de 2026): 100 llamadas al día y 10 por minuto, solo partidos de ayer a mañana y un partido por consulta (`/fixtures?id=` trae estadísticas, eventos y alineaciones juntas). `vivo.py` pide la agenda de ayer, hoy y mañana, luego el detalle de cada partido terminado que falte y al final, como máximo, 3 consultas de cuotas por ejecución, cada una a más de 6 horas de la anterior para el mismo partido. El tope diario es el menor entre `API_FOOTBALL_DAILY_BUDGET`, `GOOL_AF_TOPE_DIARIO` (100 por defecto) y lo que informa la API, con una reserva de 5 llamadas.
- **football-data.org**: agenda y resultados de 3 días atrás a 7 adelante en una sola llamada.
- `generar.py` añade esos partidos a la agenda. Los resultados que solo llegaron por las API entran al histórico con su fecha real, así que el Elo, la forma, el H2H y la clasificación de los partidos siguientes los tienen en cuenta, nunca los de partidos anteriores. Con `vivo.sqlite`, la fecha de corte es hoy en hora de Lima y la web muestra «Actualizado hace X».
- El actualizador usa PostgreSQL si responde y puede completarlo con el respaldo verificado más reciente. Si falla la red, el catálogo se puede regenerar desde datos locales. Los plazos son de 10 minutos para datos en vivo, 20 para el catálogo y 30 para noticias. El registro indica el paso y su duración. Un fallo devuelve un código de salida distinto de cero y una segunda ejecución simultánea se omite. La web cambia de catálogo cuando termina la escritura.

Para programarlo cada 3 horas (no se crea solo), en PowerShell, con la ruta de tu Python:

```powershell
schtasks /Create /TN "Gool al 90 - actualizar" /SC HOURLY /MO 3 /TR "\"C:\Ruta\python.exe\" \"C:\Users\HP\Documents\APUESTA\analizador\gool-al-90\actualizar_todo.py\"" /F
```

## Actualizar las noticias en Windows

Instala NumPy con `python -m pip install -r requirements-datos.txt`. Desde la raíz puedes ejecutar los siguientes comandos.

```powershell
python clasificador_noticias.py --entrenar
python noticias.py --dias 3 --max-consultas 200
python noticias.py --revisar 10
python noticias.py --reclasificar --umbral 0.6
python -m unittest
```

El entrenamiento evalúa aproximadamente el 20 % de los titulares de `datos/noticias_semilla.csv` y muestra las matrices de confusión. Las 51 filas históricas de `datos/noticias_historicas.csv` aportan etiquetas débiles de relevancia y se usan solo para entrenar. Después ajusta ambos modelos con todos los ejemplos disponibles y escribe `datos/modelo_noticias.npz`. El colector puede usar directamente los pesos incluidos.

El colector busca en Google News RSS los clubes con un próximo partido hasta la fecha límite en hora de Lima. Consulta la edición peruana en español y añade la estadounidense en inglés para clubes de países no hispanohablantes. Cada búsqueda cuenta para el presupuesto y devuelve hasta diez artículos. Se piden noticias de los últimos 3 días (`--ventana-dias`) y primero de los equipos que juegan antes. La caché dura dos horas para equipos que juegan hoy o mañana y seis horas para el resto, por club e idioma y las peticiones se espacian al menos un segundo.

Cada asociación entre artículo y club conserva el rival y la competición. El filtro aplica vetos y una probabilidad mínima de relevancia (0,60 por defecto). El resumen extrae hasta dos frases de la descripción, con un máximo de 240 caracteres. La ficha muestra hasta 6 noticias por equipo publicadas antes del inicio: las de las 72 horas previas, de la más cercana a la más lejana (lesiones y sanciones primero dentro de la misma franja de 6 horas), y si hay menos de 3 amplía a 7 días. Cada tarjeta dice cuánto antes del partido se publicó.

`--revisar N` muestra hasta N aceptadas y N descartadas, con el motivo de cada decisión. `--reclasificar` reevalúa ambas listas en una transacción local, incluso si cambias el umbral. Para noticias de versiones anteriores, el colector reconstruye el contexto con el siguiente partido desde la fecha de obtención.

Para programarlo, abre **Programador de tareas → Crear tarea**. Elige la cuenta del servidor y un desencadenador diario con repetición cada seis horas. En **Iniciar un programa**, selecciona el ejecutable Python que usas para la web. En **Argumentos** escribe `noticias.py --dias 3 --max-consultas 200` y en **Iniciar en** introduce la ruta completa del repositorio. En **Configuración**, elige omitir la nueva instancia si la tarea ya está en ejecución. Consulta el historial de la tarea y el recuento del colector para verificar la primera ejecución.

### Revisión de noticias con Claude

Si el `.env` de la carpeta superior tiene `API_KEY_CLAUDE`, `noticias.py` pasa cada noticia aceptada por el modelo local a Claude Haiku 5.5, que confirma el club, la clasifica y la resume en español. `--max-ia N` limita las llamadas por ejecución (100 por defecto; `--max-ia 0` la desactiva). Cada revisión se guarda y no se vuelve a pagar.

## Espacios publicitarios

Toda página tiene tres espacios: una banda superior (728×90), una columna lateral (300×600, solo en pantallas de más de 1280 px) y una banda inferior (728×90). Los usuarios Pro no ven anuncios. Cada espacio se configura con variables de entorno:

| Variable | Uso |
|---|---|
| `GOOL_ADSENSE_CLIENT` | ID de editor de AdSense (`ca-pub-…`). Activa el script y `/ads.txt`. |
| `GOOL_AD_SLOT_SUPERIOR`, `GOOL_AD_SLOT_LATERAL`, `GOOL_AD_SLOT_INFERIOR` | ID de cada bloque de AdSense. |
| `GOOL_AD_SUPERIOR_IMG` y `GOOL_AD_SUPERIOR_URL` (igual con `LATERAL` e `INFERIOR`) | Patrocinador directo: imagen (`https://…` o `/static/…`) y enlace `https://`. Tiene prioridad sobre AdSense. |
| `GOOL_AD_CONTACTO` | Enlace «Anuncia en Gool al 90» de los espacios vacíos (por ejemplo, `https://t.me/…` o `mailto:…`). |
| `GOOL_ANUNCIOS=0` | Oculta todos los espacios. |
