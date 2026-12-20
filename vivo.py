"""Agenda, resultados y estadísticas de proveedores en una base propia."""
import argparse
import json
import sqlite3
import time
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from conexion import ARCHIVOS, Archivo, ROOT, entorno
from competiciones import COMPETICIONES, POR_AF, POR_FD, ligas_efectivas

UTC = timezone.utc
LIMA = timezone(timedelta(hours=-5))
AF, FD = "api-football", "football-data.org"
RUTA = ARCHIVOS / "vivo.sqlite"
DETALLES = {"statistics": "estadisticas", "events": "eventos", "lineups": "alineaciones"}
CAMPOS = {"Ball Possession": "posesion", "Total Shots": "remates", "Shots on Goal": "remates_arco",
          "Shots off Goal": "remates_fuera", "Blocked Shots": "bloqueados", "Corner Kicks": "corners",
          "Fouls": "faltas", "Yellow Cards": "amarillas", "Red Cards": "rojas", "Offsides": "fueras_juego",
          "Goalkeeper Saves": "atajadas", "Total passes": "pases", "Passes accurate": "pases_precisos",
          "expected_goals": "xg"}


def preparar(db):
    db.row_factory = sqlite3.Row
    db.executescript("""
    CREATE TABLE IF NOT EXISTS partidos(proveedor TEXT,id_proveedor TEXT,fecha TEXT,kickoff_utc TEXT,
      liga_proveedor TEXT,temporada TEXT,local_proveedor TEXT,visita_proveedor TEXT,local_nombre TEXT,
      visita_nombre TEXT,goles_local INTEGER,goles_visita INTEGER,ht_local INTEGER,ht_visita INTEGER,
      estado TEXT,ronda TEXT,estadio TEXT,actualizado TEXT,PRIMARY KEY(proveedor,id_proveedor));
    CREATE TABLE IF NOT EXISTS estadisticas(proveedor TEXT,id_proveedor TEXT,equipo_proveedor TEXT,
      posesion REAL,remates INTEGER,remates_arco INTEGER,remates_fuera INTEGER,bloqueados INTEGER,
      corners INTEGER,faltas INTEGER,amarillas INTEGER,rojas INTEGER,fueras_juego INTEGER,atajadas INTEGER,
      pases INTEGER,pases_precisos INTEGER,xg REAL,actualizado TEXT,PRIMARY KEY(proveedor,id_proveedor,equipo_proveedor));
    CREATE TABLE IF NOT EXISTS eventos(proveedor TEXT,id_proveedor TEXT,minuto INTEGER,extra INTEGER,
      equipo_proveedor TEXT,tipo TEXT,detalle TEXT,jugador TEXT,asistencia TEXT);
    CREATE INDEX IF NOT EXISTS eventos_partido ON eventos(proveedor,id_proveedor);
    CREATE TABLE IF NOT EXISTS alineaciones(proveedor TEXT,id_proveedor TEXT,equipo_proveedor TEXT,
      formacion TEXT,titulares TEXT,suplentes TEXT,entrenador TEXT,PRIMARY KEY(proveedor,id_proveedor,equipo_proveedor));
    CREATE TABLE IF NOT EXISTS cuotas(proveedor TEXT,id_proveedor TEXT,casa TEXT,mercado TEXT,seleccion TEXT,
      cuota REAL,observado TEXT,PRIMARY KEY(proveedor,id_proveedor,casa,mercado,seleccion,observado));
    CREATE TABLE IF NOT EXISTS llamadas(proveedor TEXT,endpoint TEXT,parametros TEXT,fecha TEXT,estado_http INTEGER,unidades INTEGER);
    CREATE INDEX IF NOT EXISTS llamadas_fecha ON llamadas(fecha,proveedor);
    CREATE TABLE IF NOT EXISTS limites(proveedor TEXT PRIMARY KEY,hasta TEXT);
    CREATE TABLE IF NOT EXISTS rellenos(endpoint TEXT,parametros TEXT,terminado TEXT,
      PRIMARY KEY(endpoint,parametros));
    CREATE TABLE IF NOT EXISTS revision_resultados(partido TEXT,fecha TEXT,local_id INTEGER,visita_id INTEGER,
      motivo TEXT NOT NULL, comprobado TEXT NOT NULL, id_fd TEXT, gl INTEGER, gv INTEGER,
      PRIMARY KEY(partido,fecha,local_id,visita_id));
    """)
    columnas = {r["name"] for r in db.execute("PRAGMA table_info(partidos)")}
    for campo in ("local_logo", "visita_logo", "local_pais", "visita_pais"):
        if campo not in columnas:
            db.execute(f"ALTER TABLE partidos ADD COLUMN {campo} TEXT")

    if "minuto" not in columnas:
        db.execute("ALTER TABLE partidos ADD COLUMN minuto INTEGER")

    db.execute("PRAGMA user_version=2")


def actualizar_fila(db, tabla, valores):
    marcas = ",".join("?" for _ in valores)
    db.execute(f"INSERT OR REPLACE INTO {tabla} VALUES({marcas})", valores)


def instante(texto):
    return datetime.fromisoformat(texto.replace("Z", "+00:00")).astimezone(UTC)


def guardar_partidos(db, proveedor, filas, ligas, ahora):
    for f in filas:
        if proveedor == AF:
            liga, juego = f["league"], f["fixture"]
            local, visita = f["teams"]["home"], f["teams"]["away"]
            codigo = juego["status"]["short"]
            estado = ("finished" if codigo in ("FT","AET","PEN","AWD","WO") else
                      "in_progress" if codigo in ("1H","HT","2H","ET","BT","P","LIVE","INT") else
                      "scheduled" if codigo in ("NS","TBD") else "postponed" if codigo == "PST" else "cancelled")
            goles, ht = f["goals"], f["score"].get("halftime") or {}
            inicio, ident = juego["date"], juego["id"]
            temporada, ronda, estadio = liga["season"], liga.get("round"), (juego.get("venue") or {}).get("name")
        else:
            liga, local, visita = f["competition"], f["homeTeam"], f["awayTeam"]
            estado = {"FINISHED": "finished", "IN_PLAY": "in_progress", "PAUSED": "in_progress",
                      "SCHEDULED": "scheduled", "TIMED": "scheduled", "POSTPONED": "postponed"}.get(f["status"], "cancelled")
            goles, ht = f["score"]["fullTime"], f["score"].get("halfTime") or {}
            inicio, ident = f["utcDate"], f["id"]
            temporada, ronda, estadio = f["season"]["startDate"][:4], f.get("matchday"), f.get("venue")
        if str(liga["id"]) not in ligas or not local.get("id") or not visita.get("id"):
            continue
        inicio = instante(inicio)
        valores = (proveedor, ident, inicio.astimezone(LIMA).date().isoformat(),
            inicio.isoformat(), liga["id"], temporada, local["id"], visita["id"], local["name"], visita["name"],
            goles.get("home"), goles.get("away"), ht.get("home"), ht.get("away"), estado, ronda, estadio, ahora.isoformat(),
            local.get("logo") or local.get("crest"), visita.get("logo") or visita.get("crest"),
            local.get("country") or (local.get("area") or {}).get("name"),
            visita.get("country") or (visita.get("area") or {}).get("name"))
        previos = db.execute("""SELECT local_logo,visita_logo,local_pais,visita_pais FROM partidos
            WHERE proveedor=? AND id_proveedor=? AND local_proveedor=? AND visita_proveedor=?""",
            (proveedor, ident, local["id"], visita["id"])).fetchone()
        if previos:
            valores = (*valores[:-4], *(v or antiguo for v, antiguo in zip(valores[-4:], previos)))
        actualizar_fila(db, "partidos", (*valores, juego["status"].get("elapsed") if proveedor == AF else f.get("minute")))


def guardar_detalle(db, tipo, partido, filas, ahora):
    tabla = DETALLES[tipo]
    db.execute(f"DELETE FROM {tabla} WHERE proveedor=? AND id_proveedor=?", (AF, partido))
    for f in filas:
        equipo = f["team"]["id"]
        if tipo == "statistics":
            valores = {s["type"]: s["value"] for s in f["statistics"]}
            numeros = [float(str(valores[k]).rstrip("%")) if valores.get(k) is not None else None for k in CAMPOS]
            actualizar_fila(db, tabla, (AF, partido, equipo, *numeros, ahora.isoformat()))
        elif tipo == "events":
            actualizar_fila(db, tabla, (AF, partido, f["time"]["elapsed"], f["time"].get("extra"), equipo,
                f["type"], f.get("detail"), (f.get("player") or {}).get("name"), (f.get("assist") or {}).get("name")))
        else:
            def jugadores(campo):
                return json.dumps([p["player"] for p in f.get(campo) or []], ensure_ascii=False)
            actualizar_fila(db, tabla, (AF, partido, equipo, f.get("formation"), jugadores("startXI"),
                jugadores("substitutes"), (f.get("coach") or {}).get("name")))


def guardar_cuotas(db, p, filas, ahora):
    if p["estado"] != "scheduled" or ahora >= instante(p["kickoff_utc"]):
        return
    for f in filas:
        if str(f["fixture"]["id"]) != p["id_proveedor"]:
            continue
        for casa in f["bookmakers"]:
            for mercado in casa["bets"]:
                for v in mercado["values"]:
                    if v.get("odd") and float(v["odd"]) > 1:
                        actualizar_fila(db, "cuotas", (AF, p["id_proveedor"], casa["name"], mercado["name"],
                            v["value"], float(v["odd"]), ahora.isoformat()))


def ligas_agenda(filas):
    ligas = {AF: {}, FD: {}}
    for f in filas:
        c = f["competition"]
        c = json.loads(c) if isinstance(c, str) else c
        if c.get("provider") in ligas and c.get("provider_id"):
            ligas[c["provider"]][str(c["provider_id"])] = c["original_name"]
    return ligas


def ligas_catalogo():
    import catalogo
    if catalogo.RUTA.exists():
        with closing(catalogo.conectar()) as db:
            fila = db.execute("SELECT valor FROM meta WHERE clave='providerLeagues'").fetchone()
            if fila:
                return ligas_efectivas(json.loads(fila[0]))
    # Primera ejecución con un catálogo antiguo que aún no guarda los IDs de liga.
    for ruta in sorted(ROOT.parent.glob("sportsdata_db.*.dump"), reverse=True):
        return ligas_efectivas(ligas_agenda(Archivo(ruta).filas("operational_fixtures", columnas=["competition"])))
    from historico import HistoricoSQLite, firmado
    import os
    historico = Path(os.getenv("GOOL_HISTORICO", ARCHIVOS / "historico.sqlite"))
    if firmado(historico):
        return ligas_efectivas(ligas_agenda(HistoricoSQLite(historico).filas("operational_fixtures", columnas=["competition"])))
    from conexion import Postgres
    return ligas_efectivas(ligas_agenda(Postgres().filas("operational_fixtures", columnas=["competition"])))


def solicitar(proveedor, endpoint, parametros, clave):
    base, cabecera = (("https://v3.football.api-sports.io", "x-apisports-key") if proveedor == AF else
                      ("https://api.football-data.org", "X-Auth-Token"))
    req = Request(base + endpoint + "?" + urlencode(parametros), headers={cabecera: clave})
    try:
        with urlopen(req, timeout=25) as r:
            return r.status, dict(r.headers), json.load(r)
    except HTTPError as e:
        return e.code, dict(e.headers), {}
    except (URLError, OSError, ValueError):
        return 0, {}, {}


class Colector:
    def __init__(self, db, ajustes, presupuesto, simular=False, transporte=solicitar, reloj=lambda: datetime.now(UTC)):
        self.db, self.restantes, self.simular = db, presupuesto, simular
        self.claves = {AF: ajustes.get("API_FOOTBALL_API_KEY"), FD: ajustes.get("FOOTBALL_DATA_API_TOKEN")}
        # El .env del otro proyecto declara 70.000, pero la cuenta real informa 100 al día por cabecera:
        # se usa el menor entre el tope configurado, GOOL_AF_TOPE_DIARIO (por defecto 100) y lo que diga la API.
        self.topes = {AF: min(100, int(ajustes.get("API_FOOTBALL_DAILY_BUDGET", 100)),
                              int(ajustes.get("GOOL_AF_TOPE_DIARIO", 100))), FD: 24}
        self.cuotas = int(ajustes.get("ODDS_DAILY_BUDGET", 12))
        self.transporte, self.reloj = transporte, reloj
        self.fallos = 0
        self.no_disponibles = set()
        self.cuotas_ejecucion = 0

    def reservar(self, proveedor, endpoint, parametros):
        """Devuelve el registro reservado o la espera necesaria, sin dormir con un bloqueo."""
        db = self.db
        with db:
            db.execute("BEGIN IMMEDIATE")
            ahora = self.reloj()
            inicio = ahora.astimezone(LIMA).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)
            if proveedor == AF:
                inicio = ahora.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
            usadas, odds = db.execute("""SELECT count(*),count(CASE WHEN endpoint='/odds' THEN 1 END)
                FROM llamadas WHERE proveedor=? AND fecha>=?""", (proveedor, inicio.isoformat())).fetchone()
            if usadas >= self.topes[proveedor] or (endpoint == "/odds" and odds >= self.cuotas):
                return None, ahora, 0
            if db.execute("SELECT 1 FROM limites WHERE proveedor=? AND hasta>?", (proveedor, ahora.isoformat())).fetchone():
                return None, ahora, 0
            if endpoint == "/odds" and db.execute("""SELECT 1 FROM llamadas WHERE proveedor=? AND endpoint=?
                    AND parametros=? AND fecha>?""", (proveedor,endpoint,parametros,(ahora-timedelta(hours=6)).isoformat())).fetchone():
                return None, ahora, 0
            if not self.simular and self.transporte is solicitar:
                # API-Football gratuito: 10 por minuto. football-data.org gratuito: 10 por minuto.
                ultima = db.execute("SELECT max(fecha) FROM llamadas WHERE proveedor=?", (proveedor,)).fetchone()[0]
                if ultima:
                    espera = 6.5 - (ahora-instante(ultima)).total_seconds()
                    if espera > 0:
                        return None, ahora, espera
            registro = db.execute("INSERT INTO llamadas VALUES(?,?,?,?,0,1)",
                (proveedor,endpoint,parametros,ahora.isoformat())).lastrowid
            return registro, ahora, 0

    def pedir(self, proveedor, endpoint, **params):
        if proveedor in self.no_disponibles or self.restantes <= 0 or not (self.claves[proveedor] or self.simular):
            return []
        db = self.db
        limite = time.monotonic() + 25
        while True:
            registro, ahora, espera = self.reservar(proveedor, endpoint, urlencode(params))
            if registro is not None:
                break
            if not espera or time.monotonic() + espera > limite:
                return []
            time.sleep(espera)
        self.restantes -= 1
        if self.simular:
            print(proveedor, endpoint, parametros)
            return []
        estado, cabeceras, cuerpo = self.transporte(proveedor, endpoint, params, self.claves[proveedor])
        cabeceras = {k.lower(): v for k,v in cabeceras.items()}
        errores = cuerpo.get("errors")
        with db:
            db.execute("UPDATE llamadas SET estado_http=? WHERE rowid=?", (estado,registro))
            hasta = None
            restante = cabeceras.get("x-ratelimit-requests-remaining")
            if restante is not None and restante.isdigit() and int(restante) <= 5:
                # Se guarda una reserva de 5 llamadas; el cupo diario de API-Football se renueva a las 00:00 UTC.
                hasta = ahora.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
            elif estado == 429 or (errores and not (isinstance(errores, dict) and "plan" in errores)) or cabeceras.get("x-ratelimit-remaining") == "0" or cabeceras.get("x-requests-available-minute") == "0":
                espera = cabeceras.get("retry-after") or cabeceras.get("x-requestcounter-reset") or "60"
                from email.utils import parsedate_to_datetime
                try:
                    hasta = self.reloj() + timedelta(seconds=max(1, int(espera)))
                except (ValueError, OverflowError):
                    try:
                        hasta = parsedate_to_datetime(espera).astimezone(UTC)
                    except (TypeError, ValueError, OverflowError):
                        hasta = self.reloj() + timedelta(seconds=60)
            if hasta:
                print(f"Pausa de {proveedor} hasta {hasta:%H:%M} UTC (HTTP {estado})", flush=True)
                actualizar_fila(db, "limites", (proveedor,hasta.isoformat()))
        if estado != 200 or (errores and errores != [] and errores != {}):
            self.fallos += 1
            if estado in (0, 401) or estado >= 500:
                self.no_disponibles.add(proveedor)
            print(f"{proveedor} {endpoint}: HTTP {estado}" if estado else
                  f"{proveedor} {endpoint}: sin conexión o tiempo de espera agotado", flush=True)
            return []
        return cuerpo.get("response" if proveedor == AF else "matches", [])

    def actualizar(self, ligas):
        hoy = self.reloj().astimezone(LIMA).date()
        def fecha(delta):
            return (hoy + timedelta(days=delta)).isoformat()
        def agenda(delta):
            if delta >= 2:
                hace = (self.reloj() - timedelta(hours=12)).isoformat()
                if self.db.execute("""SELECT 1 FROM llamadas WHERE proveedor=? AND endpoint='/fixtures'
                        AND parametros LIKE ? AND estado_http=200 AND fecha>?""",
                        (AF, f"date={fecha(delta)}%", hace)).fetchone():
                    return
            filas = self.pedir(AF, "/fixtures", date=fecha(delta), timezone="America/Lima")
            with self.db:
                guardar_partidos(self.db, AF, filas, ligas[AF], self.reloj())
        for delta in (-1, 0, 1):
            agenda(delta)
        filas = self.pedir(FD, "/v4/matches", dateFrom=fecha(-3), dateTo=fecha(7))
        with self.db:
            guardar_partidos(self.db, FD, filas, ligas[FD], self.reloj())
        faltan = self.db.execute("""SELECT id_proveedor,liga_proveedor FROM partidos p WHERE proveedor=? AND fecha BETWEEN ? AND ?
            AND estado='finished' AND NOT EXISTS(SELECT 1 FROM estadisticas e WHERE e.proveedor=p.proveedor
            AND e.id_proveedor=p.id_proveedor) ORDER BY fecha DESC, id_proveedor""", (AF, fecha(-1), fecha(1)))
        # El plan gratuito no admite ids=a-b-c: una llamada por partido, que trae estadísticas, eventos y alineaciones.
        for ident, _ in sorted(faltan, key=lambda r: POR_AF[r[1]].prioridad if r[1] in POR_AF else 3):
            if self.restantes <= 0:
                break
            filas = self.pedir(AF, "/fixtures", id=ident, timezone="America/Lima")
            with self.db:
                guardar_partidos(self.db, AF, filas, ligas[AF], self.reloj())
                for f in filas:
                    ident = str(f["fixture"]["id"])
                    for tipo, campo in (("statistics", "statistics"), ("events", "events"), ("lineups", "lineups")):
                        if f.get(campo):
                            guardar_detalle(self.db, tipo, ident, f[campo], self.reloj())
                    if not f.get("statistics"):
                        # Sin estadísticas publicadas: fila vacía para no volver a pedirlo en cada ejecución.
                        actualizar_fila(self.db, "estadisticas", (AF, ident, "", *([None] * len(CAMPOS)),
                                                                   self.reloj().isoformat()))
        # El plan gratuito de API-Football no da fechas fuera de ayer-mañana: la agenda lejana sale de football-data.org.
        for p in self.db.execute("SELECT * FROM partidos WHERE proveedor=? AND estado='scheduled' AND kickoff_utc>? AND fecha<=? ORDER BY kickoff_utc",
                                 (AF,self.reloj().isoformat(),fecha(7))):
            if self.restantes <= 0 or self.cuotas_ejecucion >= 3:
                break
            self.cuotas_ejecucion += 1
            filas = self.pedir(AF, "/odds", fixture=p["id_proveedor"])
            with self.db:
                guardar_cuotas(self.db,p,filas,self.reloj())


def plan_relleno(desde, hasta):
    while desde <= hasta:
        fin = min(desde + timedelta(days=9), hasta)
        for c in sorted(COMPETICIONES, key=lambda c: c.prioridad):
            if c.fd:
                yield f"/v4/competitions/{c.fd}/matches", {"dateFrom": desde.isoformat(), "dateTo": fin.isoformat()}
        desde = fin + timedelta(days=1)


def rellenar(colector, desde, hasta):
    # El límite de este recorrido lo fija --presupuesto. pedir mantiene la cadencia común de FD.
    colector.topes[FD] = float("inf")
    for endpoint, params in plan_relleno(desde, hasta):
        if colector.restantes <= 0:
            break
        if colector.db.execute("""SELECT 1 FROM rellenos WHERE endpoint=? AND parametros=?
                AND terminado>=?""", (endpoint, urlencode(params),
                (date.fromisoformat(params["dateTo"]) + timedelta(days=2)).isoformat())).fetchone():
            continue
        if colector.simular:
            print(FD, endpoint, urlencode(params))
            colector.restantes -= 1
            continue
        if not colector.claves[FD]:
            raise SystemExit("Falta la credencial de football-data.org.")
        limite = colector.db.execute("SELECT hasta FROM limites WHERE proveedor=?", (FD,)).fetchone()
        if limite:
            espera = (instante(limite[0]) - colector.reloj()).total_seconds()
            if espera > 65:
                raise SystemExit(f"football-data.org en pausa hasta {limite[0]}. Repite el comando después.")
            if espera > 0:
                time.sleep(espera)
        previas = colector.restantes
        filas = colector.pedir(FD, endpoint, **params)
        if colector.fallos or previas == colector.restantes:
            raise SystemExit(f"Relleno interrumpido en {endpoint} {urlencode(params)}. Repite el comando para continuar.")
        with colector.db:
            guardar_partidos(colector.db, FD, filas, POR_FD, colector.reloj())
            actualizar_fila(colector.db, "rellenos", (endpoint, urlencode(params), colector.reloj().isoformat()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("accion", choices=["actualizar","estado","rellenar"])
    parser.add_argument("--desde", type=date.fromisoformat)
    parser.add_argument("--hasta", type=date.fromisoformat)
    parser.add_argument("--presupuesto", type=int)
    parser.add_argument("--simular", action="store_true")
    parser.add_argument("--base", type=Path, default=RUTA)
    args = parser.parse_args()
    if args.accion == "rellenar" and args.simular:
        args.hasta = args.hasta or datetime.now(LIMA).date()
        args.desde = args.desde or args.hasta - timedelta(days=29)
        for c in COMPETICIONES:
            if not c.fd:
                print(f"{c.nombre}: sin cobertura football-data.org para {args.desde} a {args.hasta}")
    if args.accion == "rellenar" and (not args.desde or not args.hasta or args.desde > args.hasta):
        parser.error("rellenar requiere --desde y --hasta en orden cronológico")
    efimera = args.simular or args.accion == "estado"
    with closing(sqlite3.connect(":memory:" if efimera else args.base)) as db:
        if efimera and args.base.exists():
            with closing(sqlite3.connect(args.base.resolve().as_uri()+"?mode=ro", uri=True)) as origen:
                origen.backup(db)
        preparar(db)
        if args.accion == "estado":
            inicio = datetime.now(LIMA).replace(hour=0,minute=0,second=0,microsecond=0).astimezone(UTC)
            for prov in (AF,FD):
                print(prov, "llamadas hoy:", db.execute("SELECT count(*) FROM llamadas WHERE proveedor=? AND fecha>=?",(prov,inicio.isoformat())).fetchone()[0])
            print("Partidos sin resultado:",db.execute("SELECT count(*) FROM partidos WHERE goles_local IS NULL OR goles_visita IS NULL").fetchone()[0])
            print("Terminados sin estadísticas:",db.execute("""SELECT count(*) FROM partidos p WHERE estado='finished'
                AND NOT EXISTS(SELECT 1 FROM estadisticas e WHERE (p.proveedor,p.id_proveedor)=(e.proveedor,e.id_proveedor))""").fetchone()[0])
            print("Última actualización:",db.execute("SELECT max(actualizado) FROM partidos").fetchone()[0] or "sin datos")
        else:
            presupuesto = args.presupuesto if args.presupuesto is not None else (float("inf") if args.simular else 30 if args.accion == "rellenar" else 80)
            colector = Colector(db, {} if args.simular else entorno(), presupuesto, args.simular)
            if args.accion == "rellenar":
                rellenar(colector, args.desde, args.hasta)
            else:
                colector.actualizar(ligas_catalogo())
            return int(bool(colector.fallos))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
