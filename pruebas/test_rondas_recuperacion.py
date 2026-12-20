import csv
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path

from experimentos.aperturas import CAMPOS, abrir
from experimentos.continuacion import senales
from resultados_pendientes import aplicar_revisiones
from vivo import preparar


class Recuperacion(unittest.TestCase):
    def test_marcador_posterior_tiene_prioridad_y_cambio_de_fecha_reabre(self):
        with closing(sqlite3.connect(":memory:")) as db:
            preparar(db)
            db.execute("insert into revision_resultados values('a','2026-12-15',1,2,'sin_consulta','2026-12-20',NULL,NULL,NULL)")
            base=dict(id="nuevo",alias=["a"],fecha="2026-12-15",local=1,visita=2,estado="pending",gl=None,gv=None)
            casos=[base.copy(),dict(base,estado="finished",gl=0,gv=1),dict(base,fecha="2026-12-18"),
                   dict(base,local=2,visita=1)]
            aplicar_revisiones(casos,db,date(2026,12,20))
            self.assertEqual([r["estado"] for r in casos],["unavailable","finished","pending","pending"])
            self.assertEqual(casos[0]["revisionResultado"]["sourceStatus"],"pending")
            db.execute("update revision_resultados set id_fd='77',gl=0,gv=0,motivo='marcador_fd'")
            nuevo=base.copy()
            aplicar_revisiones([nuevo],db,date(2026,12,20))
            self.assertEqual((nuevo["estado"],nuevo["gl"],nuevo["gv"]),("finished",0,0))

    def test_senales_no_usan_marcadores_del_dia(self):
        eventos=[("2026-11-01",1,2,1,False,0,1,"a"),("2026-11-01",1,3,1,False,2,0,"b"),
                 ("2026-11-02",1,2,1,False,1,1,"c")]
        otro=[(*eventos[0][:5],5,0,"a"),*eventos[1:]]
        antes,despues=senales(eventos),senales(otro)
        for k in ("a","b"): self.assertEqual(antes[k],despues[k])
        self.assertNotEqual(antes["c"],despues["c"])

    def test_cuota_de_apertura_exige_recepcion_previa(self):
        with tempfile.TemporaryDirectory() as carpeta:
            cat=Path(carpeta)/"cat.sqlite"
            with closing(sqlite3.connect(cat)) as db:
                db.execute("create table alias(id,partido)")
                db.execute("create table partidos(id,fecha,kickoff,goles_local,goles_visita,detalle,estado)")
                a=dict(analysis={"final":{"home":.4,"draw":.3,"away":.3}})
                db.execute("insert into partidos values('1','2026-12-15','2026-12-15T18:00:00Z',1,0,?,'finished')",(json.dumps(a),))
                db.commit()
            datos=Path(carpeta)/"o.csv"
            with datos.open("w",encoding="utf8",newline="") as f:
                w=csv.DictWriter(f,fieldnames=CAMPOS)
                w.writeheader()
                for prov,visto,recibido in (("valido","04:00","04:01"),("tarde","04:00","10:00"),("posterior","18:15","18:16")):
                    w.writerow(dict(canonical_match_id="1",provider=prov,bookmaker_slug="c",market_type="1X2",
                        observed_at=f"2026-12-15T{visto}:00Z",retrieved_at=f"2026-12-15T{recibido}:00Z",
                        is_complete="t",is_prematch="t",odds_home=2,odds_draw=3,odds_away=4))
            juego,=abrir(cat,datos)
            self.assertEqual(set(juego[4]),{"valido"})
            self.assertTrue(all(x!=x for x in juego[5]))
