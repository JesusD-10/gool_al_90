"""Lógica compartida por la web (app.py) y la API para las apps móviles (api.py)."""
import hashlib
import io
import json
import os
import secrets
import sqlite3
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / ".deps"))
from PIL import Image, UnidentifiedImageError
from werkzeug.security import check_password_hash, generate_password_hash

DATA = Path(os.getenv("GOOL_DATA", str(ROOT / "privado")))
DATA.mkdir(parents=True, exist_ok=True)
TOKEN_DIAS = 90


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
    CREATE TABLE IF NOT EXISTS token (
      hash TEXT PRIMARY KEY, cuenta INTEGER NOT NULL REFERENCES cuenta(id) ON DELETE CASCADE,
      creado TEXT DEFAULT CURRENT_TIMESTAMP, expira TEXT NOT NULL);
    """)

catalog = json.loads((ROOT / "partidos.json").read_text(encoding="utf-8-sig"))
matches = sorted(catalog["matches"], key=lambda m: m["date"])
by_id = {str(m["id"]): m for m in matches}
days = sorted({m["date"][:10] for m in matches})


def dia_por_defecto():
    return catalog.get("defaultDate", days[-1] if days else "")


def filtrar(day, league="", query=""):
    """Partidos de un día y las ligas de ese día, con filtros opcionales de liga y equipo."""
    query = query.strip().casefold()
    fixtures = [m for m in matches if m["date"].startswith(day)]
    leagues = sorted({m["league"] for m in fixtures})
    shown = [m for m in fixtures if (not league or league == m["league"]) and
             (not query or query in (m["home"] + " " + m["away"]).casefold())]
    return shown, leagues


def es_pro(user):
    return bool(user and user["vence"] and user["vence"] >= date.today().isoformat())


def cobro_activo():
    return os.getenv("GOOL_PRO_PAGO") == "1"


def telegram():
    url = os.getenv("GOOL_TELEGRAM", "")
    return url if url.startswith("https://t.me/") else ""


def payment_ready():
    return bool(cobro_activo() and os.getenv("GOOL_PRECIO") and (DATA / "yape.png").is_file())


def indicadores(m):
    """Historial reciente de local y visitante, y sus indicadores agregados."""
    histories = [m.get("homeHistory", []), m.get("awayHistory", [])]
    indicators = []
    for history in histories:
        n = len(history)
        indicators.append(None if not n else dict(n=n, wins=sum(r["result"] == "G" for r in history),
                          goals=sum(r["scored"] for r in history)/n,
                          both=sum(r["allowed"] > 0 and r["scored"] > 0 for r in history),
                          over=sum(r["allowed"] + r["scored"] >= 3 for r in history)))
    return histories, indicators


def seleccion(db, match_id, pro):
    """Selección del analista para el partido y si está bloqueada para este usuario."""
    pick = db.execute("SELECT * FROM seleccion WHERE partido=?", (match_id,)).fetchone()
    locked = bool(pick and pick["pro"] and not pro and cobro_activo())
    return (None if locked else pick), locked


def ultimo_pago(db, user):
    return db.execute("SELECT estado FROM pago WHERE cuenta=? ORDER BY id DESC LIMIT 1",
                      (user["id"],)).fetchone() if user else None


class DatosInvalidos(ValueError):
    pass


def registrar(db, email, password, nombre, apellido, telefono):
    """Crea la cuenta. Lanza DatosInvalidos o sqlite3.IntegrityError si el correo ya existe."""
    email = email.strip().casefold()
    fields = [s.strip() for s in (nombre, apellido, telefono)]
    if not all(fields) or any(len(s) > 120 for s in fields) or "@" not in email or len(email) > 250 \
            or not 10 <= len(password) <= 256:
        raise DatosInvalidos("Revisa tus datos. La contraseña debe tener entre 10 y 256 caracteres.")
    with db:
        db.execute("INSERT INTO cuenta(correo,clave,nombre,apellido,telefono) VALUES(?,?,?,?,?)",
                   (email, generate_password_hash(password), *fields))
    return db.execute("SELECT * FROM cuenta WHERE correo=?", (email,)).fetchone()


def autenticar(db, email, password):
    user = db.execute("SELECT * FROM cuenta WHERE correo=?", (email.strip().casefold(),)).fetchone()
    return user if user and check_password_hash(user["clave"], password) else None


def guardar_captura(db, cuenta, stream):
    """Valida y guarda la captura del pago. Lanza ValueError si la imagen no sirve y
    sqlite3.IntegrityError si ya hay un comprobante pendiente."""
    try:
        with Image.open(stream) as img:
            if img.format not in ("JPEG","PNG","WEBP") or img.width * img.height > 16_000_000:
                raise ValueError()
            img.thumbnail((1800,1800))
            output = io.BytesIO()
            img.convert("RGB").save(output, "JPEG", quality=85)
    except (OSError, Image.DecompressionBombError, UnidentifiedImageError) as error:
        raise ValueError() from error
    with db:
        db.execute("INSERT INTO pago(cuenta,captura) VALUES(?,?)", (cuenta, output.getvalue()))


def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def crear_token(db, cuenta):
    """Token de acceso para las apps. Solo se guarda su hash."""
    token = secrets.token_urlsafe(32)
    with db:
        db.execute("DELETE FROM token WHERE expira <= datetime('now')")
        db.execute("INSERT INTO token(hash,cuenta,expira) VALUES(?,?,datetime('now',?))",
                   (_hash(token), cuenta, f"+{TOKEN_DIAS} days"))
    expira = db.execute("SELECT expira FROM token WHERE hash=?", (_hash(token),)).fetchone()[0]
    return token, expira


def cuenta_por_token(db, token):
    return db.execute("SELECT cuenta.* FROM token JOIN cuenta ON cuenta.id=token.cuenta "
                      "WHERE token.hash=? AND token.expira > datetime('now')", (_hash(token),)).fetchone()


def revocar_token(db, token):
    with db:
        db.execute("DELETE FROM token WHERE hash=?", (_hash(token),))
