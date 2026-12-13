"""Pruebas locales de identidad, incorporación y orden de gasto."""
import sqlite3
import tempfile
import unittest
from collections import defaultdict
from contextlib import closing, redirect_stdout
from datetime import date
from io import StringIO
from pathlib import Path

import competiciones as c
import generar
import vivo
from pruebas.test_vivo import AHORA, Transporte, base, fixture


class Competiciones(unittest.TestCase):
    def test_union_conserva_competiciones_fuera_de_la_lista(self):
        union = c.ligas_efectivas({vivo.AF: {"99999": "Liga del proyecto"}})
        self.assertEqual(union[vivo.AF]["99999"], "Liga del proyecto")
        self.assertEqual(union[vivo.AF]["848"], "UEFA Conference League")
        self.assertEqual(len(c.POR_AF), len(c.COMPETICIONES))

    def test_copa_nueva_homonimo_y_muestra_previa(self):
        with tempfile.TemporaryDirectory() as temp:
            ruta = Path(temp) / "vivo.sqlite"
            with closing(sqlite3.connect(ruta)) as db, db:
                vivo.preparar(db)
                partido = fixture(1001, liga=848)
                partido["teams"]["home"].update(name="Central", country="Peru", logo="/central.png")
                partido["teams"]["away"].update(name="Equipo visitante nuevo")
                vivo.guardar_partidos(db, vivo.AF, [partido], c.POR_AF, AHORA)
            d = dict(agenda=[], equipos={100: dict(nombre="Central", pais="España")},
                     alias=defaultdict(set, {"central": {100}}), logos={}, slug_fuente={},
                     mapeo={}, mapeo_comp={}, comps={}, temporadas={}, partidos=[], por_id={},
                     pred_operativa=[], cuotas=[], cuotas_extra=[], stats={})
            self.assertEqual(generar.cargar_vivo(d, ruta), 1)
        agenda = generar.resolver_agenda(d, AHORA.date())
        self.assertEqual(len(agenda), 1)
        juego = agenda[0]
        equipo = juego["local"]
        self.assertNotEqual(equipo, 100)
        self.assertEqual(d["logos"][equipo], "/central.png")
        self.assertEqual(d["equipos"][equipo]["pais"], "Peru")
        liga = d["temporadas"][juego["temporada"]]["comp"]
        self.assertEqual(liga, 900848)
        motor = generar.Motor()
        def muestra():
            return motor.caracteristicas(equipo, juego["visita"], liga, juego["fecha"])
        juego["feat"] = muestra()
        self.assertEqual(juego["feat"]["n_h"], 0)
        self.assertFalse(generar.tiene_muestra(juego, d["equipos"]))
        generar.vivo_al_historico(d, agenda)
        self.assertEqual(d["por_id"][juego["hist"]]["comp"], liga)
        motor.actualizar(d["por_id"][juego["hist"]], {})
        posterior = motor.caracteristicas(equipo, juego["visita"], liga, "2026-12-11")
        self.assertEqual(posterior["n_h"], 1)
        ctx = generar.Contexto(d)
        self.assertFalse(ctx.tabla(juego["temporada"], juego["fecha"]))
        self.assertEqual(ctx.tabla(juego["temporada"], "2026-12-11")[0]["teamId"], equipo)

    def test_reutiliza_competicion_y_temporada_del_proveedor(self):
        d = dict(mapeo_comp={(3, "2001"): 22}, slug_fuente={"football-data-org": 3},
                 comps={22: dict(nombre="Liga de Campeones", tipo="cup", pais=None)},
                 temporadas={17: dict(comp=22, etiqueta="2026/2027")})
        self.assertEqual(generar.temporada_vivo(d, c.POR_AF["2"], "2026"), 17)
        self.assertEqual(set(d["comps"]), {22})

    def test_prioridad_con_una_sola_llamada_de_detalle(self):
        with closing(base()) as db:
            vivo.guardar_partidos(db, vivo.AF, [fixture(8, liga=79), fixture(99, liga=848)], c.POR_AF, AHORA)
            db.commit()
            peticiones = []
            def transporte(proveedor, endpoint, parametros, clave):
                peticiones.append(parametros)
                return 200, {}, {"matches": [], "response": []}
            colector = vivo.Colector(db, {"API_FOOTBALL_API_KEY": "prueba", "FOOTBALL_DATA_API_TOKEN": "prueba"},
                                     5, transporte=transporte, reloj=lambda: AHORA)
            colector.actualizar(c.ligas_efectivas({}))
            self.assertEqual([p["id"] for p in peticiones if "id" in p], ["99"])

    def test_relleno_simulado_es_inclusivo_y_respeta_presupuesto(self):
        inicio, fin = date(2026, 10, 1), date(2026, 10, 21)
        plan = list(vivo.plan_relleno(inicio, fin))
        periodos = {(p["dateFrom"], p["dateTo"]) for _, p in plan}
        self.assertEqual(periodos, {("2026-10-01","2026-10-10"), ("2026-10-11","2026-10-20"),
                                    ("2026-10-21","2026-10-21")})
        self.assertEqual(len(plan), len(c.POR_FD) * 3)
        with closing(base()) as db, redirect_stdout(StringIO()) as salida:
            red = Transporte()
            vivo.rellenar(vivo.Colector(db, {}, 2, simular=True, transporte=red), inicio, fin)
            self.assertEqual(len(salida.getvalue().splitlines()), 2)
            self.assertEqual(red.llamadas, [])
            self.assertEqual(db.execute("SELECT count(*) FROM llamadas").fetchone()[0], 0)

    def test_relleno_reanudado_guarda_partidos_y_avanza(self):
        inicio = date(2026, 10, 1)
        urls = []
        def transporte(proveedor, endpoint, params, clave):
            liga = endpoint.split("/")[-2]
            urls.append(endpoint)
            partido = dict(id=liga, utcDate="2026-10-01T20:00:00Z", status="FINISHED",
                           competition={"id": liga}, season={"startDate": "2026-08-01"},
                           homeTeam={"id": 1, "name": "Local", "crest": "/l.png"},
                           awayTeam={"id": 2, "name": "Visita"},
                           score={"fullTime": {"home": 1, "away": 0}})
            return 200, {}, {"matches": [partido]}
        with closing(base()) as db:
            for _ in range(2):
                colector = vivo.Colector(db, {"FOOTBALL_DATA_API_TOKEN": "prueba"}, 1,
                                         transporte=transporte, reloj=lambda: AHORA)
                vivo.rellenar(colector, inicio, inicio)
            self.assertEqual(len(set(urls)), 2)
            self.assertEqual(db.execute("SELECT count(*) FROM partidos WHERE local_logo='/l.png'").fetchone()[0], 2)
