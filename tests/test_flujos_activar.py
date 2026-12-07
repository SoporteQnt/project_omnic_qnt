"""
Pruebas de «Activar» en Performance › Flujos (fase 2): cada rama de contestados hacia otro paso es un
Puente en vivo cada 2 min (flujos_seguimiento.puentes_del_flujo + rutas de app.py + puente_ivr_web).

    python -m unittest tests.test_flujos_activar -v

Corre el código real de app.py (tests/simular_flujos_activar.py) en una copia del proyecto en una
carpeta temporal: app.db vacío, config.json sin credenciales, red bloqueada y el scheduler apagado.
No toca el app.db, los logs ni el config.json de esta carpeta. Las reglas puras están en
tests/test_ritmo_recaudo.py (clase Flujos).
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_IGNORAR = shutil.ignore_patterns("__pycache__", "*.pyc", "*.db", "*.log", "config.json", "google_key.json")


def _copia_del_proyecto(destino):
    for nombre in os.listdir(RAIZ):
        origen = os.path.join(RAIZ, nombre)
        if os.path.isfile(origen) and nombre.endswith(".py"):
            shutil.copy2(origen, destino)
    for carpeta in ("services", "api_handlers", "consultas", "templates"):
        if os.path.isdir(os.path.join(RAIZ, carpeta)):
            shutil.copytree(os.path.join(RAIZ, carpeta), os.path.join(destino, carpeta), ignore=_IGNORAR)
    shutil.copy2(os.path.join(RAIZ, "tests", "simular_flujos_activar.py"), destino)
    with open(os.path.join(RAIZ, "config.example.json"), encoding="utf-8") as fh:
        config = json.load(fh)
    config["estaq"] = {"base_url": "https://estaq.invalid", "usuario": "", "clave": "", "codigo_2fa": ""}
    for seccion in ("gmail", "transcripcion", "email_respuestas", "agente_marcador", "descargas_wolkvox"):
        if isinstance(config.get(seccion), dict):
            config[seccion]["activo"] = False
    config["copia"] = {"nombre": "PRUEBA FLUJOS"}
    with open(os.path.join(destino, "config.json"), "w", encoding="utf-8") as fh:
        json.dump(config, fh, ensure_ascii=False, indent=2)
    assert not os.path.exists(os.path.join(destino, "config", "google_key.json"))


class ActivarConElCodigoReal(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        carpeta = tempfile.mkdtemp(prefix="omnic_flujos_activar_")
        try:
            _copia_del_proyecto(carpeta)
            env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
            env.pop("WOLKVOX_COPIA_PRUEBA", None)
            proc = subprocess.run([sys.executable, os.path.join(carpeta, "simular_flujos_activar.py"), carpeta],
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
        self.assertEqual(self.r["pagina"], {"status": 200, "al_terminar": True, "tipificaciones": True,
                                            "cada_asesor": True})

    def test_crear_no_activa(self):
        self.assertEqual(self.r["inactivo_al_crear"], {"activo": False, "puentes": []})

    def test_activar_crea_el_puente(self):
        codigo, mensaje, avisos = self.r["activar"]
        self.assertEqual(codigo, 200)
        self.assertIn("cada 2 min", mensaje)
        self.assertEqual(len(avisos), 1)                 # «Dejar de marcar» a los desconectados no lo hace Omnic
        a = self.r["activo"]
        self.assertTrue(a["activo"])
        self.assertEqual([p["clave"] for p in a["puentes"]], ["1>2", "1>3"])
        p = a["puentes"][0]
        self.assertEqual((p["clave"], p["activo"], p["cada"], p["origen"], p["destino"], p["fuente"]),
                         ("1>2", True, 2, "181127", "172897", "ivr"))
        self.assertEqual(p["resultados"], ["Efectiva Audio 1", "Contestada sin Procesar"])
        self.assertTrue(p["prefijo"] and p["job"] and p["job_ya"])   # agendado y primera vuelta enseguida
        b = a["puentes"][1]                              # el buzón pasa cuando la campaña del paso 1 termina
        self.assertEqual((b["destino"], b["resultados"], b["cada"]), ("181200", ["Maquina Contestadora"], 2))

    def test_lista_y_puente_en_vivo(self):
        self.assertEqual(self.r["lista"], {"activo": True, "claves": ["1>2", "1>3"], "puente_activo": [True, True],
                                           "avisos": 1})
        self.assertEqual(len(self.r["en_puente_en_vivo"]), 2)
        self.assertTrue(all(n.startswith("Flujo #") for n in self.r["en_puente_en_vivo"]))

    def test_editar_activo(self):
        codigo, estado = self.r["editar"]
        self.assertEqual(codigo, 200)
        self.assertEqual(estado["puentes"][0]["id"], self.r["activo"]["puentes"][0]["id"])   # el mismo puente
        self.assertEqual(estado["puentes"][0]["destino"], "172898")
        codigo, error, destino = self.r["editar_malo"]
        self.assertEqual(codigo, 400)
        self.assertIn("activo", error)
        self.assertEqual(destino, "172898")              # no se tocó nada

    def test_pausar_y_reactivar(self):
        codigo, estado = self.r["pausar"]
        self.assertEqual(codigo, 200)
        self.assertFalse(estado["activo"])
        self.assertFalse(estado["puentes"][0]["activo"])
        self.assertFalse(estado["puentes"][0]["job"])
        codigo, estado = self.r["reactivar"]
        self.assertEqual(codigo, 200)
        self.assertEqual(estado["puentes"][0]["id"], self.r["activo"]["puentes"][0]["id"])
        self.assertTrue(estado["puentes"][0]["activo"] and estado["puentes"][0]["job"])

    def test_lo_que_no_se_activa(self):
        self.assertEqual(self.r["sin_ramas"][0], 400)
        self.assertIn("No tiene ramas", self.r["sin_ramas"][1])
        self.assertEqual(self.r["solo_desconectados"][0], 400)
        self.assertIn("ya no contesta", self.r["solo_desconectados"][1])
        self.assertEqual(self.r["terminado"][0], 400)
        self.assertIn("terminó", self.r["terminado"][1])

    def test_tipificacion_del_asesor_por_consulta(self):
        a = self.r["asesor"]
        self.assertEqual(a["codigo"], 200)
        self.assertIn("tipificación del asesor cada 30 min", a["mensaje"])
        self.assertEqual(a["claves"], ["1>2", "1>3", "2>3:asesor"])
        self.assertEqual((a["fuente"], a["cada"], a["origen"], a["destino"], a["job"]),
                         ("consulta", 30, None, "181200", True))
        self.assertEqual(self.r["asesor_sql"], {k: True for k in self.r["asesor_sql"]})
        codigo, error = self.r["asesor_en_ivr"]
        self.assertEqual(codigo, 400)
        self.assertIn("solo existe en", error)

    def test_vencido_queda_en_pausa(self):
        self.assertFalse(self.r["vencido"]["activo"])
        self.assertFalse(self.r["vencido"]["puentes"][0]["activo"])

    def test_borrar_borra_sus_puentes(self):
        self.assertEqual(self.r["borrar"], {"flujo": True, "puente": True, "job": True})


if __name__ == "__main__":
    unittest.main()
