"""
positivos.py — Positivos del robot (COD_ACT = "102") para enviar por grupo.

Lee Operacion_Analitica.Embudos_Robot_Advanced (lo actualiza bigquery_processor
en cada corrida) y los cruza con Temporal.WolkvoxLog para saber en qué cargue
venía cada contacto:

  - WolkvoxLog.campana_id es el ID interno de la app (el "#65" de las
    programaciones; 0 en Terminator y Excel) y campana_nombre su nombre, por eso
    un cargue se identifica con los dos.
  - El cruce es por Contacto__c = customer_id y, si el cargue no trajo
    Contacto__c, por los últimos 10 dígitos del teléfono.
  - Solo cuenta un cargue del mismo día hecho antes de la llamada
    (hora de carga <= Hora).
  - Queda una fila por contacto y día: la llamada positiva más reciente.
  - El embudo solo trae la hora entera (Hora), por eso el filtro es por horas.
  - La operación es Operado_Por__c (DIGITAL_1, QNT_RBK_2, ...); el grupo
    (Grupo_Operador) se calcula a partir de ella.
  - El minuto de la última llamada no está en el embudo: se lee de los Excel
    del CDR del día (los mismos que procesa bigquery_processor).

Sin Flask ni base local: el cliente de BigQuery llega como parámetro.
"""

import io
import os
import time
import zipfile
from datetime import date

import pandas as pd
from google.cloud import bigquery

PROJECT_ID = "capable-arbor-209819"
TABLA_EMBUDO = f"{PROJECT_ID}.Operacion_Analitica.Embudos_Robot_Advanced"
TABLA_WOLKVOX_LOG = f"{PROJECT_ID}.Temporal.WolkvoxLog"

COD_ACT_POSITIVO = "102"

# Los de calcular_grupo_operador (bigquery_processor.py); OTRO = sin operador.
GRUPOS = ["DIGITAL", "RBK", "MONTOS_ALTOS", "SATELITES", "MANTENIMIENTO", "OTRO"]

COLUMNAS_EXCEL = [
    "Fecha_dia", "Hora", "Contacto__c", "Celular", "TELEPHONE", "COD_ACT",
    "Grupo_Operador", "Operado_Por__c", "Entidad_principal",
    "localizado_historico", "servidor", "campaign_id", "agent_id",
    "Cargue_ID", "Cargue_Nombre", "Hora_Cargue",
]

# Una consulta sirve para la tabla y para las 5 descargas seguidas.
CACHE_SEGUNDOS = 120
_cache = {}

# Valor del filtro de operación para los positivos sin Operado_Por__c.
SIN_OPERACION = "SIN_OPERACION"

# Tope del rango de fechas (cada consulta recorre el embudo de esos días).
MAX_DIAS_RANGO = 31


def normalizar_filtros(fecha_desde: str, fecha_hasta: str = "",
                       hora_desde="", hora_hasta="") -> tuple:
    """Valida fechas (AAAA-MM-DD) y horas (0-23). Lanza ValueError si no sirven."""
    desde = date.fromisoformat(fecha_desde)
    hasta = date.fromisoformat(fecha_hasta) if fecha_hasta else desde
    if hasta < desde:
        raise ValueError("La fecha hasta es anterior a la fecha desde.")
    if (hasta - desde).days + 1 > MAX_DIAS_RANGO:
        raise ValueError(f"El rango de fechas no puede pasar de {MAX_DIAS_RANGO} días.")
    h_desde = int(hora_desde) if str(hora_desde).strip() != "" else 0
    h_hasta = int(hora_hasta) if str(hora_hasta).strip() != "" else 23
    if not (0 <= h_desde <= 23 and 0 <= h_hasta <= 23):
        raise ValueError("Las horas van de 0 a 23.")
    if h_hasta < h_desde:
        raise ValueError("La hora hasta es anterior a la hora desde.")
    return desde.isoformat(), hasta.isoformat(), h_desde, h_hasta


def _filtro_operacion(operacion: str) -> str:
    if not operacion:
        return ""
    if operacion == SIN_OPERACION:
        return "AND IFNULL(Operado_Por__c, '') = ''"
    return "AND Operado_Por__c = @operacion"


def _sql_positivos(filtrar_cargue: bool, operacion: str = "") -> str:
    filtro_log = (
        "AND campana_id = @cargue_id AND campana_nombre = @cargue_nombre"
        if filtrar_cargue else ""
    )
    filtro_final = "WHERE c.k IS NOT NULL" if filtrar_cargue else ""
    return f"""
    WITH pos AS (
      SELECT
        Fecha_dia, Hora, Contacto__c, TELEPHONE, COD_ACT, Grupo_Operador,
        Operado_Por__c, Entidad_principal, localizado_historico, servidor,
        campaign_id, agent_id,
        RIGHT(CAST(TELEPHONE AS STRING), 10) AS tel10,
        CONCAT(Fecha_dia, '|', IFNULL(Contacto__c, ''), '|', CAST(TELEPHONE AS STRING), '|',
               CAST(Hora AS STRING), '|', IFNULL(CONN_ID, '')) AS k
      FROM `{TABLA_EMBUDO}`
      WHERE Fecha_dia BETWEEN @desde AND @hasta
        AND Hora BETWEEN @hora_desde AND @hora_hasta
        AND COD_ACT = @cod_act
        {_filtro_operacion(operacion)}
    ),
    log AS (
      SELECT
        campana_id, campana_nombre, NULLIF(customer_id, '') AS customer_id,
        RIGHT(REGEXP_REPLACE(IFNULL(telefono, ''), r'\\D', ''), 10) AS tel10,
        DATETIME(fecha_carga, 'America/Bogota') AS fc,
        CAST(DATE(fecha_carga, 'America/Bogota') AS STRING) AS dia
      FROM `{TABLA_WOLKVOX_LOG}`
      WHERE DATE(fecha_carga, 'America/Bogota') BETWEEN DATE(@desde) AND DATE(@hasta)
        AND IFNULL(resultado, '') = 'enviado'
        {filtro_log}
    ),
    cand AS (
      SELECT p.k, l.campana_id, l.campana_nombre, l.fc
      FROM pos p JOIN log l ON l.customer_id = p.Contacto__c AND l.dia = p.Fecha_dia
      WHERE EXTRACT(HOUR FROM l.fc) <= p.Hora
      UNION ALL
      SELECT p.k, l.campana_id, l.campana_nombre, l.fc
      FROM pos p JOIN log l ON l.tel10 = p.tel10 AND l.dia = p.Fecha_dia
      WHERE LENGTH(l.tel10) = 10 AND EXTRACT(HOUR FROM l.fc) <= p.Hora
    ),
    mejor AS (
      SELECT k, ARRAY_AGG(STRUCT(campana_id, campana_nombre, fc)
                          ORDER BY fc DESC LIMIT 1)[OFFSET(0)] AS cg
      FROM cand GROUP BY k
    )
    SELECT
      p.* EXCEPT (tel10, k),
      c.cg.campana_id AS Cargue_ID,
      c.cg.campana_nombre AS Cargue_Nombre,
      FORMAT_DATETIME('%H:%M', c.cg.fc) AS Hora_Cargue
    FROM pos p LEFT JOIN mejor c ON c.k = p.k
    {filtro_final}
    QUALIFY ROW_NUMBER() OVER (
      PARTITION BY p.Fecha_dia, IFNULL(p.Contacto__c, p.tel10) ORDER BY p.Hora DESC
    ) = 1
    ORDER BY p.Grupo_Operador, p.Fecha_dia, p.Hora DESC
    """


def consultar_positivos(client, fecha_desde: str, fecha_hasta: str = "",
                        hora_desde="", hora_hasta="", cargue_id: str = "",
                        cargue_nombre: str = "", operacion: str = "",
                        usar_cache: bool = True) -> pd.DataFrame:
    """Positivos del rango (una fila por contacto y día), opcionalmente de un cargue
    y de una operación (Operado_Por__c)."""
    desde, hasta, h_desde, h_hasta = normalizar_filtros(
        fecha_desde, fecha_hasta, hora_desde, hora_hasta
    )
    filtrar = bool(cargue_nombre)
    clave = (desde, hasta, h_desde, h_hasta,
             cargue_id if filtrar else "", cargue_nombre if filtrar else "", operacion)

    ahora = time.time()
    if usar_cache and clave in _cache and ahora - _cache[clave][0] < CACHE_SEGUNDOS:
        return _cache[clave][1].copy()

    parametros = [
        bigquery.ScalarQueryParameter("desde", "STRING", desde),
        bigquery.ScalarQueryParameter("hasta", "STRING", hasta),
        bigquery.ScalarQueryParameter("hora_desde", "INT64", h_desde),
        bigquery.ScalarQueryParameter("hora_hasta", "INT64", h_hasta),
        bigquery.ScalarQueryParameter("cod_act", "STRING", COD_ACT_POSITIVO),
    ]
    if filtrar:
        parametros += [
            bigquery.ScalarQueryParameter("cargue_id", "STRING", str(cargue_id)),
            bigquery.ScalarQueryParameter("cargue_nombre", "STRING", cargue_nombre),
        ]
    if operacion and operacion != SIN_OPERACION:
        parametros.append(bigquery.ScalarQueryParameter("operacion", "STRING", operacion))
    job_config = bigquery.QueryJobConfig(query_parameters=parametros)
    df = client.query(_sql_positivos(filtrar, operacion), job_config=job_config).result().to_dataframe()
    df["Grupo_Operador"] = df["Grupo_Operador"].fillna("OTRO")

    _cache[clave] = (ahora, df)
    return df.copy()


def limpiar_cache():
    """Tras actualizar el embudo, la próxima consulta va de nuevo a BigQuery."""
    _cache.clear()


def listar_cargues(client, fecha_desde: str, fecha_hasta: str = "") -> list:
    """Cargues del rango en WolkvoxLog (ID interno + nombre), el más reciente primero."""
    desde, hasta, _, _ = normalizar_filtros(fecha_desde, fecha_hasta)
    sql = f"""
        SELECT campana_id, campana_nombre, COUNT(*) AS registros,
               FORMAT_DATETIME('%Y-%m-%d %H:%M',
                               MIN(DATETIME(fecha_carga, 'America/Bogota'))) AS hora
        FROM `{TABLA_WOLKVOX_LOG}`
        WHERE DATE(fecha_carga, 'America/Bogota') BETWEEN DATE(@desde) AND DATE(@hasta)
          AND IFNULL(resultado, '') = 'enviado'
        GROUP BY campana_id, campana_nombre
        ORDER BY MIN(fecha_carga) DESC
    """
    job_config = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter("desde", "STRING", desde),
        bigquery.ScalarQueryParameter("hasta", "STRING", hasta),
    ])
    return [
        {
            "id": r["campana_id"] or "",
            "nombre": r["campana_nombre"] or "",
            "registros": int(r["registros"] or 0),
            "hora": r["hora"] or "",
        }
        for r in client.query(sql, job_config=job_config).result()
    ]


def listar_operaciones(client, fecha_desde: str, fecha_hasta: str = "") -> list:
    """Operaciones (Operado_Por__c) con positivos en el rango, ordenadas por grupo."""
    desde, hasta, _, _ = normalizar_filtros(fecha_desde, fecha_hasta)
    sql = f"""
        SELECT IFNULL(NULLIF(Operado_Por__c, ''), @sin) AS operacion,
               IFNULL(ANY_VALUE(Grupo_Operador), 'OTRO') AS grupo
        FROM `{TABLA_EMBUDO}`
        WHERE Fecha_dia BETWEEN @desde AND @hasta AND COD_ACT = @cod_act
        GROUP BY operacion
    """
    job_config = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter("desde", "STRING", desde),
        bigquery.ScalarQueryParameter("hasta", "STRING", hasta),
        bigquery.ScalarQueryParameter("cod_act", "STRING", COD_ACT_POSITIVO),
        bigquery.ScalarQueryParameter("sin", "STRING", SIN_OPERACION),
    ])
    filas = [dict(r) for r in client.query(sql, job_config=job_config).result()]
    orden = {g: i for i, g in enumerate(GRUPOS)}
    # Por grupo (orden de GRUPOS) y nombre; "sin operación" al final.
    filas.sort(key=lambda f: (f["operacion"] == SIN_OPERACION,
                              orden.get(f["grupo"], len(GRUPOS)), f["operacion"]))
    return filas


# Última llamada del CDR: leer el Excel tarda varios segundos, así que se guarda
# por archivo y solo se vuelve a leer cuando el archivo cambia (tamaño/fecha).
_cache_cdr = {}


def _leer_fechas_cdr(ruta: str) -> tuple:
    """(llamadas, última fecha/hora) de un Excel del CDR."""
    st = os.stat(ruta)
    firma = (st.st_mtime, st.st_size)
    if ruta in _cache_cdr and _cache_cdr[ruta][0] == firma:
        return _cache_cdr[ruta][1]
    df = pd.read_excel(ruta, usecols=lambda c: str(c).strip().lower() == "date")
    fechas = pd.to_datetime(df.iloc[:, 0], errors="coerce") if not df.empty else pd.Series([], dtype="datetime64[ns]")
    resultado = (int(len(df)), fechas.max() if fechas.notna().any() else None)
    _cache_cdr[ruta] = (firma, resultado)
    return resultado


def ultima_llamada_cdr(base_dir: str, fecha: str) -> dict:
    """
    Hora con minuto de la última llamada del CDR de ese día, en total y por
    servidor, con la cantidad de llamadas. La carpeta es la misma que lee
    bigquery_processor.leer_cdr_excel: <base_dir>/<AAAA-MM>/<AAAA-MM-DD>.
    """
    date.fromisoformat(fecha)
    carpeta = os.path.join(base_dir, fecha[:7], fecha)
    if not os.path.isdir(carpeta):
        return {"ultima": None, "llamadas": 0, "servidores": []}
    servidores = []
    for archivo in sorted(os.listdir(carpeta)):
        if (not archivo.endswith(".xlsx") or archivo.startswith("~")
                or "campaign" in archivo.lower()):
            continue
        llamadas, ultima = _leer_fechas_cdr(os.path.join(carpeta, archivo))
        servidores.append({
            "servidor": archivo.replace(f"_{fecha}.xlsx", "").replace(".xlsx", ""),
            "llamadas": llamadas,
            "ultima": ultima.strftime("%H:%M") if ultima is not None else None,
        })
    horas = [s["ultima"] for s in servidores if s["ultima"]]
    return {
        "ultima": max(horas) if horas else None,
        "llamadas": sum(s["llamadas"] for s in servidores),
        "servidores": servidores,
    }


def ultima_hora_embudo(client, fecha: str):
    """Hora de la última llamada cargada al embudo ese día (None si no hay)."""
    date.fromisoformat(fecha)
    sql = f"SELECT MAX(Hora) AS h FROM `{TABLA_EMBUDO}` WHERE Fecha_dia = @fecha"
    job_config = bigquery.QueryJobConfig(
        query_parameters=[bigquery.ScalarQueryParameter("fecha", "STRING", fecha)]
    )
    filas = list(client.query(sql, job_config=job_config).result())
    return filas[0]["h"] if filas else None


def clave_contacto(df: pd.DataFrame) -> pd.Series:
    """
    Clave del contacto para el registro de entregas: Contacto__c o, si no hay,
    los últimos 10 dígitos del teléfono (la misma que usa la consulta para
    dejar una fila por contacto y día).
    """
    if df.empty:
        return pd.Series([], dtype=str, index=df.index)
    tel10 = df["TELEPHONE"].map(lambda t: "" if pd.isna(t) else str(int(t))[-10:])
    contacto = df["Contacto__c"].fillna("").astype(str).str.strip()
    return contacto.where(contacto != "", tel10)


def quitar_entregados(df: pd.DataFrame, entregados: set) -> tuple:
    """(positivos sin los ya entregados, cuántos se quitaron). entregados = {(fecha, contacto)}."""
    if df.empty or not entregados:
        return df, 0
    ya = [(f, c) in entregados for f, c in zip(df["Fecha_dia"], clave_contacto(df))]
    ya = pd.Series(ya, index=df.index)
    return df[~ya].copy(), int(ya.sum())


def filas_entrega(df: pd.DataFrame, grupo: str) -> list:
    """Filas para registrar como entregadas al descargar un grupo (o TODOS)."""
    datos = df if grupo == "TODOS" or df.empty else df[df["Grupo_Operador"] == grupo]
    if datos.empty:
        return []
    return [
        {"fecha_dia": str(f), "contacto": c, "grupo": g,
         "operacion": None if pd.isna(o) else str(o), "hora": None if pd.isna(h) else int(h)}
        for f, c, g, o, h in zip(datos["Fecha_dia"], clave_contacto(datos),
                                 datos["Grupo_Operador"], datos["Operado_Por__c"], datos["Hora"])
        if c
    ]


def resumen_por_grupo(df: pd.DataFrame) -> list:
    """Cantidad de positivos por grupo, en el orden de GRUPOS."""
    conteo = df["Grupo_Operador"].value_counts().to_dict() if not df.empty else {}
    return [{"grupo": g, "total": int(conteo.get(g, 0))} for g in GRUPOS]


# En cada torta, sus 8 cargues más grandes llevan color (paleta categórica); los
# demás también tienen su tajada, en gris, y se identifican en la tabla.
MAX_CARGUES_COLOR = 8
SIN_CARGUE = "Sin cargue identificado"


def _etiqueta_cargue(cargue_id, cargue_nombre) -> str:
    if pd.isna(cargue_nombre) or not str(cargue_nombre).strip():
        return SIN_CARGUE
    if pd.isna(cargue_id) or str(cargue_id) in ("", "0"):
        return str(cargue_nombre)
    return f"#{cargue_id} · {cargue_nombre}"


def resumen_por_cargue(df: pd.DataFrame) -> dict:
    """
    Positivos por grupo y cargue para las tortas, sin agrupar: cada cargue es
    una tajada. Las filas de cada grupo van de mayor a menor; en la torta,
    las primeras MAX_CARGUES_COLOR llevan color y las demás gris.
    """
    if df.empty:
        return {"cargues": [], "grupos": []}
    etiquetas = [
        _etiqueta_cargue(i, n) for i, n in zip(df["Cargue_ID"], df["Cargue_Nombre"])
    ]
    datos = pd.DataFrame({"grupo": df["Grupo_Operador"].values, "cargue": etiquetas})

    orden = [c for c in datos["cargue"].value_counts().index if c != SIN_CARGUE]
    if (datos["cargue"] == SIN_CARGUE).any():
        orden.append(SIN_CARGUE)

    conteo = datos.groupby(["grupo", "cargue"]).size()
    # Lista y no dict: jsonify ordena las claves y se perdería el orden de GRUPOS.
    grupos = []
    for grupo in GRUPOS:
        if grupo in conteo.index.get_level_values(0):
            fila = conteo.loc[grupo]
            filas = [
                {"cargue": c, "total": int(fila.get(c, 0))} for c in orden if fila.get(c, 0)
            ]
            # Dentro de cada torta, de mayor a menor; "Sin cargue" siempre al final.
            filas.sort(key=lambda f: (f["cargue"] == SIN_CARGUE, -f["total"]))
            grupos.append({"grupo": grupo, "filas": filas})
    return {"cargues": orden, "grupos": grupos}


def etiqueta_archivo(desde: str, hasta: str, h_desde: int, h_hasta: int,
                     cargue_id: str = "", operacion: str = "") -> str:
    """Parte del nombre de archivo con los filtros: fechas, horas, operación y cargue."""
    etiqueta = desde if desde == hasta else f"{desde}_a_{hasta}"
    if (h_desde, h_hasta) != (0, 23):
        etiqueta += f"_{h_desde}a{h_hasta}h"
    if operacion:
        etiqueta += "_" + "".join(c if c.isalnum() or c in "._-" else "_" for c in operacion)
    if cargue_id not in ("", None):
        etiqueta += f"_cargue{cargue_id}"
    return etiqueta


def nombre_archivo(etiqueta: str, grupo: str) -> str:
    return f"Positivos_{grupo}_{etiqueta}.xlsx"


def excel_grupo(df: pd.DataFrame, grupo: str) -> io.BytesIO:
    """XLSX con los positivos de un grupo (con encabezados aunque venga vacío)."""
    datos = df[df["Grupo_Operador"] == grupo] if not df.empty else df
    datos = datos.reindex(columns=COLUMNAS_EXCEL)
    # El teléfono como texto: en número Excel lo muestra en notación científica.
    datos["TELEPHONE"] = datos["TELEPHONE"].map(
        lambda t: "" if pd.isna(t) else str(int(t))
    )
    # Celular sin el prefijo de marcación (9157 / 95).
    datos["Celular"] = datos["TELEPHONE"].str[-10:]
    bio = io.BytesIO()
    with pd.ExcelWriter(bio, engine="openpyxl") as writer:
        datos.to_excel(writer, index=False, sheet_name=grupo[:31])
        hoja = writer.sheets[grupo[:31]]
        for celdas in hoja.columns:
            ancho = max(len(str(c.value or "")) for c in celdas)
            hoja.column_dimensions[celdas[0].column_letter].width = min(ancho + 2, 45)
    bio.seek(0)
    return bio


def zip_grupos(df: pd.DataFrame, etiqueta: str) -> io.BytesIO:
    """ZIP con un XLSX por grupo que tenga positivos."""
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as zf:
        for fila in resumen_por_grupo(df):
            if fila["total"]:
                zf.writestr(
                    nombre_archivo(etiqueta, fila["grupo"]),
                    excel_grupo(df, fila["grupo"]).getvalue(),
                )
    bio.seek(0)
    return bio
