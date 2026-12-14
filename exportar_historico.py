"""Exporta únicamente las columnas deportivas necesarias. No incluye cuentas ni secretos."""
import argparse
import hashlib
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory

from conexion import Archivo, Postgres
from historico import COLUMNAS, firmado


def exportar(fuente, salida):
    with TemporaryDirectory(dir=salida.parent) as carpeta:
        temporal = Path(carpeta) / "historico.sqlite"
        db = sqlite3.connect(temporal)
        try:
            for tabla, (esquema, columnas) in COLUMNAS.items():
                print(tabla, flush=True)
                db.execute(f"CREATE TABLE {tabla} ({','.join(c + ' TEXT' for c in columnas)})")
                filas = (tuple(f[c] for c in columnas) for f in fuente.filas(tabla, esquema, columnas))
                db.executemany(f"INSERT INTO {tabla} VALUES ({','.join('?' for _ in columnas)})", filas)
            db.commit()
        finally:
            db.close()
        with temporal.open("rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
        firma = Path(carpeta) / "firma"
        firma.write_text(digest + "  " + salida.name + "\n", encoding="ascii")
        temporal.replace(salida)
        firma.replace(Path(str(salida) + ".sha256"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--respaldo", type=Path)
    parser.add_argument("--salida", type=Path, default=Path("historico.sqlite"))
    args = parser.parse_args()
    if args.respaldo and not firmado(args.respaldo):
        parser.error("Falta una firma válida del respaldo")
    exportar(Archivo(args.respaldo) if args.respaldo else Postgres(), args.salida)
