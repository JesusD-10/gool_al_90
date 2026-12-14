"""Lectura privada de PostgreSQL o pg_dump. No escribe en la base de origen."""
import csv
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from datos import filas, restaurador

ROOT = Path(__file__).resolve().parent
ARCHIVOS = Path(os.getenv("GOOL_ARCHIVOS", ROOT))


def entorno():
    values = {}
    envfile = ROOT.parent / ".env"
    if envfile.exists():
        for line in envfile.read_text(encoding="utf-8-sig").splitlines():
            match = re.fullmatch(r"\s*(?:export\s+)?([A-Za-z_]\w*)\s*=\s*(.*)", line)
            if match:
                value = match[2].strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                    value = value[1:-1]
                values[match[1]] = value
    return {**values, **os.environ}


class Archivo:
    def __init__(self, dump):
        self.dump = Path(dump)
        self.program = restaurador()
        self.source = "Respaldo PostgreSQL"

    def filas(self, tabla, esquema="public", columnas=None):
        for row in filas(self.program, self.dump, tabla, esquema):
            yield {k: row[k] for k in columnas} if columnas else row


class HistoricoComplementado:
    """PostgreSQL manda en identidades y resultados. Recupera lecturas deportivas archivadas."""
    def __init__(self, actual, archivo):
        self.actual = actual
        self.archivo = archivo

    def filas(self, tabla, esquema="public", columnas=None):
        if esquema != "public" or tabla not in {
            "operational_fixtures", "operational_prediction_snapshots",
            "operational_odds_snapshots", "api_football_odds",
        }:
            yield from self.actual.filas(tabla, esquema, columnas)
            return
        identificador = {"operational_fixtures": "match_id",
                         "operational_prediction_snapshots": "snapshot_id"}.get(tabla)
        presentes = set()
        for fila in self.actual.filas(tabla, esquema, columnas):
            if identificador:
                presentes.add(fila[identificador])
            yield fila
        # Los mercados se reducen en generar.py a la última lectura válida
        # por partido, casa y selección; ante timestamps iguales gana PostgreSQL.
        for fila in self.archivo.filas(tabla, esquema, columnas):
            if identificador is None or fila[identificador] not in presentes:
                yield fila


class Postgres:
    def __init__(self):
        self.source = "PostgreSQL"
        self.psql = shutil.which("psql") or str(Path(restaurador()).with_name("psql.exe"))
        settings = entorno()
        self.environments = {}
        for schema, key in (("public", "DATABASE_URL"), ("football_history", "HISTORICAL_DATABASE_URL")):
            env = os.environ.copy()
            for var, target in (("POSTGRES_HOST","PGHOST"),("POSTGRES_PORT","PGPORT"),("POSTGRES_USER","PGUSER"),
                                ("POSTGRES_PASSWORD","PGPASSWORD"),("POSTGRES_DB","PGDATABASE")):
                if settings.get(var):
                    env[target] = settings[var]
            url = settings.get(key) or settings.get("DATABASE_URL")
            if url:
                parsed = urlsplit(url)
                if not parsed.scheme.startswith("postgres"):
                    raise ValueError("La URL de la base debe ser de PostgreSQL.")
                for target, val in (("PGHOST",parsed.hostname),("PGPORT",parsed.port),("PGUSER",parsed.username),
                                    ("PGPASSWORD",parsed.password),("PGDATABASE",parsed.path.lstrip("/"))):
                    if val is not None and val != "":
                        env[target] = unquote(str(val))
                sslmode = parse_qs(parsed.query).get("sslmode", [])
                if sslmode:
                    env["PGSSLMODE"] = sslmode[0]
            env.update(PGOPTIONS="-c default_transaction_read_only=on", PGCONNECT_TIMEOUT="5", PGCLIENTENCODING="UTF8")
            self.environments[schema] = env
        csv.field_size_limit(min(sys.maxsize, 2**31-1))

    def disponible(self):
        for schema, table in (("public","operational_fixtures"),("football_history","matches")):
            check = subprocess.run([self.psql, "-X", "-w", "-tA", "-c", f"SELECT count(*) FROM (SELECT 1 FROM {schema}.{table} LIMIT 1) x"],
                                   env=self.environments[schema], capture_output=True, timeout=15)
            if check.returncode or check.stdout.strip() != b"1":
                return False
        return True

    def filas(self, tabla, esquema="public", columnas=None):
        identifiers = [esquema, tabla, *(columnas or [])]
        if not all(re.fullmatch(r"[a-z_][a-z_0-9]*", key) for key in identifiers):
            raise ValueError("Identificador SQL inválido.")
        fields = ",".join(f'"{c}"' for c in columnas) if columnas else "*"
        sql = f"COPY (SELECT {fields} FROM {esquema}.{tabla}) TO STDOUT WITH (FORMAT CSV, HEADER, NULL '__GOOL_NULL__')"
        with subprocess.Popen([self.psql, "-X", "-w", "-q", "-v", "ON_ERROR_STOP=1", "-c", sql],
                              env=self.environments[esquema], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              text=True, encoding="utf8") as proc:
            try:
                for row in csv.DictReader(proc.stdout):
                    yield {k: None if v == "__GOOL_NULL__" else v for k, v in row.items()}
            finally:
                proc.stdout.close()
            if proc.wait():
                raise RuntimeError(f"No se pudo leer {esquema}.{tabla}. Revisa conectividad y permisos SELECT.")
