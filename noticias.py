"""Actualiza noticias deportivas sin modificar el catálogo ni la base de origen."""
import argparse
import ipaddress
import json
import socket
import sqlite3
import time
import xml.etree.ElementTree as ET
from contextlib import closing
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from clasificador_noticias import HISPANOS, evaluar, limpiar, resumen_extractivo
import catalogo
from revisor_claude import Revisor

REVISOR = None   # se crea en main con el tope de --max-ia

from conexion import ARCHIVOS

RUTA = ARCHIVOS / "noticias.sqlite"
UTC = timezone.utc
LIMA = timezone(timedelta(hours=-5))


def fecha(valor):
    try:
        instante = datetime.fromisoformat(valor)
    except ValueError:
        instante = parsedate_to_datetime(valor)
    if not instante or not instante.tzinfo:
        raise ValueError("Fecha sin zona")
    return instante.astimezone(UTC).isoformat(timespec="seconds")


class SinRedireccion(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class Red:
    def __init__(self):
        self.ultima = 0
        self.cliente = build_opener(SinRedireccion())

    def leer(self, url):
        limite = time.monotonic() + 8
        for _ in range(4):
            partes = urlsplit(url)
            if partes.scheme not in ("https", "http") or not partes.hostname or partes.username or partes.password:
                raise ValueError("URL inválida")
            if any(not ipaddress.ip_address(x[4][0]).is_global for x in socket.getaddrinfo(partes.hostname, None)):
                raise ValueError("Destino privado")
            time.sleep(max(0, self.ultima + 1 - time.monotonic()))
            self.ultima = time.monotonic()
            restante = limite - self.ultima
            if restante <= 0:
                raise TimeoutError()
            cabeceras = {"User-Agent": "Mozilla/5.0", "Accept-Encoding": "identity"}
            try:
                with self.cliente.open(Request(url, headers=cabeceras), timeout=restante) as respuesta:
                    partes_cuerpo = []
                    total = 0
                    while total < 1024 * 1024:
                        if time.monotonic() >= limite:
                            raise TimeoutError()
                        bloque = respuesta.read1(min(65536, 1024 * 1024 - total))
                        if not bloque:
                            break
                        partes_cuerpo.append(bloque)
                        total += len(bloque)
                    return b"".join(partes_cuerpo), url
            except HTTPError as exc:
                if exc.code not in (301, 302, 303, 307, 308) or not exc.headers.get("Location"):
                    raise
                url = urljoin(url, exc.headers["Location"])
        raise ValueError("Demasiadas redirecciones")


class Metadatos(HTMLParser):
    imagen = descripcion = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag != "meta":
            return
        clave = (a.get("property") or a.get("name") or "").lower()
        if clave in ("og:image", "twitter:image"):
            self.imagen = self.imagen or a.get("content")
        if clave == "og:description" or (clave == "description" and not self.descripcion):
            self.descripcion = a.get("content")


ERRORES_RED = (OSError, ValueError, TypeError, HTTPException, ET.ParseError, URLError)


VENTANA_DIAS = 3


def buscar(red, nombre, idioma):
    if idioma == "en":
        consulta = f'"{nombre}" football -women -basketball when:{VENTANA_DIAS}d'
        region = dict(hl="en", gl="US", ceid="US:en")
    else:
        consulta = f'"{nombre}" fútbol -femenino -"Liga F" -baloncesto when:{VENTANA_DIAS}d'
        region = dict(hl="es-419", gl="PE", ceid="PE:es-419")
    cuerpo, _ = red.leer("https://news.google.com/rss/search?" + urlencode(dict(q=consulta, **region)))
    for n in ET.fromstring(cuerpo).findall("./channel/item")[:10]:
        yield dict(titulo=n.findtext("title"), url=n.findtext("link"), fuente=n.findtext("source") or "",
                   publicado=n.findtext("pubDate"), descripcion=n.findtext("description") or "")


def preparar(db):
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS noticias(id INTEGER PRIMARY KEY,equipo_id INTEGER,titulo TEXT,url TEXT UNIQUE,
            fuente TEXT,publicado TEXT,imagen TEXT,resumen TEXT,tipo TEXT,obtenido TEXT,normal TEXT UNIQUE);
        CREATE TABLE IF NOT EXISTS clubes(equipo_id INTEGER,noticia_id INTEGER,PRIMARY KEY(equipo_id,noticia_id));
        CREATE TABLE IF NOT EXISTS cache(equipo_id INTEGER PRIMARY KEY,ultima REAL);
        CREATE TABLE IF NOT EXISTS cache_idiomas(equipo_id INTEGER,idioma TEXT,ultima REAL,
            PRIMARY KEY(equipo_id,idioma));
        CREATE TABLE IF NOT EXISTS descartadas(url TEXT,titulo TEXT,equipo_id INTEGER,motivo TEXT,
            probabilidad REAL,obtenido TEXT,tipo TEXT,fuente TEXT,publicado TEXT,imagen TEXT,descripcion TEXT,
            contexto TEXT, PRIMARY KEY(equipo_id,url));
    """)
    with db:
        db.execute("BEGIN IMMEDIATE")
        for tabla, columnas in (("noticias", ("probabilidad REAL", "descripcion TEXT")),
                                ("clubes", ("contexto TEXT", "probabilidad REAL", "tipo TEXT",
                                            "descripcion TEXT", "resumen TEXT"))):
            existentes = {c["name"] for c in db.execute(f"PRAGMA table_info({tabla})")}
            for columna in columnas:
                if columna.split()[0] not in existentes:
                    db.execute(f"ALTER TABLE {tabla} ADD COLUMN {columna}")


def contexto(c, equipo, desde, hasta=None):
    fila = c.execute("SELECT nombre,pais,datos FROM equipos WHERE id=?", (equipo,)).fetchone()
    nombre, pais, datos = fila or ("", "", "{}")
    juego = c.execute("""SELECT id,CASE WHEN local_id=? THEN visita ELSE local END,liga
                         FROM partidos WHERE (local_id=? OR visita_id=?) AND julianday(kickoff)>=julianday(?)
                         AND (? IS NULL OR fecha<=?) ORDER BY julianday(kickoff),id LIMIT 1""",
                      (equipo,equipo,equipo,desde,hasta,hasta)).fetchone()
    partido, rival, liga = juego or ("", "", "")
    return dict(club=nombre, nombres=json.loads(datos).get("names", []), pais=pais or "",
                partido=partido, rival=rival, competicion=liga)


def decidir(db, equipo, n, ctx, umbral):
    titulo = limpiar(n["titulo"], n["fuente"], titular=True)
    descripcion = limpiar(n["descripcion"], n["fuente"])
    r = evaluar(titulo, descripcion, ctx["club"], ctx["nombres"], ctx["rival"], ctx["competicion"],
                pais=ctx["pais"], umbral=umbral)
    normal = catalogo.normalizar(n["titulo"])
    previo = db.execute("SELECT id FROM noticias WHERE url=? OR normal=? ORDER BY url=? DESC LIMIT 1",
                        (n["url"], normal, n["url"])).fetchone()
    contexto_json = json.dumps(ctx, ensure_ascii=False)
    resumen = None
    if r["relevante"] and REVISOR is not None:
        # Segundo filtro: Claude Haiku confirma el club, corrige el tipo y escribe el resumen.
        revision = REVISOR.revisar(equipo, n["url"], titulo, descripcion, ctx)
        if revision and not revision["correcto"]:
            r = {**r, "relevante": False, "motivo": "Claude: no trata sobre este club"}
        elif revision:
            r = {**r, "tipo": revision["tipo"], "motivo": "aceptada (Claude)"}
            resumen = revision["resumen"]
    if r["relevante"]:
        resumen = resumen or resumen_extractivo(descripcion, titulo)
        if not previo:
            previo = (db.execute("""INSERT INTO noticias(equipo_id,titulo,url,fuente,publicado,imagen,resumen,tipo,
                                    obtenido,normal,probabilidad,descripcion) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                                 (equipo,n["titulo"],n["url"],n["fuente"],n["publicado"],n["imagen"],resumen,
                                  r["tipo"],n["obtenido"],normal,r["probabilidad"],descripcion)).lastrowid,)
        else:
            db.execute("UPDATE noticias SET tipo=?,probabilidad=?,resumen=?,descripcion=? WHERE id=?",
                       (r["tipo"],r["probabilidad"],resumen,descripcion,previo[0]))
        db.execute("""INSERT OR REPLACE INTO clubes(equipo_id,noticia_id,contexto,probabilidad,tipo,
                      descripcion,resumen) VALUES(?,?,?,?,?,?,?)""",
                   (equipo,previo[0],contexto_json,r["probabilidad"],r["tipo"],descripcion,resumen))
        db.execute("DELETE FROM descartadas WHERE equipo_id=? AND url=?", (equipo,n["url"]))
    else:
        db.execute("""INSERT OR REPLACE INTO descartadas(url,titulo,equipo_id,motivo,probabilidad,obtenido,tipo,
                      fuente,publicado,imagen,descripcion,contexto) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                   (n["url"],n["titulo"],equipo,r["motivo"],r["probabilidad"],n["obtenido"],r["tipo"],
                    n["fuente"],n["publicado"],n["imagen"],descripcion,contexto_json))
        if previo:
            db.execute("DELETE FROM clubes WHERE equipo_id=? AND noticia_id=?", (equipo,previo[0]))
            db.execute("DELETE FROM noticias WHERE id=? AND NOT EXISTS(SELECT 1 FROM clubes WHERE noticia_id=?)",
                       (previo[0],previo[0]))
    return r["relevante"]


def actualizar(db, c, dias, consultas, umbral):
    ahora = datetime.now(UTC)
    hasta = (ahora.astimezone(LIMA).date() + timedelta(days=dias)).isoformat()
    partidos = c.execute("""SELECT local_id,visita_id,fecha FROM partidos WHERE julianday(kickoff)>=julianday(?)
                            AND fecha<=? ORDER BY kickoff,id""", (ahora.isoformat(), hasta))
    # Primero los equipos que juegan antes (hoy, luego mañana...): el orden por inicio ya lo garantiza.
    equipos = {}
    for local, visita, dia in partidos:
        for i in (local, visita):
            if i:
                equipos.setdefault(i, dia)
    manana = (ahora.astimezone(LIMA).date() + timedelta(days=1)).isoformat()
    red = Red()
    llamadas = aceptadas = descartadas = fallos = 0
    for equipo, dia in equipos.items():
        ctx = contexto(c, equipo, ahora.isoformat(), hasta)
        # Partido hoy o mañana: caché de 2 horas; si no, de 6.
        vigencia = 7200 if dia <= manana else 21600
        for idioma in (["es"] if ctx["pais"].casefold() in HISPANOS else ["es","en"]):
            if llamadas >= consultas:
                break
            reciente = time.time()-vigencia
            if db.execute("""SELECT 1 FROM cache_idiomas WHERE equipo_id=? AND idioma=? AND ultima>?
                              UNION ALL SELECT 1 FROM cache WHERE equipo_id=? AND ultima>?""",
                          (equipo,idioma,reciente,equipo,reciente)).fetchone():
                continue
            llamadas += 1
            try:
                items = list(buscar(red, ctx["club"], idioma))
            except ERRORES_RED:
                fallos += 1
                continue
            for n in items:
                if not n["titulo"] or not n["url"] or urlsplit(n["url"]).scheme not in ("http","https"):
                    continue
                try:
                    n["publicado"] = fecha(n["publicado"] or "")
                except (ValueError, TypeError):
                    continue
                n.update(obtenido=datetime.now(UTC).isoformat(), imagen=None)
                try:
                    html, final = red.leer(n["url"])
                    parser = Metadatos()
                    parser.feed(html.decode("utf8","replace"))
                    if parser.imagen:
                        imagen = urljoin(final, parser.imagen)
                        if urlsplit(imagen).scheme in ("http","https"):
                            n["imagen"] = imagen
                    if parser.descripcion and not resumen_extractivo(n["descripcion"], n["titulo"], n["fuente"]):
                        n["descripcion"] = parser.descripcion
                except ERRORES_RED:
                    pass
                with db:
                    if decidir(db, equipo, n, ctx, umbral):
                        aceptadas += 1
                    else:
                        descartadas += 1
            with db:
                db.execute("INSERT OR REPLACE INTO cache_idiomas VALUES(?,?,?)", (equipo,idioma,time.time()))
        if llamadas >= consultas:
            break
    print(f"{llamadas} consultas, {aceptadas} aceptadas, {descartadas} descartadas, {fallos} errores de búsqueda.")


ACEPTADAS = """SELECT c.equipo_id,n.url,n.titulo,n.fuente,n.publicado,n.imagen,
                      COALESCE(c.descripcion,n.descripcion,n.resumen,'') AS descripcion,n.obtenido,c.contexto,
                      COALESCE(c.tipo,n.tipo) AS tipo,COALESCE(c.probabilidad,n.probabilidad) AS probabilidad,
                      'aceptada' AS motivo
               FROM clubes c JOIN noticias n ON n.id=c.noticia_id"""


def reclasificar(db, c, umbral):
    with db:
        db.execute("BEGIN IMMEDIATE")
        filas = [*db.execute(ACEPTADAS), *db.execute("SELECT * FROM descartadas")]
        for n in filas:
            ctx = json.loads(n["contexto"]) if n["contexto"] else contexto(c, n["equipo_id"], n["obtenido"])
            decidir(db, n["equipo_id"], n, ctx, umbral)
        aceptadas = db.execute("SELECT count(*) FROM clubes").fetchone()[0]
        rechazadas = db.execute("SELECT count(*) FROM descartadas").fetchone()[0]
    print(f"{aceptadas} aceptadas, {rechazadas} descartadas (por club).")


def revisar(db, c, limite):
    for etiqueta, consulta in (("Aceptadas", ACEPTADAS), ("Descartadas","SELECT * FROM descartadas")):
        print(etiqueta)
        for n in db.execute("SELECT * FROM (" + consulta + ") ORDER BY obtenido DESC,url,equipo_id LIMIT ?", (limite,)):
            ctx = json.loads(n["contexto"]) if n["contexto"] else contexto(c,n["equipo_id"],n["obtenido"])
            p = "sin evaluar" if n["probabilidad"] is None else f"{n['probabilidad']:.1%}"
            print(f"{ctx['club']} | {n['titulo']} | {n['tipo']} | {p} | {n['motivo']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dias", type=int, default=3)
    parser.add_argument("--max-consultas", type=int, default=200)
    parser.add_argument("--umbral", type=float, default=0.6)
    parser.add_argument("--ventana-dias", type=int, default=3,
                        help="Antigüedad máxima de las noticias que se piden a Google News (when:Nd).")
    parser.add_argument("--max-ia", type=int, default=100,
                        help="Tope de revisiones con Claude Haiku por ejecución (0 la desactiva).")
    modo = parser.add_mutually_exclusive_group()
    modo.add_argument("--revisar", type=int)
    modo.add_argument("--reclasificar", action="store_true")
    args = parser.parse_args()
    VENTANA_DIAS = max(1, args.ventana_dias)
    if min(args.dias, args.max_consultas, args.revisar or 0) < 0 or not 0 <= args.umbral <= 1:
        parser.error("Comprueba los límites y el umbral (0 a 1).")
    with closing(sqlite3.connect(RUTA)) as db, closing(catalogo.conectar()) as c:
        preparar(db)
        if not args.revisar:
            REVISOR = Revisor(db, max(args.max_ia, 0))
        if args.reclasificar:
            reclasificar(db, c, args.umbral)
        elif args.revisar is not None:
            revisar(db, c, args.revisar)
        else:
            actualizar(db, c, args.dias, args.max_consultas, args.umbral)
        if REVISOR is not None:
            db.commit()
            estado = "activa" if REVISOR.activo else "inactiva (sin clave API_KEY_CLAUDE o --max-ia 0)"
            print(f"Revisión con Claude {estado}: {REVISOR.usadas} llamadas, {REVISOR.errores} errores.")
