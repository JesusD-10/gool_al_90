import sqlite3
import unittest
from datetime import datetime, timezone

from generar import congelar, corte_mensual, resultado_publicado


class Publicacion(unittest.TestCase):
    def test_corte(self):
        self.assertEqual(corte_mensual("2026-10-31", "2026-12-13"), "2026-10-01")
        self.assertEqual(corte_mensual("2027-01-05", "2026-12-13"), "2026-12-01")

    def test_inmutable_y_elegible(self):
        db = sqlite3.connect(":memory:")
        db.execute("create table pronosticos(partido primary key, publicado, version, datos)")
        e = dict(id="a", estado="scheduled", kickoff="2026-12-13T12:00:00+00:00", version="v1")
        antes = datetime(2026,12,13,11,tzinfo=timezone.utc)
        primero = congelar(db, e, {"final": 0.6}, antes)
        self.assertEqual(primero, congelar(db, dict(e, id="b", alias=["a"]), {"final": 0.8}, antes))
        self.assertTrue(resultado_publicado(primero, e["kickoff"]))
        self.assertFalse(resultado_publicado(dict(publishedAt=e["kickoff"]), e["kickoff"]))
        tarde = congelar(db, dict(e,id="c"), {"final": 0.7}, datetime.fromisoformat(e["kickoff"]))
        self.assertFalse(resultado_publicado(tarde, e["kickoff"]))
        db.close()

    def test_fusion_conserva_la_publicacion_del_id_principal(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("create table pronosticos(partido primary key, publicado, version, datos)")
        e = dict(id="externo", estado="scheduled", kickoff="2026-12-14T18:00:00+00:00", version="v1")
        congelar(db, e, {"final": .45}, datetime(2026,12,13,10,tzinfo=timezone.utc))
        principal = dict(e, id="principal")
        visible = congelar(db, principal, {"final": .48}, datetime(2026,12,13,11,tzinfo=timezone.utc))
        unificado = dict(principal, alias=["externo"], estado="finished")
        self.assertEqual(congelar(db, unificado, None, datetime(2026,12,15,tzinfo=timezone.utc)), visible)
        self.assertEqual(db.execute("select count(*) from pronosticos").fetchone()[0], 2)

    def test_fecha_adelantada_conserva_el_registro_y_reconstruye(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("create table pronosticos(partido primary key, publicado, version, datos)")
        e = dict(id="a", estado="scheduled", fecha="2026-12-20", kickoff="2026-12-20T18:00:00Z", version="v1")
        ahora = datetime(2026,12,12,tzinfo=timezone.utc)
        congelar(db, e, {"dataUntil": e["fecha"]}, ahora)
        corregido = dict(e,fecha="2026-12-18",kickoff="2026-12-18T18:00:00Z")
        reconstruido = {"dataUntil": corregido["fecha"]}
        self.assertEqual(congelar(db, corregido, reconstruido, ahora), reconstruido)
        self.assertEqual(db.execute("select count(*) from pronosticos").fetchone()[0], 1)
