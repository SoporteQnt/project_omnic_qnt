"""Reglas del reporte diario de acuerdos (reporte_acuerdos.py): cuota inicial en 0 → valor total,
tabla por operador, el Excel con su tabla dinámica, cuándo toca enviar y el control de intentos.
Sin red: BigQuery y Gmail son objetos de mentira.

python -m unittest tests.test_reporte_acuerdos -v
"""
import os
import tempfile
import unittest
from datetime import date, datetime
from io import BytesIO
from unittest import mock

import pandas as pd

import reporte_acuerdos as ra

CFG = {"reporte_acuerdos": {"activo": True, "para": ["a@qnt.com.co"], "usuario": "yo@qnt.com.co",
                            "clave_app": "abcd efgh"}}


def acuerdos():
    return pd.DataFrame({
        "Id": ["a1", "a2", "a3", "a4", "a5"],
        "Operado_Por__c": ["QNT_JUD", "AyS", "QNT_JUD", None, "AVALOGIC"],
        "Vr_Total_Acuerdo__c": [1000.0, 500.0, 300.0, 200.0, 900.0],
        "Vr_Cuota_Inicial": [0.0, 100.0, None, 0.0, 50.0],
        "Fecha_Acuerdo_de_Pago__c": ["2026-12-09", "2026-12-09", "2026-12-09", "2026-12-09", "2026-12-04"],
        "Judicializado__c": pd.array([True, False, None, False, True], dtype="boolean"),
        "Hora": pd.array([8, 9, None, 10, 11], dtype="Int64"),
    })


class FakeCliente:
    def __init__(self, df):
        self.df, self.parametros = df, None

    def query(self, sql, job_config=None):
        self.parametros = job_config.query_parameters
        df = self.df
        return mock.Mock(to_dataframe=lambda **k: df.copy())


class TestReglas(unittest.TestCase):
    def test_cuota_cero_o_vacia_toma_el_total(self):
        df = acuerdos()
        cambiadas = ra.corregir_cuota_inicial(df)
        self.assertEqual(df["Vr_Cuota_Inicial"].tolist(), [1000.0, 100.0, 300.0, 200.0, 50.0])
        self.assertEqual(cambiadas.tolist(), [True, False, True, True, False])

    def test_resumen_por_operador_en_orden_de_excel(self):
        df = acuerdos()
        ra.corregir_cuota_inicial(df)
        filas = ra.resumen_operadores(df[ra.del_dia(df, date(2026, 12, 9))])
        self.assertEqual([(f["operador"], f["acuerdos"], f["cuota"]) for f in filas],
                         [("AyS", 1, 100.0), ("QNT_JUD", 2, 1300.0), (None, 1, 200.0)])

    def test_correo_trae_el_dia_y_el_mes_por_operador(self):
        d = ra.calcular(FakeCliente(acuerdos()), date(2026, 12, 9))
        self.assertEqual([(f["operador"], f["acuerdos"], f["acuerdos_mes"], f["cuota_mes"]) for f in d["filas_correo"]],
                         [("AVALOGIC", 0, 1, 50.0), ("AyS", 1, 1, 100.0), ("QNT_JUD", 2, 2, 1300.0), (None, 1, 1, 200.0)])
        self.assertEqual((d["mes_acuerdos"], d["mes_cuota"]), (5, 1650.0))
        self.assertEqual(d["promedio_otros_dias"], 1.0)   # un solo día antes (04/12) con 1 acuerdo
        self.assertEqual(ra.asunto(d), "Acuerdos del miércoles 09/12/2026 por operador: 4 acuerdos · $1.600 de cuota inicial")
        self.assertIn("300 % más que el promedio diario", ra.texto(d))

    def test_asunto_sin_acuerdos(self):
        d = ra.calcular(FakeCliente(acuerdos()), date(2026, 12, 8))
        self.assertEqual(ra.asunto(d), "Acuerdos del martes 08/12/2026 por operador: no hubo acuerdos")

    def test_calcular_usa_el_dia_como_parametro(self):
        cli = FakeCliente(acuerdos())
        d = ra.calcular(cli, date(2026, 11, 30))
        self.assertEqual(cli.parametros[0].value, date(2026, 11, 30))
        self.assertEqual(d["total_acuerdos"], 0)   # el df de mentira no trae acuerdos del 30/11

    def test_toca_ahora(self):
        cfg = ra.leer_config(CFG)
        t715 = datetime(2026, 12, 10, 7, 15)
        self.assertTrue(ra.toca_ahora(cfg, t715, {}))
        self.assertFalse(ra.toca_ahora(cfg, datetime(2026, 12, 10, 7, 10), {}))   # antes de y 15
        self.assertTrue(ra.toca_ahora(cfg, datetime(2026, 12, 10, 18, 20), {}))
        self.assertFalse(ra.toca_ahora(cfg, datetime(2026, 12, 10, 19, 20), {}))
        self.assertFalse(ra.toca_ahora(cfg, t715, {"turno": "2026-12-10 07", "enviado": True}))
        self.assertFalse(ra.toca_ahora(cfg, t715, {"turno": "2026-12-10 07", "intentos": ra.INTENTOS_DIA}))
        self.assertTrue(ra.toca_ahora(cfg, datetime(2026, 12, 10, 8, 15), {"turno": "2026-12-10 07", "enviado": True}))
        self.assertFalse(ra.toca_ahora(ra.leer_config({"reporte_acuerdos": {"activo": False}}), t715, {}))
        self.assertFalse(ra.toca_ahora(ra.leer_config({"reporte_acuerdos": {**CFG["reporte_acuerdos"], "dias": [0]}}),
                                       t715, {}))   # 10/12/2026 es jueves

    def test_clave_sin_espacios_y_respaldo_de_gmail(self):
        cfg = ra.leer_config({"reporte_acuerdos": {"activo": True}, "gmail": {"usuario": "g@x", "clave_app": "a b"}})
        self.assertEqual((cfg["usuario"], cfg["clave_app"]), ("g@x", "ab"))
        self.assertEqual(ra.leer_config(CFG)["clave_app"], "abcdefgh")


class TestExcel(unittest.TestCase):
    def _excel(self, dia):
        d = ra.calcular(FakeCliente(acuerdos()), dia)
        from openpyxl import load_workbook
        return d, load_workbook(BytesIO(ra.armar_excel(d)))

    def test_tabla_dinamica_sobre_datos(self):
        d, wb = self._excel(date(2026, 12, 9))
        self.assertEqual(wb.sheetnames, ["Tabla dinámica", "Datos"])
        wt, wd = wb["Tabla dinámica"], wb["Datos"]
        self.assertEqual(wd.max_row, 6)                       # encabezado + los 5 acuerdos del mes
        self.assertEqual(wt["B1"].value, "2026-12-09")
        self.assertEqual([wt.cell(r, 1).value for r in range(5, 9)], ["AyS", "QNT_JUD", "(en blanco)", "Total general"])
        self.assertEqual([wt.cell(r, 3).value for r in range(5, 9)], [100.0, 1300.0, 200.0, 1600.0])
        self.assertEqual(len(wt._pivots), 1)
        p = wt._pivots[0]
        self.assertEqual(p.location.ref, "A3:C8")
        self.assertEqual(p.cache.cacheSource.worksheetSource.ref, "A1:G6")
        self.assertEqual([f.subtotal for f in p.dataFields], ["count", "sum"])

    def test_dia_sin_acuerdos_no_lleva_tabla_dinamica(self):
        d, wb = self._excel(date(2026, 12, 8))
        self.assertEqual(d["filas"], [])
        self.assertEqual(wb["Tabla dinámica"]._pivots, [])
        self.assertIn("no hubo acuerdos", ra.texto(d))


class TestCorrida(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.estado = os.path.join(self.tmp.name, "estado.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_envia_una_vez_al_dia(self):
        enviados = []
        with mock.patch("informe_marcador._enviar", side_effect=lambda *a, **k: enviados.append(a)):
            ahora = datetime(2026, 12, 10, 7, 15)
            msg = ra.corrida_programada(lambda: FakeCliente(acuerdos()), CFG, ahora, self.estado)
            self.assertIn("2026-12-09", msg)
            self.assertIsNone(ra.corrida_programada(lambda: FakeCliente(acuerdos()), CFG,
                                                    datetime(2026, 12, 10, 7, 25), self.estado))
            msg = ra.corrida_programada(lambda: FakeCliente(acuerdos()), CFG,
                                        datetime(2026, 12, 10, 8, 15), self.estado)
            self.assertIn("2026-12-10", msg)   # 8:15 = hoy hasta esa hora
        self.assertEqual(len(enviados), 2)
        self.assertIn("hasta las 08:15", enviados[1][2])
        cfg_envio, para, asunto = enviados[0][:3]
        self.assertEqual(para, ["a@qnt.com.co"])
        self.assertIn("09/12/2026", asunto)
        self.assertEqual(ra.leer_estado(self.estado)["enviado"], True)

    def test_fallas_cuentan_intentos_y_paran(self):
        cliente = mock.Mock(side_effect=RuntimeError("sin BigQuery"))
        for minuto in (15, 25, 35):
            with self.assertRaises(RuntimeError):
                ra.corrida_programada(cliente, CFG, datetime(2026, 12, 10, 7, minuto), self.estado)
        self.assertIsNone(ra.corrida_programada(cliente, CFG, datetime(2026, 12, 10, 7, 45), self.estado))
        e = ra.leer_estado(self.estado)
        self.assertEqual((e["intentos"], e["enviado"]), (3, False))
        self.assertIn("sin BigQuery", e["ultimo_error"])

    def test_no_pide_bigquery_si_no_toca(self):
        cliente = mock.Mock()
        self.assertIsNone(ra.corrida_programada(cliente, CFG, datetime(2026, 12, 10, 5, 0), self.estado))
        cliente.assert_not_called()


if __name__ == "__main__":
    unittest.main()
