from collections import defaultdict
from contextlib import closing
import json
import re
import sqlite3

import numpy as np
import modelos as M
from experimentos.alternativas import normalizar
from experimentos.muestra import CONTEOS
from experimentos.referencia import VALIDACION, PRUEBA


def isotonica(x,y,v):
    orden=np.argsort(x)
    valores,inicio,n=np.unique(x[orden],return_index=True,return_counts=True)
    sumas=np.add.reduceat(y[orden].astype(float),inicio)
    bloques=[]
    for alto,s,c in zip(valores,sumas,n):
        bloques.append((alto,s,c))
        while len(bloques)>1 and bloques[-2][1]/bloques[-2][2]>bloques[-1][1]/bloques[-1][2]:
            h,s,c=bloques.pop()
            _,s0,c0=bloques.pop()
            bloques.append((h,s+s0,c+c0))
    puntos,s,c=np.array(bloques).T
    return (s/c)[np.minimum(np.searchsorted(puntos,v),len(puntos)-1)]


def calibrar(metodo,p,y,q):
    if metodo=="identidad":
        return q
    if metodo=="temperatura":
        log=np.log(np.clip(p,1e-12,1))
        grid=np.linspace(.75,1.4,66)
        t=min(grid,key=lambda t:M.metricas(M.softmax(log/t),y)["logLoss"])
        return M.softmax(np.log(np.clip(q,1e-12,1))/t)
    if metodo=="isotonica":
        return normalizar(np.column_stack([isotonica(p[:,i],y==i,q[:,i]) for i in range(3)]))
    def logit(v):
        v=np.clip(v,.00001,.99999)
        return np.log(v/(1-v))
    resultado=[]
    for i in range(3):
        x=logit(p[:,i])
        w=np.array([1.,0.])
        opt=M._Adam([w],.025)
        for _ in range(80):
            g=1/(1+np.exp(-np.clip(x*w[0]+w[1],-30,30)))-(y==i)
            opt.paso([np.array([(g*x).mean()+.001*(w[0]-1),g.mean()])])
        resultado.append(1/(1+np.exp(-np.clip(logit(q[:,i])*w[0]+w[1],-30,30))))
    return normalizar(np.array(resultado).T)


def secundarios(b):
    from experimentos.correr import matrices,metricas
    d=b.d
    for k,etiqueta in (("over25",d["goles"].sum(axis=1)>2),("btts",d["goles"].min(axis=1)>0)):
        def pred(p,tr,te):
            from generar import VECTOR, CONTEXTO
            x=d["x"][:,:len(VECTOR)+len(CONTEXTO)]
            if p["metodo"]=="directo":
                modelo=M.MercadosDirectos().fit(x[tr],d["goles"][tr])
                prob=modelo.predecir(x[te])[k]
            else:
                a,v=matrices(x,tr,te)
                rho=M.ajustar_rho(*a[:,3:5].T,*d["goles"][tr].T)
                mats=[M.matriz_marcadores(h,vv,rho) for h,vv in v[:,3:5]]
                prob=np.array([m[np.add.outer(np.arange(len(m)),np.arange(len(m)))>2].sum()
                               if k=="over25" else m[1:,1:].sum() for m in mats])
            return np.c_[1-prob,prob]
        opts=[(k,{"metodo":m}) for m in ("directo","dixon_coles")]
        b.buscar(opts,pred,objetivo=etiqueta.astype(int))
        for nombre,p in opts:
            # Los dos métodos en la misma muestra reservada.
            for mes in PRUEBA:
                tr,te=b.folds[mes]
                b.fila(k,"comparacion",mes,p,metricas(pred(p,tr,te),etiqueta[te].astype(int)))
    for i,k in enumerate(CONTEOS):
        linea={"corners":9.5,"cards":4.5,"shots":24.5}[k]
        ms,rs=d["tasas"][:,i],d["totales"][:,i]
        for mes in [*VALIDACION,*PRUEBA]:
            tr,te=b.folds[mes]
            ok=np.isfinite(ms)&np.isfinite(rs)
            tr,te=tr[ok[tr]],te[ok[te]]
            if not len(tr) or not len(te):
                continue
            alpha=max(0,((rs[tr]-ms[tr])**2-ms[tr]).sum()/np.square(ms[tr]).sum())
            for nombre,disp in (("poisson",0),("negativa",alpha)):
                prob=np.array([M.lineas_conteo(float(mu),[linea],disp)[0]["over"] for mu in ms[te]])
                b.fila(k,"validacion" if mes in VALIDACION else "prueba",mes,dict(metodo=nombre,linea=linea),
                       metricas(np.c_[1-prob,prob],(rs[te]>linea).astype(int)),dict(alpha=disp))


def jugadas(catalogo):
    with closing(sqlite3.connect(catalogo.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        for dia,local,gl,gv,detalle in db.execute("""select fecha,local,goles_local,goles_visita,detalle from partidos
                where estado='finished' and goles_local is not null and goles_visita is not null order by fecha,kickoff,id"""):
            m=json.loads(detalle)
            a=m["analysis"] or {}
            mejores={}
            for o in a.get("value",[]):
                f,s=o["family"],o["market"]
                if not .0<o["edge"]<=.35 or o["probability"]<.30:
                    continue
                if f=="1x2":
                    acierto=gl==gv if s=="Empate" else gl>gv if s=="Gana "+local else gv>gl
                elif f=="btts":
                    acierto=(min(gl,gv)>0)==s.endswith("sí")
                else:
                    if f=="goals":
                        total=gl+gv
                    else:
                        datos=(m.get("postMatchStats") or {})
                        values=[]
                        for lado in ("home","away"):
                            stats=datos.get(lado) or {}
                            v=stats.get(f)
                            if f=="cards" and v is None and stats.get("yellow") is not None and stats.get("red") is not None:
                                v=stats["yellow"]+stats["red"]
                            values.append(v)
                        total=None if None in values else sum(values)
                    linea=float(re.search(r"\d+(?:[,.]\d+)?",s).group().replace(",","."))
                    acierto=None if total is None else (total>linea)==s.startswith("Más")
                if f not in mejores or o["edge"]>mejores[f][1]:
                    mejores[f]=(dia,o["edge"],o["odds"],acierto)
            yield from mejores.items()


def simular(juegos,umbral,fraccion):
    # Todas las apuestas de un día usan el mismo saldo inicial.
    por_dia=defaultdict(list)
    for dia,e,o,y in juegos:
        if e>=umbral and y is not None:
            por_dia[dia].append((min(.03,fraccion*e/(o-1)),o*y-1))
    saldo=pico=100.
    dd=ganancia=n=0
    for dia,filas in sorted(por_dia.items()):
        escala=max(1,sum(w for w,_ in filas))
        saldo*=1+sum(w*r for w,r in filas)/escala
        pico=max(pico,saldo)
        dd=max(dd,1-saldo/pico)
        ganancia+=sum(r for _,r in filas)
        n+=len(filas)
    return dict(n=n,roi=ganancia/n if n else None,saldo=saldo,drawdown=dd)


def valor(b):
    por=defaultdict(list)
    for f,j in jugadas(b.catalogo):
        por[f].append(j)
    for f,juegos in por.items():
        meses=sorted({j[0][:7] for j in juegos})
        for mes in meses[1:]:
            tr=[j for j in juegos if j[0][:7]<mes]
            te=[j for j in juegos if j[0][:7]==mes]
            grid=[(u,k) for u in (.03,.05,.08,.12,.16) for k in (.0625,.125,.25)]
            def anotar(fase,u,k,r):
                b.fila(f,fase,mes,dict(umbral=u,kelly=k),dict(partidos=r["n"]),r,{f:r["roi"]})
            for u,k in grid:
                anotar("ajuste_previo",u,k,simular(tr,u,k))
            u,k=max(grid,key=lambda par:simular(tr,*par)["saldo"] if simular(tr,*par)["n"]>=15 else -1)
            anotar("prueba",u,k,simular(te,u,k))


def apertura(b,historico):
    """Primera terna completa observada antes de la fecha de la ficha en Lima."""
    from experimentos.correr import metricas
    from generar import _instante, LIMA
    with closing(sqlite3.connect(b.catalogo.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        alias=dict(db.execute("select id,partido from alias"))
        partidos={i:(dia,inicio,goles,contra,json.loads(a)) for i,dia,inicio,goles,contra,a in db.execute(
            """select id,fecha,kickoff,goles_local,goles_visita,json_extract(detalle,'$.analysis')
               from partidos where estado='finished' and kickoff is not null and json_type(detalle,'$.analysis')='object'""")}
    primeros={}
    with closing(sqlite3.connect(historico.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        for i,v,*cuotas in db.execute("""select canonical_match_id,observed_at,odds_home,odds_draw,odds_away
            from operational_odds_snapshots where is_prematch in ('t','true','1') and is_complete in ('t','true','1')
            and market_type='1X2' order by observed_at,bookmaker_slug,rowid"""):
            i=alias.get(i,i)
            if i not in partidos:
                continue
            visto=_instante(v)
            fecha,inicio,*_=partidos[i]
            if not visto or visto>=_instante(inicio) or visto.astimezone(LIMA).date().isoformat()>=fecha:
                continue
            if i in primeros and primeros[i][0]<=visto:
                continue
            try:
                cuotas=np.array(cuotas,float)
            except (TypeError,ValueError):
                continue
            if np.isfinite(cuotas).all() and cuotas.min()>1:
                primeros[i]=(visto,(1/cuotas)/(1/cuotas).sum())
    if not primeros:
        b.fila("apertura","cobertura","total",{},dict(partidos=0))
        return
    meses,base,mercado,clases=[],[],[],[]
    for i,(_,p) in primeros.items():
        dia,_,gh,ga,a=partidos[i]
        meses.append(dia[:7])
        base.append([a["final"][k] for k in M.CLASES])
        mercado.append(p)
        clases.append(1-np.sign(gh-ga))
    meses,base,mercado,y=map(np.array,(meses,base,mercado,clases))
    for mes in sorted(set(meses))[1:]:
        tr,te=meses<mes,meses==mes
        def medir(w,idx):
            return metricas(base[idx]*(1-w)+mercado[idx]*w,y[idx])
        opciones=np.linspace(0,1,51)
        w=min(opciones,key=lambda w:medir(w,tr)["log_loss"])
        for nombre,peso in (("base",0),("con_apertura",w)):
            b.fila(nombre,"prueba",mes,dict(peso=peso),medir(peso,te),dict(ajuste=int(tr.sum())))
