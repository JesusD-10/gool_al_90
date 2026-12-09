import argparse
import hmac
import io
import json
import os
import secrets
import sqlite3
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / ".deps"))
from flask import Flask, abort, flash, g, redirect, render_template, request, send_file, session, url_for
from PIL import Image, UnidentifiedImageError
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__)
DATA = Path(os.getenv("GOOL_DATA", str(ROOT / "privado")))
DATA.mkdir(parents=True, exist_ok=True)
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


def database():
    conn = sqlite3.connect(DATA / "cuentas.sqlite", timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


with database() as conn:
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS cuenta (
      id INTEGER PRIMARY KEY, correo TEXT UNIQUE NOT NULL, clave TEXT NOT NULL,
      nombre TEXT NOT NULL, apellido TEXT NOT NULL, telefono TEXT NOT NULL, vence TEXT);
    CREATE TABLE IF NOT EXISTS pago (
      id INTEGER PRIMARY KEY, cuenta INTEGER REFERENCES cuenta(id), estado TEXT DEFAULT 'pendiente',
      creado TEXT DEFAULT CURRENT_TIMESTAMP, captura BLOB NOT NULL);
    CREATE UNIQUE INDEX IF NOT EXISTS pendiente ON pago(cuenta) WHERE estado='pendiente';
    CREATE TABLE IF NOT EXISTS seleccion (
      partido TEXT PRIMARY KEY, mercado TEXT NOT NULL, stake INTEGER NOT NULL,
      motivo TEXT NOT NULL, pro INTEGER NOT NULL);
    """)

catalog = json.loads((ROOT / "partidos.json").read_text(encoding="utf-8-sig"))
matches = sorted(catalog["matches"], key=lambda m: m["date"])
by_id = {str(m["id"]): m for m in matches}
days = sorted({m["date"][:10] for m in matches})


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
    g.user = g.db.execute("SELECT * FROM cuenta WHERE id=?", (session.get("id"),)).fetchone()
    g.pro = bool(g.user and g.user["vence"] and g.user["vence"] >= date.today().isoformat())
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
    telegram = os.getenv("GOOL_TELEGRAM", "")
    return dict(telegram=telegram if telegram.startswith("https://t.me/") else "",
                paid=os.getenv("GOOL_PRO_PAGO") == "1")


@app.get("/")
def home():
    default = catalog.get("defaultDate", days[-1] if days else "")
    day = request.args.get("fecha", default)
    league = request.args.get("liga", "")
    query = request.args.get("q", "").strip().casefold()
    fixtures = [m for m in matches if m["date"].startswith(day)]
    leagues = sorted({m["league"] for m in fixtures})
    shown = [m for m in fixtures if (not league or league == m["league"]) and
             (not query or query in (m["home"] + " " + m["away"]).casefold())]
    return render_template("home.html", day=day, days=days, leagues=leagues, league=league,
                           fixtures=shown, q=request.args.get("q", ""), catalog=catalog)


@app.get("/partido/<match_id>")
def detail(match_id):
    m = by_id.get(match_id)
    if not m:
        abort(404)
    histories = [m.get("homeHistory", []), m.get("awayHistory", [])]
    indicators = []
    for history in histories:
        n = len(history)
        indicators.append(None if not n else dict(n=n, wins=sum(r["result"] == "G" for r in history),
                          goals=sum(r["scored"] for r in history)/n,
                          both=sum(r["allowed"] > 0 and r["scored"] > 0 for r in history),
                          over=sum(r["allowed"] + r["scored"] >= 3 for r in history)))
    pick = g.db.execute("SELECT * FROM seleccion WHERE partido=?", (match_id,)).fetchone()
    locked = bool(pick and pick["pro"] and not g.pro and settings()["paid"])
    return render_template("match.html", m=m, histories=histories, indicators=indicators,
                           pick=None if locked else pick, locked=locked)


@app.route("/cuenta", methods=["GET","POST"])
def account():
    if request.method == "POST":
        action = request.form.get("accion")
        if action == "salir":
            session.clear()
            return redirect("/")
        email = request.form.get("correo", "").strip().casefold()
        password = request.form.get("clave", "")
        if action == "registro":
            fields = [request.form.get(k, "").strip() for k in ("nombre","apellido","telefono")]
            if not all(fields) or any(len(s)>120 for s in fields) or "@" not in email or len(email)>250 or not 10<=len(password)<=256:
                flash("Revisa tus datos. La contraseña debe tener entre 10 y 256 caracteres.")
                return redirect(url_for("account", modo="registro"))
            try:
                with g.db:
                    g.db.execute("INSERT INTO cuenta(correo,clave,nombre,apellido,telefono) VALUES(?,?,?,?,?)",
                                 (email, generate_password_hash(password), *fields))
            except sqlite3.IntegrityError:
                flash("Ese correo ya tiene una cuenta.")
                return redirect(url_for("account"))
        user = g.db.execute("SELECT * FROM cuenta WHERE correo=?", (email,)).fetchone()
        if not user or not check_password_hash(user["clave"], password):
            flash("Revisa tu correo y contraseña.")
            return redirect(url_for("account"))
        session.clear()
        session["id"] = user["id"]
        return redirect(url_for("account"))
    last = g.db.execute("SELECT estado FROM pago WHERE cuenta=? ORDER BY id DESC LIMIT 1",
                        (g.user["id"],)).fetchone() if g.user else None
    return render_template("account.html", register=request.args.get("modo")=="registro",
                           last=last, ready=payment_ready(), price=os.getenv("GOOL_PRECIO", ""))


def payment_ready():
    return bool(os.getenv("GOOL_PRO_PAGO") == "1" and os.getenv("GOOL_PRECIO")
                and (DATA / "yape.png").is_file())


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
        with Image.open(upload.stream) as img:
            if img.format not in ("JPEG","PNG","WEBP") or img.width * img.height > 16_000_000:
                raise ValueError()
            img.thumbnail((1800,1800))
            output = io.BytesIO()
            img.convert("RGB").save(output, "JPEG", quality=85)
        with g.db:
            g.db.execute("INSERT INTO pago(cuenta,captura) VALUES(?,?)",(g.user["id"],output.getvalue()))
        flash("Recibimos tu comprobante para revisión.")
    except (ValueError, OSError, Image.DecompressionBombError, UnidentifiedImageError):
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

