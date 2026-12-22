"""Reporte diario de acuerdos de ayer por operador (bcrodriguez 10/12/2026).

Automatiza lo que el área hacía a mano cada mañana: correr la consulta de acuerdos del mes
(consultas/reporte_acuerdos_ayer.sql), pasarla a Excel, armar una tabla dinámica (filas =
Operado_Por__c; valores = cuenta y suma de Vr_Cuota_Inicial; filtro = Fecha_Acuerdo_de_Pago__c
de ayer) y enviarla por correo a las 7:00.

- Regla del área: la Vr_Cuota_Inicial que viene en 0 (o vacía) se reemplaza por el
  Vr_Total_Acuerdo__c del mismo acuerdo antes de armar la tabla (corregir_cuota_inicial).
- El Excel trae la hoja «Tabla dinámica» con una tabla dinámica de verdad de Excel (se puede
  cambiar el filtro a otro día del mes, mover campos…), armada con openpyxl, sin necesitar Excel
  en el PC que envía: Excel la recalcula al abrir (refreshOnLoad) y las celdas ya traen los
  valores para la vista protegida del adjunto, el celular y la vista previa de Gmail. La hoja
  «Datos» = la consulta completa del mes con la cuota ya corregida (origen de la tabla).
- El cuerpo del correo trae la misma tabla (operador, acuerdos, suma de la cuota inicial).

Job reporte_acuerdos en app.py (cambio 14/12/2026): cada hora a las y «minuto» (15) desde «hora»
(7:15) hasta la última antes de hora_limite (18:15). El de las 7:15 trae el cierre de AYER; los
demás, los acuerdos de HOY hasta esa hora (corte). Revisa cada 10 min: cada turno sale una vez
dentro de su hora; máximo INTENTOS_DIA intentos por turno (estado en cache/reporte_acuerdos/estado.json). Solo corre donde
config.json tiene "reporte_acuerdos" con activo = true; nunca en la copia de prueba. Solo lee
BigQuery (~0,5 GB por corrida: la consulta filtra por la partición del mes).

CLI (no importa backend ni arranca el scheduler):
  python reporte_acuerdos.py excel  [--fecha AAAA-MM-DD] [--salida archivo.xlsx]
  python reporte_acuerdos.py enviar [--fecha AAAA-MM-DD] [--prueba]
--fecha = el día del reporte (por defecto ayer); --prueba = solo al remitente, «(PRUEBA)» en el asunto.
"""
import json
import logging
import os
from datetime import date, datetime, timedelta
from html import escape
from io import BytesIO

import pandas as pd
import pytz

logger = logging.getLogger(__name__)

RAIZ = os.path.dirname(os.path.abspath(__file__))
CONSULTA = os.path.join(RAIZ, "consultas", "reporte_acuerdos_ayer.sql")
ESTADO = os.path.join(RAIZ, "cache", "reporte_acuerdos", "estado.json")
TZ = pytz.timezone("America/Bogota")
INTENTOS_DIA = 3

COL_FECHA = "Fecha_Acuerdo_de_Pago__c"
COL_OPERADOR = "Operado_Por__c"
COL_CUOTA = "Vr_Cuota_Inicial"
COL_TOTAL = "Vr_Total_Acuerdo__c"
COLS_PESOS = ("Capital", "Vr_Total_Acuerdo__c", "Vr_Cuota_Inicial", "Vr_Cuota_Mensual__c", "Recaudo")
SIN_OPERADOR = "(en blanco)"   # lo que muestra Excel para el operador vacío
OPERADORES_EXCLUIDOS = {"QNT_INSOLVENCIA"}   # no van en el reporte (bcrodriguez 17/12/2026)
TITULO_CUENTA = f"Cuenta de {COL_CUOTA}"
TITULO_SUMA = f"Suma de {COL_CUOTA}"


# ─── Configuración ──────────────────────────────────────────────────────────

def leer_config(config: dict) -> dict:
    """Sección "reporte_acuerdos" de config.json: activo, para y cc (correos), dias (0 = lunes;
    por defecto todos), hora (del envío, 7) y hora_limite (después ya no lo manda, 11), usuario y
    clave_app (Gmail; si faltan, los de la sección "gmail")."""
    r = dict((config or {}).get("reporte_acuerdos") or {})
    g = (config or {}).get("gmail") or {}
    r["activo"] = bool(r.get("activo"))
    r["para"] = [x.strip() for x in r.get("para") or [] if str(x).strip()]
    r["cc"] = [x.strip() for x in r.get("cc") or [] if str(x).strip()]
    r["dias"] = r.get("dias") if r.get("dias") is not None else [0, 1, 2, 3, 4, 5, 6]
    r["hora"] = int(r.get("hora") if r.get("hora") is not None else 7)
    r["hora_limite"] = int(r.get("hora_limite") if r.get("hora_limite") is not None else 19)
    r["minuto"] = int(r.get("minuto") if r.get("minuto") is not None else 15)
    r["usuario"] = (r.get("usuario") or g.get("usuario") or "").strip()
    r["clave_app"] = (r.get("clave_app") or g.get("clave_app") or "").replace(" ", "")
    return r


def dia_del_reporte(hoy: date) -> date:
    return hoy - timedelta(days=1)


def leer_estado(ruta: str = ESTADO) -> dict:
    try:
        with open(ruta, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def guardar_estado(estado: dict, ruta: str = ESTADO) -> None:
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(estado, f, ensure_ascii=False, indent=1)


def turno(ahora: datetime) -> str:
    """El turno horario del envío: «AAAA-MM-DD HH»."""
    return ahora.strftime("%Y-%m-%d %H")


def toca_ahora(cfg: dict, ahora: datetime, estado: dict) -> bool:
    """Activo, día permitido, hora entre hora y hora_limite, ya pasó el minuto, y este turno aún
    no salió ni se agotaron sus intentos."""
    if not cfg["activo"] or ahora.weekday() not in cfg["dias"]:
        return False
    if not (cfg["hora"] <= ahora.hour < cfg["hora_limite"]) or ahora.minute < cfg["minuto"]:
        return False
    if estado.get("turno") == turno(ahora):
        return not estado.get("enviado") and int(estado.get("intentos") or 0) < INTENTOS_DIA
    return True


# ─── Datos ──────────────────────────────────────────────────────────────────

def consultar(client, dia: date) -> pd.DataFrame:
    """Acuerdos del mes de `dia` (la consulta del área; @dia solo fija el mes)."""
    from google.cloud import bigquery
    with open(CONSULTA, encoding="utf-8") as f:
        sql = f.read()
    cfg = bigquery.QueryJobConfig(query_parameters=[bigquery.ScalarQueryParameter("dia", "DATE", dia)])
    df = client.query(sql, job_config=cfg).to_dataframe(create_bqstorage_client=False)
    return quitar_excluidos(df)


def quitar_excluidos(df: pd.DataFrame) -> pd.DataFrame:
    """Quita los operadores que no van en el reporte (correo, resumen del mes y Excel)."""
    if COL_OPERADOR not in df.columns:
        return df
    op = df[COL_OPERADOR].astype("string").str.strip().str.upper()
    return df[~op.isin(OPERADORES_EXCLUIDOS).fillna(False)].reset_index(drop=True)


def corregir_cuota_inicial(df: pd.DataFrame) -> pd.Series:
    """Vr_Cuota_Inicial en 0 o vacía → Vr_Total_Acuerdo__c (en el mismo df). Devuelve la máscara
    de las filas cambiadas."""
    cambiar = df[COL_CUOTA].isna() | (df[COL_CUOTA] == 0)
    df.loc[cambiar, COL_CUOTA] = df.loc[cambiar, COL_TOTAL]
    return cambiar


def del_dia(df: pd.DataFrame, dia: date) -> pd.Series:
    """Máscara de los acuerdos con Fecha_Acuerdo_de_Pago__c = dia (viene como texto AAAA-MM-DD)."""
    return df[COL_FECHA].astype("string").str[:10] == dia.isoformat()


def _orden(valores) -> list:
    """Como ordena Excel la tabla: sin distinguir mayúsculas, el vacío al final."""
    textos = sorted({str(v) for v in valores if not pd.isna(v)}, key=str.casefold)
    return textos + ([None] if any(pd.isna(v) for v in valores) else [])


def resumen_operadores(df_dia: pd.DataFrame) -> list:
    """[{operador, acuerdos, cuota}] en el orden de la tabla dinámica (operador vacío al final).
    acuerdos = cuántas cuotas iniciales hay (Cuenta), cuota = su suma, como en Excel."""
    filas = []
    for op in _orden(df_dia[COL_OPERADOR].tolist()):
        sub = df_dia[df_dia[COL_OPERADOR].isna()] if op is None else df_dia[df_dia[COL_OPERADOR] == op]
        filas.append({"operador": op, "acuerdos": int(sub[COL_CUOTA].notna().sum()),
                      "cuota": float(sub[COL_CUOTA].sum())})
    return filas


def resumen_correo(df: pd.DataFrame, dia: date) -> list:
    """Filas del cuerpo del correo: cada operador con acuerdos en el mes hasta `dia` (incluido),
    con lo de ese día (0 si no tuvo) y lo del mes. Mismo orden que la tabla dinámica."""
    fechas = df[COL_FECHA].astype("string").str[:10]
    mes, ayer = df[fechas <= dia.isoformat()], df[fechas == dia.isoformat()]

    def de(sub, op):
        return sub[sub[COL_OPERADOR].isna()] if op is None else sub[sub[COL_OPERADOR] == op]

    filas = []
    for op in _orden(mes[COL_OPERADOR].tolist()):
        a, m = de(ayer, op), de(mes, op)
        filas.append({"operador": op,
                      "acuerdos": int(a[COL_CUOTA].notna().sum()), "cuota": float(a[COL_CUOTA].sum()),
                      "acuerdos_mes": int(m[COL_CUOTA].notna().sum()), "cuota_mes": float(m[COL_CUOTA].sum())})
    return filas


def calcular(client, dia: date, corte: str = None) -> dict:
    """corte = «HH:MM» cuando `dia` es hoy (día en curso, parcial)."""
    df = consultar(client, dia)
    cambiadas = corregir_cuota_inicial(df)
    hoy = del_dia(df, dia)
    filas = resumen_operadores(df[hoy])
    fechas = df[COL_FECHA].astype("string").str[:10]
    otros_dias = fechas[(fechas < dia.isoformat())]
    correo = resumen_correo(df, dia)
    return {
        "dia": dia, "corte": corte, "df": df, "filas": filas, "filas_correo": correo,
        "total_acuerdos": sum(f["acuerdos"] for f in filas),
        "total_cuota": sum(f["cuota"] for f in filas),
        "mes_acuerdos": sum(f["acuerdos_mes"] for f in correo),
        "mes_cuota": sum(f["cuota_mes"] for f in correo),
        # promedio diario de los OTROS días del mes con acuerdos (antes de `dia`), para comparar
        "promedio_otros_dias": (len(otros_dias) / otros_dias.nunique()) if len(otros_dias) else None,
        "cuota_cambiada": int((cambiadas & hoy).sum()),
        "acuerdos_mes": len(df),
        "generado": datetime.now(TZ).strftime("%Y-%m-%d %H:%M"),
    }


# ─── Excel con tabla dinámica ───────────────────────────────────────────────

def _celda(v):
    if v is None or (not isinstance(v, (str, bytes)) and pd.isna(v)):
        return None
    if hasattr(v, "item"):   # tipos de numpy → Python
        return v.item()
    return v


def _items_cache(serie: pd.Series, con_items: bool):
    """sharedItems del campo en la caché. Los campos de filtro/filas llevan la lista de valores
    (las posiciones que usan la tabla y el filtro); los demás solo describen el tipo."""
    from openpyxl.pivot.cache import SharedItems
    from openpyxl.pivot.fields import Missing, Text
    nulos = serie.isna()
    hay_nulos = True if bool(nulos.any()) else None
    resto = serie[~nulos]
    if con_items:
        orden = _orden(serie.tolist())
        campos = [Missing() if v is None else Text(v=v) for v in orden]
        return SharedItems(_fields=campos, containsBlank=hay_nulos), orden
    if resto.empty:
        return SharedItems(containsNonDate=False, containsString=False, containsBlank=True), None
    if pd.api.types.is_numeric_dtype(serie) and not pd.api.types.is_bool_dtype(serie):
        numeros = [float(v) for v in resto]
        return SharedItems(containsSemiMixedTypes=False, containsString=False, containsNumber=True,
                           containsInteger=True if all(n.is_integer() for n in numeros) else None,
                           minValue=min(numeros), maxValue=max(numeros), containsBlank=hay_nulos), None
    largo = True if any(len(str(v)) > 255 for v in resto) else None
    return SharedItems(containsBlank=hay_nulos, longText=largo), None


def _tabla_dinamica(df: pd.DataFrame, ref_origen: str, dia_txt: str, filas: list):
    """Definición de la tabla dinámica (y su caché) sobre la hoja Datos: filtro = la fecha del
    reporte, filas = operador, valores = cuenta y suma de la cuota inicial."""
    from openpyxl.pivot.cache import CacheDefinition, CacheField, CacheSource, WorksheetSource
    from openpyxl.pivot.fields import Index
    from openpyxl.pivot.table import (DataField, FieldItem, Location, PageField, PivotField,
                                      PivotTableStyle, RowColField, RowColItem, TableDefinition)
    cols = list(df.columns)
    i_fecha, i_op, i_cuota = cols.index(COL_FECHA), cols.index(COL_OPERADOR), cols.index(COL_CUOTA)
    campos_cache, campos_tabla, orden = [], [], {}
    for i, c in enumerate(cols):
        con_items = i in (i_fecha, i_op)
        items, orden[i] = _items_cache(df[c], con_items)
        campos_cache.append(CacheField(name=c, numFmtId=0, sharedItems=items))
        if con_items:
            campos_tabla.append(PivotField(
                axis="axisPage" if i == i_fecha else "axisRow", showAll=False, sortType="ascending",
                items=[FieldItem(x=k, sd=None) for k in range(len(orden[i]))] + [FieldItem(t="default", sd=None)]))
        else:
            campos_tabla.append(PivotField(showAll=False, dataField=True if i == i_cuota else None))

    cache = CacheDefinition(
        cacheSource=CacheSource(type="worksheet", worksheetSource=WorksheetSource(ref=ref_origen, sheet="Datos")),
        cacheFields=campos_cache, refreshOnLoad=True, saveData=False,
        createdVersion=6, refreshedVersion=6, minRefreshableVersion=3)

    pos_op = {v: k for k, v in enumerate(orden[i_op])}
    filas_tabla = [RowColItem(x=[Index(v=pos_op[f["operador"]])]) for f in filas]
    filas_tabla.append(RowColItem(t="grand", x=[Index(v=0)]))
    tabla = TableDefinition(
        name="TablaAcuerdos", cacheId=1, dataCaption="Valores", rowHeaderCaption="Operador",
        updatedVersion=6, minRefreshableVersion=3, createdVersion=6, useAutoFormatting=True,
        itemPrintTitles=True, indent=0, outline=True, outlineData=True, multipleFieldFilters=False,
        applyNumberFormats=False, applyBorderFormats=False, applyFontFormats=False,
        applyPatternFormats=False, applyAlignmentFormats=False, applyWidthHeightFormats=True,
        # La misma disposición que deja Excel al refrescarla (fila «Valores», encabezados, datos):
        # así no se mueve nada al abrirla. Verificado con Excel 10/12/2026.
        location=Location(ref=f"A3:C{5 + len(filas)}", firstHeaderRow=1, firstDataRow=2,
                          firstDataCol=1, rowPageCount=1, colPageCount=1),
        pivotFields=campos_tabla,
        rowFields=[RowColField(x=i_op)], rowItems=filas_tabla,
        colFields=[RowColField(x=-2)],
        colItems=[RowColItem(x=[Index(v=0)]), RowColItem(i=1, x=[Index(v=1)])],
        pageFields=[PageField(fld=i_fecha, item=orden[i_fecha].index(dia_txt), hier=-1)],
        dataFields=[DataField(name=TITULO_CUENTA, fld=i_cuota, subtotal="count", baseField=0, baseItem=0),
                    DataField(name=TITULO_SUMA, fld=i_cuota, subtotal="sum", baseField=0, baseItem=0, numFmtId=3)],
        pivotTableStyleInfo=PivotTableStyle(name="PivotStyleLight16", showRowHeaders=True, showColHeaders=True,
                                            showRowStripes=False, showColStripes=False, showLastColumn=True),
    )
    tabla.cache = cache
    return tabla


def armar_excel(d: dict) -> bytes:
    """Hoja «Tabla dinámica» (la tabla de ayer) + hoja «Datos» (todos los acuerdos del mes)."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
    df, filas, dia_txt = d["df"], d["filas"], d["dia"].isoformat()
    wb = Workbook()
    wt = wb.active
    wt.title = "Tabla dinámica"
    wd = wb.create_sheet("Datos")

    cols = list(df.columns)
    wd.append(cols)
    for fila in df.itertuples(index=False):
        wd.append([_celda(v) for v in fila])
    negrita_blanca, relleno = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F4E78")
    for celda in wd[1]:
        celda.font, celda.fill = negrita_blanca, relleno
    for j, c in enumerate(cols, start=1):
        letra = get_column_letter(j)
        formato = "#,##0" if c in COLS_PESOS else ("0.0" if c == "Porcentaje_pago" else None)
        if formato:
            for (celda,) in wd.iter_rows(min_row=2, min_col=j, max_col=j):
                celda.number_format = formato
        ancho = max([len(c)] + [len(str(v)) for v in df[c].head(200).tolist() if not pd.isna(v)])
        wd.column_dimensions[letra].width = min(max(ancho + 2, 10), 45)
    ultima = f"{get_column_letter(len(cols))}{len(df) + 1}"
    wd.freeze_panes = "A2"
    wd.auto_filter.ref = f"A1:{ultima}"

    wt["A1"], wt["B1"] = COL_FECHA, dia_txt
    wt["A1"].font = Font(bold=True)
    if not filas:
        wt["A3"] = f"No hubo acuerdos con {COL_FECHA} = {dia_txt}."
    else:
        wt["B3"] = "Valores"
        wt["A4"], wt["B4"], wt["C4"] = "Operador", TITULO_CUENTA, TITULO_SUMA
        for r, f in enumerate(filas, start=5):
            wt.cell(r, 1, f["operador"] if f["operador"] is not None else SIN_OPERADOR)
            wt.cell(r, 2, f["acuerdos"])
            wt.cell(r, 3, f["cuota"]).number_format = "#,##0"
        r = 5 + len(filas)
        wt.cell(r, 1, "Total general").font = Font(bold=True)
        wt.cell(r, 2, d["total_acuerdos"]).font = Font(bold=True)
        wt.cell(r, 3, d["total_cuota"]).number_format = "#,##0"
        wt.cell(r, 3).font = Font(bold=True)
        wt.add_pivot(_tabla_dinamica(df, f"A1:{ultima}", dia_txt, filas))
    wt.column_dimensions["A"].width = max([26] + [len(str(f["operador"] or "")) + 2 for f in filas])
    wt.column_dimensions["B"].width = 26
    wt.column_dimensions["C"].width = 24

    salida = BytesIO()
    wb.save(salida)
    return salida.getvalue()


# ─── Correo ─────────────────────────────────────────────────────────────────

def _pesos(v: float) -> str:
    return "$" + f"{v:,.0f}".replace(",", ".")


def _num(v: int) -> str:
    return f"{v:,}".replace(",", ".")


def _acuerdos(n: int) -> str:
    return f"{_num(n)} acuerdo{'' if n == 1 else 's'}"


def nombre_excel(d: dict) -> str:
    return f"Acuerdos_{d['dia'].isoformat()}.xlsx"


DIAS_SEMANA = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
MESES = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre",
         "octubre", "noviembre", "diciembre")


def _fecha_larga(dia: date) -> str:
    return f"{DIAS_SEMANA[dia.weekday()]} {dia.strftime('%d/%m/%Y')}"


def _titulo(d: dict) -> str:
    if d.get("corte"):
        return f"Acuerdos de hoy {_fecha_larga(d['dia'])} hasta las {d['corte']} por operador"
    return f"Acuerdos del {_fecha_larga(d['dia'])} por operador"


def asunto(d: dict) -> str:
    base = _titulo(d)
    if not d["filas"]:
        return f"{base}: no hubo acuerdos"
    return f"{base}: {_acuerdos(d['total_acuerdos'])} · {_pesos(d['total_cuota'])} de cuota inicial"


def _nota_cuota(d: dict) -> str:
    if not d["cuota_cambiada"]:
        return ""
    return (f"{_num(d['cuota_cambiada'])} de los {_num(d['total_acuerdos'])} acuerdos del día venían con cuota "
            f"inicial en 0; para ellos se tomó el valor total del acuerdo.")


def _comparacion(d: dict) -> str:
    """«34 % más que el promedio de los demás días del mes con acuerdos (48)»; vacío el día 1."""
    prom = d.get("promedio_otros_dias")
    if d.get("corte") or not prom or not d["filas"]:
        return ""
    dif = d["total_acuerdos"] / prom - 1
    if abs(dif) < 0.05:
        como = "en línea con"
    else:
        como = f"{abs(dif) * 100:.0f} % {'más' if dif > 0 else 'menos'} que"
    return f"{como} el promedio diario del resto del mes ({prom:.0f})"


def _lineas_resumen(d: dict) -> list:
    mes = MESES[d["dia"].month - 1]
    if d["filas"]:
        ayer = f"{_acuerdos(d['total_acuerdos'])} · {_pesos(d['total_cuota'])} de cuota inicial"
        if _comparacion(d):
            ayer += f"; {_comparacion(d)}"
    else:
        ayer = "no hubo acuerdos"
    cuando = f"Hoy {_fecha_larga(d['dia'])} hasta las {d['corte']}" if d.get("corte") else f"El {_fecha_larga(d['dia'])}"
    lineas = [f"{cuando}: {ayer}."]
    if d["mes_acuerdos"]:
        lineas.append(f"En {mes} hasta ese día: {_acuerdos(d['mes_acuerdos'])} · "
                      f"{_pesos(d['mes_cuota'])} de cuota inicial.")
    return lineas


def texto(d: dict) -> str:
    lineas = _lineas_resumen(d) + [""]
    for f in d["filas_correo"]:
        lineas.append(f"- {f['operador'] or SIN_OPERADOR}: día {_num(f['acuerdos'])} · {_pesos(f['cuota'])} | "
                      f"mes {_num(f['acuerdos_mes'])} · {_pesos(f['cuota_mes'])}")
    if _nota_cuota(d):
        lineas += ["", _nota_cuota(d)]
    lineas += ["", f"Adjunto: {nombre_excel(d)}, con la tabla dinámica (filtro = el día del reporte; se puede "
               f"cambiar a cualquier día del mes) y la hoja Datos con los {_num(d['acuerdos_mes'])} acuerdos del mes."]
    return "\n".join(lineas)


def documento_html(d: dict) -> str:
    dia = d["dia"].strftime("%d/%m/%Y")
    mes = MESES[d["dia"].month - 1]
    td = "padding:4px 10px;border-bottom:1px solid #e3e7ee;text-align:right"
    sep = "border-left:2px solid #c9d3e0"
    th = "padding:6px 10px;text-align:right"
    tabla = ""
    if d["filas_correo"]:
        cuerpo = "".join(
            f"<tr><td style='{td};text-align:left'>{escape(f['operador'] or SIN_OPERADOR)}</td>"
            f"<td style='{td}'>{_num(f['acuerdos']) if f['acuerdos'] else '–'}</td>"
            f"<td style='{td}'>{_pesos(f['cuota']) if f['acuerdos'] else '–'}</td>"
            f"<td style='{td};{sep};color:#5b6577'>{_num(f['acuerdos_mes'])}</td>"
            f"<td style='{td};color:#5b6577'>{_pesos(f['cuota_mes'])}</td></tr>" for f in d["filas_correo"])
        tot = "padding:6px 10px;text-align:right"
        tabla = (
            "<table style='border-collapse:collapse;font-size:13px'>"
            f"<tr style='background:#1f4e78;color:#fff'><th style='padding:6px 10px'></th>"
            f"<th colspan='2' style='padding:6px 10px;text-align:center'>{escape(dia)}</th>"
            f"<th colspan='2' style='padding:6px 10px;text-align:center;{sep}'>{escape(mes.capitalize())} hasta ese día</th></tr>"
            f"<tr style='background:#2e6299;color:#fff'><th style='padding:6px 10px;text-align:left'>Operador</th>"
            f"<th style='{th}'>Acuerdos</th><th style='{th}'>Cuota inicial</th>"
            f"<th style='{th};{sep}'>Acuerdos</th><th style='{th}'>Cuota inicial</th></tr>{cuerpo}"
            f"<tr style='font-weight:700;background:#eef2f7'><td style='padding:6px 10px'>Total general</td>"
            f"<td style='{tot}'>{_num(d['total_acuerdos'])}</td><td style='{tot}'>{_pesos(d['total_cuota'])}</td>"
            f"<td style='{tot};{sep}'>{_num(d['mes_acuerdos'])}</td><td style='{tot}'>{_pesos(d['mes_cuota'])}</td></tr></table>")
    resumen = "".join(f"<div>{escape(x)}</div>" for x in _lineas_resumen(d))
    nota = f"<div style='color:#5b6577;margin-top:8px'>{escape(_nota_cuota(d))}</div>" if _nota_cuota(d) else ""
    return f"""<!DOCTYPE html><html><body style="font-family:Segoe UI,Arial,sans-serif;color:#1d2433;font-size:13px">
<div style="font-size:16px;font-weight:700">{escape(_titulo(d))}</div>
<div style="margin:4px 0 12px">{resumen}</div>
{tabla}
{nota}
<div style="color:#5b6577;font-size:11px;margin-top:10px">Adjunto: {escape(nombre_excel(d))}, con la tabla dinámica
(filtro {COL_FECHA} = {escape(d['dia'].isoformat())}, filas = operador, cuenta y suma de {COL_CUOTA}; se puede cambiar el
filtro a cualquier día del mes) y la hoja Datos con los {_num(d['acuerdos_mes'])} acuerdos del mes. La cuota inicial en 0 se
reemplaza por el valor total del acuerdo. Generado por Omnic el {escape(d['generado'])}.</div>
</body></html>"""


def enviar(client, cfg: dict, dia: date, sufijo_asunto: str = "", para: list = None, corte: str = None) -> dict:
    """Calcula, arma el Excel y lo envía. `para` reemplaza a cfg["para"] (pruebas). Lanza
    ValueError si falta la cuenta de Gmail o los destinatarios."""
    import informe_marcador as im
    destino = para if para is not None else cfg["para"]
    if not cfg["usuario"] or not cfg["clave_app"]:
        raise ValueError("Falta usuario/clave_app de Gmail en config.json (reporte_acuerdos o gmail)")
    if not destino:
        raise ValueError("Sin destinatarios (reporte_acuerdos.para en config.json)")
    d = calcular(client, dia, corte)
    excel = armar_excel(d)
    cco = [] if para is not None else cfg["cc"]
    msg_para = destino + cco   # _enviar no tiene CC: van en Para con los demás
    im._enviar(cfg, msg_para, asunto(d), sufijo_asunto, texto(d), documento_html(d), excel, nombre_excel(d))
    return {"dia": dia.isoformat(), "acuerdos": d["total_acuerdos"], "cuota": d["total_cuota"],
            "destinatarios": len(msg_para)}


def corrida_programada(obtener_cliente, config: dict, ahora: datetime, ruta_estado: str = ESTADO):
    """La corrida del job: None si no toca; si toca, envía y devuelve el texto para el log.
    obtener_cliente() da el cliente de BigQuery (solo se pide si toca enviar).
    Cuenta el intento ANTES de enviar: si Omnic se cae a mitad, no se repite sin límite."""
    cfg = leer_config(config)
    estado = leer_estado(ruta_estado)
    if not toca_ahora(cfg, ahora, estado):
        return None
    t = turno(ahora)
    if estado.get("turno") != t:
        estado = {"turno": t, "dia": ahora.date().isoformat(), "enviado": False, "intentos": 0}
    estado["intentos"] = int(estado.get("intentos") or 0) + 1
    guardar_estado(estado, ruta_estado)
    try:
        if ahora.hour == cfg["hora"]:   # el primero del día: cierre de ayer
            hecho = enviar(obtener_cliente(), cfg, dia_del_reporte(ahora.date()))
        else:                            # los demás: hoy hasta esta hora
            hecho = enviar(obtener_cliente(), cfg, ahora.date(), corte=ahora.strftime("%H:%M"))
    except Exception as e:
        estado["ultimo_error"] = str(e)[:300]
        guardar_estado(estado, ruta_estado)
        raise
    # "turno" del estado = la hora del ENVÍO (lo que mira toca_ahora); el día del reporte va aparte.
    estado.update(enviado=True, hora=ahora.strftime("%H:%M:%S"), ultimo_error=None,
                  dia_reporte=hecho["dia"], acuerdos=hecho["acuerdos"], cuota=hecho["cuota"],
                  destinatarios=hecho["destinatarios"])
    guardar_estado(estado, ruta_estado)
    return (f"📧 Reporte de acuerdos del {hecho['dia']}: {hecho['acuerdos']} acuerdos, "
            f"cuota inicial {_pesos(hecho['cuota'])}, a {hecho['destinatarios']} destinatario(s)")


# ─── CLI ────────────────────────────────────────────────────────────────────

def _main(argv=None) -> int:
    import argparse
    p = argparse.ArgumentParser(description="Reporte diario de acuerdos de ayer por operador")
    p.add_argument("accion", choices=("excel", "enviar"))
    p.add_argument("--fecha", help="día del reporte AAAA-MM-DD (por defecto ayer)")
    p.add_argument("--salida", help="ruta del Excel (accion excel)")
    p.add_argument("--prueba", action="store_true", help="enviar solo al remitente, con (PRUEBA)")
    a = p.parse_args(argv)
    dia = (datetime.strptime(a.fecha, "%Y-%m-%d").date() if a.fecha
           else dia_del_reporte(datetime.now(TZ).date()))
    from conexion_bigquery import get_bigquery_client
    client = get_bigquery_client()
    if a.accion == "excel":
        d = calcular(client, dia)
        salida = a.salida or os.path.join(os.path.expanduser("~"), "Downloads", nombre_excel(d))
        with open(salida, "wb") as f:
            f.write(armar_excel(d))
        print(texto(d))
        print(f"\nExcel: {salida}")
        return 0
    with open(os.path.join(RAIZ, "config.json"), encoding="utf-8") as f:
        cfg = leer_config(json.load(f))
    if a.prueba:
        hecho = enviar(client, cfg, dia, "(PRUEBA)", para=[cfg["usuario"]])
    else:
        hecho = enviar(client, cfg, dia)
        ahora = datetime.now(TZ)
        if dia == dia_del_reporte(ahora.date()):
            # El de hoy ya salió a mano: el job de Omnic no lo repite (misma marca que corrida_programada).
            guardar_estado({"turno": turno(ahora), "dia": ahora.date().isoformat(), "enviado": True, "intentos": 1, "manual": True,
                            "hora": ahora.strftime("%H:%M:%S"), "dia_reporte": hecho["dia"],
                            "acuerdos": hecho["acuerdos"], "cuota": hecho["cuota"],
                            "destinatarios": hecho["destinatarios"]})
    print(f"Enviado: {hecho}")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
