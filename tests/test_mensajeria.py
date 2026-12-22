"""Reglas de Mensajería de hoy (mensajeria.py): parrilla, nombres, plantilla, mapeo y archivo COCOM."""
import io
import os
import sys
import unittest
from datetime import date, datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import mensajeria as mj  # noqa: E402
from services.sms_excel import _fecha_texto, formato_miles, formato_porcentaje  # noqa: E402

FORMATOS = {"Fecha de Pago 2": _fecha_texto, "Valor a pagar 2": formato_miles,
            "Valor Oferta Esp 2": formato_miles, "Porcentaje 2": formato_porcentaje}


def _parrilla_excel():
    import openpyxl
    libro = openpyxl.Workbook()
    libro.active.title = "BORRADOR PARRILLA SMS DICIEMBRE"
    h = libro.create_sheet("PARRILLA SMS DICIEMBRE")
    h.append([" ", "ID Campaña", "Query", "Campaña", "Operadores", "Caracteristicas", "Objetivo",
              "Lun", "Mar", "Mier", "Jue", "Vie", "Sáb", "¿Qué se le debería decir?",
              "ID_SMS1", "SMS1", "P-T", "ID_SMS2", "SMS2", "P-T"])
    h.append(["Preventiva", "RECORI3", "DECLARE CANTIDAD INT64;\nSET CANTIDAD = 10;\nSELECT 1 LIMIT CANTIDAD",
              "Recordatorios -3 Originación", "TODOS", "", "Recordar", "X", "X", "X", "X", "X", "X", "",
              "RECO3-PAG01", "Hola {{Nombre Cliente}} paga ${{valorapagar2}}: {{Linkxxxxxxxx}}", 90,
              "RECO3-PBX02", "{Nombre}, llama: [link]", 40])
    h.append([None, "MANEDFINAN", "SELECT 2", "Educación Financiera", "", "", "", "VIERNES CADA 2 SEMANAS",
              None, None, None, "X", None, "", "MANED-PDF01", "texto", 5])
    h.append(["APOYOS", "APOC-001", "", "APOYOS COMERCIAL", "", "", "", None, None, None, None, None, None, "",
              "APOCAL-PBX01", "QNT tiene una propuesta", 20])
    e = libro.create_sheet("EMAIL DICIEMBRE")
    e.append([" ", "ID Campaña", "Campaña", "Operadores", "Caracteristicas", "Objetivo", "Query",
              "Lun", "Mar", "Mier", "Jue", "Vie", "Sáb", "¿Qué se le debería decir?", None, None,
              "ID_ASUNTO 1", "ASUNTO 1", "ID_MAIL 1", "MAIL1", None])
    e.append(["Loc", "LOCSINACU", "Localizados Sin Acuerdo", "TODOS", "", "", "select 1",
              "X", None, "X", None, "X", None, "", None, None, "ALOCSA-01", "Cumplir tus sueños",
              "LOCSA-WS01", "https://drive.google.com/file/d/x", "Hola [Nombre], texto del correo"])
    salida = io.BytesIO()
    libro.save(salida)
    return salida.getvalue()


class TestParrilla(unittest.TestCase):
    def setUp(self):
        self.p = mj.leer_parrilla(_parrilla_excel(), date(2026, 12, 12))

    def test_hojas_sin_borrador(self):
        self.assertEqual(self.p["hojas"], {"SMS": "PARRILLA SMS DICIEMBRE", "MAIL": "EMAIL DICIEMBRE"})

    def test_campanas_y_mensajes(self):
        reco = next(c for c in self.p["campanas"] if c["id_campana"] == "RECORI3")
        self.assertEqual(reco["grupo"], "Preventiva")
        self.assertEqual(reco["dias"], [0, 1, 2, 3, 4, 5])
        self.assertEqual([m["id"] for m in reco["mensajes"]], ["RECO3-PAG01", "RECO3-PBX02"])
        maned = next(c for c in self.p["campanas"] if c["id_campana"] == "MANEDFINAN")
        self.assertEqual(maned["grupo"], "Preventiva")          # columna A combinada: se hereda
        self.assertEqual(maned["dias"], [4])
        self.assertTrue(maned["notas_dia"])

    def test_mail_texto_en_columna_siguiente(self):
        loc = next(c for c in self.p["campanas"] if c["id_campana"] == "LOCSINACU")
        self.assertEqual(loc["canal"], "MAIL")
        self.assertEqual(loc["mensajes"][0]["link_html"], "https://drive.google.com/file/d/x")
        self.assertEqual(loc["mensajes"][0]["texto"], "Hola [Nombre], texto del correo")
        self.assertEqual(loc["asuntos"][0]["texto"], "Cumplir tus sueños")

    def test_dia(self):
        sabado = mj.campanas_del_dia(self.p, date(2026, 12, 12))
        self.assertEqual([c["id_campana"] for c in sabado["hoy"]], ["RECORI3"])
        self.assertEqual([c["id_campana"] for c in sabado["revisar"]], ["MANEDFINAN"])
        self.assertEqual([c["id_campana"] for c in sabado["apoyos"]], ["APOC-001"])
        viernes = mj.campanas_del_dia(self.p, date(2026, 12, 11))
        self.assertIn("MANEDFINAN", [c["id_campana"] for c in viernes["hoy"]])
        self.assertIn("LOCSINACU", [c["id_campana"] for c in viernes["hoy"]])
        self.assertEqual(mj.campanas_del_dia(self.p, date(2026, 12, 13))["hoy"], [])   # domingo


class TestNombresYPlantilla(unittest.TestCase):
    def test_nombre_envio(self):
        d = date(2026, 12, 12)
        self.assertEqual(mj.nombre_envio("APOYO EMPLEADOS AZUL", d), "APOYO EMPLEADOS AZUL 12-12-2026 SMS")
        self.assertEqual(mj.nombre_envio("APOYO 1 AZUL 11-12-2026 SMS", d), "APOYO 1 AZUL 12-12-2026 SMS")
        self.assertEqual(mj.nombre_envio("APOYO MTO", date(2026, 12, 9), "MAIL", "111"), "APOYO MTO 09-12-2026 MAIL 111")
        self.assertEqual(mj.campana_de_envio("APOYO MTO 09-12-2026 MAIL 111"), "APOYO MTO")

    def test_sin_declare(self):
        sql = mj.sin_declare("DECLARE CANTIDAD INT64;\nSET CANTIDAD = 100000;\nSELECT * FROM t WHERE n <= CANTIDAD AND x.CANTIDAD_B = 1")
        self.assertEqual(sql, "SELECT * FROM t WHERE n <= 100000 AND x.CANTIDAD_B = 1")

    def test_normalizar(self):
        self.assertEqual(mj.normalizar_plantilla("{Nombre}, paga ${{valorapagar2}} aqui: {{Linkxxxxxxx}} [Banco]"),
                         "{{Nombre Cliente}}, paga ${{Valor a pagar 2}} aqui: {{Link}} {{Nombre Banco}}")
        texto = mj.normalizar_plantilla("[Operador]: {{nombre}} de {{empresa}} cc {{cc}} {{Linkkkkkkk}}")
        self.assertEqual(texto, "{{Segmento}}: {{Nombre Cliente}} de {{empresa}} cc {{cc}} {{Link}}")
        self.assertEqual(mj.variables_prestadas(texto), ["empresa", "cc"])


class TestArchivo(unittest.TestCase):
    def setUp(self):
        self.base = [
            {"Telefono_1": "3001234567", "Name": "MARIA PEREZ", "Contacto__c": "003A", "Cuota_inicial": 552000,
             "Fecha_Cuota_Inicial__c_1": "2026-12-15", "Entidad_principal": "BANCOLOMBIA3P2",
             "LEY_CONTACTO": "CONTACTO SIN AUTORIZACION", "EMPRESA": "ACME SAS"},
            {"Telefono_1": "573001234567", "Name": "Repetida", "Contacto__c": "003B", "Cuota_inicial": 1,
             "Fecha_Cuota_Inicial__c_1": "2026-12-15", "Entidad_principal": "X", "LEY_CONTACTO": "", "EMPRESA": "B"},
            {"Telefono_1": "6011234567", "Name": "Fijo", "Contacto__c": "003C", "Cuota_inicial": 1,
             "Fecha_Cuota_Inicial__c_1": "", "Entidad_principal": "X", "LEY_CONTACTO": "", "EMPRESA": "C"},
            {"Telefono_1": "3109999999", "Name": "Bloq", "Contacto__c": "003D", "Cuota_inicial": 1,
             "Fecha_Cuota_Inicial__c_1": "2026-12-15", "Entidad_principal": "X", "LEY_CONTACTO": "SOLO EMAIL", "EMPRESA": "D"},
            {"Telefono_1": "3118888888", "Name": "Ya", "Contacto__c": "003E", "Cuota_inicial": 1,
             "Fecha_Cuota_Inicial__c_1": "2026-12-15", "Entidad_principal": "X", "LEY_CONTACTO": "", "EMPRESA": "E"},
        ]
        self.envio = {"id_campana": "RECORI3", "id_mensaje": "RECO3-PAG01", "nombre": "Recordatorios -3 12-12-2026 SMS",
                      "link": "https://qnt.com.co/pagos-qnt/"}

    def test_mapeo_sugerido(self):
        m = mj.mapeo_sugerido(list(self.base[0]), "SMS")
        self.assertEqual(m["Celular"], "Telefono_1")
        self.assertEqual(m["Nombre Cliente"], "Name")
        self.assertEqual(m["Id Cliente"], "Contacto__c")
        self.assertEqual(m["Valor a pagar"], "Cuota_inicial")
        self.assertEqual(m["Fecha de Pago"], "Fecha_Cuota_Inicial__c_1")
        self.assertEqual(m["Nombre Banco"], "Entidad_principal")
        self.assertNotIn("Id Campaña", m)
        guardado = mj.mapeo_sugerido(list(self.base[0]), "SMS", {"Valor a pagar": "EMPRESA"})
        self.assertEqual(guardado["Valor a pagar"], "EMPRESA")

    def test_armar_y_separar(self):
        m = mj.mapeo_sugerido(list(self.base[0]), "SMS")
        filas = mj.armar_filas(self.base, m, "SMS", self.envio, FORMATOS)
        f = filas[0]
        self.assertEqual(f["Celular"], "3001234567")
        self.assertEqual(f["Nombre Cliente"], "Maria")
        self.assertEqual(f["Valor a pagar 2"], "552.000")
        self.assertEqual(f["Fecha de Pago 2"], "15/12/2026")
        self.assertEqual(f["Nombre Banco"], "BANCOLOMBIA")
        self.assertEqual((f["Id Campaña"], f["Id Mensaje"], f["Link"]), ("RECORI3", "RECO3-PAG01", "https://qnt.com.co/pagos-qnt/"))
        self.assertEqual(filas[1]["Celular"], "3001234567")    # 57 + celular
        texto = mj.normalizar_plantilla("Hola {{Nombre}}, paga ${{valorapagar2}} el {{Fecha}} {{empresa}}")
        prestadas = {"empresa": "Descripcion Campaña"}
        mj.aplicar_prestadas(filas, prestadas)
        self.assertEqual(f["Descripcion Campaña"], "ACME SAS")
        quedan, quitados = mj.separar(filas, "SMS", texto, prestadas, bloqueados=set(), ya_hoy={"3118888888"})
        self.assertEqual([q["Id Cliente"] for q in quedan], ["003A"])
        self.assertEqual(quitados, {"Repetido en esta base": 1, "Sin celular válido": 1,
                                    "Ley de contacto": 1, "Ya recibió hoy": 1})
        self.assertEqual(mj.texto_mensaje(quedan[0], texto, prestadas), "Hola Maria, paga $552.000 el 15/12/2026 ACME SAS")
        _, sin_quitar = mj.separar(filas, "SMS", texto, prestadas, ya_hoy={"3118888888"}, quitar_ya_hoy=False)
        self.assertNotIn("Ya recibió hoy", sin_quitar)

    def test_excel_y_control(self):
        import openpyxl
        m = mj.mapeo_sugerido(list(self.base[0]), "SMS")
        filas = mj.armar_filas(self.base[:1], m, "SMS", self.envio, FORMATOS)
        filas = mj.control_al_final(filas, [{"telefono": "3005550000", "nombre": "Oscar"}, {"telefono": "123"}], "SMS", self.envio)
        self.assertEqual(len(filas), 2)
        libro = openpyxl.load_workbook(io.BytesIO(mj.excel_cocom(filas, "SMS")))
        hoja = libro["Base SMS"]
        self.assertEqual([c.value for c in hoja[1]], list(mj.COLUMNAS_COCOM))
        self.assertEqual(hoja.max_row, 3)
        self.assertEqual(hoja.cell(3, 1).value, "3005550000")

    def test_mail(self):
        base = [{"email_1": "Ana@Correo.com ", "NombreCompleto": "ANA MARIA PEREZ", "Name": "ANA", "Contacto__c": "1",
                 "LEY_CONTACTO": "SOLO TELEFONO"},
                {"email_1": "malo@", "NombreCompleto": "B", "Contacto__c": "2", "LEY_CONTACTO": ""},
                {"email_1": "ok@x.co", "NombreCompleto": "LUIS GOMEZ", "Contacto__c": "3", "LEY_CONTACTO": ""}]
        m = mj.mapeo_sugerido(list(base[0]), "MAIL")
        self.assertEqual(m["Correo"], "email_1")
        self.assertEqual(m["Nombre Cliente"], "NombreCompleto")
        filas = mj.armar_filas(base, m, "MAIL", {"nombre": "X 12-12-2026 MAIL 1"}, FORMATOS)
        quedan, quitados = mj.separar(filas, "MAIL", "Hola {{Nombre Cliente}}", {})
        self.assertEqual([q["Correo"] for q in quedan], ["ok@x.co"])
        self.assertEqual(quedan[0]["Nombre Cliente"], "Luis Gomez")
        self.assertEqual(quitados, {"Ley de contacto": 1, "Sin correo válido": 1})
        libro_bytes = mj.excel_cocom(quedan, "MAIL")
        import openpyxl
        self.assertEqual(openpyxl.load_workbook(io.BytesIO(libro_bytes)).sheetnames, ["Base Mail"])

    def test_bitacora(self):
        fila = mj.fila_bitacora({"canal": "SMS", "nombre": "N", "id_campana": "APOC-01", "id_mensaje": "APODIG-PBX13",
                                 "operador": "AZUL", "texto": "t", "cantidad": 1318}, datetime(2026, 12, 11, 8, 43))
        self.assertEqual(fila, ["11-12-2026", "8:43 AM", "SMS", "N", "APOC-01", "APODIG-PBX13", "AZUL", "t", "1318"])
        self.assertEqual(mj.id_hoja("https://docs.google.com/spreadsheets/d/1Up6Svd_x-9/edit?gid=1"), "1Up6Svd_x-9")


if __name__ == "__main__":
    unittest.main()
