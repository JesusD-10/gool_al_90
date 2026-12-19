"""Candidatos de investigación. No requieren dependencias adicionales a NumPy."""
from collections import defaultdict
from itertools import groupby, product
import numpy as np
from modelos import Estandarizador, LogisticaMultinomial, RedNeuronal, _Adam

SEMILLA = 9014


def normalizar(p):
    p=np.clip(p,1e-9,1)
    return p/p.sum(axis=1,keepdims=True)


def poisson(lh,la,rho=0,comun=0):
    # El componente compartido del Poisson bivariado se cancela en la diferencia.
    shared=np.minimum(lh,la)*comun
    h,a=lh-shared,la-shared
    k=np.arange(16)
    factorial=np.cumprod(np.r_[1.,k[1:]])
    ph=np.exp(-h[:,None])*h[:,None]**k/factorial
    pa=np.exp(-a[:,None])*a[:,None]**k/factorial
    draw=(ph*pa).sum(axis=1)
    home=(ph[:,1:]*np.cumsum(pa,axis=1)[:,:-1]).sum(axis=1)
    corr=ph[:,0]*pa[:,0]*h*a*rho
    return normalizar(np.column_stack((home+corr,draw-2*corr,1-home-draw+corr)))


def deportivo(d, familia):
    rng=np.random.default_rng(SEMILLA)
    if familia=="elo":
        grid=list(product((10,20,30),(25,55,80),(0,.6,1.),(0,.25,.5),(1,1.45)))
        configs=[dict(zip(("k","local","margen","regresion","k_copa"),grid[i])) for i in rng.choice(len(grid),60,replace=False)]
    else:
        grid=list(product((60,120,240,480,720),(2,8,24),(0,.06,.14),(0,.5,1)))
        configs=[dict(zip(("vida","prior","comun","rho_liga"),grid[i])) for i in rng.choice(len(grid),60,replace=False)]
    vec={k:np.array([c[k] for c in configs]) for k in configs[0]}
    n=len(configs)
    elo=defaultdict(lambda:np.zeros(n))
    goles=defaultdict(lambda:np.zeros((3,n)))
    temporada={}
    ultimo={}
    liga=defaultdict(lambda:np.array([15.,11.,10.]))
    nuevo=np.full((len(d["x"]),n,2 if familia!="elo" else 1),np.nan,dtype=np.float32)
    dias=d["fecha"].astype("datetime64[D]").astype(int)
    for dia,indices in groupby(range(len(dias)),key=dias.__getitem__):
        cambios=[]
        for i in indices:
            h,a,c,s,neutral=d["ids"][i]
            gh,ga=d["goles"][i]
            prom=liga[c][:2]/liga[c][2]
            if familia=="elo":
                rh,ra=[elo[t]*(1-vec["regresion"]*(temporada.get((t,c),s)!=s)) for t in (h,a)]
                diferencia=rh-ra+vec["local"]*(1-neutral)
                nuevo[i,:,0]=diferencia
                # K de copa diferenciado según el tipo de competición del histórico.
                factor=np.where(d["copa"][i],vec["k_copa"],1.)
                delta=vec["k"]*factor*(1+vec["margen"]*np.log1p(abs(gh-ga)))*((1+np.sign(gh-ga))/2-1/(1+10**(-diferencia/400)))
                cambios.append((h,a,c,s,rh+delta,ra-delta))
            else:
                prior=vec["prior"]
                forma=[]
                for t in (h,a):
                    estado=goles[t]*2**(-(dia-ultimo.get(t,dia))/vec["vida"])
                    forma.append(estado)
                ataque_h,defensa_h=(forma[0][:2]+prior*prom.mean())/(forma[0][2]+prior)
                ataque_a,defensa_a=(forma[1][:2]+prior*prom.mean())/(forma[1][2]+prior)
                ventaja=np.ones(2)*prom.mean() if neutral else prom
                nuevo[i,:,0]=np.clip(ventaja[0]*ataque_h*defensa_a/prom.mean()**2,.15,5)
                nuevo[i,:,1]=np.clip(ventaja[1]*ataque_a*defensa_h/prom.mean()**2,.15,5)
                cambios.append((h,a,c,s,forma[0]+np.array([[gh],[ga],[1]]),forma[1]+np.array([[ga],[gh],[1]])))
        for h,a,c,s,vh,va in cambios:
            if familia=="elo":
                elo[h],elo[a]=vh,va
                temporada[h,c]=temporada[a,c]=s
            else:
                goles[h],goles[a]=vh,va
                ultimo[h]=ultimo[a]=dia
        for i in range(i-len(cambios)+1,i+1):
            liga[d["ids"][i,2]]+=np.r_[d["goles"][i],1.]
    return configs,nuevo


class Ordinal:
    """Dos logits acumulados regularizados para derrota/empate/victoria local."""
    def __init__(self,l2,epocas):
        self.l2,self.epocas=l2,epocas

    def fit(self,x,y):
        self.esc=Estandarizador().fit(x)
        z=self.esc.transform(x)
        self.w=np.zeros((x.shape[1],2))
        self.b=np.zeros(2)
        objetivo=y[:,None]<=np.arange(2)
        opt=_Adam([self.w,self.b],.025)
        for _ in range(self.epocas):
            g=(1/(1+np.exp(-np.clip(z@self.w+self.b,-30,30)))-objetivo)/len(y)
            opt.paso([z.T@g+self.l2*self.w,g.sum(axis=0)])
        return self

    def predict_proba(self,x):
        q=1/(1+np.exp(-np.clip(self.esc.transform(x)@self.w+self.b,-30,30)))
        q.sort(axis=1)
        return normalizar(np.c_[q[:,0],q[:,1]-q[:,0],1-q[:,1]])


class Boosting:
    """Boosting multinomial de árboles de una división sobre cuantiles del ajuste."""
    def __init__(self,pasos,tasa,bins):
        self.pasos,self.tasa,self.bins=pasos,tasa,bins

    def fit(self,x,y):
        from modelos import softmax
        cortes=np.quantile(x,np.linspace(0,1,self.bins+1)[1:-1],axis=0)
        self.inicio=np.log(np.bincount(y,minlength=3)/len(y)+1e-8)
        z=np.tile(self.inicio,(len(y),1))
        objetivo=np.eye(3)[y]
        self.arboles=[]
        bins=np.array([np.searchsorted(cortes[:,j],x[:,j],side="right") for j in range(x.shape[1])])
        cuenta=np.array([np.bincount(b,minlength=self.bins).cumsum()[:-1] for b in bins])
        izq=np.maximum(cuenta,1)
        der=np.maximum(len(y)-cuenta,1)
        for _ in range(self.pasos):
            residuo=objetivo-softmax(z)
            suma=np.array([[np.bincount(b,weights=g,minlength=self.bins).cumsum()[:-1] for g in residuo.T] for b in bins])
            otra=residuo.sum(axis=0)[None,:,None]-suma
            ganancia=(suma**2/izq[:,None,:]+otra**2/der[:,None,:]).sum(axis=1)
            j,k=np.unravel_index(np.argmax(ganancia),ganancia.shape)
            l=self.tasa*suma[j,:,k]/izq[j,k]
            r=self.tasa*otra[j,:,k]/der[j,k]
            self.arboles.append((j,cortes[k,j],l,r))
            z+=np.where((bins[j]<=k)[:,None],l,r)
        return self

    def predict_proba(self,x):
        from modelos import softmax
        z=np.tile(self.inicio,(len(x),1))
        for j,c,l,r in self.arboles:
            z+=np.where((x[:,j]<c)[:,None],l,r)
        return softmax(z)


def modelos(familia):
    rng=np.random.default_rng(SEMILLA)
    for i in range(50):
        if familia=="mlp":
            p=dict(ocultas=(int(rng.choice([12,20,32])),12,6), l2=10**rng.uniform(-3,-.7),
                   epocas=int(rng.integers(9,25)),lr=10**rng.uniform(-3.2,-2.4),lote=256)
            yield p,RedNeuronal(**p,semilla=SEMILLA)
        elif familia=="boosting":
            p=dict(pasos=int(rng.integers(12,50)),tasa=rng.uniform(.15,.8),bins=int(rng.choice([4,8,12])))
            yield p,Boosting(**p)
        else:
            p=dict(l2=10**rng.uniform(-4,-.5),epocas=int(rng.integers(35,100)))
            yield p,Ordinal(**p)
