"""
simular_flujos_activar.py — «Activar» de Performance › Flujos (fase 2) con el código real de app.py:
cada rama de contestados hacia otro paso se vuelve un Puente en vivo (puente_ivr_web) cada 2 min.

NO se corre a mano sobre la carpeta del proyecto: lo lanza tests/test_flujos_activar.py dentro de una
copia del proyecto en una carpeta temporal (app.db vacío, config.json sin credenciales). Antes de
importar app.py se bloquea toda conexión de red que no sea a localhost y el scheduler no arranca
(los jobs quedan pendientes: se revisa que existan, ninguna vuelta lee EstaQ ni llama la API).

Uso: python simular_flujos_activar.py <carpeta_copia>
Imprime al final una línea «RESULTADO_JSON: {...}».
"""
import json
import os
import socket
import sys
import types
from datetime import datetime, timedelta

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


# ── 2. Sin BigQuery: los flujos y los puentes no lo usan para activarse ──
class _SinBigQuery:
    project = "prueba-sin-bigquery"

    def __getattr__(self, nombre):
        raise RuntimeError(f"La prueba no esperaba BigQuery ({nombre})")


_conexion = types.ModuleType("conexion_bigquery")
_conexion.PROJECT_ID = "capable-arbor-209819"
_conexion.client = None
_conexion.creds = None
_conexion.get_bigquery_client = lambda *a, **k: _SinBigQuery()
_conexion.authenticate_google = lambda *a, **k: None
sys.modules["conexion_bigquery"] = _conexion

from apscheduler.schedulers.background import BackgroundScheduler  # noqa: E402

BackgroundScheduler.start = lambda self, *a, **k: None

os.chdir(CARPETA)
sys.path = [CARPETA] + [p for p in sys.path if os.path.abspath(p or ".") != os.path.dirname(CARPETA)]

import app as A  # noqa: E402
from backend import db, scheduler  # noqa: E402
from database import FlujoSeguimiento, PuenteIvr, Usuario  # noqa: E402

assert os.path.normcase(os.path.realpath(os.path.dirname(A.__file__))) == CARPETA, "app.py no es el de la copia"

# Con el scheduler sin arrancar, APScheduler deja cada add_job en una lista de pendientes sin aplicar
# replace_existing (lo aplica al arrancar): se emula lo que hace el scheduler corriendo.
_agregar_real = scheduler.add_job


def _agregar_como_corriendo(*args, **kwargs):
    if kwargs.get("replace_existing") and kwargs.get("id"):
        scheduler._pending_jobs[:] = [x for x in scheduler._pending_jobs if x[0].id != kwargs["id"]]
    return _agregar_real(*args, **kwargs)


scheduler.add_job = _agregar_como_corriendo

res = {}
with A.app.app_context():
    db.create_all()
    u = Usuario(usuario="prueba@qnt", nombre="Prueba", clave_hash="x", perfil="admin", activo=True)
    db.session.add(u)
    db.session.commit()
    uid = u.id

cli = A.app.test_client()
with cli.session_transaction() as s:
    s["usuario_id"] = uid

hoy = datetime.now(A.COLOMBIA_TZ).date()


def pasos(destino_2="172897", ramas_1=None, ramas_2=None):
    return [{"nombre": "Teléfono del contacto", "canal": "IVR mudo", "campanas": "181127",
             "ramas": ramas_1 if ramas_1 is not None else [
                 {"resultados": ["Efectiva Audio 1", "Contestada sin Procesar"], "destino": "2"},
                 {"resultados": ["Maquina Contestadora"], "destino": "3"},
                 {"resultados": ["Desconectado"], "destino": "parar"}]},
            {"nombre": "Predictivo positivos", "canal": "Predictivo", "campanas": destino_2,
             "ramas": ramas_2 or []},
            {"nombre": "Mudo alterno", "canal": "IVR mudo", "campanas": "181200"}]


def flujo(nombre, **extra):
    return {"nombre": nombre, "operacion": "RBK", "desde": hoy.isoformat(), "pasos": pasos(), **extra}


def puentes_del(fid):
    with A.app.app_context():
        f = db.session.get(FlujoSeguimiento, fid)
        salida = []
        for clave, pid in sorted(f.mapa_puentes().items()):
            p = db.session.get(PuenteIvr, pid)
            salida.append(None if p is None else {
                "clave": clave, "id": p.id, "activo": bool(p.activo), "cada": p.cada_minutos, "origen": p.origen_ids,
                "destino": p.campana_destino, "resultados": json.loads(p.resultados or "[]"),
                "fuente": p.fuente, "sql": p.consulta_sql or "",
                "prefijo": p.nombre.startswith(f"Flujo #{fid} · "),
                "job": scheduler.get_job(f"puente_ivr_{p.id}") is not None,
                "job_ya": scheduler.get_job(f"puente_ivr_{p.id}_ya") is not None})
        return {"activo": bool(f.activo), "puentes": salida}


def post(url, cuerpo):
    r = cli.post(url, json=cuerpo)
    j = r.get_json() or {}
    return r.status_code, j


# ── 2b. La página carga con los tres grupos de resultados ──
_r = cli.get("/flujos")
_html = _r.get_data(as_text=True)
res["pagina"] = {"status": _r.status_code, "al_terminar": "AL_TERMINAR = new Set([" in _html,
                 "tipificaciones": "LOCALIZADO SIN ACUERDO" in _html, "cada_asesor": "CADA_ASESOR = 30" in _html}

# ── 3. Crear y activar ──
_, j = post("/api/flujos", flujo("Perdidos rbk"))
fid = j["flujo"]["id"]
res["inactivo_al_crear"] = puentes_del(fid)
codigo, j = post(f"/api/flujos/{fid}/activar", {"activo": True})
res["activar"] = [codigo, j.get("message", ""), j.get("avisos", [])]
res["activo"] = puentes_del(fid)
d = cli.get("/api/flujos").get_json()["flujos"][0]
res["lista"] = {"activo": d["activo"], "claves": [p["clave"] for p in d["puentes"]],
                "puente_activo": [p["activo"] for p in d["puentes"]], "avisos": len(d["avisos"])}
res["en_puente_en_vivo"] = [p["nombre"] for p in cli.get("/api/ivr/puente").get_json()["puentes"]]

# ── 4. Editar estando activo: el mismo puente se actualiza; una rama inválida se rechaza ──
codigo, j = post(f"/api/flujos/{fid}", flujo("Perdidos rbk", pasos=pasos(destino_2="172898")))
res["editar"] = [codigo, puentes_del(fid)]
codigo, j = post(f"/api/flujos/{fid}", flujo("Perdidos rbk", pasos=pasos(destino_2="181127")))   # destino = origen
res["editar_malo"] = [codigo, j.get("error", ""), puentes_del(fid)["puentes"][0]["destino"]]

# ── 5. Pausar ──
codigo, j = post(f"/api/flujos/{fid}/activar", {"activo": False})
res["pausar"] = [codigo, puentes_del(fid)]
# Reactivar: el mismo puente (no uno nuevo) y otra vez su primera vuelta
codigo, j = post(f"/api/flujos/{fid}/activar", {"activo": True})
res["reactivar"] = [codigo, puentes_del(fid)]

# ── 6. Lo que no se puede activar ──
_, j = post("/api/flujos", flujo("Sin ramas", pasos=pasos(ramas_1=[])))
res["sin_ramas"] = list(post(f"/api/flujos/{j['flujo']['id']}/activar", {"activo": True}))
res["sin_ramas"][1] = res["sin_ramas"][1].get("error", "")
_, j = post("/api/flujos", flujo("Solo desconectados", pasos=pasos(ramas_1=[{"resultados": ["Desconectado"], "destino": "3"}])))
codigo, j = post(f"/api/flujos/{j['flujo']['id']}/activar", {"activo": True})
res["solo_desconectados"] = [codigo, j.get("error", "")]

# ── 6b. Tipificación del asesor: rama del predictivo → consulta generadora cada 30 min ──
_, j = post("/api/flujos", flujo("Con asesor", pasos=pasos(ramas_2=[
    {"tipificaciones": ["NO CONTESTA", "Sin tipificar"], "destino": "3"}])))
fid_tip = j["flujo"]["id"]
codigo, j = post(f"/api/flujos/{fid_tip}/activar", {"activo": True})
estado = puentes_del(fid_tip)
asesor = [p for p in estado["puentes"] if p["clave"].endswith(":asesor")]
res["asesor"] = {"codigo": codigo, "mensaje": j.get("message", ""), "claves": [p["clave"] for p in estado["puentes"]],
                 "fuente": asesor[0]["fuente"] if asesor else "", "cada": asesor[0]["cada"] if asesor else 0,
                 "origen": asesor[0]["origen"] if asesor else "", "destino": asesor[0]["destino"] if asesor else "",
                 "job": asesor[0]["job"] if asesor else False}
sql = asesor[0]["sql"] if asesor else ""
res["asesor_sql"] = {"current_date": "CURRENT_DATE('America/Bogota')" in sql,
                     "sin_fecha_escrita": f"DATE '{hoy.isoformat()}'" not in sql,
                     "tipificaciones": "'NO CONTESTA'" in sql and "u.gestion IS NULL" in sql,
                     "campana": "'172897'" in sql, "previos": "'181127'" in sql and "INTERVAL 7 DAY" in sql,
                     "tutelas": "Telefonos_Tutela" in sql, "tel1": " AS tel1" in sql}
codigo, j = post("/api/flujos", flujo("Asesor en IVR", pasos=pasos(ramas_1=[
    {"tipificaciones": ["NO CONTESTA"], "destino": "2"}])))
res["asesor_en_ivr"] = [codigo, j.get("error", "")]
_, j = post("/api/flujos", flujo("Terminado", desde=(hoy - timedelta(days=5)).isoformat(),
                                 hasta=(hoy - timedelta(days=1)).isoformat()))
codigo, j = post(f"/api/flujos/{j['flujo']['id']}/activar", {"activo": True})
res["terminado"] = [codigo, j.get("error", "")]

# ── 7. Cada mañana: un flujo activo con la fecha final vencida queda en pausa ──
with A.app.app_context():
    f = db.session.get(FlujoSeguimiento, fid)
    f.hasta = hoy - timedelta(days=1)
    db.session.commit()
A._flujos_pausar_terminados()
res["vencido"] = puentes_del(fid)

# ── 8. Borrar el flujo borra sus puentes ──
with A.app.app_context():
    pid = db.session.get(FlujoSeguimiento, fid).mapa_puentes()["1>2"]
cli.delete(f"/api/flujos/{fid}")
with A.app.app_context():
    res["borrar"] = {"flujo": db.session.get(FlujoSeguimiento, fid) is None, "puente": db.session.get(PuenteIvr, pid) is None,
                     "job": scheduler.get_job(f"puente_ivr_{pid}") is None}

print("RESULTADO_JSON: " + json.dumps(res, ensure_ascii=False))
