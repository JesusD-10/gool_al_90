"""Hipótesis de localía, fuerza de los equipos y apertura para las rondas 6 a 8."""
from collections import defaultdict
from contextlib import closing
from datetime import date
from itertools import groupby
import json
import math
import sqlite3

import numpy as np
import modelos as M
from conexion import Postgres
from experimentos.correr import cortes, metricas
from experimentos.referencia import BASES, PRUEBA, VALIDACION, referencias
from experimentos.rondas import comparar

FAMILIAS = {
    6: ("localia_resultado_liga", "localia_margen_liga", "empate_liga"),
    7: ("ataque_dinamico", "defensa_dinamica", "rendimiento_por_sede"),
    8: ("apertura_por_proveedor", "apertura_por_precision_previa", "apertura_concordante"),
}


def senales(eventos):
    """Cada fila es día, local, visita, liga, neutral, goles, goles y clave de evaluación.
    Las cuotas y los resultados del día no intervienen en el estado que lee el partido.
    """
    ligas = defaultdict(lambda: [0., 0., 0., 0.])
    globales = [0., 0., 0., 0.]
    clubes = defaultdict(lambda: [0., 0., 0., 0.])
    salida = {}
    for dia, grupo in groupby(eventos, key=lambda r:r[0]):
        cambios = defaultdict(lambda:[0.,0.,0.,0.])
        por_liga = defaultdict(lambda:[0.,0.,0.,0.])
        for _,h,a,liga,neutral,gh,ga,clave in grupo:
            ataque_h, defensa_h, sede_h, _ = clubes[h]
            ataque_a, defensa_a, _, sede_a = clubes[a]
            estado = ligas[liga]
            # Prior equivalente a 80 encuentros de la distribución global.
            localia = [(estado[k]-estado[3]*globales[k]/max(1,globales[3]))/(80+estado[3]) for k in range(3)]
            if clave is not None:
                valores = [0. if neutral else localia[0],0. if neutral else localia[1],localia[2],
                           ataque_h-ataque_a,defensa_h-defensa_a,0. if neutral else sede_h-sede_a]
                salida[clave] = valores
            if gh is None or ga is None:
                continue
            media_h,media_a=(1.35,1.35) if neutral else (1.50,1.20)
            pred_h=max(.25,min(4.5,media_h+ataque_h-defensa_a))
            pred_a=max(.25,min(4.5,media_a+ataque_a-defensa_h))
            rh=max(-3.,min(3.,gh-pred_h))
            ra=max(-3.,min(3.,ga-pred_a))
            cambios[h][0]+=.065*rh-.025*ataque_h
            cambios[a][0]+=.065*ra-.025*ataque_a
            cambios[h][1]-=.055*ra+.025*defensa_h
            cambios[a][1]-=.055*rh+.025*defensa_a
            if not neutral:
                cambios[h][2]+=.055*(rh-ra)-.08*sede_h
                cambios[a][3]+=.055*(ra-rh)-.08*sede_a
                for k,x in enumerate((np.sign(gh-ga),max(-3,min(3,gh-ga)),int(gh==ga),1)):
                    por_liga[liga][k]+=x
        for t,delta in cambios.items():
            clubes[t]=[max(-2.,min(2.,x+y)) for x,y in zip(clubes[t],delta)]
        for liga,delta in por_liga.items():
            for k,x in enumerate(delta):
                ligas[liga][k]+=x
                globales[k]+=x
    return salida


def historicos(d):
    idx=np.concatenate([cortes(d,m)[1] for m in [*VALIDACION,*PRUEBA]])
    elegibles=set(idx)
    eventos=((f,*map(int,ids[:3]),bool(ids[4]),int(g[0]),int(g[1]),i if i in elegibles else None)
             for i,(f,ids,g) in enumerate(zip(d["fecha"],d["ids"],d["goles"])))
    valores=senales(eventos)
    ref=referencias(d)[idx]
    base=M.combinar_1x2({k:ref[:,j] for j,k in enumerate(BASES)})
    return dict(dia=d["fecha"][idx], mes=np.array([f[:7] for f in d["fecha"][idx]]), base=base,
                x=np.array([valores[i] for i in idx]), y=1-np.sign(d["goles"][idx,0]-d["goles"][idx,1]))


def actuales(ruta):
    with closing(sqlite3.connect(ruta.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        agenda=list(db.execute("""select id, fecha,local_id,visita_id,liga_id,goles_local,goles_visita,estado,
                               json_extract(detalle,'$.analysis') from partidos order by fecha,id"""))
    fuente=Postgres()
    temporadas={int(r["id"]):int(r["competition_id"]) for r in fuente.filas("seasons","football_history",["id","competition_id"]) if r["competition_id"]}
    # Evitar usar el resultado del mismo partido que un proveedor fechó uno o dos días antes.
    fechas_pares=defaultdict(set)
    for _,f,h,a,c,*_ in agenda:
        fechas_pares[h,a,c].add(date.fromisoformat(f).toordinal())
    eventos=[]
    campos="match_date home_team_id away_team_id season_id neutral_venue home_score_ft away_score_ft status date_precision".split()
    for r in fuente.filas("matches","football_history",campos):
        if r["status"]!="finished" or r["date_precision"] not in ("day","datetime") or any(r[k] is None for k in campos[1:4]+campos[5:7]):
            continue
        h,a=int(r["home_team_id"]),int(r["away_team_id"])
        c=temporadas.get(int(r["season_id"]))
        f=r["match_date"][:10]
        ordinal=date.fromisoformat(f).toordinal()
        if any(abs(ordinal-d)<=2 for d in fechas_pares.get((h,a,c),())):
            continue
        eventos.append((f,h,a,c,r["neutral_venue"] in ("t","1","true"),int(r["home_score_ft"]),int(r["away_score_ft"]),None))
    clases,fechas,base,precios,ids=[],[],[],[],[]
    for i,f,h,a,c,gh,ga,estado,analisis in agenda:
        if estado!="finished" or None in (gh,ga):
            continue
        an=json.loads(analisis) if analisis else None
        # Consultar en el corte común de la ficha y su publicación, antes de incorporar el resultado real.
        if an:
            corte=min(f,an.get("dataUntil") or f)
            eventos.append((corte,h,a,c,False,None,None,i))
            base.append([an["final"][k] for k in M.CLASES])
            precios.append((an.get("market") or {}).get("best") or [np.nan]*3)
            clases.append(0 if gh>ga else 2 if gh<ga else 1)
            fechas.append(f)
            ids.append(i)
        eventos.append((f,h,a,c,False,gh,ga,None))
    valores=senales(sorted(eventos,key=lambda r:r[0]))
    return dict(dia=np.array(fechas),mes=np.array([f[:7] for f in fechas]),base=np.array(base),
                x=np.array([valores[i] for i in ids]),y=np.array(clases),cuotas=np.array(precios,float))


def politica(p,y,precios):
    # Una selección 1X2 por encuentro, umbral y tope de producción. Beneficio plano.
    edge=p*precios-1
    ok=np.isfinite(precios)&(precios>1)&(p>=.30)&(edge>=.03)&(edge<=.35)
    idx=np.flatnonzero(ok.any(axis=1))
    if not len(idx):
        return dict(n=0,roi=None)
    j=np.where(ok,edge,-np.inf)[idx].argmax(axis=1)
    return dict(n=len(j),roi=float(np.mean(precios[idx,j]*(y[idx]==j)-1)))


def ajustar(s,col,t):
    if t==0:
        return s["base"]
    delta=np.clip(s["x"][:,col],-2.,2.)*t
    direccion=np.array([0.,1.,0.]) if col==2 else np.array([1.,0.,-1.])
    return M.softmax(np.log(s["base"].clip(1e-12,1))+delta[:,None]*direccion)


def sub(s,mask):
    return {k:v[mask] for k,v in s.items()}


def deportes(b,n,ruta):
    h=historicos(b.d)
    train=sub(h,np.isin(h["mes"],VALIDACION))
    test=sub(h,np.isin(h["mes"],PRUEBA))
    cat=actuales(ruta)
    for col,nombre in enumerate(FAMILIAS[n],0 if n==6 else 3):
        valores=np.linspace(0,1,51)
        costes=[]
        for t in valores:
            p=ajustar(train,col,t)
            for mes in VALIDACION:
                idx=train["mes"]==mes
                b.fila(nombre,"busqueda",mes,dict(peso=t),metricas(p[idx],train["y"][idx]))
            met=metricas(p,train["y"])
            b.fila(nombre,"busqueda","total",dict(peso=t),met)
            costes.append(met["log_loss"])
        t=valores[np.argmin(costes)]
        decisiones=[]
        for fase,s in (("prueba",test),("catalogo",cat)):
            pred=ajustar(s,col,t)
            ini,fin,w,m,ic=comparar(b,s,nombre,"1x2",s["base"],pred,fase)
            decisiones.append(w>m/2 and ic<0 and fin["brier"]<ini["brier"] and fin["log_loss"]<ini["log_loss"])
            print(nombre,fase,round(t,2),ini,fin,w,m,"limite95",ic,flush=True)
            if "cuotas" in s:
                for etiqueta,ps in (("base",s["base"]),("candidato",pred)):
                    for mes in ["total",*sorted(set(s["mes"]))]:
                        ix=np.ones(len(ps),bool) if mes=="total" else s["mes"]==mes
                        roi=politica(ps[ix],s["y"][ix],s["cuotas"][ix])
                        b.fila(nombre,"apuestas",mes,dict(variante=etiqueta,peso=t),dict(partidos=roi["n"]),roi,{"1x2":roi["roi"]})
        print("ADOPCION",nombre,all(decisiones),flush=True)
