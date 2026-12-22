"""Programaciones › Centro de control: a qué operación y operador va cada programación y puente."""
import unittest

import centro_control as cc

SATELITES = {"QNT_COBRO", "CYC", "AYS", "AVALOGIC"}


def operacion(o):
    """Copia mínima de informe_marcador.operacion (que importa BigQuery)."""
    o = (o or "").strip().upper()
    if o.startswith("DIGITAL"):
        return "DIGITAL"
    if o in SATELITES:
        return "SATELITES"
    if "MANT" in o:
        return "MANTENIMIENTO"
    if o.startswith("QNT_RBK"):
        return "RBK"
    if o in ("QNT_JUD", "QNT_PERSONA_JURIDICA"):
        return "JURIDICO"
    if o == "QNT_RECAUDO":
        return "RECAUDO"
    return "OTROS"


class AsignarProgramacion(unittest.TestCase):
    def test_operadores_de_la_consulta(self):
        p = cc.anotar_programacion({"nombre": "ESTRATEGIA 1 A 10 MILLONES",
                                    "consulta": "SELECT * FROM t WHERE Operador IN ('QNT_JUD','QNT_PERSONA_JURIDICA') "
                                                "AND Estado = 'CLIENTE CONTACTADO' AND f >= '2026-12-01'"}, operacion)
        self.assertEqual(p["operaciones"], ["JURIDICO"])
        self.assertEqual(p["operadores"], {"JURIDICO": ["QNT_JUD", "QNT_PERSONA_JURIDICA"]})
        self.assertTrue(p["adivinada"])

    def test_operadores_de_mantenimiento(self):
        p = cc.anotar_programacion({"nombre": "MAN mañana", "consulta":
                                    "where operador in ('MANTENIMIENTO-ESP-QNT', 'MANTENIMIENTO-QNT-MORAS-ALTAS')"}, operacion)
        self.assertEqual(p["operaciones"], ["MANTENIMIENTO"])
        self.assertEqual(p["operadores"]["MANTENIMIENTO"], ["MANTENIMIENTO-ESP-QNT", "MANTENIMIENTO-QNT-MORAS-ALTAS"])

    def test_sin_operador_usa_el_nombre(self):
        p = cc.anotar_programacion({"nombre": "RBK · Perdidos recientes", "consulta": "select 1"}, operacion)
        self.assertEqual(p["operaciones"], ["RBK"])
        self.assertEqual(p["operadores"], {})

    def test_nada_queda_en_otros_no_adivinada(self):
        p = cc.anotar_programacion({"nombre": "Prueba", "consulta": "select 'hola'"}, operacion)
        self.assertEqual(p["operaciones"], ["OTROS"])
        self.assertFalse(p["adivinada"])

    def test_varias_operaciones(self):
        p = cc.anotar_programacion({"nombre": "x", "consulta": "in ('DIGITAL_1','QNT_RBK_2')"}, operacion)
        self.assertEqual(p["operaciones"], ["DIGITAL", "RBK"])

    def test_palabras_sueltas_no_confunden(self):
        self.assertEqual(cc.operaciones_por_palabras("Manual de mañana"), [])
        self.assertEqual(cc.operaciones_por_palabras("MAN · Caídos"), ["MANTENIMIENTO"])
        self.assertEqual(cc.operaciones_por_palabras("SAT perdidos"), ["SATELITES"])


    def test_programacion_de_un_flujo(self):
        p = cc.anotar_programacion({"nombre": "FLUJO 7 P1 PREDICTIVO", "consulta": "select 1"}, operacion,
                                   [{"id": 7, "operacion": "JURIDICO", "puentes": []}])
        self.assertEqual(p["operaciones"], ["JURIDICO"])


class AsignarPuente(unittest.TestCase):
    FLUJOS = [{"id": 8, "operacion": "RBK", "puentes": [12]}, {"id": 6, "operacion": "OTRA", "puentes": []}]

    def test_flujo_por_nombre(self):
        p = cc.anotar_puente({"id": 99, "propia": False, "nombre": "Flujo 8 · P1 → P2", "rutas": []},
                             operacion, self.FLUJOS)
        self.assertEqual(p["operaciones"], ["RBK"])

    def test_flujo_por_id_solo_en_este_pc(self):
        propio = cc.anotar_puente({"id": 12, "propia": True, "nombre": "Puente x"}, operacion, self.FLUJOS)
        otro = cc.anotar_puente({"id": 12, "propia": False, "nombre": "Puente x"}, operacion, self.FLUJOS)
        self.assertEqual(propio["operaciones"], ["RBK"])
        self.assertEqual(otro["operaciones"], ["OTROS"])

    def test_flujo_otra(self):
        p = cc.anotar_puente({"id": 1, "nombre": "Flujo 6 · P1 → P2"}, operacion, self.FLUJOS)
        self.assertEqual(p["operaciones"], ["OTROS"])
        self.assertTrue(p["adivinada"])

    def test_rutas(self):
        p = cc.anotar_puente({"id": 16, "nombre": "Reparto", "rutas": [
            {"clave": "RBK"}, {"clave": "DIGITAL"}, {"clave": "AVALOGIC"}, {"clave": "QNT_COBRO"}]}, operacion, [])
        self.assertEqual(p["operaciones"], ["RBK", "DIGITAL", "SATELITES"])


if __name__ == "__main__":
    unittest.main()
