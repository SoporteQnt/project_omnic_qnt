"""Pruebas del Seguimiento diario QNT (reglas puras, sin BigQuery ni correo)."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import seguimiento_diario as sd

FESTIVOS = {date(2026, 12, 8), date(2026, 12, 25), date(2027, 1, 1), date(2026, 11, 2), date(2026, 11, 16)}


def habiles(mes: str) -> list:
    """Lunes a sábado sin festivos (los de la lista)."""
    a, m = int(mes[:4]), int(mes[5:])
    d, salida = date(a, m, 1), []
    while d.month == m:
        if d.weekday() != 6 and d not in FESTIVOS:
            salida.append(d)
        d += timedelta(days=1)
    return salida


class Corte(unittest.TestCase):
    def test_lunes_trae_el_sabado(self):
        self.assertEqual(sd.corte_de(date(2026, 12, 21), habiles), date(2026, 12, 19))

    def test_martes_trae_el_lunes(self):
        self.assertEqual(sd.corte_de(date(2026, 12, 22), habiles), date(2026, 12, 21))

    def test_despues_de_festivo_trae_el_habil_anterior(self):
        self.assertEqual(sd.corte_de(date(2026, 12, 26), habiles), date(2026, 12, 24))

    def test_cambio_de_mes(self):
        self.assertEqual(sd.corte_de(date(2027, 1, 2), habiles), date(2026, 12, 31))


class MismosDiasFaltantes(unittest.TestCase):
    def test_19_de_diciembre_contra_nov_y_sep(self):
        dic = habiles("2026-12")
        k = dic.index(date(2026, 12, 19)) + 1
        restantes = len(dic) - k
        self.assertEqual(restantes, 9)
        self.assertEqual(sd.punto_equivalente(habiles("2026-11"), restantes)[1], date(2026, 11, 19))
        self.assertEqual(sd.punto_equivalente(habiles("2026-09"), restantes)[1], date(2026, 9, 19))

    def test_sin_punto_si_faltan_mas_dias_que_los_del_mes(self):
        self.assertEqual(sd.punto_equivalente(habiles("2026-11"), 40), (None, None))


class MejorMes(unittest.TestCase):
    CIERRES = {"2026-06": 1817, "2026-07": 1714, "2026-08": 1664, "2026-09": 1898, "2026-10": 1570,
               "2026-11": 1415, "2026-03": 2423}

    def test_mayor_recaudo_de_los_6_cerrados_anteriores(self):
        self.assertEqual(sd.mejor_mes("2026-12", self.CIERRES), "2026-09")   # marzo queda fuera de la ventana

    def test_sin_datos(self):
        self.assertIsNone(sd.mejor_mes("2027-01", {}))
        self.assertIsNone(sd.mejor_mes("2026-03", self.CIERRES))   # ninguno de oct-2025 a feb-2026

    def test_mes_menos_cruza_el_anio(self):
        self.assertEqual(sd._mes_menos("2027-01", 1), "2026-12")
        self.assertEqual(sd._mes_menos("2027-02", 6), "2026-08")


class Formato(unittest.TestCase):
    def test_millones_y_miles(self):
        self.assertEqual(sd.millones(695_876_438), "696M")
        self.assertEqual(sd.millones(None), "—")
        self.assertEqual(sd.miles(10599), "10.599")
        self.assertEqual(sd.valor_celda("recaudo_acum", 1_447_083_487), "1447M")
        self.assertEqual(sd.valor_celda("contacto", 8748), "8.748")

    def _r(self):
        cols = []
        for clave, mes, f in (("actual", "2026-12", date(2026, 12, 19)), ("anterior", "2026-11", date(2026, 11, 19)),
                              ("mejor", "2026-09", date(2026, 9, 19))):
            cols.append({"clave": clave, "mes": mes, "k": 1, "fecha": f, "datos": {
                "localizados": 597, "contacto": 10599, "venta_mes": 1.447e9, "venta_dia": 2.9e7,
                "recaudo_dia": 1.1e7, "recaudo_acum": 6.96e8, "gacs_n": 146, "gacs_v": 7.66e7,
                "programa_n": 227, "programa_v": 6.04e7}})
        return {"hoy": date(2026, 12, 21), "corte": date(2026, 12, 19), "mes": "2026-12", "restantes": 9,
                "columnas": cols, "avisos": [], "generado": "2026-12-21 07:30"}

    def test_titulos_como_el_excel_manual(self):
        t = sd.titulos(self._r())
        self.assertEqual(t["c1"], ("Diciembre", "Mes Anterior Nov", "Mejor mes, Sep"))
        self.assertEqual(t["c2"], ("Dic", "Mes Ant (Nov)", "Mejor Mes, Sep"))

    def test_mes_sin_dato(self):
        r = self._r()
        r["columnas"][2].update(mes=None, fecha=None, datos={})
        self.assertEqual(sd.cuadro2(r)[0][1][2], "—")
        self.assertIn("sin dato", sd.titulos(r)["c2"][2])

    def test_excel_y_html_se_arman(self):
        r = self._r()
        self.assertTrue(sd.armar_excel(r).startswith(b"PK"))
        html = sd.documento_html(r)
        self.assertIn("Seguimiento diario QNT", html)
        self.assertIn("77M*", html)


class Programacion(unittest.TestCase):
    CFG = {"seguimiento_diario": {"activo": True, "para": ["a@x.co"]}, "gmail": {"usuario": "u@x.co", "clave_app": "c"}}

    def test_config_por_defecto_lunes_a_sabado_730(self):
        c = sd.leer_config(self.CFG)
        self.assertEqual((c["dias"], c["hora"], c["minuto"]), ([0, 1, 2, 3, 4, 5], 7, 30))
        self.assertEqual(c["usuario"], "u@x.co")

    def test_inactivo_por_defecto(self):
        self.assertFalse(sd.leer_config({})["activo"])

    def _correr(self, ahora, estado_ruta):
        with mock.patch("contacto.dias_habiles", habiles), \
             mock.patch.object(sd, "enviar", return_value={"corte": "2026-12-19", "recaudo_acum": 6.96e8,
                                                           "destinatarios": 1}) as env:
            msg = sd.corrida_programada(lambda: None, self.CFG, ahora, estado_ruta)
        return msg, env

    def test_envia_una_sola_vez_al_dia(self):
        with tempfile.TemporaryDirectory() as d:
            ruta = os.path.join(d, "estado.json")
            msg, env = self._correr(datetime(2026, 12, 21, 7, 30), ruta)
            self.assertIn("Seguimiento diario", msg)
            self.assertEqual(env.call_count, 1)
            msg2, env2 = self._correr(datetime(2026, 12, 21, 7, 40), ruta)
            self.assertIsNone(msg2)
            env2.assert_not_called()

    def test_no_antes_de_las_730_ni_en_festivo_ni_domingo(self):
        with tempfile.TemporaryDirectory() as d:
            ruta = os.path.join(d, "estado.json")
            for ahora in (datetime(2026, 12, 21, 7, 20), datetime(2026, 12, 25, 8, 0), datetime(2026, 12, 20, 8, 0)):
                msg, env = self._correr(ahora, ruta)
                self.assertIsNone(msg)
                env.assert_not_called()


if __name__ == "__main__":
    unittest.main()
