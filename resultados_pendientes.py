"""Revisa los marcadores que faltan en el catálogo, con un presupuesto exclusivo de football-data.org."""
import argparse
import json
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path

from competiciones import COMPETICIONES
from vivo import Colector, FD, LIMA, RUTA, UTC, entorno, instante, preparar


def aplicar_revisiones(agenda, db, corte):
    filas = {tuple(r[:4]): r[4:] for r in db.execute("""select partido,fecha,local_id,visita_id,
                   motivo,comprobado,id_fd,gl,gv from revision_resultados""")}
    for e in agenda:
        if (e["fecha"] >= corte.isoformat() or None not in (e["gl"],e["gv"])
                or e["estado"] not in ("pending","scheduled","finished","postponed")):
            continue
        for ident in (e["id"], *e.get("alias", [])):
            fila = filas.get((ident, e["fecha"], e["local"], e["visita"]))
            if fila is None:
                continue
            razon, momento, origen, gl, gv = fila
            e["revisionResultado"] = dict(reason=razon, checkedAt=momento, sourceStatus=e["estado"], provider=FD)
            if origen and None not in (gl, gv):
                e.update(estado="finished", gl=gl, gv=gv)
            else:
                e["estado"]="unavailable"
            break


def revisar(catalogo, base, antes, presupuesto):
    from generar import clave_nombre
    with closing(sqlite3.connect(catalogo.resolve().as_uri()+"?mode=ro",uri=True)) as c:
        objetivos=c.execute("""select id,fecha,local_id,visita_id,liga from partidos where fecha<?
            and (goles_local is null or goles_visita is null) and estado in
            ('pending','scheduled','finished','postponed','unavailable') order by fecha,id""",(antes.isoformat(),)).fetchall()
        alias=defaultdict(set)
        for viejo,principal in c.execute("select id,partido from alias"):
            alias[principal].add(viejo)
        nombres={i:{clave_nombre(n) for n in [equipo,*json.loads(detalle).get("names",[])] if n}
                 for i,equipo,detalle in c.execute("select id,nombre,datos from equipos")}
    ligas={c.nombre:str(c.fd) for c in COMPETICIONES if c.fd}
    dias={r[1] for r in objetivos}
    observados={}
    cobertura={}
    ahora=datetime.now(UTC)
    with closing(sqlite3.connect(base)) as db:
        preparar(db)
        for ident,dia,liga,h,a,gl,gv in db.execute("""select id_proveedor,fecha,liga_proveedor,local_nombre,
            visita_nombre,goles_local,goles_visita from partidos where proveedor=? and estado='finished'
            and goles_local is not null and goles_visita is not null""",(FD,)):
            observados[str(ident)]=(dia,str(liga),{clave_nombre(h)},{clave_nombre(a)},gl,gv)
        colector=Colector(db,entorno(),presupuesto)
        # Agrupar fechas cercanas. Un día adicional cubre las últimas horas de Lima en UTC.
        while dias and colector.restantes and FD not in colector.no_disponibles:
            inicio=date.fromisoformat(min(dias))
            ventana={d for d in dias if d <= (inicio+timedelta(days=7)).isoformat()}
            fin=date.fromisoformat(max(ventana))+timedelta(days=1)
            previas,fallos=colector.restantes,colector.fallos
            filas=colector.pedir(FD,"/v4/matches",dateFrom=inicio.isoformat(),dateTo=fin.isoformat())
            razon=("sin_consulta" if previas==colector.restantes else "fallo_proveedor"
                   if colector.fallos!=fallos else "sin_coincidencia")
            cobertura.update(dict.fromkeys(ventana,razon))
            dias-=ventana
            for f in filas:
                gl,gv=(f["score"]["fullTime"].get(k) for k in ("home","away"))
                if f["status"]!="FINISHED" or None in (gl,gv):
                    continue
                def variantes(t):
                    return {clave_nombre(t[k]) for k in ("name","shortName") if t.get(k)}
                observados[str(f["id"])]=(instante(f["utcDate"]).astimezone(LIMA).date().isoformat(),
                    str(f["competition"]["id"]),variantes(f["homeTeam"]),variantes(f["awayTeam"]),gl,gv)
        propuestas={}
        usos=defaultdict(int)
        for ident,dia,h,a,liga in objetivos:
            ids=[j for j,(d,l,nh,na,gl,gv) in observados.items() if d==dia and l==ligas.get(liga)
                 and (j==ident or j in alias[ident] or (nombres.get(h,set())&nh and nombres.get(a,set())&na))]
            if len(ids)==1:
                propuestas[ident]=ids[0]
                usos[ids[0]]+=1
        cuenta=defaultdict(int)
        with db:
            for ident,dia,h,a,liga in objetivos:
                j=propuestas.get(ident)
                ok=j is not None and usos[j]==1
                motivo=("marcador_fd" if ok else "sin_cobertura_configurada" if liga not in ligas else
                        cobertura.get(dia,"fallo_proveedor" if FD in colector.no_disponibles else "sin_consulta"))
                gl,gv=observados[j][-2:] if ok else (None,None)
                db.execute("""insert into revision_resultados values(?,?,?,?,?,?,?,?,?)
                    on conflict(partido,fecha,local_id,visita_id) do update set motivo=excluded.motivo,
                    comprobado=excluded.comprobado,id_fd=excluded.id_fd,gl=excluded.gl,gv=excluded.gv
                    where revision_resultados.gl is null or excluded.gl is not null""",
                    (ident,dia,h,a,motivo,ahora.isoformat(),j if ok else None,gl,gv))
                cuenta[motivo]+=1
        print("Partidos",len(objetivos),"consultas",presupuesto-colector.restantes,"decisiones",dict(cuenta))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--antes-de",type=date.fromisoformat,required=True)
    p.add_argument("--presupuesto",type=int,default=16)
    p.add_argument("--catalogo",type=Path,default=RUTA.with_name("catalogo.sqlite"))
    args=p.parse_args()
    if args.presupuesto<0 or args.antes_de>datetime.now(LIMA).date():
        p.error("Se requiere un presupuesto no negativo y fechas pasadas")
    revisar(args.catalogo,RUTA,args.antes_de,args.presupuesto)
