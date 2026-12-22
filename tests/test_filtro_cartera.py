"""
Pruebas del filtro de cartera (filtro_cartera.py): reglas puras y la lectura con un BigQuery falso.
Sin red ni app.py. Correr: python -m unittest tests.test_filtro_cartera -v
"""
import unittest
from datetime import date

import filtro_cartera as fc
from informe_marcador import operacion
from ivr_validacion import filtrar_registros_ivr


def fila(operador="", etapa=None, subetapa=None, mora=None, asesor=False, recaudo_mes=False, cli="C1", fallecido=False):
    return {"cli": cli, "operador": operador, "etapa": etapa, "subetapa": subetapa, "mora": mora,
            "asesor": asesor, "recaudo_mes": recaudo_mes, "fallecido": fallecido}


class _Resultado:
    def __init__(self, filas):
        self.filas = filas

    def result(self):
        return iter(self.filas)


class _BigQueryFalso:
    def __init__(self, filas=None, falla=False):
        self.filas, self.falla, self.lecturas, self.parametros = filas or [], falla, 0, None

    def query(self, sql, job_config=None):
        self.lecturas += 1
        self.parametros = {p.name: getattr(p, "value", None) or getattr(p, "values", None)
                           for p in job_config.query_parameters}
        if self.falla:
            raise RuntimeError("408 POST https://bigquery... <!DOCTYPE html><html>error</html>")
        return _Resultado(self.filas)


class Reglas(unittest.TestCase):
    def test_etapa_judicial_solo_en_mantenimiento_y_juridico(self):
        self.assertEqual(fc.motivo(fila("QNT_JUD", etapa="CONCURSAL"), operacion), "etapa_judicial")
        self.assertEqual(fc.motivo(fila("QNT_PERSONA_JURIDICA", etapa="ineficaz "), operacion), "etapa_judicial")
        self.assertEqual(fc.motivo(fila("MANTENIMIENTO-ESP-QNT", subetapa="DESISTIMIENTO TACITO"), operacion),
                         "etapa_judicial")
        self.assertEqual(fc.motivo(fila("MANTENIMIENTO-QNT-MORAS-ALTAS", etapa="VENTA DEUDU"), operacion),
                         "etapa_judicial")
        # Otra operación con la misma etapa se queda
        self.assertIsNone(fc.motivo(fila("QNT_RBK_1.1", etapa="CONCURSAL"), operacion))
        self.assertIsNone(fc.motivo(fila("DIGITAL_1", subetapa="PAGO TOTAL"), operacion))

    def test_sin_etapa_o_etapa_abierta_se_queda(self):
        for etapa in (None, "", "RIESGO", "VIGENTE", "SIN INFORMACION"):
            self.assertIsNone(fc.motivo(fila("QNT_JUD", etapa=etapa, subetapa=None), operacion), etapa)
        self.assertIsNone(fc.motivo(fila("QNT_JUD", subetapa="SIN MEDIDA CAUTELAR"), operacion))
        # «TERMINADO - PAGO TOTAL» no es «PAGO TOTAL»: la lista es exacta, como el SQL que se pasó
        self.assertIsNone(fc.motivo(fila("QNT_JUD", subetapa="TERMINADO - PAGO TOTAL"), operacion))

    def test_asesor_y_mora_solo_en_mantenimiento(self):
        self.assertEqual(fc.motivo(fila("MANTENIMIENTO-ESP-QNT", asesor=True), operacion), "asesor_confirmacion")
        self.assertEqual(fc.motivo(fila("MANTENIMIENTO-ESP-QNT", mora=-99), operacion), "mora_99")
        self.assertEqual(fc.motivo(fila("MANTENIMIENTO-ESP-QNT", mora=-99.0), operacion), "mora_99")
        self.assertIsNone(fc.motivo(fila("MANTENIMIENTO-ESP-QNT", mora=30), operacion))
        self.assertIsNone(fc.motivo(fila("QNT_JUD", asesor=True, mora=-99), operacion))

    def test_recaudo_del_mes_en_toda_operacion(self):
        for operador in ("QNT_RBK_1.1", "DIGITAL_1", "QNT_RECAUDO", "QNT_COBRO", "MANTENIMIENTO-ESP-QNT", "", None):
            self.assertEqual(fc.motivo(fila(operador, recaudo_mes=True), operacion), "recaudo_mes", operador)

    def test_fallecido_en_toda_operacion_y_gana(self):
        # sin operador (no está en el intradía) también sale
        for operador in ("QNT_RBK_1.1", "DIGITAL_1", "QNT_JUD", "MANTENIMIENTO-ESP-QNT", "", None):
            self.assertEqual(fc.motivo(fila(operador, fallecido=True), operacion), "fallecido", operador)
        self.assertEqual(fc.motivo(fila("QNT_JUD", etapa="TERMINADO", recaudo_mes=True, fallecido=True), operacion),
                         "fallecido")
        self.assertEqual(fc.texto({"quitados": 3, "por_motivo": {"fallecido": 2, "recaudo_mes": 1}}),
                         "3 clientes (2 fallecidos, 1 con recaudo este mes)")

    def test_sql_no_fallecido(self):
        cond = fc.sql_no_fallecido("i.Contacto__c")
        self.assertIn(fc.TABLA_FALLECIDOS, cond)
        self.assertIn("NOT IN", cond)
        self.assertIn("IS NOT NULL", cond)   # un NULL en la tabla dejaría el NOT IN en NULL y vaciaría la base
        self.assertIn(fc.TABLA_FALLECIDOS, fc.SQL_CANDIDATOS)

    def test_el_primer_motivo_gana(self):
        self.assertEqual(fc.motivo(fila("QNT_JUD", etapa="TERMINADO", recaudo_mes=True), operacion), "etapa_judicial")
        self.assertEqual(fc.motivo(fila("MANTENIMIENTO-ESP-QNT", asesor=True, recaudo_mes=True), operacion),
                         "asesor_confirmacion")


class Aplicar(unittest.TestCase):
    def test_quita_por_contacto_sin_importar_mayusculas_de_la_columna(self):
        filas = [{"CONTACTO__C": "A", "tel1": "1"}, {"CONTACTO__C": " B ", "tel1": "2"}, {"CONTACTO__C": "C"}]
        r = fc.aplicar(filas, {"B": "recaudo_mes", "C": "etapa_judicial"})
        self.assertEqual([f["CONTACTO__C"] for f in r["filas"]], ["A"])
        self.assertEqual(r["quitados"], 2)
        self.assertEqual(r["por_motivo"], {"recaudo_mes": 1, "etapa_judicial": 1})
        self.assertTrue(r["aplicado"])
        self.assertEqual(fc.texto(r), "2 clientes (1 etapa judicial cerrada (Mantenimiento/Jurídico), "
                                      "1 con recaudo este mes)")

    def test_base_sin_contacto_no_se_filtra_y_lo_dice(self):
        filas = [{"telefono": "3001234567"}]
        r = fc.aplicar(filas, {"X": "recaudo_mes"})
        self.assertEqual(r["filas"], filas)
        self.assertFalse(r["aplicado"])
        self.assertIn("Contacto__c", fc.texto(r))


class Lectura(unittest.TestCase):
    def setUp(self):
        fc.olvidar_guardado()

    def tearDown(self):
        fc.olvidar_guardado()

    def test_lee_una_vez_y_guarda_diez_minutos(self):
        bq = _BigQueryFalso([fila("QNT_JUD", etapa="CONCURSAL", cli="J1"), fila("QNT_RBK_1.1", recaudo_mes=True, cli="R1"),
                             fila("QNT_JUD", etapa="RIESGO", cli="J2"), fila(None, fallecido=True, cli="F1")])
        hoy = date(2026, 11, 30)
        ex = fc.cargar_excluidos(bq, hoy, operacion, ahora=1000.0)
        self.assertEqual(ex, {"J1": "etapa_judicial", "R1": "recaudo_mes", "F1": "fallecido"})
        self.assertEqual(bq.parametros["ini"], date(2026, 11, 1))
        self.assertIn("CONCURSAL", bq.parametros["etapas"])
        fc.cargar_excluidos(bq, hoy, operacion, ahora=1000.0 + fc.GUARDADO_SEGUNDOS - 1)
        self.assertEqual(bq.lecturas, 1)
        fc.cargar_excluidos(bq, hoy, operacion, ahora=1000.0 + fc.GUARDADO_SEGUNDOS + 1)
        self.assertEqual(bq.lecturas, 2)
        fc.cargar_excluidos(bq, date(2026, 12, 1), operacion, ahora=1000.0 + fc.GUARDADO_SEGUNDOS + 2)
        self.assertEqual(bq.lecturas, 3)                       # otro día: lee de nuevo
        self.assertEqual(bq.parametros["ini"], date(2026, 12, 1))   # y el mes es el nuevo

    def test_si_no_se_puede_leer_la_carga_se_cancela(self):
        with self.assertRaises(fc.ErrorFiltroCartera) as caja:
            fc.cargar_excluidos(_BigQueryFalso(falla=True), date(2026, 11, 30), operacion)
        self.assertNotIn("DOCTYPE", str(caja.exception))
        from wolkvox_filtros import ErrorTutelas
        self.assertIsInstance(caja.exception, ErrorTutelas)   # cancela donde ya cancelan las tutelas

    def test_base_vacia_o_sin_contacto_no_lee_bigquery(self):
        bq = _BigQueryFalso(falla=True)
        self.assertEqual(fc.filtrar(bq, [])["filas"], [])
        self.assertFalse(fc.filtrar(bq, [{"tel1": "3001234567"}])["aplicado"])
        self.assertEqual(bq.lecturas, 0)


class MarcadorConFiltro(unittest.TestCase):
    def test_filtrar_registros_ivr_quita_la_cartera_antes_del_telefono(self):
        filas = [{"Contacto__c": "A", "tel1": "3001111111"}, {"Contacto__c": "B", "tel1": "3002222222"},
                 {"Contacto__c": "C", "tel1": "123"}]
        v = filtrar_registros_ivr(filas, set(), None, False, cartera={"B": "recaudo_mes", "C": "mora_99"})
        self.assertEqual([r["Contacto__c"] for r in v["registros"]], ["A"])
        self.assertEqual(v["filtro_cartera"], 2)
        self.assertEqual(v["filtro_cartera_motivos"], {"recaudo_mes": 1, "mora_99": 1})
        self.assertEqual(v["invalidos"], 0)   # C salió por la cartera, no por el teléfono
        self.assertEqual(v["total_consulta"], 3)
        self.assertEqual(v["validos"], 1)

    def test_sin_cartera_queda_como_antes(self):
        filas = [{"Contacto__c": "A", "tel1": "3001111111"}]
        v = filtrar_registros_ivr(filas, set(), None, False)
        self.assertEqual(v["filtro_cartera"], 0)
        self.assertEqual(v["acuerdo_mes"], 0)
        self.assertEqual(len(v["registros"]), 1)

    def test_excluir_con_acuerdo_este_mes(self):
        filas = [{"Contacto__c": "A", "tel1": "3001111111"}, {"Contacto__c": " B ", "tel1": "3002222222"},
                 {"Contacto__c": "C", "tel1": "3003333333"}]
        v = filtrar_registros_ivr(filas, set(), None, False, cartera={"C": "recaudo_mes"}, acuerdos_mes={"B", "C"})
        self.assertEqual([r["Contacto__c"] for r in v["registros"]], ["A"])
        self.assertEqual(v["acuerdo_mes"], 1)       # C cuenta en la cartera, no dos veces
        self.assertEqual(v["filtro_cartera"], 1)
        self.assertEqual(v["validos"], 1)


class AcuerdosMes(unittest.TestCase):
    def test_lee_solo_los_clientes_de_la_base_desde_el_1_del_mes(self):
        bq = _BigQueryFalso([{"cli": "B "}])
        r = fc.acuerdos_mes(bq, ["A", " B", "", None, "A"], hoy=date(2026, 12, 7))
        self.assertEqual(r, {"B"})
        self.assertEqual(bq.parametros["ini"], "2026-12-01")
        self.assertEqual(sorted(bq.parametros["clientes"]), ["A", "B"])
        self.assertIn("Fecha_Acuerdo_de_Pago__c_1", fc.SQL_ACUERDOS_MES)

    def test_sin_clientes_no_lee(self):
        bq = _BigQueryFalso()
        self.assertEqual(fc.acuerdos_mes(bq, [None, ""], hoy=date(2026, 12, 7)), set())
        self.assertEqual(bq.lecturas, 0)

    def test_si_falla_cancela_la_carga(self):
        with self.assertRaises(fc.ErrorFiltroCartera) as e:
            fc.acuerdos_mes(_BigQueryFalso(falla=True), ["A"], hoy=date(2026, 12, 7))
        self.assertNotIn("DOCTYPE", str(e.exception))


if __name__ == "__main__":
    unittest.main()
