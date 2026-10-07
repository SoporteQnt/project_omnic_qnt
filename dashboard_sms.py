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
# Todos los SMS de la cuenta (cientos de miles al día), descargados por
# infobip_logs.py como en reporte_qnt.py. Se cruzan con SmsLog por bulk_id
# para mostrar campaña y usuario de los envíos hechos desde la app.

import infobip_logs

FALLIDOS_INFOBIP = ("REJECTED", "UNDELIVERABLE", "EXPIRED")
PENDIENTES_INFOBIP = ("PENDING", "ACCEPTED")
FILAS_DETALLE = 500
_agregado = {}  # (desde, hasta, campaña) -> (momento, resultado)


def _datos_smslog_por_bulk(client, bulk_ids):
    """{bulk_id: (campana, usuario)} de SmsLog para los lotes dados."""
    if not bulk_ids:
        return {}
    sql = f"""
      SELECT bulk_id, ANY_VALUE(campana) AS campana, ANY_VALUE(usuario) AS usuario
      FROM `{TABLA_SMS_LOG}` WHERE bulk_id IN UNNEST(@bulks) GROUP BY bulk_id"""
    config = bigquery.QueryJobConfig(query_parameters=[bigquery.ArrayQueryParameter("bulks", "STRING", list(bulk_ids))])
    return {f["bulk_id"]: (f["campana"], f["usuario"]) for f in client.query(sql, job_config=config).result()}


def periodo_infobip(periodo, desde=None, hasta=None):
    """(desde, hasta) en hora Colombia: hoy, ayer, 48h o fechas (AAAA-MM-DD)."""
    ahora = datetime.now(COLOMBIA_TZ)
    hoy = ahora.replace(hour=0, minute=0, second=0, microsecond=0)
    if desde:
        ini = COLOMBIA_TZ.localize(datetime.strptime(desde, "%Y-%m-%d"))
        fin = COLOMBIA_TZ.localize(datetime.strptime(hasta or desde, "%Y-%m-%d")) + timedelta(days=1)
        return ini, min(fin, ahora)
    if periodo == "ayer":
        return hoy - timedelta(days=1), hoy
    if periodo == "48h":
        return ahora - timedelta(hours=48), ahora
    return hoy, ahora


def _categoria(estado):
    if estado == "DELIVERED":
        return "entregado"
    if estado in FALLIDOS_INFOBIP:
        return "fallido"
    if estado in PENDIENTES_INFOBIP:
        return "pendiente"
    return "sin_reporte"


def _nuevo_conteo():
    return {"total": 0, "entregados": 0, "fallidos": 0, "pendientes": 0, "sin_reporte": 0,
            "rechazados": 0, "no_entregados": 0, "costo": 0.0}


_CAMPO = {"entregado": "entregados", "fallido": "fallidos", "pendiente": "pendientes", "sin_reporte": "sin_reporte"}


def _sumar(c, sms):
    c["total"] += 1
    c[_CAMPO[_categoria(sms.estado)]] += 1
    if sms.estado == "REJECTED":
        c["rechazados"] += 1
    elif sms.estado in ("UNDELIVERABLE", "EXPIRED"):
        c["no_entregados"] += 1
    c["costo"] += sms.precio


def _cerrar(c):
    c = _con_tasas(c)
    c["costo"] = round(c["costo"])
    c["costo_por_entrega"] = round(c["costo"] / c["entregados"], 2) if c["entregados"] else 0
    return c


def _percentil(valores, p):
    if not valores:
        return None
    valores = sorted(valores)
    return round(valores[min(int(len(valores) * p), len(valores) - 1)], 1)


def obtener_dashboard_infobip(client, api_key, base_url, periodo="hoy", desde=None, hasta=None, campana=""):
    """Totales, lotes, horas, operadores, errores y días con los SMS de Infobip."""
    ini, fin = periodo_infobip(periodo, desde, hasta)
    clave = (ini.strftime("%Y%m%d%H"), fin.strftime("%Y%m%d%H%M"), campana or "")
    guardado = _agregado.get(clave)
    if guardado and time.time() - guardado[0] < CACHE_SEGUNDOS:
        return guardado[1]

    mensajes, ventanas_con_error = infobip_logs.descargar(api_key, base_url, ini, fin)
    bulks = {m.bulk_id for m in mensajes if m.bulk_id}
    en_smslog = _datos_smslog_por_bulk(client, bulks) if client else {}

    total, destinos = _nuevo_conteo(), set()
    lotes, horas, dias, operadores, errores = {}, {}, {}, {}, {}
    entregados_5s = 0
    for m in mensajes:
        camp = en_smslog.get(m.bulk_id, ("", ""))[0] or ""
        if campana and campana.lower() not in camp.lower():
            continue
        _sumar(total, m)
        destinos.add(m.destino)
        enviado = m.sent_at.astimezone(COLOMBIA_TZ) if m.sent_at else None
        demora = (m.done_at - m.sent_at).total_seconds() if (m.done_at and m.sent_at) else None
        if m.estado == "DELIVERED" and demora is not None and demora < 5:
            entregados_5s += 1

        lote = lotes.get(m.bulk_id)
        if lote is None:
            lote = lotes[m.bulk_id] = {**_nuevo_conteo(), "primero": enviado, "ultimo": enviado,
                                       "operadores": {}, "sender": m.sender, "texto": m.texto}
        _sumar(lote, m)
        if enviado:
            lote["primero"] = min(x for x in (lote["primero"], enviado) if x)
            lote["ultimo"] = max(x for x in (lote["ultimo"], enviado) if x)
        op = infobip_logs.operador(m.mcc_mnc)
        lote["operadores"][op] = lote["operadores"].get(op, 0) + 1

        if enviado:
            _sumar(horas.setdefault(enviado.strftime("%Y-%m-%d %H:00"), _nuevo_conteo()), m)
            _sumar(dias.setdefault(enviado.strftime("%Y-%m-%d"), _nuevo_conteo()), m)
        o = operadores.setdefault(op, {**_nuevo_conteo(), "demoras": [], "mas_5min": 0})
        _sumar(o, m)
        if m.estado == "DELIVERED" and demora is not None:
            o["demoras"].append(demora)
            if demora > 300:
                o["mas_5min"] += 1
        if m.error and m.error != "NO_ERROR":
            e = errores.setdefault(m.error, {"error": m.error, "descripcion": m.descripcion_error, "mensajes": 0,
                                             "accion": infobip_logs.ACCIONES_ERROR.get(m.error, "—")})
            e["mensajes"] += 1

    envios = []
    for bulk_id, lote in lotes.items():
        camp, usuario = en_smslog.get(bulk_id, ("", ""))
        envios.append({
            **_cerrar({k: lote[k] for k in _nuevo_conteo()}),
            "bulk_id": bulk_id or "(sin bulk_id)", "campana": camp or "", "usuario": usuario or "",
            "en_smslog": bulk_id in en_smslog, "sender": lote["sender"], "texto": lote["texto"],
            "operador_principal": max(lote["operadores"], key=lote["operadores"].get) if lote["operadores"] else "",
            "fecha_envio": lote["primero"].strftime("%Y-%m-%d %H:%M") if lote["primero"] else "",
            "ultima_actualizacion": lote["ultimo"].strftime("%Y-%m-%d %H:%M") if lote["ultimo"] else "",
            "orden": int(lote["primero"].timestamp()) if lote["primero"] else 0,
        })
    envios.sort(key=lambda e: e["orden"], reverse=True)

    filas_operadores = []
    for op, o in operadores.items():
        demoras = o.pop("demoras")
        filas_operadores.append({**_cerrar(o), "operador": op, "p50_seg": _percentil(demoras, 0.5),
                                 "p95_seg": _percentil(demoras, 0.95)})
    filas_operadores.sort(key=lambda x: -x["total"])

    total = _cerrar(total)
    total.update(envios=len(envios), destinos_unicos=len(destinos), entregados_5s=entregados_5s,
                 tasa_5s=_pct(entregados_5s, total["entregados"]), sin_message_id=0,
                 no_registrados=sum(1 for e in envios if not e["en_smslog"]))
    ahora = datetime.now(COLOMBIA_TZ)
    ultimo = mensajes[-1].sent_at if mensajes and mensajes[-1].sent_at else None
    resultado = {
        "fuente": "infobip",
        "desde": ini.strftime("%Y-%m-%d %H:%M"),
        "hasta": min(fin, ahora).strftime("%Y-%m-%d %H:%M"),
        "total": total,
        "envios": envios,
        "horas": [{"hora": h, **_cerrar(c)} for h, c in sorted(horas.items())],
        "dias": [{"dia": d, **_cerrar(c)} for d, c in sorted(dias.items())],
        "operadores": filas_operadores,
        "errores": sorted(errores.values(), key=lambda e: -e["mensajes"])[:15],
        "campanas": [],
        "ventanas_con_error": ventanas_con_error,
        "ultimo_envio": ultimo.astimezone(COLOMBIA_TZ).strftime("%Y-%m-%d %H:%M") if ultimo else None,
        "generado": ahora.strftime("%Y-%m-%d %H:%M:%S"),
    }
    _agregado[clave] = (time.time(), resultado)
    return resultado


def detalle_infobip(api_key, base_url, bulk_id="", periodo="hoy", desde=None, hasta=None,
                    estado="", operador="", error="", buscar="", pagina=1, todo=False):
    """SMS de Infobip filtrados (del caché), de a FILAS_DETALLE por página (todo=True para el CSV)."""
    ini, fin = periodo_infobip(periodo, desde, hasta)
    mensajes, _ = infobip_logs.descargar(api_key, base_url, ini, fin)
    buscar = (buscar or "").strip().lower()
    filas = [m for m in mensajes
             if (not bulk_id or m.bulk_id == bulk_id) and (not estado or m.estado == estado)
             and (not operador or infobip_logs.operador(m.mcc_mnc) == operador) and (not error or m.error == error)
             and (not buscar or buscar in f"{m.destino} {m.texto} {m.bulk_id}".lower())]
    pagina = max(1, int(pagina or 1))
    filas_pagina = filas if todo else filas[(pagina - 1) * FILAS_DETALLE:pagina * FILAS_DETALLE]

    def fila(m):
        demora = (m.done_at - m.sent_at).total_seconds() if (m.done_at and m.sent_at) else None
        return {
            "enviado": m.sent_at.astimezone(COLOMBIA_TZ).strftime("%Y-%m-%d %H:%M:%S") if m.sent_at else "",
            "entregado": m.done_at.astimezone(COLOMBIA_TZ).strftime("%Y-%m-%d %H:%M:%S") if m.done_at else "",
            "demora_seg": round(demora, 1) if demora is not None else None,
            "bulk_id": m.bulk_id, "destino": m.destino, "sender": m.sender,
            "operador": infobip_logs.operador(m.mcc_mnc), "estado": m.estado, "nombre_estado": m.nombre_estado,
            "error": m.error, "descripcion_error": m.descripcion_error,
            "accion": infobip_logs.ACCIONES_ERROR.get(m.error, "—") if m.error and m.error != "NO_ERROR" else "",
            "precio": m.precio, "texto": m.texto, "message_id": m.message_id,
        }
    return {"total": len(filas), "pagina": pagina, "por_pagina": FILAS_DETALLE,
            "filas": [fila(m) for m in filas_pagina]}


def precargar_hoy(api_key, base_url):
    """Para el job de fondo: mantiene en caché los SMS de hoy (solo pide las ventanas recientes)."""
    ini, fin = periodo_infobip("hoy")
    infobip_logs.descargar(api_key, base_url, ini, fin)
