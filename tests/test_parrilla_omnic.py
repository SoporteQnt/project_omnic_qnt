"""Reglas puras de la parrilla de mensajería (parrilla_omnic.py). python -m unittest tests.test_parrilla_omnic -v"""
import os
import sys
import unittest
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import mensajeria as mj  # noqa: E402
import parrilla_omnic as po  # noqa: E402

DIA = date(2026, 12, 18)


class TestParrilla(unittest.TestCase):
    def test_cta_de_id(self):
        self.assertEqual(po.cta_de_id("APODIG-PBX40"), "PBX")
        self.assertEqual(po.cta_de_id("APOJUD-WS18"), "WS")
        self.assertEqual(po.cta_de_id("apodig-land03"), "LAND")
        self.assertEqual(po.cta_de_id("APODIG-PAG01"), "PAG")
        self.assertEqual(po.cta_de_id("APOX-OPBX2"), "PBX")
        self.assertEqual(po.cta_de_id("APOC-01"), "")

    def test_nombre_y_linea_id(self):
        self.assertEqual(po.campana_sin_fecha("APOYO AZUL TODAVIA PESA 18-12-2026 SMS"), "APOYO AZUL TODAVIA PESA")
        self.assertEqual(po.nombre_campana("apoyo jud  perdido", DIA), "APOYO JUD PERDIDO 18-12-2026 SMS")
        self.assertEqual(po.linea_id(DIA, "APOYO EXT VOLUNTAD JUN-AGO 18-12-2026 SMS"), "20261218-APOYO-EXT-VOLUNTAD-JUN-AGO")

    def test_links(self):
        self.assertEqual(po.link_whatsapp("3224317940"), "https://wa.me/573224317940")
        self.assertEqual(po.link_de("PBX"), po.LINK_CTA["PBX"])
        self.assertEqual(po.link_de("WS"), "")
        self.assertEqual(po.link_de("WS", "320 262 9550"), "https://wa.me/573202629550")

    def test_errores(self):
        l = po.normalizar_linea({"campana": "APOYO JUD X", "id_mensaje": "APOJUD-WS20",
                                 "texto": "COBRO DIRECTO: [Nombre], escribanos: [link]"}, DIA, "omnic", "yo")
        self.assertTrue(any("WhatsApp" in e for e in po.errores_linea(l)))
        l["link"] = "3202629550"
        self.assertEqual(po.errores_linea(l), [])
        l2 = po.normalizar_linea({"campana": "A", "id_mensaje": "APOC-01", "texto": "x"}, DIA, "omnic", "yo")
        self.assertTrue(po.errores_linea(l2))

    def test_plantilla_y_texto(self):
        linea = po.normalizar_linea({"campana": "APOYO BLACK X", "id_mensaje": "APOSAT-PBX43",
                                     "texto": "[Operador]: [Nombre], pague el [Porcentaje] de su deuda [Banco]. Llame o [link]"},
                                    DIA, "omnic", "yo")
        plantilla = po.plantilla_linea(linea)
        self.assertIn("COBRO DIRECTO:", plantilla)
        self.assertIn("{{Nombre Cliente}}", plantilla)
        self.assertIn(po.LINK_CTA["PBX"], plantilla)
        base = [{"Celular": "3001234567", "Nombre Cliente": "JUAN CARLOS", "Id Cliente": "003X", "Porcentaje": "20%",
                 "Nombre Banco": "BANCO DE BOGOTA", "Anos": 5.0}]
        mapeo = {c: c for c in mj.COLUMNAS_COCOM if c in base[0]}
        filas = mj.armar_filas(base, mapeo, "SMS", {"id_mensaje": "APOSAT-PBX43"}, {})
        texto = mj.texto_mensaje(filas[0], plantilla, {})
        self.assertTrue(texto.startswith("COBRO DIRECTO: Juan, pague el 20%"), texto)
        anos = mj.texto_mensaje(filas[0], mj.normalizar_plantilla("[años] años"), {})
        self.assertEqual(anos, "5 años")

    def test_partes_y_fragmento(self):
        self.assertEqual(po.partes_sms("a" * 160), 1)
        self.assertEqual(po.partes_sms("a" * 161), 2)
        self.assertEqual(po.partes_sms("á" * 70), 1)
        self.assertEqual(po.partes_sms("á" * 71), 2)
        self.assertEqual(po.fragmento("[Operador]: AVISO [Nombre]: pague solo el [Porcentaje] de su deuda"),
                         "COBRO DIRECTO: AVISO %: PAGUE SOLO EL % DE SU DEUDA")
        self.assertEqual(po.fragmento("[Nombre], tu deuda [Banco] pesa más"), "%, TU DEUDA % PESA MAS")
        self.assertEqual(po.fragmento("[Nombre] [link]"), "")

    def test_control_estable(self):
        filas = [{"contacto": f"C{i}", "celular": "", "correo": "", "grupo": "envio", "datos": {}} for i in range(2000)]
        env, ctl = po.separar_control(filas, 0.1, "L1")
        self.assertEqual(len(env) + len(ctl), 2000)
        self.assertTrue(150 < len(ctl) < 250)
        env2, ctl2 = po.separar_control(filas, 0.1, "L1")
        self.assertEqual([c["contacto"] for c in ctl], [c["contacto"] for c in ctl2])
        self.assertEqual(po.separar_control(filas, 0, "L1")[1], [])

    def test_filas_base(self):
        filas = [{"Celular": 3001234567.0, "Id Cliente": "003A", "Nombre Cliente": "ANA"},
                 {"Celular": "Celular", "Id Cliente": "Id Cliente", "Nombre Cliente": "Nombre Cliente"}]
        b = po.filas_base(filas)
        self.assertEqual(len(b), 1)
        self.assertEqual(b[0]["celular"], "3001234567")
        self.assertEqual(b[0]["contacto"], "003A")

    def test_resumen_linea(self):
        r = po.resumen_linea({"cta": "PBX", "env_clientes": 1000, "env_inbound": 30, "ctl_clientes": 100, "ctl_inbound": 1})
        self.assertEqual(r["tasa_cta"], 3.0)
        self.assertEqual(r["tasa_cta_control"], 1.0)
        self.assertEqual(r["efecto"], 2.0)
        r2 = po.resumen_linea({"cta": "LAND", "env_clientes": 100, "env_clic": 5})
        self.assertEqual(r2["tasa_cta"], 5.0)
        self.assertIsNone(r2["efecto"])


if __name__ == "__main__":
    unittest.main()
