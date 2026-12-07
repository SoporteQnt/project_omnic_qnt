"""Reglas puras de Performance › Ritmo de recaudo y Flujos. Sin BigQuery ni Flask.

python -m unittest tests.test_ritmo_recaudo -v
"""
import unittest
from datetime import date

import flujos_seguimiento as fs
import ritmo_recaudo as rr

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

    def test_puentes_del_flujo(self):
        """Activar: cada rama → un puente (contestados en vivo, buzón cuando termina); «dejar de marcar» avisa."""
        pasos = fs.normalizar_pasos([
            {"nombre": "Mudo", "canal": "IVR mudo", "campanas": "181127", "ramas": [
                {"resultados": ["Efectiva Audio 1", "Contestada sin Procesar"], "destino": "2"},
                {"resultados": ["Maquina Contestadora", "Marcado, no contestado"], "destino": "3"},
                {"resultados": ["Desconectado"], "destino": "parar"}]},
            {"nombre": "Predictivo", "canal": "Predictivo", "campanas": "172897"},
            {"nombre": "Mudo alterno", "canal": "IVR mudo", "campanas": "181200"}])
        puentes, avisos = fs.puentes_del_flujo(1, "Perdidos rbk", pasos)
        self.assertEqual([p["clave"] for p in puentes], ["1>2", "1>3"])
        p = puentes[0]
        self.assertEqual((p["fuente"], p["origen_ids"], p["campana_destino"]), ("ivr", ["181127"], "172897"))
        self.assertEqual(p["resultados"], ["Efectiva Audio 1", "Contestada sin Procesar"])
        self.assertTrue(p["nombre"].startswith(fs.prefijo_puente(1)))
        self.assertEqual(puentes[1]["resultados"], ["Maquina Contestadora", "Marcado, no contestado"])
        self.assertTrue(all(fs.pi.es_al_terminar(r) for r in puentes[1]["resultados"]))
        self.assertEqual(len(avisos), 1)                    # solo «dejar de marcar»
        self.assertIn("Dejar de marcar", avisos[0])
        for d in puentes:
            datos = fs.datos_puente(d)
            self.assertEqual(datos["cada_minutos"], fs.CADA_MINUTOS_PUENTE)
            self.assertEqual(fs.pi.validar_puente(datos), [])   # pasa las mismas validaciones del puente

    def test_desconectado_no_pasa(self):
        pasos = fs.normalizar_pasos([
            {"nombre": "Mudo", "canal": "IVR mudo", "campanas": "1", "ramas": [
                {"resultados": ["Desconectado", "Ocupado"], "destino": "2"}]},
            {"nombre": "Otro", "canal": "IVR mudo", "campanas": "2"}])
        puentes, avisos = fs.puentes_del_flujo(1, "x", pasos)
        self.assertEqual(puentes[0]["resultados"], ["Ocupado"])
        self.assertIn("Desconectado", avisos[0])

    def test_tipificacion_del_asesor(self):
        """Pasos con asesor: la tipificación va por consulta (BigQuery), solo con los clientes del flujo."""
        pasos = fs.normalizar_pasos([
            {"nombre": "Mudo", "canal": "IVR mudo", "campanas": "181127", "ramas": [
                {"resultados": ["Efectiva Audio 1"], "destino": "2"}]},
            {"nombre": "Predictivo", "canal": "Predictivo", "campanas": "172897", "ramas": [
                {"resultados": ["Maquina Contestadora"], "tipificaciones": ["NO CONTESTA", "Sin tipificar"],
                 "destino": "3"},
                {"tipificaciones": ["MENSAJE CON TERCERO"], "destino": "4"}]},
            {"nombre": "Mudo 2", "canal": "IVR mudo", "campanas": "181200"},
            {"nombre": "Terceros", "canal": "Predictivo", "campanas": "181300"}])
        self.assertEqual(pasos[1]["ramas"][1]["resultados"], [])
        puentes, avisos = fs.puentes_del_flujo(7, "Perdidos", pasos)
        por = {p["clave"]: p for p in puentes}
        self.assertEqual(sorted(por), ["1>2", "2>3", "2>3:asesor", "2>4:asesor"])
        a = por["2>3:asesor"]
        self.assertEqual((a["fuente"], a["origen_ids"], a["campana_destino"]), ("consulta", ["172897"], "181200"))
        self.assertEqual(a["tipificaciones"], ["NO CONTESTA", "Sin tipificar"])
        self.assertEqual(a["previos_ids"], ["181127"])     # solo los que llegaron del paso 1
        self.assertTrue(a["nombre"].endswith("· asesor"))
        self.assertEqual(avisos, [])
        datos = fs.datos_puente(a, "SELECT 1")
        self.assertEqual((datos["fuente"], datos["cada_minutos"], datos["origen_ids"]),
                         ("consulta", fs.CADA_MINUTOS_CONSULTA_FLUJO, ""))
        self.assertEqual(fs.pi.validar_puente(datos), [])
        self.assertIn("la consulta generadora", fs.pi.validar_puente(fs.datos_puente(a)))

    def test_tipificacion_invalida(self):
        base = lambda canal, ramas: [{"nombre": "A", "canal": canal, "campanas": "1", "ramas": ramas},
                                     {"nombre": "B", "campanas": "2"}]
        with self.assertRaises(ValueError):    # un IVR no tiene asesor
            fs.normalizar_pasos(base("IVR mudo", [{"tipificaciones": ["NO CONTESTA"], "destino": "2"}]))
        with self.assertRaises(ValueError):    # tipificación desconocida (EQUIVOCADO: el número no es del cliente)
            fs.normalizar_pasos(base("Predictivo", [{"tipificaciones": ["EQUIVOCADO"], "destino": "2"}]))
        with self.assertRaises(ValueError):    # una tipificación en dos ramas
            fs.normalizar_pasos(base("Predictivo", [{"tipificaciones": ["NO CONTESTA"], "destino": "2"},
                                                    {"tipificaciones": ["NO CONTESTA"], "destino": "parar"}]))
        # el mismo texto como resultado del marcador y como tipificación no choca
        r = fs.normalizar_pasos(base("Predictivo", [{"resultados": ["Ocupado"], "tipificaciones": ["NO CONTESTA"],
                                                     "destino": "2"}]))[0]["ramas"]
        self.assertEqual(r[0]["tipificaciones"], ["NO CONTESTA"])

    def test_tipificacion_previo_sin_id(self):
        """Si un paso que le manda clientes no tiene ID, la tipificación toma a todos los de la campaña y lo avisa."""
        pasos = fs.normalizar_pasos([
            {"nombre": "Mudo", "canal": "IVR mudo", "buscar": "RBK MUDO", "ramas": [
                {"resultados": ["Efectiva Audio 1"], "destino": "2"}]},
            {"nombre": "Pred", "canal": "Predictivo", "campanas": "172897", "ramas": [
                {"tipificaciones": ["LOCALIZADO SIN ACUERDO"], "destino": "3"}]},
            {"nombre": "Pred 2", "canal": "Predictivo", "campanas": "181300"}])
        puentes, avisos = fs.puentes_del_flujo(1, "x", pasos)
        a = [p for p in puentes if p["fuente"] == "consulta"][0]
        self.assertEqual(a["previos_ids"], [])
        self.assertIn("todos los clientes", avisos[0])

    def test_puentes_destino_invalido(self):
        """El destino necesita UNA campaña con ID; sin eso no hay puente y se dice por qué."""
        rama = [{"resultados": ["Efectiva Audio 1"], "destino": "2"}]
        for destino, texto in (({"campanas": "1, 2"}, "2 campañas"),
                               ({"buscar": "RBK PRED"}, "por nombre"),
                               ({"canal": "Predictivo", "crear": True}, "no tiene campaña")):
            pasos = fs.normalizar_pasos([{"nombre": "A", "campanas": "9", "ramas": rama},
                                         {"nombre": "B", "canal": "Predictivo", **destino}])
            puentes, avisos = fs.puentes_del_flujo(1, "x", pasos)
            self.assertEqual(puentes, [])
            self.assertIn(texto, avisos[0])
        # origen por texto del nombre: el puente busca las campañas de origen por nombre
        pasos = fs.normalizar_pasos([{"nombre": "A", "buscar": "RBK IVR PERDIDOS", "ramas": rama},
                                     {"nombre": "B", "campanas": "172897"}])
        puentes, _ = fs.puentes_del_flujo(1, "x", pasos)
        self.assertEqual((puentes[0]["origen_ids"], puentes[0]["origen_nombre"]), ([], "RBK IVR PERDIDOS"))

    def test_leer_flujo(self):
        f = fs.leer_flujo({"nombre": "RBK · Perdidos", "operacion": "rbk", "desde": "2026-12-04",
                           "pasos": [{"nombre": "IVR", "campanas": ["1"]}]}, date(2026, 12, 4))
        self.assertEqual(f["operacion"], "RBK")
        with self.assertRaises(ValueError):
            fs.leer_flujo({"nombre": "x", "pasos": []}, date(2026, 12, 4))


if __name__ == "__main__":
    unittest.main()
