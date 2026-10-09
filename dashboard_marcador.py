"""
dashboard_marcador.py — Dashboard de campañas del marcador (EstaQ).

Lee SalesForce.Campanas_Marcador: una fila por registro de la base en una
campaña (CodCampanna), con su resultado final y cuántas veces se marcó
(conteo_llamadas). TotalBase y Pendientes son de la campaña completa: en
algunas campañas los registros pendientes no vienen como filas, por eso el
avance se calcula con TotalBase - Pendientes.

Clasificación de resultados:
  - contestado: alguien atendió (agente, audio, cola, opción, WhatsApp)
  - maquina:    máquina contestadora / buzón
  - no_contesta: marcado sin respuesta, ocupado o por remarcar
  - desconectado: número desconectado
  - pendiente:  sin marcar todavía (No Marcado, Pendiente Marcar Telefono N)
Positivos IVR = "Efectiva Audio 1" y "Contestada sin Procesar" (la regla de IVR de
ivr_positivos.py; los del Predictivo, "Predictivo - Contesto Agente", van en atendidas_agente).

Sin Flask ni base local: el cliente de BigQuery llega como parámetro.
"""

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from google.cloud import bigquery

PROJECT_ID = "capable-arbor-209819"
TABLA_MARCADOR = f"{PROJECT_ID}.SalesForce.Campanas_Marcador"

TIPOS = ["Audio", "ColaOpcion", "Predictivo"]
CATEGORIAS = ["contestado", "maquina", "no_contesta", "desconectado", "pendiente", "otro"]

RESULTADOS_CONTESTADO = ["Predictivo - Contesto Agente", "Efectiva Audio 1", "Contestada sin Procesar",
                         "Ingreso Cola", "Cola Opcion (Marco 1)", "Envia WhatsApp"]
RESULTADOS_POSITIVO_IVR = ["Efectiva Audio 1", "Contestada sin Procesar"]

# Campañas con menos registros marcados no entran al ranking de "mejor base".
MIN_MARCADOS_RANKING = 100

CACHE_SEGUNDOS = 300
_cache = {}

_CATEGORIA_SQL = """
  CASE
    WHEN resultado IN UNNEST(@contestado) THEN 'contestado'
    WHEN resultado = 'Maquina Contestadora' THEN 'maquina'
    WHEN resultado IN ('Marcado, no contestado', 'Ocupado', 'Remarcar') THEN 'no_contesta'
    WHEN resultado = 'Desconectado' THEN 'desconectado'
    WHEN resultado = 'No Marcado' OR STARTS_WITH(IFNULL(resultado, ''), 'Pendiente Marcar') THEN 'pendiente'
    ELSE 'otro'
  END"""

_FILTRO = """Fecha BETWEEN @desde AND @hasta AND (@tipo = '' OR Tipo = @tipo)"""

_CONTEOS = """
  COUNTIF(categoria != 'pendiente') AS marcados,
  COUNTIF(categoria = 'contestado') AS contestados,
  COUNTIF(categoria = 'maquina') AS maquina,
  COUNTIF(categoria = 'no_contesta') AS no_contesta,
  COUNTIF(categoria = 'desconectado') AS desconectado"""


def _base(columnas=""):
    """Subconsulta con la categoría de cada fila (y columnas extra)."""
    return f"""
      SELECT *, {_CATEGORIA_SQL} AS categoria {columnas}
      FROM `{TABLA_MARCADOR}`
      WHERE {_FILTRO}"""


CONSULTAS = {
    "campanas": f"""
      SELECT
        CodCampanna AS campana_id,
        TRIM(REGEXP_REPLACE(ANY_VALUE(Nombre), r'\\s+', ' ')) AS nombre,
        ANY_VALUE(Tipo) AS tipo,
        MIN(Fecha) AS fecha,
        MAX(SAFE_CAST(TotalBase AS INT64)) AS base,
        MAX(SAFE_CAST(Pendientes AS INT64)) AS pendientes,
        COUNT(*) AS filas,
        {_CONTEOS},
        COUNTIF(resultado IN UNNEST(@positivo_ivr)) AS positivos_ivr,
        SUM(IFNULL(SAFE_CAST(conteo_llamadas AS INT64), 0)) AS llamadas,
        SUM(IFNULL(SAFE_CAST(Tiempo_Hablado AS INT64), 0)) AS segundos_hablados,
        COUNTIF(Agente IS NOT NULL) AS atendidas_agente
      FROM ({_base()})
      GROUP BY CodCampanna""",
    "dias": f"""
      SELECT Fecha AS fecha, {_CONTEOS}, COUNT(DISTINCT CodCampanna) AS campanas
      FROM ({_base()})
      GROUP BY Fecha ORDER BY Fecha""",
    "resultados": f"""
      SELECT IFNULL(resultado, '(sin resultado)') AS resultado, ANY_VALUE(categoria) AS categoria, COUNT(*) AS registros
      FROM ({_base()})
      GROUP BY 1 ORDER BY registros DESC""",
    "horas": f"""
      SELECT hora, {_CONTEOS}
      FROM ({_base(", EXTRACT(HOUR FROM SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod)) AS hora")})
      WHERE hora IS NOT NULL
      GROUP BY hora ORDER BY hora""",
    "intentos": f"""
      SELECT LEAST(IFNULL(SAFE_CAST(conteo_llamadas AS INT64), 0), 10) AS intentos, {_CONTEOS}
      FROM ({_base()})
      GROUP BY intentos ORDER BY intentos""",
    "agentes": f"""
      SELECT Agente AS agente, ANY_VALUE(user) AS usuario, COUNT(*) AS atendidas,
        AVG(SAFE_CAST(Tiempo_Hablado AS INT64)) AS segundos_promedio,
        SUM(IFNULL(SAFE_CAST(Tiempo_Hablado AS INT64), 0)) AS segundos_total,
        COUNTIF(Cuelgue = 'Cliente') AS cuelga_cliente,
        COUNT(DISTINCT CodCampanna) AS campanas
      FROM `{TABLA_MARCADOR}`
      WHERE {_FILTRO} AND Agente IS NOT NULL
      GROUP BY Agente ORDER BY atendidas DESC LIMIT 25""",
}


def _pct(parte, total):
    return round(100.0 * parte / total, 1) if total else 0.0


def _con_porcentajes(fila):
    """Agrega % contactabilidad, máquina, no contesta y desconectado sobre lo marcado."""
    marcados = fila.get("marcados") or 0
    fila["pct_contacto"] = _pct(fila.get("contestados") or 0, marcados)
    fila["pct_maquina"] = _pct(fila.get("maquina") or 0, marcados)
    fila["pct_no_contesta"] = _pct(fila.get("no_contesta") or 0, marcados)
    fila["pct_desconectado"] = _pct(fila.get("desconectado") or 0, marcados)
    return fila


def _serializar(valor):
    if isinstance(valor, date):
        return valor.isoformat()
    if isinstance(valor, float):
        return round(valor, 1)
    return valor


def _ejecutar(client, sql, params):
    job = client.query(sql, job_config=bigquery.QueryJobConfig(query_parameters=params))
    return [{k: _serializar(v) for k, v in fila.items()} for fila in job.result()]


def armar_resumen(campanas):
    """Totales generales y por tipo a partir de las filas por campaña (sin BigQuery)."""
    def sumar(filas):
        total = {k: sum(f.get(k) or 0 for f in filas) for k in
                 ("filas", "marcados", "contestados", "maquina", "no_contesta", "desconectado",
                  "positivos_ivr", "llamadas", "segundos_hablados", "atendidas_agente")}
        total["campanas"] = len(filas)
        # Base y pendientes por campaña (TotalBase/Pendientes); si faltan, las filas de la tabla.
        total["base"] = sum((f.get("base") or f.get("filas") or 0) for f in filas)
        total["pendientes"] = sum((f.get("pendientes") or 0) for f in filas)
        total["avance"] = _pct(total["base"] - total["pendientes"], total["base"])
        total["llamadas_por_registro"] = round(total["llamadas"] / total["marcados"], 2) if total["marcados"] else 0
        total["segundos_promedio"] = (round(total["segundos_hablados"] / total["atendidas_agente"])
                                      if total["atendidas_agente"] else 0)
        return _con_porcentajes(total)

    por_tipo = {t: sumar([c for c in campanas if c.get("tipo") == t]) for t in TIPOS}
    return sumar(campanas), {t: v for t, v in por_tipo.items() if v["campanas"]}


def obtener_dashboard(client, desde: date, hasta: date, tipo: str = "") -> dict:
    """Datos del dashboard para el rango de fechas (y tipo de campaña, opcional)."""
    tipo = tipo if tipo in TIPOS else ""
    clave = (desde.isoformat(), hasta.isoformat(), tipo)
    guardado = _cache.get(clave)
    if guardado and time.time() - guardado[0] < CACHE_SEGUNDOS:
        return guardado[1]

    params = [
        bigquery.ScalarQueryParameter("desde", "DATE", desde),
        bigquery.ScalarQueryParameter("hasta", "DATE", hasta),
        bigquery.ScalarQueryParameter("tipo", "STRING", tipo),
        bigquery.ArrayQueryParameter("contestado", "STRING", RESULTADOS_CONTESTADO),
        bigquery.ArrayQueryParameter("positivo_ivr", "STRING", RESULTADOS_POSITIVO_IVR),
    ]
    with ThreadPoolExecutor(max_workers=len(CONSULTAS)) as pool:
        futuros = {nombre: pool.submit(_ejecutar, client, sql, params) for nombre, sql in CONSULTAS.items()}
        datos = {nombre: futuro.result() for nombre, futuro in futuros.items()}

    campanas = [_con_porcentajes(c) for c in datos["campanas"]]
    for c in campanas:
        base = c.get("base") or c.get("filas") or 0
        c["avance"] = _pct(base - (c.get("pendientes") or 0), base)
        c["llamadas_por_registro"] = round(c["llamadas"] / c["marcados"], 2) if c["marcados"] else 0
    campanas.sort(key=lambda c: (c.get("fecha") or "", c["marcados"]), reverse=True)
    total, por_tipo = armar_resumen(campanas)
    ranking = sorted([c for c in campanas if c["marcados"] >= MIN_MARCADOS_RANKING],
                     key=lambda c: c["pct_contacto"], reverse=True)

    for agente in datos["agentes"]:
        agente["pct_cuelga_cliente"] = _pct(agente["cuelga_cliente"], agente["atendidas"])
        agente["segundos_promedio"] = round(agente["segundos_promedio"] or 0)

    resultado = {
        "desde": desde.isoformat(),
        "hasta": hasta.isoformat(),
        "tipo": tipo,
        "total": total,
        "por_tipo": por_tipo,
        "dias": [_con_porcentajes(d) for d in datos["dias"]],
        "resultados": datos["resultados"],
        "horas": [_con_porcentajes(h) for h in datos["horas"]],
        "intentos": [_con_porcentajes(i) for i in datos["intentos"]],
        "agentes": datos["agentes"],
        "campanas": campanas,
        "mejores": ranking[:10],
        "peores": list(reversed(ranking[-10:])) if len(ranking) > 10 else [],
        "min_marcados_ranking": MIN_MARCADOS_RANKING,
        "generado": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    _cache[clave] = (time.time(), resultado)
    return resultado
