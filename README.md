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

`generar.py` crea `catalogo.sqlite`, el archivo que leen la web y la API. Puede leer de dos fuentes:

- **PostgreSQL** del `.env` de la carpeta superior: `python generar.py`.
- **Un respaldo `pg_dump`**: `python generar.py --respaldo RUTA`. Si existe el archivo `.sha256`, verifica la firma antes de leer.

Opciones del generador:
- `--fecha AAAA-MM-DD` fija la fecha de corte. Por defecto se toma del nombre del respaldo, o es el día actual si se lee de PostgreSQL.
- `--salida RUTA` cambia dónde se escribe el catálogo.

Tarda unos dos minutos. Al terminar imprime las métricas de cada modelo. La web toma el catálogo nuevo sin reiniciar.

Cada partido se analiza solo con información anterior a su fecha. Los modelos son:
- Elo;
- Poisson;
- Dixon-Coles;
- regresión logística;
- Bayes ingenuo;
- una red neuronal que los combina y da la probabilidad final.

Los mercados de goles, marcador exacto, ambos anotan, remates, remates al arco, córners y tarjetas salen de Dixon-Coles y de modelos de Poisson. Cuando hay cuotas prepartido, cada ficha muestra la ventaja de cada selección y el stake usa la de mayor ventaja. La metodología y el rendimiento, incluido cuánto habrían ganado o perdido esas selecciones, se ven en `/modelos`.

## Páginas

- `/`: jornada por fecha, con filtros por liga, estado y equipo.
- `/partido/ID`: ficha con las pestañas Resumen, Análisis IA (incluye probabilidades), H2H, Forma, Estadísticas, Clasificación y Noticias.
- `/ligas`, `/liga/ID` y `/equipo/ID`: clasificación, resultados y próximos partidos. El selector de temporada abre el archivo de resultados completos y la posición y los promedios del equipo durante esa edición.
- `/modelos`: metodología y métricas de validación y en vivo.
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

El colector busca en Google News RSS los clubes con un próximo partido hasta la fecha límite en hora de Lima. Consulta la edición peruana en español y añade la estadounidense en inglés para clubes de países no hispanohablantes. Cada búsqueda cuenta para el presupuesto y devuelve hasta diez artículos. La caché dura seis horas por club e idioma y las peticiones se espacian al menos un segundo.

Cada asociación entre artículo y club conserva el rival y la competición. El filtro aplica vetos y una probabilidad mínima de relevancia (0,60 por defecto). El resumen extrae hasta dos frases de la descripción, con un máximo de 240 caracteres. La ficha muestra las noticias publicadas antes del inicio.

`--revisar N` muestra hasta N aceptadas y N descartadas, con el motivo de cada decisión. `--reclasificar` reevalúa ambas listas en una transacción local, incluso si cambias el umbral. Para noticias de versiones anteriores, el colector reconstruye el contexto con el siguiente partido desde la fecha de obtención.

Para programarlo, abre **Programador de tareas → Crear tarea**. Elige la cuenta del servidor y un desencadenador diario con repetición cada seis horas. En **Iniciar un programa**, selecciona el ejecutable Python que usas para la web. En **Argumentos** escribe `noticias.py --dias 3 --max-consultas 200` y en **Iniciar en** introduce la ruta completa del repositorio. En **Configuración**, elige omitir la nueva instancia si la tarea ya está en ejecución. Consulta el historial de la tarea y el recuento del colector para verificar la primera ejecución.

### Revisión de noticias con Claude

Si el `.env` de la carpeta superior tiene `API_KEY_CLAUDE`, `noticias.py` pasa cada noticia aceptada por el modelo local a Claude Haiku 5.5, que confirma el club, la clasifica y la resume en español. `--max-ia N` limita las llamadas por ejecución (100 por defecto; `--max-ia 0` la desactiva). Cada revisión se guarda y no se vuelve a pagar.
