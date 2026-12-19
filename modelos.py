"""Modelos de predicción en numpy: logística, Bayes gaussiano, Poisson, Dixon-Coles y red neuronal.

Clases de resultado: 0 = gana el local, 1 = empate, 2 = gana el visitante.
"""
import math

import numpy as np

CLASES = ("home", "draw", "away")
GOLES_MAX = 8  # la matriz de marcadores cubre 0..7 goles por equipo


def softmax(z):
    z = z - z.max(axis=1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(axis=1, keepdims=True)


class Estandarizador:
    def fit(self, X):
        self.media = X.mean(axis=0)
        self.desv = X.std(axis=0)
        self.desv[self.desv < 1e-9] = 1.0
        return self

    def transform(self, X):
        return (X - self.media) / self.desv


class _Adam:
    def __init__(self, parametros, lr):
        self.p, self.lr, self.t = parametros, lr, 0
        self.m = [np.zeros_like(x) for x in parametros]
        self.v = [np.zeros_like(x) for x in parametros]

    def paso(self, gradientes):
        self.t += 1
        for i, (x, g) in enumerate(zip(self.p, gradientes)):
            self.m[i] = 0.9 * self.m[i] + 0.1 * g
            self.v[i] = 0.999 * self.v[i] + 0.001 * g * g
            mh = self.m[i] / (1 - 0.9 ** self.t)
            vh = self.v[i] / (1 - 0.999 ** self.t)
            x -= self.lr * mh / (np.sqrt(vh) + 1e-8)


class LogisticaMultinomial:
    """Regresión logística multinomial con regularización L2."""

    def __init__(self, l2=1e-3, epocas=400, lr=0.05):
        self.l2, self.epocas, self.lr = l2, epocas, lr

    def fit(self, X, y):
        self.esc = Estandarizador().fit(X)
        Xs = self.esc.transform(X)
        n, d = Xs.shape
        self.W = np.zeros((d, 3))
        self.b = np.log(np.bincount(y, minlength=3) / n + 1e-9)
        Y = np.eye(3)[y]
        opt = _Adam([self.W, self.b], self.lr)
        for _ in range(self.epocas):
            P = softmax(Xs @ self.W + self.b)
            G = (P - Y) / n
            opt.paso([Xs.T @ G + self.l2 * self.W, G.sum(axis=0)])
        return self

    def predict_proba(self, X):
        return softmax(self.esc.transform(X) @ self.W + self.b)


class BayesGaussiano:
    """Bayes ingenuo con verosimilitudes gaussianas por clase."""

    def fit(self, X, y):
        self.esc = Estandarizador().fit(X)
        Xs = self.esc.transform(X)
        self.medias = np.stack([Xs[y == k].mean(axis=0) for k in range(3)])
        self.vars = np.stack([Xs[y == k].var(axis=0) + 0.05 for k in range(3)])
        self.prior = np.log(np.bincount(y, minlength=3) / len(y))
        return self

    def predict_proba(self, X):
        Xs = self.esc.transform(X)
        log = np.stack([
            -0.5 * (((Xs - self.medias[k]) ** 2) / self.vars[k] + np.log(2 * math.pi * self.vars[k])).sum(axis=1)
            for k in range(3)], axis=1) + self.prior
        # Atenúa el exceso de confianza típico de la hipótesis de independencia.
        return softmax(log / max(1.0, X.shape[1] / 4))


class RedNeuronal:
    """Perceptrón multicapa (dos capas ocultas, ReLU) con salida softmax."""

    def __init__(self, ocultas=(16, 8), l2=3e-3, epocas=200, lr=0.002, lote=256, semilla=7):
        self.ocultas, self.l2, self.epocas, self.lr, self.lote = ocultas, l2, epocas, lr, lote
        self.semilla = semilla

    def _adelante(self, X):
        activaciones = [X]
        for W, b in zip(self.W[:-1], self.b[:-1]):
            activaciones.append(np.maximum(0, activaciones[-1] @ W + b))
        return activaciones, softmax(activaciones[-1] @ self.W[-1] + self.b[-1])

    def fit(self, X, y, validacion=0.15, paciencia=12):
        """Con `validacion` > 0 reserva el último tramo (orden cronológico) y para cuando deja de mejorar."""
        rng = np.random.default_rng(self.semilla)
        corte = int(len(X) * (1 - validacion)) if validacion else len(X)
        self.esc = Estandarizador().fit(X[:corte])
        Xs = self.esc.transform(X)
        Xt, yt, Xv, yv = Xs[:corte], y[:corte], Xs[corte:], y[corte:]
        tamanos = [Xs.shape[1], *self.ocultas, 3]
        self.W = [rng.normal(0, math.sqrt(2 / a), (a, b)) for a, b in zip(tamanos, tamanos[1:])]
        self.b = [np.zeros(b) for b in tamanos[1:]]
        opt = _Adam(self.W + self.b, self.lr)
        Y = np.eye(3)[yt]
        mejor, sin_mejora = (np.inf, None, 0), 0
        for epoca in range(1, self.epocas + 1):
            orden = rng.permutation(len(Xt))
            for i in range(0, len(Xt), self.lote):
                idx = orden[i:i + self.lote]
                acts, P = self._adelante(Xt[idx])
                delta = (P - Y[idx]) / len(idx)
                gW, gb = [], []
                for capa in range(len(self.W) - 1, -1, -1):
                    gW.insert(0, acts[capa].T @ delta + self.l2 * self.W[capa])
                    gb.insert(0, delta.sum(axis=0))
                    if capa:
                        delta = (delta @ self.W[capa].T) * (acts[capa] > 0)
                opt.paso(gW + gb)
            if len(Xv):
                perdida = metricas(self._adelante(Xv)[1], yv)["logLoss"]
                if perdida < mejor[0] - 1e-4:
                    mejor = (perdida, ([w.copy() for w in self.W], [b.copy() for b in self.b]), epoca)
                    sin_mejora = 0
                else:
                    sin_mejora += 1
                    if sin_mejora >= paciencia:
                        break
        if mejor[1]:
            self.W, self.b = mejor[1]
            self.mejor_epoca = mejor[2]
        else:
            self.mejor_epoca = self.epocas
        return self

    def predict_proba(self, X):
        return self._adelante(self.esc.transform(X))[1]


def metricas(P, y):
    P = np.clip(P, 1e-12, 1)
    Y = np.eye(3)[y]
    return {"n": int(len(y)),
            "accuracy": float((P.argmax(axis=1) == y).mean()) if len(y) else None,
            "logLoss": float(-np.log(P[np.arange(len(y)), y]).mean()) if len(y) else None,
            "brier": float(((P - Y) ** 2).sum(axis=1).mean()) if len(y) else None}


def combinar_1x2(probabilidades):
    return .95 * probabilidades["logistic"] + .05 * probabilidades["elo"]


def fiabilidad(probabilidades, clases):
    p = np.asarray(probabilidades)
    observados = np.eye(3)[clases]
    grupos = np.minimum(9, (10 * p).astype(int))
    deciles = []
    for i in range(10):
        mascara = grupos == i
        n = int(mascara.sum())
        deciles.append(dict(decil=i+1, n=n, mean=float(p[mascara].mean()) if n else None,
                            frequency=float(observados[mascara].mean()) if n else None))
    return deciles


class MercadosDirectos:
    """Regresiones para O2,5 y BTTS con imputación ajustada en el bloque anterior."""
    def fit(self, x, goles):
        self.media = np.nansum(x, axis=0) / np.maximum(1, np.isfinite(x).sum(axis=0))
        x = np.where(np.isfinite(x), x, self.media)
        objetivos = {"over25": goles.sum(axis=1) > 2, "btts": goles.min(axis=1) > 0}
        self.modelos = {k: LogisticaMultinomial(epocas=85, l2=.007).fit(x, y.astype(int))
                        for k, y in objetivos.items()}
        return self

    def predecir(self, x):
        x = np.where(np.isfinite(x), x, self.media)
        pred = {}
        for k, modelo in self.modelos.items():
            p = modelo.predict_proba(x)[:, :2]
            pred[k] = p[:, 1] / p.sum(axis=1)
        return pred


def _poisson_pmf(lam, n=GOLES_MAX):
    k = np.arange(n)
    return np.exp(-lam + k * math.log(max(lam, 1e-9)) - np.array([math.lgamma(i + 1) for i in k]))


def matriz_marcadores(lh, la, rho=0.0):
    """Probabilidad de cada marcador (goles local x goles visitante) con la corrección Dixon-Coles."""
    M = np.outer(_poisson_pmf(lh), _poisson_pmf(la))
    if rho:
        M[0, 0] *= max(0.0, 1 - lh * la * rho)
        M[0, 1] *= max(0.0, 1 + lh * rho)
        M[1, 0] *= max(0.0, 1 + la * rho)
        M[1, 1] *= max(0.0, 1 - rho)
    return M / M.sum()


def resultado_desde_matriz(M):
    return np.array([np.tril(M, -1).sum(), np.trace(M), np.triu(M, 1).sum()])


def ajustar_rho(lh, la, gh, ga):
    """Estima rho de Dixon-Coles por máxima verosimilitud en una rejilla."""
    lh, la, gh, ga = map(np.asarray, (lh, la, gh, ga))
    p0h, p0a = np.exp(-lh), np.exp(-la)
    p1h, p1a = lh * p0h, la * p0a
    # Solo la corrección tau y la normalización dependen de rho.
    masa = -lh * la * p0h * p0a + lh * p0h * p1a + la * p1h * p0a - p1h * p1a
    mejor, valor = 0.0, -np.inf
    for rho in np.arange(-0.25, 0.101, 0.005):
        tau = np.ones_like(lh)
        tau = np.where((gh == 0) & (ga == 0), 1 - lh * la * rho, tau)
        tau = np.where((gh == 0) & (ga == 1), 1 + lh * rho, tau)
        tau = np.where((gh == 1) & (ga == 0), 1 + la * rho, tau)
        tau = np.where((gh == 1) & (ga == 1), 1 - rho, tau)
        ll = np.log(np.maximum(tau, 1e-9)).sum() - np.log(1 + rho * masa).sum()
        if ll > valor:
            mejor, valor = float(rho), ll
    return round(mejor, 3)


def mercados_goles(M):
    total = np.add.outer(np.arange(GOLES_MAX), np.arange(GOLES_MAX))
    p1, px, p2 = resultado_desde_matriz(M)
    marcadores = sorted(((float(M[i, j]), f"{i}-{j}") for i in range(GOLES_MAX) for j in range(GOLES_MAX)),
                        reverse=True)
    return {
        "1x2": {"home": float(p1), "draw": float(px), "away": float(p2)},
        "doubleChance": {"1X": float(p1 + px), "12": float(p1 + p2), "X2": float(px + p2)},
        "overUnder": [{"line": l, "over": float(M[total > l].sum()), "under": float(M[total < l].sum())}
                      for l in (0.5, 1.5, 2.5, 3.5, 4.5)],
        "btts": {"yes": float(M[1:, 1:].sum()), "no": float(1 - M[1:, 1:].sum())},
        "homeGoals": [{"line": l, "over": float(M[int(l + 0.5):, :].sum())} for l in (0.5, 1.5, 2.5)],
        "awayGoals": [{"line": l, "over": float(M[:, int(l + 0.5):].sum())} for l in (0.5, 1.5, 2.5)],
        "topScores": [{"score": s, "p": p} for p, s in marcadores[:8]],
        "matrix": [[round(float(M[i, j]), 4) for j in range(6)] for i in range(6)],
    }


def lineas_poisson(lam, lineas):
    """P(total > línea) y P(total < línea) para un conteo de Poisson de media lam."""
    pmf = _poisson_pmf(lam, n=80)
    acumulada = np.cumsum(pmf)
    return [{"line": l, "over": float(1 - acumulada[int(l)]), "under": float(acumulada[int(l)])} for l in lineas]


def validar_conteo(base, prueba):
    """Estima Var(Y|mu)=mu+alpha*mu² y compara log loss de conteo fuera de muestra."""
    if not base or not prueba:
        return None, dict(n=len(prueba), antes=None, candidato=None, aceptado=False)
    mu, y = np.asarray(base).T
    alpha = max(0., float(np.sum((y-mu)**2-mu) / max(1e-12, np.sum(mu**2))))
    valores = []
    for media, real in prueba:
        media = max(1e-9, media)
        pois = real*math.log(media)-media-math.lgamma(real+1)
        nb = pois
        if alpha > 1e-6:
            r = 1/alpha
            nb = (math.lgamma(real+r)-math.lgamma(r)-math.lgamma(real+1)
                  -r*math.log1p(media/r)+real*math.log(media/(media+r)))
        valores.append((-pois, -nb))
    antes, despues = map(float, np.mean(valores, axis=0))
    usar = despues < antes
    return alpha if usar else None, dict(n=len(prueba), antes=antes, candidato=despues, aceptado=usar)


def lineas_conteo(media, lineas, alpha=None):
    if not alpha:
        return lineas_poisson(media, lineas)
    r = 1/alpha
    p = (1 + media/r)**(-r)
    acumulada = [p]
    for k in range(1, int(max(lineas))+1):
        p *= (k-1+r)/k * media/(media+r)
        acumulada.append(min(1., acumulada[-1]+p))
    return [dict(line=l, under=acumulada[int(l)], over=1-acumulada[int(l)]) for l in lineas]
