"""Recuperados de un flujo (tarjeta «Recuperados» de /flujos, bcrodriguez 11/12/2026).

Recuperado = cliente que empezó el mes PERDIDO y volvió a tener contacto efectivo
después de que el flujo lo marcó:

  - Perdido al inicio del mes: localizado_historico = 'PERDIDO' en la foto de cierre del
    mes anterior (Tablas_Mensuales.Campanas_intradia_AAAA_MM; octubre 2026 =
    _2026_10_BkOct31). La tabla de noviembre se cortó el 30/11 a las 13:59: se quitan los
    que tuvieron contacto efectivo el último día del mes anterior (ya no eran perdidos).
  - Marcado por el flujo: tiene una fila en SalesForce.Campanas_Marcador en alguna campaña
    del flujo, sin contar «No Marcado» ni «Pendiente Marcar…» (como el Tablero).
  - Contacto efectivo: Temporal.Contacto_Foto_Diaria (días cerrados) y, hoy, el intradía
    (DATE(Fecha_Ultimo_contacto) = hoy: hora Colombia marcada UTC).
  - Cuenta si el primer contacto efectivo del mes es el mismo día o después de la primera
    marcación del flujo en ese mes. Quien ya había vuelto antes no entra ni en los marcados.

Por operación (informe_marcador.operacion sobre el Operado_Por__c de la foto de cierre).

Meta: la línea base de las tareas de perdidos (campañas con «PERD» en el nombre) sobre los
perdidos RECIENTES (último contacto en 2026), noviembre + 1–10 de diciembre de 2026: cuántos
recuperados trajeron por día hábil (lunes a sábado sin festivos). La meta del flujo es esa
cifra por los días hábiles que lleva corriendo en el periodo medido: si el flujo trae más,
funciona. Detalle y cifras en docs/flujos.md.

Sin Flask: el cliente de BigQuery llega como parámetro.
"""

import re
from datetime import date, timedelta

from google.cloud import bigquery

import contacto as ct
import informe_marcador as im

P = "capable-arbor-209819"
OPERACIONES = list(im.OPERACIONES)
MAX_CAMPANAS = 300
MAX_MESES = 3
TTL_HOY = 600        # periodos que incluyen hoy
TTL_CERRADO = 6 * 3600

# Foto de cierre real de un mes cuando la tabla con su nombre no lo es (memoria del equipo:
# Campanas_intradia_2026_10 ya trae contactos de noviembre).
CIERRE_REAL = {"2026-10": "Campanas_intradia_2026_10_BkOct31"}

# Recuperados por día hábil que trajeron las tareas de perdidos sobre los perdidos recientes
# (nov 2026: 149 en 23 días hábiles; 1–10 dic 2026: 121 en 8). Suma 270 / 31 = 8,7 al día.
META_DIA = {
    "DIGITAL": 0.3,        # 0 en nov (sin tareas de perdidos) + 10 en dic
    "SATELITES": 3.5,      # 64 + 45
    "MANTENIMIENTO": 1.0,  # 25 + 7
    "RBK": 2.8,            # 43 + 43
    "JURIDICO": 1.0,       # 17 + 14
    "RECAUDO": 0.1,        # 0 + 2
    "OTROS": 0.0,
}
LINEA_BASE = ("Tareas de perdidos (campañas «PERD») sobre perdidos recientes: "
              "noviembre y 1–10 de diciembre de 2026, recuperados por día hábil.")


def ids_campanas(valores) -> list:
    """IDs de campaña válidos (solo dígitos), sin repetir y en orden."""
    if isinstance(valores, str):
        valores = re.split(r"[\s,;]+", valores)
    return sorted({str(v).strip() for v in (valores or []) if re.fullmatch(r"\d{1,20}", str(v).strip())})


def inicio_mes(dia: date) -> date:
    return dia.replace(day=1)


def mes_anterior(dia: date) -> date:
    return inicio_mes(inicio_mes(dia) - timedelta(days=1))


def tabla_cierre(mes: date) -> str:
    """Foto de cierre del mes anterior a `mes` (donde se lee quién empezó `mes` perdido)."""
    ant = mes_anterior(mes)
    nombre = CIERRE_REAL.get(f"{ant:%Y-%m}", f"Campanas_intradia_{ant:%Y_%m}")
    return f"{P}.Tablas_Mensuales.{nombre}"


def meses_del_rango(desde: date, hasta: date) -> list:
    """[(inicio del mes, desde dentro del mes, hasta dentro del mes)] del periodo."""
    salida, mes = [], inicio_mes(desde)
    while mes <= hasta:
        sig = inicio_mes(mes + timedelta(days=32))
        salida.append((mes, max(desde, mes), min(hasta, sig - timedelta(days=1))))
        mes = sig
    return salida


def dias_habiles(desde: date, hasta: date, festivo=None) -> int:
    """Lunes a sábado sin festivos de Colombia entre las dos fechas (incluidas)."""
    festivo = festivo or ct._es_festivo
    n, dia = 0, desde
    while dia <= hasta:
        if dia.weekday() != 6 and not festivo(dia):
            n += 1
        dia += timedelta(days=1)
    return n


def sql_recuperados(meses: list, hoy: date) -> str:
    """Una fila por mes × operador: perdidos que marcó el flujo y cuántos volvieron.
    meses: [(inicio, tabla de cierre del mes anterior)]. Parámetros: @campanas, @desde, @hasta."""
    perdidos = "\n  UNION ALL\n".join(
        f"  SELECT DATE '{m.isoformat()}' AS mes, Contacto__c AS cliente, ANY_VALUE(Operado_Por__c) AS operador\n"
        f"  FROM `{tabla}` WHERE localizado_historico = 'PERDIDO' GROUP BY Contacto__c"
        for m, tabla in meses)
    ini = meses[0][0]
    vispera = ini - timedelta(days=1)
    return f"""
WITH marcas AS (
  SELECT DATE_TRUNC(Fecha, MONTH) AS mes, TRIM(Info1) AS cliente, MIN(Fecha) AS primera
  FROM `{P}.SalesForce.Campanas_Marcador`
  WHERE Fecha BETWEEN @desde AND @hasta AND CodCampanna IN UNNEST(@campanas)
    AND IFNULL(resultado, '') != 'No Marcado' AND NOT STARTS_WITH(IFNULL(resultado, ''), 'Pendiente Marcar')
  GROUP BY 1, 2
),
perdidos AS (
{perdidos}
),
efectivos AS (
  SELECT Contacto__c AS cliente, Fecha_Gestion AS dia FROM `{P}.Temporal.Contacto_Foto_Diaria`
  WHERE Fecha_Gestion BETWEEN DATE '{vispera.isoformat()}' AND LEAST(@hasta, DATE '{(hoy - timedelta(days=1)).isoformat()}')
  UNION ALL
  -- hoy, por el intradía (Fecha_Ultimo_contacto trae la hora Colombia marcada UTC)
  SELECT Contacto__c, DATE(Fecha_Ultimo_contacto) FROM `{P}.Campanas.Campanas_intradia`
  WHERE @hasta >= DATE '{hoy.isoformat()}' AND DATE(Fecha_Ultimo_contacto) = DATE '{hoy.isoformat()}'
),
primero AS (
  SELECT DATE_TRUNC(dia, MONTH) AS mes, cliente, MIN(dia) AS dia FROM efectivos
  WHERE dia >= DATE '{ini.isoformat()}' GROUP BY 1, 2
),
vispera AS (   -- contacto el último día del mes anterior: ya no empezó el mes perdido
  SELECT DISTINCT DATE_ADD(dia, INTERVAL 1 DAY) AS mes, cliente FROM efectivos
  WHERE dia = LAST_DAY(dia)
)
SELECT m.mes, p.operador, COUNT(*) AS marcados, COUNTIF(c.dia IS NOT NULL) AS recuperados
FROM marcas m
JOIN perdidos p ON p.mes = m.mes AND p.cliente = m.cliente
LEFT JOIN primero c ON c.mes = m.mes AND c.cliente = m.cliente
LEFT JOIN vispera v ON v.mes = m.mes AND v.cliente = m.cliente
WHERE v.cliente IS NULL AND (c.dia IS NULL OR c.dia >= m.primera)
GROUP BY 1, 2"""


def resumir(filas: list, desde: date, hasta: date, hoy: date, meta_dia=None, festivo=None) -> dict:
    """{total, por_operacion: [{operacion, marcados, recuperados, pct, meta, avance}], dias_habiles,
    meta_dia, linea_base}. La meta es meta_dia × días hábiles del periodo hasta hoy."""
    meta_dia = META_DIA if meta_dia is None else meta_dia
    fin = min(hasta, hoy)
    dias = dias_habiles(desde, fin, festivo) if desde <= fin else 0
    por = {op: {"operacion": op, "marcados": 0, "recuperados": 0} for op in OPERACIONES}
    for f in filas:
        op = im.operacion(f.get("operador"))
        por[op]["marcados"] += int(f.get("marcados") or 0)
        por[op]["recuperados"] += int(f.get("recuperados") or 0)
    lista = []
    for op in OPERACIONES:
        x = por[op]
        x["meta"] = round(float(meta_dia.get(op, 0)) * dias, 1)
        x["pct"] = round(100 * x["recuperados"] / x["marcados"], 2) if x["marcados"] else None
        x["avance"] = round(100 * x["recuperados"] / x["meta"]) if x["meta"] else None
        if x["marcados"] or x["meta"]:
            lista.append(x)
    total = {"marcados": sum(x["marcados"] for x in lista), "recuperados": sum(x["recuperados"] for x in lista),
             "meta": round(sum(x["meta"] for x in lista), 1)}
    total["pct"] = round(100 * total["recuperados"] / total["marcados"], 2) if total["marcados"] else None
    total["avance"] = round(100 * total["recuperados"] / total["meta"]) if total["meta"] else None
    return {"total": total, "por_operacion": lista, "dias_habiles": dias,
            "meta_dia": {op: meta_dia.get(op, 0) for op in OPERACIONES}, "linea_base": LINEA_BASE}


def obtener(client, campanas, desde: date, hasta: date, hoy: date) -> dict:
    """Recuperados del flujo en el periodo, por operación, con la meta. Guardado 10 min (6 h si
    el periodo ya cerró). ValueError si el periodo o las campañas no sirven."""
    ids = ids_campanas(campanas)
    if len(ids) > MAX_CAMPANAS:
        raise ValueError(f"Máximo {MAX_CAMPANAS} campañas.")
    hasta = min(hasta, hoy)
    if desde > hasta:
        raise ValueError("Ese periodo todavía no tiene resultados.")
    meses = meses_del_rango(desde, hasta)
    if len(meses) > MAX_MESES:
        raise ValueError(f"Los recuperados se miden hasta {MAX_MESES} meses.")
    if not ids:
        return {**resumir([], desde, hasta, hoy), "avisos": ["El flujo aún no tiene campañas en el marcador."]}

    def calcular():
        con_tabla, avisos = [], []
        for mes, _, _ in meses:
            tabla = tabla_cierre(mes)
            if ct._existe(client, tabla):
                con_tabla.append((mes, tabla))
            else:
                avisos.append(f"Sin la foto de cierre de {mes_anterior(mes):%m/%Y}: {mes:%m/%Y} no se mide.")
        if not con_tabla:
            return {"filas": [], "avisos": avisos}
        params = [bigquery.ArrayQueryParameter("campanas", "STRING", ids),
                  bigquery.ScalarQueryParameter("desde", "DATE", desde),
                  bigquery.ScalarQueryParameter("hasta", "DATE", hasta)]
        job = client.query(sql_recuperados(con_tabla, hoy),
                           job_config=bigquery.QueryJobConfig(query_parameters=params))
        filas = [{"mes": str(f["mes"]), "operador": f["operador"], "marcados": int(f["marcados"] or 0),
                  "recuperados": int(f["recuperados"] or 0)} for f in job.result()]
        return {"filas": filas, "avisos": avisos}

    ttl = TTL_HOY if hasta >= hoy else TTL_CERRADO
    clave = ("flujos_recuperados", desde.isoformat(), hasta.isoformat(), hoy.isoformat(), tuple(ids))
    datos = ct._guardado(clave, ttl, calcular)
    return {**resumir(datos["filas"], desde, hasta, hoy), "avisos": datos["avisos"]}
