"""
bitacora.py — Bitácora de Analítica: efectividad del mes de las campañas del marcador de
Analítica, del día 1 a la fecha de corte.

Solo entran campañas cuyo NOMBRE es de Analítica (ANALÍTICA o una abreviatura:
aviso_campanas.PATRON_ANALITICA). Una fila por fecha_corte (día del marcador) × campaña:

  Identificación   fecha_corte, operación y operador (mayoría de Operado_Por__c de sus
                   clientes en el intradía de hoy), CodCampanna, nombre y tipo.
  Base e intentos  Base = total de registros de la campaña en EstaQ (progreso "x / total"
                   del listado; BigQuery solo trae los registros ya marcados, así que si EstaQ
                   no la tiene se usan los clientes únicos de Campanas_Marcador). En los
                   totales cada campaña cuenta una vez aunque marque varios días. Toma = registros que el marcador tomó
                   (todo menos "No Marcado"/"Pendiente Marcar"); Intentos = marcaciones
                   (conteo_llamadas); Gestión M = registros que pasaron a un asesor
                   ("Predictivo - Contesto Agente"); IVR = marcaciones de campañas IVR (Audio,
                   Cola, ColaOpcion). Robot (Embudos_Robot_Advanced, sin repetir CONN_ID),
                   SMS (Embudo_Diario_Sms_Mes, uno por cliente × día) y WSP (gestiones de
                   WhatsApp) = lo que recibieron los clientes de la campaña ese mismo día.
  Embudo           Tipificación = gestiones de Gestion_Oportunidad__c (sin web/redes ni
                   WhatsApp) asignadas a la campaña: cada gestión va a la campaña que llamó
                   al cliente por última vez ese día (+10 min), entre TODAS las del marcador,
                   igual que Seguimiento tareas. Contactos = clientes con CLIENTE CONTACTADO o
                   CONTACTO CON TERCERO. Localización = clientes NO_LOCALIZADO al cierre del
                   mes anterior (los PERDIDO no cuentan) que la campaña contactó como
                   titulares (CLIENTE CONTACTADO).
  Cierre/recaudo   Cierre = cliente con acuerdo (Acuerdo_Pago__c, última versión, sin
                   ANULADO) creado en el mes después de un contacto con el titular; va a la
                   campaña del último contacto antes del acuerdo; uno por cliente (el primero).
                   Recaudo = sus pagos (Registro_Pago__c, sin ANULADO) desde el acuerdo hasta
                   el corte. "7 días": acuerdo a menos de 7 días del contacto y pagos hasta
                   7 días después del día de la campaña.
  Efectividad      % contacto-base = contactos ÷ base; % contacto-gestión = contactos ÷
                   intentos del marcador.

Envíos (job bitacora_campanas, minuto 15, con bitacora.activo, días de la sección gmail):
  - hora_inicio (7): "inicio de jornada", el mes hasta ayer (el lunes, hasta el sábado).
  - hora_actualizada (18; null = no se envía): el mes hasta hoy, con la jornada de hoy.
Excel (Bitácora agrupada fecha → operador → campaña, Por operación, Por día). Con
bitacora.hoja (enlace de una hoja de Google compartida como Editor con la cuenta de servicio)
se reemplaza el contenido de esa hoja: siempre el mismo archivo y el mismo enlace (jtortiz,
23/10/2026). Correo HTML + Excel a bitacora.para solo si bitacora.correo (por defecto: sin hoja).

Sin Flask: el cliente de BigQuery llega como parámetro. Prueba desde la consola (solo a
bitacora.correo_prueba):
    python bitacora.py                          # muestra el mes hasta hoy
    python bitacora.py --corte 2026-10-21 --excel b.xlsx --html b.html
    python bitacora.py --enviar-prueba inicio   # o: actualizada
"""

import io
import threading
import time
from datetime import date, datetime, timedelta
from html import escape

from pathlib import Path

P = "capable-arbor-209819"
TZ = "America/Bogota"
ARCHIVO_CREADORES = Path(__file__).resolve().parent / "logs" / "bitacora" / "creadores_estaq.json"
CACHE_SEG = 600
TIPOS_IVR = ("Audio", "Cola", "ColaOpcion")
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
         "noviembre", "diciembre"]
DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]

SUMABLES = ["base", "toma", "contestado", "intentos", "gestion_m", "ivr", "robot", "sms", "wsp", "tipificacion", "contactos",
            "localizacion", "cierre", "valor_acuerdos", "recaudo", "cierre_7d", "recaudo_7d"]
PESOS = {"valor_acuerdos", "recaudo", "recaudo_7d"}
PORCENTAJES = {"pct_contestado", "pct_contacto_base", "pct_contacto_gestion"}
# Como el "Resumen de la marcación" de EstaQ (jtortiz, 23/10/2026): Procesado = registros con
# al menos una llamada que quedan "Pendiente Marcar Telefono 2/3" (ya se marcaron); los que el
# marcador vuelve a "No Marcado" para otra vuelta siguen pendientes, aunque ya tengan llamadas;
# No contestado = último resultado máquina, no contestó, desconectado, ocupado o remarcar;
# Contestado = procesado − no contestado (EstaQ cuenta ahí todo lo demás: campaña 174931,
# 323 = 316 agente + 4 cola + 3 sin procesar; 174936 suma 4 "Pendiente Marcar Telefono N");
# No marcado = total registros − procesado; Contactabilidad = contestado ÷ procesado.
NO_CONTESTA = ["Maquina Contestadora", "Marcado, no contestado", "Desconectado", "Ocupado", "Remarcar"]
DERIVADAS = {"no_contestado", "no_marcado"}
_PROCESADO = ("(NOT STARTS_WITH(resultado, 'No Marcado') AND (intentos > 0 "
              "OR NOT STARTS_WITH(resultado, 'Pendiente Marcar')))")


def _no_contesta_sql() -> str:
    return ", ".join(f"'{r}'" for r in NO_CONTESTA)

# ─── Consulta ────────────────────────────────────────────────────────────────

def sql_bitacora(intradia_ant: str, tablas_sms: list, solo_analitica: bool = True) -> str:
    """solo_analitica=False: toda campaña de @ids, sin mirar el nombre (bitacora_tareas.py)."""
    from aviso_campanas import PATRON_ANALITICA
    nombre_ok = f"REGEXP_CONTAINS(UPPER(nombre), r'{PATRON_ANALITICA.pattern}') AND " if solo_analitica else ""
    sms = "\nUNION ALL\n".join(
        f"SELECT Contacto__c, SAFE.PARSE_DATE('%Y-%m-%d', SUBSTR(fecha_, 1, 10)) AS dia, Mensajes FROM {t} "
        f"WHERE Mensajes > 0 AND fecha_ >= CAST(@desde AS STRING)" for t in tablas_sms)
    return f"""
WITH crudo AS (   -- Campanas_Marcador a veces repite cada registro idéntico: DISTINCT
  SELECT DISTINCT Fecha AS dia, CodCampanna AS id, TRIM(REGEXP_REPLACE(Nombre, r'\\s+', ' ')) AS nombre, Tipo AS tipo,
         TRIM(Info1) AS c, Telefono1 AS tel, IFNULL(resultado, 'No Marcado') AS resultado,
         IFNULL(SAFE_CAST(conteo_llamadas AS INT64), 0) AS intentos,
         SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod) AS modif,
         SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaInicioMarcacion) AS ini
  FROM `{P}.SalesForce.Campanas_Marcador`
  WHERE Fecha BETWEEN @desde AND @hasta AND IFNULL(TRIM(Info1), '') != ''
),
m AS (   -- de Analítica: nombre de Analítica Y subida por el equipo (@ids, del listado de EstaQ)
  SELECT * FROM crudo WHERE {nombre_ok}id IN UNNEST(@ids)
),
cli AS (SELECT DISTINCT dia, id, c FROM m),
clientes AS (SELECT DISTINCT c FROM cli),
llamadas AS (   -- de TODAS las campañas: la gestión va a la que llamó por última vez
  SELECT dia, id, c, MAX(IFNULL(modif, ini)) AS t FROM crudo WHERE c IN (SELECT c FROM clientes) GROUP BY 1, 2, 3
),
ges AS (
  SELECT Contacto__c AS c, DATETIME(Fecha_Gestion__c, '{TZ}') AS f, UPPER(TRIM(Estado_Contacto__c)) AS e,
         UPPER(TRIM(IFNULL(Canal__c, ''))) AS canal
  FROM `{P}.SalesForce.Gestion_Oportunidad__c`
  WHERE Fecha_Gestion__c >= TIMESTAMP(DATETIME(@desde), '{TZ}')
    AND Fecha_Gestion__c < TIMESTAMP(DATETIME(DATE_ADD(@hasta, INTERVAL 1 DAY)), '{TZ}')
    AND Contacto__c IN (SELECT c FROM clientes) AND NOT IFNULL(IsDeleted, FALSE)
    AND UPPER(TRIM(IFNULL(Canal__c, ''))) NOT IN ('PAGINA WEB', 'FACEBOOK', 'INSTAGRAM')
),
asignada AS (
  SELECT l.dia, l.id, g.c, g.f, g.e
  FROM ges g JOIN llamadas l ON l.c = g.c AND l.dia = DATE(g.f) AND l.t <= DATETIME_ADD(g.f, INTERVAL 10 MINUTE)
  WHERE l.t IS NOT NULL AND NOT STARTS_WITH(g.canal, 'WHATSAPP')
  QUALIFY ROW_NUMBER() OVER (PARTITION BY g.c, g.f, g.e ORDER BY l.t DESC, l.id DESC) = 1
),
titular AS (SELECT * FROM asignada WHERE e IN ('CLIENTE CONTACTADO', 'CLIENTE_CONTACTADO')),
ant AS (   -- estado al cierre del mes anterior
  SELECT Contacto__c AS c, ANY_VALUE(localizado_historico) AS loc
  FROM {intradia_ant} WHERE Contacto__c IN (SELECT c FROM clientes) GROUP BY 1
),
hoy AS (
  SELECT Contacto__c AS c, ANY_VALUE(Operado_Por__c) AS operador
  FROM `{P}.Campanas.Campanas_intradia` WHERE Contacto__c IN (SELECT c FROM clientes) GROUP BY 1
),
acuerdos AS (   -- última versión, ya elegida en acuerdos_ultima.py (desempate SystemModstamp, LastModifiedDate)
  SELECT Id, Contacto__c AS c, DATETIME(TIMESTAMP(CreatedDate), '{TZ}') AS f, Vr_Total_Acuerdo__c AS valor
  FROM `{P}.Temporal.Omnic_Acuerdos_Ultima`
  WHERE Contacto__c IN (SELECT c FROM clientes)
      AND NOT STARTS_WITH(UPPER(IFNULL(Estado__c, '')), 'ANULADO')
      AND DATETIME(TIMESTAMP(CreatedDate), '{TZ}') >= DATETIME(@desde)
      AND DATETIME(TIMESTAMP(CreatedDate), '{TZ}') <= @ahora
),
cierre AS (   -- un acuerdo por cliente: el primero del mes que vino después de un contacto
  SELECT * FROM (
    SELECT a.Id, a.c, a.f, a.valor,
           ARRAY_AGG(STRUCT(t.dia, t.id, t.f AS fc) ORDER BY t.f DESC LIMIT 1)[OFFSET(0)] AS de
    FROM acuerdos a JOIN titular t ON t.c = a.c AND t.f <= a.f
    GROUP BY 1, 2, 3, 4)
  QUALIFY ROW_NUMBER() OVER (PARTITION BY c ORDER BY f) = 1
),
pagos AS (
  SELECT c, fecha, valor FROM (
    SELECT Contacto__c AS c, SAFE_CAST(SUBSTR(Fecha_Pago__c, 1, 10) AS DATE) AS fecha, Valor_Pago__c AS valor,
           Estado__c, IsDeleted
    FROM `{P}.SalesForce.Registro_Pago__c`
    WHERE Contacto__c IN (SELECT c FROM clientes)
    QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC, SystemModstamp DESC) = 1)
  WHERE fecha BETWEEN @desde AND @hasta AND IFNULL(Estado__c, '') != 'ANULADO'
    AND NOT IFNULL(IsDeleted, FALSE) AND valor > 0
),
cierre_v AS (
  SELECT k.de.dia AS dia, k.de.id AS id, k.c, ANY_VALUE(k.valor) AS valor,
         LOGICAL_AND(DATETIME_DIFF(k.f, k.de.fc, DAY) < 7) AS en_7d,
         IFNULL(SUM(IF(p.fecha >= DATE(k.f), p.valor, 0)), 0) AS recaudo,
         IFNULL(SUM(IF(p.fecha >= DATE(k.f) AND p.fecha <= DATE_ADD(k.de.dia, INTERVAL 7 DAY), p.valor, 0)), 0)
           AS recaudo_7d
  FROM cierre k LEFT JOIN pagos p ON p.c = k.c
  GROUP BY 1, 2, 3
),
robot AS (
  SELECT dia, Contacto__c AS c, COUNT(*) AS n FROM (
    SELECT r.Contacto__c, SAFE.PARSE_DATE('%Y-%m-%d', SUBSTR(r.Fecha_dia, 1, 10)) AS dia,
           ROW_NUMBER() OVER (PARTITION BY COALESCE(r.CONN_ID, CONCAT(r.Contacto__c, r.Fecha_dia,
               CAST(r.Hora AS STRING), IFNULL(r.COD_ACT, ''))) ORDER BY r.Fecha_dia) AS rn
    FROM `{P}.Operacion_Analitica.Embudos_Robot_Advanced` r
    WHERE r.Fecha_dia >= CAST(@desde AS STRING) AND r.Contacto__c IN (SELECT c FROM clientes))
  WHERE rn = 1 GROUP BY 1, 2
),
sms AS (   -- el embudo de SMS repite filas algunos días: uno por cliente × día
  SELECT dia, Contacto__c AS c, MAX(Mensajes) AS n FROM ({sms})
  WHERE Contacto__c IN (SELECT c FROM clientes) GROUP BY 1, 2
),
wsp AS (SELECT DATE(f) AS dia, c, COUNT(*) AS n FROM ges WHERE STARTS_WITH(canal, 'WHATSAPP') GROUP BY 1, 2),
registro AS (   -- un registro (cliente × teléfono) por día y campaña; si viene con datos distintos, la versión más reciente
  SELECT dia, id, c, IFNULL(tel, '') AS tel, ANY_VALUE(nombre) AS nombre, ANY_VALUE(tipo) AS tipo,
         ARRAY_AGG(resultado ORDER BY modif DESC LIMIT 1)[OFFSET(0)] AS resultado, MAX(intentos) AS intentos
  FROM m GROUP BY 1, 2, 3, 4
),
camp AS (
  SELECT dia, id, ANY_VALUE(nombre) AS nombre, ANY_VALUE(tipo) AS tipo, COUNT(DISTINCT c) AS base,
         COUNTIF({_PROCESADO}) AS toma,
         COUNTIF({_PROCESADO} AND resultado NOT IN ({_no_contesta_sql()})) AS contestado,
         SUM(intentos) AS intentos,
         COUNTIF(resultado = 'Predictivo - Contesto Agente') AS gestion_m,
         SUM(IF(tipo IN ('Audio', 'Cola', 'ColaOpcion'), intentos, 0)) AS ivr
  FROM registro GROUP BY 1, 2
),
por_cli AS (
  SELECT cli.dia, cli.id, cli.c, COUNT(a.f) AS tip,
         IFNULL(LOGICAL_OR(a.e IN ('CLIENTE CONTACTADO', 'CLIENTE_CONTACTADO', 'CONTACTO CON TERCERO')), FALSE)
           AS contacto,
         IFNULL(LOGICAL_OR(a.e IN ('CLIENTE CONTACTADO', 'CLIENTE_CONTACTADO')), FALSE) AS es_titular
  FROM cli LEFT JOIN asignada a ON a.dia = cli.dia AND a.id = cli.id AND a.c = cli.c
  GROUP BY 1, 2, 3
),
k AS (
  SELECT dia, id, COUNT(DISTINCT c) AS cierre, SUM(valor) AS valor_acuerdos, SUM(recaudo) AS recaudo,
         COUNT(DISTINCT IF(en_7d, c, NULL)) AS cierre_7d, SUM(IF(en_7d, recaudo_7d, 0)) AS recaudo_7d
  FROM cierre_v GROUP BY 1, 2
)
SELECT c.dia AS fecha_corte, c.id AS campana, c.nombre, c.tipo,
       APPROX_TOP_COUNT(h.operador, 1)[SAFE_OFFSET(0)].value AS operador,
       c.base, c.toma, c.contestado, c.intentos, c.gestion_m, c.ivr,
       IFNULL(SUM(r.n), 0) AS robot, IFNULL(SUM(s.n), 0) AS sms, IFNULL(SUM(w.n), 0) AS wsp,
       SUM(p.tip) AS tipificacion, COUNTIF(p.contacto) AS contactos,
       COUNTIF(p.es_titular AND an.loc = 'NO_LOCALIZADO') AS localizacion,
       IFNULL(ANY_VALUE(k.cierre), 0) AS cierre, IFNULL(ANY_VALUE(k.valor_acuerdos), 0) AS valor_acuerdos,
       IFNULL(ANY_VALUE(k.recaudo), 0) AS recaudo, IFNULL(ANY_VALUE(k.cierre_7d), 0) AS cierre_7d,
       IFNULL(ANY_VALUE(k.recaudo_7d), 0) AS recaudo_7d
FROM camp c
JOIN por_cli p ON p.dia = c.dia AND p.id = c.id
LEFT JOIN hoy h ON h.c = p.c
LEFT JOIN ant an ON an.c = p.c
LEFT JOIN robot r ON r.c = p.c AND r.dia = p.dia
LEFT JOIN sms s ON s.c = p.c AND s.dia = p.dia
LEFT JOIN wsp w ON w.c = p.c AND w.dia = p.dia
LEFT JOIN k ON k.dia = c.dia AND k.id = c.id
GROUP BY c.dia, c.id, c.nombre, c.tipo, c.base, c.toma, c.contestado, c.intentos, c.gestion_m, c.ivr
ORDER BY c.dia, c.id
"""


def _pct(a, b):
    return round(100 * a / b, 2) if b else None


def completar(f: dict) -> dict:
    """Operación y porcentajes de una fila (o de un total)."""
    import informe_marcador as im
    if "operador" in f and "operacion" not in f:
        f["operacion"] = im.operacion(f.get("operador") or "") if f.get("operador") else "OTROS"
    toma, base, contestado = f.get("toma"), f.get("base"), f.get("contestado")
    f["no_contestado"] = None if toma is None or contestado is None else max(toma - contestado, 0)
    f["no_marcado"] = None if base is None or toma is None else max(base - toma, 0)
    f["pct_contestado"] = _pct(contestado or 0, toma)
    f["pct_contacto_base"] = _pct(f["contactos"], f["base"])
    f["pct_contacto_gestion"] = _pct(f["contactos"], f["intentos"])
    return f


_cache, _cache_lock = {}, threading.Lock()
# Canales cuya tabla llega con atraso: un día después del último cargado NO es cero, es "sin dato".
# (Embudos_Robot_Advanced llegó solo hasta el 15/10/2026; el embudo de SMS llega al día siguiente.)
FUENTES_CON_ATRASO = {"robot": "Robot", "sms": "SMS"}
_hasta_fuente = {}   # corte → {"robot": "AAAA-MM-DD", "sms": "AAAA-MM-DD"}


def _ultimo_dia_fuentes(client, desde: date, tabla_sms: str) -> dict:
    sql = f"""SELECT
      (SELECT MAX(SAFE.PARSE_DATE('%Y-%m-%d', SUBSTR(Fecha_dia, 1, 10)))
       FROM `{P}.Operacion_Analitica.Embudos_Robot_Advanced` WHERE Fecha_dia >= '{desde.isoformat()}') AS robot,
      (SELECT MAX(SAFE.PARSE_DATE('%Y-%m-%d', SUBSTR(fecha_, 1, 10)))
       FROM {tabla_sms} WHERE fecha_ >= '{desde.isoformat()}') AS sms"""
    r = list(client.query(sql).result())[0]
    return {k: (r[k].isoformat() if r[k] else None) for k in FUENTES_CON_ATRASO}


def _leer_estaq(desde: date, hasta: date) -> list:
    from services.estaq_service import EstaqClient, SESION_UNICA
    with SESION_UNICA:   # no cortar una carga en curso (una sesión de EstaQ a la vez)
        return EstaqClient().campanas_detalle(desde.isoformat(), hasta.isoformat())


def creadores(desde: date, hasta: date, leer=_leer_estaq) -> dict:
    """
    {campaña: creador} del listado de EstaQ. Leer un mes tarda ~90 s, así que se guarda en
    ARCHIVO_CREADORES y solo se vuelve a pedir lo que falta: los días antes de lo ya leído
    y del último día leído en adelante (ese día pudo tener campañas nuevas).
    Arranca 7 días antes del mes: una campaña creada al final del mes anterior puede marcar en este.
    """
    import json
    ini = desde - timedelta(days=7)
    try:
        d = json.loads(ARCHIVO_CREADORES.read_text(encoding="utf-8"))
        # Sin "totales" (caché de antes del 23/10/2026): se vuelve a leer todo una vez.
        leido = (date.fromisoformat(d["desde"]), date.fromisoformat(d["hasta"])) if "totales" in d else None
    except (OSError, ValueError, KeyError):
        d, leido = {"campanas": {}}, None
    d.setdefault("totales", {})
    d.setdefault("vigencia", {})   # {campaña: [inicio, fin]} de EstaQ (Marcador › Analítica: ¿va para más de un día?)
    rangos = [(ini, hasta)] if not leido else (
        ([(ini, leido[0] - timedelta(days=1))] if ini < leido[0] else [])
        + ([(max(leido[1], ini), hasta)] if hasta >= leido[1] else []))
    for a, b in rangos:
        for e in leer(a, b):
            if e.get("id"):
                d["campanas"][str(e["id"])] = e.get("creador") or ""
                if e.get("progreso") and e["progreso"][1]:
                    d["totales"][str(e["id"])] = e["progreso"][1]
                if e.get("inicio"):
                    d["vigencia"][str(e["id"])] = [e["inicio"], e.get("fin") or e["inicio"]]
    if rangos:
        d["desde"] = min(ini, leido[0]).isoformat() if leido else ini.isoformat()
        d["hasta"] = max(hasta, leido[1]).isoformat() if leido else hasta.isoformat()
        ARCHIVO_CREADORES.parent.mkdir(parents=True, exist_ok=True)
        ARCHIVO_CREADORES.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    return d["campanas"]


def vigencias_estaq() -> dict:
    """{campaña: [inicio, fin]} (AAAA-MM-DD) de la caché que llena creadores(). Solo tiene las campañas
    leídas desde el 14/12/2026; las de antes no traen vigencia."""
    import json
    try:
        return json.loads(ARCHIVO_CREADORES.read_text(encoding="utf-8")).get("vigencia") or {}
    except (OSError, ValueError):
        return {}


def totales_estaq() -> dict:
    """{campaña: total de registros en EstaQ} de la caché que llena creadores()."""
    import json
    try:
        return json.loads(ARCHIVO_CREADORES.read_text(encoding="utf-8")).get("totales") or {}
    except (OSError, ValueError):
        return {}


def obtener(client, corte: date, ahora: datetime, refrescar: bool = False, usuarios: list = None,
            leer=_leer_estaq, solo_analitica: bool = True) -> list:
    """Filas del mes de `corte`, del día 1 al corte (caché 10 min). Solo campañas subidas por
    `usuarios` (creador en EstaQ) y, con solo_analitica, con nombre de Analítica."""
    from google.cloud import bigquery
    import contacto as ct
    import aviso_campanas as av
    desde = corte.replace(day=1)
    clave = corte.isoformat() + ("" if solo_analitica else "|todas")
    with _cache_lock:
        hit = _cache.get(clave)
        if hit and not refrescar and time.time() - hit[0] < CACHE_SEG:
            return [dict(f) for f in hit[1]]
    usuarios = usuarios or av.USUARIOS_DEFECTO
    ids = [cid for cid, creador in creadores(desde, corte, leer).items() if av.es_de_analitica(creador, usuarios)]
    mes = ct.mes_de(corte)
    intradia_ant = ct.tablas_del_mes(client, ct.mes_anterior(mes), ahora.date())[0]
    tablas_sms = [f"`{P}.Mensajeria.Embudo_Diario_Sms_Mes`"]
    if mes < ct.mes_de(ahora.date()):   # mes cerrado: su tabla mensual, si existe
        t = f"{P}.Tablas_Mensuales.Embudo_Diario_Sms_Mes_{mes.replace('-', '_')}"
        if ct._existe(client, t):
            tablas_sms = [f"`{t}`"]
    cfg = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter("desde", "DATE", desde),
        bigquery.ScalarQueryParameter("hasta", "DATE", corte),
        bigquery.ScalarQueryParameter("ahora", "DATETIME", ahora.replace(tzinfo=None, microsecond=0)),
        bigquery.ArrayQueryParameter("ids", "STRING", ids),
    ])
    hasta = _ultimo_dia_fuentes(client, desde, tablas_sms[0])
    registros = totales_estaq()
    filas = []
    for r in client.query(sql_bitacora(intradia_ant, tablas_sms, solo_analitica), job_config=cfg).result():
        f = dict(r.items())
        f["fecha_corte"] = f["fecha_corte"].isoformat()
        for k in SUMABLES:
            f[k] = float(f[k] or 0) if k in PESOS else int(f[k] or 0)
        if registros.get(str(f["campana"])):   # base = toda la campaña en EstaQ, no solo lo ya marcado
            f["base"] = int(registros[str(f["campana"])])
        for k in FUENTES_CON_ATRASO:   # día que la fuente aún no trae: sin dato (None), no cero
            if not hasta[k] or f["fecha_corte"] > hasta[k]:
                f[k] = None
        filas.append(completar(f))
    with _cache_lock:
        _cache[clave] = (time.time(), filas)
        _hasta_fuente[clave] = hasta
    return [dict(f) for f in filas]


# ─── Totales ─────────────────────────────────────────────────────────────────

def total(filas: list, **extra) -> dict:
    # Sin dato en todas las filas → sin dato; si no, la suma de las que tienen dato.
    t = {k: (None if filas and all(f[k] is None for f in filas) else sum(f[k] or 0 for f in filas)) for k in SUMABLES}
    # La base es de la campaña: si marca varios días, cuenta una sola vez (la mayor).
    bases = {}
    for f in filas:
        bases[f["campana"]] = max(bases.get(f["campana"], 0), f["base"] or 0)
    if t["base"] is not None:
        t["base"] = sum(bases.values())
    t.update(campanas=len({f["campana"] for f in filas}), **extra)
    return completar(t)


def agrupar(filas: list, clave: str) -> list:
    grupos = {}
    for f in filas:
        grupos.setdefault(f[clave], []).append(f)
    return [total(v, clave=k) for k, v in sorted(grupos.items())]


def resumen(filas: list, corte: date, ahora: datetime) -> dict:
    hoy = [f for f in filas if f["fecha_corte"] == corte.isoformat()]
    return {"desde": corte.replace(day=1).isoformat(), "corte": corte.isoformat(),
            "mes": f"{MESES[corte.month - 1]} {corte.year}", "total": total(filas),
            "por_operacion": agrupar(filas, "operacion"), "por_dia": agrupar(filas, "fecha_corte"),
            "jornada": hoy, "total_jornada": total(hoy) if hoy else None,
            "generado": ahora.strftime("%d/%m/%Y %H:%M")}   # sin columnas Robot/SMS ya no va la nota de atraso


def nota_fuentes(corte: date) -> str:
    """"Robot con datos hasta 15/10/2026 · SMS hasta 21/10/2026" (solo las que no llegan al corte)."""
    hasta = _hasta_fuente.get(corte.isoformat()) or {}
    partes = [f"{nombre} con datos hasta {date.fromisoformat(hasta[k]):%d/%m/%Y}" if hasta.get(k) else f"{nombre} sin datos"
              for k, nombre in FUENTES_CON_ATRASO.items() if not hasta.get(k) or hasta[k] < corte.isoformat()]
    return " · ".join(partes)


# ─── Excel ───────────────────────────────────────────────────────────────────

# Hoja Bitácora (diseño del reporte del equipo): agrupada por fecha_corte (la más reciente
# arriba) → operador_segmento → campañas, con "Total <operador>" y "Total <fecha>", filas
# plegables (+/−) y filtros en el encabezado. Los porcentajes van como fracción con formato %.
# Títulos cortos para quien no conoce el proceso (jtortiz, 22/10/2026); los mismos en el correo y la página.
TITULO = {
    "base": "Total registros", "toma": "Procesado", "contestado": "Contestado", "no_contestado": "No contestado",
    "no_marcado": "No marcado", "pct_contestado": "Contactabilidad", "intentos": "Llamadas", "gestion_m": "Con asesor", "ivr": "IVR",
    "robot": "Robot", "sms": "SMS", "wsp": "WhatsApp", "tipificacion": "Gestiones", "contactos": "Contactados",
    "localizacion": "Nuevos localizados", "cierre": "Acuerdos", "recaudo": "Recaudo", "cierre_7d": "Acuerdos 7 días",
    "recaudo_7d": "Recaudo 7 días", "pct_contacto_base": "% contactados", "pct_contacto_gestion": "% contacto por llamada",
}
COLUMNAS_EXCEL = [
    ("fecha_corte", "Fecha", 12), ("operador", "Operador", 30), ("campana", "ID campaña", 12),
    ("nombre", "Campaña", 44)] + [(k, TITULO[k], a) for k, a in [
        ("base", 11), ("toma", 10), ("contestado", 11), ("no_contestado", 11), ("no_marcado", 10),
        ("pct_contestado", 13), ("intentos", 10), ("gestion_m", 10), ("tipificacion", 11), ("contactos", 12), ("localizacion", 12), ("cierre", 10), ("recaudo", 13),
        ("cierre_7d", 10), ("recaudo_7d", 13), ("pct_contacto_base", 12), ("pct_contacto_gestion", 13)]]
AZUL_OSCURO, AZUL_OMNIC, AZUL_DIA, GRIS_OPERADOR = "1F2D4D", "007FBC", "E3EEF7", "F4F6F9"
GRIS_LINEA, GRIS_TEXTO, TEXTO = "E4E7EC", "667085", "101828"
FUENTE = "Calibri"
# Bloques de columnas (franja sobre los títulos): (título, primera clave, última clave).
# IVR, Robot, SMS y WhatsApp ya no se muestran (jtortiz, 23/10/2026): la consulta aún los trae.
BLOQUES = [("Campaña", "fecha_corte", "nombre"), ("Marcación", "base", "gestion_m"),
           ("Resultado", "tipificacion", "recaudo_7d"), ("Efectividad", "pct_contacto_base", "pct_contacto_gestion")]
COLOR_BLOQUE = {"Campaña": "D9E2EF", "Marcación": "DCEBF5", "Canales": "E4E9F7", "Resultado": "DDEFE7", "Efectividad": "F6ECD9"}
FORMATO_NUM = "#,##0"          # un cero real se ve como 0; sin dato se escribe "sin dato"
FORMATO_PLATA = "\"$\" #,##0"
FORMATO_PCT = "0.0%"
SIN_DATO = "sin dato"
PLATA = {"recaudo", "recaudo_7d", "valor_acuerdos"}


def _valor_excel(k, v):
    if v is None and k in SUMABLES:
        return SIN_DATO
    if k in PORCENTAJES:
        return None if v is None else v / 100
    if k == "fecha_corte" and v and len(str(v)) == 10:
        return date.fromisoformat(v)
    return v


def _formato_de(k: str) -> str:
    return (FORMATO_PCT if k in PORCENTAJES else FORMATO_PLATA if k in PLATA else "dd/mm/yyyy" if k == "fecha_corte"
            else FORMATO_NUM if k in SUMABLES or k in DERIVADAS else None)


def _titulo(ws, titulo: str, subtitulo: str, columnas: int):
    """Filas 1-2: título y subtítulo; fila 3 en blanco."""
    from openpyxl.styles import Font
    ws.cell(1, 1, titulo).font = Font(name=FUENTE, size=16, bold=True, color=AZUL_OSCURO)
    ws.cell(2, 1, subtitulo).font = Font(name=FUENTE, size=10, color=GRIS_TEXTO)
    ws.row_dimensions[1].height = 26
    ws.row_dimensions[3].height = 8


def _encabezado(ws, fila: int, titulos: list):
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    for i, t in enumerate(titulos, start=1):
        c = ws.cell(fila, i, t)
        c.font = Font(name=FUENTE, size=10, bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor=AZUL_OSCURO)
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = Border(left=Side(style="thin", color="2E3E63"), right=Side(style="thin", color="2E3E63"))
    ws.row_dimensions[fila].height = 34


def _estilo_fila(ws, fila: int, claves: list, estilo: str):
    """dato | operador | dia | general: colores suaves, sin cuadrícula, solo línea inferior fina."""
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    fondo = {"operador": GRIS_OPERADOR, "dia": AZUL_DIA, "general": AZUL_OSCURO}.get(estilo)
    color = "FFFFFF" if estilo == "general" else TEXTO
    linea = Side(style="thin", color=AZUL_OMNIC if estilo == "dia" else GRIS_LINEA)
    sangria = {"dato": {"operador": 2, "campana": 2, "nombre": 1}, "operador": {"operador": 1}}.get(estilo, {})
    for i, k in enumerate(claves, start=1):
        c = ws.cell(fila, i)
        c.font = Font(name=FUENTE, size=10, bold=estilo != "dato",
                      color=GRIS_TEXTO if estilo == "dato" and k == "operador" else color)
        c.border = Border(bottom=linea)
        c.alignment = Alignment(vertical="center", indent=sangria.get(k, 0),
                                horizontal="left" if k in ("fecha_corte", "operador", "campana", "nombre", "etiqueta") else None)
        if fondo:
            c.fill = PatternFill("solid", fgColor=fondo)
        if _formato_de(k):
            c.number_format = _formato_de(k)
        if c.value == SIN_DATO:
            c.font = Font(name=FUENTE, size=9, italic=True, color="FFFFFF" if estilo == "general" else "98A2B3")
            c.alignment = Alignment(vertical="center", horizontal="right")
    ws.row_dimensions[fila].height = 20 if estilo in ("dia", "general") else 18


def _hoja_agrupada(ws, filas: list, r: dict):
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.properties import Outline
    claves = [k for k, _, _ in COLUMNAS_EXCEL]
    _titulo(ws, f"Bitácora de Analítica · {r['mes'].capitalize()}",
            f"Del 1 al {date.fromisoformat(r['corte']):%d/%m/%Y} · {r['total']['campanas']} campañas · generada "
            f"{r['generado']} · el + de cada día abre sus operadores y campañas"
            + (f" · {r['datos_hasta']}" if r.get("datos_hasta") else ""), len(claves))
    # Fila 4: bloques de columnas; fila 5: títulos.
    for titulo, ini, fin in BLOQUES:
        a, b = claves.index(ini) + 1, claves.index(fin) + 1
        ws.merge_cells(start_row=4, start_column=a, end_row=4, end_column=b)
        c = ws.cell(4, a, titulo)
        c.font = Font(name=FUENTE, size=9, bold=True, color=AZUL_OSCURO)
        c.alignment = Alignment(horizontal="center", vertical="center")
        for col in range(a, b + 1):
            ws.cell(4, col).fill = PatternFill("solid", fgColor=COLOR_BLOQUE[titulo])
    ws.row_dimensions[4].height = 18
    _encabezado(ws, 5, [t for _, t, _ in COLUMNAS_EXCEL])
    for i, (_, titulo, ancho) in enumerate(COLUMNAS_EXCEL, start=1):
        # Que ninguna palabra del encabezado se parta (el texto se ajusta solo entre palabras).
        palabra = max(len(w) for w in titulo.replace("-", "- ").split())
        ws.column_dimensions[ws.cell(5, i).column_letter].width = max(ancho, palabra + 4)

    def escribir(datos: dict, estilo: str, nivel: int, oculta: bool = False, plegada: bool = False):
        ws.append([_valor_excel(k, datos.get(k)) for k in claves])
        fila = ws.max_row
        _estilo_fila(ws, fila, claves, estilo)
        dim = ws.row_dimensions[fila]
        if nivel:
            dim.outlineLevel = nivel
        dim.hidden = oculta
        dim.collapsed = plegada   # el grupo de abajo empieza cerrado (botón +)

    por_dia = {}
    for f in filas:
        por_dia.setdefault(f["fecha_corte"], {}).setdefault(f.get("operador") or "Sin operador", []).append(f)
    # El total va ARRIBA de su grupo (día → operadores → campañas) y el archivo llega comprimido:
    # solo se ven los totales por día; el + abre los operadores del día y luego sus campañas.
    escribir(dict(total(filas), fecha_corte="Total general"), "general", 0)
    for dia in sorted(por_dia, reverse=True):
        todas = [f for lista in por_dia[dia].values() for f in lista]
        n = len({f["campana"] for f in todas})
        escribir(dict(total(todas), fecha_corte=f"Total {date.fromisoformat(dia):%d/%m/%Y}",
                      campana=f"{n} campaña{'s' if n != 1 else ''}"), "dia", 0, plegada=True)
        for operador in sorted(por_dia[dia]):
            campanas = sorted(por_dia[dia][operador], key=lambda f: f["nombre"])
            escribir(dict(total(campanas), operador=f"Total {operador}"), "operador", 1, oculta=True, plegada=True)
            for f in campanas:
                escribir(dict(f, fecha_corte=None, operador=operador), "dato", 2, oculta=True)
    ws.sheet_properties.outlinePr = Outline(summaryBelow=False, summaryRight=False)
    ws.sheet_properties.tabColor = AZUL_OMNIC
    ws.freeze_panes = "E6"
    ws.auto_filter.ref = f"A5:{ws.cell(5, len(claves)).column_letter}{ws.max_row}"
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 90


def _hoja_simple(ws, titulo: str, subtitulo: str, encabezados: list, claves: list, datos: list, anchos: dict = None):
    """Hoja de resumen con el mismo estilo; la última fila de datos es el Total."""
    _titulo(ws, titulo, subtitulo, len(encabezados))
    _encabezado(ws, 4, encabezados)
    for i, d in enumerate(datos):
        ws.append(d)
        _estilo_fila(ws, ws.max_row, claves, "general" if i == len(datos) - 1 else "dato")
    for i, t in enumerate(encabezados, start=1):
        palabra = max(len(w) for w in str(t).replace("-", "- ").split())
        ws.column_dimensions[ws.cell(4, i).column_letter].width = max((anchos or {}).get(t, 12), palabra + 4)
    ws.sheet_properties.tabColor = "98A2B3"
    ws.freeze_panes = "B5"
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 90


def excel_bitacora(filas: list, r: dict) -> bytes:
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Bitácora"
    _hoja_agrupada(ws, filas, r)
    claves = [k for k, _, _ in COLUMNAS_EXCEL if k in SUMABLES or k in PORCENTAJES or k in DERIVADAS]
    titulos = {k: t for k, t, _ in COLUMNAS_EXCEL}
    periodo = f"Del 1 al {date.fromisoformat(r['corte']):%d/%m/%Y} · acumulado del mes"
    for nombre, lista, primera, clave in (("Por operación", r["por_operacion"], "Operación", "etiqueta"),
                                          ("Por día", r["por_dia"], "Fecha", "fecha_corte")):
        _hoja_simple(wb.create_sheet(nombre), f"{nombre} · {r['mes'].capitalize()}", periodo,
                     [primera, "Campañas"] + [titulos[k] for k in claves], [clave, "campanas_n"] + claves,
                     [[_valor_excel(clave, g["clave"]), g["campanas"]] + [_valor_excel(k, g[k]) for k in claves]
                      for g in lista + [dict(r["total"], clave="Total")]], {primera: 18})
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ─── Correo ──────────────────────────────────────────────────────────────────

CSS = """
.w{font-family:'Segoe UI',Roboto,Arial,sans-serif;color:#101828;background:#f2f4f7;padding:16px}
.box{background:#fff;border:1px solid #eaecf0;border-radius:10px;width:100%;margin-bottom:14px}
.box>tbody>tr>td{padding:16px 18px}
h1{font-size:20px;margin:0 0 2px}
h2{font-size:15px;margin:0 0 8px}
.s{color:#667085;font-size:12px}
.et{border-collapse:separate;border-spacing:6px 0;width:100%}
.et td{background:#f9fafb;border:1px solid #eaecf0;border-radius:8px;padding:8px 10px;vertical-align:top}
.en{font-size:10px;color:#007FBC;font-weight:700;text-transform:uppercase;letter-spacing:.3px}
.ev{font-size:18px;font-weight:700;margin:2px 0}
.t{border-collapse:collapse;width:100%}
.t th{padding:6px 8px;font-size:11px;color:#667085;text-align:right;text-transform:uppercase;background:#f9fafb;border-bottom:1px solid #eaecf0;white-space:nowrap}
.t th.l,.t td.l{text-align:left}
.t td{padding:6px 8px;border-bottom:1px solid #eaecf0;font-size:12px;text-align:right;white-space:nowrap}
.t tr.tot td{font-weight:700;border-top:2px solid #d0d5dd}
"""


def _n(v) -> str:
    return "—" if v in (None, "") else f"{round(v):,}".replace(",", ".")


def _p(v) -> str:
    return "—" if v is None else f"{v:.1f} %".replace(".", ",")


def _plata(v) -> str:
    return "$ " + _n(v)


def _fecha(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{DIAS[d.weekday()]} {d.day} de {MESES[d.month - 1]}"


def _franja(t: dict) -> str:
    celdas = [("Total registros", _n(t["base"]), f"{_n(t['campanas'])} campañas"),
              ("Procesado", _n(t["toma"]), f"{_n(t['no_marcado'])} sin marcar"),
              ("Contestado", _n(t["contestado"]), f"{_p(t['pct_contestado'])} contactabilidad"),
              ("Gestiones", _n(t["tipificacion"]), f"{_n(t['gestion_m'])} con asesor"),
              ("Contactados", _n(t["contactos"]), f"{_p(t['pct_contacto_base'])} de los registros"),
              ("Nuevos localizados", _n(t["localizacion"]), "no estaban localizados"),
              ("Acuerdos", _n(t["cierre"]), f"{_n(t['cierre_7d'])} en 7 días"),
              ("Recaudo", _plata(t["recaudo"]), f"{_plata(t['recaudo_7d'])} en 7 días")]
    return "<table class='et'><tr>" + "".join(
        f"<td><div class='en'>{escape(a)}</div><div class='ev'>{escape(b)}</div><div class='s'>{escape(c)}</div></td>"
        for a, b, c in celdas) + "</tr></table>"


TABLA = [("Campañas", "campanas", _n)] + [(TITULO[k], k, fn) for k, fn in [
    ("base", _n), ("toma", _n), ("contestado", _n), ("pct_contestado", _p), ("tipificacion", _n), ("contactos", _n), ("pct_contacto_base", _p),
    ("pct_contacto_gestion", _p), ("localizacion", _n), ("cierre", _n), ("recaudo", _plata)]]


def _tabla(primera: str, grupos: list, tot: dict, etiqueta=lambda g: g["clave"]) -> str:
    cab = f"<tr><th class='l'>{escape(primera)}</th>" + "".join(f"<th>{escape(t)}</th>" for t, _, _ in TABLA) + "</tr>"
    fila = lambda g, cls="": (f"<tr class='{cls}'><td class='l'>{escape(str(etiqueta(g)))}</td>"
                              + "".join(f"<td>{escape(fn(g.get(k)))}</td>" for _, k, fn in TABLA) + "</tr>")
    return f"<table class='t'>{cab}{''.join(fila(g) for g in grupos)}{fila(dict(tot, clave='Total'), 'tot')}</table>"


def _tabla_jornada(filas: list, tot: dict) -> str:
    cols = [(TITULO[k], k, fn) for k, fn in [
        ("base", _n), ("toma", _n), ("contestado", _n), ("pct_contestado", _p), ("gestion_m", _n), ("contactos", _n), ("pct_contacto_base", _p),
        ("pct_contacto_gestion", _p), ("cierre", _n)]]
    cab = ("<tr><th class='l'>Campaña</th><th class='l'>Operación</th>"
           + "".join(f"<th>{escape(t)}</th>" for t, _, _ in cols) + "</tr>")
    trs = "".join(f"<tr><td class='l'>{escape(f['nombre'])}<div class='s'>{escape(str(f['campana']))} · "
                  f"{escape(f['tipo'] or '')}</div></td><td class='l'>{escape(f['operacion'])}</td>"
                  + "".join(f"<td>{escape(fn(f.get(k)))}</td>" for _, k, fn in cols) + "</tr>"
                  for f in sorted(filas, key=lambda f: (f["operacion"], f["nombre"])))
    tot_tr = ("<tr class='tot'><td class='l'>Total</td><td></td>"
              + "".join(f"<td>{escape(fn(tot.get(k)))}</td>" for _, k, fn in cols) + "</tr>")
    return f"<table class='t'>{cab}{trs}{tot_tr}</table>"


def asunto(r: dict, momento: str) -> str:
    corte = date.fromisoformat(r["corte"])
    if momento == "actualizada":
        return f"Bitácora de Analítica actualizada · Jornada del {corte:%d/%m} · {r['mes'].capitalize()}"
    return f"Bitácora de Analítica · {r['mes'].capitalize()} al {corte:%d/%m} · Inicio de jornada"


def html_bitacora(r: dict, momento: str) -> str:
    t = r["total"]
    titulo = ("Bitácora de Analítica actualizada" if momento == "actualizada" else "Bitácora de Analítica")
    sub = (f"Efectividad del mes: del 1 al {_fecha(r['corte'])} · generada {r['generado']}"
           + (" · incluye la jornada de hoy (BigQuery llega con ~30 min de atraso)" if momento == "actualizada" else ""))
    partes = [f"<table class='box'><tr><td><h1>{escape(titulo)} · {escape(r['mes'].capitalize())}</h1>"
              f"<div class='s'>{escape(sub)}</div><br>{_franja(t)}"
              f"<div class='s' style='margin-top:8px'>% contactados {_p(t['pct_contacto_base'])} (de los clientes) · "
              f"% contacto por llamada {_p(t['pct_contacto_gestion'])} (contactados por cada 100 llamadas)"
              "</div></td></tr></table>"]
    if momento == "actualizada" and r["jornada"]:
        partes.append(f"<table class='box'><tr><td><h2>Jornada de hoy · {escape(_fecha(r['corte']))}</h2>"
                      f"{_tabla_jornada(r['jornada'], r['total_jornada'])}</td></tr></table>")
    partes.append(f"<table class='box'><tr><td><h2>Por operación · acumulado del mes</h2>"
                  f"{_tabla('Operación', r['por_operacion'], t)}</td></tr></table>")
    return (f"<!doctype html><html><head><meta charset='utf-8'><style>{CSS}</style></head><body><div class='w'>"
            + "".join(partes)
            + "<div class='s'>Omnic · Solo campañas con nombre de Analítica subidas por el equipo de Analítica. El Excel adjunto trae la bitácora por "
              "fecha → operador → campaña.</div></div></body></html>")


def texto_bitacora(r: dict, momento: str) -> str:
    t = r["total"]
    return (f"{asunto(r, momento)}\n\nClientes {_n(t['base'])} · Marcados {_n(t['toma'])} · "
            f"Llamadas {_n(t['intentos'])}\nGestiones {_n(t['tipificacion'])} · Contactados {_n(t['contactos'])} · "
            f"Nuevos localizados {_n(t['localizacion'])}\nAcuerdos {_n(t['cierre'])} · Recaudo {_plata(t['recaudo'])}\n"
            f"% contactados {_p(t['pct_contacto_base'])} · % contacto por llamada {_p(t['pct_contacto_gestion'])}\n")


# ─── Envío ───────────────────────────────────────────────────────────────────

def leer_config(config: dict) -> dict:
    """Sección "bitacora" de config.json: activo, para, correo_prueba, hora_inicio, hora_actualizada
    (null = no se envía), hoja (enlace de la hoja de Google que se reemplaza) y correo."""
    b = dict((config or {}).get("bitacora") or {})
    b["activo"] = bool(b.get("activo"))
    b["para"] = [c.strip() for c in b.get("para") or [] if str(c).strip()]
    b["correo_prueba"] = (b.get("correo_prueba") or "").strip()
    b["hora_inicio"] = int(b.get("hora_inicio", 7))
    b["hora_actualizada"] = None if b.get("hora_actualizada", 18) is None else int(b.get("hora_actualizada", 18))
    b["hoja"] = (b.get("hoja") or "").strip()
    b["correo"] = bool(b.get("correo", not b["hoja"]))
    return b


DRIVE_SCOPE = "https://www.googleapis.com/auth/drive"


def id_archivo(enlace: str) -> str:
    """ID del enlace de Google Sheets/Drive (…/d/<id>/…) o el ID solo."""
    m = re.search(r"/d/([\w-]+)", enlace or "")
    return m.group(1) if m else (enlace or "").strip()


def publicar_hoja(enlace: str, contenido: bytes) -> str:
    """Reemplaza el contenido de la hoja de Google con el Excel (Drive convierte el .xlsx y
    conserva el ID, el enlace y a quién está compartida). Devuelve el enlace."""
    from pathlib import Path
    from google.oauth2 import service_account
    from google.auth.transport.requests import AuthorizedSession
    clave = Path(__file__).resolve().parent / "config" / "google_key.json"
    sesion = AuthorizedSession(service_account.Credentials.from_service_account_file(str(clave), scopes=[DRIVE_SCOPE]))
    fid = id_archivo(enlace)
    r = sesion.patch(f"https://www.googleapis.com/upload/drive/v3/files/{fid}",
                     params={"uploadType": "media", "supportsAllDrives": "true", "fields": "id,name,webViewLink"},
                     headers={"Content-Type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"},
                     data=contenido, timeout=180)
    if r.status_code == 404:
        raise ValueError("No se encontró la hoja: compártela como Editor con la cuenta de servicio de config/google_key.json")
    if r.status_code != 200:
        raise ValueError(f"Drive respondió {r.status_code}: {r.text[:300]}")
    return r.json().get("webViewLink") or enlace


def corte_de(momento: str, hoy: date) -> date:
    """Inicio de jornada: el mes hasta ayer (el lunes, hasta el sábado). Actualizada: hasta hoy."""
    if momento == "actualizada":
        return hoy
    ayer = hoy - timedelta(days=1)
    return ayer - timedelta(days=1) if ayer.weekday() == 6 else ayer


def correr(client, config: dict, momento: str, ahora: datetime, *, prueba: bool, corte: date = None) -> dict:
    """Arma la bitácora y la envía (prueba: solo a correo_prueba, con "(PRUEBA)")."""
    import informe_marcador as im
    cfg = leer_config(config)
    corte = corte or corte_de(momento, ahora.date())
    import aviso_campanas as av
    filas = obtener(client, corte, ahora, refrescar=True, usuarios=av.leer_config(config)["usuarios"])
    r = resumen(filas, corte, ahora)
    para = [c for c in ([cfg["correo_prueba"]] if prueba else (cfg["para"] if cfg["correo"] else [])) if c]
    hecho = {"momento": momento, "corte": r["corte"], "filas": len(filas), "campanas": r["total"]["campanas"],
             "para": para, "hoja": None, "error": None}
    excel = excel_bitacora(filas, r)
    errores = []
    if cfg["hoja"] and not prueba:   # siempre el mismo archivo: se reemplaza su contenido
        try:
            hecho["hoja"] = publicar_hoja(cfg["hoja"], excel)
        except Exception as e:
            errores.append(f"Hoja: {e}")
    if not para and not (cfg["hoja"] and not prueba):
        errores.append("No hay destinatarios: falta bitacora.hoja o bitacora.para (o bitacora.correo_prueba en la prueba)")
    if para:
        try:
            im._enviar(config.get("gmail") or {}, para, asunto(r, momento), "(PRUEBA)" if prueba else "",
                       texto_bitacora(r, momento), html_bitacora(r, momento), excel,
                       f"bitacora_analitica_{r['corte']}.xlsx")
        except Exception as e:
            errores.append(f"Correo: {e}")
    hecho["error"] = " · ".join(errores) or None
    return hecho


if __name__ == "__main__":
    import argparse
    import json
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    p = argparse.ArgumentParser(description="Bitácora de Analítica")
    p.add_argument("--corte", help="AAAA-MM-DD (por defecto hoy)")
    p.add_argument("--excel", help="guarda el Excel en esta ruta")
    p.add_argument("--html", help="guarda el correo HTML en esta ruta")
    p.add_argument("--enviar-prueba", choices=["inicio", "actualizada"], help="envía solo a bitacora.correo_prueba")
    p.add_argument("--publicar", choices=["inicio", "actualizada"], help="como el job: hoja de Google y/o correo")
    a = p.parse_args()
    import pytz
    from conexion_bigquery import get_bigquery_client
    ahora = datetime.now(pytz.timezone(TZ)).replace(tzinfo=None)
    config = json.loads((Path(__file__).resolve().parent / "config.json").read_text(encoding="utf-8"))
    cliente = get_bigquery_client()
    corte = datetime.strptime(a.corte, "%Y-%m-%d").date() if a.corte else None
    if a.publicar:
        print(json.dumps(correr(cliente, config, a.publicar, ahora, prueba=False, corte=corte),
                         ensure_ascii=False, indent=1))
        sys.exit(0)
    if a.enviar_prueba:
        print(json.dumps(correr(cliente, config, a.enviar_prueba, ahora, prueba=True, corte=corte),
                         ensure_ascii=False, indent=1))
        sys.exit(0)
    corte = corte or ahora.date()
    import aviso_campanas as av
    filas = obtener(cliente, corte, ahora, usuarios=av.leer_config(config)["usuarios"])
    r = resumen(filas, corte, ahora)
    for g in r["por_operacion"] + [dict(r["total"], clave="Total")]:
        print(f"{g['clave']:<14} {g['campanas']:>4} camp · base {_n(g['base']):>8} · contactos {_n(g['contactos']):>6} "
              f"({_p(g['pct_contacto_base'])}) · cierre {_n(g['cierre']):>4} · recaudo {_plata(g['recaudo'])}")
    if a.excel:
        Path(a.excel).write_bytes(excel_bitacora(filas, r))
    if a.html:
        Path(a.html).write_text(html_bitacora(r, "actualizada"), encoding="utf-8")
