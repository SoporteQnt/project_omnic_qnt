"""
Pruebas del Puente en vivo con fuente «consulta generadora» (puente_ivr.py + puente_ivr_web.py).

    python -m unittest tests.test_puente_consulta -v

1. Reglas puras (puente_ivr): sin red ni base.
2. Vueltas con el código real de app.py (tests/simular_puente_consulta.py) en una copia del
   proyecto en una carpeta temporal: app.db vacío, config.json sin credenciales, red bloqueada y
   el scheduler apagado. No toca el app.db, los logs ni el config.json de esta carpeta.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if RAIZ not in sys.path:
    sys.path.insert(0, RAIZ)

import puente_ivr as pi  # noqa: E402


class ReglasConsulta(unittest.TestCase):

    def test_fuente(self):
        self.assertEqual(pi.fuente_de(None), "ivr")
        self.assertEqual(pi.fuente_de("CONSULTA"), "consulta")
        self.assertEqual(pi.fuente_de("otra"), "ivr")
        self.assertNotIn(3, pi.cada_opciones("consulta"))
        self.assertIn(3, pi.cada_opciones("ivr"))

    def test_validar(self):
        base = {"nombre": "x", "campana_destino": "180376", "fuente": "consulta", "cada_minutos": 10}
        self.assertEqual(pi.validar_puente({**base, "consulta_sql": "SELECT 1"}), [])
        self.assertIn("la consulta generadora", pi.validar_puente(base))
        self.assertTrue(pi.validar_puente({**base, "consulta_sql": "SELECT 1", "cada_minutos": 3}))
        # La fuente IVR sigue pidiendo origen y resultados
        ivr = {"nombre": "x", "campana_destino": "1800", "cada_minutos": 3}
        faltan = pi.validar_puente(ivr)
        self.assertTrue(any("origen" in f for f in faltan))
        self.assertTrue(any("positivo" in f for f in faltan))

    def test_resumen_dias_anteriores(self):
        r = pi.resumen_vuelta(1, 2000, 1698, 0, 0, 0, antes=1698)
        self.assertIn("1.698 ya enviados otro día", r)
        self.assertNotIn("otro día", pi.resumen_vuelta(1, 10, 5, 0, 5, 0))

    def test_en_destino(self):
        d = pi.en_destino([{"Info 1": "C1", "Teléfono": "3001234567"}, {"Info 1": "SENUELO", "Teléfono": "3000000001"}],
                          [("C2", "573009876543"), (None, "")])
        self.assertEqual(d["contactos"], {"C1", "C2"})
        self.assertEqual(d["telefonos"], {"3001234567", "3000000001", "3009876543"})

    def test_nuevos_de_consulta(self):
        filas = [{"Contacto__c": "C1", "Telefono_1": "3001234567"},          # ya por contacto
                 {"Contacto__c": "C9", "Telefono_1": "3009876543"},          # ya por teléfono
                 {"Contacto__c": "C3", "Telefono_1": "573005555555", "Nombre": "ANA"},
                 {"Contacto__c": "C3", "Telefono_1": "3005555555"},          # repetido
                 {"Contacto__c": "C4", "Telefono_1": "12345"},               # inválido
                 {"Contacto__c": "SENUELO", "Telefono_1": "3000000002"}]
        nuevos, ya = pi.nuevos_de_consulta(filas, "Telefono_1",
                                           {"contactos": {"C1"}, "telefonos": {"3009876543"}})
        self.assertEqual(ya, 2)
        self.assertEqual([(n["contacto"], n["telefono"], n["nombre"]) for n in nuevos], [("C3", "3005555555", "ANA")])
        self.assertEqual(nuevos[0]["estado"], pi.ESTADO_CONSULTA)
        data = pi.armar_data(nuevos, 1)
        self.assertEqual(data[0]["nombre"], "C3")
        self.assertEqual(data[0]["telefono1"], "3005555555")

    def test_resumen(self):
        self.assertEqual(pi.resumen_vuelta_consulta(1200, 900, 800, 50, 50, 0),
                         "consulta: 1.200 filas, 900 marcables, 800 ya en la campaña, 50 ya enviados hoy, "
                         "50 nuevos enviados")


_IGNORAR = shutil.ignore_patterns("__pycache__", "*.pyc", "*.db", "*.log", "config.json", "google_key.json")


def _copia_del_proyecto(destino):
    for nombre in os.listdir(RAIZ):
        origen = os.path.join(RAIZ, nombre)
        if os.path.isfile(origen) and nombre.endswith(".py"):
            shutil.copy2(origen, destino)
    for carpeta in ("services", "api_handlers", "consultas", "templates"):
        if os.path.isdir(os.path.join(RAIZ, carpeta)):
            shutil.copytree(os.path.join(RAIZ, carpeta), os.path.join(destino, carpeta), ignore=_IGNORAR)
    shutil.copy2(os.path.join(RAIZ, "tests", "simular_puente_consulta.py"), destino)
    with open(os.path.join(RAIZ, "config.example.json"), encoding="utf-8") as fh:
        config = json.load(fh)
    config["estaq"] = {"base_url": "https://estaq.invalid", "usuario": "", "clave": "", "codigo_2fa": ""}
    for seccion in ("gmail", "transcripcion", "email_respuestas", "agente_marcador", "descargas_wolkvox"):
        if isinstance(config.get(seccion), dict):
            config[seccion]["activo"] = False
    config["copia"] = {"nombre": "PRUEBA PUENTE CONSULTA"}
    with open(os.path.join(destino, "config.json"), "w", encoding="utf-8") as fh:
        json.dump(config, fh, ensure_ascii=False, indent=2)
    assert not os.path.exists(os.path.join(destino, "config", "google_key.json"))


class VueltasConElCodigoReal(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        carpeta = tempfile.mkdtemp(prefix="omnic_puente_consulta_")
        try:
            _copia_del_proyecto(carpeta)
            env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
            env.pop("WOLKVOX_COPIA_PRUEBA", None)
            proc = subprocess.run([sys.executable, os.path.join(carpeta, "simular_puente_consulta.py"), carpeta],
                                  cwd=carpeta, env=env, capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=600)
            linea = next((l for l in reversed(proc.stdout.splitlines()) if l.startswith("RESULTADO_JSON: ")), None)
            if linea is None:
                raise AssertionError(f"La simulación no terminó (código {proc.returncode}).\n"
                                     f"--- stdout ---\n{proc.stdout[-4000:]}\n--- stderr ---\n{proc.stderr[-4000:]}")
            cls.r = json.loads(linea[len("RESULTADO_JSON: "):])
        finally:
            shutil.rmtree(carpeta, ignore_errors=True)

    def test_pagina(self):
        self.assertEqual(self.r["pagina"], {"status": 200, "fuente_consulta": True, "boton_traer": True,
                                            "cada_consulta": True})

    def test_trae_la_consulta_de_la_campana(self):
        self.assertEqual(self.r["consulta_de"], {"status": 200, "igual": True})
        self.assertEqual(self.r["consulta_de_inexistente"], 404)

    def test_guardar(self):
        self.assertEqual(self.r["sin_consulta"], 400)
        self.assertEqual(self.r["cada_3"], 400)
        self.assertEqual(self.r["guardar"]["status"], 200)
        self.assertEqual(self.r["guardar"]["fuente"], "consulta")
        self.assertIn("0.98 GB", self.r["guardar"]["mensaje"])
        self.assertEqual(self.r["ivr_guardar"], {"status": 200, "fuente": "ivr"})

    def test_primera_vuelta_solo_los_que_no_estan(self):
        self.assertEqual(self.r["api1_campanas"], ["180376"])
        self.assertEqual(self.r["api1"], [["C_NUEVO1", "3006666666", "OMNIC_PUENTE"],
                                          ["C_NUEVO2", "3007777777", "OMNIC_PUENTE"]])
        self.assertIn("2 nuevos enviados", self.r["vuelta1"])
        self.assertIn("3 ya en la campaña", self.r["vuelta1"])

    def test_vueltas_siguientes_solo_lo_nuevo(self):
        self.assertEqual(self.r["api2"], ["C_NUEVO3"])
        self.assertEqual(self.r["api3"], [])
        self.assertIn("ya enviados hoy", self.r["vuelta3"])
        self.assertEqual(self.r["enviados_hoy"], 3)
        self.assertEqual(self.r["estados"], ["consulta"])

    def test_sin_destino_o_sin_tutelas_no_envia(self):
        self.assertEqual(self.r["api4"], [])
        self.assertIn("No se envió nada", self.r["vuelta4"])
        self.assertEqual(self.r["api5"], [])
        self.assertIn("tutelas", self.r["vuelta5"])


if __name__ == "__main__":
    unittest.main()
