"""
gastos_sms.py — Control de gastos de SMS (Infobip).

  - Saldo: GET /account/1/balance de Infobip, en vivo y solo lectura
    ({"balance": 2383273.85, "currency": "COP"}). Infobip solo da el de hoy.
  - Gasto: Temporal.SmsInfobip (la copia de los logs de Infobip que hacen los
    jobs sms_infobip_sync). Costo de cada SMS = precio × partes (issue #41,
    infobip_sync.COSTO_SQL), en todos los estados: Infobip cobra también los
    que no se entregan. Días en hora de Colombia. La tabla empieza el
    05/10/2026: antes no hay gasto por SMS.
  - Envíos: un renglón por bulk_id de Infobip, con la campaña de
    Temporal.SmsLog cuando salió de la app. En octubre de 2026 casi todo
    (99,9 %) sale de otro sistema por el remitente 599982 y no tiene campaña:
    se muestra el primer texto del envío para reconocerlo.

Sin Flask ni base local: el cliente de BigQuery y el GET HTTP llegan como
parámetro.
"""

import calendar
from datetime import date, timedelta

from google.cloud import bigquery

from infobip_sync import COSTO_SQL, TABLA as TABLA_SMS_INFOBIP

TABLA_SMS_LOG = "capable-arbor-209819.Temporal.SmsLog"
TIMEOUT_SEGUNDOS = 30
DIAS_RITMO = 30          # ventana para el promedio diario que estima cuánto dura el saldo
MESES_HISTORIA = 12


class ErrorSms(Exception):
    """Infobip no respondió como se esperaba."""


def leer_saldo(api_key: str, base_url: str, http_get) -> dict:
    """{'saldo': 2383273.85, 'moneda': 'COP'} de la cuenta de Infobip."""
    base = base_url.strip().rstrip("/")
    if not base.startswith("http"):
        base = "https://" + base
    r = http_get(f"{base}/account/1/balance", headers={"Authorization": f"App {api_key}",
                 "Accept": "application/json"}, timeout=TIMEOUT_SEGUNDOS)
    try:
        datos = r.json()
    except ValueError:
        raise ErrorSms(f"account/balance: HTTP {r.status_code}, respuesta no es JSON")
    if r.status_code != 200 or "balance" not in datos:
        raise ErrorSms(f"account/balance: HTTP {r.status_code}")
    return {"saldo": float(datos["balance"]), "moneda": datos.get("currency") or ""}


# ─────────────────────────────────────────────────────────────────────────────
# BigQuery
# ─────────────────────────────────────────────────────────────────────────────

SQL_DIAS = f"""
  SELECT FORMAT_TIMESTAMP('%Y-%m-%d', sent_at, 'America/Bogota') AS fecha,
         COUNT(*) AS sms, SUM(IFNULL(partes, IF(LENGTH(texto) > 160, 2, 1))) AS partes,
         SUM({COSTO_SQL}) AS costo, COUNT(DISTINCT bulk_id) AS envios
  FROM `{TABLA_SMS_INFOBIP}`
  WHERE sent_at >= @desde
  GROUP BY 1 ORDER BY 1"""

_BASE_MES = f"""
  SELECT s.*, {COSTO_SQL} AS costo_sms, l.campana
  FROM `{TABLA_SMS_INFOBIP}` s
  LEFT JOIN (SELECT bulk_id, ANY_VALUE(campana) AS campana
             FROM `{TABLA_SMS_LOG}` WHERE IFNULL(bulk_id, '') != '' GROUP BY bulk_id) l USING (bulk_id)
  WHERE FORMAT_TIMESTAMP('%Y-%m', s.sent_at, 'America/Bogota') = @mes
    AND s.sent_at >= TIMESTAMP_SUB(TIMESTAMP(@inicio), INTERVAL 1 DAY)"""

SQL_ENVIOS = f"""
  SELECT IFNULL(NULLIF(bulk_id, ''), '(sin bulk_id)') AS bulk_id, NULLIF(ANY_VALUE(campana), '') AS campana,
         ANY_VALUE(sender) AS remitente, ARRAY_AGG(texto ORDER BY sent_at LIMIT 1)[OFFSET(0)] AS texto,
         COUNT(*) AS sms, SUM(costo_sms) AS costo,
         FORMAT_TIMESTAMP('%Y-%m-%d %H:%M', MIN(sent_at), 'America/Bogota') AS inicio
  FROM ({_BASE_MES}) GROUP BY 1 ORDER BY costo DESC"""

SQL_OPERADORES = f"""
  SELECT IFNULL(operador, 'Desconocido') AS operador, COUNT(*) AS sms, SUM(costo_sms) AS costo,
         COUNTIF(estado = 'DELIVERED') AS entregados
  FROM ({_BASE_MES}) GROUP BY 1 ORDER BY costo DESC"""


def leer_dias(client, desde: date) -> list:
    """[{'fecha', 'sms', 'partes', 'costo', 'envios'}] desde 'desde' (día de Colombia)."""
    config = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter("desde", "TIMESTAMP", f"{(desde - timedelta(days=1)).isoformat()} 00:00:00")])
    filas = [dict(f.items()) for f in client.query(SQL_DIAS, job_config=config).result()]
    return [f for f in filas if f["fecha"] >= desde.isoformat()]


def leer_mes(client, mes: str) -> dict:
    """{'envios': [...], 'operadores': [...]} del mes 'AAAA-MM'."""
    config = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter("mes", "STRING", mes),
        bigquery.ScalarQueryParameter("inicio", "STRING", f"{mes}-01 00:00:00")])
    return {n: [dict(f.items()) for f in client.query(sql, job_config=config).result()]
            for n, sql in (("envios", SQL_ENVIOS), ("operadores", SQL_OPERADORES))}


# ─────────────────────────────────────────────────────────────────────────────
# Cálculos (sin red)
# ─────────────────────────────────────────────────────────────────────────────

def dias_del_mes(mes: str) -> list:
    anio, m = (int(x) for x in mes.split("-"))
    return [date(anio, m, d).isoformat() for d in range(1, calendar.monthrange(anio, m)[1] + 1)]


def mes_anterior(mes: str) -> str:
    anio, m = (int(x) for x in mes.split("-"))
    return f"{anio - 1}-12" if m == 1 else f"{anio}-{m - 1:02d}"


def resumen_mes(dias: list, mes: str) -> dict:
    """Todos los días del mes 'AAAA-MM' (los que no tienen envíos en 0) y sus totales."""
    por_dia = {d: {"fecha": d, "sms": 0, "partes": 0, "costo": 0.0, "envios": 0} for d in dias_del_mes(mes)}
    for f in dias:
        if f["fecha"] in por_dia:
            por_dia[f["fecha"]].update(sms=f["sms"], partes=f["partes"] or 0, costo=float(f["costo"] or 0),
                                       envios=f["envios"])
    filas = list(por_dia.values())
    return {"mes": mes, "dias": filas,
            "sms": sum(f["sms"] for f in filas), "partes": sum(f["partes"] for f in filas),
            "costo": sum(f["costo"] for f in filas), "envios": sum(f["envios"] for f in filas)}


def acumulado_hasta_dia(dias: list, mes: str, dia: int) -> dict:
    """SMS y costo del mes hasta el día 'dia' inclusive (para comparar meses al mismo día)."""
    del_mes = [f for f in dias if f["fecha"].startswith(mes) and int(f["fecha"][8:10]) <= dia]
    return {"sms": sum(f["sms"] for f in del_mes), "costo": sum(float(f["costo"] or 0) for f in del_mes)}


def historia_meses(dias: list, hasta_mes: str, n: int = MESES_HISTORIA) -> list:
    """Los meses con datos de los últimos n hasta 'hasta_mes' inclusive, del más viejo al más nuevo."""
    meses = [hasta_mes]
    while len(meses) < n:
        meses.append(mes_anterior(meses[-1]))
    salida = []
    for mes in reversed(meses):
        del_mes = [f for f in dias if f["fecha"].startswith(mes)]
        if del_mes or mes == hasta_mes:
            salida.append({"mes": mes, "sms": sum(f["sms"] for f in del_mes),
                           "costo": sum(float(f["costo"] or 0) for f in del_mes)})
    return salida


def ritmo_diario(dias: list, hoy: date, dias_ventana: int = DIAS_RITMO) -> dict:
    """
    Gasto promedio por día calendario de los últimos 'dias_ventana' días sin
    contar hoy. Si la tabla empieza después, se promedia desde su primer día
    (no se cuentan como 0 los días anteriores a que existiera).
    """
    con_datos = sorted(f["fecha"] for f in dias)
    desde = (hoy - timedelta(days=dias_ventana)).isoformat()
    if con_datos and con_datos[0] > desde:
        desde = con_datos[0]
    n = (hoy - date.fromisoformat(desde)).days
    if n <= 0:
        return {"costo": 0.0, "sms": 0.0, "dias": 0}
    ventana = [f for f in dias if desde <= f["fecha"] < hoy.isoformat()]
    return {"costo": sum(float(f["costo"] or 0) for f in ventana) / n,
            "sms": sum(f["sms"] for f in ventana) / n, "dias": n}


def alcanza(saldo: float, ritmo_costo: float):
    """Días que dura el saldo al ritmo de gasto diario (None sin gasto)."""
    if saldo is None or ritmo_costo <= 0:
        return None
    return saldo / ritmo_costo
