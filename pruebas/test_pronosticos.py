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
