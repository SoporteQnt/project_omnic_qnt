"""
acuerdos.py — Datos de Performance · Acuerdos.

Para no consultar cada vez las tablas grandes (~26 GB), una actualización
(botón "Actualizar datos" de la página) recalcula dos tablas en BigQuery y la
página siempre lee de ellas (pocos MB):

  - Temporal.Omnic_Acuerdos: un acuerdo por fila (cliente × día) con su
    operación de antes del acuerdo y los toques de cada canal en los 7 días
    previos y el mismo día.
  - Temporal.Omnic_Acuerdos_Flujos: por mes, clientes y acuerdos de cada
    combinación de canales del mes (más cortes por operador, Nivel_t, Nivel_p,
    barridos, intensidad y localizado_historico).
  - Temporal.Omnic_Acuerdos_Operadores: operadores que hay hoy en la intradía.
    Los que ya no están (p. ej. una base que pasó a otro satélite) van aparte y
    no se comparan contra el mes anterior.

Reglas (validadas en octubre de 2026):
  - Acuerdo: SalesForce.Acuerdo_Pago__c, última versión de cada Id
    (SystemModstamp), sin estados ANULADO*, uno por cliente y día; la hora es
    CreatedDate (UTC) y el día, Fecha_Acuerdo_de_Pago (Colombia). La tabla llega
    con un día de atraso.
  - Operación del acuerdo: la de la foto del día anterior (Contacto_Foto_Diaria)
    o la intradía del mes anterior (el cliente pasa a PAZ_SALVO después del
    acuerdo); si no, la del mes. Sin ninguna = REBANCARIZACION (no están en la
    intradía).
  - Canales: SMS (Embudo_Diario_Sms_Mes por cliente, solo día; positivo = clic;
    SmsInfobip por teléfono desde el 5/10/2026), robot (Embudos_Robot_Advanced
    sin duplicados por CONN_ID, positivo = COD_ACT 102), IVR y predictivo
    (Campanas_Marcador; IVR positivo = escuchó o interactuó, la regla de
    dashboard_marcador; predictivo = Contesto Agente), email (Mensajeria.Email, solo
    día, sin Undeliverable; positivo = abrió o clic; también por correo) y
    asesor (gestión de voz con Cliente contactado).
  - Flujos: población de cada mes = intradía del mes anterior; canales del mes,
    y si hubo acuerdo, solo lo recibido antes del primero.

Grupos y operadores excluidos: sql_grupo / sql_permitido de contacto.py.
Sin Flask: el cliente de BigQuery llega como parámetro.
"""

import threading
import time
from datetime import date, datetime, timedelta

import contacto as ct
import dashboard_marcador as dm

P = ct.P
TZ = ct.TZ
TABLA_ACUERDOS = f"{P}.Temporal.Omnic_Acuerdos"
TABLA_FLUJOS = f"{P}.Temporal.Omnic_Acuerdos_Flujos"
TABLA_OPERADORES = f"{P}.Temporal.Omnic_Acuerdos_Operadores"  # operadores de la intradía de hoy
MINUTOS_ENTRE_ACTUALIZACIONES = 30
MIN_CLIENTES = 300  # combinaciones con menos clientes se juntan en "otras"
REBANCA = "REBANCARIZACION"

TIPOS_IVR = ("Audio", "ColaOpcion", "Cola")
POSITIVO_IVR = tuple(dm.RESULTADOS_POSITIVO_IVR)
CONTESTA_PREDICTIVO = "Predictivo - Contesto Agente"
ROBOT_POSITIVO = "102"
VOZ_ASESOR = ("LLAMADA INBOUND", "LLAMADA OUTBOUND", "MARCADOR AUTOMATICO")
PENDIENTES_MARCADOR = r"r'^(No Marcado|Pendiente Marcar)'"

# Canal de la consulta de toques → prefijo de columna en Omnic_Acuerdos.
COLUMNAS_CANAL = {"SMS": "sms", "SMS_tel": "sms_tel", "ROBOT": "robot", "IVR": "ivr",
                  "PREDICTIVO": "pred", "EMAIL": "email", "EMAIL_correo": "email_correo", "ASESOR": "asesor"}
# Canales que se muestran (SMS por teléfono y email por correo se suman a su canal).
CANALES = ["SMS", "ROBOT", "IVR", "PREDICTIVO", "EMAIL", "ASESOR"]
CANALES_AUTO = CANALES[:-1]
NOMBRE_CANAL = {"SMS": "SMS", "ROBOT": "Robot", "IVR": "IVR", "PREDICTIVO": "Predictivo", "EMAIL": "Email",
                "ASESOR": "Asesor"}


def _l(valores) -> str:
    return ", ".join("'" + v.replace("'", "\\'") + "'" for v in valores)


def _tel(col: str) -> str:
    """Teléfono a 57 + 10 dígitos que empiezan por 3 (celular); si no, NULL."""
    d = f"REGEXP_REPLACE(CAST({col} AS STRING), r'\\D', '')"
    return (f"CASE WHEN REGEXP_CONTAINS({d}, r'^573\\d{{9}}$') THEN {d} "
            f"WHEN REGEXP_CONTAINS({d}, r'^3\\d{{9}}$') THEN CONCAT('57', {d}) END")


def _mail(col: str) -> str:
    return f"NULLIF(LOWER(REGEXP_REPLACE(CAST({col} AS STRING), r'\\s', '')), '')"


# ─────────────────────────────────────────────────────────────────────────────
# Tablas de cada mes (las que existen)
# ─────────────────────────────────────────────────────────────────────────────

def meses_de(hoy: date) -> list:
    return ct.meses_del_anio(hoy)


def _existe(client, tabla: str) -> bool:
    try:
        client.get_table(tabla)
        return True
    except Exception:
        return False


def tablas(client, hoy: date) -> dict:
    """Intradía de cada mes (desde el anterior al primero) y tablas de SMS que existen."""
    meses = meses_de(hoy)
    intradia = {}
    for m in [ct.mes_anterior(meses[0])] + meses:
        intradia[m] = ct.tablas_del_mes(client, m, hoy)[0]
    sms = []
    for m in [ct.mes_anterior(meses[0])] + meses[:-1]:
        t = f"{P}.Tablas_Mensuales.Embudo_Diario_Sms_Mes_{m.replace('-', '_')}"
        if _existe(client, t):
            sms.append(f"`{t}`")
    sms.append(f"`{P}.Mensajeria.Embudo_Diario_Sms_Mes`")  # mes en curso
    return {"meses": meses, "intradia": intradia, "sms": sms}


# ─────────────────────────────────────────────────────────────────────────────
# SQL
# ─────────────────────────────────────────────────────────────────────────────

def _sql_acuerdos(desde: date) -> str:
    return f"""
acuerdos_ids AS (
  SELECT * EXCEPT(rn) FROM (
    SELECT Id, Contacto__c, Fecha_Acuerdo_de_Pago, Estado__c, Canal_Acuerdo__c, Vr_Total_Acuerdo__c,
           TIMESTAMP(CreatedDate) AS ts,
           ROW_NUMBER() OVER (PARTITION BY Id ORDER BY SystemModstamp DESC) rn
    FROM `{P}.SalesForce.Acuerdo_Pago__c`
    WHERE Fecha_Acuerdo_de_Pago BETWEEN DATE '{desde.isoformat()}' AND CURRENT_DATE('{TZ}'))
  WHERE rn = 1 AND NOT STARTS_WITH(UPPER(IFNULL(Estado__c, '')), 'ANULADO') AND Contacto__c IS NOT NULL
),
acuerdos AS (
  SELECT Contacto__c, Fecha_Acuerdo_de_Pago AS fecha, FORMAT_DATE('%Y-%m', Fecha_Acuerdo_de_Pago) AS mes,
         MIN(ts) AS ts, COUNT(*) AS n_ids, SUM(Vr_Total_Acuerdo__c) AS valor,
         ARRAY_AGG(Canal_Acuerdo__c ORDER BY ts LIMIT 1)[OFFSET(0)] AS canal_acuerdo
  FROM acuerdos_ids GROUP BY 1, 2, 3
)"""


def _union_intradias(intradia: dict, columnas: str) -> str:
    return "\nUNION ALL\n".join(
        f"SELECT '{m}' AS mes_intradia, {columnas} FROM ({ct.sql_campanas_unicas(t)}) c"
        for m, t in intradia.items())


def _sql_operacion(intradia: dict, mes_vivo: str) -> str:
    return f"""
intr_op AS ({_union_intradias(intradia, "c.Contacto__c, c.Operado_Por__c")}),
foto AS (
  SELECT Contacto__c, Fecha_Gestion, ARRAY_AGG(Operado_Por__c ORDER BY Fecha_Gestion_Col DESC LIMIT 1)[OFFSET(0)] AS op
  FROM `{ct.TABLA_FOTO}` GROUP BY 1, 2
),
viva AS (SELECT Contacto__c, Operado_Por__c AS op FROM ({ct.sql_campanas_unicas(intradia[mes_vivo])})),
acuerdos_op AS (
  SELECT a.*,
    COALESCE(f.op, ia.Operado_Por__c, im.Operado_Por__c) AS operador,
    CASE WHEN f.op IS NOT NULL THEN 'foto_dia_anterior' WHEN ia.Operado_Por__c IS NOT NULL THEN 'intradia_mes_anterior'
         WHEN im.Operado_Por__c IS NOT NULL THEN 'intradia_mes' ELSE 'sin_operacion' END AS fuente_op,
    v.op AS op_hoy
  FROM acuerdos a
  LEFT JOIN foto f ON f.Contacto__c = a.Contacto__c AND f.Fecha_Gestion = DATE_SUB(a.fecha, INTERVAL 1 DAY)
  LEFT JOIN intr_op ia ON ia.Contacto__c = a.Contacto__c
       AND ia.mes_intradia = FORMAT_DATE('%Y-%m', DATE_SUB(DATE_TRUNC(a.fecha, MONTH), INTERVAL 1 DAY))
  LEFT JOIN intr_op im ON im.Contacto__c = a.Contacto__c AND im.mes_intradia = a.mes
  LEFT JOIN viva v ON v.Contacto__c = a.Contacto__c
),
acuerdos_final AS (
  SELECT * REPLACE(IFNULL(operador, '') AS operador),
         IF(fuente_op = 'sin_operacion', '{REBANCA}', {ct.sql_grupo('operador')}) AS grupo,
         {ct.sql_grupo('op_hoy')} AS grupo_hoy
  FROM acuerdos_op WHERE {ct.sql_permitido('operador')}
)"""


def _sql_sms(tablas_sms: list, desde: str) -> str:
    return "\nUNION ALL\n".join(
        f"SELECT Contacto__c, fecha_, Clics FROM {t} WHERE Mensajes > 0 AND fecha_ >= '{desde}'" for t in tablas_sms)


def _sql_toques(T: dict, inicio: str, clientes: str) -> str:
    """Toques de los clientes de `clientes` (CTE con Contacto__c): Contacto__c, canal,
    dia, ts (NULL si la fuente solo trae el día) y positivo."""
    return f"""
toques AS (
  SELECT s.Contacto__c, 'SMS' canal, SAFE.PARSE_DATE('%Y-%m-%d', SUBSTR(s.fecha_, 1, 10)) dia,
         CAST(NULL AS TIMESTAMP) ts, s.Clics IS NOT NULL AND s.Clics != '' positivo
  FROM ({_sql_sms(T['sms'], inicio)}) s JOIN {clientes} USING(Contacto__c)
  UNION ALL
  SELECT Contacto__c, 'ROBOT', dia, TIMESTAMP(DATETIME(dia, TIME(Hora, 0, 0)), '{TZ}'), COD_ACT = '{ROBOT_POSITIVO}'
  FROM (SELECT r.Contacto__c, SAFE.PARSE_DATE('%Y-%m-%d', SUBSTR(r.Fecha_dia, 1, 10)) dia, IFNULL(r.Hora, 0) Hora, r.COD_ACT,
               ROW_NUMBER() OVER (PARTITION BY COALESCE(r.CONN_ID, CONCAT(r.Contacto__c, r.Fecha_dia,
                   CAST(r.Hora AS STRING), IFNULL(r.COD_ACT, ''))) ORDER BY r.Fecha_dia) rn
        FROM `{P}.Operacion_Analitica.Embudos_Robot_Advanced` r JOIN {clientes} USING(Contacto__c)
        WHERE r.Fecha_dia >= '{inicio}')
  WHERE rn = 1
  UNION ALL
  SELECT m.Info1, IF(m.Tipo = 'Predictivo', 'PREDICTIVO', 'IVR'), m.Fecha,
         TIMESTAMP(SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', m.FechaMod), '{TZ}'),
         IF(m.Tipo = 'Predictivo', m.resultado = '{CONTESTA_PREDICTIVO}', m.resultado IN ({_l(POSITIVO_IVR)}))
  FROM `{P}.SalesForce.Campanas_Marcador` m JOIN {clientes} c ON c.Contacto__c = m.Info1
  WHERE m.Fecha >= '{inicio}' AND m.Tipo IN ({_l(TIPOS_IVR + ('Predictivo',))})
    AND NOT REGEXP_CONTAINS(IFNULL(m.resultado, 'No Marcado'), {PENDIENTES_MARCADOR})
  UNION ALL
  SELECT e.CONTACTO__C, 'EMAIL', e.SEND_AT, CAST(NULL AS TIMESTAMP), IFNULL(e.OPENS, 0) > 0 OR IFNULL(e.CLICKS, 0) > 0
  FROM `{P}.Mensajeria.Email` e JOIN {clientes} c ON c.Contacto__c = e.CONTACTO__C
  WHERE e.SEND_AT >= '{inicio}' AND IFNULL(e.STATUS, '') != 'Undeliverable'
  UNION ALL
  SELECT g.Contacto__c, 'ASESOR', DATE(g.Fecha_Gestion__c, '{TZ}'), g.Fecha_Gestion__c, TRUE
  FROM `{P}.SalesForce.Gestion_Oportunidad__c` g JOIN {clientes} USING(Contacto__c)
  WHERE g.Fecha_Gestion__c >= TIMESTAMP('{inicio}', '{TZ}')
    AND {ct.sql_contactado('g.Estado_Contacto__c')} AND UPPER(g.Canal__c) IN ({_l(VOZ_ASESOR)})
)"""


def sql_tabla_acuerdos(T: dict) -> str:
    """Un acuerdo por fila con operación y toques por canal (7 días y mismo día)."""
    meses = T["meses"]
    desde = ct.inicio_mes(meses[0])
    inicio = (desde - timedelta(days=8)).isoformat()
    columnas_tel = (f"c.Contacto__c, [{_tel('c.Telefono_1')}, {_tel('c.Telefono_2')}, {_tel('c.Telefono_3')}] AS ts_, "
                    f"[{_mail('c.email_1')}, {_mail('c.email_2')}, {_mail('c.email_3')}] AS es_")
    pivote = ",\n  ".join(
        f"IFNULL(MAX(IF(p.canal = '{c}', p.n7, NULL)), 0) {k}_n7, IFNULL(MAX(IF(p.canal = '{c}', p.p7, NULL)), 0) {k}_p7, "
        f"IFNULL(MAX(IF(p.canal = '{c}', p.nd, NULL)), 0) {k}_nd" for c, k in COLUMNAS_CANAL.items())
    unido = "CASE p.canal WHEN 'SMS_tel' THEN 'SMS' WHEN 'EMAIL_correo' THEN 'EMAIL' ELSE p.canal END"
    return f"""
WITH {_sql_acuerdos(desde)},
{_sql_operacion(T['intradia'], meses[-1])},
clientes AS (SELECT DISTINCT Contacto__c FROM acuerdos),
contacto_datos AS (
  SELECT Contacto__c, ARRAY_AGG(DISTINCT t IGNORE NULLS) tels, ARRAY_AGG(DISTINCT e IGNORE NULLS) mails FROM (
    SELECT c.Contacto__c, t, e FROM ({_union_intradias(T['intradia'], columnas_tel)}) c
    JOIN clientes USING(Contacto__c) LEFT JOIN UNNEST(c.ts_) t LEFT JOIN UNNEST(c.es_) e)
  GROUP BY 1
),
{_sql_toques(T, inicio, 'clientes')[1:]}
, toques_todos AS (
  SELECT * FROM toques
  UNION ALL  -- SMS por teléfono (Infobip, con hora)
  SELECT tc.Contacto__c, 'SMS_tel', DATE(i.sent_at, '{TZ}'), i.sent_at, UPPER(i.estado) = 'DELIVERED'
  FROM `{P}.Temporal.SmsInfobip` i
  JOIN (SELECT Contacto__c, t FROM contacto_datos, UNNEST(tels) t) tc ON tc.t = {_tel('i.destino')}
  WHERE i.sent_at >= TIMESTAMP('{inicio}', '{TZ}')
  UNION ALL  -- email por correo (TO contra email_1..3 de la intradía)
  SELECT mc.Contacto__c, 'EMAIL_correo', e.SEND_AT, CAST(NULL AS TIMESTAMP), IFNULL(e.OPENS, 0) > 0 OR IFNULL(e.CLICKS, 0) > 0
  FROM `{P}.Mensajeria.Email` e
  JOIN (SELECT Contacto__c, e FROM contacto_datos, UNNEST(mails) e) mc ON mc.e = {_mail('e.TO')}
  WHERE e.SEND_AT >= '{inicio}' AND IFNULL(e.STATUS, '') != 'Undeliverable'
),
-- Ventanas: 7 días antes del acuerdo y el mismo día antes de la hora. Las
-- fuentes sin hora (SMS por cliente, email) cuentan el día completo.
toques_acuerdo AS (
  SELECT a.Contacto__c, a.fecha, t.canal, t.positivo,
         IF(t.ts IS NOT NULL, t.ts < a.ts AND t.ts >= TIMESTAMP_SUB(a.ts, INTERVAL 7 DAY),
            t.dia BETWEEN DATE_SUB(a.fecha, INTERVAL 7 DAY) AND a.fecha) en_7d,
         t.dia = a.fecha AND IF(t.ts IS NOT NULL, t.ts < a.ts, TRUE) mismo_dia,
         COALESCE(t.ts, TIMESTAMP(DATETIME(t.dia, TIME(12, 0, 0)), '{TZ}')) orden
  FROM acuerdos a JOIN toques_todos t ON t.Contacto__c = a.Contacto__c
   AND t.dia BETWEEN DATE_SUB(a.fecha, INTERVAL 7 DAY) AND a.fecha
),
por_canal AS (
  SELECT Contacto__c, fecha, canal, COUNTIF(en_7d) n7, COUNTIF(en_7d AND positivo) p7,
         COUNTIF(mismo_dia) nd, MIN(IF(en_7d, orden, NULL)) pri7, MAX(IF(en_7d, orden, NULL)) ult7
  FROM toques_acuerdo GROUP BY 1, 2, 3
)
SELECT a.Contacto__c, a.fecha, a.mes, a.ts, a.valor, a.n_ids, a.canal_acuerdo, a.fuente_op, a.operador, a.grupo,
  a.op_hoy, a.grupo_hoy,
  {pivote},
  ARRAY_AGG(IF(p.n7 > 0, STRUCT({unido} AS canal, p.pri7 AS t), NULL) IGNORE NULLS ORDER BY p.pri7 LIMIT 1)[SAFE_OFFSET(0)].canal primer_canal,
  ARRAY_AGG(IF(p.n7 > 0, STRUCT({unido} AS canal, p.ult7 AS t), NULL) IGNORE NULLS ORDER BY p.ult7 DESC LIMIT 1)[SAFE_OFFSET(0)].canal ultimo_canal,
  ROUND(TIMESTAMP_DIFF(a.ts, MIN(IF(p.n7 > 0, p.pri7, NULL)), MINUTE) / 1440, 2) dias_primer_toque
FROM acuerdos_final a LEFT JOIN por_canal p USING(Contacto__c, fecha)
GROUP BY a.Contacto__c, a.fecha, a.mes, a.ts, a.valor, a.n_ids, a.canal_acuerdo, a.fuente_op, a.operador, a.grupo,
  a.op_hoy, a.grupo_hoy"""


def sql_tabla_operadores(T: dict) -> str:
    """Operadores de la intradía de hoy (los activos), con su grupo y clientes."""
    return f"""
SELECT IFNULL(c.Operado_Por__c, '') operador, {ct.sql_grupo('c.Operado_Por__c')} grupo, COUNT(*) clientes
FROM ({ct.sql_campanas_unicas(T['intradia'][T['meses'][-1]])}) c
WHERE {ct.sql_permitido('c.Operado_Por__c')}
GROUP BY 1, 2"""


def sql_tabla_flujos(T: dict) -> str:
    """Por mes: clientes y acuerdos según los canales que recibieron (con cortes)."""
    meses = T["meses"]
    desde = ct.inicio_mes(meses[0])
    poblacion = "\nUNION ALL\n".join(f"""SELECT '{m}' mes, c.Contacto__c, c.Operado_Por__c,
            IFNULL(SAFE_CAST(c.Nivel_t AS STRING), 'SIN') nivel_t, IFNULL(SAFE_CAST(c.Nivel_p AS STRING), 'SIN') nivel_p,
            LEAST(IFNULL(SAFE_CAST(c.Num_Barridos_mes AS INT64), 0), 60) barridos,
            LEAST(GREATEST(IFNULL(c.intensidad_Telefono_1, 0), IFNULL(c.intensidad_Telefono_2, 0),
                           IFNULL(c.intensidad_Telefono_3, 0)), 7) intensidad,
            IFNULL(c.localizado_historico, 'SIN') loc
          FROM ({ct.sql_campanas_unicas(T['intradia'][ct.mes_anterior(m)])}) c
          WHERE {ct.sql_permitido('c.Operado_Por__c')}""" for m in meses)
    combo = " ".join(f"IF(c.{k}, '{nombre} + ', '')," for k, nombre in
                     [("sms", "SMS"), ("robot", "ROBOT"), ("ivr", "IVR"), ("pred", "PREDICTIVO"), ("email", "EMAIL"),
                      ("asesor", "ASESOR")])
    return f"""
WITH {_sql_acuerdos(desde)},
poblacion AS ({poblacion}),
clientes AS (SELECT DISTINCT Contacto__c FROM poblacion),
primer_acuerdo AS (SELECT Contacto__c, mes, MIN(ts) ts, MIN(fecha) fecha FROM acuerdos GROUP BY 1, 2),
{_sql_toques(T, desde.isoformat(), 'clientes')[1:]},
-- Canales del cliente en el mes; con acuerdo, solo lo recibido antes del primero.
canales_mes AS (
  SELECT t.Contacto__c, FORMAT_DATE('%Y-%m', t.dia) mes,
    LOGICAL_OR(t.canal = 'SMS') sms, LOGICAL_OR(t.canal = 'ROBOT') robot, LOGICAL_OR(t.canal = 'IVR') ivr,
    LOGICAL_OR(t.canal = 'PREDICTIVO') pred, LOGICAL_OR(t.canal = 'EMAIL') email, LOGICAL_OR(t.canal = 'ASESOR') asesor
  FROM toques t
  JOIN poblacion p ON p.Contacto__c = t.Contacto__c AND p.mes = FORMAT_DATE('%Y-%m', t.dia)
  LEFT JOIN primer_acuerdo a ON a.Contacto__c = t.Contacto__c AND a.mes = FORMAT_DATE('%Y-%m', t.dia)
  WHERE a.Contacto__c IS NULL OR IF(t.ts IS NOT NULL, t.ts < a.ts, t.dia <= a.fecha)
  GROUP BY 1, 2
),
cliente_mes AS (
  SELECT p.*, {ct.sql_grupo('p.Operado_Por__c')} grupo, IFNULL(p.Operado_Por__c, '') operador,
    IFNULL(NULLIF(RTRIM(CONCAT({combo[:-1]}), ' +'), ''), 'sin toque') combo,
    a.Contacto__c IS NOT NULL acuerdo
  FROM poblacion p
  LEFT JOIN canales_mes c USING(Contacto__c, mes)
  LEFT JOIN primer_acuerdo a USING(Contacto__c, mes)
)
SELECT mes, grupo, operador, combo, nivel_t, nivel_p, barridos, intensidad, loc,
       COUNT(*) clientes, COUNTIF(acuerdo) acuerdos,
       CONCAT(IF(GROUPING(operador) = 0, 'operador', ''), IF(GROUPING(nivel_t) = 0, 'nivel_t', ''),
              IF(GROUPING(nivel_p) = 0, 'nivel_p', ''), IF(GROUPING(barridos) = 0, 'barridos', ''),
              IF(GROUPING(intensidad) = 0, 'intensidad', ''), IF(GROUPING(loc) = 0, 'loc', ''),
              IF(GROUPING(combo) = 1, '_sin_combo', '')) AS corte
FROM cliente_mes
GROUP BY GROUPING SETS (
  (mes, grupo, operador, combo),
  (mes, grupo, combo, nivel_t), (mes, grupo, combo, nivel_p),
  (mes, grupo, combo, barridos), (mes, grupo, combo, intensidad), (mes, grupo, combo, loc),
  (mes, grupo, barridos)
)"""


# ─────────────────────────────────────────────────────────────────────────────
# Actualización (escribe las dos tablas) y lectura
# ─────────────────────────────────────────────────────────────────────────────

_estado = {"corriendo": False, "inicio": None, "fin": None, "error": None, "gb": None, "paso": ""}
_candado = threading.Lock()
_cache = {"modificada": None, "A": None, "F": None, "O": None, "datos": {}}


def estado() -> dict:
    return dict(_estado)


def ultima_actualizacion(client):
    """Hora (UTC) de la última actualización de las tablas, o None si no existen."""
    try:
        return min(client.get_table(TABLA_ACUERDOS).modified, client.get_table(TABLA_FLUJOS).modified)
    except Exception:
        return None


def motivo_no_actualizar(client, ahora_utc: datetime):
    """Texto si no se debe actualizar ahora (corriendo o actualizado hace poco); None si se puede."""
    if _estado["corriendo"]:
        return "Ya hay una actualización en curso."
    ultima = ultima_actualizacion(client)
    if ultima and ahora_utc - ultima < timedelta(minutes=MINUTOS_ENTRE_ACTUALIZACIONES):
        faltan = MINUTOS_ENTRE_ACTUALIZACIONES - int((ahora_utc - ultima).total_seconds() // 60)
        return (f"Los datos se actualizaron hace menos de {MINUTOS_ENTRE_ACTUALIZACIONES} minutos. "
                f"Se podrá de nuevo en {faltan} min.")
    return None


def actualizar(client, hoy: date) -> dict:
    """Recalcula las dos tablas (CREATE OR REPLACE). Devuelve segundos y GB."""
    from google.cloud import bigquery
    T = tablas(client, hoy)
    total_gb, t0 = 0.0, time.time()
    for paso, tabla, sql in (("operadores de hoy", TABLA_OPERADORES, sql_tabla_operadores(T)),
                             ("acuerdos y canales", TABLA_ACUERDOS, sql_tabla_acuerdos(T)),
                             ("flujos por combinación", TABLA_FLUJOS, sql_tabla_flujos(T))):
        _estado["paso"] = paso
        job = client.query(f"CREATE OR REPLACE TABLE `{tabla}` AS\n{sql}",
                           job_config=bigquery.QueryJobConfig(use_query_cache=False))
        job.result()
        total_gb += (job.total_bytes_processed or 0) / 1e9
    _cache["modificada"] = None
    return {"segundos": round(time.time() - t0, 1), "gb": round(total_gb, 1)}


def actualizar_en_segundo_plano(client, hoy: date, al_terminar=None) -> bool:
    """Lanza actualizar() en un hilo. False si ya había una corriendo."""
    with _candado:
        if _estado["corriendo"]:
            return False
        _estado.update(corriendo=True, inicio=datetime.now().isoformat(timespec="seconds"), fin=None,
                       error=None, gb=None, paso="")

    def correr():
        try:
            r = actualizar(client, hoy)
            _estado.update(gb=r["gb"])
            if al_terminar:
                al_terminar(r, None)
        except Exception as e:
            _estado.update(error=str(e)[:400])
            if al_terminar:
                al_terminar(None, e)
        finally:
            _estado.update(corriendo=False, fin=datetime.now().isoformat(timespec="seconds"), paso="")

    threading.Thread(target=correr, daemon=True, name="acuerdos_actualizar").start()
    return True


def leer(client):
    """(acuerdos, flujos, operadores_hoy, modificada) desde las tablas; se vuelven a leer solo
    si cambiaron (la fecha de cambio se revisa como mucho una vez por minuto)."""
    if _cache["modificada"] is not None and time.time() - _cache.get("revisada", 0) < 60 and not _estado["corriendo"]:
        return _cache["A"], _cache["F"], _cache["O"], _cache["modificada"]
    modificada = ultima_actualizacion(client)
    _cache["revisada"] = time.time()
    if modificada is None:
        return None, None, None, None
    if _cache["modificada"] != modificada:
        A = client.query(f"SELECT * FROM `{TABLA_ACUERDOS}`").result().to_dataframe()
        F = client.query(f"SELECT * FROM `{TABLA_FLUJOS}`").result().to_dataframe()
        try:
            O = client.query(f"SELECT * FROM `{TABLA_OPERADORES}`").result().to_dataframe()
        except Exception:  # tablas de antes de que existiera la de operadores
            O = None
        A["fecha"] = [d if isinstance(d, date) else date.fromisoformat(str(d)[:10]) for d in A.fecha]
        _cache.update(modificada=modificada, A=A, F=F, O=O, datos={})
    return _cache["A"], _cache["F"], _cache["O"], modificada


# ─────────────────────────────────────────────────────────────────────────────
# Cálculos de la página (pandas, sin BigQuery: se pueden probar con DataFrames)
# ─────────────────────────────────────────────────────────────────────────────

def _var(a, b):
    return round((a - b) / b, 4) if b else None


def marcas(A):
    """Columnas booleanas por canal (7 días y mismo día) y las combinaciones."""
    import pandas as pd
    M = pd.DataFrame(index=A.index)
    for v in ("n7", "nd"):
        M[f"SMS_{v}"] = (A[f"sms_{v}"] > 0) | (A[f"sms_tel_{v}"] > 0)
        M[f"ROBOT_{v}"] = A[f"robot_{v}"] > 0
        M[f"IVR_{v}"] = A[f"ivr_{v}"] > 0
        M[f"PREDICTIVO_{v}"] = A[f"pred_{v}"] > 0
        M[f"EMAIL_{v}"] = (A[f"email_{v}"] > 0) | (A[f"email_correo_{v}"] > 0)
        M[f"ASESOR_{v}"] = A[f"asesor_{v}"] > 0
    for v in ("n7", "nd"):
        for nombre, canales in (("combo", CANALES), ("combo_auto", CANALES_AUTO)):
            s = pd.Series("", index=A.index)
            for c in canales:
                s = s + M[f"{c}_{v}"].map({True: NOMBRE_CANAL[c] + " + ", False: ""})
            M[f"{nombre}_{v}"] = s.str.rstrip(" +")
        M[f"combo_{v}"] = M[f"combo_{v}"].replace("", "Sin toque")
        M[f"combo_auto_{v}"] = M[f"combo_auto_{v}"].replace("", "Sin toque automático")
    return M


def _seleccion(A, grupo="", operador=""):
    """Acuerdos de la operación / operador elegidos (sin filtro = todos menos rebancarización)."""
    sel = A[A.grupo == REBANCA] if grupo == REBANCA else A[A.grupo != REBANCA]
    if grupo and grupo != REBANCA:
        sel = sel[sel.grupo == grupo]
    if operador:
        sel = sel[sel.operador == operador]
    return sel


def totales(A, hoy: date, grupo="", operador="", activos=None) -> dict:
    """Totales por mes, mejor mes y mes actual vs anterior al mismo día hábil.
    activos = operadores que hay hoy en la intradía: los demás van aparte (su base
    pasó a otro operador y no se pueden comparar contra el mes anterior)."""
    con_op = A[A.grupo != REBANCA]
    sel = _seleccion(A, grupo, operador)
    ultimo = max(A.fecha) if len(A) else hoy
    mes = ct.mes_de(ultimo)
    ant = ct.mes_anterior(mes)
    hab, hab_ant = ct.dias_habiles(mes), ct.dias_habiles(ant)
    k = ct.posicion_habil(hab, ultimo)
    mismo = hab_ant[min(k, len(hab_ant)) - 1] if k else None

    por_mes = []
    for m, x in sel.groupby("mes"):
        por_mes.append({"mes": m, "acuerdos": int(len(x)), "valor": float(x.valor.fillna(0).sum())})
    cerrados = [p for p in por_mes if p["mes"] < mes]
    mejor = max(cerrados, key=lambda p: p["acuerdos"]) if cerrados else None
    por_mes_grupo = [{"mes": m, "grupo": g, "acuerdos": int(len(x))}
                     for (m, g), x in sel.groupby(["mes", "grupo"])]

    def comp(x):
        a = int(((x.fecha >= ct.inicio_mes(mes)) & (x.fecha <= ultimo)).sum())
        b = int(((x.fecha >= ct.inicio_mes(ant)) & (x.fecha <= mismo)).sum()) if mismo else 0
        d = int((x.fecha == ultimo).sum())
        e = int((x.fecha == mismo).sum()) if mismo else 0
        return {"actual": a, "anterior": b, "var": _var(a, b), "dia": d, "dia_anterior": e, "var_dia": _var(d, e),
                "mes_anterior_completo": int((x.mes == ant).sum())}

    base_grupos = sel if (grupo or operador) else con_op
    filas_grupo = [{"grupo": g, **comp(x)} for g, x in base_grupos.groupby("grupo")]
    base_op = sel
    filas_op = []
    for o, x in base_op.groupby("operador"):
        f = {"grupo": x.grupo.iloc[0], "operador": o, **comp(x),
             "activo": True if activos is None or x.grupo.iloc[0] == REBANCA else o in activos}
        f["nuevo"] = f["activo"] and not f["anterior"] and not f["mes_anterior_completo"]
        f["ultimo_mes"] = max(x.mes)
        if f["actual"] or f["anterior"] or (not f["activo"] and f["ultimo_mes"] >= ct.mes_menos(mes, 2)):
            filas_op.append(f)
    filas_op.sort(key=lambda f: (-f["actual"], -f["anterior"]))
    return {
        "ultimo_dia": ultimo.isoformat(), "mes": mes, "mes_anterior": ant,
        "dia_habil": k, "dias_habiles": len(hab), "mismo_dia_anterior": mismo.isoformat() if mismo else None,
        "por_mes": por_mes, "por_mes_grupo": por_mes_grupo, "mejor_mes": mejor, "total": comp(sel),
        "grupos": sorted(filas_grupo, key=lambda f: -f["actual"]),
        "operadores": [f for f in filas_op if f["activo"]],
        "inactivos": [f for f in filas_op if not f["activo"]],
        "rebanca_mes": int(((A.mes == mes) & (A.grupo == REBANCA)).sum()),
    }


def canales(A, meses=None, grupo="", operador="") -> dict:
    """% de acuerdos por canal, combinaciones, primer y último canal."""
    x = A
    if meses:
        x = x[x.mes.isin(meses)]
    if grupo:
        x = x[x.grupo == grupo]
    if operador:
        x = x[x.operador == operador]
    n = len(x)
    if not n:
        return {"acuerdos": 0}
    M = marcas(x)
    prefijo = {"SMS": "sms", "ROBOT": "robot", "IVR": "ivr", "PREDICTIVO": "pred", "EMAIL": "email", "ASESOR": "asesor"}
    filas = []
    for c in CANALES:
        k = prefijo[c]
        con7 = M[f"{c}_n7"]
        pos = (x[f"{k}_p7"] > 0) | ((x["sms_tel_p7"] > 0) if c == "SMS" else False) | \
              ((x["email_correo_p7"] > 0) if c == "EMAIL" else False)
        filas.append({"canal": NOMBRE_CANAL[c], "pct_7d": round(con7.mean(), 4), "pct_dia": round(M[f"{c}_nd"].mean(), 4),
                      "pct_positivo": round(pos.mean(), 4),
                      "toques_prom": round(float(x.loc[con7, f"{k}_n7"].mean()), 1) if con7.any() else None})

    def top(col, k=10):
        vc = M[col].value_counts().head(k)
        return [{"combo": i, "acuerdos": int(v), "pct": round(v / n, 4)} for i, v in vc.items()]

    con_primero = x.primer_canal.notna()
    nombre = lambda s: s.map(lambda v: NOMBRE_CANAL.get(v, v))
    return {
        "acuerdos": n, "canales": filas,
        "sin_toque_7d": int((M.combo_n7 == "Sin toque").sum()), "sin_toque_dia": int((M.combo_nd == "Sin toque").sum()),
        "top_7d": top("combo_n7"), "top_7d_auto": top("combo_auto_n7"), "top_dia": top("combo_nd"),
        "primer": [{"canal": c, "pct": round(v, 4)} for c, v in nombre(x.primer_canal[con_primero]).value_counts(normalize=True).items()],
        "ultimo": [{"canal": c, "pct": round(v, 4)} for c, v in nombre(x.ultimo_canal[con_primero]).value_counts(normalize=True).items()],
        "dias_mediana": round(float(x.dias_primer_toque.median()), 1) if con_primero.any() else None,
        "cruce": {"sms_telefono": int((x.sms_tel_n7 > 0).sum()), "sms_cliente": int((x.sms_n7 > 0).sum()),
                  "email_correo": int((x.email_correo_n7 > 0).sum()), "email_cliente": int((x.email_n7 > 0).sum())},
    }


# Días de la semana del filtro de "Por hora" (weekday de Python: lunes = 0).
DIAS_FILTRO = {"": None, "semana": (0, 1, 2, 3, 4), "sabado": (5,)}
# Franjas de la página (las mismas de Estrategias, con las horas de los extremos).
FRANJAS_HORA = (("AM (antes de 12 h)", 0, 11), ("Almuerzo (12 a 13 h)", 12, 13), ("PM (desde 14 h)", 14, 23))


def horas_locales(ts):
    """Hora de Colombia (0-23) de cada acuerdo; NaN si no trae hora."""
    import pandas as pd
    return pd.to_datetime(ts, utc=True, errors="coerce").dt.tz_convert(TZ).dt.hour


def _periodos(ultimo: date, mes_sel: str):
    """(mes, hasta, mes anterior, mismo día hábil del anterior o None si el mes ya cerró)."""
    mes_vivo = ct.mes_de(ultimo)
    mes = mes_sel if mes_sel and mes_sel <= mes_vivo else mes_vivo
    hasta = min(ct.fin_mes(mes), ultimo)
    ant = ct.mes_anterior(mes)
    mismo = None
    if hasta < ct.fin_mes(mes):  # mes en curso: el anterior se corta al mismo día hábil
        hab_ant = ct.dias_habiles(ant)
        k = ct.posicion_habil(ct.dias_habiles(mes), hasta)
        mismo = hab_ant[min(k, len(hab_ant)) - 1] if k else None
    return mes, hasta, ant, mismo


def _semana(fechas, pesos=None) -> list:
    """Suma (o cuenta) por día de la semana, lunes = 0 … domingo = 6."""
    salida = [0] * 7
    for i, f in enumerate(fechas):
        salida[f.weekday()] += pesos[i] if pesos is not None else 1
    return salida


def _dias_semana(m: str, fin: date, dias) -> list:
    """Días hábiles del mes hasta 'fin' por día de la semana (para promediar)."""
    return _semana([d for d in ct.dias_habiles(m) if d <= fin and (not dias or d.weekday() in dias)])


def _cortes(mes, hasta, ant, mismo, mejor) -> list:
    """(clave, mes, hasta) de las series que se comparan."""
    c = [("actual", mes, hasta)]
    if mismo:
        c.append(("anterior_mismo", ant, mismo))
    c.append(("anterior", ant, ct.fin_mes(ant)))
    if mejor and mejor not in (mes, ant):
        c.append(("mejor", mejor, ct.fin_mes(mejor)))
    return c


def por_hora(A, hoy: date, grupo="", operador="", mes_sel="", dia="") -> dict:
    """Acuerdos por hora del día (hora de CreatedDate en Colombia) y por día de la
    semana: el mes elegido (o el actual) contra el mes anterior (al mismo día hábil
    y completo) y el mejor mes cerrado del año, más el mapa operación (u operador)
    × hora y × día de la semana del mes. dia = "" (todos), "semana" (lunes a
    viernes) o "sabado"."""
    sel = _seleccion(A, grupo, operador).copy()
    sel["hora"] = horas_locales(sel.ts)
    ultimo = max(A.fecha) if len(A) else hoy
    # El mejor mes es el de la operación / operador con todos los días (como en Resumen).
    cerrados = sel[sel.mes < ct.mes_de(ultimo)].groupby("mes").size()
    mejor = cerrados.idxmax() if len(cerrados) else None
    dias = DIAS_FILTRO.get(dia)
    if dias:
        sel = sel[sel.fecha.map(lambda f: f.weekday() in dias)]
    mes, hasta, ant, mismo = _periodos(ultimo, mes_sel)

    def serie(clave, m, fin):
        x = sel[(sel.fecha >= ct.inicio_mes(m)) & (sel.fecha <= fin)]
        h = x.hora.dropna().astype(int).value_counts()
        horas = [int(h.get(i, 0)) for i in range(24)]
        con_hora = sum(horas)
        dia_hora = [[0] * 24 for _ in range(7)]
        for f, hr in zip(x.fecha, x.hora):
            if hr == hr:  # sin NaN
                dia_hora[f.weekday()][int(hr)] += 1
        dsem = _dias_semana(m, fin, dias)
        return {"clave": clave, "mes": m, "hasta": fin.isoformat(),
                "dias": sum(dsem), "dias_semana": dsem, "acuerdos": int(len(x)), "sin_hora": int(len(x)) - con_hora,
                "horas": horas, "pico": max(range(24), key=lambda i: horas[i]) if con_hora else None,
                "por_dia": _semana(list(x.fecha)), "dia_hora": dia_hora,
                "franjas": [{"franja": f, "pct": round(sum(horas[a:b + 1]) / con_hora, 4) if con_hora else None}
                            for f, a, b in FRANJAS_HORA]}

    series = [serie(*c) for c in _cortes(mes, hasta, ant, mismo, mejor)]
    for x in series:  # el mes elegido o el anterior pueden ser el mejor
        x["es_mejor"] = x["mes"] == mejor and x["clave"] != "anterior_mismo"

    # Mapa del mes: filas = operaciones (u operadores si se eligió una operación)
    x = sel[(sel.fecha >= ct.inicio_mes(mes)) & (sel.fecha <= hasta)]
    x_ant = sel[(sel.fecha >= ct.inicio_mes(ant)) & (sel.fecha <= (mismo or ct.fin_mes(ant)))]
    col = "operador" if grupo else "grupo"

    def fila_mapa(c, v, y):
        con_hora = y[y.hora.notna()]
        h = con_hora.hora.astype(int).value_counts()
        horas = [int(h.get(i, 0)) for i in range(24)]
        f = {"nombre": v, "grupo": y.grupo.iloc[0], "horas": horas, "dias": _semana(list(y.fecha)),
             "total": int(len(y)), "anterior": int((x_ant[c] == v).sum()),
             "pico": max(range(24), key=lambda i: horas[i]) if len(con_hora) else None}
        f["var"] = _var(f["total"], f["anterior"])
        return f

    filas = []
    for v, y in x.groupby(col):
        f = fila_mapa(col, v, y)
        if col == "grupo":  # cada operación trae sus operadores (la página los despliega debajo)
            f["operadores"] = sorted((fila_mapa("operador", o, z) for o, z in y.groupby("operador")),
                                     key=lambda o: -o["total"])
        filas.append(f)
    filas.sort(key=lambda f: -f["total"])
    usadas = [i for i in range(24) if any(s["horas"][i] for s in series)]
    return {"mes": mes, "mes_anterior": ant, "mejor_mes": mejor, "hasta": hasta.isoformat(),
            "mismo_dia_anterior": mismo.isoformat() if mismo else None, "dia": dia,
            "series": series, "mapa": filas, "mapa_por": col,
            "hora_min": min(usadas) if usadas else 7, "hora_max": max(usadas) if usadas else 19}


# Recaudo por día de la semana: Recaudo_Dias_Habiles_2 (el mismo de Performance) solo
# trae el día del pago, no la hora.
def recaudo_anio(client, hoy: date):
    """Filas (f, g, o, v) del recaudo del año (10 minutos en memoria)."""
    sql = ct.sql_kpis_por_fecha(date(hoy.year, 1, 1), date(hoy.year + 1, 1, 1))["recaudo"]
    return ct._guardado(("acuerdos_recaudo", hoy), ct.TTL_VIVO, lambda: ct._filas(client, sql))


def recaudo_por_dia(R, hoy: date, grupo="", operador="", mes_sel="", dia="") -> dict:
    """Recaudo por día de la semana del mes elegido (o el actual) contra el mes
    anterior (al mismo día hábil y completo) y el mejor mes cerrado del año, más
    operación (u operador) × día de la semana. R = filas de recaudo_anio."""
    if grupo == REBANCA:
        return {"sin_datos": "Rebancarización no tiene recaudo por operación."}
    filas_r = []
    for r in R or []:
        try:
            f = date.fromisoformat(str(r["f"])[:10])
        except ValueError:
            continue
        filas_r.append({"fecha": f, "mes": ct.mes_de(f), "grupo": r["g"], "operador": r["o"] or "", "v": float(r["v"] or 0)})
    sel = [r for r in filas_r if (not grupo or r["grupo"] == grupo) and (not operador or r["operador"] == operador)]
    if not filas_r:
        return {"sin_datos": "Sin datos de recaudo."}
    ultimo = max(r["fecha"] for r in filas_r)
    por_mes = {}
    for r in sel:
        if r["mes"] < ct.mes_de(ultimo):
            por_mes[r["mes"]] = por_mes.get(r["mes"], 0) + r["v"]
    mejor = max(por_mes, key=por_mes.get) if por_mes else None
    dias = DIAS_FILTRO.get(dia)
    if dias:
        sel = [r for r in sel if r["fecha"].weekday() in dias]
    mes, hasta, ant, mismo = _periodos(ultimo, mes_sel)
    en = lambda m, fin: [r for r in sel if ct.inicio_mes(m) <= r["fecha"] <= fin]

    series = []
    for clave, m, fin in _cortes(mes, hasta, ant, mismo, mejor):
        x = en(m, fin)
        dsem = _dias_semana(m, fin, dias)
        series.append({"clave": clave, "mes": m, "hasta": fin.isoformat(), "dias": sum(dsem), "dias_semana": dsem,
                       "recaudo": round(sum(r["v"] for r in x)), "es_mejor": m == mejor and clave != "anterior_mismo",
                       "por_dia": [round(v) for v in _semana([r["fecha"] for r in x], [r["v"] for r in x])]})
    x, x_ant = en(mes, hasta), en(ant, mismo or ct.fin_mes(ant))
    col = "operador" if grupo else "grupo"

    def fila(c, v, y):
        f = {"nombre": v, "grupo": y[0]["grupo"], "dias": [round(d) for d in _semana([r["fecha"] for r in y], [r["v"] for r in y])],
             "total": round(sum(r["v"] for r in y)), "anterior": round(sum(r["v"] for r in x_ant if r[c] == v))}
        f["var"] = _var(f["total"], f["anterior"])
        return f

    def agrupar(filas, c):
        g = {}
        for r in filas:
            g.setdefault(r[c], []).append(r)
        return g

    mapa = []
    for v, y in agrupar(x, col).items():
        f = fila(col, v, y)
        if col == "grupo":
            f["operadores"] = sorted((fila("operador", o, z) for o, z in agrupar(y, "operador").items()),
                                     key=lambda o: -o["total"])
        mapa.append(f)
    mapa.sort(key=lambda f: -f["total"])
    return {"mes": mes, "mes_anterior": ant, "mejor_mes": mejor, "hasta": hasta.isoformat(),
            "mismo_dia_anterior": mismo.isoformat() if mismo else None, "ultimo_dia": ultimo.isoformat(),
            "series": series, "mapa": mapa, "mapa_por": col}


def _sin_asesor(F):
    F = F.copy()
    combo = F.combo.fillna("")
    F["asesor"] = combo.str.contains("ASESOR")
    F["combo"] = (combo.str.replace(r"( \+ )?ASESOR", "", regex=True).str.strip(" +")
                  .replace({"": "sin toque automático", "sin toque": "sin toque automático"}))
    F["combo"] = F.combo.str.replace("PREDICTIVO", "Predictivo").str.replace("ROBOT", "Robot") \
        .str.replace("EMAIL", "Email").str.replace("sin toque automático", "Sin toque automático")
    return F


def _tasa(x, clave):
    g = x.groupby(clave + ["combo"])[["clientes", "acuerdos"]].sum().reset_index()
    g.loc[g.clientes < MIN_CLIENTES, "combo"] = f"Otras (< {MIN_CLIENTES} clientes)"
    g = g.groupby(clave + ["combo"])[["clientes", "acuerdos"]].sum().reset_index()
    g["por_1000"] = (1000 * g.acuerdos / g.clientes).round(2)
    return g.sort_values(clave + ["por_1000"], ascending=[True] * len(clave) + [False])


def flujos(F, meses, grupo="", operador="") -> dict:
    """Acuerdos por 1.000 clientes por combinación de canales automáticos, con y sin asesor,
    y cómo cambia con localizado, barridos, intensidad, Nivel_t y Nivel_p."""
    from estrategias import cortes_cuartiles
    F = _sin_asesor(F[F.mes.isin(meses)])
    op = F[F.corte == "operador"]
    if grupo:
        op = op[op.grupo == grupo]
    if operador:
        op = op[op.operador == operador]
    if op.empty:
        return {"clientes": 0}
    tabla = _tasa(op, [])
    ase = op.groupby("asesor")[["clientes", "acuerdos"]].sum()
    asesor = {("con" if k else "sin"): {"clientes": int(v.clientes), "acuerdos": int(v.acuerdos),
                                        "por_1000": round(1000 * v.acuerdos / v.clientes, 2) if v.clientes else None}
              for k, v in ase.iterrows()}
    tot = op[["clientes", "acuerdos"]].sum()

    # Cortes por característica dentro de la operación (el operador no se guarda en estos
    # cortes). Los cuartiles de barridos se calculan con los clientes de la operación de
    # cada mes, así Q4 es "lo más barrido de esa operación".
    G = F[F.grupo == grupo] if grupo else F
    bsc = G[G.corte == "barridos_sin_combo"]
    cortes = {m: cortes_cuartiles(x.groupby("barridos").clientes.sum().to_dict()) for m, x in bsc.groupby("mes")}
    ult = max(cortes) if cortes else None
    dims = {}
    b = G[G.corte == "barridos"].copy()
    b["valor"] = [f"Q{1 + sum(v > c for c in cortes.get(m, []))}" for m, v in zip(b.mes, b.barridos)]
    dims["Barridos del mes anterior (cuartil)"] = b
    i = G[G.corte == "intensidad"].copy()
    i["valor"] = [("0" if v == 0 else "1-2" if v <= 2 else "3-4" if v <= 4 else "5-6" if v <= 6 else "7+")
                  for v in i.intensidad]
    dims["Intensidad (máx. teléfonos)"] = i
    dims["Localizado histórico"] = G[G.corte == "loc"].assign(valor=lambda d: d["loc"])
    dims["Nivel T (contacto)"] = G[G.corte == "nivel_t"].assign(valor=lambda d: d.nivel_t)
    dims["Nivel P (pago)"] = G[G.corte == "nivel_p"].assign(valor=lambda d: d.nivel_p)
    top = tabla[~tabla.combo.str.startswith("Otras")].nlargest(5, "clientes").combo.tolist()
    caracteristicas = []
    for nombre, d in dims.items():
        for valor, x in d.groupby("valor"):
            c = int(x.clientes.sum())
            if c < MIN_CLIENTES:
                continue
            fila = {"caracteristica": nombre, "valor": str(valor), "clientes": c,
                    "por_1000": round(1000 * x.acuerdos.sum() / c, 2)}
            for k, xa in x.groupby("asesor"):
                ca = int(xa.clientes.sum())
                fila["con_asesor" if k else "sin_asesor"] = round(1000 * xa.acuerdos.sum() / ca, 2) if ca >= MIN_CLIENTES else None
            fila["combos"] = {}
            for combo, xc in x[x.combo.isin(top)].groupby("combo"):
                cc = int(xc.clientes.sum())
                fila["combos"][combo] = round(1000 * xc.acuerdos.sum() / cc, 2) if cc >= MIN_CLIENTES else None
            caracteristicas.append(fila)
    return {
        "clientes": int(tot.clientes), "acuerdos": int(tot.acuerdos),
        "por_1000": round(1000 * tot.acuerdos / tot.clientes, 2) if tot.clientes else None,
        "asesor": asesor, "combos": tabla.to_dict("records"), "top": top, "caracteristicas": caracteristicas,
        "operador_en_cortes": bool(operador),
        "cortes_barridos": {"mes": ult, "cortes": [int(c) for c in cortes[ult]]} if ult else None,
    }


def _py(v):
    """Números de numpy/pandas a tipos de Python (para jsonify)."""
    import math
    if isinstance(v, dict):
        return {k: _py(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_py(x) for x in v]
    if hasattr(v, "item") and not isinstance(v, (str, bytes)):
        v = v.item()
    if isinstance(v, float) and math.isnan(v):
        return None
    return v


def datos(A, F, O, hoy: date, mes_sel="", grupo="", operador="", dia="") -> dict:
    """Lo que pinta la página (guardado en memoria hasta la próxima actualización)."""
    clave = (hoy, mes_sel, grupo, operador, dia)
    if clave not in _cache["datos"] or _cache.get("A") is not A:
        if _cache.get("A") is not A:
            _cache["datos"] = {}
        _cache["datos"][clave] = _py(_datos(A, F, O, hoy, mes_sel, grupo, operador, dia))
    return _cache["datos"][clave]


def _datos(A, F, O, hoy: date, mes_sel="", grupo="", operador="", dia="") -> dict:
    """mes_sel = "" (año; en flujos, meses cerrados) o AAAA-MM. Canales y flujos van por
    operación: un bloque por grupo (o solo el grupo elegido)."""
    meses = sorted(A.mes.unique().tolist())
    mes_actual = ct.mes_de(max(A.fecha)) if len(A) else ct.mes_de(hoy)
    cerrados = [m for m in meses if m < mes_actual]
    m_canales = [mes_sel] if mes_sel else meses
    m_flujos = [mes_sel] if mes_sel else cerrados
    activos = set(O.operador) if O is not None else None
    if operador and not grupo:
        g = A.loc[A.operador == operador, "grupo"]
        grupo = g.iloc[0] if len(g) else ""
    con_op = A[A.grupo != REBANCA]
    orden = con_op[con_op.mes.isin(m_canales)].grupo.value_counts().index.tolist()
    grupos_bloque = [grupo] if grupo else orden + [REBANCA]
    ops = A[(A.grupo == grupo) if grupo else (A.grupo != REBANCA)]
    lista_ops = sorted(o for o in ops.operador.dropna().unique() if o and (activos is None or o in activos))
    return {
        "meses": meses, "mes_actual": mes_actual, "cerrados": cerrados,
        "grupos": sorted(g for g in A.grupo.dropna().unique() if g != REBANCA) + [REBANCA],
        "grupo": grupo, "operadores": lista_ops,
        "totales": totales(A, hoy, grupo, operador, activos),
        "canales": {g: canales(A, m_canales, g, operador) for g in grupos_bloque},
        "canales_total": canales(A, m_canales, "", "") if not grupo else None,
        "flujos": {g: flujos(F, m_flujos, g, operador) for g in grupos_bloque if g != REBANCA},
        "orden_grupos": grupos_bloque, "periodo_flujos": m_flujos,
        "por_hora": por_hora(A, hoy, grupo, operador, mes_sel, dia),
    }
