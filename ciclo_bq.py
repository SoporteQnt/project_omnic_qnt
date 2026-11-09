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
  Temporal.Omnic_Ciclo_Listas    clientes de los Excel subidos en Nueva tarea (Base propia), una
                                 fila por lista × cliente; partición por día con vencimiento de
                                 LISTAS_DIAS días (la tarea guarda su base en Clientes).
  Temporal.Omnic_Ciclo_Puntajes  puntaje del modelo de contacto de hoy por cliente (se reemplaza
                                 cada mañana; guardar_puntajes / tabla_puntajes).
  Temporal.Omnic_Ciclo_Puntajes_Hist  los mismos puntajes día a día (partición por fecha; con p_crudo,
                                 sin corregir) para comparar lo esperado con lo real
                                 (modelo_contacto.calibrar).

Las filas se suben con load jobs (no streaming) para poder cancelar con UPDATE enseguida.
La copia de prueba (WOLKVOX_COPIA_PRUEBA=1) usa las mismas tablas con sufijo _Prueba, nunca
las reales. Lecturas en memoria 30 s (otro PC ve un cambio a más tardar en ese tiempo); cada
escritura de este PC borra su memoria.

Sin Flask: el cliente de BigQuery llega como parámetro.
"""
import json
import re
import threading
import time
import uuid
from datetime import date, datetime, timedelta

import pandas as pd
from google.cloud import bigquery

import ciclo as ci

DATASET = "capable-arbor-209819.Temporal"
TABLA_SMS = "capable-arbor-209819.Mensajeria.Mensajeria_SMS"   # = positivos_sms.TABLA_SMS
SEG_MEMORIA = 30

T = bigquery.SchemaField
ESQUEMA_TAREAS = [
    T("id", "STRING", "REQUIRED"), T("propuesta_id", "STRING"), T("fecha_envio", "DATE", "REQUIRED"),
    T("franja", "STRING"), T("creada", "DATETIME"), T("usuario", "STRING"), T("nombre", "STRING"),
    T("archivo", "STRING"), T("grupo", "STRING"), T("etapas", "STRING"), T("estrategia", "STRING"),
    T("canal", "STRING"), T("telefono", "STRING"), T("registros", "INT64"), T("estado", "STRING"),
    T("cancelada", "DATETIME"), T("cancelada_por", "STRING"),
    T("origen", "STRING"), T("motivo", "STRING"),   # origen: propuesta | manual (Nueva tarea, con su motivo)
    # Nueva tarea guardada sin aprobar (estado guardada): el formulario en JSON; al aprobarla se arma
    # su base y queda una fila aprobada nueva (esta pasa a usada).
    T("pedido", "STRING"),
]
ESQUEMA_CLIENTES = [
    T("tarea_id", "STRING", "REQUIRED"), T("fecha_envio", "DATE", "REQUIRED"), T("franja", "STRING"),
    T("archivo", "STRING"), *[T(c, "STRING") for c in ci.COLUMNAS],
    T("orden", "INT64"),   # puesto del cliente en la base (prioridad): las partes del audio salen en este orden
]
ESQUEMA_AJUSTES = [T("clave", "STRING", "REQUIRED"), T("valor", "STRING"), T("actualizado", "DATETIME"),
                   T("usuario", "STRING")]
# Una fila por campaña de EstaQ que se reconoció como de una tarea (registrar_carga).
ESQUEMA_CARGAS = [T("tarea_id", "STRING", "REQUIRED"), T("campana_id", "STRING", "REQUIRED"), T("nombre", "STRING"),
                  T("cargado_por", "STRING"), T("origen", "STRING"), T("cuando", "DATETIME"),
                  T("clientes", "INT64"), T("total", "INT64")]

# Base propia de Nueva tarea: los clientes de cada Excel subido (subir_lista). Los ids nunca van como
# parámetro (40k tardaban 44 s): se suben con un load job y la consulta los lee por lista_id.
ESQUEMA_LISTAS = [T("lista_id", "STRING", "REQUIRED"), T("Contacto__c", "STRING"), T("subida", "DATETIME"),
                  T("usuario", "STRING"), T("archivo", "STRING")]
LISTAS_DIAS = 30

# Puntaje del modelo de contacto (modelo_contacto.sql_puntuar_libres) de los clientes sin contacto en el
# mes: se reemplaza cada mañana; ciclo.armar lo usa para escoger en ciclo.ETAPAS_MODELO.
ESQUEMA_PUNTAJES = [T("Contacto__c", "STRING", "REQUIRED"), T("p", "FLOAT64"), T("fecha", "DATE")]
# Histórico de esos puntajes (una partición por día, se guarda al puntuar): con él se compara lo que el
# modelo esperaba con lo que salió en los clientes que de verdad se marcaron (modelo_contacto.calibrar).
ESQUEMA_PUNTAJES_HIST = [T("fecha", "DATE", "REQUIRED"), T("Contacto__c", "STRING", "REQUIRED"),
                         T("p", "FLOAT64"), T("p_crudo", "FLOAT64")]
MARCA_PUNTAJES = "Modelo de contacto de Omnic (primer contacto del mes): puntajes del "
_puntajes_listos = {}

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
    """Crea las tablas si no existen (una vez por arranque)."""
    for nombre, esquema in (("Tareas", ESQUEMA_TAREAS), ("Clientes", ESQUEMA_CLIENTES), ("Ajustes", ESQUEMA_AJUSTES),
                            ("Cargas", ESQUEMA_CARGAS), ("Listas", ESQUEMA_LISTAS)):
        t = tabla(nombre)
        if t in _listas:
            continue
        obj = bigquery.Table(t, schema=esquema)
        if nombre == "Clientes":
            obj.time_partitioning = bigquery.TimePartitioning(field="fecha_envio")
            obj.clustering_fields = ["tarea_id", "Contacto__c"]
        if nombre == "Listas":
            obj.time_partitioning = bigquery.TimePartitioning(field="subida", expiration_ms=LISTAS_DIAS * 86400000)
            obj.clustering_fields = ["lista_id"]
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
    d["origen"] = d.get("origen") or "propuesta"
    d["motivo"] = d.get("motivo") or ""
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


def etapas_de_tareas(client, envio: date, refrescar=False) -> dict:
    """{tarea_id: {etapa: clientes}} de las tareas aprobadas con envío 'envio' (columna Etapa de la
    base guardada; memoria 30 s)."""
    def leer():
        asegurar(client)
        etapa_de = ci.ETAPA_DE_NOMBRE   # acepta el nombre nuevo y el de antes del 05/11/2026
        sql = f"""SELECT c.tarea_id, c.Etapa, COUNT(*) AS n FROM `{tabla('Clientes')}` c JOIN `{tabla('Tareas')}` t ON t.id = c.tarea_id
WHERE t.estado = 'aprobada' AND t.fecha_envio = @f AND c.fecha_envio = @f GROUP BY 1, 2"""
        out = {}
        for r in _consulta(client, sql, [bigquery.ScalarQueryParameter("f", "DATE", envio)]):
            out.setdefault(r["tarea_id"], {})[etapa_de.get(r["Etapa"], r["Etapa"])] = int(r["n"])
        return out
    return _memo(("etapas_tareas", envio.isoformat()), leer, refrescar)


def estrategias_en_curso(client, hoy: date, refrescar=False) -> list:
    """Banco que itera: qué estrategias llevan las tareas aprobadas de hoy en adelante (columna
    Estrategia de su base), para mostrar qué se está probando antes de que haya resultados.
    [{fecha, archivo, etapa, estrategia, clientes}] (memoria 30 s)."""
    def leer():
        asegurar(client)
        etapa_de = ci.ETAPA_DE_NOMBRE   # acepta el nombre nuevo y el de antes del 05/11/2026
        sql = f"""SELECT CAST(c.fecha_envio AS STRING) AS fecha, t.archivo, c.Etapa, IFNULL(c.Estrategia, '') AS estrategia, COUNT(*) AS n
FROM `{tabla('Clientes')}` c JOIN `{tabla('Tareas')}` t ON t.id = c.tarea_id
WHERE t.estado = 'aprobada' AND c.fecha_envio >= @hoy AND t.fecha_envio >= @hoy GROUP BY 1, 2, 3, 4"""
        return [{"fecha": r["fecha"], "archivo": r["archivo"], "etapa": etapa_de.get(r["Etapa"], r["Etapa"]),
                 "estrategia": r["estrategia"], "clientes": int(r["n"])}
                for r in _consulta(client, sql, [bigquery.ScalarQueryParameter("hoy", "DATE", hoy)])]
    return _memo(("estrategias_en_curso", hoy.isoformat()), leer, refrescar)


def sql_abiertos() -> str:
    """CTEs para ciclo.conteos / ciclo.armar (van tras las de ciclo._sql_base; parámetro @hoy) que
    terminan en 'abiertos' (cli, pm_hoy, hasta) = clientes en tareas aprobadas de hoy o de días
    siguientes. Una tarea solo bloquea a sus clientes el día de su envío (hasta = ese día), para
    que dos tareas del mismo día no se repitan; al día siguiente vuelven a la fila, contestaran o no
    (jcdelgadillo 27/10/2026). Quien firma acuerdo o paga sale por las reglas de etapa, no por esto.
    pm_hoy = está en una tarea PM de hoy."""
    return f"""abiertos AS (
  SELECT c.Contacto__c AS cli, LOGICAL_OR(t.fecha_envio = @hoy AND t.franja = 'PM') AS pm_hoy,
    MAX(t.fecha_envio) AS hasta
  FROM `{tabla('Clientes')}` c JOIN `{tabla('Tareas')}` t ON t.id = c.tarea_id
  WHERE t.estado = 'aprobada' AND t.fecha_envio >= @hoy AND c.fecha_envio >= @hoy
    AND IFNULL(t.canal, '') != 'SMS'   -- el SMS no aparta clientes: puede acompañar a una llamada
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
    etapa_de = ci.ETAPA_DE_NOMBRE   # acepta el nombre nuevo y el de antes del 05/11/2026
    out = {}
    for r in _consulta(client, sql, [bigquery.ScalarQueryParameter("hoy", "DATE", hoy)]):
        if r["Contacto__c"] in salen:
            continue
        out.setdefault(r["archivo"], []).append({
            "cli": r["Contacto__c"], "operador": r["Operado_Por__c"] or "", "etapa": etapa_de.get(r["Etapa"], "venta"),
            "tels": ci.telefonos_de(r["Telefonos"]) or {"t1": r["Telefono"]}})
    return out


# ─── Evaluación (parte 3) ────────────────────────────────────────────────────

DIAS_EVALUACION = 14          # tareas con envío en los últimos 14 días
# = bitacora._PROCESADO: el marcador tomó el registro (no "No Marcado" ni "Pendiente Marcar" sin llamadas)
_MARCADO = ("(NOT STARTS_WITH(resultado, 'No Marcado') AND (intentos > 0 "
            "OR NOT STARTS_WITH(resultado, 'Pendiente Marcar')))")


def sql_evaluacion() -> str:
    """Una fila por tarea aprobada con envío entre @desde y @hoy. Campañas de la tarea = las del
    marcador (Campanas_Marcador, Info1) o de SMS (Mensajeria_SMS, entregados; llega al día
    siguiente) del día de envío cuya mayoría de clientes es de la tarea; cada campaña va a la tarea
    con la que más clientes comparte (sirve aunque la hayan cargado a mano y con otro nombre).
    Resultados de TODOS los clientes de la tarea, por cualquier canal, en el día de envío (d1) y en
    los 7 días desde el envío (d7): contacto efectivo (sin web), acuerdo (última versión, sin
    ANULADO), pago (sin ANULADO, valor > 0)."""
    web = ", ".join(f"'{w}'" for w in ci.WEB)
    return f"""
WITH tc AS (
  SELECT DISTINCT c.tarea_id, c.Contacto__c AS cli, t.fecha_envio AS fe, t.franja AS fr, t.canal = 'SMS' AS es_sms,
    IFNULL(c.Etapa, '') AS et, IFNULL(c.Estrategia, '') AS es
  FROM `{tabla('Clientes')}` c JOIN `{tabla('Tareas')}` t ON t.id = c.tarea_id
  WHERE t.estado = 'aprobada' AND t.fecha_envio BETWEEN @desde AND @hoy AND c.fecha_envio BETWEEN @desde AND @hoy
),
clis AS (SELECT DISTINCT cli FROM tc),
mar AS (   -- Campanas_Marcador a veces repite cada registro: DISTINCT
  SELECT DISTINCT Fecha AS dia, CAST(CodCampanna AS STRING) AS camp, TRIM(Nombre) AS nombre, TRIM(Info1) AS cli,
    IFNULL(resultado, 'No Marcado') AS resultado, IFNULL(SAFE_CAST(conteo_llamadas AS INT64), 0) AS intentos,
    -- inicio = la llamada del registro (MIN por campaña = su primera llamada); FechaInicioMarcacion solo si
    -- no tiene: se reescribe cuando la campaña se reanuda (21/10/2026: decía 17:53 y llamó desde las 07:00)
    COALESCE(SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', Fecha_Llamada),
             SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaInicioMarcacion)) AS ini,
    SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod) AS fm,
    (Tipo IN UNNEST(@tipos_ivr) AND resultado IN UNNEST(@positivos_ivr)) AS positivo   -- = dashboard_marcador
  FROM `{ci.TABLA_MARCADOR}` WHERE Fecha BETWEEN @desde AND @hoy AND IFNULL(TRIM(Info1), '') != ''
),
sms AS (
  SELECT DISTINCT Done_At AS dia, CONCAT('SMS ', IFNULL(Communication_Name, '(sin nombre)')) AS camp,
    IFNULL(Communication_Name, '(sin nombre)') AS nombre, Contacto__c AS cli
  FROM `{TABLA_SMS}` WHERE Done_At BETWEEN @desde AND @hoy AND Status = 'Delivered' AND IFNULL(Contacto__c, '') != ''
),
envios AS (
  SELECT dia, camp, nombre, cli, {_MARCADO} AS marcado, ini, IFNULL(positivo, FALSE) AS positivo, fm FROM mar
  UNION ALL SELECT dia, camp, nombre, cli, TRUE, DATETIME(dia), FALSE, DATETIME(dia) FROM sms
),
tam AS (SELECT dia, camp, COUNT(DISTINCT cli) AS n, MIN(ini) AS ini FROM envios GROUP BY 1, 2),
-- campañas que Analítica vinculó a la tarea con su ID de EstaQ (o que Omnic reconoció al cargarlas)
vin AS (SELECT DISTINCT tarea_id, campana_id AS camp FROM `{tabla('Cargas')}` WHERE tarea_id IN (SELECT tarea_id FROM tc)),
cruce AS (
  SELECT tc.tarea_id, ANY_VALUE(tc.fr) AS fr, e.dia, e.camp, ANY_VALUE(e.nombre) AS nombre, COUNT(DISTINCT e.cli) AS comun
  FROM envios e JOIN tc ON tc.cli = e.cli AND tc.fe = e.dia AND STARTS_WITH(e.camp, 'SMS ') = tc.es_sms GROUP BY 1, 3, 4
),
suya AS (
  -- 1) por ID: la campaña es de la tarea, sin importar cuántos clientes comparta
  SELECT v.tarea_id, e.dia, e.camp, ANY_VALUE(e.nombre) AS nombre FROM vin v JOIN envios e ON e.camp = v.camp GROUP BY 1, 2, 3
  UNION DISTINCT
  -- 2) sin ID: la tarea con la que más comparte, si es más de la mitad de la campaña o si es una
  --    campaña de Analítica (base mezclada) con 100 o más clientes de la tarea. Empate entre la AM
  --    y la PM del día (la PM sale de los no contactados de la AM): gana la franja de la hora en
  --    que la campaña empezó a marcar.
  SELECT tarea_id, dia, camp, nombre FROM (
    SELECT x.tarea_id, x.dia, x.camp, x.nombre FROM cruce x JOIN tam USING (dia, camp)
    WHERE x.camp NOT IN (SELECT camp FROM vin)
      AND (x.comun * 2 > tam.n OR (REGEXP_CONTAINS(UPPER(x.nombre), r'ANAL|\\bANA\\b') AND x.comun >= 100))
    QUALIFY ROW_NUMBER() OVER (PARTITION BY x.dia, x.camp ORDER BY
      IF(x.fr = IF(TIME(IFNULL(tam.ini, DATETIME(x.dia))) >= TIME '11:30:00', 'PM', 'AM'), 0, 1),
      x.comun DESC, x.tarea_id) = 1)
),
carga AS (
  SELECT s.tarea_id, e.cli, LOGICAL_OR(e.marcado) AS marcado, LOGICAL_OR(e.positivo) AS positivo,
    MIN(MIN(e.ini)) OVER (PARTITION BY s.tarea_id) AS desde   -- la campaña de la tarea empezó a marcar
  FROM suya s JOIN envios e USING (dia, camp) JOIN tc ON tc.tarea_id = s.tarea_id AND tc.cli = e.cli
    AND STARTS_WITH(e.camp, 'SMS ') = tc.es_sms
  GROUP BY 1, 2
),
camps AS (SELECT tarea_id, STRING_AGG(DISTINCT nombre, ' · ') AS campanas FROM suya GROUP BY 1),
g AS (
  SELECT DISTINCT ID_ContactoSalesforce AS cli, DATE(ges_fechaGestion) AS dia, ges_fechaGestion AS f
  FROM `{ci.TABLA_GESTIONES}`
  WHERE ges_fechaGestion >= DATETIME(@desde) AND ID_ContactoSalesforce IN (SELECT cli FROM clis)
    AND UPPER(IFNULL(ges_estadoContacto, '')) = 'CLIENTE CONTACTADO' AND UPPER(IFNULL(ges_canal, '')) NOT IN ({web})
),
acu AS (
  -- valor = cuota 1 (la cuota mensual si la cuota 1 es 0), como el comité
  SELECT Contacto__c AS cli, DATE(Fecha_Acuerdo_de_Pago__c) AS dia,
    MAX(IF(IFNULL(Vr_Cuota_1__c, 0) <= 0, IFNULL(Vr_Cuota_Mensual__c, 0), Vr_Cuota_1__c)) AS valor FROM (
    SELECT Contacto__c, Estado__c, Fecha_Acuerdo_de_Pago__c, IsDeleted, Vr_Cuota_1__c, Vr_Cuota_Mensual__c FROM `{ci.TABLA_ACUERDOS}`
    WHERE Contacto__c IN (SELECT cli FROM clis))   -- ya es la última versión (acuerdos_ultima.py)
  WHERE NOT STARTS_WITH(UPPER(IFNULL(Estado__c, '')), 'ANULADO') AND NOT IFNULL(IsDeleted, FALSE)
    AND DATE(Fecha_Acuerdo_de_Pago__c) >= @desde
  GROUP BY 1, 2
),
pag AS (
  SELECT Contacto__c AS cli, SAFE_CAST(SUBSTR(Fecha_Pago__c, 1, 10) AS DATE) AS dia, Valor_Pago__c AS valor FROM (
    SELECT Contacto__c, Estado__c, Fecha_Pago__c, Valor_Pago__c, IsDeleted FROM `{ci.TABLA_PAGOS}`
    WHERE Contacto__c IN (SELECT cli FROM clis)
    QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC, SystemModstamp DESC) = 1)
  WHERE IFNULL(Estado__c, '') != 'ANULADO' AND NOT IFNULL(IsDeleted, FALSE) AND Valor_Pago__c > 0
    AND SAFE_CAST(SUBSTR(Fecha_Pago__c, 1, 10) AS DATE) >= @desde
),
por_cli AS (   -- resultados por cliente y tarea, en el día de envío (d1) y en 7 días (d7)
  SELECT tc.tarea_id, tc.cli, ANY_VALUE(tc.et) AS et, ANY_VALUE(tc.es) AS es,
    LOGICAL_OR(x.tipo = 'g' AND x.dia = tc.fe) AS con_d1,
    LOGICAL_OR(x.tipo = 'g' AND x.dia BETWEEN tc.fe AND DATE_ADD(tc.fe, INTERVAL 6 DAY)) AS con_d7,
    LOGICAL_OR(x.tipo = 'a' AND x.dia = tc.fe) AS acu_d1,
    LOGICAL_OR(x.tipo = 'a' AND x.dia BETWEEN tc.fe AND DATE_ADD(tc.fe, INTERVAL 6 DAY)) AS acu_d7,
    SUM(IF(x.tipo = 'p' AND x.dia BETWEEN tc.fe AND DATE_ADD(tc.fe, INTERVAL 6 DAY), x.valor, 0)) AS rec_d7,
    MAX(IF(x.tipo = 'a' AND x.dia BETWEEN tc.fe AND DATE_ADD(tc.fe, INTERVAL 6 DAY), x.valor, 0)) AS vacu_d7
  FROM tc LEFT JOIN (
    SELECT cli, dia, 'g' AS tipo, 0.0 AS valor FROM g
    UNION ALL SELECT cli, dia, 'a', CAST(valor AS FLOAT64) FROM acu
    UNION ALL SELECT cli, dia, 'p', valor FROM pag
  ) x ON x.cli = tc.cli AND x.dia >= tc.fe
  GROUP BY 1, 2
)
SELECT r.tarea_id, r.et, r.es, COUNT(*) AS clientes, COUNTIF(k_cli IS NOT NULL) AS cargados, COUNTIF(IFNULL(k_marcado, FALSE)) AS marcados,
  COUNTIF(IFNULL(k_positivo, FALSE)) AS positivos,
  COUNTIF(IFNULL(con_d1, FALSE)) AS contactados_d1, COUNTIF(IFNULL(con_d7, FALSE)) AS contactados_d7,
  COUNTIF(IFNULL(acu_d1, FALSE)) AS acuerdos_d1, COUNTIF(IFNULL(acu_d7, FALSE)) AS acuerdos_d7,
  COUNTIF(rec_d7 > 0) AS pagaron_d7, IFNULL(SUM(rec_d7), 0) AS recaudo_d7, ANY_VALUE(c.campanas) AS campanas,
  -- De la tarea: el cliente estuvo en una campaña de la tarea y lo contactaron ese mismo día;
  -- su acuerdo y su pago cuentan si llegan en los 7 días. Lo demás pasó por otro lado.
  COUNTIF(con_tarea) AS contactados_tarea,
  COUNTIF(con_tarea AND acu_d7) AS acuerdos_tarea,
  IFNULL(SUM(IF(con_tarea AND acu_d7, vacu_d7, 0)), 0) AS valor_acuerdos_tarea,
  -- localizados: contactados de la tarea que venían de Localización o Perdidos (no localizados)
  COUNTIF(con_tarea AND r.et IN UNNEST(@etapas_loc)) AS localizados_tarea,
  COUNTIF(con_tarea AND rec_d7 > 0) AS pagaron_tarea,
  IFNULL(SUM(IF(con_tarea, rec_d7, 0)), 0) AS recaudo_tarea
FROM (
  -- contacto de la tarea: el cliente estuvo en su campaña y contestó ese día después de que la
  -- campaña empezó a marcar (10 min de margen); así lo que contestó en la mañana no va a la PM
  SELECT r.*, k.cli AS k_cli, k.marcado AS k_marcado, k.positivo AS k_positivo,
    k.cli IS NOT NULL AND EXISTS(SELECT 1 FROM g JOIN tc ON tc.tarea_id = r.tarea_id AND tc.cli = g.cli
      WHERE g.cli = r.cli AND g.dia = tc.fe AND g.f >= DATETIME_SUB(IFNULL(k.desde, DATETIME(tc.fe)), INTERVAL 10 MINUTE)) AS con_tarea
  FROM por_cli r LEFT JOIN carga k ON k.tarea_id = r.tarea_id AND k.cli = r.cli
) r
LEFT JOIN camps c ON c.tarea_id = r.tarea_id
GROUP BY 1, 2, 3"""


def sql_campanas_evaluacion() -> str:
    """Lo que hizo CADA campaña vinculada a una tarea (por su ID o registrada al cargarla), con todos
    sus registros aunque la base haya quedado mezclada (jcdelgadillo 28/10/2026: «lo que hizo 175721
    es lo que debería ver»): marcados, positivos, contactados ese día después de que empezó a marcar,
    acuerdos (valor = cuota 1) y pagos de esos contactados en 7 días, y localizados = contactados sin
    contacto efectivo en los 6 meses anteriores. Usa los mismos CTE de sql_evaluacion."""
    web = ", ".join(f"'{w}'" for w in ci.WEB)
    return sql_evaluacion().split("por_cli AS (")[0] + f"""
cc AS (   -- los registros de las campañas de cada tarea, el día de envío de la tarea
  SELECT v.tarea_id, e.cli, ANY_VALUE(t.fe) AS fe, LOGICAL_OR(e.marcado) AS marcado, LOGICAL_OR(e.positivo) AS positivo,
    MIN(MIN(e.ini)) OVER (PARTITION BY v.tarea_id) AS desde,
    -- inicio y fin = primera y última llamada (FechaMod de los marcados): FechaInicioMarcacion cambia si la campaña se reanuda
    MIN(IF(e.marcado, e.fm, NULL)) AS primera, MAX(IF(e.marcado, e.fm, NULL)) AS fin
  FROM vin v JOIN (SELECT DISTINCT tarea_id, fe FROM tc WHERE NOT es_sms) t USING (tarea_id)
  JOIN envios e ON e.camp = v.camp AND e.dia = t.fe
  GROUP BY 1, 2
),
cg AS (SELECT DISTINCT cc.tarea_id, cc.cli FROM cc JOIN g ON g.cli = cc.cli AND g.dia = cc.fe
       AND g.f >= DATETIME_SUB(IFNULL(cc.desde, DATETIME(cc.fe)), INTERVAL 10 MINUTE)),
ca AS (SELECT cc.tarea_id, cc.cli, MAX(acu.valor) AS valor FROM cc JOIN acu ON acu.cli = cc.cli
       AND acu.dia BETWEEN cc.fe AND DATE_ADD(cc.fe, INTERVAL 6 DAY) GROUP BY 1, 2),
cp AS (SELECT cc.tarea_id, cc.cli, SUM(pag.valor) AS valor FROM cc JOIN pag ON pag.cli = cc.cli
       AND pag.dia BETWEEN cc.fe AND DATE_ADD(cc.fe, INTERVAL 6 DAY) GROUP BY 1, 2),
prev AS (   -- contacto efectivo en los 6 meses antes, de los contactados (para «localizado»)
  SELECT DISTINCT ID_ContactoSalesforce AS cli, DATE(ges_fechaGestion) AS dia FROM `{ci.TABLA_GESTIONES}`
  WHERE ges_fechaGestion >= DATETIME(DATE_SUB(@desde, INTERVAL 6 MONTH)) AND ID_ContactoSalesforce IN (SELECT cli FROM cg)
    AND UPPER(IFNULL(ges_estadoContacto, '')) = 'CLIENTE CONTACTADO' AND UPPER(IFNULL(ges_canal, '')) NOT IN ({web})
),
cl AS (SELECT cg.tarea_id, cg.cli FROM cg JOIN cc USING (tarea_id, cli)
       LEFT JOIN prev p ON p.cli = cg.cli AND p.dia < cc.fe AND p.dia >= DATE_SUB(cc.fe, INTERVAL 6 MONTH)
       GROUP BY 1, 2 HAVING COUNT(p.cli) = 0),
dt AS (SELECT DISTINCT tarea_id, cli FROM tc)
SELECT cc.tarea_id, FORMAT_DATETIME('%H:%M', MIN(cc.primera)) AS c_inicio, FORMAT_DATETIME('%H:%M', MAX(cc.fin)) AS c_fin, COUNT(*) AS c_registros, COUNTIF(dt.cli IS NULL) AS c_otra_base, COUNTIF(cc.marcado) AS c_marcados,
  COUNTIF(cc.positivo) AS c_positivos, COUNTIF(cg.cli IS NOT NULL) AS c_contactados, COUNTIF(cl.cli IS NOT NULL) AS c_localizados,
  COUNTIF(cg.cli IS NOT NULL AND ca.cli IS NOT NULL) AS c_acuerdos, IFNULL(SUM(IF(cg.cli IS NOT NULL, ca.valor, 0)), 0) AS c_valor_acuerdos,
  COUNTIF(cg.cli IS NOT NULL AND cp.valor > 0) AS c_pagaron, IFNULL(SUM(IF(cg.cli IS NOT NULL, cp.valor, 0)), 0) AS c_recaudo
FROM cc LEFT JOIN dt USING (tarea_id, cli) LEFT JOIN cg USING (tarea_id, cli) LEFT JOIN cl USING (tarea_id, cli)
  LEFT JOIN ca USING (tarea_id, cli) LEFT JOIN cp USING (tarea_id, cli)
GROUP BY 1"""


def evaluacion(client, hoy: date) -> dict:
    """{tarea_id: {clientes, cargados, marcados, contactados_d1/_d7, acuerdos_d1/_d7, pagaron_d7,
    recaudo_d7, campanas, por_estrategia: [{etapa, estrategia, clientes, marcados, contactados,
    acuerdos}]}} (ver sql_evaluacion; por_estrategia sale de la columna Estrategia de cada cliente)."""
    asegurar(client)
    import dashboard_marcador as dm
    params = [bigquery.ScalarQueryParameter("desde", "DATE", hoy - timedelta(days=DIAS_EVALUACION)),
              bigquery.ScalarQueryParameter("hoy", "DATE", hoy),
              bigquery.ArrayQueryParameter("tipos_ivr", "STRING", dm.TIPOS_IVR),
              bigquery.ArrayQueryParameter("positivos_ivr", "STRING", dm.RESULTADOS_POSITIVO_IVR),
              bigquery.ArrayQueryParameter("etapas_loc", "STRING", ci.nombres_etapa("localizacion", "perdidos"))]
    etapa_de = ci.ETAPA_DE_NOMBRE   # acepta el nombre nuevo y el de antes del 05/11/2026
    out = {}
    # Las dos consultas (por cliente de la tarea y por campaña completa) corren a la vez en BigQuery.
    cfg = lambda: bigquery.QueryJobConfig(query_parameters=list(params))
    job_tarea = client.query(sql_evaluacion(), job_config=cfg())
    job_campana = client.query(sql_campanas_evaluacion(), job_config=cfg())
    for f in job_tarea.result():
        d = dict(f)
        tid, et, es = d.pop("tarea_id"), d.pop("et"), d.pop("es")
        d = {k: v if isinstance(v, str) or v is None else (float(v) if k.startswith(("recaudo", "valor")) else int(v)) for k, v in d.items()}
        t = out.setdefault(tid, {"por_estrategia": []})
        for k, v in d.items():
            t[k] = v if isinstance(v, str) or v is None else t.get(k, 0) + v
        if es:
            t["por_estrategia"].append({"etapa": etapa_de.get(et, et), "estrategia": es, "clientes": d["clientes"],
                                        "marcados": d["marcados"], "contactados": d["contactados_tarea"],
                                        "acuerdos": d["acuerdos_tarea"]})
    # Lo que hizo la campaña completa (c_*), para las tareas con campaña vinculada.
    for f in job_campana.result():
        d = dict(f)
        t = out.setdefault(d.pop("tarea_id"), {"por_estrategia": []})
        t.update({k: v if isinstance(v, str) or v is None else float(v or 0) if k in ("c_valor_acuerdos", "c_recaudo") else int(v or 0)
                  for k, v in d.items()})
    return out


def campanas_ciclo(client, refrescar=False) -> set:
    """Todos los ID de campaña de EstaQ que quedaron como de una tarea del Ciclo (Omnic_Ciclo_Cargas,
    sin límite de fechas; memoria 30 s). Para el resumen de Qué funciona."""
    def leer():
        asegurar(client)
        return {str(r["campana_id"]) for r in _consulta(client, f"SELECT DISTINCT campana_id FROM `{tabla('Cargas')}`")}
    return _memo(("campanas_ciclo",), leer, refrescar)


def cifras_qnt(client, hoy: date, ev: dict, por_campana: dict) -> dict:
    """Agrega a cada tarea con campaña vinculada (q_*) lo que esas campañas dieron con las reglas de la
    cifra global de QNT (resultados_marcador, validado contra el Inicio: contacto = cada contacto del día a
    la campaña que llamó al cliente por última vez antes de la gestión; nuevos localizados; acuerdos del
    comité con su valor = cuota 1; clientes con recaudo = primer pago del mes; recaudo de reporteMes).
    por_campana = resultados_marcador.obtener_resultados(...)["por_campana"] de los mismos 14 días."""
    for tid, cs in cargas(client, hoy).items():
        ids = {str(c["campana_id"]) for c in cs}
        filas = [por_campana[i] for i in ids if i in por_campana]
        if not filas and not (ev.get(tid) or {}).get("c_registros"):
            continue   # sin resultados ni registros en el marcador todavía
        t = ev.setdefault(tid, {"por_estrategia": []})
        for k in ("contactos", "recontactos", "nuevos", "acuerdos", "valor_acuerdos", "clientes_recaudo", "recaudo"):
            t["q_" + k] = sum(f.get(k) or 0 for f in filas)
    return ev


def tablero_estrategias(ev: dict) -> dict:
    """Banco que itera: suma la evaluación por etapa × estrategia (tareas de los últimos
    DIAS_EVALUACION días con clientes etiquetados) y le pone su veredicto contra la principal
    (ciclo.veredictos)."""
    suma = {}
    for tid, t in (ev or {}).items():
        for f in t.get("por_estrategia", []):
            k = (f["etapa"], f["estrategia"])
            x = suma.setdefault(k, {"etapa": k[0], "estrategia": k[1], "tareas": set(), "clientes": 0,
                                    "marcados": 0, "contactados": 0, "acuerdos": 0})
            x["tareas"].add(tid)
            for c in ("clientes", "marcados", "contactados", "acuerdos"):
                x[c] += f[c]
    return ci.veredictos([{**x, "tareas": len(x["tareas"])} for x in suma.values()])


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
        filas_t.append({"origen": "propuesta", "motivo": "", "pedido": "", **n, "id": tid, "creada": ahora, "etapas": ",".join(n["etapas"]), "registros": len(df),
                        "estado": "aprobada", "cancelada": None, "cancelada_por": None})
        partes.append(df.astype(str).assign(tarea_id=tid, fecha_envio=n["fecha_envio"], franja=n["franja"],
                                            archivo=n["archivo"], orden=range(1, len(df) + 1)))
    if not filas_t:
        return []
    # Las dos cargas van juntas (cada una tarda 3–7 s). Si la de clientes falla y la de tareas no,
    # se borran esas tareas: no puede quedar una tarea sin base (la base sola no se ve).
    def cargar(nombre, df, esquema):
        cfg = bigquery.LoadJobConfig(schema=esquema, write_disposition="WRITE_APPEND")
        return client.load_table_from_dataframe(df, tabla(nombre), job_config=cfg)
    j_cli = cargar("Clientes", pd.concat(partes, ignore_index=True)[[f.name for f in ESQUEMA_CLIENTES]], ESQUEMA_CLIENTES)
    j_tar = cargar("Tareas", pd.DataFrame(filas_t)[[f.name for f in ESQUEMA_TAREAS]], ESQUEMA_TAREAS)
    try:
        j_cli.result()
    except Exception:
        try:
            j_tar.result()
            _consulta(client, f"DELETE FROM `{tabla('Tareas')}` WHERE id IN UNNEST(@ids)",
                      [bigquery.ArrayQueryParameter("ids", "STRING", [f["id"] for f in filas_t])])
        except Exception:
            pass
        raise
    j_tar.result()
    _olvidar()
    return [_fila_tarea(f) for f in filas_t]


def guardar_sin_aprobar(client, filas: list) -> list:
    """Nueva tarea guardada sin aprobar: una fila por operación con estado guardada y el formulario
    en pedido (JSON); no se arma base. filas = [dict con propuesta_id, fecha_envio (date), franja,
    usuario, nombre, archivo, grupo, etapas (lista), estrategia, canal, telefono, registros, motivo,
    pedido (dict)]."""
    asegurar(client)
    ahora = _ahora()
    filas_t = [{**f, "id": uuid.uuid4().hex, "creada": ahora, "etapas": ",".join(f["etapas"]), "origen": "manual",
                "pedido": json.dumps(f["pedido"], ensure_ascii=False), "estado": "guardada",
                "cancelada": None, "cancelada_por": None} for f in filas]
    if filas_t:
        _cargar(client, "Tareas", pd.DataFrame(filas_t)[[f.name for f in ESQUEMA_TAREAS]], ESQUEMA_TAREAS)
        _olvidar()
    return [_fila_tarea(f) for f in filas_t]


def guardadas(client, hoy: date, refrescar=False) -> list:
    """Nuevas tareas guardadas sin aprobar con envío de hoy en adelante (pedido ya como dict)."""
    out = []
    for t in tareas(client, hoy - timedelta(days=ci.DIAS_TAREA_ABIERTA), refrescar):   # la misma lectura de abiertas
        if t["estado"] == "guardada" and t["fecha_envio"] >= hoy.isoformat():
            try:
                t = {**t, "pedido": json.loads(t.get("pedido") or "{}")}
            except (TypeError, ValueError):
                continue
            out.append(t)
    return out


def marcar_usadas(client, ids: list):
    """Las guardadas que ya se aprobaron (su tarea aprobada es otra fila) dejan de salir."""
    if not ids:
        return
    _consulta(client, f"UPDATE `{tabla('Tareas')}` SET estado = 'usada' WHERE id IN UNNEST(@ids) AND estado = 'guardada'",
              [bigquery.ArrayQueryParameter("ids", "STRING", list(ids))])
    _olvidar()


def cancelar(client, tarea_id: str, usuario: str) -> bool:
    """Cancela una tarea aprobada o descarta una guardada sin aprobar."""
    asegurar(client)
    sql = f"""UPDATE `{tabla('Tareas')}` SET estado = 'cancelada', cancelada = @ahora, cancelada_por = @usuario
WHERE id = @id AND estado IN ('aprobada', 'guardada')"""
    job = client.query(sql, job_config=bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter("id", "STRING", tarea_id),
        bigquery.ScalarQueryParameter("ahora", "DATETIME", _ahora()),
        bigquery.ScalarQueryParameter("usuario", "STRING", usuario or "")]))
    job.result()
    _olvidar()
    return bool(job.num_dml_affected_rows)


# ─── Cargas: qué campaña de EstaQ es de qué tarea ────────────────────────────

DIAS_CARGA = 3     # una campaña se compara con las tareas con envío de hoy a 3 días


def _clientes_por_cargar(client, hoy: date) -> dict:
    """{(fecha_envio ISO, tarea_id): set(Contacto__c)} de las tareas aprobadas con envío de hoy a
    DIAS_CARGA días (memoria 5 min: el job lo llama cada vez que lee una campaña)."""
    def leer():
        asegurar(client)
        sql = f"""SELECT c.tarea_id, CAST(t.fecha_envio AS STRING) AS fe, IFNULL(t.franja, 'AM') AS fr, c.Contacto__c
FROM `{tabla('Clientes')}` c JOIN `{tabla('Tareas')}` t ON t.id = c.tarea_id
WHERE t.estado = 'aprobada' AND t.fecha_envio BETWEEN @hoy AND DATE_ADD(@hoy, INTERVAL {DIAS_CARGA} DAY)
  AND c.fecha_envio BETWEEN @hoy AND DATE_ADD(@hoy, INTERVAL {DIAS_CARGA} DAY) AND IFNULL(t.canal, '') != 'SMS'"""
        out = {}
        for r in _consulta(client, sql, [bigquery.ScalarQueryParameter("hoy", "DATE", hoy)]):
            out.setdefault((r["fe"], r["tarea_id"], r["fr"]), set()).add(r["Contacto__c"])
        return out
    with _lock:
        hit = _memoria.get(("por_cargar", hoy.isoformat()))
    if hit and time.time() - hit[0] < 300:
        return hit[1]
    valor = leer()
    with _lock:
        _memoria[("por_cargar", hoy.isoformat())] = (time.time(), valor)
    return valor


def tarea_de_campana(por_tarea: dict, clientes, preferidas=()) -> tuple:
    """(tarea_id, clientes en común) de la tarea con la que la campaña comparte más clientes, si
    son más de la mitad de la campaña; si no, (None, 0). En empate gana una de 'preferidas' (la
    franja de la hora de carga). Sin BigQuery."""
    base = {str(c).strip() for c in clientes if str(c or "").strip()}
    if not base:
        return None, 0
    mejor, n = None, 0
    for tid, clis in por_tarea.items():
        k = len(base & clis)
        if k > n or (k == n and k and tid in preferidas and mejor not in preferidas):
            mejor, n = tid, k
    return (mejor, n) if n * 2 > len(base) else (None, 0)


MARGEN_SIN_DUDA = 0.10   # cuánto debe parecerse más a una tarea que a la siguiente para no dudar


def franja_del_nombre(nombre: str) -> str:
    """AM o PM si el nombre de la campaña lo dice como palabra; si no, ''."""
    m = re.search(r"\b(AM|PM)\b", (nombre or "").upper())
    return m.group(1) if m else ""


def tarea_sin_duda(por_tarea: dict, clientes, nombre: str = "") -> str:
    """Tarea de una campaña que no se cargó con «Cargar», solo si no hay duda; si no, ''. Para el
    correo es mejor no poner descripción que poner la de otra tarea (validado 05/11/2026):
    - La campaña y la tarea se cubren más de la mitad entre sí: una campaña pequeña hecha aparte cae
      casi entera dentro de una tarea grande sin ser esa tarea.
    - AM y PM de una operación comparten hasta 99-100 % de los clientes (la PM sale de los no
      contactados de la AM), así que manda la franja del nombre: una que no coincida queda fuera.
    - Si aún quedan varias, gana la más parecida (en común ÷ unión) con MARGEN_SIN_DUDA de ventaja.
    por_tarea = {tarea_id: (franja, set de clientes)}. Sin BigQuery."""
    base = {str(c).strip() for c in clientes if str(c or "").strip()}
    franja = franja_del_nombre(nombre)
    candidatas = []
    for tid, (fr, clis) in por_tarea.items():
        k = len(base & clis)
        if base and k * 2 > len(base) and k * 2 > len(clis) and (not franja or fr == franja):
            candidatas.append((k / len(base | clis), tid))
    candidatas.sort(reverse=True)
    if not candidatas or (len(candidatas) > 1 and candidatas[0][0] - candidatas[1][0] < MARGEN_SIN_DUDA):
        return ""
    return candidatas[0][1]


def tarea_para_correo(client, hoy: date, clientes, dia: date = None, tarea_id: str = None, nombre: str = ""):
    """Tarea aprobada que describe una campaña recién cargada, o None.
    tarea_id = la del botón «Cargar»: vale si de verdad se subieron sus clientes (más de la mitad de
    la campaña; en esa pantalla se puede cambiar el Excel) y el nombre no dice otra franja. Sin ella
    (o si no cuadra), por los clientes frente a las tareas del día de la campaña, si no hay duda."""
    clientes = list(clientes or [])
    if tarea_id:
        t = tarea(client, str(tarea_id))
        if t and t["estado"] == "aprobada" and franja_del_nombre(nombre) in ("", t["franja"]):
            de_tarea = {str(f[0]).strip() for f in filas(client, t)}
            if tarea_de_campana({t["id"]: de_tarea}, clientes)[0]:
                return t
    dia = (dia or hoy).isoformat()
    tid = tarea_sin_duda({t: (fr, c) for (fe, t, fr), c in _clientes_por_cargar(client, hoy).items() if fe == dia},
                         clientes, nombre)
    t = tarea(client, tid) if tid else None
    return t if t and t["estado"] == "aprobada" else None


def registrar_carga(client, hoy: date, campana_id, nombre: str, cargado_por: str, origen: str, clientes,
                    dia: date = None) -> str:
    """Si la campaña (lista de Contacto__c que se subió a EstaQ, que empieza a marcar el 'dia') es de
    una tarea aprobada con envío ese día, la anota en Omnic_Ciclo_Cargas (una vez por tarea ×
    campaña). Solo se compara con las tareas de ese día: sin el bloqueo de 7 días, la tarea de
    mañana comparte clientes con lo que se cargó hoy. Devuelve el id de la tarea o ''."""
    clientes = list(clientes or [])
    dia = (dia or hoy).isoformat()
    franja = "PM" if dia == hoy.isoformat() and _ahora().time() >= ci.HORA_TARDE else "AM"
    del_dia = {(tid, fr): clis for (fe, tid, fr), clis in _clientes_por_cargar(client, hoy).items() if fe == dia}
    tid, n = tarea_de_campana({t: c for (t, _), c in del_dia.items()}, clientes,
                              {t for (t, fr) in del_dia if fr == franja})
    if not tid:
        return ""
    # Una campaña es de UNA sola tarea: si ya quedó registrada (al cargarla desde Omnic, por su ID o
    # por otra copia de Omnic), no se le pega a otra (la PM sale de la AM y comparte sus clientes).
    if str(campana_id) in {c["campana_id"] for cs in cargas(client, hoy, refrescar=True).values() for c in cs}:
        return tid
    df = pd.DataFrame([{"tarea_id": tid, "campana_id": str(campana_id), "nombre": (nombre or "")[:200],
                        "cargado_por": cargado_por or "", "origen": origen, "cuando": _ahora(),
                        "clientes": n, "total": len({c for c in clientes if c})}])
    asegurar(client)
    _cargar(client, "Cargas", df, ESQUEMA_CARGAS)
    with _lock:
        _memoria.pop(("cargas", hoy.isoformat()), None)
    return tid


def vincular(client, hoy: date, t: dict, campana_id: str, usuario: str, registros=None) -> dict:
    """Analítica dice en qué campaña de EstaQ cargó la tarea t. registros = la base completa de esa
    campaña leída de EstaQ (EstaqClient.registros_campana; None si no se pudo leer): se guarda
    cuántos de sus clientes son de la tarea (clientes) y cuántos tiene en total (total). Reemplaza
    el vínculo anterior de la misma tarea × campaña. Desde ahí la evaluación sigue esa campaña por
    su ID en Campanas_Marcador."""
    campana_id = str(campana_id)
    clientes = total = None
    if registros is not None:
        clis = {(r.get("Info 1") or "").strip() for r in registros} - {""}
        de_tarea = {str(f[0]).strip() for f in filas(client, t)}
        total, clientes = len(clis), len(clis & de_tarea)
    asegurar(client)
    desvincular(client, hoy, t["id"], campana_id, olvidar=False)
    fila = {"tarea_id": t["id"], "campana_id": campana_id, "nombre": "", "cargado_por": usuario or "",
            "origen": "ID", "cuando": _ahora(), "clientes": clientes, "total": total}
    _cargar(client, "Cargas", pd.DataFrame([fila]).astype({"clientes": "Int64", "total": "Int64"}), ESQUEMA_CARGAS)
    _olvidar_cargas(hoy)
    return {**fila, "cuando": fila["cuando"].strftime("%Y-%m-%d %H:%M")}


def desvincular(client, hoy: date, tarea_id: str, campana_id: str, olvidar: bool = True):
    asegurar(client)
    _consulta(client, f"DELETE FROM `{tabla('Cargas')}` WHERE tarea_id = @t AND campana_id = @c",
              [bigquery.ScalarQueryParameter("t", "STRING", tarea_id),
               bigquery.ScalarQueryParameter("c", "STRING", str(campana_id))])
    if olvidar:
        _olvidar_cargas(hoy)


def _olvidar_cargas(hoy: date):
    with _lock:
        _memoria.pop(("cargas", hoy.isoformat()), None)


def cargas(client, hoy: date, refrescar=False) -> dict:
    """{tarea_id: [{campana_id, nombre, cargado_por, origen, cuando, clientes, total}]} de las
    campañas reconocidas en los últimos 14 días (memoria 30 s)."""
    def leer():
        asegurar(client)
        sql = f"""SELECT * FROM `{tabla('Cargas')}` WHERE DATE(cuando) >= @desde ORDER BY cuando"""
        out = {}
        for r in _consulta(client, sql, [bigquery.ScalarQueryParameter("desde", "DATE", hoy - timedelta(days=DIAS_EVALUACION))]):
            d = dict(r)
            d["cuando"] = d["cuando"].strftime("%Y-%m-%d %H:%M") if d.get("cuando") else ""
            out.setdefault(d.pop("tarea_id"), []).append(d)
        return out
    return _memo(("cargas", hoy.isoformat()), leer, refrescar)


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


def guardar_puntajes(client, hoy: date, df: pd.DataFrame) -> int:
    """Reemplaza Omnic_Ciclo_Puntajes con los de hoy (df: Contacto__c, p, p_crudo opcional) y la marca con
    la fecha; además deja los de hoy en Omnic_Ciclo_Puntajes_Hist (solo su partición: si se vuelve a
    puntuar el mismo día, se reemplaza). Si el histórico falla, el Ciclo igual tiene sus puntajes."""
    t = tabla("Puntajes")
    datos = pd.DataFrame({"Contacto__c": df["Contacto__c"].astype(str), "p": df["p"].astype(float), "fecha": hoy})
    try:
        hist = datos[["fecha", "Contacto__c", "p"]].assign(
            p_crudo=(df["p_crudo"] if "p_crudo" in df else df["p"]).astype(float).to_numpy())
        cfg_h = bigquery.LoadJobConfig(schema=ESQUEMA_PUNTAJES_HIST, write_disposition="WRITE_TRUNCATE",
                                       time_partitioning=bigquery.TimePartitioning(field="fecha"),
                                       clustering_fields=["Contacto__c"])
        client.load_table_from_dataframe(hist, f"{tabla('Puntajes_Hist')}${hoy:%Y%m%d}", job_config=cfg_h).result()
    except Exception:
        import logging
        logging.getLogger(__name__).exception("Ciclo: no se pudo guardar el histórico de puntajes")
    cfg = bigquery.LoadJobConfig(schema=ESQUEMA_PUNTAJES, write_disposition="WRITE_TRUNCATE",
                                 clustering_fields=["Contacto__c"])
    client.load_table_from_dataframe(datos, t, job_config=cfg).result()
    obj = client.get_table(t)
    obj.description = MARCA_PUNTAJES + hoy.isoformat()
    client.update_table(obj, ["description"])
    _puntajes_listos.clear()
    return len(datos)


def tabla_puntajes(client, hoy: date) -> str:
    """Omnic_Ciclo_Puntajes si ya tiene los puntajes de hoy (solo metadatos, gratis, guardado 60 s);
    si no, "" y el Ciclo arma en su orden de siempre."""
    g = _puntajes_listos.get(hoy)
    if g and time.time() - g[0] < 60:
        return g[1]
    try:
        obj = client.get_table(tabla("Puntajes"))
        ok = (obj.description or "") == MARCA_PUNTAJES + hoy.isoformat() and (obj.num_rows or 0) > 0
    except Exception:
        ok = False
    _puntajes_listos[hoy] = (time.time(), tabla("Puntajes") if ok else "")
    return _puntajes_listos[hoy][1]


# ─── Reparto de las bases por valor (ciclo.cupos_por_valor) ──────────────────────────────────────

def _archivo_sql(col_op: str) -> str:
    """archivo del Ciclo (= ciclo._sql_base): el grupo, o el operador si es satélite."""
    g = ci._sql_grupo(col_op)
    return f"IF(({g}) = 'SATELITES', UPPER(TRIM({col_op})), ({g}))"


def curvas_valor(client, tabla_p: str) -> dict:
    """{archivo: [(p, n)]}: cuántos clientes puntuados hoy (Omnic_Ciclo_Puntajes) tiene cada archivo con
    puntaje ≈ p (40 escalones por cada factor 10 de p)."""
    sql = f"""
WITH i AS (
  SELECT Contacto__c AS cli, {_archivo_sql('Operado_Por__c')} AS archivo FROM `{ci.TABLA_INTRADIA}`
  WHERE Contacto__c IN (SELECT Contacto__c FROM `{tabla_p}`)
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
)
SELECT i.archivo, CAST(FLOOR(40 * LOG10(GREATEST(p.p, 1e-6))) AS INT64) AS escalon, COUNT(*) AS n, AVG(p.p) AS p
FROM `{tabla_p}` p JOIN i ON i.cli = p.Contacto__c
WHERE i.archivo != 'OTROS' AND NOT {ci.sql_fuera_modelo('i.archivo')} GROUP BY 1, 2"""
    out = {}
    for r in client.query(sql).result():
        out.setdefault(r["archivo"], []).append((float(r["p"]), int(r["n"])))
    return {a: sorted(v, key=lambda x: -x[0]) for a, v in out.items()}


DIAS_CAPACIDAD = 14   # días (corridos) que se miran para saber cuánto marca cada operación en un día


def capacidad_marcado(client, hoy: date) -> dict:
    """{archivo: clientes que marca en predictivo un día hábil normal} (mediana de los días de lunes a
    viernes de los últimos DIAS_CAPACIDAD días, todas las campañas predictivas, también las de
    Comercial). Es lo que sus asesores alcanzan a marcar: una base más grande no se termina."""
    import modelo_contacto as mc
    sql = f"""
WITH m AS (
  SELECT Fecha AS dia, TRIM(Info1) AS cli FROM `{ci.TABLA_MARCADOR}`
  WHERE Fecha BETWEEN DATE_SUB(@hoy, INTERVAL {DIAS_CAPACIDAD} DAY) AND DATE_SUB(@hoy, INTERVAL 1 DAY)
    AND EXTRACT(DAYOFWEEK FROM Fecha) BETWEEN 2 AND 6
    AND STARTS_WITH(IFNULL(Tipo, ''), 'Predictivo') AND IFNULL(TRIM(Info1), '') != '' AND {mc._MARCADO}
),
i AS (
  SELECT Contacto__c AS cli, {_archivo_sql('Operado_Por__c')} AS archivo FROM `{ci.TABLA_INTRADIA}`
  WHERE Contacto__c IN (SELECT cli FROM m)
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
),
d AS (SELECT m.dia, i.archivo, COUNT(DISTINCT m.cli) AS marcados FROM m JOIN i USING (cli) GROUP BY 1, 2)
SELECT archivo, CAST(APPROX_QUANTILES(marcados, 2)[OFFSET(1)] AS INT64) AS marcados, COUNT(*) AS dias
FROM d GROUP BY 1 HAVING dias >= 3"""
    cfg = bigquery.QueryJobConfig(query_parameters=[bigquery.ScalarQueryParameter("hoy", "DATE", hoy)])
    return {r["archivo"]: int(r["marcados"]) for r in client.query(sql, job_config=cfg).result()}


def guardar_excluidos(client, nombre: str, valores) -> str:
    """Reemplaza Temporal.Omnic_Ciclo_<nombre> (una columna valor: Contacto__c o teléfono de 10
    dígitos) para el excluir de ciclo.armar. Devuelve la tabla, o "" si no hay valores."""
    valores = sorted({str(v).strip() for v in valores or () if str(v or "").strip()})
    if not valores:
        return ""
    t = tabla(nombre)
    cfg = bigquery.LoadJobConfig(schema=[T("valor", "STRING", "REQUIRED")], write_disposition="WRITE_TRUNCATE")
    client.load_table_from_dataframe(pd.DataFrame({"valor": valores}), t, job_config=cfg).result()
    return t


def subir_lista(client, ids: list, usuario: str, archivo: str) -> str:
    """Sube los clientes de un Excel de Nueva tarea a Omnic_Ciclo_Listas y devuelve su lista_id."""
    asegurar(client)
    lista = uuid.uuid4().hex
    ahora = _ahora()
    df = pd.DataFrame({"lista_id": lista, "Contacto__c": list(ids), "subida": ahora,
                       "usuario": usuario or "", "archivo": (archivo or "")[:200]})
    _cargar(client, "Listas", df, ESQUEMA_LISTAS)
    return lista
