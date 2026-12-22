"""
Pruebas del Puente en vivo con fuente «consulta generadora» (puente_ivr.py + puente_ivr_web.py).

    python -m unittest tests.test_puente_consulta -v

1. Reglas puras (puente_ivr): sin red ni base.
2. Vueltas con el código real de app.py (tests/simular_puente_consulta.py) en una copia del
   proyecto en una carpeta temporal: app.db vacío, config.json sin credenciales, red bloqueada y
   el scheduler apagado. No toca el app.db, los logs ni el config.json de esta carpeta.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if RAIZ not in sys.path:
    sys.path.insert(0, RAIZ)

import puente_ivr as pi  # noqa: E402


class ReglasConsulta(unittest.TestCase):

    def test_fuente(self):
        self.assertEqual(pi.fuente_de(None), "ivr")
        self.assertEqual(pi.fuente_de("CONSULTA"), "consulta")
        self.assertEqual(pi.fuente_de("otra"), "ivr")
        self.assertNotIn(3, pi.cada_opciones("consulta"))
        self.assertIn(3, pi.cada_opciones("ivr"))

    def test_validar(self):
        base = {"nombre": "x", "campana_destino": "180376", "fuente": "consulta", "cada_minutos": 10}
        self.assertEqual(pi.validar_puente({**base, "consulta_sql": "SELECT 1"}), [])
        self.assertIn("la consulta generadora", pi.validar_puente(base))
        self.assertTrue(pi.validar_puente({**base, "consulta_sql": "SELECT 1", "cada_minutos": 3}))
        # La fuente IVR sigue pidiendo origen y resultados
        ivr = {"nombre": "x", "campana_destino": "1800", "cada_minutos": 3}
        faltan = pi.validar_puente(ivr)
        self.assertTrue(any("origen" in f for f in faltan))
        self.assertTrue(any("positivo" in f for f in faltan))

    def test_resumen_dias_anteriores(self):
        r = pi.resumen_vuelta(1, 2000, 1698, 0, 0, 0, antes=1698)
        self.assertIn("1.698 ya enviados otro día", r)
        self.assertNotIn("otro día", pi.resumen_vuelta(1, 10, 5, 0, 5, 0))

    def test_en_destino(self):
        d = pi.en_destino([{"Info 1": "C1", "Teléfono": "3001234567"}, {"Info 1": "SENUELO", "Teléfono": "3000000001"},
                           {"Info 1": "C5", "Teléfono": "", "Telefono 2": "3005550000", "Telefono 3": "123"}],
                          [("C2", "573009876543"), (None, "")])
        self.assertEqual(d["contactos"], {"C1", "C2", "C5"})
        self.assertEqual(d["telefonos"], {"3001234567", "3000000001", "3009876543", "3005550000"})

    def test_situacion_destino_por_api(self):
        listado = [{"id": "1", "estado": "Pausada"}, {"id": "2", "estado": "En ejecución"},
                   {"id": "3", "estado": "Terminada por fecha"}]
        self.assertEqual(pi.situacion_destino(listado, "1")[0], "pausada")
        self.assertEqual(pi.situacion_destino(listado, "2")[0], "marcando")
        self.assertEqual(pi.situacion_destino(listado, "3")[0], "otro")
        self.assertEqual(pi.situacion_destino(listado, "9"), ("no_esta", None))

    def test_respuesta_ok(self):
        ok = '{"status":1,"id_campa":172895,"cantidad_registros":50,"registros_creados":3760,"msg":""}'
        self.assertTrue(pi.respuesta_ok(200, ok))
        self.assertFalse(pi.respuesta_ok(200, '{"status":0,"msg":"CAMPAÑA NO EXISTE"}'))
        self.assertFalse(pi.respuesta_ok(429, '{"status":0,"msg":"Demasiados intentos de autenticacion."}'))
        self.assertFalse(pi.respuesta_ok(200, "Demasiados intentos de autenticacion"))
        self.assertFalse(pi.respuesta_ok(500, ok))
        self.assertTrue(pi.respuesta_ok(200, "OK"))

    def test_no_contestados_al_terminar(self):
        """Buzón, no contestó…: solo se leen de una campaña de origen que ya terminó (Flujos, 04/12/2026)."""
        self.assertTrue(pi.es_al_terminar("Maquina Contestadora"))
        self.assertTrue(pi.es_al_terminar("marcado,  no contestado"))
        self.assertFalse(pi.es_al_terminar("Efectiva Audio 1"))
        self.assertFalse(pi.es_al_terminar("Desconectado"))
        self.assertTrue(pi.campana_terminada("Terminada por fecha"))
        self.assertTrue(pi.campana_terminada("terminada"))
        self.assertFalse(pi.campana_terminada("Pausada"))
        self.assertFalse(pi.campana_terminada(None))
        res = ["Efectiva Audio 1", "Maquina Contestadora"]
        self.assertEqual(pi.resultados_de_campana(res, False), ["Efectiva Audio 1"])
        self.assertEqual(pi.resultados_de_campana(res, True), res)
        self.assertEqual(pi.resultados_de_campana(["Ocupado"], False), [])
        self.assertEqual(pi.nota_sin_terminar([]), "")
        self.assertIn("termine la campaña 181127", pi.nota_sin_terminar(["181127"]))
        self.assertIn("terminen las campañas 1, 2", pi.nota_sin_terminar(["1", "2"]))

    def test_resumen_sin_leidos(self):
        self.assertEqual(pi.resumen_vuelta(1, None, 5, 2, 3, 0),
                         "1 campaña(s), 5 positivos, 2 ya enviados hoy, 3 enviados")

    def test_nuevos_de_consulta(self):
        filas = [{"Contacto__c": "C1", "Telefono_1": "3001234567"},          # ya por contacto
                 {"Contacto__c": "C9", "Telefono_1": "3009876543"},          # ya por teléfono
                 {"Contacto__c": "C3", "Telefono_1": "573005555555", "Nombre": "ANA"},
                 {"Contacto__c": "C3", "Telefono_1": "3005555555"},          # repetido
                 {"Contacto__c": "C4", "Telefono_1": "12345"},               # inválido
                 {"Contacto__c": "SENUELO", "Telefono_1": "3000000002"}]
        nuevos, ya = pi.nuevos_de_consulta(filas, "Telefono_1",
                                           {"contactos": {"C1"}, "telefonos": {"3009876543"}})
        self.assertEqual(ya, 2)
        self.assertEqual([(n["contacto"], n["telefono"], n["nombre"]) for n in nuevos], [("C3", "3005555555", "ANA")])
        self.assertEqual(nuevos[0]["estado"], pi.ESTADO_CONSULTA)
        data = pi.armar_data(nuevos, 1)
        self.assertEqual(data[0]["nombre"], "C3")
        self.assertEqual(data[0]["telefono1"], "3005555555")

    def test_resumen(self):
        self.assertEqual(pi.resumen_vuelta_consulta(1200, 900, 800, 50, 50, 0),
                         "consulta: 1.200 filas, 900 marcables, 800 ya en la campaña, 50 ya enviados hoy, "
                         "50 nuevos enviados")

    # ── destino por operación en la consulta generadora (jtortiz 16/12/2026) ──
    def test_validar_rutas_en_consulta(self):
        base = {"nombre": "x", "fuente": "consulta", "cada_minutos": 10, "consulta_sql": "SELECT 1"}
        rutas = [{"clave": "DIGITAL", "campana": "181607"}, {"clave": "AVALOGIC", "campana": "181559"}]
        self.assertEqual(pi.validar_puente({**base, "campana_destino": "181240", "rutas": rutas}), [])
        self.assertEqual(pi.validar_puente({**base, "rutas": rutas}), [])   # sin general: vale con rutas
        self.assertTrue(pi.validar_puente(base))                            # ni general ni rutas
        repetidas = rutas + [{"clave": "digital", "campana": "181608"}]
        self.assertTrue(any("repetido" in f for f in pi.validar_puente({**base, "rutas": repetidas})))
        incompleta = [{"clave": "RBK", "campana": ""}]
        self.assertTrue(any("cada fila" in f for f in pi.validar_puente({**base, "campana_destino": "1812",
                                                                          "rutas": incompleta})))

    def test_operador_de_la_consulta(self):
        filas = [{"Contacto__c": "C1", "Telefono_1": "3001111111", "Operado_Por__c": " avalogic "},
                 {"Contacto__c": "C2", "Telefono_1": "3002222222", "Operado_Por__c": None},
                 {"Contacto__c": "C3", "Telefono_1": "3003333333"}]
        nuevos, _ = pi.nuevos_de_consulta(filas, "Telefono_1", {})
        self.assertEqual([n.get("operador") for n in nuevos], ["AVALOGIC", None, None])
        rutas = [{"clave": "AVALOGIC", "campana": "181559"}, {"clave": "RBK", "campana": "181542"}]
        operadores = {"C1": "AVALOGIC", "C2": "QNT_RBK_2", "C3": ""}
        asignados, sin = pi.repartir(nuevos, operadores, rutas, "181240", lambda op: "RBK" if "RBK" in op else "")
        self.assertEqual([c for _, c in asignados], ["181559", "181542", "181240"])
        self.assertEqual(sin, 0)

    def test_revisar_columnas(self):
        suya = [("Contacto__c", "STRING"), ("segundos_hablados", "INTEGER"), ("Telefono_1", "STRING"),
                ("Operado_Por__c", "STRING"), ("ges_fechaGestion", "DATETIME")]
        items = pi.revisar_columnas(suya, con_rutas=True)
        self.assertFalse([i for i in items if i["nivel"] in ("error", "aviso")])
        self.assertTrue(any("sale de Operado_Por__c" in i["texto"] for i in items))
        self.assertTrue(any("segundos_hablados, ges_fechaGestion" in i["texto"] for i in items))
        # sin Contacto__c, teléfono FLOAT, rutas sin operador
        items = pi.revisar_columnas([("tel1", "FLOAT")], con_rutas=True)
        niveles = [i["nivel"] for i in items]
        self.assertEqual(niveles.count("error"), 2)
        self.assertIn("aviso", niveles)
        self.assertTrue(any("Falta una columna de teléfono" in i["texto"]
                            for i in pi.revisar_columnas([("Contacto__c", "STRING"), ("x", "STRING")])))
        self.assertTrue(any("repetidas" in i["texto"] for i in pi.revisar_columnas(
            [("Contacto__c", "STRING"), ("contacto__c", "STRING"), ("tel1", "STRING")])))

    def test_revisar_texto_consulta(self):
        sql = ("SELECT a FROM t WHERE cm.Fecha >= \"2026-12-01\" -- '2025-01-01'\n"
               "AND f >= DATETIME(CURRENT_DATE('America/Bogota'))")
        items = pi.revisar_texto_consulta(sql)
        self.assertEqual(len(items), 1)
        self.assertIn("2026-12-01", items[0]["texto"])
        self.assertNotIn("2025-01-01", items[0]["texto"])
        self.assertEqual(pi.revisar_texto_consulta("SELECT * FROM t WHERE d = CURRENT_DATE() LIMIT 10")[0]["nivel"],
                         "aviso")
        self.assertEqual(len(pi.revisar_texto_consulta("SELECT * FROM t WHERE d = CURRENT_DATE() LIMIT 10")), 3)

    def test_explicar_error_bigquery(self):
        sql = "SELECT Contacto__c\nFROM a\nWHERE Fecha_Ultimo_contacto < 1"
        e = pi.explicar_error_bigquery("400 POST https://bigquery.googleapis.com/x: Unrecognized name: "
                                       "Fecha_Ultimo_contacto at [3:7]; reason: invalidQuery", sql)
        self.assertIn("No existe la columna Fecha_Ultimo_contacto", e["texto"])
        self.assertEqual((e["linea"], e["columna"]), (3, 7))
        self.assertEqual(e["fragmento"], "WHERE Fecha_Ultimo_contacto < 1\n      ^")
        self.assertEqual(pi.explicar_error_bigquery("Solo se permiten consultas SELECT o WITH.", sql)["texto"],
                         "Solo se permiten consultas SELECT o WITH.")
        self.assertIn("Error de sintaxis: Expected end of input but got keyword QUALIFY", pi.explicar_error_bigquery(
            "400 Syntax error: Expected end of input but got keyword QUALIFY at [2:1]", sql)["texto"])

    def test_resumen_consulta_por_destino(self):
        r = pi.resumen_vuelta_consulta(100, 80, 10, 0, 70, 0, por_destino={"181559": 40, "181240": 30},
                                       sin_campana=5)
        self.assertIn("(40 a 181559, 30 a 181240)", r)
        self.assertIn("5 sin campaña para su operación", r)


_IGNORAR = shutil.ignore_patterns("__pycache__", "*.pyc", "*.db", "*.log", "config.json", "google_key.json")


def _copia_del_proyecto(destino):
    for nombre in os.listdir(RAIZ):
        origen = os.path.join(RAIZ, nombre)
        if os.path.isfile(origen) and nombre.endswith(".py"):
            shutil.copy2(origen, destino)
    for carpeta in ("services", "api_handlers", "consultas", "templates"):
        if os.path.isdir(os.path.join(RAIZ, carpeta)):
            shutil.copytree(os.path.join(RAIZ, carpeta), os.path.join(destino, carpeta), ignore=_IGNORAR)
    shutil.copy2(os.path.join(RAIZ, "tests", "simular_puente_consulta.py"), destino)
    with open(os.path.join(RAIZ, "config.example.json"), encoding="utf-8") as fh:
        config = json.load(fh)
    config["estaq"] = {"base_url": "https://estaq.invalid", "usuario": "", "clave": "", "codigo_2fa": ""}
    for seccion in ("gmail", "transcripcion", "email_respuestas", "agente_marcador", "descargas_wolkvox"):
        if isinstance(config.get(seccion), dict):
            config[seccion]["activo"] = False
    config["copia"] = {"nombre": "PRUEBA PUENTE CONSULTA"}
    with open(os.path.join(destino, "config.json"), "w", encoding="utf-8") as fh:
        json.dump(config, fh, ensure_ascii=False, indent=2)
    assert not os.path.exists(os.path.join(destino, "config", "google_key.json"))


class VueltasConElCodigoReal(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        carpeta = tempfile.mkdtemp(prefix="omnic_puente_consulta_")
        try:
            _copia_del_proyecto(carpeta)
            env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
            env.pop("WOLKVOX_COPIA_PRUEBA", None)
            proc = subprocess.run([sys.executable, os.path.join(carpeta, "simular_puente_consulta.py"), carpeta],
                                  cwd=carpeta, env=env, capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=600)
            linea = next((l for l in reversed(proc.stdout.splitlines()) if l.startswith("RESULTADO_JSON: ")), None)
            if linea is None:
                raise AssertionError(f"La simulación no terminó (código {proc.returncode}).\n"
                                     f"--- stdout ---\n{proc.stdout[-4000:]}\n--- stderr ---\n{proc.stderr[-4000:]}")
            cls.r = json.loads(linea[len("RESULTADO_JSON: "):])
        finally:
            shutil.rmtree(carpeta, ignore_errors=True)

    def test_pagina(self):
        self.assertEqual(self.r["pagina"], {"status": 200, "fuente_consulta": True, "boton_traer": True,
                                            "cada_consulta": True})

    def test_trae_la_consulta_de_la_campana(self):
        self.assertEqual(self.r["consulta_de"], {"status": 200, "igual": True})
        self.assertEqual(self.r["consulta_de_inexistente"], 404)

    def test_guardar(self):
        self.assertEqual(self.r["sin_consulta"], 400)
        self.assertEqual(self.r["cada_3"], 400)
        self.assertEqual(self.r["guardar"]["status"], 200)
        self.assertEqual(self.r["guardar"]["fuente"], "consulta")
        self.assertIn("0.98 GB", self.r["guardar"]["mensaje"])
        self.assertEqual(self.r["ivr_guardar"], {"status": 200, "fuente": "ivr"})

    def test_primera_vuelta_solo_los_que_no_estan(self):
        self.assertEqual(self.r["api1_campanas"], ["180376"])
        self.assertEqual(self.r["api1"], [["C_NUEVO1", "3006666666", "OMNIC_PUENTE"],
                                          ["C_NUEVO2", "3007777777", "OMNIC_PUENTE"]])
        self.assertIn("2 nuevos enviados", self.r["vuelta1"])
        self.assertIn("3 ya en la campaña", self.r["vuelta1"])

    def test_vueltas_siguientes_solo_lo_nuevo(self):
        self.assertEqual(self.r["api2"], ["C_NUEVO3"])
        self.assertEqual(self.r["api3"], [])
        self.assertIn("ya enviados hoy", self.r["vuelta3"])
        self.assertEqual(self.r["enviados_hoy"], 3)
        self.assertEqual(self.r["estados"], ["consulta"])

    def test_sin_destino_o_sin_tutelas_no_envia(self):
        self.assertEqual(self.r["api4"], [])
        self.assertIn("No se envió nada", self.r["vuelta4"])
        self.assertEqual(self.r["api5"], [])
        self.assertIn("tutelas", self.r["vuelta5"])

    def test_consulta_lee_la_destino_por_api(self):
        self.assertTrue(self.r["consulta_destino_por_api"])

    # ── validador de la consulta (16/12/2026) ──
    def test_validador_error_en_palabras(self):
        e = self.r["val_error"]
        self.assertEqual((e["status"], e["valida"]), (200, False))
        self.assertIn("ci.Contacto__c", e["texto"])
        self.assertIn("línea 1, columna 8", e["texto"])
        self.assertEqual(e["fragmento"], "SELECT MAL\n       ^")

    def test_validador_revisar_no_corre_la_consulta(self):
        self.assertEqual(self.r["val_ok"], {"valida": True, "niveles": ["ok", "ok", "ok", "info"], "prueba": False})

    def test_validador_probar_cuenta_sin_enviar(self):
        self.assertEqual(self.r["val_probar"], {
            "filas": 9, "marcables": 7, "en_campana": 3, "ya_hoy": 3, "nuevos": 1, "sin_campana": 0,
            "por_destino": [{"campana": "180376", "razon": "MANT", "n": 1}], "con_enviados_hoy": True,
            "leyo_destino": True})
        self.assertEqual(self.r["val_probar_filtros"], {"lista_negra": 1, "invalidos": 1})
        self.assertEqual(self.r["val_probar_muestra"], ["C_NUEVO4"])
        self.assertTrue(self.r["val_no_envia"])

    # ── fuente IVR por la API (04/12/2026) ──
    def test_ivr_pide_solo_los_positivos(self):
        self.assertEqual(self.r["ivr1_pedidos"], [["181100", [93, 92]]])
        self.assertEqual(self.r["ivr1_api"], [["181200", "C_IVR1", "3101111111", "ANA"],
                                              ["181200", "C_IVR2", "3102222222", ""]])
        self.assertIn("2 positivos", self.r["ivr1"])
        self.assertNotIn("registros leídos", self.r["ivr1"])

    def test_ivr_destino_pausada_se_reanuda_con_la_pagina(self):
        self.assertEqual(self.r["ivr1_acciones"], [["181200", "pausa"]])
        self.assertIn("reanudada", self.r["ivr1"])

    def test_ivr_no_necesita_la_sesion_web(self):
        self.assertEqual(self.r["ivr2_api"], ["C_IVR5"])
        self.assertTrue(self.r["ivr2_sin_sesion"])
        self.assertNotIn("ocupado", self.r["ivr2"].lower())

    def test_ivr_api_caida_no_envia_y_luego_sale(self):
        self.assertEqual(self.r["ivr3_api"], [])
        self.assertIn("No se envió nada", self.r["ivr3"])
        self.assertEqual(self.r["ivr4_api"], ["C_IVR6"])

    def test_no_contestados_esperan_a_que_termine_la_campana(self):
        # sigue marcando: solo el código de los que contestaron, y el aviso de los que esperan
        self.assertEqual(self.r["nc1_pedidos"], [["181100", [93]]])
        self.assertEqual(self.r["nc1_api"], ["C_IVR1", "C_IVR5"])
        self.assertIn("pasan cuando termine la campaña 181100", self.r["nc1"])
        # terminó: una lectura de toda la campaña (4 códigos) y sale el que no contestó
        self.assertEqual(self.r["nc2_pedidos"], [["181100", None]])
        self.assertEqual(self.r["nc2_api"], ["C_IVR3"])
        self.assertNotIn("pasan cuando termine", self.r["nc2"])
        self.assertIn("registros leídos", self.r["nc2"])


if __name__ == "__main__":
    unittest.main()
