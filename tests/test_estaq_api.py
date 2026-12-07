"""
Pruebas de services/estaq_api.py (API oficial de EstaQ) sin red: las reglas puras y la paginación
de telefonos() con un _consultar de mentira.

    python -m unittest tests.test_estaq_api -v
"""
import os
import sys
import unittest
from unittest import mock

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if RAIZ not in sys.path:
    sys.path.insert(0, RAIZ)

from services import estaq_api as a  # noqa: E402

CFG = {"base_url": "https://estaq.invalid", "cliente": "prueba", "token": "x"}


class Reglas(unittest.TestCase):

    def test_estados_telefono(self):
        # Medidos el 04/12/2026 contra Campanas_Marcador.resultado
        self.assertEqual(a.estado_telefono(93), "Efectiva Audio 1")
        self.assertEqual(a.estado_telefono("92"), "Cola Opcion (Marco 1)")
        self.assertEqual(a.estado_telefono(0), "No Marcado")
        self.assertEqual(a.estado_telefono(80), "Maquina Contestadora")
        self.assertEqual(a.estado_telefono(555), "Estado 555")
        self.assertEqual(a.estado_telefono(None), "")

    def test_codigos_de(self):
        self.assertEqual(a.codigos_de(["Efectiva Audio 1", "Cola Opción  (Marco 1)"]), [93, 92])
        self.assertEqual(a.codigos_de(["ingreso cola", "Ingreso Cola"]), [94])
        self.assertIsNone(a.codigos_de(["Efectiva Audio 1", "algo nuevo"]))
        self.assertEqual(a.codigos_de([]), [])

    def test_estado_campana_texto(self):
        self.assertEqual(a.estado_campana_texto("2"), "Pausada")
        self.assertEqual(a.estado_campana_texto("3"), "En ejecución")
        self.assertEqual(a.estado_campana_texto("En ejecucion"), "En ejecución")
        self.assertEqual(a.estado_campana_texto("Terminada por Fecha"), "Terminada por fecha")
        self.assertEqual(a.estado_campana_texto("6"), "6")

    def test_campana_de_listado(self):
        c = a.campana_de_listado({
            "Codigo": "181087", "Nombre": "CONTACTO  CYC ANA PM - 04 DIC ", "DiaInicio": "2026-12-04",
            "DiaFinal": "2026-12-04", "HoraInicio": "07:00:00", "HoraFinal": "19:00:00", "Factor": "2",
            "NroPasadas": "3", "user": "Brayan.rodriguez", "Tipo": "Predictivo", "ColaDestino": "9065",
            "Estado": "3", "TipoMarcador": "Automatico", "NroPasadasInicial": "4"})
        self.assertEqual(c["id"], "181087")
        self.assertEqual(c["nombre"], "CONTACTO CYC ANA PM - 04 DIC")
        self.assertEqual(c["lineas"], 2)
        self.assertEqual(c["estado"], "En ejecución")
        self.assertEqual(c["horario"], "07:00 - 19:00")
        self.assertEqual(c["reintentos"], [3, 4])
        self.assertEqual((c["cola"], c["creador"], c["tipo"]), ("9065", "Brayan.rodriguez", "Predictivo"))

    def test_registro_de_api(self):
        r = a.registro_de_api({"CodCliente": 5, "NombreCliente": "", "Telefono1": "3116562472", "Telefono2": "",
                               "status": 93, "user": "", "ContadorLlamadas": 2, "Info1": "0036e00004HfqpwAAB",
                               "Telefono3": None, "FechaMod": "2026-12-04 07:33:22"})
        self.assertEqual(r["CodCliente"], "5")
        self.assertEqual(r["Teléfono"], "3116562472")
        self.assertEqual(r["Estado"], "Efectiva Audio 1")
        self.assertEqual(r["Estado código"], 93)
        self.assertEqual(r["Info 1"], "0036e00004HfqpwAAB")
        self.assertEqual(r["# Llamadas"], "2")
        self.assertEqual(r["Telefono 3"], "")
        self.assertEqual(r["Info 10"], "")

    def test_estado_de_respuesta(self):
        e = a.estado_de_respuesta({"status": 1, "id_campa": "181125", "LlamadasSimultaneas": "1",
                                   "estado": "Terminada", "TiempoRing": "25",
                                   "estadosmarcacion": {"Marcados": 2, "Pendientes": 0, "TotalBase": 6, "Porcentaje": 100}})
        self.assertEqual((e["lineas"], e["estado"], e["total"], e["pendientes"]), (1, "Terminada", 6, 0))


class Llamadas(unittest.TestCase):

    def test_telefonos_pagina_y_sin_repetidos(self):
        paginas = {1: [{"CodCliente": i, "Telefono1": f"30000000{i:02d}", "status": 11} for i in range(1, 4)],
                   2: [{"CodCliente": 3, "Telefono1": "3000000003", "status": 11},     # se movió de página
                       {"CodCliente": 4, "Telefono1": "3000000004", "status": 93}]}
        pedidos = []

        def falso(pagina, params, cfg=None, timeout=None):
            pedidos.append(dict(params))
            return {"status": 1, "total": 5, "pagina": params["pagina"], "limite_pagina": 3,
                    "data": paginas.get(params["pagina"], [])}

        with mock.patch.object(a, "_consultar", side_effect=falso):
            regs = a.telefonos("181087", cfg=CFG)
        self.assertEqual([r["CodCliente"] for r in regs], ["1", "2", "3", "4"])
        self.assertEqual([p["pagina"] for p in pedidos], [1, 2])
        self.assertNotIn("status", pedidos[0])

    def test_telefonos_por_codigo(self):
        pedidos = []

        def falso(pagina, params, cfg=None, timeout=None):
            pedidos.append(params.get("status"))
            return {"status": 1, "total": 1, "limite_pagina": 2000,
                    "data": [{"CodCliente": params["status"], "Telefono1": "3001112233", "status": params["status"]}]}

        with mock.patch.object(a, "_consultar", side_effect=falso):
            regs = a.telefonos("181087", status=[93, 92], cfg=CFG)
        self.assertEqual(pedidos, [93, 92])
        self.assertEqual([r["Estado"] for r in regs], ["Efectiva Audio 1", "Cola Opcion (Marco 1)"])

    def test_telefonos_error(self):
        with mock.patch.object(a, "_consultar", return_value={"status": 0, "msg": "Table doesn't exist"}):
            with self.assertRaises(a.EstaqApiError):
                a.telefonos("181087", cfg=CFG)

    def test_estado_campana_no_encontrada(self):
        with mock.patch.object(a, "_consultar", return_value={"status": 0, "msg": "Campanna no encontrada"}):
            self.assertIsNone(a.estado_campana("999", cfg=CFG))
        with mock.patch.object(a, "_consultar", return_value={"status": 0, "msg": "otro error"}):
            with self.assertRaises(a.EstaqApiError):
                a.estado_campana("999", cfg=CFG)

    def test_listado_sin_listado_es_error(self):
        with mock.patch.object(a, "_consultar", return_value={"status": 0, "msg": "Token error"}):
            with self.assertRaises(a.EstaqApiError):
                a.listado(cfg=CFG)

    def test_espera_429(self):
        texto = '{"status":0,"msg":"Demasiados intentos de autenticacion. Reintente en 28 segundos."}'
        self.assertEqual(a.espera_429(429, {"Retry-After": "9"}, texto), 10)
        self.assertEqual(a.espera_429(429, {}, texto), 29)
        self.assertIsNone(a.espera_429(429, {"Retry-After": "300"}, texto))
        self.assertIsNone(a.espera_429(200, {"Retry-After": "9"}, texto))

    def test_429_un_solo_reintento_con_token_en_la_url(self):
        class R:
            def __init__(self, status, texto, cabeceras=None):
                self.status_code, self.text, self.headers = status, texto, cabeceras or {}

            def json(self):
                import json
                return json.loads(self.text)

        limite = R(429, '{"status":0,"msg":"Demasiados intentos de autenticacion. Reintente en 1 segundos."}',
                   {"Retry-After": "0"})
        bien = R(200, '{"status":1,"id_campa":1,"cantidad_registros":1,"registros_creados":9,"msg":""}')
        llamadas = []

        def post(url, params=None, **kw):
            llamadas.append(params)
            return limite if len(llamadas) == 1 else bien

        with mock.patch.object(a.requests, "post", side_effect=post), mock.patch.object(a.time, "sleep") as dormir:
            r = a.agregar_registros("1", [{"id": "1", "telefono1": "3001112233"}], config=CFG)
        self.assertEqual(r["status"], 200)
        self.assertEqual(len(llamadas), 2)
        dormir.assert_called_once_with(1)
        self.assertEqual(llamadas[0]["token"], "x")
        # Dos 429 seguidos: no hay un tercer intento
        llamadas.clear()
        with mock.patch.object(a.requests, "post", side_effect=lambda url, params=None, **kw: llamadas.append(1) or limite), \
                mock.patch.object(a.time, "sleep"):
            r = a.agregar_registros("1", [{"id": "1", "telefono1": "3001112233"}], config=CFG)
        self.assertEqual((r["status"], len(llamadas)), (429, 2))

    def test_sin_credenciales(self):
        with self.assertRaises(a.EstaqApiError):
            a._consultar("Campanna_Listado.php", {"JSON": 1}, {"base_url": "x", "cliente": "", "token": ""})


if __name__ == "__main__":
    unittest.main()
