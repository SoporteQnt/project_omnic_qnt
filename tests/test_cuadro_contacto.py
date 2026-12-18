"""Cuadro de metas de contacto por operación (contacto.cuadro_metas_contacto), con los
valores de la Hoja2 del Excel de Mauricio (diciembre 2026)."""
import unittest
from datetime import date

import contacto as ct

HIST = [  # mejores meses del Excel + otros meses más bajos
    {"m": "2026-01", "g": "JURIDICO", "v": 2059}, {"m": "2026-02", "g": "JURIDICO", "v": 1858},
    {"m": "2026-05", "g": "EXTERNOS", "v": 7406}, {"m": "2026-02", "g": "RECAUDO", "v": 1432},
    {"m": "2026-01", "g": "MANTENIMIENTO", "v": 2252}, {"m": "2026-01", "g": "RBK", "v": 5077},
    {"m": "2026-05", "g": "DIGITAL", "v": 5393}, {"m": "2026-12", "g": "DIGITAL", "v": 9999},
    {"m": "2026-01", "g": "OTROS", "v": 2572},
]
AGG = [
    {"f": "2026-12-18", "g": "RECAUDO", "t": "Contacto_Mes", "n": 47},
    {"f": "2026-12-18", "g": "RECAUDO", "t": "Recontacto_Mes", "n": 17},
    {"f": "2026-12-18", "g": "JURIDICO", "t": "Nuevo_Localizado", "n": 5},
    {"f": "2026-12-18", "g": "JURIDICO", "t": "Contacto_Mes", "n": 23},
    {"f": "2026-12-17", "g": "JURIDICO", "t": "Contacto_Mes", "n": 99},
]


class CuadroMetas(unittest.TestCase):
    def test_tramo1_como_el_excel(self):
        q = ct.cuadro_metas_contacto(HIST, AGG, "2026-12", date(2026, 12, 18))
        self.assertEqual(q["tramo1"]["dias"], 14)  # 3 al 19 sin el 8 ni domingos
        self.assertEqual(q["tramo"], 1)
        f = {x["grupo"]: x for x in q["filas"]}
        self.assertEqual(f["JURIDICO"]["mejor_mes"], "2026-01")
        self.assertAlmostEqual(f["JURIDICO"]["meta_hoy"], 110.30357142857143)
        self.assertEqual(f["JURIDICO"]["llevan"], 28)  # sin el día anterior
        self.assertEqual(f["RECAUDO"]["llevan"], 47)  # sin recontactos
        self.assertEqual(f["DIGITAL"]["contactos"], 5393)  # el mes en curso no cuenta
        self.assertEqual(q["total"]["contactos"], 23619)
        self.assertAlmostEqual(q["total"]["meta_hoy"], 1265.3035714285713)
        self.assertNotIn("OTROS", f)

    def test_tramo2_y_otro_mes(self):
        q = ct.cuadro_metas_contacto(HIST, [], "2026-12", date(2026, 12, 22))
        self.assertEqual(q["tramo"], 2)
        f = {x["grupo"]: x for x in q["filas"]}
        self.assertAlmostEqual(f["JURIDICO"]["meta_hoy"], 2059 * 0.25 / q["tramo2"]["dias"])
        self.assertIsNone(ct.cuadro_metas_contacto(HIST, [], "2026-11", date(2026, 12, 22)))


if __name__ == "__main__":
    unittest.main()
