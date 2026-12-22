"""
Deducir los filtros con que la operación armó la base de una campaña (jcdelgadillo 10/12/2026).

Idea: la base es un subconjunto del universo de clientes de la operación. Para cada característica
del cliente EN LA FECHA DE LA CAMPAÑA (estado, operador, último contacto, última gestión, acuerdo,
saldo, etapa, llamadas previas...) se compara la base contra el universo: lo que la base tiene
casi siempre (>= COBERTURA) y el universo no (<= SELECTIVO) es un filtro. Se combinan los
filtros y se mide:
  - cobertura: % de la base que cumple la regla (¿la regla describe la base?)
  - precisión: base ÷ clientes del universo que cumplen la regla (¿la regla explica la base o
    quedó algún filtro sin descubrir / se tomó una muestra?)

Uso: python consultas/especial_20261210/inferir_filtros.py 180908 180907 ...
"""
import re
import sys
import time
from datetime import date
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))

import numpy as np
import pandas as pd
from google.cloud import bigquery

from conexion_bigquery import get_bigquery_client

P = "capable-arbor-209819"
COBERTURA = 0.95   # la base cumple el filtro al menos en este %
SELECTIVO = 0.85   # el universo lo cumple a lo sumo en este % (si no, no filtra nada)

SQL = f"""
DECLARE ids ARRAY<STRING> DEFAULT @ids;
WITH base AS (
  SELECT CodCampanna AS id, MIN(Fecha) AS d, TRIM(REGEXP_REPLACE(ANY_VALUE(Nombre), r'\\s+', ' ')) AS nombre,
         ARRAY_AGG(DISTINCT TRIM(Info1) IGNORE NULLS) AS clientes
  FROM `{P}.SalesForce.Campanas_Marcador` WHERE Fecha >= '2026-12-01' AND CodCampanna IN UNNEST(ids) GROUP BY 1
),
intr AS (
  SELECT Contacto__c AS c, ANY_VALUE(Operado_Por__c) AS operador, ANY_VALUE(Estado_Contacto_Inicio_Mes) AS estado_inicio_mes,
         ANY_VALUE(localizado_historico) AS localizado_historico, ANY_VALUE(Etapa_Judicial__c) AS etapa_judicial,
         ANY_VALUE(SubEtapa_Judicial__c) AS subetapa_judicial, ANY_VALUE(Entidad_principal) AS entidad,
         ANY_VALUE(segmentacion_analitica) AS segmento, ANY_VALUE(CAST(nivel_intencion_pago AS STRING)) AS intencion,
         ANY_VALUE(SAFE_CAST(Saldo_Capital_cliente AS FLOAT64)) AS saldo_capital,
         ANY_VALUE(SAFE_CAST(Altura_mora AS FLOAT64)) AS altura_mora, ANY_VALUE(CAST(Etapa_Black AS STRING)) AS etapa_black,
         ANY_VALUE(LEY_CONTACTO) AS ley_contacto, ANY_VALUE(nicho_mes) AS nicho
  FROM `{P}.Campanas.Campanas_intradia` GROUP BY 1
),
-- universo: clientes de los operadores que tienen las bases de la muestra (>= 2 % de alguna)
ops AS (
  SELECT operador FROM (
    SELECT b.id, i.operador, COUNT(*) / ANY_VALUE(ARRAY_LENGTH(b.clientes)) AS p
    FROM base b, UNNEST(b.clientes) c JOIN intr i ON i.c = c GROUP BY 1, 2)
  GROUP BY 1 HAVING MAX(p) >= 0.02
),
dias AS (SELECT DISTINCT d FROM base),
mant AS (SELECT Contacto__c AS c, MAX(SAFE_CAST(Num_Barridos_mes AS INT64)) AS barridos_mes_ant
         FROM `{P}.Tablas_Mensuales.Campanas_intradia___MES_ANT__` GROUP BY 1),
cai AS (SELECT Contacto__c AS c, MIN(Fecha_caida) AS f_caida FROM (
__CAIDOS__
) GROUP BY 1),
uni AS (SELECT i.*, dias.d FROM intr i CROSS JOIN dias WHERE i.operador IN (SELECT operador FROM ops)),
g AS (
  SELECT Contacto__c AS c, DATE(Fecha_Gestion__c, 'America/Bogota') AS f,
         UPPER(TRIM(Estado_Contacto__c)) IN ('CLIENTE CONTACTADO', 'CLIENTE_CONTACTADO') AS titular,
         UPPER(TRIM(Resultado_Principal__c)) AS res, UPPER(TRIM(Explicacion__c)) AS expl, UPPER(TRIM(Canal__c)) AS canal,
         Fecha_Gestion__c AS t
  FROM `{P}.SalesForce.Gestion_Oportunidad__c`
  WHERE Fecha_Gestion__c >= TIMESTAMP('2025-06-01') AND Contacto__c IN (SELECT c FROM uni)
),
gx AS (
  SELECT u.c, u.d,
    MAX(IF(g.titular, g.f, NULL)) AS ult_contacto_titular,
    MAX(g.f) AS ult_gestion,
    ARRAY_AGG(STRUCT(g.res, g.expl, g.canal) ORDER BY g.t DESC LIMIT 1)[SAFE_OFFSET(0)] AS ultima,
    ARRAY_AGG(IF(g.titular, STRUCT(g.res, g.expl), NULL) IGNORE NULLS ORDER BY g.t DESC LIMIT 1)[SAFE_OFFSET(0)] AS ult_titular,
    COUNTIF(g.f >= DATE_SUB(u.d, INTERVAL 30 DAY)) AS gestiones_30d,
    COUNTIF(g.titular) AS contactos_titular_hist
  FROM uni u JOIN g ON g.c = u.c AND g.f < u.d GROUP BY 1, 2
),
ax AS (
  SELECT u.c, u.d, ARRAY_AGG(STRUCT(UPPER(a.Estado__c) AS estado, a.Fecha_Acuerdo_de_Pago AS f) ORDER BY a.CreatedDate DESC LIMIT 1)[SAFE_OFFSET(0)] AS acu,
         COUNT(*) AS acuerdos_hist
  FROM uni u JOIN `{P}.Temporal.Omnic_Acuerdos_Ultima` a ON a.Contacto__c = u.c AND DATE(a.CreatedDate) < u.d GROUP BY 1, 2
),
m AS (
  SELECT DISTINCT TRIM(Info1) AS c, Fecha, CodCampanna, Tipo, resultado, SAFE_CAST(Tiempo_Hablado AS INT64) AS th,
         TRIM(REGEXP_REPLACE(Nombre, r'\\s+', ' ')) AS nom
  FROM `{P}.SalesForce.Campanas_Marcador`
  WHERE Fecha BETWEEN '2026-04-01' AND '2026-12-10' AND TRIM(Info1) IN (SELECT c FROM uni)
),
mx AS (
  SELECT u.c, u.d,
    COUNTIF(m.Fecha BETWEEN DATE_SUB(u.d, INTERVAL 3 DAY) AND DATE_SUB(u.d, INTERVAL 1 DAY)
            AND m.Tipo IN ('Audio', 'Cola', 'ColaOpcion')
            AND m.resultado IN ('Efectiva Audio 1', 'Cola Opcion (Marco 1)', 'Envia WhatsApp', 'Ingreso Cola', 'Predictivo - Contesto Agente')) > 0 AS positivo_ivr_3d,
    COUNTIF(m.Fecha = u.d AND m.Tipo IN ('Audio', 'Cola', 'ColaOpcion')
            AND m.resultado IN ('Efectiva Audio 1', 'Cola Opcion (Marco 1)', 'Envia WhatsApp', 'Ingreso Cola', 'Predictivo - Contesto Agente')) > 0 AS positivo_ivr_mismo_dia,
    COUNTIF(m.Fecha BETWEEN DATE_SUB(u.d, INTERVAL 7 DAY) AND DATE_SUB(u.d, INTERVAL 1 DAY) AND m.Tipo = 'Predictivo') > 0 AS predictivo_7d,
    COUNTIF(m.Fecha BETWEEN DATE_SUB(u.d, INTERVAL 7 DAY) AND DATE_SUB(u.d, INTERVAL 1 DAY) AND m.Tipo IN ('Audio', 'Cola', 'ColaOpcion') AND m.resultado IN ('Efectiva Audio 1', 'Cola Opcion (Marco 1)', 'Envia WhatsApp', 'Ingreso Cola', 'Predictivo - Contesto Agente')) > 0 AS positivo_ivr_7d,
    ARRAY_AGG(IF(m.Fecha BETWEEN DATE_SUB(u.d, INTERVAL 7 DAY) AND DATE_SUB(u.d, INTERVAL 1 DAY) AND m.Tipo IN ('Audio', 'Cola', 'ColaOpcion') AND m.resultado IN ('Efectiva Audio 1', 'Cola Opcion (Marco 1)', 'Envia WhatsApp', 'Ingreso Cola', 'Predictivo - Contesto Agente'), m.nom, NULL)
              IGNORE NULLS ORDER BY m.Fecha DESC LIMIT 1)[SAFE_OFFSET(0)] AS ivr_campana_7d,
    MAX(IF(m.Fecha BETWEEN '2026-04-01' AND '2026-09-30', m.th, NULL)) AS max_hablado_abr_sep,
    MAX(IF(m.Fecha < u.d, m.Fecha, NULL)) AS ult_marcado
  FROM uni u JOIN m ON m.c = u.c AND m.Fecha <= u.d GROUP BY 1, 2
)
SELECT b.id, b.nombre, u.*,
  u.c IN UNNEST(b.clientes) AS en_base,
  gx.ult_contacto_titular, gx.ult_gestion, gx.ultima.res AS ult_resultado, gx.ultima.expl AS ult_explicacion,
  gx.ultima.canal AS ult_canal, gx.ult_titular.res AS ult_res_titular, gx.ult_titular.expl AS ult_expl_titular,
  IFNULL(gx.gestiones_30d, 0) AS gestiones_30d, IFNULL(gx.contactos_titular_hist, 0) AS contactos_titular_hist,
  ax.acu.estado AS ult_acuerdo_estado, ax.acu.f AS ult_acuerdo_fecha, IFNULL(ax.acuerdos_hist, 0) AS acuerdos_hist,
  IFNULL(mx.positivo_ivr_3d, FALSE) AS positivo_ivr_3d, IFNULL(mx.positivo_ivr_mismo_dia, FALSE) AS positivo_ivr_mismo_dia,
  IFNULL(mx.predictivo_7d, FALSE) AS predictivo_7d, mx.max_hablado_abr_sep, mx.ult_marcado,
  IFNULL(mx.positivo_ivr_7d, FALSE) AS positivo_ivr_7d, mx.ivr_campana_7d,
  mant.barridos_mes_ant, cai.f_caida
FROM base b JOIN uni u ON u.d = b.d
LEFT JOIN gx ON gx.c = u.c AND gx.d = u.d
LEFT JOIN ax ON ax.c = u.c AND ax.d = u.d
LEFT JOIN mx ON mx.c = u.c AND mx.d = u.d
LEFT JOIN mant ON mant.c = u.c
LEFT JOIN cai ON cai.c = u.c
"""


def sql_completo(ids_fechas_min) -> str:
    """Pone el mes anterior a la campaña más antigua y la consulta oficial de caídos (sin límite de antigüedad)."""
    from datetime import timedelta
    mes_ant = (ids_fechas_min.replace(day=1) - timedelta(days=1)).strftime("%Y_%m")
    cai = (RAIZ / "consultas" / "catalogo" / "caidos.sql").read_text(encoding="utf-8")
    cai = "\n".join(l for l in cai.splitlines() if not l.lstrip().startswith("--"))
    cai = cai.replace("@desde", "DATE '2015-01-01'").replace("@hasta", "CURRENT_DATE('America/Bogota')")
    return SQL.replace("__MES_ANT__", mes_ant).replace("__CAIDOS__", cai)

CATEGORICAS = ["operador", "estado_inicio_mes", "localizado_historico", "etapa_judicial", "subetapa_judicial",
               "entidad", "segmento", "intencion", "etapa_black", "ley_contacto", "nicho", "ult_resultado",
               "ult_explicacion", "ult_canal", "ult_res_titular", "ult_expl_titular", "ult_acuerdo_estado",
               "contactado_mes", "positivo_ivr_3d",
               "positivo_ivr_mismo_dia", "predictivo_7d", "con_acuerdo_hist", "hablo_abr_sep",
               "es_caido", "positivo_ivr_7d", "ivr_campana_7d"]
NUMERICAS = {"saldo_capital": 1e6, "altura_mora": 1, "gestiones_30d": 1, "contactos_titular_hist": 1,
             "barridos_mes_ant": 1}
MESES_COL = {"mes_ult_contacto": "último contacto del titular", "mes_ult_gestion": "última gestión",
             "mes_ult_acuerdo": "último acuerdo", "mes_caida": "cayó"}
CONTEXTO = {"predictivo_7d"}   # se informa aparte: es reciclaje de clientes, no un filtro
MES_ES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
          "noviembre", "diciembre"]
REDONDOS = [0, 0.5, 1, 2, 3, 5, 8, 10, 15, 20, 30, 50, 80, 100, 200, 500, 1e4]
NOMBRES = {
    "operador": "operador", "estado_inicio_mes": "estado inicio de mes", "localizado_historico": "localizado histórico",
    "etapa_judicial": "etapa judicial", "subetapa_judicial": "subetapa judicial", "entidad": "entidad",
    "segmento": "segmento", "intencion": "intención", "etapa_black": "etapa black", "ley_contacto": "ley de contacto",
    "nicho": "nicho", "ult_resultado": "resultado última gestión", "ult_explicacion": "explicación última gestión",
    "ult_canal": "canal última gestión", "ult_res_titular": "resultado último contacto titular",
    "ult_expl_titular": "explicación último contacto titular", "ult_acuerdo_estado": "estado último acuerdo",
    "contactado_mes": "contactado en diciembre",
    "positivo_ivr_3d": "positivo IVR últimos 3 días", "positivo_ivr_mismo_dia": "positivo IVR el mismo día",
    "predictivo_7d": "en predictivo últimos 7 días", "con_acuerdo_hist": "ha tenido acuerdo",
    "hablo_abr_sep": "habló con asesor abr–sep", "saldo_capital": "saldo capital (M)", "altura_mora": "altura mora",
    "dias_sin_contacto": "días sin contacto titular", "gestiones_30d": "gestiones últimos 30 días",
    "contactos_titular_hist": "contactos titular desde jun-2025",
    "es_caido": "caído (acuerdo incumplido, regla oficial)", "positivo_ivr_7d": "respondió el IVR en los 7 días anteriores",
    "ivr_campana_7d": "IVR que respondió", "barridos_mes_ant": "barridos en noviembre",
}


def preparar(df):
    df = df.copy()
    for c in ["ult_contacto_titular", "ult_gestion", "ult_acuerdo_fecha", "d"]:
        df[c] = pd.to_datetime(df[c])
    mes = lambda s: s.dt.strftime("%Y-%m").fillna("NUNCA")
    df["mes_ult_contacto"] = mes(df["ult_contacto_titular"])
    df["mes_ult_gestion"] = mes(df["ult_gestion"])
    df["mes_ult_acuerdo"] = mes(df["ult_acuerdo_fecha"])
    df["f_caida"] = pd.to_datetime(df["f_caida"])
    df["es_caido"] = df["f_caida"] < df["d"]
    df["mes_caida"] = mes(df["f_caida"].where(df["es_caido"]))
    df["contactado_mes"] = df["ult_contacto_titular"] >= df["d"].dt.to_period("M").dt.start_time
    df["dias_sin_contacto"] = (df["d"] - df["ult_contacto_titular"]).dt.days
    df["con_acuerdo_hist"] = df["acuerdos_hist"] > 0
    df["hablo_abr_sep"] = df["max_hablado_abr_sep"].fillna(0) > 20
    for c in CATEGORICAS:
        df[c] = df[c].astype("string").fillna("(vacío)").replace("", "(vacío)")
    return df


def filtro_categorico(b, u, col):
    """Menor conjunto de valores que cubre >= COBERTURA de la base, si el universo no lo cubre."""
    vc = b[col].value_counts(normalize=True)
    vals, acum = [], 0.0
    for v, p in vc.items():
        vals.append(v); acum += p
        if acum >= COBERTURA:
            break
    # un valor muy marcado (>= 85 % de la base y 10 veces más que en el resto) vale aunque no llegue a 95 %
    v0, p0 = vc.index[0], vc.iloc[0]
    pu0 = (u[col] == v0).mean()
    if COBERTURA > p0 >= 0.85 and p0 >= 10 * pu0:
        return {"col": col, "tipo": "en", "vals": [v0], "cob": p0, "uni": pu0, "lift": p0 / max(pu0, 1e-9)}
    if len(vals) > 6:
        return None
    pu = u[col].isin(vals).mean()
    if pu > SELECTIVO:
        return None
    if acum < COBERTURA:
        return None
    return {"col": col, "tipo": "en", "vals": vals, "cob": acum, "uni": pu, "lift": acum / max(pu, 1e-9)}


def filtro_numerico(b, u, col):
    xb, xu = b[col].dropna(), u[col]
    if len(xb) < 0.95 * len(b) or xb.empty:
        return None
    esc = NUMERICAS[col]
    lo, hi = xb.quantile(0.01) / esc, xb.quantile(0.99) / esc
    if esc != 1:   # cifras redondas: 2,8–9,9 M → 2–10 M
        lo = max(r for r in REDONDOS if r <= lo)
        hi = min(r for r in REDONDOS if r >= hi)
    else:
        lo, hi = float(np.floor(lo)), float(np.ceil(hi))
    lo, hi = lo * esc, hi * esc
    cob = ((b[col] >= lo) & (b[col] <= hi)).mean()
    pu = ((xu >= lo) & (xu <= hi)).mean()
    if pu > SELECTIVO or cob < 0.9:
        return None
    return {"col": col, "tipo": "rango", "lo": lo, "hi": hi, "cob": cob, "uni": pu, "lift": cob / max(pu, 1e-9)}


def filtro_meses(b, u, col):
    """Ventana continua de meses (la más corta) que cubre >= COBERTURA de la base."""
    meses = sorted(m for m in u[col].unique() if m not in ("NUNCA", "(vacío)"))
    vb = b[col].value_counts(normalize=True)
    mejor = None
    for i in range(len(meses)):
        acum = 0.0
        for j in range(i, len(meses)):
            acum += vb.get(meses[j], 0.0)
            if acum >= COBERTURA:
                if not mejor or (j - i) < (mejor[1] - mejor[0]):
                    mejor = (i, j, acum)
                break
    if not mejor:
        return None
    vals = meses[mejor[0]:mejor[1] + 1]
    pu = u[col].isin(vals).mean()
    if pu > SELECTIVO:
        return None
    return {"col": col, "tipo": "en", "vals": vals, "cob": mejor[2], "uni": pu, "lift": mejor[2] / max(pu, 1e-9)}


def aplicar(df, f):
    if f["tipo"] == "en":
        return df[f["col"]].isin(f["vals"])
    return (df[f["col"]] >= f["lo"]) & (df[f["col"]] <= f["hi"])


def _mes(m):
    a, n = m.split("-")
    return f"{MES_ES[int(n) - 1]} {a}"


def texto(f):
    n = NOMBRES.get(f["col"], f["col"])
    if f["col"] in MESES_COL:
        v = f["vals"]
        if len(v) == 1:
            return f"{MESES_COL[f['col']]} en {_mes(v[0])}"
        ini, fin = _mes(v[0]), _mes(v[-1])
        if ini.split()[1] == fin.split()[1]:
            ini = ini.split()[0]
        return f"{MESES_COL[f['col']]} entre {ini} y {fin}"
    if f["tipo"] == "rango":
        esc = NUMERICAS[f["col"]]
        lo, hi = f["lo"] / esc, f["hi"] / esc
        fmt = lambda x: f"{x:,.1f}".rstrip("0").rstrip(".").replace(",", "X").replace(".", ",").replace("X", ".")
        if f["col"] == "saldo_capital":
            return f"saldo de capital {'hasta ' + fmt(hi) if lo == 0 else 'entre ' + fmt(lo) + ' y ' + fmt(hi)} millones"
        return f"{n} entre {fmt(lo)} y {fmt(hi)}"
    if f["col"] in ("ult_expl_titular", "ult_res_titular", "ult_explicacion", "ult_resultado"):
        return f"{n}: {' / '.join(v.lower() for v in f['vals'])}"
    if f["tipo"] == "en":
        vals = sorted(f["vals"]) if f["col"].startswith("mes_") else f["vals"]
        if f["col"].startswith("mes_") and len(vals) > 1 and "NUNCA" not in vals:
            return f"{n} {vals[0]} a {vals[-1]}"
        if set(vals) <= {"True", "False"}:
            return (f"SÍ {n}" if vals == ["True"] else f"NO {n}")
        return f"{n} = {' / '.join(vals)}"
    esc = NUMERICAS[f["col"]]
    return f"{n} entre {f['lo'] / esc:,.1f} y {f['hi'] / esc:,.1f}" if esc != 1 else f"{n} entre {f['lo']:,.0f} y {f['hi']:,.0f}"


def inferir(df_c):
    b, u = df_c[df_c.en_base], df_c
    cand = [x for x in ([filtro_categorico(b, u, c) for c in CATEGORICAS if c not in CONTEXTO] +
                        [filtro_meses(b, u, c) for c in MESES_COL] +
                        [filtro_numerico(b, u, c) for c in NUMERICAS]) if x]
    # voraz: se agrega el filtro que más reduce el universo sin bajar la cobertura de la base de 90 %
    elegidos, mask_u = [], pd.Series(True, index=u.index)
    for _ in range(6):
        mejor = None
        for f in cand:
            if f in elegidos:
                continue
            m = mask_u & aplicar(u, f)
            cob = m[u.en_base].mean()
            if cob < min(0.90, f["cob"]) or m.sum() >= mask_u.sum() * 0.97:
                continue
            if not mejor or m.sum() < mejor[1].sum():
                mejor = (f, m)
        if not mejor:
            break
        elegidos.append(mejor[0]); mask_u = mejor[1]
    cob = mask_u[u.en_base].mean()
    prec = u.en_base.sum() / max(mask_u.sum(), 1)
    inferir.ultima_mascara = mask_u
    return elegidos, cob, prec, int(mask_u.sum()), int(u.en_base.sum()), len(u)


SQL_HERMANAS = f"""
SELECT CodCampanna AS id, MIN(Fecha) AS d, TRIM(REGEXP_REPLACE(ANY_VALUE(Nombre), r'\\s+', ' ')) AS nombre,
       ARRAY_AGG(DISTINCT TRIM(Info1) IGNORE NULLS) AS clientes,
       MIN(COALESCE(Fecha_Llamada, FechaMod)) AS inicio
FROM `{P}.SalesForce.Campanas_Marcador`
WHERE Fecha BETWEEN DATE_SUB(@d0, INTERVAL 7 DAY) AND DATE_ADD(@d1, INTERVAL 7 DAY) AND Tipo = 'Predictivo'
  AND CodCampanna IN (SELECT DISTINCT CodCampanna FROM `{P}.SalesForce.Campanas_Marcador`
                      WHERE Fecha BETWEEN DATE_SUB(@d0, INTERVAL 7 DAY) AND DATE_ADD(@d1, INTERVAL 7 DAY) AND Skill = @skill)
GROUP BY 1"""


def hermanas(client, d0, d1, skill="9029") -> dict:
    """{campaña: (fecha, nombre, set de clientes)} de las predictivas de la skill alrededor de la muestra."""
    job = client.query(SQL_HERMANAS, job_config=bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter("d0", "DATE", d0), bigquery.ScalarQueryParameter("d1", "DATE", d1),
        bigquery.ScalarQueryParameter("skill", "STRING", skill)]))
    filas = list(job.result())
    INICIO.update({r.id: pd.Timestamp(r.inicio) for r in filas if r.inicio is not None})
    return {r.id: (pd.Timestamp(r.d), r.nombre, set(r.clientes)) for r in filas}


INICIO = {}   # campaña → primera llamada (para saber qué campaña del mismo día salió antes)


def recarga(cid, d, herm, dias=7):
    """Campaña anterior (hasta `dias` antes) que ya tenía al menos el 90 % de esta base: es una recarga."""
    base = set(d.c[d.en_base]); f0 = d.d.iloc[0]
    mejor = None
    for hid, (hf, hn, hc) in herm.items():
        if hid == cid or not (0 <= (f0 - hf).days <= dias) or (hf == f0 and hid > cid):
            continue
        k = len(base & hc) / max(len(base), 1)
        if k >= 0.9 and (not mejor or (k, hf) > (mejor[0], mejor[1])):
            mejor = (k, hf, hid, hn)
    if not mejor:
        return ""
    return f"misma base que la campaña {mejor[2]} «{mejor[3]}» del {mejor[1]:%d/%m} ({100 * mejor[0]:.0f}%)"


def partes(cid, d, mask, herm, dias=3):
    """Si otras campañas cercanas (±dias) cumplen la misma descripción (>= 90 % de sus clientes) y casi no
    comparten clientes con esta (< 20 %), la base es una parte de una lista repartida. Devuelve
    (texto «parte k de n», % cargado de los que cumplen entre todas las partes) o ('', None)."""
    base = set(d.c[d.en_base]); cumple = set(d.c[mask]); uni = set(d.c); f0 = d.d.iloc[0]
    grupo = [(f0, cid, base)]
    for hid, (hf, hn, hc) in herm.items():
        if hid == cid or abs((hf - f0).days) > dias:
            continue
        hu = hc & uni
        if len(hu) < 30 or len(hu & cumple) / len(hu) < 0.9:
            continue
        if any(len(hc & g[2]) / max(min(len(hc), len(g[2])), 1) >= 0.2 for g in grupo):
            continue   # copia o recarga de otra parte, no una parte nueva
        grupo.append((hf, hid, hc))
    if len(grupo) == 1:
        return "", None
    grupo.sort(key=lambda g: (g[0], g[1]))
    k = [g[1] for g in grupo].index(cid) + 1
    union = set().union(*(g[2] for g in grupo))
    otras = ", ".join(g[1] for g in grupo if g[1] != cid)
    return f"parte {k} de {len(grupo)} (con {otras})", round(100 * len(union & cumple) / max(len(cumple), 1), 1)


def describir(client, ids, verbose=False):
    """DataFrame con la regla deducida de cada campaña (una consulta para todas)."""
    t0 = time.time()
    job = client.query(sql_completo(date(2026, 12, 1)), job_config=bigquery.QueryJobConfig(query_parameters=[
        bigquery.ArrayQueryParameter("ids", "STRING", list(ids))]))
    df = preparar(job.to_dataframe())
    print(f"Deducción de filtros: BigQuery {time.time() - t0:.0f} s, {(job.total_bytes_processed or 0) / 1e9:.1f} GB")
    herm = hermanas(client, df.d.min().date(), df.d.max().date())
    return resumir(df, t0, verbose, herm, exclusiones(client, df.c.unique()))


def excl_cache(df, client=None):
    """Exclusiones por cliente, guardadas junto a la muestra (se leen de BigQuery solo la primera vez)."""
    f = RAIZ / "cache" / "inferir_filtros_muestra.exclusiones.pkl"
    if f.exists() and client is None:
        return pd.read_pickle(f)
    x = exclusiones(client or get_bigquery_client(), df.c.unique())
    x.to_pickle(f)
    return x


def main():
    ids = [x for x in sys.argv[1:] if x != "--cache"]
    t0 = time.time()
    cache = RAIZ / "cache" / "inferir_filtros_muestra.parquet"
    if "--cache" in sys.argv:
        df = pd.read_parquet(cache)
        df = df[df.id.isin(ids)] if ids else df
        for c in CATEGORICAS + list(MESES_COL):
            df[c] = df[c].astype("string")
        herm_f = cache.with_suffix(".hermanas.pkl")
        ini_f = cache.with_suffix(".inicios.pkl")
        if ini_f.exists():
            INICIO.update(pd.read_pickle(ini_f))
        return resumir(df, t0, True, pd.read_pickle(herm_f) if herm_f.exists() else None, excl_cache(df))
    client = get_bigquery_client()
    job = client.query(sql_completo(date(2026, 12, 1)), job_config=bigquery.QueryJobConfig(query_parameters=[
        bigquery.ArrayQueryParameter("ids", "STRING", ids)]))
    df = job.to_dataframe()
    t1 = time.time()
    print(f"BigQuery: {t1 - t0:.0f} s, {(job.total_bytes_processed or 0) / 1e9:.1f} GB, {len(df):,} filas")
    df = preparar(df)
    df.to_parquet(cache)
    herm = hermanas(client, df.d.min().date(), df.d.max().date())
    pd.to_pickle(herm, cache.with_suffix(".hermanas.pkl"))
    pd.to_pickle(dict(INICIO), cache.with_suffix(".inicios.pkl"))
    resumir(df, t0, True, herm, excl_cache(df, client))


def raiz_nombre(n):
    """Nombre sin fecha ni número de parte: «CONTACT2 MESES 6 JUD ANA AM - 04 DIC» → «CONTACT MESES JUD ANA AM»."""
    n = re.sub(r"[-.]\s*\d{1,2}\s*(NOV|DIC)\b.*$", "", str(n).upper())
    n = re.sub(r"(\D)\d\b", r"\1", n)
    n = re.sub(r"\s+\d\s*$", "", n)
    return re.sub(r"\s+", " ", n).strip(" -.")


def partes_por_nombre(cid, d, herm):
    """Campañas del mismo día con el mismo nombre (salvo el número de parte) y sin clientes en común:
    la operación repartió una lista. Devuelve [(id, set clientes)] ordenado, o [] si no hay partes."""
    f0, r = d.d.iloc[0], raiz_nombre(d.nombre.iloc[0])
    grupo = sorted((hid, hc) for hid, (hf, hn, hc) in herm.items() if hf == f0 and raiz_nombre(hn) == r)
    if len(grupo) < 2 or cid not in [g[0] for g in grupo]:
        return []
    for i, (_, a) in enumerate(grupo):
        for _, b in grupo[i + 1:]:
            if len(a & b) / max(min(len(a), len(b)), 1) >= 0.2:
                return []   # se repiten clientes: es recarga, no reparto
    return grupo


def corte_partes(d, grupo, cid):
    """Columna numérica por la que se cortó la lista (los rangos de las partes casi no se cruzan)."""
    for col in NUMERICAS:
        rangos = [d.loc[d.c.isin(hc), col].quantile([0.05, 0.95]).tolist() for _, hc in grupo]
        if any(pd.isna(x) for r in rangos for x in r):
            continue
        orden = sorted(range(len(rangos)), key=lambda i: rangos[i][0])
        if all(rangos[orden[i]][1] <= rangos[orden[i + 1]][0] for i in range(len(orden) - 1)) and \
                len({tuple(r) for r in rangos}) == len(rangos):
            i = [g[0] for g in grupo].index(cid)
            esc = NUMERICAS[col]
            lo, hi = d.loc[d.c.isin(grupo[i][1]), col].quantile([0.05, 0.95]) / esc
            return f"repartida por {NOMBRES.get(col, col)}: esta parte de {lo:,.0f} a {hi:,.0f}"
    return ""


# ───────────── Quién quedó por fuera: exclusiones y orden dentro de los que cumplen la regla ─────────────
SQL_EXCLUSIONES = f"""
-- Por cliente: pagos de nov–dic y sus teléfonos con el estado y la fecha en que quedaron sin marcar.
-- Omnic_Telefonos_Estado es la foto de hoy: «sin teléfono marcable» a la fecha de la campaña se
-- aproxima con las fechas de desconectado/equivocado/tutela anteriores a esa fecha.
WITH cli AS (SELECT c FROM UNNEST(@clientes) c),
pag AS (
  SELECT TRIM(Contacto__c) AS c, ARRAY_AGG(DISTINCT f) AS pagos FROM (
    SELECT Contacto__c, Estado__c, Valor_Pago__c, IsDeleted, SAFE_CAST(SUBSTR(Fecha_Pago__c, 1, 10) AS DATE) AS f
    FROM `{P}.SalesForce.Registro_Pago__c`
    WHERE TRIM(Contacto__c) IN UNNEST(@clientes)
    QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC, SystemModstamp DESC) = 1)
  WHERE IFNULL(Estado__c, '') != 'ANULADO' AND NOT IFNULL(IsDeleted, FALSE) AND Valor_Pago__c > 0
    AND f >= DATE '2026-11-01'
  GROUP BY 1),
tut AS (SELECT RIGHT(REGEXP_REPLACE(Telefono, r'[^0-9]', ''), 10) AS tel, MIN(SAFE_CAST(SUBSTR(CAST(Fecha AS STRING), 1, 10) AS DATE)) AS f_tutela
        FROM `{P}.Tablas_Reporteria.Telefonos_Tutela` WHERE IFNULL(Telefono, '') != '' GROUP BY 1),
tel AS (
  SELECT t.Contacto__c AS c, ARRAY_AGG(STRUCT(
           t.estado, t.lista_negra,
           DATE(t.ult_desconectado) AS f_desc, DATE(t.ult_equivocado) AS f_equi,
           IFNULL(u.f_tutela, IF(u.tel IS NULL, NULL, DATE '2015-01-01')) AS f_tutela)) AS tels
  FROM `{P}.Temporal.Omnic_Telefonos_Estado` t
  LEFT JOIN tut u ON u.tel = RIGHT(REGEXP_REPLACE(t.telefono, r'[^0-9]', ''), 10)
  WHERE t.Contacto__c IN UNNEST(@clientes)
  GROUP BY 1)
SELECT cli.c, pag.pagos, tel.tels FROM cli LEFT JOIN pag USING (c) LEFT JOIN tel USING (c)
"""


def exclusiones(client, clientes):
    job = client.query(SQL_EXCLUSIONES, job_config=bigquery.QueryJobConfig(query_parameters=[
        bigquery.ArrayQueryParameter("clientes", "STRING", sorted(set(clientes)))]))
    x = job.to_dataframe()
    print(f"Exclusiones: {(job.total_bytes_processed or 0) / 1e9:.1f} GB")
    return x.set_index("c")


def _tels_a_la_fecha(tels, d):
    """(teléfonos, marcables) a la fecha d: fuera lista negra, de otro cliente, fuera de la familia,
    tutela, y desconectado/equivocado si ya lo estaban antes de d."""
    if tels is None or len(tels) == 0:
        return 0, 0
    ok = 0
    for t in tels:
        if t["lista_negra"] or t["estado"] in ("ajeno", "fuera_familia"):
            continue
        if t["f_tutela"] is not None and pd.Timestamp(t["f_tutela"]) < d:
            continue
        if t["estado"] == "desconectado" and t["f_desc"] is not None and pd.Timestamp(t["f_desc"]) < d:
            continue
        if t["estado"] == "equivocado" and t["f_equi"] is not None and pd.Timestamp(t["f_equi"]) < d:
            continue
        ok += 1
    return len(tels), ok


FRASE = {"ya estaban en otra campaña JUD que salió antes ese día": "los que ya estaban en otra campaña JUD que salió antes ese día",
         "en otra campaña JUD ese mismo día": "los que estaban en otra campaña JUD ese mismo día",
         "marcado en otra campaña JUD los 3 días anteriores": "los marcados en otra campaña JUD los 3 días anteriores",
         "acuerdo pendiente o vigente": "los que tienen acuerdo pendiente o vigente", "caído": "los caídos",
         "etapa judicial cerrada": "los de etapa judicial cerrada", "contactado este mes": "los ya contactados este mes",
         "pagó este mes": "los que ya pagaron este mes",
         "sin teléfono marcable (desconectado, equivocado, tutela o lista negra)": "los que no tienen teléfono marcable"}
ETAPAS_CERRADAS = {"CONCURSAL", "DEMANDA RECHAZADA", "INEFICAZ", "LIQUIDACION PATRIMONIAL", "TERMINADA"}
SUBETAPAS_CERRADAS = {"CONCURSAL", "DESISTIMIENTO TACITO", "GARANTIA", "FRACASO", "DESISTIMIENTO", "PAGO TOTAL"}
ORDEN_COLS = {"barridos_mes_ant": "barridos en noviembre", "gestiones_30d": "gestiones de los últimos 30 días",
              "saldo_capital": "saldo de capital", "altura_mora": "altura de mora",
              "contactos_titular_hist": "contactos del titular", "dias_sin_contacto": "días sin contacto"}


def razones(cid, d, mask, herm, excl):
    """Marca, para los que cumplen la regla, las razones conocidas por las que pudieron quedar fuera."""
    e = d[mask].copy(); f0 = d.d.iloc[0]
    mismo = set().union(set(), *(v[2] for k, v in herm.items() if k != cid and v[0] == f0)) if herm else set()
    antes = set().union(set(), *(v[2] for k, v in herm.items() if k != cid and 0 < (f0 - v[0]).days <= 3)) if herm else set()
    r = pd.DataFrame(index=e.index)
    t0 = INICIO.get(cid)
    antes_hoy = set().union(set(), *(v[2] for k, v in herm.items() if k != cid and v[0] == f0 and t0 is not None
                                     and INICIO.get(k) is not None and INICIO[k] < t0)) if herm else set()
    r["ya estaban en otra campaña JUD que salió antes ese día"] = e.c.isin(antes_hoy)
    r["en otra campaña JUD ese mismo día"] = e.c.isin(mismo)
    r["marcado en otra campaña JUD los 3 días anteriores"] = e.c.isin(antes)
    r["acuerdo pendiente o vigente"] = e.ult_acuerdo_estado.isin(["PENDIENTE APROBACION", "VIGENTE", "APROBADO"])
    r["caído"] = e.es_caido == "True"
    r["etapa judicial cerrada"] = e.etapa_judicial.isin(ETAPAS_CERRADAS) | e.subetapa_judicial.isin(SUBETAPAS_CERRADAS)
    r["contactado este mes"] = e.contactado_mes == "True"
    if excl is not None:
        x = excl.reindex(e.c)
        ini = f0.to_period("M").start_time
        r["pagó este mes"] = [p is not None and not isinstance(p, float) and any(ini <= pd.Timestamp(f) < f0 for f in p)
                              for p in x.pagos]
        tt = [_tels_a_la_fecha(t if not isinstance(t, float) else None, f0) for t in x.tels]
        r["sin teléfono marcable (desconectado, equivocado, tutela o lista negra)"] = [ok == 0 for n, ok in tt]
    return e, r


def quien_quedo_fuera(cid, d, mask, herm, excl):
    """Texto «sin …» / «solo …» / «tomó primero …» y el % cargado de los que quedan tras esas exclusiones."""
    e, r = razones(cid, d, mask, herm, excl)
    y = e.en_base.astype(bool)
    if len(e) < 30 or y.mean() >= 0.97:
        return "", None, {}
    sin, detalle, excluido = [], {}, pd.Series(False, index=e.index)
    for nom, s in r.items():
        detalle[nom] = int((s.astype(bool) & ~y).sum())
    # «solo …»: casi nadie entró sin cumplir esta condición (p. ej. solo los ya marcados los días anteriores)
    for nom in ["marcado en otra campaña JUD los 3 días anteriores"]:
        s = r[nom].astype(bool)
        if s.sum() >= 30 and y[~s].mean() <= 0.05 and y[s].mean() >= 0.2 and (~s).sum() >= 0.05 * len(e):
            sin.append(f"solo {FRASE[nom]} ({int(s.sum()):,})"); excluido |= ~s
    for nom, s in r.items():
        s = s.astype(bool) & ~excluido
        if s.sum() >= max(10, 0.005 * len(e)) and y[s].mean() <= 0.10 and y[~s & ~excluido].mean() >= max(0.2, 3 * y[s].mean()):
            sin.append(f"sin {FRASE.get(nom, nom)} ({int(s.sum()):,})"); excluido |= s
    # IVR que respondieron: los de un IVR concreto que no entró ninguno
    for v, n in e.loc[~excluido, "ivr_campana_7d"].value_counts().items():
        s = (e.ivr_campana_7d == v) & ~excluido
        if v != "(vacío)" and n >= 10 and y[s].mean() <= 0.05 and y[~s & ~excluido].mean() >= 0.2:
            sin.append(f"sin los que respondieron el «{v}» ({n:,})"); excluido |= s
    # «solo …»: un valor que entra casi entero mientras el resto casi no entra
    solo = []
    for col in ["ivr_campana_7d", "positivo_ivr_mismo_dia", "positivo_ivr_3d", "subetapa_judicial", "intencion", "segmento"]:
        resto = e[~excluido]; yr = y[~excluido]
        t = yr.groupby(resto[col]).agg(["mean", "size"])
        t = t[(t["size"] >= 20) & (t.index != "(vacío)")]
        if len(t) and t["mean"].max() >= 0.8 and yr[resto[col] != t["mean"].idxmax()].mean() <= 0.1:
            v = t["mean"].idxmax()
            solo.append(f"solo {NOMBRES.get(col, col)} = {v}" if v not in ("True", "False") else f"solo los que tienen {NOMBRES.get(col, col)}")
            excluido |= e[col] != v
            break
    # «entraron casi todos los de …»: un valor que entra casi entero (aunque del resto entre una parte)
    if not solo:
        resto = e[~excluido]; yr = y[~excluido]
        for col in ["ivr_campana_7d", "positivo_ivr_mismo_dia", "subetapa_judicial", "intencion", "segmento"]:
            t = yr.groupby(resto[col]).agg(["mean", "size"])
            t = t[(t["size"] >= max(20, 0.05 * len(resto))) & (t.index != "(vacío)") & (t.index != "False")]
            if len(t) and t["mean"].max() >= 0.8 and t["mean"].max() >= 1.5 * yr.mean():
                v = t["mean"].idxmax()
                solo.append(f"entraron casi todos los de {NOMBRES.get(col, col)} = {v} ({100 * t['mean'].max():.0f}%)"
                            if v != "True" else f"entraron casi todos los que tienen {NOMBRES.get(col, col)}")
                break
    # orden: entre lo que queda, la variable que mejor separa cargados de no cargados
    orden = ""
    resto = e[~excluido]; yr = y[~excluido]
    if 0.05 < yr.mean() < 0.9 and len(resto) >= 50:
        mejor = None
        for col, nom in ORDEN_COLS.items():
            v = resto[col].astype(float)
            if v.isna().mean() > 0.2:
                continue
            a = (v.fillna(v.median()).rank()[yr].sum() - yr.sum() * (yr.sum() + 1) / 2) / (yr.sum() * (~yr).sum())
            if abs(a - 0.5) >= 0.15 and (not mejor or abs(a - 0.5) > abs(mejor[0] - 0.5)):
                mejor = (a, col, nom)
        if mejor:
            a, col, nom = mejor
            corte = resto.loc[yr, col].quantile(0.1 if a > 0.5 else 0.9)
            corte = corte / 1e6 if col == "saldo_capital" else corte
            u = " M" if col == "saldo_capital" else ""
            orden = (f"tomó primero los de más {nom}" + (f" (casi todos con {corte:,.0f}{u} o más)" if corte > 0 else "") if a > 0.5 else
                     f"tomó primero los de menos {nom}" + (f" (casi todos con {corte:,.0f}{u} o menos)" if corte > 0 else ""))
    partes_txt = sin + solo + ([orden] if orden else [])
    quedan = e[~excluido]
    prec = round(100 * quedan.en_base.sum() / max(len(quedan), 1), 1) if partes_txt else None
    if prec is not None and prec < 100 * y.mean():   # las exclusiones no explican nada: no se informan
        return "", None, detalle
    return " · ".join(partes_txt), prec, detalle


def resumir(df, t0, verbose=True, herm=None, excl=None):
    salida = []
    for cid, d in df.groupby("id"):
        grupo = partes_por_nombre(cid, d, herm) if herm else []
        parte, prec_partes = "", None
        if grupo:   # la regla se deduce con la lista completa (todas las partes juntas)
            d_parte = d
            d = d.copy(); d["en_base"] = d.c.isin(set().union(*(hc for _, hc in grupo)))
        fs, cob, prec, n_regla, n_base, n_uni = inferir(d)
        if grupo:
            k = [g[0] for g in grupo].index(cid) + 1
            otras = ", ".join(g[0] for g in grupo if g[0] != cid)
            corte = corte_partes(d, grupo, cid)
            parte = f"parte {k} de {len(grupo)} de la misma lista (con {otras}){' · ' + corte if corte else ''}"
            prec_partes = round(100 * min(prec, 1), 1)
            d = d_parte; n_base = int(d.en_base.sum())
            prec = n_base / max(n_regla, 1)
            cob = inferir.ultima_mascara[d.en_base].mean()
        elif herm and prec < 0.9:
            parte, prec_partes = partes(cid, d, inferir.ultima_mascara, herm)
        b = d[d.en_base]
        cab = []
        for col in ("operador", "localizado_historico"):
            vc = b[col].value_counts(normalize=True)
            vals = list(vc.index[:2]) if vc.iloc[0] < 0.9 else [vc.index[0]]
            cab.append(" / ".join(vals))
        resto = [texto(f) for f in fs if f["col"] not in ("operador", "localizado_historico")]
        rec = recarga(cid, d, herm) if herm else ""
        desc = " · ".join(cab + resto + ([parte] if parte else []) + ([rec] if rec else []))
        if grupo:
            fuera, prec_fuera, det = "", None, {}
        else:
            fuera, prec_fuera, det = quien_quedo_fuera(cid, d, inferir.ultima_mascara, herm, excl)
        reciclo = 100 * b["predictivo_7d"].map(lambda x: x == "True").mean()
        salida.append({"campana_id": cid, "nombre": d.nombre.iloc[0], "base_en_universo": n_base, "universo": n_uni,
                       "regla_deducida": desc, "cobertura_base": round(100 * cob, 1),
                       "clientes_que_cumplen": n_regla, "pct_cargado_de_los_que_cumplen": round(100 * prec, 1),
                       "pct_en_otro_predictivo_7d": round(reciclo, 1),
                       "pct_cargado_entre_las_partes": prec_partes,
                       "quien_quedo_fuera": fuera, "pct_cargado_sin_los_excluidos": prec_fuera,
                       **{f"fuera: {k}": v for k, v in det.items()}})
        if not verbose:
            continue
        print(f"\n{cid}  {d.nombre.iloc[0]}  (base {n_base:,} de {n_uni:,})")
        print(f"   {desc}")
        print(f"   => la cumple el {100 * cob:.0f}% de la base · la cumplen {n_regla:,} clientes · se cargó el {100 * prec:.0f}% de ellos"
              f" · {reciclo:.0f}% venía de otro predictivo (7 días)")
        if fuera:
            print(f"   quién quedó por fuera: {fuera}  => cargado de los que quedan {prec_fuera:.0f}%")
        if det:
            print("   no cargados por razón: " + ", ".join(f"{k} {v}" for k, v in det.items() if v))
    print(f"Total {time.time() - t0:.0f} s")
    out = pd.DataFrame(salida)
    if verbose:
        out.to_excel(Path.home() / "Downloads" / "muestra_filtros_deducidos_jud_v2.xlsx", index=False)
    return out


if __name__ == "__main__":
    main()
