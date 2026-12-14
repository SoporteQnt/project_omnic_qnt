import unittest

import bitacora_sheets as bs


class TestBitacoraSheets(unittest.TestCase):
    def test_tipo(self):
        self.assertEqual(bs.tipo_de("ColaOpcion", "PRUEBAS TRIPLE VIA", False), "Triple vía")
        self.assertEqual(bs.tipo_de("ColaOpcion", "DOBLE VIA MANTO", True), "Doble vía")
        self.assertEqual(bs.tipo_de("ColaOpcion", "IVR LOCALIZADO", True), "Triple vía")
        self.assertEqual(bs.tipo_de("Cola", "X", False), "Doble vía")
        self.assertEqual(bs.tipo_de("Predictivo", "X", False), "Predictivo")

    def test_fusionar_no_pisa_manuales(self):
        enc = bs.ENCABEZADOS
        fila = [""] * len(enc)
        fila[enc.index("Fecha")], fila[enc.index("ID EstaQ")] = "2026-12-14", "1"
        fila[enc.index("Cargados")] = 10
        fila[enc.index("Decisión")] = "repetir"
        act, nuevas = bs.fusionar([enc, fila], [
            {"Fecha": "2026-12-14", "ID EstaQ": "1", "Cargados": 20, "Positivos": 4},
            {"Fecha": "2026-12-14", "ID EstaQ": "2", "Cargados": 7}])
        self.assertEqual(len(act), 1)
        n, v = act[0]
        self.assertEqual(n, 2)
        self.assertEqual(v[enc.index("Cargados")], 20)
        self.assertEqual(v[enc.index("Decisión")], "repetir")
        self.assertEqual(len(nuevas), 1)


if __name__ == "__main__":
    unittest.main()
