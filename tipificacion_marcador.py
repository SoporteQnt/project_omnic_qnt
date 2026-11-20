"""Tipificación de una campaña del marcador (bcrodriguez 20/11/2026).

Lo usan En vivo (botón «Tipificación» de cada campaña, el día que se califica) y la ventana de
la campaña del Marcador › Tablero (el periodo del filtro), con GET /api/ivr/tipificacion.

1. Resultados del marcador: cada `resultado` de Campanas_Marcador de la campaña con sus
   registros (filas sin repetir) y clientes (Info 1). Campanas_Marcador repite filas enteras
   (dashboard_marcador.MARCADOR_SIN_REPETIDOS): sin el DISTINCT la 178572 del 18/11 daba 119
   filas «Contesto Agente» para 113 llamadas.
2. Tipificación de los que pasaron a asesor ("Predictivo - Contesto Agente"): a cada llamada
   le toca la PRIMERA gestión del cliente en MySql.qnt_GestionOportunidad desde 2 min antes del
   inicio de la llamada hasta la siguiente llamada con asesor del mismo cliente ese día (o el
   fin del día). Sin gestión en esa ventana = «Sin tipificar».
   No la última gestión de la vida del cliente (la primera consulta del área): en la 178572
   del 18/11, de 113 clientes 31 no tenían gestión ese día y salían con una de junio a
   noviembre, y 4 con la del 19/11. Medido el 18/11 en todas las campañas (12.325 llamadas
   con asesor): la gestión queda entre el inicio de la llamada y ~3 min después de colgar.
   Hora de la llamada = FechaMod (inicio): Fecha_Llamada es el fin y viene vacía en el 36 %
   (con Tiempo_Hablado también vacío), así que el tiempo hablado promedio es solo de las
   llamadas que lo traen y se dice cuántas no.
   Las llamadas sin cliente (Info 1 vacío o SENUELO) no se pueden tipificar: van aparte.

qnt_GestionOportunidad no tiene partición: cada lectura escanea ~1,1–1,5 GB sin importar las
fechas. Por eso no se recalcula solo: se pide al abrir la ventana y se guarda 5 min (hoy) o
1 h (días cerrados) con contacto._guardado.

3. Los clientes de una tipificación (bcrodriguez 20/11/2026: «hacer un flujo para ciertas
   tipificaciones enviarlas por predictivo a una campaña»): sql_clientes arma UNA consulta
   con los valores escritos (sin parámetros) que sirve igual para el Excel, para copiarla y
   para Marcador › Enviar («Cargar en un Predictivo» abre Enviar con ella). Una fila por
   cliente (su última llamada con asesor del periodo) con Contacto__c, tel1 y tel2 = los
   teléfonos del registro en el marcador sin tutela (Tablas_Reporteria.Telefonos_Tutela) ni
   lista negra (Temporal.Omnic_Telefonos_Estado); el cliente sin ninguno permitido sale de la
   consulta (en el Excel se cuenta en Resumen). El Excel además pasa la lista de tutelas de los
   cargues (wolkvox_filtros) por el archivo final: nunca se entrega un teléfono bloqueado.

Sin Flask ni base local: el cliente de BigQuery llega como parámetro.
"""

import io
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime

import pytz
from google.cloud import bigquery

import contacto as ct
import dashboard_marcador as dm
import wolkvox_filtros as wf

TABLA_GESTIONES = f"{dm.PROJECT_ID}.MySql.qnt_GestionOportunidad"
TABLA_TUTELAS = f"{dm.PROJECT_ID}.Tablas_Reporteria.Telefonos_Tutela"
TABLA_TELEFONOS_ESTADO = f"{dm.PROJECT_ID}.Temporal.Omnic_Telefonos_Estado"
MAX_DIAS = 93          # como el Resultado de negocio del marcador (3 meses)
CACHE_HOY = 300        # periodo que incluye hoy: la gestión llega casi en vivo (MERGE cada 5–10 min)
CACHE_CERRADO = 3600
TOLERANCIA_MIN = 2     # la gestión puede quedar con reloj unos segundos antes del inicio de la llamada
SIN_TIPIFICAR = "Sin tipificar"
VACIO = "(vacío)"

SQL_RESULTADOS = f"""
SELECT IFNULL(resultado, '(sin resultado)') AS resultado, ANY_VALUE(categoria) AS categoria,
       COUNT(*) AS registros, COUNT(DISTINCT NULLIF(TRIM(Info1), '')) AS clientes,
       COUNTIF(IFNULL(TRIM(Info1), '') IN ('', 'SENUELO')) AS sin_cliente
FROM (SELECT *, {dm._CATEGORIA_SQL} AS categoria FROM {dm.MARCADOR_SIN_REPETIDOS} WHERE CodCampanna = @campana)
GROUP BY 1
ORDER BY registros DESC"""

SQL_TIPIFICACION = f"""
WITH llam AS (
  SELECT ROW_NUMBER() OVER () AS id, cli, dia, t, seg,
         COALESCE(IF(siguiente > t, siguiente, NULL), DATETIME(DATE_ADD(dia, INTERVAL 1 DAY))) AS fin
  FROM (
    SELECT TRIM(Info1) AS cli, Fecha AS dia, SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod) AS t,
           SAFE_CAST(Tiempo_Hablado AS INT64) AS seg,
           LEAD(SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod))
             OVER (PARTITION BY TRIM(Info1), Fecha ORDER BY SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod)) AS siguiente
    FROM {dm.MARCADOR_SIN_REPETIDOS}
    WHERE CodCampanna = @campana AND resultado = @transferido
      AND IFNULL(TRIM(Info1), '') NOT IN ('', 'SENUELO')
      AND SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod) IS NOT NULL)),
-- ges_fechaGestion ya está en hora Colombia (agentes.py), igual que FechaMod.
g AS (
  SELECT ID_ContactoSalesforce AS cli, ges_fechaGestion AS f,
         ges_resultadoPrincipal AS res, ges_estadoContacto AS est
  FROM `{TABLA_GESTIONES}`
  WHERE ges_fechaGestion >= DATETIME_SUB(DATETIME(@desde), INTERVAL {TOLERANCIA_MIN} MINUTE)
    AND ges_fechaGestion < DATETIME(DATE_ADD(@hasta, INTERVAL 1 DAY))
    AND ID_ContactoSalesforce IN (SELECT cli FROM llam)),
tip AS (
  SELECT l.id, ANY_VALUE(l.cli) AS cli, ANY_VALUE(l.seg) AS seg,
         ARRAY_AGG(IF(g.f IS NULL, NULL, STRUCT(g.res AS res, g.est AS est)) IGNORE NULLS ORDER BY g.f LIMIT 1)[SAFE_OFFSET(0)] AS gestion
  FROM llam l
  LEFT JOIN g ON g.cli = l.cli AND g.f >= DATETIME_SUB(l.t, INTERVAL {TOLERANCIA_MIN} MINUTE) AND g.f < l.fin
  GROUP BY l.id)
SELECT 'fila' AS nivel, gestion IS NOT NULL AS tipificada, gestion.res AS resultado, gestion.est AS estado,
       COUNT(*) AS llamadas, COUNT(DISTINCT cli) AS clientes,
       COUNTIF(seg IS NOT NULL) AS con_tiempo, IFNULL(SUM(seg), 0) AS segundos
FROM tip GROUP BY 2, 3, 4
UNION ALL
SELECT 'total', NULL, NULL, NULL, COUNT(*), COUNT(DISTINCT cli), COUNTIF(seg IS NOT NULL), IFNULL(SUM(seg), 0)
FROM tip"""


def _promedio(segundos, con_tiempo):
    return round(segundos / con_tiempo) if con_tiempo else None


def _pct(parte, total):
    return round(100.0 * parte / total, 1) if total else None


def armar(resultados, tipificacion) -> dict:
    """Respuesta de la ventana con las filas de SQL_RESULTADOS y SQL_TIPIFICACION (dicts).

    Puro: se puede probar con listas a mano."""
    total_registros = sum(int(r["registros"] or 0) for r in resultados)
    filas_res = [{"resultado": r["resultado"], "categoria": r["categoria"] or "otro",
                  "registros": int(r["registros"] or 0), "clientes": int(r["clientes"] or 0),
                  "pct": _pct(int(r["registros"] or 0), total_registros)} for r in resultados]
    transferidas = next((r for r in resultados if r["resultado"] == dm.RESULTADO_TRANSFERIDO), None)

    total = next((t for t in tipificacion if t["nivel"] == "total"), None) or {}
    llamadas = int(total.get("llamadas") or 0)
    filas, sin = [], None
    for t in tipificacion:
        if t["nivel"] != "fila":
            continue
        fila = {"resultado": (t["resultado"] or VACIO) if t["tipificada"] else SIN_TIPIFICAR,
                "estado": (t["estado"] or VACIO) if t["tipificada"] else "",
                "tipificada": bool(t["tipificada"]),
                "llamadas": int(t["llamadas"] or 0), "clientes": int(t["clientes"] or 0),
                "con_tiempo": int(t["con_tiempo"] or 0), "segundos": int(t["segundos"] or 0)}
        fila["promedio_seg"] = _promedio(fila["segundos"], fila["con_tiempo"])
        fila["pct"] = _pct(fila["llamadas"], llamadas)
        if fila["tipificada"]:
            filas.append(fila)
        else:
            sin = fila
    # Mayor primero; «Sin tipificar» siempre al final para que no tape las tipificaciones.
    filas.sort(key=lambda f: (-f["llamadas"], -f["clientes"], f["resultado"], f["estado"]))
    if sin:
        filas.append(sin)
    sin_llamadas = sin["llamadas"] if sin else 0
    segundos, con_tiempo = int(total.get("segundos") or 0), int(total.get("con_tiempo") or 0)
    return {
        "resultados": filas_res,
        "total_registros": total_registros,
        "asesor": {
            "llamadas": llamadas, "clientes": int(total.get("clientes") or 0),
            "tipificadas": llamadas - sin_llamadas, "sin_tipificar": sin_llamadas,
            "pct_sin_tipificar": _pct(sin_llamadas, llamadas),
            "sin_cliente": int(transferidas["sin_cliente"] or 0) if transferidas else 0,
            "con_tiempo": con_tiempo, "segundos": segundos, "promedio_seg": _promedio(segundos, con_tiempo),
        },
        "tipificaciones": filas,
    }


def _leer(client, sql, params):
    job = client.query(sql, job_config=bigquery.QueryJobConfig(query_parameters=params))
    return [dict(r) for r in job.result()]


def obtener_tipificacion(client, campana: str, desde: date, hasta: date, hoy: date,
                         refrescar: bool = False) -> dict:
    """Resultados y tipificación de una campaña entre desde y hasta (incluidos)."""
    params = [
        bigquery.ScalarQueryParameter("campana", "STRING", campana),
        bigquery.ScalarQueryParameter("desde", "DATE", desde),
        bigquery.ScalarQueryParameter("hasta", "DATE", hasta),
        bigquery.ArrayQueryParameter("contestado", "STRING", dm.RESULTADOS_CONTESTADO),
        bigquery.ScalarQueryParameter("transferido", "STRING", dm.RESULTADO_TRANSFERIDO),
    ]

    def calcular():
        with ThreadPoolExecutor(max_workers=2) as ex:
            f_res = ex.submit(_leer, client, SQL_RESULTADOS, params)
            f_tip = ex.submit(_leer, client, SQL_TIPIFICACION, params)
            datos = armar(f_res.result(), f_tip.result())
        datos["leido"] = datetime.now(pytz.timezone(ct.TZ)).strftime("%H:%M")
        return datos

    ttl = CACHE_HOY if hasta >= hoy else CACHE_CERRADO
    datos = ct._guardado(("tipificacion_marcador", campana, desde, hasta), ttl, calcular, refrescar=refrescar)
    return {"campana": campana, "desde": desde.isoformat(), "hasta": hasta.isoformat(), **datos}


# ---------------------------------------------------------------------------
# Clientes de una tipificación: Excel, consulta y «Cargar en un Predictivo»
# ---------------------------------------------------------------------------

def _literal(texto) -> str:
    """Texto como literal de BigQuery: la consulta se copia a Marcador › Enviar, sin parámetros."""
    return "'" + str(texto).replace("\\", "\\\\").replace("'", "\\'").replace("\n", " ").replace("\r", " ") + "'"


def _periodo(desde: date, hasta: date) -> str:
    return desde.strftime("%d/%m/%Y") if desde == hasta else f"{desde.strftime('%d/%m/%Y')} al {hasta.strftime('%d/%m/%Y')}"


def nombre_tipificacion(resultado: str, estado: str, sin_tipificar: bool) -> str:
    return SIN_TIPIFICAR if sin_tipificar else f"{resultado} / {estado}"


def sql_clientes(campana: str, desde: date, hasta: date, resultado: str = "", estado: str = "",
                 sin_tipificar: bool = False, solo_con_telefono: bool = True) -> str:
    """Consulta (con los valores escritos) de los clientes de la campaña que pasaron a asesor y
    quedaron con esa tipificación. campana ya validada (solo números) por quien llama."""
    if not str(campana).isdigit():
        raise ValueError("El ID de la campaña debe ser solo números.")
    d, h = desde.isoformat(), hasta.isoformat()
    vacio = _literal(VACIO)
    filtro = ("gestion IS NULL" if sin_tipificar else
              f"gestion IS NOT NULL AND IFNULL(gestion.res, {vacio}) = {_literal(resultado)}"
              f" AND IFNULL(gestion.est, {vacio}) = {_literal(estado)}")
    fecha_mod = "SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod)"
    tel = "RIGHT(REGEXP_REPLACE(IFNULL({}, ''), r'\\D', ''), 10)"
    titulo = nombre_tipificacion(resultado, estado, sin_tipificar).replace("\n", " ")
    return f"""-- Omnic › Tipificación: clientes de la campaña {campana} ({_periodo(desde, hasta)}) que pasaron a asesor
-- ("{dm.RESULTADO_TRANSFERIDO}") y quedaron con: {titulo}
-- (la primera gestión del cliente después de la llamada, ese mismo día). Una fila por cliente (su
-- última llamada con asesor del periodo). tel1/tel2 = teléfonos del registro en el marcador, sin
-- tutela ni lista negra{'; el cliente sin ninguno permitido no sale' if solo_con_telefono else ''}.
WITH llam AS (
  SELECT ROW_NUMBER() OVER () AS id, cli, dia, t, seg, tel_a, tel_b,
         COALESCE(IF(siguiente > t, siguiente, NULL), DATETIME(DATE_ADD(dia, INTERVAL 1 DAY))) AS fin
  FROM (
    SELECT TRIM(Info1) AS cli, Fecha AS dia, {fecha_mod} AS t, SAFE_CAST(Tiempo_Hablado AS INT64) AS seg,
           {tel.format('Telefono1')} AS tel_a, {tel.format('Telefono2')} AS tel_b,
           LEAD({fecha_mod}) OVER (PARTITION BY TRIM(Info1), Fecha ORDER BY {fecha_mod}) AS siguiente
    FROM (SELECT DISTINCT * FROM `{dm.TABLA_MARCADOR}` WHERE Fecha BETWEEN DATE '{d}' AND DATE '{h}')
    WHERE CodCampanna = '{campana}' AND resultado = {_literal(dm.RESULTADO_TRANSFERIDO)}
      AND IFNULL(TRIM(Info1), '') NOT IN ('', 'SENUELO') AND {fecha_mod} IS NOT NULL)),
g AS (
  SELECT ID_ContactoSalesforce AS cli, ges_fechaGestion AS f, ges_resultadoPrincipal AS res, ges_estadoContacto AS est
  FROM `{TABLA_GESTIONES}`
  WHERE ges_fechaGestion >= DATETIME_SUB(DATETIME '{d} 00:00:00', INTERVAL {TOLERANCIA_MIN} MINUTE)
    AND ges_fechaGestion < DATETIME(DATE_ADD(DATE '{h}', INTERVAL 1 DAY))
    AND ID_ContactoSalesforce IN (SELECT cli FROM llam)),
tip AS (
  SELECT l.id, ANY_VALUE(l.cli) AS cli, ANY_VALUE(l.t) AS t, ANY_VALUE(l.seg) AS seg,
         ANY_VALUE(l.tel_a) AS tel_a, ANY_VALUE(l.tel_b) AS tel_b,
         ARRAY_AGG(IF(g.f IS NULL, NULL, STRUCT(g.res AS res, g.est AS est)) IGNORE NULLS ORDER BY g.f LIMIT 1)[SAFE_OFFSET(0)] AS gestion
  FROM llam l
  LEFT JOIN g ON g.cli = l.cli AND g.f >= DATETIME_SUB(l.t, INTERVAL {TOLERANCIA_MIN} MINUTE) AND g.f < l.fin
  GROUP BY l.id),
elegidos AS (
  SELECT * FROM tip WHERE {filtro}
  QUALIFY ROW_NUMBER() OVER (PARTITION BY cli ORDER BY t DESC) = 1),
prohibidos AS (
  SELECT tel FROM (
    SELECT {tel.format('Telefono')} AS tel FROM `{TABLA_TUTELAS}`
    UNION DISTINCT
    SELECT {tel.format('telefono')} FROM `{TABLA_TELEFONOS_ESTADO}` WHERE lista_negra)
  WHERE tel IS NOT NULL AND tel != ''),
tel_filas AS (
  SELECT e.cli, x AS tel, o
  FROM elegidos e, UNNEST([e.tel_a, e.tel_b]) AS x WITH OFFSET o
  WHERE LENGTH(x) = 10 AND NOT (o = 1 AND x = e.tel_a)),
permitidos AS (
  SELECT tf.cli, ARRAY_AGG(tf.tel ORDER BY tf.o) AS tels
  FROM tel_filas tf LEFT JOIN prohibidos p ON p.tel = tf.tel
  WHERE p.tel IS NULL
  GROUP BY tf.cli)
SELECT e.cli AS Contacto__c, p.tels[SAFE_OFFSET(0)] AS tel1, p.tels[SAFE_OFFSET(1)] AS tel2,
       IFNULL(e.gestion.res, {_literal(SIN_TIPIFICAR)}) AS tipificacion, e.gestion.est AS estado_contacto,
       '{campana}' AS campana_origen, FORMAT_DATETIME('%Y-%m-%d %H:%M', e.t) AS llamada, e.seg AS tiempo_hablado_seg
FROM elegidos e LEFT JOIN permitidos p ON p.cli = e.cli{chr(10) + 'WHERE p.tels IS NOT NULL' if solo_con_telefono else ''}
ORDER BY llamada"""


def nombre_campana_sugerido(campana: str, resultado: str, estado: str, sin_tipificar: bool, hasta: date) -> str:
    """Nombre para la campaña nueva en Enviar (sin el prefijo del tipo, que pone el formulario)."""
    tip = SIN_TIPIFICAR.upper() if sin_tipificar else (resultado or VACIO).upper()
    meses = ["ENE", "FEB", "MAR", "ABR", "MAY", "JUN", "JUL", "AGO", "SEP", "OCT", "NOV", "DIC"]
    return f"TIPIFICACION {tip} DE {campana} - {hasta.day} {meses[hasta.month - 1]}"[:90]


def leer_clientes(client, campana: str, desde: date, hasta: date, resultado: str, estado: str,
                  sin_tipificar: bool) -> dict:
    """Clientes de la tipificación para el Excel: la misma consulta sin quitar a los que no tienen
    teléfono permitido (se cuentan aparte) y, al final, la lista de tutelas de los cargues sobre
    cada teléfono del archivo (ErrorTutelas si no se puede leer: no se entrega el Excel)."""
    filas = _leer(client, sql_clientes(campana, desde, hasta, resultado, estado, sin_tipificar,
                                       solo_con_telefono=False), [])
    bloqueados = wf.cargar_blacklist_tutelas(client)
    quitados = 0
    con_tel = []
    for f in filas:
        tels = []
        for k in ("tel1", "tel2"):
            if f.get(k) and wf.telefono_bloqueado(f[k], bloqueados):
                quitados += 1
            elif f.get(k):
                tels.append(f[k])
        f["tel1"], f["tel2"] = (tels + [None, None])[:2]
        if f["tel1"]:
            con_tel.append(f)
    # Revisión final del archivo: 0 teléfonos con tutela (si no, no se entrega).
    if any(wf.telefono_bloqueado(f[k], bloqueados) for f in con_tel for k in ("tel1", "tel2") if f[k]):
        raise RuntimeError("El archivo quedó con un teléfono con tutela: no se entrega. Avisa a Analítica.")
    return {"filas": con_tel, "sin_telefono": len(filas) - len(con_tel), "quitados_revision": quitados}


def excel_clientes(datos: dict, campana: str, desde: date, hasta: date, resultado: str, estado: str,
                   sin_tipificar: bool) -> bytes:
    """Excel con la hoja Clientes (lista para Marcador › Enviar: Contacto__c, tel1, tel2) y Resumen."""
    import pandas as pd
    columnas = ["Contacto__c", "tel1", "tel2", "tipificacion", "estado_contacto", "campana_origen",
                "llamada", "tiempo_hablado_seg"]
    clientes = pd.DataFrame(datos["filas"], columns=columnas)
    resumen = pd.DataFrame([
        ("Campaña", campana), ("Periodo", _periodo(desde, hasta)),
        ("Tipificación", nombre_tipificacion(resultado, estado, sin_tipificar)),
        ("Clientes en el archivo", len(clientes)),
        ("Sin teléfono permitido (tutela o lista negra): fuera del archivo", datos["sin_telefono"]),
        ("", ""),
        ("Regla", "Clientes que pasaron a asesor (\"Predictivo - Contesto Agente\") y cuya primera gestión después de "
                  "la llamada, ese mismo día, fue esta tipificación. Una fila por cliente (su última llamada con asesor)."),
        ("Teléfonos", "tel1 y tel2 = los del registro en el marcador, sin tutela ni lista negra."),
        ("Para cargarlo", "Marcador › Enviar › Excel: Telefono 1 = tel1, Telefono 2 = tel2 (Contacto__c va solo a Info 1)."),
    ], columns=["Dato", "Valor"])
    bio = io.BytesIO()
    with pd.ExcelWriter(bio, engine="openpyxl") as writer:
        clientes.to_excel(writer, sheet_name="Clientes", index=False)
        resumen.to_excel(writer, sheet_name="Resumen", index=False)
        for nombre, ancho in (("Clientes", {"A": 22, "B": 13, "C": 13, "D": 28, "E": 24, "F": 15, "G": 17, "H": 18}),
                              ("Resumen", {"A": 58, "B": 110})):
            hoja = writer.sheets[nombre]
            for col, w in ancho.items():
                hoja.column_dimensions[col].width = w
            hoja.freeze_panes = "A2"
    return bio.getvalue()
