"""
terminator.py — campañas del Ciclo por KPI para la skill /terminator (jcdelgadillo 11/11/2026).

Cada cliente del intradía de hoy cae en UNA campaña, cada una enfocada en un KPI, y las campañas
nunca se mezclan en una misma tarea (para no cruzar la comunicación de Comercial):

  recaudo       KPI pago.           Último acuerdo abierto (VIGENTE / PENDIENTE APROBACION / GENERADO)
                                    cuya próxima fecha de pago cae entre (envío − GRACIA_CAIDO) y
                                    (envío + VENTANA_RECAUDO) días, sin pago.
  caidos        KPI nuevo acuerdo.  Último acuerdo abierto con la fecha de pago vencida hace más de
                                    GRACIA_CAIDO días sin pago, o ANULADO_VENCIMIENTO, con la fecha
                                    incumplida en los últimos MESES_CAIDO meses. Incluye al que firmó
                                    este mes y no pagó (antes no quedaba en ninguna etapa).
  venta         KPI acuerdo.        Contacto efectivo este mes (sin web/FB/IG), sin acuerdo ni pago
                                    este mes. Renuente / No interesado = «calentar»: nunca predictivo.
  contacto      KPI contacto.       localizado_historico LOCALIZADO sin contacto este mes + todo PERDIDO.
  localizacion  KPI nuevo localizado. localizado_historico NO_LOCALIZADO.

Por qué el acuerdo sale de Salesforce y no del intradía (medido 11/11/2026): el intradía solo guarda
en «acuerdo 1» un acuerdo en pie; si el último se anuló lo deja vacío (5.292 de 5.328 caídos) o
muestra uno anterior (~800 clientes). Salesforce dejó de pasar a ANULADO_VENCIMIENTO los acuerdos
firmados desde mayo de 2026: los caídos recientes siguen PENDIENTE o VIGENTE, por eso se decide con la
fecha de pago (Fecha_Cuota_1__c / Fecha_Siguiente_Pago__c / Dia_Pago_Cuota_Mensual__c) y los pagos
reales de Registro_Pago__c. Recaudo_Mes_Actual del intradía viene NULL en el 99,97 % y solo ve 146 de
los 572 que pagaron en noviembre: el pago del mes sale de Registro_Pago__c (el intradía es respaldo).

Fuera de todo: operadores prohibidos, PAZ_SALVO, Altura_mora -99, acuerdo PAGADO PTE PYS, pago este
mes (Registro_Pago__c o Recaudo_Mes_Actual), grupo OTROS, sin teléfono que se pueda marcar. Un acuerdo
abierto con la próxima fecha a más de VENTANA_RECAUDO días = al día: no se llama.

Uso (Omnic no tiene que estar detenido; solo lee BigQuery salvo «subir»):
  python terminator.py medir [--envio AAAA-MM-DD] [--operacion DIGITAL]
  python terminator.py kpis
  python terminator.py base --campana venta --operacion DIGITAL [--canal Predictivo] [--tamano 3000]
                            [--sub calentar] [--envio …] [--franja AM]
  python terminator.py subir … (lo mismo que base) --usuario correo --motivo "…" --si

«subir» guarda la tarea aprobada en el Ciclo (Temporal.Omnic_Ciclo_Tareas / _Clientes, con
ciclo_bq.guardar; _Prueba en la copia de prueba): sale en Performance › Ciclo con Cargar, Excel,
Vincular y evaluación. Nunca carga a EstaQ ni envía nada.
"""

import argparse
import os
import sys
import uuid
from datetime import date, datetime, timedelta

import pandas as pd
import pytz
from google.cloud import bigquery

import ciclo as ci
import contacto as ct
import positivos_sms as ps
import telefonos_estado as te

P = ci.P
TABLA_ACUERDO_SF = f"{P}.SalesForce.Acuerdo_Pago__c"
DESDE_ACUERDOS = date(2015, 1, 1)   # partición de Acuerdo_Pago__c (hay planes VIGENTE de 2019)

VENTANA_RECAUDO = 7   # días después del envío en que vence la cuota para entrar a Recaudo
GRACIA_CAIDO = 3      # días después de la fecha de pago en que sigue en Recaudo antes de ser Caído
MESES_CAIDO = 6       # fecha incumplida hace más de esto: ya no es Caído (va por su contacto)
PAGO_ANTES = 7        # un pago desde 7 días antes de la fecha cuenta como cuota pagada

ABIERTOS = ("VIGENTE", "PENDIENTE APROBACION", "GENERADO")
ORDEN = ("recaudo", "caidos", "venta", "contacto", "localizacion")   # prioridad
CAMPANAS = {
    "recaudo": {"nombre": "Recaudo", "kpi": "pago de la cuota", "etapa": "recaudo",
                "quienes": f"acuerdo abierto cuya cuota vence entre {GRACIA_CAIDO} días antes y {VENTANA_RECAUDO} días después del envío, sin pago",
                "canales": ("Doble vía", "Predictivo", "SMS"), "tel": ("ta", "uc", "h1", "t1", "t2", "t3", "t4", "t5", "h2", "h3")},
    "caidos": {"nombre": "Caídos", "kpi": "nuevo acuerdo", "etapa": "recuperacion",
               "quienes": f"fecha de pago vencida hace más de {GRACIA_CAIDO} días sin pago (o anulado por vencimiento), en los últimos {MESES_CAIDO} meses",
               "canales": ("Predictivo", "Audio", "SMS"), "tel": ("ta", "uc", "h1", "t1", "t2", "t3", "t4", "t5", "h2", "h3")},
    "venta": {"nombre": "Venta", "kpi": "acuerdo", "etapa": "venta",
              "quienes": "contacto efectivo este mes sin acuerdo ni pago este mes",
              "canales": ("Predictivo", "Audio", "SMS"), "tel": ("uc", "h1", "t1", "t2", "t3", "t4", "t5", "h2", "h3")},
    "contacto": {"nombre": "Contacto", "kpi": "contacto efectivo del mes", "etapa": None,   # sin_contacto o perdidos
                 "quienes": "localizados sin contacto este mes y todos los perdidos",
                 "canales": ("Predictivo", "Audio", "SMS"), "tel": ("h1", "uc", "t1", "t2", "t3", "t4", "t5", "h2", "h3", "lc")},
    "localizacion": {"nombre": "Localización", "kpi": "nuevo localizado", "etapa": "localizacion",
                     "quienes": "nunca contactados (NO_LOCALIZADO)",
                     "canales": ("Audio", "Predictivo"), "tel": ("lc", "h1", "t1", "t2", "t3", "t4", "t5", "h2", "h3")},
}
SUBS = {"pendiente": "Cuota inicial", "cuota": "Cuota mensual", "anulado": "Anulado por vencimiento",
        "venta": "Contactados sin acuerdo", "calentar": ci.NOMBRE_CALENTAR,
        "localizado": "Localizado sin contacto este mes", "perdido": "Perdido (último contacto hace más de 6 meses)",
        "no_localizado": "Nunca contactado"}
ORIGEN = {**ci.ORIGEN_TEL, "ta": "Teléfono del acuerdo"}
TELS = ("ta", "uc", "h1", "h2", "h3", "lc", "bar", "t1", "t2", "t3", "t4", "t5")
TOPE = {"Predictivo": 5000, "Doble vía": 2000, "Audio": 100000, "SMS": ci.SMS_MAX}   # más que eso no se arma
DEFECTO = {"Predictivo": 3000, "Doble vía": ci.DOBLE_VIA_CAMPANA, "Audio": ci.AUDIO_PROPUESTA, "SMS": ci.SMS_MAX}
MINIMO = {"Predictivo": ci.PRED_MIN}


def _lista(v) -> str:
    return ci._lista(v)


def _v(x):
    """Teléfono o None (NaN de pandas cuenta como verdadero)."""
    return x if isinstance(x, str) and x else None


def sql_clientes() -> str:
    """Una fila por cliente con su campaña (NULL = fuera, con motivo), sub, orden y teléfonos.
    Parámetros: @ini, @hoy, @envio, @desde_acu, @tipos_ivr, @positivos_ivr y los de positivos_sms."""
    grupo = ci._sql_grupo("i.Operado_Por__c")
    bueno = lambda x: f"IF({x} IN UNNEST(IFNULL(tcli.buenos, [])), {x}, NULL)"
    web = _lista(ci.WEB)
    return f"""
WITH i AS (
  SELECT * FROM `{ci.TABLA_INTRADIA}`
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
),
au AS (
  SELECT Id, Contacto__c, UPPER(IFNULL(Estado__c, '')) AS est, Fecha_Acuerdo_de_Pago AS fa, CreatedDate
  FROM `{ci.TABLA_ACUERDOS}`
  WHERE NOT IFNULL(IsDeleted, FALSE) AND UPPER(IFNULL(Estado__c, '')) != 'CANCELACION TDC'
),
acu_mes AS (SELECT DISTINCT Contacto__c FROM au WHERE NOT STARTS_WITH(est, 'ANULADO') AND fa >= @ini),
ult AS (SELECT * FROM au QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY fa DESC, CreatedDate DESC) = 1),
det AS (
  SELECT Id, SAFE_CAST(SUBSTR(Fecha_Cuota_1__c, 1, 10) AS DATE) AS f_c1,
    SAFE_CAST(SUBSTR(Fecha_Siguiente_Pago__c, 1, 10) AS DATE) AS f_sig,
    SAFE_CAST(SAFE_CAST(Dia_Pago_Cuota_Mensual__c AS FLOAT64) AS INT64) AS dia,
    IFNULL(CuotaInicialPagada__c, FALSE) AS ci_pag
  FROM `{TABLA_ACUERDO_SF}`
  WHERE Fecha_Acuerdo_de_Pago >= @desde_acu
    AND Id IN (SELECT Id FROM ult WHERE est IN ({_lista(ABIERTOS)}, 'ANULADO_VENCIMIENTO'))
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY SystemModstamp DESC, LastModifiedDate DESC) = 1
),
pagos AS (
  SELECT Contacto__c, SAFE_CAST(SUBSTR(Fecha_Pago__c, 1, 10) AS DATE) AS f FROM (
    SELECT Contacto__c, Estado__c, Fecha_Pago__c, Valor_Pago__c, IsDeleted FROM `{ci.TABLA_PAGOS}`
    QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC, SystemModstamp DESC) = 1)
  WHERE IFNULL(Estado__c, '') != 'ANULADO' AND NOT IFNULL(IsDeleted, FALSE) AND Valor_Pago__c > 0
),
pag AS (SELECT Contacto__c, MAX(f) AS ult_pago, LOGICAL_OR(f >= @ini) AS pago_mes FROM pagos GROUP BY 1),
pos AS (
  SELECT DISTINCT TRIM(Info1) AS cli FROM `{ci.TABLA_MARCADOR}`
  WHERE Fecha >= @ini AND Tipo IN UNNEST(@tipos_ivr) AND resultado IN UNNEST(@positivos_ivr) AND IFNULL(TRIM(Info1), '') != ''
  UNION DISTINCT
  SELECT DISTINCT Contacto__c FROM ({ps._sql_positivos(ci.TABLA_INTRADIA)})
),
g AS (
  SELECT ID_ContactoSalesforce AS cli, ges_fechaGestion AS f, {ci._tel('ges_ubicacionContactoName')} AS tel
  FROM `{ci.TABLA_GESTIONES}`
  WHERE ges_fechaGestion >= DATETIME(DATE_SUB(@ini, INTERVAL {ci.MESES_GESTIONES} MONTH))
    AND IFNULL(ID_ContactoSalesforce, '') != ''
    AND UPPER(IFNULL(ges_estadoContacto, '')) = 'CLIENTE CONTACTADO' AND UPPER(IFNULL(ges_canal, '')) NOT IN ({web})
),
gm AS (SELECT cli, LOGICAL_OR(DATE(f) = @hoy) AS hoy FROM g WHERE DATE(f) >= @ini GROUP BY 1),
uc AS (SELECT cli, tel FROM g WHERE tel IS NOT NULL QUALIFY ROW_NUMBER() OVER (PARTITION BY cli ORDER BY f DESC) = 1),
-- teléfono del acuerdo: el del último contacto efectivo hasta el día en que se firmó
tac AS (
  SELECT g.cli, g.tel FROM g JOIN ult ON ult.Contacto__c = g.cli AND DATE(g.f) <= ult.fa
  WHERE g.tel IS NOT NULL QUALIFY ROW_NUMBER() OVER (PARTITION BY g.cli ORDER BY g.f DESC) = 1
),
tcli AS ({{tel_cte}}),
c AS (
  SELECT i.Contacto__c AS cli, i.Operado_Por__c AS operador, {grupo} AS grupo,
    i.localizado_historico AS loc, i.Estado_Contacto_Inicio_Mes AS inicio_mes,
    IFNULL(i.Saldo_Capital_cliente, 0) AS saldo, IFNULL(i.Productos_cliente, 0) AS productos,
    IFNULL(i.intensidad_Telefono_1, 0) AS intensidad, i.Fecha_Ultimo_contacto AS fuc,
    UPPER(IFNULL(i.Resultado_Detalle__c_mejor_gestion_mes, '')) AS mejor_det,
    IFNULL(i.Explicacion__c_mejor_gestion_mes, '') AS mejor_expl,
    UPPER(IFNULL(i.Resultado_Detalle__c_ultima_gestion, '')) AS ult_det,
    UPPER(IFNULL(i.Estado_Acuerdo_Pago_1, '')) AS est1, ult.est AS ult_est, ult.fa AS ult_fa,
    det.ci_pag, det.f_c1, det.f_sig, det.dia,
    pag.ult_pago,
    (IFNULL(i.Recaudo_Mes_Actual, 0) > 0 OR IFNULL(pag.pago_mes, FALSE)) AS pago_mes,
    (am.Contacto__c IS NOT NULL OR SAFE_CAST(SUBSTR(i.Fecha_Acuerdo_de_Pago__c_1, 1, 10) AS DATE) >= @ini) AS acuerdo_mes,
    (gm.cli IS NOT NULL OR IFNULL(DATE(i.Fecha_Ultimo_contacto, '{ci.TZ}') >= @ini
       AND UPPER(IFNULL(i.Canal_Ult_Contacto, '')) NOT IN ({web}), FALSE)) AS contacto_mes,
    IFNULL(gm.hoy, FALSE) AS contacto_hoy, p.cli IS NOT NULL AS positivo,
    {bueno('tac.tel')} AS ta, {bueno('uc.tel')} AS uc, tcli.h1, tcli.h2, tcli.h3, tcli.lc, tcli.bar,
    {bueno(ci._tel('i.Telefono_1'))} AS t1, {bueno(ci._tel('i.Telefono_2'))} AS t2, {bueno(ci._tel('i.Telefono_3'))} AS t3,
    {bueno(ci._tel('i.Tel_Prioridad_4'))} AS t4, {bueno(ci._tel('i.Tel_Prioridad_5'))} AS t5
  FROM i
  LEFT JOIN ult ON ult.Contacto__c = i.Contacto__c
  LEFT JOIN det ON det.Id = ult.Id
  LEFT JOIN acu_mes am ON am.Contacto__c = i.Contacto__c
  LEFT JOIN pag ON pag.Contacto__c = i.Contacto__c
  LEFT JOIN pos p ON p.cli = i.Contacto__c
  LEFT JOIN gm ON gm.cli = i.Contacto__c
  LEFT JOIN uc ON uc.cli = i.Contacto__c
  LEFT JOIN tac ON tac.cli = i.Contacto__c
  LEFT JOIN tcli ON tcli.cli = i.Contacto__c
  WHERE {ct.sql_permitido('i.Operado_Por__c')} AND UPPER(IFNULL(i.Operado_Por__c, '')) != 'PAZ_SALVO'
    AND IFNULL(i.Altura_mora, 0) != -99
),
e0 AS (
  SELECT *,
    ult_est IN ({_lista(ABIERTOS)}) AS abierto,
    -- pagó la cuota inicial: la bandera de Salesforce o un pago desde {PAGO_ANTES} días antes de su fecha
    (IFNULL(ci_pag, FALSE) OR IFNULL(ult_pago >= DATE_SUB(f_c1, INTERVAL {PAGO_ANTES} DAY), FALSE)) AS pago_ci,
    GREATEST(IFNULL(ult_pago, f_c1), f_c1) AS base_pago
  FROM c
),
e1 AS (
  SELECT *,
    IFNULL(ult_est, '') NOT IN ('PENDIENTE APROBACION', 'GENERADO') AND pago_ci AS en_cuotas,
    -- cuota del mes del último pago (o de la cuota inicial) según el día de pago mensual
    SAFE.DATE(EXTRACT(YEAR FROM base_pago), EXTRACT(MONTH FROM base_pago),
              LEAST(dia, EXTRACT(DAY FROM LAST_DAY(base_pago)))) AS cuota_base
  FROM e0
),
-- vence = la primera cuota sin pagar. Fecha_Siguiente_Pago__c viene desactualizada (11/11/2026: 10.020
-- de 12.999 vigentes la tienen en el pasado), así que en un plan en cuotas se cuenta desde el último pago
-- real: si cubrió la cuota de su mes (pagó hasta {PAGO_ANTES} días antes o después), la siguiente es el mes
-- que sigue. Sin cuota inicial pagada, vence la cuota inicial.
e AS (
  SELECT *,
    CASE WHEN NOT en_cuotas THEN f_c1
         ELSE COALESCE(IF(cuota_base <= DATE_ADD(base_pago, INTERVAL {PAGO_ANTES} DAY),
                          DATE_ADD(cuota_base, INTERVAL 1 MONTH), cuota_base), f_sig, f_c1) END AS vence,
    (NOT en_cuotas AND pago_ci) AS pago_cuota
  FROM e1
),
k AS (
  SELECT *,
    CASE
      WHEN est1 = 'PAGADO PTE PYS' OR ult_est = 'PAGADO PTE PYS' THEN 'paz y salvo en trámite'
      WHEN pago_mes THEN 'pagó este mes'
      WHEN grupo = 'OTROS' THEN 'operación OTROS'
      WHEN abierto AND vence IS NULL THEN 'acuerdo sin fecha de pago'
      WHEN abierto AND pago_cuota THEN 'pagó la cuota'
      WHEN abierto AND vence > DATE_ADD(@envio, INTERVAL {VENTANA_RECAUDO} DAY) THEN 'acuerdo al día'
      WHEN abierto AND vence >= DATE_SUB(@envio, INTERVAL {GRACIA_CAIDO} DAY) THEN NULL
      WHEN (abierto OR ult_est = 'ANULADO_VENCIMIENTO') AND vence >= DATE_SUB(@envio, INTERVAL {MESES_CAIDO} MONTH) THEN NULL
      WHEN acuerdo_mes THEN 'acuerdo este mes'
      WHEN contacto_mes OR loc IN ('LOCALIZADO', 'PERDIDO', 'NO_LOCALIZADO') THEN NULL
      ELSE 'sin localizado_historico'
    END AS fuera
  FROM e
),
cl AS (
  SELECT *,
    CASE
      WHEN fuera IS NOT NULL THEN NULL
      WHEN abierto AND vence >= DATE_SUB(@envio, INTERVAL {GRACIA_CAIDO} DAY) THEN 'recaudo'
      WHEN (abierto OR ult_est = 'ANULADO_VENCIMIENTO') AND vence >= DATE_SUB(@envio, INTERVAL {MESES_CAIDO} MONTH) THEN 'caidos'
      WHEN contacto_mes THEN 'venta'
      WHEN loc IN ('LOCALIZADO', 'PERDIDO') THEN 'contacto'
      WHEN loc = 'NO_LOCALIZADO' THEN 'localizacion'
    END AS campana
  FROM k
)
SELECT cli, operador, grupo, IF(grupo = 'SATELITES', UPPER(TRIM(operador)), grupo) AS archivo, campana, fuera,
  CASE campana
    WHEN 'recaudo' THEN IF(en_cuotas, 'cuota', 'pendiente')
    WHEN 'caidos' THEN IF(ult_est = 'ANULADO_VENCIMIENTO', 'anulado', IF(en_cuotas, 'cuota', 'pendiente'))
    WHEN 'venta' THEN IF(mejor_det LIKE '%RENUENTE%' OR ult_det LIKE '%RENUENTE%' OR LOWER(mejor_expl) = 'no interesado', 'calentar', 'venta')
    WHEN 'contacto' THEN IF(loc = 'LOCALIZADO', 'localizado', 'perdido')
    WHEN 'localizacion' THEN 'no_localizado'
  END AS sub,
  positivo, contacto_hoy, vence, ult_fa, saldo,
  -- orden dentro de la campaña (k1 y k2 ascendentes)
  CASE campana
    WHEN 'venta' THEN CASE WHEN inicio_mes IN ('NO_LOCALIZADO', 'PERDIDO') THEN 0
                           WHEN STARTS_WITH(mejor_expl, 'Otras Prioridades') THEN 1 WHEN positivo THEN 2 ELSE 3 END
    WHEN 'contacto' THEN CASE WHEN positivo THEN 0 WHEN loc = 'LOCALIZADO' AND (mejor_det LIKE '%VOLUNTAD DE PAGO%'
                              OR ult_det LIKE '%VOLUNTAD DE PAGO%') THEN 1 WHEN loc = 'LOCALIZADO' THEN 2 ELSE 3 END
    WHEN 'localizacion' THEN CASE WHEN positivo THEN 0 WHEN saldo > 4000000 AND productos >= 3 THEN 1
                                  WHEN saldo > 4000000 THEN 2 ELSE 3 END
    ELSE 0 END AS k1,
  CASE campana
    WHEN 'recaudo' THEN UNIX_DATE(vence)
    WHEN 'caidos' THEN -UNIX_DATE(vence)
    WHEN 'localizacion' THEN -saldo
    WHEN 'contacto' THEN IF(loc = 'PERDIDO', -IFNULL(UNIX_SECONDS(fuc), 0) - intensidad, -IFNULL(UNIX_SECONDS(fuc), 0))
    ELSE -IFNULL(UNIX_SECONDS(fuc), 0) END AS k2,
  {", ".join(TELS)}
FROM cl
"""


def _params(hoy: date, envio: date) -> list:
    return [*ci._params(hoy), bigquery.ScalarQueryParameter("envio", "DATE", envio),
            bigquery.ScalarQueryParameter("desde_acu", "DATE", DESDE_ACUERDOS)]


def leer(client, hoy: date, envio: date) -> pd.DataFrame:
    """Todos los clientes del intradía con su campaña (o motivo fuera). ~12 GB, ~30–60 s."""
    sql = sql_clientes().replace("{tel_cte}", te.sql_cte_cliente(client, hoy))
    df = client.query(sql, job_config=bigquery.QueryJobConfig(query_parameters=_params(hoy, envio))).to_dataframe()
    for c in TELS:   # NaN de pandas cuenta como verdadero: todo vacío queda en None
        df[c] = [x if isinstance(x, str) and x else None for x in df[c]]
    return df


CACHE_MIN = 30   # medir / base reusan la lectura de los últimos 30 min; subir siempre lee de nuevo


def leer_con_cache(client, hoy: date, envio: date, fresco: bool = False) -> pd.DataFrame:
    """leer() guardado en la carpeta temporal (datos de clientes: nunca en el repo) por CACHE_MIN."""
    import tempfile
    import time
    ruta = os.path.join(tempfile.gettempdir(), f"terminator_{hoy.isoformat()}_{envio.isoformat()}.pkl")
    if not fresco and os.path.exists(ruta) and time.time() - os.path.getmtime(ruta) < CACHE_MIN * 60:
        return pd.read_pickle(ruta)
    df = leer(client, hoy, envio)
    df.to_pickle(ruta)
    return df


def en_tareas(client, envio: date) -> set:
    """Clientes que ya están en una tarea de llamada aprobada del Ciclo para ese día (dos llamadas
    nunca comparten cliente el mismo día; el SMS sí puede acompañar)."""
    import ciclo_bq as cb
    sql = f"""SELECT DISTINCT c.Contacto__c FROM `{cb.tabla('Clientes')}` c JOIN `{cb.tabla('Tareas')}` t ON t.id = c.tarea_id
WHERE t.estado = 'aprobada' AND t.fecha_envio = @envio AND c.fecha_envio = @envio AND IFNULL(t.canal, '') != 'SMS'"""
    try:
        r = client.query(sql, job_config=bigquery.QueryJobConfig(
            query_parameters=[bigquery.ScalarQueryParameter("envio", "DATE", envio)])).result()
        return {x[0] for x in r}
    except Exception:
        return set()


def telefono(fila, campana: str, canal: str) -> tuple:
    """(teléfono, origen, [2 alternos]) según la campaña y el canal. Audio de Localización = barrido
    (el siguiente sin probar); SMS = solo celulares, en el orden de la campaña."""
    if canal == "Audio" and campana == "localizacion":
        orden = ("bar",)
    else:
        orden = CAMPANAS[campana]["tel"]
    cel = canal == "SMS"
    tels = [(c, _v(fila.get(c))) for c in orden if _v(fila.get(c)) and (not cel or fila[c].startswith("3"))]
    if not tels:
        return None, "", []
    alternos = []
    for c in ("ta", "uc", "h1", "t1", "t2", "t3", "t4", "t5", "h2", "h3", "lc"):
        t = _v(fila.get(c))
        if t and t != tels[0][1] and t not in alternos and (not cel or str(t).startswith("3")):
            alternos.append(t)
    return tels[0][1], ORIGEN.get(tels[0][0], tels[0][0]), alternos[:2]


def con_telefono(df: pd.DataFrame, canal: str) -> pd.DataFrame:
    """Agrega Telefono / Origen / Alterno_1 / Alterno_2 y quita a quien no tiene ese teléfono."""
    if df.empty:
        return df.assign(Telefono=None, Origen="", Alterno_1="", Alterno_2="")
    r = [telefono(f, f["campana"], canal) for f in df.to_dict("records")]
    df = df.assign(Telefono=[x[0] for x in r], Origen=[x[1] for x in r],
                   Alterno_1=[(x[2] + ["", ""])[0] for x in r], Alterno_2=[(x[2] + ["", ""])[1] for x in r])
    return df[df["Telefono"].notna()]


def medir(df: pd.DataFrame, ocupados: set, hoy: date, envio: date) -> pd.DataFrame:
    """Por operación × campaña × sub: clientes, con teléfono para llamar, con celular, positivos,
    ya en una tarea de llamada del Ciclo ese día y libres para una llamada."""
    d = df[df["campana"].notna()].copy()
    if envio == hoy:
        d = d[~d["contacto_hoy"]]
    orden_cols = {c: CAMPANAS[c]["tel"] for c in CAMPANAS}
    d["tel"] = [any(_v(f[c]) for c in orden_cols[f["campana"]]) for f in d[list(TELS) + ["campana"]].to_dict("records")]
    d["cel"] = [any(_v(f[c]) and f[c].startswith("3") for c in orden_cols[f["campana"]])
                for f in d[list(TELS) + ["campana"]].to_dict("records")]
    d["barrido"] = d["bar"].map(lambda x: bool(_v(x))) & (d["campana"] == "localizacion")
    d["ocupado"] = d["cli"].isin(ocupados)
    d["libre"] = d["tel"] & ~d["ocupado"]
    g = d.groupby(["archivo", "campana", "sub"]).agg(
        clientes=("cli", "size"), con_tel=("tel", "sum"), con_cel=("cel", "sum"), barrido=("barrido", "sum"),
        positivos=("positivo", "sum"), en_tarea=("ocupado", "sum"), libres=("libre", "sum")).reset_index()
    g["prio"] = g["campana"].map(ORDEN.index)
    return g.sort_values(["archivo", "prio", "sub"]).drop(columns="prio")


def base(df: pd.DataFrame, campana: str, archivo: str, canal: str, tamano: int, ocupados: set,
         hoy: date, envio: date, sub: str = "") -> pd.DataFrame:
    """La base de una tarea: una campaña, una operación, un canal. En el orden de la campaña, sin
    los que ya están en una llamada del Ciclo ese día (si el canal es llamada), sin contactados hoy
    si la tarea es para hoy, sin el teléfono pedido no entra. Renuente / No interesado nunca van a
    predictivo."""
    if campana not in CAMPANAS:
        raise ValueError(f"Campaña desconocida: {campana}. Opciones: {', '.join(ORDEN)}")
    if canal not in CAMPANAS[campana]["canales"]:
        raise ValueError(f"{CAMPANAS[campana]['nombre']} no va por {canal}: {', '.join(CAMPANAS[campana]['canales'])}")
    d = df[(df["campana"] == campana) & (df["archivo"] == archivo)]
    if sub:
        d = d[d["sub"] == sub]
    if campana == "venta" and canal == "Predictivo":
        d = d[d["sub"] != "calentar"]
    if envio == hoy:
        d = d[~d["contacto_hoy"]]
    if canal != "SMS":
        d = d[~d["cli"].isin(ocupados)]
    d = con_telefono(d.sort_values(["k1", "k2", "cli"]), canal)
    return d.head(min(tamano or DEFECTO[canal], TOPE[canal]))


def a_ciclo(b: pd.DataFrame) -> pd.DataFrame:
    """La base con las columnas de Omnic_Ciclo_Clientes (ciclo.COLUMNAS)."""
    etapa = lambda f: ci.ETAPAS["sin_contacto" if f["sub"] == "localizado" else "perdidos"] if f["campana"] == "contacto" \
        else ci.ETAPAS[CAMPANAS[f["campana"]]["etapa"]]
    filas = b.to_dict("records")
    return pd.DataFrame({
        "Contacto__c": [f["cli"] for f in filas], "Telefono": [f["Telefono"] for f in filas],
        "Operado_Por__c": [f["operador"] or "" for f in filas], "Etapa": [etapa(f) for f in filas],
        "Bloque": [SUBS.get(f["sub"], f["sub"]) for f in filas], "Origen": [f["Origen"] for f in filas],
        "Alterno_1": [f["Alterno_1"] for f in filas], "Alterno_2": [f["Alterno_2"] for f in filas],
        "Telefonos": [";".join(f"{c}={f[c]}" for c in TELS if c != "bar" and _v(f.get(c))) for f in filas],
        "Estrategia": [f"terminator_{f['campana']}" for f in filas],
    }, columns=ci.COLUMNAS)


def etapas_de(b: pd.DataFrame) -> list:
    """Ids de etapa del Ciclo de los clientes de la base (Contacto = sin_contacto y/o perdidos)."""
    out = []
    for f in b[["campana", "sub"]].drop_duplicates().to_dict("records"):
        e = ("sin_contacto" if f["sub"] == "localizado" else "perdidos") if f["campana"] == "contacto" \
            else CAMPANAS[f["campana"]]["etapa"]
        if e not in out:
            out.append(e)
    return sorted(out, key=lambda e: list(ci.ETAPAS).index(e))


def tipo_tarea(campana: str, canal: str, franja: str, etapas: list) -> str:
    """Último pedazo de propuesta_id: lo que lee ciclo.plan_carga para el nombre en EstaQ."""
    if canal == "Predictivo":
        return f"{'pred' if franja == 'AM' else 'tarde'}t_{etapas[0]}"
    if campana == "localizacion" and canal == "Audio":
        return "localizacion"
    if campana == "recaudo" and canal == "Doble vía":
        return "recaudo_doble"
    return f"{etapas[0]}_{'audio' if canal == 'Audio' else 'sms' if canal == 'SMS' else 'doble'}"


def subir(client, b: pd.DataFrame, campana: str, archivo: str, canal: str, envio: date, franja: str,
          usuario: str, motivo: str) -> dict:
    """Guarda la tarea aprobada en el Ciclo (ciclo_bq.guardar) con origen terminator."""
    import ciclo_bq as cb
    if b.empty:
        raise ValueError("La base está vacía: no hay nada que subir.")
    etapas = etapas_de(b)
    grupo = b["grupo"].iloc[0]
    tipo = tipo_tarea(campana, canal, franja, etapas)
    # plan_carga lee el tipo en el último pedazo; ya_aprobado no la cuenta (origen terminator)
    pid = f"terminator-{uuid.uuid4().hex[:6]}|{archivo}|{envio.isoformat()}|{franja}|{tipo}"
    subs = ", ".join(f"{SUBS.get(s, s)} {n:,}".replace(",", ".") for s, n in b["sub"].value_counts().items())
    nombre = f"{archivo} · {'Mañana' if franja == 'AM' else 'Tarde'} · {CAMPANAS[campana]['nombre']} · {canal} (Terminator)"
    nueva = {"propuesta_id": pid, "fecha_envio": envio, "franja": franja, "usuario": usuario, "nombre": nombre,
             "archivo": archivo, "grupo": grupo, "etapas": etapas,
             "estrategia": f"Terminator · {CAMPANAS[campana]['nombre']} (KPI {CAMPANAS[campana]['kpi']}): {subs}",
             "canal": canal, "telefono": "recomendado", "origen": "terminator", "motivo": motivo}
    hechas = cb.guardar(client, [nueva], {pid: a_ciclo(b)})
    return hechas[0]


def guardar_excel(b: pd.DataFrame, campana: str, archivo: str, canal: str, envio: date, franja: str) -> str:
    """Excel en Descargas\\Terminator_<DD-MM-AAAA>\\ (hoja Base: Contacto__c, Telefono; hoja Detalle)."""
    carpeta = os.path.join(os.path.expanduser("~"), "Downloads", f"Terminator_{envio.strftime('%d-%m-%Y')}")
    os.makedirs(carpeta, exist_ok=True)
    nombre = f"{archivo}_{campana}_{canal.replace(' ', '')}_{franja}_{envio.strftime('%d-%m')}"
    ruta, k = os.path.join(carpeta, nombre + ".xlsx"), 1
    while os.path.exists(ruta):
        k += 1
        ruta = os.path.join(carpeta, f"{nombre}_{k}.xlsx")
    det = a_ciclo(b)
    with pd.ExcelWriter(ruta) as w:
        det[["Contacto__c", "Telefono"]].to_excel(w, sheet_name="Base", index=False)
        det.drop(columns=["Telefonos"]).to_excel(w, sheet_name="Detalle", index=False)
    return ruta


# ─── CLI ─────────────────────────────────────────────────────────────────────

def _fmt(n) -> str:
    return f"{int(n):,}".replace(",", ".")


def _cli():
    ap = argparse.ArgumentParser(description="Campañas del Ciclo por KPI (/terminator)")
    ap.add_argument("accion", choices=("medir", "kpis", "base", "subir"))
    ap.add_argument("--envio", help="día de envío AAAA-MM-DD (por defecto el siguiente día hábil)")
    ap.add_argument("--hoy", action="store_true", help="la tarea es para hoy")
    ap.add_argument("--operacion", default="", help="archivo: DIGITAL, RBK, MANTENIMIENTO, JURIDICO, RECAUDO o el operador externo")
    ap.add_argument("--campana", choices=ORDEN)
    ap.add_argument("--sub", default="")
    ap.add_argument("--canal", default="Predictivo", choices=("Predictivo", "Audio", "Doble vía", "SMS"))
    ap.add_argument("--tamano", type=int, default=0)
    ap.add_argument("--franja", default="AM", choices=("AM", "PM"))
    ap.add_argument("--usuario", default="")
    ap.add_argument("--motivo", default="")
    ap.add_argument("--si", action="store_true", help="confirmo subir la tarea al Ciclo")
    ap.add_argument("--fresco", action="store_true", help="no usar la lectura guardada de los últimos 30 min")
    a = ap.parse_args()
    for flujo in (sys.stdout, sys.stderr):   # la consola de Windows es cp1252
        try:
            flujo.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    from conexion_bigquery import get_bigquery_client
    client = get_bigquery_client()
    hoy = datetime.now(pytz.timezone(ci.TZ)).date()
    envio = hoy if a.hoy else (datetime.strptime(a.envio, "%Y-%m-%d").date() if a.envio else ci.fecha_envio(hoy))
    if not ci.dia_habil(envio):
        sys.exit(f"{envio} no es día hábil (domingo o festivo).")

    if a.accion == "kpis":
        import resultados_marcador as rm
        import dashboard_marcador as dm
        ini = hoy.replace(day=1)
        print(f"KPIs del mes {ini} → {hoy} (fuentes del Inicio, reglas del comité)")
        filas = []
        for g in dm.GRUPOS_OPERACION:
            r = rm.total_empresa_operacion(client, ini, hoy, hoy, f"G:{g}")
            filas.append({"grupo": g, "nuevos_localizados": r["nuevos"], "contactos": r["contactos"],
                          "acuerdos": r["acuerdos"], "valor_acuerdos": r["valor_acuerdos"],
                          "clientes_recaudo": r.get("clientes_recaudo", 0), "recaudo": r.get("recaudo", 0)})
        print(pd.DataFrame(filas).to_string(index=False))
        return
    if a.accion == "subir" and not a.si:   # antes de leer: no gastar la consulta
        sys.exit("Para subir al Ciclo agrega --si (después de que el usuario lo confirme).")

    df = leer_con_cache(client, hoy, envio, fresco=a.accion == "subir" or a.fresco)
    ocupados = en_tareas(client, envio)
    print(f"Intradía de {hoy} · envío {envio} · {len(df):,} clientes · {len(ocupados):,} ya en llamadas del Ciclo ese día".replace(",", "."))

    if a.accion == "medir":
        m = medir(df, ocupados, hoy, envio)
        if a.operacion:
            m = m[m["archivo"] == a.operacion.upper()]
        pd.set_option("display.width", 200)
        print(m.to_string(index=False))
        tot = m.groupby("campana")[["clientes", "libres"]].sum().reindex(ORDEN).dropna()
        print("\nTotal por campaña:\n" + tot.astype(int).to_string())
        fuera = df[df["campana"].isna()]
        if a.operacion:
            fuera = fuera[fuera["archivo"] == a.operacion.upper()]
        print("\nFuera y por qué:\n" + fuera["fuera"].fillna("sin teléfono / sin etapa").value_counts().to_string())
        return

    if not a.campana or not a.operacion:
        sys.exit("Falta --campana y --operacion.")
    archivo = a.operacion.upper()
    b = base(df, a.campana, archivo, a.canal, a.tamano, ocupados, hoy, envio, a.sub)
    minimo = MINIMO.get(a.canal, 0)
    print(f"{archivo} · {CAMPANAS[a.campana]['nombre']} · {a.canal} · {a.franja} {envio}: {_fmt(len(b))} clientes"
          + (f"  (OJO: menos de {_fmt(minimo)}, mínimo del predictivo)" if minimo and len(b) < minimo else ""))
    if not b.empty:
        print(b["sub"].map(lambda s: SUBS.get(s, s)).value_counts().to_string())
        print("Teléfono:\n" + b["Origen"].value_counts().to_string())
    if a.accion == "base":
        if not b.empty:
            print("Excel:", guardar_excel(b, a.campana, archivo, a.canal, envio, a.franja))
        return
    if not a.si:
        sys.exit("Para subir al Ciclo agrega --si (después de que el usuario lo confirme).")
    if len(a.motivo.strip()) < ci.MIN_MOTIVO:
        sys.exit("Falta --motivo (por qué se sube esta tarea).")
    t = subir(client, b, a.campana, archivo, a.canal, envio, a.franja, a.usuario or "terminator", a.motivo.strip())
    print(f"Tarea subida al Ciclo: {t['id']} · {t['nombre']} · {_fmt(t['registros'])} registros")


if __name__ == "__main__":
    _cli()
