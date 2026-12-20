"""Lectura del catálogo deportivo (catalogo.sqlite), que genera generar.py.

El archivo se abre en modo solo lectura en cada petición; si se regenera, la web lo usa sin reiniciar.
"""
from threading import RLock
from collections import OrderedDict
from copy import deepcopy
from functools import wraps
import json
import os
import sqlite3
import re
import unicodedata
from datetime import datetime, timezone, timedelta
from collections import Counter
from contextlib import closing
from pathlib import Path

from conexion import ARCHIVOS

ROOT = Path(__file__).resolve().parent
RUTA = Path(os.getenv("GOOL_CATALOGO", str(ARCHIVOS / "catalogo.sqlite")))
PROXIMOS = ("scheduled", "pending", "postponed", "in_progress")


class SinCatalogo(RuntimeError):
    pass


class ConexionCatalogo(sqlite3.Connection):
    version = None


def cache_consulta(funcion):
    cache = OrderedDict()
    lock = RLock()

    @wraps(funcion)
    def consultar(c, *args, **kwargs):
        version = getattr(c, "version", None)
        if version is None:
            return funcion(c, *args, **kwargs)
        noticias = ARCHIVOS / "noticias.sqlite"
        sello = noticias.stat().st_mtime_ns if funcion.__name__ == "partido" and noticias.exists() else None
        clave = (version, sello, args, tuple(sorted(kwargs.items())))
        with lock:
            if clave in cache:
                cache.move_to_end(clave)
                return deepcopy(cache[clave])
        datos = funcion(c, *args, **kwargs)
        with lock:
            cache[clave] = datos
            if len(cache) > 128:
                cache.popitem(last=False)
        return deepcopy(datos)
    return consultar


def conectar():
    if not RUTA.is_file():
        raise SinCatalogo(f"Falta {RUTA.name}. Genera el catálogo con: python generar.py")
    version = (str(RUTA), RUTA.stat().st_mtime_ns)
    conn = sqlite3.connect(RUTA.resolve().as_uri() + "?mode=ro", uri=True, factory=ConexionCatalogo)
    conn.version = version
    conn.row_factory = sqlite3.Row
    return conn


_meta = {"version": None, "datos": {}}


def meta():
    estado = RUTA.stat()
    version = (estado.st_mtime_ns, estado.st_size)
    if _meta["version"] != version:
        with closing(conectar()) as c:
            _meta["datos"] = {r["clave"]: json.loads(r["valor"]) for r in c.execute("SELECT * FROM meta")}
        _meta["version"] = version
    return _meta["datos"]


def dias():
    return meta().get("days", [])


def dia_por_defecto():
    return meta().get("defaultDate") or (dias()[-1] if dias() else "")


def _resumen(r, visible):
    res = json.loads(r["resumen"])
    d = {"id": r["id"], "date": r["fecha"], "kickoff": r["kickoff"], "leagueId": r["liga_id"],
         "league": r["liga"], "country": r["pais"], "homeId": r["local_id"], "awayId": r["visita_id"],
         "home": r["local"], "away": r["visita"], "homeLogo": r["local_logo"], "awayLogo": r["visita_logo"],
         "homeGoals": r["goles_local"], "awayGoals": r["goles_visita"], "status": r["estado"],
         "statusLabel": res.get("statusLabel"), "halfTime": res.get("ht"), "hasAnalysis": "final" in res,
         "final": None, "pick": None, "stake": None, "pickProbability": None}
    if "resultReview" in res:
        d["resultReview"] = res["resultReview"]
    if visible and "final" in res:
        d.update(final=res["final"], pick=res["pick"], stake=res["stake"], pickProbability=res["pickProbability"])
    return d


@cache_consulta
def jornada(c, fecha, liga=None, estado=None, q="", visible=True):
    """Partidos de un día con filtros de liga (id o nombre), estado (finished/upcoming) y equipo."""
    filas = [_resumen(r, visible) for r in
             c.execute("SELECT * FROM partidos WHERE fecha=? ORDER BY pais IS NULL, pais, liga, kickoff, local", (fecha,))]
    conteo = Counter((p["leagueId"], p["league"], p["country"]) for p in filas)
    ligas = [{"id": i, "name": n, "country": pais, "count": k} for (i, n, pais), k in conteo.items()]
    q = (q or "").strip().casefold()
    if liga:
        filas = [p for p in filas if str(p["leagueId"]) == str(liga) or p["league"] == liga]
    if estado == "finished":
        filas = [p for p in filas if p["status"] == "finished"]
    elif estado == "upcoming":
        filas = [p for p in filas if p["status"] in PROXIMOS]
    if q:
        filas = [p for p in filas if q in f"{p['home']} {p['away']}".casefold()]
    return {"date": fecha, "leagues": ligas, "matches": filas}


def principal(c, match_id):
    """ID vigente de un partido que llegó duplicado desde otro proveedor."""
    fila = c.execute("SELECT partido FROM alias WHERE id=?", (match_id,)).fetchone()
    return fila["partido"] if fila else None


def clasificacion(c, temporada, fecha):
    if not temporada or not fecha:
        return None
    fila = c.execute("SELECT filas FROM clasificacion WHERE temporada_id=? AND fecha=?", (temporada, fecha)).fetchone()
    return json.loads(fila["filas"]) if fila else None


def tiene_archivo(c):
    return c.execute("SELECT 1 FROM sqlite_master WHERE name='escudos'").fetchone() is not None


def vestir(c, resultados=(), tabla=()):
    ids = {r["teamId"] for r in tabla or ()}
    ids.update(r[k] for r in resultados for k in ("homeId", "awayId"))
    if not ids:
        return
    origen = "escudos" if tiene_archivo(c) else "equipos"
    marcas = ",".join("?" for _ in ids)
    equipos = {r["id"]: r for r in c.execute(f"SELECT id,nombre,logo FROM {origen} WHERE id IN ({marcas})", list(ids))}
    for r in tabla or ():
        r["logo"] = equipos[r["teamId"]]["logo"] if r["teamId"] in equipos else None
    for r in resultados:
        for lado in ("home", "away"):
            club = equipos.get(r[lado + "Id"])
            if club:
                r[lado] = club["nombre"]
                r[lado + "Logo"] = club["logo"]


def opciones(c, liga_id, equipo_id=None):
    if not tiene_archivo(c):
        return []
    sql = "SELECT t.id,t.etiqueta AS label,t.liga_id AS leagueId,l.nombre AS league FROM temporadas t JOIN ligas l ON l.id=t.liga_id "
    if equipo_id is None:
        filas = c.execute(sql + "WHERE t.liga_id=? ORDER BY t.fin DESC", (liga_id,))
    else:
        filas = c.execute(sql + "JOIN temporada_equipo e ON e.temporada_id=t.id WHERE e.equipo_id=? ORDER BY t.fin DESC,l.nombre", (equipo_id,))
    return [dict(r) for r in filas]


def historico(c, sid, equipo_id=None):
    r = c.execute("SELECT * FROM temporadas WHERE id=?", (sid,)).fetchone()
    datos = json.loads(r["datos"])
    resultados = datos["results"]
    if equipo_id is not None:
        resultados = [x for x in resultados if equipo_id in (x["homeId"], x["awayId"])]
    for x in resultados:
        local = equipo_id is None or x["homeId"] == equipo_id
        margen = (x["homeGoals"] - x["awayGoals"]) * (1 if local else -1)
        x.update(result="G" if margen > 0 else "P" if margen < 0 else "E", venue="L" if local else "V")
    vestir(c, resultados, datos["standings"])
    return r, datos["standings"] or [], resultados


def normalizar(titulo):
    limpio = unicodedata.normalize("NFKD", titulo.casefold())
    return " ".join(re.findall(r"[^\W_]+", "".join(c for c in limpio if not unicodedata.combining(c))))


def noticias_partido(d):
    lima = timezone(timedelta(hours=-5))
    corte = datetime.fromisoformat(d["kickoff"] or d["date"])
    if not corte.tzinfo:
        corte = corte.replace(tzinfo=lima)
    filas = list(d.get("news") or [])
    ruta = ARCHIVOS / "noticias.sqlite"
    if ruta.exists():
        with closing(sqlite3.connect(ruta.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            columnas = {r["name"] for r in db.execute("PRAGMA table_info(clubes)")}
            resumen = "coalesce(clubes.resumen,noticias.resumen)" if "resumen" in columnas else "noticias.resumen"
            tipo = "coalesce(clubes.tipo,noticias.tipo)" if "tipo" in columnas else "noticias.tipo"
            for lado in ("home", "away"):
                consulta = f"""SELECT titulo AS title,url,fuente AS source,publicado AS publishedAt,
                                     imagen AS image,{resumen} AS summary,{tipo} AS type
                              FROM clubes JOIN noticias ON noticias.id=clubes.noticia_id
                              WHERE clubes.equipo_id=? AND publicado<? ORDER BY publicado DESC"""
                filas.extend(dict(r, team=lado) for r in db.execute(consulta, (
                    d[lado + "Id"], corte.astimezone(timezone.utc).isoformat())))
    validas = []
    for n in filas:
        try:
            publicado = datetime.fromisoformat(n["publishedAt"])
        except (TypeError, ValueError):
            continue
        if not publicado.tzinfo:
            publicado = publicado.replace(tzinfo=timezone.utc)
        if publicado < corte and (n["url"] or "").startswith(("https://", "http://")):
            validas.append({**n, "publishedAt": publicado.astimezone(timezone.utc).isoformat()})
    urls, titulos, unicas = set(), set(), []
    for n in sorted(validas, key=lambda x: (x["publishedAt"], bool(x.get("image"))), reverse=True):
        url = (n["team"], n["url"])
        titulo = (n["team"], normalizar(n["title"]))
        if url not in urls and titulo not in titulos:
            horas = (corte - datetime.fromisoformat(n["publishedAt"])).total_seconds() / 3600
            unicas.append({**n, "hoursBefore": round(horas, 1)})
        urls.add(url)
        titulos.add(titulo)
    return seleccionar_noticias(unicas)


PRIORIDAD_TIPO = {"lesión": 0, "sanción": 0, "previa": 1, "declaraciones": 2, "fichaje": 3, "crónica": 4}
VENTANA_HORAS, VENTANA_MAXIMA, MINIMO_VENTANA, MAXIMO_EQUIPO = 72, 7 * 24, 3, 6


def seleccionar_noticias(noticias):
    """Por equipo: las de las 72 horas previas al inicio, de la más cercana a la más lejana; si hay menos de 3,
    se amplía hasta 7 días. Entre noticias de la misma franja de 6 horas, primero lesiones y sanciones,
    luego previas, declaraciones, fichajes y crónicas. Máximo 6 por equipo."""
    elegidas = []
    for lado in ("home", "away"):
        propias = [n for n in noticias if n["team"] == lado and 0 <= n["hoursBefore"] <= VENTANA_MAXIMA]
        cerca = [n for n in propias if n["hoursBefore"] <= VENTANA_HORAS]
        grupo = cerca if len(cerca) >= MINIMO_VENTANA else propias
        grupo.sort(key=lambda n: (int(n["hoursBefore"] // 6), PRIORIDAD_TIPO.get(n.get("type"), 5), n["hoursBefore"]))
        elegidas.extend(grupo[:MAXIMO_EQUIPO])
    return elegidas


@cache_consulta
def partido(c, match_id, visible=True):
    r = c.execute("SELECT * FROM partidos WHERE id=?", (match_id,)).fetchone()
    if not r:
        return None
    detalle = json.loads(r["detalle"])
    d = _resumen(r, visible)
    tiene = detalle.get("analysis") is not None
    d.update({k: detalle.get(k) for k in ("round", "venue", "season", "seasonId", "form", "comparison", "h2h",
                                           "news", "postMatchStats", "events", "lineups")})
    d["events"] = d["events"] or []
    d["played"] = d["status"] in ("finished", "in_progress")
    d["news"] = noticias_partido(d)
    d["analysis"] = detalle["analysis"] if visible else None
    d["eloHistory"] = detalle.get("eloHistory") if visible and tiene else None
    d["analysisLocked"] = tiene and not visible
    tabla = detalle.get("standings")
    d["standings"] = None
    if tabla:
        d["standings"] = {"date": tabla["date"], "rows": clasificacion(c, tabla["seasonId"], tabla["date"]),
                          "positions": tabla.get("positions")}
    vestir(c, d["form"]["home"] + d["form"]["away"] + d["h2h"]["matches"],
           d["standings"]["rows"] if tabla else [])
    return d


@cache_consulta
def ligas(c):
    return [{"id": r["id"], "name": r["nombre"], "country": r["pais"], "kind": r["tipo"], "season": r["temporada"],
             "matches": r["partidos"]} for r in c.execute("SELECT * FROM ligas ORDER BY pais IS NULL, pais, nombre")]


@cache_consulta
def liga(c, liga_id, visible=True, temporada=None):
    r = c.execute("SELECT * FROM ligas WHERE id=?", (liga_id,)).fetchone()
    if not r:
        return None
    datos = json.loads(r["datos"])
    seasons = opciones(c, liga_id)
    actual = {"id": r["temporada_id"], "label": r["temporada"], "league": r["nombre"], "leagueId": liga_id}
    seasons.insert(0, actual)
    if temporada and str(actual["id"]) != temporada:
        if not any(str(x["id"]) == temporada for x in seasons):
            return None
        hist, tabla, resultados = historico(c, temporada)
        for x in resultados:
            x["competition"] = r["nombre"]
        return {"id": liga_id, "name": r["nombre"], "country": r["pais"], "kind": r["tipo"], "season": hist["etiqueta"],
                "seasonId": hist["id"], "seasons": seasons, "historical": True, "standingsDate": hist["fin"],
                "standings": tabla, "results": resultados, "recent": [], "upcoming": []}
    tabla = clasificacion(c, r["temporada_id"], datos.get("standingsDate"))
    vestir(c, datos.get("results", []), tabla)
    partidos = [_resumen(x, visible) for x in
                c.execute("SELECT * FROM partidos WHERE liga_id=? ORDER BY fecha, kickoff", (liga_id,))]
    return {"id": r["id"], "name": r["nombre"], "country": r["pais"], "kind": r["tipo"], "season": r["temporada"],
            "seasonId": r["temporada_id"], "standingsDate": datos.get("standingsDate"),
            "standings": tabla, "seasons": seasons, "historical": False,
            "results": datos.get("results", []),
            "upcoming": [p for p in partidos if p["status"] in PROXIMOS],
            "recent": [p for p in reversed(partidos) if p["status"] == "finished"][:20]}


@cache_consulta
def equipo(c, equipo_id, visible=True, temporada=None):
    r = c.execute("SELECT * FROM equipos WHERE id=?", (equipo_id,)).fetchone()
    seasons = opciones(c, None, equipo_id)
    if not r and not seasons:
        return None
    if not r:
        r = dict(c.execute("SELECT * FROM escudos WHERE id=?", (equipo_id,)).fetchone())
        r.update(datos="{}", liga_id=None, pais=None)
        temporada = temporada or str(seasons[0]["id"])
    datos = json.loads(r["datos"])
    liga_info = c.execute("SELECT * FROM ligas WHERE id=?", (r["liga_id"],)).fetchone()
    actual = liga_info["temporada_id"] if liga_info else None
    if actual:
        seasons.insert(0, {"id": actual, "label": liga_info["temporada"], "league": liga_info["nombre"], "leagueId": liga_info["id"]})
    if temporada and temporada != str(actual):
        opt = next((x for x in seasons if str(x["id"]) == temporada), None)
        if not opt:
            return None
        hist, tabla, resultados = historico(c, temporada, equipo_id)
        for x in resultados:
            x["competition"] = opt["league"]
        resumen = c.execute("SELECT resumen FROM temporada_equipo WHERE temporada_id=? AND equipo_id=?", (temporada, equipo_id)).fetchone()
        return {"id": equipo_id, "name": r["nombre"], "country": r["pais"], "logo": r["logo"],
                "league": {"id": opt["leagueId"], "name": opt["league"]}, "seasonId": hist["id"], "seasons": seasons,
                "historical": True, "position": next((x for x in tabla if x["teamId"] == equipo_id), None),
                "recent": resultados, "upcoming": [], "summary": json.loads(resumen[0]),
                **{k: datos.get(k) for k in ("city", "founded", "venue", "capacity")}}
    partidos = [_resumen(x, visible) for x in c.execute(
        "SELECT * FROM partidos WHERE local_id=? OR visita_id=? ORDER BY fecha, kickoff", (equipo_id, equipo_id))]
    vestir(c, datos.get("recent", []))
    posicion = None
    if liga_info:
        tabla = clasificacion(c, liga_info["temporada_id"], json.loads(liga_info["datos"]).get("standingsDate")) or []
        posicion = next((f for f in tabla if f["teamId"] == equipo_id), None)
    return {"id": r["id"], "name": r["nombre"], "country": r["pais"], "logo": r["logo"],
            "league": {"id": liga_info["id"], "name": liga_info["nombre"]} if liga_info else None,
            "position": posicion, "seasonId": actual, "seasons": seasons, "historical": False, **{k: datos.get(k) for k in ("city", "founded", "venue", "capacity", "summary")},
            "recent": datos.get("recent", []),
            "upcoming": [p for p in partidos if p["status"] in PROXIMOS]}
