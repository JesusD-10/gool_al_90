"""Plazos, registro de errores y exclusión de actualizaciones concurrentes."""
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import actualizar_todo as tareas


class Actualizaciones(unittest.TestCase):
    def test_timeout_y_log_sin_contenido_del_subproceso(self):
        with tempfile.TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / "actualizaciones.log"
            with patch.object(tareas, "REGISTRO", ruta):
                self.assertFalse(tareas.paso("Ensayo", ["-c","import time; time.sleep(30)"], .2))
                self.assertFalse(tareas.paso("Ensayo", ["-c","raise ValueError('contenido privado de prueba')"], 5))
            registro = ruta.read_text(encoding="utf8")
            self.assertIn("tiempo agotado", registro)
            self.assertIn("ValueError", registro)
            self.assertNotIn("contenido privado de prueba", registro)

    def test_exclusion_y_fin_tras_fallo(self):
        with tempfile.TemporaryDirectory() as carpeta:
            registro = Path(carpeta) / "actualizaciones.log"
            with patch.object(tareas, "REGISTRO", registro), patch("sys.argv", ["actualizar_todo.py"]), \
                    patch.object(tareas, "actualizar", side_effect=RuntimeError) as actualizar:
                with closing(sqlite3.connect(registro.parent / "actualizador.lock.sqlite")) as db:
                    db.execute("BEGIN IMMEDIATE")
                    self.assertEqual(tareas.main(), 0)
                    actualizar.assert_not_called()
                self.assertEqual(tareas.main(), 1)
                self.assertIn("Fin de la actualización con errores", registro.read_text(encoding="utf8"))
