"""
gastos_wolkvox.py — Control de gastos de Wolkvox (consumo del mes × tarifa).

Por cada servidor y día se piden a reports_manager.php estos reportes:

  - diagram_1_1  ya viene totalizado por día: calls e ivr_minutes (coma decimal).
  - diagram_8    una fila por TTS: se suman los credits.
  - diagram_7    una fila por reconocimiento (ASR): se suma time, en segundos.
                 La tarifa de ASR es por minuto: minutos = segundos / 60.
  - cdr_3        una fila por SMS enviado: se cuentan las filas.
  - cdr_8        NLP: se suman los créditos.

Cuando un reporte no tiene registros, Wolkvox responde 404 con
"Validate dates entered"; eso cuenta como 0, no como error.

Los reportes por fila pesan (unas 15.000 filas por día y servidor), por eso se
guarda el total de cada día y el mes se arma sumando días.

Sin Flask ni base local: la función que hace el GET llega como parámetro.
"""

import calendar
from datetime import date, datetime, timedelta

# Servidores del control de gastos (nombre en config.json, columna en la tabla).
SERVIDORES = [
    ("operacion-interna", "Operación interna"),
    ("qnt_digital", "Digital"),
]

# Campos guardados por día y servidor.
CAMPOS = ["llamadas", "ivr_minutos", "tts_creditos", "asr_segundos", "asr_reconocimientos",
          "sms", "nlp_creditos"]

# Ítems de la tabla de costos. "fuente" = campo del consumo del mes que da la
# cantidad (None = cantidad fija que se edita en la pestaña).
ITEMS_DEFECTO = [
    {"clave": "licencias", "nombre": "Licencias", "fuente": None, "cantidad": 4, "valor": 255601},
    {"clave": "licencias_digitales", "nombre": "Licencias digitales", "fuente": None, "cantidad": 4, "valor": 54900},
    {"clave": "whatsapp", "nombre": "Conector Whatsapp", "fuente": None, "cantidad": 1, "valor": 50000},
    {"clave": "chatbot", "nombre": "Chatbot", "fuente": None, "cantidad": 0, "valor": 8.90},
    {"clave": "nlp", "nombre": "NLP", "fuente": "nlp_creditos", "cantidad": None, "valor": 0.00217},
    {"clave": "tts", "nombre": "TTS", "fuente": "tts_creditos", "cantidad": None, "valor": 0.16},
    {"clave": "ivr", "nombre": "IVR", "fuente": "ivr_minutos", "cantidad": None, "valor": 36.34},
    {"clave": "asr", "nombre": "ASR", "fuente": "asr_minutos", "cantidad": None, "valor": 160},
    {"clave": "sms", "nombre": "SMS", "fuente": "sms", "cantidad": None, "valor": 5.2},
]

ENDPOINT = "{base}/api/v2/reports_manager.php?api={api}&date_ini={ini}&date_end={fin}"
TIMEOUT_SEGUNDOS = 180
SIN_DATOS = "validate dates entered"


class ErrorConsumo(Exception):
    """Un reporte de Wolkvox no se pudo leer; el día no se guarda."""


def _numero(valor) -> float:
    """'3475,22' / '356' / None -> float."""
    texto = str(valor if valor is not None else "").strip().replace(",", ".")
    try:
        return float(texto) if texto else 0.0
    except ValueError:
        return 0.0


def _base_url(servidor: dict) -> str:
    url = (servidor.get("url") or "").strip().rstrip("/")
    if not url.lower().startswith("http"):
        raise ErrorConsumo(f"El servidor '{servidor.get('name')}' no tiene una URL válida ({url!r}).")
    return url


def _filas_reporte(servidor: dict, api: str, fecha: str, http_get) -> list:
    """Filas de un reporte de un día. [] si Wolkvox dice que no hay registros."""
    d = date.fromisoformat(fecha).strftime("%Y%m%d")
    url = ENDPOINT.format(base=_base_url(servidor), api=api, ini=f"{d}000000", fin=f"{d}235959")
    headers = {"wolkvox-token": servidor.get("token") or ""}
    ultimo_error = ""
    for _ in range(2):
        try:
            r = http_get(url, headers=headers, timeout=TIMEOUT_SEGUNDOS)
        except Exception as e:
            ultimo_error = f"sin respuesta ({e})"
            continue
        try:
            datos = r.json()
        except ValueError:
            ultimo_error = f"HTTP {r.status_code}, respuesta no es JSON"
            continue
        if isinstance(datos, dict):
            if SIN_DATOS in str(datos.get("msg", "")).lower():
                return []
            if r.status_code != 200 or datos.get("error"):
                raise ErrorConsumo(f"{api}: HTTP {r.status_code} {datos.get('error') or ''} {datos.get('msg') or ''}".strip())
            datos = datos.get("data", [])
        return datos if isinstance(datos, list) else []
    raise ErrorConsumo(f"{api}: {ultimo_error}")


def consumo_dia(servidor: dict, fecha: str, http_get) -> dict:
    """Totales de un día (AAAA-MM-DD) para un servidor. Lanza ErrorConsumo."""
    return consumo_dia_con_detalle(servidor, fecha, http_get)[0]


def detalle_llamadas(tts: list, asr: list) -> list:
    """
    TTS y ASR de un día sumados por llamada (conn_id), para el costo exacto de
    cada llamada en el tablero de robots. diagram_8 trae una fila por cada vez
    que el robot habla y diagram_7 una por cada vez que escucha; los dos traen
    conn_id (el CONN_ID del CDR sin el prefijo "ivr."). Filas sin conn_id
    quedan en conn_id "" para que los totales cuadren con el día.
    """
    por_llamada = {}
    vacio = {"tts_creditos": 0.0, "tts_caracteres": 0, "tts_mensajes": 0,
             "asr_segundos": 0.0, "asr_reconocimientos": 0}
    for f in tts:
        d = por_llamada.setdefault(str(f.get("conn_id") or "").strip(), dict(vacio))
        d["tts_creditos"] += _numero(f.get("credits"))
        d["tts_caracteres"] += int(_numero(f.get("characters")))
        d["tts_mensajes"] += 1
    for f in asr:
        d = por_llamada.setdefault(str(f.get("conn_id") or "").strip(), dict(vacio))
        d["asr_segundos"] += _numero(f.get("time"))
        d["asr_reconocimientos"] += 1
    return [{"conn_id": k, **v} for k, v in por_llamada.items()]


def consumo_dia_con_detalle(servidor: dict, fecha: str, http_get) -> tuple:
    """(totales del día, detalle por llamada). Mismas consultas que consumo_dia."""
    ivr = _filas_reporte(servidor, "diagram_1_1", fecha, http_get)
    tts = _filas_reporte(servidor, "diagram_8", fecha, http_get)
    asr = _filas_reporte(servidor, "diagram_7", fecha, http_get)
    sms = _filas_reporte(servidor, "cdr_3", fecha, http_get)
    nlp = _filas_reporte(servidor, "cdr_8", fecha, http_get)
    return _totales(ivr, tts, asr, sms, nlp), detalle_llamadas(tts, asr)


def _totales(ivr, tts, asr, sms, nlp) -> dict:
    return {
        "llamadas": int(sum(_numero(f.get("calls")) for f in ivr)),
        "ivr_minutos": round(sum(_numero(f.get("ivr_minutes")) for f in ivr), 2),
        "tts_creditos": sum(_numero(f.get("credits")) for f in tts),
        "asr_segundos": sum(_numero(f.get("time")) for f in asr),
        "asr_reconocimientos": len(asr),
        "sms": len(sms),
        "nlp_creditos": sum(_numero(f.get("total_credits", f.get("credits"))) for f in nlp),
    }


def dias_del_mes(mes: str, hasta: date) -> list:
    """Días (AAAA-MM-DD) del mes 'AAAA-MM' que van hasta 'hasta' inclusive."""
    anio, m = (int(x) for x in mes.split("-"))
    ultimo = date(anio, m, calendar.monthrange(anio, m)[1])
    fin = min(ultimo, hasta)
    dia, dias = date(anio, m, 1), []
    while dia <= fin:
        dias.append(dia.isoformat())
        dia += timedelta(days=1)
    return dias


def resumen_mes(filas: list) -> dict:
    """
    filas: dicts con servidor + CAMPOS (uno por día y servidor).
    Devuelve por columna (cada servidor y 'total') los totales del mes,
    los minutos de ASR y el promedio por llamada.
    """
    columnas = {nombre: dict.fromkeys(CAMPOS, 0) for nombre, _ in SERVIDORES}
    columnas["total"] = dict.fromkeys(CAMPOS, 0)
    dias = {nombre: 0 for nombre, _ in SERVIDORES}
    for f in filas:
        if f["servidor"] not in columnas:
            continue
        dias[f["servidor"]] += 1
        for c in CAMPOS:
            columnas[f["servidor"]][c] += f.get(c) or 0
            columnas["total"][c] += f.get(c) or 0
    for col in columnas.values():
        col["asr_minutos"] = col["asr_segundos"] / 60
        col["prom_llamada_min"] = col["ivr_minutos"] / col["llamadas"] if col["llamadas"] else 0
        col["prom_llamada_seg"] = col["prom_llamada_min"] * 60
    return {"columnas": columnas, "dias": dias}


def calcular_costos(total: dict, items: list) -> dict:
    """total: columna 'total' de resumen_mes. items: dicts como ITEMS_DEFECTO."""
    filas, suma = [], 0.0
    for it in items:
        cantidad = total.get(it["fuente"], 0) if it.get("fuente") else (it.get("cantidad") or 0)
        valor = it.get("valor") or 0
        subtotal = cantidad * valor
        suma += subtotal
        filas.append({**it, "cantidad": cantidad, "valor": valor, "total": subtotal})
    return {"items": filas, "total": suma}


def dias_pendientes(mes: str, guardados: set, hoy: date) -> list:
    """Días del mes ya cerrados (antes de hoy) que no están en 'guardados'."""
    return [d for d in dias_del_mes(mes, hoy - timedelta(days=1)) if d not in guardados]


def mes_actual(ahora: datetime) -> str:
    return ahora.strftime("%Y-%m")


# ─────────────────────────────────────────────────────────────────────────────
# Costos diarios en BigQuery (tablero de robots en Looker Studio)
# ─────────────────────────────────────────────────────────────────────────────

TABLA_BQ = "capable-arbor-209819.Operacion_Analitica.Gastos_Wolkvox_Diario"
TABLA_LLAMADAS_BQ = "capable-arbor-209819.Operacion_Analitica.Wolkvox_Consumo_Llamada"

# Servicios variables: (clave de la tarifa, campo de consumo, divisor).
# ASR se cobra por minuto y se guarda en segundos. Licencias y conector son
# fijos del mes: no van por día. SMS no es del robot: se guarda aparte y no
# suma en costo_robot.
SERVICIOS_BQ = [
    ("ivr", "ivr_minutos", 1),
    ("tts", "tts_creditos", 1),
    ("asr", "asr_segundos", 60),
    ("nlp", "nlp_creditos", 1),
    ("sms", "sms", 1),
]
SERVICIOS_ROBOT = ("ivr", "tts", "asr", "nlp")


def filas_costos_bq(filas: list, tarifas: list) -> list:
    """
    filas: dicts con fecha, servidor y CAMPOS (uno por día y servidor).
    tarifas: dicts como ITEMS_DEFECTO (clave, valor).
    Devuelve una fila por día y servidor con consumo, tarifa y costo de cada
    servicio, y costo_robot = IVR + TTS + ASR + NLP.
    """
    valor = {t["clave"]: float(t.get("valor") or 0) for t in tarifas}
    salida = []
    for f in filas:
        fila = {"fecha": f["fecha"], "servidor": f["servidor"]}
        for c in CAMPOS:
            fila[c] = f.get(c) or 0
        for clave, campo, divisor in SERVICIOS_BQ:
            fila[f"tarifa_{clave}"] = valor.get(clave, 0.0)
            fila[f"costo_{clave}"] = round((f.get(campo) or 0) / divisor * valor.get(clave, 0.0), 2)
        fila["costo_robot"] = round(sum(fila[f"costo_{c}"] for c in SERVICIOS_ROBOT), 2)
        salida.append(fila)
    return salida


def subir_costos_bq(client, filas_bq: list) -> int:
    """
    Reemplaza en TABLA_BQ los días y servidores de filas_bq (MERGE por fecha y
    servidor). client: google.cloud.bigquery.Client. Devuelve filas subidas.
    """
    if not filas_bq:
        return 0
    import pandas as pd
    from google.cloud import bigquery

    df = pd.DataFrame(filas_bq)
    df["fecha"] = pd.to_datetime(df["fecha"]).dt.date
    df["actualizado_en"] = pd.Timestamp.now(tz="America/Bogota")
    tmp = TABLA_BQ + "_tmp"
    client.load_table_from_dataframe(
        df, tmp, job_config=bigquery.LoadJobConfig(write_disposition="WRITE_TRUNCATE")
    ).result()
    columnas = list(df.columns)
    client.query(f"""
        CREATE TABLE IF NOT EXISTS `{TABLA_BQ}`
        OPTIONS(description='Consumo y costo variable de Wolkvox por día y servidor (pestaña Gastos Wolkvox). costo_robot = IVR + TTS + ASR + NLP.')
        AS SELECT * FROM `{tmp}` WHERE FALSE
    """).result()
    client.query(f"""
        MERGE `{TABLA_BQ}` T USING `{tmp}` S
        ON T.fecha = S.fecha AND T.servidor = S.servidor
        WHEN MATCHED THEN UPDATE SET {", ".join(f"{c} = S.{c}" for c in columnas if c not in ("fecha", "servidor"))}
        WHEN NOT MATCHED THEN INSERT ({", ".join(columnas)}) VALUES ({", ".join(f"S.{c}" for c in columnas)})
    """).result()
    client.delete_table(tmp, not_found_ok=True)
    return len(df)


def subir_detalle_bq(client, fecha: str, servidor: str, detalle: list) -> int:
    """
    Reemplaza en TABLA_LLAMADAS_BQ el detalle por llamada de un día y servidor
    (salida de detalle_llamadas). client: google.cloud.bigquery.Client.
    """
    import pandas as pd
    from google.cloud import bigquery

    esquema = [
        bigquery.SchemaField("fecha", "DATE"), bigquery.SchemaField("servidor", "STRING"),
        bigquery.SchemaField("conn_id", "STRING"), bigquery.SchemaField("tts_creditos", "FLOAT"),
        bigquery.SchemaField("tts_caracteres", "INTEGER"), bigquery.SchemaField("tts_mensajes", "INTEGER"),
        bigquery.SchemaField("asr_segundos", "FLOAT"), bigquery.SchemaField("asr_reconocimientos", "INTEGER"),
        bigquery.SchemaField("actualizado_en", "TIMESTAMP"),
    ]
    tabla = bigquery.Table(TABLA_LLAMADAS_BQ, schema=esquema)
    tabla.time_partitioning = bigquery.TimePartitioning(field="fecha")
    tabla.description = ("TTS y ASR de Wolkvox por llamada (diagram_8 y diagram_7 por conn_id). "
                         "Lo llena la tarea de Gastos Wolkvox. conn_id = CONN_ID del CDR sin 'ivr.'.")
    client.create_table(tabla, exists_ok=True)
    client.query(f"DELETE FROM `{TABLA_LLAMADAS_BQ}` WHERE fecha = '{fecha}' AND servidor = '{servidor}'").result()
    if not detalle:
        return 0
    df = pd.DataFrame(detalle)
    df.insert(0, "servidor", servidor)
    df.insert(0, "fecha", pd.to_datetime(fecha).date())
    df["actualizado_en"] = pd.Timestamp.now(tz="America/Bogota")
    client.load_table_from_dataframe(
        df[[c.name for c in esquema]], TABLA_LLAMADAS_BQ,
        job_config=bigquery.LoadJobConfig(schema=esquema, write_disposition="WRITE_APPEND"),
    ).result()
    return len(df)
