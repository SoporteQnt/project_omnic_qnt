"""
positivos_sms.py — SMS › Positivos (issue #55).

Un SMS es positivo cuando, después de recibirlo, el cliente responde:
  - clic: hizo clic en el link del SMS (Clicks > 0 en Mensajeria.Mensajeria_SMS;
    el clic es de ese mismo SMS).
  - inbound: llamó a la línea (QNT_Comercial.inbound_qnt, skill 9057 opción 1:
    llamadas entrantes reales, una fila por llamada, con contacto_c; ~1.000 al
    mes). No se usa Gestion_Oportunidad__c 'LLAMADA INBOUND': ~60 mil al mes y
    el 63 % son 'NO CONTESTA'/'BUZÓN', no son llamadas del cliente.
  - whatsapp: escribió por WhatsApp (Gestion_Oportunidad__c, Canal__c =
    'WHATSAPP INBOUND'; el canal está apagado desde octubre de 2026, por eso
    trae pocos).
  - pago: pagó después del SMS (SalesForce.Registro_Pago__c, última versión de
    cada Id, sin ANULADO, Valor_Pago__c > 0; Fecha_Pago__c solo trae la fecha,
    sin hora, así que un pago del mismo día cuenta). Cada pago va a un SMS; el
    valor es la suma de los pagos de ese SMS. Antes salía del intradía, que
    trae muchos menos (1–19 oct 2026: 342 vs 1.233 clientes).

Reglas (definidas por jcdelgadillo 19/10/2026):
  - La respuesta cuenta solo si cae en el mismo mes del SMS, después del SMS.
  - Solo cuenta en SMS que apuntaban a esa estrategia (destino = sufijo del
    Id Mensaje): llamada → PBX/OPBX, WhatsApp → WS, pago → PAG, clic → LAN/LAND/
    DIAG (landing). Los SMS sin sufijo no cuentan para nada.
  - Si el cliente recibió 2 o más de esos SMS antes de responder, la respuesta
    se le asigna al último (también si ese último quedó fuera de las fechas
    del filtro: entonces no cuenta en el filtro).
  - Solo SMS entregados (Status = 'Delivered') con Contacto__c.

Mensajeria.Mensajeria_SMS se carga a mano a primera hora con el día anterior,
así que el día de hoy (y a veces ayer) todavía no aparece. Las fechas del
filtro deben estar dentro de un mismo mes. Meses cerrados: la operación sale de Tablas_Mensuales.Campanas_intradia_AAAA_MM (foto de fin de mes).

Operación = la del cliente en el intradía (el Segmento del SMS dice "COBRO
DIRECTO" en los satélites, no sirve para agrupar). Campaña = nombre del envío
sin la fecha ("APOYO 1 DIG ESP 16-10-2026 SMS" → "APOYO 1 DIG ESP").

Sin Flask ni base local: el cliente de BigQuery llega como parámetro.
"""

import io
import logging
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime

import pytz
from google.cloud import bigquery

from dashboard_marcador import _GRUPO_OPERACION_SQL, GRUPOS_OPERACION, SIN_OPERACION, leer_operacion, _ejecutar

logger = logging.getLogger(__name__)

P = "capable-arbor-209819"
COLOMBIA_TZ = pytz.timezone("America/Bogota")
TABLA_SMS = f"{P}.Mensajeria.Mensajeria_SMS"
TABLA_GESTIONES = f"{P}.SalesForce.Gestion_Oportunidad__c"
TABLA_PAGOS = f"{P}.SalesForce.Registro_Pago__c"
TABLA_INBOUND = f"{P}.QNT_Comercial.inbound_qnt"  # vista; fecha_llamada / hora_llamada en hora Colombia
# Copia en tabla de la misma vista (mismas columnas). La vista es un EXTERNAL_QUERY a MySQL del IVR:
# si esa conexión se cae (07/12/2026: «Access denied for user 'root'», la copia llega al 05/12) se lee
# la copia, para que el Ciclo de clientes, Terminator y SMS › Positivos no fallen enteros.
TABLA_INBOUND_COPIA = f"{P}.Operacion_Analitica.inbound_qnt"
INBOUND_REVISION_SEGUNDOS = 600
_inbound_estado = {"hasta": 0.0, "tabla": TABLA_INBOUND}
_inbound_lock = threading.Lock()


def tabla_inbound() -> str:
    """La vista inbound_qnt si responde; si no, la copia de Operacion_Analitica. Se revisa con un
    dry run (gratis, ~1 s) y la respuesta se guarda INBOUND_REVISION_SEGUNDOS."""
    with _inbound_lock:
        if time.time() < _inbound_estado["hasta"]:
            return _inbound_estado["tabla"]
        tabla = TABLA_INBOUND
        try:
            from conexion_bigquery import get_bigquery_client
            get_bigquery_client().query(f"SELECT id_llamada FROM `{TABLA_INBOUND}` LIMIT 1",
                                        job_config=bigquery.QueryJobConfig(dry_run=True, use_query_cache=False))
        except Exception as e:
            if "EXTERNAL_QUERY" in str(e) or "inbound_qnt" in str(e):
                logger.warning(f"inbound_qnt: la vista no responde (MySQL del IVR); se usa {TABLA_INBOUND_COPIA}. {str(e)[:200]}")
                tabla = TABLA_INBOUND_COPIA
            else:
                logger.warning(f"inbound_qnt: no se pudo revisar la vista ({str(e)[:200]}); se deja la vista")
        _inbound_estado.update(hasta=time.time() + INBOUND_REVISION_SEGUNDOS, tabla=tabla)
        return tabla


INBOUND_SKILL, INBOUND_OPCION = "9057", "1"  # línea de clientes (definido por jcdelgadillo 19/10/2026)

SENALES = {  # clave → (nombre, descripción)
    "clic": ("Clic en el link", "Hizo clic en el link de un SMS de landing (LAN/LAND/DIAG)"),
    "inbound": ("Llamada inbound", "Llamó a la línea después de un SMS PBX u OPBX (inbound_qnt, skill 9057 opción 1)"),
    "whatsapp": ("WhatsApp", "Escribió por WhatsApp después de un SMS WS (gestión WHATSAPP INBOUND)"),
    "pago": ("Pago", "Pagó después de un SMS PAG (Registro_Pago__c, sin anulados)"),
}
CANALES = {"whatsapp": "WHATSAPP INBOUND"}
DESTINO_DE = {"inbound": ("PBX", "OPBX"), "whatsapp": ("WS",), "pago": ("PAG",)}  # respuesta → destinos del SMS que la cuentan
DESTINOS_LANDING = ("LAN", "LAND", "DIAG")  # el clic solo cuenta en estos (es el link de ese mismo SMS)
_COND_DESTINO = "(e.tipo = 'inbound' AND s.destino IN ('PBX', 'OPBX')) OR (e.tipo = 'whatsapp' AND s.destino IN ('WS')) OR (e.tipo = 'pago' AND s.destino IN ('PAG'))"  # cada respuesta solo cuenta en SMS de sus destinos
_LANDING_SQL = ", ".join(f"'{d}'" for d in DESTINOS_LANDING)
_DESTINO_SQL = "REGEXP_EXTRACT(UPPER(IFNULL(Id_Mensaje_, '')), r'-([A-Z]+)\\d*$')"
MAX_PERSONAS = 2000
CACHE_SEGUNDOS = 600

_cache = {}
_cache_lock = threading.Lock()


class FiltroInvalido(ValueError):
    """Fechas fuera de las reglas (otro mes, al revés o en el futuro)."""


def _tabla_intradia(mes: date) -> str:
    hoy = datetime.now(COLOMBIA_TZ).date()
    if (mes.year, mes.month) == (hoy.year, hoy.month):
        return f"{P}.Campanas.Campanas_intradia"
    return f"{P}.Tablas_Mensuales.Campanas_intradia_{mes:%Y_%m}"


def validar_fechas(desde: date, hasta: date) -> None:
    hoy = datetime.now(COLOMBIA_TZ).date()
    if desde > hasta:
        raise FiltroInvalido("La fecha 'desde' es posterior a 'hasta'.")
    if (desde.year, desde.month) != (hasta.year, hasta.month):
        raise FiltroInvalido("Las fechas deben estar dentro del mismo mes (las respuestas cuentan en el mes del SMS).")
    if desde > hoy:
        raise FiltroInvalido("La fecha 'desde' está en el futuro.")


# Nombre del envío. Algunos meses traen muchos SMS sin Communication_Name (julio 2026: 2,7 de 11 millones):
# esos toman la descripción y el Id de campaña, para no perderlos (un envío NULL no cruza con sus respuestas).
_ENVIO_SQL = ("IFNULL(NULLIF(TRIM(Communication_Name), ''), CONCAT('(Sin nombre) ', "
              "UPPER(TRIM(IFNULL(DESCRIPCION_CAMPANA, ''))), ' · ', IFNULL(Id_campana, '')))")


def campana_sql(col: str) -> str:
    """Nombre del envío sin la fecha ni el 'SMS' final ('… 16-10-2026 SMS' o '…_2026_07_01 SMS')."""
    return (f"TRIM(REGEXP_REPLACE(IFNULL({col}, ''), "
            f"r'(\\s*\\d{{1,2}}-\\d{{1,2}}-\\d{{4}}|[_\\s]*\\d{{4}}_\\d{{2}}_\\d{{2}}).*$', ''))")


def _sql_base(intradia: str) -> str:
    """
    CTEs comunes. Parámetros: @desde, @hasta (fechas de SMS del filtro),
    @mes_ini, @mes_fin (primer día del mes y del siguiente).
    sms_mes = todos los SMS entregados del mes (para saber cuál fue el último
    antes de cada respuesta); sms = los del filtro.
    """
    grupo_i = _GRUPO_OPERACION_SQL.replace("Operado_Por__c", "i.Operado_Por__c")
    return f"""
WITH sms_mes AS (
  SELECT Contacto__c AS cli, {_ENVIO_SQL} AS envio, {campana_sql(_ENVIO_SQL)} AS campana,
         IFNULL(Id_Mensaje_, '') AS id_mensaje, {_DESTINO_SQL} AS destino, CAST(`To` AS STRING) AS telefono, Done_At AS dia,
         IFNULL(SAFE.PARSE_DATETIME('%d/%m/%Y %H:%M:%S', Communication_Start_Date), DATETIME(Done_At)) AS ts,
         IF({_DESTINO_SQL} IN ({_LANDING_SQL}), CAST(IFNULL(Clicks, 0) AS INT64), 0) AS clics
  FROM `{TABLA_SMS}`
  WHERE Done_At >= @mes_ini AND Done_At < @mes_fin AND Status = 'Delivered' AND IFNULL(Contacto__c, '') != ''
),
sms AS (SELECT * FROM sms_mes WHERE dia BETWEEN @desde AND @hasta),
intra AS (
  SELECT i.Contacto__c AS cli, i.NombreCompleto AS nombre, IFNULL(i.Operado_Por__c, '') AS operador, {grupo_i} AS grupo,
  FROM `{intradia}` i
  WHERE i.Contacto__c IN (SELECT DISTINCT cli FROM sms)
),
ev AS (
  SELECT contacto_c AS cli, 'inbound' AS tipo,
         SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', CONCAT(fecha_llamada, ' ', hora_llamada)) AS ts, CAST(NULL AS FLOAT64) AS valor
  FROM (SELECT DISTINCT id_llamada, contacto_c, fecha_llamada, hora_llamada FROM `{tabla_inbound()}`
        WHERE fecha_llamada >= CAST(@desde AS STRING) AND fecha_llamada < CAST(@mes_fin AS STRING)
          AND skill = '{INBOUND_SKILL}' AND opcion = '{INBOUND_OPCION}'
          AND contacto_c IN (SELECT DISTINCT cli FROM sms))
  UNION ALL
  SELECT Contacto__c, 'whatsapp', DATETIME(Fecha_Gestion__c, 'America/Bogota'), NULL
  FROM `{TABLA_GESTIONES}`
  WHERE Fecha_Gestion__c >= TIMESTAMP(DATETIME(@desde), 'America/Bogota')
    AND Fecha_Gestion__c < LEAST(TIMESTAMP(DATETIME(@mes_fin), 'America/Bogota'), CURRENT_TIMESTAMP())
    AND UPPER(Canal__c) = '{CANALES["whatsapp"]}'
    AND Contacto__c IN (SELECT DISTINCT cli FROM sms)
  UNION ALL
  SELECT cli, 'pago', DATETIME(fecha, TIME '23:59:59'), valor
  FROM (SELECT Contacto__c AS cli, SAFE_CAST(SUBSTR(Fecha_Pago__c, 1, 10) AS DATE) AS fecha, Valor_Pago__c AS valor,
               Estado__c, IsDeleted
        FROM `{TABLA_PAGOS}`
        WHERE Fecha_Pago__c >= CAST(@desde AS STRING) AND Fecha_Pago__c < CAST(@mes_fin AS STRING)
          AND Contacto__c IN (SELECT DISTINCT cli FROM sms)
        QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC) = 1)
  WHERE IFNULL(Estado__c, '') != 'ANULADO' AND NOT IFNULL(IsDeleted, FALSE) AND valor > 0 AND fecha IS NOT NULL
),
-- Cada respuesta va al último SMS del mes anterior a ella que apuntaba a esa estrategia.
atrib AS (
  SELECT e.cli, e.tipo, e.ts AS ts_ev, e.valor, s.envio, s.ts AS ts_sms
  FROM ev e JOIN sms_mes s ON s.cli = e.cli AND s.ts < e.ts
    AND ({_COND_DESTINO})
  QUALIFY ROW_NUMBER() OVER (PARTITION BY e.cli, e.tipo, e.ts ORDER BY s.ts DESC, s.envio DESC) = 1
),
resp AS (
  SELECT cli, envio, ts_sms,
         COUNTIF(tipo = 'inbound') AS n_inbound, MIN(IF(tipo = 'inbound', ts_ev, NULL)) AS primera_inbound,
         COUNTIF(tipo = 'whatsapp') AS n_whatsapp, MIN(IF(tipo = 'whatsapp', ts_ev, NULL)) AS primera_whatsapp,
         COUNTIF(tipo = 'pago') > 0 AS pago, COUNTIF(tipo = 'pago') AS n_pagos,
         MIN(IF(tipo = 'pago', DATE(ts_ev), NULL)) AS fecha_pago, SUM(IF(tipo = 'pago', valor, 0)) AS valor_pago
  FROM atrib GROUP BY cli, envio, ts_sms
),
-- Un renglón por cliente × SMS del filtro (un mismo envío puede repetir cliente: se deja uno).
sms1 AS (
  SELECT * FROM sms
  QUALIFY ROW_NUMBER() OVER (PARTITION BY cli, envio, ts ORDER BY clics DESC, telefono) = 1
),
pos AS (
  SELECT s.cli, s.envio, s.campana, s.id_mensaje, s.destino, s.telefono, s.ts AS ts_sms, s.clics,
         IFNULL(r.n_inbound, 0) AS n_inbound, r.primera_inbound,
         IFNULL(r.n_whatsapp, 0) AS n_whatsapp, r.primera_whatsapp, IFNULL(r.pago, FALSE) AS pago,
         IFNULL(i.grupo, '{SIN_OPERACION}') AS grupo, IFNULL(i.operador, '') AS operador, i.nombre,
         IFNULL(r.n_pagos, 0) AS n_pagos, r.fecha_pago, r.valor_pago
  FROM sms1 s
  LEFT JOIN resp r ON r.cli = s.cli AND r.envio = s.envio AND r.ts_sms = s.ts
  LEFT JOIN intra i ON i.cli = s.cli
)"""


_FILTRO_OP = """
  AND (@sin_filtro_op OR (grupo IN UNNEST(@op_grupos)) OR (operador IN UNNEST(@op_operadores))
       OR (@op_sin AND grupo = '{sin}'))
  AND (@campana = '' OR campana = @campana)""".replace("{sin}", SIN_OPERACION)


def _sql_positivos(intradia):
    return _sql_base(intradia) + f"""
SELECT cli AS Contacto__c, nombre, telefono, operador, grupo, campana, envio, id_mensaje,
       destino,
       FORMAT_DATETIME('%Y-%m-%d %H:%M', ts_sms) AS fecha_sms, clics, n_inbound,
       FORMAT_DATETIME('%Y-%m-%d %H:%M', primera_inbound) AS primera_inbound, n_whatsapp,
       FORMAT_DATETIME('%Y-%m-%d %H:%M', primera_whatsapp) AS primera_whatsapp, pago,
       n_pagos, IF(pago, CAST(fecha_pago AS STRING), NULL) AS fecha_pago, IF(pago, valor_pago, NULL) AS valor_pago
FROM pos
WHERE (clics > 0 OR n_inbound > 0 OR n_whatsapp > 0 OR pago) {_FILTRO_OP}
ORDER BY ts_sms DESC, cli"""


# inbound_qnt es una vista que lee MySQL en vivo (EXTERNAL_QUERY): si su conexión falla (07/12/2026: MySQL
# rechazó la clave de root) cae toda consulta que la use. Con esta tabla vacía de las mismas columnas la
# consulta corre igual, solo sin el positivo «llamó a la línea» (Ciclo la usa para no caerse entero).
_INBOUND_VACIO = ("(SELECT " + ", ".join(f"CAST(NULL AS STRING) AS {c}" for c in (
    "id_llamada", "contacto_c", "fecha_llamada", "hora_llamada", "skill", "opcion")) + " FROM UNNEST([1]) WHERE FALSE)")


def sin_inbound(sql: str) -> str:
    """La misma consulta sin leer la vista inbound_qnt (n_inbound queda en 0)."""
    return sql.replace(f"`{TABLA_INBOUND}`", _INBOUND_VACIO)


def falla_inbound(error) -> bool:
    """¿El error de BigQuery es de la vista inbound_qnt (su conexión a MySQL)?"""
    return TABLA_INBOUND.split(".", 1)[1] in str(error)


def _sql_campanas(intradia):
    """Entregados, clientes y clientes con cada señal por grupo × campaña (para la tabla de performance),
    más un renglón de total (grupo y campaña NULL) con los clientes sin repetir."""
    return _sql_base(intradia) + f"""
SELECT grupo, campana, COUNT(DISTINCT envio) AS envios, COUNT(*) AS entregados, COUNT(DISTINCT cli) AS clientes,
       COUNT(DISTINCT IF(clics > 0, cli, NULL)) AS clic, COUNT(DISTINCT IF(n_inbound > 0, cli, NULL)) AS inbound,
       COUNT(DISTINCT IF(n_whatsapp > 0, cli, NULL)) AS whatsapp, COUNT(DISTINCT IF(pago, cli, NULL)) AS pago,
       COUNT(DISTINCT IF(clics > 0 OR n_inbound > 0 OR n_whatsapp > 0 OR pago, cli, NULL)) AS positivos,
       {", ".join(f"COUNT(DISTINCT IF(destino IN ({', '.join(repr(x) for x in d)}), cli, NULL)) AS clientes_{t}" for t, d in DESTINO_DE.items())},
       COUNT(DISTINCT IF(destino IN ({_LANDING_SQL}), cli, NULL)) AS clientes_landing,
       STRING_AGG(DISTINCT destino, ', ') AS destinos
FROM pos WHERE TRUE {_FILTRO_OP}
GROUP BY GROUPING SETS ((grupo, campana), ())"""


_SQL_FRESCURA = f"SELECT MAX(Done_At) AS ultimo_dia FROM `{TABLA_SMS}` WHERE Done_At >= DATE_SUB(CURRENT_DATE('America/Bogota'), INTERVAL 10 DAY)"
_SQL_LISTA_CAMPANAS = f"""
SELECT {campana_sql(_ENVIO_SQL)} AS campana, COUNT(*) AS entregados
FROM `{TABLA_SMS}` WHERE Done_At BETWEEN @desde AND @hasta AND Status = 'Delivered'
GROUP BY campana ORDER BY entregados DESC"""


def _params(desde, hasta, operacion="", campana=""):
    grupos, operadores, sin, _ = leer_operacion(operacion)
    mes_ini = desde.replace(day=1)
    mes_fin = date(mes_ini.year + (mes_ini.month == 12), mes_ini.month % 12 + 1, 1)
    return [
        bigquery.ScalarQueryParameter("desde", "DATE", desde),
        bigquery.ScalarQueryParameter("hasta", "DATE", hasta),
        bigquery.ScalarQueryParameter("mes_ini", "DATE", mes_ini),
        bigquery.ScalarQueryParameter("mes_fin", "DATE", mes_fin),
        bigquery.ScalarQueryParameter("sin_filtro_op", "BOOL", not (grupos or operadores or sin)),
        bigquery.ArrayQueryParameter("op_grupos", "STRING", sorted(grupos)),
        bigquery.ArrayQueryParameter("op_operadores", "STRING", sorted(operadores)),
        bigquery.ScalarQueryParameter("op_sin", "BOOL", sin),
        bigquery.ScalarQueryParameter("campana", "STRING", (campana or "").strip()),
    ]


def _con_cache(clave, funcion, refrescar=False):
    ahora = time.time()
    with _cache_lock:
        guardado = _cache.get(clave)
        if guardado and not refrescar and ahora - guardado[0] < CACHE_SEGUNDOS:
            return guardado[1]
    valor = funcion()
    with _cache_lock:
        _cache[clave] = (ahora, valor)
        for k in [k for k, (t, _) in _cache.items() if ahora - t > CACHE_SEGUNDOS]:
            _cache.pop(k, None)
    return valor


def _consultar(client, desde, hasta, operacion, campana, refrescar=False):
    validar_fechas(desde, hasta)
    intradia = _tabla_intradia(desde)
    params = _params(desde, hasta, operacion, campana)

    def correr():
        with ThreadPoolExecutor(max_workers=4) as pool:
            f_pos = pool.submit(_ejecutar, client, _sql_positivos(intradia), params)
            f_camp = pool.submit(_ejecutar, client, _sql_campanas(intradia), params)
            f_lista = pool.submit(_ejecutar, client, _SQL_LISTA_CAMPANAS, params[:2])
            f_fresca = pool.submit(_ejecutar, client, _SQL_FRESCURA, [])
            return {"positivos": f_pos.result(), "campanas": f_camp.result(),
                    "lista_campanas": f_lista.result(), "ultimo_dia": (f_fresca.result() or [{}])[0].get("ultimo_dia")}

    clave = (desde.isoformat(), hasta.isoformat(), operacion or "", campana or "")
    return _con_cache(clave, correr, refrescar)


def senales_de(fila) -> list:
    return [k for k, ok in (("clic", fila.get("clics")), ("inbound", fila.get("n_inbound")),
                            ("whatsapp", fila.get("n_whatsapp")), ("pago", fila.get("pago"))) if ok]


def _tasa(parte, total):
    return round(parte / total * 100, 2) if total else 0


def resumen(client, desde: date, hasta: date, operacion: str = "", campana: str = "", refrescar: bool = False) -> dict:
    """Datos de la pestaña: totales, tarjetas por operación, tortas por campaña, tabla por campaña y personas."""
    datos = _consultar(client, desde, hasta, operacion, campana, refrescar)
    filas = datos["positivos"]
    camp = [c for c in datos["campanas"] if c["grupo"] is not None]
    total = next((c for c in datos["campanas"] if c["grupo"] is None), {})
    tot = {k: total.get(k) or 0 for k in ("envios", "entregados", "clientes", "positivos")}
    # Base de cada señal: clientes que recibieron un SMS de ese destino (el clic, todos).
    tot["base"] = {"clic": total.get("clientes_landing") or 0,
                   **{s: total.get(f"clientes_{s}") or 0 for s in DESTINO_DE}}
    clientes_pos = {f["Contacto__c"] for f in filas}
    por_senal = {k: len({f["Contacto__c"] for f in filas if k in senales_de(f)}) for k in SENALES}
    valor_pagos = sum(f["valor_pago"] or 0 for f in filas if f["pago"])  # cada pago va a un solo SMS

    grupos = {g: {"grupo": g, "total": set(), "clic": set(), "inbound": set(), "whatsapp": set(), "pago": set(),
                  "campanas": defaultdict(set)} for g in GRUPOS_OPERACION + [SIN_OPERACION]}
    for f in filas:
        g = grupos.setdefault(f["grupo"], {"grupo": f["grupo"], "total": set(), "clic": set(), "inbound": set(),
                                            "whatsapp": set(), "pago": set(), "campanas": defaultdict(set)})
        g["total"].add(f["Contacto__c"])
        for s in senales_de(f):
            g[s].add(f["Contacto__c"])
        g["campanas"][f["campana"] or "Sin nombre"].add(f["Contacto__c"])
    salida_grupos = []
    for g in grupos.values():
        campanas = sorted(((c, len(v)) for c, v in g["campanas"].items()), key=lambda x: -x[1])
        salida_grupos.append({"grupo": g["grupo"], "total": len(g["total"]),
                              **{s: len(g[s]) for s in SENALES},
                              "por_campana": [{"campana": c, "total": n} for c, n in campanas]})

    tabla_campanas = sorted(
        [{**c, "tasa": _tasa(c["positivos"], c["clientes"])} for c in camp], key=lambda c: -(c["entregados"] or 0))

    personas = _personas(filas)
    return {
        "desde": desde.isoformat(), "hasta": hasta.isoformat(), "operacion": operacion, "campana": campana,
        "ultimo_dia": datos["ultimo_dia"], "senales": {k: v[0] for k, v in SENALES.items()},
        "totales": {**tot, "clientes_positivos": len(clientes_pos), "valor_pagos": valor_pagos, **{f"cli_{k}": v for k, v in por_senal.items()}},
        "grupos": salida_grupos, "sin_operacion": SIN_OPERACION, "campanas": tabla_campanas,
        "lista_campanas": [c["campana"] for c in datos["lista_campanas"] if c["campana"]],
        "personas": personas[:MAX_PERSONAS], "total_personas": len(personas), "max": MAX_PERSONAS,
    }


def _personas(filas) -> list:
    """Un renglón por cliente × SMS positivo, con sus señales en texto."""
    return [{**f, "senales": [SENALES[s][0] for s in senales_de(f)]} for f in filas]


COLUMNAS_EXCEL = {
    "Contacto__c": "Contacto__c", "nombre": "Nombre", "telefono": "Teléfono (SMS)", "operador": "Operador",
    "grupo": "Grupo de operación", "campana": "Campaña", "envio": "Envío (Infobip)", "id_mensaje": "Id Mensaje",
    "destino": "Destino del link", "fecha_sms": "Fecha y hora del SMS", "senales_txt": "Señales",
    "clics": "Clics", "n_inbound": "Llamadas inbound", "primera_inbound": "Primera llamada inbound",
    "n_whatsapp": "WhatsApp recibidos", "primera_whatsapp": "Primer WhatsApp",
    "n_pagos": "Pagos", "fecha_pago": "Fecha primer pago", "valor_pago": "Valor pagado",
}


def excel(client, desde: date, hasta: date, operacion: str = "", campana: str = "") -> tuple:
    """(bytes, nombre) del Excel: Resumen, Positivos (cliente × SMS) y Por campaña."""
    import pandas as pd

    d = resumen(client, desde, hasta, operacion, campana)
    filas = _consultar(client, desde, hasta, operacion, campana)["positivos"]
    df = pd.DataFrame([{**f, "senales_txt": ", ".join(SENALES[s][0] for s in senales_de(f))} for f in filas],
                      columns=list(COLUMNAS_EXCEL)).rename(columns=COLUMNAS_EXCEL)
    df["Grupo de operación"] = df["Grupo de operación"].replace(SIN_OPERACION, "Sin operación")
    t = d["totales"]
    resumen_df = pd.DataFrame(
        [("SMS desde", d["desde"]), ("SMS hasta", d["hasta"]), ("Operación", operacion or "Todas"),
         ("Campaña", campana or "Todas"), ("Datos de SMS hasta", d["ultimo_dia"] or "—"), ("", ""),
         ("SMS entregados", t["entregados"]), ("Clientes positivos", t["clientes_positivos"])]
        + [(f"  {SENALES[k][0]}", t[f"cli_{k}"]) for k in SENALES]
        + [("Valor pagado (Registro_Pago__c)", t["valor_pagos"]), ("", "")]
        + [(SENALES[k][0], SENALES[k][1]) for k in SENALES]
        + [("Regla", "La respuesta cuenta solo en el mismo mes del SMS y solo en SMS que apuntaban a esa estrategia "
                     "(destino = sufijo del Id Mensaje: llamada → PBX/OPBX, WhatsApp → WS, pago → PAG, clic → LAN/LAND/DIAG "
                     "landing). Se le asigna al último de esos SMS antes de responder. Solo SMS entregados. "
                     "Operación = intradía del cliente.")],
        columns=["Dato", "Valor"])
    cols_camp = {"grupo": "Grupo de operación", "campana": "Campaña", "envios": "Envíos", "entregados": "SMS entregados",
                 "clientes": "Clientes", "positivos": "Clientes positivos", "tasa": "% positivos",
                 "clic": "Clic", "inbound": "Inbound", "whatsapp": "WhatsApp", "pago": "Pago", "destinos": "Destinos del link"}
    camp_df = pd.DataFrame(d["campanas"], columns=list(cols_camp)).rename(columns=cols_camp)
    camp_df["Grupo de operación"] = camp_df["Grupo de operación"].replace(SIN_OPERACION, "Sin operación")
    bio = io.BytesIO()
    with pd.ExcelWriter(bio, engine="openpyxl") as w:
        resumen_df.to_excel(w, sheet_name="Resumen", index=False)
        df.to_excel(w, sheet_name="Positivos", index=False)
        camp_df.to_excel(w, sheet_name="Por campaña", index=False)
    sufijo = ""
    if operacion:
        sufijo = "_" + operacion.replace("G:", "").replace("O:", "").replace(",", "-").lower()
    return bio.getvalue(), f"positivos_sms_{desde:%Y%m%d}_{hasta:%Y%m%d}{sufijo}.xlsx"
