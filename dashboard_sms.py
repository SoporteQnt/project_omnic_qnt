"""
dashboard_sms.py — Dashboard de envíos de SMS (Temporal.SmsLog).

Una fila de SmsLog = un SMS. El estado lo actualiza el polling
(sms_polling_estados) consultando Infobip:
  - entregado:   ENTREGADO
  - fallido:     FALLIDO (o rechazado / vencido / no entregable)
  - pendiente:   PENDIENTE / enviado, de las últimas 48 h (todavía puede cambiar)
  - sin_reporte: lo demás, o pendiente con más de 48 h (Infobip ya no lo reporta)

Por defecto muestra las últimas 48 horas. Horas en hora de Colombia.
Sin Flask ni base local: el cliente de BigQuery llega como parámetro.
"""

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytz
from google.cloud import bigquery

TABLA_SMS_LOG = "capable-arbor-209819.Temporal.SmsLog"
COLOMBIA_TZ = pytz.timezone("America/Bogota")
HORAS_POR_DEFECTO = 48
ESTADOS = ["entregado", "fallido", "pendiente", "sin_reporte"]
CACHE_SEGUNDOS = 30
_cache = {}

_ESTADO_SQL = """
  CASE
    WHEN UPPER(IFNULL(resultado, '')) = 'ENTREGADO' THEN 'entregado'
    WHEN UPPER(IFNULL(resultado, '')) IN ('FALLIDO', 'UNDELIVERABLE', 'REJECTED', 'EXPIRED') THEN 'fallido'
    WHEN UPPER(IFNULL(resultado, '')) IN ('PENDIENTE', 'PENDING', 'ENVIADO', 'ACCEPTED')
         AND fecha_envio >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 48 HOUR) THEN 'pendiente'
    ELSE 'sin_reporte'
  END"""

_FILTRO = """fecha_envio >= @desde AND fecha_envio < @hasta
  AND (@campana = '' OR LOWER(IFNULL(campana, '')) LIKE CONCAT('%', LOWER(@campana), '%'))"""

_CONTEOS = """
  COUNT(*) AS total,
  COUNTIF(estado = 'entregado') AS entregados,
  COUNTIF(estado = 'fallido') AS fallidos,
  COUNTIF(estado = 'pendiente') AS pendientes,
  COUNTIF(estado = 'sin_reporte') AS sin_reporte"""

_BASE = f"SELECT *, {_ESTADO_SQL} AS estado FROM `{TABLA_SMS_LOG}` WHERE {_FILTRO}"

CONSULTAS = {
    "envios": f"""
      SELECT IFNULL(NULLIF(bulk_id, ''), '(sin bulk_id)') AS bulk_id,
        ANY_VALUE(campana) AS campana, ANY_VALUE(usuario) AS usuario,
        FORMAT_TIMESTAMP('%Y-%m-%d %H:%M', MIN(fecha_envio), 'America/Bogota') AS fecha_envio,
        FORMAT_TIMESTAMP('%Y-%m-%d %H:%M', MAX(fecha_actualizacion), 'America/Bogota') AS ultima_actualizacion,
        COUNTIF(IFNULL(message_id, '') = '') AS sin_message_id,
        UNIX_SECONDS(MIN(fecha_envio)) AS orden,
        {_CONTEOS}
      FROM ({_BASE})
      GROUP BY 1 ORDER BY orden DESC LIMIT 1000""",
    "horas": f"""
      SELECT FORMAT_TIMESTAMP('%Y-%m-%d %H:00', TIMESTAMP_TRUNC(fecha_envio, HOUR, 'America/Bogota'), 'America/Bogota') AS hora,
        {_CONTEOS}
      FROM ({_BASE})
      GROUP BY 1 ORDER BY 1""",
    "campanas": f"""
      SELECT IFNULL(NULLIF(campana, ''), '(sin campaña)') AS campana, COUNT(DISTINCT bulk_id) AS envios, {_CONTEOS}
      FROM ({_BASE})
      GROUP BY 1 ORDER BY total DESC LIMIT 50""",
    "errores": f"""
      SELECT IFNULL(NULLIF(error, ''), '(sin descripción)') AS error, COUNT(*) AS mensajes
      FROM ({_BASE})
      WHERE estado = 'fallido'
      GROUP BY 1 ORDER BY mensajes DESC LIMIT 10""",
    "ultimo": f"""
      SELECT FORMAT_TIMESTAMP('%Y-%m-%d %H:%M', MAX(fecha_envio), 'America/Bogota') AS ultimo_envio
      FROM `{TABLA_SMS_LOG}`""",
}


def _pct(parte, total):
    return round(100.0 * parte / total, 1) if total else 0.0


def _con_tasas(fila):
    total = fila.get("total") or 0
    fila["tasa_entrega"] = _pct(fila.get("entregados") or 0, total)
    fila["tasa_fallo"] = _pct(fila.get("fallidos") or 0, total)
    return fila


def rango(horas=None, desde=None, hasta=None):
    """(desde, hasta) como datetime con zona. Por defecto las últimas 48 horas."""
    ahora = datetime.now(COLOMBIA_TZ)
    if desde:
        inicio = COLOMBIA_TZ.localize(datetime.strptime(desde, "%Y-%m-%d"))
        fin = COLOMBIA_TZ.localize(datetime.strptime(hasta or desde, "%Y-%m-%d")) + timedelta(days=1)
        return inicio, min(fin, ahora + timedelta(minutes=1))
    return ahora - timedelta(hours=int(horas or HORAS_POR_DEFECTO)), ahora + timedelta(minutes=1)


def obtener_dashboard(client, horas=None, desde=None, hasta=None, campana="") -> dict:
    inicio, fin = rango(horas, desde, hasta)
    clave = (inicio.strftime("%Y%m%d%H%M"), fin.strftime("%Y%m%d%H"), campana or "")
    guardado = _cache.get(clave)
    if guardado and time.time() - guardado[0] < CACHE_SEGUNDOS:
        return guardado[1]

    params = [
        bigquery.ScalarQueryParameter("desde", "TIMESTAMP", inicio),
        bigquery.ScalarQueryParameter("hasta", "TIMESTAMP", fin),
        bigquery.ScalarQueryParameter("campana", "STRING", campana or ""),
    ]

    def ejecutar(sql):
        config = bigquery.QueryJobConfig(query_parameters=params)
        return [dict(f.items()) for f in client.query(sql, job_config=config).result()]

    with ThreadPoolExecutor(max_workers=len(CONSULTAS)) as pool:
        futuros = {n: pool.submit(ejecutar, sql) for n, sql in CONSULTAS.items()}
        datos = {n: f.result() for n, f in futuros.items()}

    envios = [_con_tasas(e) for e in datos["envios"]]
    total = _con_tasas({k: sum(e[k] for e in envios) for k in ("total", "entregados", "fallidos", "pendientes", "sin_reporte")})
    total["envios"] = len(envios)
    total["sin_message_id"] = sum(e["sin_message_id"] for e in envios)
    resultado = {
        "desde": inicio.strftime("%Y-%m-%d %H:%M"),
        "hasta": min(fin, datetime.now(COLOMBIA_TZ)).strftime("%Y-%m-%d %H:%M"),
        "total": total,
        "envios": envios,
        "horas": [_con_tasas(h) for h in datos["horas"]],
        "campanas": [_con_tasas(c) for c in datos["campanas"]],
        "errores": datos["errores"],
        "ultimo_envio": (datos["ultimo"][0]["ultimo_envio"] if datos["ultimo"] else None),
        "generado": datetime.now(COLOMBIA_TZ).strftime("%Y-%m-%d %H:%M:%S"),
    }
    _cache[clave] = (time.time(), resultado)
    return resultado
