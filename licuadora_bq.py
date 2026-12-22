"""
licuadora_bq.py — consultas, archivos y cargues de la licuadora (jcdelgadillo 13/11/2026).

Las reglas están en licuadora.py (puro). Aquí: las consultas de los notebooks de Colab con el mes
como variable, la carpeta de cada mes (datos/licuadora/AAAA-MM, fuera de git porque tiene datos de
clientes), el Excel para la aprobación, la lectura del Excel aprobado y la publicación
(Excel de mensajería, Campanas.Campanas_licuadora_AAAAMM y el BPM).

El cliente de BigQuery llega como parámetro. La copia de prueba no escribe en BigQuery ni en el BPM.

CLI (Omnic puede estar corriendo; solo lee BigQuery y deja archivos en la carpeta del mes):
    python licuadora_bq.py calcular [--sin-temporal]
"""

import io
import json
import os
import threading
from datetime import date, datetime

import pandas as pd
import pytz

import licuadora as L

P = "capable-arbor-209819"
COLOMBIA = pytz.timezone("America/Bogota")
CARPETA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "datos", "licuadora")

ARCHIVO_PROPUESTA = "propuesta.parquet"
ARCHIVO_APROBADO = "aprobado.parquet"
ARCHIVO_FINAL = "final.parquet"
ARCHIVO_ESTADO = "estado.json"
_lock_estado = threading.Lock()


# ---------------------------------------------------------------- mes y carpeta

def hoy() -> date:
    return datetime.now(COLOMBIA).date()


def mes_actual() -> str:
    return f"{hoy():%Y-%m}"


def inicio_mes(mes: str) -> str:
    return f"{mes}-01"


def sufijo(mes: str) -> str:
    return mes.replace("-", "")


def mes_anterior(mes: str) -> tuple:
    a, m = (int(x) for x in mes.split("-"))
    return (a - 1, 12) if m == 1 else (a, m - 1)


def tabla_final(mes: str) -> str:
    return f"{P}.Campanas.Campanas_licuadora_{sufijo(mes)}"


def tabla_temporal(mes: str, dia: date) -> str:
    return f"{P}.Temporal.propuesta_descuento_licuadora_{L.nombre_mes(int(mes[5:]))}_{dia:%Y%m%d}"


def carpeta_mes(mes: str) -> str:
    ruta = os.path.join(CARPETA, mes)
    os.makedirs(ruta, exist_ok=True)
    return ruta


def ruta(mes: str, archivo: str) -> str:
    return os.path.join(carpeta_mes(mes), archivo)


def nombre_excel_aprobacion(mes: str) -> str:
    return f"Licuadora_{L.nombre_mes(int(mes[5:]))}_{mes[:4]}_para_aprobacion.xlsx"


EXCELS_MENSAJERIA = {
    "externos": "Excel 1 - Mensajeria Licuadora Satelites Externos - GACS.xlsx",
    "internos": "Excel 2 - Mensajeria Licuadora Satelites Internos - Membresia.xlsx",
    "consolidado": "Excel 3 - Mensajeria Licuadora CONSOLIDADO.xlsx",
}


def leer_estado(mes: str) -> dict:
    try:
        with open(ruta(mes, ARCHIVO_ESTADO), encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {}


def guardar_estado(mes: str, **cambios) -> dict:
    with _lock_estado:
        e = leer_estado(mes)
        e.update(cambios)
        tmp = ruta(mes, ARCHIVO_ESTADO + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(e, f, ensure_ascii=False, indent=1, default=str)
        os.replace(tmp, ruta(mes, ARCHIVO_ESTADO))
        return e


def parametros(mes: str) -> dict:
    return {**L.PARAMETROS_DEFECTO, **leer_estado(mes).get("parametros", {})}


# ---------------------------------------------------------------- consultas

def sql_clientes() -> str:
    return f"""
SELECT A.Contacto__c, B.ID_Cliente__c, A.Entidad_principal AS Entidad_contacto__c, A.Operado_Por__c,
       A.Saldo_Capital_cliente AS Vr_Capital_Deuda__c
FROM `{P}.Campanas.Campanas_intradia` A
LEFT JOIN `{P}.Tablas_Reporteria.maestra_clientes` B ON A.Contacto__c = B.Contacto__c"""


def sql_perfil(mes: str) -> str:
    """Perfil del cliente (segmentación, buró, castigo). Igual al notebook; mes anterior bien calculado."""
    a, m = mes_anterior(mes)
    return f"""
WITH TAB1 AS (
  SELECT CAST(TIPO_ID AS STRING) AS TIPO_ID, CAST(IDENTIFICACION AS STRING) AS IDENTIFICACION,
         COSALDO_TOT_CLIE_ACT * 1000 AS COSALDO_TOT_CLIE_ACT, COACIERTA_MAS, fecha_hoy
  FROM (SELECT *, ROW_NUMBER() OVER (PARTITION BY TIPO_ID, IDENTIFICACION ORDER BY fecha_hoy DESC) AS rn
        FROM `{P}.modelo_datos_QNT.maestra_buro`) WHERE rn = 1
),
TAB2 AS (
  SELECT CAST(TIPO_ID AS STRING) AS TIPO_ID, CAST(IDENTIFICACION AS STRING) AS IDENTIFICACION,
         COSALDO_TOT_CLIE_ACT * 1000 AS COSALDO_TOT_CLIE_ACT, Rango_acierta AS COACIERTA_MAS, fecha_hoy
  FROM (SELECT *, ROW_NUMBER() OVER (PARTITION BY TIPO_ID, IDENTIFICACION ORDER BY fecha_hoy DESC) AS rn
        FROM `{P}.modelo_datos_QNT.PowerSet`) WHERE rn = 1
),
TAB_UNION AS (
  SELECT * FROM (
    SELECT *, ROW_NUMBER() OVER (PARTITION BY TIPO_ID, IDENTIFICACION ORDER BY fecha_hoy DESC) AS rn2
    FROM (SELECT * FROM TAB1 UNION ALL SELECT * FROM TAB2))
  WHERE rn2 = 1
)
SELECT ci.localizado_historico AS gestion_cliente, a.Contacto__c, c.ID_Cliente__c, b.Telefono_1, b.Email_1,
       d.COACIERTA_MAS, a.Estrategia_def, a.perfil AS Perfil__c, b.Entidad_Principal AS Entidad__c,
       b.Saldo_Capital_cliente, b.Saldo_Total_cliente, b.Saldo_Pagado_cliente, b.Altura_mora, b.Mareigua,
       b.Judicializado__c, b.Etapa_Judicial__c, b.SubEtapa_Judicial__c, e.tiempo_castigo, f.persona_juridica
FROM `{P}.ML_conjunto_datos.Perfil_clientes` AS a
INNER JOIN `{P}.Campanas.Campanas_intradia` AS b ON a.Contacto__c = b.Contacto__c
LEFT JOIN `{P}.Tablas_Reporteria.maestra_clientes` AS c ON a.Contacto__c = c.Contacto__c
LEFT JOIN TAB_UNION AS d ON c.Id_Cliente__c = d.Identificacion
LEFT JOIN (
  SELECT Contacto__c,
         CASE WHEN DATE_DIFF(CURRENT_DATE(), CAST(MIN(Fecha_Castigo__c) AS DATE), YEAR) < 2 THEN '<2'
              WHEN DATE_DIFF(CURRENT_DATE(), CAST(MIN(Fecha_Castigo__c) AS DATE), YEAR) < 7 THEN '2-7'
              ELSE '>7' END AS tiempo_castigo
  FROM `{P}.Tablas_Reporteria.maestra_producto` GROUP BY Contacto__c) e ON e.Contacto__c = a.Contacto__c
LEFT JOIN (
  SELECT Contacto__c, CASE WHEN Tipo_ID__c = '3' THEN 'JURIDICO' ELSE 'NATURAL' END AS persona_juridica
  FROM `{P}.Tablas_Reporteria.maestra_clientes`) f ON a.Contacto__c = f.Contacto__c
LEFT JOIN `{P}.Tablas_Mensuales.Campanas_intradia_{a}_{m:02d}` AS ci ON ci.Contacto__c = a.Contacto__c"""


SQL_REGLAS = f"SELECT * FROM `{P}.riesgos.Parametro_descuentos`"
SQL_CUPOS = f"SELECT * FROM `{P}.riesgos.Parametro_cupos`"
SQL_ENTIDADES = f"SELECT * FROM `{P}.riesgos.Parametro_entidades`"
SQL_ML = f"""SELECT * EXCEPT(entidad, plazo), UPPER(entidad) AS entidad, CAST(plazo AS INT64) AS plazo
FROM `{P}.Produccion.maestra_parametros_ofertas`
WHERE usuario = 'salesforce' AND tipo_cartera = 'propia' AND nivel IN ('1_3','2','3','4','5','6','7','8','9')"""


def _lista(valores) -> str:
    return ", ".join("'" + v.replace("'", "''") + "'" for v in valores)


def sql_estacion(mes: str) -> str:
    """Paso 2: clientes que pueden recibir oferta este mes, con su estación."""
    ini = inicio_mes(mes)
    return f"""
SELECT a.*
FROM `{P}.Operacion_Analitica.Seguimiento_Intensidad_Estacion` a
WHERE a.Contacto__c NOT IN (SELECT Contacto__c FROM `{P}.Campanas.Campanas_intradia` WHERE Altura_mora = -99)
  AND a.Contacto__c NOT IN (SELECT Contacto__c FROM `{P}.Campanas.Campanas_intradia` WHERE Altura_mora = 0)
  AND a.Contacto__c NOT IN (SELECT Contacto__c FROM `{P}.Campanas.Campanas_intradia`
                            WHERE Fecha_Acuerdo_de_Pago__c_1 >= '{ini}')
  AND a.Contacto__c NOT IN (SELECT Contacto__c FROM `{P}.Campanas.Campanas_intradia` WHERE Recaudo_Mes_Actual > 0)
  AND NOT EXISTS (SELECT 1 FROM `{P}.SalesForce.Gestion_Oportunidad__c` G
                  WHERE G.Contacto__c = a.Contacto__c
                    AND G.Explicacion__c IN ('Otras Prioridades - Negociación', 'Otras prioridades')
                    AND DATE(G.Fecha_Gestion__c) >= DATE('{ini}'))
  AND EXISTS (SELECT 1 FROM `{P}.Campanas.Campanas_intradia` CI
              WHERE CI.Contacto__c = a.Contacto__c
                AND (CAST(CI.Judicializado__c AS STRING) IS NULL OR LOWER(CAST(CI.Judicializado__c AS STRING)) = 'false')
                AND CI.Operado_Por__c IS NOT NULL
                AND CI.Operado_Por__c NOT IN ({_lista(L.OPERADORES_EXCLUIDOS)}))"""


def sql_campos(mes: str) -> str:
    """Pasos 3 y 5: elegibles hoy (sin pago ni acuerdo del mes…) con los campos de mensajería."""
    ini = inicio_mes(mes)
    return f"""
WITH base AS (
  SELECT a.Contacto__c, a.Operado_Por__c, a.email_1 AS correo, a.Telefono_1 AS celular,
         a.Entidad_principal AS entidad, a.Saldo_Total_cliente, a.Name, a.CANAL_LEY, a.LEY_CONTACTO,
         a.localizado_historico, a.Fecha_Ultimo_contacto, a.TiempoCastigo__c, a.Judicializado__c,
         a.Etapa_Judicial__c, c.Estacion_Actual
  FROM `{P}.Campanas.Campanas_intradia` a
  LEFT JOIN `{P}.Operacion_Analitica.Seguimiento_Intensidad_Estacion` c ON a.Contacto__c = c.Contacto__c
  WHERE (a.Altura_mora != -99 OR a.Altura_mora IS NULL)
    AND (DATE(a.Fecha_Ultimo_Pago) < DATE '{ini}' OR a.Fecha_Ultimo_Pago IS NULL)
    AND a.Operado_Por__c NOT IN ({_lista(L.OPERADORES_EXCLUIDOS)})
    AND IFNULL(REPLACE(a.Entidad_principal, ' ', ''), '') NOT IN ({_lista(L.ENTIDADES_EXCLUIDAS)})
    AND (DATE(a.Fecha_Acuerdo_de_Pago__c_1) < DATE '{ini}' OR a.Fecha_Acuerdo_de_Pago__c_1 IS NULL)
    AND NOT EXISTS (SELECT 1 FROM `{P}.SalesForce.Gestion_Oportunidad__c` G
                    WHERE G.Contacto__c = a.Contacto__c
                      AND G.Explicacion__c IN ('Otras Prioridades - Negociación', 'Otras prioridades')
                      AND DATE(G.Fecha_Gestion__c) >= DATE '{ini}')
)
SELECT * FROM base
QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Fecha_Ultimo_contacto DESC NULLS LAST) = 1"""


SQL_TODOS_INTRADIA = f"SELECT DISTINCT Contacto__c FROM `{P}.Campanas.Campanas_intradia` WHERE Contacto__c IS NOT NULL"


def _df(client, sql: str, intentos: int = 3) -> pd.DataFrame:
    """Lectura con reintento: un corte de red (SSL EOF, conexión cerrada) no tumba todo el cálculo.
    Solo lecturas (SELECT): repetirlas no cambia nada."""
    import time
    import requests
    for n in range(1, intentos + 1):
        try:
            return client.query(sql).result().to_dataframe(create_bqstorage_client=False)
        except (requests.exceptions.ConnectionError, ConnectionError) as e:
            if n == intentos:
                raise
            print(f"⚠️ [LICUADORA] Corte de red leyendo BigQuery (intento {n}/{intentos}): {e}. Reintento en {5 * n} s")
            time.sleep(5 * n)


def quitar_filtro_cartera(client, df: pd.DataFrame) -> tuple:
    """
    Filtro de cartera de Omnic (filtro_cartera.py, regla de CLAUDE.md para toda base que se carga o
    envía): Mantenimiento con asesor de confirmación o mora -99, Mantenimiento/Jurídico con etapa
    judicial cerrada y todo cliente con recaudo este mes. Devuelve (df sin ellos, {motivo: n}).
    Si no se puede leer lanza ErrorFiltroCartera: el cálculo o la publicación se cancelan.
    """
    import filtro_cartera
    excluidos = filtro_cartera.cargar_excluidos(client)
    clave = df["Contacto__c"].astype(str).str.strip()
    motivos = clave.map(excluidos)
    quitados = {str(k): int(v) for k, v in motivos.dropna().value_counts().items()}
    return df[motivos.isna()].reset_index(drop=True), quitados


# ---------------------------------------------------------------- paso 1: calcular

def calcular(client, mes: str, avance=lambda texto: None, subir_temporal=True, copia_prueba=False) -> dict:
    """Pasos 1 y 2 → propuesta.parquet + Excel para la aprobación (+ tabla Temporal como antes)."""
    t0 = datetime.now()
    avance("Leyendo el intradía y el perfil de los clientes…")
    clientes = _df(client, sql_clientes())
    perfil = _df(client, sql_perfil(mes))
    avance("Leyendo los parámetros de Riesgos…")
    reglas, cupos, entidades, ml = (_df(client, s) for s in (SQL_REGLAS, SQL_CUPOS, SQL_ENTIDADES, SQL_ML))
    avance("Calculando la oferta de cada cliente…")
    propuesta, conteo = L.calcular_ofertas(clientes, perfil, reglas, cupos, entidades, ml)
    del clientes, perfil
    avance("Filtrando clientes (estación, acuerdos y pagos del mes)…")
    estacion = _df(client, sql_estacion(mes))
    propuesta, conteo2 = L.filtrar_clientes(propuesta, estacion)
    conteo.update(conteo2)
    avance("Aplicando el filtro de cartera…")
    propuesta, quitados = quitar_filtro_cartera(client, propuesta)
    conteo["sin_filtro_cartera"] = len(propuesta)
    conteo["filtro_cartera_motivos"] = quitados
    propuesta["Hoja"] = propuesta["Operado_Por__c"].map(L.hoja_de)
    propuesta.to_parquet(ruta(mes, ARCHIVO_PROPUESTA), index=False)

    temporal = None
    if subir_temporal and not copia_prueba:
        avance("Guardando la propuesta en BigQuery (Temporal)…")
        temporal = tabla_temporal(mes, hoy())
        client.load_table_from_dataframe(propuesta.drop(columns="Hoja"), temporal,
                                         job_config=_reemplazar(), timeout=CARGA_SEGUNDOS).result(timeout=CARGA_SEGUNDOS)

    avance("Armando el Excel para la aprobación…")
    escribir_excel_aprobacion(propuesta, ruta(mes, nombre_excel_aprobacion(mes)), parametros(mes))
    resumen = resumen_propuesta(propuesta)
    guardar_estado(mes, calculo={
        "fecha": datetime.now(COLOMBIA).strftime("%Y-%m-%d %H:%M"), "clientes": len(propuesta),
        "suma_propuesta": float(propuesta["Vr_Propuesta_Nueva"].sum()), "conteo": conteo,
        "por_hoja": resumen["por_hoja"], "por_operador": resumen["por_operador"],
        "temporal": temporal, "archivo": nombre_excel_aprobacion(mes),
        "segundos": round((datetime.now() - t0).total_seconds()),
    }, aprobacion=None, publicacion=None)
    return leer_estado(mes)["calculo"]


# Tiempo límite de cada carga a BigQuery: sin él un corte de red la dejaba colgada para siempre
# (10/12/2026: 25 min sin avanzar). Las cargas son WRITE_TRUNCATE: repetirlas no duplica nada.
CARGA_SEGUNDOS = 300


def _reemplazar():
    from google.cloud import bigquery
    return bigquery.LoadJobConfig(write_disposition="WRITE_TRUNCATE")


def resumen_propuesta(df: pd.DataFrame) -> dict:
    por_op = (df.groupby(["Hoja", "Operado_Por__c"])
                .agg(clientes=("Contacto__c", "size"), oferta=("Vr_Propuesta_Nueva", "sum"),
                     capital=("Saldo_Capital_cliente", "sum"))
                .reset_index().sort_values(["Hoja", "clientes"], ascending=[True, False]))
    por_hoja = df.groupby("Hoja").agg(clientes=("Contacto__c", "size"), oferta=("Vr_Propuesta_Nueva", "sum")).reset_index()
    return {"por_operador": por_op.to_dict("records"), "por_hoja": por_hoja.to_dict("records")}


# ---------------------------------------------------------------- Excel para la aprobación

def escribir_excel_aprobacion(propuesta: pd.DataFrame, destino: str, param: dict) -> None:
    """
    Mismo formato que la revisión de octubre (una hoja por grupo) para que Comercial solo cambie la
    columna verde. Viene llena con la propuesta de Analítica; la columna con cargo es fórmula y usa
    la hoja Parámetros (al subir, Omnic la recalcula con sus propios parámetros).
    """
    import xlsxwriter
    from xlsxwriter.utility import xl_col_to_name

    wb = xlsxwriter.Workbook(destino, {"constant_memory": True, "nan_inf_to_errors": True})
    f_head = wb.add_format({"bold": True, "bg_color": "#DFE4EA", "border": 1, "text_wrap": True, "valign": "top"})
    f_verde_h = wb.add_format({"bold": True, "bg_color": "#63AD22", "font_color": "#000000", "border": 1, "text_wrap": True, "valign": "top"})
    f_verde = wb.add_format({"bg_color": "#E3F4D3", "num_format": "#,##0"})
    f_num = wb.add_format({"num_format": "#,##0"})
    f_pct = wb.add_format({"num_format": "0.0%"})
    f_bold = wb.add_format({"bold": True})

    hp = wb.add_worksheet("Parámetros")
    hp.set_column(0, 0, 34); hp.set_column(1, 1, 18); hp.set_column(2, 2, 70)
    filas_param = [
        ("% GACS + IVA (externos)", float(param["gac"]), f_pct, "Se suma a la oferta aprobada de la hoja Externos."),
        ("Umbral membresía", float(param["umbral_membresia"]), f_num, "Oferta aprobada ≤ umbral → membresía baja; si no, alta."),
        ("Membresía baja", float(param["membresia_baja"]), f_num, ""),
        ("Membresía alta", float(param["membresia_alta"]), f_num, ""),
    ]
    hp.write(0, 0, "Licuadora — instrucciones", f_bold)
    hp.write(1, 0, "Cambie solo la columna VERDE de cada hoja (oferta sobre capital, sin GACS, IVA ni membresía).")
    hp.write(2, 0, "Para quitar un cliente, borre su fila. No cambie el nombre de las hojas ni de las columnas.")
    for i, (txt, val, fmt, nota) in enumerate(filas_param):
        hp.write(4 + i, 0, txt); hp.write(4 + i, 1, val, fmt); hp.write(4 + i, 2, nota)
    ref = {"gac": "'Parámetros'!$B$5", "umbral": "'Parámetros'!$B$6", "baja": "'Parámetros'!$B$7", "alta": "'Parámetros'!$B$8"}

    base = ["Contacto__c", "ID_Cliente__c", "Operado_Por__c", "Entidad_contacto__c", "Saldo_Capital_cliente",
            "Saldo_Total_cliente", "Saldo_Pagado_cliente", "tiempo_castigo", "Judicializado__c", "Etapa_Judicial__c",
            "SubEtapa_Judicial__c", "Altura_mora", "Vr_Propuesta_Nueva", "Recuperacion", "Num_Barridos_mes",
            "num_contacto_titular_mes", "Gestion_Mes", "Contacto_Mes", "Capital", "Vr_Total_Acuerdo__c", "Venta",
            "Cuota_Inicial", "Valor_Pago_Producto", "Estacion_Inicio_Mes", "Estacion_Actual"]
    base = [c for c in base if c in propuesta.columns]
    i_cap = base.index("Saldo_Capital_cliente")
    for hoja in L.HOJAS:
        d = propuesta[propuesta["Hoja"] == hoja]
        if d.empty:
            continue
        ws = wb.add_worksheet(hoja)
        col_ap = len(base)
        cols = base + [L.COL_APROBADO[hoja], "% sobre capital", L.COL_CON_CARGO[hoja]]
        for j, c in enumerate(cols):
            ws.write(0, j, c, f_verde_h if j == col_ap else f_head)
        ws.set_row(0, 45)
        ws.set_column(0, len(base) - 1, 14)
        ws.set_column(col_ap, col_ap + 2, 18)
        ws.freeze_panes(1, 1)
        L_ap, L_cap = xl_col_to_name(col_ap), xl_col_to_name(i_cap)
        valores = d[base].astype(object).where(d[base].notna(), None).itertuples(index=False, name=None)
        for i, (fila, ap) in enumerate(zip(valores, d["Vr_Propuesta_Nueva"].round(0)), start=1):
            for j, v in enumerate(fila):
                if v is None:
                    continue
                if isinstance(v, (bool,)):
                    ws.write_boolean(i, j, v)
                elif isinstance(v, (int, float)):
                    ws.write_number(i, j, float(v), f_pct if base[j] == "Recuperacion" else None)
                else:
                    ws.write_string(i, j, str(v))
            ws.write_number(i, col_ap, float(ap), f_verde)
            n = i + 1
            # Fórmula + su resultado ya calculado: sin el resultado, la vista previa de Drive/Gmail, Excel en
            # el celular o en vista protegida y pandas muestran 0 (xlsxwriter no calcula).
            cap = fila[i_cap] or 0
            pct = float(ap) / cap if cap else 0
            ws.write_formula(i, col_ap + 1, f"=IFERROR({L_ap}{n}/{L_cap}{n},0)", f_pct, pct)
            if hoja == L.HOJA_EXTERNOS:
                cargo = float(ap) * (1 + float(param["gac"]))
                ws.write_formula(i, col_ap + 2, f"={L_ap}{n}*(1+{ref['gac']})", f_num, cargo)
            else:
                memb = param["membresia_baja"] if float(ap) <= float(param["umbral_membresia"]) else param["membresia_alta"]
                cargo = float(ap) + float(memb)
                ws.write_formula(i, col_ap + 2, f"={L_ap}{n}+IF({L_ap}{n}<={ref['umbral']},{ref['baja']},{ref['alta']})", f_num, cargo)
        ws.autofilter(0, 0, len(d), len(cols) - 1)
    wb.close()


# ---------------------------------------------------------------- paso 2: subir el aprobado

def leer_excel_aprobado(contenido: bytes, mes: str) -> dict:
    """Lee el Excel aprobado, valida y lo compara con la propuesta. Guarda aprobado.parquet."""
    libro = pd.read_excel(io.BytesIO(contenido), sheet_name=None, engine="openpyxl",
                          dtype={"Contacto__c": str, "Operado_Por__c": str})
    aprobado, avisos = L.leer_hojas_aprobadas(libro)
    propuesta = None
    if os.path.exists(ruta(mes, ARCHIVO_PROPUESTA)):
        propuesta = pd.read_parquet(ruta(mes, ARCHIVO_PROPUESTA))
    sin_operador = aprobado["Operado_Por__c"].str.upper().isin(["", "NAN", "NONE", "<NA>"])
    if sin_operador.any() and propuesta is not None:
        ops = propuesta.set_index("Contacto__c")["Operado_Por__c"]
        aprobado.loc[sin_operador, "Operado_Por__c"] = aprobado.loc[sin_operador, "Contacto__c"].map(ops).fillna("")
    comparacion = L.comparar_con_propuesta(aprobado, propuesta)

    param = parametros(mes)
    final = L.aplicar_cargos(aprobado, param)
    n = int((final["Cargo_calculado_por"] == "omnic").sum())
    if n:
        avisos.append(f"{n:,} clientes no traen en el Excel el valor con GACS o membresía (columna borrada o "
                      f"fórmulas sin calcular): se calcularon con los parámetros del mes. Para usar el cálculo de "
                      f"Carolina en todos, abre el Excel en Excel, guárdalo y vuelve a subirlo.".replace(",", "."))
    aprobado.to_parquet(ruta(mes, ARCHIVO_APROBADO), index=False)
    por_hoja = (final.groupby("Hoja").agg(clientes=("Contacto__c", "size"), bruto=("valor_oferta_bruto", "sum"),
                                          con_cargo=("Valor_oferta", "sum")).reset_index().to_dict("records"))
    ejemplo = final.groupby("Hoja").head(1)[["Hoja", "Operado_Por__c", "Campana_Accion__c"]].to_dict("records")
    info = {"fecha": datetime.now(COLOMBIA).strftime("%Y-%m-%d %H:%M"), "clientes": len(aprobado),
            "cargo_de_excel": int((final["Cargo_calculado_por"] == "excel").sum()), "cargo_de_omnic": n,
            "avisos": avisos, "comparacion": comparacion, "por_hoja": por_hoja, "ejemplos": ejemplo}
    guardar_estado(mes, aprobacion=info, publicacion=None)
    return info


# ---------------------------------------------------------------- publicar

def preparar_final(client, mes: str, avance=lambda t: None) -> tuple:
    """Aprobado + cargos + texto, solo los que hoy siguen pudiendo recibir oferta; Excel 1, 2 y 3."""
    aprobado = pd.read_parquet(ruta(mes, ARCHIVO_APROBADO))
    final = L.aplicar_cargos(aprobado, parametros(mes))
    final, _ = quitar_filtro_cartera(client, final)
    avance("Revisando quién sigue pudiendo recibir oferta hoy…")
    campos = _df(client, sql_campos(mes))
    campos["Contacto__c"] = campos["Contacto__c"].astype(str).str.strip()
    antes = len(final)
    cons = (final.rename(columns={"Operado_Por__c": "Operado_Por__c_x"})
                 .merge(campos.rename(columns={"Operado_Por__c": "Operado_Por__c_y"}), on="Contacto__c", how="inner"))
    if "Fecha_Ultimo_contacto" in cons.columns:
        cons["Fecha_Ultimo_contacto"] = pd.to_datetime(cons["Fecha_Ultimo_contacto"], errors="coerce", utc=True).dt.tz_localize(None)
    final = final[final["Contacto__c"].isin(cons["Contacto__c"])].reset_index(drop=True)
    final.to_parquet(ruta(mes, ARCHIVO_FINAL), index=False)

    avance("Armando los Excel de mensajería…")
    externos = cons["Hoja"] == L.HOJA_EXTERNOS
    for clave, d in (("externos", cons[externos]), ("internos", cons[~externos]), ("consolidado", cons)):
        d[L.COLUMNAS_MENSAJERIA].to_excel(ruta(mes, EXCELS_MENSAJERIA[clave]), index=False, engine="xlsxwriter")
    return final, {"aprobados": antes, "elegibles": len(final), "salieron": antes - len(final)}


def info_tabla(client, tabla: str):
    try:
        t = client.get_table(tabla)
        return {"filas": t.num_rows, "modificada": t.modified.astimezone(COLOMBIA).strftime("%Y-%m-%d %H:%M")}
    except Exception:
        return None


def subir_bigquery(client, mes: str, final: pd.DataFrame) -> dict:
    tabla = tabla_final(mes)
    client.load_table_from_dataframe(L.tabla_licuadora(final), tabla, job_config=_reemplazar(),
                                     timeout=CARGA_SEGUNDOS).result(timeout=CARGA_SEGUNDOS)
    return {"tabla": tabla.replace(P + ".", ""), "filas": len(final)}


def leer_todos_intradia(client) -> pd.Series:
    return _df(client, SQL_TODOS_INTRADIA)["Contacto__c"]


# ---------------------------------------------------------------- CLI

if __name__ == "__main__":
    import argparse
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Licuadora: calcular la propuesta del mes (solo lee BigQuery)")
    ap.add_argument("accion", choices=["calcular"])
    ap.add_argument("--sin-temporal", action="store_true", help="no guardar la propuesta en Temporal")
    args = ap.parse_args()
    from conexion_bigquery import get_bigquery_client
    from modo_prueba import es_copia_prueba
    r = calcular(get_bigquery_client(), mes_actual(), avance=print, subir_temporal=not args.sin_temporal,
                 copia_prueba=es_copia_prueba())
    print(json.dumps({k: r[k] for k in ("clientes", "conteo", "por_hoja", "segundos")}, ensure_ascii=False, indent=1, default=str))
