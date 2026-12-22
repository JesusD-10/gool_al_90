"""Comparación de fuentes de apertura. La decisión se toma a medianoche en Lima."""
import csv
import json
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import date, datetime, time, timedelta
from itertools import groupby
import numpy as np

from actualizar_todo import respaldo_valido
from conexion import Archivo, Postgres
from experimentos.continuacion import FAMILIAS, politica
from experimentos.correr import metricas
from experimentos.rondas import comparar, quincena
from generar import LIMA, _instante
from modelos import CLASES

CAMPOS = "canonical_match_id provider bookmaker_slug market_type observed_at retrieved_at is_complete is_prematch odds_home odds_draw odds_away".split()


def lecturas(ruta):
    if ruta:
        with ruta.open(encoding="utf8") as f:
            yield from csv.DictReader(f)
        return
    copia=respaldo_valido()
    fuentes=[Archivo(copia)] if copia else []
    pg=Postgres()
    if pg.disponible():
        fuentes.append(pg)
    for fuente in fuentes:
        yield from fuente.filas("operational_odds_snapshots",columnas=CAMPOS)


def abrir(catalogo,cuotas, *, misma_casa=False):
    with closing(sqlite3.connect(catalogo.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        alias=dict(db.execute("select id,partido from alias"))
        juegos={}
        for i,f,k,h,a,analisis in db.execute("""select id,fecha,kickoff,goles_local,goles_visita,json_extract(detalle,'$.analysis')
              from partidos where estado='finished' and goles_local is not null and goles_visita is not null and kickoff is not null
              and json_type(detalle,'$.analysis')='object'"""):
            inicio=_instante(k)
            corte=datetime.combine(date.fromisoformat(f),time.min,LIMA)
            an=json.loads(analisis)
            if inicio<=corte or (an.get("publishedAt") and _instante(an["publishedAt"])>=corte):
                continue
            juegos[i]=(f,corte,inicio,np.array([an["final"][j] for j in CLASES]),0 if h>a else 2 if a>h else 1)
    primeras,ejecucion={},{}
    for r in lecturas(cuotas):
        i=alias.get(r["canonical_match_id"],r["canonical_match_id"])
        if i not in juegos or r["market_type"]!="1X2" or not all(r[k] in ("t","1","true") for k in ("is_prematch","is_complete")):
            continue
        f,corte,inicio,_,_=juegos[i]
        visto,recibido=(_instante(r[k]) for k in ("observed_at","retrieved_at"))
        proveedor,casa=r["provider"],r["bookmaker_slug"]
        if not visto or not recibido or not proveedor or not casa:
            continue
        disponible=max(visto,recibido)
        if disponible>=inicio:
            continue
        try:
            precio=tuple(float(r[k]) for k in ("odds_home","odds_draw","odds_away"))
        except (TypeError,ValueError):
            continue
        if not np.isfinite(precio).all() or min(precio)<=1:
            continue
        clave=(disponible,visto,proveedor,casa,precio)
        par=i,proveedor,casa
        destino = par if misma_casa else i
        if disponible<corte:
            if par not in primeras or clave<primeras[par]:
                primeras[par]=clave
        elif visto>=corte and (destino not in ejecucion or clave<ejecucion[destino]):
            ejecucion[destino]=clave
    if misma_casa:
        aperturas = {}
        for (i, _, _), lectura in primeras.items():
            if i not in aperturas or lectura < aperturas[i]:
                aperturas[i] = lectura
        filas = []
        for i, (_, _, proveedor, casa, precios) in aperturas.items():
            siguiente = ejecucion.get((i, proveedor, casa))
            dia, _, _, p, y = juegos[i]
            filas.append((dia, i, p, y, precios, siguiente[-1] if siguiente else None))
        return sorted(filas)
    casas=defaultdict(lambda:defaultdict(list))
    for (i,prov,casa),v in primeras.items():
        inversa=1/np.array(v[-1])
        casas[i][prov].append(inversa/inversa.sum())
    filas=[]
    for i,proveedores in casas.items():
        medias={k:np.mean(v,axis=0) for k,v in proveedores.items()}
        # Un proveedor puede transmitir varias casas. Pedir al menos tres y un 80 % de acuerdo.
        consenso=all(len(v)>=3 and np.mean(np.argmax(v,axis=1)==medias[k].argmax())>=.8
                     for k,v in proveedores.items()) and len({p.argmax() for p in medias.values()})==1
        filas.append((juegos[i][0],i,juegos[i][3],juegos[i][4],medias,
                      ejecucion[i][-1] if i in ejecucion else (np.nan,)*3,consenso))
    return sorted(filas)


def evaluar(b,catalogo,cuotas):
    juegos=abrir(catalogo,cuotas)
    if not juegos:
        b.fila("apertura","cobertura","total",{},dict(partidos=0))
        return
    acumulado=defaultdict(lambda:[0.,0])
    muestras=[]
    diferidos=[]
    for dia,grupo in groupby(juegos,key=lambda r:r[0]):
        fin=date.fromisoformat(dia)-timedelta(days=1)
        while diferidos and diferidos[0][0]<fin.isoformat():
            _,prov,delta=diferidos.pop(0)
            acumulado[prov][0]+=delta
            acumulado[prov][1]+=1
        for f,i,p,y,proveedores,precio,acuerdo in grupo:
            nombres=sorted(proveedores)
            delta=np.array([acumulado[k][0]/(40+acumulado[k][1]) for k in nombres])
            ps=np.array([proveedores[k] for k in nombres])
            # El prior de 40 partidos contra el modelo reduce la influencia de fuentes nuevas.
            mejor=ps[delta.argmin()]
            pesos=np.exp(-10*delta)
            combinada=np.average(ps,weights=pesos,axis=0)
            n=sum(acumulado[k][1] for k in nombres)
            fiabilidad=n/(n+40)*np.clip(.5-5*np.average(delta,weights=pesos),0,1)
            muestras.append((f,p,y,precio,[mejor,p+fiabilidad*(combinada-p),combinada if acuerdo else p],
                             nombres[delta.argmin()]))
            for k in nombres:
                diferidos.append((f,k,float(np.log(p[y]/proveedores[k][y]))))
    fechas=np.array([m[0] for m in muestras])
    q=np.array([quincena(f) for f in fechas])
    meses=np.array([f[:7] for f in fechas])
    p=np.array([m[1] for m in muestras])
    y=np.array([m[2] for m in muestras])
    precios=np.array([m[3] for m in muestras])
    opciones=np.array([m[4] for m in muestras])
    origen=np.array([m[5] for m in muestras])
    print("COBERTURA",len(juegos),"con precio posterior",np.isfinite(precios).all(axis=1).sum(),
          "por proveedor",{k:sum(k in j[4] for j in juegos) for k in sorted({k for j in juegos for k in j[4]})},flush=True)
    print("con acuerdo entre casas",sum(j[-1] for j in juegos),"con dos proveedores",sum(len(j[4])>=2 for j in juegos))
    for j,nombre in enumerate(FAMILIAS[8]):
        nuevo=p.copy()
        test=np.zeros(len(p),bool)
        for bloque in sorted(set(q)):
            # Excluir la víspera para no ajustar con un partido nocturno aún sin liquidar.
            tr=fechas<(date.fromisoformat(bloque)-timedelta(days=1)).isoformat()
            if tr.sum()<20:
                continue
            te=q==bloque
            fuentes=sorted(set(origen[te])) if j==0 else [None]
            pesos={}
            for fuente in fuentes:
                fit=tr if fuente is None else tr&(origen==fuente)
                aplicar=te if fuente is None else te&(origen==fuente)
                grid=np.linspace(0,1,51)
                w=0.
                if fit.sum()>=20:
                    costes=[]
                    for peso in grid:
                        pred=p[fit]+peso*(opciones[fit,j]-p[fit])
                        met=metricas(pred,y[fit])
                        b.fila(nombre,"busqueda",bloque,dict(peso=peso,proveedor=fuente),met)
                        costes.append(met["log_loss"])
                    w=grid[np.argmin(costes)]
                pesos[fuente or "todos"]=w
                nuevo[aplicar]=p[aplicar]+w*(opciones[aplicar,j]-p[aplicar])
            test|=te
            b.fila(nombre,"walk_forward",bloque,dict(pesos=pesos),metricas(nuevo[te],y[te]))
        if not test.any():
            b.fila(nombre,"cobertura","total",{},dict(partidos=0))
            continue
        ini,fin,w,n,ic=comparar(b,dict(dia=fechas[test],mes=meses[test],y=y[test]),nombre,"1x2",p[test],nuevo[test],"prueba")
        print(nombre,ini,fin,w,n,"limite95",ic)
        for variante,pred in (("base",p),("candidato",nuevo)):
            for proveedor in sorted(set(origen[test])):
                ix=test&(origen==proveedor)
                r=politica(pred[ix],y[ix],precios[ix])
                b.fila(nombre,"por_proveedor","total",dict(variante=variante,proveedor=proveedor),
                       metricas(pred[ix],y[ix]),r,{"1x2":r["roi"]})
            for mes in ["total",*sorted(set(meses[test]))]:
                ix=test if mes=="total" else test&(meses==mes)
                r=politica(pred[ix],y[ix],precios[ix])
                b.fila(nombre,"apuestas",mes,dict(variante=variante),dict(partidos=r["n"]),r,{"1x2":r["roi"]})
                if mes=="total":print("ROI",variante,r)
