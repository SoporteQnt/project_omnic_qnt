"""
ciclo_bq.py — tareas aprobadas y ajustes del Ciclo de clientes en BigQuery (compartidos).

Hasta el 26/10/2026 vivían en el app.db de cada PC (cada copia de Omnic veía solo lo suyo).
Ahora viven en BigQuery para que todas las copias vean lo mismo y la evaluación (parte 3) se
mida ahí mismo contra el intradía y las gestiones:

  Temporal.Omnic_Ciclo_Tareas    una fila por tarea aprobada; estado aprobada | cancelada.
  Temporal.Omnic_Ciclo_Clientes  una fila por tarea × cliente (la base que se armó, columnas de
                                 ciclo.COLUMNAS); partición por fecha_envio.
  Temporal.Omnic_Ciclo_Ajustes   historial de ajustes: cada cambio es una fila nueva (quién y
                                 cuándo); vale la última por clave.

Las filas se suben con load jobs (no streaming) para poder cancelar con UPDATE enseguida.
La copia de prueba (WOLKVOX_COPIA_PRUEBA=1) usa las mismas tablas con sufijo _Prueba, nunca
las reales. Lecturas en memoria 30 s (otro PC ve un cambio a más tardar en ese tiempo); cada
escritura de este PC borra su memoria.

Sin Flask: el cliente de BigQuery llega como parámetro.
"""
import json
import threading
import time
import uuid
from datetime import date, datetime, timedelta

import pandas as pd
from google.cloud import bigquery

import ciclo as ci

DATASET = "capable-arbor-209819.Temporal"
SEG_MEMORIA = 30

T = bigquery.SchemaField
ESQUEMA_TAREAS = [
    T("id", "STRING", "REQUIRED"), T("propuesta_id", "STRING"), T("fecha_envio", "DATE", "REQUIRED"),
    T("franja", "STRING"), T("creada", "DATETIME"), T("usuario", "STRING"), T("nombre", "STRING"),
    T("archivo", "STRING"), T("grupo", "STRING"), T("etapas", "STRING"), T("estrategia", "STRING"),
    T("canal", "STRING"), T("telefono", "STRING"), T("registros", "INT64"), T("estado", "STRING"),
    T("cancelada", "DATETIME"), T("cancelada_por", "STRING"),
]
ESQUEMA_CLIENTES = [
    T("tarea_id", "STRING", "REQUIRED"), T("fecha_envio", "DATE", "REQUIRED"), T("franja", "STRING"),
    T("archivo", "STRING"), *[T(c, "STRING") for c in ci.COLUMNAS],
    T("orden", "INT64"),   # puesto del cliente en la base (prioridad): las partes del audio salen en este orden
]
ESQUEMA_AJUSTES = [T("clave", "STRING", "REQUIRED"), T("valor", "STRING"), T("actualizado", "DATETIME"),
                   T("usuario", "STRING")]

_lock = threading.Lock()
_memoria = {}
_listas = set()


def _sufijo() -> str:
    try:
        from modo_prueba import es_copia_prueba
        return "_Prueba" if es_copia_prueba() else ""
    except Exception:
        return ""


def tabla(nombre: str) -> str:
    """Tareas | Clientes | Ajustes → nombre completo (con _Prueba en la copia de prueba)."""
    return f"{DATASET}.Omnic_Ciclo_{nombre}{_sufijo()}"


def _ahora() -> datetime:
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo(ci.TZ)).replace(tzinfo=None)


def asegurar(client):
    """Crea las tres tablas si no existen (una vez por arranque)."""
    for nombre, esquema in (("Tareas", ESQUEMA_TAREAS), ("Clientes", ESQUEMA_CLIENTES), ("Ajustes", ESQUEMA_AJUSTES)):
        t = tabla(nombre)
        if t in _listas:
            continue
        obj = bigquery.Table(t, schema=esquema)
        if nombre == "Clientes":
            obj.time_partitioning = bigquery.TimePartitioning(field="fecha_envio")
            obj.clustering_fields = ["tarea_id", "Contacto__c"]
        obj.description = f"Ciclo de clientes de Omnic (ciclo_bq.py): {nombre.lower()}."
        actual = client.create_table(obj, exists_ok=True)
        faltan = [f for f in esquema if f.name not in {c.name for c in actual.schema}]
        if faltan:   # columnas nuevas de este archivo (se agregan, nunca se quitan)
            actual.schema = [*actual.schema, *[bigquery.SchemaField(f.name, f.field_type) for f in faltan]]
            client.update_table(actual, ["schema"])
        _listas.add(t)


def _memo(clave, fn, refrescar=False):
    with _lock:
        hit = _memoria.get(clave)
        if hit and not refrescar and time.time() - hit[0] < SEG_MEMORIA:
            return hit[1]
    valor = fn()
    with _lock:
        _memoria[clave] = (time.time(), valor)
    return valor


def _olvidar():
    with _lock:
        _memoria.clear()


def _consulta(client, sql, params=()):
    cfg = bigquery.QueryJobConfig(query_parameters=list(params))
    return client.query(sql, job_config=cfg).result()


def _fila_tarea(r) -> dict:
    d = dict(r)
    for k in ("fecha_envio",):
        d[k] = d[k].isoformat() if d.get(k) else ""
    for k in ("creada", "cancelada"):
        d[k] = d[k].strftime("%Y-%m-%d %H:%M") if d.get(k) else ""
    d["etapas"] = (d.get("etapas") or "").split(",")
    d["registros"] = int(d.get("registros") or 0)
    d["franja"] = d.get("franja") or "AM"
    d["telefono"] = d.get("telefono") or "recomendado"
    return d


# ─── Lecturas ────────────────────────────────────────────────────────────────

def tareas(client, desde: date, refrescar=False) -> list:
    """Tareas (aprobadas y canceladas) con envío desde 'desde', más nuevas primero."""
    def leer():
        asegurar(client)
        sql = f"SELECT * FROM `{tabla('Tareas')}` WHERE fecha_envio >= @desde ORDER BY fecha_envio DESC, creada"
        return [_fila_tarea(r) for r in _consulta(client, sql, [bigquery.ScalarQueryParameter("desde", "DATE", desde)])]
    return _memo(("tareas", desde.isoformat()), leer, refrescar)


def abiertas(client, hoy: date, refrescar=False) -> list:
    """Tareas aprobadas cuyo envío fue hace menos de 7 días (o es a futuro)."""
    return [t for t in tareas(client, hoy - timedelta(days=ci.DIAS_TAREA_ABIERTA), refrescar) if t["estado"] == "aprobada"]


def tarea(client, tarea_id: str):
    sql = f"SELECT * FROM `{tabla('Tareas')}` WHERE id = @id"
    filas = list(_consulta(client, sql, [bigquery.ScalarQueryParameter("id", "STRING", tarea_id)]))
    return _fila_tarea(filas[0]) if filas else None


def filas(client, t: dict) -> list:
    """Base de una tarea como lista de listas en el orden de ciclo.COLUMNAS."""
    cols = ", ".join(f"IFNULL({c}, '') AS {c}" for c in ci.COLUMNAS)
    sql = f"""SELECT {cols} FROM `{tabla('Clientes')}`
WHERE fecha_envio = @f AND tarea_id = @id ORDER BY orden, Contacto__c"""
    res = _consulta(client, sql, [bigquery.ScalarQueryParameter("f", "DATE", date.fromisoformat(t["fecha_envio"])),
                                  bigquery.ScalarQueryParameter("id", "STRING", t["id"])])
    return [list(r.values()) for r in res]


def sql_abiertos() -> str:
    """CTEs para ciclo.conteos / ciclo.armar (van tras las de ciclo._sql_base: usan g y acu; parámetro
    @hoy) que terminan en 'abiertos' (cli, pm_hoy, hasta) = clientes en tareas aprobadas de los
    últimos 7 días. hasta = último día en que una tarea lo bloquea: el envío + 7 días si desde el
    envío tuvo contacto efectivo (sin web) o acuerdo; si no, el mismo día del envío (al día
    siguiente vuelve a la fila). pm_hoy = está en una tarea PM de hoy."""
    return f"""ab_t AS (
  SELECT DISTINCT c.Contacto__c AS cli, t.fecha_envio AS fe, t.franja
  FROM `{tabla('Clientes')}` c JOIN `{tabla('Tareas')}` t ON t.id = c.tarea_id
  WHERE t.estado = 'aprobada' AND t.fecha_envio >= DATE_SUB(@hoy, INTERVAL {ci.DIAS_TAREA_ABIERTA} DAY)
    AND c.fecha_envio >= DATE_SUB(@hoy, INTERVAL {ci.DIAS_TAREA_ABIERTA} DAY)
),
ab_ef AS (
  SELECT DISTINCT ab_t.cli, ab_t.fe FROM ab_t JOIN g ON g.cli = ab_t.cli AND g.efectivo AND DATE(g.f) >= ab_t.fe
  UNION DISTINCT
  SELECT DISTINCT ab_t.cli, ab_t.fe FROM ab_t JOIN acu ON acu.Contacto__c = ab_t.cli
    AND NOT STARTS_WITH(acu.est, 'ANULADO') AND acu.f >= ab_t.fe
),
abiertos AS (
  SELECT ab_t.cli, LOGICAL_OR(ab_t.fe = @hoy AND ab_t.franja = 'PM') AS pm_hoy,
    MAX(IF(ab_ef.cli IS NULL, ab_t.fe, DATE_ADD(ab_t.fe, INTERVAL {ci.DIAS_TAREA_ABIERTA} DAY))) AS hasta
  FROM ab_t LEFT JOIN ab_ef ON ab_ef.cli = ab_t.cli AND ab_ef.fe = ab_t.fe
  GROUP BY 1
)"""


def no_contactados(client, hoy: date, salen: set) -> dict:
    """{archivo: [{cli, operador, etapa, tels}]}: clientes de los predictivos AM de hoy aprobados
    en el Ciclo que no están en 'salen' (contacto o acuerdo hoy) ni en una tarea PM de hoy."""
    asegurar(client)
    sql = f"""
WITH pm AS (
  SELECT DISTINCT c.Contacto__c FROM `{tabla('Clientes')}` c JOIN `{tabla('Tareas')}` t ON t.id = c.tarea_id
  WHERE t.estado = 'aprobada' AND t.fecha_envio = @hoy AND t.franja = 'PM' AND c.fecha_envio = @hoy)
SELECT c.archivo, c.Contacto__c, c.Operado_Por__c, c.Etapa, c.Telefono, c.Telefonos
FROM `{tabla('Clientes')}` c JOIN `{tabla('Tareas')}` t ON t.id = c.tarea_id
WHERE t.estado = 'aprobada' AND t.fecha_envio = @hoy AND t.franja = 'AM' AND t.canal = 'Predictivo'
  AND c.fecha_envio = @hoy AND c.Contacto__c NOT IN (SELECT Contacto__c FROM pm)"""
    etapa_de = {v: k for k, v in ci.ETAPAS.items()}
    out = {}
    for r in _consulta(client, sql, [bigquery.ScalarQueryParameter("hoy", "DATE", hoy)]):
        if r["Contacto__c"] in salen:
            continue
        out.setdefault(r["archivo"], []).append({
            "cli": r["Contacto__c"], "operador": r["Operado_Por__c"] or "", "etapa": etapa_de.get(r["Etapa"], "venta"),
            "tels": ci.telefonos_de(r["Telefonos"]) or {"t1": r["Telefono"]}})
    return out


def ajustes(client, refrescar=False) -> dict:
    """AJUSTES_DEFECTO con la última versión de cada clave guardada."""
    def leer():
        asegurar(client)
        sql = f"""SELECT clave, valor FROM `{tabla('Ajustes')}`
QUALIFY ROW_NUMBER() OVER (PARTITION BY clave ORDER BY actualizado DESC) = 1"""
        out = dict(ci.AJUSTES_DEFECTO)
        for r in _consulta(client, sql):
            try:
                out[r["clave"]] = json.loads(r["valor"])
            except (TypeError, ValueError):
                pass
        return out
    return _memo(("ajustes",), leer, refrescar)


# ─── Escrituras ──────────────────────────────────────────────────────────────

def _cargar(client, nombre: str, df: pd.DataFrame, esquema):
    cfg = bigquery.LoadJobConfig(schema=esquema, write_disposition="WRITE_APPEND")
    client.load_table_from_dataframe(df, tabla(nombre), job_config=cfg).result()


def guardar(client, nuevas: list, bases: dict) -> list:
    """Guarda tareas aprobadas. nuevas = [dict con propuesta_id, fecha_envio (date), franja,
    usuario, nombre, archivo, grupo, etapas (lista), estrategia, canal, telefono]; bases =
    {propuesta_id: DataFrame(ciclo.COLUMNAS)}. Devuelve las tareas guardadas (con id)."""
    asegurar(client)
    ahora = _ahora()
    filas_t, partes = [], []
    for n in nuevas:
        df = bases[n["propuesta_id"]]
        tid = uuid.uuid4().hex
        filas_t.append({**n, "id": tid, "creada": ahora, "etapas": ",".join(n["etapas"]), "registros": len(df),
                        "estado": "aprobada", "cancelada": None, "cancelada_por": None})
        partes.append(df.astype(str).assign(tarea_id=tid, fecha_envio=n["fecha_envio"], franja=n["franja"],
                                            archivo=n["archivo"], orden=range(1, len(df) + 1)))
    if not filas_t:
        return []
    # Primero los clientes: si falla, no queda una tarea sin base (al revés, la base sola no se ve).
    _cargar(client, "Clientes", pd.concat(partes, ignore_index=True)[[f.name for f in ESQUEMA_CLIENTES]], ESQUEMA_CLIENTES)
    _cargar(client, "Tareas", pd.DataFrame(filas_t)[[f.name for f in ESQUEMA_TAREAS]], ESQUEMA_TAREAS)
    _olvidar()
    return [_fila_tarea(f) for f in filas_t]


def cancelar(client, tarea_id: str, usuario: str) -> bool:
    asegurar(client)
    sql = f"""UPDATE `{tabla('Tareas')}` SET estado = 'cancelada', cancelada = @ahora, cancelada_por = @usuario
WHERE id = @id AND estado = 'aprobada'"""
    job = client.query(sql, job_config=bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter("id", "STRING", tarea_id),
        bigquery.ScalarQueryParameter("ahora", "DATETIME", _ahora()),
        bigquery.ScalarQueryParameter("usuario", "STRING", usuario or "")]))
    job.result()
    _olvidar()
    return bool(job.num_dml_affected_rows)


def guardar_ajustes(client, cambios: dict, usuario: str):
    """Agrega una fila por ajuste cambiado (historial)."""
    if not cambios:
        return
    asegurar(client)
    ahora = _ahora()
    df = pd.DataFrame([{"clave": k, "valor": json.dumps(v), "actualizado": ahora, "usuario": usuario or ""}
                       for k, v in cambios.items()])
    _cargar(client, "Ajustes", df, ESQUEMA_AJUSTES)
    _olvidar()
