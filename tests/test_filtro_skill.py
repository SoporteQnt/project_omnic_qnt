"""Pruebas del filtro por skill (filtro_skill.py), sin red: python -m unittest tests.test_filtro_skill -v"""
import unittest
from unittest import mock

import filtro_skill as fs

# El filtro está apagado por ahora (jtortiz 18/12/2026: OPERADORES_POR_SKILL = {}). Las pruebas ponen la regla de la
# 9028 solo mientras corren, para seguir probando la lógica del filtro para cuando se vuelva a prender.
REGLA_9028 = {"9028": ("MANTENIMIENTO-ESP-QNT", "MANTENIMIENTO-QNT-MORAS-ALTAS")}


def fila(cli, operador=None, **extra):
    f = {"Contacto__c": cli, "Telefono_1": "3001234567", **extra}
    if operador is not None:
        f["Operado_Por__c"] = operador
    return f


class FiltroSkillTest(unittest.TestCase):
    def setUp(self):
        regla = mock.patch.dict(fs.OPERADORES_POR_SKILL, REGLA_9028)
        regla.start()
        self.addCleanup(regla.stop)

    def test_skill_sin_regla_no_filtra(self):
        filas = [fila("a"), fila("b")]
        r = fs.aplicar(filas, "9020", {"a": "MANTENIMIENTO_DIGITAL"})
        self.assertFalse(r["aplica"])
        self.assertEqual(r["filas"], filas)
        self.assertEqual(fs.texto(r, "9020"), "")

    def test_9028_solo_mantenimiento_de_siempre(self):
        operador_de = {"a": "MANTENIMIENTO-ESP-QNT", "b": "MANTENIMIENTO-QNT-MORAS-ALTAS",
                       "c": "MANTENIMIENTO_DIGITAL", "d": "MANTENIMIENTO-QNT", "e": "QNT_RBK_2"}
        r = fs.aplicar([fila(x) for x in "abcde"], "9028", operador_de)
        self.assertTrue(r["aplica"])
        self.assertEqual([f["Contacto__c"] for f in r["filas"]], ["a", "b"])
        self.assertEqual(r["quitados"], 3)
        self.assertEqual(r["por_operador"], {"MANTENIMIENTO_DIGITAL": 1, "MANTENIMIENTO-QNT": 1, "QNT_RBK_2": 1})

    def test_skill_con_espacios_o_numero(self):
        self.assertIsNotNone(fs.operadores_permitidos(" 9028 "))
        self.assertIsNotNone(fs.operadores_permitidos(9028))

    def test_operador_de_hoy_gana_sobre_la_base(self):
        # La consulta trae un operador viejo; manda el intradía de hoy.
        r = fs.aplicar([fila("a", "MANTENIMIENTO-ESP-QNT")], "9028", {"a": "MANTENIMIENTO_DIGITAL"})
        self.assertEqual(r["quitados"], 1)

    def test_sin_intradia_usa_la_base_y_si_no_sin_operador(self):
        r = fs.aplicar([fila("a", "mantenimiento-esp-qnt"), fila("b")], "9028", {})
        self.assertEqual([f["Contacto__c"] for f in r["filas"]], ["a"])
        self.assertEqual(r["por_operador"], {fs.SIN_OPERADOR: 1})

    def test_sin_contacto_ni_operador_cancela(self):
        with self.assertRaises(fs.ErrorFiltroSkill):
            fs.aplicar([{"Telefono_1": "3001234567"}], "9028", {})

    def test_solo_operador_en_la_base(self):
        r = fs.aplicar([{"Telefono_1": "3", "Operado_Por__c": "MANTENIMIENTO_DIGITAL"},
                        {"Telefono_1": "3", "Operado_Por__c": "MANTENIMIENTO-ESP-QNT"}], "9028", {})
        self.assertEqual(r["quitados"], 1)

    def test_es_valueerror(self):
        # Las rutas de carga y las programaciones ya cancelan con ValueError.
        self.assertTrue(issubclass(fs.ErrorFiltroSkill, ValueError))

    def test_texto(self):
        r = fs.aplicar([fila("c"), fila("c2"), fila("d")], "9028",
                       {"c": "MANTENIMIENTO_DIGITAL", "c2": "MANTENIMIENTO_DIGITAL", "d": "MANTENIMIENTO-QNT"})
        t = fs.texto(r, "9028")
        self.assertIn("3 quitados", t)
        self.assertIn("MANTENIMIENTO_DIGITAL 2", t)
        self.assertIn("MANTENIMIENTO-QNT 1", t)


if __name__ == "__main__":
    unittest.main()
