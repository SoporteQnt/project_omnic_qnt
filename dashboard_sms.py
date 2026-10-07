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
        "fuente": "smslog",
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


# ==================== FUENTE: API DE INFOBIP ====================
# Los SMS de las últimas 48 horas salen de los logs de Infobip (lo que de
# verdad se envió) y se cruzan con SmsLog por bulk_id para traer campaña y
# usuario. Un envío de Infobip que no está en SmsLog se marca: no quedó
# registrado al enviar.

_ESTADO_INFOBIP = {"ENTREGADO": "entregado", "FALLIDO": "fallido", "PENDIENTE": "pendiente"}
_mensajes_infobip = {}  # clave de rango -> (momento, mensajes), para el detalle por envío


def _contar(mensajes):
    fila = {"total": len(mensajes), "entregados": 0, "fallidos": 0, "pendientes": 0, "sin_reporte": 0}
    campo = {"entregado": "entregados", "fallido": "fallidos", "pendiente": "pendientes", "sin_reporte": "sin_reporte"}
    for m in mensajes:
        fila[campo[_ESTADO_INFOBIP.get(m["estado"], "sin_reporte")]] += 1
    return _con_tasas(fila)


def _datos_smslog_por_bulk(client, bulk_ids):
    """{bulk_id: (campana, usuario)} de SmsLog para los lotes dados."""
    if not bulk_ids:
        return {}
    sql = f"""
      SELECT bulk_id, ANY_VALUE(campana) AS campana, ANY_VALUE(usuario) AS usuario
      FROM `{TABLA_SMS_LOG}` WHERE bulk_id IN UNNEST(@bulks) GROUP BY bulk_id"""
    config = bigquery.QueryJobConfig(query_parameters=[bigquery.ArrayQueryParameter("bulks", "STRING", list(bulk_ids))])
    return {f["bulk_id"]: (f["campana"], f["usuario"]) for f in client.query(sql, job_config=config).result()}


def mensajes_infobip(api_key, base_url, horas):
    """SMS de Infobip de las últimas `horas` (máximo 48), con caché corto."""
    from services.sms_service import INFOBIP_LOGS_MAX_HORAS, consultar_logs_infobip
    horas = min(int(horas or HORAS_POR_DEFECTO), INFOBIP_LOGS_MAX_HORAS)
    clave = horas
    guardado = _mensajes_infobip.get(clave)
    if guardado and time.time() - guardado[0] < CACHE_SEGUNDOS:
        return horas, guardado[1]
    hasta = datetime.now(COLOMBIA_TZ)
    mensajes = consultar_logs_infobip(api_key, base_url, hasta - timedelta(hours=horas), hasta)
    _mensajes_infobip[clave] = (time.time(), mensajes)
    return horas, mensajes


def detalle_infobip(bulk_id):
    """SMS de un lote desde la última consulta a Infobip (None si no está en caché)."""
    for _, (_, mensajes) in sorted(_mensajes_infobip.items(), key=lambda x: -x[1][0]):
        filas = [m for m in mensajes if m["bulk_id"] == bulk_id]
        if filas:
            return filas
    return None


def obtener_dashboard_infobip(client, api_key, base_url, horas=None, campana="") -> dict:
    """Mismo formato que obtener_dashboard, con los SMS que reporta Infobip."""
    horas, mensajes = mensajes_infobip(api_key, base_url, horas)
    lotes = {}
    for m in mensajes:
        lotes.setdefault(m["bulk_id"] or "(sin bulk_id)", []).append(m)
    en_smslog = _datos_smslog_por_bulk(client, [b for b in lotes if b != "(sin bulk_id)"])

    envios = []
    for bulk_id, filas in lotes.items():
        camp, usuario = en_smslog.get(bulk_id, ("", ""))
        if campana and campana.lower() not in (camp or "").lower():
            continue
        enviados = [m["sent_at"] for m in filas if m["sent_at"]]
        cambios = [m["done_at"] for m in filas if m["done_at"]]
        envios.append({
            "bulk_id": bulk_id,
            "campana": camp or "",
            "usuario": usuario or "",
            "en_smslog": bulk_id in en_smslog,
            "fecha_envio": min(enviados).astimezone(COLOMBIA_TZ).strftime("%Y-%m-%d %H:%M") if enviados else "",
            "ultima_actualizacion": max(cambios).astimezone(COLOMBIA_TZ).strftime("%Y-%m-%d %H:%M") if cambios else "",
            "orden": int(min(enviados).timestamp()) if enviados else 0,
            "sin_message_id": 0,
            **_contar(filas),
        })
    envios.sort(key=lambda e: e["orden"], reverse=True)
    incluidos = {e["bulk_id"] for e in envios}
    filtrados = [m for m in mensajes if (m["bulk_id"] or "(sin bulk_id)") in incluidos]

    por_hora, por_campana, errores = {}, {}, {}
    for m in filtrados:
        if m["sent_at"]:
            por_hora.setdefault(m["sent_at"].astimezone(COLOMBIA_TZ).strftime("%Y-%m-%d %H:00"), []).append(m)
        camp = en_smslog.get(m["bulk_id"], ("", ""))[0] or "(sin campaña en SmsLog)"
        por_campana.setdefault(camp, []).append(m)
        if m["estado"] == "FALLIDO":
            errores[m["error"] or "(sin descripción)"] = errores.get(m["error"] or "(sin descripción)", 0) + 1

    total = _contar(filtrados)
    total["envios"] = len(envios)
    total["sin_message_id"] = 0
    total["no_registrados"] = sum(1 for e in envios if not e["en_smslog"])
    ahora = datetime.now(COLOMBIA_TZ)
    ultimo = max((m["sent_at"] for m in mensajes if m["sent_at"]), default=None)
    return {
        "fuente": "infobip",
        "desde": (ahora - timedelta(hours=horas)).strftime("%Y-%m-%d %H:%M"),
        "hasta": ahora.strftime("%Y-%m-%d %H:%M"),
        "total": total,
        "envios": envios,
        "horas": [{"hora": h, **_contar(f)} for h, f in sorted(por_hora.items())],
        "campanas": sorted(({"campana": c, "envios": len({m["bulk_id"] for m in f}), **_contar(f)}
                            for c, f in por_campana.items()), key=lambda x: -x["total"])[:50],
        "errores": [{"error": e, "mensajes": n} for e, n in sorted(errores.items(), key=lambda x: -x[1])[:10]],
        "ultimo_envio": ultimo.astimezone(COLOMBIA_TZ).strftime("%Y-%m-%d %H:%M") if ultimo else None,
        "generado": ahora.strftime("%Y-%m-%d %H:%M:%S"),
    }
