"""Lectura del catálogo deportivo (catalogo.sqlite), que genera generar.py.

El archivo se abre en modo solo lectura en cada petición; si se regenera, la web lo usa sin reiniciar.
"""
import json
import os
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RUTA = Path(os.getenv("GOOL_CATALOGO", str(ROOT / "catalogo.sqlite")))
PROXIMOS = ("scheduled", "pending", "postponed", "in_progress")


class SinCatalogo(RuntimeError):
    pass


def conectar():
    if not RUTA.is_file():
        raise SinCatalogo(f"Falta {RUTA.name}. Genera el catálogo con: python generar.py")
    conn = sqlite3.connect(f"file:{RUTA.as_posix()}?mode=ro", uri=True)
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
    if visible and "final" in res:
        d.update(final=res["final"], pick=res["pick"], stake=res["stake"], pickProbability=res["pickProbability"])
    return d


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


def partido(c, match_id, visible=True):
    r = c.execute("SELECT * FROM partidos WHERE id=?", (match_id,)).fetchone()
    if not r:
        return None
    detalle = json.loads(r["detalle"])
    d = _resumen(r, visible)
    tiene = detalle.get("analysis") is not None
    d.update({k: detalle.get(k) for k in ("round", "venue", "season", "seasonId", "form", "comparison", "h2h",
                                           "news", "postMatchStats")})
    d["analysis"] = detalle["analysis"] if visible else None
    d["analysisLocked"] = tiene and not visible
    tabla = detalle.get("standings")
    d["standings"] = None
    if tabla:
        d["standings"] = {"date": tabla["date"], "rows": clasificacion(c, tabla["seasonId"], tabla["date"]),
                          "positions": tabla.get("positions")}
    return d


def ligas(c):
    return [{"id": r["id"], "name": r["nombre"], "country": r["pais"], "kind": r["tipo"], "season": r["temporada"],
             "matches": r["partidos"]} for r in c.execute("SELECT * FROM ligas ORDER BY pais IS NULL, pais, nombre")]


def liga(c, liga_id, visible=True):
    r = c.execute("SELECT * FROM ligas WHERE id=?", (liga_id,)).fetchone()
    if not r:
        return None
    datos = json.loads(r["datos"])
    partidos = [_resumen(x, visible) for x in
                c.execute("SELECT * FROM partidos WHERE liga_id=? ORDER BY fecha, kickoff", (liga_id,))]
    return {"id": r["id"], "name": r["nombre"], "country": r["pais"], "kind": r["tipo"], "season": r["temporada"],
            "seasonId": r["temporada_id"], "standingsDate": datos.get("standingsDate"),
            "standings": clasificacion(c, r["temporada_id"], datos.get("standingsDate")),
            "results": datos.get("results", []),
            "upcoming": [p for p in partidos if p["status"] in PROXIMOS],
            "recent": [p for p in reversed(partidos) if p["status"] == "finished"][:20]}


def equipo(c, equipo_id, visible=True):
    r = c.execute("SELECT * FROM equipos WHERE id=?", (equipo_id,)).fetchone()
    if not r:
        return None
    datos = json.loads(r["datos"])
    partidos = [_resumen(x, visible) for x in c.execute(
        "SELECT * FROM partidos WHERE local_id=? OR visita_id=? ORDER BY fecha, kickoff", (equipo_id, equipo_id))]
    liga_info = c.execute("SELECT * FROM ligas WHERE id=?", (r["liga_id"],)).fetchone() if r["liga_id"] else None
    posicion = None
    if liga_info:
        tabla = clasificacion(c, liga_info["temporada_id"], json.loads(liga_info["datos"]).get("standingsDate")) or []
        posicion = next((f for f in tabla if f["teamId"] == equipo_id), None)
    return {"id": r["id"], "name": r["nombre"], "country": r["pais"], "logo": r["logo"],
            "league": {"id": liga_info["id"], "name": liga_info["nombre"]} if liga_info else None,
            "position": posicion, **{k: datos.get(k) for k in ("city", "founded", "venue", "capacity", "summary")},
            "recent": datos.get("recent", []),
            "upcoming": [p for p in partidos if p["status"] in PROXIMOS]}
