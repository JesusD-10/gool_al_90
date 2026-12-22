import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from experimentos.aperturas import abrir
from experimentos.politicas_ronda8 import discrepancia, ensayo_casa


class PoliticasRonda8(unittest.TestCase):
    def test_discrepancia_respeta_lado_y_linea(self):
        a = {"directMarkets": {"over25": .40}}
        k = {"key": ["goals", "under", 2.5], "probability": .63}
        self.assertAlmostEqual(discrepancia(a, k), .03)
        k["key"][2] = 3.5
        self.assertIsNone(discrepancia(a, k))

    def test_siguiente_precio_y_resultado_no_deciden_la_seleccion(self):
        from unittest.mock import Mock
        p = np.array([.55, .25, .20])
        apertura = (2., 3., 4.)
        for y, siguiente, neto in [(0, (1.1, 4., 8.), .1), (2, (8., 4., 1.1), -1),
                                    (2, None, 0)]:
            b = Mock()
            ensayo_casa(b, [("2026-11-03", "a", p, y, apertura, siguiente)])
            fila = b.fila.call_args_list[0].args
            self.assertEqual(fila[5]["emitidas"], 1)
            self.assertEqual(fila[4]["partidos"], int(siguiente is not None))
            self.assertAlmostEqual(fila[5]["neto"], neto)

    def test_apertura_no_cambia_de_casa_para_obtener_precio(self):
        import json
        import sqlite3
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            ruta = Path(d) / "catalogo.sqlite"
            db = sqlite3.connect(ruta)
            db.execute("create table alias(id,partido)")
            db.execute("create table partidos(id,fecha,kickoff,goles_local,goles_visita,detalle,estado)")
            db.execute("insert into partidos values('a','2026-11-03','2026-11-03T20:00Z',1,0,?,'finished')",
                       (json.dumps({"analysis": {"final": dict(home=.55, draw=.25, away=.20)}}),))
            db.commit()
            db.close()
            def cuota(casa, hora, recibido):
                return dict(canonical_match_id="a", provider="p", bookmaker_slug=casa,
                            market_type="1X2", is_complete="t", is_prematch="t", odds_home="2",
                            odds_draw="3", odds_away="4", observed_at=hora, retrieved_at=recibido)
            inicio = "2026-11-03T20:00Z"
            primera = "2026-11-02T22:00Z"
            posterior = "2026-11-03T10:00Z"
            lecturas = [cuota("a", primera, primera), cuota("b", posterior, posterior),
                        cuota("a", posterior, inicio)]
            with patch("experimentos.aperturas.lecturas", return_value=lecturas):
                self.assertIsNone(abrir(ruta, None, misma_casa=True)[0][-1])
