import unittest
from dataclasses import replace

from experimentos.politicas_ronda7 import Pick, anteriores, balance, cupo, evaluar, mezclar, prob_casa


class PoliticasRonda7(unittest.TestCase):
    def setUp(self):
        self.pick = Pick("2026-10-14", 1, "goals", .55, 2, .45, .05, True)

    def test_excluye_vispera_y_futuro_del_ajuste(self):
        dias = [replace(self.pick, dia=f"2026-10-{d}") for d in (14, 15, 16, 17)]
        self.assertEqual(anteriores(dias, "2026-10-16"), dias[:1])

    def test_cupo_se_consume_antes_de_conocer_resultado(self):
        picks = [replace(self.pick, gano=None), self.pick, replace(self.pick, dia="2026-10-15")]
        self.assertEqual(cupo(picks, (.1, 1)), [picks[0], picks[2]])
        self.assertEqual(balance(cupo(picks, (.1, 1))), (1, 1))

    def test_resultados_del_corte_no_cambian_selecciones(self):
        tr = [self.pick] * 35
        te = [replace(self.pick, dia="2026-10-18", liga=i) for i in range(8)]
        def firmas(js):
            return [(n, b, [p.liga for p in ps], params) for n,b,ps,params in evaluar(tr + js)]
        self.assertEqual(firmas(te), firmas([replace(p, gano=False) for p in te]))

    def test_mezcla_exige_la_misma_linea_y_conserva_base_si_falta(self):
        k = dict(key=["goals","over",2.5], market="Más de 2,5 goles", odds=2)
        o = dict(family="goals", market="Menos de 2,5 goles", odds=1.8)
        self.assertAlmostEqual(prob_casa(dict(value=[o]), k), 1.8 / 3.8)
        self.assertIsNone(prob_casa(dict(value=[dict(o, market="Menos de 3,5 goles")]), k))
        sin_casa = replace(self.pick, casa=None)
        self.assertEqual(mezclar([self.pick, sin_casa], 1), [sin_casa])
