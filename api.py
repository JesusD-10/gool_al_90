"""API JSON v1 para las apps Android e iOS. Autenticación con token Bearer, sin cookies."""
import os
import sqlite3
import time
from collections import defaultdict, deque

from flask import Blueprint, g, jsonify, request, send_file
from werkzeug.exceptions import HTTPException

import catalogo
from nucleo import (DATA, TOKEN_DIAS, DatosInvalidos, analisis_visible, autenticar, cobro_activo, crear_token,
                    cuenta_por_token, es_pro, guardar_captura, payment_ready, registrar, revocar_token, seleccion,
                    telegram, ultimo_pago)

api = Blueprint("api", __name__, url_prefix="/api/v1")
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
    g.visible = analisis_visible(g.pro)


def cat():
    if "cat" not in g:
        g.cat = catalogo.conectar()
    return g.cat


@api.errorhandler(catalogo.SinCatalogo)
def sin_catalogo(e):
    return error(503, "El catálogo de partidos no está disponible.")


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
    meta = catalogo.meta()
    return jsonify(updatedAt=meta.get("updatedAt"), refreshedAt=meta.get("refreshedAt"), defaultDate=catalogo.dia_por_defecto(), days=catalogo.dias(),
                   source=meta.get("source"), timezone="America/Lima", telegram=telegram() or None,
                   analysisLocked=not g.visible,
                   payments={"enabled": cobro_activo(), "ready": payment_ready(),
                             "price": os.getenv("GOOL_PRECIO") or None, "currency": "PEN",
                             "periodDays": 30})


@api.get("/partidos")
def partidos():
    datos = catalogo.jornada(cat(), request.args.get("fecha", catalogo.dia_por_defecto()),
                             request.args.get("liga") or None, request.args.get("estado") or None,
                             request.args.get("q", ""), g.visible)
    return jsonify(date=datos["date"], leagues=datos["leagues"], count=len(datos["matches"]),
                   matches=datos["matches"])


@api.get("/partidos/<match_id>")
def partido(match_id):
    m = catalogo.partido(cat(), match_id, g.visible)
    if not m:
        vigente = catalogo.principal(cat(), match_id)
        m = catalogo.partido(cat(), vigente, g.visible) if vigente else None
    if not m:
        return error(404, "Partido no encontrado.")
    pick, pick_locked = seleccion(g.db, m["id"], g.pro)
    m["analystPick"] = None if not pick else {"market": pick["mercado"], "stake": pick["stake"],
                                              "reason": pick["motivo"], "pro": bool(pick["pro"])}
    m["analystPickLocked"] = pick_locked
    return jsonify(m)


@api.get("/ligas")
def ligas():
    return jsonify(leagues=catalogo.ligas(cat()))


@api.get("/ligas/<int:liga_id>")
def liga(liga_id):
    datos = catalogo.liga(cat(), liga_id, g.visible, request.args.get("temporada"))
    return jsonify(datos) if datos else error(404, "Liga no encontrada.")


@api.get("/equipos/<int:equipo_id>")
def equipo(equipo_id):
    datos = catalogo.equipo(cat(), equipo_id, g.visible, request.args.get("temporada"))
    return jsonify(datos) if datos else error(404, "Equipo no encontrado.")


@api.get("/modelos")
def modelos():
    return jsonify(catalogo.meta().get("models", {}))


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
