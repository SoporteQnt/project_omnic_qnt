"""Reglas puras de Performance › Ritmo de recaudo y Flujos. Sin BigQuery ni Flask.

python -m unittest tests.test_ritmo_recaudo -v
"""
import unittest
from datetime import date

import flujos_seguimiento as fs
import puente_ivr as pi
import ritmo_recaudo as rr

SQL1 = "SELECT Contacto__c, tel1 FROM t"


def con_consulta(f):
    """La receta deja la consulta del paso 1 para que la persona la ponga; las pruebas le ponen una."""
    f["pasos"][0]["consulta"] = SQL1
    return f

LUNES = date(2026, 12, 7)
SABADO = date(2026, 12, 5)


def calc(dias, bloques=()):
    """Salida mínima de cumplimiento.calcular: dias con b {bloque: [meta, rec]}."""
    return {"dias": [{"fecha": f, "b": b} for f, b in dias], "bloques": list(bloques)}


class Curva(unittest.TestCase):
    def test_linea_recta_lunes(self):
        self.assertEqual(rr.parte_esperada(LUNES, 7 * 60), 0.0)
        self.assertAlmostEqual(rr.parte_esperada(LUNES, 12 * 60), 5 / 12)
        self.assertEqual(rr.parte_esperada(LUNES, 20 * 60), 1.0)

    def test_sabado_8_a_15(self):
        self.assertEqual(rr.parte_esperada(SABADO, 8 * 60), 0.0)
        self.assertAlmostEqual(rr.parte_esperada(SABADO, 12 * 60), 4 / 7)
        self.assertEqual(rr.parte_esperada(SABADO, 15 * 60), 1.0)

    def test_curva_medida_interpola(self):
        curva = {"7": 0, "12": 0.6, "19": 1}
        self.assertAlmostEqual(rr.parte_esperada(LUNES, 12 * 60, curva), 0.6)
        self.assertAlmostEqual(rr.parte_esperada(LUNES, 9 * 60 + 30, curva), 0.3)
        self.assertEqual(rr.parte_esperada(LUNES, 6 * 60, curva), 0)


class Estado(unittest.TestCase):
    def test_semaforo(self):
        self.assertEqual(rr.estado(100, 100), "bien")
        self.assertEqual(rr.estado(90, 100), "atencion")
        self.assertEqual(rr.estado(50, 100), "apretar")
        self.assertEqual(rr.estado(50, 0), "sin_meta")


class MejorMes(unittest.TestCase):
    def test_mismo_dia_habil(self):
        hist = {"2026-10": calc([("2026-10-01", {"RBK": [0, 5]}), ("2026-10-02", {"RBK": [0, 7]}),
                                 ("2026-10-03", {"RBK": [0, 9]})]),
                "2026-11": calc([("2026-11-03", {"RBK": [0, 4]}), ("2026-11-04", {"RBK": [0, 4]})])}
        habiles = {"2026-10": [date(2026, 10, 1), date(2026, 10, 2), date(2026, 10, 3)],
                   "2026-11": [date(2026, 11, 3), date(2026, 11, 4)]}
        mm = rr.mejor_mes(hist, "RBK", habiles, 2)
        self.assertEqual(mm["mes"], "2026-10")
        self.assertEqual(mm["dia"], 7)
        self.assertEqual(mm["acumulado"], 12)
        self.assertEqual(mm["total"], 21)

    def test_n_mayor_que_los_dias_del_mes(self):
        hist = {"2026-11": calc([("2026-11-03", {"RBK": [0, 4]})])}
        mm = rr.mejor_mes(hist, "RBK", {"2026-11": [date(2026, 11, 3)]}, 5)
        self.assertEqual(mm["dia_habil"], 1)

    def test_sin_datos(self):
        self.assertIsNone(rr.mejor_mes({"2026-11": calc([])}, "RBK", {}, 1))


class Armar(unittest.TestCase):
    def test_competencias(self):
        hoy = date(2026, 12, 4)
        actual = calc([("2026-12-01", {"JURIDICA": [0, 3e6]}), ("2026-12-04", {"JURIDICA": [0, 4e6]})],
                      [{"id": "JURIDICA", "rec_hoy": 4e6, "meta_hoy": 8e6}])
        hist = {"2026-11": calc([("2026-11-03", {"JURIDICA": [0, 1e6]}), ("2026-11-04", {"JURIDICA": [0, 2e6]}),
                                 ("2026-11-05", {"JURIDICA": [0, 6e6]})])}
        habiles_dic = [date(2026, 12, d) for d in (1, 2, 3, 4, 5)]
        out = rr.armar(actual, hist, hoy, 12 * 60, {"JURIDICA": 10e6}, habiles_dic,
                       {"2026-11": [date(2026, 11, d) for d in (3, 4, 5)]}, {"JURIDICA": "Jurídica y JUD"})
        self.assertEqual(out["dia_habil"], 4)
        op = out["operaciones"][0]
        self.assertEqual(op["rec_hoy"], 4_000_000)
        self.assertEqual(op["acumulado_mes"], 7_000_000)
        comp = {c["clave"]: c for c in op["competencias"]}
        self.assertEqual(comp["propia"]["meta"], 10_000_000)
        self.assertEqual(comp["propia"]["esperado_12"], round(10e6 * 5 / 12))
        self.assertEqual(comp["propia"]["estado"], "atencion")   # 4 M de 4,17 M esperados = 96 %
        self.assertEqual(comp["comite"]["estado"], "bien")       # 4 M de 3,33 M
        self.assertEqual(comp["mejor_mes"]["meta"], 6_000_000)   # su 3.er día hábil (n=4 → último día)
        self.assertEqual(op["mejor_mes"]["acumulado"], 9_000_000)

    def test_mejor_mes_con_base_baja(self):
        # El mejor mes llevaba $0,3 M de $395,8 M a su 3.er día hábil: no se da el «4.768 %».
        hoy = date(2026, 12, 3)
        actual = calc([("2026-12-03", {"JURIDICA": [0, 16e6]})], [{"id": "JURIDICA", "rec_hoy": 16e6}])
        hist = {"2026-09": calc([("2026-09-03", {"JURIDICA": [0, 0.3e6]}), ("2026-09-30", {"JURIDICA": [0, 395.5e6]})])}
        out = rr.armar(actual, hist, hoy, 22 * 60, {}, [date(2026, 12, d) for d in (1, 2, 3)],
                       {"2026-09": [date(2026, 9, d) for d in (1, 2, 3, 30)]}, {"JURIDICA": "Jurídica y JUD"})
        op = out["operaciones"][0]
        self.assertIsNone(op["acumulado_vs_mejor"])
        self.assertTrue(op["mejor_mes_base_baja"])
        # Con base baja, la meta del día del mejor mes es su promedio por día hábil, no los $0,3 M del día.
        comp = {c["clave"]: c for c in op["competencias"]}
        self.assertEqual(comp["mejor_mes"]["meta"], round(395.8e6 / 4))

    def test_omite_bloques_vacios(self):
        out = rr.armar(calc([]), {}, date(2026, 12, 4), 600, {}, [date(2026, 12, 4)], {}, {})
        self.assertEqual(out["operaciones"], [])


class Flujos(unittest.TestCase):
    def test_pasos_validos(self):
        p = fs.normalizar_pasos([{"nombre": "IVR mejor teléfono", "canal": "IVR audio", "campanas": "176411, 176412"},
                                 {"nombre": "Puente", "canal": "Raro", "buscar": "RBK-PERD-PRED"}])
        self.assertEqual(p[0]["campanas"], ["176411", "176412"])
        self.assertEqual(p[1]["canal"], "Otro")
        self.assertEqual(p[1]["buscar"], "RBK-PERD-PRED")

    def test_pasos_invalidos(self):
        with self.assertRaises(ValueError):
            fs.normalizar_pasos([])
        with self.assertRaises(ValueError):
            fs.normalizar_pasos([{"nombre": "x", "campanas": "12a"}])
        with self.assertRaises(ValueError):
            fs.normalizar_pasos([{"nombre": "x", "buscar": "ab"}])

    def test_crear_con_valores_por_defecto(self):
        p = fs.normalizar_pasos([{"nombre": "Mudo", "canal": "IVR mudo", "crear": True}])
        self.assertTrue(p[0]["crear"])
        with self.assertRaises(ValueError):   # doble vía lleva audio: no se crea sola
            fs.normalizar_pasos([{"nombre": "DV", "canal": "Doble vía", "crear": True}])
        p = fs.normalizar_pasos([{"nombre": "Mudo", "canal": "IVR mudo", "crear": True, "campanas": "181127"}])
        self.assertFalse(p[0]["crear"])       # con ID manda el ID

    def test_ramas(self):
        pasos = [{"nombre": "Mudo", "canal": "IVR mudo", "campanas": "1", "ramas": [
                    {"resultados": ["Contestada sin Procesar", "Efectiva Audio 1"], "destino": "2"},
                    {"resultados": ["Desconectado"], "destino": "parar"},
                    {"resultados": ["Maquina Contestadora"], "destino": 3},
                    {"resultados": [], "destino": "2"}]},
                 {"nombre": "DV", "canal": "Doble vía", "campanas": "2"},
                 {"nombre": "Alterno", "canal": "IVR audio", "campanas": "3"}]
        r = fs.normalizar_pasos(pasos)[0]["ramas"]
        self.assertEqual([x["destino"] for x in r], [2, "parar", 3])   # la rama vacía se ignora

    def test_ramas_invalidas(self):
        base = lambda ramas: [{"nombre": "A", "campanas": "1", "ramas": ramas}, {"nombre": "B", "campanas": "2"}]
        for ramas in ([{"resultados": ["Desconectado"], "destino": "1"}],          # al mismo paso
                      [{"resultados": ["Desconectado"], "destino": "5"}],          # no existe
                      [{"resultados": ["Inventado"], "destino": "2"}],             # resultado desconocido
                      [{"resultados": ["Ocupado"], "destino": "2"},
                       {"resultados": ["Ocupado"], "destino": "parar"}]):          # un resultado en dos ramas
            with self.assertRaises(ValueError):
                fs.normalizar_pasos(base(ramas))

    def test_rango(self):
        hoy = date(2026, 12, 4)
        self.assertEqual(fs.rango(date(2026, 12, 1), None, hoy), (date(2026, 12, 1), hoy))
        d, h = fs.rango(date(2026, 1, 1), None, hoy)
        self.assertEqual((h - d).days, fs.MAX_DIAS)
        with self.assertRaises(ValueError):
            fs.rango(date(2026, 12, 10), None, hoy)

    def test_leer_flujo(self):
        f = fs.leer_flujo({"nombre": "RBK · Perdidos", "operacion": "rbk", "desde": "2026-12-04",
                           "pasos": [{"nombre": "IVR", "campanas": ["1"], "consulta": SQL1}]}, date(2026, 12, 4))
        self.assertEqual(f["operacion"], "RBK")
        with self.assertRaisesRegex(ValueError, "falta la consulta"):
            fs.leer_flujo({"nombre": "Flujo x", "pasos": [{"nombre": "IVR", "campanas": ["1"]}]}, date(2026, 12, 4))
        with self.assertRaisesRegex(ValueError, "Contacto__c"):
            fs.leer_flujo({"nombre": "Flujo x", "pasos": [{"nombre": "IVR", "campanas": ["1"], "consulta": "SELECT tel1 FROM t"}]},
                          date(2026, 12, 4))
        with self.assertRaises(ValueError):
            fs.leer_flujo({"nombre": "x", "pasos": []}, date(2026, 12, 4))

    def test_campos_nuevos_del_paso(self):
        p = fs.normalizar_pasos([{"nombre": "Mudo", "canal": "IVR mudo", "crear": True, "codigo": "jur-perd-rec-mudo-1",
                                  "hora": "08:00", "lineas": "3"}])[0]
        self.assertEqual((p["codigo"], p["hora"], p["lineas"]), ("JUR-PERD-REC-MUDO-1", "08:00", 3))
        for malo in ({"codigo": "JUR PERD"}, {"lineas": 0}, {"lineas": "x"}, {"lineas": fs.MAX_LINEAS + 1}):
            with self.assertRaises(ValueError):
                fs.normalizar_pasos([{"nombre": "Mudo", "canal": "IVR mudo", "crear": True, **malo}])

    def test_consulta_y_fuente_del_paso(self):
        sql = "WITH a AS (\r\n  SELECT 1\r\n)\nSELECT * FROM a"
        p = fs.normalizar_pasos([{"nombre": "Base", "canal": "Predictivo", "crear": True, "consulta": sql,
                                  "fuente": "  Consulta   7:00 · BigQuery "}])[0]
        self.assertEqual(p["consulta"], "WITH a AS (\n  SELECT 1\n)\nSELECT * FROM a")   # guarda los saltos de línea
        self.assertEqual(p["fuente"], "Consulta 7:00 · BigQuery")
        self.assertEqual(fs.normalizar_pasos([{"nombre": "x", "canal": "IVR mudo", "crear": True}])[0]["consulta"], "")
        with self.assertRaises(ValueError):
            fs.normalizar_pasos([{"nombre": "x", "canal": "IVR mudo", "crear": True, "consulta": "x" * (fs.MAX_CONSULTA + 1)}])


class AtribucionFlujos(unittest.TestCase):
    def test_comparte_eventos_por_origen_y_deja_ambiguos_aparte(self):
        flujos = [
            {"id": 1, "pasos": [{"campanas": ["101"], "ramas": [{"destino": 2}]},
                                {"campanas": ["900"]}]},
            {"id": 2, "pasos": [{"campanas": ["102"], "ramas": [{"destino": 2}]},
                                {"campanas": ["900"]}]},
            {"id": 3, "pasos": [{"campanas": ["900"]}]},
        ]
        claves = {cliente: pi.clave_cliente(cliente, "") for cliente in ("c1", "c2", "c3", "c4")}
        envios = [
            {"campana_origen": "101", "campana_destino": "900", "clave": claves["c1"]},
            {"campana_origen": "102", "campana_destino": "900", "clave": claves["c2"]},
            {"campana_origen": "999", "campana_destino": "900", "clave": claves["c4"]},
        ]
        eventos = [{"campana_id": "900", "clave": claves[cliente], "contactos": 1,
                    "acuerdos": 1, "valor_acuerdos": valor, "recaudo": pago}
                   for cliente, valor, pago in (("c1", 100, 10), ("c2", 200, 20),
                                                ("c3", 300, 30), ("c4", 400, 40))]

        por_flujo = {fid: fs.atribuir_eventos_compartidos(flujos, eventos, envios, fid)
                     for fid in (1, 2, 3)}

        self.assertEqual(por_flujo[1]["por_campana"]["900"]["valor_acuerdos"], 100)
        self.assertEqual(por_flujo[2]["por_campana"]["900"]["valor_acuerdos"], 200)
        self.assertEqual(por_flujo[3]["por_campana"]["900"]["valor_acuerdos"], 300)
        self.assertEqual(por_flujo[3]["sin_atribuir"]["900"]["valor_acuerdos"], 400)
        self.assertEqual(sum(r["por_campana"]["900"]["acuerdos"] for r in por_flujo.values()), 3)
        self.assertEqual(por_flujo[3]["sin_atribuir"]["900"]["recaudo"], 40)
        self.assertTrue(por_flujo[3]["mostrar_sin_atribuir"])
        self.assertFalse(por_flujo[1]["mostrar_sin_atribuir"])


class Desconectados(unittest.TestCase):
    """Desconectado solo pasa a un paso que marca otro teléfono (rodri 07/12/2026)."""
    def pasos(self, tel2, destino=2):
        return [{"nombre": "P1", "canal": "Predictivo", "campanas": ["1"],
                 "ramas": [{"resultados": ["Desconectado"], "destino": destino}]},
                {"nombre": "P2", "canal": "IVR mudo", "crear": True, "telefono": tel2}]

    def test_mismo_telefono_no(self):
        with self.assertRaisesRegex(ValueError, "mismo teléfono"):
            fs.normalizar_pasos(self.pasos(1))

    def test_telefono_2_si(self):
        self.assertEqual(fs.normalizar_pasos(self.pasos(2))[1]["telefono"], 2)

    def test_dejar_de_marcar_si(self):
        self.assertEqual(fs.normalizar_pasos(self.pasos(1, "parar"))[0]["ramas"][0]["destino"], "parar")

    def test_telefono_fuera_de_rango(self):
        with self.assertRaises(ValueError):
            fs.normalizar_pasos(self.pasos(4))


class Recetas(unittest.TestCase):
    HOY = date(2026, 12, 5)

    def test_cajas_sin_repetir_y_conocidas(self):
        todos = [r for _, _, res in fs.CAJAS for r in res]
        self.assertEqual(len(todos), len(set(todos)))
        self.assertTrue(set(todos) <= {r for r, _ in fs.RESULTADOS})
        self.assertIn("Contestada sin Procesar", dict((k, res) for k, _, res in fs.CAJAS)["no_contesto"])

    def test_todas_las_recetas_se_arman(self):
        for clave, r in fs.RECETAS.items():
            for seg in r["segmentos"]:
                f = fs.armar_receta(clave, "JURIDICO", seg[0], 5, self.HOY)
                fs.leer_flujo(con_consulta(f), self.HOY)   # pasa la misma validación que el formulario

    def test_perdidos(self):
        f = fs.armar_receta("perdidos", "juridico", "rec", 6, self.HOY)
        self.assertEqual(f["nombre"], "Jurídico · Perdidos recientes")
        self.assertEqual([p["codigo"] for p in f["pasos"]],
                         ["JUR-PERD-REC-MUDO-1", "JUR-PERD-REC-MUDO-2", "JUR-PERD-REC-PRED-3", "JUR-PERD-REC-PRED-4"])
        self.assertEqual([p["lineas"] for p in f["pasos"]], [6, 6, 6, 1])   # máquinas siempre 1 línea por debajo
        self.assertTrue(all(p["crear"] for p in f["pasos"]))
        r1 = {x["destino"]: x["resultados"] for x in f["pasos"][0]["ramas"]}
        self.assertIn("Efectiva Audio 1", r1[3])
        self.assertIn("Desconectado", r1[2])
        self.assertEqual(r1[4], ["Maquina Contestadora"])
        # pasos de predictivo: quien habló con el asesor queda «Listo» (también en el 4, rodri 05/12/2026)
        for p in f["pasos"][2:]:
            self.assertEqual(p["ramas"], [{"resultados": ["Predictivo - Contesto Agente"], "destino": "parar"}])

    def test_receta_invalida(self):
        for args in (("nada", "RBK", "REC", 7), ("perdidos", "OTRA", "REC", 7), ("perdidos", "RBK", "XX", 7),
                     ("perdidos", "RBK", "REC", 0)):
            with self.assertRaises(ValueError):
                fs.armar_receta(*args, self.HOY)

    def test_copiar_a_otra_operacion(self):
        f = fs.armar_receta("perdidos", "JURIDICO", "ANT", 7, self.HOY)
        f["pasos"][0]["campanas"], f["pasos"][0]["crear"] = ["181127"], False
        f["pasos"].append({"nombre": "Doble vía", "canal": "Doble vía", "campanas": ["5"], "buscar": "", "codigo": "",
                           "ramas": []})
        c, avisos = fs.copiar_a_operacion(f, "rbk", self.HOY)
        self.assertEqual(c["nombre"], "RBK · Perdidos antiguos")
        self.assertEqual(c["operacion"], "RBK")
        self.assertEqual(c["pasos"][0]["codigo"], "RBK-PERD-ANT-MUDO-1")
        self.assertEqual((c["pasos"][0]["campanas"], c["pasos"][0]["crear"]), ([], True))   # el ID de JUR no se copia
        self.assertEqual(c["pasos"][4]["campanas"], ["5"])   # sin código ni forma de crearla: se deja y se avisa
        self.assertEqual(len([a for a in avisos if "IDs de campaña" in a]), 1)
        self.assertTrue(any("skill de RBK" in a for a in avisos))   # ruedita vacía: avisa qué falta
        self.assertEqual(c["pasos"][0]["ramas"], f["pasos"][0]["ramas"])
        with self.assertRaises(ValueError):
            fs.copiar_a_operacion(c, "RBK", self.HOY)

    def test_copiar_con_ruedita(self):
        aj = fs.normalizar_ajustes({"operaciones": {
            "JURIDICO": {"skill": "9029", "campana_destino": "181000"},
            "RBK": {"codigo": "RBKX", "skill": "9020", "campana_destino": "182000", "reintentos": 2}}})
        f = fs.armar_receta("perdidos", "JURIDICO", "REC", None, self.HOY, aj)
        c, avisos = fs.copiar_a_operacion(f, "RBK", self.HOY, aj)
        self.assertEqual(c["pasos"][0]["codigo"], "RBKX-PERD-REC-MUDO-1")
        self.assertEqual(c["pasos"][2]["campanas"], ["182000"])   # destino del puente de RBK, no el de JUR
        self.assertEqual((c["pasos"][0]["skill"], c["pasos"][0]["reintentos"]), ("9020", 2))
        self.assertEqual(avisos, [])


class Ruedita(unittest.TestCase):
    HOY = date(2026, 12, 5)

    def test_valores_por_defecto(self):
        aj = fs.normalizar_ajustes({})
        self.assertEqual(aj["general"], {"hora_inicio": "08:00", "hora_segunda": "14:30", "hora_por_debajo": "17:00",
                                         "control_pct": 10, "puente_min": 3})
        self.assertEqual(set(aj["operaciones"]), set(fs.OPERACIONES_AJUSTE))
        jur = aj["operaciones"]["JURIDICO"]
        self.assertEqual((jur["codigo"], jur["lineas"], jur["reintentos"], jur["remarcado_min"], jur["activa"]),
                         ("JUR", 7, 4, 5, True))
        self.assertFalse(aj["operaciones"]["RECAUDO"]["activa"])   # no estaba en las recetas

    def test_operadores_y_codigos(self):
        aj = fs.normalizar_ajustes({"operadores": [{"operador": "qnt cobro", "skill": "9100"}, {"operador": ""}]})
        self.assertEqual(list(aj["operadores"]), ["QNT_COBRO"])
        self.assertEqual(aj["operadores"]["QNT_COBRO"]["operacion"], "SATELITES")
        self.assertEqual(aj["operadores"]["QNT_COBRO"]["codigo"], "QNT_COBRO")

    def test_invalidos(self):
        for malo in ({"general": {"hora_inicio": "8"}},
                     {"general": {"hora_segunda": "07:00"}},                 # fuera de orden
                     {"general": {"control_pct": 80}},
                     {"operaciones": {"RBK": {"skill": "RBK"}}},
                     {"operaciones": {"RBK": {"campana_destino": "18A"}}},
                     {"operaciones": {"RBK": {"lineas": 0}}},
                     {"operaciones": {"RBK": {"codigo": "JUR"}}},             # código repetido
                     {"operaciones": {"RBK": {"codigo": "RB-K"}}},
                     {"operadores": {"VICBRA": {"operacion": "NADA"}}}):
            with self.assertRaises(ValueError, msg=str(malo)):
                fs.normalizar_ajustes(malo)

    def test_filas_ida_y_vuelta(self):
        aj = fs.normalizar_ajustes({"general": {"puente_min": 5},
                                    "operaciones": {"RBK": {"skill": "9020"}},
                                    "operadores": {"VICBRA": {"skill": "9200"}}})
        filas = fs.filas_de_ajustes(aj)
        self.assertIn("operador:VICBRA", [k for k, _ in filas])
        self.assertEqual(fs.ajustes_de_filas(filas), aj)
        # lo guardado que ya no valida no rompe: vale el defecto
        self.assertEqual(fs.ajustes_de_filas([("general", {"hora_inicio": "xx"})]), fs.normalizar_ajustes({}))

    def test_faltantes(self):
        aj = fs.normalizar_ajustes({"operaciones": {"RBK": {"skill": "9020"}}})
        self.assertEqual(fs.faltantes(aj, "RBK", con_puente=False), [])
        self.assertEqual(len(fs.faltantes(aj, "RBK")), 1)               # falta la campaña destino
        self.assertEqual(len(fs.faltantes(aj, "RECAUDO")), 3)           # apagada, sin skill ni destino

    def test_receta_lee_la_ruedita(self):
        aj = fs.normalizar_ajustes({"general": {"hora_inicio": "07:30", "hora_por_debajo": "16:00", "control_pct": 15,
                                                "puente_min": 5},
                                    "operaciones": {"JURIDICO": {"skill": "9029", "campana_destino": "181000",
                                                                 "lineas": 4, "reintentos": 3}}})
        f = fs.armar_receta("perdidos", "JURIDICO", "REC", "", self.HOY, aj)
        p = f["pasos"]
        self.assertEqual([x["hora"] for x in p], ["07:30", "14:30", "Puente cada 5 min", "16:00"])
        self.assertEqual([x["lineas"] for x in p], [4, 4, 4, 1])           # líneas de la ruedita; máquinas 1
        self.assertEqual((p[2]["campanas"], p[2]["crear"]), (["181000"], False))   # el puente va a su destino
        self.assertTrue(p[0]["crear"] and p[3]["crear"])
        self.assertEqual((p[0]["skill"], p[0]["reintentos"], p[0]["control_pct"], p[1]["control_pct"]), ("9029", 3, 15, None))
        self.assertIn("15 %", p[0]["que_hacer"])
        self.assertEqual(f["faltan"], [])
        fs.leer_flujo(con_consulta(f), self.HOY)
        # sin ruedita: se arma igual y dice qué falta
        g = fs.armar_receta("perdidos", "JURIDICO", "REC", 6, self.HOY)
        self.assertTrue(g["pasos"][2]["crear"])
        self.assertEqual(len(g["faltan"]), 2)


class TodasLasOperaciones(unittest.TestCase):
    HOY = date(2026, 12, 5)
    AJ = {"operaciones": {"JURIDICO": {"skill": "9029", "campana_destino": "181000"},
                          "RBK": {"skill": "9020", "campana_destino": "182000"},
                          "SATELITES": {"skill": "9008"},
                          "MANTENIMIENTO": {"activa": False}},
          "operadores": {"QNT_COBRO": {"skill": "9100", "campana_destino": "183000", "lineas": 3}}}

    def aj(self):
        return fs.normalizar_ajustes(self.AJ)

    def test_grupos_por_operacion_y_operador_propio(self):
        claves = [g["clave"] for g in fs.grupos_todas(self.aj())]
        # encendidas en el orden de la ruedita (sin Mantenimiento ni Recaudo) y el operador después de su operación
        self.assertEqual(claves, ["RBK", "JURIDICO", "DIGITAL", "SATELITES", "QNT_COBRO"])

    def test_un_flujo_con_una_campana_por_operacion(self):
        f = fs.armar_receta("perdidos", "todas", "REC", None, self.HOY, self.aj())
        self.assertEqual((f["operacion"], f["nombre"]), ("TODAS", "Todas · Perdidos recientes"))
        p1, p3 = f["pasos"][0], f["pasos"][2]
        self.assertEqual([x["codigo"] for x in p1["por_operacion"]],
                         ["RBK-PERD-REC-MUDO-1", "JUR-PERD-REC-MUDO-1", "DIG-PERD-REC-MUDO-1",
                          "SAT-PERD-REC-MUDO-1", "QNT_COBRO-PERD-REC-MUDO-1"])
        self.assertEqual((p1["codigo"], p1["crear"], p1["campanas"]), ("PERD-REC-MUDO-1", True, []))
        self.assertEqual([x["skill"] for x in p1["por_operacion"]], ["9020", "9029", "", "9008", "9100"])
        self.assertEqual(p1["por_operacion"][4]["lineas"], 3)              # líneas del operador en la ruedita
        self.assertEqual(f["pasos"][3]["por_operacion"][0]["lineas"], 1)   # máquinas: 1 línea en todas
        # puente: cada una a su predictivo destino; las que no tienen se crean y el paso busca también por código
        self.assertEqual(p3["campanas"], ["182000", "181000", "183000"])
        self.assertEqual(p3["buscar"], "PERD-REC-PRED-3")
        self.assertEqual([x["crear"] for x in p3["por_operacion"]], [False, False, True, True, False])
        self.assertEqual(f["rutas_puente"], [{"clave": "RBK", "campana": "182000"}, {"clave": "JURIDICO", "campana": "181000"},
                                             {"clave": "QNT_COBRO", "campana": "183000"}])
        self.assertTrue(any("skill de Digital" in x for x in f["faltan"]))
        self.assertTrue(any("destino de Satélites" in x for x in f["faltan"]))
        self.assertFalse(any("QNT_COBRO" in x for x in f["faltan"]))
        g = fs.leer_flujo(con_consulta(f), self.HOY)    # pasa la validación del formulario y guarda por_operacion
        self.assertEqual(len(g["pasos"][0]["por_operacion"]), 5)
        with self.assertRaises(ValueError):
            fs.copiar_a_operacion({**f, "id": 1}, "RBK", self.HOY)

    def test_lineas_escogidas_valen_para_todas(self):
        f = fs.armar_receta("perdidos", "TODAS", "ANT", 5, self.HOY, self.aj())
        self.assertEqual({x["lineas"] for x in f["pasos"][0]["por_operacion"]}, {5})

    def test_sin_operaciones_encendidas(self):
        aj = fs.normalizar_ajustes({"operaciones": {op: {"activa": False} for op in fs.OPERACIONES_AJUSTE}})
        with self.assertRaises(ValueError):
            fs.armar_receta("perdidos", "TODAS", "REC", None, self.HOY, aj)

    def test_rutas_sirven_al_puente(self):
        import informe_marcador
        import puente_ivr
        rutas = puente_ivr.leer_rutas(fs.rutas_del_puente(self.aj()))
        destino = lambda op: puente_ivr.destino_de(op, rutas, "", informe_marcador.operacion)[0]
        self.assertEqual(destino("QNT_COBRO"), "183000")         # su operador
        self.assertEqual(destino("QNT_RBK_COBRO"), "182000")     # su operación
        self.assertEqual(destino("VICBRA"), "")                  # Satélites sin destino en la ruedita: sin campaña

    def test_agrupar_la_consulta_con_la_ruedita(self):
        import informe_marcador
        from ivr_validacion import separar_por_operacion
        filas = [{"Contacto__c": str(k), "Operado_Por__c": op} for k, op in enumerate(
            ["QNT_COBRO", "QNT_COBRO", "VICBRA", "AVALOGIC", "QNT_RBK_COBRO", "MANTENIMIENTO-ESP-QNT", "OTRO_RARO"])]
        grupos, sin = fs.agrupar_con_ajustes(separar_por_operacion(filas, informe_marcador.operacion), self.aj())
        cuenta = {g["clave"]: len(g["registros"]) for g in grupos}
        self.assertEqual(cuenta, {"RBK": 1, "SATELITES": 2, "QNT_COBRO": 2})   # VICBRA + AVALOGIC juntos en Satélites
        self.assertEqual([g["etiqueta"] for g in grupos], ["RBK", "SAT", "QNT_COBRO"])
        self.assertEqual(sorted(g["clave"] for g in sin), ["MANTENIMIENTO", "OTRO_RARO"])   # apagada / OTROS


if __name__ == "__main__":
    unittest.main()
