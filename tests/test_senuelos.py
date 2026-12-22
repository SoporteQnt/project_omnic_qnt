"""
Señuelos: una sola lista "senuelos" en config.json para SMS (Infobip y Raptor),
EstaQ y email; las claves viejas solo si no hay lista general. Sin red ni config real.

    python -m unittest tests.test_senuelos -v
"""
import json
import os
import tempfile
import unittest
from unittest import mock

import senuelos
from services import email_service, estaq_service, sms_service

GENERAL = [
    {"nombre": "Ana", "telefono": "300 111 1111", "email": "Ana@QNT.com.co"},
    {"nombre": "Luis", "telefono": "3002222222", "canales": ["estaq"]},
    {"nombre": "Eva", "email": "eva@qnt.com.co", "canales": ["email", "sms"]},
]
VIEJO = {
    "infobip": {"numeros_control": [{"telefono": "3009999999", "nombre": "Viejo SMS"}]},
    "estaq": {"senuelos": [{"telefono": "3008888888", "nombre": "Viejo EstaQ"}]},
    "email": {"senuelos": [{"email": "viejo@qnt.com.co", "nombre": "Viejo"}]},
}


class ListaGeneral(unittest.TestCase):
    def setUp(self):
        self.config = {"senuelos": GENERAL, **VIEJO}

    def test_sms_toma_la_general_y_respeta_canales(self):
        r = sms_service.numeros_control(self.config["infobip"], self.config)
        self.assertEqual(r, [{"telefono": "573001111111", "nombre": "Ana"}])  # Luis solo estaq, Eva sin teléfono

    def test_estaq_toma_la_general(self):
        r = estaq_service.senuelos_estaq(self.config)
        self.assertEqual([s["telefono"] for s in r], ["3001111111", "3002222222"])

    def test_email_toma_la_general(self):
        r = email_service.senuelos_email(self.config["email"], self.config)
        self.assertEqual([s["email"] for s in r], ["ana@qnt.com.co", "eva@qnt.com.co"])

    def test_con_general_sin_nadie_del_canal_no_vuelve_a_la_vieja(self):
        config = {"senuelos": [{"nombre": "Luis", "telefono": "3002222222", "canales": ["estaq"]}], **VIEJO}
        self.assertEqual(sms_service.numeros_control(config["infobip"], config), [])
        self.assertEqual(email_service.senuelos_email(config["email"], config), [])

    def test_telefono_repetido_va_una_vez(self):
        config = {"senuelos": [{"telefono": "3001111111"}, {"telefono": "573001111111"}]}
        self.assertEqual(len(sms_service.numeros_control({}, config)), 1)
        self.assertEqual(len(estaq_service.senuelos_estaq(config)), 1)


ANDREA = {"nombre": "Andrea", "telefono": "3009990001", "contacto": "003PRUEBA000000001",
          "canales": ["estaq"], "operaciones": ["RECAUDO", "RBK", "DIGITAL"]}


class PorOperacion(unittest.TestCase):
    def setUp(self):
        self.config = {"senuelos": [ANDREA, {"nombre": "Todos", "telefono": "3001111111"}]}

    def telefonos(self, operaciones=(), nombre=""):
        return [s["telefono"] for s in estaq_service.senuelos_estaq(self.config, operaciones, nombre)]

    def test_operacion_de_la_base_manda(self):
        for op in ("RBK", "DIGITAL", "RECAUDO"):
            self.assertIn("3009990001", self.telefonos({op}), op)
        self.assertNotIn("3009990001", self.telefonos({"JURIDICO"}))
        self.assertIn("3009990001", self.telefonos({"JURIDICO", "RBK"}))  # base mezclada con una de ellas
        # la base dice JUD aunque el nombre diga RBK
        self.assertNotIn("3009990001", self.telefonos({"JURIDICO"}, "RBK PERD PRED"))

    def test_sin_operacion_en_la_base_mira_el_nombre(self):
        for nombre in ("RBK-PERD-PRED-1 - 21 DIC", "RBK2 SECOP PERD ANALITICA PM", "DIGITAL1 23-11-2026",
                       "DIG CAID MUDO", "RECAUDO SECOP LOC ANALITICA AM"):
            self.assertIn("3009990001", self.telefonos(nombre=nombre), nombre)
        for nombre in ("ESTRATEGIA JUD 1 A 10 MILLONES", "9-PERD-REC-MUDO", "MAN SECOP", ""):
            self.assertNotIn("3009990001", self.telefonos(nombre=nombre), nombre)

    def test_el_que_no_tiene_operaciones_va_a_todas(self):
        self.assertIn("3001111111", self.telefonos({"JURIDICO"}))
        self.assertIn("3001111111", self.telefonos())

    def test_sms_y_email_no_la_reciben(self):
        self.assertEqual([s["telefono"] for s in sms_service.numeros_control({}, self.config)], ["573001111111"])
        self.assertEqual(email_service.senuelos_email({}, self.config), [])

    def test_info1_lleva_su_contacto(self):
        destinos = ["Telefono 1", "Nombre del Cliente", estaq_service.DESTINO_CONTACTO]
        filas = [["1", "3002222222", "Cliente", "003C1"]]
        out, n = estaq_service.agregar_senuelos(filas, destinos, estaq_service.senuelos_estaq(self.config, {"RBK"}))
        self.assertEqual(n, 2)
        self.assertEqual(out[1], ["2", "3009990001", "Andrea", "003PRUEBA000000001"])
        self.assertEqual(out[2], ["3", "3001111111", "Todos", estaq_service.CONTACTO_SENUELO])


class SinListaGeneral(unittest.TestCase):
    def test_cada_canal_usa_su_clave_vieja(self):
        config = {"senuelos": [], **VIEJO}
        self.assertEqual(sms_service.numeros_control(config["infobip"], config)[0]["nombre"], "Viejo SMS")
        self.assertEqual(estaq_service.senuelos_estaq(config)[0]["nombre"], "Viejo EstaQ")
        self.assertEqual(email_service.senuelos_email(config["email"], config)[0]["email"], "viejo@qnt.com.co")

    def test_estaq_sin_clave_propia_usa_los_de_sms(self):
        config = {"infobip": VIEJO["infobip"]}
        self.assertEqual(estaq_service.senuelos_estaq(config)[0]["telefono"], "3009999999")


class LeeConfigJson(unittest.TestCase):
    def test_sin_config_completo_lee_el_archivo(self):
        with tempfile.TemporaryDirectory() as tmp:
            ruta = os.path.join(tmp, "config.json")
            with open(ruta, "w", encoding="utf-8") as fh:
                json.dump({"senuelos": [{"nombre": "Ana", "telefono": "3001111111"}]}, fh)
            with mock.patch.object(senuelos, "RUTA_CONFIG", ruta):
                r = sms_service.numeros_control({"numeros_control": VIEJO["infobip"]["numeros_control"]})
        self.assertEqual(r, [{"telefono": "573001111111", "nombre": "Ana"}])

    def test_config_que_no_existe_o_esta_danado(self):
        with tempfile.TemporaryDirectory() as tmp:
            ruta = os.path.join(tmp, "config.json")
            self.assertEqual(senuelos.leer_config(ruta), {})
            with open(ruta, "w", encoding="utf-8") as fh:
                fh.write("{no es json")
            self.assertEqual(senuelos.leer_config(ruta), {})


if __name__ == "__main__":
    unittest.main()
