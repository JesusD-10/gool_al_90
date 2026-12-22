"""Rondas reproducibles con selección histórica y auditoría en el catálogo actualizado.

Uso: python experimentos/rondas.py --ronda 1 --catalogo catalogo.sqlite
"""
import argparse
import csv
import json
import sqlite3
import sys
from collections import defaultdict
from contextlib import closing
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import modelos as M
from experimentos.correr import Banco, CSV, cortes, metricas
from experimentos.mercados import jugadas, simular
from experimentos.muestra import CONTEOS, RAIZ, cargar
from experimentos.referencia import BASES, PRUEBA, VALIDACION, referencias

# En cada familia, el valor cero reproduce exactamente al comparador.
PLAN = {
    1: [("localia", "1x2"), ("empate_equilibrio", "1x2"), ("favorito_extremo", "1x2")],
    2: [("consenso_red", "1x2"), ("empate_dc", "1x2"), ("elo_paridad", "1x2")],
    3: [("mezcla_goles", "over25"), ("mezcla_btts", "btts"), ("btts_desigualdad", "btts")],
    4: [("corners_favorito", "corners"), ("cards_paridad", "cards"), ("shots_ritmo", "shots")],
    5: [("cuota_maxima", "valor"), ("probabilidad_minima", "valor"), ("tope_diario", "valor")],
}
LINEAS = {"corners": 9.5, "cards": 4.5, "shots": 24.5}
INFORME = Path(__file__).with_name("INFORME.md")


def probabilidades(p):
    v = np.clip(p, 1e-12, 1)
    return v/v.sum(axis=1, keepdims=True)


def binaria(p):
    return np.column_stack((1-p, p))


def datos_historicos(d, ronda):
    meses = [*VALIDACION, *PRUEBA]
    indices = np.concatenate([cortes(d, mes)[1] for mes in meses])
    gh, ga = d["goles"][indices].T
    x = d["x"][indices]
    s = dict(dia=d["fecha"][indices], lh=x[:,3], la=x[:,4], y=1-np.sign(gh-ga))
    s["mes"] = np.array([d[:7] for d in s["dia"]])
    if ronda <= 2:
        ref = referencias(d)[indices]
        s.update({k:ref[:,j] for j,k in enumerate(BASES)})
        s["1x2"] = M.combinar_1x2(s)
    elif ronda == 3:
        por_mercado = defaultdict(list)
        for mes in meses:
            tr,te = cortes(d,mes)
            # Las 23 variables base y las cinco de contexto usadas en producción.
            from generar import VECTOR, CONTEXTO
            datos = d["x"][:,:len(VECTOR)+len(CONTEXTO)]
            directo = M.MercadosDirectos().fit(datos[tr],d["goles"][tr]).predecir(datos[te])
            rho = M.ajustar_rho(*datos[tr,3:5].T,*d["goles"][tr].T)
            dc = [M.mercados_goles(M.matriz_marcadores(h,a,rho)) for h,a in datos[te,3:5]]
            for k,probs in directo.items():
                por_mercado[k].extend(probs)
            por_mercado["dc_over25"].extend(next(v["over"] for v in m["overUnder"] if v["line"]==2.5) for m in dc)
            por_mercado["dc_btts"].extend(m["btts"]["yes"] for m in dc)
        s.update({k:np.asarray(v) for k,v in por_mercado.items()})
        s.update(y_over25=(gh+ga>2).astype(int),y_btts=(np.minimum(gh,ga)>0).astype(int))
    else:
        for j,k in enumerate(CONTEOS):
            preds=[]
            for mes in meses:
                tr,te=cortes(d,mes)
                mu,real=d["tasas"][tr,j],d["totales"][tr,j]
                ok=np.isfinite(mu)&np.isfinite(real)
                alpha=max(0.,((real[ok]-mu[ok])**2-mu[ok]).sum()/max(1e-9,(mu[ok]**2).sum())) if k!="shots" else 0.
                preds.extend(M.lineas_conteo(m,[LINEAS[k]],alpha)[0]["over"] if np.isfinite(m) else np.nan for m in d["tasas"][te,j])
            s[k]=np.array(preds)
            total=d["totales"][indices,j]
            s["y_"+k]=np.where(np.isfinite(total),total>LINEAS[k],-1).astype(int)
    return s


def datos_catalogo(ruta,ronda):
    filas=[]
    with closing(sqlite3.connect(ruta.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        sql="""SELECT fecha,goles_local,goles_visita,detalle FROM partidos WHERE estado='finished'
               AND goles_local IS NOT NULL AND goles_visita IS NOT NULL ORDER BY fecha,id"""
        for dia,gh,ga,detalle in db.execute(sql):
            m=json.loads(detalle)
            a=m.get("analysis")
            if not a:
                continue
            f=dict(mes=dia[:7],dia=dia,lh=a["expectedGoals"]["home"],la=a["expectedGoals"]["away"],y=1-np.sign(gh-ga))
            if ronda<=2:
                f.update({v["id"]:np.array([v["probs"][c] for c in M.CLASES]) for v in a["models"] if v["id"] in BASES})
                if not all(k in f for k in BASES):
                    continue
                f["1x2"]=M.combinar_1x2(f)
            elif ronda==3:
                if not a.get("directMarkets"):
                    continue
                f.update(a["directMarkets"],dc_btts=a["goals"]["btts"]["yes"],
                         dc_over25=next(v["over"] for v in a["goals"]["overUnder"] if v["line"]==2.5),
                         y_over25=int(gh+ga>2),y_btts=int(min(gh,ga)>0))
            else:
                stats=m.get("postMatchStats") or {}
                for k,linea in LINEAS.items():
                    f[k]=next((v["over"] for v in a["stats"].get(k,{}).get("lines",[]) if v["line"]==linea),np.nan)
                    valores=[]
                    for lado in ("home","away"):
                        st=stats.get(lado) or {}
                        valor=st.get(k)
                        if k=="cards" and valor is None and None not in (st.get("yellow"),st.get("red")):
                            valor=st["yellow"]+st["red"]
                        valores.append(valor)
                    f["y_"+k]=int(sum(valores)>linea) if None not in valores else -1
            filas.append(f)
    return {k:np.asarray([f[k] for f in filas]) for k in filas[0]} if filas else {}


def candidato(nombre,mercado,s,p,t):
    if t == 0:
        return p
    if mercado=="1x2":
        dif=p[:,0]-p[:,2]
        if nombre in ("localia","empate_equilibrio","favorito_extremo"):
            log=np.log(np.maximum(p,1e-12))
            if nombre=="localia":
                log[:,0]+=t
                log[:,2]-=t
            elif nombre=="empate_equilibrio":
                log[:,1]+=t*(1-abs(dif))
            else:
                log*=1+t*np.maximum(0,p.max(axis=1)-.5)[:,None]
            return M.softmax(log)
        if nombre=="consenso_red":
            peso=t*(s["neural"].argmax(axis=1)==p.argmax(axis=1))
            return probabilidades(p+peso[:,None]*(s["neural"]-p))
        if nombre=="empate_dc":
            empate=np.clip(p[:,1]+t*(s["dixonColes"][:,1]-p[:,1]),.001,.999)
            nuevo=p*((1-empate)/(1-p[:,1]))[:,None]
            nuevo[:,1]=empate
            return nuevo
        peso=t*(1-abs(dif))
        return probabilidades(p+peso[:,None]*(s["elo"]-p))
    q=p[:,1]
    if nombre.startswith("mezcla_"):
        return binaria(np.clip(q+t*(s["dc_"+mercado]-q),.00001,.99999))
    desequilibrio=np.minimum(2,abs(s["lh"]-s["la"]))
    efecto={"btts_desigualdad":desequilibrio,"corners_favorito":desequilibrio,
            "cards_paridad":1-desequilibrio,"shots_ritmo":np.clip(s["lh"]+s["la"]-2.5,-2,2)}[nombre]
    return binaria(1/(1+np.exp(-np.log(np.clip(q,1e-9,1)/(1-np.clip(q,0,1-1e-9)))-t*efecto)))


def comparar(b,s,nombre,mercado,base,ajuste,fase):
    y=s["y"] if mercado=="1x2" else s["y_"+mercado]
    mensual=[]
    for mes in sorted(set(s["mes"])):
        idx=s["mes"]==mes
        for variante,p in (("base",base),("candidato",ajuste)):
            b.fila(nombre,fase,mes,dict(variante=variante,mercado=mercado),metricas(p[idx],y[idx]))
        mensual.append(metricas(ajuste[idx],y[idx])["log_loss"]<metricas(base[idx],y[idx])["log_loss"])
    antes,despues=metricas(base,y),metricas(ajuste,y)
    for etiqueta,met in (("base",antes),("candidato",despues)):
        b.fila(nombre,fase,"total",dict(variante=etiqueta,mercado=mercado),met)
    delta=np.log(base[np.arange(len(y)),y].clip(1e-12,1))-np.log(ajuste[np.arange(len(y)),y].clip(1e-12,1))
    dias,grupo=np.unique(s["dia"],return_inverse=True)
    error=np.sqrt(np.square(np.bincount(grupo,weights=delta-delta.mean())).sum())/len(y)
    return antes,despues,sum(mensual),len(mensual),delta.mean()+1.96*error


def recortar(s,mercado,meses=None):
    mask=np.ones(len(s["dia"]),bool)
    if meses is not None:
        mask &= np.isin(s["mes"],meses)
    if mercado!="1x2":
        mask &= np.isfinite(s[mercado]) & (s["y_"+mercado]>=0)
    return {k:v[mask] for k,v in s.items()}


def ensayar(b,hist,reciente,ronda):
    salida=[]
    for nombre,mercado in PLAN[ronda]:
        def base(s):
            return s[mercado] if mercado=="1x2" else binaria(s[mercado])
        train=recortar(hist,mercado,VALIDACION)
        y=train["y"] if mercado=="1x2" else train["y_"+mercado]
        costes=[]
        grid=np.linspace(0,1,51) if nombre.startswith("mezcla_") or nombre in ("empate_dc","consenso_red","elo_paridad") else np.linspace(-.5,.5,51)
        for t in grid:
            pred=candidato(nombre,mercado,train,base(train),t)
            met=metricas(pred,y)
            costes.append(met["log_loss"])
            b.fila(nombre,"busqueda","total",dict(t=t,mercado=mercado),met)
        t=float(grid[np.argmin(costes)])
        controles=[]
        for fase,s in (("prueba",recortar(hist,mercado,PRUEBA)),("catalogo",recortar(reciente,mercado))):
            p=base(s)
            antes,despues,ganados,total,superior=comparar(b,s,nombre,mercado,p,candidato(nombre,mercado,s,p,t),fase)
            controles.append((antes,despues,ganados,total,superior))
        # Se exige mejora en la mayoría de los meses de ambas muestras, y en el intervalo
        # emparejado por día de la prueba histórica. El catálogo sirve de confirmación.
        pasa=all(w>n/2 and fin["brier"]<ini["brier"] and fin["log_loss"]<ini["log_loss"]
                 for ini,fin,w,n,_ in controles) and controles[0][4]<0
        salida.append((nombre,t,controles,pasa))
    return salida


def filtrar(juegos,nombre,t):
    if nombre=="cuota_maxima":
        return [j for j in juegos if j[2]<=t]
    if nombre=="probabilidad_minima":
        return [j for j in juegos if (1+j[1])/j[2]>=t]
    # Orden de inicio con desempate por ID. Decidir al llegar cada partido.
    usados=defaultdict(int)
    salida=[]
    for j in juegos:
        if usados[j[0]] < int(t):
            salida.append(j)
            usados[j[0]]+=1
    return salida


def quincena(dia):
    return dia[:7]+("-01" if dia[8:10]<="15" else "-16")


def politicas(b,ruta):
    grupos=defaultdict(list)
    for k,j in jugadas(ruta):
        if j[1]>=.03:
            grupos[k].append(j)
    resumen=[]
    for nombre,_ in PLAN[5]:
        for mercado,juegos in grupos.items():
            grid={"cuota_maxima":np.linspace(1.5,6.5,51),"probabilidad_minima":np.linspace(.3,.8,51),
                  "tope_diario":np.arange(1,52)}[nombre]
            base,candidatas=[],[]
            meses=defaultdict(list)
            for mes in sorted({quincena(j[0]) for j in juegos})[1:]:
                tr=[j for j in juegos if j[0]<mes]
                te=[j for j in juegos if quincena(j[0])==mes]
                ranking=[]
                for v in grid:
                    r=simular(filtrar(tr,nombre,v),.03,.25)
                    ranking.append(r["roi"] if r["n"]>=20 else -np.inf)
                    b.fila(nombre,"busqueda",mes,dict(mercado=mercado,t=float(v)),dict(partidos=r["n"]),r,{mercado:r["roi"]})
                mejor=float(grid[np.argmax(ranking)]) if np.isfinite(ranking).any() else None
                seleccion=filtrar(te,nombre,mejor) if mejor is not None else te
                base.extend(te)
                candidatas.extend(seleccion)
                meses[mes[:7]].extend(seleccion)
                for etiqueta,js in (("base",te),("candidato",seleccion)):
                    r=simular(js,.03,.25)
                    b.fila(nombre,"prueba",mes,dict(mercado=mercado,variante=etiqueta,t=mejor),dict(partidos=r["n"]),r,{mercado:r["roi"]})
            resumen.append((nombre,mercado,simular(base,.03,.25),simular(candidatas,.03,.25),
                            [simular(v,.03,.25) for v in meses.values()]))
    return resumen


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ronda",required=True,type=int,choices=range(1,9))
    ap.add_argument("--catalogo",type=Path,default=RAIZ/"catalogo.sqlite")
    ap.add_argument("--historico",type=Path,default=RAIZ/"historico.sqlite")
    ap.add_argument("--cuotas",type=Path,help="Extracto local de aperturas con proveedor y hora de recepción para la ronda 8")
    ap.add_argument("--confirmar",action="store_true",help="Contrastar el catálogo actualizado y conservar la ronda original en el CSV")
    a=ap.parse_args()
    informe=INFORME.read_text(encoding="utf8")
    if a.ronda>1 and f"## Ronda {a.ronda-1}\n" not in informe:
        ap.error("Falta el informe de la ronda anterior")
    familia=f"ronda_{a.ronda}"
    with CSV.open(encoding="utf8") as f:
        filas=list(csv.DictReader(f))
    if not any(r["experimento"]=="ensamble" for r in filas):
        ap.error("Falta el banco de referencia")
    b=Banco(cargar(a.historico),familia)
    if a.ronda>=6:
        if a.confirmar:
            ap.error("--confirmar se aplica a las rondas 1 a 5")
        if a.ronda==8:
            from experimentos.aperturas import evaluar
            evaluar(b,a.catalogo,a.cuotas)
            from experimentos.politicas_ronda8 import evaluar_recomendaciones
            evaluar_recomendaciones(b,a.catalogo,a.cuotas)
        else:
            from experimentos.continuacion import deportes
            deportes(b,a.ronda,a.catalogo)
        b.guardar()
        return
    if a.confirmar:
        originales=[r for r in filas if r["experimento"]==familia and r["fase"]=="busqueda"]
        if not originales:
            ap.error("Faltan los parámetros de la ronda original")
        with closing(sqlite3.connect(a.catalogo.resolve().as_uri()+"?mode=ro",uri=True)) as db:
            fecha=json.loads(db.execute("select valor from meta where clave='updatedAt'").fetchone()[0])
        b.familia=f"{familia}_confirmacion_{fecha}"
        if a.ronda!=5:
            reciente=datos_catalogo(a.catalogo,a.ronda)
            for nombre,mercado in PLAN[a.ronda]:
                mejor=min((r for r in originales if r["variante"]==nombre),key=lambda r:float(r["log_loss"]))
                t=json.loads(mejor["parametros"])["t"]
                s=recortar(reciente,mercado)
                p=s[mercado] if mercado=="1x2" else binaria(s[mercado])
                ini,fin,w,n,_=comparar(b,s,nombre,mercado,p,candidato(nombre,mercado,s,p,t),"catalogo")
                print(nombre,t,ini["partidos"],ini["log_loss"],fin["log_loss"],w,n)
            b.guardar()
            return
    if a.ronda==5:
        for nombre,mercado,base,ajuste,_ in politicas(b,a.catalogo):
            print(nombre,mercado,base["roi"],base["n"],ajuste["roi"],ajuste["n"])
    else:
        controles=ensayar(b,datos_historicos(b.d,a.ronda),datos_catalogo(a.catalogo,a.ronda),a.ronda)
        for nombre,t,cs,ok in controles:
            print(nombre,t,"adoptable",ok,[(s["partidos"],s["log_loss"],e["log_loss"],s["brier"],e["brier"],w,n,ic) for s,e,w,n,ic in cs])
    b.guardar()


if __name__=="__main__":
    main()
