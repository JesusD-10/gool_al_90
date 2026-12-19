"""Banco walk-forward. Ejemplo: python experimentos/correr.py --exp todos"""
import argparse
import csv
import json
import sqlite3
import sys
from contextlib import closing
from datetime import date
from pathlib import Path

import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import modelos as M
from experimentos.alternativas import SEMILLA, deportivo, modelos, normalizar, poisson
from experimentos.muestra import CACHE, CAMPOS, CONTEOS, RAIZ, cargar
from experimentos.referencia import BASES, PRUEBA, VALIDACION, referencias

FAMILIAS=("elo","poisson","caracteristicas","ordinal","mlp","boosting","ensamble","calibracion","secundarios","valor","apertura")
CSV=Path(__file__).with_name("resultados.csv")
COLUMNAS=["fecha","experimento","variante","fase","mes","parametros","log_loss","brier","acierto","ece","roi_por_mercado","partidos","detalle"]


def metricas(p,y):
    etiquetas=np.eye(p.shape[1])[y]
    bins=np.minimum((p*10).astype(int),9)
    ece=np.abs(np.bincount(bins.ravel(),weights=(p-etiquetas).ravel(),minlength=10)).sum()/p.size
    return dict(log_loss=-np.log(np.clip(p[np.arange(len(y)),y],1e-12,1)).mean(),
                brier=((p-etiquetas)**2).sum(axis=1).mean(),acierto=(p.argmax(axis=1)==y).mean(),ece=ece,partidos=len(p))


def cortes(d,mes):
    fechas=d["fecha"].astype("datetime64[D]")
    inicio=np.datetime64(mes+"-01")
    mascara=d["previos"]>=8
    tr=np.flatnonzero(mascara & (fechas>=inicio-np.timedelta64(365,"D")) & (fechas<inicio))
    te=np.flatnonzero(mascara & np.char.startswith(d["fecha"],mes))
    return tr,te


def matrices(x,tr,te):
    z=x[tr]
    media=np.nansum(z,axis=0)/np.maximum(1,np.isfinite(z).sum(axis=0))
    return np.where(np.isfinite(z),z,media),np.where(np.isfinite(x[te]),x[te],media)


class Banco:
    def __init__(self,d,familia):
        self.d,self.familia=d,familia
        self.y=1-np.sign(d["goles"][:,0]-d["goles"][:,1])
        self.folds={m:cortes(d,m) for m in [*VALIDACION,*PRUEBA]}
        self.filas=[]

    def fila(self,nombre,fase,mes,p,met,detalle=None,roi=None):
        self.filas.append(dict(fecha=date.today().isoformat(),experimento=self.familia,variante=nombre,fase=fase,
            mes=mes,parametros=json.dumps(p,sort_keys=True,ensure_ascii=False),roi_por_mercado=json.dumps(roi or {}),
            detalle=json.dumps(detalle or {},ensure_ascii=False),**met))

    def buscar(self,opciones,predecir,criterio="log_loss",objetivo=None):
        y=self.y if objetivo is None else objetivo
        def evaluar(nombre,param,fase,meses):
            todas,clases=[],[]
            for mes in meses:
                tr,te=self.folds[mes]
                p=predecir(param,tr,te)
                todas.append(p)
                clases.append(y[te])
                self.fila(nombre,fase,mes,param,metricas(p,y[te]))
            met=metricas(np.vstack(todas),np.concatenate(clases))
            self.fila(nombre,fase,"total",param,met)
            return met[criterio]
        puntuaciones=[evaluar(n,p,"validacion",VALIDACION) for n,p in opciones]
        n,p=opciones[np.argmin(puntuaciones)]
        evaluar(n,p,"prueba",PRUEBA)
        print(self.familia,n,p,"validacion",min(puntuaciones),flush=True)
        return n,p

    def guardar(self):
        anteriores=[]
        if CSV.exists():
            with CSV.open(encoding="utf8",newline="") as f:
                anteriores=[r for r in csv.DictReader(f) if r["experimento"]!=self.familia]
        tmp=CSV.with_suffix(".tmp")
        with tmp.open("w",encoding="utf8",newline="") as f:
            w=csv.DictWriter(f,fieldnames=COLUMNAS)
            w.writeheader()
            w.writerows(anteriores+self.filas)
        tmp.replace(CSV)


def ajustar_rhos(datos,gh,ga,ligas,objetivo):
    # Rejilla MLE, solo los cuatro marcadores afectados por tau.
    def ajuste(idx):
        l,a=datos[idx].T
        h,v=gh[idx],ga[idx]
        efectos=np.select([(h==0)&(v==0),(h==0)&(v==1),(h==1)&(v==0),(h==1)&(v==1)],[-l*a,l,a,-1],0.)
        coef=efectos[efectos!=0]
        grid=np.linspace(-.18,.09,19)
        return grid[np.log(np.maximum(1+coef[:,None]*grid,1e-9)).sum(axis=0).argmax()]
    global_=ajuste(slice(None))
    por_liga={c:ajuste(ligas==c) for c in set(objetivo) if (ligas==c).sum()>=150}
    return global_,np.array([por_liga.get(c,global_) for c in objetivo])


def ensayar(b,ruta):
    d,f=b.d,b.familia
    x=d["x"]
    if f in ("elo","poisson"):
        with closing(sqlite3.connect(ruta.resolve().as_uri()+"?mode=ro",uri=True)) as db:
            copas=[int(i) for i,k in db.execute("select id,kind from competitions") if k!="league"]
        d["copa"]=np.isin(d["ids"][:,2],copas)
        cfg,z=deportivo(d,f)
        opts=[(f,dict(p,indice=i)) for i,p in enumerate(cfg)]
        def estimar(p,tr,te):
            v=z[:,p["indice"]]
            if f=="elo":
                return M.LogisticaMultinomial(epocas=50).fit(v[tr],b.y[tr]).predict_proba(v[te])
            g,l=ajustar_rhos(v[tr],*d["goles"][tr].T,d["ids"][tr,2],d["ids"][te,2])
            return poisson(*v[te].T,g+(l-g)*p["rho_liga"],p["comun"])
        b.buscar(opts,estimar)
    elif f in ("ordinal","boosting","mlp","caracteristicas"):
        if f=="caracteristicas":
            bloques=[("base",list(range(23))),("descanso_carga",[9,10,23,24]),("forma", [32,33]),
                     ("elo_liga",[0,27,36]),("xg_remates",list(range(15,19))+list(range(28,32))),
                     ("posicion",[34,35]),("derbi",[37]),("todas",list(range(len(CAMPOS))))]
            opts=[(n,dict(columnas=sorted(set(list(range(23))+v)))) for n,v in bloques]
        else:
            opts=[(f,p) for p,_ in modelos(f)]
        def estimar(p,tr,te):
            if f=="caracteristicas":
                model=M.LogisticaMultinomial(epocas=70)
                sub=x[:,p["columnas"]]
            else:
                from experimentos.alternativas import Boosting,Ordinal
                cls={"mlp":M.RedNeuronal,"boosting":Boosting,"ordinal":Ordinal}[f]
                model=cls(**p)
                sub=x
            a,v=matrices(sub,tr,te)
            return model.fit(a,b.y[tr]).predict_proba(v)
        b.buscar(opts,estimar)
    elif f in ("ensamble","calibracion"):
        r=referencias(d)
        if f=="ensamble":
            rng=np.random.default_rng(SEMILLA)
            opts=[(k,dict(pesos=w.tolist())) for k,w in zip(BASES,np.eye(len(BASES)))]
            opts += [("promedio",dict(pesos=w.tolist())) for w in rng.dirichlet([2,2,2,1,.5,.25],96)]
            for i in range(1,len(BASES)):
                for j in range(i):
                    for peso in (.02,.05,.1,.2,.4,.6,.8,.9,.95,.98):
                        w=np.zeros(len(BASES))
                        w[i],w[j]=peso,1-peso
                        opts.append(("promedio_dos",dict(pesos=w.tolist())))
            b.buscar(opts,lambda p,tr,te:np.einsum("ijk,j->ik",r[te],p["pesos"]))
            # Comparación del apilamiento desplegado también en los meses reservados.
            for k in BASES:
                b.buscar([(k,{"base":k})],lambda p,tr,te:r[te,BASES.index(p["base"])])
        else:
            from experimentos.mercados import calibrar
            for nombre,probs in (("neural",r[:,0]),("ponderado",.95*r[:,1]+.05*r[:,2])):
                opts=[(nombre,dict(metodo=k)) for k in ("identidad","temperatura","platt","isotonica")]
                def estimar(p,tr,te):
                    idx=tr[np.isfinite(probs[tr,0])]
                    return calibrar(p["metodo"],probs[idx],b.y[idx],probs[te])
                b.buscar(opts,estimar,"ece")
    elif f=="secundarios":
        from experimentos.mercados import secundarios
        secundarios(b)
    elif f=="valor":
        from experimentos.mercados import valor
        valor(b)
    elif f=="apertura":
        from experimentos.mercados import apertura
        apertura(b,ruta)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exp",choices=(*FAMILIAS,"todos"),required=True)
    parser.add_argument("--historico",type=Path,default=RAIZ/"historico.sqlite")
    parser.add_argument("--catalogo",type=Path,default=RAIZ/"catalogo.sqlite")
    args=parser.parse_args()
    d=cargar(args.historico)
    for familia in FAMILIAS if args.exp=="todos" else (args.exp,):
        b=Banco(d,familia)
        b.catalogo=args.catalogo
        ensayar(b,args.historico)
        b.guardar()


if __name__=="__main__":
    main()
