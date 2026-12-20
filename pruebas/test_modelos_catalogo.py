"""Pruebas temporales y de integridad sobre el catálogo generado para la web."""
import json
import math
import unittest
from contextlib import closing
from datetime import date

import numpy as np

import catalogo
import generar
import modelos
from conexion import HistoricoComplementado


class Fuentes(unittest.TestCase):
    def test_recupera_solo_finales_inequivocos_con_ambos_clubes_y_edicion(self):
        partido = dict(id="701", season_id="54", match_date="2026-11-21", date_precision="day",
                       home_team_id="11", away_team_id="12", status="finished", home_score_ft="0",
                       away_score_ft="2", home_score_ht="0", away_score_ht="0")
        tablas = {
            "countries": [dict(id="9", name="Italia")], "competitions": [dict(id="2", slug="ita-1")],
            "seasons": [dict(id="54", competition_id="2", label="2026/27")],
            "teams": [dict(id="11", name="Bologna", country_id="9"), dict(id="12", name="Udinese", country_id="9")],
            "team_aliases": [dict(team_id="11", alias="ITA:Bologna FC")],
            "matches": [partido],
        }
        class ArchivoPrueba:
            def filas(self, tabla, esquema, columnas):
                return tablas[tabla]

        d = dict(temporadas={10: dict(comp=3, etiqueta="2026/27")}, comps={3: dict(slug="ita-1")},
                 equipos={91: dict(names=["Bologna FC"], pais="Italia"), 92: dict(names=["Udinese"], pais="Italia")})
        pendiente = dict(id="af-1", local=91, visita=92, estado="pending", temporada=10, fecha="2026-11-22")
        def recuperar(**cambios):
            agenda = [{**pendiente, **cambios}]
            return generar.recuperar_finales(ArchivoPrueba(), d, agenda, date(2026, 12, 11))

        res, = recuperar()
        self.assertEqual((res[0]["gl"], res[0]["gv"]), (0, 2))
        self.assertFalse(recuperar(local=92, visita=91))
        self.assertFalse(recuperar(estado="postponed"))
        self.assertFalse(recuperar(estado="finished",gl=1,gv=0))
        self.assertTrue(recuperar(estado="finished",gl=None,gv=None))
        self.assertFalse(recuperar(fecha="2026-11-25"))
        tablas["matches"].append({**partido, "id": "702"})
        self.assertFalse(recuperar())

    def test_agenda_actual_tiene_preferencia_sobre_el_respaldo(self):
        class Fuente:
            def __init__(self, filas):
                self.registros = filas

            def filas(self, *args):
                return iter(self.registros)

        principal = Fuente([{"match_id": "a", "estado": "finished"}])
        archivo = Fuente([{"match_id": "a", "estado": "scheduled"}, {"match_id": "b"}])
        fuente = HistoricoComplementado(principal, archivo)
        self.assertEqual(list(fuente.filas("operational_fixtures")), [*principal.registros, {"match_id": "b"}])
        self.assertEqual(list(fuente.filas("teams", "football_history")), principal.registros)

    def test_validacion_no_modifica_la_escala_de_entrenamiento(self):
        x = np.array([[0.], [1.], [2.], [999.]])
        red = modelos.RedNeuronal(epocas=1).fit(x, np.array([0, 1, 2, 0]), validacion=.25)
        np.testing.assert_allclose(red.esc.transform(np.array([[1.]])), [[0.]])


@unittest.skipUnless(catalogo.RUTA.is_file(), "Se necesita un catálogo generado")
class CatalogoReal(unittest.TestCase):
    def test_integridad_y_separacion_temporal(self):
        with closing(catalogo.conectar()) as conn:
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            meta = json.loads(conn.execute("SELECT valor FROM meta WHERE clave='models'").fetchone()[0])
            inicio, fin = map(date.fromisoformat, meta["evaluationPeriod"])
            self.assertLessEqual(inicio, fin)
            self.assertLess(fin, date.fromisoformat(meta["cutoff"]))
            self.assertEqual(meta["catalog"]["matches"], conn.execute("SELECT count(*) FROM partidos").fetchone()[0])
            self.assertGreater(meta["evaluation"]["neural"]["n"], 0)
            for medida in meta["evaluation"].values():
                self.assertTrue(math.isfinite(medida["logLoss"]))
                self.assertTrue(0 <= medida["accuracy"] <= 1)

    def test_fichas_con_muestras_previas_y_probabilidades_validas(self):
        with closing(catalogo.conectar()) as conn:
            for ident, dia, datos in conn.execute("SELECT id,fecha,detalle FROM partidos"):
                ficha = json.loads(datos)
                analisis = ficha["analysis"]
                corte = analisis["dataUntil"] if analisis else dia
                for rows in (*ficha["form"].values(), ficha["h2h"]["matches"]):
                    self.assertTrue(all(r["date"] < corte for r in rows), ident)
                for serie in (ficha.get("eloHistory") or {}).values():
                    self.assertTrue(all(p["date"] < corte for p in serie), ident)
                if ficha["standings"]:
                    tabla = ficha["standings"]
                    self.assertLessEqual(tabla["date"], corte, ident)
                    self.assertIsNotNone(conn.execute(
                        "SELECT 1 FROM clasificacion WHERE temporada_id=? AND fecha=?",
                        (tabla["seasonId"], tabla["date"])).fetchone(), ident)
                if analisis:
                    self.assertLessEqual(corte, dia, ident)
                    for probs in [analisis["final"], *(m["probs"] for m in analisis["models"])]:
                        self.assertEqual(set(probs), {"home", "draw", "away"}, ident)
                        self.assertTrue(all(math.isfinite(p) and 0 <= p <= 1 for p in probs.values()), ident)
                        self.assertAlmostEqual(sum(probs.values()), 1, places=3, msg=ident)
                    self.assertAlmostEqual(sum(analisis["goals"]["btts"].values()), 1, msg=ident)
                    mercados = [analisis["goals"]["overUnder"], *(m["lines"] for m in analisis["stats"].values())]
                    for lineas in mercados:
                        for linea in lineas:
                            self.assertAlmostEqual(linea["over"] + linea["under"], 1, msg=ident)
