"""
ivr_positivos.py — Positivos y no positivos de un cargue IVR (EstaQ).

Los resultados del IVR no se leen de EstaQ sino de BigQuery:
  - SalesForce.Campanas_Marcador trae cada llamada (CodCampanna = ID de la
    campaña en EstaQ, Info1 = Contacto__c que se mandó en el cargue).
  - Positivo IVR (Audio, Cola, ColaOpcion) = Escuchó ("Efectiva Audio 1") o
    Interactuó (marcó 1, pidió WhatsApp o pasó a la cola / a un asesor); las listas
    están en dashboard_marcador. En el Predictivo, "Predictivo - Contesto Agente"
    (la llamada la tomó un asesor de la skill).
  - Se cruza con Campanas.Campanas_intradia para traer operación y nombre.
  - Una llamada tarda unos 30 minutos en aparecer en Campanas_Marcador.

Sin Flask ni base local: el cliente de BigQuery llega como parámetro.
"""

from google.cloud import bigquery

import dashboard_marcador as dm

PROJECT_ID = "capable-arbor-209819"
TABLA_MARCADOR = f"{PROJECT_ID}.SalesForce.Campanas_Marcador"
TABLA_INTRADIA = f"{PROJECT_ID}.Campanas.Campanas_intradia"


# Antes de este tiempo desde el cargue los resultados pueden estar incompletos.
MINUTOS_RETRASO_MARCADOR = 30


def consultar_positivos_ivr(client, campana_id, fecha_desde):
    """
    Positivos de una campaña EstaQ desde fecha_desde (date): una fila por
    Contacto__c con telefono_1, Operado_Por__c, Nombre, resultado (una interacción
    antes que un audio escuchado) y positivo (Interactuó / Escuchó / Transferido).
    """
    query = f"""
        SELECT
            cm.Info1 AS Contacto__c,
            ANY_VALUE(cm.Telefono1) AS telefono_1,
            ANY_VALUE(ci.Operado_Por__c) AS Operado_Por__c,
            ANY_VALUE(LOWER(ci.Name)) AS Nombre,
            ARRAY_AGG(cm.resultado ORDER BY IF(cm.resultado IN UNNEST(@interactuo), 0, 1) LIMIT 1)[OFFSET(0)]
              AS resultado,
            CASE
              WHEN LOGICAL_OR(IFNULL(cm.Tipo, '') NOT IN UNNEST(@tipos_ivr)) THEN "Transferido"
              WHEN LOGICAL_OR(cm.resultado IN UNNEST(@interactuo)) THEN "{dm.INTERACTUO}"
              ELSE "{dm.ESCUCHO}"
            END AS positivo
        FROM `{TABLA_MARCADOR}` cm
        INNER JOIN `{TABLA_INTRADIA}` ci ON ci.Contacto__c = cm.Info1
        WHERE cm.Fecha >= @fecha_desde
          AND cm.CodCampanna = @campana_id
          AND ((cm.Tipo IN UNNEST(@tipos_ivr) AND cm.resultado IN UNNEST(@resultados))
               OR (IFNULL(cm.Tipo, '') NOT IN UNNEST(@tipos_ivr) AND cm.resultado = @transferido))
        GROUP BY cm.Info1
    """
    config = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter("fecha_desde", "DATE", fecha_desde),
        bigquery.ScalarQueryParameter("campana_id", "STRING", str(campana_id)),
        bigquery.ArrayQueryParameter("resultados", "STRING", dm.RESULTADOS_POSITIVO_IVR),
        bigquery.ArrayQueryParameter("interactuo", "STRING", dm.RESULTADOS_INTERACTUO),
        bigquery.ArrayQueryParameter("tipos_ivr", "STRING", dm.TIPOS_IVR),
        bigquery.ScalarQueryParameter("transferido", "STRING", dm.RESULTADO_TRANSFERIDO),
    ])
    return [dict(row.items()) for row in client.query(query, job_config=config).result()]


def separar_resultados(registros_cargue, positivos):
    """
    registros_cargue: dicts con contacto_id, telefono, nombre, consecutivo (historial).
    positivos: filas de consultar_positivos_ivr.
    Devuelve (positivos, no_positivos) cruzando por Contacto__c; cada positivo
    lleva los datos del cargue más los de la llamada.
    """
    por_contacto = {str(p.get("Contacto__c") or "").strip(): p for p in positivos}
    con_positivo, sin_positivo = [], []
    for reg in registros_cargue:
        contacto = str(reg.get("contacto_id") or "").strip()
        llamada = por_contacto.get(contacto) if contacto else None
        if llamada:
            con_positivo.append({**reg, **{k: v for k, v in llamada.items() if k != "Contacto__c"}})
        else:
            sin_positivo.append(dict(reg))
    return con_positivo, sin_positivo


# ══════════════════════════════════════════════════════════════════════
# Marcador › Positivos: positivos del IVR de todas las campañas (no solo las
# cargadas desde la app), por operación, como Robot › Positivos.
#   - Positivo IVR = Escuchó o Interactuó (la regla de dashboard_marcador) en
#     campañas Audio, ColaOpcion (doble/triple vía) y Cola.
#   - Una fila por cliente y día: su interacción más reciente o, si no tuvo, el
#     último audio escuchado (FechaMod).
#   - La operación es el Operado_Por__c del cliente en la intradía de hoy; el grupo
#     sale de informe_marcador.operacion (DIGITAL, SATELITES, MANTENIMIENTO, RBK,
#     JURIDICO, RECAUDO, OTROS), el mismo del informe y de Campañas EstaQ.
#   - Al descargar quedan registrados (PositivoIvrEntregado) para "Solo no entregados".
# ══════════════════════════════════════════════════════════════════════

import io as _io
import time as _time
import zipfile as _zipfile

import pandas as _pd

TIPOS_IVR = {"Audio": "Audio", "ColaOpcion": "Doble/triple vía", "Cola": "Cola"}
RESULTADOS_POSITIVO_IVR = dm.RESULTADOS_POSITIVO_IVR
SIN_OPERACION = "SIN_OPERACION"
CACHE_SEGUNDOS = 120
MAX_CAMPANAS_COLOR = 8
_cache_dia = {}

COLUMNAS_EXCEL_IVR = ["Fecha_dia", "Hora", "Contacto__c", "Celular", "Positivo", "Resultado", "Tipo", "CodCampanna",
                      "Campana", "Grupo_Operador", "Operado_Por__c", "Entidad_principal", "localizado_historico"]


def grupos_ivr() -> list:
    import informe_marcador as im
    return list(im.OPERACIONES)


def _grupo(operador) -> str:
    import informe_marcador as im
    return im.operacion("" if _pd.isna(operador) else str(operador))


def _sql_positivos_dia(campana: str, operacion: str) -> str:
    import contacto as ct
    filtro_camp = "AND CodCampanna = @campana" if campana else ""
    if operacion == SIN_OPERACION:
        filtro_op = "AND IFNULL(ci.Operado_Por__c, '') = ''"
    elif operacion:
        filtro_op = "AND ci.Operado_Por__c = @operacion"
    else:
        filtro_op = ""
    tel = "RIGHT(REGEXP_REPLACE(IFNULL(m.Telefono1, ''), r'\\D', ''), 10)"
    return f"""
    WITH m AS (
      SELECT CAST(Fecha AS STRING) AS Fecha_dia, SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod) AS fm,
             NULLIF(TRIM(Info1), '') AS Contacto__c, Telefono1, resultado AS Resultado, Tipo, CodCampanna,
             TRIM(REGEXP_REPLACE(IFNULL(Nombre, ''), r'\\s+', ' ')) AS Campana
      FROM `{TABLA_MARCADOR}`
      WHERE Fecha BETWEEN @desde AND @hasta AND Tipo IN UNNEST(@tipos)
        AND resultado IN UNNEST(@resultados) {filtro_camp}
    ),
    ci AS (
      SELECT Contacto__c, Operado_Por__c, SAFE_CAST(Entidad_principal AS STRING) AS Entidad_principal,
             localizado_historico
      FROM ({ct.sql_campanas_unicas(f"`{TABLA_INTRADIA}`")})
    )
    SELECT m.Fecha_dia, FORMAT_DATETIME('%H:%M', m.fm) AS Hora, EXTRACT(HOUR FROM m.fm) AS h,
           m.Contacto__c, {tel} AS Celular,
           IF(m.Resultado IN UNNEST(@interactuo), '{dm.INTERACTUO}', '{dm.ESCUCHO}') AS Positivo,
           m.Resultado, m.Tipo, m.CodCampanna, m.Campana,
           ci.Operado_Por__c, ci.Entidad_principal, ci.localizado_historico
    FROM m LEFT JOIN ci ON ci.Contacto__c = m.Contacto__c
    WHERE EXTRACT(HOUR FROM m.fm) BETWEEN @hora_desde AND @hora_hasta {filtro_op}
    QUALIFY ROW_NUMBER() OVER (PARTITION BY m.Fecha_dia, COALESCE(m.Contacto__c, {tel})
                               ORDER BY IF(m.Resultado IN UNNEST(@interactuo), 0, 1), m.fm DESC) = 1
    ORDER BY m.Fecha_dia, m.fm DESC
    """


def consultar_positivos_dia(client, fecha_desde, fecha_hasta="", hora_desde="", hora_hasta="", campana="",
                            operacion="", tipo="", usar_cache=True):
    """Positivos IVR del rango, una fila por cliente y día, con Grupo_Operador."""
    from positivos import normalizar_filtros
    desde, hasta, h_desde, h_hasta = normalizar_filtros(fecha_desde, fecha_hasta, hora_desde, hora_hasta)
    tipos = [tipo] if tipo in TIPOS_IVR else list(TIPOS_IVR)
    clave = (desde, hasta, h_desde, h_hasta, campana, operacion, tuple(tipos))
    ahora = _time.time()
    if usar_cache and clave in _cache_dia and ahora - _cache_dia[clave][0] < CACHE_SEGUNDOS:
        return _cache_dia[clave][1].copy()
    params = [
        bigquery.ScalarQueryParameter("desde", "DATE", desde),
        bigquery.ScalarQueryParameter("hasta", "DATE", hasta),
        bigquery.ScalarQueryParameter("hora_desde", "INT64", h_desde),
        bigquery.ScalarQueryParameter("hora_hasta", "INT64", h_hasta),
        bigquery.ArrayQueryParameter("tipos", "STRING", tipos),
        bigquery.ArrayQueryParameter("resultados", "STRING", RESULTADOS_POSITIVO_IVR),
        bigquery.ArrayQueryParameter("interactuo", "STRING", dm.RESULTADOS_INTERACTUO),
    ]
    if campana:
        params.append(bigquery.ScalarQueryParameter("campana", "STRING", str(campana)))
    if operacion and operacion != SIN_OPERACION:
        params.append(bigquery.ScalarQueryParameter("operacion", "STRING", operacion))
    df = client.query(_sql_positivos_dia(campana, operacion),
                      job_config=bigquery.QueryJobConfig(query_parameters=params)).result().to_dataframe()
    df["Grupo_Operador"] = [_grupo(o) for o in df["Operado_Por__c"]] if len(df) else []
    _cache_dia[clave] = (ahora, df)
    return df.copy()


def listar_campanas_dia(client, fecha_desde, fecha_hasta="") -> list:
    """Campañas IVR con positivos en el rango (para el filtro), la de más positivos primero."""
    from positivos import normalizar_filtros
    desde, hasta, _, _ = normalizar_filtros(fecha_desde, fecha_hasta)
    sql = f"""
        SELECT CodCampanna AS id, TRIM(REGEXP_REPLACE(ANY_VALUE(Nombre), r'\\s+', ' ')) AS nombre,
               ANY_VALUE(Tipo) AS tipo, COUNT(DISTINCT IFNULL(Info1, Telefono1)) AS positivos
        FROM `{TABLA_MARCADOR}`
        WHERE Fecha BETWEEN @desde AND @hasta AND Tipo IN UNNEST(@tipos) AND resultado IN UNNEST(@resultados)
        GROUP BY CodCampanna ORDER BY positivos DESC"""
    cfg = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter("desde", "DATE", desde), bigquery.ScalarQueryParameter("hasta", "DATE", hasta),
        bigquery.ArrayQueryParameter("tipos", "STRING", list(TIPOS_IVR)),
        bigquery.ArrayQueryParameter("resultados", "STRING", RESULTADOS_POSITIVO_IVR)])
    return [{"id": str(r["id"]), "nombre": r["nombre"] or "", "tipo": r["tipo"] or "", "positivos": int(r["positivos"])}
            for r in client.query(sql, job_config=cfg).result()]


def ultima_llamada_ivr(client, fecha: str):
    """Hora (HH:MM) de la última llamada IVR que llegó a BigQuery ese día, o None."""
    sql = f"""SELECT FORMAT_DATETIME('%H:%M', MAX(SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod))) AS h
              FROM `{TABLA_MARCADOR}` WHERE Fecha = @fecha AND Tipo IN UNNEST(@tipos)"""
    cfg = bigquery.QueryJobConfig(query_parameters=[bigquery.ScalarQueryParameter("fecha", "DATE", fecha),
                                                    bigquery.ArrayQueryParameter("tipos", "STRING", list(TIPOS_IVR))])
    filas = list(client.query(sql, job_config=cfg).result())
    return filas[0]["h"] if filas else None


def operaciones_de(df) -> list:
    """Operaciones (Operado_Por__c) presentes, ordenadas por grupo; sin operación al final."""
    if df.empty:
        return []
    orden = {g: i for i, g in enumerate(grupos_ivr())}
    vistos = {}
    for o, g in zip(df["Operado_Por__c"], df["Grupo_Operador"]):
        vistos[SIN_OPERACION if _pd.isna(o) or not str(o).strip() else str(o)] = g
    return sorted([{"operacion": o, "grupo": g} for o, g in vistos.items()],
                  key=lambda f: (f["operacion"] == SIN_OPERACION, orden.get(f["grupo"], 99), f["operacion"]))


def clave_contacto_ivr(df):
    if df.empty:
        return _pd.Series([], dtype=str, index=df.index)
    contacto = df["Contacto__c"].fillna("").astype(str).str.strip()
    return contacto.where(contacto != "", df["Celular"].fillna("").astype(str))


def quitar_entregados_ivr(df, entregados: set) -> tuple:
    if df.empty or not entregados:
        return df, 0
    ya = _pd.Series([(f, c) in entregados for f, c in zip(df["Fecha_dia"], clave_contacto_ivr(df))], index=df.index)
    return df[~ya].copy(), int(ya.sum())


def filas_entrega_ivr(df, grupo: str) -> list:
    datos = df if grupo == "TODOS" or df.empty else df[df["Grupo_Operador"] == grupo]
    if datos.empty:
        return []
    return [{"fecha_dia": str(f), "contacto": c, "grupo": g, "operacion": None if _pd.isna(o) else str(o),
             "campana": None if _pd.isna(k) else str(k), "hora": None if _pd.isna(h) else int(h)}
            for f, c, g, o, k, h in zip(datos["Fecha_dia"], clave_contacto_ivr(datos), datos["Grupo_Operador"],
                                         datos["Operado_Por__c"], datos["CodCampanna"], datos["h"]) if c]


def resumen_por_grupo_ivr(df) -> list:
    conteo = df["Grupo_Operador"].value_counts().to_dict() if not df.empty else {}
    interactuo = (df[df["Positivo"] == dm.INTERACTUO]["Grupo_Operador"].value_counts().to_dict()
                  if not df.empty else {})
    return [{"grupo": g, "total": int(conteo.get(g, 0)), "interactuo": int(interactuo.get(g, 0))} for g in grupos_ivr()]


def resumen_por_campana(df) -> dict:
    """Positivos por grupo y campaña para las tortas (como resumen_por_cargue del robot)."""
    if df.empty:
        return {"grupos": []}
    etiqueta = [f"#{i} · {n}" if n else f"#{i}" for i, n in zip(df["CodCampanna"], df["Campana"])]
    datos = _pd.DataFrame({"grupo": df["Grupo_Operador"].values, "campana": etiqueta})
    conteo = datos.groupby(["grupo", "campana"]).size()
    grupos = []
    for g in grupos_ivr():
        if g in conteo.index.get_level_values(0):
            fila = conteo.loc[g].sort_values(ascending=False)
            grupos.append({"grupo": g, "filas": [{"cargue": c, "total": int(v)} for c, v in fila.items()]})
    return {"grupos": grupos}


def etiqueta_archivo_ivr(desde, hasta, h_desde, h_hasta, campana="", operacion="", tipo="") -> str:
    etiqueta = desde if desde == hasta else f"{desde}_a_{hasta}"
    if (h_desde, h_hasta) != (0, 23):
        etiqueta += f"_{h_desde}a{h_hasta}h"
    for parte in (tipo, operacion):
        if parte:
            etiqueta += "_" + "".join(c if c.isalnum() or c in "._-" else "_" for c in parte)
    if campana:
        etiqueta += f"_campana{campana}"
    return etiqueta


def nombre_archivo_ivr(etiqueta: str, grupo: str) -> str:
    return f"Positivos_IVR_{grupo}_{etiqueta}.xlsx"


def excel_grupo_ivr(df, grupo: str):
    datos = (df[df["Grupo_Operador"] == grupo] if not df.empty else df).reindex(columns=COLUMNAS_EXCEL_IVR)
    bio = _io.BytesIO()
    with _pd.ExcelWriter(bio, engine="openpyxl") as writer:
        datos.to_excel(writer, index=False, sheet_name=grupo[:31])
        hoja = writer.sheets[grupo[:31]]
        for celdas in hoja.columns:
            ancho = max(len(str(c.value or "")) for c in celdas)
            hoja.column_dimensions[celdas[0].column_letter].width = min(ancho + 2, 45)
    bio.seek(0)
    return bio


def zip_grupos_ivr(df, etiqueta: str):
    bio = _io.BytesIO()
    with _zipfile.ZipFile(bio, "w", _zipfile.ZIP_DEFLATED) as zf:
        for fila in resumen_por_grupo_ivr(df):
            if fila["total"]:
                zf.writestr(nombre_archivo_ivr(etiqueta, fila["grupo"]), excel_grupo_ivr(df, fila["grupo"]).getvalue())
    bio.seek(0)
    return bio
