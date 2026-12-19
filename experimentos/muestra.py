"""Muestra cronológica del histórico firmado. Las etiquetas se guardan aparte de X."""
from collections import defaultdict
from contextlib import closing
from itertools import groupby
from pathlib import Path
import hashlib
import sqlite3

import numpy as np
import generar as G
from historico import HistoricoSQLite, firmado

RAIZ = Path(__file__).resolve().parents[1]
CACHE = RAIZ / ".qa-nube" / "experimentos"
EXTRAS = ["xg_f_h", "xg_c_a", "xg_f_a", "xg_c_h", "forma_h", "forma_a",
          "puesto_h", "puesto_a", "fuerza_liga", "derbi"]
CAMPOS = list(G.VECTOR) + list(G.CONTEXTO) + EXTRAS
CONTEOS = ["corners", "cards", "shots"]


def recorrer(partidos, stats, ciudades, europeas):
    motor = G.Motor(europeas)
    tablas = defaultdict(dict)
    for dia, grupo in groupby(partidos, key=lambda m: m["fecha"]):
        juegos = list(grupo)
        for m in juegos:
            h, a, c = m["local"], m["visita"], m["comp"]
            f = motor.caracteristicas(h, a, c, dia, m["neutral"])
            tabla = tablas[m["temporada"], m["grupo"]]
            orden = sorted(tabla, key=tabla.get, reverse=True)
            for lado, t in (("h", h), ("a", a)):
                puntos = [p for p, _ in motor.eq[t]["ult"]]
                f["forma_" + lado] = np.average(puntos, weights=range(1, len(puntos)+1)) if puntos else np.nan
                f["puesto_" + lado] = orden.index(t)+1 if t in tabla else np.nan
            f["fuerza_liga"] = np.mean([motor.eq[t]["elo"] for t in tabla]) if tabla else np.nan
            f["derbi"] = int(ciudades[h] == ciudades[a]) if ciudades.get(h) and ciudades.get(a) else np.nan
            medias, reales = [], []
            for k in CONTEOS:
                vs = [f[k+s] for s in ("_f_h", "_c_a", "_f_a", "_c_h")]
                medias.append(sum(vs)/2 if None not in vs else np.nan)
                valores = [stats.get((m["id"], t), {}).get(k) for t in (h,a)]
                reales.append(sum(valores) if None not in valores else np.nan)
            yield m, [f[k] for k in CAMPOS], medias, reales, min(f["n_h"], f["n_a"])
        for m in juegos:
            motor.actualizar(m, stats)
            tabla = tablas[m["temporada"], m["grupo"]]
            for t, gf, ga in ((m["local"], m["gl"], m["gv"]), (m["visita"], m["gv"], m["gl"])):
                pts, gd, goles = tabla.get(t, (0,0,0))
                tabla[t] = (pts + (3 if gf>ga else int(gf==ga)), gd+gf-ga, goles+gf)


def cargar(ruta):
    if not firmado(ruta):
        raise ValueError("Se requiere el histórico y su SHA-256 válido")
    CACHE.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(Path(__file__).read_bytes() + G.Motor.caracteristicas.__code__.co_code +
                            Path(G.__file__).read_bytes().split(b"class Motor:")[1].split(b"def resolver_agenda")[0] +
                            Path(str(ruta)+".sha256").read_bytes()).hexdigest()[:16]
    salida = CACHE / ("muestra-" + digest + ".npz")
    if not salida.exists():
        stats = G.estadisticas_partidos(HistoricoSQLite(ruta))
        with closing(sqlite3.connect(ruta.resolve().as_uri()+"?mode=ro", uri=True)) as db:
            ciudades = {int(i):v for i,v in db.execute("select id,city from teams")}
            europeas = {int(i) for i,n,p in db.execute("select c.id,c.name,p.name from competitions c left join countries p on p.id=c.country_id")
                        if (p or "").lower() in ("europe","europa","world","") and any(s in n.lower() for s in ("champions league","europa league","conference league"))}
            db.row_factory = sqlite3.Row
            filas = db.execute("""select cast(m.id as integer) id, cast(home_team_id as integer) local,
                cast(away_team_id as integer) visita, cast(season_id as integer) temporada,
                cast(s.competition_id as integer) comp, substr(match_date,1,10) fecha,
                coalesce(group_name,'') grupo, cast(home_score_ft as integer) gl, cast(away_score_ft as integer) gv,
                coalesce(neutral_venue in ('t','1','true'),0) neutral from matches m join seasons s on s.id=m.season_id
                where m.status='finished' and date_precision in ('day','datetime') and home_score_ft is not null
                and away_score_ft is not null and home_team_id is not null and away_team_id is not null
                and match_date<'2026-07-01' order by fecha,cast(m.id as integer)""")
            x, dias, ids, goles, tasas, totales, previos = [], [], [], [], [], [], []
            for m, f, tasas_f, totales_f, n in recorrer(filas, stats, ciudades, europeas):
                dias.append(m["fecha"])
                x.append(f)
                ids.append([m[k] for k in ("local","visita","comp","temporada","neutral")])
                goles.append([m["gl"],m["gv"]])
                tasas.append(tasas_f)
                totales.append(totales_f)
                previos.append(n)
        np.savez_compressed(salida, x=np.array(x,float), fecha=dias, ids=ids, goles=goles,
                            tasas=tasas, totales=totales, previos=previos)
    with np.load(salida) as archivo:
        return {k:archivo[k] for k in archivo.files}
