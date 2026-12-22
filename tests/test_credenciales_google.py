"""Con qué cuenta entra Omnic a BigQuery: sesión de usuario antes que la cuenta de servicio. Sin red."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import credenciales_google as cg
from google.api_core.exceptions import BadRequest, Forbidden, NotFound

SESION = {"type": "authorized_user", "client_id": "a", "client_secret": "b", "refresh_token": "c"}


class TestCredenciales(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.archivo = Path(self.dir.name) / "google_usuario.json"

    def test_sin_archivo_no_hay_usuario(self):
        self.assertIsNone(cg.credenciales_usuario(self.archivo))

    def test_con_archivo(self):
        self.archivo.write_text(json.dumps(SESION), encoding="utf-8")
        c = cg.credenciales_usuario(self.archivo)
        self.assertEqual((c.refresh_token, c.scopes), ("c", cg.ALCANCES))

    def test_archivo_danado_no_pasa_en_silencio(self):
        self.archivo.write_text("{}", encoding="utf-8")
        with self.assertRaises(ValueError):
            cg.credenciales_usuario(self.archivo)

    def test_los_dos_clientes_usan_la_sesion(self):
        self.archivo.write_text(json.dumps(SESION), encoding="utf-8")
        codigo = ("import sys, pathlib, credenciales_google as cg; cg.ARCHIVO_USUARIO = pathlib.Path(sys.argv[1]);"
                  "import conexion_bigquery as cb, bigquery_processor as bp;"
                  "assert cb.get_bigquery_client()._credentials.refresh_token == 'c';"
                  "assert bp.obtener_credenciales().refresh_token == 'c'")
        env = {k: v for k, v in os.environ.items() if k not in ("GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_KEY_PATH")}
        r = subprocess.run([sys.executable, "-c", codigo, str(self.archivo)], cwd=Path(cg.__file__).parent,
                           env={**env, "PYTHONIOENCODING": "utf-8"}, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr[-800:])

    def test_permisos_faltantes(self):
        def consulta(sql, job_config, **_):
            self.assertTrue(job_config.dry_run)   # nunca se ejecuta de verdad
            for nombre, error in (("borrada", NotFound), ("filtro", BadRequest), ("no", Forbidden)):
                if f".{nombre}`" in sql:
                    raise error("x")
        c = mock.Mock()
        c.query.side_effect = consulta
        usos = [("p.d.si", True), ("p.d.no", True), ("p.d.si", False), ("p.d.no", False),
                ("p.d.borrada", False), ("p.d.filtro", False)]
        self.assertEqual(cg.permisos_faltantes(c, usos), [("p.d.no", "escribir"), ("p.d.no", "leer")])


if __name__ == "__main__":
    unittest.main()
