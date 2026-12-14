"""Pruebas de intensidad_venta (cálculo puro, sin BigQuery)."""
import unittest
from datetime import date

import intensidad_venta as iv


def fila(g, o, b, clientes, acuerdos):
    return {"g": g, "o": o, "b": b, "clientes": clientes, "acuerdos": acuerdos}


# Referencia: 100 acuerdos repartidos en barridos 1, 4, 8 y 12 (25 cada uno) y no cerrados.
REF = [fila("DIGITAL", "D1", 1, 25, 25), fila("DIGITAL", "D1", 4, 25, 25), fila("DIGITAL", "D1", 8, 25, 25),
       fila("DIGITAL", "D1", 12, 25, 25), fila("DIGITAL", "D1", 20, 400, 0), fila("RBK", "R1", 5, 50, 5)]
ACT = [fila("DIGITAL", "D1", 2, 10, 1), fila("DIGITAL", "D1", 9, 6, 0), fila("DIGITAL", "D1", 30, 4, 0)]


class Cuartiles(unittest.TestCase):
    def test_cuartiles_de_barridos_al_acuerdo(self):
        r = iv.analizar(REF, ACT, "DIGITAL")
        self.assertEqual([(x["q"], x["desde"], x["hasta"]) for x in r["cuartiles"]],
                         [(1, 1, 1), (2, 2, 4), (3, 5, 8), (4, 9, 12)])
        self.assertEqual(r["meta"], 5)  # inicio del Q3
        # En juego al entrar al Q2 (2 barridos): todos menos los que cerraron con 1.
        q2 = r["cuartiles"][1]
        self.assertEqual(q2["en_juego"], 475)
        self.assertAlmostEqual(q2["tasa"], 25 / 475)

    def test_mes_en_curso_con_cortes_de_referencia(self):
        r = iv.analizar(REF, ACT, "DIGITAL")
        act = {x["q"]: x for x in r["actual_cuartiles"]}
        self.assertEqual(act[2]["sin_acuerdo"], 9)  # 2 barridos
        self.assertEqual(act[2]["con_acuerdo"], 1)
        self.assertEqual(act[2]["faltan"], 9 * 3)
        self.assertTrue(act[2]["por_debajo"])
        self.assertEqual(act[4]["sin_acuerdo"], 10)  # 9 y 30 (fuera de rango → último)
        self.assertEqual(r["debajo_meta"], 9)
        # De 2 a 4 barridos cerraron 25 de 475 en juego.
        self.assertAlmostEqual(r["esperados"], 9 * 25 / 475)

    def test_filtro_por_operacion(self):
        r = iv.analizar(REF, ACT, "RBK")
        self.assertEqual(r["referencia"]["acuerdos"], 5)
        self.assertIsNone(r["meta"])  # pocos acuerdos: sin meta
        self.assertEqual(r["actual"]["clientes"], 0)

    def test_cuartil_de(self):
        rangos = [(1, 1, 3), (2, 4, 6)]
        self.assertEqual(iv.cuartil_de(rangos, 0), 1)
        self.assertEqual(iv.cuartil_de(rangos, 5), 2)
        self.assertEqual(iv.cuartil_de(rangos, 50), 2)
        self.assertIsNone(iv.cuartil_de([], 5))

    def test_techo(self):
        curva = [{"desde": 1, "en_juego": 100, "tasa": .04}, {"desde": 5, "en_juego": 100, "tasa": .03},
                 {"desde": 10, "en_juego": 100, "tasa": .015}]
        self.assertEqual(iv.techo(curva), 10)
        self.assertIsNone(iv.techo(curva[:2]))

    def test_por_operador_ordenado(self):
        ops = iv.por_operador(REF, ACT)
        self.assertEqual(ops[0]["operador"], "D1")
        self.assertEqual({o["operador"] for o in ops}, {"D1", "R1"})

    def test_sql_detalle_filtra_y_escapa(self):
        sql = iv.sql_detalle("`t`", None, "2026-12", date(2026, 12, 12), "DIGITAL", "O'X", 2, 4)
        self.assertIn("NOT acuerdo", sql)
        self.assertIn("operador = 'O\\'X'", sql)
        self.assertIn("barridos >= 2", sql)
        self.assertIn("Contacto_Foto_Diaria", sql)
        self.assertIn("Clientes_Fallecidos", sql)

    def test_excel(self):
        r = iv.analizar(REF, ACT, "DIGITAL")
        filas = [{"Contacto__c": "A", "Name": "X", "operador": "D1", "grupo": "DIGITAL", "barridos": 2}]
        contenido = iv.excel(filas, r, "2")
        self.assertTrue(contenido.startswith(b"PK"))


if __name__ == "__main__":
    unittest.main()
