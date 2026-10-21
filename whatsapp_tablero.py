"""
whatsapp_tablero.py — Datos de la pestaña WhatsApp › Tablero.

Hoy no se cargan campañas de WhatsApp: los clientes llegan por el link WS de
los SMS, por el IVR triple vía ("Envia WhatsApp") o escriben por su cuenta, y
los atiende el bot o un asesor de TeleAmigo. Este módulo mide ese tráfico.

Fuente: SalesForce.Datos_TeleAmigo_WP, un registro por mensaje (direccion
ENTRADA/SALIDA; agente 'Cliente', 'Automatico' = bot o el usuario del asesor).
En 2026 celular_origen es siempre la línea de QNT y celular_destino el
cliente, en los dos sentidos. La cédula casi no se llena desde junio de 2026,
así que el cliente se busca por el celular en ContactLocation__c (Name con 57,
Tipo_Ubicacion__c = 'Celular'; cruza ~91 %). Si el celular es de varios
clientes se toma el que está en la intradía de ese mes.

Reglas (propuesta inicial, 21/10/2026):
  - Conversación = cliente × día con al menos un mensaje.
  - Acuerdo (SalesForce.Acuerdo_Pago__c, última versión por Id, sin ANULADO*,
    uno por cliente y día de creación). Canal_Acuerdo__c no tiene WhatsApp, así
    que se miden dos cifras (decidido con jcdelgadillo el 21/10/2026, porque
    "el cliente escribió en los 7 días antes" daba 41-55 % de los acuerdos: el
    69 % de esos mensajes llegaba en la última hora, con el asesor cerrando por
    teléfono, y el 93 % también tenía contacto por voz):
      * Originados por WhatsApp (cifra principal, campo a): en los 7 días antes
        del acuerdo el primer mensaje fue del cliente y llegó antes de cualquier
        "Cliente contactado" por otro canal. Va a la última conversación en que
        el cliente escribió. ~9-13 % de los acuerdos.
      * Con apoyo de WhatsApp (campo ap, en el contexto por día del acuerdo):
        hubo una gestión "Cliente contactado" por WhatsApp en
        qnt_GestionOportunidad en los 7 días antes (hasta 10 minutos después).
        ~18-22 %.
  - Recaudo: pagos (Registro_Pago__c, última versión por Id, sin ANULADO) de
    los clientes con acuerdo originado, desde el día del acuerdo hasta 30 días
    después.
  - Origen de la conversación: IVR triple vía (Envia WhatsApp ese día o el
    anterior), SMS WhatsApp (SMS WS entregado en los 3 días anteriores), Directo
    (el cliente escribió sin ninguno de los dos) o QNT escribió (el cliente no
    escribió ese día).
  - Operación = Operado_Por__c de la intradía del mes, agrupado como
    informe_marcador.operacion.

Tipificación (MySql.qnt_GestionOportunidad, hora Colombia, ges_canal con
WHATSAPP): WHATSAPP INBOUND / OUTBOUND = gestiones de asesores (nombre en
ges_creadoPor, celular en ges_ubicacionContactoName); BOT WHATSAPP = bot (hasta
ago-2026); WHATSAPP y WHATSAPP DIGITAL = el envío automático de 2024-2025
(Procesos Batch / Landing Digital), que se apagó en febrero de 2026. Una
conversación está tipificada si el cliente tiene una gestión de WhatsApp ese
día; contacto efectivo = esa gestión dice CLIENTE CONTACTADO. ges_observacion
es texto libre con datos del cliente: no se lee.

Antes y después (historia, desde 2024): por mes, gestiones de WhatsApp por
canal y acuerdos con apoyo de WhatsApp (misma regla: "Cliente contactado" por
WhatsApp en los 7 días antes), contra todos los acuerdos del mes. Los
originados no van aquí: el registro de mensajes empieza en septiembre de 2024
y el envío automático lo iniciaba QNT.

Sin Flask: el cliente de BigQuery llega como parámetro.
"""

import json
import os
from collections import defaultdict
from datetime import date, datetime

from informe_marcador import operacion

P = "capable-arbor-209819"
TABLA_WP = f"{P}.SalesForce.Datos_TeleAmigo_WP"
TABLA_GESTION = f"{P}.MySql.qnt_GestionOportunidad"
DESDE = date(2026, 1, 1)
DESDE_HISTORIA = date(2024, 1, 1)
CANALES_AUTOMATICOS = ("WHATSAPP", "WHATSAPP DIGITAL")  # envío automático, apagado en feb-2026
CANAL_BOT = "BOT WHATSAPP"
CANALES_ASESOR = ("WHATSAPP INBOUND", "WHATSAPP OUTBOUND")
CONTACTADO = "CLIENTE CONTACTADO"
DIAS_ACUERDO = 7       # ventana antes del acuerdo para originados y con apoyo
MINUTOS_REGISTRO = 10  # una gestión registrada hasta N minutos después del acuerdo todavía cuenta como apoyo
DIAS_RECAUDO = 30      # pagos hasta N días después del acuerdo
DIAS_SMS = 3           # SMS WS en los N días antes de la conversación
SIN_OPERACION = "SIN OPERACIÓN"
NO_ASESOR = ("Automatico", "Cliente")
# Subir VERSION cuando cambien las consultas o los campos: la caché de otra versión se recalcula.
VERSION = 3
ARCHIVO_CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache", "whatsapp_tablero.json")

ORIGENES = ["IVR triple vía", "SMS WhatsApp", "Directo", "QNT escribió"]

# Campos de cada fila (cortos, como tablero_robots):
#   cv conversaciones, ce el cliente escribió, ca atendidas por un asesor,
#   cb solo bot (escribió y respondió solo el bot), sr sin respuesta,
#   ms mensajes, me de entrada, mb del bot, ma de asesores,
#   a acuerdos originados, va su valor, cre clientes con pago, re valor recaudado,
#   trs/trn suma y número de tiempos de primera respuesta del asesor (minutos),
#   sc conversaciones sin cliente identificado,
#   tg tipificadas (gestión de WhatsApp del cliente ese día), tk con contacto efectivo.
CAMPOS = ["cv", "ce", "ca", "cb", "sr", "ms", "me", "mb", "ma", "a", "va", "cre", "re", "trs", "trn", "sc", "tg", "tk"]


def _intradias(client, desde: date, hoy: date) -> str:
    """UNION de la intradía de cada mes (cerrados en Tablas_Mensuales, el actual en vivo)."""
    import contacto as ct
    partes, m = [], date(desde.year, desde.month, 1)
    while m <= hoy:
        tabla = f"{P}.Tablas_Mensuales.Campanas_intradia_{m:%Y_%m}"
        if (m.year, m.month) == (hoy.year, hoy.month):
            tabla = f"{P}.Campanas.Campanas_intradia"
        else:
            try:
                client.get_table(tabla)
            except Exception:
                tabla = f"{P}.Campanas.Campanas_intradia"  # el mes recién cerrado aún no tiene foto
        partes.append(f"SELECT '{m:%Y-%m}' AS mes, Contacto__c AS cli, Operado_Por__c AS op "
                      f"FROM ({ct.sql_campanas_unicas(f'`{tabla}`')})")
        m = date(m.year + (m.month == 12), m.month % 12 + 1, 1)
    return "\nUNION ALL\n".join(partes)


_DESTINO_WS = r"REGEXP_EXTRACT(UPPER(IFNULL(Id_Mensaje_, '')), r'-([A-Z]+)\d*$') = 'WS'"


def sql_conversaciones(intra: str, desde: date, hoy: date) -> str:
    """Una fila por conversación (cliente × día) con sus mensajes, origen y acuerdos."""
    no_asesor = ", ".join(f"'{a}'" for a in NO_ASESOR)
    return rf"""
WITH
wp AS (
  SELECT CAST(celular_destino AS STRING) AS tel, CAST(celular_origen AS STRING) AS linea, direccion, agente,
         SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', fecha_mensaje) AS ts
  FROM `{TABLA_WP}`
  WHERE fecha BETWEEN '{desde.isoformat()}' AND '{hoy.isoformat()}'),
intra AS ({intra}),
meses AS (SELECT DISTINCT FORMAT_DATETIME('%Y-%m', ts) AS mes FROM wp WHERE ts IS NOT NULL),
-- Un cliente por celular y mes: primero el que está en la intradía de ese mes.
tel_cli AS (
  SELECT tel, mes, ARRAY_AGG(STRUCT(cli, op) ORDER BY op IS NULL, cli LIMIT 1)[OFFSET(0)] AS c
  FROM (SELECT DISTINCT l.Name AS tel, m.mes, l.Contacto__c AS cli, i.op
        FROM `{P}.SalesForce.ContactLocation__c` l
        CROSS JOIN meses m
        LEFT JOIN intra i ON i.cli = l.Contacto__c AND i.mes = m.mes
        WHERE NOT l.IsDeleted AND l.Tipo_Ubicacion__c = 'Celular' AND l.Contacto__c IS NOT NULL
          AND l.Name IN (SELECT DISTINCT tel FROM wp))
  GROUP BY 1, 2),
m AS (
  SELECT wp.*, DATE(wp.ts) AS f, tc.c.cli IS NOT NULL AS cruza,
         IFNULL(tc.c.cli, CONCAT('tel:', wp.tel)) AS cli, tc.c.op AS op,
         direccion = 'SALIDA' AND agente NOT IN ({no_asesor}) AS es_asesor
  FROM wp LEFT JOIN tel_cli tc ON tc.tel = wp.tel AND tc.mes = FORMAT_DATETIME('%Y-%m', wp.ts)
  WHERE wp.ts IS NOT NULL),
conv AS (
  SELECT cli, f, ANY_VALUE(op) AS op, LOGICAL_OR(cruza) AS cruza, COUNT(*) AS ms,
         COUNTIF(direccion = 'ENTRADA') AS me, COUNTIF(direccion = 'SALIDA' AND agente = 'Automatico') AS mb,
         COUNTIF(es_asesor) AS ma,
         MIN(IF(direccion = 'ENTRADA', ts, NULL)) AS t_ent, MIN(ts) AS t0,
         APPROX_TOP_COUNT(linea, 1)[OFFSET(0)].value AS linea,
         APPROX_TOP_COUNT(IF(es_asesor, agente, NULL), 2) AS top_asesor
  FROM m GROUP BY 1, 2),
resp AS (  -- primera respuesta de un asesor después del primer mensaje del cliente
  SELECT c.cli, c.f, MIN(m.ts) AS t_resp
  FROM conv c JOIN m ON m.cli = c.cli AND m.f = c.f AND m.es_asesor AND m.ts >= c.t_ent
  GROUP BY 1, 2),
sms AS (
  SELECT DISTINCT Contacto__c AS cli, Done_At AS f
  FROM `{P}.Mensajeria.Mensajeria_SMS`
  WHERE Done_At BETWEEN DATE_SUB(DATE '{desde.isoformat()}', INTERVAL {DIAS_SMS} DAY) AND DATE '{hoy.isoformat()}'
    AND Status = 'Delivered' AND {_DESTINO_WS}
    AND Contacto__c IN (SELECT cli FROM conv WHERE cruza)),
ivr AS (
  SELECT DISTINCT Info1 AS cli, Fecha AS f
  FROM `{P}.SalesForce.Campanas_Marcador`
  WHERE Fecha BETWEEN DATE_SUB(DATE '{desde.isoformat()}', INTERVAL 1 DAY) AND DATE '{hoy.isoformat()}'
    AND Resultado = 'Envia WhatsApp' AND Info1 IN (SELECT cli FROM conv WHERE cruza)),
acu AS (
  SELECT Contacto__c AS cli, DATE(MIN(ts), 'America/Bogota') AS fa, DATETIME(MIN(ts), 'America/Bogota') AS ts_acu,
         SUM(Vr_Total_Acuerdo__c) AS valor
  FROM (SELECT Id, Contacto__c, Estado__c, Vr_Total_Acuerdo__c, TIMESTAMP(CreatedDate) AS ts,
               ROW_NUMBER() OVER (PARTITION BY Id ORDER BY SystemModstamp DESC) AS rn
        FROM `{P}.SalesForce.Acuerdo_Pago__c`
        WHERE Fecha_Acuerdo_de_Pago >= DATE '{desde.isoformat()}'
          AND Contacto__c IN (SELECT cli FROM conv WHERE cruza))
  WHERE rn = 1 AND NOT STARTS_WITH(UPPER(IFNULL(Estado__c, '')), 'ANULADO')
  GROUP BY Contacto__c, DATE(ts, 'America/Bogota')),
-- Originado por WhatsApp: en los 7 días antes del acuerdo, el primer mensaje fue del
-- cliente y llegó antes de cualquier contacto por otro canal ("Cliente contactado" que
-- no es de WhatsApp en qnt_GestionOportunidad).
ventana AS (
  SELECT a.cli, a.fa, a.ts_acu,
         ARRAY_AGG(m.direccion ORDER BY m.ts LIMIT 1)[OFFSET(0)] AS primera_dir,
         MIN(IF(m.direccion = 'ENTRADA', m.ts, NULL)) AS pri_ent
  FROM acu a JOIN m ON m.cli = a.cli AND m.ts < a.ts_acu AND m.ts >= DATETIME_SUB(a.ts_acu, INTERVAL {DIAS_ACUERDO} DAY)
  GROUP BY 1, 2, 3),
voz AS (
  SELECT ID_ContactoSalesforce AS cli, ges_fechaGestion AS ts
  FROM `{TABLA_GESTION}`
  WHERE ges_estadoContacto = '{CONTACTADO}' AND NOT REGEXP_CONTAINS(IFNULL(ges_canal, ''), 'WHATSAPP')
    AND ges_fechaGestion >= DATETIME_SUB(DATETIME '{desde.isoformat()}', INTERVAL {DIAS_ACUERDO} DAY)
    AND ID_ContactoSalesforce IN (SELECT cli FROM ventana)),
originados AS (
  SELECT v.cli, v.fa FROM ventana v
  WHERE v.primera_dir = 'ENTRADA'
    AND NOT EXISTS (SELECT 1 FROM voz WHERE voz.cli = v.cli AND voz.ts < v.pri_ent
                    AND voz.ts >= DATETIME_SUB(v.ts_acu, INTERVAL {DIAS_ACUERDO} DAY))),
-- Cada acuerdo originado va a la última conversación en que el cliente escribió en los 7 días antes.
atrib AS (
  SELECT a.cli, a.fa, a.valor, MAX(c.f) AS f_conv
  FROM acu a JOIN originados o ON o.cli = a.cli AND o.fa = a.fa
  JOIN conv c ON c.cli = a.cli AND c.t_ent IS NOT NULL
   AND c.t_ent < a.ts_acu AND c.t_ent >= DATETIME_SUB(a.ts_acu, INTERVAL {DIAS_ACUERDO} DAY)
  GROUP BY 1, 2, 3),
pag AS (
  SELECT cli, fp, v FROM (
    SELECT Contacto__c AS cli, SAFE_CAST(SUBSTR(Fecha_Pago__c, 1, 10) AS DATE) AS fp, Valor_Pago__c AS v, Estado__c, IsDeleted,
           ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC) AS rn
    FROM `{P}.SalesForce.Registro_Pago__c`
    WHERE Fecha_Pago__c >= '{desde.isoformat()}' AND Contacto__c IN (SELECT cli FROM atrib))
  WHERE rn = 1 AND IFNULL(Estado__c, '') != 'ANULADO' AND NOT IFNULL(IsDeleted, FALSE) AND v > 0 AND fp IS NOT NULL),
rec AS (
  SELECT t.cli, t.f_conv, t.fa, SUM(p.v) AS re
  FROM atrib t JOIN pag p ON p.cli = t.cli AND p.fp BETWEEN t.fa AND DATE_ADD(t.fa, INTERVAL {DIAS_RECAUDO} DAY)
  GROUP BY 1, 2, 3),
res AS (
  SELECT t.cli, t.f_conv AS f, COUNT(*) AS a, SUM(t.valor) AS va, COUNTIF(r.re > 0) AS cre, SUM(r.re) AS re
  FROM atrib t LEFT JOIN rec r ON r.cli = t.cli AND r.fa = t.fa
  GROUP BY 1, 2),
tip AS (  -- gestiones de WhatsApp del cliente ese día (hora Colombia)
  SELECT ID_ContactoSalesforce AS cli, DATE(ges_fechaGestion) AS f, LOGICAL_OR(ges_estadoContacto = '{CONTACTADO}') AS tk
  FROM `{TABLA_GESTION}`
  WHERE REGEXP_CONTAINS(ges_canal, 'WHATSAPP') AND ges_fechaGestion >= DATETIME '{desde.isoformat()}'
    AND ID_ContactoSalesforce IN (SELECT cli FROM conv WHERE cruza)
  GROUP BY 1, 2)
SELECT c.cli, CAST(c.f AS STRING) AS f, c.op, c.cruza, c.ms, c.me, c.mb, c.ma, c.linea,
       (SELECT v.value FROM UNNEST(c.top_asesor) v WHERE v.value IS NOT NULL LIMIT 1) AS asesor,
       EXTRACT(HOUR FROM IFNULL(c.t_ent, c.t0)) AS h,
       DATETIME_DIFF(r.t_resp, c.t_ent, MINUTE) AS tr,
       CASE WHEN c.me = 0 THEN 'QNT escribió'
            WHEN EXISTS (SELECT 1 FROM ivr WHERE ivr.cli = c.cli AND ivr.f BETWEEN DATE_SUB(c.f, INTERVAL 1 DAY) AND c.f) THEN 'IVR triple vía'
            WHEN EXISTS (SELECT 1 FROM sms WHERE sms.cli = c.cli AND sms.f BETWEEN DATE_SUB(c.f, INTERVAL {DIAS_SMS} DAY) AND c.f) THEN 'SMS WhatsApp'
            ELSE 'Directo' END AS origen,
       IFNULL(x.a, 0) AS a, IFNULL(x.va, 0) AS va, IFNULL(x.cre, 0) AS cre, IFNULL(x.re, 0) AS re,
       tp.cli IS NOT NULL AS tg, IFNULL(tp.tk, FALSE) AS tk
FROM conv c
LEFT JOIN resp r ON r.cli = c.cli AND r.f = c.f
LEFT JOIN res x ON x.cli = c.cli AND x.f = c.f
LEFT JOIN tip tp ON tp.cli = c.cli AND tp.f = c.f"""


def sql_gestiones(intra: str, desde: date, hoy: date) -> str:
    """Gestiones de WhatsApp agrupadas por día, operador, canal, estado, resultado y quién la registró."""
    return rf"""
WITH intra AS ({intra})
SELECT CAST(DATE(g.ges_fechaGestion) AS STRING) AS f, i.op, g.ges_canal AS canal,
       IFNULL(g.ges_estadoContacto, '(vacío)') AS est, IFNULL(g.ges_resultadoPrincipal, '(vacío)') AS res,
       STRPOS(UPPER(IFNULL(g.ges_resultadoDetalle, '')), 'VOLUNTAD DE PAGO') > 0 AS voluntad,
       IFNULL(NULLIF(TRIM(g.ges_creadoPor), ''), '(sin nombre)') AS creador, COUNT(*) AS n
FROM `{TABLA_GESTION}` g
LEFT JOIN intra i ON i.cli = g.ID_ContactoSalesforce AND i.mes = FORMAT_DATETIME('%Y-%m', g.ges_fechaGestion)
WHERE REGEXP_CONTAINS(g.ges_canal, 'WHATSAPP')
  AND g.ges_fechaGestion >= DATETIME '{desde.isoformat()}' AND g.ges_fechaGestion < DATETIME '{date.fromordinal(hoy.toordinal() + 1).isoformat()}'
GROUP BY 1, 2, 3, 4, 5, 6, 7"""


def sql_historia(hoy: date) -> str:
    """Por mes desde 2024: gestiones de WhatsApp por canal y acuerdos con una gestión de WhatsApp antes."""
    manana = date.fromordinal(hoy.toordinal() + 1).isoformat()
    auto = ", ".join(f"'{c}'" for c in CANALES_AUTOMATICOS)
    asesor = ", ".join(f"'{c}'" for c in CANALES_ASESOR)
    return rf"""
WITH g AS (
  SELECT ID_ContactoSalesforce AS cli, ges_fechaGestion AS ts, ges_canal AS canal, ges_estadoContacto AS est
  FROM `{TABLA_GESTION}`
  WHERE REGEXP_CONTAINS(ges_canal, 'WHATSAPP')
    AND ges_fechaGestion >= DATETIME '{DESDE_HISTORIA.isoformat()}' AND ges_fechaGestion < DATETIME '{manana}'),
acu AS (  -- uno por cliente y día de creación (hora Colombia), como en el tablero
  SELECT Contacto__c AS cli, MIN(ts) AS ts_acu, SUM(v) AS valor
  FROM (SELECT Contacto__c, Estado__c, Vr_Total_Acuerdo__c AS v,
               DATETIME(TIMESTAMP(CreatedDate), 'America/Bogota') AS ts,
               ROW_NUMBER() OVER (PARTITION BY Id ORDER BY SystemModstamp DESC) AS rn
        FROM `{P}.SalesForce.Acuerdo_Pago__c` WHERE Fecha_Acuerdo_de_Pago >= DATE_SUB(DATE '{DESDE_HISTORIA.isoformat()}', INTERVAL 1 MONTH))
  WHERE rn = 1 AND NOT STARTS_WITH(UPPER(IFNULL(Estado__c, '')), 'ANULADO') AND Contacto__c IS NOT NULL
    AND ts >= DATETIME '{DESDE_HISTORIA.isoformat()}' AND ts < DATETIME '{manana}'
  GROUP BY Contacto__c, DATE(ts)),
atr AS (
  SELECT a.cli, a.ts_acu, ANY_VALUE(a.valor) AS valor,
         LOGICAL_OR(g.canal IN ({auto}) OR g.canal = '{CANAL_BOT}') AS por_auto, LOGICAL_OR(g.canal IN ({asesor})) AS por_asesor
  FROM acu a JOIN g ON g.cli = a.cli AND g.est = '{CONTACTADO}'
   AND g.ts <= DATETIME_ADD(a.ts_acu, INTERVAL {MINUTOS_REGISTRO} MINUTE) AND g.ts >= DATETIME_SUB(a.ts_acu, INTERVAL {DIAS_ACUERDO} DAY)
  GROUP BY 1, 2),
meses AS (SELECT FORMAT_DATE('%Y-%m', m) AS m FROM UNNEST(GENERATE_DATE_ARRAY(DATE '{DESDE_HISTORIA.isoformat()}', DATE '{hoy.isoformat()}', INTERVAL 1 MONTH)) m),
gm AS (
  SELECT FORMAT_DATETIME('%Y-%m', ts) AS m,
         COUNTIF(canal IN ({auto})) AS ga, COUNTIF(canal = '{CANAL_BOT}') AS gb,
         COUNTIF(canal = 'WHATSAPP INBOUND') AS gi, COUNTIF(canal = 'WHATSAPP OUTBOUND') AS gs,
         COUNT(DISTINCT cli) AS cl, COUNT(DISTINCT IF(est = '{CONTACTADO}', cli, NULL)) AS ck
  FROM g GROUP BY 1),
acu_mes AS (
  SELECT FORMAT_DATETIME('%Y-%m', a.ts_acu) AS m, COUNT(*) AS am, SUM(a.valor) AS vt,
         COUNT(t.cli) AS aw, COUNTIF(t.por_auto) AS aa, COUNTIF(t.por_asesor) AS ae, SUM(t.valor) AS va
  FROM acu a LEFT JOIN atr t ON t.cli = a.cli AND t.ts_acu = a.ts_acu
  GROUP BY 1),
lg AS (
  SELECT SUBSTR(fecha, 1, 7) AS m, COUNT(*) AS lm, COUNTIF(direccion = 'ENTRADA') AS le
  FROM `{TABLA_WP}` WHERE fecha BETWEEN '{DESDE_HISTORIA.isoformat()}' AND '{hoy.isoformat()}' GROUP BY 1)
SELECT meses.m, IFNULL(ga, 0) AS ga, IFNULL(gb, 0) AS gb, IFNULL(gi, 0) AS gi, IFNULL(gs, 0) AS gs,
       IFNULL(cl, 0) AS cl, IFNULL(ck, 0) AS ck, IFNULL(am, 0) AS am, IFNULL(vt, 0) AS vt,
       IFNULL(aw, 0) AS aw, IFNULL(aa, 0) AS aa, IFNULL(ae, 0) AS ae, IFNULL(va, 0) AS va,
       IFNULL(lm, 0) AS lm, IFNULL(le, 0) AS le
FROM meses LEFT JOIN gm USING (m) LEFT JOIN acu_mes USING (m) LEFT JOIN lg USING (m)
ORDER BY 1"""


def sql_contexto(intra: str, desde: date, hoy: date) -> str:
    """Por día y operador: acuerdos de la empresa (todos los canales), acuerdos con apoyo de
    WhatsApp y alimentadores (SMS WS, IVR).

    Con apoyo = el cliente tuvo una gestión "Cliente contactado" por WhatsApp en los 7 días
    antes del acuerdo (hasta 10 minutos después: el asesor a veces la registra justo después).
    """
    return rf"""
WITH intra AS ({intra}),
acu AS (
  SELECT Contacto__c AS cli, DATE(MIN(ts), 'America/Bogota') AS f, DATETIME(MIN(ts), 'America/Bogota') AS ts_acu,
         SUM(Vr_Total_Acuerdo__c) AS valor
  FROM (SELECT Id, Contacto__c, Estado__c, Vr_Total_Acuerdo__c, TIMESTAMP(CreatedDate) AS ts,
               ROW_NUMBER() OVER (PARTITION BY Id ORDER BY SystemModstamp DESC) AS rn
        FROM `{P}.SalesForce.Acuerdo_Pago__c` WHERE Fecha_Acuerdo_de_Pago >= DATE '{desde.isoformat()}')
  WHERE rn = 1 AND NOT STARTS_WITH(UPPER(IFNULL(Estado__c, '')), 'ANULADO') AND Contacto__c IS NOT NULL
  GROUP BY Contacto__c, DATE(ts, 'America/Bogota')),
gwa AS (
  SELECT ID_ContactoSalesforce AS cli, ges_fechaGestion AS ts
  FROM `{TABLA_GESTION}`
  WHERE ges_estadoContacto = '{CONTACTADO}' AND REGEXP_CONTAINS(IFNULL(ges_canal, ''), 'WHATSAPP')
    AND ges_fechaGestion >= DATETIME_SUB(DATETIME '{desde.isoformat()}', INTERVAL {DIAS_ACUERDO} DAY)),
apoyo AS (
  SELECT DISTINCT a.cli, a.f
  FROM acu a JOIN gwa g ON g.cli = a.cli AND g.ts <= DATETIME_ADD(a.ts_acu, INTERVAL {MINUTOS_REGISTRO} MINUTE)
   AND g.ts >= DATETIME_SUB(a.ts_acu, INTERVAL {DIAS_ACUERDO} DAY)),
sms AS (
  SELECT Done_At AS f, Contacto__c AS cli, COUNT(*) AS n
  FROM `{P}.Mensajeria.Mensajeria_SMS`
  WHERE Done_At BETWEEN DATE '{desde.isoformat()}' AND DATE '{hoy.isoformat()}' AND Status = 'Delivered' AND {_DESTINO_WS}
  GROUP BY 1, 2),
ivr AS (
  SELECT DISTINCT Fecha AS f, Info1 AS cli
  FROM `{P}.SalesForce.Campanas_Marcador`
  WHERE Fecha BETWEEN DATE '{desde.isoformat()}' AND DATE '{hoy.isoformat()}' AND Resultado = 'Envia WhatsApp'),
todo AS (
  SELECT a.f, a.cli, 1 AS ta, IF(p.cli IS NULL, 0, 1) AS ap, IF(p.cli IS NULL, 0, a.valor) AS vap, 0 AS sw, 0 AS swc, 0 AS iv
  FROM acu a LEFT JOIN apoyo p ON p.cli = a.cli AND p.f = a.f
  WHERE a.f BETWEEN DATE '{desde.isoformat()}' AND DATE '{hoy.isoformat()}'
  UNION ALL SELECT f, cli, 0, 0, 0, n, 1, 0 FROM sms
  UNION ALL SELECT f, cli, 0, 0, 0, 0, 0, 1 FROM ivr)
SELECT CAST(t.f AS STRING) AS f, i.op, SUM(ta) AS ta, SUM(ap) AS ap, SUM(vap) AS vap, SUM(sw) AS sw, SUM(swc) AS swc, SUM(iv) AS iv
FROM todo t LEFT JOIN intra i ON i.cli = t.cli AND i.mes = FORMAT_DATE('%Y-%m', t.f)
GROUP BY 1, 2"""


def _grupo(op) -> str:
    return operacion(op) if op else SIN_OPERACION


def _num(v):
    if v is None:
        return 0
    return v if isinstance(v, int) else float(v)


def agregar(conversaciones, contexto) -> dict:
    """Suma las conversaciones por cada corte que pinta la página (cada fila lleva f y g = operación)."""
    cortes = {k: defaultdict(lambda: dict.fromkeys(CAMPOS, 0))
              for k in ("dia", "operador", "origen", "linea", "asesor", "hora")}
    meses = defaultdict(lambda: {**dict.fromkeys(CAMPOS, 0), "cl": set(), "dias": set()})
    for r in conversaciones:
        f, op = r["f"], r.get("op")
        g = _grupo(op)
        me, mb, ma = _num(r["me"]), _num(r["mb"]), _num(r["ma"])
        fila = {
            "cv": 1, "ce": int(me > 0), "ca": int(ma > 0), "cb": int(me > 0 and ma == 0 and mb > 0),
            "sr": int(me > 0 and ma == 0 and mb == 0), "ms": _num(r["ms"]), "me": me, "mb": mb, "ma": ma,
            "a": _num(r["a"]), "va": _num(r["va"]), "cre": _num(r["cre"]), "re": _num(r["re"]),
            "trs": 0, "trn": 0, "sc": int(not r["cruza"]), "tg": int(bool(r.get("tg"))), "tk": int(bool(r.get("tk"))),
        }
        if r.get("tr") is not None and 0 <= r["tr"] <= 24 * 60:
            fila["trs"], fila["trn"] = r["tr"], 1
        claves = {
            "dia": (f, g), "operador": (f, g, op or SIN_OPERACION), "origen": (f, g, r["origen"]),
            "linea": (f, g, r.get("linea") or ""), "asesor": (f, g, r.get("asesor") or "(solo bot / sin asesor)"),
            "hora": (f, g, r.get("h")),
        }
        for corte, clave in claves.items():
            acc = cortes[corte][clave]
            for k, v in fila.items():
                acc[k] += v
        mm = meses[(f[:7], g)]
        for k, v in fila.items():
            mm[k] += v
        mm["cl"].add(r["cli"])
        mm["dias"].add(f)

    # Formato compacto (la página lo expande): {"c": columnas, "r": filas como listas}.
    # Los cortes grandes llevan solo los campos que usa su página.
    nombres = {"dia": ("f", "g"), "operador": ("f", "g", "o"), "origen": ("f", "g", "r"),
               "linea": ("f", "g", "l"), "asesor": ("f", "g", "n"), "hora": ("f", "g", "h")}
    campos = {"linea": ["cv", "ce", "ms", "me", "a"], "asesor": ["cv", "ce", "ca", "ma", "a", "va", "trs", "trn", "tg", "tk"],
              "hora": ["cv", "ce", "a"]}
    datos = {}
    for corte, filas in cortes.items():
        cs = campos.get(corte, CAMPOS)
        datos[corte] = {"c": list(nombres[corte]) + cs,
                        "r": [list(clave) + [round(v[k]) if isinstance(v[k], float) else v[k] for k in cs]
                              for clave, v in filas.items()]}

    # Contexto: acuerdos de toda la empresa y alimentadores, por día y operación.
    ctx = defaultdict(lambda: {"ta": 0, "ap": 0, "vap": 0, "sw": 0, "swc": 0, "iv": 0})
    for r in contexto:
        acc = ctx[(r["f"], _grupo(r.get("op")))]
        for k in acc:
            acc[k] += _num(r[k])
    datos["contexto"] = {"c": ["f", "g", "ta", "ap", "vap", "sw", "swc", "iv"],
                         "r": [[f, g, v["ta"], v["ap"], round(v["vap"]), v["sw"], v["swc"], v["iv"]] for (f, g), v in ctx.items()]}
    ctx_mes = defaultdict(lambda: {"ta": 0, "ap": 0, "vap": 0, "sw": 0, "swc": 0, "iv": 0})
    for (f, g), v in ctx.items():
        for k in v:
            ctx_mes[(f[:7], g)][k] += v[k]
    datos["mes"] = [{"m": m, "g": g, **{k: v[k] for k in CAMPOS}, "cl": len(v["cl"]), "dias": len(v["dias"]),
                     **ctx_mes.get((m, g), {"ta": 0, "ap": 0, "vap": 0, "sw": 0, "swc": 0, "iv": 0})}
                    for (m, g), v in meses.items()]
    return datos


def agregar_gestiones(gestiones) -> dict:
    """Gestiones de WhatsApp en dos cortes: por canal/estado/resultado y por quién la registró.

    n gestiones, nk con CLIENTE CONTACTADO, nv con voluntad de pago, ne enviadas (resultado ENVIADO).
    """
    por_res = defaultdict(lambda: {"n": 0, "nv": 0})
    por_creador = defaultdict(lambda: {"n": 0, "nk": 0, "nv": 0, "ne": 0})
    for r in gestiones:
        g, n = _grupo(r.get("op")), _num(r["n"])
        acc = por_res[(r["f"], g, r["canal"], r["est"], r["res"])]
        acc["n"] += n
        acc["nv"] += n if r["voluntad"] else 0
        acc = por_creador[(r["f"], g, r["creador"])]
        acc["n"] += n
        acc["nk"] += n if r["est"] == CONTACTADO else 0
        acc["nv"] += n if r["voluntad"] else 0
        acc["ne"] += n if r["res"] == "ENVIADO" else 0
    return {
        "gestion": {"c": ["f", "g", "canal", "est", "res", "n", "nv"],
                    "r": [list(k) + [v["n"], v["nv"]] for k, v in por_res.items()]},
        "creador": {"c": ["f", "g", "p", "n", "nk", "nv", "ne"],
                    "r": [list(k) + [v["n"], v["nk"], v["nv"], v["ne"]] for k, v in por_creador.items()]},
    }


def datos_tablero(client, ahora: datetime) -> dict:
    hoy = ahora.date()
    intra = _intradias(client, DESDE, hoy)
    conversaciones = [dict(r) for r in client.query(sql_conversaciones(intra, DESDE, hoy)).result()]
    contexto = [dict(r) for r in client.query(sql_contexto(intra, DESDE, hoy)).result()]
    datos = agregar(conversaciones, contexto)
    datos.update(agregar_gestiones(dict(r) for r in client.query(sql_gestiones(intra, DESDE, hoy)).result()))
    datos["historia"] = [{k: (round(v) if isinstance(v, float) else v) for k, v in dict(r).items()}
                         for r in client.query(sql_historia(hoy)).result()]
    datos["version"] = VERSION
    datos["calculado"] = ahora.strftime("%d/%m/%Y %H:%M")
    datos["reglas"] = {"dias_acuerdo": DIAS_ACUERDO, "dias_recaudo": DIAS_RECAUDO, "dias_sms": DIAS_SMS}
    return datos


def ultima_modificacion(client):
    """Momento en que se actualizó Datos_TeleAmigo_WP por última vez (metadatos, sin consulta)."""
    return client.get_table(TABLA_WP).modified


def leer_cache():
    """Último cálculo guardado en disco (sobrevive a reinicios de la app), o None."""
    try:
        with open(ARCHIVO_CACHE, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def guardar_cache(datos: dict) -> None:
    os.makedirs(os.path.dirname(ARCHIVO_CACHE), exist_ok=True)
    tmp = ARCHIVO_CACHE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(datos, fh, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, ARCHIVO_CACHE)
