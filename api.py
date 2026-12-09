"""API JSON v1 para las apps Android e iOS. Autenticación con token Bearer, sin cookies."""
import os
import sqlite3
import time
from collections import defaultdict, deque

from flask import Blueprint, g, jsonify, request, send_file
from werkzeug.exceptions import HTTPException

from nucleo import (DATA, TOKEN_DIAS, DatosInvalidos, autenticar, by_id, catalog, cobro_activo,
                    crear_token, cuenta_por_token, days, dia_por_defecto, es_pro, filtrar,
                    guardar_captura, indicadores, payment_ready, registrar, revocar_token,
                    seleccion, telegram, ultimo_pago)

api = Blueprint("api", __name__, url_prefix="/api/v1")
ESTADOS = {"finished":"Finalizado","scheduled":"Programado","postponed":"Aplazado",
           "in_progress":"En juego al corte"}
ORIGENES = {o.strip() for o in os.getenv("GOOL_CORS", "").split(",") if o.strip()}
INTENTOS, VENTANA = 10, 15 * 60
fallos = defaultdict(deque)


def error(status, mensaje):
    return jsonify(error=mensaje), status


def token_de_cabecera():
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    return token.strip() if scheme.lower() == "bearer" else ""


@api.before_request
def autenticacion():
    token = token_de_cabecera()
    g.user = cuenta_por_token(g.db, token) if token else None
    g.pro = es_pro(g.user)


@api.after_request
def cors(response):
    origin = request.headers.get("Origin")
    if origin and origin in ORIGENES:
        response.headers.update({"Access-Control-Allow-Origin": origin, "Vary": "Origin",
                                 "Access-Control-Allow-Headers": "Authorization, Content-Type",
                                 "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
                                 "Access-Control-Max-Age": "86400"})
    response.headers["Cache-Control"] = "no-store"
    return response


@api.app_errorhandler(HTTPException)
def errores_json(e):
    if not request.path.startswith(api.url_prefix + "/"):
        return e
    mensajes = {400: "Solicitud inválida.", 401: "Inicia sesión para continuar.",
                403: "No tienes acceso a este recurso.", 404: "No encontrado.",
                405: "Método no permitido.", 413: "El archivo supera 6 MB.",
                429: "Demasiados intentos. Prueba más tarde."}
    return error(e.code or 500, mensajes.get(e.code, e.description))


def requiere_cuenta():
    if not g.user:
        return error(401, "Inicia sesión para continuar.")


def resumen(m):
    return {k: m.get(k) for k in ("id","date","kickoff","league","home","away",
                                  "homeGoals","awayGoals","status")} | {
        "statusLabel": ESTADOS.get(m.get("status"), m.get("status")),
        "hasPrediction": bool(m.get("prediction"))}


def cuenta_json(user):
    last = ultimo_pago(g.db, user)
    return {"id": user["id"], "email": user["correo"], "firstName": user["nombre"],
            "lastName": user["apellido"], "phone": user["telefono"],
            "pro": es_pro(user), "proUntil": user["vence"],
            "lastReceipt": last["estado"] if last else None}


def sesion_json(user):
    token, expira = crear_token(g.db, user["id"])
    return {"token": token, "tokenType": "Bearer", "expiresAt": expira + "Z",
            "expiresInDays": TOKEN_DIAS, "account": cuenta_json(user)}


def datos_json():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def texto(data, key):
    value = data.get(key, "")
    return value if isinstance(value, str) else ""


@api.get("/estado")
def estado():
    return jsonify(updatedAt=catalog.get("updatedAt"), defaultDate=dia_por_defecto(), days=days,
                   timezone="America/Lima", telegram=telegram() or None,
                   payments={"enabled": cobro_activo(), "ready": payment_ready(),
                             "price": os.getenv("GOOL_PRECIO") or None, "currency": "PEN",
                             "periodDays": 30})


@api.get("/partidos")
def partidos():
    day = request.args.get("fecha", dia_por_defecto())
    league = request.args.get("liga", "")
    shown, leagues = filtrar(day, league, request.args.get("q", ""))
    return jsonify(date=day, leagues=leagues, count=len(shown), matches=[resumen(m) for m in shown])


@api.get("/partidos/<match_id>")
def partido(match_id):
    m = by_id.get(match_id)
    if not m:
        return error(404, "Partido no encontrado.")
    histories, indicators = indicadores(m)
    pick, pick_locked = seleccion(g.db, match_id, g.pro)
    prediction_locked = cobro_activo() and not g.pro
    return jsonify(resumen(m) | {
        "prediction": None if prediction_locked else m.get("prediction"),
        "predictionLocked": prediction_locked,
        "homeHistory": histories[0], "awayHistory": histories[1],
        "indicators": {"home": indicators[0], "away": indicators[1]},
        "pick": None if not pick else {"market": pick["mercado"], "stake": pick["stake"],
                                       "reason": pick["motivo"], "pro": bool(pick["pro"])},
        "pickLocked": pick_locked})


@api.post("/registro")
def registro():
    data = datos_json()
    try:
        user = registrar(g.db, texto(data, "email"), texto(data, "password"), texto(data, "firstName"),
                         texto(data, "lastName"), texto(data, "phone"))
    except DatosInvalidos as e:
        return error(422, str(e))
    except sqlite3.IntegrityError:
        return error(409, "Ese correo ya tiene una cuenta.")
    return jsonify(sesion_json(user)), 201


@api.post("/login")
def login():
    data = datos_json()
    email = texto(data, "email").strip().casefold()
    clave = (request.remote_addr, email)
    ahora = time.monotonic()
    intentos = fallos[clave]
    while intentos and ahora - intentos[0] > VENTANA:
        intentos.popleft()
    if len(intentos) >= INTENTOS:
        return error(429, "Demasiados intentos. Prueba en unos minutos.")
    user = autenticar(g.db, email, texto(data, "password"))
    if not user:
        intentos.append(ahora)
        return error(401, "Revisa tu correo y contraseña.")
    fallos.pop(clave, None)
    return jsonify(sesion_json(user))


@api.post("/logout")
def logout():
    token = token_de_cabecera()
    if token:
        revocar_token(g.db, token)
    return "", 204


@api.get("/cuenta")
def cuenta():
    return requiere_cuenta() or jsonify(cuenta_json(g.user))


@api.get("/yape-qr")
def yape_qr():
    if denegado := requiere_cuenta():
        return denegado
    if not payment_ready():
        return error(404, "La recepción de pagos aún no está configurada.")
    return send_file(DATA / "yape.png", mimetype="image/png")


@api.post("/comprobante")
def comprobante():
    if denegado := requiere_cuenta():
        return denegado
    if not payment_ready():
        return error(403, "La recepción de pagos aún no está configurada.")
    upload = request.files.get("captura")
    try:
        if not upload:
            raise ValueError()
        guardar_captura(g.db, g.user["id"], upload.stream)
    except ValueError:
        return error(422, "Envía una captura JPG, PNG o WebP válida en el campo 'captura'.")
    except sqlite3.IntegrityError:
        return error(409, "Ya tienes un comprobante pendiente.")
    return jsonify(status="pendiente", message="Recibimos tu comprobante para revisión."), 201
