"""
terminator.py — campañas del Ciclo por KPI para la skill /terminator (jcdelgadillo 11/11/2026).

Cada cliente del intradía de hoy cae en UNA campaña, cada una enfocada en un KPI, y las campañas
nunca se mezclan en una misma tarea (para no cruzar la comunicación de Comercial):

  recaudo       KPI pago.           Último acuerdo abierto (VIGENTE / PENDIENTE APROBACION / GENERADO)
                                    al día hasta hoy, cuya próxima cuota sin cubrir vence de hoy a
                                    (envío + VENTANA_RECAUDO) días.
  caidos        KPI nuevo acuerdo.  Lógica oficial de caídos (jcdelgadillo 30/11/2026, consultas/catalogo/
                                    caidos.sql): una cuota de antes de hoy que lo pagado no cubre, por
                                    VALOR (pagado desde la firma vs acordado acumulado) y sin días de
                                    gracia; o ANULADO_VENCIMIENTO. Ventana: la primera cuota sin cubrir en
                                    los últimos MESES_CAIDO meses (decidido 30/11: Terminator mantiene 6
                                    meses; la base oficial solo toma los caídos nuevos del periodo).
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

Mantenimiento y Jurídico (jcdelgadillo 03/12/2026, las reglas de filtro_cartera, que antes solo se aplicaban
al cargar): fuera la etapa judicial cerrada (fc.ETAPAS_FUERA / fc.SUBETAPAS_FUERA; sin etapa se queda) y, en
Mantenimiento, quien tiene asesor de confirmación (QNT_Comercial.Intradia_Mantenimiento). Mantenimiento = solo
MANT_OPERADORES (MANTENIMIENTO-ESP-QNT y MANTENIMIENTO-QNT-MORAS-ALTAS).

Fuera de todo: fallecidos (filtro_cartera.TABLA_FALLECIDOS), operadores prohibidos, PAZ_SALVO, Altura_mora -99, acuerdo PAGADO PTE PYS, pago este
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
import json
import os
import sys
import uuid
from datetime import date, datetime, timedelta

import pandas as pd
import pytz
from google.cloud import bigquery

import ciclo as ci
import filtro_cartera as fc
import contacto as ct
from filtro_cartera import sql_no_fallecido
import positivos_sms as ps
import telefonos_estado as te

P = ci.P
TABLA_ACUERDO_SF = f"{P}.SalesForce.Acuerdo_Pago__c"
DESDE_ACUERDOS = date(2015, 1, 1)   # partición de Acuerdo_Pago__c (hay planes VIGENTE de 2019)

VENTANA_RECAUDO = 7   # días después del envío en que vence la cuota para entrar a Recaudo
MESES_CAIDO = 6       # fecha incumplida hace más de esto: ya no es Caído (va por su contacto)
PAGO_ANTES = 7        # los pagos desde 7 días antes de la firma cuentan para el acuerdo (lógica oficial de caídos)

# Mantenimiento: solo estos operadores (jcdelgadillo 03/12/2026: «nos quedamos únicamente con especial y moras
# altas»; MANTENIMIENTO_DIGITAL y MANTENIMIENTO-QNT quedan fuera de toda tarea de Terminator)
MANT_OPERADORES = ("MANTENIMIENTO-ESP-QNT", "MANTENIMIENTO-QNT-MORAS-ALTAS")
ABIERTOS = ("VIGENTE", "PENDIENTE APROBACION", "GENERADO")
ORDEN = ("recaudo", "caidos", "venta", "contacto", "localizacion")   # prioridad
CAMPANAS = {
    "recaudo": {"nombre": "Recaudo", "kpi": "pago de la cuota", "etapa": "recaudo",
                "quienes": f"acuerdo abierto al día hasta hoy cuya próxima cuota sin cubrir vence de hoy a {VENTANA_RECAUDO} días después del envío",
                "canales": ("Doble vía", "Predictivo", "SMS"), "tel": ("ta", "uc", "h1", "t1", "t2", "t3", "t4", "t5", "h2", "h3")},
    "caidos": {"nombre": "Caídos", "kpi": "nuevo acuerdo", "etapa": "recuperacion",
               "quienes": f"una cuota de antes de hoy sin pagar completa (por valor, sin días de gracia; o anulado por vencimiento), en los últimos {MESES_CAIDO} meses",
               "canales": ("Predictivo", "Audio", "SMS"), "tel": ("ta", "uc", "h1", "t1", "t2", "t3", "t4", "t5", "h2", "h3")},
    "venta": {"nombre": "Venta", "kpi": "acuerdo", "etapa": "venta",
              "quienes": "contacto efectivo este mes sin acuerdo ni pago este mes",
              "canales": ("Predictivo", "Audio", "SMS"), "tel": ("uc", "h1", "t1", "t2", "t3", "t4", "t5", "h2", "h3")},
    "contacto": {"nombre": "Contacto", "kpi": "contacto efectivo del mes", "etapa": None,   # sin_contacto o perdidos
                 "quienes": "localizados sin contacto este mes y todos los perdidos",
                 # Doble vía también (bcrodriguez 19/12/2026: perdidos de satélites y jurídico por doble vía)
                 "canales": ("Predictivo", "Audio", "Doble vía", "SMS"), "tel": ("h1", "uc", "t1", "t2", "t3", "t4", "t5", "h2", "h3", "lc")},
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
ult AS (SELECT * FROM au WHERE NOT STARTS_WITH(est, 'ANULADO PROPUESTA')
        QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY fa DESC, CreatedDate DESC) = 1),
det AS (
  SELECT Id, SAFE_CAST(SUBSTR(Fecha_Cuota_1__c, 1, 10) AS DATE) AS f_c1,
    SAFE_CAST(SUBSTR(Fecha_Acuerdo_de_Pago__c, 1, 10) AS DATE) AS f_firma,
    SAFE_CAST(SAFE_CAST(Dia_Pago_Cuota_Mensual__c AS FLOAT64) AS INT64) AS dia,
    IFNULL(SAFE_CAST(Vr_Cuota_1__c AS FLOAT64), 0) AS v_c1,
    IFNULL(SAFE_CAST(Vr_Cuota_Mensual__c AS FLOAT64), 0) AS v_mes,
    IFNULL(SAFE_CAST(Vr_Total_Acuerdo__c AS FLOAT64), 0) AS v_total
  FROM `{TABLA_ACUERDO_SF}`
  WHERE Fecha_Acuerdo_de_Pago >= @desde_acu
    AND Id IN (SELECT Id FROM ult WHERE est IN ({_lista(ABIERTOS)}, 'ANULADO_VENCIMIENTO'))
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY SystemModstamp DESC, LastModifiedDate DESC) = 1
),
pagos AS (
  SELECT Contacto__c, SAFE_CAST(SUBSTR(Fecha_Pago__c, 1, 10) AS DATE) AS f, SAFE_CAST(Valor_Pago__c AS FLOAT64) AS v FROM (
    SELECT Contacto__c, Estado__c, Fecha_Pago__c, Valor_Pago__c, IsDeleted FROM `{ci.TABLA_PAGOS}`
    QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC, SystemModstamp DESC) = 1)
  WHERE IFNULL(Estado__c, '') != 'ANULADO' AND NOT IFNULL(IsDeleted, FALSE) AND Valor_Pago__c > 0
),
pag AS (SELECT Contacto__c, MAX(f) AS ult_pago, LOGICAL_OR(f >= @ini) AS pago_mes FROM pagos GROUP BY 1),
-- Caídos con la lógica oficial (jcdelgadillo 30/11/2026, consultas/catalogo/caidos.sql): por VALOR y sin días de gracia.
-- Lo pagado desde 7 días antes de la firma contra lo acordado acumulado hasta cada cuota del calendario (cuota inicial
-- en Fecha_Cuota_1__c; mensuales el Dia_Pago_Cuota_Mensual__c desde el mes siguiente). f_caida = primera cuota de antes
-- de hoy que lo pagado no cubre; f_prox = primera cuota sin cubrir de hoy en adelante.
pa AS (
  SELECT det.Id, SUM(p.v) AS pagado FROM det JOIN ult ON ult.Id = det.Id JOIN pagos p ON p.Contacto__c = ult.Contacto__c
  WHERE p.f >= DATE_SUB(det.f_firma, INTERVAL {PAGO_ANTES} DAY) GROUP BY 1
),
cal AS (
  SELECT det.Id, k,
    IF(k = 0, det.f_c1, IF(det.dia IS NULL, DATE_ADD(det.f_c1, INTERVAL k MONTH),
       DATE_ADD(DATE_TRUNC(DATE_ADD(det.f_c1, INTERVAL k MONTH), MONTH),
                INTERVAL LEAST(det.dia, EXTRACT(DAY FROM LAST_DAY(DATE_ADD(det.f_c1, INTERVAL k MONTH)))) - 1 DAY))) AS f_k,
    IF(k = 0, CASE WHEN det.v_c1 > 0 THEN det.v_c1 WHEN det.v_mes > 0 THEN det.v_mes ELSE det.v_total END, det.v_mes) AS v_k
  FROM det, UNNEST(GENERATE_ARRAY(0, IF(det.v_mes > 0,
      LEAST(120, CAST(CEIL(GREATEST(det.v_total - IF(det.v_c1 > 0, det.v_c1, det.v_mes), 0) / det.v_mes) AS INT64)), 0))) AS k
  WHERE det.f_c1 IS NOT NULL
),
cum AS (SELECT Id, k, f_k, SUM(v_k) OVER (PARTITION BY Id ORDER BY k) AS esperado FROM cal),
vz AS (
  SELECT cum.Id,
    MIN(IF(cum.f_k < @hoy AND IFNULL(pa.pagado, 0) < cum.esperado - 1000, cum.f_k, NULL)) AS f_caida,
    MIN(IF(cum.f_k < @hoy AND IFNULL(pa.pagado, 0) < cum.esperado - 1000, cum.k, NULL)) AS k_caida,
    MIN(IF(cum.f_k >= @hoy AND IFNULL(pa.pagado, 0) < cum.esperado - 1000, cum.f_k, NULL)) AS f_prox,
    MIN(IF(cum.f_k >= @hoy AND IFNULL(pa.pagado, 0) < cum.esperado - 1000, cum.k, NULL)) AS k_prox
  FROM cum LEFT JOIN pa USING (Id) GROUP BY 1
),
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
-- Mantenimiento con asesor de confirmación (jcdelgadillo 03/12/2026, regla de filtro_cartera)
ase AS (SELECT DISTINCT TRIM(Contacto__c) AS cli FROM `{fc.TABLA_MANTENIMIENTO}` WHERE AsesorConfirmacion IS NOT NULL),
c AS (
  SELECT i.Contacto__c AS cli, i.Operado_Por__c AS operador, {grupo} AS grupo,
    (UPPER(TRIM(IFNULL(i.Etapa_Judicial__c, ''))) IN ({_lista(fc.ETAPAS_FUERA)})
     OR UPPER(TRIM(IFNULL(i.SubEtapa_Judicial__c, ''))) IN ({_lista(fc.SUBETAPAS_FUERA)})) AS etapa_cerrada,
    i.Contacto__c IN (SELECT cli FROM ase) AS asesor_conf,
    i.localizado_historico AS loc, i.Estado_Contacto_Inicio_Mes AS inicio_mes,
    IFNULL(i.Saldo_Capital_cliente, 0) AS saldo, IFNULL(i.Productos_cliente, 0) AS productos,
    UPPER(TRIM(IFNULL(CAST(i.Entidad_principal AS STRING), ''))) AS entidad, SAFE_CAST(i.TiempoCastigo__c AS FLOAT64) AS castigo,
    IFNULL(i.intensidad_Telefono_1, 0) AS intensidad, i.Fecha_Ultimo_contacto AS fuc,
    UPPER(TRIM(IFNULL(CAST(i.Nivel_p AS STRING), ''))) AS nivel_p,
    IFNULL(SAFE_CAST(i.Num_Barridos_mes AS INT64), 0) AS barridos,
    UPPER(IFNULL(i.Resultado_Detalle__c_mejor_gestion_mes, '')) AS mejor_det,
    IFNULL(i.Explicacion__c_mejor_gestion_mes, '') AS mejor_expl,
    UPPER(IFNULL(i.Resultado_Detalle__c_ultima_gestion, '')) AS ult_det,
    UPPER(IFNULL(i.Estado_Acuerdo_Pago_1, '')) AS est1, ult.est AS ult_est, ult.fa AS ult_fa,
    det.f_c1, vz.f_caida, vz.k_caida, vz.f_prox, vz.k_prox,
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
  LEFT JOIN vz ON vz.Id = ult.Id
  LEFT JOIN acu_mes am ON am.Contacto__c = i.Contacto__c
  LEFT JOIN pag ON pag.Contacto__c = i.Contacto__c
  LEFT JOIN pos p ON p.cli = i.Contacto__c
  LEFT JOIN gm ON gm.cli = i.Contacto__c
  LEFT JOIN uc ON uc.cli = i.Contacto__c
  LEFT JOIN tac ON tac.cli = i.Contacto__c
  LEFT JOIN tcli ON tcli.cli = i.Contacto__c
  WHERE {ct.sql_permitido('i.Operado_Por__c')} AND UPPER(IFNULL(i.Operado_Por__c, '')) != 'PAZ_SALVO'
    AND IFNULL(i.Altura_mora, 0) != -99 AND {sql_no_fallecido('i.Contacto__c')}
),
e AS (
  SELECT *,
    ult_est IN ({_lista(ABIERTOS)}) AS abierto,
    -- caído (lógica oficial): una cuota de antes de hoy sin cubrir por valor, en los últimos {MESES_CAIDO} meses
    (ult_est IN ({_lista(ABIERTOS)}, 'ANULADO_VENCIMIENTO') AND f_caida >= DATE_SUB(@hoy, INTERVAL {MESES_CAIDO} MONTH)) AS es_caido,
    -- recaudo: al día hasta hoy y la próxima cuota sin cubrir vence de hoy a {VENTANA_RECAUDO} días después del envío
    (ult_est IN ({_lista(ABIERTOS)}) AND f_caida IS NULL AND f_prox <= DATE_ADD(@envio, INTERVAL {VENTANA_RECAUDO} DAY)) AS es_recaudo,
    COALESCE(f_caida, f_prox) AS vence
  FROM c
),
k AS (
  SELECT *,
    CASE
      WHEN est1 = 'PAGADO PTE PYS' OR ult_est = 'PAGADO PTE PYS' THEN 'paz y salvo en trámite'
      WHEN grupo = 'OTROS' THEN 'operación OTROS'
      WHEN grupo IN ({_lista(fc.OPERACIONES_ETAPA)}) AND etapa_cerrada THEN 'etapa judicial cerrada'
      WHEN grupo = 'MANTENIMIENTO' AND UPPER(TRIM(operador)) NOT IN ({_lista(MANT_OPERADORES)}) THEN 'Mantenimiento fuera de Especial y Moras altas'
      WHEN grupo = 'MANTENIMIENTO' AND asesor_conf THEN 'con asesor de confirmación'
      WHEN abierto AND f_c1 IS NULL THEN 'acuerdo sin fecha de pago'
      WHEN es_caido OR es_recaudo THEN NULL       -- por valor: un abono parcial no lo saca
      WHEN pago_mes THEN 'pagó este mes'
      WHEN abierto AND f_caida IS NULL AND f_prox IS NOT NULL THEN 'acuerdo al día'
      WHEN abierto AND f_caida IS NULL AND f_prox IS NULL THEN 'acuerdo pagado completo'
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
      WHEN es_caido THEN 'caidos'
      WHEN es_recaudo THEN 'recaudo'
      WHEN contacto_mes THEN 'venta'
      WHEN loc IN ('LOCALIZADO', 'PERDIDO') THEN 'contacto'
      WHEN loc = 'NO_LOCALIZADO' THEN 'localizacion'
    END AS campana
  FROM k
)
SELECT cli, operador, grupo, IF(grupo = 'SATELITES', UPPER(TRIM(operador)), grupo) AS archivo, campana, fuera,
  CASE campana
    WHEN 'recaudo' THEN IF(k_prox = 0, 'pendiente', 'cuota')
    WHEN 'caidos' THEN IF(ult_est = 'ANULADO_VENCIMIENTO', 'anulado', IF(k_caida = 0, 'pendiente', 'cuota'))
    WHEN 'venta' THEN IF(mejor_det LIKE '%RENUENTE%' OR ult_det LIKE '%RENUENTE%' OR LOWER(mejor_expl) = 'no interesado', 'calentar', 'venta')
    WHEN 'contacto' THEN IF(loc = 'LOCALIZADO', 'localizado', 'perdido')
    WHEN 'localizacion' THEN 'no_localizado'
  END AS sub,
  positivo, contacto_hoy, vence, ult_fa, saldo, barridos, entidad, castigo, loc, nivel_p,
  -- Fecha_Ultimo_contacto trae hora Colombia rotulada UTC: DATE(col), sin zona (CLAUDE.md)
  DATE(fuc) AS f_ult_contacto,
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
VERSION_CACHE = 7   # súbela cuando cambien las columnas de sql_clientes


def leer_con_cache(client, hoy: date, envio: date, fresco: bool = False) -> pd.DataFrame:
    """leer() guardado en la carpeta temporal (datos de clientes: nunca en el repo) por CACHE_MIN."""
    import tempfile
    import time
    ruta = os.path.join(tempfile.gettempdir(), f"terminator_v{VERSION_CACHE}_{hoy.isoformat()}_{envio.isoformat()}.pkl")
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


def filtrar(df: pd.DataFrame, saldo_min: float = 0, saldo_max: float = 0, perdidos_desde: date = None,
            perdidos_hasta: date = None, barridos_menos: int = 0, entidades: list = None,
            castigo_max: float = 0, contacto_desde: date = None, contacto_hasta: date = None,
            operadores: list = None, niveles_p: list = None) -> tuple:
    """Condiciones del pedido (jcdelgadillo 11/11/2026): saldo capital entre saldo_min y saldo_max
    (0 = sin límite), perdidos solo con el último contacto desde perdidos_desde (los más viejos salen;
    los demás clientes no cambian) y barridos_menos = solo clientes con menos de N barridos en el mes
    (Num_Barridos_mes del intradía: días en que fue marcado; 0 = sin límite), entidades = Entidad_principal
    que empieza por alguno de esos textos (BANCOLOMBIA toma BANCOLOMBIA2, BANCOLOMBIA3P1…) y castigo_max =
    solo clientes con TiempoCastigo__c (meses desde el castigo más antiguo) menor a N (jcdelgadillo 02/12/2026). Devuelve (df filtrado, texto de las condiciones)."""
    texto = []
    # operador (Operado_Por__c) y Nivel_p del intradía (jcdelgadillo 12/12/2026: «DIGITAL_1 con nivel P1 y P2»)
    if operadores:
        ops = [o.strip().upper() for o in operadores if o.strip()]
        df = df[df["operador"].fillna("").str.strip().str.upper().isin(ops)]
        texto.append("operador " + " o ".join(ops))
    if niveles_p:
        nps = [n.strip().upper() for n in niveles_p if n.strip()]
        df = df[df["nivel_p"].isin(nps)]
        texto.append("Nivel P " + ", ".join(nps))
    if saldo_min:
        df = df[df["saldo"] >= saldo_min]
    if saldo_max:
        df = df[df["saldo"] <= saldo_max]
    if saldo_min or saldo_max:
        texto.append("saldo capital " + (f"de {_fmt(saldo_min)} " if saldo_min else "") + (f"hasta {_fmt(saldo_max)}" if saldo_max else "o más"))
    if perdidos_desde:
        f = pd.to_datetime(df["f_ult_contacto"]).dt.date
        viejo = (df["sub"] == "perdido") & ~(f >= perdidos_desde)
        df = df[~viejo]
        texto.append(f"perdidos con último contacto desde {perdidos_desde.strftime('%d/%m/%Y')}")
    if perdidos_hasta:
        f = pd.to_datetime(df["f_ult_contacto"]).dt.date
        nuevo = (df["sub"] == "perdido") & ~(f <= perdidos_hasta)
        df = df[~nuevo]
        texto.append(f"perdidos con último contacto hasta {perdidos_hasta.strftime('%d/%m/%Y')}")
    if barridos_menos:
        df = df[df["barridos"] < barridos_menos]
        texto.append(f"menos de {barridos_menos} barridos en el mes (Num_Barridos_mes del intradía)")
    if entidades:
        ents = [e.strip().upper() for e in entidades if e.strip()]
        df = df[df["entidad"].map(lambda x: any(str(x).startswith(e) for e in ents))]
        texto.append("entidad " + " o ".join(ents) + " (Entidad_principal que empieza así)")
    if castigo_max:
        df = df[df["castigo"] < castigo_max]
        texto.append(f"menos de {_fmt(castigo_max)} meses de castigo (TiempoCastigo__c)")
    # último contacto efectivo (Fecha_Ultimo_contacto del intradía) en un rango, para todos (jcdelgadillo 07/12/2026:
    # «contacto de octubre y noviembre sin contacto en diciembre»)
    if contacto_desde or contacto_hasta:
        f = pd.to_datetime(df["f_ult_contacto"]).dt.date
        ok = f.notna()
        if contacto_desde:
            ok &= f >= contacto_desde
        if contacto_hasta:
            ok &= f <= contacto_hasta
        df = df[ok]
        texto.append("último contacto efectivo" + (f" desde {contacto_desde.strftime('%d/%m/%Y')}" if contacto_desde else "")
                     + (f" hasta {contacto_hasta.strftime('%d/%m/%Y')}" if contacto_hasta else ""))
    return df, " · ".join(texto)


def barridos_mes_anterior(client, df: pd.DataFrame, hoy: date, maximo: int) -> tuple:
    """Solo clientes con Num_Barridos_mes <= maximo en el cierre del mes anterior
    (Tablas_Mensuales.Campanas_intradia_AAAA_MM; jcdelgadillo 07/12/2026: «el localizado histórico que tuvo
    menos barridos en noviembre», cuartil bajo de JURÍDICO). Quien no está en el cierre sale."""
    from google.cloud import bigquery
    mes = (hoy.replace(day=1) - timedelta(days=1)).replace(day=1)
    tabla = f"capable-arbor-209819.Tablas_Mensuales.Campanas_intradia_{mes:%Y_%m}"
    sql = f"""SELECT Contacto__c AS cli, MAX(IFNULL(SAFE_CAST(Num_Barridos_mes AS INT64), 0)) AS bar_ant
      FROM `{tabla}` WHERE Contacto__c IN UNNEST(@c) GROUP BY 1"""
    cfg = bigquery.QueryJobConfig(query_parameters=[bigquery.ArrayQueryParameter("c", "STRING", list(df["cli"].dropna().unique()))])
    r = client.query(sql, job_config=cfg).to_dataframe()
    ok = set(r.loc[r["bar_ant"] <= maximo, "cli"])
    meses = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre")
    return df[df["cli"].isin(ok)], (f"hasta {maximo} barridos en {meses[mes.month - 1]} de {mes.year} "
                                    f"(Num_Barridos_mes del cierre {tabla.split('.')[-1]}: días en que fue marcado)")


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


def antes_de_condiciones(df0: pd.DataFrame, df: pd.DataFrame, campana: str, archivo: str, sub: str = "") -> dict:
    """Cuántos clientes tenía la campaña en la operación antes y después de las condiciones del pedido."""
    sel = lambda d: d[(d["campana"] == campana) & (d["archivo"] == archivo) & ((d["sub"] == sub) if sub else True)]
    n0, n1 = len(sel(df0)), len(sel(df))
    return {"universo": n0, "fuera_previo": {"no cumplen las condiciones de este pedido": n0 - n1} if n0 > n1 else {}}


def base(df: pd.DataFrame, campana: str, archivo: str, canal: str, tamano: int, ocupados: set,
         hoy: date, envio: date, sub: str = "", orden_nivel_p: bool = False) -> pd.DataFrame:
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
    fuera, n = {}, len(d)

    def paso(nuevo, motivo):
        nonlocal n
        if n - len(nuevo):
            fuera[motivo] = n - len(nuevo)
        n = len(nuevo)
        return nuevo
    if campana == "venta" and canal == "Predictivo":
        d = paso(d[d["sub"] != "calentar"], "Renuente / No interesado (nunca predictivo)")
    if envio == hoy:
        d = paso(d[~d["contacto_hoy"]], "contactados hoy")
    if canal != "SMS":
        d = paso(d[~d["cli"].isin(ocupados)], "ya están en otra llamada del Ciclo ese día")
    if orden_nivel_p:   # P1 primero … P5, sin nivel al final; dentro de cada nivel el orden de la campaña
        d = d.assign(_np=d["nivel_p"].map(lambda x: int(x[1:]) if isinstance(x, str) and len(x) == 2 and x[0] == "P" and x[1].isdigit() else 9))
        d = d.sort_values(["_np", "k1", "k2", "cli"]).drop(columns="_np")
    else:
        d = d.sort_values(["k1", "k2", "cli"])
    d = paso(con_telefono(d, canal),
             "sin celular" if canal == "SMS" else "sin teléfono que se pueda marcar para este canal")
    b = paso(d.head(min(tamano or DEFECTO[canal], TOPE[canal])), "no cupieron en el tamaño pedido (quedan para otra tarea)")
    b = b.copy()
    b.attrs["fuera"] = fuera
    return b


MEZCLA_ORDEN = {
    "reciente": "del contacto más reciente hacia atrás (fecha del último contacto efectivo)",
    "prioridad": "por prioridad de campaña (Recaudo, Caídos, Venta, localizados sin contacto del mes, perdidos) "
                 "y dentro de cada una con su orden de siempre",
}


def base_mixta(df: pd.DataFrame, campanas: list, archivo: str, canal: str, tamano: int, ocupados: set,
               hoy: date, envio: date, orden: str = "reciente", intensidad: str = "", orden_nivel_p: bool = False) -> pd.DataFrame:
    """Tarea mixta (jcdelgadillo 27/11/2026, estrategia de cierre con Esteban): varias campañas de una
    operación en UNA tarea, excepción pedida a «sin mezclar campañas». Cada cliente conserva su campaña
    y su regla de teléfono. orden 'reciente' = del contacto más reciente hacia atrás; 'prioridad' = ORDEN.
    intensidad 'baja' / 'alta' = cada grupo (campaña × sub) partido en su propia mediana de
    Num_Barridos_mes (baja: menos que la mediana; alta: la mediana o más), medida en la operación antes de
    quitar ocupados. Renuente / No interesado nunca van a predictivo."""
    for c in campanas:
        if c not in CAMPANAS:
            raise ValueError(f"Campaña desconocida: {c}. Opciones: {', '.join(ORDEN)}")
        if canal not in CAMPANAS[c]["canales"]:
            raise ValueError(f"{CAMPANAS[c]['nombre']} no va por {canal}")
    d = df[df["campana"].isin(campanas) & (df["archivo"] == archivo)].copy()
    fuera, n = {}, len(d)
    universo = n

    def paso(nuevo, motivo):
        nonlocal n
        if n - len(nuevo):
            fuera[motivo] = fuera.get(motivo, 0) + n - len(nuevo)
        n = len(nuevo)
        return nuevo
    if canal == "Predictivo":
        d = paso(d[d["sub"] != "calentar"], "Renuente / No interesado (nunca predictivo)")
    cortes = {}
    if intensidad:
        med = d.groupby(["campana", "sub"])["barridos"].median()
        cortes = {k: float(v) for k, v in med.items()}
        corte = d.apply(lambda f: cortes[(f["campana"], f["sub"])], axis=1) if len(d) else pd.Series(dtype=float)
        sel = (d["barridos"] < corte) if intensidad == "baja" else (d["barridos"] >= corte)
        d = paso(d[sel] if len(d) else d, f"intensidad de barridos {'alta' if intensidad == 'baja' else 'baja'} (van en la otra campaña)")
    if envio == hoy:
        d = paso(d[~d["contacto_hoy"]], "contactados hoy")
    if canal != "SMS":
        d = paso(d[~d["cli"].isin(ocupados)], "ya están en otra llamada del Ciclo ese día")
    if orden == "reciente":
        d = d.assign(_f=pd.to_datetime(d["f_ult_contacto"])).sort_values(["_f", "k2", "cli"], ascending=[False, True, True],
                                                                           na_position="last").drop(columns="_f")
    else:
        d = d.assign(_p=d["campana"].map(ORDEN.index), _s=(d["sub"] == "perdido").astype(int)) \
             .sort_values(["_p", "_s", "k1", "k2", "cli"]).drop(columns=["_p", "_s"])
    if orden_nivel_p:   # P1 primero; dentro de cada nivel el orden pedido (sort estable)
        d = d.assign(_np=d["nivel_p"].map(lambda x: int(x[1:]) if isinstance(x, str) and len(x) == 2 and x[0] == "P" and x[1].isdigit() else 9))
        d = d.sort_values("_np", kind="stable").drop(columns="_np")
    d = paso(con_telefono(d, canal), "sin celular" if canal == "SMS" else "sin teléfono que se pueda marcar para este canal")
    b = paso(d.head(min(tamano or TOPE[canal], TOPE[canal])), "no cupieron en el tamaño pedido (quedan para otra tarea)")
    b = b.copy()
    b.attrs.update({"fuera": fuera, "universo": universo, "cortes": cortes, "orden": orden,
                    "intensidad": intensidad, "campanas": campanas})
    return b


def describir_mixta(b: pd.DataFrame, canal: str, franja: str, envio: date, condiciones: str = "",
                    estados: dict = None) -> list:
    """Descripción de una tarea mixta, con las mismas partes que describir()."""
    camps = b.attrs.get("campanas") or list(b["campana"].unique())
    intensidad = b.attrs.get("intensidad") or ""
    titulo = "Cierre · " + " + ".join(CAMPANAS[c]["nombre"] for c in camps if c in CAMPANAS)
    out = [{"n": None, "nombre": f"Terminator · tarea mixta {titulo}" + (f" · intensidad de barridos {intensidad}" if intensidad else ""),
            "quienes": f"KPIs: " + ", ".join(CAMPANAS[c]["kpi"] for c in camps) + f". {canal}, "
                       f"{'mañana' if franja == 'AM' else 'tarde'} del {envio.strftime('%d/%m/%Y')}. Excepción pedida por "
                       "jcdelgadillo (estrategia de cierre con Esteban, 27/11/2026): varias campañas en una tarea; cada cliente "
                       "conserva su campaña y su regla de teléfono",
            "orden": MEZCLA_ORDEN.get(b.attrs.get("orden"), "")}]
    for (camp, sub), g in b.groupby(["campana", "sub"], sort=False):
        pos = int(g["positivo"].sum())
        corte = (b.attrs.get("cortes") or {}).get((camp, sub))
        extra = ""
        if intensidad and corte is not None:
            extra = f"; {'menos de' if intensidad == 'baja' else 'desde'} {corte:g} barridos en el mes (mediana del grupo en la operación)"
        out.append({"n": len(g), "nombre": f"{CAMPANAS[camp]['nombre']} · {SUBS.get(sub, sub)}",
                    "quienes": QUIENES_SUB.get(sub, "") + extra + (f"; {_fmt(pos)} respondieron este mes a un audio o SMS" if pos else ""),
                    "orden": ""})
    if condiciones:
        out.append({"n": None, "nombre": "Condiciones de este pedido", "quienes": condiciones + " (solo para esta tarea)", "orden": ""})
    tel = "cada cliente con la regla de su campaña: " + "; ".join(
        f"{CAMPANAS[c]['nombre']}: {TEL_TEXTO.get(CAMPANAS[c]['tel'][0], '')}" for c in camps)
    if estados:
        orden_e = ("contacto", "tercero", "contesta", "buzon", "por_confirmar", "sin_probar", "no_contesta")
        tel += ". Estado del número elegido: " + ", ".join(
            f"{_fmt(estados[e])} {ESTADO_TEXTO.get(e, e)}" for e in sorted(estados, key=lambda e: orden_e.index(e) if e in orden_e else 99))
    tel += ". De dónde sale: " + ", ".join(f"{_fmt(v)} {k.lower()}" for k, v in b["Origen"].value_counts().items())
    cel = int(b["Telefono"].astype(str).str.startswith("3").sum())
    tel += f". {_fmt(cel)} celulares de {_fmt(len(b))}; cada cliente lleva 2 teléfonos alternos en el Excel"
    out.append({"n": None, "nombre": "Teléfono a marcar", "quienes": tel, "orden": ""})
    fuera = {**(b.attrs.get("fuera_previo") or {}), **(b.attrs.get("fuera") or {})}
    txt = ", ".join(f"{_fmt(v)} {k}" for k, v in fuera.items() if v)
    out.append({"n": None, "nombre": "Quedaron fuera de esta tarea",
                "quienes": f"de {_fmt(b.attrs.get('universo') or 0)} clientes de estas campañas en la operación entran {_fmt(len(b))}"
                           + (f": salen {txt}" if txt else ""), "orden": ""})
    out.append({"n": None, "nombre": "Siempre fuera", "quienes": SIEMPRE_FUERA, "orden": ""})
    return out


QUIENES_SUB = {
    "pendiente": "firmaron un acuerdo y no han pagado la cuota inicial",
    "cuota": "acuerdo en cuotas con la cuota mensual sin pagar",
    "anulado": "Salesforce anuló su acuerdo por no pagar (anulado por vencimiento)",
    "venta": "contacto efectivo este mes (sin página web, Facebook ni Instagram), sin acuerdo ni pago este mes",
    "calentar": "contactados este mes que dijeron Renuente o No interesado (solo SMS o audio)",
    "localizado": "los contactamos en los últimos 6 meses, pero este mes todavía no (localizado_historico LOCALIZADO)",
    "perdido": "los contactamos alguna vez, pero el último contacto efectivo fue hace más de 6 meses (localizado_historico PERDIDO)",
    "no_localizado": "nunca hemos hablado con ellos (localizado_historico NO_LOCALIZADO)",
}
ORDEN_TEXTO = {
    "recaudo": "primero la cuota que vence antes",
    "caidos": "primero la caída más reciente",
    "venta": "primero los que empezaron el mes sin localizar o perdidos y ya contestaron, luego «Otras prioridades», "
             "luego los que respondieron a un audio o SMS, luego el contacto más reciente",
    "contacto": "primero los que respondieron este mes a un audio o SMS sin contacto efectivo, luego los localizados con "
                "voluntad de pago, luego los localizados por contacto más reciente y al final los perdidos, del que se "
                "perdió hace menos al que se perdió hace más (y por intensidad del teléfono 1)",
    "localizacion": "primero los que respondieron a un audio o SMS, luego saldo mayor a 4 millones con 3 o más productos, luego por saldo",
}
ORDEN_SUB = {   # cuando la tarea lleva un solo grupo de Contacto, su orden propio
    "localizado": "primero los que respondieron este mes a un audio o SMS sin contacto efectivo, luego los que dijeron "
                  "tener voluntad de pago, luego por contacto más reciente (el mes pasado primero)",
    "perdido": "primero los que respondieron este mes a un audio o SMS sin contacto efectivo, luego del que se perdió hace "
               "menos al que se perdió hace más (último contacto más reciente primero) y por intensidad del teléfono 1",
}
TEL_TEXTO = {
    "ta": "el de la última gestión con contacto efectivo hasta el día en que firmó el acuerdo; si no hay, el último contacto y luego el mejor según su historia",
    "uc": "el del último contacto efectivo; si no hay, el mejor según su historia",
    "h1": "el mejor según la historia del teléfono: primero donde ya contestó el titular (del contacto más reciente al más viejo), luego tercero, contestó, buzón, sin probar y no contesta; dentro de cada estado va primero el que no se marcó ayer",
    "lc": "el que contestó más reciente (IVR o predictivo); si no hay, el mejor según su historia",
    "bar": "barrido: el siguiente número de la familia sin probar (luego por confirmar, buzón, no contesta), un número por registro",
}
ESTADO_TEXTO = {"contacto": "ya contestó el titular", "tercero": "contestó un tercero",
                "contesta": "contestó (audio o asesor, sin confirmar que fuera el titular)", "buzon": "buzón",
                "sin_probar": "sin probar", "por_confirmar": "por confirmar", "no_contesta": "no contesta",
                "sin_historia": "sin historia en la tabla de teléfonos"}
SIEMPRE_FUERA = ("pagaron este mes (nunca se les vuelve a llamar en el mes), paz y salvo o acuerdo pagado pendiente de "
                 "paz y salvo, acuerdo al día (cuota a más de 7 días), operadores prohibidos, mora -99 y operación OTROS; "
                 "en Mantenimiento y Jurídico la etapa judicial cerrada; en Mantenimiento el asesor de confirmación y los operadores "
                 "que no son Especial ni Moras altas; "
                 "nunca se marcan teléfonos desconectados, equivocados, de lista negra, de otro cliente o fuera de la familia")


def estados_telefono(client, b: pd.DataFrame, maximo: int = 5000) -> dict:
    """{estado: clientes} del teléfono elegido según telefonos_estado (solo bases de hasta 'maximo')."""
    if b.empty or len(b) > maximo:
        return {}
    pares = [bigquery.StructQueryParameter(None, bigquery.ScalarQueryParameter("cli", "STRING", c),
                                           bigquery.ScalarQueryParameter("tel", "STRING", t))
             for c, t in zip(b["cli"], b["Telefono"])]
    sql = (f"SELECT IFNULL(t.estado, 'sin_historia') AS estado, COUNT(*) AS n FROM UNNEST(@p) p "
           f"LEFT JOIN `{te.tabla_lectura()}` t ON t.Contacto__c = p.cli AND t.telefono = p.tel GROUP BY 1")
    try:
        r = client.query(sql, job_config=bigquery.QueryJobConfig(
            query_parameters=[bigquery.ArrayQueryParameter("p", "STRUCT", pares)])).result()
        return {x.estado: x.n for x in r}
    except Exception:
        return {}


def describir(b: pd.DataFrame, campana: str, canal: str, franja: str, envio: date, condiciones: str = "",
              estados: dict = None) -> list:
    """Descripción completa de la tarea para el Ciclo: [{n, nombre, quienes, orden}] (como
    ciclo.describir). Lo que se ve en la fila, en la ficha y en el Excel (jcdelgadillo 11/11/2026:
    «la descripción dejémosla lo más completa posible»)."""
    c = CAMPANAS[campana]
    out = [{"n": None, "nombre": f"Terminator · campaña {c['nombre']}",
            "quienes": f"KPI: {c['kpi']}. {canal}, {'mañana' if franja == 'AM' else 'tarde'} del {envio.strftime('%d/%m/%Y')}. "
                       f"Una sola campaña por tarea (no se mezcla con otras)", "orden": ""}]
    for sub, n in b["sub"].value_counts().items():
        pos = int(b.loc[b["sub"] == sub, "positivo"].sum())
        out.append({"n": int(n), "nombre": SUBS.get(sub, sub),
                    "quienes": QUIENES_SUB.get(sub, "") + (f"; {_fmt(pos)} respondieron este mes a un audio o SMS" if pos else ""),
                    "orden": ORDEN_SUB.get(sub, ORDEN_TEXTO[campana]) if b["sub"].nunique() == 1 else ORDEN_TEXTO[campana]})
    if condiciones:
        out.append({"n": None, "nombre": "Condiciones de este pedido", "quienes": condiciones + " (solo para esta tarea)", "orden": ""})
    regla = "bar" if canal == "Audio" and campana == "localizacion" else c["tel"][0]
    tel = TEL_TEXTO.get(regla, "") + (" (solo celulares)" if canal == "SMS" else "")
    if estados:
        orden_e = ("contacto", "tercero", "contesta", "buzon", "por_confirmar", "sin_probar", "no_contesta")
        partes = [f"{_fmt(estados[e])} {ESTADO_TEXTO.get(e, e)}"
                  for e in sorted(estados, key=lambda e: orden_e.index(e) if e in orden_e else 99)]
        tel += ". Estado del número elegido: " + ", ".join(partes)
    origenes = b["Origen"].value_counts()
    if len(origenes) > 1:
        tel += ". De dónde sale: " + ", ".join(f"{_fmt(v)} {k.lower()}" for k, v in origenes.items())
    cel = int(b["Telefono"].astype(str).str.startswith("3").sum())
    tel += f". {_fmt(cel)} celulares de {_fmt(len(b))}; cada cliente lleva 2 teléfonos alternos en el Excel"
    out.append({"n": None, "nombre": "Teléfono a marcar", "quienes": tel, "orden": ""})
    fuera = {**(b.attrs.get("fuera_previo") or {}), **(b.attrs.get("fuera") or {})}
    universo = b.attrs.get("universo")
    if fuera or universo:
        txt = ", ".join(f"{_fmt(v)} {k}" for k, v in fuera.items() if v)
        if universo:
            txt = f"de {_fmt(universo)} clientes de esta campaña en la operación entran {_fmt(len(b))}" + (f": salen {txt}" if txt else "")
        out.append({"n": None, "nombre": "Quedaron fuera de esta tarea", "quienes": txt, "orden": ""})
    out.append({"n": None, "nombre": "Siempre fuera", "quienes": SIEMPRE_FUERA, "orden": ""})
    return out


def texto_descripcion(desc: list) -> str:
    """La descripción en una línea (columna estrategia: la ven el Excel y las tareas ya en medición)."""
    return " · ".join(f"{_fmt(x['n']) + ' ' if x['n'] is not None else ''}{x['nombre']}: {x['quienes']}"
                      + (f". Orden: {x['orden']}" if x["orden"] else "") for x in desc)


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
          usuario: str, motivo: str, condiciones: str = "", desc: list = None) -> dict:
    """Guarda la tarea aprobada en el Ciclo (ciclo_bq.guardar) con origen terminator."""
    import ciclo_bq as cb
    if b.empty:
        raise ValueError("La base está vacía: no hay nada que subir.")
    etapas = etapas_de(b)
    grupo = b["grupo"].iloc[0]
    tipo = tipo_tarea(campana, canal, franja, etapas)
    # plan_carga lee el tipo en el último pedazo; ya_aprobado no la cuenta (origen terminator)
    pid = f"terminator-{uuid.uuid4().hex[:6]}|{archivo}|{envio.isoformat()}|{franja}|{tipo}"
    desc = desc or describir(b, campana, canal, franja, envio, condiciones, estados_telefono(client, b))
    if campana == "mixta":
        camp = "Cierre " + "+".join(CAMPANAS[c]["nombre"] for c in b.attrs.get("campanas", []))
        if b.attrs.get("intensidad"):
            camp += f" · barridos {b.attrs['intensidad']}"
    else:
        camp = CAMPANAS[campana]["nombre"]
    if campana == "contacto":   # localizado_historico en el nombre: dos tareas de Contacto el mismo día no se confunden
        camp += " " + " + ".join(s.upper() for s in ("localizado", "perdido") if (b["sub"] == s).any())
    nombre = f"{archivo} · {'Mañana' if franja == 'AM' else 'Tarde'} · {camp} · {canal} (Terminator)"
    nueva = {"propuesta_id": pid, "fecha_envio": envio, "franja": franja, "usuario": usuario, "nombre": nombre,
             "archivo": archivo, "grupo": grupo, "etapas": etapas,
             "estrategia": texto_descripcion(desc),
             # pedido (JSON) = la descripción en partes: el Ciclo la muestra tal cual (ciclo.describir)
             "pedido": json.dumps({"terminator": campana, "condiciones": condiciones, "descripcion": desc}, ensure_ascii=False),
             "canal": canal, "telefono": "recomendado", "origen": "terminator", "motivo": motivo}
    hechas = cb.guardar(client, [nueva], {pid: a_ciclo(b)})
    return hechas[0]


def guardar_excel(b: pd.DataFrame, campana: str, archivo: str, canal: str, envio: date, franja: str,
                  desc: list = None) -> str:
    """Excel en Descargas\\Terminator_<DD-MM-AAAA>\\ (hoja Base: Contacto__c, Telefono; hoja Detalle)."""
    carpeta = os.path.join(os.path.expanduser("~"), "Downloads", f"Terminator_{envio.strftime('%d-%m-%Y')}")
    os.makedirs(carpeta, exist_ok=True)
    etiqueta = campana + (f"_{b.attrs['intensidad']}" if campana == "mixta" and b.attrs.get("intensidad") else "")
    nombre = f"{archivo}_{etiqueta}_{canal.replace(' ', '')}_{franja}_{envio.strftime('%d-%m')}"
    ruta, k = os.path.join(carpeta, nombre + ".xlsx"), 1
    while os.path.exists(ruta):
        k += 1
        ruta = os.path.join(carpeta, f"{nombre}_{k}.xlsx")
    det = a_ciclo(b)
    with pd.ExcelWriter(ruta) as w:
        det[["Contacto__c", "Telefono"]].to_excel(w, sheet_name="Base", index=False)
        det.drop(columns=["Telefonos"]).to_excel(w, sheet_name="Detalle", index=False)
        if desc:
            pd.DataFrame([{"Clientes": x["n"], "Qué": x["nombre"], "Quiénes / detalle": x["quienes"], "Orden": x["orden"]}
                          for x in desc]).to_excel(w, sheet_name="Tarea", index=False)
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
    ap.add_argument("--saldo-min", type=float, default=0, help="saldo capital mínimo (pesos)")
    ap.add_argument("--saldo-max", type=float, default=0, help="saldo capital máximo (pesos)")
    ap.add_argument("--perdidos-desde", help="solo perdidos con último contacto desde AAAA-MM-DD")
    ap.add_argument("--perdidos-hasta", help="solo perdidos con último contacto hasta AAAA-MM-DD")
    ap.add_argument("--barridos-menos", type=int, default=0, help="solo clientes con menos de N barridos en el mes")
    ap.add_argument("--barridos-ant-max", type=int, default=0, help="solo clientes con hasta N barridos en el cierre del mes anterior")
    ap.add_argument("--entidad", default="", help="solo estas entidades (Entidad_principal que empieza así), separadas por coma")
    ap.add_argument("--castigo-max", type=float, default=0, help="solo clientes con menos de N meses de castigo")
    ap.add_argument("--contacto-desde", help="solo clientes con último contacto efectivo desde AAAA-MM-DD")
    ap.add_argument("--contacto-hasta", help="solo clientes con último contacto efectivo hasta AAAA-MM-DD")
    ap.add_argument("--operador", default="", help="solo estos operadores (Operado_Por__c), separados por coma")
    ap.add_argument("--nivel-p", default="", help="solo estos Nivel_p del intradía, separados por coma (p. ej. P1,P2)")
    ap.add_argument("--orden-nivel-p", action="store_true", help="ordenar por Nivel_p (P1 primero) antes del orden de la campaña")
    ap.add_argument("--mezcla", default="", help="tarea mixta: campañas separadas por coma (p. ej. venta,contacto)")
    ap.add_argument("--orden", default="reciente", choices=("reciente", "prioridad"), help="orden de la tarea mixta")
    ap.add_argument("--intensidad", default="", choices=("", "baja", "alta"), help="tarea mixta partida por barridos (mediana de cada grupo)")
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
    desde = datetime.strptime(a.perdidos_desde, "%Y-%m-%d").date() if a.perdidos_desde else None
    hasta = datetime.strptime(a.perdidos_hasta, "%Y-%m-%d").date() if a.perdidos_hasta else None
    df0 = df
    df, condiciones = filtrar(df, a.saldo_min, a.saldo_max, desde, hasta, a.barridos_menos,
                             [e for e in a.entidad.split(",") if e.strip()], a.castigo_max,
                             datetime.strptime(a.contacto_desde, "%Y-%m-%d").date() if a.contacto_desde else None,
                             datetime.strptime(a.contacto_hasta, "%Y-%m-%d").date() if a.contacto_hasta else None,
                             [o for o in a.operador.split(",") if o.strip()], [n for n in a.nivel_p.split(",") if n.strip()])
    if a.barridos_ant_max:
        base_ops = df
        if a.operacion:
            base_ops = df[df["archivo"].isin([x.strip().upper() for x in a.operacion.split(",") if x.strip()])]
        df, txt = barridos_mes_anterior(client, base_ops, hoy, a.barridos_ant_max)
        condiciones = " · ".join(x for x in (condiciones, txt) if x)
    if a.orden_nivel_p:
        condiciones = " · ".join(x for x in (condiciones, "ordenados por Nivel P (P1 primero, luego P2, P3…; dentro de cada nivel el orden de la campaña)") if x)
    if condiciones:
        print("Condiciones:", condiciones)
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

    if a.mezcla:
        a.campana = "mixta"
    if not a.campana or not a.operacion:
        sys.exit("Falta --campana (o --mezcla) y --operacion.")
    if a.accion == "subir" and len(a.motivo.strip()) < ci.MIN_MOTIVO:
        sys.exit("Falta --motivo (por qué se sube esta tarea).")
    # varias operaciones separadas por coma: UNA sola lectura del intradía y una tarea por operación (jcdelgadillo 02/12/2026)
    archivos = [x.strip().upper() for x in a.operacion.split(",") if x.strip()]
    for archivo in archivos:
        if len(archivos) > 1:
            print(f"\n=== {archivo}")
        if a.mezcla:
            camps = [c.strip() for c in a.mezcla.split(",") if c.strip()]
            b = base_mixta(df, camps, archivo, a.canal, a.tamano, ocupados, hoy, envio, a.orden, a.intensidad, a.orden_nivel_p)
            previo = len(df0[df0["campana"].isin(camps) & (df0["archivo"] == archivo)])
            if previo > b.attrs["universo"]:
                b.attrs["fuera_previo"] = {"no cumplen las condiciones de este pedido": previo - b.attrs["universo"]}
                b.attrs["universo"] = previo
            nombre_camp = "Mixta (" + " + ".join(CAMPANAS[c]["nombre"] for c in camps) + ")"
        else:
            b = base(df, a.campana, archivo, a.canal, a.tamano, ocupados, hoy, envio, a.sub, a.orden_nivel_p)
            b.attrs.update(antes_de_condiciones(df0, df, a.campana, archivo, a.sub))
            nombre_camp = CAMPANAS[a.campana]["nombre"]
        minimo = MINIMO.get(a.canal, 0)
        print(f"{archivo} · {nombre_camp} · {a.canal} · {a.franja} {envio}: {_fmt(len(b))} clientes"
              + (f"  (referencia: el Ciclo pide {_fmt(minimo)} en predictivo; Terminator no tiene mínimo)" if minimo and len(b) < minimo else ""))
        if not b.empty:
            print((b["campana"] + " · " + b["sub"].map(lambda s: SUBS.get(s, s))).value_counts().to_string())
            print("Teléfono:\n" + b["Origen"].value_counts().to_string())
        if b.empty:
            desc = []
        elif a.mezcla:
            desc = describir_mixta(b, a.canal, a.franja, envio, condiciones, estados_telefono(client, b))
        else:
            desc = describir(b, a.campana, a.canal, a.franja, envio, condiciones, estados_telefono(client, b))
        if desc:
            print("\nDescripción de la tarea:")
            for x in desc:
                print(f"- {_fmt(x['n']) + ' ' if x['n'] is not None else ''}{x['nombre']}: {x['quienes']}"
                      + (f". Orden: {x['orden']}" if x["orden"] else ""))
        if a.accion == "base":
            if not b.empty:
                print("Excel:", guardar_excel(b, a.campana, archivo, a.canal, envio, a.franja, desc))
            continue
        t = subir(client, b, a.campana, archivo, a.canal, envio, a.franja, a.usuario or "terminator", a.motivo.strip(), condiciones, desc)
        print(f"Tarea subida al Ciclo: {t['id']} · {t['nombre']} · {_fmt(t['registros'])} registros", flush=True)
        ocupados |= set(b["cli"])   # la siguiente tarea no repite clientes de esta llamada


if __name__ == "__main__":
    _cli()
