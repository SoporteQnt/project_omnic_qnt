"""
parrilla_bq.py — tablas de BigQuery de la parrilla de mensajería (jcdelgadillo 18/12/2026).

  Mensajeria.Omnic_Parrilla       una fila por versión de cada línea (vale la última por linea_id)
  Mensajeria.Omnic_Parrilla_Base  clientes de cada línea (envío y control; vale la última versión)

En la copia de prueba (WOLKVOX_COPIA_PRUEBA=1) se lee y escribe en las mismas tablas con
«_Prueba» al final. Solo se agregan filas (cargas por load job, gratis): nunca DELETE ni
TRUNCATE. La skill /mensajeria escribe aquí con las mismas funciones (prueba=True para _Prueba).

Las consultas de En vivo y Resultados también están aquí (solo lectura). El cliente de BigQuery
llega como parámetro.
"""

import json
import uuid
from datetime import date, datetime, timedelta, timezone

from google.cloud import bigquery

import parrilla_omnic as po

P = "capable-arbor-209819"
DATASET = "Mensajeria"
TABLA_LINEAS = "Omnic_Parrilla"
TABLA_BASE = "Omnic_Parrilla_Base"
TABLA_BITACORA = "Omnic_Parrilla_Bitacora"
TABLA_SMSLOG = f"{P}.Temporal.SmsLog"
TABLA_INFOBIP = f"{P}.Temporal.SmsInfobip"
TABLA_SMS = f"{P}.Mensajeria.Mensajeria_SMS"
TABLA_GESTIONES = f"{P}.SalesForce.Gestion_Oportunidad__c"
TABLA_PAGOS = f"{P}.SalesForce.Registro_Pago__c"
INBOUND_SKILL, INBOUND_OPCION = "9057", "1"   # como positivos_sms.py


def _prueba(prueba=None) -> bool:
    if prueba is not None:
        return bool(prueba)
    from modo_prueba import es_copia_prueba
    return es_copia_prueba()


def tabla(nombre: str, prueba=None) -> str:
    return f"{P}.{DATASET}.{nombre}{'_Prueba' if _prueba(prueba) else ''}"


def _esquema(campos):
    return [bigquery.SchemaField(n, t, description=d) for n, t, d in campos]


def asegurar_tablas(client, prueba=None):
    """Crea las dos tablas si no existen (partidas por fecha)."""
    for nombre, campos, cluster in ((TABLA_LINEAS, po.ESQUEMA_LINEAS, ["linea_id"]),
                                    (TABLA_BASE, po.ESQUEMA_BASE, ["linea_id", "grupo"]),
                                    (TABLA_BITACORA, po.ESQUEMA_BITACORA, ["linea_id"])):
        t = bigquery.Table(tabla(nombre, prueba), schema=_esquema(campos))
        t.time_partitioning = bigquery.TimePartitioning(field="fecha")
        t.clustering_fields = cluster
        client.create_table(t, exists_ok=True)


def _cargar(client, destino, filas, campos):
    """Agrega filas con un load job (sin streaming: se pueden leer y no cuesta)."""
    if not filas:
        return 0
    cfg = bigquery.LoadJobConfig(schema=_esquema(campos), write_disposition="WRITE_APPEND",
                                 source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON,
                                 schema_update_options=[bigquery.SchemaUpdateOption.ALLOW_FIELD_ADDITION])
    client.load_table_from_json(filas, destino, job_config=cfg).result(timeout=600)
    return len(filas)


def _ahora_utc():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")


# ══════════════════════════════════════════════════════════════════════
# LÍNEAS
# ══════════════════════════════════════════════════════════════════════

def guardar_lineas(client, lineas: list, prueba=None) -> int:
    """Escribe una versión nueva de cada línea (dicts de parrilla_omnic.normalizar_linea)."""
    asegurar_tablas(client, prueba)
    nombres = [n for n, _, _ in po.ESQUEMA_LINEAS]
    ahora = _ahora_utc()
    filas = [{**{n: l.get(n) for n in nombres}, "creado_en": ahora} for l in lineas]
    return _cargar(client, tabla(TABLA_LINEAS, prueba), filas, po.ESQUEMA_LINEAS)


def guardar_bitacora(client, registros: list, prueba=None) -> int:
    """Agrega registros a la bitácora (parrilla_omnic.registro_bitacora). Corregir o anular = misma registro_id."""
    asegurar_tablas(client, prueba)
    nombres = [n for n, _, _ in po.ESQUEMA_BITACORA]
    ahora = _ahora_utc()
    filas = [{**{n: r.get(n) for n in nombres}, "creado_en": ahora} for r in registros]
    return _cargar(client, tabla(TABLA_BITACORA, prueba), filas, po.ESQUEMA_BITACORA)


def leer_bitacora(client, desde: date, hasta: date = None, prueba=None) -> list:
    """Registros vigentes (última versión, sin anulados) entre desde y hasta, por hora."""
    hasta = hasta or desde
    sql = f"""
SELECT * FROM `{tabla(TABLA_BITACORA, prueba)}`
WHERE fecha BETWEEN @desde AND @hasta
QUALIFY ROW_NUMBER() OVER (PARTITION BY registro_id ORDER BY creado_en DESC) = 1
ORDER BY cargado_en"""
    cfg = bigquery.QueryJobConfig(query_parameters=[bigquery.ScalarQueryParameter("desde", "DATE", desde),
                                                    bigquery.ScalarQueryParameter("hasta", "DATE", hasta)])
    try:
        filas = [dict(r) for r in client.query(sql, job_config=cfg).result()]
    except Exception as exc:
        if "Not found" in str(exc):
            return []
        raise
    for f in filas:
        f["fecha"] = f["fecha"].isoformat() if f.get("fecha") else ""
        f["cargado_en"] = f["cargado_en"].isoformat() if f.get("cargado_en") else ""
        f["creado_en"] = f["creado_en"].isoformat() if f.get("creado_en") else ""
    return [f for f in filas if f.get("estado") != "anulada"]


def leer_lineas(client, desde: date, hasta: date = None, prueba=None, con_anuladas=False) -> list:
    """Última versión de cada línea con fecha entre desde y hasta."""
    hasta = hasta or desde
    sql = f"""
SELECT * FROM `{tabla(TABLA_LINEAS, prueba)}`
WHERE fecha BETWEEN @desde AND @hasta
QUALIFY ROW_NUMBER() OVER (PARTITION BY linea_id ORDER BY creado_en DESC) = 1
ORDER BY fecha, tipo, familia, campana"""
    cfg = bigquery.QueryJobConfig(query_parameters=[bigquery.ScalarQueryParameter("desde", "DATE", desde),
                                                    bigquery.ScalarQueryParameter("hasta", "DATE", hasta)])
    try:
        filas = [dict(r) for r in client.query(sql, job_config=cfg).result()]
    except Exception as exc:
        if "Not found" in str(exc):
            return []
        raise
    for f in filas:
        f["fecha"] = f["fecha"].isoformat() if f.get("fecha") else ""
        f["creado_en"] = f["creado_en"].isoformat() if f.get("creado_en") else ""
        if f.get("aprobado_en"):
            f["aprobado_en"] = f["aprobado_en"].isoformat()
    return [f for f in filas if con_anuladas or f.get("estado") not in po.ESTADOS_FUERA]


def leer_linea(client, linea_id: str, prueba=None) -> dict:
    try:
        fecha = datetime.strptime(linea_id[:8], "%Y%m%d").date()
    except ValueError:
        return {}
    return next((l for l in leer_lineas(client, fecha, prueba=prueba, con_anuladas=True)
                 if l["linea_id"] == linea_id), {})


def ids_del_mes(client, fecha: date, prueba=None) -> dict:
    """{id_mensaje: texto} de las líneas del mes: un ID se usa para un solo texto en el mes."""
    ini = fecha.replace(day=1)
    fin = (ini + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    return {l["id_mensaje"]: l["texto"] for l in leer_lineas(client, ini, fin, prueba) if l.get("id_mensaje")}


def buscar_mensajes(client, palabras: list, desde: date, prueba=None, limite: int = 40) -> list:
    """
    Textos ya usados en la parrilla desde `desde` que contienen TODAS las palabras (sin tildes ni mayúsculas), uno por
    texto: su último ID, CTA, familia, presentación, link, cuántas veces y cuándo se usó por última vez. Para el buscador
    de Subir apoyo (18/12/2026): Comercial reutiliza un mensaje aprobado en vez de escribirlo.
    """
    norm = "UPPER(REGEXP_REPLACE(NORMALIZE(IFNULL(texto, ''), NFD), r'\\pM', ''))"
    condiciones = " AND ".join(f"STRPOS({norm}, @p{i}) > 0" for i in range(len(palabras))) or "TRUE"
    sql = f"""
WITH l AS (
  SELECT * FROM `{tabla(TABLA_LINEAS, prueba)}` WHERE fecha >= @desde
  QUALIFY ROW_NUMBER() OVER (PARTITION BY linea_id ORDER BY creado_en DESC) = 1
)
SELECT texto, ARRAY_AGG(STRUCT(id_mensaje, cta, familia, presentacion, link, campana, fecha)
                        ORDER BY fecha DESC, creado_en DESC LIMIT 1)[OFFSET(0)] AS ultimo,
       COUNT(*) AS veces, MAX(fecha) AS ultima_fecha, STRING_AGG(DISTINCT familia, ', ') AS familias
FROM l
WHERE estado NOT IN ('anulada', 'rechazada') AND IFNULL(texto, '') != '' AND canal = 'SMS' AND {condiciones}
GROUP BY texto
ORDER BY ultima_fecha DESC, veces DESC
LIMIT {int(limite)}"""
    params = [bigquery.ScalarQueryParameter("desde", "DATE", desde)]
    params += [bigquery.ScalarQueryParameter(f"p{i}", "STRING", p) for i, p in enumerate(palabras)]
    try:
        filas = list(client.query(sql, job_config=bigquery.QueryJobConfig(query_parameters=params)).result(timeout=60))
    except Exception as exc:
        if "Not found" in str(exc):
            return []
        raise
    salida = []
    for r in filas:
        u = dict(r.ultimo)
        salida.append({"texto": r.texto, "id_mensaje": u.get("id_mensaje") or "", "cta": u.get("cta") or "",
                       "familia": u.get("familia") or "", "familias": r.familias or "",
                       "presentacion": u.get("presentacion") or "", "link": u.get("link") or "",
                       "campana": u.get("campana") or "", "veces": r.veces,
                       "ultima_fecha": r.ultima_fecha.isoformat() if r.ultima_fecha else ""})
    return salida


# ══════════════════════════════════════════════════════════════════════
# BASE
# ══════════════════════════════════════════════════════════════════════

def guardar_base(client, linea: dict, filas: list, usuario: str, prueba=None) -> dict:
    """
    Sube la base de una línea (filas de parrilla_omnic.filas_base, con grupo envio/control).
    Reemplaza la anterior de esa línea: se lee solo la última versión. Devuelve los conteos.
    """
    asegurar_tablas(client, prueba)
    version = uuid.uuid4().hex[:12]
    ahora = _ahora_utc()
    salida = [{"fecha": linea["fecha"], "linea_id": linea["linea_id"], "version": version,
               "grupo": f["grupo"], "contacto": f.get("contacto") or "", "celular": f.get("celular") or "",
               "correo": f.get("correo") or "", "datos": json.dumps(f.get("datos") or {}, ensure_ascii=False),
               "subido_por": usuario or "", "subido_en": ahora} for f in filas]
    _cargar(client, tabla(TABLA_BASE, prueba), salida, po.ESQUEMA_BASE)
    return {"version": version, "envio": sum(1 for f in filas if f["grupo"] == "envio"),
            "control": sum(1 for f in filas if f["grupo"] == "control")}


def leer_base(client, linea: dict, grupo: str = "envio", prueba=None) -> list:
    """Filas (dict de datos + contacto/celular) de la última versión de la base de una línea."""
    sql = f"""
SELECT contacto, celular, correo, datos FROM `{tabla(TABLA_BASE, prueba)}`
WHERE fecha = @fecha AND linea_id = @linea AND grupo = @grupo
QUALIFY version = FIRST_VALUE(version) OVER (PARTITION BY linea_id ORDER BY subido_en DESC)"""
    cfg = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter("fecha", "DATE", po.fecha_de(linea["fecha"])),
        bigquery.ScalarQueryParameter("linea", "STRING", linea["linea_id"]),
        bigquery.ScalarQueryParameter("grupo", "STRING", grupo)])
    try:
        filas = []
        for r in client.query(sql, job_config=cfg).result():
            datos = json.loads(r.datos or "{}")
            datos.setdefault("Id Cliente", r.contacto)
            datos.setdefault("Celular", r.celular)
            filas.append(datos)
        return filas
    except Exception as exc:
        if "Not found" in str(exc):
            return []
        raise


# ══════════════════════════════════════════════════════════════════════
# EN VIVO (un día)
# ══════════════════════════════════════════════════════════════════════

def _sql_lineas_base(prueba):
    return f"""
lin AS (
  SELECT linea_id, fecha, campana, id_mensaje, cta, texto
  FROM `{tabla(TABLA_LINEAS, prueba)}`
  WHERE fecha = @dia
  QUALIFY ROW_NUMBER() OVER (PARTITION BY linea_id ORDER BY creado_en DESC) = 1 AND estado NOT IN ('anulada', 'rechazada', 'por_aprobar')
),
base AS (
  SELECT linea_id, grupo, contacto, celular FROM `{tabla(TABLA_BASE, prueba)}`
  WHERE fecha = @dia
  QUALIFY version = FIRST_VALUE(version) OVER (PARTITION BY linea_id ORDER BY subido_en DESC)
)"""


def en_vivo(client, dia: date, fragmentos: dict, prueba=None) -> list:
    """
    Una fila por línea del día: SMS que salieron desde Omnic (SmsLog → Infobip por message_id),
    SMS que salieron por fuera de Omnic (Infobip, reconocidos por el pedazo fijo del texto y, si la
    línea tiene base, por el celular), entregados, fallidos y respuestas del día (llamada al
    inbound, WhatsApp y pago) de los clientes a los que les llegó frente a los de control.
    `fragmentos` = {linea_id: patrón LIKE del texto} (parrilla_omnic.fragmento).
    """
    frags = [{"linea_id": k, "frag": v.upper()} for k, v in fragmentos.items() if v]
    sql = f"""
WITH {_sql_lineas_base(prueba)},
fr AS (SELECT f.linea_id, f.frag FROM UNNEST(@frag_lista) f),
inf AS (
  SELECT message_id, estado, SUBSTR(destino, -10) AS cel, sent_at, IFNULL(partes, 1) AS partes,
         UPPER(REGEXP_REPLACE(NORMALIZE(IFNULL(texto, ''), NFD), r'\\pM', '')) AS texto
  FROM `{TABLA_INFOBIP}`
  WHERE sent_at >= TIMESTAMP(@dia, 'America/Bogota') AND sent_at < TIMESTAMP(DATE_ADD(@dia, INTERVAL 1 DAY), 'America/Bogota')
),
omn AS (
  SELECT l.linea_id, s.message_id, SUBSTR(s.telefono, -10) AS cel
  FROM `{TABLA_SMSLOG}` s JOIN lin l ON UPPER(TRIM(s.campana)) = UPPER(TRIM(l.campana))
  WHERE DATE(s.fecha_envio, 'America/Bogota') = @dia AND IFNULL(s.message_id, '') != ''
),
bl AS (SELECT DISTINCT linea_id FROM base),
ext AS (
  SELECT DISTINCT fr.linea_id, i.message_id, i.cel
  FROM inf i JOIN fr ON i.texto LIKE fr.frag
  LEFT JOIN bl ON bl.linea_id = fr.linea_id
  LEFT JOIN base b ON b.linea_id = fr.linea_id AND b.celular = i.cel
  LEFT JOIN (SELECT DISTINCT message_id FROM omn) o ON o.message_id = i.message_id
  WHERE o.message_id IS NULL AND (bl.linea_id IS NULL OR b.celular IS NOT NULL)
),
sms AS (
  SELECT 'omnic' AS por, linea_id, message_id, cel FROM omn
  UNION ALL SELECT 'fuera', linea_id, message_id, cel FROM ext
),
est AS (
  SELECT s.linea_id,
         COUNTIF(s.por = 'omnic') AS por_omnic, COUNTIF(s.por = 'fuera') AS por_fuera,
         COUNTIF(i.estado = 'DELIVERED') AS entregados,
         COUNTIF(i.estado IN ('REJECTED', 'UNDELIVERABLE', 'EXPIRED')) AS fallidos,
         COUNTIF(i.estado IS NULL OR i.estado = 'PENDING') AS pendientes,
         SUM(IFNULL(i.partes, 1)) AS partes,
         FORMAT_TIMESTAMP('%H:%M', MIN(i.sent_at), 'America/Bogota') AS primera,
         FORMAT_TIMESTAMP('%H:%M', MAX(i.sent_at), 'America/Bogota') AS ultima,
         MIN(i.sent_at) AS desde_ts
  FROM sms s LEFT JOIN inf i USING (message_id)
  GROUP BY s.linea_id
),
llego AS (  -- clientes a los que les llegó (celular de la base) y los de control
  SELECT DISTINCT b.linea_id, 'env' AS g, b.contacto FROM base b
  JOIN sms s ON s.linea_id = b.linea_id AND s.cel = b.celular
  JOIN inf i ON i.message_id = s.message_id AND i.estado = 'DELIVERED'
  WHERE b.grupo = 'envio' AND b.contacto != ''
  UNION ALL
  SELECT DISTINCT b.linea_id, 'ctl', b.contacto FROM base b WHERE b.grupo = 'control' AND b.contacto != ''
),
cl AS (SELECT DISTINCT contacto FROM llego),
ev AS (
  SELECT DISTINCT q.contacto_c AS cli, 'inbound' AS tipo,
         TIMESTAMP(SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', CONCAT(q.fecha_llamada, ' ', q.hora_llamada)), 'America/Bogota') AS ts
  FROM `{P}.QNT_Comercial.inbound_qnt` q JOIN cl ON cl.contacto = q.contacto_c
  WHERE q.fecha_llamada = CAST(@dia AS STRING) AND q.skill = '{INBOUND_SKILL}' AND q.opcion = '{INBOUND_OPCION}'
  UNION ALL
  SELECT g.Contacto__c, 'whatsapp', g.Fecha_Gestion__c FROM `{TABLA_GESTIONES}` g JOIN cl ON cl.contacto = g.Contacto__c
  WHERE g.Fecha_Gestion__c >= TIMESTAMP(@dia, 'America/Bogota') AND g.Fecha_Gestion__c < TIMESTAMP(DATE_ADD(@dia, INTERVAL 1 DAY), 'America/Bogota')
    AND UPPER(g.Canal__c) = 'WHATSAPP INBOUND'
  UNION ALL
  SELECT p.cli, 'pago', TIMESTAMP(DATETIME(@dia, TIME '23:59:59'), 'America/Bogota') FROM (
    SELECT Contacto__c AS cli, Estado__c, IsDeleted, Valor_Pago__c FROM `{TABLA_PAGOS}`
    WHERE SUBSTR(Fecha_Pago__c, 1, 10) = CAST(@dia AS STRING)
    QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC) = 1) p
  JOIN cl ON cl.contacto = p.cli
  WHERE IFNULL(p.Estado__c, '') != 'ANULADO' AND NOT IFNULL(p.IsDeleted, FALSE) AND p.Valor_Pago__c > 0
),
resp AS (
  SELECT l.linea_id, l.g, l.contacto,
         LOGICAL_OR(e.tipo = 'inbound') AS inbound, LOGICAL_OR(e.tipo = 'whatsapp') AS whatsapp,
         LOGICAL_OR(e.tipo = 'pago') AS pago
  FROM llego l
  LEFT JOIN est ON est.linea_id = l.linea_id
  LEFT JOIN ev e ON e.cli = l.contacto AND (est.desde_ts IS NULL OR e.ts >= est.desde_ts OR e.tipo = 'pago')
  GROUP BY 1, 2, 3
),
rr AS (
  SELECT linea_id,
    COUNTIF(g = 'env') AS env_clientes, COUNTIF(g = 'env' AND inbound) AS env_inbound,
    COUNTIF(g = 'env' AND whatsapp) AS env_whatsapp, COUNTIF(g = 'env' AND pago) AS env_pago,
    COUNTIF(g = 'env' AND (inbound OR whatsapp OR pago)) AS env_alguna,
    COUNTIF(g = 'ctl') AS ctl_clientes, COUNTIF(g = 'ctl' AND inbound) AS ctl_inbound,
    COUNTIF(g = 'ctl' AND whatsapp) AS ctl_whatsapp, COUNTIF(g = 'ctl' AND pago) AS ctl_pago,
    COUNTIF(g = 'ctl' AND (inbound OR whatsapp OR pago)) AS ctl_alguna
  FROM resp GROUP BY 1
),
bc AS (SELECT linea_id, COUNTIF(grupo = 'envio') AS base_envio, COUNTIF(grupo = 'control') AS base_control FROM base GROUP BY 1)
SELECT l.linea_id, IFNULL(bc.base_envio, 0) AS base_envio, IFNULL(bc.base_control, 0) AS base_control,
       IFNULL(est.por_omnic, 0) AS por_omnic, IFNULL(est.por_fuera, 0) AS por_fuera,
       IFNULL(est.entregados, 0) AS entregados, IFNULL(est.fallidos, 0) AS fallidos,
       IFNULL(est.pendientes, 0) AS pendientes, IFNULL(est.partes, 0) AS partes, est.primera, est.ultima,
       rr.* EXCEPT (linea_id)
FROM lin l LEFT JOIN bc USING (linea_id) LEFT JOIN est USING (linea_id) LEFT JOIN rr USING (linea_id)"""
    cfg = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter("dia", "DATE", dia),
        bigquery.ArrayQueryParameter("frag_lista", "STRUCT", [
            bigquery.StructQueryParameter(None, bigquery.ScalarQueryParameter("linea_id", "STRING", f["linea_id"]),
                                          bigquery.ScalarQueryParameter("frag", "STRING", f["frag"])) for f in frags]
            or [bigquery.StructQueryParameter(None, bigquery.ScalarQueryParameter("linea_id", "STRING", ""),
                                              bigquery.ScalarQueryParameter("frag", "STRING", "\u0000"))])])
    return [dict(r) for r in client.query(sql, job_config=cfg).result()]


# ══════════════════════════════════════════════════════════════════════
# RESULTADOS (un periodo, por línea, contra el control)
# ══════════════════════════════════════════════════════════════════════

def resultados(client, desde: date, hasta: date, dias: int = 3, prueba=None) -> list:
    """
    Una fila por línea del periodo. Enviados = clientes a los que les llegó el SMS de la línea
    (los cargados desde Omnic por SmsLog + Infobip; los cargados en COCOM por su nombre de envío
    en Mensajeria.Mensajeria_SMS, que llega un día después). Control = el grupo de control de la
    base. Para los dos grupos se mira lo mismo: si el cliente llamó al inbound (9057 opción 1),
    escribió por WhatsApp o pagó entre el día del envío y `dias` días después; el clic solo
    existe para los enviados (Mensajeria_SMS).
    """
    sql = f"""
WITH lin AS (
  SELECT linea_id, fecha, campana, id_mensaje, cta FROM `{tabla(TABLA_LINEAS, prueba)}`
  WHERE fecha BETWEEN @desde AND @hasta
  QUALIFY ROW_NUMBER() OVER (PARTITION BY linea_id ORDER BY creado_en DESC) = 1 AND estado NOT IN ('anulada', 'rechazada', 'por_aprobar')
),
base AS (
  SELECT linea_id, fecha, grupo, contacto, celular FROM `{tabla(TABLA_BASE, prueba)}`
  WHERE fecha BETWEEN @desde AND @hasta
  QUALIFY version = FIRST_VALUE(version) OVER (PARTITION BY linea_id ORDER BY subido_en DESC)
),
omn AS (
  SELECT l.linea_id, SUBSTR(s.telefono, -10) AS cel, s.message_id
  FROM `{TABLA_SMSLOG}` s JOIN lin l ON UPPER(TRIM(s.campana)) = UPPER(TRIM(l.campana))
    AND DATE(s.fecha_envio, 'America/Bogota') = l.fecha
  WHERE DATE(s.fecha_envio, 'America/Bogota') BETWEEN @desde AND @hasta
),
env_omnic AS (
  SELECT DISTINCT o.linea_id, b.contacto AS cli, 0 AS clics
  FROM omn o
  JOIN `{TABLA_INFOBIP}` i ON i.message_id = o.message_id AND i.estado = 'DELIVERED'
    AND i.sent_at >= TIMESTAMP(@desde, 'America/Bogota') AND i.sent_at < TIMESTAMP(DATE_ADD(@hasta, INTERVAL 1 DAY), 'America/Bogota')
  JOIN base b ON b.linea_id = o.linea_id AND b.celular = o.cel AND b.grupo = 'envio'
  WHERE b.contacto != ''
),
env_cocom AS (
  SELECT l.linea_id, s.Contacto__c AS cli, MAX(CAST(IFNULL(s.Clicks, 0) AS INT64)) AS clics
  FROM `{TABLA_SMS}` s JOIN lin l
    ON s.Done_At = l.fecha   -- COCOM parte las cargas grandes en «APOYO 1 …», «APOYO 2 …»: cuentan para la misma línea
   AND REGEXP_REPLACE(UPPER(TRIM(s.Communication_Name)), r'^APOYO \\d+ ', 'APOYO ') = REGEXP_REPLACE(UPPER(TRIM(l.campana)), r'^APOYO \\d+ ', 'APOYO ')
  WHERE s.Done_At BETWEEN @desde AND @hasta AND s.Status = 'Delivered' AND IFNULL(s.Contacto__c, '') != ''
  GROUP BY 1, 2
),
grupos AS (
  SELECT linea_id, 'env' AS g, cli, MAX(clics) AS clics FROM (SELECT * FROM env_omnic UNION ALL SELECT * FROM env_cocom) GROUP BY 1, 2, 3
  UNION ALL
  SELECT DISTINCT linea_id, 'ctl', contacto, 0 FROM base WHERE grupo = 'control' AND contacto != ''
),
g2 AS (SELECT g.*, l.fecha FROM grupos g JOIN lin l USING (linea_id)),
cl AS (SELECT DISTINCT cli FROM grupos),
ev AS (
  SELECT DISTINCT q.contacto_c AS cli, 'inbound' AS tipo, SAFE_CAST(q.fecha_llamada AS DATE) AS dia, 0.0 AS valor
  FROM `{P}.QNT_Comercial.inbound_qnt` q JOIN cl ON cl.cli = q.contacto_c
  WHERE q.fecha_llamada BETWEEN CAST(@desde AS STRING) AND CAST(DATE_ADD(@hasta, INTERVAL @dias DAY) AS STRING)
    AND q.skill = '{INBOUND_SKILL}' AND q.opcion = '{INBOUND_OPCION}'
  UNION ALL
  SELECT DISTINCT g.Contacto__c, 'whatsapp', DATE(g.Fecha_Gestion__c, 'America/Bogota'), 0.0
  FROM `{TABLA_GESTIONES}` g JOIN cl ON cl.cli = g.Contacto__c
  WHERE g.Fecha_Gestion__c >= TIMESTAMP(@desde, 'America/Bogota')
    AND g.Fecha_Gestion__c < TIMESTAMP(DATE_ADD(@hasta, INTERVAL @dias + 1 DAY), 'America/Bogota')
    AND UPPER(g.Canal__c) = 'WHATSAPP INBOUND'
  UNION ALL
  SELECT p.cli, 'pago', p.dia, p.valor FROM (
    SELECT Contacto__c AS cli, SAFE_CAST(SUBSTR(Fecha_Pago__c, 1, 10) AS DATE) AS dia, Valor_Pago__c AS valor, Estado__c, IsDeleted
    FROM `{TABLA_PAGOS}`
    WHERE Fecha_Pago__c >= CAST(@desde AS STRING) AND Fecha_Pago__c < CAST(DATE_ADD(@hasta, INTERVAL @dias + 1 DAY) AS STRING)
    QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC) = 1) p
  JOIN cl ON cl.cli = p.cli
  WHERE IFNULL(p.Estado__c, '') != 'ANULADO' AND NOT IFNULL(p.IsDeleted, FALSE) AND p.valor > 0
),
resp AS (
  SELECT g.linea_id, g.g, g.cli, ANY_VALUE(g.clics) > 0 AS clic,
         LOGICAL_OR(e.tipo = 'inbound') AS inbound, LOGICAL_OR(e.tipo = 'whatsapp') AS whatsapp,
         LOGICAL_OR(e.tipo = 'pago') AS pago, SUM(IF(e.tipo = 'pago', e.valor, 0)) AS valor_pago
  FROM g2 g LEFT JOIN ev e ON e.cli = g.cli AND e.dia BETWEEN g.fecha AND DATE_ADD(g.fecha, INTERVAL @dias - 1 DAY)
  GROUP BY 1, 2, 3
)
SELECT l.linea_id,
  COUNTIF(r.g = 'env') AS env_clientes, COUNTIF(r.g = 'env' AND r.inbound) AS env_inbound,
  COUNTIF(r.g = 'env' AND r.whatsapp) AS env_whatsapp, COUNTIF(r.g = 'env' AND r.pago) AS env_pago,
  COUNTIF(r.g = 'env' AND r.clic) AS env_clic,
  COUNTIF(r.g = 'env' AND (r.inbound OR r.whatsapp OR r.pago OR r.clic)) AS env_alguna,
  SUM(IF(r.g = 'env', r.valor_pago, 0)) AS env_valor_pago,
  COUNTIF(r.g = 'ctl') AS ctl_clientes, COUNTIF(r.g = 'ctl' AND r.inbound) AS ctl_inbound,
  COUNTIF(r.g = 'ctl' AND r.whatsapp) AS ctl_whatsapp, COUNTIF(r.g = 'ctl' AND r.pago) AS ctl_pago,
  0 AS ctl_clic, COUNTIF(r.g = 'ctl' AND (r.inbound OR r.whatsapp OR r.pago)) AS ctl_alguna,
  SUM(IF(r.g = 'ctl', r.valor_pago, 0)) AS ctl_valor_pago
FROM lin l LEFT JOIN resp r USING (linea_id)
GROUP BY 1"""
    cfg = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter("desde", "DATE", desde), bigquery.ScalarQueryParameter("hasta", "DATE", hasta),
        bigquery.ScalarQueryParameter("dias", "INT64", int(dias))])
    return [dict(r) for r in client.query(sql, job_config=cfg).result()]
