"""Actualización completa de Gool al 90: API → vivo.sqlite → catálogo → noticias.

Se ejecuta a mano o desde el Programador de tareas de Windows (ver README.md). Cada paso se registra en
privado/actualizaciones.log sin secretos. Si un paso falla, los siguientes siguen con los datos anteriores;
el catálogo solo se reemplaza cuando se generó completo.
"""
import argparse
import os
import re
import signal
import sqlite3
import shutil
import threading
from contextlib import closing
from historico import firmado
import hashlib
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from conexion import ARCHIVOS, Postgres

ROOT = Path(__file__).resolve().parent
REGISTRO = Path(os.getenv("GOOL_DATA", ROOT / "privado")) / "actualizaciones.log"


def anotar(texto):
    linea = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {texto}"
    print(linea, flush=True)
    REGISTRO.parent.mkdir(parents=True, exist_ok=True)
    with REGISTRO.open("a", encoding="utf-8") as f:
        f.write(linea + "\n")


def paso(nombre, argumentos, tope):
    inicio = time.monotonic()
    anotar(f"Inicio de paso {nombre}; límite {tope} s")
    try:
        proc = subprocess.Popen([sys.executable, "-u", "-X", "utf8", *argumentos], cwd=ROOT,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                errors="replace", start_new_session=os.name != "nt")
    except OSError as exc:
        anotar(f"{nombre}: error al iniciar ({type(exc).__name__})")
        return False

    def leer():
        with proc.stdout:
            for linea in proc.stdout:
                # El cuerpo HTTP y los mensajes de librerías pueden contener credenciales.
                # Registrar únicamente el tipo de fallo o estados de nuestro colector.
                fallo = re.match(r"^(?:[\w.]+\.)?(\w+(?:Error|Exception)):", linea)
                estado = re.fullmatch(r"(?:api-football|football-data\.org) /[\w/-]+: (?:HTTP \d+|sin conexión o tiempo de espera agotado)", linea.strip())
                if fallo:
                    anotar(f"{nombre}: {fallo[1]}")
                elif estado:
                    anotar(f"{nombre}: {estado[0]}")

    lector = threading.Thread(target=leer, daemon=True)
    lector.start()
    try:
        codigo = proc.wait(timeout=tope)
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            try:
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=8)
            except (OSError, subprocess.TimeoutExpired):
                pass
        else:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        proc.kill()
        proc.wait(timeout=10)
        codigo = "tiempo agotado"
    lector.join(timeout=2)
    anotar(f"{nombre}: {'correcto' if codigo == 0 else f'falló ({codigo})'} en {time.monotonic() - inicio:.0f} s")
    return codigo == 0


def respaldo_valido():
    for ruta in sorted(ROOT.parent.glob("sportsdata_db.*.dump"), reverse=True):
        firma = Path(str(ruta) + ".sha256")
        if not firma.exists():
            continue
        with ruta.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() == firma.read_text().split()[0].lower():
                return ruta
    return None


def actualizar(args):
    correcto = paso("Datos en vivo", ["vivo.py", "actualizar", "--presupuesto", str(args.presupuesto)], 600)
    anotar("Comprobando las fuentes del catálogo")
    respaldo = respaldo_valido()
    historico = Path(os.getenv("GOOL_HISTORICO", ARCHIVOS / "historico.sqlite"))
    try:
        disponible = (shutil.which("psql") or os.name == "nt") and Postgres().disponible()
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        anotar(f"PostgreSQL no disponible ({type(exc).__name__})")
        disponible = False
    if disponible:
        generar = ["generar.py", "--completar-con", str(respaldo)] if respaldo else ["generar.py"]
    else:
        generar = ["generar.py", "--respaldo", str(respaldo)] if respaldo else None
    if generar is None and firmado(historico):
        generar = ["generar.py", "--historico", str(historico)]
    if generar:
        correcto = paso("Catálogo", generar, 1200) and correcto
    else:
        correcto = False
        anotar("Catálogo: ninguna fuente disponible")
    if not args.sin_noticias:
        correcto = paso("Noticias", ["noticias.py", "--dias", "2", "--max-consultas", "60", "--max-ia", "60"], 1800) and correcto
    return correcto


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--presupuesto", type=int, default=60, help="Llamadas a las API por ejecución")
    parser.add_argument("--sin-noticias", action="store_true")
    args = parser.parse_args()
    REGISTRO.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(REGISTRO.parent / "actualizador.lock.sqlite", timeout=0)) as bloqueo:
        try:
            bloqueo.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            if exc.sqlite_errorcode != sqlite3.SQLITE_BUSY:
                raise
            anotar("Ejecución omitida: otra actualización sigue activa")
            return 0
        anotar("Inicio de la actualización")
        correcto = False
        try:
            correcto = actualizar(args)
        except Exception as exc:
            anotar(f"Actualización interrumpida ({type(exc).__name__})")
        finally:
            anotar("Fin de la actualización" + ("" if correcto else " con errores"))
        return 0 if correcto else 1


if __name__ == "__main__":
    raise SystemExit(main())
