# API v1 de Gool al 90

La API JSON alimenta las apps Android e iOS. La sirve el mismo proceso que la web (`python app.py`), con el prefijo `/api/v1`. En local la dirección es `http://127.0.0.1:8090/api/v1`.

- Las respuestas son JSON en UTF-8. Las claves usan camelCase en inglés, igual que `partidos.json`.
- Los mensajes de error están en español, listos para mostrarse al usuario, con la forma `{"error": "texto"}`.
- La API no usa cookies. Para iniciar sesión se envía la cabecera `Authorization: Bearer <token>`.
- Las fechas van en ISO 8601 y las horas en UTC. Las apps las convierten a la hora de Lima (`America/Lima`).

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

- Guarda el token en almacenamiento seguro: Keychain en iOS y EncryptedSharedPreferences o Keystore en Android.
- Al expirar, o tras `POST /logout`, la API responde `401` y la app debe pedir de nuevo el inicio de sesión.
- Las cuentas son las mismas de la web.
- `/login` admite hasta 10 intentos fallidos cada 15 minutos por IP y correo. Después responde `429`.

## Endpoints

| Método | Ruta | Sesión | Descripción |
|---|---|---|---|
| GET | `/estado` | no | Fecha de corte, días con partidos, enlace de Telegram y configuración de pagos. |
| GET | `/partidos?fecha=AAAA-MM-DD&liga=…&q=…` | no | Partidos del día, por defecto `defaultDate`, con las ligas de ese día. |
| GET | `/partidos/{id}` | opcional | Ficha con historial, indicadores, probabilidades y selección del analista. |
| POST | `/registro` | no | JSON `{email, password, firstName, lastName, phone}`. La contraseña debe tener entre 10 y 256 caracteres. Responde `201`, `409` (correo ya registrado) o `422`. |
| POST | `/login` | no | JSON `{email, password}`. Responde `200`, `401` o `429`. |
| POST | `/logout` | sí | Revoca el token actual. Responde `204`. |
| GET | `/cuenta` | sí | Perfil, `pro`, `proUntil` y `lastReceipt` (`pendiente`, `aprobado`, `rechazado` o `null`). |
| GET | `/yape-qr` | sí | Imagen PNG del QR de Yape. Responde `404` si los pagos no están configurados. |
| POST | `/comprobante` | sí | Multipart con el campo `captura` (JPG, PNG o WebP de hasta 6 MB). Responde `201`, `409` (ya hay uno pendiente) o `422`. |

### Contenido Pro

Cuando los pagos están activos (`payments.enabled` en `/estado`), la ficha de partido aplica estas reglas a un usuario sin Pro:

- `prediction` llega como `null` y `predictionLocked` como `true`.
- Si la selección del analista es Pro, `pick` llega como `null` y `pickLocked` como `true`.

En esos casos, la app debe mostrar la invitación a suscribirse.

### Ejemplo

```powershell
curl.exe http://127.0.0.1:8090/api/v1/partidos?fecha=2026-12-08
```

```json
{
  "date": "2026-12-08",
  "count": 33,
  "leagues": ["UEFA Champions League"],
  "matches": [{
    "id": "575413",
    "date": "2026-12-08",
    "kickoff": "2026-12-08T17:45:00+00:00",
    "league": "UEFA Champions League",
    "home": "Villarreal CF",
    "away": "Sabah FK",
    "homeGoals": 4,
    "awayGoals": 2,
    "status": "finished",
    "statusLabel": "Finalizado",
    "hasPrediction": true
  }]
}
```

## Configuración

| Variable | Uso |
|---|---|
| `GOOL_CORS` | Orígenes permitidos, separados por comas. Solo hace falta si la app carga la API desde un WebView, por ejemplo con Capacitor (`capacitor://localhost,http://localhost`). Las apps nativas no la necesitan. |

Las variables `GOOL_PRO_PAGO`, `GOOL_PRECIO`, `GOOL_TELEGRAM`, `GOOL_DATA` y `GOOL_HTTPS` son las mismas de la web; consulta el README.

En producción, las apps deben llamar a la API por HTTPS. iOS bloquea HTTP por defecto (ATS) y Android desde la versión 9.

## Estructura del código

- `nucleo.py`: la lógica compartida (base de cuentas, catálogo, reglas Pro, pagos y tokens).
- `app.py`: la web.
- `api.py`: esta API.

Un cambio en una regla de negocio dentro de `nucleo.py` se aplica a la vez en la web y en las apps.
