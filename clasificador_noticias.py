"""Clasificación local de titulares de fútbol. Entrenar con --entrenar."""
import argparse
import csv
import re
import unicodedata
from functools import lru_cache
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from zlib import crc32

import numpy as np

DATOS = Path(__file__).resolve().parent / "datos"
PESOS = DATOS / "modelo_noticias.npz"
DIM = 2**14
TIPOS = ("lesión", "sanción", "fichaje", "previa", "crónica", "declaraciones", "otra")
HISPANOS = set("argentina bolivia chile colombia cuba ecuador españa guatemala honduras méxico nicaragua panamá paraguay perú uruguay venezuela".split()) | {"costa rica", "el salvador", "república dominicana", "spain", "peru", "mexico"}
VETOS = (
    ("femenino", r"\b(femenin\w*|femenil\w*|liga f|women\w*|wsl|ladies|feminina|feminine)\b"),
    ("filial o inferiores", r"\b(sub|under|u) ?(1[5-9]|2[013])\b|\b(juvenil\w*|filial\w*|cantera|youth team|reserves|castilla|sevilla atletico)\b"),
    ("otro deporte", r"\b(baloncesto|basket\w*|basquet\w*|acb|nba|futsal|futbol sala|balonmano|handball|vol\w*bol|voley|tenis|tennis|esports?|e sports)\b"),
    ("videojuego", r"\b(ea (sports )?fc ?\d*|fifa ?\d{2}|ultimate team)\b|\bfifa\b.*\b(videojuego|consola|gaming)\b|\b(videojuego|consola|gaming|modo carrera)\b.*\bfifa\b"),
)
HOMONIMOS = {
    "liverpool": ("liverpool de montevideo", "liverpool de uruguay", "liverpool montevideo"),
    "racing": ("racing club de avellaneda", "racing de cordoba", "racing de ferrol"),
    "racing santander": ("racing club de avellaneda", "racing de ferrol", "racing club"),
    "racing club": ("racing de santander", "racing de ferrol"),
    "nacional": ("atletico nacional", "nacional de madeira", "nacional de asuncion", "el nacional"),
    "universitario": ("universitario de sucre", "universitario de vinto"),
}
# Indicadores de vocabulario compartidos entre lenguas y formas flexionadas.
LEXICO = (
    r"lesion|injur|baja medica|semana.s? de baja|esguince|muscular|fractur|tobillo|rodilla|hamstring|ankle|knee|desgarro|enfermeria",
    r"sancion|suspend|suspension|expulsion|expulsad|apelacion|roja directa|amarillas|red card|disciplin|match ban",
    r"ficha|traspas|cesion|cedido|incorpor|signs|transfer|loan|refuerzo|contrat|clausula|reconocimiento medico",
    r"previa|horario|donde ver|alineacion|antes de|recibe|visita a|pronostico|convocatoria|preview|kick off|line up|ahead of|to face",
    r"cronica|empata|empato|gole|vencio|derrot|remont|doblete|triunf|resumen del|draw|equalis|winner|beats|victoria|hat trick",
    r"declara|asegur|afirm|admit|explic|habla|dice|confiesa|rueda de prensa|says|admits|insists|entrevista",
)
PASADA = r"\b(ex jugador|exjugador|ex tecnico|ex del|antiguo jugador|former|recuerda su paso|hace una decada|mencion|compara con|camiseta de coleccion)\b"

# Contexto de los encuentros ficticios descritos en las semillas editoriales.
CONTEXTOS_SEMILLA = {
    "Sevilla": ("Betis", "La Liga", "España"),
    "Liverpool": ("Everton", "Premier League", "Inglaterra"),
    "Real Madrid": ("Getafe", "La Liga", "España"),
    "Athletic": ("Osasuna", "La Liga", "España"),
    "Benfica": ("Porto", "Primeira Liga", "Portugal"),
    "Ajax": ("PSV", "Eredivisie", "Países Bajos"),
    "Flamengo": ("Palmeiras", "Brasileirão", "Brasil"),
    "Alianza Lima": ("Universitario", "Liga 1", "Perú"),
    "Copenhague": ("Midtjylland", "Superliga", "Dinamarca"),
    "Roma": ("Inter", "Serie A", "Italia"),
    "Lyon": ("Lille", "Ligue 1", "Francia"),
    "Arsenal": ("Chelsea", "Premier League", "Inglaterra"),
    "Manchester City": ("Brentford", "Premier League", "Inglaterra"),
    "Brentford": ("Arsenal", "Premier League", "Inglaterra"),
}


def normal(texto):
    s = unicodedata.normalize("NFKD", (texto or "").casefold())
    return " ".join(re.findall(r"[^\W_]+", "".join(c for c in s if not unicodedata.combining(c))))


class Texto(HTMLParser):
    def __init__(self):
        super().__init__()
        self.partes = []

    def handle_data(self, data):
        self.partes.append(data)


def limpiar(texto, fuente="", *, titular=False):
    html = Texto()
    html.feed(unescape(texto or ""))
    s = " ".join(" ".join(html.partes).split()).strip()
    if fuente:
        separador = r"\s*[-|–—]\s*" if titular else r"(?:\s*[-|–—]\s*|\s+|^)"
        sufijo = separador + re.escape(fuente)
        s = re.sub("(?:" + sufijo + r")+\s*$", "", s, flags=re.I)
    return s.strip()


def resumen_extractivo(descripcion, titulo, fuente=""):
    s = limpiar(descripcion, fuente)
    s = " ".join(re.split(r"(?<=[.!?])\s+", s)[:2])
    if normal(s) in ("", normal(limpiar(titulo, fuente, titular=True))):
        return ""
    return s if len(s) <= 240 else s[:240].rsplit(" ", 1)[0].rstrip()


def contiene(texto, nombre):
    return bool(nombre and " " + nombre + " " in " " + texto + " ")


def analizar_texto(titulo, descripcion, club, nombres, rival, competicion, pais="", idioma=""):
    t = normal(titulo)
    texto = (t + " " + normal(descripcion)).strip()
    nombres = {normal(n) for n in [club, *(nombres or [])] if n}
    en_titulo = any(contiene(t, n) for n in nombres)
    parecido = any(contiene(t, otro) for n in nombres for otro in HOMONIMOS.get(n, ())
                   if otro not in nombres and otro != normal(club))
    motivo = next((m for m, patron in VETOS if re.search(patron, texto)), "")
    if not motivo and any(re.search(r"\b" + re.escape(n) + r" ?b\b", texto) for n in nombres):
        motivo = "filial o inferiores"
    if not motivo and not any(contiene(texto, n) for n in nombres):
        motivo = "club ausente"
    if not idioma:
        idioma = "en" if re.search(r"\b(the|ahead|after|before|their|against|says|signs)\b", t) else "es" if re.search(r"\b(el|la|los|del|ante|tras|para)\b", t) else ""
    coincide = ((idioma == "es" and pais.casefold() in HISPANOS) or
                (idioma == "en" and normal(pais) in ("inglaterra", "england", "gales", "scotland", "wales")))
    tokens = texto.split()
    terminos = tokens + [a + "_" + b for a, b in zip(tokens, tokens[1:])]
    if re.search(r"(?<![\w/-])\d{1,2}\s*[-–]\s*\d{1,2}(?![\w/-])", titulo):
        terminos.append("marcador_explicito")
    indices = {crc32(s.encode()) % DIM for s in terminos}
    senales = [True, en_titulo, contiene(texto, normal(rival)), contiene(texto, normal(competicion)),
               coincide, parecido, bool(motivo), bool(re.search(PASADA, texto)),
               *[bool(re.search(p, t)) for p in LEXICO]]
    return [*sorted(indices), *(DIM+i for i, si in enumerate(senales) if si)], motivo, parecido


@lru_cache(maxsize=1)
def pesos():
    with np.load(PESOS, allow_pickle=False) as archivo:
        return archivo["relevancia"], archivo["tipo"]


def evaluar(titulo, descripcion, club, nombres, rival, competicion, *, pais="", idioma="", umbral=0.6):
    x, veto, parecido = analizar_texto(titulo, descripcion, club, nombres, rival, competicion, pais, idioma)
    if veto:
        return dict(relevante=False, probabilidad=0., tipo="otra", motivo=veto)
    rel, tipos = pesos()
    p = float(1 / (1 + np.exp(-rel[x].sum())))
    tipo = TIPOS[tipos[x].sum(axis=0).argmax()]
    motivo = "aceptada" if p >= umbral else ("club homónimo" if parecido else "relevancia baja")
    return dict(relevante=p >= umbral, probabilidad=p, tipo=tipo, motivo=motivo)


def ajustar(xs, ys, clases):
    # Representación dispersa por ocurrencias; evita materializar N x 16384.
    fila = np.repeat(np.arange(len(xs)), [len(x) for x in xs])
    col = np.concatenate(xs)
    dim = DIM + 8 + len(LEXICO)
    w = np.zeros((dim, clases))
    y = np.array(ys)[:, None] if clases == 1 else np.eye(clases)[ys]
    for _ in range(350):
        logits = np.column_stack([np.bincount(fila, w[col,k], minlength=len(xs)) for k in range(clases)])
        if clases == 1:
            p = 1 / (1 + np.exp(-logits))
        else:
            exp = np.exp(logits - logits.max(axis=1, keepdims=True))
            p = exp / exp.sum(axis=1, keepdims=True)
        error = (p - y) / len(xs)
        grad = np.column_stack([np.bincount(col, error[fila,k], minlength=dim) for k in range(clases)])
        w -= 1.5 * (grad + 0.0006 * w)
    return w.astype("float32")


def leer(nombre):
    with (DATOS/nombre).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def entrenar():
    filas = leer("noticias_semilla.csv")
    historicas = leer("noticias_historicas.csv")
    rng = np.random.default_rng(90)
    # Agrupa variaciones del mismo titular y evita evaluar la misma plantilla.
    grupos = {}
    for i, f in enumerate(filas):
        clave = normal(f["titulo"]).replace(normal(f["club"]), "club")
        grupos.setdefault(clave, []).append(i)
    grupos = list(grupos.values())
    rng.shuffle(grupos)
    test = set()
    for grupo in grupos:
        test.update(grupo)
        if len(test) >= len(filas)*.2:
            break
    for f in historicas:
        filas.append(dict(f, relevante="1", tipo=""))
    xs = []
    for i, f in enumerate(filas):
        contexto = CONTEXTOS_SEMILLA.get(f["club"], ("", "", "")) if i < len(filas)-len(historicas) else ("", "", "")
        xs.append(analizar_texto(f["titulo"], "", f["club"], [], *contexto)[0])
    modelos = {}
    for nombre, clases in (("relevancia",1), ("tipo",len(TIPOS))):
        ids = [i for i,f in enumerate(filas) if clases == 1 or (f["relevante"]=="1" and f["tipo"])]
        y = {i:int(filas[i]["relevante"]) if clases==1 else TIPOS.index(filas[i]["tipo"]) for i in ids}
        train = [i for i in ids if i not in test]
        w = ajustar([xs[i] for i in train], [y[i] for i in train], clases)
        matriz = np.zeros((max(clases,2),)*2, int)
        for i in test.intersection(ids):
            logits = w[xs[i]].sum(axis=0)
            pred = int(logits[0] >= np.log(.6/.4)) if clases==1 else logits.argmax()
            matriz[y[i],pred] += 1
        print(nombre, f"{matriz.trace()}/{matriz.sum()} = {matriz.trace()/matriz.sum():.2%}")
        print(("0, 1" if clases==1 else ", ".join(TIPOS)), "(filas reales, columnas predichas)")
        print(matriz)
        w = ajustar([xs[i] for i in ids], [y[i] for i in ids], clases)
        modelos[nombre] = w.ravel() if clases==1 else w
    temporal = PESOS.with_suffix(".tmp")
    with temporal.open("wb") as f:
        np.savez_compressed(f, **modelos)
    temporal.replace(PESOS)
    pesos.cache_clear()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--entrenar", action="store_true", required=True)
    parser.parse_args()
    entrenar()
