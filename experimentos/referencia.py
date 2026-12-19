"""Pronósticos mensuales del apilamiento de referencia, siempre fuera de ajuste."""
import hashlib
import inspect

import numpy as np
import generar as G
import modelos as M
from experimentos.muestra import CACHE, CAMPOS

MESES = np.arange("2025-07","2026-07",dtype="datetime64[M]").astype(str)
VALIDACION = MESES[3:9]
PRUEBA = MESES[9:]
BASES = ["neural","logistic","elo","dixonColes","poisson","bayes"]


def referencias(d):
    clave = hashlib.sha256(d["x"].tobytes()+d["goles"].tobytes()+d["fecha"].tobytes()+
                           d["totales"].tobytes()+inspect.getsource(G.entrenar).encode()+
                           inspect.getsource(M.RedNeuronal).encode()).hexdigest()[:16]
    indices = np.flatnonzero((d["previos"]>=8) & (d["fecha"]>=G.INICIO_ENTRENO))
    dias = d["fecha"][indices]
    y = 1-np.sign(d["goles"][:,0]-d["goles"][:,1])
    obs = None
    resultado = np.full((len(d["x"]),len(BASES),3),np.nan)
    for mes in MESES:
        ruta = CACHE / f"referencia-{mes}-{clave}.npz"
        corte = mes+"-01"
        i = np.searchsorted(dias,corte)
        idx = indices[np.char.startswith(dias,mes)]
        if not ruta.exists():
            if obs is None:
                obs=[]
                for j in indices:
                    feat = {k:float(v) if np.isfinite(v) else None for k,v in zip(CAMPOS,d["x"][j])}
                    for n,k in enumerate(("corners","cards")):
                        for nombre,tabla in (("media_","tasas"),("real_","totales")):
                            v=d[tabla][j,n]
                            feat[nombre+k]=float(v) if np.isfinite(v) else None
                    obs.append((str(d["fecha"][j]),feat,int(y[j]),*d["goles"][j]))
            params,red,usar,_,_ = G.entrenar(obs[:i],corte)
            feats=[r[1] for r in obs[i:i+len(idx)]]
            pred,z=G.predecir_base(feats,params)
            if usar:
                z=np.column_stack((z,[[f[k] for k in G.CONTEXTO] for f in feats]))
            pred["neural"]=red.predict_proba(z)
            np.savez(ruta,p=np.stack([pred[k] for k in BASES],axis=1))
        with np.load(ruta) as a:
            resultado[idx]=a["p"]
        print("Referencia",mes,len(idx),flush=True)
    return resultado
