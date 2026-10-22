"""
whatsapp_tablero.py — Datos de la pestaña WhatsApp › Tablero: evaluación de la gestión.

Todo sale de las gestiones que los asesores registran en MySql.qnt_GestionOportunidad
(hora Colombia, ges_canal con WHATSAPP): WHATSAPP INBOUND = el cliente escribió,
WHATSAPP OUTBOUND = el asesor le escribió (incluye NOX, la herramienta con la que los
asesores mandan los medios de pago, que no se puede exportar). BOT WHATSAPP (hasta el
24/09/2026) y WHATSAPP / WHATSAPP DIGITAL (envío automático, apagado en febrero de 2026)
también cuentan como WhatsApp. No se usan los mensajes de TeleAmigo
(SalesForce.Datos_TeleAmigo_WP): desde la caída del 25/09/2026 (CORTE) solo trae 3 líneas.
El análisis de esa caída está en informe_caida_whatsapp.py (PDF).

Reglas (jcdelgadillo 21/10/2026):
  - Cliente gestionado = cliente con una gestión de WhatsApp ese día; contacto efectivo
    = esa gestión dice CLIENTE CONTACTADO; voluntad de pago = resultado detallado con
    "VOLUNTAD DE PAGO".
  - Acuerdo con apoyo de WhatsApp (SalesForce.Acuerdo_Pago__c, última versión por Id,
    sin ANULADO*, uno por cliente y día de creación): contacto efectivo por WhatsApp en
    los 7 días antes (hasta 10 minutos después). Canal_Acuerdo__c no tiene WhatsApp.
  - Recaudo con apoyo (SalesForce.Registro_Pago__c, última versión por Id, sin ANULADO):
    pagos de clientes con contacto efectivo por WhatsApp en los 7 días antes del pago
    (el pago es del día, sin hora: el mismo día cuenta).
  - Asesor: quien registró la gestión (ges_creadoPor). El acuerdo y el pago van al
    asesor del ÚLTIMO contacto efectivo por WhatsApp antes.
  - Operación = Operado_Por__c del cliente en la intradía del mes, agrupado como
    informe_marcador.operacion. Nuevo localizado = Fecha_Primer_contacto ese día.

Consultas: sql_diario (día × operador, contra los totales de la empresa), sql_asesores
(día × operador × asesor) y sql_gestiones (tipificación). ~3 GB, segundos.
Sin Flask: el cliente de BigQuery llega como parámetro.
"""

import json
import os
from collections import defaultdict
from datetime import date, datetime

from informe_marcador import operacion

P = "capable-arbor-209819"
TABLA_GESTION = f"{P}.MySql.qnt_GestionOportunidad"
DESDE = date(2026, 1, 1)
CONTACTADO = "CLIENTE CONTACTADO"
DIAS_ACUERDO = 7       # contacto por WhatsApp en los N días antes del acuerdo o del pago
MINUTOS_REGISTRO = 10  # una gestión registrada hasta N minutos después del acuerdo todavía cuenta
SIN_OPERACION = "SIN OPERACIÓN"
CORTE = date(2026, 9, 25)  # caída de las líneas de TeleAmigo y apagado del bot (lo usa el informe PDF)
# Subir VERSION cuando cambien las consultas o los campos: la caché de otra versión se recalcula.
VERSION = 6
ARCHIVO_CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache", "whatsapp_tablero.json")

# Día × operador:
#   gw clientes gestionados por WhatsApp, wi / wo con gestión de entrada / salida,
#   kw contactados por WhatsApp, kwo SOLO por WhatsApp ese día, wv con voluntad de pago,
#   ck contactados por cualquier canal, nl / nlw nuevos localizados / con WhatsApp ese día,
#   ta / va acuerdos y valor, ap / vap con apoyo de WhatsApp, cp / vp pagos, cpw / vpw con apoyo.
CAMPOS_DIARIO = ["gw", "wi", "wo", "kw", "kwo", "wv", "ck", "nl", "nlw", "ta", "va", "ap", "vap", "cp", "vp", "cpw", "vpw"]
# Día × operación × asesor: n gestiones, cl clientes, ck contactados, cv con voluntad de pago,
#   ap / vap acuerdos y valor por su gestión, cp / vp pagos y valor por su gestión.
CAMPOS_ASESOR = ["n", "cl", "ck", "cv", "ap", "vap", "cp", "vp"]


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
        partes.append(f"SELECT '{m:%Y-%m}' AS mes, Contacto__c AS cli, Operado_Por__c AS op, "
                      f"DATE(Fecha_Primer_contacto, 'America/Bogota') AS fpc "
                      f"FROM ({ct.sql_campanas_unicas(f'`{tabla}`')})")
        m = date(m.year + (m.month == 12), m.month % 12 + 1, 1)
    return "\nUNION ALL\n".join(partes)


def _ctes_resultados(d: str, hoy: date) -> str:
    """CTEs comunes: g (gestiones desde 7 días antes), acuerdos y pagos, y los que tuvieron apoyo de WhatsApp."""
    manana = date.fromordinal(hoy.toordinal() + 1).isoformat()
    return rf"""
g AS (
  SELECT DATE(ges_fechaGestion) AS f, ges_fechaGestion AS ts, ID_ContactoSalesforce AS cli,
         REGEXP_CONTAINS(IFNULL(ges_canal, ''), 'WHATSAPP') AS wa, ges_canal AS canal, ges_estadoContacto = '{CONTACTADO}' AS k,
         STRPOS(UPPER(IFNULL(ges_resultadoDetalle, '')), 'VOLUNTAD DE PAGO') > 0 AS v,
         IFNULL(NULLIF(TRIM(ges_creadoPor), ''), '(sin nombre)') AS p
  FROM `{TABLA_GESTION}`
  WHERE ges_fechaGestion >= DATETIME_SUB(DATETIME '{d}', INTERVAL {DIAS_ACUERDO} DAY) AND ges_fechaGestion < DATETIME '{manana}'
    AND ID_ContactoSalesforce IS NOT NULL),
kwa AS (SELECT f, cli, ts, p FROM g WHERE k AND wa),
acu AS (
  SELECT Contacto__c AS cli, DATE(MIN(ts), 'America/Bogota') AS f, DATETIME(MIN(ts), 'America/Bogota') AS ts_acu,
         SUM(Vr_Total_Acuerdo__c) AS valor
  FROM (SELECT Id, Contacto__c, Estado__c, Vr_Total_Acuerdo__c, TIMESTAMP(CreatedDate) AS ts,
               ROW_NUMBER() OVER (PARTITION BY Id ORDER BY SystemModstamp DESC, LastModifiedDate DESC) AS rn
        FROM `{P}.SalesForce.Acuerdo_Pago__c` WHERE Fecha_Acuerdo_de_Pago >= DATE_SUB(DATE '{d}', INTERVAL 1 MONTH))
  WHERE rn = 1 AND NOT STARTS_WITH(UPPER(IFNULL(Estado__c, '')), 'ANULADO') AND Contacto__c IS NOT NULL
  GROUP BY Contacto__c, DATE(ts, 'America/Bogota')
  HAVING f BETWEEN DATE '{d}' AND DATE '{hoy.isoformat()}'),
pag AS (
  SELECT cli, fp AS f, SUM(v) AS v FROM (
    SELECT Contacto__c AS cli, SAFE_CAST(SUBSTR(Fecha_Pago__c, 1, 10) AS DATE) AS fp, Valor_Pago__c AS v, Estado__c, IsDeleted,
           ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC, SystemModstamp DESC) AS rn
    FROM `{P}.SalesForce.Registro_Pago__c` WHERE Fecha_Pago__c >= '{d}')
  WHERE rn = 1 AND IFNULL(Estado__c, '') != 'ANULADO' AND NOT IFNULL(IsDeleted, FALSE) AND v > 0
    AND fp BETWEEN DATE '{d}' AND DATE '{hoy.isoformat()}' AND cli IS NOT NULL
  GROUP BY 1, 2),
-- Acuerdo y pago con apoyo: van al asesor del último contacto efectivo por WhatsApp antes
acu_wa AS (
  SELECT a.f, a.cli, a.valor, ARRAY_AGG(w.p ORDER BY w.ts DESC LIMIT 1)[OFFSET(0)] AS p
  FROM acu a JOIN kwa w ON w.cli = a.cli
   AND w.ts <= DATETIME_ADD(a.ts_acu, INTERVAL {MINUTOS_REGISTRO} MINUTE) AND w.ts >= DATETIME_SUB(a.ts_acu, INTERVAL {DIAS_ACUERDO} DAY)
  GROUP BY 1, 2, 3),
pag_wa AS (
  SELECT x.f, x.cli, x.v, ARRAY_AGG(w.p ORDER BY w.ts DESC LIMIT 1)[OFFSET(0)] AS p
  FROM pag x JOIN kwa w ON w.cli = x.cli AND w.f BETWEEN DATE_SUB(x.f, INTERVAL {DIAS_ACUERDO} DAY) AND x.f
  GROUP BY 1, 2, 3)"""


def sql_diario(intra: str, desde: date, hoy: date) -> str:
    """Por día y operador: WhatsApp contra la empresa en contacto, localizados, acuerdos y pagos."""
    d = desde.isoformat()
    return rf"""
WITH intra AS ({intra}),{_ctes_resultados(d, hoy)},
gd AS (
  SELECT f, cli, LOGICAL_OR(wa) AS gw, LOGICAL_OR(canal = 'WHATSAPP INBOUND') AS wi, LOGICAL_OR(canal = 'WHATSAPP OUTBOUND') AS wo,
         LOGICAL_OR(k AND wa) AS kw, LOGICAL_OR(k AND NOT wa) AS kv, LOGICAL_OR(v AND wa) AS wv, LOGICAL_OR(k) AS ck
  FROM g WHERE f >= DATE '{d}' GROUP BY 1, 2),
loc AS (SELECT cli, MIN(fpc) AS f FROM intra WHERE fpc BETWEEN DATE '{d}' AND DATE '{hoy.isoformat()}' GROUP BY 1),
todo AS (
  SELECT f, cli, IF(gw, 1, 0) AS gw, IF(wi, 1, 0) AS wi, IF(wo, 1, 0) AS wo, IF(kw, 1, 0) AS kw, IF(kw AND NOT kv, 1, 0) AS kwo,
         IF(wv, 1, 0) AS wv, IF(ck, 1, 0) AS ck,
         0 AS nl, 0 AS nlw, 0 AS ta, 0 AS va, 0 AS ap, 0 AS vap, 0 AS cp, 0 AS vp, 0 AS cpw, 0 AS vpw FROM gd
  UNION ALL
  SELECT l.f, l.cli, 0, 0, 0, 0, 0, 0, 0, 1, IF(x.kw, 1, 0), 0, 0, 0, 0, 0, 0, 0, 0
  FROM loc l LEFT JOIN gd x ON x.cli = l.cli AND x.f = l.f
  UNION ALL
  SELECT a.f, a.cli, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, a.valor, IF(w.cli IS NULL, 0, 1), IF(w.cli IS NULL, 0, a.valor), 0, 0, 0, 0
  FROM acu a LEFT JOIN acu_wa w ON w.cli = a.cli AND w.f = a.f
  UNION ALL
  SELECT x.f, x.cli, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, x.v, IF(w.cli IS NULL, 0, 1), IF(w.cli IS NULL, 0, x.v)
  FROM pag x LEFT JOIN pag_wa w ON w.cli = x.cli AND w.f = x.f)
SELECT CAST(t.f AS STRING) AS f, i.op, {", ".join(f"SUM({k}) AS {k}" for k in CAMPOS_DIARIO)}
FROM todo t LEFT JOIN intra i ON i.cli = t.cli AND i.mes = FORMAT_DATE('%Y-%m', t.f)
GROUP BY 1, 2"""


def sql_asesores(intra: str, desde: date, hoy: date) -> str:
    """Por día, operador y asesor (quien registró): su gestión de WhatsApp y los acuerdos y pagos que siguieron."""
    d = desde.isoformat()
    return rf"""
WITH intra AS ({intra}),{_ctes_resultados(d, hoy)},
gp AS (
  SELECT f, p, cli, COUNT(*) AS n, LOGICAL_OR(k) AS k, LOGICAL_OR(v) AS v
  FROM g WHERE wa AND f >= DATE '{d}' GROUP BY 1, 2, 3),
todo AS (
  SELECT f, p, cli, n, 1 AS cl, IF(k, 1, 0) AS ck, IF(v, 1, 0) AS cv, 0 AS ap, 0 AS vap, 0 AS cp, 0 AS vp FROM gp
  UNION ALL SELECT f, p, cli, 0, 0, 0, 0, 1, valor, 0, 0 FROM acu_wa
  UNION ALL SELECT f, p, cli, 0, 0, 0, 0, 0, 0, 1, v FROM pag_wa)
SELECT CAST(t.f AS STRING) AS f, i.op, t.p, {", ".join(f"SUM({k}) AS {k}" for k in CAMPOS_ASESOR)}
FROM todo t LEFT JOIN intra i ON i.cli = t.cli AND i.mes = FORMAT_DATE('%Y-%m', t.f)
GROUP BY 1, 2, 3"""


def sql_gestiones(intra: str, desde: date, hoy: date) -> str:
    """Gestiones de WhatsApp por día, operador, canal, estado y resultado (tipificación)."""
    return rf"""
WITH intra AS ({intra})
SELECT CAST(DATE(g.ges_fechaGestion) AS STRING) AS f, i.op, g.ges_canal AS canal,
       IFNULL(g.ges_estadoContacto, '(vacío)') AS est, IFNULL(g.ges_resultadoPrincipal, '(vacío)') AS res,
       STRPOS(UPPER(IFNULL(g.ges_resultadoDetalle, '')), 'VOLUNTAD DE PAGO') > 0 AS voluntad, COUNT(*) AS n
FROM `{TABLA_GESTION}` g
LEFT JOIN intra i ON i.cli = g.ID_ContactoSalesforce AND i.mes = FORMAT_DATETIME('%Y-%m', g.ges_fechaGestion)
WHERE REGEXP_CONTAINS(g.ges_canal, 'WHATSAPP')
  AND g.ges_fechaGestion >= DATETIME '{desde.isoformat()}' AND g.ges_fechaGestion < DATETIME '{date.fromordinal(hoy.toordinal() + 1).isoformat()}'
GROUP BY 1, 2, 3, 4, 5, 6"""


def _grupo(op) -> str:
    return operacion(op) if op else SIN_OPERACION


def _num(v):
    if v is None:
        return 0
    return v if isinstance(v, int) else float(v)


def agregar_diario(filas) -> dict:
    """Formato compacto por día y operador (o = Operado_Por__c, g = operación)."""
    return {"c": ["f", "g", "o"] + CAMPOS_DIARIO,
            "r": [[r["f"], _grupo(r.get("op")), r.get("op") or SIN_OPERACION] + [round(_num(r[k])) for k in CAMPOS_DIARIO]
                  for r in filas]}


def agregar_asesores(filas) -> dict:
    """Por día, operación y asesor (los operadores se suman en su operación)."""
    acc = defaultdict(lambda: dict.fromkeys(CAMPOS_ASESOR, 0))
    for r in filas:
        t = acc[(r["f"], _grupo(r.get("op")), r["p"])]
        for k in CAMPOS_ASESOR:
            t[k] += _num(r[k])
    return {"c": ["f", "g", "p"] + CAMPOS_ASESOR,
            "r": [list(k) + [round(v[x]) for x in CAMPOS_ASESOR] for k, v in acc.items()]}


def agregar_gestiones(filas) -> dict:
    """Tipificación: gestiones (n) y con voluntad de pago (nv) por día, operación, canal, estado y resultado."""
    acc = defaultdict(lambda: {"n": 0, "nv": 0})
    for r in filas:
        t = acc[(r["f"], _grupo(r.get("op")), r["canal"], r["est"], r["res"])]
        n = _num(r["n"])
        t["n"] += n
        t["nv"] += n if r["voluntad"] else 0
    return {"c": ["f", "g", "canal", "est", "res", "n", "nv"],
            "r": [list(k) + [v["n"], v["nv"]] for k, v in acc.items()]}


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
        "habiles": dias_habiles(DESDE, hoy),
        "version": VERSION,
        "calculado": ahora.strftime("%d/%m/%Y %H:%M"),
        "reglas": {"dias_acuerdo": DIAS_ACUERDO},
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
