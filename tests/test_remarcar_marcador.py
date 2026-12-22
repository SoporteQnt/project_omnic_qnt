"""
Pruebas de remarcar_marcador.py (reciclar por estado y remarcar transferidos de ≤ 10 s) y de
estaq_api.reciclar, sin red ni BigQuery.

    python -m unittest tests.test_remarcar_marcador -v
"""
import json
import os
import sys
import unittest
from unittest import mock

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if RAIZ not in sys.path:
    sys.path.insert(0, RAIZ)

import remarcar_marcador as rm  # noqa: E402
from services import estaq_api as a  # noqa: E402

CFG = {"base_url": "https://estaq.invalid", "cliente": "prueba", "token": "x"}


def reg(contacto, tel, **extra):
    return {"Info 1": contacto, "Teléfono": tel, **extra}


def corto(contacto, tel, seg, contacto_hoy=False):
    return {"contacto": contacto, "telefono": tel, "seg": seg, "contacto_hoy": contacto_hoy}


class Estados(unittest.TestCase):
    def test_codigo_de_estado(self):
        self.assertEqual(rm.codigo_de_estado("Contestada sin Procesar"), 1)
        self.assertEqual(rm.codigo_de_estado("  contestada SIN procesar "), 1)
        self.assertEqual(rm.codigo_de_estado("Marcado no contestado"), 11)   # sin la coma
        self.assertEqual(rm.codigo_de_estado("Máquina Contestadora"), 80)    # con tilde
        self.assertIsNone(rm.codigo_de_estado("Predictivo - Contesto Agente"))
        self.assertIsNone(rm.codigo_de_estado("Desconectado"))

    def test_motivo_no_reciclar(self):
        self.assertIsNone(rm.motivo_no_reciclar(1, "En ejecución"))
        self.assertIsNone(rm.motivo_no_reciclar("11"))
        self.assertIn("no se recicla entero", rm.motivo_no_reciclar(91))
        self.assertIn("no se recicla", rm.motivo_no_reciclar(38))      # desconectado
        self.assertIn("no se recicla", rm.motivo_no_reciclar(0))       # no marcado
        self.assertEqual(rm.motivo_no_reciclar("x"), "Estado no válido.")
        self.assertIn("Terminada", rm.motivo_no_reciclar(1, "Terminada"))
        self.assertIn("Terminada por fecha", rm.motivo_campana_cerrada("Terminada por fecha"))
        self.assertIsNone(rm.motivo_campana_cerrada("Pausada"))


class Seleccion(unittest.TestCase):
    def test_solo_los_de_10_s_o_menos(self):
        registros = [reg("A", "3001110001"), reg("B", "3001110002"), reg("C", "3001110003"), reg("D", "3001110004")]
        cortos = [corto("A", "3001110001", 3), corto("B", "3001110002", 10), corto("C", "3001110003", 11)]
        sel = rm.seleccionar(registros, cortos, "100")
        self.assertEqual([r["Info 1"] for r in sel["registros"]], ["A", "B"])
        self.assertEqual(sel["transferidos"], 4)
        self.assertEqual(sel["sin_tiempo"], 1)          # D no está en BigQuery
        self.assertEqual(sel["quitados"], {})

    def test_tiempo_nulo_no_se_remarca(self):
        sel = rm.seleccionar([reg("A", "3001110001")], [corto("A", "3001110001", None)], "100")
        self.assertEqual((sel["registros"], sel["sin_tiempo"]), ([], 1))

    def test_senuelos_no_cuentan(self):
        sel = rm.seleccionar([reg("SENUELO", "3001110001"), reg("", "3001110002")],
                             [corto("SENUELO", "3001110001", 2)], "100")
        self.assertEqual((sel["registros"], sel["transferidos"]), ([], 0))

    def test_quitados_por_motivo(self):
        registros = [reg("A", "3001110001"), reg("A", "3001110009"), reg("B", "3001110002"),
                     reg("C", "3001110003"), reg("D", "3001110004"), reg("E", "3001110005"),
                     reg("F", "300111"), reg("G", "3001110007")]
        cortos = [corto("A", "3001110001", 2), corto("A", "3001110009", 2), corto("B", "3001110002", 2, True),
                  corto("C", "3001110003", 2), corto("D", "3001110004", 2), corto("E", "3001110005", 2),
                  corto("F", "300111", 2), corto("G", "3001110007", 2)]
        ya = {rm.clave("100", "G", "3001110007")}
        sel = rm.seleccionar(registros, cortos, "100", cartera={"D": "fallecido"}, acuerdos={"C"},
                             bloqueado=lambda t: t == "3001110005", ya=ya)
        self.assertEqual([r["Info 1"] for r in sel["registros"]], ["A"])
        self.assertEqual(sel["quitados"], {
            "cliente repetido": 1, "contacto efectivo hoy": 1, "acuerdo este mes": 1,
            "filtro de cartera: fallecido": 1, "teléfono en tutela o inválido": 2, "ya remarcado hoy": 1})

    def test_telefono_con_prefijo(self):
        sel = rm.seleccionar([reg("A", "573001110001")], [corto("A", "3001110001", 4)], "100")
        self.assertEqual(len(sel["registros"]), 1)

    def test_clave_no_guarda_el_dato(self):
        k = rm.clave("100", " A ", "57 300-111-0001")
        self.assertEqual(k, rm.clave("100", "A", "3001110001"))
        self.assertNotEqual(k, rm.clave("101", "A", "3001110001"))
        self.assertEqual(len(k), 32)
        self.assertNotIn("3001110001", k)

    def test_texto_quitados(self):
        self.assertEqual(rm.texto_quitados({}), "ninguno")
        self.assertEqual(rm.texto_quitados({"a": 1, "b": 3}), "3 b, 1 a")


class ArmarData(unittest.TestCase):
    def test_campos_y_telefonos_extra(self):
        r = reg("003A", "3001110001", **{"Info 2": "dir", "Info 4": "123", "Adminfo": "tok",
                                         "Telefono 2": "3001110002", "Telefono 3": "3001110003", "Telefono 4": "12"})
        data = rm.armar_data([r, reg("003B", "3001110004")], 500, bloqueado=lambda t: t == "3001110003")
        self.assertEqual(data[0], {"id": "500", "telefono1": "3001110001", "nombre": "003A", "consdirec": "dir",
                                   "oblig": rm.OBLIG_REMARCADO, "identidad": "123", "token_url_adminfo": "tok",
                                   "telefono2": "3001110002"})
        self.assertEqual(data[1]["id"], "501")
        self.assertEqual(data[1]["token_url_adminfo"], "003B")   # sin Adminfo: el Contacto__c


class Reciclar(unittest.TestCase):
    class R:
        def __init__(self, status, cuerpo):
            self.status_code, self.text, self.headers = status, json.dumps(cuerpo), {}

        def json(self):
            return json.loads(self.text)

    def test_reciclar_ok(self):
        llamadas = []

        def post(url, params=None, **kw):
            llamadas.append((url, params))
            return self.R(200, {"status": 1, "id_campa": 100, "estado": 1, "registros_afectados": 37, "msg": ""})

        with mock.patch.object(a.requests, "post", side_effect=post):
            n = a.reciclar("#100", 1, nro_veces=3, config=CFG)
        self.assertEqual(n, 37)
        self.assertEqual(len(llamadas), 1)
        url, params = llamadas[0]
        self.assertTrue(url.endswith("/Solati_MarcadorReciclar.php"))
        self.assertEqual((params["idcamp"], params["estado"], params["nroVeces"], params["estaqueue"]), ("100", 1, 3, 1))
        self.assertEqual(params["token"], "x")

    def test_reciclar_error_no_reintenta(self):
        llamadas = []

        def post(url, params=None, **kw):
            llamadas.append(1)
            return self.R(200, {"status": 0, "msg": "Campanna no encontrada"})

        with mock.patch.object(a.requests, "post", side_effect=post):
            with self.assertRaises(a.EstaqApiError) as e:
                a.reciclar("100", 1, config=CFG)
        self.assertEqual(len(llamadas), 1)
        self.assertIn("no recicló", str(e.exception))

    def test_reciclar_sin_campana(self):
        with self.assertRaises(a.EstaqApiError):
            a.reciclar("", 1, config=CFG)


class ReciclajeAutomatico(unittest.TestCase):
    HOY = "2026-12-21"

    def camp(self, nombre, estado="En ejecución", tipo="Predictivo", inicio=HOY):
        return {"id": "1", "nombre": nombre, "estado": estado, "tipo": tipo, "inicio": inicio}

    def test_solo_cobro_en_ejecucion_de_hoy(self):
        lista = [
            self.camp("COBRO- PREDICTIVO 1 - 21 DIC"),
            self.camp("CONTACTO SATELITE COBR ANA PM - 21 DIC"),
            self.camp("IVR MUDO cobro PM", tipo="Audio"),
            self.camp("COBRO PAUSADA", estado="Pausada"),
            self.camp("COBRO TERMINADA", estado="Terminada"),
            self.camp("OMNIC CONT COBRO ANALI - 17 DIC", inicio="2026-12-17"),
            self.camp("QNT COBRO LOGUEOS", tipo="Agente"),
            self.camp("RBK ILOC PM . 21 DIC"),
        ]
        nombres = [c["nombre"] for c in rm.campanas_auto(lista, self.HOY)]
        self.assertEqual(nombres, ["COBRO- PREDICTIVO 1 - 21 DIC", "CONTACTO SATELITE COBR ANA PM - 21 DIC",
                                   "IVR MUDO cobro PM"])

    def test_estados_permitidos_y_con_tope(self):
        for e in rm.ESTADOS_AUTO:
            self.assertIsNone(rm.motivo_no_reciclar(e))
        self.assertEqual(set(rm.ESTADOS_AUTO), {1, 94})
        self.assertNotIn(rm.ESTADO_AGENTE, rm.ESTADOS_AUTO)
        self.assertTrue(1 <= rm.NRO_VECES_AUTO <= 50)


if __name__ == "__main__":
    unittest.main()
