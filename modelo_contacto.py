"""
modelo_contacto.py — Probabilidad de contacto por cliente para el agente del marcador
(jcdelgadillo 03/11/2026, rama jc/modelo-contacto).

Pregunta: si marcamos hoy a este cliente en un predictivo, ¿qué tan probable es que tenga
contacto efectivo ese día? Sirve para que el Estratega (agente_marcador.py):
  1. ordene la base antes de cargarla (el marcador va de arriba hacia abajo y muchas veces no
     termina): dentro de los puestos de cada estrategia del banco, los más probables primero, así
     las pruebas del banco siguen repartidas parejo (reordenar);
  2. dé en el comité los contactos esperados de cada base sumando las probabilidades de sus
     clientes, en vez del promedio de la operación.
  3. escoja quién entra a las bases del Ciclo en Sin contacto, Perdidos y Localización: cada mañana
     se puntúan los clientes sin contacto en el mes (sql_puntuar_libres → Omnic_Ciclo_Puntajes) y
     ciclo.armar toma primero los más probables (prueba 03/11: escogiendo el 25 % mejor por día y
     grupo, +11 % de primeros contactos frente al orden del Ciclo).
Desde el 04/11/2026 aprende el PRIMER contacto del mes (objetivo «primer_mes»: lo que suma a la meta
de Diario); quien ya contestó en el mes vale 0 aunque conteste.
Sus números se corrigen con lo que de verdad salió en los clientes marcados (calibrar, cada domingo,
con el histórico de puntajes): no cambia a quién escoge, solo cuántos contactos promete.
Solo se conecta si en la prueba gana claramente (gana): el decil superior contacta al menos
MIN_LIFT_DECIL veces el promedio Y el AUC supera al de la regla actual del Ciclo en MIN_MEJORA_AUC.
Y aun así queda detrás de agente_marcador.modelo_contacto (config.json), apagado por defecto.

Datos (una sola consulta, sql_entrenamiento): cada cliente marcado en un predictivo de
SalesForce.Campanas_Marcador (un renglón por cliente y día: la primera campaña del día), con una
muestra por FARM_FINGERPRINT (@muestra %, para no leer de más). Objetivo = contacto efectivo
("Cliente contactado", sin web/FB/IG, MySql.qnt_GestionOportunidad) ese día desde 10 min antes de
que la campaña empezó a marcar (la misma regla del contacto de la tarea en ciclo_bq). Todas las
variables de historia se calculan con lo que había ANTES de ese día (sin mirar el futuro):
días desde el último contacto efectivo y desde la última gestión, contactos en 90 y 365 días,
gestiones en 30 días, si ESE teléfono ya tuvo contacto, barridos e intentos en el marcador en 30
días, si contestó o fue positivo de IVR en 30 días. Del intradía de hoy solo lo que casi no cambia:
grupo de operación, saldo capital, productos, altura de mora y nivel P1 (Fecha_Ultimo_contacto no:
ya trae el futuro). Hora de inicio, franja y día de la semana de la campaña.

Validación por fecha: se entrena con los días viejos y se mide con los últimos DIAS_PRUEBA (como
se usaría). Se comparan una regresión logística y un modelo de árboles (HistGradientBoosting) con
la regla actual del Ciclo (localizados primero, luego el contacto más reciente) y se guarda el mejor.

CLI (lee BigQuery con config/google_key.json; nunca escribe en BigQuery):
    python modelo_contacto.py estimar  --desde 2026-09-22 --hasta 2026-11-01 --muestra 30   # solo GB (dry run)
    python modelo_contacto.py entrenar --desde 2026-09-22 --hasta 2026-11-01 --muestra 30
Guarda modelos/modelo_contacto.joblib y modelos/reporte_contacto_<fecha>.json (fuera de git).

Sin Flask: el cliente de BigQuery llega como parámetro.
"""

import json
import math
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

P = "capable-arbor-209819"
TABLA_MARCADOR = f"{P}.SalesForce.Campanas_Marcador"      # = ciclo.TABLA_MARCADOR
TABLA_GESTIONES = f"{P}.MySql.qnt_GestionOportunidad"     # = ciclo.TABLA_GESTIONES
TABLA_INTRADIA = f"{P}.Campanas.Campanas_intradia"        # = ciclo.TABLA_INTRADIA
WEB = ("PAGINA WEB", "FACEBOOK", "INSTAGRAM")             # = ciclo.WEB
CONTESTA = ("Efectiva Audio 1", "Predictivo - Contesto Agente", "Cola Opcion (Marco 1)", "Ingreso Cola",
            "Envia WhatsApp")                              # = telefonos_estado.CONTESTA
# = ciclo_bq._MARCADO: el marcador tomó el registro
_MARCADO = ("(NOT STARTS_WITH(IFNULL(resultado, 'No Marcado'), 'No Marcado') AND (IFNULL(SAFE_CAST(conteo_llamadas AS INT64), 0) > 0 "
            "OR NOT STARTS_WITH(IFNULL(resultado, ''), 'Pendiente Marcar')))")
MESES_HISTORIA = 12        # historia de gestiones que se mira antes de cada día
DIAS_PRUEBA = 7            # los últimos días del rango van a la prueba
MIN_FILAS = 2000           # con menos no se entrena
MIN_LIFT_DECIL = 1.5       # el 10 % mejor debe contactar ≥ 1,5 × el promedio…
MIN_MEJORA_AUC = 0.03      # …y el AUC superar al de la regla del Ciclo en 0,03
SIN_DATO_DIAS = 9999       # "nunca" en los días desde: va con su bandera aparte
DIAS_REENTRENO = 40        # ventana del reentreno semanal (hasta el día anterior)
MAX_GB_REENTRENO = 40      # si la consulta del reentreno leería más, no se corre
MIN_PRIMEROS_CALIBRAR = 300       # primeros contactos reales (con puntaje guardado) para corregir los números
PENDIENTE_CALIBRAR = (0.5, 1.5)   # la corrección no puede aplanar ni estirar el puntaje más que esto

CARPETA = Path(__file__).resolve().parent / "modelos"
ARCHIVO_MODELO = CARPETA / "modelo_contacto.joblib"
ARCHIVO_CALIBRACION = CARPETA / "calibracion_contacto.json"

GRUPOS = ("DIGITAL", "RBK", "MANTENIMIENTO", "JURIDICO", "RECAUDO", "SATELITES", "OTROS")
NUMERICAS = ["dias_ult_contacto", "dias_ult_gestion", "contactos_90d", "contactos_365d", "gestiones_30d",
             "tel_contacto_antes", "dias_ult_contacto_tel", "tel_celular", "barridos_30d", "intentos_30d",
             "contesto_30d", "positivo_ivr_30d", "saldo", "productos", "altura_mora", "p1", "hora", "dow", "franja_pm",
             "contactado_mes"]
# Qué aprende el modelo: «contacto» = el titular contestó ese día; «primer_mes» = contestó y era su primer
# contacto del mes (lo que suma al contacto del mes de Diario y a la meta; jcdelgadillo 04/11/2026).
OBJETIVOS = ("contacto", "primer_mes")


def _lista(valores) -> str:
    return ", ".join("'" + str(v).replace("'", "\\'") + "'" for v in valores)


def _tel(col: str) -> str:
    """= ciclo._tel: últimos 10 dígitos si es celular 3… o fijo 60…, si no NULL."""
    x = f"RIGHT(REGEXP_REPLACE(IFNULL({col}, ''), r'\\D', ''), 10)"
    return f"IF(REGEXP_CONTAINS({x}, r'^(3\\d{{9}}|60\\d{{8}})$'), {x}, NULL)"


def _sql_variables(cte_m: str, grupo_sql: str, objetivo: bool) -> str:
    """Consulta de variables sobre `m` = (clave, dia, cli, tel, ini): cte_m es el SQL que arma m.
    Lee el marcador de los 30 días antes y las gestiones de MESES_HISTORIA meses antes del primer
    día de m, solo de sus clientes. grupo_sql = ciclo._sql_grupo('i.Operado_Por__c').
    objetivo = también el contacto del mismo día (para entrenar)."""
    import ciclo as ci
    web = _lista(WEB)
    obj = (",\n    LOGICAL_OR(g.efectivo AND DATE(g.f) = m.dia AND g.f >= DATETIME_SUB(m.ini, INTERVAL 10 MINUTE)) AS contacto"
           if objetivo else "")
    hasta_g = "DATE_ADD(r.hasta, INTERVAL 1 DAY)" if objetivo else "r.hasta"
    return f"""
WITH m AS ({cte_m}),
r AS (SELECT MIN(dia) AS desde, MAX(dia) AS hasta FROM m),
clis AS (SELECT DISTINCT cli FROM m),
g AS (
  SELECT ID_ContactoSalesforce AS cli, ges_fechaGestion AS f,
    (UPPER(IFNULL(ges_estadoContacto, '')) = 'CLIENTE CONTACTADO' AND UPPER(IFNULL(ges_canal, '')) NOT IN ({web})) AS efectivo,
    {_tel('ges_ubicacionContactoName')} AS tel
  FROM `{TABLA_GESTIONES}`, r
  WHERE ges_fechaGestion >= DATETIME(DATE_SUB(r.desde, INTERVAL {MESES_HISTORIA} MONTH))
    AND ges_fechaGestion < DATETIME({hasta_g})
    AND ID_ContactoSalesforce IN (SELECT cli FROM clis)
),
h AS (   -- marcador de los 30 días antes (cualquier tipo de campaña), un renglón por cliente × día × campaña
  SELECT DISTINCT Fecha AS dia, CAST(CodCampanna AS STRING) AS camp, TRIM(Info1) AS cli,
    IFNULL(SAFE_CAST(conteo_llamadas AS INT64), 0) AS intentos,
    IFNULL(resultado, '') IN ({_lista(CONTESTA)}) AS contesto,
    (Tipo IN ('Audio', 'Cola', 'ColaOpcion') AND IFNULL(resultado, '') IN ('Efectiva Audio 1', 'Cola Opcion (Marco 1)')) AS positivo
  FROM `{TABLA_MARCADOR}`, r
  WHERE Fecha BETWEEN DATE_SUB(r.desde, INTERVAL 30 DAY) AND DATE_SUB(r.hasta, INTERVAL 1 DAY)
    AND TRIM(Info1) IN (SELECT cli FROM clis) AND {_MARCADO}
),
vg AS (
  SELECT m.clave,
    DATE_DIFF(m.dia, DATE(MAX(IF(g.efectivo AND g.f < DATETIME(m.dia), g.f, NULL))), DAY) AS dias_ult_contacto,
    DATE_DIFF(m.dia, DATE(MAX(IF(g.f < DATETIME(m.dia), g.f, NULL))), DAY) AS dias_ult_gestion,
    COUNT(DISTINCT IF(g.efectivo AND g.f < DATETIME(m.dia) AND g.f >= DATETIME(DATE_SUB(m.dia, INTERVAL 90 DAY)), DATE(g.f), NULL)) AS contactos_90d,
    COUNT(DISTINCT IF(g.efectivo AND g.f < DATETIME(m.dia) AND g.f >= DATETIME(DATE_SUB(m.dia, INTERVAL 365 DAY)), DATE(g.f), NULL)) AS contactos_365d,
    COUNTIF(g.f < DATETIME(m.dia) AND g.f >= DATETIME(DATE_SUB(m.dia, INTERVAL 30 DAY))) AS gestiones_30d,
    LOGICAL_OR(g.efectivo AND g.tel = m.tel AND g.f < DATETIME(m.dia)) AS tel_contacto_antes,
    DATE_DIFF(m.dia, DATE(MAX(IF(g.efectivo AND g.tel = m.tel AND g.f < DATETIME(m.dia), g.f, NULL))), DAY) AS dias_ult_contacto_tel,
    -- ya contestó este mes antes de hoy: su contacto de hoy no suma al contacto del mes
    LOGICAL_OR(g.efectivo AND g.f >= DATETIME(DATE_TRUNC(m.dia, MONTH)) AND g.f < DATETIME(m.dia)) AS contactado_mes{obj}
  FROM m LEFT JOIN g ON g.cli = m.cli
  GROUP BY m.clave, m.dia, m.tel, m.ini
),
vh AS (
  SELECT m.clave, COUNT(DISTINCT h.dia) AS barridos_30d, IFNULL(SUM(h.intentos), 0) AS intentos_30d,
    COUNTIF(h.contesto) AS contesto_30d, COUNTIF(h.positivo) AS positivo_ivr_30d
  FROM m LEFT JOIN h ON h.cli = m.cli AND h.dia < m.dia AND h.dia >= DATE_SUB(m.dia, INTERVAL 30 DAY)
  GROUP BY 1
),
i AS (
  SELECT Contacto__c AS cli, {grupo_sql} AS grupo, {ci.sql_fuera_modelo('i.Operado_Por__c')} AS fuera,
    IFNULL(i.Saldo_Capital_cliente, 0) AS saldo,
    IFNULL(i.Productos_cliente, 0) AS productos, IFNULL(i.Altura_mora, 0) AS altura_mora, IFNULL(i.Nivel_p = 'P1', FALSE) AS p1
  FROM `{TABLA_INTRADIA}` i WHERE Contacto__c IN (SELECT cli FROM clis)
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
)
SELECT m.clave, m.dia, m.cli, vg.* EXCEPT (clave), vh.* EXCEPT (clave),
  STARTS_WITH(IFNULL(m.tel, ''), '3') AS tel_celular,
  IFNULL(i.grupo, 'OTROS') AS grupo, i.saldo, i.productos, i.altura_mora, i.p1,
  EXTRACT(HOUR FROM m.ini) AS hora, EXTRACT(DAYOFWEEK FROM m.dia) AS dow, TIME(m.ini) >= TIME '11:30:00' AS franja_pm
FROM m JOIN vg USING (clave) JOIN vh USING (clave) LEFT JOIN i ON i.cli = m.cli
WHERE NOT IFNULL(i.fuera, FALSE)   -- ciclo.FUERA_MODELO (Moracero): ni se entrena ni se puntúa"""


def sql_entrenamiento(grupo_sql: str) -> str:
    """Un renglón por cliente marcado en un predictivo entre @desde y @hasta (muestra @muestra %),
    con sus variables y el objetivo `contacto`."""
    m = f"""
  SELECT CONCAT(CAST(Fecha AS STRING), '|', TRIM(Info1)) AS clave, Fecha AS dia, TRIM(Info1) AS cli,
    {_tel('Telefono1')} AS tel, IFNULL(k.ini, DATETIME(Fecha, TIME '08:00:00')) AS ini
  FROM `{TABLA_MARCADOR}`
  LEFT JOIN (   -- inicio de la campaña = su primera llamada; FechaInicioMarcacion se reescribe si se reanuda
    SELECT Fecha, CodCampanna, MIN(COALESCE(SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', Fecha_Llamada),
                                           SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaInicioMarcacion))) AS ini
    FROM `{TABLA_MARCADOR}` WHERE Fecha BETWEEN @desde AND @hasta AND STARTS_WITH(IFNULL(Tipo, ''), 'Predictivo')
    GROUP BY 1, 2) k USING (Fecha, CodCampanna)
  WHERE Fecha BETWEEN @desde AND @hasta AND STARTS_WITH(IFNULL(Tipo, ''), 'Predictivo')
    AND IFNULL(TRIM(Info1), '') != '' AND {_MARCADO}
    AND MOD(ABS(FARM_FINGERPRINT(CONCAT(TRIM(Info1), CAST(Fecha AS STRING)))), 100) < @muestra
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Fecha, TRIM(Info1) ORDER BY k.ini, FechaMod DESC) = 1"""
    return _sql_variables(m, grupo_sql, objetivo=True)


def sql_puntuar_dia(grupo_sql: str, tabla_clientes: str, tabla_tareas: str) -> str:
    """Variables de los clientes de las tareas predictivas aprobadas con envío @hoy (Omnic_Ciclo_Clientes:
    los ids nunca van como parámetro). clave = tarea_id|Contacto__c; la hora sale de la franja."""
    m = f"""
  SELECT CONCAT(c.tarea_id, '|', c.Contacto__c) AS clave, @hoy AS dia, c.Contacto__c AS cli,
    {_tel('c.Telefono')} AS tel,
    DATETIME(@hoy, IF(t.franja = 'PM', TIME '13:00:00', TIME '08:00:00')) AS ini
  FROM `{tabla_clientes}` c JOIN `{tabla_tareas}` t ON t.id = c.tarea_id
  WHERE c.fecha_envio = @hoy AND t.fecha_envio = @hoy AND t.estado = 'aprobada' AND t.canal = 'Predictivo'"""
    return _sql_variables(m, grupo_sql, objetivo=False)


def sql_puntuar_libres(grupo_sql: str, tabla_tel: str = "") -> str:
    """Variables de @hoy de los clientes que pueden dar un primer contacto del mes (localizados, perdidos
    y no localizados sin contacto desde el primer día del mes; ~420k, ~1,6 GB): con su puntaje el Ciclo
    escoge quién entra a las bases de Sin contacto, Perdidos y Localización (ciclo.ETAPAS_MODELO).
    clave = hoy|Contacto__c; hora de la mañana. Teléfono = el que el Ciclo va a marcar: h1 de tabla_tel
    (Omnic_Telefonos_Cliente, el mejor según el modelo de teléfono) y, si no tiene, Teléfono 1: así el
    cliente con solo números malos baja (al entrenar es el número que de verdad se marcó)."""
    tel = f"COALESCE(tc.h1, {_tel('i.Telefono_1')})" if tabla_tel else _tel("i.Telefono_1")
    m = f"""
  SELECT CONCAT(CAST(@hoy AS STRING), '|', i.Contacto__c) AS clave, @hoy AS dia, i.Contacto__c AS cli,
    {tel} AS tel, DATETIME(@hoy, TIME '08:00:00') AS ini
  FROM `{TABLA_INTRADIA}` i{f" LEFT JOIN `{tabla_tel}` tc ON tc.cli = i.Contacto__c" if tabla_tel else ""}
  WHERE IFNULL(i.Contacto__c, '') != '' AND i.localizado_historico IN ('LOCALIZADO', 'PERDIDO', 'NO_LOCALIZADO')
    AND IFNULL(DATE(i.Fecha_Ultimo_contacto, 'America/Bogota') < DATE_TRUNC(@hoy, MONTH), TRUE)
    -- = filtros de ciclo._sql_base: mora -99 (122k) nunca se marca y el modelo no la conoce (le daba 10 %)
    AND IFNULL(i.Altura_mora, 0) != -99 AND UPPER(IFNULL(i.Operado_Por__c, '')) != 'PAZ_SALVO'
  QUALIFY ROW_NUMBER() OVER (PARTITION BY i.Contacto__c ORDER BY i.Contacto__c) = 1"""
    return _sql_variables(m, grupo_sql, objetivo=False)


def leer(client, sql: str, params: dict, estimar: bool = False):
    """DataFrame de la consulta; con estimar = solo los GB que leería (dry run, gratis)."""
    from google.cloud import bigquery
    tipos = {date: "DATE", int: "INT64", str: "STRING"}
    cfg = bigquery.QueryJobConfig(
        query_parameters=[bigquery.ScalarQueryParameter(k, tipos[type(v)], v) for k, v in params.items()],
        dry_run=estimar, use_query_cache=not estimar)
    job = client.query(sql, job_config=cfg)
    if estimar:
        return job.total_bytes_processed / 1e9
    return job.result().to_dataframe(create_bqstorage_client=False)


# ─── Variables y regla de hoy (sin BigQuery) ────────────────────────────────────

def _numero(s: pd.Series) -> np.ndarray:
    try:
        return s.to_numpy(dtype="float64", na_value=np.nan)
    except (TypeError, ValueError):
        return pd.to_numeric(s, errors="coerce").to_numpy(dtype="float64", na_value=np.nan)


def preparar(df: pd.DataFrame) -> pd.DataFrame:
    """Matriz de variables: numéricas (los «nunca» con su bandera y SIN_DATO_DIAS), saldo en log y el
    grupo en columnas 0/1 con la lista fija GRUPOS (la misma al entrenar y al puntuar)."""
    X = pd.DataFrame(index=df.index)
    for c in NUMERICAS:   # BigQuery trae Int64 / boolean con vacíos (NA): a float con NaN
        X[c] = _numero(df[c]) if c in df else np.nan
    for c in ("dias_ult_contacto", "dias_ult_gestion", "dias_ult_contacto_tel"):
        X[f"nunca_{c[9:]}"] = X[c].isna().astype(float)
        X[c] = X[c].fillna(SIN_DATO_DIAS)
    for c in ("tel_contacto_antes", "tel_celular", "p1", "franja_pm", "contactado_mes"):
        X[c] = X[c].fillna(0).astype(float)
    X["saldo"] = np.log1p(X["saldo"].fillna(0).clip(lower=0))
    grupo = df.get("grupo", pd.Series("OTROS", index=df.index)).fillna("OTROS")
    for g in GRUPOS:
        X[f"grupo_{g}"] = (grupo == g).astype(float)
    return X


def regla_ciclo(df: pd.DataFrame) -> np.ndarray:
    """Puntaje de la regla de hoy, para comparar: localizados (contacto ≤ 6 meses) primero, luego
    perdidos y al final los nunca localizados; dentro de cada uno, el contacto más reciente."""
    d = _numero(df["dias_ult_contacto"]) if "dias_ult_contacto" in df else np.full(len(df), np.nan)
    nivel = np.where(np.isnan(d), 0, np.where(d <= 183, 2, 1))
    return nivel + 1 / (1 + np.nan_to_num(d, nan=SIN_DATO_DIAS) / 30)


# ─── Métricas ──────────────────────────────────────────────────────────────────

def auc(y, p) -> float:
    from sklearn.metrics import roc_auc_score
    y = np.asarray(y)
    return float(roc_auc_score(y, p)) if 0 < y.sum() < len(y) else float("nan")


def deciles(y, p, n=10) -> list:
    """[{decil, filas, contactos, tasa, lift, p_media}] del puntaje más alto (1) al más bajo, para
    lift y calibración (p_media = lo que el puntaje esperaba; solo tiene sentido si p es probabilidad)."""
    y, p = np.asarray(y, dtype=float), np.asarray(p, dtype=float)
    orden = np.argsort(-p, kind="stable")
    base = y.mean() if len(y) else 0.0
    out = []
    for k, idx in enumerate(np.array_split(orden, n), start=1):
        if not len(idx):
            continue
        tasa = y[idx].mean()
        out.append({"decil": k, "filas": int(len(idx)), "contactos": int(y[idx].sum()), "tasa": float(tasa),
                    "lift": float(tasa / base) if base else float("nan"), "p_media": float(p[idx].mean())})
    return out


def brier(y, p) -> float:
    y, p = np.asarray(y, dtype=float), np.asarray(p, dtype=float)
    return float(np.mean((p - y) ** 2)) if len(y) else float("nan")


def gana(reporte: dict) -> bool:
    """El modelo se conecta solo si gana claramente en la prueba (ver el docstring del módulo)."""
    m = reporte.get("prueba", {})
    try:
        return (m["deciles_modelo"][0]["lift"] >= MIN_LIFT_DECIL
                and m["auc_modelo"] - m["auc_regla"] >= MIN_MEJORA_AUC)
    except (KeyError, IndexError, TypeError):
        return False


# ─── Entrenar ──────────────────────────────────────────────────────────────────

def candidatos() -> dict:
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    return {
        "logistica": make_pipeline(SimpleImputer(strategy="median"), StandardScaler(), LogisticRegression(max_iter=1000)),
        "arboles": HistGradientBoostingClassifier(max_iter=300, learning_rate=0.06, max_leaf_nodes=31,
                                                  l2_regularization=1.0, random_state=42),
    }


def entrenar(df: pd.DataFrame, dias_prueba: int = DIAS_PRUEBA, objetivo: str = "primer_mes") -> tuple:
    """(modelo elegido o None, reporte). Entrena con los días anteriores a los últimos dias_prueba y
    mide en esos últimos días; el elegido (mejor AUC en la prueba) se vuelve a entrenar con todo.
    objetivo (OBJETIVOS): «primer_mes» = contestó y no había contestado antes en el mes."""
    df = df.copy()
    df["dia"] = pd.to_datetime(df["dia"]).dt.date
    df["contacto"] = _numero(df["contacto"]).astype(float)
    df["contacto"] = np.nan_to_num(df["contacto"]).astype(int)
    if objetivo == "primer_mes":
        ya = np.nan_to_num(_numero(df["contactado_mes"])).astype(int) if "contactado_mes" in df else 0
        df["contacto"] = df["contacto"] * (1 - ya)
    if len(df) < MIN_FILAS:
        return None, {"error": f"Solo {len(df)} filas: hacen falta al menos {MIN_FILAS}."}
    corte = max(df["dia"]) - timedelta(days=dias_prueba - 1)
    ent, pru = df[df["dia"] < corte], df[df["dia"] >= corte]
    if ent["contacto"].nunique() < 2 or pru["contacto"].nunique() < 2:
        return None, {"error": "Entre los días de entrenamiento o de prueba no hay contactos y no contactos."}
    Xe, Xp = preparar(ent), preparar(pru)
    resultados, modelos = {}, {}
    for nombre, mod in candidatos().items():
        mod.fit(Xe, ent["contacto"])
        p = mod.predict_proba(Xp)[:, 1]
        modelos[nombre] = mod
        resultados[nombre] = {"auc": auc(pru["contacto"], p), "brier": brier(pru["contacto"], p),
                              "deciles": deciles(pru["contacto"], p)}
    elegido = max(resultados, key=lambda n: (resultados[n]["auc"] if not math.isnan(resultados[n]["auc"]) else -1))
    regla = regla_ciclo(pru)
    reporte = {
        "generado": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "desde": str(min(df["dia"])), "hasta": str(max(df["dia"])), "corte_prueba": str(corte),
        "filas": int(len(df)), "filas_entreno": int(len(ent)), "filas_prueba": int(len(pru)),
        "tasa_contacto": float(df["contacto"].mean()), "elegido": elegido, "objetivo": objetivo,
        "candidatos": {n: {"auc": r["auc"], "brier": r["brier"], "lift_decil_1": r["deciles"][0]["lift"]}
                       for n, r in resultados.items()},
        "prueba": {"auc_modelo": resultados[elegido]["auc"], "auc_regla": auc(pru["contacto"], regla),
                   "brier_modelo": resultados[elegido]["brier"],
                   "deciles_modelo": resultados[elegido]["deciles"], "deciles_regla": deciles(pru["contacto"], regla)},
        "por_grupo": _por_grupo(pru, modelos[elegido].predict_proba(Xp)[:, 1]),
        "variables": list(Xe.columns),
    }
    reporte["gana"] = gana(reporte)
    final = candidatos()[elegido]
    final.fit(preparar(df), df["contacto"])
    return final, reporte


def _por_grupo(df: pd.DataFrame, p) -> list:
    """Por grupo de operación en la prueba: filas, contactos reales y esperados (calibración) y el
    lift del 10 % mejor dentro del grupo."""
    out = []
    d = df.assign(_p=p)
    for g, x in d.groupby(d["grupo"].fillna("OTROS")):
        if len(x) < 200:
            continue
        dec = deciles(x["contacto"], x["_p"])
        out.append({"grupo": g, "filas": int(len(x)), "contactos": int(x["contacto"].sum()),
                    "esperados": float(x["_p"].sum()), "lift_decil_1": dec[0]["lift"] if dec else None})
    return sorted(out, key=lambda r: -r["filas"])


# ─── Guardar, cargar, puntuar ────────────────────────────────────────────────────

def guardar(modelo, reporte: dict, carpeta: Path = CARPETA) -> Path:
    import joblib
    carpeta.mkdir(parents=True, exist_ok=True)
    joblib.dump({"modelo": modelo, "variables": reporte["variables"], "reporte": reporte}, carpeta / ARCHIVO_MODELO.name)
    ruta = carpeta / f"reporte_contacto_{reporte['hasta']}.json"
    ruta.write_text(json.dumps(reporte, indent=2, ensure_ascii=False), encoding="utf-8")
    return ruta


def reentrenar(client, hasta: date, dias: int = DIAS_REENTRENO, muestra: int = 30, carpeta: Path = CARPETA) -> dict:
    """Reentreno semanal con los `dias` hasta `hasta`. El modelo nuevo reemplaza al guardado SOLO si
    gana a la regla del Ciclo; si no, se queda el anterior y el reporte se guarda aparte para mirarlo.
    {reemplazado, texto, reporte}."""
    import ciclo as ci
    sql = sql_entrenamiento(ci._sql_grupo("i.Operado_Por__c"))
    params = {"desde": hasta - timedelta(days=dias - 1), "hasta": hasta, "muestra": muestra}
    gb = leer(client, sql, params, estimar=True)
    if gb > MAX_GB_REENTRENO:
        return {"reemplazado": False, "texto": f"Modelo de contacto: no se reentrenó, la consulta leería {gb:.1f} GB "
                                              f"(tope {MAX_GB_REENTRENO}). Sigue el anterior."}
    modelo, rep = entrenar(leer(client, sql, params))
    if modelo is None:
        return {"reemplazado": False, "texto": f"Modelo de contacto: no se reentrenó ({rep['error']}). Sigue el anterior.",
                "reporte": rep}
    pr = rep["prueba"]
    dec = lambda v, n: f"{v:.{n}f}".replace(".", ",")
    filas = f"{rep['filas']:,}".replace(",", ".")
    cifras = (f"{rep['desde']} a {rep['hasta']}, {filas} marcados: AUC {dec(pr['auc_modelo'], 3)} vs regla del Ciclo "
              f"{dec(pr['auc_regla'], 3)}, el 10 % mejor contacta {dec(pr['deciles_modelo'][0]['lift'], 2)} × el promedio")
    if rep["gana"]:
        guardar(modelo, rep, carpeta)
        return {"reemplazado": True, "texto": f"Modelo de contacto reentrenado y en uso ({cifras}).", "reporte": rep}
    carpeta.mkdir(parents=True, exist_ok=True)
    (carpeta / f"reporte_contacto_{rep['hasta']}_no_gano.json").write_text(
        json.dumps(rep, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"reemplazado": False, "texto": f"Modelo de contacto: el reentreno no ganó a la regla ({cifras}). "
                                          "Sigue el anterior.", "reporte": rep}


_MEMORIA = {}


def cargar(ruta: Path = ARCHIVO_MODELO):
    """{modelo, variables, reporte} o None si no hay modelo entrenado. Se relee si cambió el archivo."""
    import joblib
    if not ruta.exists():
        return None
    marca = ruta.stat().st_mtime
    if _MEMORIA.get("marca") != marca:
        _MEMORIA.update(marca=marca, datos=joblib.load(ruta))
    return _MEMORIA["datos"]


def _sql_marcados(tabla_clientes: str, tabla_tareas: str, tabla_hist: str = "") -> str:
    """CTEs c (clientes de las etapas del modelo en las bases predictivas aprobadas del Ciclo de @desde a
    @hasta, con su grupo), mk (marcados ese día), pr (primer contacto efectivo de cada mes) y, con
    tabla_hist, h (el puntaje crudo que cada cliente tenía ese día). Base de sql_efecto y sql_calibracion."""
    import ciclo as ci
    etapas = _lista(ci.nombres_etapa(*ci.ETAPAS_MODELO))   # nombre nuevo y el de antes del 05/11/2026
    hist = (f""",
h AS (
  SELECT fecha AS dia, Contacto__c AS cli, ANY_VALUE(p_crudo) AS p FROM `{tabla_hist}`
  WHERE fecha BETWEEN @desde AND @hasta GROUP BY 1, 2
)""" if tabla_hist else "")
    return f"""
WITH c AS (
  SELECT DISTINCT c.fecha_envio AS dia, c.Contacto__c AS cli, {ci.sql_grupo_modelo('c.Contacto__c', 'c.fecha_envio')} AS grupo
  FROM `{tabla_clientes}` c JOIN `{tabla_tareas}` t ON t.id = c.tarea_id
  WHERE c.fecha_envio BETWEEN @desde AND @hasta AND t.fecha_envio BETWEEN @desde AND @hasta
    AND t.canal = 'Predictivo' AND t.estado = 'aprobada' AND c.Etapa IN ({etapas})
    AND NOT {ci.sql_fuera_modelo('c.Operado_Por__c')}
),
mk AS (
  SELECT DISTINCT Fecha AS dia, TRIM(Info1) AS cli FROM `{TABLA_MARCADOR}`
  WHERE Fecha BETWEEN @desde AND @hasta AND {_MARCADO} AND TRIM(Info1) IN (SELECT cli FROM c)
),
pr AS (   -- primer contacto efectivo de cada mes
  SELECT ID_ContactoSalesforce AS cli, DATE_TRUNC(DATE(ges_fechaGestion), MONTH) AS mes, MIN(DATE(ges_fechaGestion)) AS d1
  FROM `{TABLA_GESTIONES}`
  WHERE ges_fechaGestion >= DATETIME(DATE_TRUNC(@desde, MONTH)) AND ges_fechaGestion < DATETIME(DATE_ADD(@hasta, INTERVAL 1 DAY))
    AND UPPER(IFNULL(ges_estadoContacto, '')) = 'CLIENTE CONTACTADO' AND UPPER(IFNULL(ges_canal, '')) NOT IN ({_lista(WEB)})
    AND ID_ContactoSalesforce IN (SELECT cli FROM c)
  GROUP BY 1, 2
){hist}"""


def sql_efecto(tabla_clientes: str, tabla_tareas: str, tabla_hist: str = "") -> str:
    """Cuánto suma el modelo de verdad: por grupo (ciclo.grupo_modelo: modelo | explora | control), los
    clientes de las etapas del modelo en las bases predictivas del Ciclo de @desde a @hasta, cuántos se
    marcaron ese día y cuántos dieron ese día su primer contacto del mes. Con tabla_hist (histórico de
    puntajes) también lo que el modelo esperaba de los marcados que tenían puntaje (con_p, esperados,
    primeros_con_p): así se ve si sus números están inflados en los clientes que de verdad escoge."""
    extra = join = ""
    if tabla_hist:
        extra = """,
  COUNTIF(mk.cli IS NOT NULL AND h.p IS NOT NULL) AS con_p,
  SUM(IF(mk.cli IS NOT NULL, h.p, 0)) AS esperados,
  COUNTIF(mk.cli IS NOT NULL AND h.p IS NOT NULL AND pr.d1 = c.dia) AS primeros_con_p"""
        join = "\nLEFT JOIN h ON h.dia = c.dia AND h.cli = c.cli"
    return _sql_marcados(tabla_clientes, tabla_tareas, tabla_hist) + f"""
SELECT c.grupo, COUNT(*) AS cargados, COUNTIF(mk.cli IS NOT NULL) AS marcados,
  COUNTIF(mk.cli IS NOT NULL AND pr.d1 = c.dia) AS primeros{extra}
FROM c LEFT JOIN mk ON mk.dia = c.dia AND mk.cli = c.cli
LEFT JOIN pr ON pr.cli = c.cli AND pr.mes = DATE_TRUNC(c.dia, MONTH){join}
GROUP BY 1 ORDER BY 1"""


def sql_calibracion(tabla_clientes: str, tabla_tareas: str, tabla_hist: str) -> str:
    """Un renglón por cliente marcado ese día en las etapas del modelo que tenía puntaje guardado: su
    puntaje crudo (p) y si dio ese día su primer contacto del mes (y). Todos los grupos: el de
    exploración (al azar) cubre también los puntajes bajos que el modelo no escogería."""
    return _sql_marcados(tabla_clientes, tabla_tareas, tabla_hist) + """
SELECT c.grupo, h.p, IF(pr.d1 = c.dia, 1, 0) AS y
FROM c JOIN mk ON mk.dia = c.dia AND mk.cli = c.cli
JOIN h ON h.dia = c.dia AND h.cli = c.cli
LEFT JOIN pr ON pr.cli = c.cli AND pr.mes = DATE_TRUNC(c.dia, MONTH)"""


def efecto(client, desde: date, hasta: date, tabla_clientes: str, tabla_tareas: str, tabla_hist: str = "") -> dict:
    """{grupos: {grupo: {cargados, marcados, primeros, tasa (primeros por 1.000 marcados)[, con_p, esperados,
    primeros_con_p]}}, suma_pct (modelo vs control, %), esperados, primeros_con_p, texto}. La diferencia solo
    es confiable con unos 200 primeros en control. Con tabla_hist el texto dice también cuánto esperaba."""
    df = leer(client, sql_efecto(tabla_clientes, tabla_tareas, tabla_hist), {"desde": desde, "hasta": hasta})
    grupos = {}
    for r in df.to_dict("records"):
        m, pr = int(r["marcados"] or 0), int(r["primeros"] or 0)
        grupos[r["grupo"]] = {"cargados": int(r["cargados"]), "marcados": m, "primeros": pr,
                              "tasa": round(1000 * pr / m, 2) if m else None}
        if "esperados" in r:
            grupos[r["grupo"]].update(con_p=int(r["con_p"] or 0), esperados=round(float(r["esperados"] or 0), 1),
                                      primeros_con_p=int(r["primeros_con_p"] or 0))
    mo, co = grupos.get("modelo", {}).get("tasa"), grupos.get("control", {}).get("tasa")
    suma = round(100 * (mo / co - 1), 1) if mo and co else None
    esp = sum(v.get("esperados", 0) for v in grupos.values())
    real = sum(v.get("primeros_con_p", 0) for v in grupos.values())
    texto = (f"Modelo de contacto, efecto real {desde:%d/%m}–{hasta:%d/%m}: primeros contactos por 1.000 marcados: "
             + ", ".join(f"{g} {v['tasa']} ({v['primeros']} de {v['marcados']})" for g, v in grupos.items())
             + (f". El modelo suma {suma:+.1f} % frente a la regla" if suma is not None else "")
             + (" (aún pocos casos en control: falta tiempo)." if grupos.get("control", {}).get("primeros", 0) < 200 else ".")
             + (f" De los marcados con puntaje esperaba {_n(esp)} primeros contactos y salieron {_n(real)}." if esp else ""))
    return {"grupos": grupos, "suma_pct": suma, "esperados": esp, "primeros_con_p": real, "texto": texto}


def _n(v) -> str:
    return f"{v:,.0f}".replace(",", ".")


# ─── Calibración con lo real ─────────────────────────────────────────────────────
# En la prueba (clientes ya marcados, 4 semanas fuera de muestra, 04/11/2026) el modelo cuadra: espera
# 0,94 de lo real, la pendiente es ≈ 1 y una corrección fija no mejora; solo el 20 % más bajo sale
# inflado (1,2–2,7× según la semana) y casi no trae contactos. Pero los libres que se puntúan cada
# mañana son otra población (83 % sin contacto previo vs 43 %): ahí solo se sabe comparando el puntaje
# guardado (ciclo_bq Omnic_Ciclo_Puntajes_Hist) con lo que salió. calibrar ajusta
# p_real = σ(a·logit(p) + b) con esos clientes (el domingo, tras el reentreno) y puntuar la aplica. Es
# monótona: no cambia el orden ni a quién se escoge, solo los números (comité, reparto de bases). Se
# ajusta sobre los puntajes del modelo que estaba en uso; tras un reentreno el modelo nuevo es muy
# parecido (misma receta, ventana corrida) y el domingo siguiente se vuelve a ajustar.

def _logit(p) -> np.ndarray:
    p = np.clip(np.asarray(p, dtype=float), 1e-6, 1 - 1e-6)
    return np.log(p / (1 - p))


def ajustar_calibracion(p, y) -> dict:
    """{a, b, marcados, primeros, esperados_antes, esperados_despues} ajustando σ(a·logit(p) + b) a y
    (máxima verosimilitud, pendiente acotada a PENDIENTE_CALIBRAR). Con menos de MIN_PRIMEROS_CALIBRAR
    primeros contactos: {error, marcados, primeros, esperados_antes}."""
    from scipy.optimize import minimize
    p, y = np.asarray(p, dtype=float), np.asarray(y, dtype=float)
    ok = ~np.isnan(p)
    p, y = p[ok], y[ok]
    base = {"marcados": int(len(y)), "primeros": int(y.sum()), "esperados_antes": float(p.sum())}
    if y.sum() < MIN_PRIMEROS_CALIBRAR:
        return {"error": f"faltan datos ({int(y.sum())} de {MIN_PRIMEROS_CALIBRAR} primeros contactos con puntaje)", **base}
    z = _logit(p)

    def perdida(ab):
        q = np.clip(1 / (1 + np.exp(-(ab[0] * z + ab[1]))), 1e-9, 1 - 1e-9)
        return -np.mean(y * np.log(q) + (1 - y) * np.log(1 - q))
    r = minimize(perdida, x0=[1.0, 0.0], method="L-BFGS-B", bounds=[PENDIENTE_CALIBRAR, (-5.0, 5.0)])
    a, b = float(r.x[0]), float(r.x[1])
    return {"a": a, "b": b, **base, "esperados_despues": float((1 / (1 + np.exp(-(a * z + b)))).sum())}


_CALIB = {}


def cargar_calibracion(ruta: Path = ARCHIVO_CALIBRACION) -> dict:
    """{a, b, …} que dejó calibrar, o {} si no hay (entonces el puntaje va sin corregir)."""
    if not ruta.exists():
        return {}
    marca = (str(ruta), ruta.stat().st_mtime)
    if _CALIB.get("marca") != marca:
        try:
            datos = json.loads(ruta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            datos = {}
        _CALIB.update(marca=marca, datos=datos)
    return _CALIB["datos"]


def calibrada(p, cal: dict = None) -> np.ndarray:
    """El puntaje crudo corregido con la calibración guardada (o la que llega); sin ella, igual."""
    cal = cargar_calibracion() if cal is None else cal
    p = np.asarray(p, dtype=float)
    if not cal or "a" not in cal:
        return p
    return 1 / (1 + np.exp(-(cal["a"] * _logit(p) + cal["b"])))


def calibrar(client, desde: date, hasta: date, tabla_clientes: str, tabla_tareas: str, tabla_hist: str,
             ruta: Path = ARCHIVO_CALIBRACION) -> dict:
    """Compara lo que el modelo esperaba (puntaje guardado) con lo que salió en los marcados de desde a
    hasta y, con MIN_PRIMEROS_CALIBRAR primeros contactos o más, guarda la corrección que usa puntuar.
    {guardada, texto, …}. Si faltan datos se queda la corrección anterior (o ninguna)."""
    df = leer(client, sql_calibracion(tabla_clientes, tabla_tareas, tabla_hist), {"desde": desde, "hasta": hasta})
    r = ajustar_calibracion(df["p"] if len(df) else [], df["y"] if len(df) else [])
    titulo = f"Calibración del modelo de contacto {desde:%d/%m}–{hasta:%d/%m}"
    if "error" in r:
        sigue = "sigue la corrección anterior" if cargar_calibracion(ruta) else "los números siguen sin corregir"
        return {"guardada": False, **r, "texto": f"{titulo}: {r['error']}; {sigue}."}
    r.update(desde=str(desde), hasta=str(hasta), generado=datetime.now().strftime("%Y-%m-%d %H:%M"))
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(json.dumps(r, indent=2, ensure_ascii=False), encoding="utf-8")
    veces = f"{r['esperados_antes'] / r['primeros']:.2f}".replace(".", ",")
    return {"guardada": True, **r,
            "texto": f"{titulo}: de {_n(r['marcados'])} marcados esperaba {_n(r['esperados_antes'])} primeros "
                     f"contactos y salieron {_n(r['primeros'])} ({veces} veces). Desde ahora sus números van corregidos."}


def puntuar(guardado: dict, df: pd.DataFrame, crudo: bool = False) -> np.ndarray:
    """Probabilidad de contacto de cada renglón de df (mismas columnas que sql_puntuar_dia), corregida con
    la calibración guardada (calibrar) salvo crudo=True."""
    X = preparar(df).reindex(columns=guardado["variables"], fill_value=0.0)
    p = guardado["modelo"].predict_proba(X)[:, 1]
    return p if crudo else calibrada(p)


def reordenar(filas: list, prob: dict, col_cli: str = "Contacto__c", col_estrategia: str = "Estrategia",
              etapas=None, col_etapa: str = "Etapa", fijo=None) -> list:
    """Base ordenada por probabilidad SIN mover las pruebas del banco: cada estrategia conserva sus
    puestos (ciclo._intercalar las repartió parejo) y dentro de ellos van primero sus clientes más
    probables. Los clientes sin puntaje quedan al final de su estrategia, en su orden. etapas = solo
    los renglones de esas etapas (col_etapa) se reordenan; los demás quedan donde estaban. fijo(cli) →
    True = ese cliente no se mueve (los grupos control y explora de ciclo.grupo_modelo)."""
    puestos = {}
    for i, f in enumerate(filas):
        if etapas is not None and f.get(col_etapa) not in etapas:
            continue
        if fijo is not None and fijo(str(f.get(col_cli) or "").strip()):
            continue
        puestos.setdefault(f.get(col_estrategia) or "", []).append(i)
    salida = list(filas)
    for _, idx in puestos.items():
        orden = sorted(idx, key=lambda i: (-(prob.get(str(filas[i].get(col_cli) or "").strip(), -1.0)), i))
        for destino, origen in zip(idx, orden):
            salida[destino] = filas[origen]
    return salida


# ─── Consola ────────────────────────────────────────────────────────────────────

def _imprimir(rep: dict) -> None:
    if rep.get("error"):
        print("No se entrenó:", rep["error"])
        return
    pr = rep["prueba"]
    print(f"Datos {rep['desde']} a {rep['hasta']}: {rep['filas']:,} clientes marcados, contacto {rep['tasa_contacto']:.1%}. "
          f"Prueba desde {rep['corte_prueba']} ({rep['filas_prueba']:,}).")
    for n, c in rep["candidatos"].items():
        print(f"  {n:10} AUC {c['auc']:.3f} · Brier {c['brier']:.4f} · lift decil 1 {c['lift_decil_1']:.2f}")
    print(f"Elegido: {rep['elegido']} · AUC {pr['auc_modelo']:.3f} vs regla del Ciclo {pr['auc_regla']:.3f}")
    print("Decil | contacto modelo (esperado) | lift | contacto regla | lift")
    for a, b in zip(pr["deciles_modelo"], pr["deciles_regla"]):
        print(f"  {a['decil']:>2}  | {a['tasa']:6.1%} ({a['p_media']:6.1%})        | {a['lift']:4.2f} | {b['tasa']:6.1%}        | {b['lift']:4.2f}")
    print("Gana (se puede conectar):", "SÍ" if rep["gana"] else "NO",
          f"(pide lift decil 1 ≥ {MIN_LIFT_DECIL} y AUC ≥ regla + {MIN_MEJORA_AUC})")


def main(argv=None):
    import argparse
    import sys
    ap = argparse.ArgumentParser(description="Modelo de probabilidad de contacto del predictivo")
    ap.add_argument("accion", choices=("estimar", "entrenar"))
    ap.add_argument("--desde", required=True, type=date.fromisoformat)
    ap.add_argument("--hasta", required=True, type=date.fromisoformat)
    ap.add_argument("--muestra", type=int, default=30, help="porcentaje de clientes-día (1–100)")
    ap.add_argument("--objetivo", choices=OBJETIVOS, default="primer_mes", help="qué aprende: contacto o primer contacto del mes")
    a = ap.parse_args(argv)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from conexion_bigquery import get_bigquery_client
    import ciclo as ci
    client = get_bigquery_client()
    sql = sql_entrenamiento(ci._sql_grupo("i.Operado_Por__c"))
    params = {"desde": a.desde, "hasta": a.hasta, "muestra": max(1, min(100, a.muestra))}
    gb = leer(client, sql, params, estimar=True)
    print(f"La consulta leería {gb:.1f} GB.")
    if a.accion == "estimar":
        return
    df = leer(client, sql, params)
    modelo, rep = entrenar(df, objetivo=a.objetivo)
    _imprimir(rep)
    if modelo is not None:
        print("Guardado:", guardar(modelo, rep), "y", ARCHIVO_MODELO)


if __name__ == "__main__":
    main()
