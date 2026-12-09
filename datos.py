"""Exporta la agenda deportiva de una copia pg_dump sin conectarse a PostgreSQL."""

import argparse
from bisect import bisect_left
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess


LIMA = timezone(timedelta(hours=-5))
MODELO = "logistic-f0-f1-calibrated"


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
                continue
            if linea == r"\.":
                columnas = None
                continue
            valores = linea.split("\t")
            if len(valores) != len(columnas):
                raise ValueError(f"Fila COPY incompleta en {tabla}")
            yield dict(zip(columnas, (None if v == r"\N" else v for v in valores)))
        if proceso.wait():
            raise RuntimeError(f"pg_restore falló al leer {tabla}")


def instante(valor):
    return datetime.fromisoformat(valor).astimezone(timezone.utc) if valor else None


def nombre_entidad(valor):
    # COPY duplica las barras invertidas del JSONB, incluso las comillas escapadas.
    return json.loads(valor.replace("\\\\", "\\"))["original_name"]


def agregar_resultado(historial, local, visitante, dia, goles_local, goles_visitante, nombres):
    for equipo, a_favor, en_contra in ((local, goles_local, goles_visitante),
                                        (visitante, goles_visitante, goles_local)):
        if equipo:
            historial[equipo].append((dia, a_favor, en_contra, *nombres))


def forma_previa(historial, equipo, dia):
    partidos = historial.get(equipo, [])
    fin = bisect_left(partidos, (dia,))
    return partidos[max(0, fin - 5):fin]


def incorporar_forma(programa, respaldo, indice, identidades, fecha):
    fuentes = filas(programa, respaldo, "sources", "football_history")
    api_id = next((f["id"] for f in fuentes if f["slug"] == "api-football"), None)
    mapeo = {f["external_id"]: f["internal_id"]
             for f in filas(programa, respaldo, "mappings", "football_history")
             if f["entity_type"] == "team" and f["source_id"] == api_id}
    internos = {k: mapeo.get(v) for k, v in identidades.items()}
    relevante = set(internos.values()) - {None}
    nombres = {f["id"]: f["name"] for f in filas(programa, respaldo, "teams", "football_history")}
    historico = defaultdict(list)
    for f in filas(programa, respaldo, "matches", "football_history"):
        local, visita = f["home_team_id"], f["away_team_id"]
        if local not in relevante and visita not in relevante:
            continue
        if (f["status"] != "finished" or f["date_precision"] not in ("day", "datetime")
                or not f["match_date"] or f["home_score_ft"] is None or f["away_score_ft"] is None):
            continue
        agregar_resultado(historico, local, visita, f["match_date"][:10],
                          int(f["home_score_ft"]), int(f["away_score_ft"]),
                          (nombres[local], nombres[visita]))
    agenda = defaultdict(list)
    for m in indice.values():
        if m["status"] == "finished" and m["date"] and None not in (m["homeGoals"], m["awayGoals"]):
            agregar_resultado(agenda, m["homeId"], m["awayId"], m["date"], m["homeGoals"], m["awayGoals"],
                              (m["home"], m["away"]))
    for origen in (historico, agenda):
        for partidos in origen.values():
            partidos.sort()
    for partido in indice.values():
        for lado in ("home", "away"):
            equipo = partido[lado + "Id"]
            limite = min(partido["date"] or fecha.isoformat(), (fecha + timedelta(days=1)).isoformat())
            opciones = [forma_previa(historico, internos.get(equipo), limite),
                        forma_previa(agenda, equipo, limite)]
            # Usar la fuente con datos más recientes, sin duplicar encuentros entre proveedores.
            previos = max(opciones, key=lambda s: (s[-1][0] if s else "", len(s)))
            partido[lado + "History"] = [
                {"date": dia, "home": local, "away": visita, "scored": gf, "allowed": gc,
                 "result": "G" if gf > gc else "P" if gf < gc else "E"}
                for dia, gf, gc, local, visita in reversed(previos)]


def exportar(respaldo, salida, fecha):
    firma = Path(str(respaldo) + ".sha256")
    if firma.exists():
        with respaldo.open("rb") as archivo:
            actual = hashlib.file_digest(archivo, "sha256").hexdigest()
        if actual != firma.read_text().split()[0].lower():
            raise ValueError("SHA256 incorrecto: se detuvo la extracción.")
    programa = restaurador()
    indice = {}
    identidades = {}
    for fila in filas(programa, respaldo, "operational_fixtures"):
        inicio = instante(fila["kickoff_utc"])
        for campo in ("home_team", "away_team"):
            equipo = json.loads(fila[campo].replace("\\\\", "\\"))
            if equipo.get("provider") == "api-football":
                identidades[equipo["canonical_id"]] = equipo["provider_id"]
        dia = inicio.astimezone(LIMA).date().isoformat() if inicio else fila["match_date"]
        indice[fila["match_id"]] = {
            "id": fila["match_id"], "date": dia,
            "kickoff": inicio.isoformat() if inicio else None,
            "league": nombre_entidad(fila["competition"]),
            "home": nombre_entidad(fila["home_team"]), "away": nombre_entidad(fila["away_team"]),
            "homeId": fila["home_canonical_id"], "awayId": fila["away_canonical_id"],
            "homeGoals": int(fila["home_score_ft"]) if fila["home_score_ft"] else None,
            "awayGoals": int(fila["away_score_ft"]) if fila["away_score_ft"] else None,
            "status": fila["status"], "prediction": None,
        }
    ultimo = {}
    for fila in filas(programa, respaldo, "operational_prediction_snapshots"):
        clave = fila["canonical_match_id"]
        if clave not in indice or fila["model_id"] != MODELO or fila["origin"] != "LIVE_OPERATIONAL":
            continue
        partido = indice[clave]
        inicio = instante(partido["kickoff"])
        fechas = [instante(fila[c]) for c in ("recorded_at", "generated_at", "feature_as_of")]
        if not inicio or not all(fechas) or max(fechas) >= inicio or inicio != instante(fila["kickoff_utc"]):
            continue
        orden = (fechas[1], fechas[0], fila["snapshot_id"])
        if clave in ultimo and orden <= ultimo[clave]:
            continue
        probs = [float(fila[c]) for c in ("p_home", "p_draw", "p_away")]
        if not all(0 <= p <= 1 for p in probs) or not math.isclose(sum(probs), 1, abs_tol=0.0001):
            continue
        partido["prediction"] = dict(zip(("home", "draw", "away"), probs))
        partido["prediction"].update(model=MODELO, version=fila["model_version"], asOf=fechas[1].isoformat())
        ultimo[clave] = orden
    if not indice:
        raise ValueError("El respaldo no contiene encuentros operativos.")
    incorporar_forma(programa, respaldo, indice, identidades, fecha)
    agenda = sorted(indice.values(), key=lambda p: (p["date"] or "", p["kickoff"] or "", p["id"]))
    contenido = {"updatedAt": fecha.isoformat(), "defaultDate": fecha.isoformat(), "matches": agenda}
    temporal = salida.with_suffix(".json.tmp")
    temporal.write_text(json.dumps(contenido, ensure_ascii=False, allow_nan=False,
                                   separators=(",", ":")), encoding="utf-8")
    temporal.replace(salida)
    print(f"{len(agenda)} partidos, {len(ultimo)} con probabilidades previas al inicio.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("respaldo", type=Path)
    parser.add_argument("--salida", type=Path, default=Path(__file__).with_name("partidos.json"))
    parser.add_argument("--fecha", type=date.fromisoformat, help="Fecha de corte del respaldo, AAAA-MM-DD")
    args = parser.parse_args()
    fecha = args.fecha
    if not fecha:
        etiqueta = re.search(r"\.(\d{8})[-.]", args.respaldo.name)
        if not etiqueta:
            parser.error("Especifica --fecha para un respaldo sin fecha en su nombre.")
        fecha = datetime.strptime(etiqueta.group(1), "%Y%m%d").date()
    exportar(args.respaldo, args.salida, fecha)
