import argparse
import hmac
import os
import secrets
import sqlite3
import sys
from datetime import datetime, timedelta, timezone

from nucleo import (DATA, DatosInvalidos, autenticar, by_id, catalog, cobro_activo, database, days,
                    dia_por_defecto, es_pro, filtrar, guardar_captura, indicadores, payment_ready,
                    registrar, seleccion, telegram, ultimo_pago)
from flask import Flask, abort, flash, g, redirect, render_template, request, send_file, session, url_for

from api import api

app = Flask(__name__)
key = DATA / "sesion.key"
if not key.exists():
    try:
        with key.open("xb") as out:
            out.write(secrets.token_bytes(48))
    except FileExistsError:
        pass
app.config.update(SECRET_KEY=key.read_bytes(), MAX_CONTENT_LENGTH=6 * 1024**2,
                  SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_SECURE=os.getenv("GOOL_HTTPS") == "1")
app.register_blueprint(api)


@app.template_filter("estado")
def status_label(value):
    return {"finished":"Finalizado","scheduled":"Programado","postponed":"Aplazado",
            "in_progress":"En juego al corte"}.get(value, value)


@app.template_filter("hora")
def local_time(value):
    if not value:
        return ""
    return datetime.fromisoformat(value.replace("Z","+00:00")).astimezone(
        timezone(timedelta(hours=-5))).strftime("%H:%M")


@app.before_request
def context():
    g.db = database()
    if request.path.startswith("/api/"):
        return  # La API usa tokens Bearer, sin cookies de sesión (ver api.py).
    g.user = g.db.execute("SELECT * FROM cuenta WHERE id=?", (session.get("id"),)).fetchone()
    g.pro = es_pro(g.user)
    if "token" not in session:
        session["token"] = secrets.token_hex(24)
    if request.method == "POST" and not hmac.compare_digest(session["token"], request.form.get("token", "")):
        abort(400)


@app.teardown_request
def close_db(error):
    if hasattr(g, "db"):
        g.db.close()


@app.context_processor
def settings():
    return dict(telegram=telegram(), paid=cobro_activo())


@app.get("/")
def home():
    day = request.args.get("fecha", dia_por_defecto())
    league = request.args.get("liga", "")
    shown, leagues = filtrar(day, league, request.args.get("q", ""))
    return render_template("home.html", day=day, days=days, leagues=leagues, league=league,
                           fixtures=shown, q=request.args.get("q", ""), catalog=catalog)


@app.get("/partido/<match_id>")
def detail(match_id):
    m = by_id.get(match_id)
    if not m:
        abort(404)
    histories, indicators = indicadores(m)
    pick, locked = seleccion(g.db, match_id, g.pro)
    return render_template("match.html", m=m, histories=histories, indicators=indicators,
                           pick=pick, locked=locked)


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
        if args.seleccion not in by_id or not all((args.mercado,args.motivo,args.stake)):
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
