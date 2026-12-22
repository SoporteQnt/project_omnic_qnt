"""Reglas puras de SMS › Subir apoyo (apoyos_comercial.py, 18/12/2026). Sin red."""
import unittest
from datetime import date

import apoyos_comercial as ac
import parrilla_omnic as po


class TestApoyosComercial(unittest.TestCase):
    def test_segmentos(self):
        self.assertEqual(ac.segmento_de("QNT_RBK_1.1"), "AZUL")
        self.assertEqual(ac.segmento_de("cyc"), "BLACK")
        self.assertEqual(ac.segmento_de("QNT_JUD"), "JUD")
        self.assertEqual(ac.segmento_de("MORACERO_CD"), "OTROS")
        self.assertIn("AyS", ac.operadores_de_segmentos(["BLACK"]))
        self.assertEqual(ac.operadores_de_segmentos(["NADA"]), [])

    def test_periodo_como_bases(self):
        hoy = date(2026, 12, 18)
        self.assertEqual(ac.periodo({}, hoy), (date(2026, 12, 1), date(2026, 12, 17)))
        self.assertEqual(ac.periodo({"desde": "hoy", "hasta": "hoy"}, hoy), (hoy, hoy))
        self.assertEqual(ac.periodo({"desde": 14}, hoy)[0], date(2026, 12, 4))
        self.assertEqual(ac.periodo({"desde": "6meses", "hasta": "fin_mes_anterior"}, hoy),
                         (date(2026, 6, 1), date(2026, 11, 30)))
        self.assertEqual(ac.periodo({"desde": "6meses"}, date(2026, 3, 5))[0], date(2025, 9, 1))
        self.assertEqual(ac.inicio_mes_anterior(hoy), date(2026, 11, 1))
        self.assertEqual(ac.inicio_mes_anterior(date(2027, 1, 3)), date(2026, 12, 1))

    def test_datos(self):
        self.assertEqual(ac.banco("BANCOLOMBIA3P2"), "BANCOLOMBIA")
        self.assertEqual(ac.primer_nombre("MARIA  JOSE PEREZ"), "Maria")
        self.assertEqual(ac.celular("+57 300 123 4567"), "3001234567")
        self.assertEqual(ac.celular("6012345678"), "")

    def test_descripcion(self):
        t = ac.descripcion("Caidos", ["RBK"], [], ["QNT_RBK_2"], True, 1234)
        self.assertIn("sin los contactados este mes", t)
        self.assertIn("1.234 clientes", t)

    def test_estados_linea(self):
        l = po.normalizar_linea({"campana": "APOYO X", "estado": "por_aprobar", "texto": "hola", "id_mensaje": "APODIG-PBX01"},
                                date(2026, 12, 18), "apoyo-omnic", "u")
        self.assertEqual(l["estado"], "por_aprobar")
        l = po.normalizar_linea({"campana": "APOYO X", "estado": "cualquiera"}, date(2026, 12, 18), "x", "u")
        self.assertEqual(l["estado"], "activa")
        self.assertIn("rechazada", po.ESTADOS_FUERA)
        self.assertNotIn("por_aprobar", po.ESTADOS_FUERA)

    def test_sql_compila_entradas(self):
        """Cada estrategia del catálogo arma su SQL de apoyo (sin correrla)."""
        for e in ac.estrategias():
            sql = ac.sql_apoyo(e["clave"], "")
            self.assertIn("motivo", sql)
            self.assertIn("@operaciones", sql)

    def test_fechas(self):
        """Toda estrategia del catálogo dice qué significan sus fechas; el rango se valida."""
        for e in ac.estrategias():
            self.assertIn(e["clave"], ac.FECHAS, e["clave"])
            self.assertIn(e["fechas"], (None, "periodo", "desde", "mes"))
        hoy = date(2026, 12, 18)
        with self.assertRaises(ValueError):
            ac.validar_fechas(date(2026, 12, 10), date(2026, 12, 1), hoy)
        with self.assertRaises(ValueError):
            ac.validar_fechas(date(2026, 12, 19), date(2026, 12, 19), hoy)
        ac.validar_fechas(date(2026, 6, 1), hoy, hoy)
        self.assertEqual(ac.texto_periodo("desde", date(2026, 11, 1), hoy), "desde 01/11/2026")
        self.assertEqual(ac.texto_periodo("mes", date(2026, 12, 1), hoy), "mes en curso")
        self.assertIn("ya recibieron", ac.descripcion("X", [], [], [], True, 5, "", True))

    def test_etapas_y_presentacion(self):
        import ciclo
        import mensajeria as mj
        self.assertEqual(ac.ETAPAS, ciclo.ETAPAS)
        self.assertEqual(ac.presentacion_de("QNT_RBK_2"), "QNT")
        self.assertEqual(ac.presentacion_de("DIGITAL_MONTOS_BAJOS"), "QNT")
        self.assertEqual(ac.presentacion_de("CyC"), "COBRO DIRECTO")
        self.assertEqual(ac.presentacion_de("QNT_JUD"), "COBRO DIRECTO")
        linea = {"texto": "[Operador]: [Nombre], llame ya", "presentacion": po.PRESENTACION_AUTO, "cta": "PBX"}
        plantilla = po.plantilla_linea(linea)
        for oper, esperado in (("QNT_RBK_2", "QNT: Ana, llame ya"), ("CyC", "COBRO DIRECTO: Ana, llame ya")):
            base = {"Nombre Cliente": "Ana", "Celular": "3001234567", "Presentacion": ac.presentacion_de(oper)}
            fila = {"Nombre Cliente": "Ana", "_base": base}
            self.assertEqual(mj.texto_mensaje(fila, plantilla, {}), esperado)
        self.assertTrue(po.fragmento(linea, 5).startswith("%:"))

    def test_biblioteca_plantilla(self):
        import biblioteca_mensajes as bm
        m = [{"texto": "QNT: Cindy, cierre su deuda con BANCAMIA con 40% de descuento. Llame o https://qnt.com.co/wp/a1",
              "banco": "BANCAMIA", "nombre": "Cindy"},
             {"texto": "COBRO DIRECTO: Pedro, cierre su deuda con BANCO DE BOGOTA con 25% de descuento. Llame o https://qnt.com.co/wp/b2",
              "banco": "BANCO DE BOGOTA", "nombre": "Pedro"},
             {"texto": "QNT: Ana, cierre su deuda con DAVIVIENDA con 20% de descuento. Llame o https://qnt.com.co/wp/c3",
              "banco": "DAVIVIENDA", "nombre": "Ana"}]
        texto, calidad = bm.plantilla(m)
        self.assertEqual(texto, "[Operador]: [Nombre], cierre su deuda con [Banco] con [Porcentaje] de descuento. Llame o [link]")
        self.assertEqual(calidad, "buena")
        self.assertEqual(bm.plantilla(m[:1])[0], texto)

    def test_filtros_intradia(self):
        import filtros_intradia as fi
        hoy = date(2026, 12, 18)
        arbol = {"union": "Y", "items": [
            {"campo": "Saldo_Capital_cliente", "op": "entre", "valor": 10e6, "valor2": 2e6},
            {"campo": "Entidad_principal", "op": "en", "valor": ["Bancolombia", "DAVIVIENDA"]},
            {"union": "O", "items": [{"campo": "Dias_Mora", "op": "mayor", "valor": "180"},
                                     {"campo": "Fecha_Ultimo_contacto", "op": "mes_pasado"}]}]}
        sql, params = fi.compilar(arbol, hoy)
        self.assertIn(" AND ", sql)
        self.assertIn(" OR ", sql)
        self.assertEqual(params[0].value, 2e6)              # «entre» ordena desde/hasta
        self.assertEqual(params[2].values, ["BANCOLOMBIA", "DAVIVIENDA"])
        self.assertEqual(params[4].value, date(2026, 11, 1))
        self.assertNotIn("Bancolombia", sql)                 # los valores van como parámetros, nunca en el SQL
        self.assertIn("Banco es uno de Bancolombia", fi.frase(arbol))
        self.assertEqual(fi.compilar({"union": "Y", "items": []}, hoy), ("", []))
        for malo in ({"campo": "DROP TABLE", "op": "en", "valor": ["x"]},
                     {"campo": "Dias_Mora", "op": "contiene", "valor": "1"},
                     {"campo": "Dias_Mora", "op": "mayor", "valor": "mucho"},
                     {"campo": "Entidad_principal", "op": "en", "valor": []}):
            with self.assertRaises(fi.FiltroInvalido):
                fi.compilar(malo, hoy)
        sql_ap = ac.sql_apoyo("todos", "", sql)
        self.assertIn("Fuera de los filtros", sql_ap)


if __name__ == "__main__":
    unittest.main()
