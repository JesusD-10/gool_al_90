"""Genera catalogo.sqlite: agenda, ligas, equipos, clasificaciones, análisis y modelos.

Uso (desde la carpeta gool-al-90):
    python generar.py                                   # PostgreSQL del .env
    python generar.py --respaldo ../sportsdata.dump     # copia pg_dump

Regla central: las características, la forma, el H2H, la clasificación y las noticias de un partido
se calculan con información previa al encuentro. Cada corte mensual ajusta los modelos con
partidos anteriores al primer día del bloque.
"""
import argparse
import hashlib
import json
import inspect
import pickle
import os
import math
import re
import sqlite3
import time
import unicodedata
from bisect import bisect_left
from collections import Counter, defaultdict, deque
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from difflib import get_close_matches
from pathlib import Path

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
import numpy as np

import modelos as M
from historico import HistoricoSQLite, firmado
from conexion import ARCHIVOS, Archivo, HistoricoComplementado, Postgres
from competiciones import POR_PROVEEDOR, ligas_efectivas
from vivo import ligas_agenda, preparar

ROOT = Path(__file__).resolve().parent
LIMA = timezone(timedelta(hours=-5))
INICIO_ENTRENO = "2010-07-01"
INICIO_APILADO = "2025-07-01"
MODELO_OPERATIVO = "logistic-f0-f1-calibrated"
LOCALIA_ELO = 65.0
ALFA = 0.08          # memoria de las medias móviles exponenciales por equipo
ALFA_STATS = 0.12
BETA_LIGA = 0.01     # memoria de la media de goles de cada liga
MIN_PARTIDOS = 8     # partidos previos mínimos para entrenar con un encuentro
STATS = ("shots", "sot", "corners", "cards", "fouls", "poss", "xg")
LOGOS = ("api-football-existing-team-mapping", "espn-existing-team-mapping", None, "",
         "Futbolperuano.com", "FootyStats", "APWin", "national-country-flag-not-federation-crest")
PROVEEDORES = {"api-football": ("api-football",), "football-data.org": ("football-data-org", "football-data-api"),
               "sportmonks": ("sportmonks", "sportmonks-api")}
VACIAS = {"fc", "cf", "sc", "ac", "afc", "cd", "club", "the", "sd", "ud", "rc", "ca", "de", "del", "la", "el",
          "fk", "sk", "bk", "ss", "as", "us", "calcio", "sv", "cp", "ec", "se", "cr", "and", "y", "esporte"}
# Mercados de API-Football con cuota que se comparan con las probabilidades propias.
MERCADOS_EXTRA = {"Goals Over/Under": "goals", "Both Teams Score": "btts", "Corners Over Under": "corners",
                  "Cards Over/Under": "cards"}
FAMILIAS = {"1x2": "1X2 y doble oportunidad", "goals": "Goles (más/menos)", "btts": "Ambos anotan",
            "corners": "Córners", "cards": "Tarjetas"}
VENTAJA_MIN = 0.03
VENTAJA_MAX = 0.35   # una ventaja mayor suele indicar un error del modelo o de la cuota, no una oportunidad
# Tope del stake de Kelly mientras ningún mercado demuestre rendimiento positivo en partidos jugados
# (ver meta.models.valueBets). Subirlo solo con evidencia de varios meses.
STAKE_MAX = 3
ESTADOS = {"finished": "Finalizado", "scheduled": "Programado", "postponed": "Aplazado",
           "cancelled": "Cancelado", "in_progress": "En juego", "pending": "Resultado pendiente",
           "unavailable": "Resultado no disponible"}


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def _int(v):
    return int(float(v)) if v not in (None, "") else None


def _float(v):
    return float(v) if v not in (None, "") else None


def _json(v):
    return json.loads(v) if isinstance(v, str) else v


def _instante(v):
    if not v:
        return None
    t = datetime.fromisoformat(v.replace("Z", "+00:00"))
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


# Letras que NFKD no descompone (Sønderjyske, Ålborg con ligadura, Łódź…).
TRANSLITERAR = str.maketrans({"ø": "o", "Ø": "O", "æ": "ae", "Æ": "AE", "ß": "ss", "ł": "l", "Ł": "L",
                              "đ": "d", "Đ": "D", "œ": "oe", "Œ": "OE", "ı": "i"})
# Palabras de los nombres oficiales largos que no ayudan a distinguir equipos.
RELLENO = VACIAS | {"fr", "af", "fbc", "fbpa", "rcd", "tsg", "pae", "gd", "cs", "es", "boldklub", "fodbold", "ff",
                    "balompie", "clube", "do", "da", "paulista", "alsace", "tilburg", "praia", "real", "madrid",
                    "barcelona", "leeuwarden", "rb", "stade", "olympique"}
# Nombres que ni la normalización ni el parecido resuelven.
EQUIVALENCIAS = {"ca mineiro": "atletico mineiro", "ca paranaense": "athletico paranaense",
                 "pae aek": "aek athens", "stade rennais 1901": "rennes", "nec": "nec nijmegen", "az": "az alkmaar"}


def clave_nombre(texto):
    t = unicodedata.normalize("NFKD", (texto or "").translate(TRANSLITERAR)).encode("ascii", "ignore").decode().lower()
    tokens = re.sub(r"[^a-z0-9 ]+", " ", t).split()
    return " ".join(x for x in tokens if x not in VACIAS) or " ".join(tokens)


def _dias(a, b):
    return (date.fromisoformat(b) - date.fromisoformat(a)).days


# ---------------------------------------------------------------- carga

def estadisticas_partidos(fuente, correspondencias=None):
    stats = {}
    columnas = ["match_id", "team_id", "stats_scope", "possession_pct", "shots_total", "shots_on_target", "corners",
                "fouls", "yellow_cards", "red_cards", "xg"]
    for f in fuente.filas("team_match_stats", "football_history", columnas):
        clave = (int(f["match_id"]), int(f["team_id"]))
        if correspondencias is not None:
            clave = correspondencias.get(clave)
            if clave is None:
                continue
        amarillas, rojas = _int(f["yellow_cards"]), _int(f["red_cards"])
        fila = {"shots": _int(f["shots_total"]), "sot": _int(f["shots_on_target"]), "corners": _int(f["corners"]),
                "fouls": _int(f["fouls"]), "poss": _float(f["possession_pct"]), "xg": _float(f["xg"]),
                "cards": None if amarillas is None and rojas is None else (amarillas or 0) + (rojas or 0)}
        llenos = sum(v is not None for v in fila.values()) + (f["stats_scope"] == "regulation")
        if clave not in stats or llenos > stats[clave][0]:
            stats[clave] = (llenos, fila)
    return {k: v for k, (_, v) in stats.items()}


def cargar(fuente):
    d = {}
    F = fuente.filas
    log("Leyendo países, competiciones, temporadas y equipos")
    paises = {int(f["id"]): f["name"] for f in F("countries", "football_history", ["id", "name"])}
    d["comps"] = {int(f["id"]): {"nombre": f["name"], "slug": f["slug"],
                  "pais": paises.get(_int(f["country_id"])), "tipo": f["kind"]}
                  for f in F("competitions", "football_history", ["id", "slug", "name", "country_id", "kind"])}
    d["temporadas"] = {int(f["id"]): {"comp": int(f["competition_id"]), "etiqueta": f["label"]}
                       for f in F("seasons", "football_history", ["id", "competition_id", "label"])}
    d["equipos"] = {int(f["id"]): {"nombre": f["name"], "pais": paises.get(_int(f["country_id"])),
                                   "ciudad": f["city"], "fundado": _int(f["founded_year"]),
                                   "estadio": _int(f["venue_id"])}
                    for f in F("teams", "football_history", ["id", "name", "country_id", "city", "founded_year", "venue_id"])}
    d["estadios"] = {int(f["id"]): {"nombre": f["name"], "ciudad": f["city"], "capacidad": _int(f["capacity"])}
                     for f in F("venues", "football_history", ["id", "name", "city", "capacity"])}
    logos = {}
    for f in F("team_logos", "football_history", ["team_id", "url", "provider"]):
        orden = LOGOS.index(f["provider"]) if f["provider"] in LOGOS else len(LOGOS)
        t = int(f["team_id"])
        if f["url"] and (t not in logos or orden < logos[t][0]):
            logos[t] = (orden, f["url"])
    d["logos"] = {t: u for t, (_, u) in logos.items()}
    d["alias"] = defaultdict(set)
    nombres = defaultdict(set)
    for f in F("team_aliases", "football_history", ["team_id", "alias"]):
        # Los alias llevan prefijos como "ITA:" o "DEU::club::" antes del nombre.
        alias = (f["alias"] or "").rsplit(":", 1)[-1].strip()
        equipo = int(f["team_id"])
        d["alias"][clave_nombre(alias)].add(equipo)
        nombres[equipo].add(alias)
    for t, e in d["equipos"].items():
        d["alias"][clave_nombre(e["nombre"])].add(t)
        vistos = set()
        e["names"] = []
        for nombre in [e["nombre"], *sorted(nombres[t])]:
            clave = unicodedata.normalize("NFKC", nombre).casefold()
            if sum(c.isalpha() for c in nombre) >= 3 and clave not in vistos:
                e["names"].append(nombre)
                vistos.add(clave)
    fuentes = {f["slug"]: int(f["id"]) for f in F("sources", "football_history", ["id", "slug"])}
    utiles = {fuentes[s] for slugs in PROVEEDORES.values() for s in slugs if s in fuentes}
    d["slug_fuente"] = fuentes
    d["mapeo"], d["mapeo_comp"] = {}, {}
    for f in F("mappings", "football_history", ["entity_type", "source_id", "external_id", "internal_id"]):
        if f["entity_type"] in ("team", "competition") and _int(f["source_id"]) in utiles and f["internal_id"]:
            indice = d["mapeo"] if f["entity_type"] == "team" else d["mapeo_comp"]
            indice[int(f["source_id"]), f["external_id"]] = int(f["internal_id"])

    log("Leyendo partidos históricos")
    partidos = []
    for f in F("matches", "football_history", ["id", "season_id", "home_team_id", "away_team_id", "match_date",
                                                "kickoff_utc", "date_precision", "status", "round", "group_name",
                                                "venue_id", "neutral_venue", "home_score_ft", "away_score_ft",
                                                "home_score_ht", "away_score_ht"]):
        if f["date_precision"] not in ("day", "datetime") or not f["match_date"]:
            continue
        if not f["home_team_id"] or not f["away_team_id"]:
            continue
        gl, gv = _int(f["home_score_ft"]), _int(f["away_score_ft"])
        terminado = f["status"] == "finished" and gl is not None and gv is not None
        if not terminado and f["status"] != "scheduled":
            continue
        temporada = _int(f["season_id"])
        partidos.append({"id": int(f["id"]), "temporada": temporada,
                         "comp": d["temporadas"].get(temporada, {}).get("comp"),
                         "local": int(f["home_team_id"]), "visita": int(f["away_team_id"]),
                         "fecha": f["match_date"][:10], "kickoff": f["kickoff_utc"], "terminado": terminado,
                         "gl": gl, "gv": gv, "htl": _int(f["home_score_ht"]), "htv": _int(f["away_score_ht"]),
                         "ronda": f["round"], "grupo": f["group_name"], "estadio": _int(f["venue_id"]),
                         "neutral": f["neutral_venue"] in ("1", "t", "true")})
    partidos.sort(key=lambda m: (m["fecha"], m["id"]))
    d["partidos"] = partidos
    d["por_id"] = {m["id"]: m for m in partidos}

    log("Leyendo estadísticas de equipo por partido")
    d["stats"] = estadisticas_partidos(fuente)

    log("Leyendo clasificaciones oficiales y noticias")
    d["oficial"] = defaultdict(list)
    for f in F("standings", "football_history", ["season_id", "team_id", "group_name", "snapshot_date", "position",
                                                  "played", "won", "drawn", "lost", "goals_for", "goals_against",
                                                  "goal_difference", "points"]):
        if f["snapshot_date"] and f["season_id"] and f["team_id"]:
            d["oficial"][int(f["season_id"])].append(f)
    d["noticias"] = defaultdict(list)
    for f in F("team_news", "football_history", ["team_id", "title", "url", "published_at", "source"]):
        if f["team_id"] and f["published_at"]:
            d["noticias"][int(f["team_id"])].append(
                {"title": f["title"], "url": f["url"], "publishedAt": f["published_at"], "source": f["source"]})

    log("Leyendo agenda operativa, predicciones y cuotas")
    d["agenda"] = list(F("operational_fixtures", "public", [
        "match_id", "match_date", "status", "venue", "round", "kickoff_utc", "home_score_ft", "away_score_ft",
        "home_score_ht", "away_score_ht", "home_team", "away_team", "competition", "season"]))
    ids = {f["match_id"] for f in d["agenda"]}
    d["pred_operativa"] = [f for f in F("operational_prediction_snapshots", "public", [
        "snapshot_id", "canonical_match_id", "model_id", "model_version", "origin", "recorded_at", "generated_at",
        "feature_as_of", "kickoff_utc", "p_home", "p_draw", "p_away"]) if f["canonical_match_id"] in ids]
    d["cuotas"] = [f for f in F("operational_odds_snapshots", "public", [
        "canonical_match_id", "bookmaker_slug", "market_type", "observed_at", "is_prematch", "is_complete",
        "odds_home", "odds_draw", "odds_away", "normalized_home", "normalized_draw", "normalized_away"])
                   if f["canonical_match_id"] in ids and f["market_type"] == "1X2"]
    d["cuotas_extra"] = [f for f in F("api_football_odds", "public", [
        "fixture_external_id", "bookmaker_name", "market_name", "selection", "decimal_odds", "received_at"])
                         if f["market_name"] in MERCADOS_EXTRA and f"af-{f['fixture_external_id']}" in ids]
    log(f"Cuotas de goles, ambos anotan, córners y tarjetas: {len(d['cuotas_extra'])} registros")
    cargar_vivo(d)
    return d


# ---------------------------------------------------------------- datos en vivo (vivo.sqlite, base propia)

RUTA_VIVO = ARCHIVOS / "vivo.sqlite"
CAMPOS_VIVO = {"posesion": "poss", "remates": "shots", "remates_arco": "sot", "remates_fuera": "shotsOff",
               "bloqueados": "blocked", "corners": "corners", "faltas": "fouls", "amarillas": "yellow",
               "rojas": "red", "fueras_juego": "offsides", "atajadas": "saves", "pases": "passes",
               "pases_precisos": "passesAccurate", "xg": "xg"}
PREFIJO_VIVO = {"api-football": "af-", "football-data.org": ""}


def competicion_historica(d, c):
    # El slug versionado también identifica competiciones sin mapeo del proveedor.
    comp = d["mapeo_comp"].get((d["slug_fuente"].get("api-football"), str(c.af)))
    if comp is None and c.fd:
        for fuente in PROVEEDORES["football-data.org"]:
            comp = d["mapeo_comp"].get((d["slug_fuente"].get(fuente), str(c.fd)))
            if comp is not None:
                break
    if comp is None:
        comp = next((i for i, v in d["comps"].items() if v.get("slug") == c.slug), None)
    if comp is None:
        candidatos = [(clave_nombre(v["nombre"]), i) for i, v in d["comps"].items()
                      if clave_nombre(v["pais"]) == clave_nombre(c.pais) and v["tipo"] == c.tipo]
        nombres = get_close_matches(clave_nombre(c.nombre), [n for n, _ in candidatos], n=2, cutoff=.88)
        if len(nombres) == 1:
            comp = next(i for n, i in candidatos if n == nombres[0])
    if comp is None:
        comp = 900000 + c.af
        d["comps"][comp] = dict(nombre=c.nombre, pais=c.pais, tipo=c.tipo, slug=c.slug, sintetica=True)
    elif not d["comps"][comp]["pais"]:
        d["comps"][comp]["pais"] = c.pais
    return comp


def temporada_vivo(d, c, temporada):
    comp = competicion_historica(d, c)
    anio = int(temporada)
    etiquetas = [str(anio), f"{anio}/{anio+1}"]
    if c.pais not in ("Argentina", "Perú", "Brasil", "Ecuador", "Colombia", "Bolivia", "Estados Unidos", "Internacional"):
        etiquetas.reverse()
    for etiqueta in etiquetas:
        for sid, s in d["temporadas"].items():
            if s["comp"] == comp and s["etiqueta"] == etiqueta:
                return sid
    sid = (900000 + c.af) * 10000 + anio
    d["temporadas"][sid] = {"comp": comp, "etiqueta": str(anio)}
    return sid


def cargar_vivo(d, ruta=None):
    """Añade a la agenda los partidos de vivo.sqlite y actualiza estado y marcador de los que ya estaban.
    Guarda estadísticas, eventos, alineaciones y cuotas prepartido por ID de partido de la agenda."""
    ruta = RUTA_VIVO if ruta is None else ruta
    d.update(minutos={}, vivo_stats={}, vivo_eventos={}, vivo_alineaciones={}, vivo_equipos={})
    if not ruta.exists():
        return 0
    import sqlite3 as _sql
    db = _sql.connect(ruta.resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = _sql.Row
    competiciones = {}
    for f in d["agenda"]:
        c = _json(f["competition"])
        if c.get("provider") and c.get("provider_id") is not None:
            competiciones[(c["provider"].lower(), str(c["provider_id"]))] = f["competition"]
    por_id = {f["match_id"]: f for f in d["agenda"]}
    nuevos = 0
    temporadas = {}
    for p in db.execute("SELECT * FROM partidos"):
        prov = p["proveedor"]
        ident = PREFIJO_VIVO[prov] + str(p["id_proveedor"])
        comp = competiciones.get((prov, str(p["liga_proveedor"])))
        registro = POR_PROVEEDOR[prov].get(str(p["liga_proveedor"]))
        if comp is None and registro:
            comp = {"provider": prov, "provider_id": p["liga_proveedor"], "original_name": registro.nombre}
        if comp is None:
            continue
        if "minuto" in p.keys() and p["minuto"] is not None:
            d["minutos"][ident] = p["minuto"]
        estado = p["estado"]
        fila = por_id.get(ident)
        if fila is None:
            fila = {"match_id": ident, "match_date": p["fecha"], "venue": p["estadio"], "round": p["ronda"],
                    "home_team": {"provider": prov, "provider_id": p["local_proveedor"], "original_name": p["local_nombre"]},
                    "away_team": {"provider": prov, "provider_id": p["visita_proveedor"], "original_name": p["visita_nombre"]},
                    "competition": comp}
            d["agenda"].append(fila)
            por_id[ident] = fila
            nuevos += 1
        if registro:
            clave = (registro.af, p["temporada"])
            if clave not in temporadas:
                temporadas[clave] = temporada_vivo(d, registro, p["temporada"])
            fila["temporada_vivo"] = temporadas[clave]
        for campo, lado in (("home_team", "local"), ("away_team", "visita")):
            equipo = _json(fila[campo])
            for atributo, columna in (("country", lado + "_pais"), ("logo", lado + "_logo")):
                if columna in p.keys() and p[columna]:
                    equipo[atributo] = p[columna]
            fila[campo] = equipo
        fila.update(status=estado, kickoff_utc=p["kickoff_utc"], home_score_ft=p["goles_local"],
                    away_score_ft=p["goles_visita"], home_score_ht=p["ht_local"], away_score_ht=p["ht_visita"])
        d["vivo_equipos"][ident] = (str(p["local_proveedor"]), str(p["visita_proveedor"]))
    for r in db.execute("SELECT * FROM estadisticas WHERE equipo_proveedor<>''"):
        ident = PREFIJO_VIVO[r["proveedor"]] + str(r["id_proveedor"])
        d["vivo_stats"].setdefault(ident, {})[str(r["equipo_proveedor"])] = {
            CAMPOS_VIVO[k]: r[k] for k in CAMPOS_VIVO}
    for r in db.execute("SELECT * FROM eventos ORDER BY minuto, extra"):
        ident = PREFIJO_VIVO[r["proveedor"]] + str(r["id_proveedor"])
        d["vivo_eventos"].setdefault(ident, []).append(dict(r))
    for r in db.execute("SELECT * FROM alineaciones"):
        ident = PREFIJO_VIVO[r["proveedor"]] + str(r["id_proveedor"])
        d["vivo_alineaciones"].setdefault(ident, {})[str(r["equipo_proveedor"])] = dict(r)
    # Cuotas prepartido de API-Football: 1X2 al formato de operational_odds_snapshots y el resto al de api_football_odds.
    unox2 = defaultdict(dict)
    for r in db.execute("SELECT * FROM cuotas WHERE proveedor='api-football'"):
        if r["mercado"] in MERCADOS_EXTRA:
            d["cuotas_extra"].append({"fixture_external_id": str(r["id_proveedor"]), "bookmaker_name": r["casa"],
                                      "market_name": r["mercado"], "selection": r["seleccion"],
                                      "decimal_odds": r["cuota"], "received_at": r["observado"]})
        elif r["mercado"] == "Match Winner" and r["seleccion"] in ("Home", "Draw", "Away"):
            unox2[(str(r["id_proveedor"]), r["casa"], r["observado"])][r["seleccion"]] = r["cuota"]
    for (fixture, casa, visto), c in unox2.items():
        if len(c) == 3:
            inv = [1 / c["Home"], 1 / c["Draw"], 1 / c["Away"]]
            d["cuotas"].append({"canonical_match_id": "af-" + fixture, "bookmaker_slug": "vivo-" + casa,
                                "market_type": "1X2", "observed_at": visto, "is_prematch": "t", "is_complete": "t",
                                "odds_home": c["Home"], "odds_draw": c["Draw"], "odds_away": c["Away"],
                                "normalized_home": inv[0] / sum(inv), "normalized_draw": inv[1] / sum(inv),
                                "normalized_away": inv[2] / sum(inv)})
    db.close()
    log(f"Datos en vivo: {nuevos} partidos nuevos en la agenda, {len(d['vivo_stats'])} con estadísticas reales")
    return nuevos


def recuperar_finales(archivo, d, agenda, fecha_corte):
    """Cruza marcadores pendientes por edición, fecha y ambos clubes. Los IDs de partido difieren entre copias."""
    def filas(tabla, *columnas):
        return archivo.filas(tabla, "football_history", list(columnas))

    paises = {r["id"]: r["name"] for r in filas("countries", "id", "name")}
    slugs = {r["id"]: r["slug"] for r in filas("competitions", "id", "slug")}
    ediciones = {r["id"]: (slugs.get(r["competition_id"]), r["label"])
                 for r in filas("seasons", "id", "competition_id", "label")}
    clubes = {int(r["id"]): ({clave_nombre(r["name"])}, paises.get(r["country_id"]))
              for r in filas("teams", "id", "name", "country_id")}
    for r in filas("team_aliases", "team_id", "alias"):
        equipo = clubes.get(_int(r["team_id"]))
        alias = (r["alias"] or "").rsplit(":", 1)[-1].strip()
        if equipo and alias:
            equipo[0].add(clave_nombre(alias))
    por_dia = defaultdict(list)
    nombres = {}
    for e in agenda:
        incompleto = e["estado"] == "finished" and None in (e.get("gl"), e.get("gv"))
        if (not incompleto and e["estado"] not in ("pending", "scheduled")) or e["fecha"] > fecha_corte.isoformat():
            continue
        temporada = d["temporadas"].get(e["temporada"])
        if not temporada or not e["local"] or not e["visita"]:
            continue
        edicion = (d["comps"][temporada["comp"]]["slug"], temporada["etiqueta"])
        fecha = date.fromisoformat(e["fecha"])
        for desfase in (-1, 0, 1):
            por_dia[edicion, (fecha + timedelta(days=desfase)).isoformat()].append(e)
        for t in (e["local"], e["visita"]):
            nombres[t] = {clave_nombre(n) for n in d["equipos"][t]["names"]}

    def coincide(archivado, vigente):
        aliases, pais = clubes.get(archivado, (set(), None))
        comunes = aliases & nombres[vigente]
        pais_actual = d["equipos"][vigente]["pais"]
        if pais and pais_actual and pais != pais_actual:
            # El histórico registra AS Monaco por su sede y algunas fuentes por su federación.
            return {pais, pais_actual} == {"Francia", "Mónaco"} and clave_nombre("AS Monaco") in comunes
        return any(len(n) >= 4 for n in comunes) or (archivado == vigente and bool(comunes))

    opciones = defaultdict(list)
    for r in filas("matches", "id", "season_id", "match_date", "date_precision", "home_team_id", "away_team_id",
                   "status", "home_score_ft", "away_score_ft", "home_score_ht", "away_score_ht"):
        if (r["status"] != "finished" or r["date_precision"] not in ("day", "datetime")
                or r["home_score_ft"] is None or r["away_score_ft"] is None):
            continue
        for e in por_dia.get((ediciones.get(r["season_id"]), r["match_date"]), ()):
            if coincide(_int(r["home_team_id"]), e["local"]) and coincide(_int(r["away_team_id"]), e["visita"]):
                opciones[e["id"]].append(r)
    usados = Counter(r["id"] for rs in opciones.values() for r in rs)
    recuperados = []
    for e in agenda:
        rs = opciones.get(e["id"], ())
        if len(rs) == 1 and usados[rs[0]["id"]] == 1:
            r = rs[0]
            e.update(estado="finished", gl=int(r["home_score_ft"]), gv=int(r["away_score_ft"]),
                     htl=_int(r["home_score_ht"]), htv=_int(r["away_score_ht"]), fecha_archivo=r["match_date"])
            recuperados.append((e, r))
    log(f"Marcadores finales recuperados del histórico verificado del respaldo: {len(recuperados)}")
    return recuperados


def vivo_al_historico(d, agenda):
    """Los resultados que solo llegaron por las API entran al histórico con su fecha real, para que el Elo,
    la forma, el H2H y la clasificación de los partidos posteriores los tengan en cuenta (nunca los anteriores)."""
    siguiente = max(d["por_id"], default=0) + 10_000_000
    nuevos = completados = 0
    for e in agenda:
        if e["estado"] != "finished" or e["gl"] is None or e["gv"] is None or not (e["local"] and e["visita"]):
            continue
        if e["hist"]:
            m = d["por_id"][e["hist"]]
            if not m["terminado"]:
                m.update(terminado=True, gl=e["gl"], gv=e["gv"], htl=e["htl"], htv=e["htv"])
                completados += 1
        else:
            m = {"id": siguiente, "temporada": e["temporada"],
                 "comp": d["temporadas"].get(e["temporada"], {}).get("comp") if e["temporada"] else None,
                 "local": e["local"], "visita": e["visita"], "fecha": e.get("fecha_archivo", e["fecha"]), "kickoff": e["kickoff"],
                 "terminado": True, "gl": e["gl"], "gv": e["gv"], "htl": e["htl"], "htv": e["htv"],
                 "ronda": e["ronda"], "grupo": None, "estadio": None, "neutral": False}
            d["partidos"].append(m)
            d["por_id"][siguiente] = m
            e["hist"] = siguiente
            siguiente += 1
            nuevos += 1
        # Estadísticas reales de vivo para el motor (medias de remates, córners y tarjetas) si el histórico no las tiene.
        lados = d["vivo_equipos"].get(e["id"])
        reales = d["vivo_stats"].get(e["id"], {})
        if lados:
            for t, prov in ((e["local"], lados[0]), (e["visita"], lados[1])):
                v = reales.get(prov)
                if v and (m["id"], t) not in d["stats"]:
                    tarjetas = None if v["yellow"] is None and v["red"] is None else (v["yellow"] or 0) + (v["red"] or 0)
                    d["stats"][(m["id"], t)] = {"shots": v["shots"], "sot": v["sot"], "corners": v["corners"],
                                                "fouls": v["fouls"], "poss": v["poss"], "xg": v["xg"], "cards": tarjetas}
    if nuevos or completados:
        d["partidos"].sort(key=lambda m: (m["fecha"], m["id"]))
        log(f"Histórico ampliado con datos en vivo: {nuevos} resultados nuevos y {completados} completados")


def detalle_vivo(d, e):
    """Estadísticas, eventos y alineaciones reales del partido (o de sus alias) desde vivo.sqlite."""
    for ident in e["alias"]:
        lados = d["vivo_equipos"].get(ident)
        if not lados:
            continue
        lado = {lados[0]: "home", lados[1]: "away"}
        stats = d["vivo_stats"].get(ident, {})
        post = {lado[k]: v for k, v in stats.items() if k in lado} or None
        eventos = [{"minute": r["minuto"], "extra": r["extra"], "team": lado.get(str(r["equipo_proveedor"])),
                    "type": r["tipo"], "detail": r["detalle"], "player": r["jugador"], "assist": r["asistencia"]}
                   for r in d["vivo_eventos"].get(ident, [])]
        alineaciones = {}
        for k, r in d["vivo_alineaciones"].get(ident, {}).items():
            if k in lado:
                alineaciones[lado[k]] = {"formation": r["formacion"], "coach": r["entrenador"],
                                         "startXI": json.loads(r["titulares"] or "[]"),
                                         "substitutes": json.loads(r["suplentes"] or "[]")}
        if post or eventos or alineaciones:
            return post, eventos, alineaciones or None
    return None, [], None


# ---------------------------------------------------------------- motor de características

class Motor:
    """Recorre el histórico en orden y mantiene el estado de cada equipo antes de cada fecha."""

    def __init__(self, europeas=()):
        self.europeas = set(europeas)
        self.elo_liga = defaultdict(lambda: 1500.)
        self.eq = {}
        self.lg = {}

    def _liga(self, c):
        return self.lg.setdefault(c, {"h": 1.45, "a": 1.15})

    def _eq(self, t, liga):
        if t not in self.eq:
            media = (liga["h"] + liga["a"]) / 2
            self.eq[t] = {"elo": 1500.0, "n": 0, "gf": media, "ga": media, "ult": deque(maxlen=5),
                          "calendario": deque(maxlen=32), "fecha": None, "st": {}, "stn": 0}
        return self.eq[t]

    def caracteristicas(self, h, a, comp, fecha, neutral=False):
        lg = self._liga(comp)
        eh, ea = self._eq(h, lg), self._eq(a, lg)
        media = (lg["h"] + lg["a"]) / 2

        def fuerza(valor, n):
            return (n * valor / media + 3) / (n + 3)

        lam_h = lg["h"] * fuerza(eh["gf"], eh["n"]) * fuerza(ea["ga"], ea["n"])
        lam_a = lg["a"] * fuerza(ea["gf"], ea["n"]) * fuerza(eh["ga"], eh["n"])
        if neutral:
            lam_h = lam_a = (lam_h + lam_a) / 2
        f = {"elo_h": eh["elo"], "elo_a": ea["elo"],
             "elo_d": eh["elo"] - ea["elo"] + (0 if neutral else LOCALIA_ELO),
             "lam_h": min(max(lam_h, 0.15), 5.0), "lam_a": min(max(lam_a, 0.15), 5.0),
             "pts_h": np.mean([p for p, _ in eh["ult"]]) if eh["ult"] else 1.35,
             "pts_a": np.mean([p for p, _ in ea["ult"]]) if ea["ult"] else 1.35,
             "gd_h": np.mean([g for _, g in eh["ult"]]) if eh["ult"] else 0.0,
             "gd_a": np.mean([g for _, g in ea["ult"]]) if ea["ult"] else 0.0,
             "rest_h": min(_dias(eh["fecha"], fecha), 21) if eh["fecha"] else 21,
             "rest_a": min(_dias(ea["fecha"], fecha), 21) if ea["fecha"] else 21,
             "n_h": eh["n"], "n_a": ea["n"], "stn_h": eh["stn"], "stn_a": ea["stn"]}
        dia = date.fromisoformat(fecha).toordinal()
        for lado, equipo in (("h", eh), ("a", ea)):
            f["carga_" + lado] = sum(dia - d <= 14 for d, _ in equipo["calendario"])
            f["europa_" + lado] = int(any(dia - d <= 7 and europea for d, europea in equipo["calendario"]))
        f["elo_liga"] = self.elo_liga[comp, h] - self.elo_liga[comp, a]
        for k in STATS:
            for lado, e in (("h", eh), ("a", ea)):
                par = e["st"].get(k)
                f[f"{k}_f_{lado}"] = par[0] if par else None
                f[f"{k}_c_{lado}"] = par[1] if par else None
        return f

    def actualizar(self, m, stats):
        lg = self._liga(m["comp"])
        h, a = self._eq(m["local"], lg), self._eq(m["visita"], lg)
        gl, gv = m["gl"], m["gv"]
        esperado = 1 / (1 + 10 ** (-(h["elo"] - a["elo"] + (0 if m["neutral"] else LOCALIA_ELO)) / 400))
        real = 1.0 if gl > gv else 0.5 if gl == gv else 0.0
        delta = 20 * (math.log(abs(gl - gv) + 1) + 1) * (real - esperado)
        c = m["comp"]
        dl = self.elo_liga[c, m["local"]] - self.elo_liga[c, m["visita"]]
        cambio = 20 * (real - 1 / (1 + 10 ** (-(dl + (0 if m["neutral"] else LOCALIA_ELO)) / 400)))
        self.elo_liga[c, m["local"]] += cambio
        self.elo_liga[c, m["visita"]] -= cambio
        dia = date.fromisoformat(m["fecha"])
        for equipo in (h, a):
            equipo["calendario"].append((dia.toordinal(), c in self.europeas and dia.weekday() in (1, 2, 3)))
        h["elo"] += delta
        a["elo"] -= delta
        lg["h"] += BETA_LIGA * (gl - lg["h"])
        lg["a"] += BETA_LIGA * (gv - lg["a"])
        for e, gf, ga, t, rival in ((h, gl, gv, m["local"], m["visita"]), (a, gv, gl, m["visita"], m["local"])):
            e["gf"] += ALFA * (gf - e["gf"])
            e["ga"] += ALFA * (ga - e["ga"])
            e["n"] += 1
            e["ult"].append((3 if gf > ga else 1 if gf == ga else 0, gf - ga))
            e["fecha"] = m["fecha"]
            propio, ajeno = stats.get((m["id"], t)), stats.get((m["id"], rival))
            if propio and ajeno:
                e["stn"] += 1
                for k in STATS:
                    if propio[k] is None or ajeno[k] is None:
                        continue
                    previo = e["st"].get(k)
                    e["st"][k] = ((propio[k], ajeno[k]) if previo is None else
                                  (previo[0] + ALFA_STATS * (propio[k] - previo[0]),
                                   previo[1] + ALFA_STATS * (ajeno[k] - previo[1])))


VECTOR = ["elo_d", "elo_h", "elo_a", "lam_h", "lam_a", "pts_h", "pts_a", "gd_h", "gd_a", "rest_h", "rest_a",
          "shots_f_h", "shots_c_h", "shots_f_a", "shots_c_a", "sot_f_h", "sot_c_h", "sot_f_a", "sot_c_a",
          "corners_f_h", "corners_c_a", "corners_f_a", "corners_c_h"]


def vector(f, medias):
    return [f[k] if f.get(k) is not None else medias[k] for k in VECTOR]


# ---------------------------------------------------------------- agenda

def resolver_agenda(d, fecha_corte):
    # Correspondencias auditadas en SportDataIA/services/identity/football_data_mapping.py.
    # Se coteja el nombre de destino para no aplicar un ID a otra versión del histórico.
    revisados_fd = {"81": (197, "Barcelona"), "1766": (637, "Atletico-MG"),
                    "610": (940, "Galatasaray"), "2016": (987, "LASK"),
                    "5721": (2850, "Bodo/Glimt"), "930": (965, "Slavia Praha"),
                    "1899": (1556, "AEK Athens")}
    indice_pares = defaultdict(list)
    por_equipo = defaultdict(list)
    for m in d["partidos"]:
        indice_pares[frozenset((m["local"], m["visita"]))].append(m)
        por_equipo[m["local"]].append(m)
        por_equipo[m["visita"]].append(m)

    nombres_equipo = defaultdict(set)
    for clave, ids in d["alias"].items():
        for t in ids:
            nombres_equipo[t].add(clave)
    for t, e in d["equipos"].items():
        nombres_equipo[t].add(clave_nombre(e["nombre"]))

    traducciones = dict(zip(
        "peru|germany|spain|england|france|italy|netherlands|brazil|usa|united states|denmark|belgium|switzerland|sweden|poland|norway|japan|ireland|finland|ukraine|russia|romania|greece|turkey|czech republic|slovakia|wales".split("|"),
        "peru|alemania|espana|inglaterra|francia|italia|paises bajos|brasil|estados unidos|estados unidos|dinamarca|belgica|suiza|suecia|polonia|noruega|japon|irlanda|finlandia|ucrania|rusia|rumania|grecia|turquia|chequia|eslovaquia|gales".split("|")))

    def pais_clave(pais):
        clave = clave_nombre(pais)
        return traducciones.get(clave, clave)

    def compatible(t, pais):
        return not pais or pais_clave(d["equipos"][t]["pais"]) == pais_clave(pais)

    def resolver(equipo):
        fuentes = [d["slug_fuente"].get(s) for s in PROVEEDORES.get((equipo.get("provider") or "").lower(), ())]
        for fuente in fuentes:
            t = d["mapeo"].get((fuente, str(equipo.get("provider_id"))))
            if t and (not d["equipos"][t].get("pais") or compatible(t, equipo.get("country"))):
                return t
        revisado = revisados_fd.get(str(equipo.get("provider_id"))) if equipo.get("provider") == "football-data.org" else None
        if revisado:
            t, nombre = revisado
            if clave_nombre(d["equipos"].get(t, {}).get("nombre")) == clave_nombre(nombre) and compatible(t, equipo.get("country")):
                return t
        candidatos = d["alias"].get(clave_nombre(equipo.get("original_name")), set())
        candidatos = {t for t in candidatos if compatible(t, equipo.get("country"))}
        if len(candidatos) == 1:
            return next(iter(candidatos))
        return candidatos or None

    def nucleo(texto):
        return {x for x in clave_nombre(texto).split() if x not in RELLENO and not x.isdigit()}

    def parecido(a, b):
        """Coincidencia de palabras, aceptando prefijos (Cambuur ~ Cambuur-Leeuwarden, Troyes ~ ESTAC Troyes)."""
        if not a or not b:
            return 0.0
        comunes = sum(1 for x in a if any(x == y or (min(len(x), len(y)) >= 4 and (x.startswith(y) or y.startswith(x)))
                                         for y in b))
        return comunes / max(len(a), len(b))

    def aproximado(equipo, rival, fecha, copa):
        """Equipo sin enlace exacto: se busca solo entre quienes jugaron contra su rival en los 18 meses previos,
        para no confundir homónimos de otros países."""
        nombre, pais = equipo.get("original_name"), equipo.get("country")
        clave = EQUIVALENCIAS.get(clave_nombre(nombre))
        if clave and len(d["alias"].get(clave, ())) == 1:
            t = next(iter(d["alias"][clave]))
            if compatible(t, pais):
                return t
        if copa and not pais:
            return None
        if not rival or isinstance(rival, set):
            return None
        rivales = {m["visita"] if m["local"] == rival else m["local"] for m in por_equipo.get(rival, [])
                   if 0 < _dias(m["fecha"], fecha) <= 550}
        objetivo = nucleo(EQUIVALENCIAS.get(clave_nombre(nombre), nombre))
        puntos = sorted(((max(parecido(objetivo, nucleo(n)) for n in nombres_equipo[t]), t) for t in rivales
                         if t in nombres_equipo and compatible(t, pais)), reverse=True)
        if puntos and puntos[0][0] >= 0.5 and (len(puntos) == 1 or puntos[1][0] < puntos[0][0]):
            return puntos[0][1]
        return None

    def elegir(candidatos, fecha, copa, liga):
        """Entre varios homónimos, el que jugó más cerca de la fecha del partido."""
        if not isinstance(candidatos, set):
            return candidatos
        if copa:
            # Una participación anterior en la competición permite desambiguar un alias
            # compartido (p. ej., Barcelona en España y Ecuador) sin usar el país de la copa.
            participantes = [t for t in candidatos if liga is not None and any(
                m["comp"] == liga and m["terminado"] and 0 < _dias(m["fecha"], fecha) <= 550
                for m in por_equipo.get(t, ()))]
            return participantes[0] if len(participantes) == 1 else None
        mejor = None
        for t in candidatos:
            jugados = por_equipo.get(t, [])
            if jugados:
                distancia = min(abs(_dias(m["fecha"], fecha)) for m in jugados[-30:])
                if mejor is None or distancia < mejor[0]:
                    mejor = (distancia, t)
        return mejor[1] if mejor and mejor[0] < 400 else None

    def por_pais(nombre, pais, fecha):
        """Último recurso: equipos del país de la liga que jugaron en el último año y medio."""
        objetivo = nucleo(EQUIVALENCIAS.get(clave_nombre(nombre), nombre))
        puntos = sorted(((max(parecido(objetivo, nucleo(n)) for n in nombres_equipo[t]), t) for t in activos
                         if t in nombres_equipo and compatible(t, pais)), reverse=True)
        if puntos and puntos[0][0] >= 0.5 and (len(puntos) == 1 or puntos[1][0] < puntos[0][0]):
            return puntos[0][1]
        return None

    # Primera pasada: enlace exacto y, si falta un equipo, parecido entre los rivales del otro.
    filas = []
    ligas_registro = {}
    temporadas_confirmadas = {}
    for f in d["agenda"]:
        if f.get("temporada_vivo") and f.get("season"):
            c, s = _json(f["competition"]), _json(f["season"])
            temporadas_confirmadas[c.get("provider"), c.get("provider_id"), s.get("provider_id")] = f["temporada_vivo"]
    for f in d["agenda"]:
        inicio = _instante(f["kickoff_utc"])
        fecha = inicio.astimezone(LIMA).date().isoformat() if inicio else (f["match_date"] or "")[:10]
        if not fecha:
            continue
        local, visita, comp = _json(f["home_team"]), _json(f["away_team"]), _json(f["competition"])
        registro = POR_PROVEEDOR.get((comp.get("provider") or "").lower(), {}).get(str(comp.get("provider_id")))
        copa = registro and (registro.tipo == "cup" or registro.pais in ("Europa", "Internacional"))
        liga = None
        if registro:
            if registro.af not in ligas_registro:
                ligas_registro[registro.af] = competicion_historica(d, registro)
            liga = ligas_registro[registro.af]
            f["liga_registro"] = liga
            if not f.get("temporada_vivo") and f.get("season"):
                s = _json(f["season"])
                f["temporada_vivo"] = temporadas_confirmadas.get(
                    (comp.get("provider"), comp.get("provider_id"), s.get("provider_id")))
                if not f["temporada_vivo"] and comp.get("provider") == "api-football" and re.fullmatch(r"(19|20)\d{2}", str(s.get("provider_id"))):
                    f["temporada_vivo"] = temporada_vivo(d, registro, s["provider_id"])
        h, a = elegir(resolver(local), fecha, copa, liga), elegir(resolver(visita), fecha, copa, liga)
        if not h:
            h = aproximado(local, a, fecha, copa)
        if not a:
            a = aproximado(visita, h, fecha, copa)
        if not h:
            h = aproximado(local, a, fecha, copa)
        filas.append((f, inicio, fecha, local, visita, comp, h, a, copa))
    # Segunda pasada: el mismo nombre ya resuelto en otro partido, o un equipo del país de la liga.
    conocidos, paises = defaultdict(set), defaultdict(Counter)
    identidades = defaultdict(set)
    for f, _, _, local, visita, comp, h, a, copa in filas:
        for eq, t in ((local, h), (visita, a)):
            if t:
                conocidos[eq.get("original_name")].add(t)
                identidades[eq.get("provider"), str(eq.get("provider_id"))].add(t)
                pais = d["equipos"].get(t, {}).get("pais")
                if pais:
                    paises[comp.get("original_name")][pais] += 1
    limite = (fecha_corte - timedelta(days=550)).isoformat()
    activos = {t for m in d["partidos"] if m["fecha"] >= limite for t in (m["local"], m["visita"])}
    agenda = []
    enlazados = 0
    def completar(t, eq, pais, copa, f):
        if t:
            return t
        candidatos = identidades[eq.get("provider"), str(eq.get("provider_id"))]
        if not candidatos and not copa:
            candidatos = conocidos[eq.get("original_name")]
        candidatos = {t for t in candidatos if compatible(t, eq.get("country"))}
        if len(candidatos) == 1:
            return next(iter(candidatos))
        buscar = eq.get("country") or (not copa and pais)
        if buscar:
            t = por_pais(eq.get("original_name"), buscar, fecha)
            if t:
                return t
        if f["match_id"] in d["vivo_equipos"]:
            # IDs positivos para las rutas Flask, con espacios separados por proveedor.
            t = 10_000_000_000 + 2 * int(eq["provider_id"]) + (eq["provider"] == "football-data.org")
            nombre = eq["original_name"]
            d["equipos"].setdefault(t, dict(nombre=nombre, names=[nombre], pais=eq.get("country"), sintetico=True))
            if eq.get("logo"):
                d["logos"][t] = eq["logo"]
            return t

    for f, inicio, fecha, local, visita, comp, h, a, copa in filas:
        conteo = paises.get(comp.get("original_name"))
        pais = conteo.most_common(1)[0][0] if conteo and conteo.most_common(1)[0][1] >= 0.7 * sum(conteo.values()) else None
        h = completar(h, local, pais, copa, f)
        a = completar(a, visita, pais, copa, f)
        h, a = h or None, a or None
        e = {"id": f["match_id"], "fecha": fecha, "kickoff": inicio.isoformat() if inicio else None,
             "liga_op": comp.get("original_name") or "Competición", "local_op": local.get("original_name"),
             "visita_op": visita.get("original_name"), "estado": f["status"], "gl": _int(f["home_score_ft"]),
             "gv": _int(f["away_score_ft"]), "htl": _int(f["home_score_ht"]), "htv": _int(f["away_score_ht"]),
             "ronda": f["round"], "estadio_op": f["venue"], "local": h, "visita": a, "hist": None, "temporada": None}
        # Enlace con el histórico: mismo par de equipos con una diferencia máxima de dos días.
        if h and a:
            opciones = [m for m in indice_pares.get(frozenset((h, a)), []) if abs(_dias(m["fecha"], fecha)) <= 2]
            if f.get("liga_registro"):
                esperada = f["liga_registro"]
                opciones = [m for m in opciones if m["comp"] == esperada and m["local"] == h]
            if opciones:
                m = min(opciones, key=lambda m: (m["local"] != h, abs(_dias(m["fecha"], fecha))))
                e["hist"] = m["id"]
                enlazados += 1
        elif (h or a) and not copa:
            conocido = h or a
            for m in por_equipo.get(conocido, []):
                if abs(_dias(m["fecha"], fecha)) <= 1 and (not f.get("liga_registro") or m["comp"] == f["liga_registro"]):
                    e["local"], e["visita"] = m["local"], m["visita"]
                    e["hist"] = m["id"]
                    enlazados += 1
                    break
        if e["hist"]:
            m = d["por_id"][e["hist"]]
            e["temporada"] = m["temporada"]
            if m["terminado"]:
                e.update(estado="finished", gl=m["gl"], gv=m["gv"],
                         htl=m["htl"] if m["htl"] is not None else e["htl"],
                         htv=m["htv"] if m["htv"] is not None else e["htv"])
        else:
            e["temporada"] = f.get("temporada_vivo") or temporada_probable(d, por_equipo, e, f.get("liga_registro"))
        e["liga_registro"] = f.get("liga_registro")
        if e["estado"] == "scheduled" and fecha < fecha_corte.isoformat():
            e["estado"] = "pending"
        agenda.append(e)
    # Un ID de edición opaco del proveedor puede venir sin año. Reutilizar solo
    # una edición respaldada por un enlace histórico o la temporada de la API.
    ediciones = defaultdict(set)
    por_partido = {}
    for f in d["agenda"]:
        c, s = _json(f["competition"]), _json(f.get("season")) or {}
        if s.get("provider_id") and c.get("provider_id"):
            por_partido[f["match_id"]] = (c.get("provider"), str(c["provider_id"]), str(s["provider_id"]))
    for e in agenda:
        clave = por_partido.get(e["id"])
        if clave and e["temporada"]:
            ediciones[clave].add(e["temporada"])
    for e in agenda:
        posibles = ediciones.get(por_partido.get(e["id"]), ())
        if not e["temporada"] and len(posibles) == 1:
            e["temporada"] = next(iter(posibles))
    agenda = fusionar_duplicados(d, agenda)
    log(f"Agenda: {len(agenda)} partidos, {enlazados} enlaces con el histórico, "
        f"{sum(1 for e in agenda if e['local'] and e['visita'])} con ambos equipos identificados")
    return agenda


def fusionar_duplicados(d, agenda):
    """Un mismo partido puede llegar de varios proveedores: se conserva uno y se guardan los demás IDs."""
    con_prediccion = {f["canonical_match_id"] for f in d["pred_operativa"]}
    con_cuotas = {f["canonical_match_id"] for f in d["cuotas"]}
    grupos = defaultdict(list)
    for e in agenda:
        clave = (("h", e["hist"]) if e["hist"] else (e["fecha"], e["local"], e["visita"]) if e["local"] and e["visita"]
                 else e["id"])
        grupos[clave].append(e)
    unicos = []
    for grupo in grupos.values():
        grupo.sort(key=lambda e: (e["id"] not in con_prediccion, e["id"] not in con_cuotas,
                                  e["hist"] is None, e["id"].startswith("af-"), e["id"]))
        principal = grupo[0]
        principal["alias"] = [e["id"] for e in grupo]
        for otro in grupo[1:]:
            for k in ("kickoff", "htl", "htv", "ronda", "estadio_op", "hist", "temporada"):
                if principal[k] is None and otro[k] is not None:
                    principal[k] = otro[k]
            if principal["estado"] != "finished" and otro["estado"] == "finished":
                principal.update(estado="finished", gl=otro["gl"], gv=otro["gv"])
        unicos.append(principal)
    if len(unicos) < len(agenda):
        log(f"Fusionados {len(agenda) - len(unicos)} partidos duplicados entre proveedores")
    return unicos


def temporada_probable(d, por_equipo, e, liga=None):
    def temporadas(t):
        return Counter(m["temporada"] for m in por_equipo.get(t, []) if m["temporada"] and (liga is None or m["comp"] == liga)
                       and -240 <= _dias(e["fecha"], m["fecha"]) <= 90)
    comunes = temporadas(e["local"]) & temporadas(e["visita"])
    if not comunes:
        return None
    nombre = set(clave_nombre(e["liga_op"]).split())

    def puntaje(s):
        comp = d["comps"].get(d["temporadas"][s]["comp"], {})
        return (len(nombre & set(clave_nombre(comp.get("nombre")).split())), comunes[s])
    return max(comunes, key=puntaje)


# ---------------------------------------------------------------- clasificaciones y contexto

class Contexto:
    def __init__(self, d):
        self.d = d
        self.por_temporada = defaultdict(list)
        self.por_equipo = defaultdict(list)
        self.por_par = defaultdict(list)
        for m in d["partidos"]:
            if m["terminado"]:
                self.por_temporada[m["temporada"]].append(m)
                self.por_equipo[m["local"]].append(m)
                self.por_equipo[m["visita"]].append(m)
                self.por_par[frozenset((m["local"], m["visita"]))].append(m)
        self.fechas = {t: [m["fecha"] for m in ms] for t, ms in self.por_equipo.items()}
        self.tablas = {}

    def nombre(self, t):
        return self.d["equipos"].get(t, {}).get("nombre", "—")

    def comp_nombre(self, m):
        return self.d["comps"].get(m["comp"], {}).get("nombre", "")

    def previos(self, t, fecha, n=10):
        fin = bisect_left(self.fechas.get(t, []), fecha)
        return list(reversed(self.por_equipo.get(t, [])[max(0, fin - n):fin]))

    def fila_forma(self, m, t):
        propio = m["gl"] if m["local"] == t else m["gv"]
        ajeno = m["gv"] if m["local"] == t else m["gl"]
        return {"date": m["fecha"], "competition": self.comp_nombre(m), "home": self.nombre(m["local"]),
                "away": self.nombre(m["visita"]), "homeId": m["local"], "awayId": m["visita"],
                "homeGoals": m["gl"], "awayGoals": m["gv"], "venue": "L" if m["local"] == t else "V",
                "result": "G" if propio > ajeno else "E" if propio == ajeno else "P"}

    def resumen_stats(self, t, previos):
        acumulado = defaultdict(list)
        for m in previos:
            rival = m["visita"] if m["local"] == t else m["local"]
            gf = m["gl"] if m["local"] == t else m["gv"]
            gc = m["gv"] if m["local"] == t else m["gl"]
            acumulado["goalsFor"].append(gf)
            acumulado["goalsAgainst"].append(gc)
            acumulado["btts"].append(gf > 0 and gc > 0)
            acumulado["over25"].append(gf + gc >= 3)
            acumulado["cleanSheets"].append(gc == 0)
            propio, ajeno = self.d["stats"].get((m["id"], t)), self.d["stats"].get((m["id"], rival))
            for k in STATS:
                if propio and propio[k] is not None:
                    acumulado[k + "For"].append(propio[k])
                if ajeno and ajeno[k] is not None and k != "poss":
                    acumulado[k + "Against"].append(ajeno[k])
        return {"n": len(previos), **{k: round(float(np.mean(v)), 2) for k, v in acumulado.items() if v}}

    def h2h(self, h, a, fecha, n=10):
        ms = [m for m in self.por_par.get(frozenset((h, a)), []) if m["fecha"] < fecha][-n:]
        filas = [self.fila_forma(m, h) for m in reversed(ms)]
        return {"matches": filas, "homeWins": sum(f["result"] == "G" for f in filas),
                "draws": sum(f["result"] == "E" for f in filas), "awayWins": sum(f["result"] == "P" for f in filas),
                "avgGoals": round(float(np.mean([f["homeGoals"] + f["awayGoals"] for f in filas])), 2) if filas else None,
                "btts": sum(f["homeGoals"] > 0 and f["awayGoals"] > 0 for f in filas),
                "over25": sum(f["homeGoals"] + f["awayGoals"] >= 3 for f in filas)}

    def tabla(self, temporada, fecha):
        """Clasificación antes de `fecha`: calculada con los resultados en ligas y oficial en copas."""
        if not temporada:
            return None
        clave = (temporada, fecha)
        if clave in self.tablas:
            return self.tablas[clave]
        comp = self.d["comps"].get(self.d["temporadas"].get(temporada, {}).get("comp"), {})
        filas = None
        if comp.get("tipo") == "league" or comp.get("sintetica"):
            grupos = defaultdict(lambda: defaultdict(lambda: dict(pj=0, g=0, e=0, p=0, gf=0, gc=0, pts=0)))
            forma = defaultdict(list)
            for m in self.por_temporada.get(temporada, []):
                if m["fecha"] >= fecha:
                    break
                grupo = m["grupo"] or ""
                for t, gf, gc in ((m["local"], m["gl"], m["gv"]), (m["visita"], m["gv"], m["gl"])):
                    r = grupos[grupo][t]
                    r["pj"] += 1
                    r["gf"] += gf
                    r["gc"] += gc
                    clave_r = "g" if gf > gc else "e" if gf == gc else "p"
                    r[clave_r] += 1
                    r["pts"] += {"g": 3, "e": 1, "p": 0}[clave_r]
                    forma[t].append(clave_r.upper())
            if grupos:
                filas = []
                for grupo, equipos in grupos.items():
                    orden = sorted(equipos.items(), key=lambda kv: (-kv[1]["pts"], -(kv[1]["gf"] - kv[1]["gc"]),
                                                                     -kv[1]["gf"], self.nombre(kv[0])))
                    for pos, (t, r) in enumerate(orden, 1):
                        filas.append({"group": grupo, "position": pos, "teamId": t, "team": self.nombre(t),
                                      "played": r["pj"], "won": r["g"], "drawn": r["e"], "lost": r["p"],
                                      "goalsFor": r["gf"], "goalsAgainst": r["gc"], "goalDiff": r["gf"] - r["gc"],
                                      "points": r["pts"], "form": "".join(forma[t][-5:])})
        else:
            fotos = [f for f in self.d["oficial"].get(temporada, []) if f["snapshot_date"][:10] < fecha]
            if fotos:
                ultima = max(f["snapshot_date"] for f in fotos)
                filas = sorted(({"group": f["group_name"] or "", "position": _int(f["position"]),
                                 "teamId": int(f["team_id"]), "team": self.nombre(int(f["team_id"])),
                                 "played": _int(f["played"]), "won": _int(f["won"]), "drawn": _int(f["drawn"]),
                                 "lost": _int(f["lost"]), "goalsFor": _int(f["goals_for"]),
                                 "goalsAgainst": _int(f["goals_against"]), "goalDiff": _int(f["goal_difference"]),
                                 "points": _int(_float(f["points"])), "form": ""}
                                for f in fotos if f["snapshot_date"] == ultima),
                               key=lambda r: (r["group"], r["position"] or 99))
        self.tablas[clave] = filas
        return filas


# ---------------------------------------------------------------- mercado y modelo operativo

def mercado_y_operativo(d, agenda):
    principal = {a: e["id"] for e in agenda for a in e["alias"]}
    inicio = {a: _instante(e["kickoff"]) for e in agenda for a in e["alias"]}
    ultimas = {}
    for f in d["cuotas"]:
        k = inicio.get(f["canonical_match_id"])
        visto = _instante(f["observed_at"])
        if not k or not visto or visto >= k or f["is_complete"] not in ("t", "true", "True", True):
            continue
        clave = (principal[f["canonical_match_id"]], f["bookmaker_slug"])
        if clave not in ultimas or visto > ultimas[clave][0]:
            ultimas[clave] = (visto, f)
    mercado = defaultdict(list)
    for (partido, _), (visto, f) in ultimas.items():
        try:
            cuotas = [float(f[c]) for c in ("odds_home", "odds_draw", "odds_away")]
            normal = [float(f[c]) for c in ("normalized_home", "normalized_draw", "normalized_away")]
        except (TypeError, ValueError):
            continue
        if min(cuotas) > 1 and math.isclose(sum(normal), 1, abs_tol=0.01):
            mercado[partido].append((cuotas, normal, visto))
    resumen = {}
    for partido, filas in mercado.items():
        resumen[partido] = {"probs": [float(np.mean([n[i] for _, n, _ in filas])) for i in range(3)],
                            "best": [max(c[i] for c, _, _ in filas) for i in range(3)],
                            "bookmakers": len(filas), "asOf": max(v for _, _, v in filas).isoformat()}
    operativo = {}
    for f in d["pred_operativa"]:
        if f["model_id"] != MODELO_OPERATIVO or f["origin"] != "LIVE_OPERATIONAL":
            continue
        k = inicio.get(f["canonical_match_id"])
        fechas = [_instante(f[c]) for c in ("recorded_at", "generated_at", "feature_as_of")]
        if not k or not all(fechas) or max(fechas) >= k:
            continue
        probs = [float(f[c]) for c in ("p_home", "p_draw", "p_away")]
        if not math.isclose(sum(probs), 1, abs_tol=1e-4):
            continue
        id_principal = principal[f["canonical_match_id"]]
        previo = operativo.get(id_principal)
        if not previo or fechas[1] > previo["asOf"]:
            operativo[id_principal] = {"probs": probs, "asOf": fechas[1], "version": f["model_version"]}
    return resumen, operativo


def cuotas_secundarias(d, agenda):
    """Mejor cuota prepartido de cada selección (última lectura de cada casa antes del inicio)."""
    principal = {a: e["id"] for e in agenda for a in e["alias"]}
    inicio = {a: _instante(e["kickoff"]) for e in agenda for a in e["alias"]}
    ultimas = {}
    for f in d["cuotas_extra"]:
        clave_partido = f"af-{f['fixture_external_id']}"
        k, visto = inicio.get(clave_partido), _instante(f["received_at"])
        familia = MERCADOS_EXTRA[f["market_name"]]
        if not k or not visto or visto >= k:
            continue
        partes = (f["selection"] or "").split()
        if familia == "btts":
            if partes not in (["Yes"], ["No"]):
                continue
            seleccion = ("yes" if partes == ["Yes"] else "no", None)
        else:
            if len(partes) != 2 or partes[0] not in ("Over", "Under"):
                continue
            try:
                linea = float(partes[1])
            except ValueError:
                continue
            if linea % 1 != 0.5:
                continue   # las líneas enteras y asiáticas tienen devolución y no se comparan aquí
            seleccion = (partes[0].lower(), linea)
        try:
            cuota = float(f["decimal_odds"])
        except (TypeError, ValueError):
            continue
        if cuota <= 1:
            continue
        clave = (principal[clave_partido], f["bookmaker_name"], familia) + seleccion
        if clave not in ultimas or visto > ultimas[clave][0]:
            ultimas[clave] = (visto, cuota)
    mejores = defaultdict(dict)
    for (partido, _, familia, lado, linea), (visto, cuota) in ultimas.items():
        previo = mejores[partido].get((familia, lado, linea))
        if not previo or cuota > previo[0]:
            mejores[partido][(familia, lado, linea)] = (cuota, visto)
    return mejores


def opciones_con_cuota(final, goles, extra, mercado, cuotas, local, visita):
    """Cada selección con cuota disponible, con la probabilidad propia y la ventaja (p · cuota − 1)."""
    filas = []

    def agregar(familia, texto, p, cuota, clave):
        if cuota and p:
            filas.append({"family": familia, "market": texto, "probability": p, "odds": cuota, "fairOdds": 1 / p,
                          "edge": p * cuota - 1, "key": clave})

    if mercado:
        for i, texto in enumerate(("Gana " + local, "Empate", "Gana " + visita)):
            agregar("1x2", texto, final[i], mercado["best"][i], ("1x2", i, None))
    for linea in goles["overUnder"]:
        l = num(linea["line"])
        for lado, texto in (("over", f"Más de {l} goles"), ("under", f"Menos de {l} goles")):
            agregar("goals", texto, linea[lado], cuotas.get(("goals", lado, linea["line"]), (None,))[0],
                    ("goals", lado, linea["line"]))
    for lado, texto in (("yes", "Ambos anotan: sí"), ("no", "Ambos anotan: no")):
        agregar("btts", texto, goles["btts"][lado], cuotas.get(("btts", lado, None), (None,))[0], ("btts", lado, None))
    for familia, nombre in (("corners", "córners"), ("cards", "tarjetas")):
        for linea in extra.get(familia, {}).get("lines", []):
            l = num(linea["line"])
            for lado, texto in (("over", f"Más de {l} {nombre}"), ("under", f"Menos de {l} {nombre}")):
                agregar(familia, texto, linea[lado], cuotas.get((familia, lado, linea["line"]), (None,))[0],
                        (familia, lado, linea["line"]))
    return sorted(filas, key=lambda x: -x["edge"])


def acierto_opcion(clave, gl, gv, stats):
    """True/False si la selección se cumplió; None si falta el dato para saberlo."""
    familia, lado, linea = clave
    if familia == "doble":
        return gl >= gv if lado == "1X" else gl <= gv
    if familia == "1x2":
        return [gl > gv, gl == gv, gl < gv][lado]
    if familia == "btts":
        return (gl > 0 and gv > 0) == (lado == "yes")
    if familia == "goals":
        total = gl + gv
    else:
        valores = [s.get(familia) if s else None for s in stats]
        if None in valores:
            return None
        total = sum(valores)
    return total > linea if lado == "over" else total < linea


# ---------------------------------------------------------------- análisis

NOMBRES_MODELOS = {
    "elo": ("Elo", "Valoración Elo de cada equipo con ventaja de localía, convertida a 1X2 con una logística."),
    "poisson": ("Poisson", "Goles esperados por ataque y defensa (medias móviles) con distribución de Poisson."),
    "dixonColes": ("Dixon-Coles", "Poisson con la corrección de Dixon-Coles para marcadores bajos (0-0, 1-0, 0-1, 1-1)."),
    "logistic": ("Regresión logística", "Logística multinomial con Elo, forma, goles, remates, córners y descanso."),
    "bayes": ("Bayes ingenuo", "Clasificador bayesiano gaussiano sobre las mismas características."),
    "neural": ("Red neuronal", "Perceptrón multicapa que combina las salidas de los modelos base."),
    "weighted": ("Logística y Elo", "Promedio ponderado del 1X2 de la regresión logística (95 %) y del Elo (5 %)."),
    "market": ("Mercado", "Probabilidades implícitas de las casas de apuestas, sin margen, antes del inicio."),
    "operational": ("Modelo operativo", "Predicción archivada por SportsData (logística calibrada) antes del inicio."),
}


def pct(p):
    return f"{p * 100:.0f} %".replace(".", ",")


def num(x, dec=1):
    return f"{x:.{dec}f}".replace(".", ",")


def elegir_stake(final, goles, mercado, local, visita, valor=()):
    opciones = [("Gana " + local, final[0], 0), ("Empate", final[1], 1), ("Gana " + visita, final[2], 2),
                (f"{local} o empate", final[0] + final[1], None), (f"{visita} o empate", final[1] + final[2], None)]
    for linea in goles["overUnder"]:
        if linea["line"] in (1.5, 2.5, 3.5):
            l = num(linea["line"])
            opciones += [(f"Más de {l} goles", linea["over"], None), (f"Menos de {l} goles", linea["under"], None)]
    opciones += [("Ambos anotan: sí", goles["btts"]["yes"], None), ("Ambos anotan: no", goles["btts"]["no"], None)]
    con_valor = [o for o in valor if VENTAJA_MIN <= o["edge"] <= VENTAJA_MAX and o["probability"] >= 0.30]
    if con_valor:
        o = con_valor[0]
        kelly = o["edge"] / (o["odds"] - 1)
        stake = int(min(STAKE_MAX, max(1, round(kelly * 0.25 * 100))))
        return {"key": o["key"], "market": o["market"], "family": o["family"], "probability": o["probability"],
                "fairOdds": o["fairOdds"], "odds": o["odds"], "edge": o["edge"], "stake": stake, "method": "kelly",
                "note": f"Cuarto de Kelly sobre la mejor cuota prepartido, con tope de {STAKE_MAX} unidades "
                        "porque la ventaja aún no está demostrada; 1 unidad = 1 % del banco."}
    # Sin cuota con valor: la selección más probable que todavía paga al menos 1,25.
    candidatas = [o for o in opciones if o[1] <= 0.80] or opciones
    elegida = max(candidatas, key=lambda o: o[1])
    indice = opciones.index(elegida)
    claves = [("1x2", i, None) for i in range(3)] + [("doble", "1X", None), ("doble", "X2", None)]
    claves += [("goals", lado, l) for l in (1.5, 2.5, 3.5) for lado in ("over", "under")]
    claves += [("btts", lado, None) for lado in ("yes", "no")]
    mercado_txt, p, _ = elegida
    stake = 3 if p >= 0.74 else 2 if p >= 0.64 else 1
    return {"key": claves[indice], "market": mercado_txt, "probability": p, "fairOdds": 1 / p, "odds": None, "edge": None,
            "stake": stake, "method": "confianza",
            "note": "Sin cuota de mercado con valor: stake conservador según la probabilidad del modelo."}


def explicar(e, f, final, modelos_p, goles, extra, h2h, forma, tabla_pos, local, visita):
    factores = []
    if f:
        dif = f["elo_d"]
        favorito = local if dif > 0 else visita
        factores.append(f"Elo: {local} {f['elo_h']:.0f} frente a {visita} {f['elo_a']:.0f}. Con la localía, "
                        f"la diferencia es de {abs(dif):.0f} puntos a favor de {favorito}.")
        factores.append(f"Forma (últimos 5): {local} suma {num(f['pts_h'], 2)} puntos por partido y "
                        f"{visita}, {num(f['pts_a'], 2)}.")
        factores.append(f"Goles esperados (Poisson): {local} {num(f['lam_h'], 2)} y {visita} {num(f['lam_a'], 2)}.")
        if f.get("sot_f_h") is not None and f.get("sot_c_a") is not None:
            factores.append(f"Remates al arco: {local} promedia {num(f['sot_f_h'])} y {visita} concede "
                            f"{num(f['sot_c_a'])} por partido.")
    if h2h["matches"]:
        factores.append(f"H2H (últimos {len(h2h['matches'])}): {local} ganó {h2h['homeWins']}, hubo "
                        f"{h2h['draws']} empates y {visita} ganó {h2h['awayWins']}; "
                        f"{num(h2h['avgGoals'])} goles por partido.")
    if tabla_pos:
        pl, pv = tabla_pos
        if pl and pv:
            factores.append(f"Clasificación: {local} es {pl['position']}.º con {pl['points']} puntos y "
                            f"{visita} {pv['position']}.º con {pv['points']}.")
    fuertes = [("Gana " + local, final[0]), ("Empate", final[1]), ("Gana " + visita, final[2]),
               (f"{local} o empate", final[0] + final[1]), (f"{visita} o empate", final[1] + final[2])]
    fuertes += [(f"Más de {num(x['line'])} goles", x["over"]) for x in goles["overUnder"]]
    fuertes += [(f"Menos de {num(x['line'])} goles", x["under"]) for x in goles["overUnder"]]
    fuertes += [("Ambos anotan", goles["btts"]["yes"]), ("No anotan ambos", goles["btts"]["no"])]
    nombres = {"corners": "córners", "cards": "tarjetas", "shots": "remates", "sot": "remates al arco"}
    for k, v in extra.items():
        for x in v["lines"]:
            fuertes += [(f"Más de {num(x['line'])} {nombres[k]}", x["over"]),
                        (f"Menos de {num(x['line'])} {nombres[k]}", x["under"])]
    # Se omiten las líneas casi seguras (> 90 %), que no aportan información para apostar.
    fuertes = sorted(((t, p) for t, p in fuertes if 0.62 <= p <= 0.90), key=lambda x: -x[1])[:6]
    favoritos = Counter(int(np.argmax(p)) for p in modelos_p.values())
    clase, votos = favoritos.most_common(1)[0]
    etiqueta = (f"victoria de {local}", "empate", f"victoria de {visita}")[clase]
    if votos == len(modelos_p):
        consenso = f"Los {votos} modelos coinciden: el resultado más probable es la {etiqueta}."
    else:
        consenso = (f"{votos} de {len(modelos_p)} modelos señalan la {etiqueta} como lo más probable; "
                    "hay discrepancia, por eso conviene prudencia con el stake.")
    avisos = []
    if f and min(f["n_h"], f["n_a"]) < MIN_PARTIDOS:
        avisos.append("Uno de los equipos tiene pocos partidos previos en la base; la estimación es menos estable.")
    if f and min(f["stn_h"], f["stn_a"]) < 3:
        avisos.append("No hay suficientes estadísticas de remates, córners o tarjetas para este cruce.")
    if forma["home"] and forma["away"]:
        racha_l = "".join(r["result"] for r in forma["home"][:5])
        racha_v = "".join(r["result"] for r in forma["away"][:5])
        factores.append(f"Racha reciente: {local} {racha_l} · {visita} {racha_v} (G ganó, E empató, P perdió).")
    return {"summary": consenso, "factors": factores,
            "strong": [{"market": t, "probability": p} for t, p in fuertes], "warnings": avisos}


# ---------------------------------------------------------------- proceso principal

def tiene_muestra(e, equipos):
    f = e.get("feat")
    if not f:
        return False
    return all(not equipos[e[lado]].get("sintetico") or f[n] >= MIN_PARTIDOS
               for lado, n in (("local", "n_h"), ("visita", "n_a")))


CONTEXTO = ("carga_h", "carga_a", "europa_h", "europa_a", "elo_liga")


def corte_mensual(fecha, hoy):
    return min(fecha[:7], hoy[:7]) + "-01"


def predecir_base(feats, params):
        medias, rho, elo, logistica, bayes = params
        X = np.array([vector(f, medias) for f in feats])
        poisson = np.array([M.resultado_desde_matriz(M.matriz_marcadores(f["lam_h"], f["lam_a"])) for f in feats])
        dc = np.array([M.resultado_desde_matriz(M.matriz_marcadores(f["lam_h"], f["lam_a"], rho)) for f in feats])
        salida_base = {"elo": elo.predict_proba(X[:, :1]), "poisson": poisson, "dixonColes": dc,
                       "logistic": logistica.predict_proba(X), "bayes": bayes.predict_proba(X)}
        apilado = np.hstack([salida_base[k] for k in ("elo", "poisson", "dixonColes", "logistic", "bayes")]
                            + [X[:, [0, 3, 4, 5, 6]]])
        return salida_base, apilado


def entrenar(entreno, corte_modelos):
    inicio_apilado = (date.fromisoformat(corte_modelos) - timedelta(days=457)).isoformat()
    A = [r for r in entreno if r[0] < inicio_apilado]
    B = [r for r in entreno if r[0] >= inicio_apilado]
    medias = {k: float(np.mean([f[k] for _, f, *_ in A if f.get(k) is not None] or [0])) for k in VECTOR}
    XA = np.array([vector(f, medias) for _, f, *_ in A])
    yA = np.array([r[2] for r in A])
    log(f"Entrenando modelos base con {len(A)} partidos (hasta {inicio_apilado})")
    rho = M.ajustar_rho([f["lam_h"] for _, f, *_ in A], [f["lam_a"] for _, f, *_ in A],
                        np.array([r[3] for r in A]), np.array([r[4] for r in A]))
    elo = M.LogisticaMultinomial(epocas=300).fit(XA[:, :1], yA)
    logistica = M.LogisticaMultinomial().fit(XA, yA)
    bayes = M.BayesGaussiano().fit(XA, yA)

    log(f"Entrenando la red neuronal de apilamiento con {len(B)} partidos ({inicio_apilado} a {corte_modelos})")
    params = (medias, rho, elo, logistica, bayes)
    yB = np.array([r[2] for r in B])
    baseB, ZB = predecir_base([f for _, f, *_ in B], params)
    fechas_b = [r[0] for r in B]
    corte = bisect_left(fechas_b, fechas_b[int(len(B) * 0.8)])
    red_eval = M.RedNeuronal().fit(ZB[:corte], yB[:corte])
    evaluacion = {k: M.metricas(v[corte:], yB[corte:]) for k, v in baseB.items()}
    evaluacion["neural"] = M.metricas(red_eval.predict_proba(ZB[corte:]), yB[corte:])
    antes = evaluacion["neural"]
    contexto = np.array([[r[1][k] for k in CONTEXTO] for r in B])
    ampliado = np.column_stack((ZB, contexto))
    candidata = M.RedNeuronal().fit(ampliado[:corte], yB[:corte])
    despues = M.metricas(candidata.predict_proba(ampliado[corte:]), yB[corte:])
    usar = despues["logLoss"] <= antes["logLoss"] and (despues["logLoss"] < antes["logLoss"] or despues["brier"] < antes["brier"])
    if usar:
        red_eval, ZB, evaluacion["neural"] = candidata, ampliado, despues
    comparacion = {"contexto": {"antes": antes, "candidato": despues, "aceptado": usar}}
    dispersion = {}
    for k in ("corners", "cards"):
        def pares(filas):
            return [(r[1]["media_" + k], r[1]["real_" + k]) for r in filas
                    if r[1]["media_" + k] is not None and r[1]["real_" + k] is not None]
        dispersion[k], comparacion[k] = M.validar_conteo(pares(A), pares(B[corte:]))
    # Modelo final con todo el tramo de apilamiento y el número de épocas elegido por la validación.
    red = M.RedNeuronal(epocas=red_eval.mejor_epoca).fit(ZB, yB, validacion=0)
    log(f"Red neuronal: {red_eval.mejor_epoca} épocas elegidas por parada temprana")
    periodo_eval = (B[corte][0], B[-1][0])

    return params, red, usar, dispersion, dict(trainingMatches=len(A), stackingMatches=len(B), stackingFrom=inicio_apilado, cutoff=corte_modelos, evaluationPeriod=periodo_eval, evaluation=evaluacion, comparacion=comparacion, dixonColesRho=rho)

def vector_directo(feats):
    return np.array([[f.get(k) for k in (*VECTOR, *CONTEXTO)] for f in feats], dtype=float)


def entrenar_bloque(entreno, corte):
    params, red, usar, dispersion, informe = entrenar(entreno, corte)
    directos = None
    # La prueba independiente de la configuración terminó el 30 de junio.
    if corte >= "2026-07-01":
        evaluados = [r for r in entreno if r[0] >= informe["evaluationPeriod"][0]]
        x = np.array([vector(r[1], params[0]) for r in evaluados])
        p = M.combinar_1x2({"logistic": params[3].predict_proba(x), "elo": params[2].predict_proba(x[:, :1])})
        y = np.array([r[2] for r in evaluados])
        informe["evaluation"]["weighted"] = M.metricas(p, y)
        informe["validationCalibration"] = M.fiabilidad(p, y)
        informe["finalModel"] = "weighted"
        desde = (date.fromisoformat(corte) - timedelta(days=365)).isoformat()
        ultimos = [r for r in entreno if r[0] >= desde]
        directos = M.MercadosDirectos().fit(vector_directo([r[1] for r in ultimos]),
                                            np.array([r[3:5] for r in ultimos]))
        for k in ("corners", "cards"):
            pares = [(r[1]["media_"+k], r[1]["real_"+k]) for r in ultimos
                     if r[1]["media_"+k] is not None and r[1]["real_"+k] is not None]
            if pares:
                mu, real = np.array(pares).T
                dispersion[k] = max(0., float(((real-mu)**2-mu).sum()/max(1e-12, (mu**2).sum())))
    return params, red, usar, dispersion, informe, directos


def publicacion_previa(db, e):
    ids = list(dict.fromkeys([e["id"], *e.get("alias", [])]))
    marcas = ",".join("?" for _ in ids)
    # Al fusionar proveedores, una ficha ya publicada conserva la versión que vieron sus usuarios.
    inicio = _instante(e["kickoff"])
    limite = e.get("corte_previo") or e.get("fecha")
    for datos, in db.execute(f"""SELECT datos FROM pronosticos WHERE partido IN ({marcas})
                                 ORDER BY (partido = ?) DESC, publicado, partido""", [*ids, e["id"]]):
        guardado = json.loads(datos)
        if limite and (guardado.get("dataUntil") or "") > limite:
            continue
        if inicio and not resultado_publicado(guardado, e["kickoff"]):
            continue
        return guardado
    return None


def congelar(db, e, analisis, ahora):
    guardado = publicacion_previa(db, e)
    if guardado is not None:
        return guardado
    inicio = _instante(e["kickoff"])
    if analisis and inicio and ahora < inicio and e["estado"] == "scheduled":
        nuevo = dict(analisis, publishedAt=ahora.isoformat(), modelVersion=e["version"])
        insercion = db.execute("""INSERT INTO pronosticos VALUES(?,?,?,?)
                                ON CONFLICT(partido) DO NOTHING""",
                               (e["id"], nuevo["publishedAt"], e["version"], json.dumps(nuevo)))
        if insercion.rowcount:
            return nuevo
        return publicacion_previa(db, e) or analisis
    return analisis


def resultado_publicado(analisis, kickoff):
    fecha = _instante((analisis or {}).get("publishedAt"))
    inicio = _instante(kickoff)
    return bool(fecha and inicio and fecha < inicio)


def publicar_catalogo(temporal, salida):
    try:
        temporal.replace(salida)
        return
    except PermissionError:
        if os.name != "nt" or not salida.is_file():
            raise
    # En Windows, un lector de noticias puede mantener abierto el archivo entre consultas.
    # SQLite publica toda la copia en una transacción y conserva el catálogo ante un fallo.
    limite = time.monotonic() + 15

    def progreso(estado, restantes, total):
        if estado in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) and time.monotonic() >= limite:
            raise TimeoutError("El catálogo sigue ocupado")

    with closing(sqlite3.connect(temporal.resolve().as_uri() + "?mode=ro", uri=True)) as origen, \
         closing(sqlite3.connect(salida.resolve().as_uri() + "?mode=rw", uri=True, timeout=1)) as destino:
        origen.backup(destino, progress=progreso, sleep=.2)
    temporal.unlink()


def generar(fuente, salida, fecha_corte, etiqueta_fuente, reentrenar=False):
    t0 = time.time()
    if RUTA_VIVO.exists():
        with sqlite3.connect(RUTA_VIVO) as db_vivo:
            preparar(db_vivo)
        db_vivo.close()
    d = cargar(fuente)
    agenda = resolver_agenda(d, fecha_corte)
    recuperados = recuperar_finales(fuente.archivo, d, agenda, fecha_corte) if isinstance(fuente, HistoricoComplementado) else []
    if RUTA_VIVO.exists():
        from resultados_pendientes import aplicar_revisiones
        with closing(sqlite3.connect(RUTA_VIVO.resolve().as_uri()+"?mode=ro", uri=True)) as base_vivo:
            aplicar_revisiones(agenda, base_vivo, fecha_corte)
    vivo_al_historico(d, agenda)
    if recuperados:
        claves = {(int(r["id"]), int(r[lado_archivo])): (e["hist"], e[lado])
                  for e, r in recuperados for lado, lado_archivo in (("local", "home_team_id"), ("visita", "away_team_id"))}
        for clave, estadisticas in estadisticas_partidos(fuente.archivo, claves).items():
            actual = d["stats"].setdefault(clave, {})
            actual.update({k: v for k, v in estadisticas.items() if actual.get(k) is None})
    corte_modelos = corte_mensual(fecha_corte.isoformat(), fecha_corte.isoformat())
    ctx = Contexto(d)

    log("Calculando características partido a partido (sin información futura)")
    motor = Motor(c for c, liga in d["comps"].items() if any(n in liga["nombre"].lower() for n in ("champions league", "europa league", "conference league")) and (liga["pais"] or "").lower() in ("europe", "europa", "world", ""))
    eventos = defaultdict(list)
    for m in d["partidos"]:
        eventos[m["fecha"]].append(("h", m))
    for e in agenda:
        historico = d["por_id"].get(e["hist"], {})
        e["corte_previo"] = min(e["fecha"], historico.get("fecha", e["fecha"]))
        if e["local"] and e["visita"]:
            eventos[e["corte_previo"]].append(("v", e))
    entreno = []
    historial_elo = defaultdict(lambda: deque(maxlen=8))
    for dia in sorted(eventos):
        for tipo, x in eventos[dia]:
            if tipo == "v":
                comp = d["temporadas"].get(x["temporada"], {}).get("comp") if x["temporada"] else None
                neutral = d["por_id"].get(x["hist"], {}).get("neutral", False)
                x["feat"] = motor.caracteristicas(x["local"], x["visita"], comp, dia, neutral)
                x["eloHistory"] = {lado: list(historial_elo[x[club]]) for lado, club in (("home", "local"), ("away", "visita"))}
                continue
            if x["terminado"] and INICIO_ENTRENO <= dia < corte_modelos:
                f = motor.caracteristicas(x["local"], x["visita"], x["comp"], dia, x["neutral"])
                if min(f["n_h"], f["n_a"]) >= MIN_PARTIDOS:
                    for k in ("corners", "cards"):
                        valores = [f[k + suf] for suf in ("_f_h", "_c_a", "_f_a", "_c_h")]
                        f["media_" + k] = sum(valores) / 2 if None not in valores else None
                        reales = [d["stats"].get((x["id"], x[lado]), {}).get(k) for lado in ("local", "visita")]
                        f["real_" + k] = sum(reales) if None not in reales else None
                    f = {k: f[k] for k in (*VECTOR, *CONTEXTO, "media_corners", "media_cards", "real_corners", "real_cards")}
                    entreno.append((dia, f, 0 if x["gl"] > x["gv"] else 1 if x["gl"] == x["gv"] else 2,
                                    x["gl"], x["gv"]))
        for tipo, x in eventos[dia]:
            if tipo == "h" and x["terminado"]:
                motor.actualizar(x, d["stats"])
                for equipo in (x["local"], x["visita"]):
                    historial_elo[equipo].append({"date": dia, "rating": round(motor.eq[equipo]["elo"])})
    log(f"Ejemplos de entrenamiento: {len(entreno)} (desde {INICIO_ENTRENO} hasta {corte_modelos})")

    log("Analizando los partidos del catálogo")
    mercado, operativo = mercado_y_operativo(d, agenda)
    secundarias = cuotas_secundarias(d, agenda)
    apuestas = defaultdict(lambda: {"n": 0, "won": 0, "profit": 0.0})
    con_feat = [e for e in agenda if tiene_muestra(e, d["equipos"])]
    bloques = defaultdict(list)
    for e in con_feat:
        bloques[corte_mensual(e["corte_previo"], fecha_corte.isoformat())].append(e)
    carpeta = salida.parent / "modelos_entrenados"
    carpeta.mkdir(exist_ok=True)
    informes = {}
    fechas = [r[0] for r in entreno]
    huella = hashlib.sha256((inspect.getsource(entrenar) + inspect.getsource(entrenar_bloque) +
                             inspect.getsource(vector_directo) + inspect.getsource(predecir_base) +
                             str(VECTOR) + str(CONTEXTO)).encode() + Path(M.__file__).read_bytes())
    previo = 0
    for corte_modelos, encuentros in sorted(bloques.items()):
        fin = bisect_left(fechas, corte_modelos)
        for r in entreno[previo:fin]:
            huella.update(pickle.dumps(r, protocol=5))
        previo = fin
        version = corte_modelos + "-" + huella.hexdigest()[:16]
        ruta = carpeta / (version + ".pkl")
        if ruta.exists() and not reentrenar:
            with ruta.open("rb") as archivo:
                resultado = pickle.load(archivo)
        else:
            resultado = entrenar_bloque(entreno[:fin], corte_modelos)
            temporal = ruta.with_suffix(".tmp")
            temporal.write_bytes(pickle.dumps(resultado, protocol=5))
            temporal.replace(ruta)
        params, red, usar, dispersion, informe, directos = resultado
        informe["version"] = version
        informes[corte_modelos] = informe
        for mercado_nombre, prueba in informe["comparacion"].items():
            log(f"{corte_modelos} {mercado_nombre}: {prueba}")
        feats = [e["feat"] for e in encuentros]
        pred, Z = predecir_base(feats, params)
        if usar:
            Z = np.column_stack((Z, [[f[k] for k in CONTEXTO] for f in feats]))
        pred["neural"] = red.predict_proba(Z)
        secundarios_directos = {}
        if directos is not None:
            pred["weighted"] = M.combinar_1x2(pred)
            secundarios_directos = directos.predecir(vector_directo(feats))
        for i, e in enumerate(encuentros):
            e.update(modelos={k: v[i].tolist() for k, v in pred.items()}, rho=params[1], dispersion=dispersion, version=version)
            e["directMarkets"] = {k: float(v[i]) for k, v in secundarios_directos.items()}
    vivo = defaultdict(lambda: ([], []))
    for e in con_feat:
        if e["id"] in mercado:
            e["modelos"]["market"] = mercado[e["id"]]["probs"]
        if e["id"] in operativo:
            e["modelos"]["operational"] = operativo[e["id"]]["probs"]
        if e["estado"] == "finished" and e["gl"] is not None and e["gv"] is not None:
            y = 0 if e["gl"] > e["gv"] else 1 if e["gl"] == e["gv"] else 2
            for k, p in e["modelos"].items():
                vivo[k][0].append(p)
                vivo[k][1].append(y)
    en_vivo = {k: M.metricas(np.array(p), np.array(y)) for k, (p, y) in vivo.items()}

    log("Escribiendo el catálogo")
    tmp = salida.with_suffix(f".{os.getpid()}.tmp")
    tmp.unlink(missing_ok=True)
    db = sqlite3.connect(tmp)
    db.executescript("""
    CREATE TABLE meta(clave TEXT PRIMARY KEY, valor TEXT NOT NULL);
    CREATE TABLE ligas(id INTEGER PRIMARY KEY, nombre TEXT, pais TEXT, tipo TEXT, temporada_id INTEGER,
                       temporada TEXT, partidos INTEGER, datos TEXT);
    CREATE TABLE equipos(id INTEGER PRIMARY KEY, nombre TEXT, pais TEXT, logo TEXT, liga_id INTEGER, datos TEXT);
    CREATE TABLE partidos(id TEXT PRIMARY KEY, fecha TEXT, kickoff TEXT, liga_id INTEGER, liga TEXT, pais TEXT,
                          local_id INTEGER, visita_id INTEGER, local TEXT, visita TEXT, local_logo TEXT,
                          visita_logo TEXT, goles_local INTEGER, goles_visita INTEGER, estado TEXT,
                          resumen TEXT, detalle TEXT);
    CREATE INDEX partidos_fecha ON partidos(fecha, liga, kickoff);
    CREATE INDEX partidos_liga ON partidos(liga_id, fecha);
    CREATE INDEX partidos_local ON partidos(local_id, fecha);
    CREATE INDEX partidos_visita ON partidos(visita_id, fecha);
    CREATE TABLE clasificacion(temporada_id INTEGER, fecha TEXT, filas TEXT, PRIMARY KEY(temporada_id, fecha));
    CREATE TABLE temporadas(id INTEGER PRIMARY KEY, liga_id INTEGER, etiqueta TEXT, inicio TEXT, fin TEXT, datos TEXT);
    CREATE TABLE temporada_equipo(equipo_id INTEGER, temporada_id INTEGER, resumen TEXT,
                                  PRIMARY KEY(equipo_id, temporada_id));
    CREATE TABLE escudos(id INTEGER PRIMARY KEY, nombre TEXT, logo TEXT);
    CREATE TABLE alias(id TEXT PRIMARY KEY, partido TEXT NOT NULL);
    """)
    db.executemany("INSERT INTO alias VALUES(?,?)", [(a, e["id"]) for e in agenda for a in e["alias"] if a != e["id"]])
    ligas, equipos = {}, {}
    escritas = set()
    congelados = sqlite3.connect(RUTA_VIVO, timeout=60)
    preparar(congelados)
    congelados.execute("CREATE TABLE IF NOT EXISTS pronosticos(partido TEXT PRIMARY KEY, publicado TEXT NOT NULL, version TEXT NOT NULL, datos TEXT NOT NULL)")
    muestras = defaultdict(lambda: ([], []))
    deciles = [[0, 0., 0] for _ in range(10)]
    registro = []
    for e in agenda:
        h, a = e["local"], e["visita"]
        temporada = e["temporada"]
        comp_id = d["temporadas"].get(temporada, {}).get("comp") if temporada else None
        comp = d["comps"].get(comp_id, {})
        local = ctx.nombre(h) if h else e["local_op"]
        visita = ctx.nombre(a) if a else e["visita_op"]
        f = e.get("feat")
        guardado = publicacion_previa(congelados, e)
        previo = (guardado or {}).get("dataUntil") or e["corte_previo"]
        forma = {"home": [ctx.fila_forma(m, h) for m in ctx.previos(h, previo)] if h else [],
                 "away": [ctx.fila_forma(m, a) for m in ctx.previos(a, previo)] if a else []}
        comparativa = {"home": ctx.resumen_stats(h, ctx.previos(h, previo)) if h else None,
                       "away": ctx.resumen_stats(a, ctx.previos(a, previo)) if a else None}
        h2h = ctx.h2h(h, a, previo) if h and a else {"matches": [], "homeWins": 0, "draws": 0, "awayWins": 0,
                                                          "avgGoals": None, "btts": 0, "over25": 0}
        filas_tabla = ctx.tabla(temporada, previo)
        if filas_tabla and (temporada, previo) not in escritas:
            db.execute("INSERT INTO clasificacion VALUES(?,?,?)",
                       (temporada, previo, json.dumps(filas_tabla, ensure_ascii=False)))
            escritas.add((temporada, previo))
        posiciones = None
        if filas_tabla:
            por_equipo = {r["teamId"]: r for r in filas_tabla}
            posiciones = (por_equipo.get(h), por_equipo.get(a))
        inicio = _instante(e["kickoff"])
        noticias = []
        for t, lado in ((h, "home"), (a, "away")):
            for n in sorted(d["noticias"].get(t, []), key=lambda n: n["publishedAt"], reverse=True):
                publicado = _instante(n["publishedAt"])
                if inicio and publicado and publicado < inicio:
                    noticias.append({**n, "team": lado})
                if sum(x["team"] == lado for x in noticias) >= 5:
                    break
        post, eventos_reales, alineaciones = detalle_vivo(d, e)
        if post is None and e["hist"] and e["estado"] in ("finished", "in_progress"):
            sh, sa = d["stats"].get((e["hist"], h)), d["stats"].get((e["hist"], a))
            if sh or sa:
                post = {"home": sh, "away": sa}
        analisis = None
        resumen = {"statusLabel": ESTADOS.get(e["estado"], e["estado"]), "ht": None}
        if e.get("revisionResultado"):
            resumen["resultReview"] = e["revisionResultado"]
        if e["estado"] == "in_progress":
            minuto = next((d["minutos"][a] for a in [e["id"], *e["alias"]] if a in d["minutos"]), None)
            if minuto is not None:
                resumen["statusLabel"] = f"En juego · {minuto}′"
        if e["htl"] is not None and e["htv"] is not None:
            resumen["ht"] = f"{e['htl']}-{e['htv']}"
        if f and e.get("modelos"):
            modelo_final = "weighted" if "weighted" in e["modelos"] else "neural"
            final = e["modelos"][modelo_final]
            goles = M.mercados_goles(M.matriz_marcadores(f["lam_h"], f["lam_a"], e["rho"]))
            extra = {}
            lineas = {"corners": (7.5, 8.5, 9.5, 10.5, 11.5), "cards": (2.5, 3.5, 4.5, 5.5),
                      "shots": (18.5, 21.5, 24.5, 27.5), "sot": (5.5, 7.5, 9.5)}
            if min(f["stn_h"], f["stn_a"]) >= 3:
                for k, ls in lineas.items():
                    if None in (f[f"{k}_f_h"], f[f"{k}_c_a"], f[f"{k}_f_a"], f[f"{k}_c_h"]):
                        continue
                    eh = (f[f"{k}_f_h"] + f[f"{k}_c_a"]) / 2
                    ea = (f[f"{k}_f_a"] + f[f"{k}_c_h"]) / 2
                    extra[k] = {"home": round(eh, 2), "away": round(ea, 2), "total": round(eh + ea, 2),
                                "lines": M.lineas_conteo(eh + ea, ls, e["dispersion"].get(k))}
            mercado_e = mercado.get(e["id"])
            valor = opciones_con_cuota(final, goles, extra, mercado_e, secundarias.get(e["id"], {}), local, visita)
            stake = elegir_stake(final, goles, mercado_e, local, visita, valor)
            if e["estado"] == "finished" and e["gl"] is not None and e["gv"] is not None:
                stats_final = (d["stats"].get((e["hist"], h)), d["stats"].get((e["hist"], a))) if e["hist"] else (None, None)
                for o in valor:
                    if VENTAJA_MIN <= o["edge"] <= VENTAJA_MAX and o["probability"] >= 0.30:
                        gano = acierto_opcion(o["key"], e["gl"], e["gv"], stats_final)
                        if gano is not None:
                            r = apuestas[o["family"]]
                            r["n"] += 1
                            r["won"] += gano
                            r["profit"] += (o["odds"] - 1) if gano else -1
            valor_json = [{k: v for k, v in o.items() if k != "key"} for o in valor]
            modelos_txt = {k: v for k, v in e["modelos"].items() if k not in ("market", "operational", "weighted")}
            explicacion = explicar(e, f, final, modelos_txt, goles, extra, h2h, forma, posiciones, local, visita)
            analisis = {
                "final": dict(zip(M.CLASES, final)), "finalModel": modelo_final, "directMarkets": e["directMarkets"],
                "models": [{"id": k, "name": NOMBRES_MODELOS[k][0], "description": NOMBRES_MODELOS[k][1],
                            "probs": dict(zip(M.CLASES, p))} for k, p in e["modelos"].items()],
                "goals": goles, "stats": extra, "expectedGoals": {"home": f["lam_h"], "away": f["lam_a"]},
                "elo": {"home": round(f["elo_h"]), "away": round(f["elo_a"])},
                "market": mercado_e, "stake": stake, "explanation": explicacion, "value": valor_json,
                "dataUntil": previo, "agreement": float(np.std([p[int(np.argmax(final))]
                                                                    for p in modelos_txt.values()]))}
        analisis = guardado or congelar(congelados, e, analisis, datetime.now(timezone.utc))
        if analisis:
            stake = analisis["stake"]
            if e["estado"] == "finished" and None not in (e["gl"], e["gv"]) and resultado_publicado(analisis, e["kickoff"]):
                y = 0 if e["gl"] > e["gv"] else 2 if e["gl"] < e["gv"] else 1
                for modelo in analisis["models"]:
                    probs = [modelo["probs"][k] for k in M.CLASES]
                    muestras[modelo["id"]][0].append(probs)
                    muestras[modelo["id"]][1].append(y)
                muestras["final"][0].append([analisis["final"][k] for k in M.CLASES])
                muestras["final"][1].append(y)
                for j, k in enumerate(M.CLASES):
                    prob = analisis["final"][k]
                    cubo = deciles[min(9, int(prob * 10))]
                    cubo[0] += 1
                    cubo[1] += prob
                    cubo[2] += j == y
                acierto = acierto_opcion(stake["key"], e["gl"], e["gv"], ((post or {}).get("home"), (post or {}).get("away"))) if stake.get("key") else None
                cuota = stake.get("odds")
                registro.append(dict(date=e["fecha"], league=comp.get("nombre"), match=local+" – "+visita, pick=stake["market"],
                                     won=acierto, profit=(cuota-1 if acierto else -1) if cuota and acierto is not None else None))
            resumen.update(final=analisis["final"], pick=stake["market"], stake=stake["stake"],
                           pickProbability=stake["probability"])
        detalle = {"round": e["ronda"], "venue": e["estadio_op"], "season": d["temporadas"].get(temporada, {}).get("etiqueta"),
                   "seasonId": temporada, "form": forma, "comparison": comparativa, "h2h": h2h,
                   "standings": {"seasonId": temporada, "date": previo,
                                 "positions": [posiciones[0], posiciones[1]] if posiciones else None}
                   if filas_tabla else None,
                   "news": noticias, "postMatchStats": post, "events": eventos_reales, "lineups": alineaciones,
                   "analysis": analisis, "eloHistory": {lado: [p for p in serie if p["date"] < previo]
                       for lado, serie in e["eloHistory"].items()} if e.get("eloHistory") else None}
        db.execute("INSERT INTO partidos VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            e["id"], e["fecha"], e["kickoff"], comp_id, comp.get("nombre") or e["liga_op"], comp.get("pais"),
            h, a, local, visita, d["logos"].get(h), d["logos"].get(a), e["gl"], e["gv"], e["estado"],
            json.dumps(resumen, ensure_ascii=False), json.dumps(detalle, ensure_ascii=False, allow_nan=False)))
        if comp_id:
            ligas.setdefault(comp_id, Counter())[temporada] += 1
        for t in (h, a):
            if t:
                equipos.setdefault(t, comp_id if comp.get("tipo") == "league" else None)
                if comp.get("tipo") == "league":
                    equipos[t] = comp_id

    hoy = (fecha_corte + timedelta(days=1)).isoformat()
    db.executemany("INSERT INTO escudos VALUES(?,?,?)",
                   ((t, info["nombre"], d["logos"].get(t)) for t, info in d["equipos"].items()))
    for comp_id, temporadas in ligas.items():
        temporada = max(temporadas, key=lambda s: (max((m["fecha"] for m in ctx.por_temporada.get(s, [])),
                                                       default=""), temporadas[s]))
        comp = d["comps"][comp_id]
        actuales = ctx.por_temporada.get(temporada, [])
        inicio_actual = actuales[0]["fecha"] if actuales else hoy
        anteriores = [(ms[-1]["fecha"], sid, ms) for sid, ms in ctx.por_temporada.items()
                      if ms and ms[0]["comp"] == comp_id and ms[-1]["fecha"] < inicio_actual]
        for fin, sid, ms in sorted(anteriores, reverse=True)[:10]:
            corte = (date.fromisoformat(fin) + timedelta(days=1)).isoformat()
            datos = {"standings": ctx.tabla(sid, corte), "results": [
                {"date": m["fecha"], "homeId": m["local"], "awayId": m["visita"],
                 "homeGoals": m["gl"], "awayGoals": m["gv"]} for m in reversed(ms)]}
            db.execute("INSERT INTO temporadas VALUES(?,?,?,?,?,?)",
                       (sid, comp_id, d["temporadas"][sid]["etiqueta"], ms[0]["fecha"], fin,
                        json.dumps(datos, ensure_ascii=False, separators=(",", ":"))))
            por_club = defaultdict(list)
            for m in ms:
                for t in (m["local"], m["visita"]):
                    por_club[t].append(m)
            db.executemany("INSERT INTO temporada_equipo VALUES(?,?,?)",
                           ((t, sid, json.dumps(ctx.resumen_stats(t, juegos))) for t, juegos in por_club.items()))
        tabla_actual = ctx.tabla(temporada, hoy)
        if tabla_actual and (temporada, hoy) not in escritas:
            db.execute("INSERT INTO clasificacion VALUES(?,?,?)", (temporada, hoy, json.dumps(tabla_actual, ensure_ascii=False)))
            escritas.add((temporada, hoy))
        resultados = [ctx.fila_forma(m, m["local"]) for m in reversed(ctx.por_temporada.get(temporada, [])[-30:])]
        db.execute("INSERT INTO ligas VALUES(?,?,?,?,?,?,?,?)", (
            comp_id, comp["nombre"], comp["pais"], comp["tipo"], temporada, d["temporadas"][temporada]["etiqueta"],
            sum(temporadas.values()), json.dumps({"standingsDate": hoy if tabla_actual else None,
                                                  "results": resultados}, ensure_ascii=False)))
    for t, comp_id in equipos.items():
        info = d["equipos"].get(t, {})
        estadio = d["estadios"].get(info.get("estadio"), {})
        ultimos = [ctx.fila_forma(m, t) for m in ctx.previos(t, hoy, 15)]
        db.execute("INSERT INTO equipos VALUES(?,?,?,?,?,?)", (
            t, info.get("nombre"), info.get("pais"), d["logos"].get(t), comp_id,
            json.dumps({"names": info["names"], "city": info.get("ciudad"), "founded": info.get("fundado"), "venue": estadio.get("nombre"),
                        "capacity": estadio.get("capacidad"), "recent": ultimos,
                        "summary": ctx.resumen_stats(t, ctx.previos(t, hoy))}, ensure_ascii=False)))

    honestas = {k: M.metricas(np.array(p), np.array(y)) for k, (p, y) in muestras.items()}
    calibracion = [dict(decil=i+1, n=n, mean=p/n if n else None, frequency=w/n if n else None)
                   for i, (n, p, w) in enumerate(deciles)]
    dias = sorted({e["fecha"] for e in agenda})
    defecto = next((x for x in dias if x >= fecha_corte.isoformat()), dias[-1])
    meta = {
        "providerLeagues": ligas_efectivas(ligas_agenda(d["agenda"])),
        "updatedAt": fecha_corte.isoformat(), "defaultDate": defecto,
        "refreshedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "liveData": RUTA_VIVO.exists(), "days": dias, "source": etiqueta_fuente,
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "models": {
            **informe, "blocks": informes, "trainingFrom": INICIO_ENTRENO,
            "reconstruction": en_vivo, "live": en_vivo, "published": honestas, "calibration": calibracion, "selections": registro,
            "valueBets": {f: {**r, "name": FAMILIAS[f], "roi": r["profit"] / r["n"] if r["n"] else None}
                          for f, r in sorted(apuestas.items())},
            "catalog": {"matches": len(agenda), "analysed": len(con_feat),
                        "withSecondaryOdds": len(secundarias),
                        "withMarket": sum(1 for e in agenda if e["id"] in mercado),
                        "withOperational": sum(1 for e in agenda if e["id"] in operativo)},
            "descriptions": {k: {"name": n, "description": t} for k, (n, t) in NOMBRES_MODELOS.items()}}}
    db.executemany("INSERT INTO meta VALUES(?,?)", [(k, json.dumps(v, ensure_ascii=False)) for k, v in meta.items()])
    db.commit()
    db.close()
    publicar_catalogo(tmp, salida)
    congelados.commit()
    congelados.close()
    log(f"Listo: {len(agenda)} partidos ({len(con_feat)} analizados), {len(ligas)} ligas, {len(equipos)} equipos, "
        f"{salida.stat().st_size / 1e6:.1f} MB en {time.time() - t0:.0f} s")
    for k, v in informe["evaluation"].items():
        log(f"  {k:12s} validación: acierto {v['accuracy']:.3f} · log loss {v['logLoss']:.3f} · n={v['n']}")
    for k, v in en_vivo.items():
        log(f"  {k:12s} reconstrucción: acierto {v['accuracy']:.3f} · log loss {v['logLoss']:.3f} · n={v['n']}")
    for f, r in sorted(apuestas.items()):
        log(f"  ventaja {f:8s} {r['n']:4d} selecciones · acierto {r['won'] / r['n']:.3f} · "
            f"rendimiento {r['profit'] / r['n']:+.3f} por unidad")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    origen = parser.add_mutually_exclusive_group()
    origen.add_argument("--historico", type=Path, help="Histórico SQLite firmado")
    origen.add_argument("--respaldo", type=Path, help="Copia pg_dump; sin ella se usa PostgreSQL del .env")
    origen.add_argument("--completar-con", type=Path, help="Usa PostgreSQL y recupera encuentros y lecturas operativas del respaldo verificado")
    parser.add_argument("--fecha", type=date.fromisoformat, help="Fecha de corte de los datos, AAAA-MM-DD")
    parser.add_argument("--salida", type=Path, default=Path(os.getenv("GOOL_CATALOGO", ARCHIVOS / "catalogo.sqlite")))
    parser.add_argument("--reentrenar", action="store_true")
    args = parser.parse_args()
    archivo = args.respaldo or args.completar_con
    if archivo:
        firma = Path(str(archivo) + ".sha256")
        if args.completar_con and not firma.exists():
            parser.error("--completar-con requiere el .sha256 del respaldo")
        if firma.exists():
            log("Verificando SHA-256 del respaldo")
            with archivo.open("rb") as entrada:
                if hashlib.file_digest(entrada, "sha256").hexdigest() != firma.read_text().split()[0].lower():
                    raise SystemExit("SHA-256 incorrecto: el respaldo está dañado o fue modificado.")
    if args.historico:
        if not firmado(args.historico):
            parser.error("SHA-256 del histórico ausente o incorrecto")
        fuente, etiqueta = HistoricoSQLite(args.historico), "Histórico SQLite firmado + datos locales"
        fecha = args.fecha or datetime.now(LIMA).date()
    elif args.respaldo:
        fuente, etiqueta = Archivo(args.respaldo), f"Respaldo {args.respaldo.name}"
        marca = re.search(r"\.(\d{8})[-.]", args.respaldo.name)
        fecha = args.fecha or (datetime.now(LIMA).date() if RUTA_VIVO.exists() else
                               datetime.strptime(marca[1], "%Y%m%d").date() if marca else None)
        if RUTA_VIVO.exists():
            etiqueta += " + datos en vivo"
        if not fecha:
            parser.error("Indica --fecha para un respaldo sin fecha en su nombre.")
    else:
        fuente, etiqueta = Postgres(), "PostgreSQL" + (" + datos en vivo" if RUTA_VIVO.exists() else "")
        if not fuente.disponible():
            raise SystemExit("No se pudo conectar a PostgreSQL con el .env. Usa --respaldo RUTA.")
        if args.completar_con:
            fuente = HistoricoComplementado(fuente, Archivo(archivo))
            etiqueta += f" + archivo operativo {archivo.name}"
        fecha = args.fecha or datetime.now(LIMA).date()
    generar(fuente, args.salida, fecha, etiqueta, args.reentrenar)
