"""Lectura de tablas desde una copia pg_dump sin conectarse a PostgreSQL.

El catálogo de la web se genera con generar.py; este módulo solo lee el respaldo.
"""
import os
import re
import shutil
import subprocess
from pathlib import Path

_ESCAPES = {"\\": "\\", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v"}
_PATRON = re.compile(r"\\(.)")


def restaurador():
    ruta = shutil.which("pg_restore")
    if ruta:
        return ruta
    base = Path(os.getenv("ProgramFiles", "C:/Program Files")) / "PostgreSQL"
    candidatos = sorted(base.glob("*/bin/pg_restore.exe"),
                        key=lambda p: int(p.parents[1].name), reverse=True)
    if candidatos:
        return str(candidatos[0])
    raise SystemExit("Instala pg_restore de PostgreSQL 18 o posterior.")


def _texto(valor):
    """Deshace el escapado del formato de texto de COPY."""
    if valor == r"\N":
        return None
    return _PATRON.sub(lambda m: _ESCAPES.get(m[1], m[1]), valor) if "\\" in valor else valor


def filas(programa, respaldo, tabla, esquema="public"):
    comando = [programa, "--data-only", "--schema", esquema,
               "--table", tabla, "--file=-", str(respaldo)]
    with subprocess.Popen(comando, stdout=subprocess.PIPE, encoding="utf-8") as proceso:
        columnas = None
        for linea in proceso.stdout:
            linea = linea.rstrip("\r\n")
            if columnas is None:
                if linea.startswith(f"COPY {esquema}.{tabla} ("):
                    columnas = linea.split(" (", 1)[1].split(") FROM stdin;")[0].split(", ")
                    columnas = [c.strip('"') for c in columnas]
                continue
            if linea == r"\.":
                columnas = None
                continue
            valores = linea.split("\t")
            if len(valores) != len(columnas):
                raise ValueError(f"Fila COPY incompleta en {tabla}")
            yield dict(zip(columnas, map(_texto, valores)))
        if proceso.wait():
            raise RuntimeError(f"pg_restore falló al leer {tabla}")
