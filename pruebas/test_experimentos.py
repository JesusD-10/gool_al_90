import unittest
from copy import deepcopy

import numpy as np
from experimentos.alternativas import poisson
from experimentos.correr import cortes, metricas, matrices
from experimentos.mercados import calibrar, simular
from experimentos.muestra import recorrer
from experimentos.rondas import candidato, filtrar, quincena
from generar import STATS


class Cronologia(unittest.TestCase):
    def test_misma_fecha_y_futuro_no_alteran_ninguna_caracteristica(self):
        partidos = [dict(id=i, local=1, visita=2+i%2, fecha=fecha, gl=i%3, gv=0,
                         comp=1, temporada=10, grupo="", neutral=False)
                    for i,fecha in enumerate(("2024-01-01","2024-01-07","2024-01-07","2024-01-10"))]
        estadisticas={(m["id"],t):dict.fromkeys(STATS,4) for m in partidos for t in (m["local"],m["visita"])}
        copia,stats=deepcopy(partidos),deepcopy(estadisticas)
        for m in copia[1:]:
            m.update(gl=6,gv=2)
            for t in (m["local"],m["visita"]):
                stats[m["id"],t]=dict.fromkeys(STATS,30)
        def predictores(ms,st):
            return [np.array([*x,*tasas,n],float) for _,x,tasas,_,n in recorrer(ms,st,{1:"Lima",2:"Lima"},())]
        original=predictores(partidos,estadisticas)
        alterado=predictores(copia,stats)
        np.testing.assert_allclose(original[:3],alterado[:3],equal_nan=True)
        self.assertFalse(np.allclose(original[3],alterado[3],equal_nan=True))

    def test_imputacion_y_corte_antes_del_mes(self):
        d=dict(fecha=np.array(["2025-09-29","2025-09-30","2025-10-01","2025-10-31","2025-11-01"]),
               previos=np.full(5,10))
        tr,te=cortes(d,"2025-10")
        np.testing.assert_equal(tr,[0,1])
        np.testing.assert_equal(te,[2,3])
        a,b=matrices(np.array([[2.],[np.nan],[np.nan],[100.],[1000.]]),tr,te)
        np.testing.assert_equal(a[:,0],[2,2])
        np.testing.assert_equal(b[:,0],[2,100])


class Probabilidades(unittest.TestCase):
    def test_base_sin_ajuste_y_cupo_en_orden_de_inicio(self):
        base = np.array([[.53,.28,.19]])
        np.testing.assert_array_equal(candidato("localia","1x2",{},base,0),base)
        manana = [("2026-11-15",.05,2.,None)]
        noche = [("2026-11-15",.20,2.,True),("2026-11-16",.08,2.,True)]
        self.assertEqual(filtrar(manana+noche,"tope_diario",1),manana+noche[1:])
        self.assertEqual(simular(filtrar(manana+noche,"tope_diario",1),.03,.25)["n"],1)
        self.assertEqual(quincena(manana[0][0]),"2026-11-01")
        self.assertEqual(quincena(noche[1][0]),"2026-11-16")

    def test_calibradores(self):
        p=np.tile([[.55,.3,.15],[.2,.4,.4],[.32,.31,.37]],(20,1))
        y=np.tile([0,1,2],20)
        for metodo in ("identidad","temperatura","isotonica","platt"):
            q=calibrar(metodo,p,y,p[:3])
            self.assertTrue((q>=0).all())
            np.testing.assert_allclose(q.sum(axis=1),1)
        perf=metricas(np.eye(3),np.arange(3))
        self.assertEqual(perf["ece"],0)
        self.assertEqual(perf["brier"],0)

    def test_poisson_bivariado_y_banco(self):
        p=poisson(np.array([1.2]),np.array([1.2]),comun=.1)
        self.assertAlmostEqual(p[0,0],p[0,2])
        self.assertAlmostEqual(p.sum(),1.)
        juegos=[("2026-01-01",.1,2.,0),("2026-01-01",.1,2.,1),("2026-01-02",.1,2.,0)]
        r=simular(juegos,.05,.25)
        self.assertAlmostEqual(r["saldo"],97.5)
        self.assertAlmostEqual(r["drawdown"],.025)
