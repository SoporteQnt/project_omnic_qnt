"""
whatsapp_tablero.py — Datos de la pestaña WhatsApp › Tablero, separada en dos frentes.

Frentes (jcdelgadillo 22/10/2026):
  - NOX: líneas desechables a las que se conectan los asesores (máximo 3 por línea). No
    deja registro de plataforma: solo las gestiones que el asesor deja en
    MySql.qnt_GestionOportunidad (hora Colombia).
  - TeleAmigo: WhatsApp Business (sale con plantilla de Meta, el cliente responde y pasa
    a un asesor) y su BOT, que negocia con el simulador. Su registro de mensajes es
    SalesForce.Datos_TeleAmigo_WP (cliente en celular_destino; desde la caída del
    25/09/2026, CORTE, solo quedan 3 líneas).
  - Frente de una gestión WHATSAPP INBOUND / OUTBOUND: TeleAmigo si el celular de la
    gestión (ges_ubicacionContactoName) tuvo conversación en TeleAmigo ese día o el
    anterior; si no, NOX. BOT WHATSAPP = bot de TeleAmigo (hasta el 24/09/2026). Los
    canales viejos WHATSAPP / WHATSAPP DIGITAL (envío automático, apagado en febrero de
    2026) no cuentan.

Reglas de resultados (jcdelgadillo 22/10/2026; contacto efectivo = CLIENTE CONTACTADO,
sin PAGINA WEB / FACEBOOK / INSTAGRAM):
  - Contacto: el primer contacto efectivo del cliente en el mes fue por WhatsApp (va al
    frente y al asesor de esa gestión, el día de esa gestión).
  - Localizado: ese primer contacto del mes, si el cliente estaba ilocalizado al empezar
    el mes (NO_LOCALIZADO o PERDIDO = sin contacto efectivo en los 6 meses anteriores).
    Se reconstruye con las gestiones porque localizado_historico de la intradía cambia
    apenas se contacta al cliente (septiembre 2026: 99 % igual a la foto de agosto, y
    cubre a los clientes que ya no están en la intradía).
  - Venta: la gestión del acuerdo (la última con contacto efectivo entre 24 horas antes
    y 10 minutos después de crear el acuerdo) es por WhatsApp; frente y asesor de esa
    gestión. Acuerdos: SalesForce.Acuerdo_Pago__c, última versión por Id, sin ANULADO*,
    uno por cliente y día de creación (Canal_Acuerdo__c no tiene WhatsApp).
  - Recaudo: pagos del mes (SalesForce.Registro_Pago__c, última versión por Id, sin
    ANULADO) de los clientes con venta de WhatsApp en ese mes, desde el día de su primera
    venta de WhatsApp del mes; van a esa venta.
  - Gestión del día (para la efectividad de los asesores): cliente gestionado = gestión
    de WhatsApp ese día; contactado = alguna dice CLIENTE CONTACTADO; voluntad de pago =
    resultado detallado con "VOLUNTAD DE PAGO".
  - Operación = Operado_Por__c del cliente en la intradía del mes, agrupado como
    informe_marcador.operacion.

Frentes en las filas (fr): N = NOX, T = TeleAmigo (asesores + bot), B = solo el bot,
W = todo WhatsApp (un cliente con NOX y TeleAmigo el mismo día cuenta una vez), E = la
empresa (todos los canales). Consultas: sql_diario, sql_asesores, sql_gestiones y
sql_teleamigo (conversaciones del registro de TeleAmigo) y sql_originacion (embudo hasta el
WhatsApp de originación digital, Digital.Control_Canales).
Sin Flask: el cliente de BigQuery llega como parámetro.
"""

import json
import os
from collections import defaultdict
from datetime import date, datetime

from informe_marcador import operacion

P = "capable-arbor-209819"
TABLA_GESTION = f"{P}.MySql.qnt_GestionOportunidad"
TABLA_TELEAMIGO = f"{P}.SalesForce.Datos_TeleAmigo_WP"
DESDE = date(2026, 1, 1)
CONTACTADO = "CLIENTE CONTACTADO"
HORAS_VENTA = 24       # la gestión del acuerdo es la última con contacto efectivo en las N horas antes
MINUTOS_REGISTRO = 10  # una gestión registrada hasta N minutos después del acuerdo todavía cuenta
MESES_LOCALIZADO = 6   # ilocalizado = sin contacto efectivo en los N meses anteriores (como localizado_historico)
SIN_OPERACION = "SIN OPERACIÓN"
CORTE = date(2026, 9, 25)  # caída de las líneas de TeleAmigo y apagado del bot
CANALES_WA = ("WHATSAPP INBOUND", "WHATSAPP OUTBOUND", "BOT WHATSAPP")
SIN_CONTACTO = ("PAGINA WEB", "FACEBOOK", "INSTAGRAM")  # cargues web: no son contacto ni gestión del acuerdo
# Mensajes del sistema que TeleAmigo registra como 'Automatico' (no son el bot)
EVENTOS_TELEAMIGO = r"ASIGNADO A|REASIGNADO|CERRADO POR|CAMBIO PRIORIDAD|ESTE CHAT HA SIDO"
# Subir VERSION cuando cambien las consultas o los campos: la caché de otra versión se recalcula.
VERSION = 8
ARCHIVO_CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache", "whatsapp_tablero.json")

# Día × operador × frente. Filas de un frente (N/T/B/W):
#   gw clientes gestionados, wi / wo con gestión de entrada / salida, kw contactados ese
#   día, wv con voluntad de pago, cm contactos del mes (primer contacto del mes por el
#   frente), lz localizados, ap / vap ventas y valor, cpw / vpw pagos y valor del recaudo.
# Filas E (empresa): ck contactados ese día, cme contactos del mes, nl localizados,
#   ta / va acuerdos y valor, cp / vp pagos y valor.
CAMPOS_DIARIO = ["gw", "wi", "wo", "kw", "wv", "cm", "lz", "ap", "vap", "cpw", "vpw", "ck", "cme", "nl", "ta", "va", "cp", "vp"]
# Día × operación × frente (N/T/W) × asesor: n gestiones, cl clientes, ck contactados,
#   cv con voluntad de pago, cm contactos del mes, lz localizados, ap / vap ventas y
#   valor, cp / vp pagos y valor del recaudo de sus ventas.
CAMPOS_ASESOR = ["n", "cl", "ck", "cv", "cm", "lz", "ap", "vap", "cp", "vp"]
# Día × línea de TeleAmigo: conv conversaciones (celular × día), esc el cliente escribió,
#   abr el cliente abrió la conversación, ase atendidas por un asesor, bot con mensajes del
#   bot, sbot solo bot, sres sin respuesta del cliente, tip con gestión de WhatsApp
#   registrada ese día, mi / mo mensajes recibidos / enviados.
CAMPOS_TELEAMIGO = ["conv", "esc", "abr", "ase", "bot", "sbot", "sres", "tip", "mi", "mo"]


def _dia(d: date, n: int) -> str:
    return date.fromordinal(d.toordinal() + n).isoformat()


def _inicio_historia(desde: date) -> date:
    """Primer día del mes MESES_LOCALIZADO meses antes de desde (historia para el localizado)."""
    m = desde.year * 12 + desde.month - 1 - MESES_LOCALIZADO
    return date(m // 12, m % 12 + 1, 1)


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


def _frentes(campo: str = "fr0", bot: bool = True) -> str:
    """Frentes en los que cuenta algo según su frente de origen (el bot cuenta en TeleAmigo y en el todo)."""
    b = "['T', 'B', 'W']" if bot else "['T', 'W']"
    return f"CASE {campo} WHEN 'B' THEN {b} WHEN 'T' THEN ['T', 'W'] WHEN 'N' THEN ['N', 'W'] ELSE ARRAY<STRING>[] END"


def _lista(valores) -> str:
    return ", ".join(f"'{v}'" for v in valores)


def _ctes_frente(desde_gestion: date, manana: str) -> str:
    """tl: celulares con conversación en TeleAmigo (ese día o el anterior); gf: gestiones con su frente (fr0)."""
    canales = _lista(CANALES_WA)
    return rf"""
tl AS (
  SELECT DISTINCT tel, f FROM (
    SELECT CAST(celular_destino AS STRING) AS tel, SAFE_CAST(fecha AS DATE) AS f0 FROM `{TABLA_TELEAMIGO}`
    WHERE fecha >= '{_dia(desde_gestion, -1)}'), UNNEST([f0, DATE_ADD(f0, INTERVAL 1 DAY)]) AS f),
gf AS (
  SELECT DATE(x.ges_fechaGestion) AS f, x.ges_fechaGestion AS ts, x.ID_ContactoSalesforce AS cli, x.ges_canal AS canal,
         x.ges_estadoContacto = '{CONTACTADO}' AND x.ges_canal NOT IN ({_lista(SIN_CONTACTO)}) AS k,
         STRPOS(UPPER(IFNULL(x.ges_resultadoDetalle, '')), 'VOLUNTAD DE PAGO') > 0 AS v,
         IFNULL(NULLIF(TRIM(x.ges_creadoPor), ''), '(sin nombre)') AS p,
         x.ges_estadoContacto AS est, x.ges_resultadoPrincipal AS res,
         CASE WHEN x.ges_canal = 'BOT WHATSAPP' THEN 'B'
              WHEN x.ges_canal NOT IN ({canales}) THEN NULL
              WHEN t.tel IS NOT NULL THEN 'T' ELSE 'N' END AS fr0
  FROM `{TABLA_GESTION}` x
  LEFT JOIN tl t ON t.tel = x.ges_ubicacionContactoName AND t.f = DATE(x.ges_fechaGestion) AND x.ges_canal IN ({canales})
  WHERE x.ges_fechaGestion >= DATETIME '{desde_gestion.isoformat()}' AND x.ges_fechaGestion < DATETIME '{manana}'
    AND x.ID_ContactoSalesforce IS NOT NULL)"""


def _ctes_resultados(desde: date, hoy: date) -> str:
    """CTEs comunes: gestiones con frente, primer contacto del mes, ventas y recaudo de WhatsApp."""
    d, h = desde.isoformat(), hoy.isoformat()
    return rf"""{_ctes_frente(_inicio_historia(desde), _dia(hoy, 1))},
g AS (SELECT * FROM gf WHERE f >= DATE '{d}'),
-- Primer contacto efectivo de cada cliente en cada mes; ilocalizado = sin contacto en los 6 meses antes
pc0 AS (
  SELECT DATE_TRUNC(f, MONTH) AS mes, cli, ARRAY_AGG(STRUCT(f, fr0, p) ORDER BY ts LIMIT 1)[OFFSET(0)] AS x
  FROM gf WHERE k GROUP BY 1, 2),
pc AS (
  SELECT mes, cli, x.f, x.fr0, x.p,
         IFNULL(LAG(mes) OVER (PARTITION BY cli ORDER BY mes) < DATE_SUB(mes, INTERVAL {MESES_LOCALIZADO} MONTH), TRUE) AS ilo
  FROM pc0),
pcm AS (SELECT * FROM pc WHERE f BETWEEN DATE '{d}' AND DATE '{h}'),
acu AS (
  SELECT Contacto__c AS cli, DATE(MIN(ts), 'America/Bogota') AS f, DATETIME(MIN(ts), 'America/Bogota') AS ts_acu,
         SUM(Vr_Total_Acuerdo__c) AS valor
  FROM (SELECT Id, Contacto__c, Estado__c, Vr_Total_Acuerdo__c, TIMESTAMP(CreatedDate) AS ts,
               ROW_NUMBER() OVER (PARTITION BY Id ORDER BY SystemModstamp DESC, LastModifiedDate DESC) AS rn
        FROM `{P}.SalesForce.Acuerdo_Pago__c` WHERE Fecha_Acuerdo_de_Pago >= DATE_SUB(DATE '{d}', INTERVAL 1 MONTH))
  WHERE rn = 1 AND NOT STARTS_WITH(UPPER(IFNULL(Estado__c, '')), 'ANULADO') AND Contacto__c IS NOT NULL
  GROUP BY Contacto__c, DATE(ts, 'America/Bogota')
  HAVING f BETWEEN DATE '{d}' AND DATE '{h}'),
-- La gestión del acuerdo: la última con contacto efectivo de las 24 horas antes (hasta 10 minutos después)
acu_g AS (
  SELECT a.cli, a.f, a.ts_acu, a.valor, ARRAY_AGG(STRUCT(x.fr0, x.p) ORDER BY x.ts DESC LIMIT 1)[SAFE_OFFSET(0)] AS x
  FROM acu a LEFT JOIN gf x ON x.cli = a.cli AND x.k
   AND x.ts BETWEEN DATETIME_SUB(a.ts_acu, INTERVAL {HORAS_VENTA} HOUR) AND DATETIME_ADD(a.ts_acu, INTERVAL {MINUTOS_REGISTRO} MINUTE)
  GROUP BY 1, 2, 3, 4),
acu_wa AS (SELECT cli, f, ts_acu, valor, x.fr0, x.p FROM acu_g WHERE x.fr0 IS NOT NULL),
-- Primera venta de WhatsApp de cada cliente en el mes: su recaudo del mes desde ese día va a ella
vm AS (
  SELECT DATE_TRUNC(f, MONTH) AS mes, cli, ARRAY_AGG(STRUCT(f, fr0, p) ORDER BY ts_acu LIMIT 1)[OFFSET(0)] AS x
  FROM acu_wa GROUP BY 1, 2),
pag AS (
  SELECT cli, fp AS f, SUM(v) AS v FROM (
    SELECT Contacto__c AS cli, SAFE_CAST(SUBSTR(Fecha_Pago__c, 1, 10) AS DATE) AS fp, Valor_Pago__c AS v, Estado__c, IsDeleted,
           ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC, SystemModstamp DESC) AS rn
    FROM `{P}.SalesForce.Registro_Pago__c` WHERE Fecha_Pago__c >= '{d}')
  WHERE rn = 1 AND IFNULL(Estado__c, '') != 'ANULADO' AND NOT IFNULL(IsDeleted, FALSE) AND v > 0
    AND fp BETWEEN DATE '{d}' AND DATE '{h}' AND cli IS NOT NULL
  GROUP BY 1, 2),
pag_wa AS (
  SELECT y.f, y.cli, y.v, m.x.fr0, m.x.p
  FROM pag y JOIN vm m ON m.cli = y.cli AND m.mes = DATE_TRUNC(y.f, MONTH) AND y.f >= m.x.f)"""


def sql_diario(intra: str, desde: date, hoy: date) -> str:
    """Por día, operador y frente: gestión, contacto, localizados, ventas y recaudo, más los totales de la empresa."""
    return rf"""
WITH intra AS ({intra}),{_ctes_resultados(desde, hoy)},
gd AS (
  SELECT f, cli, fr, LOGICAL_OR(canal = 'WHATSAPP INBOUND') AS wi, LOGICAL_OR(canal = 'WHATSAPP OUTBOUND') AS wo,
         LOGICAL_OR(k) AS kw, LOGICAL_OR(v) AS wv
  FROM g, UNNEST({_frentes()}) AS fr GROUP BY 1, 2, 3),
todo AS (
  SELECT f, cli, fr, 1 AS gw, IF(wi, 1, 0) AS wi, IF(wo, 1, 0) AS wo, IF(kw, 1, 0) AS kw, IF(wv, 1, 0) AS wv,
         0 AS cm, 0 AS lz, 0 AS ap, 0 AS vap, 0 AS cpw, 0 AS vpw, 0 AS ck, 0 AS cme, 0 AS nl, 0 AS ta, 0 AS va, 0 AS cp, 0 AS vp
  FROM gd
  UNION ALL SELECT f, cli, fr, 0, 0, 0, 0, 0, 1, IF(ilo, 1, 0), 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0 FROM pcm, UNNEST({_frentes()}) AS fr
  UNION ALL SELECT f, cli, 'E', 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, IF(ilo, 1, 0), 0, 0, 0, 0 FROM pcm
  UNION ALL SELECT f, cli, 'E', 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0 FROM g WHERE k GROUP BY f, cli
  UNION ALL SELECT f, cli, 'E', 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, valor, 0, 0 FROM acu
  UNION ALL SELECT f, cli, 'E', 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, v FROM pag
  UNION ALL SELECT f, cli, fr, 0, 0, 0, 0, 0, 0, 0, 1, valor, 0, 0, 0, 0, 0, 0, 0, 0, 0 FROM acu_wa, UNNEST({_frentes()}) AS fr
  UNION ALL SELECT f, cli, fr, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, v, 0, 0, 0, 0, 0, 0, 0 FROM pag_wa, UNNEST({_frentes()}) AS fr)
SELECT CAST(t.f AS STRING) AS f, i.op, t.fr, {", ".join(f"SUM({k}) AS {k}" for k in CAMPOS_DIARIO)}
FROM todo t LEFT JOIN intra i ON i.cli = t.cli AND i.mes = FORMAT_DATE('%Y-%m', t.f)
GROUP BY 1, 2, 3"""


def sql_asesores(intra: str, desde: date, hoy: date) -> str:
    """Por día, operador, frente (N/T/W) y asesor (quien registró): su gestión, contactos, ventas y recaudo."""
    fr = _frentes(bot=False)
    return rf"""
WITH intra AS ({intra}),{_ctes_resultados(desde, hoy)},
gp AS (
  SELECT f, p, cli, fr, COUNT(*) AS n, LOGICAL_OR(k) AS k, LOGICAL_OR(v) AS v
  FROM g, UNNEST({fr}) AS fr GROUP BY 1, 2, 3, 4),
todo AS (
  SELECT f, p, cli, fr, n, 1 AS cl, IF(k, 1, 0) AS ck, IF(v, 1, 0) AS cv, 0 AS cm, 0 AS lz, 0 AS ap, 0 AS vap, 0 AS cp, 0 AS vp FROM gp
  UNION ALL SELECT f, p, cli, fr, 0, 0, 0, 0, 1, IF(ilo, 1, 0), 0, 0, 0, 0 FROM pcm, UNNEST({fr}) AS fr
  UNION ALL SELECT f, p, cli, fr, 0, 0, 0, 0, 0, 0, 1, valor, 0, 0 FROM acu_wa, UNNEST({fr}) AS fr
  UNION ALL SELECT f, p, cli, fr, 0, 0, 0, 0, 0, 0, 0, 0, 1, v FROM pag_wa, UNNEST({fr}) AS fr)
SELECT CAST(t.f AS STRING) AS f, i.op, t.fr, t.p, {", ".join(f"SUM({k}) AS {k}" for k in CAMPOS_ASESOR)}
FROM todo t LEFT JOIN intra i ON i.cli = t.cli AND i.mes = FORMAT_DATE('%Y-%m', t.f)
GROUP BY 1, 2, 3, 4"""


def sql_gestiones(intra: str, desde: date, hoy: date) -> str:
    """Gestiones de WhatsApp por día, operador, frente (N/T/B: cada gestión en uno), canal, estado y resultado."""
    return rf"""
WITH intra AS ({intra}),{_ctes_frente(desde, _dia(hoy, 1))}
SELECT CAST(g.f AS STRING) AS f, i.op, g.fr0 AS fr, g.canal, IFNULL(g.est, '(vacío)') AS est, IFNULL(g.res, '(vacío)') AS res,
       g.v AS voluntad, COUNT(*) AS n
FROM gf g LEFT JOIN intra i ON i.cli = g.cli AND i.mes = FORMAT_DATE('%Y-%m', g.f)
WHERE g.fr0 IS NOT NULL
GROUP BY 1, 2, 3, 4, 5, 6, 7"""


def sql_teleamigo(desde: date, hoy: date) -> str:
    """Conversaciones de TeleAmigo (celular × día) por día y línea, desde su registro de mensajes."""
    manana = _dia(hoy, 1)
    return rf"""
WITH m AS (
  SELECT SAFE_CAST(fecha AS DATE) AS f, CAST(celular_origen AS STRING) AS linea, CAST(celular_destino AS STRING) AS tel,
         fecha_mensaje AS ts, CASE WHEN agente IN ('Cliente', 'Automatico') THEN agente ELSE 'Asesor' END AS quien
  FROM `{TABLA_TELEAMIGO}`
  WHERE fecha >= '{desde.isoformat()}' AND fecha < '{manana}'
    AND NOT (agente = 'Automatico' AND REGEXP_CONTAINS(UPPER(IFNULL(mensaje, '')), r'{EVENTOS_TELEAMIGO}'))),
c AS (
  SELECT f, linea, tel, COUNTIF(quien = 'Cliente') AS mc, COUNTIF(quien = 'Asesor') AS ma, COUNTIF(quien = 'Automatico') AS mb,
         ARRAY_AGG(quien ORDER BY ts LIMIT 1)[OFFSET(0)] AS primero
  FROM m WHERE f IS NOT NULL GROUP BY 1, 2, 3),
gt AS (
  SELECT DISTINCT DATE(ges_fechaGestion) AS f, ges_ubicacionContactoName AS tel FROM `{TABLA_GESTION}`
  WHERE ges_canal IN ({_lista(CANALES_WA)}) AND ges_fechaGestion >= DATETIME '{desde.isoformat()}' AND ges_fechaGestion < DATETIME '{manana}')
SELECT CAST(c.f AS STRING) AS f, c.linea, COUNT(*) AS conv, COUNTIF(mc > 0) AS esc, COUNTIF(primero = 'Cliente') AS abr,
       COUNTIF(ma > 0) AS ase, COUNTIF(mb > 0) AS bot, COUNTIF(mb > 0 AND ma = 0) AS sbot, COUNTIF(mc = 0) AS sres,
       COUNTIF(gt.tel IS NOT NULL) AS tip, SUM(mc) AS mi, SUM(ma + mb) AS mo
FROM c LEFT JOIN gt ON gt.f = c.f AND gt.tel = c.tel
GROUP BY 1, 2"""


def sql_originacion(desde: date) -> str:
    """Embudo por mes hasta el WhatsApp de originación digital (Digital.Control_Canales, canal I WHATSAPP).

    Misma lógica de Control_Canales: los mensajes de cada celular (y cédula) de TODA la
    historia en un solo texto; cuenta el celular cuyo primer mensaje de la historia cae en
    el mes, si ese primer mensaje es del cliente y nunca dijo "NO SOY" / "NO ME LLAMO";
    el cliente sale de la cédula del registro, de un número de 6 a 10 dígitos que escribió
    o del teléfono único, y cada cliente se queda con un solo celular. Al final, el cliente
    tiene que estar en la intradía de HOY con operador (los meses viejos dan menos de lo
    que Control_Canales mostró ese mes). Pasos: conv / esc celulares con mensajes / que
    escribieron en el mes, nuevos primer mensaje de la historia en el mes, abre ese primer
    mensaje fue del cliente, es_el sin "no soy", ident celulares con cliente, orig clientes
    en la cartera de hoy (= originación digital)."""
    mes = f"{desde:%Y-%m}"
    return rf"""
WITH m AS (
  SELECT celular_destino AS tel, cedula, fecha_mensaje, direccion, mensaje
  FROM `{TABLA_TELEAMIGO}` WHERE celular_destino > 0),
conv AS (
  SELECT SUBSTR(fecha_mensaje, 1, 7) AS mes, COUNT(DISTINCT tel) AS conv, COUNT(DISTINCT IF(direccion = 'ENTRADA', tel, NULL)) AS esc
  FROM m WHERE fecha_mensaje >= '{mes}' GROUP BY 1),
grupos AS (
  SELECT tel, cedula, MIN(fecha_mensaje) AS ini, STRING_AGG(CONCAT(direccion, ': ', mensaje, '\n') ORDER BY fecha_mensaje) AS todo
  FROM m GROUP BY 1, 2),
g AS (
  SELECT tel, cedula, todo, SUBSTR(ini, 1, 7) AS mes, STARTS_WITH(todo, 'ENTRADA') AS abre,
         NOT (UPPER(todo) LIKE '%NO SOY%' OR UPPER(todo) LIKE '%NO ME LLAMO%') AS es_el
  FROM grupos),
wa AS (SELECT * FROM g WHERE abre AND es_el),
numeros AS (
  SELECT tel, n FROM wa, UNNEST(REGEXP_EXTRACT_ALL(REPLACE(REPLACE(REGEXP_REPLACE(REGEXP_REPLACE(
    REPLACE(UPPER(todo), 'LEY 1581 DE 2012', ''), r'[^0-9$ ]', ''), r'\s+', ' '), '111401', ''), '11614', ''), r'\d+')) AS n
  WHERE LENGTH(n) BETWEEN 6 AND 10),
cand AS (
  SELECT DISTINCT w.tel, b.Contacto__c, 1 AS prioridad FROM wa w JOIN `{P}.Tablas_Reporteria.maestra_clientes` b ON w.cedula = b.ID_Cliente__c
  UNION ALL SELECT DISTINCT x.tel, b.Contacto__c, 2 FROM numeros x JOIN `{P}.Tablas_Reporteria.maestra_clientes` b ON x.n = b.ID_Cliente__c
  UNION ALL SELECT DISTINCT w.tel, t.Contacto__c, 3 FROM wa w JOIN `{P}.Motor_Localizacion.telefono_unico` t ON CAST(w.tel AS STRING) = t.Name),
uno AS (SELECT * FROM cand WHERE Contacto__c IS NOT NULL QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY prioridad, tel) = 1),
base AS (SELECT w.mes, w.tel, u.Contacto__c FROM wa w LEFT JOIN uno u ON u.tel = w.tel WHERE w.mes >= '{mes}'),
intra AS (SELECT DISTINCT Contacto__c FROM `{P}.Campanas.Campanas_intradia` WHERE Operado_Por__c IS NOT NULL AND Contacto__c NOT LIKE '%-%'),
pasos AS (
  SELECT mes, COUNT(DISTINCT tel) AS nuevos, COUNT(DISTINCT IF(abre, tel, NULL)) AS abre,
         COUNT(DISTINCT IF(abre AND es_el, tel, NULL)) AS es_el
  FROM g WHERE mes >= '{mes}' GROUP BY 1),
fin AS (
  SELECT b.mes, COUNT(DISTINCT IF(b.Contacto__c IS NOT NULL, b.tel, NULL)) AS ident, COUNT(DISTINCT i.Contacto__c) AS orig
  FROM base b LEFT JOIN intra i ON i.Contacto__c = b.Contacto__c GROUP BY 1)
SELECT c.mes, c.conv, c.esc, IFNULL(p.nuevos, 0) AS nuevos, IFNULL(p.abre, 0) AS abre, IFNULL(p.es_el, 0) AS es_el,
       IFNULL(f.ident, 0) AS ident, IFNULL(f.orig, 0) AS orig
FROM conv c LEFT JOIN pasos p USING (mes) LEFT JOIN fin f USING (mes)
ORDER BY 1"""


def _grupo(op) -> str:
    return operacion(op) if op else SIN_OPERACION


def _num(v):
    if v is None:
        return 0
    return v if isinstance(v, int) else float(v)


def agregar_diario(filas) -> dict:
    """Formato compacto por día, operador y frente (o = Operado_Por__c, g = operación)."""
    return {"c": ["f", "g", "o", "fr"] + CAMPOS_DIARIO,
            "r": [[r["f"], _grupo(r.get("op")), r.get("op") or SIN_OPERACION, r["fr"]] + [round(_num(r[k])) for k in CAMPOS_DIARIO]
                  for r in filas]}


def agregar_asesores(filas) -> dict:
    """Por día, operación, frente y asesor (los operadores se suman en su operación)."""
    acc = defaultdict(lambda: dict.fromkeys(CAMPOS_ASESOR, 0))
    for r in filas:
        t = acc[(r["f"], _grupo(r.get("op")), r["fr"], r["p"])]
        for k in CAMPOS_ASESOR:
            t[k] += _num(r[k])
    return {"c": ["f", "g", "fr", "p"] + CAMPOS_ASESOR,
            "r": [list(k) + [round(v[x]) for x in CAMPOS_ASESOR] for k, v in acc.items()]}


def agregar_gestiones(filas) -> dict:
    """Tipificación: gestiones (n) y con voluntad de pago (nv) por día, operación, frente, canal, estado y resultado."""
    acc = defaultdict(lambda: {"n": 0, "nv": 0})
    for r in filas:
        t = acc[(r["f"], _grupo(r.get("op")), r["fr"], r["canal"], r["est"], r["res"])]
        n = _num(r["n"])
        t["n"] += n
        t["nv"] += n if r["voluntad"] else 0
    return {"c": ["f", "g", "fr", "canal", "est", "res", "n", "nv"],
            "r": [list(k) + [v["n"], v["nv"]] for k, v in acc.items()]}


def agregar_teleamigo(filas) -> dict:
    return {"c": ["f", "linea"] + CAMPOS_TELEAMIGO,
            "r": [[r["f"], r["linea"]] + [round(_num(r[k])) for k in CAMPOS_TELEAMIGO] for r in filas]}


def dias_habiles(desde: date, hasta: date) -> list:
    """Días hábiles (lunes a sábado sin festivos de Colombia) entre dos fechas, incluidas."""
    import contacto as ct
    salida, m = [], date(desde.year, desde.month, 1)
    while m <= hasta:
        salida += [d.isoformat() for d in ct.dias_habiles(m.strftime("%Y-%m")) if desde <= d <= hasta]
        m = date(m.year + (m.month == 12), m.month % 12 + 1, 1)
    return salida


def datos_tablero(client, ahora: datetime) -> dict:
    hoy = ahora.date()
    intra = _intradias(client, DESDE, hoy)
    consultar = lambda sql: [dict(r) for r in client.query(sql).result()]
    return {
        "diario": agregar_diario(consultar(sql_diario(intra, DESDE, hoy))),
        "asesores": agregar_asesores(consultar(sql_asesores(intra, DESDE, hoy))),
        "gestion": agregar_gestiones(consultar(sql_gestiones(intra, DESDE, hoy))),
        "teleamigo": agregar_teleamigo(consultar(sql_teleamigo(DESDE, hoy))),
        "originacion": [{k: (v if k == "mes" else round(_num(v))) for k, v in r.items()}
                        for r in consultar(sql_originacion(DESDE)) if r["mes"] <= f"{hoy:%Y-%m}"],
        "habiles": dias_habiles(DESDE, hoy),
        "version": VERSION,
        "calculado": ahora.strftime("%d/%m/%Y %H:%M"),
        "reglas": {"horas_venta": HORAS_VENTA, "meses_localizado": MESES_LOCALIZADO, "corte": CORTE.isoformat()},
    }


def ultima_modificacion(client):
    """Momento en que se actualizó qnt_GestionOportunidad por última vez (metadatos, sin consulta)."""
    return client.get_table(TABLA_GESTION).modified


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
