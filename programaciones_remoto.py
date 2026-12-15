"""
programaciones_remoto.py — Cambiar desde cualquier PC una programación que corre en otro
(bcrodriguez 18/11/2026).

Cada PC ejecuta y guarda solo las programaciones de su app.db (programaciones_bq.py las
muestra en los demás). Para editar, pausar, reanudar, cancelar, eliminar o reenviar una
de otro PC, Programaciones › General (o la ventana de Editar de su canal) deja una ORDEN
en BigQuery (Temporal.Omnic_Programaciones_Ordenes; _Prueba en la copia de prueba) con
la misma petición que haría su página en ese PC: método, ruta y cuerpo. El PC dueño la
lee (job programaciones_ordenes de app.py, cada minuto; solo consulta si la tabla cambió),
la corre contra sus propias rutas, con sus mismas validaciones, y anota el resultado en
la orden. Si ese PC está apagado, la orden espera hasta HORAS_VIGENCIA y después vence.

Solo se aceptan las rutas de RUTAS con el id de la programación de la orden: una orden
nunca puede pedir otra cosa (se revisa al pedirla y otra vez al aplicarla).

Los puentes en vivo (canal «puente», puentes_bq.py) usan estas mismas órdenes desde
Marcador › Puente en vivo.

Sin Flask: el cliente de BigQuery llega como parámetro.
"""
import json
import re
import threading
import time
import uuid
from datetime import datetime, timedelta

DATASET = "capable-arbor-209819.Temporal"
HORAS_VIGENCIA = 24      # una orden que el PC dueño no alcanzó a leer en este tiempo vence
DIAS_MOSTRAR = 2         # Programaciones › General muestra las órdenes de estos días
MEMORIA_LECTURA = 600    # segundos que se reusa la lectura de las órdenes mientras la tabla no cambie

# (canal, método, ruta) que una orden puede pedir; {id} = el de la programación.
RUTAS = (
    ("marcador", "POST", r"/api/ivr/programaciones/{id}/(?:pausar|reanudar|cancelar|eliminar|editar)"),
    ("sms", "PATCH", r"/api/sms/programaciones/{id}"),
    ("sms", "DELETE", r"/api/sms/programaciones/{id}"),
    ("sms", "POST", r"/api/sms/programaciones/{id}/(?:cancelar|reejecutar|pausar|reanudar)"),
    ("robot", "PATCH", r"/auto-campaigns/programaciones/{id}"),
    ("robot", "DELETE", r"/auto-campaigns/programaciones/{id}"),
    ("robot", "POST", r"/auto-campaigns/programaciones/{id}/(?:cancelar|pausar|reanudar)"),
    ("email", "POST", r"/api/email/programaciones-recurrentes/{id}/(?:cancelar|eliminar|pausar|reanudar)"),
    ("marcador", "POST", r"/api/programaciones/general/reenviar/marcador/{id}"),
    ("sms", "POST", r"/api/programaciones/general/reenviar/sms/{id}"),
    ("email", "POST", r"/api/programaciones/general/reenviar/email/{id}"),
    # Marcador › Puente en vivo (puentes_bq.py, 03/12/2026): pausar/activar, correr, editar, eliminar.
    ("puente", "POST", r"/api/ivr/puente/{id}/(?:activo|correr|editar|eliminar)"),
)
# Editar de cada canal: (método, ruta, tipo de cuerpo), lo mismo que manda su página.
EDITAR = {"marcador": ("POST", "/api/ivr/programaciones/{id}/editar", "form"),
          "sms": ("PATCH", "/api/sms/programaciones/{id}", "json"),
          "robot": ("PATCH", "/auto-campaigns/programaciones/{id}", "json")}
# Página de cada canal donde está su ventana de Editar.
PAGINAS = {"marcador": "/ivr/programaciones", "sms": "/api/sms/ver_programaciones",
           "robot": "/auto-campaigns/ver_programaciones"}

_lock = threading.Lock()
_tablas_listas = set()
_aplicar = {"modificada": None, "hechas": set(), "por_anotar": []}   # lado del PC dueño
_lectura = {"modificada": None, "cuando": 0.0, "datos": None}        # lado de quien mira


def _sufijo() -> str:
    try:
        from modo_prueba import es_copia_prueba
        return "_Prueba" if es_copia_prueba() else ""
    except Exception:
        return ""


def tabla() -> str:
    return f"{DATASET}.Omnic_Programaciones_Ordenes{_sufijo()}"


def ruta_permitida(canal: str, prog_id, metodo: str, ruta: str) -> bool:
    """¿Una orden puede pedir esto? Solo las rutas de RUTAS, con el id de su programación."""
    pid = str(prog_id or "")
    if not pid.isdigit():
        return False
    metodo = str(metodo or "").upper()
    return any(c == canal and m == metodo and re.fullmatch(patron.format(id=pid), str(ruta or ""))
               for c, m, patron in RUTAS)


def ruta_editar(canal: str, prog_id) -> tuple:
    """(método, ruta, tipo de cuerpo) de Editar de ese canal, o None si el canal no se edita."""
    if canal not in EDITAR or not str(prog_id or "").isdigit():
        return None
    metodo, ruta, tipo = EDITAR[canal]
    return metodo, ruta.format(id=prog_id), tipo


def asegurar(client):
    from google.cloud import bigquery
    nombre = tabla()
    if nombre in _tablas_listas:
        return
    T = bigquery.SchemaField
    obj = bigquery.Table(nombre, schema=[
        T("orden", "STRING", "REQUIRED"), T("copia", "STRING", "REQUIRED"), T("canal", "STRING", "REQUIRED"),
        T("id", "STRING", "REQUIRED"), T("accion", "STRING"), T("metodo", "STRING"), T("ruta", "STRING"),
        T("cuerpo", "STRING"), T("tipo", "STRING"), T("nombre", "STRING"), T("pedido_por", "STRING"),
        T("desde_copia", "STRING"), T("pedido_en", "DATETIME"), T("estado", "STRING"), T("mensaje", "STRING"),
        T("aplicada_en", "DATETIME")])
    obj.description = ("Cambios pedidos desde un PC con Omnic a una programación que corre en otro "
                       "(programaciones_remoto.py): el PC dueño (copia) la aplica y anota estado y mensaje.")
    obj.clustering_fields = ["copia"]
    client.create_table(obj, exists_ok=True)
    _tablas_listas.add(nombre)


def _consulta(client, sql: str, **params):
    from google.cloud import bigquery
    tipos = {datetime: "DATETIME", int: "INT64"}
    config = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter(k, tipos.get(type(v), "STRING"), v) for k, v in params.items()])
    return client.query(sql, job_config=config).result()


def pedir(client, *, copia: str, canal: str, prog_id, accion: str, metodo: str, ruta: str, cuerpo=None,
          tipo: str = "", nombre: str = "", pedido_por: str = "", desde_copia: str = "", ahora: datetime) -> str:
    """Deja la orden para el PC copia. Devuelve su id. ValueError si la ruta no es de las permitidas."""
    if not ruta_permitida(canal, prog_id, metodo, ruta):
        raise ValueError(f"Esa acción no se puede pedir a otro PC ({metodo} {ruta}).")
    asegurar(client)
    orden = uuid.uuid4().hex
    _consulta(client, f"""INSERT INTO `{tabla()}` (orden, copia, canal, id, accion, metodo, ruta, cuerpo, tipo,
            nombre, pedido_por, desde_copia, pedido_en, estado)
        VALUES (@orden, @copia, @canal, @id, @accion, @metodo, @ruta, @cuerpo, @tipo, @nombre, @pedido_por,
            @desde_copia, @pedido_en, 'pendiente')""",
              orden=orden, copia=copia, canal=canal, id=str(prog_id), accion=accion, metodo=metodo.upper(),
              ruta=ruta, cuerpo=json.dumps(cuerpo, ensure_ascii=False) if cuerpo is not None else "",
              tipo=tipo or "", nombre=str(nombre or "")[:200], pedido_por=pedido_por or "",
              desde_copia=desde_copia or "", pedido_en=ahora.replace(microsecond=0))
    with _lock:
        _lectura["cuando"] = 0.0
    return orden


# ───────────────────────── Lado del PC dueño (cada minuto) ─────────────────────────

def _anotar(client, orden: str, estado: str, mensaje: str, ahora: datetime):
    _consulta(client, f"""UPDATE `{tabla()}` SET estado = @estado, mensaje = @mensaje, aplicada_en = @cuando
        WHERE orden = @orden AND estado = 'pendiente'""",
              estado=estado, mensaje=str(mensaje or "")[:1000], cuando=ahora.replace(microsecond=0), orden=orden)


def aplicar_pendientes(client, copia: str, ahora: datetime, correr) -> list:
    """
    Aplica las órdenes pendientes para este PC, la más vieja primero. correr(orden) →
    (ok, mensaje) corre la petición contra las rutas de este PC. Devuelve
    [(fila de la orden, estado, mensaje)]. Solo consulta BigQuery si la tabla cambió desde la última vez
    (leer sus metadatos no cuesta). Una orden ya aplicada no se vuelve a correr aunque no se
    haya podido anotar (se reintenta anotarla).
    """
    asegurar(client)
    hechas = []
    with _lock:
        por_anotar, _aplicar["por_anotar"] = _aplicar["por_anotar"], []
    for orden, estado, mensaje in por_anotar:
        try:
            _anotar(client, orden, estado, mensaje, ahora)
        except Exception:
            _aplicar["por_anotar"].append((orden, estado, mensaje))
    modificada = client.get_table(tabla()).modified
    if modificada == _aplicar["modificada"] and not _aplicar["por_anotar"]:
        return hechas
    filas = [dict(r.items()) for r in _consulta(
        client, f"SELECT * FROM `{tabla()}` WHERE copia = @copia AND estado = 'pendiente' ORDER BY pedido_en",
        copia=copia)]
    for o in filas:
        if o["orden"] in _aplicar["hechas"]:
            continue
        pedido = o.get("pedido_en")
        if isinstance(pedido, datetime) and ahora - pedido > timedelta(hours=HORAS_VIGENCIA):
            estado, mensaje = "vencida", (f"Venció: este PC no la leyó en {HORAS_VIGENCIA} horas "
                                          "(estuvo apagado). Vuelve a pedirla si todavía hace falta.")
        elif not ruta_permitida(o["canal"], o["id"], o.get("metodo"), o.get("ruta")):
            estado, mensaje = "rechazada", "Ruta no permitida para una orden entre PCs."
        else:
            try:
                ok, mensaje = correr(o)
            except Exception as exc:
                ok, mensaje = False, f"Error al aplicarla: {exc}"
            estado = "hecha" if ok else "fallo"
        _aplicar["hechas"].add(o["orden"])
        hechas.append((o, estado, mensaje))
        try:
            _anotar(client, o["orden"], estado, mensaje, ahora)
        except Exception:
            _aplicar["por_anotar"].append((o["orden"], estado, mensaje))
    # La tabla cambió con lo que se anotó: se guarda la marca de después para no releerla.
    _aplicar["modificada"] = client.get_table(tabla()).modified if hechas else modificada
    return hechas


def cuerpo_de(o: dict):
    try:
        return json.loads(o["cuerpo"]) if o.get("cuerpo") else None
    except ValueError:
        return None


# ───────────────────────── Lado de quien mira (Programaciones › General) ─────────────────────────

def leer_recientes(client, ahora: datetime) -> dict:
    """{(copia, canal, id): [órdenes de los últimos DIAS_MOSTRAR días, la más reciente primero]}."""
    asegurar(client)
    modificada = client.get_table(tabla()).modified
    with _lock:
        if (_lectura["datos"] is not None and _lectura["modificada"] == modificada
                and time.time() - _lectura["cuando"] < MEMORIA_LECTURA):
            return _lectura["datos"]
    datos = {}
    for r in _consulta(client, f"""SELECT orden, copia, canal, id, accion, nombre, pedido_por, desde_copia,
            pedido_en, estado, mensaje, aplicada_en FROM `{tabla()}` WHERE pedido_en >= @desde
            ORDER BY pedido_en DESC""", desde=ahora - timedelta(days=DIAS_MOSTRAR)):
        o = dict(r.items())
        for k in ("pedido_en", "aplicada_en"):
            o[k] = o[k].strftime("%Y-%m-%d %H:%M") if isinstance(o.get(k), datetime) else ""
        datos.setdefault((o["copia"], o["canal"], str(o["id"])), []).append(o)
    with _lock:
        _lectura.update(modificada=modificada, cuando=time.time(), datos=datos)
    return datos
