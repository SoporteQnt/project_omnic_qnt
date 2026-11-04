"""
modelo_telefono.py — Qué teléfono de cada cliente marcar (jcdelgadillo 04/11/2026).

Pregunta: si hoy el predictivo marca ESTE número del cliente, ¿qué tan probable es que conteste el
titular? Hoy el Ciclo marca h1 = el mejor por la regla de telefonos_estado (contacto → tercero →
contestó → buzón → sin probar → no contesta; dentro, el contacto más reciente). El modelo aprende de
la misma historia por teléfono (cuántas veces y hace cuánto tuvo contacto, contestó, buzón, no
contesta, desconectado, equivocado; su último resultado; celular o fijo) y la pesa con datos.

Datos (sql_entrenamiento): registros predictivos de UN solo teléfono (con dos, el resultado no dice
cuál contestó) entre @desde y @hasta, muestra @muestra % por cliente-día. Objetivo = contacto efectivo
con el titular EN ESE número ese día (gestión con ese teléfono desde 10 min antes del inicio de la
campaña). Variables = la historia de ese número ANTES de ese día, contada como telefonos_estado:
gestiones de 24 meses y el marcador de un teléfono (cada campaña una vez, su última foto antes del día).

Se elige una regresión logística (si no pierde contra los árboles) porque se puede escribir en SQL
(sql_puntaje): el Ciclo ordena los teléfonos con esa expresión sobre Omnic_Telefonos_Estado, sin
puntuar en Python ni subir tablas. Solo se conecta si gana a la regla (gana).

CLI (lee BigQuery; nunca escribe):
    python modelo_telefono.py estimar  --desde 2026-09-22 --hasta 2026-11-03 --muestra 30
    python modelo_telefono.py entrenar --desde 2026-09-22 --hasta 2026-11-03 --muestra 30
Guarda modelos/modelo_telefono.json (coeficientes) y modelos/reporte_telefono_<fecha>.json.
"""

import json
import math
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

import modelo_contacto as mc

MESES_GESTIONES = 24          # = telefonos_estado.MESES_GESTIONES
MARCADOR_DESDE = "2024-12-01"  # el marcador de un teléfono que mira telefonos_estado
DIAS_PRUEBA = 7
MIN_FILAS = 2000
MIN_MEJORA_AUC = 0.02          # la logística debe superar a la regla por esto…
MAX_PERDIDA_ARBOLES = 0.01     # …y no quedar más de esto por debajo de los árboles
CLASES = ("contacto", "tercero", "contesta", "buzon", "no_contesta", "desconectado", "equivocado")
RECIENTES = ("intento", "contacto", "contesta", "equivocado", "desconectado")
CONTEOS = ("veces", "llamadas", *CLASES)
CARPETA = Path(__file__).resolve().parent / "modelos"
ARCHIVO = CARPETA / "modelo_telefono.json"
WEB = mc.WEB


def _clase_gestion() -> str:
    """= telefonos_estado.sql_estado (CTE g)."""
    return f"""CASE
      WHEN UPPER(ges_estadoContacto) = 'CLIENTE CONTACTADO' AND UPPER(IFNULL(ges_canal, '')) NOT IN ({mc._lista(WEB)}) THEN 'contacto'
      WHEN UPPER(ges_resultadoPrincipal) IN ('EQUIVOCADO', 'NO PERTENECE') OR UPPER(ges_resultadoDetalle) = 'TERCERO NO RELACIONADO' THEN 'equivocado'
      WHEN UPPER(ges_estadoContacto) = 'CONTACTO CON TERCERO' THEN 'tercero'
      WHEN UPPER(ges_resultadoPrincipal) IN ('SERVICIO SUSPENDIDO', 'DAÑADO', 'BLOQUEADO') THEN 'desconectado'
      WHEN UPPER(ges_resultadoPrincipal) IN ('BUZON DE VOZ', 'TELÉFONO APAGADO') THEN 'buzon'
      WHEN UPPER(ges_resultadoPrincipal) IN ('NO CONTESTA', 'NO CONTACTO') THEN 'no_contesta'
    END"""


def _clase_marcador(col: str = "resultado") -> str:
    """= telefonos_estado.sql_estado (CTE m): Contestada sin Procesar cuenta como contestó."""
    return f"""CASE
      WHEN {col} IN ({mc._lista(mc.CONTESTA)}) OR {col} = 'Contestada sin Procesar' THEN 'contesta'
      WHEN {col} = 'Maquina Contestadora' THEN 'buzon'
      WHEN {col} IN ('Marcado, no contestado', 'Ocupado') THEN 'no_contesta'
      WHEN {col} = 'Desconectado' THEN 'desconectado'
    END"""


def sql_entrenamiento() -> str:
    tel = mc._tel("Telefono1")
    conteos = ",\n    ".join(f"COUNTIF(e.clase = '{c}') AS {c}" for c in CLASES)
    return f"""
WITH m AS (
  SELECT CONCAT(CAST(Fecha AS STRING), '|', TRIM(Info1)) AS clave, Fecha AS dia, TRIM(Info1) AS cli,
    {tel} AS tel, IFNULL(k.ini, DATETIME(Fecha, TIME '08:00:00')) AS ini
  FROM `{mc.TABLA_MARCADOR}`
  LEFT JOIN (
    SELECT Fecha, CodCampanna, MIN(COALESCE(SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', Fecha_Llamada),
                                           SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaInicioMarcacion))) AS ini
    FROM `{mc.TABLA_MARCADOR}` WHERE Fecha BETWEEN @desde AND @hasta AND STARTS_WITH(IFNULL(Tipo, ''), 'Predictivo')
    GROUP BY 1, 2) k USING (Fecha, CodCampanna)
  WHERE Fecha BETWEEN @desde AND @hasta AND STARTS_WITH(IFNULL(Tipo, ''), 'Predictivo')
    AND IFNULL(TRIM(Info1), '') != '' AND IFNULL(TRIM(Telefono2), '') = '' AND {tel} IS NOT NULL AND {mc._MARCADO}
    AND MOD(ABS(FARM_FINGERPRINT(CONCAT(TRIM(Info1), CAST(Fecha AS STRING)))), 100) < @muestra
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Fecha, TRIM(Info1) ORDER BY k.ini, FechaMod DESC) = 1
),
r AS (SELECT MIN(dia) AS desde, MAX(dia) AS hasta FROM m),
pares AS (SELECT DISTINCT cli, tel FROM m),
g AS (
  SELECT ID_ContactoSalesforce AS cli, {mc._tel('ges_ubicacionContactoName')} AS tel, ges_fechaGestion AS f, 1 AS llamadas,
    {_clase_gestion()} AS clase
  FROM `{mc.TABLA_GESTIONES}`, r
  WHERE ges_fechaGestion >= DATETIME(DATE_SUB(r.desde, INTERVAL {MESES_GESTIONES} MONTH))
    AND ges_fechaGestion < DATETIME(DATE_ADD(r.hasta, INTERVAL 1 DAY))
    AND ID_ContactoSalesforce IN (SELECT cli FROM pares)
),
fotos AS (   -- marcador de un teléfono: una foto por campaña y día
  SELECT Fecha, CAST(CodCampanna AS STRING) AS camp, TRIM(Info1) AS cli, {tel} AS tel, resultado,
    GREATEST(IFNULL(SAFE_CAST(conteo_llamadas AS INT64), 1), 1) AS llamadas,
    COALESCE(SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', Fecha_Llamada), DATETIME(Fecha)) AS f
  FROM `{mc.TABLA_MARCADOR}`, r
  WHERE Fecha >= DATE '{MARCADOR_DESDE}' AND Fecha < r.hasta
    AND IFNULL(TRIM(Telefono2), '') = '' AND TRIM(Info1) IN (SELECT cli FROM pares)
),
mh AS (   -- por renglón de m, cada campaña anterior una vez: su última foto antes del día
  SELECT m.clave, o.f, o.llamadas, {_clase_marcador('o.resultado')} AS clase
  FROM m JOIN fotos o ON o.cli = m.cli AND o.tel = m.tel AND o.Fecha < m.dia
  QUALIFY ROW_NUMBER() OVER (PARTITION BY m.clave, o.camp ORDER BY o.Fecha DESC) = 1
),
e AS (
  SELECT clave, f, llamadas, clase FROM mh WHERE clase IS NOT NULL
  UNION ALL
  SELECT m.clave, g.f, g.llamadas, g.clase FROM m JOIN g ON g.cli = m.cli AND g.tel = m.tel
  WHERE g.clase IS NOT NULL AND g.f < DATETIME(m.dia)
),
v AS (
  SELECT clave, COUNT(*) AS veces, SUM(llamadas) AS llamadas, MAX(f) AS ult_intento,
    ARRAY_AGG(clase ORDER BY f DESC LIMIT 1)[OFFSET(0)] AS ultimo_resultado,
    {conteos},
    MAX(IF(clase = 'contacto', f, NULL)) AS ult_contacto, MAX(IF(clase = 'contesta', f, NULL)) AS ult_contesta,
    MAX(IF(clase = 'equivocado', f, NULL)) AS ult_equivocado, MAX(IF(clase = 'desconectado', f, NULL)) AS ult_desconectado
  FROM e GROUP BY 1
),
y AS (
  SELECT m.clave, LOGICAL_OR(g.clase = 'contacto' AND DATE(g.f) = m.dia AND g.f >= DATETIME_SUB(m.ini, INTERVAL 10 MINUTE)) AS contacto_hoy
  FROM m LEFT JOIN g ON g.cli = m.cli AND g.tel = m.tel AND DATE(g.f) = m.dia
  GROUP BY 1
)
SELECT m.clave, m.dia, m.cli, m.tel, IF(STARTS_WITH(m.tel, '3'), 'celular', 'fijo') AS tipo, v.* EXCEPT (clave),
  IFNULL(y.contacto_hoy, FALSE) AS objetivo
FROM m LEFT JOIN v USING (clave) LEFT JOIN y USING (clave)"""


# ─── Variables (las mismas en Python y en SQL) ──────────────────────────────────

def _dias(df: pd.DataFrame, col: str) -> np.ndarray:
    f = pd.to_datetime(df[col], errors="coerce") if col in df else pd.Series(pd.NaT, index=df.index)
    d = pd.to_datetime(df["dia"])
    return ((d - f.dt.normalize()).dt.days).to_numpy(dtype="float64", na_value=np.nan)


def preparar(df: pd.DataFrame) -> pd.DataFrame:
    X = pd.DataFrame(index=df.index)
    for c in CONTEOS:
        X[f"l_{c}"] = np.log1p(np.nan_to_num(mc._numero(df[c])) if c in df else 0.0)
    for c in RECIENTES:
        d = _dias(df, f"ult_{c}")
        X[f"nunca_{c}"] = np.isnan(d).astype(float)
        X[f"r_{c}"] = np.where(np.isnan(d), 0.0, 1.0 / (1.0 + np.clip(np.nan_to_num(d), 0, None) / 30.0))
    ult = df.get("ultimo_resultado", pd.Series("", index=df.index)).fillna("")
    for c in CLASES:
        X[f"ult_{c}"] = (ult == c).astype(float)
    X["celular"] = (df.get("tipo", pd.Series("", index=df.index)) == "celular").astype(float)
    return X


def _sql_variables(alias: str, hoy: str) -> dict:
    """{variable: expresión SQL} sobre una fila de Omnic_Telefonos_Estado (alias) con el día hoy."""
    out = {}
    for c in CONTEOS:
        out[f"l_{c}"] = f"LN(1 + IFNULL({alias}.{c}, 0))"
    for c in RECIENTES:
        col = f"{alias}.ult_{c}"
        out[f"nunca_{c}"] = f"IF({col} IS NULL, 1, 0)"
        out[f"r_{c}"] = f"IFNULL(1 / (1 + GREATEST(DATE_DIFF({hoy}, DATE({col}), DAY), 0) / 30), 0)"
    for c in CLASES:
        out[f"ult_{c}"] = f"IF({alias}.ultimo_resultado = '{c}', 1, 0)"
    out["celular"] = f"IF({alias}.tipo = 'celular', 1, 0)"
    return out


def sql_puntaje(coef: dict, alias: str = "t", hoy: str = "@hoy") -> str:
    """Expresión SQL del puntaje logit (más alto = marcar primero) con los coeficientes guardados."""
    exprs = _sql_variables(alias, hoy)
    partes = [f"{coef['intercepto']:.6f}"] + [f"({w:.6f}) * {exprs[v]}" for v, w in coef["pesos"].items() if abs(w) > 1e-9]
    return "(" + " + ".join(partes) + ")"


def regla(df: pd.DataFrame) -> np.ndarray:
    """La regla de hoy (telefonos_estado + sql_por_cliente) como puntaje: estado y luego el contacto
    y el contestó más recientes. Desconectado y equivocado van al fondo (no se marcan)."""
    n = lambda c: np.nan_to_num(mc._numero(df[c])) if c in df else np.zeros(len(df))
    dc, dq = _dias(df, "ult_contacto"), _dias(df, "ult_equivocado")
    equivocado = (n("equivocado") > 0) & (np.isnan(dc) | (np.nan_to_num(dq, nan=-1) < np.nan_to_num(dc, nan=1e9)))
    ult = df.get("ultimo_resultado", pd.Series("", index=df.index)).fillna("")
    desconectado = (n("desconectado") >= 3) & (ult == "desconectado")
    nivel = np.select([equivocado | desconectado, n("contacto") > 0, n("tercero") > 0, n("contesta") > 0, n("buzon") > 0,
                       n("no_contesta") > 0], [0, 6, 5, 4, 3, 1], default=2)
    rc = 1 / (1 + np.nan_to_num(dc, nan=99999) / 30)
    rq = 1 / (1 + np.nan_to_num(_dias(df, "ult_contesta"), nan=99999) / 30)
    return nivel + 0.5 * rc + 0.4 * rq


# ─── Entrenar ────────────────────────────────────────────────────────────────────

def entrenar(df: pd.DataFrame, dias_prueba: int = DIAS_PRUEBA) -> tuple:
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    df = df.copy()
    df["dia"] = pd.to_datetime(df["dia"]).dt.date
    df["y"] = np.nan_to_num(mc._numero(df["objetivo"])).astype(int)
    if len(df) < MIN_FILAS:
        return None, {"error": f"Solo {len(df)} filas."}
    corte = max(df["dia"]) - timedelta(days=dias_prueba - 1)
    ent, pru = df[df["dia"] < corte], df[df["dia"] >= corte]
    Xe, Xp = preparar(ent), preparar(pru)
    log = make_pipeline(StandardScaler(), LogisticRegression(max_iter=2000, C=1.0))
    arb = HistGradientBoostingClassifier(max_iter=300, learning_rate=0.06, max_leaf_nodes=31, l2_regularization=1.0,
                                         random_state=42)
    res = {}
    for nombre, mod in (("logistica", log), ("arboles", arb)):
        mod.fit(Xe, ent["y"])
        p = mod.predict_proba(Xp)[:, 1]
        res[nombre] = {"auc": mc.auc(pru["y"], p), "brier": mc.brier(pru["y"], p), "deciles": mc.deciles(pru["y"], p)}
    rg = regla(pru)
    rep = {"generado": datetime.now().strftime("%Y-%m-%d %H:%M"), "desde": str(min(df["dia"])), "hasta": str(max(df["dia"])),
           "corte_prueba": str(corte), "filas": int(len(df)), "filas_prueba": int(len(pru)), "tasa": float(df["y"].mean()),
           "candidatos": {n: {"auc": r["auc"], "brier": r["brier"], "lift_decil_1": r["deciles"][0]["lift"]} for n, r in res.items()},
           "auc_regla": mc.auc(pru["y"], rg), "deciles_logistica": res["logistica"]["deciles"], "deciles_regla": mc.deciles(pru["y"], rg)}
    rep["gana"] = bool(res["logistica"]["auc"] - rep["auc_regla"] >= MIN_MEJORA_AUC
                       and res["arboles"]["auc"] - res["logistica"]["auc"] <= MAX_PERDIDA_ARBOLES)
    final = make_pipeline(StandardScaler(), LogisticRegression(max_iter=2000, C=1.0)).fit(preparar(df), df["y"])
    return _coeficientes(final, list(Xe.columns)), rep


def _coeficientes(pipe, variables: list) -> dict:
    """Pesos sobre las variables sin escalar (para escribir el puntaje en SQL)."""
    sc, lr = pipe[0], pipe[-1]
    escala = np.where(sc.scale_ == 0, 1.0, sc.scale_)
    w = lr.coef_[0] / escala
    b = float(lr.intercept_[0] - np.sum(lr.coef_[0] * sc.mean_ / escala))
    return {"intercepto": b, "pesos": {v: float(x) for v, x in zip(variables, w)}}


def puntaje(coef: dict, df: pd.DataFrame) -> np.ndarray:
    X = preparar(df)
    z = coef["intercepto"] + sum(X[v].to_numpy() * w for v, w in coef["pesos"].items())
    return 1 / (1 + np.exp(-z))


def guardar(coef: dict, rep: dict, carpeta: Path = CARPETA) -> Path:
    carpeta.mkdir(parents=True, exist_ok=True)
    (carpeta / ARCHIVO.name).write_text(json.dumps({**coef, "reporte": rep}, indent=2, ensure_ascii=False), encoding="utf-8")
    ruta = carpeta / f"reporte_telefono_{rep['hasta']}.json"
    ruta.write_text(json.dumps(rep, indent=2, ensure_ascii=False), encoding="utf-8")
    return ruta


def cargar(ruta: Path = ARCHIVO):
    """Coeficientes guardados o None."""
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


DIAS_REENTRENO = 40
MAX_GB_REENTRENO = 40


def reentrenar(client, hasta: date, dias: int = DIAS_REENTRENO, muestra: int = 30, carpeta: Path = CARPETA) -> dict:
    """Reentreno semanal (como modelo_contacto.reentrenar): reemplaza los coeficientes SOLO si gana a la
    regla; si no, siguen los anteriores. {reemplazado, texto, reporte}."""
    params = {"desde": hasta - timedelta(days=dias - 1), "hasta": hasta, "muestra": muestra}
    gb = mc.leer(client, sql_entrenamiento(), params, estimar=True)
    if gb > MAX_GB_REENTRENO:
        return {"reemplazado": False, "texto": f"Modelo de teléfono: no se reentrenó, la consulta leería {gb:.1f} GB "
                                              f"(tope {MAX_GB_REENTRENO}). Sigue el anterior."}
    coef, rep = entrenar(mc.leer(client, sql_entrenamiento(), params))
    if coef is None:
        return {"reemplazado": False, "texto": f"Modelo de teléfono: no se reentrenó ({rep['error']}). Sigue el anterior.",
                "reporte": rep}
    dec = lambda v: f"{v:.3f}".replace(".", ",")
    cifras = f"{rep['desde']} a {rep['hasta']}: AUC {dec(rep['candidatos']['logistica']['auc'])} vs regla {dec(rep['auc_regla'])}"
    if rep["gana"]:
        guardar(coef, rep, carpeta)
        return {"reemplazado": True, "texto": f"Modelo de teléfono reentrenado y en uso ({cifras}).", "reporte": rep}
    carpeta.mkdir(parents=True, exist_ok=True)
    (carpeta / f"reporte_telefono_{rep['hasta']}_no_gano.json").write_text(json.dumps(rep, indent=2, ensure_ascii=False),
                                                                          encoding="utf-8")
    return {"reemplazado": False, "texto": f"Modelo de teléfono: el reentreno no ganó a la regla ({cifras}). Sigue el anterior.",
            "reporte": rep}


def main(argv=None):
    import argparse
    import sys
    ap = argparse.ArgumentParser(description="Modelo de qué teléfono marcar")
    ap.add_argument("accion", choices=("estimar", "entrenar"))
    ap.add_argument("--desde", required=True, type=date.fromisoformat)
    ap.add_argument("--hasta", required=True, type=date.fromisoformat)
    ap.add_argument("--muestra", type=int, default=30)
    ap.add_argument("--guardar-datos", default="", help="pickle con los datos (para analizar sin volver a leer)")
    a = ap.parse_args(argv)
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
    print(json.dumps({k: v for k, v in rep.items() if not k.startswith("deciles")}, indent=2, ensure_ascii=False))
    for x, z in zip(rep.get("deciles_logistica", []), rep.get("deciles_regla", [])):
        print(f"  decil {x['decil']:>2}: modelo {x['tasa']:6.2%} ({x['p_media']:6.2%}) · regla {z['tasa']:6.2%}")
    if coef:
        print("Guardado:", guardar(coef, rep))


if __name__ == "__main__":
    main()
