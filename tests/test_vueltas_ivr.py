"""
Pruebas de las programaciones del Marcador "cada 30 minutos" que suben clientes a
un predictivo de EstaQ (ivr_programaciones.py + ejecutar_programacion_ivr en app.py).

    python -m unittest tests.test_vueltas_ivr -v

1. Reglas puras (ivr_programaciones, programaciones_intervalo): sin red ni base.
2. Días completos con el código real de app.py (tests/simular_vueltas_ivr.py) en
   una copia del proyecto en una carpeta temporal: app.db vacío, config.json sin
   credenciales, red bloqueada (nada llega a EstaQ, BigQuery ni Gmail) y el scheduler
   apagado. No toca el app.db, los logs ni el config.json de esta carpeta. Tarda ~1 min.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date, datetime, time
from types import SimpleNamespace

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if RAIZ not in sys.path:
    sys.path.insert(0, RAIZ)

import ivr_programaciones as ip  # noqa: E402
import programaciones_intervalo as pi  # noqa: E402

SIN_FESTIVOS = lambda dia: False  # noqa: E731


class ReglasDeLaSubida(unittest.TestCase):
    def test_numerar_desde_sigue_la_numeracion_sin_tocar_las_filas(self):
        filas = [["1", "3100000001", "C1"], ["2", "3100000002", "C2"]]
        self.assertEqual(ip.numerar_desde(filas, 6), [["6", "3100000001", "C1"], ["7", "3100000002", "C2"]])
        self.assertEqual(filas[0][0], "1")   # no cambia las originales
        self.assertEqual(ip.numerar_desde([], 6), [])

    def test_primer_codigo_libre(self):
        self.assertEqual(ip.primer_codigo_libre(None, None), 1)
        self.assertEqual(ip.primer_codigo_libre(0, 0), 1)
        self.assertEqual(ip.primer_codigo_libre(5, 3), 6)      # EstaQ tiene más (cargue a mano)
        self.assertEqual(ip.primer_codigo_libre(None, 8), 9)   # EstaQ no se pudo leer
        self.assertEqual(ip.primer_codigo_libre(4, 9), 10)
        self.assertEqual(ip.primer_codigo_libre("x", 2), 3)

    def test_campana_para_vuelta(self):
        self.assertEqual(ip.campana_para_vuelta(None)[0], "crear")
        self.assertEqual(ip.campana_para_vuelta({"estado": "Terminada"})[0], "crear")
        self.assertEqual(ip.campana_para_vuelta({"estado": "Terminada por fecha"})[0], "crear")
        accion, aviso = ip.campana_para_vuelta({"estado": "Pausada"})
        self.assertEqual(accion, "subir")
        self.assertIn("pausada", aviso)
        self.assertEqual(ip.campana_para_vuelta({"estado": "En ejecución"}), ("subir", None))
        self.assertEqual(ip.campana_para_vuelta({"estado": "En ejecucion"}), ("subir", None))
        self.assertEqual(ip.campana_para_vuelta({"estado": "Programada"}), ("subir", None))
        self.assertEqual(ip.campana_para_vuelta({"estado": ""}), ("subir", None))

    def test_aviso_suma(self):
        self.assertIsNone(ip.aviso_suma(5, 8, 3))
        self.assertIsNone(ip.aviso_suma(None, 8, 3))
        self.assertIsNone(ip.aviso_suma(5, None, 3))
        self.assertIn("solo sumó 0 de 3", ip.aviso_suma(5, 5, 3))   # lo que pasaba antes del arreglo
        self.assertIn("solo sumó 1 de 3", ip.aviso_suma(5, 6, 3))

    def test_hora_inicio_campana(self):
        dia = date(2026, 11, 23)
        a = lambda h, m, s=0: datetime.combine(dia, time(h, m, s))  # noqa: E731
        # Corre IVR_ANTICIPO (10 min) antes, como agenda la app: queda la hora programada.
        self.assertEqual(ip.hora_inicio_campana(a(8, 0), a(7, 50, 2)), "08:00")
        self.assertEqual(ip.hora_inicio_campana(a(8, 0), a(7, 58)), "08:00")
        # La consulta tardó: la hora programada ya no alcanza.
        self.assertEqual(ip.hora_inicio_campana(a(8, 0), a(7, 58, 30)), "08:01")
        # Iniciar ahora / la app corrió tarde: ahora + 2 min al minuto siguiente.
        self.assertEqual(ip.hora_inicio_campana(a(9, 31, 30), a(9, 31, 30)), "09:34")
        self.assertEqual(ip.hora_inicio_campana(a(10, 0), a(10, 0)), "10:02")
        # Nunca en o después del cierre del horario de contacto.
        self.assertEqual(ip.hora_inicio_campana(a(18, 58), a(18, 58), time(19, 0)), "18:58")
        self.assertEqual(ip.hora_inicio_campana(a(18, 50), a(18, 50), time(19, 0)), "18:52")
        # Con zona horaria.
        import pytz
        bogota = pytz.timezone("America/Bogota")
        self.assertEqual(ip.hora_inicio_campana(a(9, 0), bogota.localize(a(9, 0))), "09:02")


class HorasDeLasVueltas(unittest.TestCase):
    def prog(self, **extra):
        datos = {"cada_minutos": 30, "hora_inicio": "08:00", "hora_fin": "10:00",
                 "descanso_inicio": None, "descanso_fin": None, "ultima_vuelta": None}
        return SimpleNamespace(**{**datos, **extra})

    def test_cada_30_minutos_incluye_las_dos_puntas(self):
        self.assertEqual(pi.vueltas_de_la_jornada(30, "08:00", "10:00"),
                         ["08:00", "08:30", "09:00", "09:30", "10:00"])

    def test_descanso(self):
        self.assertEqual(pi.vueltas_de_la_jornada(30, "11:00", "15:00", "12:00", "14:00"),
                         ["11:00", "11:30", "14:30", "15:00"])

    def test_sabado_solo_dentro_del_horario(self):
        prog = self.prog(hora_inicio="07:00", hora_fin="18:00")
        vueltas = pi.vueltas_del_dia(prog, date(2026, 11, 21), SIN_FESTIVOS)  # sábado 08:00–15:00
        self.assertEqual(vueltas[0], "08:00")
        self.assertEqual(vueltas[-1], "14:30")
        self.assertEqual(pi.vueltas_del_dia(prog, date(2026, 11, 22), SIN_FESTIVOS), [])  # domingo

    def test_siguiente_vuelta_salta_al_dia_habil(self):
        prog = self.prog()
        self.assertEqual(pi.siguiente_vuelta(prog, datetime(2026, 11, 23, 8, 0), festivo=SIN_FESTIVOS),
                         datetime(2026, 11, 23, 8, 30))
        # Después de la última del sábado → lunes (el domingo no hay vueltas).
        self.assertEqual(pi.siguiente_vuelta(prog, datetime(2026, 11, 21, 10, 0), festivo=SIN_FESTIVOS),
                         datetime(2026, 11, 23, 8, 0))
        self.assertIsNone(pi.siguiente_vuelta(prog, datetime(2026, 11, 23, 10, 0), "2026-11-23", SIN_FESTIVOS))

    def test_vuelta_pendiente_tras_reiniciar(self):
        prog = self.prog()
        self.assertEqual(pi.vuelta_pendiente(prog, datetime(2026, 11, 23, 9, 10), SIN_FESTIVOS), "09:00")
        prog.ultima_vuelta = datetime(2026, 11, 23, 9, 0)
        self.assertIsNone(pi.vuelta_pendiente(prog, datetime(2026, 11, 23, 9, 10), SIN_FESTIVOS))


# ── Días completos con el código real de app.py ───────────────────────────

_IGNORAR = shutil.ignore_patterns("__pycache__", "*.pyc", "*.db", "*.log", "config.json", "google_key.json")


def _copia_del_proyecto(destino):
    """Copia lo necesario para importar app.py: .py de la raíz, services/, api_handlers/, consultas/,
    templates/ y un config.json armado desde config.example.json (sin ninguna credencial)."""
    for nombre in os.listdir(RAIZ):
        origen = os.path.join(RAIZ, nombre)
        if os.path.isfile(origen) and nombre.endswith(".py"):
            shutil.copy2(origen, destino)
    for carpeta in ("services", "api_handlers", "consultas", "templates"):
        if os.path.isdir(os.path.join(RAIZ, carpeta)):
            shutil.copytree(os.path.join(RAIZ, carpeta), os.path.join(destino, carpeta), ignore=_IGNORAR)
    shutil.copy2(os.path.join(RAIZ, "tests", "simular_vueltas_ivr.py"), destino)
    with open(os.path.join(RAIZ, "config.example.json"), encoding="utf-8") as fh:
        config = json.load(fh)
    config["estaq"] = {"base_url": "https://estaq.invalid", "usuario": "", "clave": "", "codigo_2fa": "",
                       "senuelos": [{"telefono": "3000000001", "nombre": "SENUELO PRUEBA"}]}
    for seccion in ("gmail", "transcripcion", "email_respuestas", "agente_marcador", "descargas_wolkvox"):
        if isinstance(config.get(seccion), dict):
            config[seccion]["activo"] = False
    config["copia"] = {"nombre": "PRUEBA VUELTAS IVR"}
    with open(os.path.join(destino, "config.json"), "w", encoding="utf-8") as fh:
        json.dump(config, fh, ensure_ascii=False, indent=2)
    assert not os.path.exists(os.path.join(destino, "config", "google_key.json"))


def _simular(modo):
    carpeta = tempfile.mkdtemp(prefix="omnic_vueltas_ivr_")
    try:
        _copia_del_proyecto(carpeta)
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
        env.pop("WOLKVOX_COPIA_PRUEBA", None)
        proc = subprocess.run([sys.executable, os.path.join(carpeta, "simular_vueltas_ivr.py"), carpeta, modo],
                              cwd=carpeta, env=env, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=600)
        linea = next((l for l in reversed(proc.stdout.splitlines()) if l.startswith("RESULTADO_JSON: ")), None)
        if linea is None:
            raise AssertionError(f"La simulación ({modo}) no terminó (código {proc.returncode}).\n"
                                 f"--- stdout ---\n{proc.stdout[-4000:]}\n--- stderr ---\n{proc.stderr[-4000:]}")
        return json.loads(linea[len("RESULTADO_JSON: "):])
    finally:
        shutil.rmtree(carpeta, ignore_errors=True)


class HorasFijas(unittest.TestCase):
    """«A horas fijas» (jtortiz 07/12/2026): 09:30 y 13:30 en una sola programación."""

    def prog(self, horas="13:30, 9:30,9:30", **extra):
        datos = {"cada_minutos": pi.HORAS_FIJAS, "horas_vueltas": horas, "hora_inicio": "09:30", "hora_fin": None,
                 "descanso_inicio": None, "descanso_fin": None, "ultima_vuelta": None}
        return SimpleNamespace(**{**datos, **extra})

    def test_horas_ordenadas_y_sin_repetir(self):
        self.assertEqual(pi.leer_horas("13:30, 9:30,9:30 x 25:00"), ["09:30", "13:30"])
        self.assertEqual(pi.vueltas_del_dia(self.prog(), date(2026, 12, 7), SIN_FESTIVOS), ["09:30", "13:30"])
        self.assertTrue(pi.tiene_intervalo(self.prog()))
        self.assertEqual(pi.descripcion(self.prog()), "A las 09:30 y 13:30")

    def test_fuera_del_horario_de_contacto_no_corre(self):
        prog = self.prog("06:00,09:30,14:30,18:30,19:30")
        self.assertEqual(pi.vueltas_del_dia(prog, date(2026, 12, 7), SIN_FESTIVOS), ["09:30", "14:30", "18:30"])
        self.assertEqual(pi.vueltas_del_dia(prog, date(2026, 12, 12), SIN_FESTIVOS), ["09:30", "14:30"])  # sábado hasta 15:00
        self.assertEqual(pi.vueltas_del_dia(prog, date(2026, 12, 13), SIN_FESTIVOS), [])                 # domingo

    def test_siguiente_y_pendiente(self):
        prog = self.prog()
        self.assertEqual(pi.siguiente_vuelta(prog, datetime(2026, 12, 7, 9, 40), festivo=SIN_FESTIVOS),
                         datetime(2026, 12, 7, 13, 30))
        self.assertEqual(pi.siguiente_vuelta(prog, datetime(2026, 12, 7, 13, 40), festivo=SIN_FESTIVOS),
                         datetime(2026, 12, 8, 9, 30))
        # Margen de 60 min: 10:29 todavía corre la de 09:30, 10:31 ya no.
        self.assertEqual(pi.vuelta_pendiente(prog, datetime(2026, 12, 7, 10, 29), SIN_FESTIVOS), "09:30")
        self.assertIsNone(pi.vuelta_pendiente(prog, datetime(2026, 12, 7, 10, 31), SIN_FESTIVOS))
        # ...sin pasar de la siguiente: con 09:30 y 09:50, a las 09:49 es la de 09:30 y a las 09:55 la de 09:50.
        cerca = self.prog("09:30,09:50")
        self.assertEqual(pi.vuelta_pendiente(cerca, datetime(2026, 12, 7, 9, 49), SIN_FESTIVOS), "09:30")
        self.assertEqual(pi.vuelta_pendiente(cerca, datetime(2026, 12, 7, 9, 55), SIN_FESTIVOS), "09:50")

    def test_formulario(self):
        campos, error = pi.leer_formulario({"cada_minutos": "horas", "horas_vueltas": "13:30,09:30"})
        self.assertIsNone(error)
        self.assertEqual(campos, {"cada_minutos": pi.HORAS_FIJAS, "horas_vueltas": "09:30,13:30", "hora_fin": "13:30",
                                  "descanso_inicio": None, "descanso_fin": None})
        self.assertIn("al menos una hora", pi.leer_formulario({"cada_minutos": "horas", "horas_vueltas": ""})[1])
        muchas = ",".join(f"{h:02d}:00" for h in range(7, 20))
        self.assertIn("Máximo", pi.leer_formulario({"cada_minutos": "horas", "horas_vueltas": muchas})[1])
        # Los intervalos de siempre no cambian
        self.assertEqual(pi.leer_formulario({"cada_minutos": "60", "hora_inicio": "08:00", "hora_fin": "12:00"})[0]["cada_minutos"], 60)


class DiaConHorasFijas(unittest.TestCase):
    """«A horas fijas» 08:00 y 09:30 con el código real de app.py, lunes 23 y martes 24/11/2026."""

    @classmethod
    def setUpClass(cls):
        cls.r = _simular("horas_fijas")
        cls.v = {(x["dia"], x["vuelta"]): x for x in cls.r["vueltas"]}

    def test_solo_corren_las_horas_elegidas(self):
        esperadas = [(d, h) for d in ("2026-11-23", "2026-11-24") for h in ("08:00", "09:30")]
        self.assertEqual([(x["dia"], x["vuelta"]) for x in self.r["vueltas"]], esperadas)
        self.assertFalse(any(x.get("inesperada") for x in self.r["vueltas"]))
        self.assertEqual(self.r["programacion"]["estado"], "completado")

    def test_la_segunda_hora_sube_a_la_misma_campana(self):
        primera, segunda = self.v[("2026-11-23", "08:00")], self.v[("2026-11-23", "09:30")]
        self.assertEqual(len(primera["creadas"]), 1)
        self.assertEqual(segunda["creadas"], [])
        self.assertEqual(len(segunda["subidas"]), 1)
        # Es la última del día: la programación suelta la campaña (mañana crea otra), pero los 3 nuevos
        # quedaron en la de las 08:00.
        contactos = sorted(r["contacto"] for r in self.r["campanas"][primera["campana_id"]]["registros"].values())
        self.assertEqual(contactos, ["C1", "C2", "C3", "C4", "C5", "C6", "C7", "SENUELO"])
        self.assertEqual(len(self.r["campanas"]), 2)   # una por día
        self.assertIn("3 enviados de 3 nuevos", segunda["resumen"])
        self.assertEqual(primera["siguiente"], "2026-11-23 09:30")
        self.assertEqual(self.r["campanas"][primera["campana_id"]]["hora_inicio"], "08:00")

    def test_otro_dia_crea_su_campana(self):
        lunes, martes = self.v[("2026-11-23", "08:00")], self.v[("2026-11-24", "08:00")]
        self.assertEqual(len(martes["creadas"]), 1)
        self.assertNotEqual(martes["campana_id"], lunes["campana_id"])


class DiaConCampanaFija(unittest.TestCase):
    """Programar a una campaña existente (#777, ya con C1 y C2), a las 08:00 y 09:30, lunes y martes."""

    @classmethod
    def setUpClass(cls):
        cls.r = _simular("campana_fija")
        cls.v = {(x["dia"], x["vuelta"]): x for x in cls.r["vueltas"]}

    def contactos(self):
        return sorted(r["contacto"] for r in self.r["campanas"]["777"]["registros"].values())

    def test_nunca_crea_campana(self):
        self.assertEqual(sorted(self.r["campanas"]), ["777"])
        self.assertTrue(all(not x.get("creadas") for x in self.r["vueltas"]))

    def cargados(self):
        return [[x for x in c["contactos"] if x != "SENUELO"] for c in self.r["cargues"]
                if c["campana_id"] == "777" and c["estado"] == "cargado"]

    def test_mismo_dia_no_repite(self):
        # Lunes: C1 y C2 siguen por marcar en la campaña; la 2.ª vuelta solo sube los nuevos.
        lunes = self.cargados()[:2]
        self.assertEqual(lunes, [["C3", "C4"], ["C5", "C6"]])

    def test_otro_dia_empieza_en_0(self):
        # jtortiz 16/12/2026: el martes vuelven a subir los que el lunes ya se marcaron (todos menos C6,
        # que sigue por marcar en la campaña: subirlo lo dejaría dos veces).
        self.assertEqual(len(self.v[("2026-11-24", "08:00")]["subidas"]), 1)
        self.assertIn("08:00: 6 enviados", self.v[("2026-11-24", "08:00")]["resumen"] or "")
        martes = self.cargados()[-1]
        self.assertEqual(martes, ["C1", "C2", "C3", "C4", "C5", "C7"])
        cargue = [c for c in self.r["cargues"] if c["campana_id"] == "777" and c["estado"] == "cargado"][-1]
        self.assertIn("1 ya estaban en la campaña hoy", cargue["mensaje"] or "")

    def test_campana_terminada_no_sube_ni_crea_otra(self):
        v = self.v[("2026-11-24", "09:30")]
        self.assertEqual(v["subidas"], [])
        self.assertEqual(v["creadas"], [])
        self.assertIn("no crea otra", v["ultimo_error"] or "")
        self.assertNotIn("C8", self.contactos())


class DiaCompletoDeVueltas(unittest.TestCase):
    """Predictivo cada 30 min de 08:00 a 10:00, lunes 23 y martes 24/11/2026 (ver ESCENARIO del simulador)."""

    @classmethod
    def setUpClass(cls):
        cls.r = _simular("con_arreglo")
        cls.v = {(x["dia"], x["vuelta"]): x for x in cls.r["vueltas"]}

    def vuelta(self, dia, hora):
        self.assertIn((dia, hora), self.v, f"no corrió la vuelta {dia} {hora}")
        return self.v[(dia, hora)]

    def registros(self, cid):
        return self.r["campanas"][cid]["registros"]

    def cargue_de(self, v):
        """El cargue que dejó esa vuelta (el n-ésimo «cargado» de su campaña)."""
        orden = [x for x in self.r["vueltas"] if x.get("campana_id") == v["campana_id"] and x.get("subidas")]
        cargados = [c for c in self.r["cargues"] if c["campana_id"] == v["campana_id"] and c["estado"] == "cargado"]
        return cargados[orden.index(v)]

    def contactos(self, cid):
        return sorted((r["contacto"] for r in self.registros(cid).values()), key=lambda c: (len(c), c))

    def test_corren_todas_las_vueltas_y_termina(self):
        horas = ["08:00", "08:30", "09:00", "09:30", "10:00"]
        esperadas = [(d, h) for d in ("2026-11-23", "2026-11-24") for h in horas]
        self.assertEqual([(x["dia"], x["vuelta"]) for x in self.r["vueltas"]], esperadas)
        self.assertFalse(any(x.get("inesperada") for x in self.r["vueltas"]))
        self.assertEqual(self.r["programacion"]["estado"], "completado")
        self.assertEqual(self.r["programacion"]["ejecuciones"], 2)

    def test_primera_vuelta_crea_el_predictivo_a_su_hora_con_senuelo(self):
        v = self.vuelta("2026-11-23", "08:00")
        self.assertEqual(v["corrio_a"], "07:50:02")         # se prepara IVR_ANTICIPO (10 min) antes
        self.assertEqual(len(v["creadas"]), 1)
        c = self.r["campanas"][v["creadas"][0]]
        self.assertEqual(c["nombre"], "PRED VUELTAS - 23 NOV")
        self.assertEqual(c["tipo"], "Predictivo")
        self.assertEqual(c["cola"], "9057")
        self.assertEqual(c["hora_inicio"], "08:00")
        self.assertEqual(v["subidas"], [["1", "2", "3", "4", "5"]])   # 4 clientes + 1 señuelo
        self.assertEqual(self.cargue_de(v)["contactos"], ["C1", "C2", "C3", "C4", "SENUELO"])
        self.assertEqual(v["siguiente"], "2026-11-23 08:30")

    def test_segunda_vuelta_suma_los_nuevos_a_la_misma_campana(self):
        primera = self.vuelta("2026-11-23", "08:00")["campana_id"]
        v = self.vuelta("2026-11-23", "08:30")
        self.assertEqual(v["creadas"], [])
        self.assertEqual(v["campana_id"], primera)
        self.assertEqual(v["subidas"], [["6", "7", "8"]])    # después de 4 clientes + 1 señuelo
        self.assertEqual(self.contactos(primera), ["C1", "C2", "C3", "C4", "C5", "C6", "C7", "SENUELO"])
        self.assertIn("3 enviados de 3 nuevos", v["resumen"])

    def test_vuelta_sin_nuevos_no_toca_estaq(self):
        v = self.vuelta("2026-11-23", "09:00")
        self.assertEqual(v["subidas"], [])
        self.assertEqual(v["creadas"], [])
        self.assertEqual(v["ultimo_resultado"], "completado")
        self.assertGreaterEqual(self.r["envios_sin_clientes"], 2)   # 09:00 del lunes y 10:00 del martes

    def test_campana_terminada_en_estaq_crea_otra_para_el_resto_del_dia(self):
        terminada = self.vuelta("2026-11-23", "09:00")["campana_id"]
        v = self.vuelta("2026-11-23", "09:30")
        self.assertEqual(len(v["creadas"]), 1)
        nueva = v["creadas"][0]
        self.assertNotEqual(nueva, terminada)
        c = self.r["campanas"][nueva]
        self.assertEqual(c["nombre"], "PRED VUELTAS 2 - 23 NOV")
        self.assertEqual(c["hora_inicio"], "09:30")
        self.assertEqual(v["subidas"], [["1", "2", "3"]])
        self.assertEqual(self.cargue_de(v)["contactos"], ["C8", "C9", "SENUELO"])
        self.assertEqual(len(self.registros(terminada)), 8)   # a la terminada no se le subió nada
        cargue = [c for c in self.r["cargues"] if c["campana_id"] == nueva][0]
        self.assertIn("Terminada", cargue["mensaje"])

    def test_campana_pausada_recibe_los_nuevos_y_lo_avisa(self):
        pausada = self.vuelta("2026-11-23", "09:30")["campana_id"]
        v = self.vuelta("2026-11-23", "10:00")
        self.assertEqual(v["creadas"], [])
        self.assertEqual(v["subidas"], [["4"]])
        self.assertEqual(self.contactos(pausada), ["C8", "C9", "C10", "SENUELO"])
        cargue = [c for c in self.r["cargues"] if c["campana_id"] == pausada][-1]
        self.assertIn("pausada", cargue["mensaje"])
        # Fin del día: la próxima es la primera del martes, que crea su propia campaña.
        self.assertEqual(v["siguiente"], "2026-11-24 08:00")
        self.assertIsNone(v["campana_id"])

    def test_cada_cliente_del_dia_queda_una_sola_vez(self):
        for dia, sufijo in (("2026-11-23", "23 NOV"), ("2026-11-24", "24 NOV")):
            del_dia = [cid for cid, c in self.r["campanas"].items() if c["dia"] == dia and not c["borrada"]]
            contactos = [r["contacto"] for cid in del_dia for r in self.registros(cid).values()
                         if r["contacto"] != "SENUELO"]
            self.assertEqual(len(contactos), len(set(contactos)), f"cliente repetido el {dia}")
        lunes = [r["contacto"] for cid, c in self.r["campanas"].items() if c["dia"] == "2026-11-23"
                 for r in self.registros(cid).values() if r["contacto"] != "SENUELO"]
        self.assertEqual(sorted(lunes, key=lambda c: int(c[1:])), [f"C{n}" for n in range(1, 11)])

    def test_otro_dia_crea_su_campana_y_vuelve_a_subir_a_todos(self):
        v = self.vuelta("2026-11-24", "08:00")
        self.assertEqual(len(v["creadas"]), 1)
        c = self.r["campanas"][v["creadas"][0]]
        self.assertEqual(c["nombre"], "PRED VUELTAS - 24 NOV")
        self.assertEqual(v["subidas"], [["1", "2", "3", "4"]])
        self.assertEqual(self.cargue_de(v)["contactos"], ["C1", "C2", "C3", "SENUELO"])

    def test_si_estaq_falla_los_clientes_salen_en_la_siguiente_vuelta(self):
        campana = self.vuelta("2026-11-24", "08:00")["campana_id"]
        fallida = self.vuelta("2026-11-24", "08:30")
        self.assertEqual(fallida["fallos_subida"], 1)
        self.assertEqual(fallida["ultimo_resultado"], "fallido")
        self.assertEqual(fallida["estado"], "pendiente")       # sigue con la próxima vuelta
        self.assertEqual(fallida["siguiente"], "2026-11-24 09:00")
        self.assertEqual(fallida["ya_enviados_hoy"], 3)        # los 2 de la vuelta fallida se liberaron
        v = self.vuelta("2026-11-24", "09:00")
        self.assertEqual(v["subidas"], [["5", "6"]])
        self.assertEqual(self.contactos(campana), ["C1", "C2", "C3", "C4", "C5", "SENUELO"])
        self.assertGreaterEqual(self.r["envios_error"], 1)

    def test_campana_borrada_y_vuelta_tarde_crea_otra_con_hora_que_no_paso(self):
        borrada = self.vuelta("2026-11-24", "09:00")["campana_id"]
        v = self.vuelta("2026-11-24", "09:30")
        self.assertEqual(v["corrio_a"], "09:31:30")
        self.assertEqual(len(v["creadas"]), 1)
        nueva = self.r["campanas"][v["creadas"][0]]
        self.assertNotEqual(v["creadas"][0], borrada)
        self.assertEqual(nueva["hora_inicio"], "09:34")        # no 09:31: la hora ya habría pasado
        self.assertGreater(nueva["hora_inicio"], nueva["creada"][:5])
        self.assertEqual(self.contactos(v["creadas"][0]), ["C6", "SENUELO"])

    def test_codigos_unicos_en_cada_campana(self):
        for cid in self.r["campanas"]:
            codigos = [c["codigos"] for c in self.r["cargues"] if c["campana_id"] == cid and c["estado"] == "cargado"]
            todos = [x for lista in codigos for x in lista]
            self.assertEqual(len(todos), len(set(todos)), f"códigos repetidos en la campaña {cid}")
            self.assertEqual(sorted(todos), list(range(1, len(todos) + 1)))


class AntesDelArreglo(unittest.TestCase):
    """El mismo escenario con lo que hacía antes (cada subida numerada desde 1, sin mirar la campaña):
    demuestra que el EstaQ de mentira reproduce la pérdida de clientes que se arregló."""

    @classmethod
    def setUpClass(cls):
        cls.r = _simular("sin_arreglo")

    def test_la_segunda_vuelta_perdia_a_sus_nuevos(self):
        v = {(x["dia"], x["vuelta"]): x for x in self.r["vueltas"]}
        primera = v[("2026-11-23", "08:00")]["campana_id"]
        self.assertEqual(v[("2026-11-23", "08:30")]["subidas"], [["1", "2", "3"]])
        contactos = {r["contacto"] for r in self.r["campanas"][primera]["registros"].values()}
        self.assertNotIn("C5", contactos)   # EstaQ no los sumó: nunca se iban a marcar
        self.assertEqual(len(self.r["campanas"][primera]["registros"]), 5)


if __name__ == "__main__":
    unittest.main()
