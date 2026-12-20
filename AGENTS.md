# Gool al 90 · Guía para agentes (Codex, Claude Code y otros)

Este archivo es el contexto compartido del proyecto. Léelo antes de cambiar nada y actualízalo cuando cambie algo de lo que describe. Claude Code lo carga desde `CLAUDE.md`.

## Qué es

Gool al 90 es una web de análisis de fútbol para apuestas, con estilo Flashscore/Sofascore: jornada por fecha, ligas, equipos y una ficha de partido con varias pestañas. Las pestañas cubren el resumen, el análisis IA con probabilidades, el H2H, la forma, las estadísticas, la clasificación y las noticias.

- Tiene cuentas de usuario y una suscripción Pro pagada con Yape (captura del pago y revisión manual).
- Tiene un canal de Telegram gratuito.
- Más adelante tendrá apps Android e iOS en Flutter, que consumirán la API `/api/v1`.

- Público: Perú. Idioma de la interfaz: español. Hora de Lima (UTC-5, sin horario de verano).
- Marca: **Gool al 90**, con suscripción **Gool al 90 Pro**. Dominio elegido: `gool-al-90.online`, que se comprará en Spaceship (ver `../dominio.txt`).
- Repositorio: https://github.com/JesusD-10/gool_al_90 (rama `main`). La raíz del repositorio es esta carpeta.

## Estructura

| Archivo | Función |
|---|---|
| `generar.py` | Lee PostgreSQL (`.env`) o un `pg_dump`, enlaza la agenda con el histórico, calcula características sin información futura, entrena los modelos y escribe `catalogo.sqlite`. |
| `modelos.py` | Modelos en numpy: logística multinomial, Bayes gaussiano, Poisson, Dixon-Coles, red neuronal (MLP) y métricas. |
| `catalogo.py` | Lectura del catálogo en modo solo lectura. Lo usan la web y la API. |
| `nucleo.py` | Cuentas, pagos, sesiones con token, selecciones del analista y reglas Pro. |
| `app.py` | Web Flask y comandos de administración (`--seleccion`, `--pendientes`, `--aprobar`…). |
| `api.py` | API JSON v1 para las apps (documentada en `API.md`). |
| `conexion.py` / `datos.py` | Acceso de solo lectura a PostgreSQL (`psql`) y a un respaldo (`pg_restore`). |
| `templates/`, `static/estilo.css` | Interfaz: Jinja2 y CSS propio, sin frameworks. |
| `templates/_anuncio.html` y `app.anuncios()` | Espacios publicitarios superior, lateral e inferior (AdSense, patrocinador directo o recuadro «Tu marca aquí»). Los Pro no ven anuncios. Variables en `README.md`. |
| `vivo.py` / `vivo.sqlite` | Recolector con presupuesto de API-Football y football-data.org: agenda, resultados, estadísticas, eventos, alineaciones y cuotas en nuestra base `vivo.sqlite` (no va a Git). `python vivo.py estado` resume el día. |
| `actualizar_todo.py` | Orquestador: `vivo.py` → `generar.py` (PostgreSQL o respaldo válido, más `vivo.sqlite`) → `noticias.py`. Registra en `privado/actualizaciones.log`. |
| `noticias.py` / `noticias.sqlite` | Colector gratuito de Google News RSS en español e inglés (últimos 3 días), primero los equipos que juegan antes, con caché de 2 h para los que juegan hoy o mañana y de 6 h para el resto, y auditoría local por asociación. |
| `clasificador_noticias.py` / `datos/` | Filtro de relevancia y tipo en NumPy, semillas bilingües, titulares históricos y pesos versionables. El resumen es extractivo. |
| `revisor_claude.py` | Segundo filtro con Claude Haiku 5.5 (`claude-haiku-5-5`, clave `API_KEY_CLAUDE` del `.env`): confirma el club, corrige el tipo y escribe el resumen de lo que aceptó el modelo local. Tope `--max-ia` (100 por defecto) y caché en `noticias.sqlite` (`revision_claude`). Sin clave, se usa solo el modelo local. |
| `privado/` | Base de cuentas, comprobantes y clave de sesión. **Nunca se sube a Git.** |
| `catalogo.sqlite` | Archivo generado (32,7 MB en el respaldo del 8 de diciembre). **No se sube a Git**: se regenera. |

Fuera del repositorio, en la carpeta superior `analizador/`, están el `.env` con las credenciales, el respaldo `sportsdata_db.AAAAMMDD-completo.dump` con su `.sha256` y `dominio.txt`.

## Cómo se ejecuta

```powershell
python -m pip install --target .deps -r requirements.txt   # web: Flask, waitress, Pillow
python -m pip install -r requirements-datos.txt            # generador: numpy
python generar.py --respaldo ..\sportsdata_db.20261208-completo.dump   # o sin argumentos: PostgreSQL del .env
python app.py                                              # http://127.0.0.1:8090
```

## Datos

- `competiciones.py` define las 31 competiciones de seguimiento y sus prioridades. Los 23 IDs con `verificado=True` tienen correspondencia en los mapeos de API-Football del respaldo del 8 de diciembre. Los otros ocho requieren confirmación del proveedor. La lista se une a la agenda para formar `meta.providerLeagues`.
- `vivo.py rellenar` recupera por competición y fecha de football-data.org y anota los intervalos procesados en `vivo.sqlite`. Simulación, límites y recuperación se describen en `README.md`. Los datos nuevos pertenecen a esta aplicación; `sportsdata_db` solo se lee.
- `actualizar_todo.py` usa `generar.py --completar-con` cuando dispone tanto de PostgreSQL como de una copia firmada. Esto conserva lecturas históricas de cuotas y predicciones en la siguiente actualización. Los parámetros de imputación se ajustan en el tramo base y la evaluación del ensamble empieza en un día completo.
- Al importar se reutiliza la identidad histórica por mapeo o por competición equivalente. Las ligas sin correspondencia reciben un ID estable derivado del proveedor; también se crean equipos y temporadas nuevas. Las identidades sintéticas de club distinguen proveedor e ID. Las predicciones requieren ocho partidos previos de cada club sintético. Las copas respetan el país del equipo cuando se conoce.

- La base de origen es `sportsdata_db`, el PostgreSQL 18 del otro proyecto (SportsData AI). Tiene dos esquemas: `football_history` (184.000 partidos desde 2005, `team_match_stats`, `standings`, `team_news`, logos, alias) y `public` (agenda operativa `operational_fixtures`, predicciones archivadas y cuotas `operational_odds_snapshots`).
- **Solo se lee.** Las conexiones usan `default_transaction_read_only=on`. No escribas en esa base. Lo que traemos de las API va a **`vivo.sqlite`, que es nuestra**.
- `generar.py` suma `vivo.sqlite`: añade sus partidos a la agenda y mete al histórico, con su fecha real, los resultados que solo llegaron por las API (`vivo_al_historico`). La ficha toma de ahí `postMatchStats`, `events` y `lineups`. Con `vivo.sqlite`, la fecha de corte es hoy (Lima).
- Plan gratuito de API-Football (comprobado el 10 de diciembre): 100 llamadas al día, 10 por minuto, solo fechas de ayer a mañana, sin el parámetro `ids` (un partido por llamada). El `.env` dice `API_FOOTBALL_DAILY_BUDGET=70000`, que no es real: `vivo.py` usa el menor entre ese valor, `GOOL_AF_TOPE_DIARIO` (100) y la cabecera de la API.
- Los nombres de equipo de la agenda se enlazan con el histórico en este orden: mapeo del proveedor, alias exacto, `EQUIVALENCIAS` (lista manual en `generar.py`), parecido entre los rivales recientes del otro equipo, el mismo nombre ya resuelto en otro partido y, por último, parecido entre los equipos del país de la liga. Si aparece un equipo mal enlazado, añádelo a `EQUIVALENCIAS`.
- Un partido puede llegar desde varios proveedores. El generador fusiona sus IDs en la tabla `alias` y la web redirige los antiguos. Si la ficha principal ya tenía un pronóstico publicado, conserva ese registro. Cuando solo hay publicaciones de alias, se toma la más antigua.
- La base local puede estar más atrasada que el último respaldo. Usa la fuente más reciente y dilo en el resumen.

## Reglas que no se rompen

1. **Sin fuga de datos.** La forma, el H2H, los promedios, la clasificación y el Elo usan días anteriores al partido. Noticias y cuotas requieren una observación anterior al inicio. Cada bloque mensual entrena con partidos anteriores al primer día del bloque. Los eventos, el marcador y las estadísticas reales del encuentro se muestran aparte. Los pronósticos publicados antes del inicio conservan sus probabilidades y versión.
2. **Secretos.** Las claves de `.env` (PostgreSQL, API-Football, The Odds API, Sportmonks, football-data, Telegram, OpenAI) se usan solo en el servidor. Nunca se imprimen, se registran en logs ni se suben a Git. Lo mismo vale para `privado/`.
3. **Identidad visual negra y roja.** Fondo negro `#0a0a0b`, paneles `#141416`, acento rojo `#e10600` o `#ff2b20`, texto claro. Las probabilidades siempre llevan porcentaje y etiqueta, sin depender solo del color.
4. **Contenido Pro.** Con `GOOL_PRO_PAGO=1`, el análisis de los modelos queda solo para Pro: probabilidades, red neuronal, mercados, stake y explicación. Lo gratuito es la jornada, el H2H, la forma, las estadísticas, la clasificación y las noticias. Sin esa variable, todo es gratuito (fase de lanzamiento). La regla vive en `nucleo.analisis_visible`.
5. **Honestidad.** Las probabilidades son estimaciones. En `/modelos` se distinguen la validación temporal y la reconstrucción sobre partidos terminados del catálogo. La clave histórica `live` de la API identifica esta segunda muestra.
6. Las API externas de pago (API-Football, The Odds API, Sportmonks) tienen cuota. No las llames en bucle ni sin un presupuesto definido.

## Modelos

Hay cinco modelos base y una red que combina sus predicciones:
- Elo con localía;
- Poisson por ataque y defensa (medias móviles);
- Dixon-Coles (rho ajustado por máxima verosimilitud);
- regresión logística multinomial;
- Bayes ingenuo gaussiano;
- red neuronal de apilamiento (MLP 16-8 con parada temprana), conservada para comparar con el ensamble.

Desde el corte de julio de 2026, el pronóstico 1X2 combina 95 % de logística y 5 % de Elo. Las publicaciones anteriores conservan el modelo original. El banco temporal, las configuraciones y las decisiones de las rondas están en `experimentos/`.

Además se muestran, sin entrar en la red, el mercado (cuotas sin margen) y el modelo operativo archivado de SportsData.

Los mercados secundarios se calculan así:
- La matriz de Dixon-Coles estima marcadores, goles y ambos anotan. La ficha añade dos logísticas directas para más de 2,5 goles y ambos anotan, ajustadas con los 365 días anteriores.
- Para córners y tarjetas se estima la dispersión del último año y se usa binomial negativa si es positiva. Los remates y remates al arco usan Poisson.

El stake sale de un cuarto de Kelly sobre la selección con más ventaja (entre 3 % y 35 %) frente a la mejor cuota prepartido. Las cuotas cubren 1X2 (`operational_odds_snapshots`) y goles, ambos anotan, córners y tarjetas (`api_football_odds`, enlazada por `af-<fixture>`). Si no hay ventaja, es un stake de confianza de 1 a 3.

En el catálogo del 8 de diciembre, esas selecciones con ventaja **no han rendido**: entre −4,5 % y −6,3 % por unidad en 1X2, goles, ambos anotan y tarjetas, y +1,9 % en córners (314 selecciones, dentro del ruido). `/modelos` lo muestra (`meta.models.valueBets`). No presentes la ventaja como dinero seguro. Por eso el stake de Kelly tiene un tope de 3 unidades (`STAKE_MAX` en `generar.py`); el stake de confianza también va de 1 a 3. Súbelo solo si `valueBets` muestra rendimiento positivo con varios meses de partidos.

## Cómo trabajamos entre agentes

- Antes de editar, revisa `git status` y `git log -5`. Otro agente pudo dejar cambios.
- Haz commits pequeños con un mensaje en español que explique qué cambia y por qué. No reescribas la historia de `main`.
- Si cambias una regla de negocio, hazlo en `nucleo.py` o `catalogo.py` y comprueba la web y la API.
- Al cambiar `generar.py`, regenera el catálogo y revisa las métricas que imprime.
- Para probar sin tocar las cuentas reales, usa `GOOL_DATA` con una carpeta temporal.
- Actualiza este archivo, `README.md` y `API.md` cuando cambien.

## Catálogo con corte al 18 de diciembre de 2026

La revisión posterior investigó los 95 partidos anteriores al 19 sin marcador completo. Se recuperó Viborg 2–0 Sønderjyske del respaldo firmado. Los otros 94 figuran como `unavailable` y conservan sus goles sin completar. La próxima actualización aplica el marcador real cuando esté disponible. La auditoría vive en `vivo.sqlite.revision_resultados`, separada de los estados originales de los proveedores.

PostgreSQL de solo lectura, el respaldo verificado del 14 y `vivo.sqlite` reúnen 1.804 partidos de 27 ligas y 489 equipos. Hay 1.317 resultados hasta el 14 de diciembre, 782 fichas terminadas con estadísticas y 85 partidos anteriores al corte sin marcador. El bloque de diciembre registró 51,50 % de acierto, 1,00788 de log-loss y 0,60161 de Brier en 2.775 partidos. La reconstrucción dio 51,76 %, 1,00334 y 0,59743 en 1.306. Siete publicaciones prepartido tenían resultado. La agenda externa quedó pendiente por falta de conexión.

El actualizador admite una ejecución a la vez y registra inicio, límite, resultado y duración de cada paso. El colector respeta 100 llamadas diarias de API-Football y espacia las consultas a cada proveedor. Las pausas se hacen fuera de la transacción de SQLite.

## Catálogo del 12 de diciembre de 2026

Se combinaron PostgreSQL, el respaldo firmado del 8 de diciembre y la base local `vivo.sqlite`. La agenda reúne 1.737 partidos de 25 competiciones y 450 equipos. Todos tienen ambos clubes y la competición identificados. Hay 1.221 marcadores finales, incluidos 94 recuperados del histórico del respaldo. Quedan 90 partidos pasados en estado pendiente y 11 encuentros con historial insuficiente para publicar pronóstico.

Los modelos base usaron 133.994 partidos. La red final se ajustó con otros 13.411 después de medir su rendimiento en los últimos 2.712 de ese período. Su acierto 1X2 fue del 48,6 % en la prueba temporal y del 52,9 % en la reconstrucción de 1.213 partidos terminados del catálogo. Se validaron la integridad de SQLite, las fichas, los alias y el acceso gratuito y Pro.

## Estado anterior (10 de diciembre de 2026)

**Hecho**
- Web en negro y rojo con jornada, ligas, equipos, ficha de 7 pestañas y página de modelos.
- Cuentas y Pro con Yape.
- API v1 con tokens.
- Catálogo generado desde el respaldo del 8 de diciembre: 1.556 partidos, todos con ambos equipos enlazados y analizados; 22 ligas y 323 equipos.
- El catálogo incluye nombres y alias históricos en `equipos.datos.names`. Las noticias RSS se evalúan con el rival y la competición del próximo partido. `noticias.py --revisar N` audita decisiones y `--reclasificar` las actualiza sin red. Con la clave de Claude, `--reclasificar` también revisa con Haiku lo que no esté en caché (gasta del tope `--max-ia`). Si cambias `INSTRUCCIONES` en `revisor_claude.py`, vacía la tabla `revision_claude` y reclasifica.
- Archivo de 162 temporadas anteriores (53.844 resultados). En 141 hay clasificación final disponible. La web y la API permiten elegir edición por liga o equipo.
- Cuotas de goles, ambos anotan, córners y tarjetas en 501 partidos, con la ventaja de cada selección.
- Datos al día: `vivo.py` y `actualizar_todo.py`. La pestaña Estadísticas muestra lo que pasó en el partido (estadísticas, línea de tiempo y alineaciones) y, aparte, los promedios previos; el Resumen muestra marcador, goleadores y 4 estadísticas. Las noticias de la ficha priorizan las 72 horas previas al inicio.

**Pendiente**
- Ningún mercado muestra todavía ventaja estable frente a las casas: falta más muestra o mejores modelos de córners y tarjetas.
- El colector de noticias ya se probó con Internet el 10 de diciembre; falta ver su comportamiento en la tarea programada.
- Faltan logos de competición en el esquema histórico del respaldo. Se muestra una insignia de país.
- Crear la tarea programada de `actualizar_todo.py` cada 3 horas (el comando está en `README.md`; no se creó).
- Los partidos de más de un día atrás sin estadísticas ya no se pueden pedir con el plan gratuito de API-Football.
- Alojamiento con HTTPS y el dominio, bot de Telegram, QR real de Yape y precio.
- Apps Flutter: en pausa hasta terminar la web. Hay un borrador local en `movil/` que no está en Git.
