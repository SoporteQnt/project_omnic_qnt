"""
simular_puentes_remoto.py — Puentes en vivo de otros PCs (puentes_bq.py + órdenes de
programaciones_remoto.py) con el código real de app.py / puente_ivr_web.py y un BigQuery de mentira
en memoria que hace de «nube» compartida entre este PC («PC A») y otro («PC B»).

NO se corre a mano sobre la carpeta del proyecto: lo lanza tests/test_puentes_remoto.py dentro de
una copia del proyecto en una carpeta temporal (app.db vacío, config.json sin credenciales). Antes
de importar app.py se bloquea toda conexión de red que no sea a localhost y el scheduler no arranca.

Uso: python simular_puentes_remoto.py <carpeta_copia>
Imprime al final una línea «RESULTADO_JSON: {...}».
"""
import json
import os
import re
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


# ── 2. BigQuery de mentira: solo las tablas compartidas entre PCs ─────────
class _Tabla:
    def __init__(self):
        self.filas, self.cambios = [], 0

    @property
    def modified(self):
        return self.cambios


class _Resultado(list):
    def result(self):
        return self


_FECHAS = ("actualizado", "pedido_en", "aplicada_en")


def _a_fecha(v):
    return datetime.strptime(v, "%Y-%m-%d %H:%M:%S") if isinstance(v, str) and len(v) == 19 else v


class NubeFalsa:
    """Lo mínimo de google.cloud.bigquery.Client que usan puentes_bq y programaciones_remoto."""
    project = "prueba-sin-bigquery"

    def __init__(self):
        self.tablas = {}

    def _t(self, nombre):
        return self.tablas.setdefault(str(nombre).split(".")[-1], _Tabla())

    def create_table(self, tabla, exists_ok=False):
        self._t(tabla.table_id)

    def get_table(self, nombre):
        return self._t(nombre)

    def insert_rows_json(self, nombre, filas, row_ids=None):
        t = self._t(nombre)
        for f in filas:
            t.filas.append({k: (_a_fecha(v) if k in _FECHAS else v) for k, v in f.items()})
        t.cambios += 1
        return []

    def query(self, sql, job_config=None):
        p = {q.name: q.value for q in (getattr(job_config, "query_parameters", None) or [])}
        tabla = re.search(r"`[^`]*\.(\w+)`", sql).group(1)
        t = self._t(tabla)
        if tabla.startswith("Omnic_Puentes"):
            def ultimas(filtro):
                ult = {}
                for f in t.filas:
                    if filtro(f):
                        clave = (f["copia"], f["id"])
                        if clave not in ult or f["actualizado"] >= ult[clave]["actualizado"]:
                            ult[clave] = f
                return _Resultado(dict(f) for f in ult.values())
            if "copia = @copia" in sql:
                return ultimas(lambda f: f["copia"] == p["copia"])
            return ultimas(lambda f: f["copia"] != p["copia"])
        if tabla.startswith("Omnic_Programaciones_Copias"):
            maximo = {}
            for f in t.filas:
                maximo[f["copia"]] = max(maximo.get(f["copia"], f["actualizado"]), f["actualizado"])
            return _Resultado({"copia": c, "actualizado": a} for c, a in maximo.items())
        if tabla.startswith("Omnic_Programaciones_Ordenes"):
            if sql.lstrip().startswith("INSERT"):
                t.filas.append({**p, "estado": "pendiente", "mensaje": None, "aplicada_en": None})
                t.cambios += 1
                return _Resultado()
            if sql.lstrip().startswith("UPDATE"):
                for f in t.filas:
                    if f["orden"] == p["orden"] and f["estado"] == "pendiente":
                        f.update(estado=p["estado"], mensaje=p["mensaje"], aplicada_en=p["cuando"])
                t.cambios += 1
                return _Resultado()
            if "estado = 'pendiente'" in sql:
                filas = [dict(f) for f in t.filas if f["copia"] == p["copia"] and f["estado"] == "pendiente"]
                return _Resultado(sorted(filas, key=lambda f: f["pedido_en"]))
            filas = [dict(f) for f in t.filas if f["pedido_en"] >= p["desde"]]
            return _Resultado(sorted(filas, key=lambda f: f["pedido_en"], reverse=True))
        raise RuntimeError(f"La prueba no esperaba esta consulta: {sql[:120]}")


NUBE = NubeFalsa()
_conexion = types.ModuleType("conexion_bigquery")
_conexion.PROJECT_ID = "capable-arbor-209819"
_conexion.client = NUBE
_conexion.creds = None
_conexion.get_bigquery_client = lambda *a, **k: NUBE
_conexion.authenticate_google = lambda *a, **k: None
sys.modules["conexion_bigquery"] = _conexion

from apscheduler.schedulers.background import BackgroundScheduler  # noqa: E402

BackgroundScheduler.start = lambda self, *a, **k: None

os.chdir(CARPETA)
sys.path = [CARPETA] + [p for p in sys.path if os.path.abspath(p or ".") != os.path.dirname(CARPETA)]

import app as A  # noqa: E402
import programaciones_remoto as pr  # noqa: E402
import puente_ivr_web as W  # noqa: E402
import puentes_bq  # noqa: E402
from backend import db, scheduler  # noqa: E402
from database import PuenteIvr, Usuario  # noqa: E402

assert os.path.normcase(os.path.realpath(os.path.dirname(A.__file__))) == CARPETA, "app.py no es el de la copia"

PC_A, PC_B = "PRUEBA PC A", "PRUEBA PC B"
assert A._copia_nombre() == PC_A, A._copia_nombre()
A.bq_client = NUBE
W._estimar_consulta = lambda sql: 0.5   # el real hace un dry run en BigQuery
ahora = datetime.now(A.COLOMBIA_TZ).replace(tzinfo=None, microsecond=0)
marca = ahora.strftime("%Y-%m-%d %H:%M:%S")

# ── 3. Lo que el PC B ya subió: un puente vivo (dos versiones) y uno borrado ──
puente_b = {"id": 7, "nombre": "PUENTE DE B", "fuente": "ivr", "consulta_sql": "", "origen_ids": "181234",
            "origen_nombre": "", "campana_destino": "181240", "rutas": [], "destino_texto": "campaña 181240",
            "enviados_por_destino": {}, "resultados": ["Efectiva Audio 1"], "cada_minutos": 3, "hora_inicio": "",
            "hora_fin": "", "max_por_vuelta": 500, "activo": True, "enviados_hoy": 42,
            "ultima_vuelta": marca, "resumen_vuelta": "vuelta de B", "ultimo_error": "",
            "ultima_respuesta": 'HTTP 200: {"telefono":"3001234567"}', "proxima": "", "usuario": "b@qnt"}
viejo = dict(puente_b, nombre="NOMBRE VIEJO")
NUBE.insert_rows_json(puentes_bq.tabla(), [
    {"copia": PC_B, "id": "7", "datos": json.dumps(puentes_bq.datos_de_puente(viejo, ahora.date())), "firma": "x",
     "borrada": False, "actualizado": (ahora - timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S")},
    {"copia": PC_B, "id": "7", "datos": json.dumps(puentes_bq.datos_de_puente(puente_b, ahora.date())), "firma": "y",
     "borrada": False, "actualizado": marca},
    {"copia": PC_B, "id": "8", "datos": None, "firma": None, "borrada": True, "actualizado": marca}])
NUBE.insert_rows_json("x.Omnic_Programaciones_Copias", [{"copia": PC_B, "actualizado": marca, "programaciones": 0}])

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

html = cli.get("/ivr/puente").get_data(as_text=True)
res["pagina"] = {"copia": "ptCopia" in html, "remoto": "/api/ivr/puente/remoto/editar" in html}

# Un puente propio en el PC A
r = cli.post("/api/ivr/puente", json={"nombre": "PUENTE DE A", "campana_destino": "180401", "origen_ids": "180381",
                                      "cada_minutos": 3, "resultados": ["Efectiva Audio 1"]})
pid_a = r.get_json()["puente"]["id"]

# ── 4. Ver: los propios y los del PC B ──
d = cli.get("/api/ivr/puente").get_json()
res["lista"] = {"copia": d["copia"], "pcs": [[c["copia"], c["sin_reportar"]] for c in d["pcs"]],
                "puentes": [[p["copia"], p["id"], p["nombre"], p["propia"], p["remota"], p["enviados_hoy"],
                             p["ultima_respuesta"]] for p in d["puentes"]], "avisos": d["avisos"]}

# ── 5. Subir los de este PC: solo cuando cambian ──
with A.app.app_context():
    res["subir"] = [W.sincronizar_bq(NUBE, PC_A, ahora), W.sincronizar_bq(NUBE, PC_A, ahora)]
cli.post(f"/api/ivr/puente/{pid_a}/activo", json={"activo": True})   # nace en pausa: activarlo es un cambio
with A.app.app_context():
    res["subir"].append(W.sincronizar_bq(NUBE, PC_A, ahora))
cli.post(f"/api/ivr/puente/{pid_a}/activo", json={"activo": False})   # en pausa otra vez, para la orden «Activar»
filas_a = [f for f in NUBE._t(puentes_bq.tabla()).filas if f["copia"] == PC_A]
res["fila_a"] = {"filas": len(filas_a), "sin_texto_api": all("3001234567" not in (f["datos"] or "") for f in filas_a)}

# ── 6. Pedir cambios al PC B (quedan como órdenes) ──
def pedir(url, cuerpo):
    r = cli.post(url, json=cuerpo)
    return [r.status_code, (r.get_json() or {}).get("message", "")]


res["pedir_pausa"] = pedir("/api/ivr/puente/remoto/accion", {"copia": PC_B, "id": 7, "accion": "activo", "activo": False})
res["pedir_correr"] = pedir("/api/ivr/puente/remoto/accion", {"copia": PC_B, "id": 7, "accion": "correr"})
res["pedir_editar_malo"] = pedir("/api/ivr/puente/remoto/editar", {"copia": PC_B, "id": 7, "cuerpo": {"nombre": ""}})
editado = {"nombre": "PUENTE DE B (editado en A)", "fuente": "ivr", "campana_destino": "181241", "origen_ids": "181234",
           "cada_minutos": 5, "resultados": ["Efectiva Audio 1"], "max_por_vuelta": 300}
res["pedir_editar"] = pedir("/api/ivr/puente/remoto/editar", {"copia": PC_B, "id": 7, "cuerpo": editado})
res["pedir_propio"] = pedir("/api/ivr/puente/remoto/accion", {"copia": PC_A, "id": pid_a, "accion": "eliminar"})
res["pedir_no_existe"] = pedir("/api/ivr/puente/remoto/accion", {"copia": PC_B, "id": 8, "accion": "eliminar"})
res["pedir_invalida"] = pedir("/api/ivr/puente/remoto/accion", {"copia": PC_B, "id": 7, "accion": "borrar_todo"})
ordenes_b = [o for o in NUBE._t(pr.tabla()).filas if o["copia"] == PC_B]
res["ordenes_b"] = [[o["canal"], o["id"], o["accion"], o["ruta"], json.loads(o["cuerpo"] or "null"), o["pedido_por"],
                     o["desde_copia"]] for o in ordenes_b]
d = cli.get("/api/ivr/puente").get_json()
res["ordenes_en_tarjeta"] = [[o["accion"], o["estado"]] for p in d["puentes"] if p["copia"] == PC_B for o in p["ordenes"]]

# ── 7. Aplicar: el PC B le pide cambios al PC A y este los aplica con sus rutas ──
def orden_para_a(accion, ruta, cuerpo):
    return pr.pedir(NUBE, copia=PC_A, canal="puente", prog_id=pid_a, accion=accion, metodo="POST", ruta=ruta,
                    cuerpo=cuerpo, tipo="json", nombre="PUENTE DE A", pedido_por="b@qnt", desde_copia=PC_B,
                    ahora=ahora)


orden_para_a("Activar", f"/api/ivr/puente/{pid_a}/activo", {"activo": True})
orden_para_a("Editar", f"/api/ivr/puente/{pid_a}/editar",
             {"nombre": "PUENTE DE A (editado en B)", "fuente": "ivr", "campana_destino": "180402",
              "origen_ids": "180381, 180382", "cada_minutos": 4, "resultados": ["Efectiva Audio 1", "Ingreso Cola"],
              "max_por_vuelta": 250, "hora_inicio": "08:00", "hora_fin": "17:00"})
orden_para_a("Editar", f"/api/ivr/puente/{pid_a}/editar", {"nombre": "", "campana_destino": "1"})   # falla: validación
orden_para_a("Correr ahora", f"/api/ivr/puente/{pid_a}/correr", {"fondo": True})
# Una orden que no es de las permitidas (otro id) se rechaza al aplicarla aunque alguien la escriba a mano.
NUBE._t(pr.tabla()).filas.append({"orden": "a_mano", "copia": PC_A, "canal": "puente", "id": str(pid_a),
                                  "accion": "x", "metodo": "POST", "ruta": f"/api/ivr/puente/{pid_a + 1}/eliminar",
                                  "cuerpo": "", "tipo": "json", "nombre": "", "pedido_por": "?", "desde_copia": PC_B,
                                  "pedido_en": ahora, "estado": "pendiente", "mensaje": None, "aplicada_en": None})
NUBE._t(pr.tabla()).cambios += 1
A.programaciones_bq_sync = lambda: A._puentes_bq_sync(NUBE, ahora)   # lo que hace el job después de aplicar
A.programaciones_ordenes()
aplicadas = [o for o in NUBE._t(pr.tabla()).filas if o["copia"] == PC_A]
res["aplicadas"] = [[o["accion"], o["estado"], (o["mensaje"] or "")[:80]] for o in aplicadas]
with A.app.app_context():
    p = db.session.get(PuenteIvr, pid_a)
    res["puente_a"] = {"nombre": p.nombre, "destino": p.campana_destino, "origen": p.origen_ids, "cada": p.cada_minutos,
                       "activo": bool(p.activo), "max": p.max_por_vuelta, "franja": [p.hora_inicio, p.hora_fin],
                       "resultados": json.loads(p.resultados)}
res["job_correr"] = scheduler.get_job(f"puente_ivr_{pid_a}_ya") is not None
ultima_a = [f for f in NUBE._t(puentes_bq.tabla()).filas if f["copia"] == PC_A][-1]   # la última subida
res["subido_tras_aplicar"] = json.loads(ultima_a["datos"])["nombre"]

# Eliminar desde B: el puente se borra en A y su fila queda «borrada» en la nube
orden_para_a("Eliminar", f"/api/ivr/puente/{pid_a}/eliminar", {})
A.programaciones_ordenes()
res["aplicadas"] = [[o["accion"], o["estado"], (o["mensaje"] or "")[:80]]
                    for o in NUBE._t(pr.tabla()).filas if o["copia"] == PC_A]
with A.app.app_context():
    res["eliminado"] = db.session.get(PuenteIvr, pid_a) is None
filas_a = [f for f in NUBE._t(puentes_bq.tabla()).filas if f["copia"] == PC_A]
res["borrada_en_nube"] = bool(filas_a) and filas_a[-1]["borrada"]

print("RESULTADO_JSON: " + json.dumps(res, ensure_ascii=False, default=str))
