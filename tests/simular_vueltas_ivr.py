"""
simular_vueltas_ivr.py — Simula días completos de una programación del Marcador
"cada 30 minutos" que sube clientes a un predictivo de EstaQ, corriendo el código
real de app.py (ejecutar_programacion_ivr, agendar_programacion_ivr,
_ivr_siguiente_vuelta...) contra un EstaQ y un BigQuery de mentira.

NO se corre a mano sobre la carpeta del proyecto: lo lanza tests/test_vueltas_ivr.py
dentro de una copia del proyecto en una carpeta temporal, con su propio app.db vacío
y un config.json sin credenciales. Además, antes de importar app.py:
  - se bloquea toda conexión de red que no sea a localhost (EstaQ, BigQuery, Gmail,
    Infobip: cualquier intento falla con OSError);
  - el scheduler no arranca (BackgroundScheduler.start no hace nada), así que ningún
    job de la app corre; los jobs de la programación se corren a mano, a su hora;
  - el reloj de app.py es falso (se mueve vuelta por vuelta).

EstaQ de mentira: se porta como el real en lo que importa aquí. Un registro cuyo
código de cliente (columna 1 del CSV) ya está en la campaña NO se suma (15/10/2026,
campaña 173779: 162 + 162 con los mismos códigos = 162), y subir a una campaña
borrada no da error.

Uso: python simular_vueltas_ivr.py <carpeta_copia> [con_arreglo|sin_arreglo]
Imprime al final una línea «RESULTADO_JSON: {...}».
"""

import json
import os
import socket
import sys
from datetime import datetime as _datetime, timedelta

CARPETA = os.path.normcase(os.path.realpath(sys.argv[1]))
MODO = sys.argv[2] if len(sys.argv) > 2 else "con_arreglo"

# ── 1. Aislamiento: nada sale de esta máquina ─────────────────────────────
_LOCALES = {None, "127.0.0.1", "localhost", "::1"}
_connect_real = socket.socket.connect
_getaddrinfo_real = socket.getaddrinfo


def _connect_local(self, direccion):
    host = direccion[0] if isinstance(direccion, tuple) else direccion
    if host in _LOCALES:
        return _connect_real(self, direccion)
    raise OSError(f"Red bloqueada en la prueba: {direccion}")


def _getaddrinfo_local(host, *args, **kwargs):
    if host in _LOCALES:
        return _getaddrinfo_real(host, *args, **kwargs)
    raise socket.gaierror(f"DNS bloqueado en la prueba: {host}")


socket.socket.connect = _connect_local
socket.socket.connect_ex = lambda self, direccion: _connect_local(self, direccion) or 0
socket.getaddrinfo = _getaddrinfo_local
for _var in ("WOLKVOX_COPIA_PRUEBA", "GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_KEY_PATH"):
    os.environ.pop(_var, None)
os.environ["CLOUDSDK_CONFIG"] = os.path.join(CARPETA, "gcloud_vacio")


class _BigQueryFalso:
    """Cliente de BigQuery que no hace nada: cualquier llamada falla (la app no lo debe necesitar aquí)."""
    project = "prueba-sin-bigquery"

    def __getattr__(self, nombre):
        def _no(*args, **kwargs):
            raise RuntimeError(f"BigQuery de mentira: la prueba no permite {nombre}()")
        return _no


import types  # noqa: E402

_conexion = types.ModuleType("conexion_bigquery")   # en vez del real: sin credenciales ni gcloud
_conexion.PROJECT_ID = "capable-arbor-209819"
_conexion.client = _BigQueryFalso()
_conexion.creds = None
_conexion.get_bigquery_client = lambda *a, **k: _conexion.client
_conexion.authenticate_google = lambda *a, **k: None
sys.modules["conexion_bigquery"] = _conexion

from apscheduler.schedulers.background import BackgroundScheduler  # noqa: E402

BackgroundScheduler.start = lambda self, *a, **k: None   # ningún job de la app corre solo

os.chdir(CARPETA)
sys.path = [CARPETA] + [p for p in sys.path if os.path.abspath(p or ".") != os.path.dirname(CARPETA)]

import app as A  # noqa: E402
import services.estaq_service as es  # noqa: E402
from database import ProgramacionIvr, ClienteEnviadoVuelta  # noqa: E402

def _ruta(valor):
    return os.path.normcase(os.path.realpath(valor))


assert _ruta(os.path.dirname(A.__file__)) == CARPETA, "app.py no es el de la copia"
assert _ruta(A.app.config["SQLALCHEMY_DATABASE_URI"].split("///", 1)[1]).startswith(CARPETA), "app.db no es el de la copia"


# ── 2. Reloj falso de app.py ──────────────────────────────────────────────
class Reloj(_datetime):
    actual = None

    @classmethod
    def now(cls, tz=None):
        if tz is None:
            return cls.actual
        return tz.localize(cls.actual) if hasattr(tz, "localize") else cls.actual.replace(tzinfo=tz)


A.datetime = Reloj


# ── 3. EstaQ de mentira ───────────────────────────────────────────────────
class EstaqFalso:
    campanas = {}          # id -> datos
    siguiente_id = 900001
    fallar_subidas = 0     # cuántas subidas siguientes fallan (EstaQ caído)
    llamadas = []

    def __init__(self, config=None):
        pass

    def login(self):
        EstaqFalso.llamadas.append(["login"])

    def nombres_campanas(self, desde, hasta=None):
        return {c["nombre"] for c in self.campanas.values() if c["dia"] == desde and not c["borrada"]}

    def crear_campana(self, campos, audios=None):
        nombre = campos["Nombre"]
        if nombre in self.nombres_campanas(campos["DiaInicio"]):
            raise es.EstaqError(f"Ya existe una campaña llamada '{nombre}' en EstaQ.")
        cid = str(EstaqFalso.siguiente_id)
        EstaqFalso.siguiente_id += 1
        EstaqFalso.campanas[cid] = {
            "nombre": nombre, "dia": campos["DiaInicio"], "estado": "En ejecución", "borrada": False,
            "tipo": campos.get("Tipo"), "cola": campos.get("ColaDestino"), "hora_inicio": campos.get("HoraInicio"),
            "hora_final": campos.get("HoraFinal"), "creada": Reloj.actual.strftime("%H:%M:%S"), "registros": {},
        }
        EstaqFalso.llamadas.append(["crear", cid, nombre])
        return cid

    def subir_registros(self, campana_id, filas, destinos, separador=";"):
        if EstaqFalso.fallar_subidas:
            EstaqFalso.fallar_subidas -= 1
            EstaqFalso.llamadas.append(["subir_fallo", str(campana_id)])
            raise es.EstaqError("EstaQ respondió 500 al subir el archivo.")
        EstaqFalso.llamadas.append(["subir", str(campana_id), [f[0] for f in filas]])
        campana = self.campanas.get(str(campana_id))
        if campana is None or campana["borrada"]:
            return {"enviados": len(filas), "mensaje": ""}   # EstaQ no avisa
        pos = {d: i + 1 for i, d in enumerate(destinos)}
        for fila in filas:
            if fila[0] in campana["registros"]:
                continue   # como EstaQ: un código que ya está no se suma
            campana["registros"][fila[0]] = {"contacto": fila[pos[es.DESTINO_CONTACTO]],
                                             "telefono": fila[pos["Telefono 1"]]}
        return {"enviados": len(filas), "mensaje": ""}

    def registros_campana(self, campana_id, por_pagina=1000):
        EstaqFalso.llamadas.append(["ver_telefonos", str(campana_id)])
        campana = self.campanas.get(str(campana_id))
        if campana is None or campana["borrada"]:
            return []
        return [{"CodCliente": cod, "Info 1": r["contacto"], "Teléfono": r["telefono"],
                 "Estado": r.get("estado") or "No Marcado"}
                for cod, r in campana["registros"].items()]

    def total_registros(self, campana_id):
        campana = self.campanas.get(str(campana_id))
        return None if campana is None or campana["borrada"] else len(campana["registros"])

    def campanas_detalle(self, desde=None, hasta=None, estado=""):
        EstaqFalso.llamadas.append(["listado", desde])
        return [{"id": cid, "nombre": c["nombre"], "estado": c["estado"], "inicio": c["dia"], "fin": c["dia"]}
                for cid, c in self.campanas.items()
                if not c["borrada"] and (desde is None or desde <= c["dia"] <= (hasta or desde))]


es.EstaqClient = EstaqFalso

# ── 4. BigQuery y lo que sale de este PC, de mentira ──────────────────────
FILAS = {"actuales": []}


def cliente(n):
    return {"Contacto__c": f"C{n}", "Telefono": f"31000000{n:02d}", "Nombre": f"CLIENTE {n}"}


A.fetch_data_from_bigquery = lambda query: [dict(f) for f in FILAS["actuales"]]
A.get_blacklist_phones = lambda: set()
A._filtro_cartera_excluidos = lambda rows: {}   # filtro de cartera (BigQuery): nadie excluido
A._ivr_en_marcador_hoy = lambda: {"contactos": set(), "telefonos": set()}
A._ivr_init_bq = lambda: True
A._otro_pc_la_corre = lambda *a, **k: None
A._aviso_campana_omnic = lambda *a, **k: None   # sin correo ni Ciclo (BigQuery)

if MODO == "sin_arreglo":
    # Lo que hacía antes: cada subida numerada desde 1 y sin mirar el estado de la campaña.
    A._ivr_codigos_siguientes = lambda cliente_estaq, campana_id, filas: (filas, None)
    A._ivr_campana_en_estaq = lambda *a, **k: False

# ── 5. La programación: predictivo, cada 30 min de 08:00 a 10:00, dos días ──
DIA1, DIA2 = "2026-11-23", "2026-11-24"   # lunes y martes (sin festivo)
Reloj.actual = _datetime(2026, 11, 23, 7, 40)
with A.app.app_context():
    form = {"repetir": "diaria", "hora_inicio": "08:00", "fecha_inicio": DIA1, "fecha_fin": DIA2,
            "cada_minutos": "30", "hora_fin": "10:00"}
    if MODO == "horas_fijas":
        # «A horas fijas» 08:00 y 09:30 (la hora de inicio de la pantalla no manda: va la primera).
        form = {"repetir": "diaria", "hora_inicio": "11:11", "fecha_inicio": DIA1, "fecha_fin": DIA2,
                "cada_minutos": "horas", "horas_vueltas": "09:30,08:00"}
    cuando, motivo = A._ivr_cuando_programacion(form, Reloj.actual)
    assert not motivo, motivo
    extra = {}
    if MODO == "campana_fija":
        # Campaña que ya existe en EstaQ (cargada fuera de Omnic con C1 y C2), del lunes al 31/12.
        EstaqFalso.campanas["777"] = {
            "nombre": "PRED EXISTENTE", "dia": DIA1, "estado": "En ejecución", "borrada": False, "tipo": "Predictivo",
            "cola": "9057", "hora_inicio": "07:00", "hora_final": "19:00", "creada": "07:00:00",
            "registros": {"1": {"contacto": "C1", "telefono": "3100000001"}, "2": {"contacto": "C2", "telefono": "3100000002"}}}
        form = {"repetir": "diaria", "hora_inicio": "08:00", "fecha_inicio": DIA1, "fecha_fin": DIA2,
                "cada_minutos": "horas", "horas_vueltas": "08:00,09:30"}
        cuando, motivo = A._ivr_cuando_programacion(form, Reloj.actual)
        assert not motivo, motivo
        extra = {"campana_fija": "777"}
    prog = ProgramacionIvr(
        nombre="PRED VUELTAS", tipo_marcado="predictivo", consulta_sql="SELECT Contacto__c, Telefono, Nombre FROM x",
        mapeo=json.dumps({"Telefono 1": "Telefono", "Nombre del Cliente": "Nombre"}),
        campos=json.dumps({"Nombre": "PRED VUELTAS", "ColaDestino": "9057", "Factor": "2",
                           "EstadoRemarcar1": "on", "EstadoRemarcar2": "on", "_audios": {}}),
        excluir_duplicados=False, usuario="prueba@omnic", **cuando, **extra)
    A.db.session.add(prog)
    A.db.session.commit()
    PID = prog.id
    A.agendar_programacion_ivr(prog)


def campana(cid):
    return EstaqFalso.campanas[str(cid)]


# Lo que pasa antes de cada vuelta: (día, vuelta) -> función
def _terminar_campana_de_hoy():
    with A.app.app_context():
        campana(db_prog().campana_id)["estado"] = "Terminada"


def _pausar_campana_de_hoy():
    with A.app.app_context():
        campana(db_prog().campana_id)["estado"] = "Pausada"


def _borrar_campana_de_hoy():
    with A.app.app_context():
        campana(db_prog().campana_id)["borrada"] = True


def _fallar_subida():
    EstaqFalso.fallar_subidas = 1


ESCENARIO = {
    (DIA1, "08:00"): ([1, 2, 3, 4], None),
    (DIA1, "08:30"): ([1, 2, 3, 4, 5, 6, 7], None),            # 3 nuevos → a la misma campaña
    (DIA1, "09:00"): ([1, 2, 3, 4, 5, 6, 7], None),            # nadie nuevo → SIN CLIENTES
    (DIA1, "09:30"): ([1, 2, 3, 4, 5, 6, 7, 8, 9], _terminar_campana_de_hoy),   # terminó en EstaQ
    (DIA1, "10:00"): ([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], _pausar_campana_de_hoy),  # pausada
    (DIA2, "08:00"): ([1, 2, 3], None),                        # otro día: campaña nueva, todos nuevos
    (DIA2, "08:30"): ([1, 2, 3, 4, 5], _fallar_subida),        # EstaQ falla al subir
    (DIA2, "09:00"): ([1, 2, 3, 4, 5], None),                  # los 2 de la vuelta fallida, otra vez
    (DIA2, "09:30"): ([1, 2, 3, 4, 5, 6], _borrar_campana_de_hoy),  # la borraron; corre tarde
    (DIA2, "10:00"): ([1, 2, 3, 4, 5, 6], None),
}
if MODO == "horas_fijas":
    ESCENARIO = {
        (DIA1, "08:00"): ([1, 2, 3, 4], None),
        (DIA1, "09:30"): ([1, 2, 3, 4, 5, 6, 7], None),    # 3 nuevos → a la misma campaña
        (DIA2, "08:00"): ([1, 2, 3], None),                # otro día: campaña nueva
        (DIA2, "09:30"): ([1, 2, 3, 4, 5], None),
    }
if MODO == "campana_fija":
    def _terminar_la_fija():
        EstaqFalso.campanas["777"]["estado"] = "Terminada"

    def _marcados_menos_c6():
        # El lunes la campaña marcó a todos menos a C6, que sigue por marcar el martes temprano.
        for r in EstaqFalso.campanas["777"]["registros"].values():
            r["estado"] = "No Marcado" if r["contacto"] == "C6" else "Marcado, no contestado"
    # Cada día empieza en 0 (jtortiz 16/12/2026): lo de otro día ya marcado vuelve a subir.
    ESCENARIO = {
        (DIA1, "08:00"): ([1, 2, 3, 4], None),             # C1 y C2 siguen por marcar en la campaña → suben C3 y C4
        (DIA1, "09:30"): ([1, 2, 3, 4, 5, 6], None),       # suben C5 y C6 (C3 y C4 ya se cargaron hoy)
        (DIA2, "08:00"): ([1, 2, 3, 4, 5, 6, 7], _marcados_menos_c6),   # otro día: todos menos C6 (por marcar)
        (DIA2, "09:30"): ([1, 2, 3, 4, 5, 6, 7, 8], _terminar_la_fija),   # terminó: no sube ni crea otra
    }
# La app corre la vuelta 09:30 tarde, a las 09:31:30 (el job sale IVR_ANTICIPO antes de la hora).
TARDE = {(DIA2, "09:30"): A.IVR_ANTICIPO + timedelta(minutes=1, seconds=30)}


def db_prog():
    return A.db.session.get(ProgramacionIvr, PID)


vueltas = []
for _ in range(20):
    with A.app.app_context():
        prog = db_prog()
        if prog.estado != "pendiente":
            break
        trabajo = A.scheduler.get_job(A._ivr_job_id(PID))
        assert trabajo is not None, "la programación quedó pendiente sin job"
        corre = trabajo.trigger.run_date.astimezone(A.COLOMBIA_TZ).replace(tzinfo=None)
        clave = (prog.fecha_programada.strftime("%Y-%m-%d"), prog.fecha_programada.strftime("%H:%M"))
    if clave not in ESCENARIO:
        vueltas.append({"dia": clave[0], "vuelta": clave[1], "inesperada": True})
        break
    clientes, antes = ESCENARIO[clave]
    FILAS["actuales"] = [cliente(n) for n in clientes]
    if antes:
        antes()
    Reloj.actual = corre + TARDE.get(clave, timedelta(seconds=2))
    llamadas_antes = len(EstaqFalso.llamadas)
    A.ejecutar_programacion_ivr(PID)
    with A.app.app_context():
        prog = db_prog()
        A.db.session.refresh(prog)
        hechas = EstaqFalso.llamadas[llamadas_antes:]
        vueltas.append({
            "dia": clave[0], "vuelta": clave[1], "corrio_a": Reloj.actual.strftime("%H:%M:%S"),
            "estado": prog.estado, "campana_id": prog.campana_id, "resumen": prog.resumen_vuelta,
            "ultimo_error": prog.ultimo_error, "ultimo_resultado": prog.ultimo_resultado,
            "siguiente": prog.fecha_programada.strftime("%Y-%m-%d %H:%M") if prog.fecha_programada else None,
            "creadas": [x[1] for x in hechas if x[0] == "crear"],
            "subidas": [x[2] for x in hechas if x[0] == "subir"],
            "fallos_subida": sum(1 for x in hechas if x[0] == "subir_fallo"),
            "listados": sum(1 for x in hechas if x[0] == "listado"),
            "ya_enviados_hoy": ClienteEnviadoVuelta.query.filter_by(
                canal="ivr", programacion_id=str(PID), fecha=clave[0]).count(),
        })

with A.app.app_context():
    from database import IvrCargue
    prog = db_prog()
    cargues = []
    for c in IvrCargue.query.order_by(IvrCargue.id).all():
        registros = sorted(c.registros, key=lambda r: r.consecutivo)
        cargues.append({"campana_id": c.campana_id, "nombre": c.campana_nombre, "estado": c.estado,
                        "enviados": c.enviados, "mensaje": c.mensaje_estaq,
                        "codigos": [int(r.consecutivo) for r in registros],
                        "contactos": [r.contacto_id for r in registros]})
    final = {"estado": prog.estado, "ejecuciones": prog.ejecuciones, "campana_id": prog.campana_id}

envios = ""
carpeta_envios = os.path.join(CARPETA, "logs", "envios")
if os.path.isdir(carpeta_envios):
    for archivo in sorted(os.listdir(carpeta_envios)):
        with open(os.path.join(carpeta_envios, archivo), encoding="utf-8", errors="replace") as fh:
            envios += fh.read()

resultado = {
    "modo": MODO,
    "vueltas": vueltas,
    "campanas": {cid: {**{k: v for k, v in c.items() if k != "registros"},
                       "registros": c["registros"]} for cid, c in EstaqFalso.campanas.items()},
    "cargues": cargues,
    "programacion": final,
    "envios_sin_clientes": envios.count("· IVR · SIN CLIENTES"),
    "envios_enviado": envios.count("· IVR · ENVIADO"),
    "envios_error": envios.count("· IVR · ERROR"),
}
sys.stdout.flush()
print("RESULTADO_JSON: " + json.dumps(resultado, ensure_ascii=False), flush=True)
os._exit(0)   # sin los atexit de la app (subir transcripciones, etc.)
