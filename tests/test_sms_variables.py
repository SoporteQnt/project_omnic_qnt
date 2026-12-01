"""
Variables de la plantilla SMS con bases de Excel (bcrodriguez 01/12/2026).

Puras: no importan app.py ni backend (arrancarían el scheduler) ni tocan
BigQuery. python -m unittest tests.test_sms_variables -v
"""

import io
import unittest
from datetime import datetime

import pandas as pd

from services import sms_excel, sms_exclusiones, sms_service, sms_variables


class _SinIntradia:
    """Cliente de BigQuery falso: ningún Id Cliente está en Campanas_intradia."""
    def query(self, *args, **kwargs):
        return self

    def to_dataframe(self):
        return pd.DataFrame(columns=["Contacto__c"])


def _excel(hojas: dict) -> io.BytesIO:
    """{hoja: lista de filas (listas)} → archivo .xlsx en memoria, sin encabezado de pandas."""
    salida = io.BytesIO()
    with pd.ExcelWriter(salida) as w:
        for nombre, filas in hojas.items():
            pd.DataFrame(filas).to_excel(w, sheet_name=nombre, index=False, header=False)
    salida.seek(0)
    return salida


class Variables(unittest.TestCase):
    COLUMNAS = ["Celular", "Nombre Cliente", "Valor Oferta Esp 2", "Id Campaña", "Saldo Capital"]

    def test_escritas_distinto_encuentran_la_columna(self):
        for variable in ("Nombre Cliente", "nombre_cliente", "NOMBRE CLIENTE", " nombre-cliente "):
            self.assertEqual(sms_variables.columna_de_variable(self.COLUMNAS, variable), "Nombre Cliente")
        self.assertEqual(sms_variables.columna_de_variable(self.COLUMNAS, "id_campana"), "Id Campaña")
        self.assertEqual(sms_variables.columna_de_variable(self.COLUMNAS, "valor oferta esp. 2"), "Valor Oferta Esp 2")
        self.assertEqual(sms_variables.columna_de_variable(self.COLUMNAS, "saldo_capital"), "Saldo Capital")

    def test_alias(self):
        # {{nombre}} (plantillas viejas) con un Excel que lo renombró a Nombre Cliente.
        self.assertEqual(sms_variables.columna_de_variable(self.COLUMNAS, "nombre"), "Nombre Cliente")
        self.assertEqual(sms_variables.columna_de_variable(["telefono", "name"], "Celular"), "telefono")

    def test_columna_con_el_nombre_exacto_gana_al_alias(self):
        self.assertEqual(sms_variables.columna_de_variable(["Nombre Cliente", "nombre"], "nombre"), "nombre")
        self.assertEqual(sms_variables.columna_de_variable(["nombre", "Nombre Cliente"], "Nombre Cliente"),
                         "Nombre Cliente")

    def test_no_encontrada_sugiere(self):
        self.assertIsNone(sms_variables.columna_de_variable(self.COLUMNAS, "Valor oferta"))
        self.assertIn("Valor Oferta Esp 2", sms_variables.parecidas(self.COLUMNAS, "Valor Oferta Esp"))


class ConstruirMensaje(unittest.TestCase):
    def test_reemplaza_con_cualquier_escritura_y_sin_tildes(self):
        fila = {"Nombre Cliente": "José", "Valor Oferta Esp 2": "350.000", "Link": "https://x.co/a"}
        texto = sms_service.construir_mensaje(
            fila, "Hola {{nombre}}, paga ${{ valor_oferta_esp_2 }}: {{LINK}}", ["nombre", "valor_oferta_esp_2", "LINK"])
        self.assertEqual(texto, "Hola Jose, paga $350.000: https://x.co/a")

    def test_valor_con_barra_invertida_no_rompe(self):
        texto = sms_service.construir_mensaje({"Nota": r"a\1b\g<0>"}, "{{Nota}}", ["Nota"])
        self.assertEqual(texto, r"a\1b\g<0>")

    def test_nulos_y_flotantes(self):
        fila = {"Cuotas": 3.0, "Saldo": float("nan"), "Otro": None}
        self.assertEqual(sms_service.construir_mensaje(fila, "{{Cuotas}}|{{Saldo}}|{{Otro}}",
                                                       ["Cuotas", "Saldo", "Otro"]), "3||")


class PrepararSms(unittest.TestCase):
    def test_falta_variable_dice_cual_y_sugiere(self):
        filas = [{"Celular": "3001234567", "Valor Oferta Esp 2": "1.000"}]
        with self.assertRaises(sms_service.SmsServiceError) as error:
            sms_service.preparar_sms(filas, "Paga {{Valor Oferta}}")
        self.assertIn("{{Valor Oferta}}", str(error.exception))
        self.assertIn("quisiste decir", str(error.exception))

    def test_regla_de_oferta_aunque_la_variable_este_escrita_distinto(self):
        filas = [{"Celular": "3001234567", "Valor Oferta Esp 2": "1.000"},
                 {"Celular": "3007654321", "Valor Oferta Esp 2": ""}]
        listos, detalle = sms_service.preparar_sms(filas, "Paga {{valor_oferta_esp_2}}")
        self.assertEqual(len(listos), 1)
        self.assertEqual(detalle["excluidos_reglas"], {"Sin valor oferta": 1})

    def test_telefono_con_otro_nombre(self):
        listos, detalle = sms_service.preparar_sms([{"Teléfono 1": "3001234567", "Nombre": "Ana"}], "Hola {{nombre}}")
        self.assertEqual(detalle["phone_column"], "Teléfono 1")
        self.assertEqual(listos[0]["text"], "Hola Ana")


class LeerExcel(unittest.TestCase):
    def _leer(self, hojas):
        filas, _ = sms_excel.leer_excel_sms(_excel(hojas))
        filas, _ = sms_excel.completar_filas_sms(filas, client=_SinIntradia())
        return filas

    def test_titulo_arriba_y_otra_hoja(self):
        filas = self._leer({
            "Notas": [["Base para el envío del lunes"]],
            "Base": [["Reporte SMS", None, None], [None, None, None],
                     ["TELEFONO", "Nombre_Cliente", "Valor Oferta Esp."], [3001234567, "Ana", 350000]],
        })
        self.assertEqual(len(filas), 1)
        self.assertEqual(filas[0]["Celular"], "3001234567")
        self.assertEqual(filas[0]["Nombre Cliente"], "Ana")
        self.assertEqual(filas[0]["Valor Oferta Esp 2"], "350.000")

    def test_formatos(self):
        filas = self._leer({"Base": [
            ["Celular", "Fecha de Pago", "Fecha de Pago 2", "Valor Oferta Esp 2", "Porcentaje 2", "Cuotas"],
            ["3001234567.0", 46356, "2026-12-05 00:00:00", 1250000, "1%", 3.0],
            ["3007654321", datetime(2026, 12, 6), "20261207", "$ 99.500", 0.4, 2],
        ]})
        self.assertEqual([f["Celular"] for f in filas], ["3001234567", "3007654321"])
        self.assertEqual([f["Fecha de Pago"] for f in filas], ["30/11/2026", "06/12/2026"])
        self.assertEqual([f["Fecha de Pago 2"] for f in filas], ["05/12/2026", "07/12/2026"])
        self.assertEqual([f["Valor Oferta Esp 2"] for f in filas], ["1.250.000", "99.500"])
        self.assertEqual([f["Porcentaje 2"] for f in filas], ["1%", "40%"])
        self.assertEqual([f["Cuotas"] for f in filas], ["3", "2"])

    def test_miles_escritos_a_mano_no_se_cortan(self):
        filas = self._leer({"Base": [["Celular", "Valor a pagar", "Valor Oferta Esp 2"],
                                     ["3001234567", "350.000", "120.000"]]})
        self.assertEqual(filas[0]["Valor a pagar"], "350.000")
        self.assertEqual(filas[0]["Valor a pagar 2"], "350.000")
        self.assertEqual(filas[0]["Valor Oferta Esp 2"], "120.000")

    def test_contacto_para_el_filtro_de_cartera(self):
        filas = self._leer({"Base": [["Celular", "Contacto__c"], ["3001234567", "003ABC"]]})
        self.assertEqual(filas[0]["Id Cliente"], "003ABC")
        self.assertEqual(filas[0]["Contacto__c"], "003ABC")
        # Programaciones guardadas antes: solo Id Cliente.
        self.assertEqual(sms_excel.con_contacto([{"Id Cliente": "003X"}])[0]["Contacto__c"], "003X")

    def test_sin_celular_ni_id_cliente(self):
        with self.assertRaises(ValueError):
            sms_excel.leer_excel_sms(_excel({"Base": [["Nombre", "Saldo"], ["Ana", 1]]}))


class DesdePantalla(unittest.TestCase):
    def test_id_mensaje_y_link_del_mensaje_elegido(self):
        filas = [{"Id Mensaje": "", "Link": ""},                       # sin Id Mensaje: el de pantalla (PBX)
                 {"Id Mensaje": "APO-WS01", "Link": ""},              # WS del Excel: link de WhatsApp
                 {"Id Mensaje": "APO-PAG01", "Link": "https://ya"}]   # ya trae link: se respeta
        conteo = sms_excel.completar_desde_pantalla(filas, "https://wa.me/1", "APOMANT-PBX01")
        self.assertEqual(filas[0]["Id Mensaje"], "APOMANT-PBX01")
        self.assertEqual(filas[0]["Link"], "https://qnt.com.co/wp-content/llamar.html")
        self.assertEqual(filas[1]["Link"], "https://wa.me/1")
        self.assertEqual(filas[2]["Link"], "https://ya")
        self.assertEqual(conteo, {"id_mensaje": 1, "link": 2})

    def test_info_para_pantalla(self):
        filas = [{"Celular": "", "Nombre Cliente": "Ana"}, {"Celular": "3001", "Nombre Cliente": ""}]
        info = sms_excel.info_para_pantalla(filas)
        self.assertEqual(info["ejemplo"]["Celular"], "3001")
        self.assertEqual(info["claves"]["nombre"], "Nombre Cliente")
        self.assertEqual({c["nombre"]: c["con_dato"] for c in info["columnas_info"]},
                         {"Celular": 1, "Nombre Cliente": 1})


class Exclusiones(unittest.TestCase):
    def test_banco_con_alias(self):
        fila = {"Entidad_principal": "TUYA2", "Nombre Banco": "TUYA"}
        self.assertEqual(sms_exclusiones.motivo_exclusion(fila, ["nombre_banco"]), sms_exclusiones.REGLA_BANCO)

    def test_alias_en_la_consulta_no_excluye_si_trae_dato(self):
        # Consulta con columna 'fecha_pago' (alias de Fecha de Pago) y dato: se envía.
        self.assertEqual(sms_exclusiones.motivo_exclusion({"fecha_pago": "05/12/2026"}, ["fecha_pago"]), "")
        self.assertEqual(sms_exclusiones.motivo_exclusion({"fecha_pago": ""}, ["fecha_pago"]), "Sin fecha de pago")


if __name__ == "__main__":
    unittest.main()
