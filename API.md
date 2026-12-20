# API v1 de Gool al 90

La API JSON alimenta las apps Android e iOS. La sirve el mismo proceso que la web (`python app.py`), con el prefijo `/api/v1`. En local la dirección es `http://127.0.0.1:8090/api/v1`.

- Las respuestas son JSON en UTF-8. Las claves usan camelCase en inglés.
- Los mensajes de error están en español, listos para mostrarse al usuario, con la forma `{"error": "texto"}`.
- La API no usa cookies. Para iniciar sesión se envía la cabecera `Authorization: Bearer <token>`.
- Las fechas van en ISO 8601. `date` es el día en hora de Lima y `kickoff` es la hora de inicio en UTC.
- Las probabilidades son números entre 0 y 1.

## Autenticación

`POST /registro` y `POST /login` devuelven:

```json
{
  "token": "…",
  "tokenType": "Bearer",
  "expiresAt": "2027-03-09 04:50:24Z",
  "expiresInDays": 90,
  "account": { … }
}
```

- Guarda el token en almacenamiento seguro: Keychain en iOS y Keystore en Android.
- Al expirar, o tras `POST /logout`, la API responde `401`.
- Las cuentas son las mismas de la web.
- `/login` admite hasta 10 intentos fallidos cada 15 minutos por IP y correo. Después responde `429`.

## Endpoints

Los IDs de liga, equipo y temporada son enteros opacos que pueden superar 32 bits. Úsalos tal como llegan en la respuesta, incluidos los de entidades creadas a partir de un proveedor. Una ficha accesible puede devolver `analysis: null` con `analysisLocked: false` si el club nuevo aún carece de suficientes partidos anteriores. El país y el escudo también pueden faltar cuando el proveedor los desconoce.

| Método | Ruta | Sesión | Descripción |
|---|---|---|---|
| GET | `/estado` | no | Fecha de corte, `refreshedAt` (última actualización real), días con partidos, fuente de datos, `analysisLocked`, Telegram y pagos. |
| GET | `/partidos?fecha=AAAA-MM-DD&liga=ID&estado=finished\|upcoming&q=texto` | opcional | Partidos de un día con las ligas de ese día. |
| GET | `/partidos/{id}` | opcional | Ficha completa: forma, H2H, comparativa, clasificación, noticias, estadísticas del partido y análisis. Los IDs duplicados de otros proveedores se resuelven al vigente. |
| GET | `/ligas` | no | Ligas con partidos en el catálogo. |
| GET | `/ligas/{id}?temporada=ID` | opcional | Clasificación actual, resultados recientes y próximos partidos. |
| GET | `/equipos/{id}?temporada=ID` | opcional | Datos del equipo, posición, promedios, últimos resultados y próximos partidos. |
| GET | `/modelos` | no | Períodos de entrenamiento y prueba, rho de Dixon-Coles, métricas de la prueba temporal (`evaluation`) y de los partidos terminados del catálogo (`live`). `valueBets` recoge el rendimiento simulado de las selecciones con ventaja por mercado. |
| POST | `/registro` | no | JSON `{email, password, firstName, lastName, phone}`. Responde `201`, `409` (correo ya registrado) o `422`. |
| POST | `/login` | no | JSON `{email, password}`. Responde `200`, `401` o `429`. |
| POST | `/logout` | sí | Revoca el token. Responde `204`. |
| GET | `/cuenta` | sí | Perfil, `pro`, `proUntil` y `lastReceipt`. |
| GET | `/yape-qr` | sí | Imagen PNG del QR de Yape. |
| POST | `/comprobante` | sí | Multipart con el campo `captura` (JPG, PNG o WebP de hasta 6 MB). Responde `201`, `409` o `422`. |

### Partido en la jornada

```json
{
  "id": "af-1563315",
  "date": "2026-12-08",
  "kickoff": "2026-12-08T19:45:00+00:00",
  "leagueId": 13,
  "league": "Championship",
  "country": "Inglaterra",
  "homeId": 1009,
  "awayId": 1040,
  "home": "Swansea",
  "away": "Bolton",
  "homeLogo": "https://…",
  "awayLogo": "https://…",
  "homeGoals": 1,
  "awayGoals": 2,
  "status": "finished",
  "statusLabel": "Finalizado",
  "halfTime": "0-1",
  "hasAnalysis": true,
  "final": {"home": 0.64, "draw": 0.198, "away": 0.162},
  "pick": "Gana Swansea",
  "stake": 3,
  "pickProbability": 0.64
}
```

`status` toma uno de estos valores:
- `finished`: finalizado;
- `scheduled`: programado;
- `pending`: ya debió jugarse, pero no hay resultado en la base;
- `postponed`: aplazado;
- `in_progress`: en juego;
- `cancelled`: cancelado.

### Ficha (`/partidos/{id}`)

Incluye todos los campos de la jornada y además:

- `form.home` y `form.away`: los últimos 10 partidos de cada equipo antes del encuentro. Cada fila tiene `date`, `competition`, `home`, `away`, `homeGoals`, `awayGoals`, `venue` (`L` o `V`) y `result` (`G`, `E` o `P`).
- `h2h`: `matches` (los últimos 10), `homeWins`, `draws`, `awayWins`, `avgGoals`, `btts` y `over25`.
- `comparison.home` y `comparison.away`: promedios de los últimos 10 partidos. Incluyen `goalsFor`, `goalsAgainst`, `shotsFor`, `sotFor`, `cornersFor`, `cardsFor`, `possFor` y `xgFor`, más las tasas `btts`, `over25` y `cleanSheets`.
- `standings`: `date` y `rows` (clasificación antes del partido, con `group`, `position`, `team`, `points`, `form`…).
- `news`: noticias de los equipos publicadas antes del partido, hasta 6 por equipo: las de las 72 horas previas, de la más cercana al inicio a la más lejana (si hay menos de 3, se amplía a 7 días). Cada una trae `hoursBefore` (horas entre la publicación y el inicio). Los artículos del colector incluyen `type` (lesión, sanción, fichaje, previa, crónica, declaraciones u otra) y `summary` (extracto de hasta 240 caracteres, que puede estar vacío).
- `played`: `true` si el partido terminó o está en juego.
- `postMatchStats`: estadísticas reales del partido (`home` y `away`) si terminó o está en juego. Con datos de las API trae `poss`, `xg`, `shots`, `sot`, `shotsOff`, `blocked`, `corners`, `fouls`, `yellow`, `red`, `offsides`, `saves`, `passes` y `passesAccurate`; con datos del histórico, `shots`, `sot`, `corners`, `fouls`, `poss`, `xg` y `cards`. Cualquier campo puede ser `null`.
- `events`: línea de tiempo (lista vacía si no hay), con `minute`, `extra`, `team` (`home` o `away`), `type` (`Goal`, `Card`, `subst`, `Var`), `detail`, `player` y `assist` (en los cambios, el jugador que sale).
- `lineups`: `null` o `home`/`away` con `formation`, `coach`, `startXI` y `substitutes` (cada jugador con `name`, `number` y `pos`).
- `analystPick` y `analystPickLocked`: selección manual del analista.
- `analysis`, o `null` con `analysisLocked: true` si el usuario no es Pro y el cobro está activo:
  - `final` contiene las probabilidades 1X2 del pronóstico, con las claves habituales. El campo opcional `finalModel` identifica `weighted` (95 % logística y 5 % Elo) o `neural`. Las publicaciones antiguas pueden omitir el identificador.
  - `models` conserva los IDs `elo`, `poisson`, `dixonColes`, `logistic`, `bayes`, `neural`, `market` y `operational` cuando están disponibles. Los bloques nuevos añaden `weighted`. Cada entrada lleva `id`, `name`, `description` y `probs`.
  - `directMarkets` puede contener `over25` y `btts`, probabilidades entre 0 y 1 de las regresiones directas. El objeto `goals` conserva las estimaciones de la matriz de marcadores.
  - `goals`: `1x2`, `doubleChance`, `overUnder` (líneas 0,5 a 4,5), `btts`, `homeGoals`, `awayGoals`, `topScores` y `matrix` (marcadores de 6×6).
  - `stats`: para `shots`, `sot`, `corners` y `cards`, los valores esperados por equipo y `lines` con `over` y `under`.
  - `stake`: `market`, `probability`, `fairOdds`, `odds`, `edge`, `stake` (de 1 a 3), `method` (`kelly` o `confianza`), `family` (con `kelly`: `1x2`, `goals`, `btts`, `corners` o `cards`) y `note`.
  - `value`: cada selección con cuota prepartido, ordenada por ventaja, con `family`, `market`, `probability`, `odds`, `fairOdds` y `edge` (probabilidad × cuota − 1).
  - `explanation`: `summary`, `factors`, `strong` (mercados entre el 62 % y el 90 %) y `warnings`.
  - `expectedGoals`, `elo`, `market` y `agreement`.

## Versiones y evaluación

La ficha añade `eloHistory` con `home` y `away`, listas cronológicas de registros `{date, rating}` anteriores a la fecha del partido. El campo vale `null` si falta historial de análisis o el usuario carece de acceso.

`GET /api/v1/modelos` expone la versión del bloque en `version`, su pronóstico principal en `finalModel` y su fiabilidad temporal en `validationCalibration`. Cada decil lleva `decil`, `n`, `mean` y `frequency`. Un decil vacío tiene medias nulas. `evaluation` recoge la prueba temporal del bloque, `reconstruction` y su alias histórico `live` recogen el catálogo reconstruido, y `published.final` mide solo pronósticos publicados antes del inicio con resultado conocido. `calibration` corresponde a estas publicaciones. En el corte del 18 de diciembre las tres muestras tienen respectivamente 2.775, 1.306 y 7 partidos. `valueBets[mercado].roi` es el rendimiento plano por unidad y `n` cuenta selecciones liquidadas.

Cuando varios proveedores identifican el mismo partido, el ID canónico conserva su publicación anterior. La forma, la clasificación y el historial Elo que acompañan al pronóstico respetan su fecha de corte. Un cambio de fecha puede invalidar una publicación para esa ficha. En ese caso, la API puede servir un análisis reconstruido sin `publishedAt`.

## Contenido Pro

Un partido pasado revisado que sigue sin marcador tiene `status: "unavailable"` y `statusLabel: "Resultado no disponible"`. El filtro `estado=upcoming` lo excluye. La jornada y la ficha pueden incluir `resultReview` con `checkedAt` (UTC), `sourceStatus`, `provider` y `reason`. Los motivos distinguen un marcador confirmado, falta de cobertura configurada, consulta fallida, consulta sin coincidencia o consulta no realizada. Los goles desconocidos conservan el valor `null`. Un marcador verificado posterior prevalece en la siguiente generación.

Con `GOOL_PRO_PAGO=1`, la API trata así a un usuario sin Pro:
- En la jornada, `final`, `pick` y `stake` llegan como `null`; `hasAnalysis` indica si existe un análisis.
- En la ficha, `analysis` llega como `null` y `analysisLocked` como `true`.

En esos casos, la app debe mostrar la invitación a suscribirse.

## Configuración

| Variable | Uso |
|---|---|
| `GOOL_CORS` | Orígenes permitidos, separados por comas. Solo hace falta si la app usa un WebView (por ejemplo, `capacitor://localhost`). |
| `GOOL_CATALOGO` | Ruta de `catalogo.sqlite`, si no está junto a `app.py`. |

En producción, las apps deben llamar a la API por HTTPS.

## Archivo de temporadas

En ligas y equipos, omitir `temporada` abre la vista actual. La respuesta incluye `seasonId`, `historical` y `seasons`, con entradas `{id, label, leagueId, league}`. Usa el ID de la entrada elegida, incluso si dos competiciones tienen la misma etiqueta. Un ID ajeno o desconocido devuelve 404. Los clubes que solo figuran en el archivo abren su última edición disponible.

En una liga histórica, `results` contiene todos los marcadores en orden cronológico inverso, con fecha, equipos, escudos y goles. `standings` contiene la clasificación al cierre cuando existe. En un equipo histórico, `recent` contiene todos sus partidos de la edición, `position` su fila de clasificación y `summary` los promedios de esa temporada. En ambos casos `upcoming` está vacío.

La web reúne los mercados y probabilidades en Análisis IA. Los enlaces antiguos con `?tab=probabilidades` responden 301 hacia `?tab=ia#probabilidades`. La API mantiene el objeto `analysis` bajo la misma regla Pro.

Cada noticia de `news` incluye `team` (home/away), `title`, `url`, `source` y `publishedAt`. Los artículos enriquecidos también pueden incluir `image` (URL), `summary` y `type`. Solo se devuelven publicaciones anteriores al inicio. Si se desconoce la hora, se usa el inicio de ese día en Lima.
