"""Actualización completa de Gool al 90: API → vivo.sqlite → catálogo → noticias.

Se ejecuta a mano o desde el Programador de tareas de Windows (ver README.md). Cada paso se registra en
privado/actualizaciones.log sin secretos. Si un paso falla, los siguientes siguen con los datos anteriores;
el catálogo solo se reemplaza cuando se generó completo.
"""
import argparse
import os
import shutil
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
    REGISTRO.parent.mkdir(exist_ok=True)
    with REGISTRO.open("a", encoding="utf-8") as f:
        f.write(linea + "\n")


def paso(nombre, argumentos, tope):
    inicio = time.time()
    try:
        r = subprocess.run([sys.executable, "-X", "utf8", *argumentos], cwd=ROOT, capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=tope)
        codigo, salida = r.returncode, (r.stdout + r.stderr).strip().splitlines()
    except subprocess.TimeoutExpired:
        codigo, salida = "tiempo agotado", []
    anotar(f"{nombre}: {'correcto' if codigo == 0 else f'falló ({codigo})'} en {time.time() - inicio:.0f} s")
    for linea in salida[-4:]:
        anotar(f"    {linea[:300]}")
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--presupuesto", type=int, default=60, help="Llamadas a las API por ejecución")
    parser.add_argument("--sin-noticias", action="store_true")
    args = parser.parse_args()
    anotar("Inicio de la actualización")
    paso("Datos en vivo", ["vivo.py", "actualizar", "--presupuesto", str(args.presupuesto)], 1800)
    respaldo = respaldo_valido()
    historico = Path(os.getenv("GOOL_HISTORICO", ARCHIVOS / "historico.sqlite"))
    if (shutil.which("psql") or os.name == "nt") and Postgres().disponible():
        generar = ["generar.py", "--completar-con", str(respaldo)] if respaldo else ["generar.py"]
    else:
        generar = ["generar.py", "--respaldo", str(respaldo)] if respaldo else None
    if generar is None and firmado(historico):
        generar = ["generar.py", "--historico", str(historico)]
    if generar:
        paso("Catálogo", generar, 3600)
    else:
        anotar("Catálogo: sin PostgreSQL ni respaldo con SHA-256 válido; se conserva el anterior")
    if not args.sin_noticias:
        paso("Noticias", ["noticias.py", "--dias", "2", "--max-consultas", "60", "--max-ia", "60"], 1800)
    anotar("Fin de la actualización")


if __name__ == "__main__":
    main()
