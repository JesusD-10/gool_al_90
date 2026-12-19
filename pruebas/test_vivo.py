"""Pruebas sin red del recolector en vivo, su paso al histórico y la selección de noticias."""
import sqlite3
import unittest
from collections import defaultdict
from datetime import datetime, timezone

import catalogo
import generar
import vivo

AHORA = datetime(2026, 12, 10, 15, 0, tzinfo=timezone.utc)


def fixture(ident, estado="FT", fecha="2026-12-09T20:00:00+00:00", goles=(2, 1), liga=140, detalles=False):
    f = {"fixture": {"id": ident, "date": fecha, "status": {"short": estado}, "venue": {"name": "Estadio"}},
         "league": {"id": liga, "season": 2026, "round": "Jornada 15"},
         "teams": {"home": {"id": 1, "name": "Local FC"}, "away": {"id": 2, "name": "Visita CF"}},
         "goals": {"home": goles[0], "away": goles[1]}, "score": {"halftime": {"home": 1, "away": 0}}}
    if detalles:
        f["statistics"] = [{"team": {"id": t}, "statistics": [
            {"type": "Ball Possession", "value": p}, {"type": "Total Shots", "value": 12},
            {"type": "Corner Kicks", "value": 5}, {"type": "expected_goals", "value": "1.25"},
            {"type": "Yellow Cards", "value": None}]} for t, p in ((1, "55%"), (2, "45%"))]
        f["events"] = [{"time": {"elapsed": 23, "extra": None}, "team": {"id": 1}, "type": "Goal",
                        "detail": "Normal Goal", "player": {"name": "Delantero"}, "assist": {"name": "Volante"}}]
        f["lineups"] = [{"team": {"id": t}, "formation": "4-3-3", "coach": {"name": "DT"},
                         "startXI": [{"player": {"name": "Arquero", "number": 1, "pos": "G"}}],
                         "substitutes": []} for t in (1, 2)]
    return f


class Transporte:
    def __init__(self):
        self.llamadas = []

    def __call__(self, proveedor, endpoint, parametros, clave):
        self.llamadas.append((proveedor, endpoint, dict(parametros)))
        if proveedor == vivo.FD:
            return 200, {}, {"matches": []}
        if endpoint == "/fixtures" and "id" in parametros:
            return 200, {"x-ratelimit-requests-remaining": "80"}, {"errors": [], "response": [
                fixture(int(parametros["id"]), detalles=True)]}
        if endpoint == "/fixtures":
            return 200, {}, {"errors": [], "response": [fixture(10), fixture(11, "NS", "2026-12-11T20:00:00+00:00", (None, None))]}
        return 200, {}, {"errors": [], "response": []}


def base():
    db = sqlite3.connect(":memory:")
    vivo.preparar(db)
    return db


class Recolector(unittest.TestCase):
    def test_espera_sin_bloquear_escrituras_ni_consumir_cupo(self):
        db = base()
        c = vivo.Colector(db, {"API_FOOTBALL_API_KEY":"x"}, 10, reloj=lambda:AHORA)
        registro, _, demora = c.reservar(vivo.AF, "/fixtures", "")
        self.assertIsNotNone(registro)
        self.assertEqual(demora, 0)
        registro, _, demora = c.reservar(vivo.AF, "/fixtures", "")
        self.assertIsNone(registro)
        self.assertAlmostEqual(demora, 6.5)
        self.assertFalse(db.in_transaction)
        self.assertEqual(db.execute("SELECT count(*) FROM llamadas").fetchone()[0],1)
        db.close()

    def test_fallo_de_red_y_pausa_http_invalida(self):
        db = base()
        def fallo(proveedor, endpoint, params, clave):
            return (0, {}, {}) if proveedor == vivo.AF else (429, {"Retry-After":"desconocido"}, {})
        c = vivo.Colector(db, {"API_FOOTBALL_API_KEY":"x","FOOTBALL_DATA_API_TOKEN":"x"}, 8,
                          transporte=fallo,reloj=lambda:AHORA)
        for proveedor in (vivo.AF,vivo.AF,vivo.FD,vivo.FD):
            self.assertEqual(c.pedir(proveedor,"/fixtures"),[])
        self.assertEqual(c.fallos,2)
        self.assertEqual(c.restantes,6)
        self.assertEqual(db.execute("SELECT count(*) FROM limites").fetchone()[0],1)
        db.close()

    def test_insercion_idempotente(self):
        db = base()
        for _ in range(2):
            vivo.guardar_partidos(db, vivo.AF, [fixture(10)], {"140"}, AHORA)
        self.assertEqual(db.execute("SELECT count(*) FROM partidos").fetchone()[0], 1)
        fila = db.execute("SELECT estado, goles_local, fecha FROM partidos").fetchone()
        self.assertEqual(tuple(fila), ("finished", 2, "2026-12-09"))
        vivo.guardar_partidos(db, vivo.AF, [fixture(12, liga=999)], {"140"}, AHORA)
        self.assertEqual(db.execute("SELECT count(*) FROM partidos").fetchone()[0], 1, "liga ajena al catálogo")

    def test_conversion_de_detalles(self):
        db = base()
        f = fixture(10, detalles=True)
        for tipo in ("statistics", "events", "lineups"):
            vivo.guardar_detalle(db, tipo, "10", f[tipo], AHORA)
        e = db.execute("SELECT posesion, remates, corners, xg, amarillas FROM estadisticas WHERE equipo_proveedor='1'").fetchone()
        self.assertEqual(tuple(e), (55.0, 12, 5, 1.25, None))
        self.assertEqual(tuple(db.execute("SELECT jugador, asistencia FROM eventos").fetchone()), ("Delantero", "Volante"))
        self.assertEqual(db.execute("SELECT count(*) FROM alineaciones").fetchone()[0], 2)

    def test_presupuesto_y_prioridad(self):
        db, red = base(), Transporte()
        ajustes = {"API_FOOTBALL_API_KEY": "x", "FOOTBALL_DATA_API_TOKEN": "y"}
        colector = vivo.Colector(db, ajustes, 6, transporte=red, reloj=lambda: AHORA)
        colector.actualizar({vivo.AF: {"140": "Liga"}, vivo.FD: {}})
        self.assertEqual(len(red.llamadas), 6)
        # Agenda reciente, respaldo de football-data y luego el detalle del partido terminado, antes que las cuotas.
        self.assertEqual([e for _, e, _ in red.llamadas][:4], ["/fixtures"] * 3 + ["/v4/matches"])
        self.assertEqual(red.llamadas[4][2].get("id"), "10")
        self.assertEqual(db.execute("SELECT count(DISTINCT id_proveedor) FROM estadisticas").fetchone()[0], 1)
        # Una segunda ejecución no vuelve a pedir el detalle ya guardado.
        red.llamadas.clear()
        vivo.Colector(db, ajustes, 10, transporte=red, reloj=lambda: AHORA).actualizar({vivo.AF: {"140": "Liga"}, vivo.FD: {}})
        self.assertFalse([p for _, e, p in red.llamadas if e == "/fixtures" and "id" in p])

    def test_tope_diario(self):
        db, red = base(), Transporte()
        ajustes = {"API_FOOTBALL_API_KEY": "x", "GOOL_AF_TOPE_DIARIO": "2"}
        vivo.Colector(db, ajustes, 50, transporte=red, reloj=lambda: AHORA).actualizar({vivo.AF: {"140": "L"}, vivo.FD: {}})
        self.assertEqual(sum(p == vivo.AF for p, _, _ in red.llamadas), 2)


class Historico(unittest.TestCase):
    def datos(self):
        previo = {"id": 1, "temporada": None, "comp": None, "local": 1, "visita": 2, "fecha": "2026-12-01",
                  "kickoff": None, "terminado": True, "gl": 1, "gv": 1, "htl": None, "htv": None, "ronda": None,
                  "grupo": None, "estadio": None, "neutral": False}
        d = {"partidos": [previo], "por_id": {1: previo}, "temporadas": {}, "stats": {},
             "vivo_equipos": {"af-10": ("100", "200")},
             "vivo_stats": {"af-10": {"100": {k: 3 for k in generar.CAMPOS_VIVO.values()},
                                      "200": {k: 1 for k in generar.CAMPOS_VIVO.values()}}}}
        e = {"id": "af-10", "estado": "finished", "gl": 3, "gv": 0, "htl": 1, "htv": 0, "local": 1, "visita": 2,
             "hist": None, "temporada": None, "fecha": "2026-12-09", "kickoff": None, "ronda": None}
        return d, e

    def test_resultado_entra_con_su_fecha_y_sin_fuga(self):
        d, e = self.datos()
        generar.vivo_al_historico(d, [e])
        nuevo = d["por_id"][e["hist"]]
        self.assertEqual((nuevo["fecha"], nuevo["gl"], nuevo["gv"]), ("2026-12-09", 3, 0))
        self.assertEqual(d["stats"][(nuevo["id"], 1)]["shots"], 3)
        # El Elo de un partido del mismo día o anterior no cambia; el de uno posterior sí.
        motor = generar.Motor()
        for m in d["partidos"]:
            if m["fecha"] < "2026-12-09":
                motor.actualizar(m, d["stats"])
        antes = motor.caracteristicas(1, 2, None, "2026-12-09")["elo_h"]
        motor.actualizar(nuevo, d["stats"])
        despues = motor.caracteristicas(1, 2, None, "2026-12-12")["elo_h"]
        self.assertGreater(despues, antes)


class Noticias(unittest.TestCase):
    def nota(self, horas, tipo="otra", lado="home"):
        return {"team": lado, "hoursBefore": horas, "type": tipo, "title": f"{horas} {tipo}"}

    def test_orden_por_cercania_y_tipo(self):
        lista = [self.nota(40), self.nota(2, "fichaje"), self.nota(3, "lesión"), self.nota(70), self.nota(100)]
        elegidas = catalogo.seleccionar_noticias(lista)
        self.assertEqual([n["hoursBefore"] for n in elegidas], [3, 2, 40, 70])

    def test_amplia_a_siete_dias_si_hay_pocas(self):
        elegidas = catalogo.seleccionar_noticias([self.nota(10), self.nota(100), self.nota(200)])
        self.assertEqual([n["hoursBefore"] for n in elegidas], [10, 100])

    def test_maximo_seis_y_nada_posterior(self):
        lista = [self.nota(h) for h in range(1, 10)] + [self.nota(-1)]
        elegidas = catalogo.seleccionar_noticias(lista)
        self.assertEqual(len(elegidas), 6)
        self.assertTrue(all(n["hoursBefore"] >= 0 for n in elegidas))


if __name__ == "__main__":
    unittest.main()
