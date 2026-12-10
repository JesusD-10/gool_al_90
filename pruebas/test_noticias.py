import sqlite3
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from io import StringIO
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

import noticias
from clasificador_noticias import evaluar, resumen_extractivo


class Clasificacion(unittest.TestCase):
    def decision(self, club, titulo, **opciones):
        return evaluar(titulo, "", club, [], "", "", **opciones)

    def test_liga_f(self):
        self.assertEqual(self.decision("Sevilla", "Sevilla FC - Granada FC | Liga F")["motivo"], "femenino")

    def test_baloncesto(self):
        self.assertEqual(self.decision("Real Madrid", "El Real Madrid de baloncesto gana al Barça")["motivo"], "otro deporte")

    def test_filial(self):
        self.assertEqual(self.decision("Sevilla", "Sevilla Atlético empata con el Recreativo")["motivo"], "filial o inferiores")

    def test_lesion(self):
        r = self.decision("Athletic", "Lesión de Nico Williams: el Athletic confirma una semana de baja")
        self.assertTrue(r["relevante"])
        self.assertEqual(r["tipo"], "lesión")

    def test_fichaje(self):
        r = self.decision("Liverpool", "Liverpool ficha a un central por 40 millones")
        self.assertTrue(r["relevante"])
        self.assertEqual(r["tipo"], "fichaje")

    def test_previa(self):
        self.assertEqual(self.decision("Sevilla", "Previa: horario y dónde ver al Sevilla ante el Betis")["tipo"], "previa")

    def test_cronica(self):
        self.assertEqual(self.decision("Ajax", "Ajax remonta y vence con un doblete")["tipo"], "crónica")

    def test_homonimo(self):
        self.assertFalse(self.decision("Liverpool", "Liverpool de Montevideo visita al líder")["relevante"])

    def test_palabra_completa(self):
        self.assertEqual(self.decision("Inter", "Interesante final de copa")["motivo"], "club ausente")

    def test_alias(self):
        r = evaluar("El Barça ficha a un central", "", "Barcelona", ["Barça"], "", "")
        self.assertTrue(r["relevante"])

    def test_descripcion(self):
        r = evaluar("El próximo once", "La previa del partido del Porto", "Porto", [], "", "")
        self.assertNotEqual(r["motivo"], "club ausente")

    def test_filial_b(self):
        for nombre in ("Benfica B", "BenficaB"):
            self.assertEqual(self.decision("Benfica", nombre + " visita al líder")["motivo"], "filial o inferiores")

    def test_sub19(self):
        self.assertFalse(self.decision("Viborg", "Viborg U19 visita al líder")["relevante"])

    def test_videojuegos(self):
        for juego in ("FIFA 23", "EA FC", "eSports"):
            self.assertFalse(self.decision("Roma", "Roma organiza un torneo de " + juego)["relevante"])

    def test_fifa_federacion(self):
        self.assertTrue(self.decision("Roma", "La FIFA autoriza el fichaje de la Roma")["relevante"])

    def test_veto_en_descripcion(self):
        r = evaluar("Liverpool ficha a un central", "Women's Super League", "Liverpool", [], "", "")
        self.assertEqual(r["motivo"], "femenino")

    def test_deportes(self):
        for deporte in ("ACB","NBA","futsal","fútbol sala","balonmano","vóley","tenis"):
            self.assertEqual(self.decision("Madrid", f"Madrid gana la final de {deporte}")["motivo"], "otro deporte")

    def test_umbral(self):
        self.assertFalse(self.decision("Liverpool", "Liverpool ficha a un extremo", umbral=1)["relevante"])

    def test_extractivo(self):
        self.assertEqual(resumen_extractivo("<p>Jugó el capitán. <b>Marcó de penalti.</b> Tercera frase.</p>",
                                           "Roma empata"), "Jugó el capitán. Marcó de penalti.")

    def test_resumen_igual(self):
        self.assertEqual(resumen_extractivo("<a>Roma gana</a> Marca", "Roma gana - Marca", "Marca"), "")

    def test_fuente_repetida(self):
        self.assertEqual(resumen_extractivo("Final igualado - Marca - Marca", "Roma empata", "Marca"),
                         "Final igualado")

    def test_limite(self):
        self.assertLessEqual(len(resumen_extractivo("Fue convocado " * 60, "La lista")), 240)


class Colector(unittest.TestCase):
    def test_consultas(self):
        red = Mock()
        red.leer.return_value = (b"<rss><channel><item><title>A</title><description>B</description></item></channel></rss>", "")
        for idioma, region, palabra in (("es","PE:es-419","fútbol"),("en","US:en","football")):
            self.assertEqual(list(noticias.buscar(red,"Porto",idioma))[0]["descripcion"], "B")
            p = parse_qs(urlsplit(red.leer.call_args.args[0]).query)
            self.assertEqual(p["ceid"], [region])
            self.assertIn('"Porto" ' + palabra, p["q"][0])
            self.assertIn("when:7d", p["q"][0])

    def test_metadatos(self):
        parser = noticias.Metadatos()
        parser.feed('<meta name="description" content="Breve"><meta property="og:description" content="Crónica">')
        self.assertEqual(parser.descripcion, "Crónica")

    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.cat = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.addCleanup(self.cat.close)
        noticias.preparar(self.db)
        self.cat.executescript("""
            CREATE TABLE equipos(id,nombre,pais,datos);
            INSERT INTO equipos VALUES(1,'Liverpool','Inglaterra','{}'),(2,'Sevilla','España','{}');
            CREATE TABLE partidos(id,local_id,visita_id,local,visita,kickoff,fecha,liga);
        """)
        futuro = datetime.now(timezone.utc) + timedelta(days=1)
        self.cat.execute("INSERT INTO partidos VALUES(1,1,2,'Liverpool','Sevilla',?,?,'Copa')",
                         (futuro.isoformat(), futuro.date().isoformat()))

    def test_presupuesto_cache_por_idioma(self):
        with patch.object(noticias, "buscar", return_value=[]) as buscar:
            noticias.actualizar(self.db,self.cat,3,1,.6)
            noticias.actualizar(self.db,self.cat,3,8,.6)
            noticias.actualizar(self.db,self.cat,3,8,.6)
            self.assertEqual([(c.args[1],c.args[2]) for c in buscar.call_args_list],
                             [("Liverpool","es"),("Liverpool","en"),("Sevilla","es")])

    def test_reclasificar_en_ambos_sentidos(self):
        ctx = noticias.contexto(self.cat, 1, datetime.now(timezone.utc).isoformat())
        self.assertEqual(ctx["rival"], "Sevilla")
        n = dict(titulo="Liverpool ficha a un extremo", descripcion="", url="https://ejemplo.pe/a",
                 fuente="Agencia", publicado="2026-01-01", obtenido="2026-01-02", imagen=None)
        with self.db:
            noticias.decidir(self.db, 1, n, ctx, 0.6)
            noticias.decidir(self.db, 2, n, dict(ctx,club="Sevilla"), 0.6)
        for umbral, esperados in ((1,(0,2)),(.6,(1,1)),(.6,(1,1))):
            noticias.reclasificar(self.db,self.cat,umbral)
            self.assertEqual(tuple(self.db.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                                   for t in ("clubes","descartadas")), esperados)
        with redirect_stdout(StringIO()) as salida:
            noticias.revisar(self.db, self.cat, 1)
        self.assertIn("Liverpool | Liverpool ficha", salida.getvalue())
        self.assertIn("Sevilla | Liverpool ficha", salida.getvalue())

