"""Filtros sobre la selección Kelly de la ficha. Ejecutar desde la raíz del repo."""
import csv
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MERCADOS = ("1x2", "goals", "btts", "corners", "cards")
CORTE = "2026-12-21"


@dataclass(frozen=True)
class Pick:
    dia: str
    liga: int
    mercado: str
    p: float
    cuota: float
    casa: float | None
    dispersion: float | None
    gano: bool | None

    @property
    def ventaja(self):
        return self.p * self.cuota - 1


def prob_casa(a, k):
    familia, lado, _ = k["key"]
    if familia == "1x2":
        probs = (a.get("market") or {}).get("probs")
        return probs[lado] / sum(probs) if probs and min(probs) > 0 else None
    nombre = k["market"]
    if familia == "btts":
        contrario = "Ambos anotan: " + ("no" if lado == "yes" else "sí")
    else:
        contrario = ("Menos" if lado == "over" else "Más") + nombre[nombre.index(" "):]
    for o in a["value"]:
        if o["market"] == contrario and o["family"] == familia:
            return o["odds"] / (o["odds"] + k["odds"])
    return None


def liquidar(clave, gl, gv, stats):
    familia, lado, linea = clave
    if None in (gl, gv):
        return None
    if familia == "1x2":
        return (gl > gv, gl == gv, gl < gv)[lado]
    if familia == "btts":
        return (min(gl, gv) > 0) == (lado == "yes")
    total = gl + gv
    if familia != "goals":
        valores = [(stats.get(equipo) or {}).get(familia) for equipo in ("home", "away")]
        if None in valores:
            return None
        total = sum(valores)
    return total > linea if lado == "over" else total < linea


def cargar(ruta, *, corte=CORTE, medir_dispersion=None):
    with closing(sqlite3.connect(ruta.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        consulta = """select fecha, liga_id, estado, goles_local, goles_visita, detalle from partidos
                      where fecha <= ? and kickoff is not null and json_extract(detalle,'$.analysis.stake.method')='kelly'
                      and json_extract(detalle,'$.analysis.dataUntil') <= fecha
                      and (json_extract(detalle,'$.analysis.publishedAt') is null
                           or julianday(json_extract(detalle,'$.analysis.publishedAt')) < julianday(kickoff))
                      and (json_extract(detalle,'$.analysis.market.asOf') is null
                           or julianday(json_extract(detalle,'$.analysis.market.asOf')) < julianday(kickoff))
                      order by fecha, julianday(kickoff), id"""
        for dia, liga, estado, gl, gv, detalle in db.execute(consulta, (corte,)):
            partido = json.loads(detalle)
            a = partido["analysis"]
            k = a["stake"]
            gano = liquidar(k["key"], gl, gv, partido.get("postMatchStats") or {}) if estado == "finished" else None
            dispersion = medir_dispersion(a, k) if medir_dispersion else a.get("agreement")
            yield Pick(dia, liga, k["family"], k["probability"], k["odds"], prob_casa(a, k), dispersion, gano)


def quincena(dia):
    return dia[:8] + ("01" if dia[8:] < "16" else "16")


def anteriores(picks, inicio):
    limite = (date.fromisoformat(inicio) - timedelta(days=1)).isoformat()
    return [p for p in picks if p.dia < limite]


def balance(picks):
    liquidados = [p for p in picks if p.gano is not None]
    return len(liquidados), sum(p.cuota * p.gano - 1 for p in liquidados)


def ajustar(grid, reglas, minimo, defecto):
    mejor = float("-inf")
    elegido = defecto
    for t in grid:
        n, neto = balance(reglas(t))
        if n >= minimo and neto > mejor:
            mejor, elegido = neto, t
    return elegido


def elegibles(picks, t):
    return [p for p in picks if p.ventaja >= t]


def umbrales(tr, te):
    parametros, salida = {}, []
    for m in MERCADOS:
        familia = [p for p in tr if p.mercado == m]
        grid = [.03 + i * .005 for i in range(51)]
        global_ = ajustar(grid, lambda t: elegibles(familia, t), 20, .03)
        for liga in sorted({p.liga for p in te if p.mercado == m}):
            local = [p for p in familia if p.liga == liga]
            n, _ = balance(local)
            mejor = ajustar(grid, lambda t: elegibles(local, t), 8, global_)
            t = (n * mejor + 30 * global_) / (n + 30)
            parametros[f"{m}/{liga}"] = t
            salida.extend(p for p in te if p.mercado == m and p.liga == liga and p.ventaja >= t)
    return salida, parametros


def cupo(picks, parametros):
    dispersion, maximo = parametros
    usados = Counter()
    salida = []
    for p in picks:
        if p.dispersion is not None and p.dispersion <= dispersion and usados[p.dia] < maximo:
            salida.append(p)
            usados[p.dia] += 1
    return salida


def confianza(tr, te):
    grid = [(s / 100, n) for s in range(3, 14) for n in (1, 2, 3, 5, 8)]
    t = ajustar(grid, lambda v: cupo(tr, v), 20, None)
    return (cupo(te, t) if t else te), {"dispersion_y_cupo": t}


def mezclar(picks, peso):
    salida = []
    for p in picks:
        prob = p.p if p.casa is None else p.p + peso * (p.casa - p.p)
        if prob >= .30 and .03 <= prob * p.cuota - 1 <= .35:
            salida.append(p)
    return salida


def mezcla(tr, te):
    salida, pesos = [], {}
    for m in MERCADOS:
        familia = [p for p in tr if p.mercado == m]
        t = ajustar([i / 50 for i in range(51)], lambda w: mezclar(familia, w), 20, 0.)
        pesos[m] = t
        salida.extend(mezclar([p for p in te if p.mercado == m], t))
    return salida, pesos


def evaluar(picks):
    for nombre, funcion in (("control", lambda tr, te: (te, {})), ("umbral_mercado_liga", umbrales),
                            ("confianza_con_cupo", confianza), ("mezcla_con_casa", mezcla)):
        total = []
        for bloque in sorted({quincena(p.dia) for p in picks})[1:]:
            tr = anteriores(picks, bloque)
            te = [p for p in picks if quincena(p.dia) == bloque]
            elegidos, params = funcion(tr, te)
            yield nombre, bloque, elegidos, params
            total.extend(elegidos)
        yield nombre, "total", total, {}


def main():
    picks = list(cargar(ROOT / "catalogo.sqlite"))
    ruta = ROOT / "experimentos/resultados.csv"
    with ruta.open(encoding="utf8", newline="") as f:
        lector = csv.DictReader(f)
        columnas = lector.fieldnames
        filas = [r for r in lector if r["experimento"] != "ronda_7_politicas"]
    for nombre, bloque, picks_bloque, params in evaluar(picks):
        for m in MERCADOS:
            js = [p for p in picks_bloque if p.mercado == m]
            n, neto = balance(js)
            roi = neto / n if n else None
            ajuste = {k: v for k, v in params.items()
                      if k == m or k.startswith(m + "/") or k == "dispersion_y_cupo"}
            filas.append(dict(fecha=date.today().isoformat(), experimento="ronda_7_politicas", variante=nombre,
                              fase="apuestas", mes=bloque, parametros=json.dumps(dict(mercado=m, ajuste=ajuste)),
                              roi_por_mercado=json.dumps({m: roi}), partidos=n,
                              detalle=json.dumps(dict(selecciones=len(js), neto=neto))))
            if bloque == "total":
                print(nombre, m, n, round(100 * roi, 2) if n else None)
    temporal = ruta.with_suffix(".tmp")
    with temporal.open("w", encoding="utf8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columnas)
        writer.writeheader()
        writer.writerows(filas)
    temporal.replace(ruta)


if __name__ == "__main__":
    main()
