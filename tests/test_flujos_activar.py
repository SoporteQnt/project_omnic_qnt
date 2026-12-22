"""Reglas de «Activar» un flujo (flujos_activar.py): plan de hoy, sin EstaQ ni BigQuery."""
import unittest

import flujos_activar as fa
import flujos_seguimiento as fs

AJUSTES = {"general": dict(fs.GENERAL_DEFECTO),
           "operaciones": {"RBK": {"activa": True, "skill": "9020", "campana_destino": "", "lineas": 5,
                                   "reintentos": 4, "remarcado_min": 5, "codigo": "RBK"}},
           "operadores": {}}
SQL = "SELECT Contacto__c, tel1, tel2 FROM t"


def flujo_rodri():
    """«Contacto positivos del teléfono dos del IVR» (rodri 07/12/2026)."""
    pasos = fs.normalizar_pasos([
        {"nombre": "Predictivo contacto", "canal": "Predictivo", "crear": True, "hora": "07:00", "consulta": SQL,
         "ramas": [{"resultados": ["Desconectado"], "destino": 2}]},
        {"nombre": "Teléfono 2 por IVR", "canal": "IVR mudo", "crear": True, "telefono": 2, "hora": "11:00",
         "ramas": [{"resultados": ["Efectiva Audio 1", "Cola Opcion (Marco 1)"], "destino": 4},
                   {"resultados": ["Marcado, no contestado", "Ocupado"], "destino": 3}]},
        {"nombre": "IVR informativo", "canal": "IVR audio", "campanas": ["181598"], "hora": "14:30"},
        {"nombre": "Predictivo teléfono 2", "canal": "Predictivo", "crear": True, "telefono": 2,
         "hora": "Puente cada 3 min"}])
    return {"id": 7, "nombre": "x", "operacion": "RBK", "pasos": pasos}


class Plan(unittest.TestCase):
    def test_flujo_de_rodri(self):
        pl = fa.plan(flujo_rodri(), AJUSTES, "06:50")
        self.assertEqual(pl["faltan"], [])
        crear = [c for c in pl["campanas"] if c["crear"]]
        self.assertEqual([c["paso"] for c in crear], [0, 1, 3])
        self.assertEqual(crear[0]["skill"], "9020")          # de la ruedita
        self.assertEqual(crear[0]["lineas"], 5)
        self.assertEqual(crear[0]["tipo_marcado"], "predictivo")
        self.assertEqual(crear[1]["tipo_marcado"], "audio")  # IVR mudo = audio con silencio
        self.assertEqual(pl["campanas"][2]["id"], "181598")
        self.assertEqual(pl["carga"]["hora"], "07:00")
        b = {(x["de"], x["a"]): x for x in pl["puentes"]}
        self.assertEqual(set(b), {(0, 1), (1, 3), (1, 2)})
        self.assertEqual(b[(0, 1)]["fuente"], "consulta")    # desconectado → teléfono 2 (BigQuery)
        self.assertEqual(b[(0, 1)]["telefono"], 2)
        self.assertEqual(b[(0, 1)]["hora_inicio"], "11:00")  # espera al corte del paso 2
        self.assertEqual(b[(1, 3)]["fuente"], "ivr")         # contestó, mismo teléfono: en vivo
        self.assertEqual(b[(1, 2)]["fuente"], "consulta")    # no contestó: con BigQuery
        self.assertEqual(b[(1, 2)]["hora_inicio"], "14:30")
        self.assertTrue(fa.texto_plan(pl, flujo_rodri()["pasos"]))

    def test_hora_pasada_arranca_ya(self):
        pl = fa.plan(flujo_rodri(), AJUSTES, "12:00")
        self.assertEqual(pl["campanas"][0]["hora"], "12:00")
        self.assertIsNone({(x["de"], x["a"]): x for x in pl["puentes"]}[(0, 1)]["hora_inicio"])

    def test_sin_skill_no_activa(self):
        aj = {**AJUSTES, "operaciones": {"RBK": {**AJUSTES["operaciones"]["RBK"], "skill": ""}}}
        self.assertTrue(any("skill" in x for x in fa.plan(flujo_rodri(), aj, "06:50")["faltan"]))

    def test_paso1_crear_sin_consulta(self):
        f = flujo_rodri()
        f["pasos"][0]["consulta"] = ""
        self.assertTrue(any("consulta" in x for x in fa.plan(f, AJUSTES, "06:50")["faltan"]))

    def test_mixto_crea_un_predictivo_por_operacion(self):
        aj = {"general": dict(fs.GENERAL_DEFECTO), "operadores": {},
              "operaciones": {"RBK": dict(AJUSTES["operaciones"]["RBK"], campana_destino="181542"),
                              "JURIDICO": dict(AJUSTES["operaciones"]["RBK"], skill="9028",
                                               campana_destino="181531", codigo="JUR")}}
        f = flujo_rodri()
        f["operacion"] = "OTRA"
        pl0 = fa.plan(f, aj, "06:50")   # paso 1 de varias operaciones: la carga va por un puente que reparte
        self.assertEqual(pl0["faltan"], [])
        self.assertTrue(pl0["carga"]["por_operacion"])
        f["pasos"][0]["skill"] = "9020"
        pl = fa.plan(f, aj, "06:50")
        self.assertEqual(pl["faltan"], [])
        self.assertEqual([g["skill"] for g in pl["campanas"][3]["grupos"]], ["9020", "9028"])
        self.assertTrue([b for b in pl["puentes"] if b["a"] == 3][0]["rutas"])

    def test_destino_operacion_y_sms(self):
        aj = {"general": dict(fs.GENERAL_DEFECTO), "operadores": {},
              "operaciones": {"RBK": dict(AJUSTES["operaciones"]["RBK"], campana_destino="181542")}}
        pasos = fs.normalizar_pasos([
            {"nombre": "IVR", "canal": "IVR mudo", "crear": True, "hora": "08:00", "consulta": SQL,
             "ramas": [{"resultados": ["Efectiva Audio 1"], "destino": 2},
                       {"resultados": ["Marcado, no contestado"], "destino": 3}]},
            {"nombre": "Pred", "canal": "Predictivo", "destino_operacion": True},
            {"nombre": "SMS", "canal": "SMS", "mensaje": "Hola {{nombre}}", "hora": "15:00"}])
        pl = fa.plan({"id": 1, "operacion": "OTRA", "pasos": pasos}, aj, "07:00")
        self.assertEqual(pl["faltan"], [])
        self.assertEqual(pl["campanas"][1]["rutas"], [{"clave": "RBK", "campana": "181542"}])
        self.assertTrue(pl["puentes"][0]["rutas"])
        self.assertEqual(len(pl["sms"]), 1)
        self.assertEqual(pl["sms"][0]["hora"], "15:00")
        self.assertEqual(len(pl["puentes"]), 1)

    def test_ruedita_cruzada(self):
        with self.assertRaises(ValueError):
            fs._ajuste_campana({"skill": "181542", "campana_destino": "9020"}, "RBK")

    def test_buscar_sin_id_no(self):
        f = flujo_rodri()
        f["pasos"][2] = {**f["pasos"][2], "campanas": [], "buscar": "INFORMATIVO"}
        self.assertTrue(any("ID" in x for x in fa.plan(f, AJUSTES, "06:50")["faltan"]))


class Piezas(unittest.TestCase):
    def test_nombre(self):
        n = fa.nombre_campana({"id": 7}, {"nombre": "Teléfono 2 por IVR"}, 2)
        self.assertEqual(n, "FLUJO 7 P2 TELEFONO 2 POR IVR")
        self.assertLessEqual(len(fa.nombre_campana({"id": 7}, {"nombre": "x" * 90}, 2)), fa.MAX_NOMBRE)
        self.assertEqual(fa.nombre_campana({"id": 7}, {"codigo": "RBK-CONT-PRED-1"}, 1), "RBK-CONT-PRED-1")

    def test_consulta_rama(self):
        mismo = fa.consulta_rama(["1"], ["Marcado, no contestado"], 1, 1)
        self.assertIn("m.marcado AS tel1", mismo)
        otro = fa.consulta_rama(["1", "2"], ["Desconectado"], 1, 2)
        self.assertIn("Omnic_Telefonos_Cliente", otro)
        self.assertIn("SAFE_OFFSET(0)] AS tel1", otro)
        self.assertIn("SAFE_OFFSET(1)] AS tel2", otro)   # teléfonos 2 y 3
        self.assertIn("SAFE_OFFSET(1)] AS tel1", fa.consulta_rama(["1"], ["Desconectado"], 1, 3))
        self.assertIn("m.marcado AS tel1", fa.consulta_rama(["1"], ["Ocupado"], 2, 1))   # contestó/ocupado en el 2
        self.assertNotIn("';", fa.consulta_rama(["1'; DROP"], ["x'"], 1, 1).replace("''", ""))
        try:
            import sqlglot
            for q in (mismo, otro):
                sqlglot.parse_one(q, read="bigquery")
        except ImportError:
            pass

    def test_audio(self):
        a = fa.audio_silencio(1)
        self.assertTrue(a.startswith(b"RIFF") and b"WAVE" in a[:12])
        self.assertEqual(len(a), 44 + 16000)

    def test_hora(self):
        self.assertEqual(fa.hora_de("8:05"), "08:05")
        self.assertIsNone(fa.hora_de("Puente cada 3 min"))


if __name__ == "__main__":
    unittest.main()
