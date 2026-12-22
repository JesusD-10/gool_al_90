"""Ensayos de recomendaciones con cortes quincenales y precios prepartido."""
from collections import defaultdict
from dataclasses import replace
from datetime import date, timedelta
from statistics import pstdev

import numpy as np

from experimentos.aperturas import abrir
from experimentos.politicas_ronda7 import (
    MERCADOS, anteriores, balance, cargar, confianza, mezcla, quincena, umbrales,
)
from modelos import CLASES, lineas_poisson

INICIO = "2026-11-01"
FIN = "2026-12-21"


def discrepancia(a, k):
    familia, lado, linea = k["key"]
    if familia == "1x2":
        base = {"elo", "poisson", "dixonColes", "logistic", "bayes"}
        ps = [m["probs"][CLASES[lado]] for m in a["models"] if m["id"] in base]
        return pstdev(ps) if len(ps) >= 2 else None
    if familia in ("cards", "corners"):
        media = a["stats"][familia]["total"]
        alternativa = lineas_poisson(media, [linea])[0][lado]
    else:
        if familia == "goals" and linea != 2.5:
            return None
        clave = "btts" if familia == "btts" else "over25"
        alternativa = a.get("directMarkets", {}).get(clave)
        if alternativa is None:
            return None
        if lado in ("under", "no"):
            alternativa = 1 - alternativa
    return abs(k["probability"] - alternativa)


def combinar(picks, pesos):
    return [replace(p, p=p.p + pesos[p.mercado] * (p.casa - p.p)) if p.casa is not None else p
            for p in picks]


def elegir_lado(prob, precios):
    opciones = [(p * cuota - 1, -i) for i, (p, cuota) in enumerate(zip(prob, precios))
                if p >= .30 and .03 <= p * cuota - 1 <= .35]
    return -max(opciones)[1] if opciones else None


def registrar(b, nombre, bloque, mercado, params, emitidas, n, neto):
    b.fila(nombre, "apuestas", bloque, dict(mercado=mercado, **params),
           dict(partidos=n), dict(emitidas=emitidas, neto=neto), {mercado: neto/n if n else None})


def ensayo_casa(b, juegos):
    """El lado se fija a medianoche. Solo el pago usa el siguiente precio."""
    totales = defaultdict(lambda: [0, 0, 0.])
    for bloque in sorted({quincena(j[0]) for j in juegos if INICIO <= j[0] <= FIN}):
        limite = (date.fromisoformat(bloque) - timedelta(days=1)).isoformat()
        tr = [j for j in juegos if j[0] < limite]
        te = [j for j in juegos if quincena(j[0]) == bloque and j[0] <= FIN]
        def prob_casa(precios):
            q = 1 / np.array(precios)
            return q / q.sum()
        def coste(w):
            return sum(-np.log((1-w)*p[y] + w*prob_casa(precio)[y]) for _, _, p, y, precio, _ in tr)
        peso = min(np.linspace(0, 1, 51), key=coste) if len(tr) >= 20 else 0.
        for nombre, w in (("casa_unica_control", 0.), ("casa_unica_mezcla", peso)):
            emitidas = n = 0
            neto = 0.
            for _, _, p, y, precio, siguiente in te:
                lado = elegir_lado((1-w)*p + w*prob_casa(precio), precio)
                if lado is not None:
                    emitidas += 1
                    if siguiente is not None:
                        n += 1
                        neto += siguiente[lado] * (y == lado) - 1
            registrar(b, nombre, bloque, "1x2", dict(peso=w), emitidas, n, neto)
            for i, x in enumerate((emitidas, n, neto)):
                totales[nombre][i] += x
    for nombre, valores in totales.items():
        registrar(b, nombre, "total", "1x2", {}, *valores)


def evaluar_recomendaciones(b, catalogo, cuotas):
    picks = list(cargar(catalogo, corte=FIN, medir_dispersion=discrepancia))
    _, pesos = mezcla(anteriores(picks, INICIO), [])
    totales = defaultdict(list)
    for bloque in sorted({quincena(p.dia) for p in picks if p.dia >= INICIO}):
        tr = anteriores(picks, bloque)
        te = [p for p in picks if quincena(p.dia) == bloque]
        ajustados = combinar(te, pesos)
        elegidos, umbral = umbrales(combinar(tr, pesos), ajustados)
        elegidos = [p for p in elegidos if p.p >= .30 and p.ventaja <= .35]
        filtrados, cupo = confianza(tr, te)
        for nombre, grupo, params in (
            ("control_ficha", te, {}),
            ("mezcla_fija_umbral_liga", elegidos, dict(pesos=pesos, umbrales=umbral)),
            ("discrepancia_especifica_cupo", filtrados, cupo),
        ):
            for m in MERCADOS:
                js = [p for p in grupo if p.mercado == m]
                totales[nombre, m].extend(js)
                registrar(b, nombre, bloque, m, params, len(js), *balance(js))
    for (nombre, m), js in totales.items():
        registrar(b, nombre, "total", m, {}, len(js), *balance(js))
    ensayo_casa(b, abrir(catalogo, cuotas, misma_casa=True))
