"""Pruebas de canales_estaq.py (sin EstaQ)."""
import unittest
from datetime import datetime

import canales_estaq as ce

HIST = [{"contexto": "TODO", "maximo": 440, "promedio": 300.0, "chartData": [
    {"x": "2026-12-14 08:58:00", "y": 400}, {"x": "2026-12-14 08:59:00", "y": 431},
    {"x": "2026-12-14 09:00:00", "y": 440}, {"x": "2026-12-14 09:01:00", "y": 200}]}]
RT = {"general": [{"canal": "A", "total": 300}, {"canal": "B", "total": 5}],
      "campaigns": [{"campaign": "X", "ring": 1, "up": 2, "total": 3}, {"campaign": "Y", "ring": 5, "up": 5, "total": 10}]}


class TestCanales(unittest.TestCase):
    def test_por_hora(self):
        h = ce.por_hora(HIST[0]["chartData"])
        self.assertEqual([x["hora"] for x in h], ["08:00", "09:00"])
        self.assertEqual((h[0]["maximo"], h[0]["minuto_max"], h[0]["promedio"]), (431, "08:59", 415.5))

    def test_alerta_con_el_mayor_entre_instante_y_minuto(self):
        d = ce.armar(HIST, RT, 430, datetime(2026, 12, 14, 9, 1))
        self.assertEqual((d["instante"], d["actual"], d["alerta"]), (305, 305, False))
        self.assertEqual((d["minutos_sobre_umbral"], d["primer_sobre_umbral"]), (2, "08:59"))
        self.assertEqual(d["campanas"][0]["campaign"], "Y")
        rt = {"general": [{"canal": "A", "total": 430}]}
        self.assertTrue(ce.armar(HIST, rt, 430, datetime.now())["alerta"])

    def test_leer_avisa_una_vez(self):
        ce._estado.update(leido=0.0, datos=None, error=None, ultima_alerta=0.0)
        avisos = []
        rt = {"general": [{"canal": "A", "total": 450}]}
        d = ce.leer(430, datetime.now(), leer_fn=lambda dia: (HIST, rt), avisar=avisos.append)
        self.assertTrue(d["alerta"])
        ce.leer(430, datetime.now(), forzar=True, leer_fn=lambda dia: (HIST, rt), avisar=avisos.append)
        self.assertEqual(len(avisos), 1)

    def test_config(self):
        self.assertEqual(ce.leer_config({}), {"activo": False, "umbral": 430})


if __name__ == "__main__":
    unittest.main()
