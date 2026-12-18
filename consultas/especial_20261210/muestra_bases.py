"""Muestra para revisar a mano: por campaña, la descripción deducida, lo que traía la base frente al
resto del operador y la lista de clientes cargados con sus datos (sin teléfonos). Lee la caché de
inferir_filtros.py (cache/inferir_filtros_muestra.parquet)."""
import sys
from pathlib import Path
RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ)); sys.path.insert(0, str(Path(__file__).resolve().parent))
import db_dtypes  # noqa: F401 (fechas de BigQuery en el parquet)
import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
import inferir_filtros as inf

df = pd.read_parquet(RAIZ / "cache" / "inferir_filtros_muestra.parquet")
for c in inf.CATEGORICAS + list(inf.MESES_COL):
    df[c] = df[c].astype("string")
_hf = RAIZ / "cache" / "inferir_filtros_muestra.hermanas.pkl"
_if = RAIZ / "cache" / "inferir_filtros_muestra.inicios.pkl"
if _if.exists():
    inf.INICIO.update(pd.read_pickle(_if))
reglas = inf.resumir(df, 0, verbose=False, herm=pd.read_pickle(_hf) if _hf.exists() else None,
                     excl=inf.excl_cache(df)).set_index("campana_id")
# descripción exacta si la campaña salió de una tarea de Analítica (>= 90 % de sus clientes en la tarea)
from datetime import date
import tareas_analitica as ta
from conexion_bigquery import get_bigquery_client
_cli = get_bigquery_client()
_ids = list(reglas.index)
tar = ta.de_tareas(_cli, _ids, date(2026, 12, 1)).set_index("campana_id")
rec = ta.recicladas(_cli, [i for i in _ids if not (i in tar.index and tar.loc[i, "es_de_analitica"])], date(2026, 12, 1))
rec = rec.set_index("campana_id") if len(rec) else rec

def final(cid):
    r = reglas.loc[cid]
    if cid in tar.index and tar.loc[cid, "es_de_analitica"]:
        t = tar.loc[cid]
        return ("Tarea de Analítica (exacta)", t.descripcion_tarea, t.pct_campana_en_tarea,
                f"{t.pct_campana_en_tarea:.0f}% de los clientes de la campaña están en la tarea «{t.tarea}» "
                f"({t.tarea_usuario}, {t.tarea_fecha}); la campaña lleva el {t.pct_tarea_cargada:.0f}% de esa tarea.")
    if len(rec) and cid in rec.index and rec.loc[cid, "pct_reciclado"] >= ta.MINIMO:
        x = rec.loc[cid]
        return ("Bases de Analítica reutilizadas", x.descripcion_reciclada, x.pct_reciclado,
                f"{x.pct_reciclado:.0f}% de los clientes salen de esas tareas de Analítica anteriores.")
    return ("Deducida de los clientes", r.regla_deducida, r.pct_cargado_de_los_que_cumplen,
            f"De todos los clientes del operador que cumplen la descripción, se cargó el "
            f"{r.pct_cargado_de_los_que_cumplen:.0f}% (alto = la descripción explica la base).")

def rango_saldo(x):
    if pd.isna(x): return "sin dato"
    for lim, t in [(1e6, "< 1 M"), (5e6, "1–5 M"), (10e6, "5–10 M"), (20e6, "10–20 M"), (50e6, "20–50 M")]:
        if x < lim: return t
    return "50 M o más"

def mes(s):
    if s in ("NUNCA", "(vacío)") or pd.isna(s): return "sin contacto desde jun-2025"
    a, m = str(s).split("-"); return f"{inf.MES_ES[int(m) - 1]} {a}"

df["Saldo capital"] = df["saldo_capital"].map(rango_saldo)
df["Mes último contacto titular"] = df["mes_ult_contacto"].map(mes)
df["Mes última gestión"] = df["mes_ult_gestion"].map(mes)
df["Venía de otro predictivo (7 días)"] = df["predictivo_7d"].map({"True": "sí", "False": "no"})
df["Positivo IVR últimos 3 días"] = df["positivo_ivr_3d"].map({"True": "sí", "False": "no"})
df["Positivo IVR el mismo día"] = df["positivo_ivr_mismo_dia"].map({"True": "sí", "False": "no"})
df["Caído"] = df["es_caido"].map({"True": "sí", "False": "no"})
df["Barridos en noviembre"] = pd.cut(df["barridos_mes_ant"], [-1, 0, 4, 8, 12, 16, 20, 999],
                                     labels=["0", "1–4", "5–8", "9–12", "13–16", "17–20", "más de 20"]).astype(str)
DIM = {"Operador": "operador", "Estado (localizado histórico)": "localizado_historico",
       "Mes último contacto titular": "Mes último contacto titular",
       "Explicación último contacto titular": "ult_expl_titular", "Saldo capital": "Saldo capital",
       "Etapa judicial": "etapa_judicial", "Estado último acuerdo": "ult_acuerdo_estado",
       "Mes última gestión": "Mes última gestión", "Positivo IVR últimos 3 días": "Positivo IVR últimos 3 días",
       "Venía de otro predictivo (7 días)": "Venía de otro predictivo (7 días)", "Intención de pago": "intencion"}
LISTA = {"c": "Contacto__c", "operador": "Operador", "localizado_historico": "Estado",
         "ult_contacto_titular": "Fecha último contacto titular", "ult_expl_titular": "Explicación último contacto titular",
         "ult_resultado": "Resultado última gestión", "ult_gestion": "Fecha última gestión",
         "saldo_capital": "Saldo capital", "altura_mora": "Altura mora", "etapa_judicial": "Etapa judicial",
         "ult_acuerdo_estado": "Estado último acuerdo", "ult_acuerdo_fecha": "Fecha último acuerdo",
         "intencion": "Intención", "barridos_mes_ant": "Barridos en noviembre", "Caído": "Caído",
         "Positivo IVR el mismo día": "Positivo IVR mismo día", "Positivo IVR últimos 3 días": "Positivo IVR 3 días",
         "Venía de otro predictivo (7 días)": "Otro predictivo 7 días"}

salida = Path.home() / "Downloads" / "muestra_bases_cargadas_jud.xlsx"
azul = PatternFill("solid", fgColor="DDEBF7")
with pd.ExcelWriter(salida, engine="openpyxl") as w:
    res = reglas.reset_index()[["campana_id", "nombre", "base_en_universo", "regla_deducida", "cobertura_base",
                                "pct_cargado_de_los_que_cumplen", "pct_cargado_entre_las_partes",
                                "quien_quedo_fuera", "pct_cargado_sin_los_excluidos"]].copy()
    res["pct_final"] = res[["pct_cargado_de_los_que_cumplen", "pct_cargado_entre_las_partes",
                            "pct_cargado_sin_los_excluidos"]].max(axis=1)
    fin = res["campana_id"].map(final)
    res["Tarea de Analítica (comparación)"] = fin.map(lambda x: x[1] if x[0] != "Deducida de los clientes" else "(no salió de una tarea)")
    res["% de la campaña en la tarea"] = fin.map(lambda x: x[2] if x[0] != "Deducida de los clientes" else None)
    res = res.rename(columns={"campana_id": "ID campaña", "nombre": "Campaña", "base_en_universo": "Clientes cargados",
                              "regla_deducida": "Descripción de la base",
                              "cobertura_base": "% de la base que cumple la descripción",
                              "pct_cargado_de_los_que_cumplen": "% cargado de los que cumplen la descripción",
                              "pct_cargado_entre_las_partes": "% cargado contando todas las partes de la lista",
                              "quien_quedo_fuera": "Quién quedó por fuera (de los que cumplen la descripción)",
                              "pct_cargado_sin_los_excluidos": "% cargado sin los que quedaron por fuera",
                              "pct_final": "% cargado explicado (el mejor de los anteriores)"})
    res.to_excel(w, sheet_name="Resumen", index=False)
    for cid, d in df.groupby("id"):
        b, nombre = d[d.en_base], d.nombre.iloc[0]
        hoja = f"{cid}"
        filas = []
        for titulo, col in DIM.items():
            pb = b[col].fillna("(vacío)").value_counts(normalize=True)
            pu = d[~d.en_base][col].fillna("(vacío)").value_counts(normalize=True)
            for v, p in pb.head(8).items():
                filas.append({"Dato": titulo, "Valor": v, "% en la base cargada": round(100 * p, 1),
                              "% en el resto del operador": round(100 * pu.get(v, 0), 1)})
            filas.append({})
        lista = b[list(LISTA)].rename(columns=LISTA).sort_values("Fecha último contacto titular", ascending=False)
        for c in ["Fecha último contacto titular", "Fecha última gestión", "Fecha último acuerdo"]:
            lista[c] = pd.to_datetime(lista[c]).dt.date
        origen, desc, conf, leer = final(cid)
        r = reglas.loc[cid]
        pd.DataFrame(filas).to_excel(w, sheet_name=hoja, index=False, startrow=4)
        lista.to_excel(w, sheet_name=hoja, index=False, startrow=4, startcol=6)
        ws = w.sheets[hoja]
        ws["A1"] = f"{cid} · {nombre} · {len(b):,} clientes cargados"; ws["A1"].font = Font(bold=True, size=13)
        ws["A2"] = f"Descripción de la base: {r.regla_deducida}"; ws["A2"].font = Font(bold=True)
        ws["A3"] = (f"Se cargó el {r.pct_cargado_de_los_que_cumplen:.0f}% de los clientes del operador que cumplen esta descripción"
                    + (f" ({r.pct_cargado_entre_las_partes:.0f}% contando todas las partes de la lista). " if pd.notna(r.pct_cargado_entre_las_partes) else ". ")
                    + (f"Quién quedó por fuera: {r.quien_quedo_fuera} → sin ellos se cargó el {r.pct_cargado_sin_los_excluidos:.0f}%. " if r.quien_quedo_fuera else "")
                    + (f"Comparación — {origen} ({conf:.0f}%): {desc}" if origen != "Deducida de los clientes" else "No salió de una tarea de Analítica.")
                    + " Izquierda: qué traía la base frente al resto del operador. Derecha: los clientes cargados.")
        for celda in ws[5]:
            if celda.value: celda.font = Font(bold=True); celda.fill = azul; celda.alignment = Alignment(wrap_text=True)
        for i, ancho in enumerate([30, 40, 12, 12, 2, 2] + [20] * len(LISTA), 1):
            ws.column_dimensions[get_column_letter(i)].width = ancho
        ws.column_dimensions["K"].width = 34; ws.column_dimensions["L"].width = 30
        ws.freeze_panes = "A6"
    w.sheets["Resumen"].column_dimensions["B"].width = 42; w.sheets["Resumen"].column_dimensions["D"].width = 90
    w.sheets["Resumen"].column_dimensions["E"].width = 14; w.sheets["Resumen"].column_dimensions["F"].width = 14
    w.sheets["Resumen"].column_dimensions["G"].width = 80; w.sheets["Resumen"].column_dimensions["H"].width = 14
    for fila in w.sheets["Resumen"].iter_rows(min_row=2):
        for c in fila: c.alignment = Alignment(wrap_text=True, vertical="top")
print(salida)
