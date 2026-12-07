"""
Pruebas de los puentes en vivo de otros PCs (puentes_bq.py + órdenes de programaciones_remoto.py).

    python -m unittest tests.test_puentes_remoto -v

1. Reglas puras (puentes_bq, programaciones_remoto.ruta_permitida): sin red ni base.
2. Ver, pedir y aplicar cambios con el código real de app.py (tests/simular_puentes_remoto.py) en una
   copia del proyecto en una carpeta temporal: app.db vacío, config.json sin credenciales, red
   bloqueada, scheduler apagado y un BigQuery de mentira en memoria. No toca el app.db, los logs ni
   el config.json de esta carpeta.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date, datetime

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if RAIZ not in sys.path:
    sys.path.insert(0, RAIZ)

import programaciones_remoto as pr  # noqa: E402
import puentes_bq  # noqa: E402


class Reglas(unittest.TestCase):

    def test_respuesta_de_la_api_sin_texto(self):
        self.assertEqual(puentes_bq.respuesta_corta('HTTP 200: {"telefono":"3001234567"}'), "HTTP 200")
        self.assertEqual(puentes_bq.respuesta_corta("algo raro"), "")
        datos = puentes_bq.datos_de_puente({"id": 1, "ultima_respuesta": "HTTP 500: error 3001234567",
                                            "corriendo": True}, date(2026, 12, 3))
        self.assertEqual(datos["ultima_respuesta"], "HTTP 500")
        self.assertEqual((datos["dia"], datos["v"]), ("2026-12-03", puentes_bq.VERSION))
        self.assertNotIn("corriendo", datos)

    def test_firma_no_cambia_por_la_proxima_vuelta(self):
        a = puentes_bq.datos_de_puente({"id": 1, "proxima": "10:03:00", "enviados_hoy": 5}, date(2026, 12, 3))
        b = dict(a, proxima="10:06:00")
        self.assertEqual(puentes_bq.firma(a), puentes_bq.firma(b))
        self.assertNotEqual(puentes_bq.firma(a), puentes_bq.firma(dict(a, enviados_hoy=6)))

    def test_fila_de_otro_pc(self):
        ahora = datetime(2026, 12, 3, 10, 0, 0)
        datos = puentes_bq.datos_de_puente({"id": 7, "nombre": "B", "activo": True, "enviados_hoy": 42,
                                            "enviados_por_destino": {"181240": 42}, "proxima": "10:03:00"},
                                           date(2026, 12, 3))
        r = {"copia": "PC B", "id": "7", "datos": json.dumps(datos), "actualizado": datetime(2026, 12, 3, 9, 59)}
        p = puentes_bq.fila_de_datos(r, ahora)
        self.assertEqual((p["id"], p["copia"], p["propia"], p["remota"], p["enviados_hoy"], p["proxima"]),
                         (7, "PC B", False, True, 42, "10:03:00"))
        self.assertEqual(p["reportado"], "2026-12-03 09:59")
        # Lo último que subió es de ayer: sus cifras de hoy van en cero y la próxima no se muestra
        p = puentes_bq.fila_de_datos(r, datetime(2026, 12, 4, 8, 0))
        self.assertEqual((p["enviados_hoy"], p["enviados_por_destino"], p["proxima"]), (0, {}, ""))
        # Una próxima que ya pasó no se muestra
        self.assertEqual(puentes_bq.fila_de_datos(r, datetime(2026, 12, 3, 10, 5))["proxima"], "")
        # Una fila sin versión (PC viejo) no recibe órdenes
        viejo = {**r, "datos": json.dumps({"nombre": "B"})}
        self.assertFalse(puentes_bq.fila_de_datos(viejo, ahora)["remota"])

    def test_rutas_de_ordenes_del_puente(self):
        for accion in ("activo", "correr", "editar", "eliminar"):
            self.assertTrue(pr.ruta_permitida("puente", "7", "POST", f"/api/ivr/puente/7/{accion}"), accion)
        self.assertFalse(pr.ruta_permitida("puente", "7", "POST", "/api/ivr/puente/8/eliminar"))   # otro id
        self.assertFalse(pr.ruta_permitida("puente", "7", "GET", "/api/ivr/puente/7/activo"))
        self.assertFalse(pr.ruta_permitida("puente", "7", "POST", "/api/ivr/puente"))   # crear: nunca
        self.assertFalse(pr.ruta_permitida("puente", "7", "POST", "/api/ivr/puente/prueba-api"))
        self.assertFalse(pr.ruta_permitida("marcador", "7", "POST", "/api/ivr/puente/7/activo"))   # otro canal


_IGNORAR = shutil.ignore_patterns("__pycache__", "*.pyc", "*.db", "*.log", "config.json", "google_key.json")


def _copia_del_proyecto(destino):
    for nombre in os.listdir(RAIZ):
        origen = os.path.join(RAIZ, nombre)
        if os.path.isfile(origen) and nombre.endswith(".py"):
            shutil.copy2(origen, destino)
    for carpeta in ("services", "api_handlers", "consultas", "templates"):
        if os.path.isdir(os.path.join(RAIZ, carpeta)):
            shutil.copytree(os.path.join(RAIZ, carpeta), os.path.join(destino, carpeta), ignore=_IGNORAR)
    shutil.copy2(os.path.join(RAIZ, "tests", "simular_puentes_remoto.py"), destino)
    with open(os.path.join(RAIZ, "config.example.json"), encoding="utf-8") as fh:
        config = json.load(fh)
    config["estaq"] = {"base_url": "https://estaq.invalid", "usuario": "", "clave": "", "codigo_2fa": ""}
    for seccion in ("gmail", "transcripcion", "email_respuestas", "agente_marcador", "descargas_wolkvox"):
        if isinstance(config.get(seccion), dict):
            config[seccion]["activo"] = False
    config["copia"] = {"nombre": "PRUEBA PC A"}
    with open(os.path.join(destino, "config.json"), "w", encoding="utf-8") as fh:
        json.dump(config, fh, ensure_ascii=False, indent=2)
    assert not os.path.exists(os.path.join(destino, "config", "google_key.json"))


class EntrePCsConElCodigoReal(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        carpeta = tempfile.mkdtemp(prefix="omnic_puentes_remoto_")
        try:
            _copia_del_proyecto(carpeta)
            env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
            env.pop("WOLKVOX_COPIA_PRUEBA", None)
            proc = subprocess.run([sys.executable, os.path.join(carpeta, "simular_puentes_remoto.py"), carpeta],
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
        self.assertEqual(self.r["pagina"], {"copia": True, "remoto": True})

    def test_ve_los_de_otro_pc(self):
        lista = self.r["lista"]
        self.assertEqual(lista["copia"], "PRUEBA PC A")
        self.assertEqual(lista["pcs"], [["PRUEBA PC B", False]])
        self.assertEqual(lista["avisos"], [])
        # El propio primero; del PC B solo la última versión del vivo (el borrado no sale)
        self.assertEqual(lista["puentes"], [
            ["PRUEBA PC A", 1, "PUENTE DE A", True, False, 0, ""],
            ["PRUEBA PC B", 7, "PUENTE DE B", False, True, 42, "HTTP 200"]])

    def test_sube_solo_lo_que_cambia(self):
        self.assertEqual(self.r["subir"], [1, 0, 1])
        self.assertEqual(self.r["fila_a"], {"filas": 2, "sin_texto_api": True})

    def test_pedir_cambios_a_otro_pc(self):
        for clave in ("pedir_pausa", "pedir_correr", "pedir_editar"):
            self.assertEqual(self.r[clave][0], 200, clave)
            self.assertIn("PRUEBA PC B lo aplica en menos de un minuto", self.r[clave][1])
        self.assertEqual(self.r["pedir_editar_malo"][0], 400)
        self.assertEqual(self.r["pedir_propio"][0], 409)
        self.assertEqual(self.r["pedir_no_existe"][0], 409)
        self.assertEqual(self.r["pedir_invalida"][0], 400)
        ordenes = self.r["ordenes_b"]
        self.assertEqual([o[:4] for o in ordenes], [
            ["puente", "7", "Pausar", "/api/ivr/puente/7/activo"],
            ["puente", "7", "Correr ahora", "/api/ivr/puente/7/correr"],
            ["puente", "7", "Editar", "/api/ivr/puente/7/editar"]])
        self.assertEqual(ordenes[0][4], {"activo": False})
        self.assertEqual(ordenes[1][4], {"fondo": True})
        self.assertEqual((ordenes[2][4]["nombre"], ordenes[2][4]["id"]), ("PUENTE DE B (editado en A)", 7))
        self.assertTrue(all(o[5] == "prueba@qnt" and o[6] == "PRUEBA PC A" for o in ordenes))
        # Pedidas en el mismo segundo: el orden entre ellas no importa
        self.assertEqual(sorted(self.r["ordenes_en_tarjeta"]), [["Correr ahora", "pendiente"], ["Editar", "pendiente"],
                                                                ["Pausar", "pendiente"]])

    def test_aplica_las_ordenes_con_sus_rutas(self):
        estados = [a[:2] for a in self.r["aplicadas"]]
        self.assertEqual(estados[:5], [["Activar", "hecha"], ["Editar", "hecha"], ["Editar", "fallo"],
                                       ["Correr ahora", "hecha"], ["x", "rechazada"]])
        self.assertIn("Falta", self.r["aplicadas"][2][2])
        self.assertEqual(self.r["puente_a"], {"nombre": "PUENTE DE A (editado en B)", "destino": "180402",
                                              "origen": "180381, 180382", "cada": 4, "activo": True, "max": 250,
                                              "franja": ["08:00", "17:00"],
                                              "resultados": ["Efectiva Audio 1", "Ingreso Cola"]})
        self.assertTrue(self.r["job_correr"])
        self.assertEqual(self.r["subido_tras_aplicar"], "PUENTE DE A (editado en B)")

    def test_eliminar_desde_otro_pc(self):
        self.assertEqual(self.r["aplicadas"][5][:2], ["Eliminar", "hecha"])
        self.assertTrue(self.r["eliminado"])
        self.assertTrue(self.r["borrada_en_nube"])


if __name__ == "__main__":
    unittest.main()
