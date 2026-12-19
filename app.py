import argparse
import hmac
import os
import secrets
import sqlite3
import sys
import time
from urllib.parse import urlencode
from xml.etree import ElementTree as ET
from contextlib import closing
from datetime import date, datetime, timedelta, timezone

from nucleo import (DATA, DatosInvalidos, analisis_visible, autenticar, cobro_activo, database, es_pro,
                    guardar_captura, payment_ready, registrar, seleccion, telegram, ultimo_pago)
from flask import Flask, abort, flash, g, Response, redirect, render_template, request, send_file, session, url_for
from werkzeug.middleware.proxy_fix import ProxyFix

import catalogo
from api import api

app = Flask(__name__)
PRODUCCION = os.getenv("GOOL_PRODUCCION") == "1"
if PRODUCCION:
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=0)
key = DATA / "sesion.key"
if not key.exists():
    try:
        with key.open("xb") as out:
            out.write(secrets.token_bytes(48))
    except FileExistsError:
        pass
app.config.update(SECRET_KEY=key.read_bytes(), MAX_CONTENT_LENGTH=6 * 1024**2,
                  SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_SECURE=PRODUCCION or os.getenv("GOOL_HTTPS") == "1")
app.config["CORREO_CONTACTO"] = os.getenv("GOOL_CORREO_CONTACTO")
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 86400
app.register_blueprint(api)
LIMA = timezone(timedelta(hours=-5))
DIAS = ("Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom")
MESES = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")
PESTANAS = {"resumen": "Resumen", "ia": "Análisis IA", "h2h": "H2H",
            "forma": "Forma", "estadisticas": "Estadísticas", "clasificacion": "Clasificación", "noticias": "Noticias"}


@app.template_filter("relativa")
def relativa(valor):
    segundos = int((datetime.now(timezone.utc) - datetime.fromisoformat(valor)).total_seconds())
    if segundos < 0:
        return short_day(valor)
    for divisor, unidad in ((86400, "d"), (3600, "h"), (60, "min")):
        if segundos >= divisor:
            return f"hace {segundos // divisor} {unidad}"
    return "hace un momento"


@app.template_filter("antes")
def antes_del_partido(horas):
    if horas is None:
        return ""
    if horas < 1:
        return "menos de 1 h antes del partido"
    if horas < 24:
        return f"{int(horas)} h antes del partido"
    dias = int(horas // 24)
    return f"{dias} día{'s' if dias > 1 else ''} antes del partido"


@app.template_filter("hora")
def local_time(value):
    if not value:
        return ""
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(LIMA).strftime("%H:%M")


@app.template_filter("pct")
def percent(value, decimals=0):
    return "–" if not isinstance(value, (int, float)) else f"{value * 100:.{decimals}f}".replace(".", ",") + " %"


@app.template_filter("num")
def number(value, decimals=1):
    return "–" if not isinstance(value, (int, float)) else f"{value:.{decimals}f}".replace(".", ",")


@app.template_filter("dia")
def short_day(value):
    d = date.fromisoformat(value[:10])
    return f"{DIAS[d.weekday()]} {d.day} {MESES[d.month - 1]}"


@app.template_filter("fecha")
def long_day(value):
    d = date.fromisoformat(value[:10])
    nombres = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
    completos = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre",
                 "octubre", "noviembre", "diciembre")
    return f"{nombres[d.weekday()]} {d.day} de {completos[d.month - 1]} de {d.year}"


@app.before_request
def context():
    if request.endpoint in ("salud", "static"):
        return
    g.db = database()
    if request.path.startswith("/api/"):
        return  # La API usa tokens Bearer, sin cookies de sesión (ver api.py).
    g.user = g.db.execute("SELECT * FROM cuenta WHERE id=?", (session.get("id"),)).fetchone()
    g.pro = es_pro(g.user)
    g.visible = analisis_visible(g.pro)
    if "token" not in session:
        session["token"] = secrets.token_hex(24)
    if request.method == "POST" and not hmac.compare_digest(session["token"], request.form.get("token", "")):
        abort(400)


def cat():
    if "cat" not in g:
        g.cat = catalogo.conectar()
    return g.cat


@app.teardown_request
def close_db(error):
    for nombre in ("db", "cat"):
        conn = g.pop(nombre, None)
        if conn is not None:
            conn.close()


@app.errorhandler(catalogo.SinCatalogo)
def sin_catalogo(error):
    return render_template("vacio.html", mensaje=str(error)), 503


ESPACIOS = {"superior": "728×90", "lateral": "300×600", "inferior": "728×90"}


def anuncios():
    """Espacios publicitarios. Cada uno puede ser un bloque de AdSense (GOOL_ADSENSE_CLIENT y
    GOOL_AD_SLOT_<ESPACIO>), un patrocinador directo (GOOL_AD_<ESPACIO>_IMG y GOOL_AD_<ESPACIO>_URL) o,
    sin configurar, un recuadro «Anuncia aquí». GOOL_ANUNCIOS=0 los oculta; los usuarios Pro no ven anuncios."""
    if os.getenv("GOOL_ANUNCIOS", "1") == "0" or getattr(g, "pro", False):
        return {}
    cliente = os.getenv("GOOL_ADSENSE_CLIENT", "").strip()
    espacios = {}
    for nombre, medida in ESPACIOS.items():
        clave = nombre.upper()
        imagen, enlace = os.getenv(f"GOOL_AD_{clave}_IMG", "").strip(), os.getenv(f"GOOL_AD_{clave}_URL", "").strip()
        bloque = os.getenv(f"GOOL_AD_SLOT_{clave}", "").strip()
        if imagen.startswith("https://") or imagen.startswith("/static/"):
            espacios[nombre] = {"tipo": "propio", "imagen": imagen, "enlace": enlace if enlace.startswith("https://") else None,
                                "medida": medida}
        elif cliente and bloque:
            espacios[nombre] = {"tipo": "adsense", "cliente": cliente, "bloque": bloque, "medida": medida}
        else:
            espacios[nombre] = {"tipo": "vacio", "medida": medida, "contacto": os.getenv("GOOL_AD_CONTACTO", "").strip()}
    return espacios


DOMINIO = "https://gool-al-90.online"


@app.get("/salud")
def salud():
    try:
        edad = max(0, time.time() - catalogo.RUTA.stat().st_mtime)
    except FileNotFoundError:
        edad = None
    vigente = edad is not None and edad <= 12 * 3600
    return {"ok": vigente, "catalogAgeSeconds": int(edad) if edad is not None else None}, 200 if vigente else 503, {"Cache-Control": "no-store"}


@app.after_request
def cabeceras(respuesta):
    if PRODUCCION:
        respuesta.headers.update({
            "Strict-Transport-Security": "max-age=31536000",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "strict-origin-when-cross-origin",
            "Content-Security-Policy": "default-src 'self'; base-uri 'self'; object-src 'none'; "
                "frame-ancestors 'none'; form-action 'self'; img-src 'self' https: data:; "
                "style-src 'self' 'unsafe-inline'; script-src 'self' https://*.googlesyndication.com "
                "https://*.doubleclick.net https://*.google.com; frame-src https://*.googlesyndication.com "
                "https://*.doubleclick.net https://*.google.com; connect-src 'self' https://*.googlesyndication.com "
                "https://*.doubleclick.net https://*.google.com",
        })
    return respuesta

LEGALES = {"terminos": "Términos de uso", "privacidad": "Política de privacidad",
           "juego-responsable": "Juego responsable", "contacto": "Contacto"}


@app.get("/<pagina>")
def legal(pagina):
    if pagina not in LEGALES:
        abort(404)
    return render_template("legal.html", pagina=pagina, titulo=LEGALES[pagina])


@app.errorhandler(404)
@app.errorhandler(500)
def error_web(error):
    return render_template("error.html", codigo=error.code), error.code


@app.get("/robots.txt")
def robots():
    return Response(f"User-agent: *\nDisallow: /cuenta\nDisallow: /api/\nSitemap: {DOMINIO}/sitemap.xml\n", mimetype="text/plain")


@app.get("/sitemap.xml")
def sitemap():
    raiz = ET.Element("urlset", xmlns="http://www.sitemaps.org/schemas/sitemap/0.9")
    rutas = ["/", "/ligas", "/modelos", *("/"+p for p in LEGALES)]
    for tabla, endpoint, clave in (("partidos", "detail", "match_id"), ("ligas", "league", "liga_id"), ("equipos", "team", "equipo_id")):
        rutas.extend(url_for(endpoint, **{clave: r[0]}) for r in cat().execute(f"SELECT id FROM {tabla}"))
    for ruta in rutas:
        ET.SubElement(ET.SubElement(raiz, "url"), "loc").text = DOMINIO + ruta
    return Response(ET.tostring(raiz, encoding="utf-8", xml_declaration=True), mimetype="application/xml")


@app.get("/ads.txt")
def ads_txt():
    cliente = os.getenv("GOOL_ADSENSE_CLIENT", "").strip().removeprefix("ca-")
    if not cliente:
        return Response("", mimetype="text/plain"), 404
    return Response(f"google.com, {cliente}, DIRECT, f08c47fec0942fa0\n", mimetype="text/plain")


@app.context_processor
def settings():
    espacios = anuncios()
    params = {k: request.args[k] for k in ("fecha", "temporada") if request.args.get(k)}
    canonical = DOMINIO + request.path + ("?" + urlencode(params) if params else "")
    return dict(canonical=canonical, legales=LEGALES, telegram=telegram(), paid=cobro_activo(), pestanas=PESTANAS, anuncios=espacios,
                adsense=next((e["cliente"] for e in espacios.values() if e["tipo"] == "adsense"), None))


@app.get("/")
def home():
    dias = catalogo.dias()
    day = request.args.get("fecha", catalogo.dia_por_defecto())
    try:
        day = date.fromisoformat(day).isoformat()
    except (TypeError, ValueError):
        abort(400)
    estado = request.args.get("estado", "")
    liga = request.args.get("liga", "")
    solicitado = day
    if day not in dias:
        day = next((d for d in dias if d > day), day)
    datos = catalogo.jornada(cat(), day, liga or None, estado or None, request.args.get("q", ""), g.visible)
    hoy = datetime.now(LIMA).date()
    atajos = [(nombre, (hoy + timedelta(days=delta)).isoformat())
              for nombre, delta in (("Ayer", -1), ("Hoy", 0), ("Mañana", 1))]
    i = next((n for n, x in enumerate(dias) if x >= day), len(dias) - 1) if dias else 0
    tira = dias[max(0, i - 3):i + 4]
    anterior = next((x for x in reversed(dias) if x < day), None)
    siguiente = next((x for x in dias if x > day), None)
    return render_template("home.html", day=day, solicitado=solicitado, tira=tira, anterior=anterior, siguiente=siguiente,
                           datos=datos, atajos=atajos, estado=estado, liga=liga, q=request.args.get("q", ""),
                           meta=catalogo.meta(), hoy=hoy.isoformat())


@app.get("/partido/<match_id>")
def detail(match_id):
    m = catalogo.partido(cat(), match_id, g.visible)
    if not m:
        vigente = catalogo.principal(cat(), match_id)
        if vigente:
            return redirect(url_for("detail", match_id=vigente, **request.args), 301)
        abort(404)
    tab = request.args.get("tab", "resumen")
    if tab == "probabilidades":
        return redirect(url_for("detail", match_id=match_id, tab="ia", _anchor="probabilidades"), 301)
    if tab not in PESTANAS:
        tab = "resumen"
    pick, locked = seleccion(g.db, match_id, g.pro)
    return render_template("match.html", m=m, a=m["analysis"], tab=tab, pick=pick, locked=locked)


@app.get("/ligas")
def leagues():
    ligas = [dict(l, country=l["country"] or "Internacional") for l in catalogo.ligas(cat())]
    return render_template("ligas.html", ligas=ligas)


@app.get("/liga/<int:liga_id>")
def league(liga_id):
    data = catalogo.liga(cat(), liga_id, g.visible, request.args.get("temporada"))
    if not data:
        abort(404)
    return render_template("liga.html", l=data)


@app.get("/equipo/<int:equipo_id>")
def team(equipo_id):
    data = catalogo.equipo(cat(), equipo_id, g.visible, request.args.get("temporada"))
    if not data:
        abort(404)
    return render_template("equipo.html", t=data)


@app.get("/modelos")
def models():
    return render_template("modelos.html", meta=catalogo.meta())


@app.route("/cuenta", methods=["GET","POST"])
def account():
    if request.method == "POST":
        action = request.form.get("accion")
        if action == "salir":
            session.clear()
            return redirect("/")
        email = request.form.get("correo", "")
        password = request.form.get("clave", "")
        if action == "registro":
            try:
                registrar(g.db, email, password,
                          *(request.form.get(k, "") for k in ("nombre","apellido","telefono")))
            except DatosInvalidos as error:
                flash(str(error))
                return redirect(url_for("account", modo="registro"))
            except sqlite3.IntegrityError:
                flash("Ese correo ya tiene una cuenta.")
                return redirect(url_for("account"))
        user = autenticar(g.db, email, password)
        if not user:
            flash("Revisa tu correo y contraseña.")
            return redirect(url_for("account"))
        session.clear()
        session["id"] = user["id"]
        return redirect(url_for("account"))
    return render_template("account.html", register=request.args.get("modo")=="registro",
                           last=ultimo_pago(g.db, g.user), ready=payment_ready(),
                           price=os.getenv("GOOL_PRECIO", ""))


@app.get("/yape-qr")
def qr():
    if not g.user or not payment_ready():
        abort(404)
    return send_file(DATA / "yape.png", mimetype="image/png")


@app.post("/comprobante")
def receipt():
    if not g.user or not payment_ready():
        abort(403)
    try:
        upload = request.files.get("captura")
        if not upload:
            raise ValueError()
        guardar_captura(g.db, g.user["id"], upload.stream)
        flash("Recibimos tu comprobante para revisión.")
    except ValueError:
        flash("Selecciona una captura JPG, PNG o WebP válida.")
    except sqlite3.IntegrityError:
        flash("Ya tienes un comprobante pendiente.")
    return redirect(url_for("account"))


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("--port", type=int, default=8090)
    args.add_argument("--pendientes", action="store_true")
    args.add_argument("--captura", type=int)
    args.add_argument("--aprobar", type=int)
    args.add_argument("--rechazar", type=int)
    args.add_argument("--seleccion", metavar="ID_PARTIDO")
    args.add_argument("--mercado")
    args.add_argument("--motivo")
    args.add_argument("--stake", type=int, choices=range(1,11))
    args.add_argument("--pro", action="store_true")
    args = args.parse_args()
    if args.seleccion:
        with closing(catalogo.conectar()) as c:
            existe = catalogo.partido(c, args.seleccion) is not None
        if not existe or not all((args.mercado,args.motivo,args.stake)):
            sys.exit("Indica un partido válido, mercado, motivo y stake de 1 a 10.")
        with database() as db:
            db.execute("INSERT OR REPLACE INTO seleccion VALUES(?,?,?,?,?)",
                       (args.seleccion,args.mercado,args.stake,args.motivo,int(args.pro)))
    elif args.pendientes:
        with database() as db:
            for row in db.execute("SELECT pago.id,correo,creado FROM pago JOIN cuenta ON cuenta.id=pago.cuenta WHERE estado='pendiente'"):
                print(*row)
    elif args.captura:
        with database() as db:
            row = db.execute("SELECT captura FROM pago WHERE id=?",(args.captura,)).fetchone()
            if not row: sys.exit("Comprobante inexistente.")
            path = DATA / f"pago-{args.captura}.jpg"
            path.write_bytes(row[0])
            print(path)
    elif args.aprobar or args.rechazar:
        with database() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT cuenta FROM pago WHERE id=? AND estado='pendiente'",(args.aprobar or args.rechazar,)).fetchone()
            if not row: sys.exit("El pago no está pendiente.")
            db.execute("UPDATE pago SET estado=? WHERE id=?",("aprobado" if args.aprobar else "rechazado", args.aprobar or args.rechazar))
            if args.aprobar:
                db.execute("UPDATE cuenta SET vence=date(max(COALESCE(vence,''),date('now')),'+30 days') WHERE id=?", (row[0],))
    else:
        from waitress import serve
        print(f"http://127.0.0.1:{args.port}", flush=True)
        serve(app, host="127.0.0.1", port=args.port)
