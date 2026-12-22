"""
modelo_telefono_v2.py — Fase 2 del proyecto «los 5 teléfonos del intradía» (jcdelgadillo 23/11/2026).

Segunda versión del modelo de qué teléfono marcar (modelo_telefono.py = v1, el que usa hoy el Ciclo).
Recoge lo que salió de la fase 1 (docs/telefonos_intradia.md):

  - Contacto por WhatsApp o landing NO es contacto por llamada: va aparte («digital», C5).
  - La transferida al asesor sin contacto ese día es una señal débil, distinta de la que terminó en
    contacto (C2): «contesta_sin_contacto».
  - Equivocados DESPUÉS del último contacto (D1) y desconectados seguidos (D2) como variables.
  - Prioridad de Salesforce EN EL MOMENTO (versión de ContactLocation__c anterior al día; la de hoy
    tiene fuga, A2).
  - Días con contacto (lo que usa el top3 del intradía) además de las veces.
  - En la historia del marcador también las transferidas de registros con 2 teléfonos: el nombre del
    audio dice qué número sonó (B1).

Compara en la misma semana de prueba (fuera de tiempo) cinco ordenamientos:
  modelo v2 · modelo v1 en uso (sus coeficientes) · regla de hoy (telefonos_estado) · regla nueva
  (reglas 1–5 del cierre de la fase 1) · réplica del top3 del intradía (Motor_Localizacion.Telefonos_orden_2).

NO toca producción: guarda en modelos/modelo_telefono_v2.json; el Ciclo sigue con v1 hasta la fase 4.
Sin Flask; el cliente de BigQuery llega como parámetro. CLI:
    python modelo_telefono_v2.py estimar  --desde 2026-10-13 --hasta 2026-11-21 --muestra 30
    python modelo_telefono_v2.py entrenar --desde 2026-10-13 --hasta 2026-11-21 --muestra 30 [--guardar-datos f.pkl]
    python modelo_telefono_v2.py evaluar  --datos f.pkl      (sin volver a leer BigQuery)
"""

import json
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

import modelo_contacto as mc
import modelo_telefono as mt

MESES_GESTIONES = mt.MESES_GESTIONES
MARCADOR_DESDE = mt.MARCADOR_DESDE
DIAS_PRUEBA = mt.DIAS_PRUEBA
CLASES = mt.CLASES   # contacto, tercero, contesta, buzon, no_contesta, desconectado, equivocado
CANALES_LLAMADA = ("MARCADOR AUTOMATICO", "LLAMADA OUTBOUND", "LLAMADA INBOUND")
INDICADOR_PERDIDO_MESES = 6   # Produccion.Indicador_Perdido (23/11/2026)
CARPETA = mt.CARPETA
ARCHIVO = CARPETA / "modelo_telefono_v2.json"


def _clase_gestion_llamada() -> str:
    """Gestiones por llamada (marcador, outbound, inbound). WhatsApp/landing van como 'digital'."""
    return f"""CASE
      WHEN UPPER(IFNULL(ges_canal, '')) LIKE 'WHATSAPP%' OR UPPER(IFNULL(ges_canal, '')) = 'LANDING PAGE' THEN
        IF(UPPER(ges_estadoContacto) = 'CLIENTE CONTACTADO', 'contacto_digital', 'digital')
      WHEN UPPER(IFNULL(ges_canal, '')) NOT IN ({mc._lista(CANALES_LLAMADA)}) THEN NULL
      WHEN UPPER(ges_estadoContacto) = 'CLIENTE CONTACTADO' THEN 'contacto'
      WHEN UPPER(ges_resultadoPrincipal) IN ('EQUIVOCADO', 'NO PERTENECE') OR UPPER(ges_resultadoDetalle) = 'TERCERO NO RELACIONADO' THEN 'equivocado'
      WHEN UPPER(ges_estadoContacto) = 'CONTACTO CON TERCERO' THEN 'tercero'
      WHEN UPPER(ges_resultadoPrincipal) IN ('SERVICIO SUSPENDIDO', 'DAÑADO', 'BLOQUEADO') THEN 'desconectado'
      WHEN UPPER(ges_resultadoPrincipal) IN ('BUZON DE VOZ', 'TELÉFONO APAGADO') THEN 'buzon'
      WHEN UPPER(ges_resultadoPrincipal) IN ('NO CONTESTA', 'NO CONTACTO') THEN 'no_contesta'
    END"""


def sql_entrenamiento() -> str:
    tel1 = mc._tel("Telefono1")
    tel_audio = r"REGEXP_EXTRACT(audio, r'PREDICTIVO-[^-]+-(\d{10})-')"
    conteos = ",\n    ".join(f"COUNTIF(e.clase = '{c}') AS {c}" for c in CLASES)
    return f"""
WITH m AS (   -- = modelo_telefono v1: registros predictivos de UN teléfono, muestra por cliente-día
  SELECT CONCAT(CAST(Fecha AS STRING), '|', TRIM(Info1)) AS clave, Fecha AS dia, TRIM(Info1) AS cli,
    {tel1} AS tel, IFNULL(k.ini, DATETIME(Fecha, TIME '08:00:00')) AS ini
  FROM `{mc.TABLA_MARCADOR}`
  LEFT JOIN (
    SELECT Fecha, CodCampanna, MIN(COALESCE(SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', Fecha_Llamada),
                                           SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaInicioMarcacion))) AS ini
    FROM `{mc.TABLA_MARCADOR}` WHERE Fecha BETWEEN @desde AND @hasta AND STARTS_WITH(IFNULL(Tipo, ''), 'Predictivo')
    GROUP BY 1, 2) k USING (Fecha, CodCampanna)
  WHERE Fecha BETWEEN @desde AND @hasta AND STARTS_WITH(IFNULL(Tipo, ''), 'Predictivo')
    AND IFNULL(TRIM(Info1), '') != '' AND IFNULL(TRIM(Telefono2), '') = '' AND {tel1} IS NOT NULL AND {mc._MARCADO}
    AND MOD(ABS(FARM_FINGERPRINT(CONCAT(TRIM(Info1), CAST(Fecha AS STRING)))), 100) < @muestra
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Fecha, TRIM(Info1) ORDER BY k.ini, FechaMod DESC) = 1
),
r AS (SELECT MIN(dia) AS desde, MAX(dia) AS hasta FROM m),
pares AS (SELECT DISTINCT cli, tel FROM m),
g AS (
  SELECT ID_ContactoSalesforce AS cli, {mc._tel('ges_ubicacionContactoName')} AS tel, ges_fechaGestion AS f, 1 AS llamadas,
    {_clase_gestion_llamada()} AS clase
  FROM `{mc.TABLA_GESTIONES}`, r
  WHERE ges_fechaGestion >= DATETIME(DATE_SUB(r.desde, INTERVAL {MESES_GESTIONES} MONTH))
    AND ges_fechaGestion < DATETIME(DATE_ADD(r.hasta, INTERVAL 1 DAY))
    AND ID_ContactoSalesforce IN (SELECT cli FROM pares)
),
gct AS (SELECT DISTINCT cli, tel, DATE(f) AS d FROM g WHERE clase = 'contacto'),
fotos AS (   -- marcador: registros de un teléfono + transferidas de registros de 2 (el número del audio)
  SELECT Fecha, CAST(CodCampanna AS STRING) AS camp, TRIM(Info1) AS cli,
    IF(IFNULL(TRIM(Telefono2), '') = '', {tel1}, {tel_audio}) AS tel, resultado,
    GREATEST(IFNULL(SAFE_CAST(conteo_llamadas AS INT64), 1), 1) AS llamadas,
    COALESCE(SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', Fecha_Llamada), DATETIME(Fecha)) AS f
  FROM `{mc.TABLA_MARCADOR}`, r
  WHERE Fecha >= DATE '{MARCADOR_DESDE}' AND Fecha < r.hasta AND TRIM(Info1) IN (SELECT cli FROM pares)
    AND (IFNULL(TRIM(Telefono2), '') = '' OR (resultado = 'Predictivo - Contesto Agente' AND audio LIKE '%PREDICTIVO-%'))
),
mh AS (   -- por renglón de m, cada campaña anterior una vez: su última foto antes del día
  SELECT m.clave, m.cli, m.tel, o.f, o.llamadas, {mt._clase_marcador('o.resultado')} AS clase
  FROM m JOIN fotos o ON o.cli = m.cli AND o.tel = m.tel AND o.Fecha < m.dia
  QUALIFY ROW_NUMBER() OVER (PARTITION BY m.clave, o.camp ORDER BY o.Fecha DESC) = 1
),
e AS (
  SELECT mh.clave, mh.f, mh.llamadas, mh.clase,
    mh.clase = 'contesta' AND gct.cli IS NULL AS sin_contacto
  FROM mh LEFT JOIN gct ON gct.cli = mh.cli AND gct.tel = mh.tel AND gct.d = DATE(mh.f)
  WHERE mh.clase IS NOT NULL
  UNION ALL
  SELECT m.clave, g.f, g.llamadas, g.clase, FALSE FROM m JOIN g ON g.cli = m.cli AND g.tel = m.tel
  WHERE g.clase IS NOT NULL AND g.f < DATETIME(m.dia)
),
v AS (
  SELECT clave,
    COUNTIF(clase NOT IN ('digital', 'contacto_digital')) AS veces,
    SUM(IF(clase NOT IN ('digital', 'contacto_digital'), llamadas, 0)) AS llamadas,
    MAX(IF(clase NOT IN ('digital', 'contacto_digital'), f, NULL)) AS ult_intento,
    ARRAY_AGG(IF(clase IN ('digital', 'contacto_digital'), NULL, clase) IGNORE NULLS ORDER BY f DESC LIMIT 1)[SAFE_OFFSET(0)] AS ultimo_resultado,
    {conteos},
    COUNTIF(e.sin_contacto) AS contesta_sin_contacto,
    COUNTIF(clase IN ('digital', 'contacto_digital')) AS digital,
    COUNTIF(clase = 'contacto_digital') AS contacto_digital,
    COUNT(DISTINCT IF(clase = 'contacto', DATE(f), NULL)) AS dias_contacto,
    MAX(IF(clase = 'contacto', f, NULL)) AS ult_contacto, MAX(IF(clase = 'contesta', f, NULL)) AS ult_contesta,
    MAX(IF(clase = 'equivocado', f, NULL)) AS ult_equivocado, MAX(IF(clase = 'desconectado', f, NULL)) AS ult_desconectado,
    MAX(IF(clase = 'contacto_digital', f, NULL)) AS ult_contacto_digital,
    ARRAY_AGG(IF(clase IN ('digital', 'contacto_digital'), NULL, STRUCT(f AS f, clase AS clase)) IGNORE NULLS
              ORDER BY f DESC LIMIT 30) AS ultimas
  FROM e GROUP BY 1
),
v2 AS (
  SELECT v.* EXCEPT (ultimas),
    (SELECT COUNTIF(u.clase = 'equivocado' AND (v.ult_contacto IS NULL OR u.f > v.ult_contacto)) FROM UNNEST(v.ultimas) u) AS eq_post,
    IFNULL((SELECT MIN(IF(u.clase != 'desconectado', o, NULL)) FROM UNNEST(v.ultimas) u WITH OFFSET o), ARRAY_LENGTH(v.ultimas))
      AS desconectado_seguidos
  FROM v
),
cl AS (   -- prioridad de Salesforce en el momento: la versión de cada número anterior al día
  SELECT Contacto__c AS cli, {mc._tel('Name')} AS tel, Prioridad__c AS pr, TIMESTAMP(LastModifiedDate) AS lm
  FROM `{mt.mc.P}.SalesForce.ContactLocation__c`
  WHERE Contacto__c IN (SELECT cli FROM pares) AND NOT IFNULL(IsDeleted, FALSE)
),
prio AS (
  SELECT m.clave, ARRAY_AGG(cl.pr IGNORE NULLS ORDER BY cl.lm DESC LIMIT 1)[SAFE_OFFSET(0)] AS prioridad
  FROM m JOIN cl ON cl.cli = m.cli AND cl.tel = m.tel AND cl.lm < TIMESTAMP(m.dia, 'America/Bogota')
  GROUP BY 1
),
y AS (
  SELECT m.clave, LOGICAL_OR(g.clase = 'contacto' AND DATE(g.f) = m.dia AND g.f >= DATETIME_SUB(m.ini, INTERVAL 10 MINUTE)) AS contacto_hoy
  FROM m LEFT JOIN g ON g.cli = m.cli AND g.tel = m.tel AND DATE(g.f) = m.dia
  GROUP BY 1
)
SELECT m.clave, m.dia, m.cli, m.tel, IF(STARTS_WITH(m.tel, '3'), 'celular', 'fijo') AS tipo, v2.* EXCEPT (clave),
  prio.prioridad, IFNULL(y.contacto_hoy, FALSE) AS objetivo
FROM m LEFT JOIN v2 USING (clave) LEFT JOIN prio USING (clave) LEFT JOIN y USING (clave)"""


# ─── Variables ───────────────────────────────────────────────────────────────────

NUEVOS = ("contesta_sin_contacto", "digital", "contacto_digital", "eq_post", "dias_contacto")


def _n(df: pd.DataFrame, c: str) -> np.ndarray:
    return np.nan_to_num(mc._numero(df[c])) if c in df else np.zeros(len(df))


def preparar(df: pd.DataFrame) -> pd.DataFrame:
    """Variables de v1 (mt.preparar) + las nuevas de la fase 1."""
    X = mt.preparar(df)
    for c in NUEVOS:
        X[f"l_{c}"] = np.log1p(_n(df, c))
    d = mt._dias(df, "ult_contacto_digital")
    X["r_contacto_digital"] = np.where(np.isnan(d), 0.0, 1.0 / (1.0 + np.clip(np.nan_to_num(d), 0, None) / 30.0))
    seg = _n(df, "desconectado_seguidos")
    X["desc_seg_1"] = (seg == 1).astype(float)
    X["desc_seg_2mas"] = (seg >= 2).astype(float)
    pr = pd.to_numeric(df.get("prioridad"), errors="coerce") if "prioridad" in df else pd.Series(np.nan, index=df.index)
    X["prio_45"] = pr.isin([4, 5]).astype(float).to_numpy()
    X["prio_0"] = (pr == 0).astype(float).to_numpy()
    X["prio_nula"] = pr.isna().astype(float).to_numpy()
    eqp = _n(df, "eq_post")
    con = _n(df, "contacto") > 0
    X["contacto_y_eq_1_2"] = (con & (eqp >= 1) & (eqp <= 2)).astype(float)
    X["contacto_y_eq_3mas"] = (con & (eqp >= 3)).astype(float)
    return X


def como_v1(df: pd.DataFrame) -> pd.DataFrame:
    """Las columnas como las veía v1 (el contacto por WhatsApp/landing contaba como contacto), para
    puntuar con los coeficientes de v1 en uso."""
    d = df.copy()
    d["contacto"] = _n(df, "contacto") + _n(df, "contacto_digital")
    a = pd.to_datetime(df.get("ult_contacto"), errors="coerce")
    b = pd.to_datetime(df.get("ult_contacto_digital"), errors="coerce")
    d["ult_contacto"] = pd.concat([a, b], axis=1).max(axis=1)
    return d


# ─── Reglas para comparar ───────────────────────────────────────────────────────

def excluye_v2(df: pd.DataFrame) -> np.ndarray:
    """Reglas nuevas de exclusión (cierre de la fase 1, 1 y 2): equivocado sin contacto nunca; contacto
    y luego 3+ equivocados; 2+ desconectados seguidos (sin vencimiento); prioridad 0 en el momento
    (desactivado en Salesforce: 0,05 % de contacto en 13/10–21/11/2026, hoy no se excluye)."""
    eq, eqp, con = _n(df, "equivocado"), _n(df, "eq_post"), _n(df, "contacto")
    pr0 = (pd.to_numeric(df["prioridad"], errors="coerce") == 0).to_numpy() if "prioridad" in df else False
    return ((eq > 0) & (con == 0)) | ((con > 0) & (eqp >= 3)) | (_n(df, "desconectado_seguidos") >= 2) | pr0


def excluye_v1(df: pd.DataFrame) -> np.ndarray:
    """Exclusión de hoy (telefonos_estado): equivocado sin contacto posterior; 3+ desconectados seguidos
    con el último en los últimos 6 meses."""
    dc, dq = mt._dias(df, "ult_contacto"), mt._dias(df, "ult_equivocado")
    eq = (_n(df, "equivocado") > 0) & (np.isnan(dc) | (np.nan_to_num(dq, nan=-1) < np.nan_to_num(dc, nan=1e9)))
    dd = mt._dias(df, "ult_desconectado")
    des = (_n(df, "desconectado_seguidos") >= 3) & (np.nan_to_num(dd, nan=1e9) <= 183)
    return eq | des


def regla_v2(df: pd.DataFrame) -> np.ndarray:
    """Regla nueva como puntaje: excluidos al fondo; contacto (más reciente y más días) arriba; contacto
    con 1–2 equivocados después en medio; contestó (con contacto ese día) > buzón = no contesta >
    sin probar > solo tercero > desconectado reciente; la prioridad 4/5 en el momento suma."""
    con, ter, cont = _n(df, "contacto"), _n(df, "tercero"), _n(df, "contesta")
    csc, buz, noc = _n(df, "contesta_sin_contacto"), _n(df, "buzon"), _n(df, "no_contesta")
    eqp, seg = _n(df, "eq_post"), _n(df, "desconectado_seguidos")
    nivel = np.select(
        [excluye_v2(df), (con > 0) & (eqp == 0), (con > 0), (cont - csc) > 0, cont > 0, seg == 1, (buz + noc) > 0,
         ter > 0],
        [0, 8, 5, 6, 4, 1, 3, 2.5], default=2.8)
    rc = 1 / (1 + np.nan_to_num(mt._dias(df, "ult_contacto"), nan=99999) / 30)
    pr = pd.to_numeric(df.get("prioridad"), errors="coerce").isin([4, 5]).to_numpy() if "prioridad" in df else 0
    return nivel + 0.6 * rc + 0.1 * np.log1p(_n(df, "dias_contacto")) + 0.8 * pr


def regla_top3(df: pd.DataFrame) -> np.ndarray:
    """Réplica de Motor_Localizacion.Telefonos_orden_2 (el top3 del intradía) con datos del momento:
    1 días con contacto · 2 último contacto dentro del indicador de perdido · 3 prioridad · 4 celular ·
    5 menos barridos (aquí: menos intentos). Equivocados no cuentan (NUMERO_EQUIVOCADOS = 0); prioridad
    0 queda fuera (al fondo). Puntaje lexicográfico."""
    dias = _n(df, "dias_contacto")
    dc = mt._dias(df, "ult_contacto")
    reciente = np.where(np.nan_to_num(dc, nan=1e9) <= INDICADOR_PERDIDO_MESES * 30.4, 1.0 / (1 + np.nan_to_num(dc, nan=0)), 0.0)
    pr = pd.to_numeric(df.get("prioridad"), errors="coerce").fillna(2).to_numpy() if "prioridad" in df else np.full(len(df), 2.0)
    cel = (df.get("tipo", pd.Series("", index=df.index)) == "celular").to_numpy().astype(float)
    intentos = np.log1p(_n(df, "llamadas"))
    s = np.minimum(dias, 999) * 1e6 + reciente * 1e5 + np.minimum(pr, 9) * 1e3 + cel * 1e2 + (10 - np.minimum(intentos, 10))
    return np.where(pr == 0, -1.0, s)


# ─── Entrenar y comparar ─────────────────────────────────────────────────────────

def entrenar(df: pd.DataFrame, dias_prueba: int = DIAS_PRUEBA) -> tuple:
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    df = df.copy()
    df["dia"] = pd.to_datetime(df["dia"]).dt.date
    df["y"] = np.nan_to_num(mc._numero(df["objetivo"])).astype(int)
    corte = max(df["dia"]) - timedelta(days=dias_prueba - 1)
    ent, pru = df[df["dia"] < corte], df[df["dia"] >= corte]
    Xe, Xp = preparar(ent), preparar(pru)
    log = make_pipeline(StandardScaler(), LogisticRegression(max_iter=3000, C=1.0)).fit(Xe, ent["y"])
    arb = HistGradientBoostingClassifier(max_iter=300, learning_rate=0.06, max_leaf_nodes=31, l2_regularization=1.0,
                                         random_state=42).fit(Xe, ent["y"])
    v1_re = make_pipeline(StandardScaler(), LogisticRegression(max_iter=3000, C=1.0)).fit(mt.preparar(como_v1(ent)), ent["y"])
    puntajes = {
        "v2 logística": log.predict_proba(Xp)[:, 1],
        "v2 árboles": arb.predict_proba(Xp)[:, 1],
        "v1 reentrenado (mismos días)": v1_re.predict_proba(mt.preparar(como_v1(pru)))[:, 1],
        "regla de hoy (telefonos_estado)": mt.regla(como_v1(pru)),
        "regla nueva (fase 1)": regla_v2(pru),
        "top3 del intradía (réplica)": regla_top3(pru),
    }
    coef_v1 = mt.cargar()
    if coef_v1:
        puntajes["v1 en uso (coeficientes del 22/11)"] = mt.puntaje(coef_v1, como_v1(pru))
    y = pru["y"].to_numpy()
    comp = {}
    for nombre, p in puntajes.items():
        dec = mc.deciles(y, p)
        top30 = np.argsort(-np.asarray(p, dtype=float), kind="stable")[: int(len(p) * 0.3)]
        comp[nombre] = {"auc": mc.auc(y, p), "lift_decil_1": dec[0]["lift"],
                        "contactos_en_top30": float(y[top30].sum() / max(y.sum(), 1))}
    e1, e2 = excluye_v1(pru), excluye_v2(pru)
    excl = {}
    for nombre, mask in (("solo hoy los excluye", e1 & ~e2), ("solo la regla nueva los excluye", e2 & ~e1),
                         ("las dos los excluyen", e1 & e2), ("ninguna", ~e1 & ~e2)):
        excl[nombre] = {"filas": int(mask.sum()), "contactos": int(y[mask].sum()),
                        "tasa": float(y[mask].mean()) if mask.sum() else None}
    coef_log = mt._coeficientes(make_pipeline(StandardScaler(), LogisticRegression(max_iter=3000, C=1.0))
                                .fit(preparar(df), df["y"]), list(Xe.columns))
    mejor_base = max(v["auc"] for k, v in comp.items() if not k.startswith("v2"))
    rep = {"generado": datetime.now().strftime("%Y-%m-%d %H:%M"), "desde": str(min(df["dia"])), "hasta": str(max(df["dia"])),
           "corte_prueba": str(corte), "filas": int(len(df)), "filas_prueba": int(len(pru)), "tasa": float(df["y"].mean()),
           "comparacion": comp, "exclusiones_en_prueba": excl,
           "gana": bool(comp["v2 logística"]["auc"] - mejor_base >= 0.005
                        and comp["v2 árboles"]["auc"] - comp["v2 logística"]["auc"] <= mt.MAX_PERDIDA_ARBOLES),
           "deciles_v2": mc.deciles(y, puntajes["v2 logística"]),
           "pesos_v2": {k: round(v, 4) for k, v in sorted(coef_log["pesos"].items(), key=lambda kv: -abs(kv[1]))}}
    return coef_log, rep


def guardar(coef: dict, rep: dict, carpeta: Path = CARPETA) -> Path:
    carpeta.mkdir(parents=True, exist_ok=True)
    (carpeta / ARCHIVO.name).write_text(json.dumps({**coef, "reporte": rep}, indent=2, ensure_ascii=False), encoding="utf-8")
    ruta = carpeta / f"reporte_telefono_v2_{rep['hasta']}.json"
    ruta.write_text(json.dumps(rep, indent=2, ensure_ascii=False), encoding="utf-8")
    return ruta


def _imprimir(rep: dict) -> None:
    print(f"\n{rep['desde']} a {rep['hasta']} · {rep['filas']:,} filas · prueba desde {rep['corte_prueba']} "
          f"({rep['filas_prueba']:,}) · tasa {rep['tasa']:.2%}")
    print(f"{'ordenamiento':40} {'AUC':>6} {'lift d1':>8} {'contactos en el 30 % de arriba':>32}")
    for k, v in sorted(rep["comparacion"].items(), key=lambda kv: -kv[1]["auc"]):
        print(f"{k:40} {v['auc']:6.3f} {v['lift_decil_1']:8.2f} {v['contactos_en_top30']:31.1%}")
    print("\nExclusiones (semana de prueba):")
    for k, v in rep["exclusiones_en_prueba"].items():
        t = f"{v['tasa']:.2%}" if v["tasa"] is not None else "—"
        print(f"  {k:34} {v['filas']:>8,} filas  {v['contactos']:>6,} contactos  tasa {t}")
    print("\nPesos v2 más grandes:", list(rep["pesos_v2"].items())[:14])
    print("gana:", rep["gana"])


def main(argv=None):
    import argparse
    import sys
    ap = argparse.ArgumentParser(description="Modelo de teléfono v2 (fase 2)")
    ap.add_argument("accion", choices=("estimar", "entrenar", "evaluar"))
    ap.add_argument("--desde", type=date.fromisoformat)
    ap.add_argument("--hasta", type=date.fromisoformat)
    ap.add_argument("--muestra", type=int, default=30)
    ap.add_argument("--guardar-datos", default="")
    ap.add_argument("--datos", default="", help="pickle guardado (evaluar sin leer BigQuery)")
    a = ap.parse_args(argv)
    if a.accion == "evaluar":
        coef, rep = entrenar(pd.read_pickle(a.datos))
        _imprimir(rep)
        print("Guardado:", guardar(coef, rep))
        return
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from conexion_bigquery import get_bigquery_client
    client = get_bigquery_client()
    params = {"desde": a.desde, "hasta": a.hasta, "muestra": max(1, min(100, a.muestra))}
    print(f"La consulta leería {mc.leer(client, sql_entrenamiento(), params, estimar=True):.1f} GB.")
    if a.accion == "estimar":
        return
    df = mc.leer(client, sql_entrenamiento(), params)
    if a.guardar_datos:
        df.to_pickle(a.guardar_datos)
    coef, rep = entrenar(df)
    _imprimir(rep)
    print("Guardado:", guardar(coef, rep))


if __name__ == "__main__":
    main()
