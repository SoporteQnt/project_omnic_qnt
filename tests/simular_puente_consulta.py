"""
simular_puente_consulta.py — Corre el Puente en vivo con fuente «consulta generadora» con el código
real de app.py / puente_ivr_web.py contra un EstaQ, una API y un BigQuery de mentira.

NO se corre a mano sobre la carpeta del proyecto: lo lanza tests/test_puente_consulta.py dentro de
una copia del proyecto en una carpeta temporal (app.db vacío, config.json sin credenciales). Antes
de importar app.py se bloquea toda conexión de red que no sea a localhost y el scheduler no arranca.

Uso: python simular_puente_consulta.py <carpeta_copia>
Imprime al final una línea «RESULTADO_JSON: {...}».
"""
import json
import os
import socket
import sys
import types

CARPETA = os.path.normcase(os.path.realpath(sys.argv[1]))

# ── 1. Aislamiento: nada sale de esta máquina ─────────────────────────────
_LOCALES = {None, "127.0.0.1", "localhost", "::1"}
_connect_real, _getaddrinfo_real = socket.socket.connect, socket.getaddrinfo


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
    project = "prueba-sin-bigquery"

    def __getattr__(self, nombre):
        def _no(*args, **kwargs):
            raise RuntimeError(f"BigQuery de mentira: la prueba no permite {nombre}()")
        return _no


_conexion = types.ModuleType("conexion_bigquery")
_conexion.PROJECT_ID = "capable-arbor-209819"
_conexion.client = _BigQueryFalso()
_conexion.creds = None
_conexion.get_bigquery_client = lambda *a, **k: _conexion.client
_conexion.authenticate_google = lambda *a, **k: None
sys.modules["conexion_bigquery"] = _conexion

from apscheduler.schedulers.background import BackgroundScheduler  # noqa: E402

BackgroundScheduler.start = lambda self, *a, **k: None

os.chdir(CARPETA)
sys.path = [CARPETA] + [p for p in sys.path if os.path.abspath(p or ".") != os.path.dirname(CARPETA)]

import app as A  # noqa: E402
import horario_contacto  # noqa: E402
import puente_ivr_web as W  # noqa: E402
import services.estaq_service as es  # noqa: E402
from services import estaq_api  # noqa: E402
from backend import db  # noqa: E402
from database import IvrCargue, IvrCargueRegistro, PuenteIvr, PuenteIvrEnviado, Usuario  # noqa: E402

assert os.path.normcase(os.path.realpath(os.path.dirname(A.__file__))) == CARPETA, "app.py no es el de la copia"

DESTINO = "180376"
CONSULTA = "SELECT Contacto__c, Telefono_1, Operado_Por__c FROM Campanas.Campanas_intradia"

# ── 2. Mundo de mentira ───────────────────────────────────────────────────
# Lo que devuelve la consulta (BigQuery) en cada vuelta.
FILAS = {"vuelta": [
    {"Contacto__c": "C_CARGADO", "Telefono_1": "3001111111", "Operado_Por__c": "MANT"},   # cargado por Omnic
    {"Contacto__c": "C_ESTAQ", "Telefono_1": "3002222222", "Operado_Por__c": "MANT"},     # en Ver Teléfonos
    {"Contacto__c": "C_MISMO_TEL", "Telefono_1": "3003333333", "Operado_Por__c": "MANT"}, # su teléfono ya está
    {"Contacto__c": "C_TUTELA", "Telefono_1": "3004444444", "Operado_Por__c": "MANT"},    # lista negra
    {"Contacto__c": "C_CORTO", "Telefono_1": "30055", "Operado_Por__c": "MANT"},          # inválido
    {"Contacto__c": "C_NUEVO1", "Telefono_1": "3006666666", "Operado_Por__c": "MANT"},
    {"Contacto__c": "C_NUEVO2", "Telefono_1": "573007777777", "Operado_Por__c": "MANT"},  # con 57
]}
REGISTROS_DESTINO = [
    {"CodCliente": "1", "Teléfono": "3002222222", "Estado": "No Marcado", "Info 1": "C_ESTAQ"},
    {"CodCliente": "2", "Teléfono": "3003333333", "Estado": "Marcado", "Info 1": "OTRO"},
]
ENVIADOS_API = []
LEER_DESTINO_FALLA = {"si": False}

# Fuente IVR (desde el 04/12/2026 el puente lee EstaQ por la API, sin la sesión web).
ORIGEN_IVR, DESTINO_IVR = "181100", "181200"
REGISTROS_ORIGEN_API = [   # tal como los devuelve Solati_MarcadorEstadoTelefonos
    {"CodCliente": 1, "Telefono1": "3101111111", "status": 93, "Info1": "C_IVR1", "NombreCliente": "ANA"},
    {"CodCliente": 2, "Telefono1": "3102222222", "status": 92, "Info1": "C_IVR2", "NombreCliente": ""},
    {"CodCliente": 3, "Telefono1": "3103333333", "status": 11, "Info1": "C_IVR3", "NombreCliente": ""},
    {"CodCliente": 4, "Telefono1": "3104444444", "status": 93, "Info1": "SENUELO", "NombreCliente": "X"},
]
ESTADO_DESTINO_IVR = {"estado": "Pausada"}
ESTADO_ORIGEN_IVR = {"estado": "En ejecución"}   # estaq_api.estado_campana de la campaña de origen
LLAMADAS_API = {"telefonos": [], "listado": 0}
ACCIONES_WEB = []
SESIONES_WEB = {"login": 0}
TELEFONOS_FALLA = {"si": False}


class EstaqFalso:
    def __init__(self, config=None):
        pass

    def login(self):
        SESIONES_WEB["login"] += 1

    def registros_campana(self, campana_id, por_pagina=1000):
        assert str(campana_id) == DESTINO, campana_id
        if LEER_DESTINO_FALLA["si"]:
            raise es.EstaqError("EstaQ no respondió")
        return list(REGISTROS_DESTINO)

    def campanas_detalle(self):
        return [{"id": DESTINO, "estado": "En ejecución", "acciones": {}},
                {"id": DESTINO_IVR, "estado": ESTADO_DESTINO_IVR["estado"],
                 "acciones": {"pausa": f"Campanna_Listado.php?CEstado={DESTINO_IVR}&Pausa=3",
                              "pausa_titulo": "Reanudar"}}]

    def accion_campana(self, campana, accion, veces=1):
        ACCIONES_WEB.append((campana["id"], accion))
        if accion == "pausa":
            ESTADO_DESTINO_IVR["estado"] = "En ejecución"
        return ""


def _agregar(campana, data):
    ENVIADOS_API.append({"campana": str(campana), "data": data})
    # Lo agregado aparece en Ver Teléfonos de la destino
    for d in data:
        REGISTROS_DESTINO.append({"Teléfono": d["telefono1"], "Estado": "No Marcado", "Info 1": d["nombre"]})
    return {"status": 200, "texto": '{"ok":true}'}


def _telefonos(campana_id, status=None, fecha=None, cfg=None):
    LLAMADAS_API["telefonos"].append([str(campana_id), status])
    if TELEFONOS_FALLA["si"]:
        raise estaq_api.EstaqApiError("La API de EstaQ respondió HTTP 500 sin JSON.")
    if str(campana_id) == DESTINO:
        return EstaqFalso().registros_campana(campana_id)
    assert str(campana_id) == ORIGEN_IVR, campana_id
    codigos = None if status is None else ({int(status)} if isinstance(status, (int, str)) else set(status))
    return [estaq_api.registro_de_api(x) for x in REGISTROS_ORIGEN_API if codigos is None or x["status"] in codigos]


def _listado(desde=None, hasta=None, cfg=None):
    LLAMADAS_API["listado"] += 1
    return [{"id": DESTINO, "nombre": "MONEY", "estado": "En ejecución"},
            {"id": ORIGEN_IVR, "nombre": "IVR MANTO - 04 DIC", "estado": "En ejecución"},
            {"id": DESTINO_IVR, "nombre": "PRED MANTO", "estado": ESTADO_DESTINO_IVR["estado"]}]


es.EstaqClient = EstaqFalso
estaq_api.configurada = lambda: True
estaq_api.agregar_registros = _agregar
estaq_api.telefonos = _telefonos
estaq_api.listado = _listado
estaq_api.estado_campana = lambda campana_id, cfg=None: (
    {"id": str(campana_id), "estado": ESTADO_ORIGEN_IVR["estado"]} if str(campana_id) == ORIGEN_IVR else None)
horario_contacto.motivo_fuera_de_horario = lambda *a, **k: None
A.get_blacklist_phones = lambda: {"3004444444"}
A._filtro_cartera_excluidos = lambda rows: {}   # filtro de cartera (BigQuery): nadie excluido
A.fetch_data_from_bigquery = lambda sql: [dict(f) for f in FILAS["vuelta"]]
assert W._estimar_consulta is A._puente_estimar_consulta, "app.py no instaló estimar_consulta"
W._estimar_consulta = lambda sql: 0.98   # el real hace un dry run en BigQuery
assert W._leer_consulta is not None, "app.py no instaló leer_consulta"

res = {}
with A.app.app_context():
    db.create_all()
    u = Usuario(usuario="prueba", nombre="Prueba", clave_hash="x", perfil="admin", activo=True)
    db.session.add(u)
    cargue = IvrCargue(campana_id=DESTINO, campana_nombre="MONEY TIEMPO HABLADO CONT3C MAN - 30 NOV",
                       tipo_marcado="predictivo", enviados=1, consulta_sql=CONSULTA, estado="cargado", usuario="prueba")
    cargue.registros.append(IvrCargueRegistro(consecutivo=1, contacto_id="C_CARGADO", telefono="3001111111"))
    db.session.add(cargue)
    db.session.commit()
    uid = u.id

cli = A.app.test_client()
with cli.session_transaction() as s:
    s["usuario_id"] = uid

# La pantalla carga con las dos fuentes
r = cli.get("/ivr/puente")
html = r.get_data(as_text=True)
res["pagina"] = {"status": r.status_code, "fuente_consulta": 'value="consulta"' in html,
                 "boton_traer": "ptTraerConsulta" in html, "cada_consulta": "[5, 10, 15, 20, 30, 60]" in html}

# La consulta con la que se cargó la campaña destino
r = cli.get(f"/api/ivr/puente/consulta-de/{DESTINO}", headers={"Accept": "application/json"})
res["consulta_de"] = {"status": r.status_code, "igual": (r.get_json() or {}).get("consulta_sql") == CONSULTA}
r = cli.get("/api/ivr/puente/consulta-de/999999", headers={"Accept": "application/json"})
res["consulta_de_inexistente"] = r.status_code

# Guardar: sin consulta falla; con consulta y 3 min falla; con 10 min queda
base = {"nombre": "TERCEROS 180376", "campana_destino": DESTINO, "fuente": "consulta", "max_por_vuelta": 500}
res["sin_consulta"] = cli.post("/api/ivr/puente", json={**base, "cada_minutos": 10}).status_code
res["cada_3"] = cli.post("/api/ivr/puente", json={**base, "consulta_sql": CONSULTA, "cada_minutos": 3}).status_code
r = cli.post("/api/ivr/puente", json={**base, "consulta_sql": CONSULTA, "cada_minutos": 10})
d = r.get_json()
res["guardar"] = {"status": r.status_code, "mensaje": d.get("message"), "fuente": d["puente"]["fuente"]}
pid = d["puente"]["id"]

# Vuelta 1: solo C_NUEVO1 y C_NUEVO2
res["vuelta1"] = W.correr_vuelta(pid, manual=True)
res["api1"] = [[x["nombre"], x["telefono1"], x["oblig"]] for e in ENVIADOS_API for x in e["data"]]
res["api1_campanas"] = sorted({e["campana"] for e in ENVIADOS_API})

# Vuelta 2: la consulta trae un tercero nuevo; los de antes ya están en la destino
FILAS["vuelta"].append({"Contacto__c": "C_NUEVO3", "Telefono_1": "3008888888", "Operado_Por__c": "MANT"})
ENVIADOS_API.clear()
res["vuelta2"] = W.correr_vuelta(pid, manual=True)
res["api2"] = [x["nombre"] for e in ENVIADOS_API for x in e["data"]]

# Vuelta 3: aunque Ver Teléfonos no los muestre, lo enviado hoy no se repite
REGISTROS_DESTINO[:] = REGISTROS_DESTINO[:2]
ENVIADOS_API.clear()
res["vuelta3"] = W.correr_vuelta(pid, manual=True)
res["api3"] = [x["nombre"] for e in ENVIADOS_API for x in e["data"]]

# Vuelta 4: si no se puede leer la destino, no se envía nada
FILAS["vuelta"].append({"Contacto__c": "C_NUEVO4", "Telefono_1": "3009999999", "Operado_Por__c": "MANT"})
LEER_DESTINO_FALLA["si"] = True
ENVIADOS_API.clear()
res["vuelta4"] = W.correr_vuelta(pid, manual=True)
res["api4"] = [x["nombre"] for e in ENVIADOS_API for x in e["data"]]
LEER_DESTINO_FALLA["si"] = False

# Vuelta 5: la lista de tutelas no carga → no se envía nada
def _sin_tutelas():
    from wolkvox_filtros import ErrorTutelas
    raise ErrorTutelas("sin conexión")
A.get_blacklist_phones = _sin_tutelas
ENVIADOS_API.clear()
res["vuelta5"] = W.correr_vuelta(pid, manual=True)
res["api5"] = [x["nombre"] for e in ENVIADOS_API for x in e["data"]]

with A.app.app_context():
    res["enviados_hoy"] = PuenteIvrEnviado.query.filter_by(puente_id=pid).count()
    p = db.session.get(PuenteIvr, pid)
    res["estados"] = sorted({e.estado for e in PuenteIvrEnviado.query.filter_by(puente_id=pid)})
res["consulta_destino_por_api"] = all(c[0] == DESTINO and c[1] is None
                                      for c in LLAMADAS_API["telefonos"]) and bool(LLAMADAS_API["telefonos"])

# ── Validador de la consulta (jtortiz 16/12/2026): revisar (dry run) y probar con datos, sin enviar ──
A.get_blacklist_phones = lambda: {"3004444444"}


def _revisar(sql):
    if "MAL" in sql:
        raise Exception("400 Column name Contacto__c is ambiguous at [1:8]; reason: invalidQuery, location: query")
    return {"gb": 0.98, "columnas": [("Contacto__c", "STRING"), ("Telefono_1", "STRING"), ("Operado_Por__c", "STRING")]}


assert W._revisar_consulta is A._puente_revisar_consulta, "app.py no instaló revisar_consulta"
W._revisar_consulta = _revisar   # el real hace un dry run en BigQuery
ENVIADOS_API.clear()
r = cli.post("/api/ivr/puente/validar-consulta", json={"consulta_sql": "SELECT MAL", "campana_destino": DESTINO})
d = r.get_json()
res["val_error"] = {"status": r.status_code, "valida": d.get("valida"), "texto": d["error"]["texto"],
                    "fragmento": d["error"]["fragmento"]}
r = cli.post("/api/ivr/puente/validar-consulta", json={"consulta_sql": CONSULTA, "campana_destino": DESTINO,
                                                       "cada_minutos": 10})
d = r.get_json()
res["val_ok"] = {"valida": d["valida"], "niveles": [i["nivel"] for i in d["items"]], "prueba": "prueba" in d}
# Probar con destino por operación (MANT → la destino) y el id del puente: descuenta lo que ya envió hoy.
r = cli.post("/api/ivr/puente/validar-consulta", json={
    "consulta_sql": CONSULTA, "campana_destino": "", "rutas": [{"clave": "MANT", "campana": DESTINO}],
    "id": pid, "probar": True, "max_por_vuelta": 500})
pr = r.get_json()["prueba"]
res["val_probar"] = {k: pr.get(k) for k in ("filas", "marcables", "en_campana", "ya_hoy", "nuevos", "sin_campana",
                                            "por_destino", "con_enviados_hoy", "leyo_destino")}
res["val_probar_filtros"] = {k: pr["filtros"][k] for k in ("lista_negra", "invalidos")}
res["val_probar_muestra"] = [m["contacto"] for m in pr["muestra"]]
res["val_no_envia"] = ENVIADOS_API == []

# ── Fuente IVR por la API ────────────────────────────────────────────────
A.get_blacklist_phones = lambda: {"3004444444"}
r = cli.post("/api/ivr/puente", json={"nombre": "IVR API", "campana_destino": DESTINO_IVR, "origen_ids": ORIGEN_IVR,
                                      "cada_minutos": 3, "resultados": ["Efectiva Audio 1", "Cola Opcion (Marco 1)"]})
pid_ivr = r.get_json()["puente"]["id"]

# Vuelta 1: la API trae solo los positivos (93 y 92); la destino está pausada → se reanuda con la página
LLAMADAS_API["telefonos"].clear()
ENVIADOS_API.clear()
res["ivr1"] = W.correr_vuelta(pid_ivr, manual=True)
res["ivr1_pedidos"] = list(LLAMADAS_API["telefonos"])
res["ivr1_api"] = [[e["campana"], x["nombre"], x["telefono1"], x["consdirec"]] for e in ENVIADOS_API for x in e["data"]]
res["ivr1_acciones"] = list(ACCIONES_WEB)

# Vuelta 2: la sesión web está ocupada (un cargue): la vuelta igual lee y envía, y no la necesita
REGISTROS_ORIGEN_API.append({"CodCliente": 5, "Telefono1": "3105555555", "status": 93, "Info1": "C_IVR5"})
ENVIADOS_API.clear()
ACCIONES_WEB.clear()
logins_antes = SESIONES_WEB["login"]
es.SESION_UNICA.acquire()
try:
    res["ivr2"] = W.correr_vuelta(pid_ivr, manual=True)
finally:
    es.SESION_UNICA.release()
res["ivr2_api"] = [x["nombre"] for e in ENVIADOS_API for x in e["data"]]
res["ivr2_sin_sesion"] = SESIONES_WEB["login"] == logins_antes and not ACCIONES_WEB

# Vuelta 3: la API falla → no se envía nada
REGISTROS_ORIGEN_API.append({"CodCliente": 6, "Telefono1": "3106666666", "status": 92, "Info1": "C_IVR6"})
TELEFONOS_FALLA["si"] = True
ENVIADOS_API.clear()
res["ivr3"] = W.correr_vuelta(pid_ivr, manual=True)
res["ivr3_api"] = [x["nombre"] for e in ENVIADOS_API for x in e["data"]]
TELEFONOS_FALLA["si"] = False

# Vuelta 4: vuelve la API → sale el que faltaba
ENVIADOS_API.clear()
res["ivr4"] = W.correr_vuelta(pid_ivr, manual=True)
res["ivr4_api"] = [x["nombre"] for e in ENVIADOS_API for x in e["data"]]

# Un puente IVR de antes sigue validando igual (sin fuente = ivr)
r = cli.post("/api/ivr/puente", json={"nombre": "IVR", "campana_destino": "180401", "origen_ids": "180381",
                                      "cada_minutos": 3, "resultados": ["Efectiva Audio 1"]})
res["ivr_guardar"] = {"status": r.status_code, "fuente": (r.get_json().get("puente") or {}).get("fuente")}

# ── No contestados (Flujos, 04/12/2026): pasan solo cuando la campaña de origen terminó ──
r = cli.post("/api/ivr/puente", json={"nombre": "IVR + NO CONTESTARON", "campana_destino": "181300",
                                      "origen_ids": ORIGEN_IVR, "cada_minutos": 2,
                                      "resultados": ["Efectiva Audio 1", "Marcado, no contestado",
                                                     "Maquina Contestadora", "Ocupado"]})
pid_nc = r.get_json()["puente"]["id"]
# Vuelta 1: la campaña de origen sigue marcando → solo los que contestaron (y solo se pide su código)
LLAMADAS_API["telefonos"].clear()
ENVIADOS_API.clear()
res["nc1"] = W.correr_vuelta(pid_nc, manual=True)
res["nc1_pedidos"] = list(LLAMADAS_API["telefonos"])
res["nc1_api"] = [x["nombre"] for e in ENVIADOS_API for x in e["data"]]
# Vuelta 2: terminó → pasan los no contestados (4 códigos: una sola lectura de toda la campaña)
ESTADO_ORIGEN_IVR["estado"] = "Terminada"
LLAMADAS_API["telefonos"].clear()
ENVIADOS_API.clear()
res["nc2"] = W.correr_vuelta(pid_nc, manual=True)
res["nc2_pedidos"] = list(LLAMADAS_API["telefonos"])
res["nc2_api"] = [x["nombre"] for e in ENVIADOS_API for x in e["data"]]

print("RESULTADO_JSON: " + json.dumps(res, ensure_ascii=False))
