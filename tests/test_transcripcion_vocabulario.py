"""Reglas puras de la transcripción (02/12/2026): corrección de «QNT» y orden de la cola con la lista
prioritaria. python -m unittest tests.test_transcripcion_vocabulario -v (no importa backend ni app)."""
import unittest

import services.transcripcion_llamadas as tl


class CorregirVocabulario(unittest.TestCase):
    def test_formas_de_qnt(self):
        casos = {
            "le habla Jim Coronado de Cuenete, ¿cómo se encuentra?": "le habla Jim Coronado de QNT, ¿cómo se encuentra?",
            "la habla de la barra de cuénete.": "la habla de la barra de QNT.",
            "analista de Cúnete. Ah": "analista de QNT. Ah",
            "analista financiera para Cónete,": "analista financiera para QNT,",
            "Emily González de Conete, ¿cómo": "Emily González de QNT, ¿cómo",
            "la entidad de QNP, que": "la entidad de QNT, que",
            "Bienvenido a QNC a hablar": "Bienvenido a QNT a hablar",
            "ejecutivo de QNK. ¿Me": "ejecutivo de QNT. ¿Me",
            "de QNTE con asignación": "de QNT con asignación",
            "de QNTA. Señora": "de QNT. Señora",
            "ejecutivo de QNTM. Señora": "ejecutivo de QNT. Señora",
            "comunicando de QNTs para": "comunicando de QNT para",
            "con el antiguo de QnTen, como": "con el antiguo de QNT, como",
            "Nos estamos comunicando de Q&A, en": "Nos estamos comunicando de QNT, en",
            "para Q&T. ¿Cómo": "para QNT. ¿Cómo",
            "donde perdón q nt estamos": "donde perdón QNT estamos",
            "somos de Q.N.T. y lo": "somos de QNT y lo",
            "de QNT. ¿Cómo te encuentras": "de QNT. ¿Cómo te encuentras",
        }
        for antes, despues in casos.items():
            self.assertEqual(tl.corregir_vocabulario(antes), despues, antes)

    def test_no_toca_palabras_reales(self):
        for texto in ("cuando ya cuente con el recurso lo ideal", "el señor Gonzalo Alberto Conte",
                      "que quede claro, que nos comuniquen", "la cuneta de la calle", "conecte el cargador",
                      "Banco de Bogotá y Bancolombia", "¿qué necesita?"):
            self.assertEqual(tl.corregir_vocabulario(texto), texto)

    def test_limpiar_corrige_texto_y_segmentos(self):
        r = tl.limpiar([(0.0, 3.0, "Buenos días, le habla Carlos de Cuenete."),
                        (3.0, 6.0, "¿Con quién? De QNTE, sobre su obligación con Bancolombia.")], 6.0, tl.PISTA_VOCABULARIO)
        self.assertEqual(r["transcripcion"], "Buenos días, le habla Carlos de QNT. ¿Con quién? De QNT, sobre su "
                                             "obligación con Bancolombia.")
        self.assertIn("[0.0-3.0] Buenos días, le habla Carlos de QNT.", r["segmentos"])
        self.assertEqual(r["estado"], "OK")


class ColaConPrioridad(unittest.TestCase):
    def item(self, uid, skill, fecha, prioridad=None):
        cdr = {"uniqueid": uid, "fecha_hora": f"{fecha} 10:00:00", "hablado_cdr_s": 60}
        if prioridad:
            cdr["prioridad"] = prioridad
        return tl._item(fecha, skill, uid, f"{uid}.wav", cdr)

    def test_la_lista_prioritaria_va_primero_de_cualquier_skill(self):
        cola = tl._Cola({"9028": 0, "9008": 1}, {"3.3": {"motivo": "NO_LOCALIZADO no contesta"}})
        cola.agregar([self.item("1.1", "9028", "2026-12-01"), self.item("2.2", "9008", "2026-12-01"),
                      self.item("3.3", "9008", "2026-11-30"),                         # en la lista de esta corrida
                      self.item("4.4", "9024", "2026-11-28", "NO_LOCALIZADO sin gestión")])  # marcada en cdr.json
        orden = []
        while (it := cola.sacar()) is not None:
            orden.append((it["uniqueid"], it.get("prioridad")))
        self.assertEqual([u for u, _ in orden], ["3.3", "4.4", "1.1", "2.2"])
        self.assertEqual(orden[0][1], "NO_LOCALIZADO no contesta")
        self.assertEqual(orden[1][1], "NO_LOCALIZADO sin gestión")
        self.assertIsNone(orden[2][1])

    def test_la_fila_lleva_el_motivo(self):
        it = self.item("5.5", "9024", "2026-12-01", "NO_LOCALIZADO no contesta")
        self.assertEqual(tl._fila(it["cdr"], it["fecha"], "medium")["prioridad"], "NO_LOCALIZADO no contesta")
        self.assertIsNone(tl._fila(self.item("6.6", "9008", "2026-12-01")["cdr"], "2026-12-01", "small")["prioridad"])

    def test_config_prioridad(self):
        cfg = tl.leer_config({"transcripcion": {"prioridad": {"modelo": "large-v3-turbo"}}})
        self.assertEqual(cfg["prioridad"], {"activo": True, "modelo": "large-v3-turbo", "min_hablado_s": 30})
        self.assertEqual(tl.leer_config({})["prioridad"]["modelo"], "medium")


if __name__ == "__main__":
    unittest.main()
