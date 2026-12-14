"""Tarjeta «Recuperados» de /flujos (flujos_recuperados.py): perdidos que volvieron por el flujo,
por operación y contra la meta. BigQuery falso, sin red."""
import unittest
from datetime import date

import contacto as ct
import flujos_recuperados as fr

FESTIVOS = {date(2026, 12, 8), date(2026, 12, 25), date(2026, 11, 2), date(2026, 11, 16)}
sin_red = FESTIVOS.__contains__


class _Job:
    def __init__(self, filas):
        self.filas = filas

    def result(self):
        return self.filas


class ClienteFalso:
    """get_table falla para las tablas que no existen; query devuelve las filas dadas."""

    def __init__(self, filas, faltan=()):
        self.filas, self.faltan, self.consultas = filas, set(faltan), []

    def get_table(self, tabla):
        if tabla in self.faltan:
            raise LookupError(tabla)
        return object()

    def query(self, sql, job_config=None):
        self.consultas.append((sql, job_config))
        return _Job(self.filas)


class Reglas(unittest.TestCase):
    def test_ids_solo_digitos_sin_repetir(self):
        self.assertEqual(fr.ids_campanas("182001, 182001;abc 99 '1 OR 1'"), ["182001", "99"])
        self.assertEqual(fr.ids_campanas(["7", 8, None, "x"]), ["7", "8"])

    def test_tabla_de_cierre_del_mes_anterior(self):
        self.assertTrue(fr.tabla_cierre(date(2026, 12, 1)).endswith("Tablas_Mensuales.Campanas_intradia_2026_11"))
        self.assertTrue(fr.tabla_cierre(date(2027, 1, 1)).endswith("Campanas_intradia_2026_12"))
        # octubre 2026: la tabla con su nombre ya trae contactos de noviembre
        self.assertTrue(fr.tabla_cierre(date(2026, 11, 1)).endswith("Campanas_intradia_2026_10_BkOct31"))

    def test_meses_del_rango(self):
        self.assertEqual(fr.meses_del_rango(date(2026, 11, 20), date(2027, 1, 5)), [
            (date(2026, 11, 1), date(2026, 11, 20), date(2026, 11, 30)),
            (date(2026, 12, 1), date(2026, 12, 1), date(2026, 12, 31)),
            (date(2027, 1, 1), date(2027, 1, 1), date(2027, 1, 5))])

    def test_dias_habiles_lunes_a_sabado_sin_festivos(self):
        self.assertEqual(fr.dias_habiles(date(2026, 12, 1), date(2026, 12, 10), sin_red), 8)
        self.assertEqual(fr.dias_habiles(date(2026, 11, 1), date(2026, 11, 30), sin_red), 23)

    def test_meta_suma_la_linea_base(self):
        # 270 recuperados de las tareas de perdidos recientes en 31 días hábiles
        self.assertAlmostEqual(sum(fr.META_DIA.values()), 8.7, places=1)
        self.assertEqual(set(fr.META_DIA), set(fr.OPERACIONES))


class Resumir(unittest.TestCase):
    def test_por_operacion_con_meta_y_avance(self):
        filas = [{"operador": "QNT_RBK_1", "marcados": 100, "recuperados": 5},
                 {"operador": "QNT_RBK_2", "marcados": 50, "recuperados": 1},
                 {"operador": "MANTENIMIENTO-ESP-QNT", "marcados": 40, "recuperados": 0},
                 {"operador": "MORACERO_X", "marcados": 3, "recuperados": 0}]
        meta = {"RBK": 1.0, "MANTENIMIENTO": 0.5, "OTROS": 0.0}
        r = fr.resumir(filas, date(2026, 12, 1), date(2026, 12, 31), date(2026, 12, 4), meta, sin_red)
        self.assertEqual(r["dias_habiles"], 4)   # 1 al 4 de diciembre (hasta hoy)
        por = {x["operacion"]: x for x in r["por_operacion"]}
        self.assertEqual(set(por), {"RBK", "MANTENIMIENTO", "OTROS"})   # sin marcados ni meta no sale
        self.assertEqual((por["RBK"]["marcados"], por["RBK"]["recuperados"]), (150, 6))
        self.assertEqual((por["RBK"]["meta"], por["RBK"]["avance"], por["RBK"]["pct"]), (4.0, 150, 4.0))
        self.assertEqual((por["MANTENIMIENTO"]["meta"], por["MANTENIMIENTO"]["avance"]), (2.0, 0))
        self.assertIsNone(por["OTROS"]["avance"])   # MORACERO* es OTROS, meta 0
        self.assertEqual(r["total"], {"marcados": 193, "recuperados": 6, "meta": 6.0, "pct": 3.11, "avance": 100})

    def test_sin_filas_queda_la_meta(self):
        r = fr.resumir([], date(2026, 12, 9), date(2026, 12, 10), date(2026, 12, 10), {"RBK": 2.0}, sin_red)
        self.assertEqual(r["total"]["meta"], 4.0)
        self.assertEqual(r["total"]["recuperados"], 0)
        self.assertEqual(r["total"]["avance"], 0)


class Consulta(unittest.TestCase):
    def test_sql_lee_cada_cierre_y_hoy_por_el_intradia(self):
        meses = [(date(2026, 11, 1), fr.tabla_cierre(date(2026, 11, 1))),
                 (date(2026, 12, 1), fr.tabla_cierre(date(2026, 12, 1)))]
        sql = fr.sql_recuperados(meses, date(2026, 12, 11))
        self.assertIn("Campanas_intradia_2026_10_BkOct31", sql)
        self.assertIn("Campanas_intradia_2026_11", sql)
        self.assertIn("CodCampanna IN UNNEST(@campanas)", sql)
        self.assertIn("'No Marcado'", sql)
        self.assertIn("DATE(Fecha_Ultimo_contacto) = DATE '2026-12-11'", sql)
        self.assertIn("c.dia >= m.primera", sql)
        self.assertIn("DATE '2026-10-31'", sql)   # víspera del primer mes: quién ya no empezó perdido

    def setUp(self):
        ct._cache.clear()

    def test_obtener_sin_campanas_no_consulta(self):
        cli = ClienteFalso([])
        r = fr.obtener(cli, "", date(2026, 12, 11), date(2026, 12, 31), date(2026, 12, 11))
        self.assertEqual(cli.consultas, [])
        self.assertEqual(r["total"]["recuperados"], 0)
        self.assertTrue(r["avisos"])

    def test_obtener_suma_por_operacion(self):
        cli = ClienteFalso([{"mes": date(2026, 12, 1), "operador": "CYC", "marcados": 30, "recuperados": 2},
                            {"mes": date(2026, 12, 1), "operador": "QNT_JUD", "marcados": 10, "recuperados": 1}])
        r = fr.obtener(cli, "182001,182002", date(2026, 12, 11), date(2026, 12, 31), date(2026, 12, 11))
        self.assertEqual(len(cli.consultas), 1)
        params = {p.name: p for p in cli.consultas[0][1].query_parameters}
        self.assertEqual(params["campanas"].values, ["182001", "182002"])
        self.assertEqual(params["hasta"].value, date(2026, 12, 11))   # lo que no ha pasado no se mide
        por = {x["operacion"]: x["recuperados"] for x in r["por_operacion"]}
        self.assertEqual((por["SATELITES"], por["JURIDICO"]), (2, 1))
        self.assertEqual(r["avisos"], [])

    def test_sin_foto_de_cierre_avisa(self):
        falta = fr.tabla_cierre(date(2027, 2, 1))
        cli = ClienteFalso([], faltan={falta})
        r = fr.obtener(cli, "5", date(2027, 2, 1), date(2027, 2, 3), date(2027, 2, 3))
        self.assertEqual(cli.consultas, [])
        self.assertIn("01/2027", r["avisos"][0])

    def test_periodo_invalido(self):
        with self.assertRaises(ValueError):
            fr.obtener(ClienteFalso([]), "5", date(2026, 12, 12), date(2026, 12, 20), date(2026, 12, 11))
        with self.assertRaises(ValueError):
            fr.obtener(ClienteFalso([]), "5", date(2026, 8, 1), date(2026, 12, 10), date(2026, 12, 11))


if __name__ == "__main__":
    unittest.main()
