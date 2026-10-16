"""
reportes_sms.py — Reportes de SMS para descargar (SMS › Reportes).

  - resumen: un renglón por día (hora de Colombia). SMS, partes, estados y
    costo de Temporal.SmsInfobip (desde el 05/10/2026) + clientes con SMS,
    clics, contactos y ventas del embudo diario.
  - detalle: un renglón por SMS de Temporal.SmsInfobip, con la campaña y el
    usuario de Temporal.SmsLog (por bulk_id) y su costo (precio × partes).
  - embudo: un renglón por cliente y día que recibió SMS, del embudo diario
    (Mensajeria.Embudo_Diario_Sms_Mes el mes en curso,
    Tablas_Mensuales.Embudo_Diario_Sms_Mes_AAAA_MM los meses cerrados):
    operación, mensajes, clic en el link, contacto y venta.

El embudo trae filas repetidas algunos días (p. ej. 14/10/2026 doble): se deja
una por cliente y día. Sus columnas Envio_Mensajes / Clics / Contacto / Venta
traen el Contacto__c cuando el cliente cumple, si no NULL.

Sin Flask ni base local: el cliente de BigQuery llega como parámetro.
"""

from datetime import date, datetime, timedelta

import pytz
from google.cloud import bigquery

from dashboard_sms import _BASE_INFOBIP  # misma base del tablero SMS (con campaña y usuario de SmsLog)
from infobip_sync import COSTO_SQL, TABLA as TABLA_SMS_INFOBIP

P = "capable-arbor-209819"
COLOMBIA_TZ = pytz.timezone("America/Bogota")
FILAS_VISTA = 200
MAX_FILAS_CSV = 1_000_000

REPORTES = {
    "resumen": {"titulo": "Resumen diario", "max_dias": 366,
                "descripcion": "Un renglón por día: SMS enviados, entregados, fallidos, costo, clientes con SMS, clics, contactos y ventas."},
    "detalle": {"titulo": "Detalle de mensajes", "max_dias": 31,
                "descripcion": "Un renglón por SMS: fecha, campaña, teléfono, operador, estado, error, costo y texto."},
    "embudo": {"titulo": "Embudo por cliente", "max_dias": 31,
               "descripcion": "Un renglón por cliente y día que recibió SMS: operación, mensajes, clic, contacto y venta."},
}

COLUMNAS = {
    "resumen": [("fecha", "Fecha"), ("sms", "SMS"), ("partes", "Partes"), ("entregados", "Entregados"),
                ("fallidos", "Fallidos"), ("pendientes", "Pendientes"), ("sin_reporte", "Sin reporte"),
                ("tasa_entrega", "% entrega"), ("costo", "Costo"), ("envios", "Envíos"),
                ("clientes", "Clientes con SMS"), ("clics", "Clics"), ("tasa_clic", "% clic"),
                ("contactos", "Contactos"), ("ventas", "Ventas")],
    "detalle": [("enviado", "Enviado"), ("entregado", "Entregado"), ("campana", "Campaña"), ("usuario", "Usuario"),
                ("bulk_id", "Bulk ID"), ("destino", "Teléfono"), ("sender", "Remitente"), ("operador", "Operador"),
                ("estado", "Estado"), ("error", "Error"), ("descripcion_error", "Descripción error"),
                ("partes", "Partes"), ("precio", "Precio por parte"), ("costo", "Costo"), ("texto", "Texto"),
                ("message_id", "Message ID")],
    "embudo": [("fecha", "Fecha"), ("contacto", "Contacto__c"), ("operacion", "Operación"), ("mensajes", "Mensajes"),
               ("clic", "Clic"), ("contactado", "Contacto"), ("venta", "Venta")],
}


def validar_rango(tipo: str, desde: str, hasta: str, hoy: date) -> tuple:
    """(date desde, date hasta) o ValueError con el motivo en español."""
    if tipo not in REPORTES:
        raise ValueError("Reporte desconocido.")
    try:
        d = datetime.strptime(desde, "%Y-%m-%d").date()
        h = datetime.strptime(hasta or desde, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        raise ValueError("Fechas con formato inválido (AAAA-MM-DD).")
    h = min(h, hoy)
    if d > h:
        raise ValueError("La fecha inicial es posterior a la final.")
    maximo = REPORTES[tipo]["max_dias"]
    if (h - d).days + 1 > maximo:
        raise ValueError(f"{REPORTES[tipo]['titulo']}: máximo {maximo} días por descarga.")
    return d, h


def meses_entre(desde: date, hasta: date) -> list:
    """['AAAA-MM', ...] de desde a hasta."""
    meses, m = [], desde.replace(day=1)
    while m <= hasta:
        meses.append(m.strftime("%Y-%m"))
        m = (m + timedelta(days=32)).replace(day=1)
    return meses


def tablas_embudo(client, desde: date, hasta: date, hoy: date) -> list:
    """Tablas del embudo diario que cubren el rango (las de meses cerrados que existen)."""
    tablas = []
    for mes in meses_entre(desde, hasta):
        if mes == hoy.strftime("%Y-%m"):
            tablas.append(f"`{P}.Mensajeria.Embudo_Diario_Sms_Mes`")
            continue
        nombre = f"{P}.Tablas_Mensuales.Embudo_Diario_Sms_Mes_{mes.replace('-', '_')}"
        try:
            client.get_table(nombre)
            tablas.append(f"`{nombre}`")
        except Exception:
            pass  # mes sin tabla (p. ej. 2025-11): sin datos de embudo
    return tablas


def _sql_embudo(tablas: list) -> str:
    """Una fila por cliente y día que recibió SMS (sin repetidos)."""
    if not tablas:
        return """SELECT CAST(NULL AS STRING) AS fecha, CAST(NULL AS STRING) AS contacto, CAST(NULL AS STRING) AS operacion,
                         0 AS mensajes, FALSE AS clic, FALSE AS contactado, FALSE AS venta FROM UNNEST([1]) WHERE FALSE"""
    union = "\n      UNION ALL ".join(
        f"SELECT fecha_, Contacto__c, Operado_Por__c, Envio_Mensajes, Mensajes, Clics, Contacto, Venta FROM {t}"
        for t in tablas)
    return f"""
    SELECT fecha_ AS fecha, Contacto__c AS contacto, ANY_VALUE(Operado_Por__c) AS operacion,
           MAX(IFNULL(Mensajes, 0)) AS mensajes, LOGICAL_OR(Clics IS NOT NULL) AS clic,
           LOGICAL_OR(Contacto IS NOT NULL) AS contactado, LOGICAL_OR(Venta IS NOT NULL) AS venta
    FROM ({union})
    WHERE fecha_ BETWEEN @desde_txt AND @hasta_txt AND Envio_Mensajes IS NOT NULL
    GROUP BY 1, 2"""


def _params(desde: date, hasta: date, extra=()) -> list:
    inicio = COLOMBIA_TZ.localize(datetime.combine(desde, datetime.min.time()))
    fin = COLOMBIA_TZ.localize(datetime.combine(hasta + timedelta(days=1), datetime.min.time()))
    return [bigquery.ScalarQueryParameter("desde", "TIMESTAMP", inicio),
            bigquery.ScalarQueryParameter("hasta", "TIMESTAMP", fin),
            bigquery.ScalarQueryParameter("desde_txt", "STRING", desde.isoformat()),
            bigquery.ScalarQueryParameter("hasta_txt", "STRING", hasta.isoformat()), *extra]


def consulta(client, tipo: str, desde: date, hasta: date, hoy: date, campana: str = "", solo_clic: bool = False) -> tuple:
    """(sql, parámetros) del reporte, ordenado, sin LIMIT."""
    extra = [bigquery.ScalarQueryParameter("campana", "STRING", campana or "")]
    if tipo == "detalle":
        sql = f"""
          SELECT FORMAT_TIMESTAMP('%Y-%m-%d %H:%M:%S', sent_at, 'America/Bogota') AS enviado,
                 FORMAT_TIMESTAMP('%Y-%m-%d %H:%M:%S', done_at, 'America/Bogota') AS entregado,
                 campana, usuario, bulk_id, destino, sender, operador, estado, error, descripcion_error,
                 IFNULL(partes, IF(LENGTH(texto) > 160, 2, 1)) AS partes, precio, ROUND({COSTO_SQL}, 2) AS costo,
                 texto, message_id
          FROM ({_BASE_INFOBIP})
          ORDER BY sent_at, message_id"""
        return sql, _params(desde, hasta, extra)

    embudo = _sql_embudo(tablas_embudo(client, desde, hasta, hoy))
    if tipo == "embudo":
        filtro = "WHERE clic" if solo_clic else ""
        sql = f"""
          SELECT fecha, contacto, operacion, mensajes,
                 IF(clic, 'Sí', 'No') AS clic, IF(contactado, 'Sí', 'No') AS contactado, IF(venta, 'Sí', 'No') AS venta
          FROM ({embudo}) {filtro}
          ORDER BY fecha, contacto"""
        return sql, _params(desde, hasta)

    sql = f"""
      WITH por_sms AS (
        SELECT FORMAT_TIMESTAMP('%Y-%m-%d', sent_at, 'America/Bogota') AS fecha,
               COUNT(*) AS sms, SUM(IFNULL(partes, IF(LENGTH(texto) > 160, 2, 1))) AS partes,
               COUNTIF(categoria = 'entregado') AS entregados, COUNTIF(categoria = 'fallido') AS fallidos,
               COUNTIF(categoria = 'pendiente') AS pendientes, COUNTIF(categoria = 'sin_reporte') AS sin_reporte,
               ROUND(SUM({COSTO_SQL})) AS costo, COUNT(DISTINCT bulk_id) AS envios
        FROM ({_BASE_INFOBIP}) GROUP BY 1),
      por_embudo AS (
        SELECT fecha, COUNT(*) AS clientes, COUNTIF(clic) AS clics, COUNTIF(contactado) AS contactos,
               COUNTIF(venta) AS ventas
        FROM ({embudo}) GROUP BY 1)
      SELECT fecha, IFNULL(sms, 0) AS sms, IFNULL(partes, 0) AS partes, IFNULL(entregados, 0) AS entregados,
             IFNULL(fallidos, 0) AS fallidos, IFNULL(pendientes, 0) AS pendientes, IFNULL(sin_reporte, 0) AS sin_reporte,
             ROUND(100 * SAFE_DIVIDE(entregados, sms), 1) AS tasa_entrega, IFNULL(costo, 0) AS costo,
             IFNULL(envios, 0) AS envios, IFNULL(clientes, 0) AS clientes, IFNULL(clics, 0) AS clics,
             ROUND(100 * SAFE_DIVIDE(clics, clientes), 2) AS tasa_clic,
             IFNULL(contactos, 0) AS contactos, IFNULL(ventas, 0) AS ventas
      FROM por_sms FULL OUTER JOIN por_embudo USING (fecha)
      ORDER BY fecha"""
    return sql, _params(desde, hasta, extra)


def vista(client, tipo: str, desde: date, hasta: date, hoy: date, campana: str = "", solo_clic: bool = False) -> dict:
    """Total de filas y las primeras FILAS_VISTA para ver en pantalla (el resumen va completo)."""
    sql, params = consulta(client, tipo, desde, hasta, hoy, campana, solo_clic)
    config = bigquery.QueryJobConfig(query_parameters=params)
    if tipo == "resumen":
        filas = [dict(f.items()) for f in client.query(sql, job_config=config).result()]
        return {"total": len(filas), "filas": filas, "columnas": COLUMNAS[tipo]}
    resultado = client.query(sql, job_config=config).result(max_results=FILAS_VISTA)
    return {"total": resultado.total_rows, "filas": [dict(f.items()) for f in resultado], "columnas": COLUMNAS[tipo]}


def _celda(valor) -> str:
    if valor is None:
        return ""
    if isinstance(valor, float):
        return f"{valor:.2f}".rstrip("0").rstrip(".").replace(".", ",")
    texto = str(valor).replace("\r", " ").replace("\n", " ")
    if any(c in texto for c in ';"'):
        texto = '"' + texto.replace('"', '""') + '"'
    return texto


def csv_por_partes(client, tipo: str, desde: date, hasta: date, hoy: date, campana: str = "", solo_clic: bool = False):
    """
    Genera el CSV (; y BOM, decimales con coma para Excel en español) de a
    bloques, sin cargar todo en memoria. Máximo MAX_FILAS_CSV filas.
    """
    sql, params = consulta(client, tipo, desde, hasta, hoy, campana, solo_clic)
    resultado = client.query(sql, job_config=bigquery.QueryJobConfig(query_parameters=params)).result(
        page_size=50_000, max_results=MAX_FILAS_CSV)
    columnas = COLUMNAS[tipo]
    yield "﻿" + ";".join(t for _, t in columnas) + "\r\n"
    bloque = []
    for fila in resultado:
        bloque.append(";".join(_celda(fila[c]) for c, _ in columnas))
        if len(bloque) >= 5000:
            yield "\r\n".join(bloque) + "\r\n"
            bloque = []
    if bloque:
        yield "\r\n".join(bloque) + "\r\n"
