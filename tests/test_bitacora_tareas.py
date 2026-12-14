"""Pruebas de bitacora_tareas.py (reglas puras, sin BigQuery)."""
import json
import unittest

import bitacora_tareas as bt


class TestBitacoraTareas(unittest.TestCase):
    def test_id_de_texto(self):
        self.assertEqual(bt.id_de_texto("SAT RBK 14-12 (EstaQ 176411)"), "176411")
        self.assertEqual(bt.id_de_texto("estaq: 176502 cargada"), "176502")
        self.assertEqual(bt.id_de_texto("sin campaña"), "")

    def test_diseno_terminator_usa_su_descripcion(self):
        pedido = {"terminator": True, "descripcion": [{"n": 1, "nombre": "Venta", "quienes": "contactados sin acuerdo",
                                                       "orden": "mayor saldo primero"}]}
        d = bt.diseno_ciclo({"origen": "terminator", "nombre": "Venta RBK", "canal": "predictivo", "registros": 2000,
                             "pedido": json.dumps(pedido)})
        self.assertEqual(d["origen"], "terminator")
        self.assertEqual(d["descripcion"], ["Venta · contactados sin acuerdo · mayor saldo primero"])
        self.assertIn("2.000 registros", d["diseno"])

    def test_diseno_ciclo_sin_pedido(self):
        d = bt.diseno_ciclo({"origen": "propuesta", "etapas": "venta", "estrategia": "pred1", "pedido": "no-json"})
        self.assertEqual(d["origen"], "ciclo")
        self.assertEqual(d["descripcion"], ["pred1"])

    def test_la_ficha_manda_y_guarda_lo_automatico(self):
        auto = bt.diseno_programacion({"nombre": "IVR diario", "tipo": "Audio", "consulta": "SELECT 1"})
        d = bt.elegir_diseno({"objetivo": "Localizar", "diseno": "Audio 10k", "descripcion": "a\n\nb"}, auto)
        self.assertEqual(d["origen"], "ficha")
        self.assertEqual(d["descripcion"], ["a", "b"])
        self.assertIs(d["automatico"], auto)
        self.assertEqual(bt.elegir_diseno({"objetivo": ""}, auto)["origen"], "programacion")
        self.assertEqual(bt.elegir_diseno(None, None)["origen"], "sin_diseno")

    def test_por_campana_suma_dias_y_base_una_vez(self):
        filas = [{"campana": 1, "fecha_corte": "2026-12-02", "nombre": "X", "base": 100, "toma": 50, "contactos": 10,
                  "cierre": 2}, {"campana": 1, "fecha_corte": "2026-12-01", "nombre": "X", "base": 100, "toma": 30,
                                 "contactos": 5, "cierre": 1}]
        c, = bt.por_campana(filas)
        self.assertEqual((c["base"], c["toma"], c["contactos"], c["cierre"]), (100, 80, 15, 3))
        self.assertEqual((c["desde"], c["hasta"]), ("2026-12-01", "2026-12-02"))
        self.assertEqual(c["pct_contacto_base"], 15.0)
        self.assertEqual(c["pct_acuerdo_contacto"], 20.0)

    def test_limpiar_ficha(self):
        self.assertEqual(bt.limpiar_ficha({"objetivo": "  x ", "otro": 1, "diseno": None}),
                         {"objetivo": "x", "diseno": "", "descripcion": ""})


if __name__ == "__main__":
    unittest.main()
