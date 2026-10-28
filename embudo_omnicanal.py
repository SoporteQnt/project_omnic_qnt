"""
embudo_omnicanal.py — Embudo omnicanal por cliente (tabla Temporal.Omnic_Embudo_Omnicanal).

Una fila por cliente de la intradía de hoy (TODA la cartera, también los que no
tuvieron ningún toque) con lo que pasó en cada canal en el MES EN CURSO
(bcrodriguez 28/10/2026). Por canal: resultado (el mejor del mes), si contestó,
teléfono, franja, fecha y hora del mejor resultado, toques y respuestas.

Canales y reglas:
  - SMS (Mensajeria.Mensajeria_SMS, llega con un día de atraso): Hizo clic /
    Entregado sin clic / No entregado. El clic no trae hora: se usa la hora de
    envío del SMS (Communication_Start_Date). Toques = SMS enviados.
  - Inbound (QNT_Comercial.inbound_qnt, una fila por id_llamada, todas las
    opciones y colas como inbound.py): llamar ya es responder. Lo atendimos /
    Se perdió y le devolvimos (una gestión en los 7 días siguientes y antes de
    que volviera a llamar, la regla de inbound.py) / Se perdió.
  - Marcador (SalesForce.Campanas_Marcador): Audio, Doble vía, Triple vía y
    Predictivo. ColaOpcion (doble y triple vía) se parte por el nombre de la
    campaña (TRIPLE, DOBLE o DOLE); sin pista es triple si algún cliente pidió
    WhatsApp. Cola va con doble vía (también pasa al cliente a un asesor). La
    tabla trae una foto por registro y día (repite el estado) y conteo_llamadas
    ACUMULADO: cada estado distinto (conteo + resultado) cuenta una vez y los
    toques son las llamadas que superan el máximo anterior. El mismo día un
    registro puede pasar de "Contesto Agente" a otro resultado (EstaQ lo vuelve a
    encolar), por eso no se toma solo la última fila del día. En EstaQ los teléfonos de un cliente van en el
    MISMO registro (Teléfono 1, 2, 3…) y a BigQuery solo llegan el 1 y el 2: con
    un solo número el resultado es de ese número; con dos, el número sale de la
    gestión del asesor si contestó con agente (llamada de -5 a +30 min); si no,
    queda "tel1 o tel2".
  - Robot (Operacion_Analitica.Embudos_Robot_Advanced, sin repetidos por
    CONN_ID; solo trae la hora entera): 102 interesado, 103 no interesado,
    CV_IDENTIDAD_VALIDA, CV_INICIO, CV_BUZON. La tabla se quedó en el 15/10/2026.
  - Email: Mensajeria.Email llega solo hasta el 31/08/2026; por ahora solo el
    correo del cliente. WhatsApp: pendiente.

Contestó (resumen, franja y teléfono preferente): SMS = clic; inbound = siempre;
Audio, doble y triple vía = positivo IVR (escuchó o interactuó, reglas de
dashboard_marcador); predictivo = contestó y pasó a asesor o a la cola (o
contestó un tercero); robot = 102, 103 o validó identidad.
Franja: AM antes de las 12:00, PM desde las 12:00. La del canal es la más
repetida entre sus respuestas; si nunca respondió, entre sus toques. En el
marcador la hora de quien no contestó es la del ÚLTIMO intento (EstaQ no deja
la hora de cada intento), así que esas franjas se cargan hacia la tarde.
Teléfono preferente: el que más se repite entre las respuestas de todos los
canales; si no respondió en ninguno, entre todos los toques.
Acuerdo: columnas de la intradía de hoy (último acuerdo, acuerdos vigentes,
recaudo del mes).

Sin Flask: el cliente de BigQuery llega como parámetro. Escribe en BigQuery, así
que no corre en la copia de prueba.
    python embudo_omnicanal.py            # recrea la tabla del mes en curso
    python embudo_omnicanal.py --seco     # solo dice cuántos GB leería
"""

import sys
import time
from datetime import date, datetime

import contacto as ct
import dashboard_marcador as dm
import inbound as ib
from ciclo import _sql_grupo, _tel

P = ct.P
TZ = ct.TZ
TABLA = f"{P}.Temporal.Omnic_Embudo_Omnicanal"
TABLA_INTRADIA = f"`{dm.TABLA_INTRADIA}`"
TABLA_SMS = f"{P}.Mensajeria.Mensajeria_SMS"
TABLA_MARCADOR = f"{P}.SalesForce.Campanas_Marcador"
TABLA_ROBOT = f"{P}.Operacion_Analitica.Embudos_Robot_Advanced"
TABLA_GESTION = f"{P}.MySql.qnt_GestionOportunidad"

HORA_PM = 12  # desde esta hora la franja es PM
# Teléfono del predictivo con dos números: gestión del asesor de -5 a +30 min de la llamada.
MIN_ANTES_LLAMADA, MIN_DESPUES_LLAMADA = 5, 30

# (clave, nombre) en el orden de las columnas y del resumen.
CANALES = [("sms", "SMS"), ("inbound", "Inbound"), ("audio", "Audio"), ("doble", "Doble vía"),
           ("triple", "Triple vía"), ("predictivo", "Predictivo"), ("robot", "Robot")]

# Resultado de EstaQ → (texto, rango). El rango elige el mejor resultado del mes (mayor = mejor).
RESULTADOS_MARCADOR = {
    "Predictivo - Contesto Agente": ("Contestó y pasó a asesor", 9),
    "Ingreso Cola": ("Contestó y entró a la cola", 8),
    "Cola Opcion (Marco 1)": ("Marcó 1", 8),
    "Envia WhatsApp": ("Pidió WhatsApp", 8),
    "Efectiva Audio 1": ("Escuchó el audio", 7),
    "Equivocado": ("Contestó un tercero (equivocado)", 6),
    "No Efectiva": ("Contestó, no efectiva", 6),
    "Contestada sin Procesar": ("Contestó y colgó", 5),
    "Maquina Contestadora": ("Buzón / máquina", 4),
    "Ocupado": ("Ocupado", 3),
    "Marcado, no contestado": ("No contestó", 3),
    "Remarcar": ("No contestó", 3),
    # A BigQuery solo llegan registros que el marcador ya tomó (conteo_llamadas >= 1 siempre):
    # "No Marcado" es un registro ya marcado que quedó en cola para volver a marcar, sin resultado.
    "No Marcado": ("Marcado, quedó para remarcar", 3),
    "Desconectado": ("Desconectado", 2),
}
# "Pendiente Marcar Telefono N": el teléfono anterior no contestó y sigue el N.
PENDIENTE_OTRO_TELEFONO = ("No contestó, pasó al siguiente teléfono", 3)
CONTESTA_PREDICTIVO = ("Predictivo - Contesto Agente", "Ingreso Cola", "Equivocado", "No Efectiva")

# Robot: COD_ACT → (texto, rango, contestó).
RESULTADOS_ROBOT = {
    "102": ("Interesado (102)", 7, True),
    "103": ("Contestó, no interesado (103)", 6, True),  # llegó al final del flujo
    "CV_IDENTIDAD_VALIDA": ("Contestó y validó identidad", 5, True),
    "CV_INICIO": ("Contestó y colgó al inicio", 4, False),
    "CV_BUZON": ("Buzón", 3, False),
}
ROBOT_SIN_CODIGO = ("Sin código", 2, False)


def _l(valores) -> str:
    return ", ".join("'" + v.replace("'", "\\'") + "'" for v in valores)


def _mail(col: str) -> str:
    return f"NULLIF(LOWER(REGEXP_REPLACE(IFNULL({col}, ''), r'\\s', '')), '')"


def _v(x) -> str:
    """Valor de Python como literal de SQL (texto, número o booleano)."""
    return "'" + x.replace("'", "\\'") + "'" if isinstance(x, str) else str(x).upper()


def _case(col: str, mapa: dict, i: int, otro: str, extra: str = "") -> str:
    """CASE con el elemento i de cada valor de `mapa`; `otro` es SQL (el ELSE)."""
    whens = " ".join(f"WHEN {col} = '{k}' THEN {_v(t[i])}" for k, t in mapa.items())
    return f"CASE {whens} {extra} ELSE {otro} END"


def _sql_marcador_resultado() -> tuple:
    """(texto, rango, contestó) de una fila del marcador (alias m, columnas resultado y canal).
    Un resultado que no está en RESULTADOS_MARCADOR sale con su texto de EstaQ y rango 3."""
    pend = "WHEN STARTS_WITH(m.resultado, 'Pendiente Marcar') THEN {}"
    texto = _case("m.resultado", RESULTADOS_MARCADOR, 0, "m.resultado", pend.format(_v(PENDIENTE_OTRO_TELEFONO[0])))
    rango = _case("m.resultado", RESULTADOS_MARCADOR, 1, "3", pend.format(_v(PENDIENTE_OTRO_TELEFONO[1])))
    contesto = (f"IF(m.canal = 'predictivo', m.resultado IN ({_l(CONTESTA_PREDICTIVO)}), "
                f"m.resultado IN ({_l(dm.RESULTADOS_POSITIVO_IVR)}))")
    return texto, rango, contesto


def sql_tabla(ini: date, hoy: date) -> str:
    """SELECT de la tabla: una fila por cliente de la intradía de hoy, toques de ini a hoy."""
    d_ini, d_hoy = f"DATE '{ini.isoformat()}'", f"DATE '{hoy.isoformat()}'"
    sin_agente = ", ".join(f"'{a}'" for a in ib.SIN_AGENTE)
    m_texto, m_rango, m_contesto = _sql_marcador_resultado()
    r_texto, r_rango, r_contesto = (_case("r.cod", RESULTADOS_ROBOT, i, _v(ROBOT_SIN_CODIGO[i])) for i in range(3))
    orden = " ".join(f"WHEN '{k}' THEN {i}" for i, (k, _) in enumerate(CANALES))
    nombre = " ".join(f"WHEN '{k}' THEN '{n}'" for k, n in CANALES)
    columnas = ",\n    ".join(
        f"MAX(IF(p.canal = '{k}', p.mejor.resultado, NULL)) AS {k}_resultado, "
        f"MAX(IF(p.canal = '{k}', IF(p.contesto, 'Sí', 'No'), NULL)) AS {k}_contesto, "
        f"MAX(IF(p.canal = '{k}', COALESCE(p.mejor.tel, p.mejor.tel_opciones), NULL)) AS {k}_telefono, "
        f"MAX(IF(p.canal = '{k}', f.franja, NULL)) AS {k}_franja, "
        f"MAX(IF(p.canal = '{k}', p.mejor.ts, NULL)) AS {k}_fecha_hora, "
        f"SUM(IF(p.canal = '{k}', p.toques, 0)) AS {k}_toques, "
        f"SUM(IF(p.canal = '{k}', p.respuestas, 0)) AS {k}_respuestas" for k, _ in CANALES)
    salida = ",\n  ".join(
        f"v.{k}_resultado, v.{k}_contesto, v.{k}_telefono, v.{k}_franja, v.{k}_fecha_hora, "
        f"IFNULL(v.{k}_toques, 0) AS {k}_toques, IFNULL(v.{k}_respuestas, 0) AS {k}_respuestas" for k, _ in CANALES)
    return f"""
WITH base AS (   -- toda la cartera de la intradía de hoy
  SELECT i.Contacto__c AS cli, IFNULL(i.Operado_Por__c, '') AS operador, {_sql_grupo('i.Operado_Por__c')} AS operacion,
         i.localizado_historico,
         COALESCE({_mail('i.email_1')}, {_mail('i.email_2')}, {_mail('i.email_3')}) AS correo,
         i.Estado_Acuerdo_Pago_1 AS estado_acuerdo, i.Fecha_Acuerdo_de_Pago__c_1 AS fecha_acuerdo,
         i.Vr_Total_Acuerdo__c_1 AS valor_acuerdo, i.Canal_Acuerdo__c_1 AS canal_acuerdo,
         i.Acuerdos_vigentes AS acuerdos_vigentes, i.Recaudo_Mes_Actual AS recaudo_mes
  FROM ({ct.sql_campanas_unicas(TABLA_INTRADIA)}) i
  WHERE IFNULL(i.Contacto__c, '') != ''
),
gest AS (        -- gestiones del mes: teléfono del predictivo y devoluciones del inbound
  SELECT ID_ContactoSalesforce AS cli, ges_fechaGestion AS ts, {_tel('ges_ubicacionContactoName')} AS tel
  FROM `{TABLA_GESTION}`
  WHERE ges_fechaGestion >= DATETIME({d_ini}) AND ges_fechaGestion <= CURRENT_DATETIME('{TZ}')
    AND IFNULL(ID_ContactoSalesforce, '') != ''
),
-- ── SMS ──
sms AS (
  SELECT Contacto__c AS cli, {_tel('CAST(`To` AS STRING)')} AS tel,
         SAFE.PARSE_DATETIME('%d/%m/%Y %H:%M:%S', Communication_Start_Date) AS ts,
         LOGICAL_OR(Status = 'Delivered') AS entregado, MAX(IFNULL(Clicks, 0)) AS clics
  FROM `{TABLA_SMS}`
  WHERE Done_At BETWEEN {d_ini} AND {d_hoy} AND IFNULL(Contacto__c, '') != ''
  GROUP BY Contacto__c, tel, ts, Done_At, IFNULL(Communication_Name, ''), IFNULL(Id_Mensaje_, '')
),
ev_sms AS (
  SELECT cli, 'sms' AS canal, ts, tel, CAST(NULL AS STRING) AS tel_opciones,
         CASE WHEN clics > 0 THEN 'Hizo clic' WHEN entregado THEN 'Entregado sin clic' ELSE 'No entregado' END AS resultado,
         CASE WHEN clics > 0 THEN 3 WHEN entregado THEN 2 ELSE 1 END AS rango,
         clics > 0 AS contesto, 1 AS toques
  FROM sms
),
-- ── Inbound ──
inb AS (
  SELECT id_llamada, ANY_VALUE(contacto_c) AS cli, ANY_VALUE({_tel('telefono')}) AS tel,
         MIN(DATETIME(SAFE.PARSE_DATE('%Y-%m-%d', fecha_llamada), SAFE.PARSE_TIME('%H:%M:%S', hora_llamada))) AS ts,
         LOGICAL_OR(IFNULL(agente, '') NOT IN ('', {sin_agente})) AS atendida
  FROM `{ib.TABLA_INBOUND}`
  WHERE fecha_llamada BETWEEN CAST({d_ini} AS STRING) AND CAST({d_hoy} AS STRING) AND IFNULL(contacto_c, '') != ''
  GROUP BY id_llamada
),
inb_sig AS (SELECT *, LEAD(ts) OVER (PARTITION BY cli ORDER BY ts) AS sig FROM inb),
inb_dev AS (     -- llamada perdida con una gestión después y antes de que el cliente volviera a llamar
  SELECT DISTINCT i.id_llamada
  FROM inb_sig i JOIN gest g ON g.cli = i.cli AND g.ts > i.ts
       AND g.ts <= DATETIME_ADD(i.ts, INTERVAL {ib.VENTANA_DIAS} DAY)
       AND (i.sig IS NULL OR g.ts < DATETIME_SUB(i.sig, INTERVAL {ib.MIN_ANTES_GESTION} MINUTE))
  WHERE NOT i.atendida
),
ev_inb AS (
  SELECT i.cli, 'inbound', i.ts, i.tel, CAST(NULL AS STRING),
         CASE WHEN i.atendida THEN 'Llamó y lo atendimos' WHEN d.id_llamada IS NOT NULL THEN 'Llamó, se perdió y le devolvimos'
              ELSE 'Llamó y se perdió' END,
         CASE WHEN i.atendida THEN 3 WHEN d.id_llamada IS NOT NULL THEN 2 ELSE 1 END,
         TRUE, 1
  FROM inb i LEFT JOIN inb_dev d USING (id_llamada)
),
-- ── Marcador ──
mc0 AS (
  SELECT DISTINCT Fecha, CodCampanna, Nombre, Tipo, Info1 AS cli, IFNULL(Telefono1, '') AS t1_crudo,
         {_tel('Telefono1')} AS t1, {_tel('Telefono2')} AS t2,
         IFNULL(SAFE_CAST(conteo_llamadas AS INT64), 0) AS n, IFNULL(resultado, 'No Marcado') AS resultado,
         SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', SUBSTR(FechaMod, 1, 19)) AS fmod,
         SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', SUBSTR(Fecha_Llamada, 1, 19)) AS fll
  FROM `{TABLA_MARCADOR}`
  WHERE Fecha BETWEEN {d_ini} AND {d_hoy} AND Tipo IN ('Audio', 'Cola', 'ColaOpcion', 'Predictivo')
    AND IFNULL(Info1, '') != ''
),
mc1 AS (         -- cada estado del registro una vez (la foto de cada día lo repite): el primero
  SELECT * FROM mc0
  QUALIFY ROW_NUMBER() OVER (PARTITION BY CodCampanna, cli, t1_crudo, n, resultado ORDER BY Fecha, fmod) = 1
),
via AS (
  SELECT CodCampanna, CASE
    WHEN ANY_VALUE(Tipo) = 'Predictivo' THEN 'predictivo'
    WHEN ANY_VALUE(Tipo) = 'Audio' THEN 'audio'
    WHEN ANY_VALUE(Tipo) = 'Cola' THEN 'doble'
    WHEN LOGICAL_OR(REGEXP_CONTAINS(UPPER(IFNULL(Nombre, '')), r'TRIPLE')) THEN 'triple'
    WHEN LOGICAL_OR(REGEXP_CONTAINS(UPPER(IFNULL(Nombre, '')), r'DOBLE|DOLE')) THEN 'doble'
    WHEN LOGICAL_OR(resultado = 'Envia WhatsApp') THEN 'triple'
    ELSE 'doble' END AS canal
  FROM mc1 GROUP BY CodCampanna
),
mc2 AS (         -- conteo_llamadas es acumulado: llamadas nuevas = lo que supera el máximo anterior
  SELECT m.*, v.canal,
         GREATEST(m.n - IFNULL(MAX(m.n) OVER (PARTITION BY m.CodCampanna, m.cli, m.t1_crudo ORDER BY m.Fecha, m.fmod, m.n
                                               ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING), 0), 0) AS nuevas
  FROM mc1 m JOIN via v USING (CodCampanna)
),
mc_tel AS (      -- con dos números: el que quedó en la gestión del asesor
  SELECT m.CodCampanna, m.cli, m.t1_crudo, m.fll,
         ARRAY_AGG(g.tel ORDER BY ABS(DATETIME_DIFF(g.ts, m.fll, SECOND)) LIMIT 1)[OFFSET(0)] AS tel
  FROM mc2 m JOIN gest g ON g.cli = m.cli AND g.tel IS NOT NULL
       AND g.ts BETWEEN DATETIME_SUB(m.fll, INTERVAL {MIN_ANTES_LLAMADA} MINUTE)
                    AND DATETIME_ADD(m.fll, INTERVAL {MIN_DESPUES_LLAMADA} MINUTE)
  WHERE m.t2 IS NOT NULL AND m.resultado = 'Predictivo - Contesto Agente'
  GROUP BY 1, 2, 3, 4
),
ev_mc AS (       -- hora: la de la llamada con asesor; si no, la del último intento si hubo llamadas nuevas
  SELECT m.cli, m.canal,
         COALESCE(IF(m.resultado = 'Predictivo - Contesto Agente', m.fll, NULL), IF(m.nuevas > 0, m.fmod, NULL)),
         IF(m.t2 IS NULL, m.t1, t.tel),
         IF(m.t2 IS NOT NULL AND t.tel IS NULL, CONCAT(COALESCE(m.t1, NULLIF(m.t1_crudo, ''), '?'), ' o ', m.t2), NULL),
         {m_texto}, {m_rango}, {m_contesto}, m.nuevas
  FROM mc2 m LEFT JOIN mc_tel t
       ON t.CodCampanna = m.CodCampanna AND t.cli = m.cli AND t.t1_crudo = m.t1_crudo AND t.fll = m.fll
),
-- ── Robot ──
ev_rob AS (
  SELECT r.cli, 'robot', DATETIME(r.dia, TIME(r.Hora, 0, 0)), {_tel('CAST(r.TELEPHONE AS STRING)')}, CAST(NULL AS STRING),
         {r_texto}, {r_rango}, {r_contesto}, 1
  FROM (SELECT Contacto__c AS cli, SAFE.PARSE_DATE('%Y-%m-%d', SUBSTR(Fecha_dia, 1, 10)) AS dia, Hora, TELEPHONE,
               IFNULL(COD_ACT, '') AS cod
        FROM `{TABLA_ROBOT}`
        WHERE SUBSTR(Fecha_dia, 1, 10) BETWEEN CAST({d_ini} AS STRING) AND CAST({d_hoy} AS STRING)
          AND IFNULL(Contacto__c, '') != ''
        QUALIFY ROW_NUMBER() OVER (PARTITION BY COALESCE(CONN_ID, CONCAT(Contacto__c, Fecha_dia,
                    CAST(Hora AS STRING), IFNULL(COD_ACT, ''))) ORDER BY Fecha_dia) = 1) r
),
ev AS (
  SELECT * FROM (
    SELECT * FROM ev_sms UNION ALL SELECT * FROM ev_inb UNION ALL SELECT * FROM ev_mc UNION ALL SELECT * FROM ev_rob)
  WHERE cli IN (SELECT cli FROM base)
),
-- ── Por cliente y canal ──
pc AS (
  SELECT cli, canal,
         ARRAY_AGG(STRUCT(resultado, tel, tel_opciones, ts) ORDER BY rango DESC, ts DESC, resultado, tel LIMIT 1)[OFFSET(0)] AS mejor,
         LOGICAL_OR(contesto) AS contesto, SUM(toques) AS toques, COUNTIF(contesto) AS respuestas
  FROM ev GROUP BY cli, canal
),
fr AS (          -- franja: la más repetida entre las respuestas; si no respondió, entre los toques
  SELECT cli, canal, ARRAY_AGG(franja ORDER BY nr DESC, na DESC, ult DESC, franja LIMIT 1)[OFFSET(0)] AS franja
  FROM (SELECT cli, canal, IF(EXTRACT(HOUR FROM ts) < {HORA_PM}, 'AM', 'PM') AS franja,
               COUNTIF(contesto) AS nr, SUM(toques) AS na, MAX(ts) AS ult
        FROM ev WHERE ts IS NOT NULL AND (toques > 0 OR contesto) GROUP BY 1, 2, 3)
  GROUP BY cli, canal
),
tp AS (          -- teléfono preferente: el más repetido entre las respuestas; si no, entre los toques
  SELECT cli, ARRAY_AGG(STRUCT(tel, nr, na) ORDER BY nr DESC, na DESC, ult DESC, tel LIMIT 1)[OFFSET(0)] AS t
  FROM (SELECT cli, tel, COUNTIF(contesto) AS nr, SUM(toques) AS na, MAX(ts) AS ult
        FROM ev WHERE tel IS NOT NULL AND (toques > 0 OR contesto) GROUP BY 1, 2)
  GROUP BY cli
),
v AS (
  SELECT p.cli,
    {columnas},
    ARRAY_AGG(IF(p.contesto, CASE p.canal {nombre} END, NULL) IGNORE NULLS
              ORDER BY CASE p.canal {orden} END) AS c_si,
    ARRAY_AGG(IF(NOT p.contesto AND p.toques > 0, CASE p.canal {nombre} END, NULL) IGNORE NULLS
              ORDER BY CASE p.canal {orden} END) AS c_no
  FROM pc p LEFT JOIN fr f USING (cli, canal)
  GROUP BY p.cli
)
SELECT b.cli AS Contacto__c, b.operador, b.operacion, b.localizado_historico, b.correo,
  tp.t.tel AS tel_preferente, tp.t.nr AS tel_preferente_respuestas, tp.t.na AS tel_preferente_toques,
  b.estado_acuerdo, b.fecha_acuerdo, b.valor_acuerdo, b.canal_acuerdo, b.acuerdos_vigentes, b.recaudo_mes,
  IFNULL(ARRAY_LENGTH(v.c_si), 0) + IFNULL(ARRAY_LENGTH(v.c_no), 0) AS canales_tocados,
  IFNULL(ARRAY_LENGTH(v.c_si), 0) AS canales_contesto,
  CASE WHEN IFNULL(ARRAY_LENGTH(v.c_si), 0) + IFNULL(ARRAY_LENGTH(v.c_no), 0) = 0 THEN 'Sin toques en el mes'
       WHEN IFNULL(ARRAY_LENGTH(v.c_si), 0) = 0 THEN CONCAT('No contestó en: ', ARRAY_TO_STRING(v.c_no, ', '))
       ELSE CONCAT('Contestó en: ', ARRAY_TO_STRING(v.c_si, ', '),
                   IF(IFNULL(ARRAY_LENGTH(v.c_no), 0) > 0, CONCAT(' · No contestó en: ', ARRAY_TO_STRING(v.c_no, ', ')), ''))
  END AS resumen,
  {salida},
  FORMAT_DATE('%Y-%m', {d_ini}) AS mes, CURRENT_DATETIME('{TZ}') AS actualizado
FROM base b LEFT JOIN v USING (cli) LEFT JOIN tp USING (cli)
"""


def actualizar(client, hoy: date, seco: bool = False) -> dict:
    """Recrea la tabla con el mes en curso (CREATE OR REPLACE). Devuelve segundos, GB y filas."""
    import modo_prueba
    from google.cloud import bigquery
    sql = f"CREATE OR REPLACE TABLE `{TABLA}` AS\n{sql_tabla(hoy.replace(day=1), hoy)}"
    if seco:
        job = client.query(sql, job_config=bigquery.QueryJobConfig(dry_run=True, use_query_cache=False))
        return {"gb": round(job.total_bytes_processed / 1e9, 1)}
    if modo_prueba.es_copia_prueba():
        raise modo_prueba.AccionBloqueadaEnCopia("La copia de prueba no escribe en BigQuery.")
    t0 = time.time()
    job = client.query(sql, job_config=bigquery.QueryJobConfig(use_query_cache=False))
    job.result()
    return {"segundos": round(time.time() - t0, 1), "gb": round((job.total_bytes_processed or 0) / 1e9, 1),
            "filas": client.get_table(TABLA).num_rows}


if __name__ == "__main__":
    import pytz
    from conexion_bigquery import get_bigquery_client
    print(actualizar(get_bigquery_client(), datetime.now(pytz.timezone(TZ)).date(), seco="--seco" in sys.argv))
