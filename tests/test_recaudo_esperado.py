"""Reglas puras de Performance › Recaudo esperado (recaudo_esperado.py). Sin BigQuery ni Flask.

python -m unittest tests.test_recaudo_esperado -v
"""
import unittest

import recaudo_esperado as re_

HOY = "2026-11-30"


def fila(**k):
    base = {"cli": "003000000000000AAA", "acu": "ACU_1", "f": "2026-11-25", "valor": 100000.0, "pagado": 0.0,
            "est_cuota": "PENDIENTE PAGO", "f_pagada": None, "est_acu": "VIGENTE", "f_act_acu": "2026-11-01",
            "es_gestion": False, "previas": 2, "previas_sin_pagar": 0, "ult_pago": "2026-10-25",
            "pagos_desde": 0.0, "primer_pago_desde": None, "ges_antes": 0, "cont_antes": 0, "ges_despues": 0,
            "cont_despues": 0, "operador": "DIGITAL_1", "grupo": "DIGITAL"}
    base.update(k)
    return re_.clasificar(base, HOY)


class Situacion(unittest.TestCase):
    def test_primera_cuota(self):
        self.assertEqual(fila(previas=0)["situacion"], "primera")
        self.assertEqual(fila(previas=0)["tipo"], "inicial")

    def test_al_dia_atrasado_y_sin_pagos(self):
        self.assertEqual(fila()["situacion"], "al_dia")
        self.assertEqual(fila(previas_sin_pagar=1)["situacion"], "atrasado")
        self.assertEqual(fila(ult_pago="2026-01-10")["situacion"], "sin_pagos")
        self.assertEqual(fila(ult_pago=None)["situacion"], "sin_pagos")

    def test_cuota_de_gestion(self):
        self.assertEqual(fila(es_gestion=True)["tipo"], "gestion")


class EstadoPago(unittest.TestCase):
    def test_pagada_a_tiempo_y_despues(self):
        self.assertEqual(fila(est_cuota="PAGADA", pagado=100000.0, f_pagada="2026-11-24")["estado"], "a_tiempo")
        self.assertEqual(fila(est_cuota="PAGADA", pagado=100000.0, f_pagada="2026-11-27")["estado"], "tarde")
        self.assertEqual(fila(est_cuota="PAGADA", pagado=100000.0)["estado"], "a_tiempo")   # sin fecha

    def test_parcial_no_pago_hoy_y_por_vencer(self):
        self.assertEqual(fila(est_cuota="ABONADA", pagado=40000.0)["estado"], "parcial")
        self.assertEqual(fila()["estado"], "no_pago")
        self.assertEqual(fila(f=HOY)["estado"], "vence_hoy")
        self.assertEqual(fila(f="2026-12-03")["estado"], "por_vencer")

    def test_falta(self):
        self.assertEqual(fila(est_cuota="ABONADA", pagado=40000.0)["falta"], 60000.0)


class Motivo(unittest.TestCase):
    def test_orden(self):
        self.assertEqual(fila(est_acu="ANULADO", f_act_acu="2026-11-28", ges_antes=3, cont_antes=1)["motivo"], "anulado")
        self.assertEqual(fila(pagos_desde=50000.0, ges_antes=3, cont_antes=1)["motivo"], "pago_otra")
        self.assertEqual(fila(ges_antes=3, cont_despues=1)["motivo"], "contactado")
        self.assertEqual(fila(ges_despues=2)["motivo"], "sin_contacto")
        self.assertEqual(fila()["motivo"], "sin_gestion")

    def test_anulado_antes_de_la_fecha_no_es_anulado(self):
        self.assertNotEqual(fila(est_acu="ANULADO", f_act_acu="2026-11-20")["motivo"], "anulado")

    def test_pagadas_no_tienen_motivo(self):
        self.assertIsNone(fila(est_cuota="PAGADA", pagado=100000.0)["motivo"])

    def test_detalle(self):
        x = fila(ges_antes=1, cont_antes=1, uc_canal="LLAMADA OUTBOUND", uc_rp="ACUERDO VIGENTE", uc_ex="Confirma Pago")
        self.assertEqual(x["detalle"], "Acuerdo vigente: Confirma Pago")
        x = fila(ges_antes=1, cont_antes=1, uc_canal="LANDING PAGE", uc_rp="LOCALIZADO SIN ACUERDO", uc_ex="No interesado")
        self.assertEqual(x["detalle"], "Entró a la landing (No interesado)")
        self.assertEqual(fila(ges_antes=2, ult_rp="NO CONTESTA")["detalle"], "No contesta")


class Resumen(unittest.TestCase):
    def test_sumas_y_filtro_de_vivos(self):
        filas = [fila(cli="A" * 18, est_cuota="PAGADA", pagado=100000.0, f_pagada="2026-11-25"),
                 fila(cli="B" * 18),
                 fila(cli="C" * 18, ult_pago="2025-01-01"),           # sin pagos +6 meses: fuera por defecto
                 fila(cli="D" * 18, f="2026-12-02")]                 # próximos días (otro mes)
        r = re_.resumir(filas, HOY, "2026-11")
        v = r["kpis"]["vencidas"]
        self.assertEqual((v["cuotas"], v["esperado"], v["pagado"]), (2, 200000, 100000))
        self.assertEqual(r["kpis"]["no_pago"]["cuotas"], 1)
        self.assertEqual(r["kpis"]["proximos"]["cuotas"], 1)
        self.assertEqual({s["id"] for s in r["situaciones"]}, {"al_dia", "sin_pagos"})
        todas = re_.resumir(filas, HOY, "2026-11", situacion_f="")
        self.assertEqual(todas["kpis"]["vencidas"]["cuotas"], 3)

    def test_lista_por_dia_y_motivo(self):
        filas = [fila(cli="A" * 18), fila(cli="B" * 18, f="2026-11-26", ges_antes=1),
                 fila(cli="C" * 18, f="2026-11-26", est_cuota="PAGADA", pagado=100000.0)]
        r = re_.resumir(filas, HOY, "2026-11", dia="2026-11-26")
        self.assertEqual([x["cli"] for x in r["clientes"]], ["B" * 18, "C" * 18])   # el que no pagó primero
        r = re_.resumir(filas, HOY, "2026-11", estado="no_pago", motivo_f="sin_gestion")
        self.assertEqual([x["cli"] for x in r["clientes"]], ["A" * 18])

    def test_csv(self):
        texto = re_.csv_texto([fila()])
        self.assertTrue(texto.startswith("﻿Fecha cuota;Contacto__c"))
        self.assertIn("Nadie lo gestionó", texto)


if __name__ == "__main__":
    unittest.main()
