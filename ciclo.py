"""
ciclo.py — Performance › Ciclo de clientes (parte 1: tareas y propuestas).

Cada cliente del intradía de hoy cae en UNA etapa del flujo (jcdelgadillo 26/10/2026):
  - recaudo:      último acuerdo VIGENTE / PENDIENTE APROBACION / GENERADO y sin pago este mes.
  - recuperacion: último acuerdo de Acuerdo_Pago__c en Anulado_Vencimiento (caído).
  - venta:        contacto efectivo este mes o positivo del mes (SMS, IVR o robot).
                  Los Renuente / No interesado ("calentar") siguen en Venta pero nunca van a
                  predictivo: SMS, mail o IVR hasta acumular impactos.
  - sin_contacto: LOCALIZADO sin contacto efectivo este mes (subgrupo de Contacto).
  - perdidos:     PERDIDO (último contacto hace más de 6 meses; subgrupo de Contacto).
  - localizacion: NO_LOCALIZADO (nunca contactado).
Fuera de todo: fallecidos (filtro_cartera.TABLA_FALLECIDOS), operadores prohibidos, PAZ_SALVO, Altura_mora -99, acuerdo PAGADO PTE PYS y,
salvo en Recaudo, los que ya pagaron o firmaron acuerdo este mes.

Grupos: DIGITAL, RBK, MANTENIMIENTO, JURIDICO y RECAUDO como grupo; los externos (SATELITES
de informe_marcador.operacion) uno por operador. OTROS no se propone.

Propuestas por grupo (proponer): el predictivo SIEMPRE tiene trabajo (el call siempre tiene que
trabajar). Desde 05/11/2026 va en una tarea por etapa principal, en el orden Venta → Sin contacto →
Perdidos → Localización, hasta 3.000 entre todas; si la principal no llega a 1.500 se completa con la
etapa anterior del flujo (_tareas_pred). Recaudo y Recuperación nunca se combinan con otras etapas.
Los nombres que se ven están en ETAPAS (p. ej. venta = «Contactados sin acuerdo»).
Además, sin predictivo: calentar (SMS), Perdidos y Localización por audio (campañas de hasta
10.000; ~9,7 % de positivos alimentan el predictivo) y Recaudo por SMS (20.000–30.000).
Tamaños validados con las campañas de 2026 (ver .claude/agents/estratega.md).

Orden dentro de cada etapa (lo que rindió en 2026, ver el análisis de tipologías):
  venta        recién localizado/recontactado (inició el mes NO_LOCALIZADO o PERDIDO) →
               Otras prioridades → positivo del mes → resto; luego contacto más reciente.
  sin_contacto voluntad de pago → contacto más reciente (M-1 primero).
  perdidos     perdido más reciente (7–9 meses primero) → intensidad del teléfono 1.
  localizacion saldo > 4 M y 3 o más productos primero → saldo.
  recuperacion caída más reciente.  recaudo: contacto más reciente.

Franjas (jcdelgadillo 26/10/2026): cada grupo tiene predictivo de la MAÑANA (se aprueba el día
anterior) y de la TARDE. La tarde de mañana sale como plan (no se aprueba); el mismo día, desde
las 11:30, se arma con lo que pasó en la mañana: positivos de audio de hoy sin contacto hoy →
clientes del predictivo de la mañana (tareas aprobadas aquí) sin contacto hoy → sigue la fila.
Los positivos de SMS llegan al día siguiente y el robot está apagado, así que no entran.

Teléfono a marcar (se elige por tarea al aprobar): recomendado (último contacto efectivo → 1 →
2 → 3 → 4 → 5 → observación), primer celular, último contacto, el escrito en la observación de
una gestión o Teléfono 1–5. SMS solo celulares. Teléfono 1–3 y prioridad 4–5 vienen del
intradía; el último contacto (ges_ubicacionContactoName de la última gestión CLIENTE CONTACTADO,
sin web) y el de la observación (último 3XXXXXXXXX / 60XXXXXXXX escrito en ges_observacion) de
MySql.qnt_GestionOportunidad de los últimos 24 meses. Del texto de la observación solo se toma
el número; el texto nunca se muestra. Válido = 10 dígitos, celular 3… o fijo 60….

Sin Flask ni base local: el cliente de BigQuery llega como parámetro.
"""

import hashlib
import io
import json
import logging
import re
import time as reloj   # «time» ya es datetime.time en este módulo
from datetime import date, time, timedelta

import pandas as pd
from google.cloud import bigquery

import contacto as ct
from filtro_cartera import sql_no_fallecido
import dashboard_marcador as dm
import horario_contacto as hc
import informe_marcador as im
import positivos_sms as ps
import telefonos_estado as te

P = "capable-arbor-209819"
TZ = "America/Bogota"
TABLA_INTRADIA = f"{P}.Campanas.Campanas_intradia"
# Última versión de cada acuerdo, ya elegida (acuerdos_ultima.py, issue #88): antes cada
# consulta leía las 48 M versiones de SalesForce.Acuerdo_Pago__c (6–7 GB).
TABLA_ACUERDOS = f"{P}.Temporal.Omnic_Acuerdos_Ultima"
TABLA_PAGOS = f"{P}.SalesForce.Registro_Pago__c"
TABLA_MARCADOR = f"{P}.SalesForce.Campanas_Marcador"
TABLA_ROBOT = f"{P}.Operacion_Analitica.Embudos_Robot_Advanced"
TABLA_GESTIONES = f"{P}.MySql.qnt_GestionOportunidad"
TABLA_TEL_ESTADO = te.tabla_lectura()

ETAPAS = {  # id → nombre que se ve (orden del recorrido). Nombres claros desde 05/11/2026 (jcdelgadillo:
    # «si alguien no estuvo en la creación de Omnic no va a entender»); los ids no cambian.
    "localizacion": "Nunca contactados", "perdidos": "Sin contacto hace más de 6 meses",
    "sin_contacto": "Localizados sin contacto este mes", "venta": "Contactados sin acuerdo",
    "recaudo": "Acuerdo vigente sin pago", "recuperacion": "Acuerdo caído",
}
# Quiénes son (se muestra en la página y en la descripción de cada tarea).
ETAPA_DETALLE = {
    "localizacion": "nunca hemos hablado con ellos (no localizados)",
    "perdidos": "los contactamos alguna vez, pero el último contacto fue hace más de 6 meses",
    "sin_contacto": "los contactamos en los últimos 6 meses, pero este mes todavía no",
    "venta": "contacto efectivo este mes (sin página web, Facebook ni Instagram) o respondieron a un SMS, IVR o robot "
             "este mes, y no tienen acuerdo ni pago este mes",
    "recaudo": "tienen un acuerdo vigente, pendiente de aprobación o generado y no han pagado este mes",
    "recuperacion": "su último acuerdo se anuló por no pagar (anulado por vencimiento)",
}
NOMBRE_CALENTAR = "Contactados que no quieren pagar"
DETALLE_CALENTAR = "contactados este mes que dijeron Renuente o No interesado: solo SMS o audio, nunca predictivo"
# Nombres que se guardaron en la columna Etapa de Omnic_Ciclo_Clientes hasta el 05/11/2026: las lecturas
# de esa columna aceptan los dos (ETAPA_DE_NOMBRE, nombres_etapa).
ETAPAS_ANTES = {"localizacion": "Localización", "perdidos": "Perdidos", "sin_contacto": "Sin contacto",
                "venta": "Venta", "recaudo": "Recaudo", "recuperacion": "Recuperación"}
ETAPA_DE_NOMBRE = {**{v: k for k, v in ETAPAS_ANTES.items()}, **{v: k for k, v in ETAPAS.items()}}


def nombres_etapa(*ids) -> list:
    """Nombres guardados (nuevo y anterior) de esas etapas, para filtrar la columna Etapa en SQL."""
    return [n for e in ids for n in (ETAPAS[e], ETAPAS_ANTES[e])]


# Predictivo del grupo (jcdelgadillo 05/11/2026): cada tarea tiene UNA etapa principal («si la estrategia
# es contacto mandamos únicamente los que entran en contacto»); si la principal no llega a PRED_MIN se
# completa con la etapa anterior del flujo de QNT (una tarea alimenta la otra: si no llego a 1.500 en
# venta es porque me falta contacto). Orden = del final del flujo hacia atrás: Venta ← Localizado sin
# contacto ← Perdido (re contacto) ← No localizado (localización). Ver _tareas_pred. Recaudo y
# Recuperación nunca entran aquí: son clientes con contacto y acuerdo, y llamarlos junto con otros
# puede ser contraproducente.
ORDEN_PRED = ("venta", "sin_contacto", "perdidos", "localizacion")
SOLAS = ("recaudo", "recuperacion")   # etapas que nunca se combinan con otras en una tarea
# Etapas donde el modelo de contacto (modelo_contacto.py, primer contacto del mes) escoge quién entra
# a la base: su cliente aún no contestó en el mes. Venta, Recaudo y Recuperación siguen con su orden
# (buscan el acuerdo o el pago, no el primer contacto).
ETAPAS_MODELO = ("sin_contacto", "perdidos", "localizacion")
# En esas etapas cada cliente cae todo el mes en un grupo fijo (por su Contacto__c y el mes):
#   control  → se escoge con la regla de siempre, sin modelo: mide cuánto suma el modelo de verdad;
#   explora  → se escoge al azar: el modelo aprende de clientes que casi no se marcan;
#   modelo   → el resto, escogido por el modelo.
# La base se arma con cada grupo en su proporción y repartidos parejo (jcdelgadillo 04/11/2026).
CONTROL_PCT = 10
EXPLORA_PCT = 5    # al azar cuesta: con 10 % se perdería ~9 % de lo esperado en estas etapas, con 5 % ~5 %
# Operadores a los que el modelo de contacto no aplica (jcdelgadillo 04/11/2026: «Moracero no aplica en
# el modelo»): no se entrenan ni se puntúan, sus bases se arman con la regla de siempre (sin grupos
# control/explora) y quedan fuera del reparto por valor (su predictivo sigue en 3.000).
FUERA_MODELO = ("MORACERO",)   # prefijos de Operado_Por__c


def fuera_modelo(operador) -> bool:
    return str(operador or "").strip().upper().startswith(FUERA_MODELO)


def sql_fuera_modelo(col: str) -> str:
    u = f"UPPER(TRIM(IFNULL({col}, '')))"
    return "(" + " OR ".join(f"STARTS_WITH({u}, '{p}')" for p in FUERA_MODELO) + ")"


def _cubeta_sql(cli: str, dia: str) -> str:
    """0–99 fijo por cliente y mes (= _cubeta)."""
    return (f"MOD(CAST(CONCAT('0x', SUBSTR(TO_HEX(MD5(CONCAT({cli}, '|', FORMAT_DATE('%Y-%m', {dia})))), 1, 8)) AS INT64), 100)")


def _cubeta(cli: str, dia: date) -> int:
    return int(hashlib.md5(f"{cli}|{dia:%Y-%m}".encode()).hexdigest()[:8], 16) % 100


def grupo_modelo(cli: str, dia: date) -> str:
    """control | explora | modelo del cliente en el mes de dia (ver CONTROL_PCT)."""
    c = _cubeta(str(cli or "").strip(), dia)
    return "control" if c < CONTROL_PCT else "explora" if c < CONTROL_PCT + EXPLORA_PCT else "modelo"


def sql_grupo_modelo(cli: str, dia: str) -> str:
    """El mismo grupo_modelo en SQL."""
    c = _cubeta_sql(cli, dia)
    return f"CASE WHEN {c} < {CONTROL_PCT} THEN 'control' WHEN {c} < {CONTROL_PCT + EXPLORA_PCT} THEN 'explora' ELSE 'modelo' END"
GRUPOS = ("DIGITAL", "RBK", "MANTENIMIENTO", "JURIDICO", "RECAUDO")  # los externos van por operador

# Tamaños (aprobados 26/10/2026 con las campañas de 2026). Desde 04/11/2026 (jcdelgadillo) cada base
# predictiva se llena por prioridad hasta 3.000 (ideal = máximo) y lo que sobra se carga después
# (tarde o relleno del agente); con menos de 1.500 no se propone. Vale para el Ciclo y para el agente.
PRED_MIN, PRED_IDEAL, PRED_MAX = 1500, 3000, 3000
# Reparto por valor (jcdelgadillo 04/11/2026): con el modelo de contacto encendido, el predictivo de la
# mañana de cada operación ya no es de 3.000 fijo. Se reparten los mismos cupos (3.000 × operaciones)
# según lo que rinde su último cliente (puntaje del modelo): entre CUPO_MIN y CUPO_MAX, y nunca más de
# lo que esa operación marca en un día normal (sus asesores). Ver cupos_por_valor.
CUPO_MIN, CUPO_MAX = 1500, 4000
SMS_MAX = 30000
AUDIO_CAMPANA = 10000
AUDIO_PROPUESTA = 30000      # audio propuesto por grupo y etapa (3 campañas de 10.000)
TASA_POSITIVOS_AUDIO = 0.097
MIN_AUDIO_VENTA = 1000       # lo que el predictivo AM no alcanza: con menos no se propone audio
MIN_AUDIO_ETAPA = {"recuperacion": 100}   # Recuperación va por todos los canales aunque sean pocos
MIN_LOC_FINAL = 300          # predictivo final de Localización: con menos no se propone
DOBLE_VIA_CAMPANA = 1500     # IVR doble vía: hasta 1.500 por campaña (máximo 2.000)
DOBLE_VIA_MAX = 2000         # Cargar: una tarea de doble vía hasta este tope sale en UNA campaña (un botón; bcrodriguez 21/12/2026)

# Reglas del journey (jcdelgadillo 28/10/2026): qué canal recibe cada etapa. El predictivo del grupo
# siempre se llena en ORDEN_PRED; lo demás sale de aquí. El SMS no es una llamada: puede ir a
# clientes que ese día ya tienen una tarea de llamada. Las llamadas (predictivo, audio, doble vía)
# nunca se cruzan: un cliente recibe una sola el mismo día.
CANALES = ("Predictivo", "Audio", "Doble vía", "SMS")
JOURNEY = {
    "venta": {"Predictivo": "AM y PM, primero que todo (su propia tarea)", "Audio": "lo que el predictivo no alcanza",
              "SMS": "solo los que no quieren pagar (Renuente / No interesado, nunca predictivo)"},
    "sin_contacto": {"Predictivo": "su propia tarea, con el cupo que dejan los contactados sin acuerdo",
                     "Audio": "lo que el predictivo no alcanza", "SMS": "toda la etapa"},
    "perdidos": {"Predictivo": "su propia tarea si queda cupo en el predictivo", "Audio": "hasta 30.000 al día", "SMS": "toda la etapa"},
    "localizacion": {"Predictivo": "final: clientes con un teléfono que contestó, a ese teléfono (y su propia tarea si queda cupo)",
                     "Audio": "IVR mudo de barrido: un teléfono por registro, el siguiente sin probar de la familia"},
    "recaudo": {"Predictivo": "tarea aparte si hay 1.500 o más, nunca junto con otras etapas",
                "Doble vía": "recordatorio de cuota; marca 1 → asesor de la operación", "SMS": "toda la etapa"},
    "recuperacion": {"Predictivo": "tarea aparte si hay 1.500 o más, nunca junto con otras etapas",
                     "Audio": "lo que el predictivo no alcanza", "SMS": "toda la etapa"},
}
NO_VA = {   # lo que se decidió que NO va, con el motivo (se muestra en la página)
    "venta": {"Doble vía": "va al predictivo"},
    "localizacion": {"SMS": "por definir", "Doble vía": "por definir"},
    "sin_contacto": {"Doble vía": "por definir"}, "perdidos": {"Doble vía": "por definir"},
    "recaudo": {"Audio": "el recordatorio es doble vía"}, "recuperacion": {"Doble vía": "por definir"},
}
DIAS_TAREA_ABIERTA = 7       # días que una tarea queda en medición. Ya no bloquea clientes: solo el día de
                             # su envío; quien contestó sin acuerdo vuelve al día siguiente (27/10/2026)

AJUSTES_DEFECTO = {"meta_venta": 7.0, "calentar_impactos": 3, "calentar_dias": 15, "capacidad_pred": 1,
                   "capacidad_tarde": 1, "prueba_pct": 30, "pruebas_por_tarea": 2}
HORA_TARDE, FIN_TARDE = time(11, 30), time(17, 0)   # ventana para armar la tarde del mismo día
MESES_GESTIONES = 24

BLOQUES = {"pos_manana": "Positivos de la mañana", "nc_manana": "No contactados de la mañana"}
TELEFONOS = {  # opción → nombre (Teléfono a marcar)
    "recomendado": "Recomendado (historia: contacto → contestó → buzón → sin probar, rotando; luego último contacto → 1 → 5 → observación)",
    "historia": "Solo el mejor según la historia del teléfono",
    "barrido": "Barrido: el siguiente teléfono sin probar de la familia (luego buzón, no contesta)",
    "contesto": "El teléfono que contestó (IVR o predictivo), el más reciente",
    "celular": "Primer celular (mismo orden)",
    "ultimo": "Último contacto efectivo",
    "obs": "Escrito en la observación de una gestión",
    "t1": "Teléfono 1", "t2": "Teléfono 2", "t3": "Teléfono 3",
    "t4": "Teléfono 4 (prioridad 4)", "t5": "Teléfono 5 (prioridad 5)",
}
# h1–h3 = los 3 mejores según la historia de cada teléfono (telefonos_estado, jcdelgadillo 28/10/2026):
# primero los que tuvieron contacto con el titular (todos, sin vencimiento: son los más importantes)
# del contacto más reciente al más viejo, luego tercero, contestó, buzón, sin probar y no contesta;
# dentro de cada uno, el que no se marcó ayer va primero, así una tarea diaria rota entre ellos.
# Desconectados, equivocados y lista negra no se usan, ni en h ni en los del intradía.
# lc = el que contestó (contesta / tercero) más reciente; bar = el siguiente del barrido de Localización.
ORDEN_TEL = ("h1", "uc", "t1", "t2", "t3", "t4", "t5", "obs", "h2", "h3", "lc", "bar")
COL_TEL = {"historia": "h1", "contesto": "lc", "barrido": "bar", "ultimo": "uc", "obs": "obs", "t1": "t1", "t2": "t2", "t3": "t3", "t4": "t4", "t5": "t5"}
ORIGEN_TEL = {"lc": "Contestó (historia)", "bar": "Barrido (sin probar)", "h1": "Historia del teléfono", "h2": "Historia (2.º)", "h3": "Historia (3.º)", "uc": "Último contacto",
              "obs": "Observación", "t1": "Teléfono 1", "t2": "Teléfono 2", "t3": "Teléfono 3", "t4": "Teléfono 4",
              "t5": "Teléfono 5"}
WEB = ("PAGINA WEB", "FACEBOOK", "INSTAGRAM")
ESTADOS_ACTIVO = ("VIGENTE", "PENDIENTE APROBACION", "GENERADO")

# Orden en que entran los clientes de cada tarea, en palabras (va en la descripción de la tarea).
_ORDEN_VENTA = ("primero los que empezaron el mes sin localizar o perdidos y ya contestaron, luego los de "
                "«Otras prioridades», luego los que respondieron a SMS, IVR o robot, luego el contacto más reciente")
_ORDEN_SIN_CONTACTO = "primero los que dijeron tener voluntad de pago, luego los contactados el mes pasado, luego los anteriores"
_ORDEN_PERDIDOS = "primero los que se perdieron hace poco (último contacto hace 7 a 9 meses), luego por intensidad del teléfono 1"
ESTRATEGIA = {
    "venta": _ORDEN_VENTA,
    "calentar": "solo SMS para calentar, hasta acumular impactos; nunca predictivo",
    "sin_contacto": _ORDEN_SIN_CONTACTO,
    "perdidos": _ORDEN_PERDIDOS,
    "localizacion": ("IVR mudo de barrido: a cada cliente se le marca el siguiente teléfono que no se ha probado "
                     "(primero saldo mayor a 4 millones)"),
    "localizacion_final": "un teléfono suyo ya contestó (IVR o predictivo): se marca a ese teléfono, el más reciente primero",
    "recuperacion": "los acuerdos caídos más recientes primero",
    "recaudo": "seguimiento del acuerdo: cuota del mes",
    "venta_audio": "los que el predictivo no alcanza, en el mismo orden: " + _ORDEN_VENTA,
    "sin_contacto_audio": "los que el predictivo no alcanza: " + _ORDEN_SIN_CONTACTO,
    "sin_contacto_sms": _ORDEN_SIN_CONTACTO,
    "perdidos_sms": _ORDEN_PERDIDOS,
    "recaudo_doble": "recordatorio de cuota: si marca 1 pasa al asesor de la operación",
    "recaudo_pred": "acuerdo activo sin pago este mes: el contacto más reciente primero",
    "recuperacion_audio": "los acuerdos caídos que el predictivo no alcanza",
    "recuperacion_sms": "los acuerdos caídos más recientes primero",
    "pos_manana": "escucharon o marcaron 1 en un audio de hoy y todavía no hablan con un asesor",
    "nc_manana": "estaban en el predictivo de la mañana y no contestaron: otra hora (y otro teléfono si tiene)",
}


def _lista(valores) -> str:
    return ", ".join("'" + str(v).replace("'", "\\'") + "'" for v in valores)


def _sql_grupo(col: str) -> str:
    """informe_marcador.operacion en SQL."""
    u = f"UPPER(TRIM(IFNULL({col}, '')))"
    return f"""CASE
      WHEN STARTS_WITH({u}, 'DIGITAL') THEN 'DIGITAL'
      WHEN {u} IN ({_lista(sorted(im.SATELITES))}) THEN 'SATELITES'
      WHEN STRPOS({u}, 'MANT') > 0 THEN 'MANTENIMIENTO'
      WHEN STARTS_WITH({u}, 'QNT_RBK') THEN 'RBK'
      WHEN {u} IN ({_lista(sorted(im.JURIDICO))}) THEN 'JURIDICO'
      WHEN {u} = 'QNT_RECAUDO' THEN 'RECAUDO'
      ELSE 'OTROS' END"""


def fecha_envio(hoy: date) -> date:
    """Mañana; nunca domingo ni festivo."""
    d = hoy + timedelta(days=1)
    while d.weekday() == 6 or hc.es_festivo(d):
        d += timedelta(days=1)
    return d


def _tel(col: str) -> str:
    """Teléfono normalizado (últimos 10 dígitos) o NULL si no es celular 3… ni fijo 60…."""
    x = f"RIGHT(REGEXP_REPLACE(IFNULL({col}, ''), r'\\D', ''), 10)"
    return f"IF(REGEXP_CONTAINS({x}, r'^(3\\d{{9}}|60\\d{{8}})$'), {x}, NULL)"


def _sql_base(tel_cte: str = "") -> str:
    """CTE 'base': un renglón por cliente con grupo, archivo, etapa, calentar, su puesto (k1, k2)
    dentro de archivo × etapa × calentar, sus teléfonos (uc, t1–t5, obs; telefono = el primero,
    cel = el primer celular) y si fue positivo de audio hoy o contactado hoy. Parámetros: @ini
    (primer día del mes), @hoy y los de positivos_sms._params; @tipos_ivr, @positivos_ivr.
    tel_cte = te.sql_cte_cliente(client, hoy) (la tabla por cliente ya hecha, ~0,1 GB en vez de
    ~1 GB); vacío = la cuenta en vivo, que da lo mismo."""
    tel_cte = tel_cte or te.sql_por_cliente(TABLA_TEL_ESTADO, "@hoy")
    grupo = _sql_grupo("i.Operado_Por__c")
    # solo los que se pueden marcar: de su familia o con contacto del titular, sin desconectados/equivocados/
    # lista negra/de otro cliente (jcdelgadillo 10/11/2026: nunca un número fuera de la familia sin contacto)
    bueno = lambda x: f"IF({x} IN UNNEST(IFNULL(tcli.buenos, [])), {x}, NULL)"
    tels = ", ".join(ORDEN_TEL)
    cel = "COALESCE(" + ", ".join(f"IF(STARTS_WITH({t}, '3'), {t}, NULL)" for t in ORDEN_TEL) + ")"
    sms = ps._sql_positivos(TABLA_INTRADIA)
    return f"""
WITH i AS (
  SELECT * FROM `{TABLA_INTRADIA}`
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
),
acu AS (
  SELECT Contacto__c, UPPER(IFNULL(Estado__c, '')) AS est, DATE(Fecha_Acuerdo_de_Pago__c) AS f, CreatedDate
  FROM `{TABLA_ACUERDOS}`
  WHERE NOT IFNULL(IsDeleted, FALSE)
),
acu_mes AS (SELECT DISTINCT Contacto__c FROM acu WHERE NOT STARTS_WITH(est, 'ANULADO') AND f >= @ini),
ult_acu AS (
  SELECT Contacto__c, est, f FROM acu WHERE est != 'CANCELACION TDC'
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY f DESC, CreatedDate DESC) = 1
),
pag_mes AS (
  SELECT DISTINCT Contacto__c FROM (
    SELECT Contacto__c, Estado__c, Fecha_Pago__c, Valor_Pago__c, IsDeleted FROM `{TABLA_PAGOS}`
    QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC, SystemModstamp DESC) = 1)
  WHERE IFNULL(Estado__c, '') != 'ANULADO' AND NOT IFNULL(IsDeleted, FALSE) AND Valor_Pago__c > 0
    AND SAFE_CAST(SUBSTR(Fecha_Pago__c, 1, 10) AS DATE) >= @ini
),
pos AS (
  SELECT DISTINCT TRIM(Info1) AS cli FROM `{TABLA_MARCADOR}`
  WHERE Fecha >= @ini AND Tipo IN UNNEST(@tipos_ivr) AND resultado IN UNNEST(@positivos_ivr) AND IFNULL(TRIM(Info1), '') != ''
  UNION DISTINCT
  SELECT DISTINCT Contacto__c FROM `{TABLA_ROBOT}`
  WHERE Fecha_dia >= CAST(@ini AS STRING) AND COD_ACT = '102' AND IFNULL(Contacto__c, '') != ''
  UNION DISTINCT
  SELECT DISTINCT Contacto__c FROM ({sms})
),
pos_hoy AS (
  SELECT DISTINCT TRIM(Info1) AS cli FROM `{TABLA_MARCADOR}`
  WHERE Fecha = @hoy AND Tipo IN UNNEST(@tipos_ivr) AND resultado IN UNNEST(@positivos_ivr) AND IFNULL(TRIM(Info1), '') != ''
),
g AS (
  SELECT ID_ContactoSalesforce AS cli, ges_fechaGestion AS f,
    (UPPER(IFNULL(ges_estadoContacto, '')) = 'CLIENTE CONTACTADO' AND UPPER(IFNULL(ges_canal, '')) NOT IN ({_lista(WEB)})) AS efectivo,
    {_tel('ges_ubicacionContactoName')} AS tel,
    REGEXP_EXTRACT(REGEXP_REPLACE(IFNULL(ges_observacion, ''), r'[ .()-]', ''), r'(?:^|\\D)(3\\d{{9}}|60\\d{{8}})(?:\\D|$)') AS tobs
  FROM `{TABLA_GESTIONES}`
  WHERE ges_fechaGestion >= DATETIME(DATE_SUB(@ini, INTERVAL {MESES_GESTIONES} MONTH)) AND IFNULL(ID_ContactoSalesforce, '') != ''
),
uc AS (SELECT cli, tel FROM g WHERE efectivo AND tel IS NOT NULL QUALIFY ROW_NUMBER() OVER (PARTITION BY cli ORDER BY f DESC) = 1),
ob AS (SELECT cli, tobs FROM g WHERE tobs IS NOT NULL QUALIFY ROW_NUMBER() OVER (PARTITION BY cli ORDER BY f DESC) = 1),
-- el de la observación no se marca si es de OTRO cliente (en su familia o con contacto de ese titular) y no
-- de este (jcdelgadillo 09/11/2026: nunca el teléfono de un cliente para llamar a otro; = estado «ajeno»)
obx AS (
  SELECT ob.cli FROM ob JOIN `{TABLA_TEL_ESTADO}` t ON t.telefono = ob.tobs
  GROUP BY ob.cli
  HAVING LOGICAL_OR(t.Contacto__c != ob.cli AND (t.en_familia OR IFNULL(t.contacto, 0) > 0))
     AND NOT LOGICAL_OR(t.Contacto__c = ob.cli AND (t.en_familia OR IFNULL(t.contacto, 0) > 0))
),
-- contacto de hoy desde las gestiones (~5 min de atraso): el intradía se actualiza horas después
gh AS (SELECT DISTINCT cli FROM g WHERE efectivo AND DATE(f) = @hoy),
-- historia de cada teléfono (telefonos_estado): los 3 mejores, los que no se marcan y, para el journey
-- de Localización, el siguiente del barrido y el que contestó más reciente (predictivo final). Una
-- fila por cliente: Omnic_Telefonos_Cliente si ya está hecha para hoy, si no la misma cuenta en vivo.
tcli AS ({tel_cte}),
c AS (
  SELECT i.Contacto__c AS cli, i.Operado_Por__c AS operador, {grupo} AS grupo,
    tcli.h1, tcli.h2, tcli.h3, tcli.lc, tcli.f_lc, tcli.bar, {bueno('uc.tel')} AS uc, {bueno(_tel('i.Telefono_1'))} AS t1, {bueno(_tel('i.Telefono_2'))} AS t2,
    {bueno(_tel('i.Telefono_3'))} AS t3, {bueno(_tel('i.Tel_Prioridad_4'))} AS t4, {bueno(_tel('i.Tel_Prioridad_5'))} AS t5,
    IF(obx.cli IS NOT NULL, NULL, {bueno('ob.tobs')}) AS obs,
    i.localizado_historico AS loc, i.Estado_Contacto_Inicio_Mes AS inicio_mes,
    IFNULL(CAST(i.Entidad_principal AS STRING), '') AS entidad, IFNULL(i.Nivel_p = 'P1', FALSE) AS p1,
    IFNULL(DATE(i.Fecha_ultima_gestion) < @ini, TRUE) AS sin_gest,
    i.Fecha_Ultimo_contacto AS fuc, IFNULL(i.Saldo_Capital_cliente, 0) AS saldo, IFNULL(i.Productos_cliente, 0) AS productos,
    IFNULL(i.intensidad_Telefono_1, 0) AS intensidad,
    UPPER(IFNULL(i.Resultado_Detalle__c_mejor_gestion_mes, '')) AS mejor_det,
    IFNULL(i.Explicacion__c_mejor_gestion_mes, '') AS mejor_expl,
    UPPER(IFNULL(i.Resultado_Detalle__c_ultima_gestion, '')) AS ult_det,
    UPPER(IFNULL(i.Estado_Acuerdo_Pago_1, '')) AS est1, ua.est AS ult_est, ua.f AS ult_f,
    (DATE(i.Fecha_Ultimo_contacto, '{TZ}') >= @ini AND UPPER(IFNULL(i.Canal_Ult_Contacto, '')) NOT IN ({_lista(WEB)})) AS contacto_mes,
    (IFNULL(i.Recaudo_Mes_Actual, 0) > 0 OR pm.Contacto__c IS NOT NULL) AS pago_mes,
    (am.Contacto__c IS NOT NULL OR SAFE_CAST(SUBSTR(i.Fecha_Acuerdo_de_Pago__c_1, 1, 10) AS DATE) >= @ini) AS acuerdo_mes,
    (gh.cli IS NOT NULL OR IFNULL(DATE(i.Fecha_Ultimo_contacto, '{TZ}') = @hoy
      AND UPPER(IFNULL(i.Canal_Ult_Contacto, '')) NOT IN ({_lista(WEB)}), FALSE)) AS contacto_hoy,
    p.cli IS NOT NULL AS positivo, ph.cli IS NOT NULL AS pos_hoy
  FROM i
  LEFT JOIN ult_acu ua ON ua.Contacto__c = i.Contacto__c
  LEFT JOIN acu_mes am ON am.Contacto__c = i.Contacto__c
  LEFT JOIN pag_mes pm ON pm.Contacto__c = i.Contacto__c
  LEFT JOIN pos p ON p.cli = i.Contacto__c
  LEFT JOIN pos_hoy ph ON ph.cli = i.Contacto__c
  LEFT JOIN uc ON uc.cli = i.Contacto__c
  LEFT JOIN ob ON ob.cli = i.Contacto__c
  LEFT JOIN obx ON obx.cli = i.Contacto__c
  LEFT JOIN gh ON gh.cli = i.Contacto__c
  LEFT JOIN tcli ON tcli.cli = i.Contacto__c
  WHERE {ct.sql_permitido('i.Operado_Por__c')} AND UPPER(IFNULL(i.Operado_Por__c, '')) != 'PAZ_SALVO'
    AND IFNULL(i.Altura_mora, 0) != -99 AND {sql_no_fallecido('i.Contacto__c')}
),
e AS (
  SELECT *,
    CASE
      WHEN est1 = 'PAGADO PTE PYS' OR ult_est = 'PAGADO PTE PYS' THEN NULL
      WHEN est1 IN ({_lista(ESTADOS_ACTIVO)}) THEN IF(pago_mes, NULL, 'recaudo')
      WHEN pago_mes OR acuerdo_mes THEN NULL
      WHEN ult_est = 'ANULADO_VENCIMIENTO' THEN 'recuperacion'
      WHEN contacto_mes OR positivo THEN 'venta'
      WHEN loc = 'LOCALIZADO' THEN 'sin_contacto'
      WHEN loc = 'PERDIDO' THEN 'perdidos'
      WHEN loc = 'NO_LOCALIZADO' THEN 'localizacion'
    END AS etapa
  FROM c
),
base AS (
  SELECT cli, operador, grupo, IF(grupo = 'SATELITES', UPPER(TRIM(operador)), grupo) AS archivo, etapa, {tels},
    COALESCE({tels}) AS telefono, {cel} AS cel, contacto_hoy, pos_hoy,
    -- lo que mira el banco de Nueva tarea (BANCO)
    entidad, (contacto_mes AND inicio_mes IN ('NO_LOCALIZADO', 'PERDIDO')) AS f_recien,
    STARTS_WITH(mejor_expl, 'Otras Prioridades') AS f_otras, positivo AS f_pos,
    (mejor_det LIKE '%VOLUNTAD DE PAGO%' OR ult_det LIKE '%VOLUNTAD DE PAGO%') AS f_vol, p1 AS f_p1,
    IF(fuc IS NULL, -1, LEAST(13, GREATEST(0, DATE_DIFF(@ini, DATE_TRUNC(DATE(fuc, '{TZ}'), MONTH), MONTH)))) AS mc,
    sin_gest AS f_sing, (saldo > 4000000 AND productos >= 3) AS f_alto,
    IFNULL(ult_f >= DATE_SUB(@ini, INTERVAL 2 MONTH), FALSE) AS f_caido,
    lc IS NOT NULL AS f_contesto, f_lc,
    -- Filtro propio y Base propia (Excel) los excluyen siempre, también en Recaudo
    IFNULL(acuerdo_mes, FALSE) AS f_acu_mes, IFNULL(pago_mes, FALSE) AS f_pago_mes,
    (etapa = 'venta' AND (mejor_det LIKE '%RENUENTE%' OR ult_det LIKE '%RENUENTE%'
       OR LOWER(mejor_expl) = 'no interesado')) AS calentar,
    CASE etapa
      WHEN 'venta' THEN CASE WHEN contacto_mes AND inicio_mes IN ('NO_LOCALIZADO', 'PERDIDO') THEN 0
                             WHEN STARTS_WITH(mejor_expl, 'Otras Prioridades') THEN 1 WHEN positivo THEN 2 ELSE 3 END
      WHEN 'sin_contacto' THEN IF(mejor_det LIKE '%VOLUNTAD DE PAGO%' OR ult_det LIKE '%VOLUNTAD DE PAGO%', 0, 1)
      WHEN 'localizacion' THEN IF(saldo > 4000000 AND productos >= 3, 0, IF(saldo > 4000000, 1, 2))
      ELSE 0 END AS k1,
    CASE etapa
      WHEN 'localizacion' THEN -saldo
      WHEN 'recuperacion' THEN -UNIX_DATE(ult_f)
      WHEN 'perdidos' THEN -IFNULL(UNIX_SECONDS(fuc), 0) - intensidad
      ELSE -IFNULL(UNIX_SECONDS(fuc), 0) END AS k2
  FROM e
  WHERE etapa IS NOT NULL AND COALESCE({tels}) IS NOT NULL AND grupo != 'OTROS'
)"""


# Si la vista inbound_qnt falla (lee MySQL en vivo; 07/12/2026 MySQL rechazó la clave de root) Ciclo sigue
# sin el positivo «llamó a la línea» de los SMS en vez de caerse entero, y la vuelve a probar a los 10 min.
_INBOUND_CAIDO = {"hasta": 0.0}
AVISO_SIN_INBOUND = ("La vista de llamadas inbound (QNT_Comercial.inbound_qnt) no responde: el Ciclo se armó sin el "
                     "positivo «llamó a la línea después de un SMS». Lo demás está completo.")


def inbound_caido() -> bool:
    return reloj.time() < _INBOUND_CAIDO["hasta"]


def _correr(client, sql: str, params: list):
    """Resultado de una consulta armada con _sql_base. Si falla la vista inbound_qnt la repite sin ella."""
    if not inbound_caido():
        try:
            return client.query(sql, job_config=bigquery.QueryJobConfig(query_parameters=params)).result()
        except Exception as e:
            if not ps.falla_inbound(e):
                raise
            _INBOUND_CAIDO["hasta"] = reloj.time() + 600
            logging.getLogger(__name__).warning("Ciclo: la vista inbound_qnt falla, sigo sin el positivo "
                                                "inbound de SMS: %s", str(e)[:300])
    return client.query(ps.sin_inbound(sql), job_config=bigquery.QueryJobConfig(query_parameters=params)).result()


def _params(hoy: date) -> list:
    ini = hoy.replace(day=1)
    return [bigquery.ScalarQueryParameter("ini", "DATE", ini), bigquery.ScalarQueryParameter("hoy", "DATE", hoy),
            bigquery.ArrayQueryParameter("tipos_ivr", "STRING", dm.TIPOS_IVR),
            bigquery.ArrayQueryParameter("positivos_ivr", "STRING", dm.RESULTADOS_POSITIVO_IVR),
            *ps._params(ini, hoy)]


def _sql_abiertos(abiertos_sql: str) -> str:
    """CTEs (tras las de _sql_base) que terminan en 'abiertos' (cli, pm_hoy, hasta): ver
    ciclo_bq.sql_abiertos. Sin tareas = vacía."""
    return abiertos_sql or ("abiertos AS (SELECT * FROM UNNEST("
                            "ARRAY<STRUCT<cli STRING, pm_hoy BOOL, hasta DATE>>[]))")


def conteos(client, hoy: date, abiertos_sql: str = "") -> list:
    """[{archivo, grupo, etapa, calentar, pos_manana, n, libre_hoy, libre_envio, n_cel, n_uc, n_t1…n_t5,
    n_obs}] de hoy. pos_manana = positivo de audio hoy y sin contacto hoy (alimenta la tarde);
    libre_hoy / libre_envio = los que no están bloqueados por una tarea (ver ciclo_bq.sql_abiertos)
    para la tarde de hoy / para el día de envío."""
    tels = ", ".join(f"COUNT({t}) AS n_{t}" for t in ORDEN_TEL)
    sql = _sql_base(te.sql_cte_cliente(client, hoy)) + f""",
{_sql_abiertos(abiertos_sql)}
SELECT archivo, grupo, etapa, calentar, (pos_hoy AND NOT contacto_hoy) AS pos_manana, COUNT(*) AS n,
  COUNTIF(a.cli IS NULL OR a.hasta < @hoy) AS libre_hoy, COUNTIF(a.cli IS NULL OR a.hasta < @envio) AS libre_envio,
  COUNTIF((a.cli IS NULL OR a.hasta < @envio) AND b.lc IS NOT NULL) AS libre_lc,
  COUNT(cel) AS n_cel, {tels}
FROM base b LEFT JOIN abiertos a ON a.cli = b.cli GROUP BY 1, 2, 3, 4, 5"""
    params = _params(hoy) + [bigquery.ScalarQueryParameter("envio", "DATE", fecha_envio(hoy))]
    return [dict(f) for f in _correr(client, sql, params)]


def salen_hoy(client, hoy: date) -> set:
    """Clientes con contacto efectivo hoy (sin web) o acuerdo de hoy: no vuelven en la tarde. Lee
    también las gestiones (~5 min de atraso) y los acuerdos (~30 min): el intradía va horas atrás."""
    sql = f"""SELECT DISTINCT Contacto__c FROM `{TABLA_INTRADIA}`
WHERE (DATE(Fecha_Ultimo_contacto, '{TZ}') = @hoy AND UPPER(IFNULL(Canal_Ult_Contacto, '')) NOT IN ({_lista(WEB)}))
   OR SAFE_CAST(SUBSTR(Fecha_Acuerdo_de_Pago__c_1, 1, 10) AS DATE) = @hoy
UNION DISTINCT
SELECT DISTINCT ID_ContactoSalesforce FROM `{TABLA_GESTIONES}`
WHERE ges_fechaGestion >= DATETIME(@hoy) AND IFNULL(ID_ContactoSalesforce, '') != ''
  AND UPPER(IFNULL(ges_estadoContacto, '')) = 'CLIENTE CONTACTADO' AND UPPER(IFNULL(ges_canal, '')) NOT IN ({_lista(WEB)})
UNION DISTINCT
SELECT DISTINCT Contacto__c FROM `{TABLA_ACUERDOS}`
WHERE DATE(SAFE_CAST(CreatedDate AS TIMESTAMP), '{TZ}') = @hoy AND IFNULL(Contacto__c, '') != ''"""
    job = client.query(sql, job_config=bigquery.QueryJobConfig(
        query_parameters=[bigquery.ScalarQueryParameter("hoy", "DATE", hoy)]))
    return {f[0] for f in job.result()}


def ventana_tarde(ahora) -> bool:
    """¿Se puede armar ya la tarde de hoy? Día hábil (no domingo ni festivo), 11:30–17:00."""
    hoy = ahora.date()
    return hoy.weekday() != 6 and not hc.es_festivo(hoy) and HORA_TARDE <= ahora.time() < FIN_TARDE


# ─── Teléfono a marcar (sin BigQuery) ────────────────────────────────────────

def elegir_telefono(tels: dict, opcion: str, solo_cel: bool = False) -> tuple:
    """(teléfono, origen, [hasta 2 alternos]) de un cliente según la opción de TELEFONOS.
    tels = {uc, t1…t5, obs}; solo_cel (SMS) = solo celulares. Sin ese teléfono → (None, '', [])."""
    cel = solo_cel or opcion == "celular"
    cols = (COL_TEL[opcion],) if opcion in COL_TEL else ORDEN_TEL
    col = next((c for c in cols if tels.get(c) and (not cel or tels[c].startswith("3"))), None)
    if col is None:
        return None, "", []
    tel, alternos = tels[col], []
    for c in ORDEN_TEL:
        t = tels.get(c)
        if t and t != tel and t not in alternos and (not solo_cel or t.startswith("3")):
            alternos.append(t)
    return tel, ORIGEN_TEL[col], alternos[:2]


def _sql_tel_elegido() -> str:
    """El mismo criterio de elegir_telefono en SQL (b = base, p = pedido con tel y cel)."""
    casos = " ".join(f"WHEN '{o}' THEN b.{c}" for o, c in COL_TEL.items())
    return f"CASE p.tel {casos} WHEN 'celular' THEN b.cel ELSE IF(p.cel, b.cel, b.telefono) END"


# ─── Propuestas (sin BigQuery) ───────────────────────────────────────────────

DIAS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
NOMBRES = {**ETAPAS, **BLOQUES}


def _orden_archivo(a: str) -> tuple:
    return (GRUPOS.index(a) if a in GRUPOS else len(GRUPOS), a)


def _conteo(filas: list, col: str = "n", sin_pos: bool = False) -> tuple:
    """({(archivo, clave): clientes libres (columna col)}, {(archivo, clave): {n, cel, uc, t1…}},
    {(archivo, etapa): positivos de hoy}) con clave = etapa o 'calentar'. sin_pos = los positivos de hoy
    no se cuentan en su etapa (la tarde los toma en su propio bloque)."""
    n, tel, pos = {}, {}, {}
    for f in filas:
        clave = (f["archivo"], "calentar" if f["calentar"] else f["etapa"])
        k = int(f["n"])
        if not (sin_pos and f.get("pos_manana") and not f["calentar"] and f["etapa"] in ORDEN_PRED):
            libres = f.get(col)
            n[clave] = n.get(clave, 0) + int(k if libres is None else libres)
        d = tel.setdefault(clave, {})
        d["n"] = d.get("n", 0) + k
        for c in ("cel", *ORDEN_TEL):
            d[c] = d.get(c, 0) + int(f.get(f"n_{c}") or 0)
        if f.get("pos_manana") and not f["calentar"] and f["etapa"] in ORDEN_PRED:
            pos[(f["archivo"], f["etapa"])] = pos.get((f["archivo"], f["etapa"]), 0) + k
    return n, tel, pos


def _disponibles(tel: dict, archivo: str, toma: dict, canal: str) -> dict:
    """{opción de teléfono: clientes de la propuesta que lo tienen} (aprox.: proporción de la etapa)."""
    out = {}
    for opcion in TELEFONOS:
        col = "cel" if opcion == "celular" or (opcion == "recomendado" and canal == "SMS") else COL_TEL.get(opcion, "n")
        total = 0.0
        for e, t in toma.items():
            d = tel.get((archivo, e))
            total += t * d[col] / d["n"] if d and d["n"] and e not in BLOQUES else t
        out[opcion] = int(round(total))
    return out


def _tareas_pred(disp: dict, tope: int, bloques=()) -> list:
    """Predictivos de un grupo para una franja: [(toma, etapas)] en ORDEN_PRED, gastando de 'disp'
    hasta 'tope' clientes. disp = {etapa: n} y, si hay bloques (la tarde: positivos y no contactados
    de la mañana), {(bloque, etapa): n}, que entran antes que la fila de su etapa. Cada tarea arranca
    con una etapa principal; si al agotarla no llega a PRED_MIN se completa con la siguiente de
    ORDEN_PRED (la etapa anterior del flujo) hasta el tope. Una tarea nueva solo se abre si queda
    cupo para PRED_MIN; la primera va siempre (el call siempre tiene que trabajar)."""
    total_e = lambda e: disp.get(e, 0) + sum(disp.get((b, e), 0) for b in bloques)
    etapas = [e for e in ORDEN_PRED if total_e(e) > 0]
    tareas, queda, i = [], tope, 0
    while i < len(etapas) and queda > 0 and (not tareas or queda >= PRED_MIN):
        toma, suyas, n = {}, [], 0
        while i < len(etapas) and n < queda:
            e = etapas[i]
            suyas.append(e)
            for clave, k in [((b, e), b) for b in bloques] + [(e, e)]:
                t = min(disp.get(clave, 0), queda - n)
                if t > 0:
                    toma[k] = toma.get(k, 0) + t
                    disp[clave] -= t
                    n += t
            if total_e(e) <= 0:
                i += 1
            if n >= PRED_MIN:
                break   # la principal (o lo que ya se completó) llega al mínimo: la tarea va así
        if not n:
            break
        orden = [b for b in bloques if toma.get(b)] + suyas
        tareas.append(({k: toma.get(k, 0) for k in orden}, suyas))
        queda -= n
    return tareas


def _nota_completa(etapas: list) -> str:
    if len(etapas) < 2:
        return ""
    return (f"{ETAPAS[etapas[0]]} no llega a {nf_entero(PRED_MIN)}: se completa con "
            + ", ".join(ETAPAS[e].lower() for e in etapas[1:]) + " (la etapa anterior del flujo).")


def describir(p: dict) -> list:
    """Descripción de una tarea en palabras: [{n, nombre, quienes, orden}] por cada parte de la base
    (etapa o bloque de la mañana), con cuántos clientes van y de dónde vienen. Las tareas de
    Terminator traen la suya completa (descripcion_fija, guardada en pedido): va tal cual."""
    if p.get("descripcion_fija"):
        return p["descripcion_fija"]
    tipo = str(p.get("tipo") or "")
    toma = {k: int(v or 0) for k, v in (p.get("toma") or {}).items()}
    etapas = [e for e in (p.get("etapas") or []) if e]
    manual = tipo.startswith("manual")
    if not toma:   # Nueva tarea o una aprobada sin el detalle por etapa
        toma = {e: (int(p.get("registros") or 0) if len(etapas) == 1 else None) for e in etapas}
    calentar = tipo == "calentar" or p.get("estr") == "calentar" or bool(p.get("calentar"))         or partes_medida(tipo)[1] == CALENTAR_MEDIDA
    out = []
    for k, n in toma.items():
        if n == 0:
            continue
        if k in BLOQUES:
            nombre, quienes = BLOQUES[k], ""
        elif calentar and k == "venta":
            nombre, quienes = NOMBRE_CALENTAR, DETALLE_CALENTAR
        elif k == TODAS:
            nombre, quienes = NOMBRE_TODAS, "clientes de cualquier etapa sin acuerdo (no incluye acuerdo vigente ni caído)"
        else:
            nombre, quienes = ETAPAS.get(k, k), ETAPA_DETALLE.get(k, "")
        if manual:
            orden = p.get("estrategia") or ""
        elif k in BLOQUES or tipo.startswith(("pred", "tarde")):
            orden = ESTRATEGIA.get(k, "")
        else:
            orden = ESTRATEGIA.get(tipo, ESTRATEGIA.get(k, ""))
        out.append({"n": n, "nombre": nombre, "quienes": quienes, "orden": orden})
    for extra in p.get("extra_estr") or []:
        out.append({"n": None, "nombre": "", "quienes": "", "orden": extra})
    return out


def cupos_por_valor(curvas: dict, fijos: dict, disponibles: dict, capacidad: dict, total: int = None) -> dict:
    """{archivo: tamaño del predictivo de la mañana} repartiendo `total` cupos (por defecto PRED_IDEAL ×
    archivos) según lo que rinde el último cliente de cada base.
    curvas = {archivo: [(p, n)]}: n clientes libres de las etapas del modelo con puntaje ≈ p (modelo de
    contacto); fijos = {archivo: Venta + Recuperación}, que entran primero sin importar el puntaje;
    disponibles = {archivo: libres del predictivo}; capacidad = {archivo: clientes que marca en un día
    normal}. Cada base queda entre CUPO_MIN y min(CUPO_MAX, capacidad) (y nunca más de lo disponible):
    se busca el puntaje de corte c con el que fijos + clientes con p ≥ c, acotado así, suma `total`.
    Sin curva un archivo queda en PRED_IDEAL acotado igual (no compite)."""
    archivos = sorted(disponibles)
    if not archivos:
        return {}
    total = PRED_IDEAL * len(archivos) if total is None else total
    lo, hi = {}, {}
    for a in archivos:
        d = int(disponibles.get(a) or 0)
        cap = int(capacidad.get(a) or 0)
        hi[a] = min(d, CUPO_MAX, max(CUPO_MIN, cap) if cap else CUPO_MAX)
        lo[a] = min(d, CUPO_MIN, hi[a])
    sin = [a for a in archivos if not curvas.get(a)]
    fijo_sin = {a: min(max(lo[a], PRED_IDEAL), hi[a]) for a in sin}
    con = [a for a in archivos if curvas.get(a)]
    resto = total - sum(fijo_sin.values())

    def tam(a, c):
        n = int(fijos.get(a) or 0) + sum(k for p, k in curvas[a] if p >= c)
        return max(lo[a], min(hi[a], n))
    if not con:
        return fijo_sin
    if sum(hi[a] for a in con) <= resto:
        return {**fijo_sin, **{a: hi[a] for a in con}}
    if sum(lo[a] for a in con) >= resto:
        return {**fijo_sin, **{a: lo[a] for a in con}}
    bajo, alto = 0.0, 1.0           # sum(tam) baja cuando c sube: buscar c con sum(tam(c)) ≈ resto
    for _ in range(60):
        c = (bajo + alto) / 2
        if sum(tam(a, c) for a in con) > resto:
            bajo = c
        else:
            alto = c
    out = {a: tam(a, alto) for a in con}
    # lo que el corte deja sin repartir (empates del mismo puntaje) va a quien tenga más valor al margen
    falta = resto - sum(out.values())
    for a in sorted(con, key=lambda a: -max([p for p, k in curvas[a] if p < alto] or [0])):
        if falta <= 0:
            break
        extra = min(falta, hi[a] - out[a])
        out[a] += extra
        falta -= extra
    return {**fijo_sin, **out}


def valor_ultimo(curva: list, fijos: int, tam: int) -> float:
    """Puntaje (probabilidad) del último cliente del modelo que entra en una base de tam clientes."""
    queda = tam - fijos
    for p, n in sorted(curva or [], key=lambda x: -x[0]):
        queda -= n
        if queda <= 0:
            return p
    return 0.0


def _propuesta(fecha: date, archivo, grupo, tipo, toma: dict, canal, registros, disponible, tel: dict,
               nota="", franja="AM", aprobable=True) -> dict:
    etapas = list(toma)
    pred = tipo.startswith(("pred", "tarde"))
    return {"id": f"{fecha.isoformat()}|{archivo}|{tipo}", "fecha": fecha.isoformat(), "franja": franja,
            "aprobable": aprobable, "archivo": archivo, "grupo": grupo, "tipo": tipo, "etapas": etapas,
            "canal": canal, "registros": int(registros), "disponible": int(disponible),
            "toma": {e: int(t) for e, t in toma.items()},
            "estrategia": " + ".join(ESTRATEGIA[e] for e in etapas) if pred else ESTRATEGIA[tipo],
            "nota": nota, "telefonos": _disponibles(tel, archivo, toma, canal),
            # etapas reales de la tarea: los bloques de la mañana solo toman clientes de estas
            "solo": "|".join(e for e in etapas if e not in BLOQUES) if pred else ""}


def _nota_minimo(total: int) -> str:
    return "" if total >= PRED_MIN else f"Solo hay {total:,} clientes: menos de 1.500.".replace(",", ".")


def vuelta_de(tipo: str):
    """'pred1_venta' → ('pred', 1); 'tarde2_perdidos' → ('tarde', 2); 'pred1' (antes del 05/11) →
    ('pred', 1); cualquier otro tipo → None."""
    m = re.match(r"(pred|tarde)(\d+)", str(tipo or ""))
    return (m.group(1), int(m.group(2))) if m else None


def ya_aprobado(tareas: list, fecha: date, clase: str) -> dict:
    """{(archivo, vuelta): registros} de las tareas aprobadas del predictivo propuesto ('pred' o
    'tarde') con envío 'fecha'. proponer/proponer_tarde descuentan esto del cupo de cada vuelta: sin
    esto, al aprobar el predictivo de un grupo sus clientes quedaban apartados y la propuesta
    recalculada salía como otra tarea nueva por aprobar (09/11/2026: RECAUDO aprobó pred1_venta 1.828
    y enseguida apareció pred1_perdidos 2.049), y la aprobada no salía porque su id ya no existía."""
    out = {}
    for t in tareas:
        if t.get("estado", "aprobada") != "aprobada" or (t.get("origen") or "propuesta") != "propuesta":
            continue
        if str(t.get("fecha_envio")) != fecha.isoformat():
            continue
        v = vuelta_de((str(t.get("propuesta_id") or "").split("|") + ["", "", ""])[2])
        if v and v[0] == clase:
            clave = (t.get("archivo"), v[1])
            out[clave] = out.get(clave, 0) + int(t.get("registros") or 0)
    return out


def _tareas_vuelta(disp: dict, tope: int, usado: int, bloques=()) -> list:
    """_tareas_pred de una vuelta a la que ya se le aprobaron 'usado' clientes: solo lo que cabe en
    el cupo que queda y en tareas de al menos PRED_MIN (la primera del grupo ya está aprobada)."""
    if not usado:
        return _tareas_pred(disp, tope, bloques)
    if tope - usado < PRED_MIN:
        return []
    return [t for t in _tareas_pred(disp, tope - usado, bloques) if sum(t[0].values()) >= PRED_MIN]


def proponer(filas: list, envio: date, ajustes: dict, tablero: dict = None, ya: dict = None) -> list:
    """Propuestas del día de envío por archivo. filas = conteos() (cuenta solo los clientes que una
    tarea no bloquea ese día). La tarde sale como plan (no se aprueba): se arma el mismo día con
    proponer_tarde. ya = ya_aprobado(…, envio, 'pred'): lo aprobado de cada vuelta del predictivo."""
    ya = ya or {}
    n, tel, _ = _conteo(filas, "libre_envio")
    todos = _conteo(filas, "n")[0]   # el SMS no lo bloquean las llamadas del día
    archivos = sorted({f["archivo"] for f in filas}, key=_orden_archivo)
    grupo_de = {f["archivo"]: f["grupo"] for f in filas}
    dia = f"{DIAS[envio.weekday()]} {envio:%d/%m}"
    # Reparto por valor (CUPO_MIN–CUPO_MAX): solo si llegan las curvas del modelo (ajustes["valor"],
    # lo pone app.py con el modelo encendido y los puntajes de hoy); si no, 3.000 como siempre.
    valor = ajustes.get("valor") or {}
    cupos = {}
    if valor.get("curvas"):
        fijos = {a: n.get((a, "venta"), 0) + n.get((a, "recuperacion"), 0) for a in archivos}
        # solo compiten las operaciones del agente (activas y con skill, valor["operaciones"]) que tienen
        # puntajes; las demás (sin skill, o FUERA_MODELO como Moracero) siguen en 3.000
        ops = valor.get("operaciones")
        disp = {a: sum(n.get((a, e), 0) for e in ORDEN_PRED) for a in archivos
                if valor["curvas"].get(a) and not fuera_modelo(a) and (ops is None or a in ops)}
        cupos = cupos_por_valor(valor["curvas"], fijos, disp, valor.get("capacidad") or {})
    props = []
    for a in archivos:
        def nueva(*args, **kw):
            props.append(_propuesta(envio, a, grupo_de[a], *args, tel=tel, **kw))
        resto = {e: n.get((a, e), 0) for e in (*ORDEN_PRED, "recaudo", "recuperacion", "calentar")}
        # Predictivo de la mañana: siempre, tantas vueltas como la capacidad del grupo; en cada una, una
        # tarea por etapa principal (completada con la etapa anterior si no llega a 1.500, _tareas_pred).
        for k in range(max(1, int(ajustes.get("capacidad_pred") or 1))):
            tope = cupos.get(a, PRED_MAX) if k == 0 else PRED_MAX
            usado = ya.get((a, k + 1), 0)
            tareas = _tareas_vuelta(resto, tope, usado)
            if not tareas:
                if usado:
                    continue
                break
            dia_total = sum(sum(t.values()) for t, _ in tareas)
            for j, (toma, suyas) in enumerate(tareas):
                total = sum(toma.values())
                nota = " ".join(x for x in (_nota_completa(suyas), _nota_minimo(dia_total) if j == 0 else "") if x)
                if k == 0 and j == 0 and a in cupos:
                    pu = valor_ultimo(valor["curvas"].get(a), fijos[a], dia_total)
                    nota = " ".join(x for x in (nota, f"Predictivo de {nf_entero(dia_total)} por lo que rinde (de {nf_entero(CUPO_MIN)} a "
                                                      f"{nf_entero(CUPO_MAX)}): el último cliente espera "
                                                      f"{str(round(1000 * pu, 1)).replace('.', ',')} contactos por 1.000.") if x)
                nueva(f"pred{k + 1}_{suyas[0]}", toma, "Predictivo", total, total, nota=nota)
                if k == 0 and j == 0 and a in cupos:
                    props[-1]["cupo_valor"] = int(tope)
                _con_pruebas(props[-1], tablero, ajustes)
        # Tarde: plan con lo que sigue en la fila (sin gastarlo: el audio de hoy usa los mismos).
        fila = {e: resto[e] for e in ORDEN_PRED}
        for k in range(int(ajustes.get("capacidad_tarde") or 0)):
            for toma, suyas in _tareas_pred(fila, PRED_MAX):
                total = sum(toma.values())
                nueva(f"tarde{k + 1}_{suyas[0]}", toma, "Predictivo", total, total,
                      nota=" ".join(x for x in (_nota_completa(suyas),
                                                f"Se arma el {dia} desde las 11:30: primero los positivos y los no contactados "
                                                f"de la mañana de estas etapas, después sigue la fila (hoy ≈ {total:,}).".replace(",", "."))
                                    if x),
                      franja="PM", aprobable=False)
        # Llamadas que no son el predictivo del grupo (JOURNEY), con lo que el predictivo dejó.
        # Recaudo y Recuperación: su propio predictivo primero (tarea aparte), luego lo demás.
        if JOURNEY["recaudo"].get("Doble vía") and resto["recaudo"]:
            r = min(resto["recaudo"], DOBLE_VIA_CAMPANA)
            nueva("recaudo_doble", {"recaudo": r}, "Doble vía", r, resto["recaudo"],
                  nota="Una campaña de doble vía (hasta 1.500): marca 1 y pasa a la cola de la operación.")
            resto["recaudo"] -= r
        for e, tipo in (("recaudo", "recaudo_pred"), ("recuperacion", "recuperacion")):
            if JOURNEY[e].get("Predictivo") and resto[e] >= PRED_MIN:
                r = min(resto[e], PRED_MAX)
                nueva(tipo, {e: r}, "Predictivo", r, resto[e], nota="Predictivo aparte del del grupo: necesita capacidad del call.")
                resto[e] -= r
        # Journey de Localización: predictivo final con los que tienen un teléfono que contestó.
        lc = sum(int(f.get("libre_lc") or 0) for f in filas if f["archivo"] == a and f["etapa"] == "localizacion" and not f["calentar"])
        if JOURNEY["localizacion"].get("Predictivo") and lc >= MIN_LOC_FINAL:
            r = min(lc, PRED_MAX)
            nueva("localizacion_final", {"localizacion": r}, "Predictivo", r, lc,
                  nota="Clientes sin localizar con un teléfono que ya contestó (IVR o predictivo): se marca a ese teléfono.")
            props[-1].update(estr="contesto", tel_def="contesto")
            resto["localizacion"] -= r
        for e, tipo in (("venta", "venta_audio"), ("sin_contacto", "sin_contacto_audio"), ("perdidos", "perdidos"),
                        ("localizacion", "localizacion"), ("recuperacion", "recuperacion_audio")):
            if JOURNEY[e].get("Audio") and resto[e] >= MIN_AUDIO_ETAPA.get(e, MIN_AUDIO_VENTA if e in ("venta", "sin_contacto") else 1):
                r = min(resto[e], AUDIO_PROPUESTA)
                camp = -(-r // AUDIO_CAMPANA)
                nueva(tipo, {e: r}, "Audio", r, resto[e],
                      nota=(f"IVR mudo: {camp} campaña(s) de hasta 10.000, un teléfono por registro (el siguiente sin probar). "
                            "Los que contestan pasan mañana al predictivo final." if e == "localizacion" else
                            f"{camp} campaña(s) de hasta 10.000 en la mañana · ≈ {round(r * TASA_POSITIVOS_AUDIO):,} "
                            f"positivos para el predictivo de la tarde").replace(",", "."))
                if e == "localizacion":
                    props[-1]["tel_def"] = "barrido"
                resto[e] -= r
        # SMS (JOURNEY): a toda la etapa, aunque ese día tengan una llamada (cuenta con todos los clientes).
        if resto["calentar"]:
            nueva("calentar", {"venta": min(resto["calentar"], SMS_MAX)}, "SMS", min(resto["calentar"], SMS_MAX),
                  resto["calentar"], nota=f"Sin predictivo hasta {ajustes['calentar_impactos']} impactos "
                                          f"o {ajustes['calentar_dias']} días.")
        for e, tipo in (("sin_contacto", "sin_contacto_sms"), ("perdidos", "perdidos_sms"), ("recaudo", "recaudo"),
                        ("recuperacion", "recuperacion_sms")):
            k = todos.get((a, e), 0)
            if JOURNEY[e].get("SMS") and k:
                r = min(k, SMS_MAX)
                nueva(tipo, {e: r}, "SMS", r, k, nota="Va aunque el cliente tenga una llamada ese día (el SMS no la cruza).")
    return props


def proponer_tarde(filas: list, hoy: date, ajustes: dict, nc: dict = None, tablero: dict = None,
                   ya: dict = None) -> list:
    """Predictivo de la TARDE de hoy por archivo, con la misma regla de la mañana (_tareas_pred: una
    etapa principal por tarea, completada con la anterior si no llega a 1.500). Dentro de cada etapa:
    positivos de audio de hoy sin contacto hoy → no contactados del predictivo de la mañana
    (nc = {(archivo, etapa): n}) → sigue la fila (libres hoy)."""
    nc, ya = nc or {}, ya or {}
    n, tel, pos = _conteo(filas, "libre_hoy", sin_pos=True)
    archivos = sorted({f["archivo"] for f in filas}, key=_orden_archivo)
    grupo_de = {f["archivo"]: f["grupo"] for f in filas}
    props = []
    for a in archivos:
        disp = {e: n.get((a, e), 0) for e in ORDEN_PRED}
        for e in ORDEN_PRED:
            disp[("pos_manana", e)] = pos.get((a, e), 0)
            disp[("nc_manana", e)] = nc.get((a, e), 0)
        for k in range(int(ajustes.get("capacidad_tarde") or 0)):
            usado = ya.get((a, k + 1), 0)
            tareas = _tareas_vuelta(disp, PRED_MAX, usado, bloques=("pos_manana", "nc_manana"))
            if not tareas:
                if usado:
                    continue
                break
            dia_total = sum(sum(t.values()) for t, _ in tareas)
            for j, (toma, suyas) in enumerate(tareas):
                total = sum(toma.values())
                nota = " ".join(x for x in (_nota_completa(suyas), _nota_minimo(dia_total) if j == 0 else "") if x)
                props.append(_con_pruebas(_propuesta(hoy, a, grupo_de[a], f"tarde{k + 1}_{suyas[0]}", toma, "Predictivo",
                                                     total, total, tel, nota=nota, franja="PM"), tablero, ajustes, pruebas=False))
    return props


# ─── A la medida: una recomendación para cualquier combinación de filtros ────
# jcdelgadillo 07/12/2026: «para cualquier combinación debería tener una recomendación sin importar
# cuál sea». proponer arma solo lo del journey del día; a_la_medida arma, por operación × día ×
# franja × canal × etapa, la tarea que tendría sentido con los clientes libres que quedan, respetando
# lo que nunca va (NO_VA, Renuente / No interesado nunca a predictivo, Recaudo y Recuperación solas).
# La página las muestra solo para las operaciones que con los filtros no tienen ninguna propuesta.
CANAL_MEDIDA = {"Predictivo": "pred", "Audio": "audio", "Doble vía": "doble", "SMS": "sms"}
TOPE_MEDIDA = {"Predictivo": PRED_MAX, "Audio": AUDIO_PROPUESTA, "Doble vía": DOBLE_VIA_CAMPANA, "SMS": SMS_MAX}
ORDEN_MEDIDA = ("venta", "recuperacion", "recaudo", "sin_contacto", "perdidos", "localizacion", "calentar")
CALENTAR_MEDIDA = "calentar"   # «etapa» de los Renuente / No interesado (dentro de Venta)


def es_medida(tipo) -> bool:
    return str(tipo or "").startswith("medida-")


def partes_medida(tipo) -> tuple:
    """'medida-sms-calentar-am' → ('sms', 'calentar', 'AM'); otro tipo → ('', '', '')."""
    if not es_medida(tipo):
        return "", "", ""
    resto = str(tipo)[len("medida-"):]
    canal, _, resto = resto.partition("-")
    etapa, _, franja = resto.rpartition("-")
    return canal, etapa, franja.upper()


def canal_va(etapa: str, canal: str) -> bool:
    """¿Esa etapa puede ir por ese canal? (JOURNEY; calentar = solo SMS o audio)."""
    if etapa == CALENTAR_MEDIDA:
        return canal in ("SMS", "Audio")
    if etapa == "venta" and canal == "SMS":   # el SMS de Venta es solo para los que no quieren pagar (calentar)
        return False
    return canal in JOURNEY.get(etapa, {}) and canal not in NO_VA.get(etapa, {})


def dias_medida(hoy: date, ahora) -> list:
    """[(fecha, franja)] en que se puede armar una tarea a la medida: el día de envío (mañana y
    tarde) y hoy si es hábil: la mañana hasta HORA_TARDE y la tarde hasta FIN_TARDE."""
    out = []
    if dia_habil(hoy):
        t = ahora.time()
        if t < HORA_TARDE:
            out.append((hoy, "AM"))
        if t < FIN_TARDE:
            out.append((hoy, "PM"))
    envio = fecha_envio(hoy)
    return out + [(envio, "AM"), (envio, "PM")]


def a_la_medida(filas: list, hoy: date, ahora, ya: set = None) -> list:
    """Propuestas «a la medida» (Por aprobar) de cada operación × día × franja × canal × etapa con
    clientes libres. Tamaño = lo libre hasta el tope del canal (predictivo PRED_MAX, audio
    AUDIO_PROPUESTA, doble vía DOBLE_VIA_CAMPANA, SMS SMS_MAX). Las llamadas cuentan los libres de
    ese día (hoy: sin los contactados hoy); el SMS, a toda la etapa (no cruza las llamadas). ya = ids
    ya aprobados (no se vuelven a proponer). Al aprobarlas se arman como cualquier propuesta (armar):
    no toman clientes de otras tareas del día."""
    ya = ya or set()
    libre_hoy, tel, _ = _conteo(filas, "libre_hoy")
    libre_envio = _conteo(filas, "libre_envio")[0]
    todos = _conteo(filas, "n")[0]
    archivos = sorted({f["archivo"] for f in filas}, key=_orden_archivo)
    grupo_de = {f["archivo"]: f["grupo"] for f in filas}
    out = []
    for fecha, franja in dias_medida(hoy, ahora):
        libres = libre_hoy if fecha == hoy else libre_envio
        for a in archivos:
            for k, e in enumerate(ORDEN_MEDIDA):
                for canal, slug in CANAL_MEDIDA.items():
                    if not canal_va(e, canal):
                        continue
                    disp = int((todos if canal == "SMS" else libres).get((a, e), 0))
                    if disp <= 0:
                        continue
                    tipo = f"medida-{slug}-{e}-{franja.lower()}"
                    pid = f"{fecha.isoformat()}|{a}|{tipo}"
                    if pid in ya:
                        continue
                    etapa = "venta" if e == CALENTAR_MEDIDA else e
                    r = min(disp, TOPE_MEDIDA[canal])
                    toma = {etapa: r}
                    notas = []
                    if canal == "Predictivo" and r < PRED_MIN:
                        notas.append(_nota_minimo(r))
                    if canal == "Audio":
                        notas.append(f"{-(-r // AUDIO_CAMPANA)} campaña(s) de hasta 10.000.")
                    if canal == "SMS":
                        notas.append("Va aunque el cliente tenga una llamada ese día (el SMS no la cruza).")
                    if disp > r:
                        notas.append(f"Quedan {nf_entero(disp - r)} más para otra tarea.")
                    p = {"id": pid, "fecha": fecha.isoformat(), "franja": franja, "aprobable": True, "archivo": a,
                         "grupo": grupo_de[a], "tipo": tipo, "etapas": [etapa], "canal": canal,
                         "registros": r, "disponible": min(disp, TOPE_MANUAL.get(canal, disp)), "toma": toma,
                         "estrategia": ESTRATEGIA["calentar" if e == CALENTAR_MEDIDA else e],
                         "nota": " ".join(x for x in notas if x), "telefonos": _disponibles(tel, a, toma, canal),
                         "solo": "", "a_medida": True, "orden_medida": k}
                    if e == CALENTAR_MEDIDA:
                        p["calentar"] = True
                    if e == "localizacion" and canal == "Audio":
                        p["tel_def"] = "barrido"
                    out.append(p)
    return out


# ─── Alertas y prioridad (sin BigQuery) ──────────────────────────────────────

DIAS_VENTA_CRITICO, DIAS_VENTA_AVISO = 1, 3   # días de predictivo que alcanza la base de Venta


def dias_venta(filas: list, ajustes: dict) -> dict:
    """{archivo: (clientes de Venta libres sin calentar, días de predictivo que alcanzan)}: cada
    día el grupo gasta (AM + PM) × PRED_MAX clientes."""
    n, _, _ = _conteo(filas, "libre_envio")
    diario = max(1, int(ajustes.get("capacidad_pred") or 1) + int(ajustes.get("capacidad_tarde") or 0)) * PRED_MAX
    return {a: (n.get((a, "venta"), 0), n.get((a, "venta"), 0) / diario)
            for a in sorted({f["archivo"] for f in filas}, key=_orden_archivo)}


def priorizar(props: list, filas: list, ajustes: dict) -> list:
    """Pone prioridad (1 alta · 2 media · 3 baja) y por_que a cada propuesta y devuelve las alertas
    [{nivel: crit|warn, archivo, titulo, texto}]."""
    n, _, _ = _conteo(filas, "libre_envio")
    venta = dias_venta(filas, ajustes)
    alertas = []
    for a, (clientes, dias) in venta.items():
        if dias >= DIAS_VENTA_AVISO:
            continue
        fuentes = [(NOMBRES[e], n.get((a, e), 0)) for e in ("sin_contacto", "perdidos", "localizacion") if n.get((a, e))]
        alertas.append({
            "nivel": "crit" if dias < DIAS_VENTA_CRITICO else "warn", "archivo": a,
            "titulo": f"{a}: los contactados sin acuerdo alcanzan para {dias:.1f} día(s) de predictivo".replace(".", ","),
            "texto": f"{clientes:,} clientes contactados este mes sin acuerdo. Para tener más hay que "
                     f"generar contacto: ".replace(",", ".")
                     + (", ".join(f"{e.lower()} {k:,}".replace(",", ".") for e, k in fuentes) or "no queda base para contactar")
                     + f". Prioriza el audio de {ETAPAS['perdidos'].lower()} y {ETAPAS['localizacion'].lower()}, y el "
                       f"predictivo de {ETAPAS['sin_contacto'].lower()}."})
    # predictivo por grupo, día y franja: puede ir en varias tareas (una por etapa principal)
    pred_dia = {}
    for p in props:
        if p["tipo"].startswith(("pred", "tarde")):
            clave = (p["archivo"], p["fecha"], p["franja"])
            pred_dia[clave] = pred_dia.get(clave, 0) + p["registros"]
    avisado = set()
    for p in props:
        a, tipo = p["archivo"], p["tipo"]
        corta = venta.get(a, (0, 99))[1] < DIAS_VENTA_AVISO
        if tipo.startswith(("pred", "tarde")):
            p["prioridad"], p["por_que"] = 1, "El predictivo cuesta aunque no tenga base cargada."
            clave = (a, p["fecha"], p["franja"])
            total = pred_dia.get(clave, 0)
            if p.get("estado", "Por aprobar") == "Por aprobar" and total < PRED_MIN and clave not in avisado:
                avisado.add(clave)
                alertas.append({"nivel": "warn", "archivo": a,
                                "titulo": f"{a}: predictivo {p['franja']} con {total:,} clientes".replace(",", "."),
                                "texto": "Menos de 1.500: el brazo queda con poca carga y ya se completó con las etapas "
                                         "anteriores del flujo. Revisa si conviene juntar el grupo con otro."})
        elif es_medida(tipo):
            e = partes_medida(tipo)[1]
            p["prioridad"] = 3 if e == CALENTAR_MEDIDA else 1 if p["canal"] == "Predictivo" else 2
            p["por_que"] = "Recomendación a la medida de los filtros: los clientes libres de esa etapa por ese canal."
        elif tipo == "localizacion_final":
            p["prioridad"], p["por_que"] = 1, "Un teléfono suyo ya contestó: el predictivo lo puede localizar."
        elif tipo == "venta_audio":
            p["prioridad"], p["por_que"] = 1, "Contactados sin acuerdo que el predictivo no alcanza: sus positivos van al predictivo de la tarde."
        elif tipo in ("perdidos", "localizacion", "sin_contacto_audio"):
            p["prioridad"], p["por_que"] = ((1, "Genera contacto: los contactados sin acuerdo de este grupo se están acabando.") if corta
                                            else (2, "Sus positivos alimentan el predictivo de la tarde."))
        elif tipo == "manual":
            p["prioridad"] = 1 if p["canal"] == "Predictivo" else 2
            p["por_que"] = "Tarea creada a mano" + (f": {p['motivo']}" if p.get("motivo") else ".")
        elif tipo.startswith(("recaudo", "recuperacion")):
            p["prioridad"], p["por_que"] = 2, ("Acuerdos vigentes sin pago este mes." if tipo.startswith("recaudo")
                                               else "Acuerdos caídos por vencimiento: nuevo acuerdo.")
        elif tipo.endswith("_sms"):
            p["prioridad"], p["por_que"] = 2, "SMS de la etapa (JOURNEY): acompaña a las llamadas del día."
        else:
            p["prioridad"], p["por_que"] = 3, "Contactados que no quieren pagar (Renuente / No interesado): SMS para calentar, sin predictivo."
    alertas.sort(key=lambda x: (x["nivel"] != "crit", _orden_archivo(x["archivo"])))
    return alertas


def journey(props: list, filas: list) -> dict:
    """Primer insight de los journeys: {archivo: {etapa: {total, tareas: [{canal, franja, tipo, n,
    estado}], cubiertos, sin_tarea, motivo}}} del día de envío. total = clientes de la etapa (calentar
    dentro de Venta); cubiertos = los que toma alguna tarea AM (aprobada o por aprobar; la PM se arma
    ese día y no se cuenta); motivo = por qué quedan clientes sin tarea, con las reglas de proponer."""
    n, _, _ = _conteo(filas, "n")
    out = {}
    for a in sorted({f["archivo"] for f in filas}, key=_orden_archivo):
        fila = {}
        mias = [p for p in props if p["archivo"] == a and p.get("franja") == "AM"]
        for e in ETAPAS:
            total = n.get((a, e), 0) + (n.get((a, "calentar"), 0) if e == "venta" else 0)
            tareas = [{"canal": p["canal"], "franja": p["franja"], "tipo": p["tipo"], "estado": p.get("estado", ""),
                       "n": int((p.get("toma") or {}).get(e, 0))} for p in mias]
            tareas = [t for t in tareas if t["n"]]
            llamada = min(total, sum(t["n"] for t in tareas if t["canal"] != "SMS"))
            sms = min(total, sum(t["n"] for t in tareas if t["canal"] == "SMS"))
            # el SMS y las llamadas toman a los primeros de la misma fila: sin ninguna ≈ lo que no alcanza el mayor
            cubiertos = max(llamada, sms)
            sin = total - cubiertos
            motivo = ""
            if sin:
                canales = {t["canal"] for t in tareas}
                if "Audio" in canales or "SMS" in canales:
                    motivo = "el audio y el SMS proponen hasta 30.000 por día"
                elif e in ORDEN_PRED:
                    antes = ORDEN_PRED[:ORDEN_PRED.index(e)]
                    motivo = ("solo entra al predictivo y el cupo del día se llenó antes con " + ", ".join(NOMBRES[x].lower() for x in antes)
                              if antes else "el predictivo llega hasta 3.000") + ": no tiene otro canal en las reglas"
            fila[e] = {"total": total, "tareas": tareas, "cubiertos": cubiertos, "llamada": llamada, "sms": sms,
                       "sin_tarea": sin, "motivo": motivo}
        out[a] = fila
    return out


def resumen_etapas(filas: list) -> dict:
    """{archivo: {etapa: n}} con calentar dentro de venta."""
    out = {}
    for f in filas:
        d = out.setdefault(f["archivo"], {e: 0 for e in ETAPAS})
        d[f["etapa"]] += int(f["n"])
    return out


# ─── Nueva tarea (parte 2; sin BigQuery salvo base_manual) ────────────────────

# Banco de estrategias por etapa: (id, nombre, detalle, condición). La condición es un campo de la
# base (verdadero / falso), un rango de meses desde el último contacto ("mc", desde, hasta), "todos"
# (toda la etapa, en el orden del ciclo) o "entidad" (las que se elijan). La misma condición se usa
# en SQL (armar) y en la página (cuántos clientes libres deja cada una, con base_manual).
_TODA = ("toda", "Toda la etapa", "Sin filtro, en el orden de la etapa (lo que más rindió en 2026 primero).", "todos")
_ENTIDAD = ("entidad", "Por entidad", "Una o varias entidades principales del cliente.", "entidad")
BANCO = {
    "venta": [_TODA,
              ("recien", "Recién localizados o recontactados", "Empezaron el mes sin localizar o perdidos y ya contestaron.", "recien"),
              ("otras", "Otras prioridades", "Su mejor gestión del mes dice «Otras prioridades».", "otras"),
              ("positivos", "Positivos del mes", "Respondió a SMS, IVR o robot este mes.", "pos"),
              ("voluntad", "Voluntad de pago", "Su mejor o su última gestión dice voluntad de pago.", "vol"),
              ("p1", "Nivel P1", "Nivel_p = P1.", "p1"),
              ("calentar", NOMBRE_CALENTAR, "Dijeron Renuente o No interesado. Nunca va a predictivo: SMS o audio.", "cal"),
              _ENTIDAD],
    "sin_contacto": [_TODA,
                     ("voluntad", "Voluntad de pago", "Su mejor o su última gestión dice voluntad de pago.", "vol"),
                     *[(f"m{k}", f"Contacto hace {k} {'mes' if k == 1 else 'meses'} (M-{k})",
                        f"Último contacto efectivo en el mes {'anterior' if k == 1 else f'de hace {k} meses'}.", ("mc", k, k))
                       for k in range(1, 7)],
                     _ENTIDAD],
    "perdidos": [_TODA,
                 ("perdido_reciente", "Se perdieron este mes", "Último contacto hace 7 meses: pasaron los 6 meses este mes.", ("mc", 7, 7)),
                 ("perdido_3m", "Último contacto hace 7 a 9 meses", "Se perdieron en los últimos 3 meses.", ("mc", 7, 9)),
                 ("perdido_viejo", "Último contacto hace 10 meses o más", "Llevan más tiempo sin contacto.", ("mc", 10, 13)),
                 _ENTIDAD],
    "localizacion": [_TODA,
                     ("alto_saldo", "Saldo > 4 M y 3 o más productos", "Lo que más rindió en primer contacto en 2026.", "alto"),
                     ("sin_gestion", "Sin gestión este mes", "Nadie lo ha tocado este mes (ni barridos).", "sing"),
                     ("contesto", "Un teléfono contestó", "Contestó una persona en un IVR o predictivo y sigue sin localizar.", "contesto"),
                     _ENTIDAD],
    "recaudo": [_TODA, _ENTIDAD],
    "recuperacion": [_TODA,
                     ("caido_3m", "Acuerdo de los últimos 3 meses", "El acuerdo que se cayó era de este mes o de los 2 anteriores.", "caido"),
                     _ENTIDAD],
}
CAMPO_BANCO = {"recien": "f_recien", "otras": "f_otras", "pos": "f_pos", "vol": "f_vol", "p1": "f_p1",
               "cal": "calentar", "sing": "f_sing", "alto": "f_alto", "caido": "f_caido", "contesto": "f_contesto"}
TOPE_MANUAL = {"Predictivo": 5000, "Audio": 100000, "SMS": SMS_MAX}   # más que eso no se arma
MIN_MOTIVO = 5

# Filtro propio y Base propia (Excel) (jcdelgadillo 29/10/2026): además del banco, una Nueva tarea
# puede filtrar por cualquier campo del intradía (con los operadores de su tipo) o tomar la lista de
# clientes de un Excel, de una etapa o de todas (TODAS). Solo 3 filtros fijos (jcdelgadillo
# 29/10/2026): sin contacto efectivo hoy (si la tarea es de hoy), sin acuerdo del mes y sin pago del
# mes (también en Recaudo); Renuente / No interesado sí va. La base no se agota: solo sale quien tuvo
# contacto; a quien se llamó y no contestó se le insiste (un cliente en otra tarea también entra). El
# teléfono es solo preferencia: en una llamada va primero uno que no se haya marcado ese día (marcador,
# gestión u otra tarea de llamada de ese día, sql_telefonos_usados); si ya se marcaron todos, se insiste
# al mejor. El SMS no mira teléfonos usados. Ese cambio de teléfono vale también para las propuestas
# con Teléfono a marcar = Recomendado o Historia (CAMBIO_TEL): la tarde llama a los no contactados de
# la mañana a otro número cuando lo tienen.
CAMBIO_TEL = ("recomendado", "historia")   # opciones que cambian de teléfono si el elegido ya se marcó ese día
# Los valores del filtro van como parámetros; el campo se valida contra el esquema.
PROPIAS = {"filtro": ("Filtro propio del intradía", "Cualquier campo del intradía: números con =, >, <…; textos con sus valores."),
           "excel": ("Base propia (Excel)", "Sube un Excel o CSV con la columna Contacto__c.")}
TODAS, NOMBRE_TODAS = "todas", "Todas las etapas sin acuerdo"   # sin Recaudo ni Recuperación (SOLAS)
OPERADORES = {
    "numero": {"eq": "=", "ne": "≠", "gt": ">", "ge": "≥", "lt": "<", "le": "≤", "entre": "entre", "vacio": "vacío", "no_vacio": "con dato"},
    "fecha": {"eq": "=", "gt": "después del", "ge": "desde el", "lt": "antes del", "le": "hasta el", "entre": "entre",
              "vacio": "vacío", "no_vacio": "con dato"},
    "texto": {"en": "es", "no_en": "no es", "contiene": "contiene", "no_contiene": "no contiene", "empieza": "empieza por",
              "vacio": "vacío", "no_vacio": "con dato"},
    "bool": {"si": "sí", "no": "no"},
}
TIPO_CAMPO = {"INTEGER": "numero", "INT64": "numero", "FLOAT": "numero", "FLOAT64": "numero", "NUMERIC": "numero",
              "BIGNUMERIC": "numero", "STRING": "texto", "DATE": "fecha", "DATETIME": "fecha", "TIMESTAMP": "fecha",
              "BOOLEAN": "bool", "BOOL": "bool"}
_SQL_OP = {"eq": "=", "ne": "!=", "gt": ">", "ge": ">=", "lt": "<", "le": "<="}
MAX_CONDICIONES, MAX_VALORES, MAX_EXCEL = 10, 300, 300000
ORDEN_TODAS = ("venta", "sin_contacto", "perdidos", "localizacion")   # etapa «todas»: orden de la base (nunca SOLAS)


def campos_intradia(client) -> list:
    """[{campo, tipo (numero | fecha | texto | bool), bq}] de las columnas del intradía que se pueden
    filtrar (sin RECORD ni REPEATED)."""
    out = []
    for f in client.get_table(TABLA_INTRADIA).schema:
        tipo = TIPO_CAMPO.get(f.field_type)
        if tipo and f.mode != "REPEATED":
            out.append({"campo": f.name, "tipo": tipo, "bq": f.field_type})
    return sorted(out, key=lambda c: c["campo"].lower())


def _numero(v) -> float:
    """'4.000.000', '4000000', '2,5' o 2.5 → float (puntos de miles y coma decimal, como se escribe aquí)."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    t = str(v or "").strip().replace(" ", "").replace("$", "")
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"-?\d{1,3}(\.\d{3})+", t):
        t = t.replace(".", "")
    try:
        return float(t)
    except ValueError:
        raise ValueError(f"«{v}» no es un número.")


def validar_filtros(filtros, campos: list) -> list:
    """Condiciones del Filtro propio → [{campo, tipo, bq, op, valores}] limpias (todas con Y).
    Lanza ValueError con el motivo."""
    por_campo = {c["campo"]: c for c in campos}
    if not isinstance(filtros, list) or not filtros:
        raise ValueError("Agrega al menos una condición al filtro.")
    if len(filtros) > MAX_CONDICIONES:
        raise ValueError(f"Máximo {MAX_CONDICIONES} condiciones.")
    out = []
    for f in filtros:
        f = f if isinstance(f, dict) else {}
        c = por_campo.get(str(f.get("campo") or ""))
        if not c:
            raise ValueError(f"El campo «{f.get('campo') or ''}» no está en el intradía.")
        op = str(f.get("op") or "")
        if op not in OPERADORES[c["tipo"]]:
            raise ValueError(f"Elige qué condición cumple {c['campo']}.")
        crudos = f.get("valores")
        crudos = crudos if isinstance(crudos, list) else [crudos]
        crudos = [x for x in crudos if x is not None and str(x).strip() != ""]
        if op in ("vacio", "no_vacio", "si", "no"):
            valores = []
        elif c["tipo"] == "numero":
            valores = [_numero(x) for x in crudos[:2]]
        elif c["tipo"] == "fecha":
            try:
                valores = [date.fromisoformat(str(x).strip()[:10]) for x in crudos[:2]]
            except ValueError:
                raise ValueError(f"Fecha no válida en {c['campo']}.")
        elif op in ("en", "no_en"):
            valores = list(dict.fromkeys(str(x).strip() for x in crudos))[:MAX_VALORES]
        else:
            valores = [str(crudos[0]).strip()[:200]] if crudos else []
        if op not in ("vacio", "no_vacio", "si", "no") and not valores:
            raise ValueError(f"Falta el valor de {c['campo']}.")
        if op == "entre":
            if len(valores) < 2:
                raise ValueError(f"Escribe los dos extremos de {c['campo']}.")
            valores = sorted(valores)
        out.append({**c, "op": op, "valores": valores})
    return out


def _expr(c: dict, alias: str = "i") -> str:
    col = f"{alias}.`{c['campo']}`"
    if c["tipo"] == "numero":
        return f"SAFE_CAST({col} AS FLOAT64)"
    if c["tipo"] == "fecha":
        return {"TIMESTAMP": f"DATE({col}, '{TZ}')", "DATETIME": f"DATE({col})"}.get(c["bq"], col)
    if c["tipo"] == "texto":
        return f"UPPER(TRIM({col}))"
    return col


def sql_filtros(filtros: list, pref: str, alias: str = "i") -> tuple:
    """(condición SQL, parámetros) de unas condiciones ya validadas (todas con Y); los valores van
    como parámetros @{pref}_{k}_…. En texto, vacío = NULL o ''; «no es» y «no contiene» incluyen
    los vacíos."""
    conds, params = [], []
    for k, f in enumerate(filtros):
        x, op, nombre = _expr(f, alias), f["op"], f"{pref}_{k}"
        tipo_bq = {"numero": "FLOAT64", "fecha": "DATE"}.get(f["tipo"], "STRING")

        def par(j, v, nombre=nombre, tipo_bq=tipo_bq):
            params.append(bigquery.ScalarQueryParameter(f"{nombre}_{j}", tipo_bq, v))
            return f"@{nombre}_{j}"
        vacio = f"IFNULL({x}, '') = ''" if f["tipo"] == "texto" else f"{x} IS NULL"
        if op == "vacio":
            conds.append(vacio)
        elif op == "no_vacio":
            conds.append(f"NOT ({vacio})")
        elif op in ("si", "no"):
            conds.append(f"IFNULL({x}, FALSE) = {'TRUE' if op == 'si' else 'FALSE'}")
        elif op == "entre":
            conds.append(f"{x} BETWEEN {par(0, f['valores'][0])} AND {par(1, f['valores'][1])}")
        elif op in _SQL_OP:
            conds.append(f"{x} {_SQL_OP[op]} {par(0, f['valores'][0])}")
        elif op in ("en", "no_en"):
            params.append(bigquery.ArrayQueryParameter(f"{nombre}_v", "STRING", [v.upper() for v in f["valores"]]))
            conds.append(f"{x} IN UNNEST(@{nombre}_v)" if op == "en" else f"IFNULL({x} NOT IN UNNEST(@{nombre}_v), TRUE)")
        elif op in ("contiene", "no_contiene"):
            c = f"STRPOS({x}, UPPER({par(0, f['valores'][0])})) > 0"
            conds.append(c if op == "contiene" else f"NOT IFNULL({c}, FALSE)")
        elif op == "empieza":
            conds.append(f"IFNULL(STARTS_WITH({x}, UPPER({par(0, f['valores'][0])})), FALSE)")
    return "(" + " AND ".join(conds or ["TRUE"]) + ")", params


def _valor_texto(f: dict, v) -> str:
    if f["tipo"] == "numero":
        t = f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
        return t[:-3] if t.endswith(",00") else t
    if f["tipo"] == "fecha":
        return v.strftime("%d/%m/%Y")
    return str(v)


def describir_filtros(filtros: list) -> str:
    """'Saldo_Capital_cliente > 4.000.000 · Entidad_principal es A o B' (va en la estrategia)."""
    partes = []
    for f in filtros:
        op, vs = f["op"], [_valor_texto(f, v) for v in f["valores"]]
        nombre = OPERADORES[f["tipo"]][op]
        if op == "entre":
            partes.append(f"{f['campo']} entre {vs[0]} y {vs[1]}")
        elif op in ("vacio", "no_vacio", "si", "no"):
            partes.append(f"{f['campo']} {nombre}")
        elif op in ("en", "no_en"):
            partes.append(f"{f['campo']} {nombre} " + " o ".join(vs[:4]) + (f" (+{len(vs) - 4})" if len(vs) > 4 else ""))
        else:
            partes.append(f"{f['campo']} {nombre} {vs[0]}")
    return " · ".join(partes)


def valores_campo(client, campo: dict, archivo: str = "") -> dict:
    """Valores más frecuentes de un campo de texto (o sí/no) en la operación (archivo, como en la base;
    '' = todas), para elegirlos en el filtro: {valores: [[v, n]], muchos: hay más de MAX_VALORES}."""
    x = _expr(campo, "i")
    grupo = _sql_grupo("i.Operado_Por__c")
    sql = f"""SELECT {x} AS v, COUNT(*) AS n FROM `{TABLA_INTRADIA}` i
WHERE @archivo = '' OR IF({grupo} = 'SATELITES', UPPER(TRIM(i.Operado_Por__c)), {grupo}) = @archivo
GROUP BY 1 ORDER BY 2 DESC LIMIT {MAX_VALORES + 1}"""
    job = client.query(sql, job_config=bigquery.QueryJobConfig(
        query_parameters=[bigquery.ScalarQueryParameter("archivo", "STRING", archivo or "")]))
    filas = [[("" if r["v"] is None else str(r["v"])), int(r["n"])] for r in job.result()]
    return {"valores": filas[:MAX_VALORES], "muchos": len(filas) > MAX_VALORES}


_ID_SF = r"^[A-Za-z0-9]{15}(?:[A-Za-z0-9]{3})?$"


def leer_excel(nombre: str, contenido: bytes) -> tuple:
    """(ids sin repetir en el orden del archivo, columna usada, filas con dato que no es un id) de un
    Excel o CSV. Toma la columna Contacto__c (o una que se llame parecido: contacto, info1, id
    cliente) o, si no la hay, la primera con ids de Salesforce. Lanza ValueError con el motivo."""
    nombre = (nombre or "").lower()
    try:
        if nombre.endswith((".csv", ".txt")):
            try:
                texto = contenido.decode("utf-8-sig")
            except UnicodeDecodeError:
                texto = contenido.decode("latin-1")
            df = pd.read_csv(io.StringIO(texto), sep=None, engine="python", dtype=str)
        else:
            df = pd.read_excel(io.BytesIO(contenido), dtype=str)
    except Exception as e:
        raise ValueError(f"No se pudo leer el archivo: {e}")
    if df.empty:
        raise ValueError("El archivo no tiene filas.")
    norm = {c: re.sub(r"[^a-z0-9]", "", str(c).lower()) for c in df.columns}
    col = next((c for c, n in norm.items() if n == "contactoc"), None) \
        or next((c for c, n in norm.items() if n in ("contacto", "idcontacto", "contactoid", "info1", "idcliente", "idsalesforce")), None)
    if col is None:
        for c in df.columns:
            v = df[c].dropna().astype(str).str.strip()
            if len(v) and v.str.match(_ID_SF).mean() > 0.8:
                col = c
                break
    if col is None:
        raise ValueError("No encontré la columna Contacto__c (los ids de Salesforce de los clientes).")
    v = df[col].fillna("").astype(str).str.strip()
    buenos = v[v.str.match(_ID_SF)]
    ids = list(dict.fromkeys(buenos))
    if not ids:
        raise ValueError(f"La columna {col} no trae ids de Salesforce válidos.")
    if len(ids) > MAX_EXCEL:
        raise ValueError(f"Máximo {nf_entero(MAX_EXCEL)} clientes por archivo.")
    return ids, str(col), int((v != "").sum() - len(buenos))


def _sql_lista(tabla_listas: str, listas: list) -> str:
    """CTE xl (lista, cli): los clientes de las listas subidas (@listas)."""
    if not listas:
        return "xl AS (SELECT '' AS lista, '' AS cli FROM UNNEST([1]) WHERE FALSE)"
    return (f"xl AS (SELECT DISTINCT lista_id AS lista, TRIM(Contacto__c) AS cli FROM `{tabla_listas}` "
            f"WHERE lista_id IN UNNEST(@listas))")


def telefonos_usados(client, usados_sql: str, hoy: date, fechas) -> dict:
    """{(cliente, 'AAAA-MM-DD'): {teléfonos con llamada ese día}} de sql_telefonos_usados."""
    sql = f"WITH {usados_sql} SELECT cli, CAST(fecha AS STRING) AS fecha, tels FROM tu WHERE fecha IN UNNEST(@fechas)"
    params = [bigquery.ScalarQueryParameter("hoy", "DATE", hoy),
              bigquery.ArrayQueryParameter("fechas", "DATE", sorted({date.fromisoformat(str(f)) for f in fechas}))]
    job = client.query(sql, job_config=bigquery.QueryJobConfig(query_parameters=params))
    return {(r["cli"], r["fecha"]): set(r["tels"]) for r in job.result()}


def sql_telefonos_usados(tabla_clientes: str = "", tabla_tareas: str = "") -> str:
    """CTE tu (cli, fecha, tels) = teléfonos que ya tienen una llamada ese día: los de las tareas de
    llamada aprobadas del Ciclo (de hoy en adelante, el que se eligió en su base) y, para hoy, los que
    ya marcó el marcador (Telefono1 y Telefono2 de Campanas_Marcador, ~30 min de atraso) o un asesor
    (ges_ubicacionContactoName de las gestiones). Parámetro @hoy."""
    tareas = (f"""SELECT c.Contacto__c AS cli, t.fecha_envio AS fecha, c.Telefono AS tel
    FROM `{tabla_clientes}` c JOIN `{tabla_tareas}` t ON t.id = c.tarea_id
    WHERE t.estado = 'aprobada' AND t.fecha_envio >= @hoy AND c.fecha_envio >= @hoy AND IFNULL(t.canal, '') != 'SMS'
    UNION ALL""" if tabla_clientes else "")
    return f"""tu AS (
  SELECT cli, fecha, ARRAY_AGG(DISTINCT tel) AS tels FROM (
    {tareas}
    SELECT TRIM(Info1), @hoy, {_tel('Telefono1')} FROM `{TABLA_MARCADOR}` WHERE Fecha = @hoy
    UNION ALL
    SELECT TRIM(Info1), @hoy, {_tel('Telefono2')} FROM `{TABLA_MARCADOR}` WHERE Fecha = @hoy
    UNION ALL
    SELECT ID_ContactoSalesforce, @hoy, {_tel('ges_ubicacionContactoName')} FROM `{TABLA_GESTIONES}`
    WHERE ges_fechaGestion >= DATETIME(@hoy)
  ) WHERE tel IS NOT NULL AND IFNULL(cli, '') != '' GROUP BY 1, 2
)"""


def _sql_hay_tel_libre(usados: str, cel: bool = False) -> str:
    """¿Le queda al cliente algún teléfono (celular si cel) que no esté en usados (ARRAY o NULL)?"""
    tels = ", ".join(f"b.{t}" for t in ORDEN_TEL)
    return (f"EXISTS(SELECT 1 FROM UNNEST([{tels}]) t WHERE t IS NOT NULL "
            f"{'AND STARTS_WITH(t, ' + chr(39) + '3' + chr(39) + ')' if cel else ''} AND t NOT IN UNNEST(IFNULL({usados}, [])))")


def contar_propia(client, hoy: date, filtros: list = None, lista: str = "", tabla_listas: str = "",
                  usados_sql: str = "") -> list:
    """Filtro propio o Base propia: [{archivo, etapa, n, libre_hoy, libre_envio, cel_hoy, cel_envio,
    marcado_hoy}] de TODAS las operaciones y etapas (la página suma la elegida y muestra en qué otras
    hay), ya sin acuerdos ni pagos del mes. libre_hoy = sin contacto efectivo hoy; cel = con celular
    (SMS); marcado_hoy = sin contacto hoy pero ya marcados hoy en todos sus teléfonos (se les insiste
    al mismo número) (~8 GB, ~15 s)."""
    cond, params = sql_filtros(filtros or [], "f0")
    sql = _sql_base(te.sql_cte_cliente(client, hoy)) + f""",
{usados_sql or sql_telefonos_usados()},
{_sql_lista(tabla_listas, [lista] if lista else [])}
SELECT b.archivo, b.etapa, COUNT(*) AS n,
  COUNTIF(NOT b.contacto_hoy) AS libre_hoy, COUNT(*) AS libre_envio,
  COUNTIF(NOT b.contacto_hoy AND b.cel IS NOT NULL) AS cel_hoy, COUNTIF(b.cel IS NOT NULL) AS cel_envio,
  COUNTIF(NOT b.contacto_hoy AND NOT {_sql_hay_tel_libre('th.tels')}) AS marcado_hoy
FROM base b JOIN i ON i.Contacto__c = b.cli
LEFT JOIN tu th ON th.cli = b.cli AND th.fecha = @hoy
{"JOIN xl ON xl.cli = b.cli" if lista else ""}
WHERE NOT b.f_acu_mes AND NOT b.f_pago_mes AND {cond}
GROUP BY 1, 2"""
    params = _params(hoy) + params + [bigquery.ScalarQueryParameter("envio", "DATE", fecha_envio(hoy))]
    if lista:
        params.append(bigquery.ArrayQueryParameter("listas", "STRING", [lista]))
    return [dict(f) for f in _correr(client, sql, params)]


def _cond_sql(cond, b: str = "b", ents: str = "p.ents") -> str:
    if cond == "todos":
        return "TRUE"
    if cond == "entidad":
        return f"{b}.entidad IN UNNEST(SPLIT({ents}, '|'))"
    if isinstance(cond, tuple):
        return f"{b}.mc BETWEEN {cond[1]} AND {cond[2]}"
    return f"{b}.{CAMPO_BANCO[cond]}"


def _sql_estrategia(b: str = "b", estr: str = "p.estr", ents: str = "p.ents") -> str:
    """Condición SQL de la estrategia del banco del pedido ('' = sin filtro: las propuestas)."""
    conds = {}
    for lista in BANCO.values():
        for i, _, _, c in lista:
            conds.setdefault(i, c)
    casos = " ".join(f"WHEN '{i}' THEN {_cond_sql(c, b, ents)}" for i, c in conds.items())
    propias = " ".join(f"WHEN '{i}' THEN TRUE" for i in PROPIAS)   # su condición va aparte (filtro / lista)
    return f"(CASE IFNULL({estr}, '') WHEN '' THEN TRUE {casos} {propias} ELSE FALSE END)"


def base_manual(client, hoy: date, archivo: str, etapa: str = "", abiertos_sql: str = "") -> list:
    """Clientes de un archivo × etapa (etapa '' = todas, para la tabla de estrategias) agrupados
    por etapa y por lo que mira el banco, con los libres para hoy (sin los contactados hoy) y para
    el día de envío, y cuántos de esos tienen celular. La página suma con esto lo que deja cada
    estrategia sin volver a BigQuery (~8 GB, ~10 s)."""
    # Nueva tarea no aparta clientes por estar en otra tarea ni por haberlos marcado: solo sale quien
    # tuvo contacto (jcdelgadillo 04/11/2026: «si no me contestó debería tenerlos libres»).
    libre_h = "NOT b.contacto_hoy"
    libre_e = "TRUE"
    sql = _sql_base(te.sql_cte_cliente(client, hoy)) + f""",
{_sql_abiertos(abiertos_sql)}
SELECT b.etapa, b.entidad AS ent, b.calentar AS cal, b.f_recien AS recien, b.f_otras AS otras, b.f_pos AS pos,
  b.f_vol AS vol, b.f_p1 AS p1, b.mc, b.f_sing AS sing, b.f_alto AS alto, b.f_caido AS caido, b.f_contesto AS contesto, COUNT(*) AS n,
  COUNTIF({libre_h}) AS libre_hoy, COUNTIF({libre_e}) AS libre_envio,
  COUNTIF({libre_h} AND b.cel IS NOT NULL) AS cel_hoy, COUNTIF({libre_e} AND b.cel IS NOT NULL) AS cel_envio
FROM base b LEFT JOIN abiertos a ON a.cli = b.cli
WHERE b.archivo = @archivo AND (@etapa = '' OR b.etapa = @etapa)
GROUP BY 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13"""
    params = _params(hoy) + [bigquery.ScalarQueryParameter("envio", "DATE", fecha_envio(hoy)),
                             bigquery.ScalarQueryParameter("archivo", "STRING", archivo),
                             bigquery.ScalarQueryParameter("etapa", "STRING", etapa)]
    return [dict(f) for f in _correr(client, sql, params)]


def dia_habil(d: date) -> bool:
    return d.weekday() != 6 and not hc.es_festivo(d)


MAX_COMBINADAS = 8   # estrategias del banco en una misma Nueva tarea


def tarea_manual(d: dict, hoy: date, grupo_de: dict, clave: str, campos: list = None) -> dict:
    """Propuesta (como las de proponer) de una Nueva tarea: d = {archivo, estrategias: [{etapa,
    estrategia, entidades}], filtros, lista, lista_nombre, canal, fecha, franja, registros,
    telefono, motivo} (o etapa / estrategia / entidades sueltas, como antes); grupo_de = {archivo:
    grupo}; clave = un id único; campos = campos_intradia (para el Filtro propio). Varias
    estrategias del banco (de una o varias etapas) van en la misma base, repartidas parejo
    (combinadas); el Filtro propio y la Base propia van solos. Lanza ValueError con el motivo si
    algo no cumple."""
    archivo = str(d.get("archivo") or "")
    if archivo not in grupo_de:
        raise ValueError("Elige una operación que tenga clientes hoy.")
    elegidas = d.get("estrategias") or [{"etapa": d.get("etapa"), "estrategia": d.get("estrategia"),
                                         "entidades": d.get("entidades")}]
    if not isinstance(elegidas, list) or not elegidas:
        raise ValueError("Elige la estrategia.")
    if len(elegidas) > MAX_COMBINADAS:
        raise ValueError(f"Máximo {MAX_COMBINADAS} estrategias en una tarea.")
    combinadas, vistas, filtros, lista = [], set(), [], ""
    for c in elegidas:
        c = c if isinstance(c, dict) else {}
        etapa, estr = str(c.get("etapa") or ""), str(c.get("estrategia") or "")
        if estr in PROPIAS and len(elegidas) > 1:
            raise ValueError("El Filtro propio y la Base propia van solos, sin otras estrategias.")
        if etapa not in BANCO and not (etapa == TODAS and estr in PROPIAS):
            raise ValueError("Elige la etapa.")
        banco = {i: nombre for i, nombre, _, _ in BANCO.get(etapa, [])}
        banco.update({i: n for i, (n, _) in PROPIAS.items()})
        if estr not in banco:
            raise ValueError("Elige una estrategia del banco de esa etapa.")
        ents = [str(e).strip().replace("|", "") for e in c.get("entidades") or [] if str(e).strip()]
        if estr == "entidad" and not ents:
            raise ValueError("Elige al menos una entidad.")
        if (etapa, estr) in vistas:
            continue
        vistas.add((etapa, estr))
        if estr == "filtro":
            filtros = validar_filtros(d.get("filtros"), campos or [])
        if estr == "excel":
            lista = str(d.get("lista") or "")
            if not re.fullmatch(r"[0-9a-f]{32}", lista):
                raise ValueError("Sube el Excel con los clientes.")
        nombre = ("Entidad " + " + ".join(ents) if estr == "entidad"
                  else "Filtro: " + describir_filtros(filtros) if estr == "filtro"
                  else "Excel " + (" ".join(str(d.get("lista_nombre") or "").split())[:80] or "propio") if estr == "excel"
                  else banco[estr])
        combinadas.append({"etapa": etapa, "estr": estr, "ents": "|".join(ents), "nombre": nombre})
    etapas_elegidas = {c["etapa"] for c in combinadas}
    solas = etapas_elegidas & set(SOLAS)
    if solas and len(etapas_elegidas) > 1:
        raise ValueError(f"{' y '.join(ETAPAS[e] for e in sorted(solas))} va sola: son clientes con acuerdo y "
                         "llamarlos junto con otras etapas puede ser contraproducente. Haz una tarea aparte.")
    canal = str(d.get("canal") or "")
    if canal not in TOPE_MANUAL:
        raise ValueError("El canal debe ser Predictivo, Audio o SMS.")
    if canal == "Predictivo" and any(c["estr"] == "calentar" for c in combinadas):
        raise ValueError("Renuente / No interesado nunca va a predictivo: usa SMS o audio.")
    envio = fecha_envio(hoy)
    try:
        fecha = date.fromisoformat(str(d.get("fecha") or ""))
    except ValueError:
        raise ValueError("La fecha no es válida.")
    if fecha not in (hoy, envio) or (fecha == hoy and not dia_habil(hoy)):
        raise ValueError(f"La tarea es para hoy (día hábil) o para el {envio:%d/%m}.")
    franja = str(d.get("franja") or "")
    if franja not in ("AM", "PM"):
        raise ValueError("Elige la franja AM o PM.")
    try:
        registros = int(d.get("registros") or 0)
    except (TypeError, ValueError):
        registros = 0
    if not 1 <= registros <= TOPE_MANUAL[canal]:
        raise ValueError(f"Registros entre 1 y {TOPE_MANUAL[canal]:,} para {canal}.".replace(",", "."))
    motivo = " ".join(str(d.get("motivo") or "").split())[:300]
    if len(motivo) < MIN_MOTIVO:
        raise ValueError("Escribe el motivo: queda guardado con la tarea.")
    etapas = list(dict.fromkeys(c["etapa"] for c in combinadas))
    estrategia = " · ".join(f"{ETAPAS.get(e, NOMBRE_TODAS)} · " + " + ".join(c["nombre"] for c in combinadas if c["etapa"] == e)
                            for e in etapas)[:300]
    uno = combinadas[0] if len(combinadas) == 1 else {"estr": "", "ents": ""}
    return {"id": f"{fecha.isoformat()}|{archivo}|manual-{clave}", "fecha": fecha.isoformat(), "franja": franja,
            "aprobable": True, "archivo": archivo, "grupo": grupo_de[archivo], "tipo": "manual", "etapas": etapas,
            "canal": canal, "registros": registros, "disponible": registros, "estrategia": estrategia, "nota": "",
            "telefonos": {}, "estr": uno["estr"], "ents": uno["ents"], "motivo": motivo,
            "combinadas": combinadas if len(combinadas) > 1 else [],
            "propia": uno["estr"] in PROPIAS, "filtros": filtros, "lista": lista}


# ─── Banco que itera: pruebas dentro de la misma base (sin BigQuery) ──────────
# Con una sola carga por operación y franja no caben varias tareas distintas, así que cada predictivo
# AM lleva dentro, además de la principal (el orden del ciclo, que sirve de control), una parte de la
# base (prueba_pct) repartida entre estrategias del banco que aún no tienen evidencia. Cada cliente
# queda etiquetado (columna Estrategia) y se mide contra la principal de su etapa. Una estrategia que
# le gana a la principal con significancia pasa a ir primero en la principal; si pierde o da igual,
# deja de probarse y entra la siguiente.
PRINCIPAL = "principal"
NO_PROBAR = ("toda", "entidad", "calentar", "contesto")   # no son una hipótesis: toda la etapa, a elección, sin predictivo
# Lo que la principal ya pone primero (ver el orden de _sql_base): no es una hipótesis nueva.
EN_LA_PRINCIPAL = {"venta": ("recien", "otras", "positivos"), "sin_contacto": ("voluntad", "m1"),
                   "perdidos": ("perdido_reciente",), "localizacion": ("alto_saldo",), "recuperacion": ("caido_3m",)}
MIN_MARCADOS_PRUEBA = 300                     # con menos, el veredicto es "faltan datos"
Z_SIGNIFICATIVO = 1.96                        # ≈ 95 %: con contacto de ~1,5 % un "20 % más" a ojo es ruido


def _z(c1: int, n1: int, c2: int, n2: int) -> float:
    """Prueba de dos proporciones (c1/n1 contra c2/n2)."""
    if not n1 or not n2:
        return 0.0
    p = (c1 + c2) / (n1 + n2)
    if p in (0, 1):
        return 0.0
    return (c1 / n1 - c2 / n2) / (p * (1 - p) * (1 / n1 + 1 / n2)) ** 0.5


def veredictos(filas: list) -> dict:
    """filas = [{etapa, estrategia, tareas, clientes, marcados, contactados, acuerdos}] →
    {etapa: [fila + pct, lift (× la principal), z, veredicto gana | pierde | igual | faltan, faltan]},
    la principal primero. El contacto es el de la tarea (en su campaña, ese día) sobre marcados."""
    out = {}
    for f in filas:
        out.setdefault(f["etapa"], []).append(dict(f))
    for etapa, lista in out.items():
        ctl = next((f for f in lista if f["estrategia"] == PRINCIPAL), None)
        for f in lista:
            f["pct"] = 100 * f["contactados"] / f["marcados"] if f["marcados"] else None
            f["acuerdos_100"] = 100 * f["acuerdos"] / f["contactados"] if f["contactados"] else None
            f["faltan"] = max(0, MIN_MARCADOS_PRUEBA - int(f["marcados"]))
            if f["estrategia"] == PRINCIPAL:
                f.update(lift=1.0, z=0.0, veredicto="control")
                continue
            if not ctl or not ctl["marcados"] or f["pct"] is None:
                f.update(lift=None, z=0.0, veredicto="faltan")
                continue
            base = ctl["contactados"] / ctl["marcados"]
            f["lift"] = (f["contactados"] / f["marcados"]) / base if base else None
            f["z"] = _z(f["contactados"], f["marcados"], ctl["contactados"], ctl["marcados"])
            if f["faltan"] or ctl["marcados"] < MIN_MARCADOS_PRUEBA:
                f["veredicto"] = "faltan"
            elif f["z"] >= Z_SIGNIFICATIVO:
                f["veredicto"] = "gana"
            elif f["z"] <= -Z_SIGNIFICATIVO:
                f["veredicto"] = "pierde"
            else:
                f["veredicto"] = "igual" if f["marcados"] >= 3 * MIN_MARCADOS_PRUEBA else "faltan"
        lista.sort(key=lambda f: (f["estrategia"] != PRINCIPAL, -(f["marcados"] or 0)))
    return out


def plan_pruebas(etapa: str, tablero: dict, n: int) -> tuple:
    """([estrategias a probar en esa etapa], estrategia que va primero en la principal o '').
    Se prueban las que aún no tienen veredicto, las de menos marcados primero (en el orden del
    banco); la que ganó con más ventaja va primero en la principal."""
    filas = {f["estrategia"]: f for f in (tablero or {}).get(etapa, [])}
    # Solo estrategias del banco: una base propia (excel, filtro) puede ganar en el tablero, pero no
    # se puede poner «primero» en la principal (y no tiene nombre en el banco → KeyError en /api/ciclo).
    del_banco = {i for i, _, _, _ in BANCO.get(etapa, [])}
    ganadoras = sorted((f for f in filas.values() if f.get("veredicto") == "gana" and f["estrategia"] in del_banco),
                       key=lambda f: -(f["lift"] or 0))
    pref = ganadoras[0]["estrategia"] if ganadoras else ""
    cands = [i for i, _, _, _ in BANCO.get(etapa, []) if i not in NO_PROBAR and i not in EN_LA_PRINCIPAL.get(etapa, ())
             and filas.get(i, {}).get("veredicto", "faltan") == "faltan"]
    cands.sort(key=lambda i: filas.get(i, {}).get("marcados", 0))   # sort estable: empate = orden del banco
    return cands[:max(0, n)], pref


def _con_pruebas(p: dict, tablero: dict, ajustes: dict, pruebas: bool = True) -> dict:
    """Agrega a una propuesta de predictivo la estrategia que va primero en cada etapa y, si
    pruebas, las pruebas de su etapa principal (la que más aporta), con su cupo."""
    nombre = {i: n for lista in BANCO.values() for i, n, _, _ in lista}
    p["pref"] = {}
    for e in p["etapas"]:
        if e in BANCO:
            pref = plan_pruebas(e, tablero, 0)[1]
            if pref:
                p["pref"][e] = pref
    pct = float(ajustes.get("prueba_pct") or 0)
    etapas = [e for e in p["etapas"] if e in BANCO and p["toma"].get(e)]
    if pruebas and pct > 0 and etapas:
        e = max(etapas, key=lambda x: p["toma"][x])
        estrs = plan_pruebas(e, tablero, int(ajustes.get("pruebas_por_tarea") or 0))[0]
        cupo = int(p["toma"][e] * pct / 100 / len(estrs)) if estrs else 0
        if cupo >= 50:
            p["pruebas"] = {"etapa": e, "estrs": estrs, "cupo": cupo}
            p["estrategia"] += " · prueba: " + ", ".join(nombre[s] for s in estrs) + f" ({nf_entero(cupo)} c/u)"
            p.setdefault("extra_estr", []).append(
                f"Prueba dentro de la base: {nf_entero(cupo)} clientes por cada estrategia — " + ", ".join(nombre[s] for s in estrs)
                + " — para medirlas contra el orden de siempre.")
    if p["pref"]:
        p["estrategia"] += " · primero: " + ", ".join(nombre[s] for s in p["pref"].values())
        p.setdefault("extra_estr", []).append("Van primero (ganaron en pruebas anteriores): "
                                              + ", ".join(nombre[s] for s in p["pref"].values()) + ".")
    return p


def nf_entero(n: int) -> str:
    return f"{int(n):,}".replace(",", ".")


def _intercalar(listas: list) -> list:
    """Une varias listas repartiendo cada una parejo a lo largo del resultado (el predictivo marca de
    arriba hacia abajo y muchas veces no termina: así cada estrategia se marca en la misma
    proporción, a cualquier hora que se corte)."""
    marcadas = [((i + 0.5) / len(l), k, x) for k, l in enumerate(listas) if l for i, x in enumerate(l)]
    return [x for _, _, x in sorted(marcadas, key=lambda t: (t[0], t[1]))]


# ─── Bases ───────────────────────────────────────────────────────────────────

COLUMNAS = ["Contacto__c", "Telefono", "Operado_Por__c", "Etapa", "Bloque", "Origen", "Alterno_1", "Alterno_2",
            "Telefonos", "Estrategia"]   # lo que se guarda por cliente; Estrategia = la del banco que lo trajo


def telefonos_de(texto: str) -> dict:
    """'uc=300…;t1=310…' (columna Telefonos) → {uc: 300…, t1: 310…}."""
    return dict(x.split("=", 1) for x in (texto or "").split(";") if "=" in x)


def armar(client, hoy: date, props: list, abiertos_sql: str = "", telefonos: dict = None,
          nc: dict = None, tabla_listas: str = "", usados_sql: str = "", puntajes: str = "",
          excluir: str = "") -> dict:
    """{id de propuesta: DataFrame(COLUMNAS)} para las propuestas pedidas. telefonos = {id: opción
    de TELEFONOS} (por defecto recomendado); nc = {archivo: [{cli, operador, etapa, tels}]} =
    no contactados de la mañana (vienen de las bases guardadas). abiertos_sql = CTEs de los clientes
    en tareas (ciclo_bq.sql_abiertos): no entran mientras su tarea los bloquee (hasta >= fecha de la
    propuesta), salvo los positivos de la mañana que no estén en una tarea PM de hoy; un cliente va a una sola propuesta (gana la
    primera de la lista) y sin el teléfono pedido no entra. Las tareas manuales (Nueva tarea) no
    apartan por otras tareas: solo por contacto. Filtro propio y Base propia (propia):
    de su etapa o de todas, sin acuerdos ni pagos del mes, Renuente / No interesado incluidos, sin
    apartar al cliente por otras tareas ni por haberlo marcado; tabla_listas = las listas de los
    Excel (ciclo_bq). Con usados_sql (sql_telefonos_usados), en las llamadas propias y en las de
    opción CAMBIO_TEL va primero un teléfono sin llamada ese día y, si no le queda, el de siempre
    (Origen dice «cambio» cuando se cambió). puntajes = tabla del modelo de contacto de hoy
    (ciclo_bq.tabla_puntajes; vacío = sin modelo): en ETAPAS_MODELO entran primero los clientes más
    probables de dar el primer contacto del mes y los sin puntaje van al final, en el orden de siempre;
    salvo los grupos control (regla de siempre) y explora (al azar) de grupo_modelo, que entran en su
    proporción repartidos parejo.
    excluir = tabla con una columna valor (ciclo_bq.guardar_excluidos): no entra el cliente cuyo
    Contacto__c o alguno de sus teléfonos esté ahí (el agente del marcador: lo que Comercial ya cargó
    hoy), y se escoge entre los que quedan para que la base se llene."""
    telefonos, nc = telefonos or {}, nc or {}
    cal_de = lambda p: (bool(p.get("propia")) or p["tipo"] == "calentar" or p.get("estr") == "calentar"
                        or bool(p.get("calentar")) or partes_medida(p["tipo"])[1] == CALENTAR_MEDIDA)
    # Varias propuestas pueden tomar de la misma etapa: cada una lee lo de todas (no se repite un cliente).
    juntas = {}
    for p in props:
        for e in p["etapas"]:
            clave = (p["archivo"], e, cal_de(p))
            juntas[clave] = juntas.get(clave, 0) + p["registros"]
    pedidos, filtros_sql, filtros_par = [], [], []
    for orden, p in enumerate(props):
        cal = cal_de(p)
        filtro = ""
        if p.get("filtros"):
            filtro = f"f{len(filtros_sql)}"
            cond, par = sql_filtros(p["filtros"], filtro)
            filtros_sql.append(f"WHEN '{filtro}' THEN {cond}")
            filtros_par += par
        # Nueva tarea con varias estrategias: un pedido por cada una (su etapa y su condición).
        for j, c in enumerate(p.get("combinadas") or []):
            pedidos.append({"id": p["id"], "orden": orden, "fecha": date.fromisoformat(p["fecha"]),
                            "archivo": p["archivo"], "etapa": c["etapa"], "pos": j, "calentar": c["estr"] == "calentar",
                            "limite": p["registros"] + 50, "tel": telefonos.get(p["id"], p.get("tel_def", "recomendado")),
                            "cel": p["canal"] == "SMS", "tarde": p["fecha"] == hoy.isoformat(),
                            "estr": c["estr"], "ents": c["ents"], "tag": c["estr"], "pref": "",
                            "propia": False, "manual": True, "filtro": "", "lista": "", "solo": ""})
        for j, e in enumerate([] if p.get("combinadas") else p["etapas"]):
            if e == "nc_manana":
                continue
            pedidos.append({"id": p["id"], "orden": orden, "fecha": date.fromisoformat(p["fecha"]),
                            "archivo": p["archivo"], "etapa": e, "pos": j,
                            "calentar": cal, "limite": juntas[(p["archivo"], e, cal)] + 50 + 2 * sum(
                                (p.get("pruebas") or {}).get("cupo", 0) for _ in (p.get("pruebas") or {}).get("estrs", [])),
                            "tel": telefonos.get(p["id"], p.get("tel_def", "recomendado")), "cel": p["canal"] == "SMS",
                            # la tarde y las tareas manuales de hoy no toman a quien ya contestó hoy
                            "tarde": p["tipo"].startswith("tarde") or ((p["tipo"] == "manual" or es_medida(p["tipo"]))
                                                                       and p["fecha"] == hoy.isoformat()),
                            "estr": p.get("estr", ""), "ents": p.get("ents", ""),
                            "tag": p.get("estr") or PRINCIPAL, "pref": (p.get("pref") or {}).get(e, ""),
                            "propia": bool(p.get("propia")), "manual": p["tipo"] == "manual",
                            "filtro": filtro, "lista": p.get("lista", ""), "solo": p.get("solo", "")})
        # Pruebas del banco: piden su cupo en la etapa principal; van antes (pos -1) para que el
        # cliente que cumple la estrategia quede etiquetado con ella y no en la principal.
        pr = p.get("pruebas") or {}
        for estr in pr.get("estrs", []):
            pedidos.append({"id": p["id"], "orden": orden, "fecha": date.fromisoformat(p["fecha"]),
                            "archivo": p["archivo"], "etapa": pr["etapa"], "pos": -1, "calentar": False,
                            "limite": pr["cupo"] + 50, "tel": telefonos.get(p["id"], "recomendado"),
                            "cel": p["canal"] == "SMS", "tarde": False, "estr": estr, "ents": "", "tag": estr, "pref": "",
                            "propia": False, "manual": False, "filtro": "", "lista": "", "solo": ""})
    cols = ["id", "orden", "pos", "sms", "libre", "bloque", "cli", "operador", "etapa", *ORDEN_TEL, "rk", "tag"]
    df = pd.DataFrame(columns=cols)
    if pedidos:
        elegido = _sql_tel_elegido()
        # grupos del modelo (control / explora / modelo) solo en su etapa pedida una por una; el resto, uno solo
        g = sql_grupo_modelo("b.cli", "@hoy")
        grupo = (f"IF(p.etapa = b.etapa AND b.etapa IN UNNEST(@etapas_modelo) AND NOT {sql_fuera_modelo('b.operador')}, "
                 f"{g}, 'todos')")
        azar = "FARM_FINGERPRINT(CONCAT(b.cli, CAST(@hoy AS STRING)))"
        modelo_pct = 100 - CONTROL_PCT - EXPLORA_PCT
        proporcion = (f"(CASE {grupo} WHEN 'control' THEN {CONTROL_PCT / 100} WHEN 'explora' THEN {EXPLORA_PCT / 100} "
                      f"WHEN 'modelo' THEN {modelo_pct / 100} ELSE 1 END)")
        listas = sorted({d["lista"] for d in pedidos if d["lista"]})
        orden_todas = "CASE b.etapa " + " ".join(f"WHEN '{e}' THEN {k}" for k, e in enumerate(ORDEN_TODAS)) + " ELSE 9 END"
        sql = _sql_base(te.sql_cte_cliente(client, hoy)) + f""",
pedidos AS (SELECT * FROM UNNEST(@pedidos)),
{_sql_abiertos(abiertos_sql)},
{_sql_lista(tabla_listas, listas)}{f""",
fuera AS (SELECT DISTINCT valor FROM `{excluir}`)""" if excluir else ""}
SELECT p.id, p.orden, p.pos, p.cel AS sms, p.etapa = 'pos_manana' AS libre, p.etapa AS bloque, b.cli, b.operador, b.etapa,
  {", ".join("b." + t for t in ORDEN_TEL)},
  ROW_NUMBER() OVER (PARTITION BY p.id, p.etapa, p.tag{", " + grupo if puntajes else ""}
    ORDER BY IF(p.etapa = '{TODAS}', {orden_todas}, 0), IF(p.pref != '' AND {_sql_estrategia(estr="p.pref")}, 0, 1),
      IF(p.estr = 'contesto', DATETIME_DIFF(DATETIME '2100-01-01', IFNULL(b.f_lc, DATETIME '2000-01-01'), SECOND), 0),
      {f"IF({grupo} = 'modelo', -IFNULL(s.p, -1), 0), IF({grupo} = 'explora', {azar}, 0)," if puntajes else ""}
      b.k1, b.k2, b.cli){f" / {proporcion}" if puntajes else ""} AS rk, p.tag
FROM base b JOIN pedidos p ON p.archivo = b.archivo
  AND IF(p.etapa = 'pos_manana',
         b.pos_hoy AND NOT b.contacto_hoy AND NOT b.calentar AND b.etapa IN UNNEST(@orden_pred)
           AND (p.solo = '' OR b.etapa IN UNNEST(SPLIT(p.solo, '|'))),
         IF(p.propia, (IF(p.etapa = '{TODAS}', b.etapa IN UNNEST(@orden_todas), p.etapa = b.etapa)) AND (p.calentar OR NOT b.calentar),
            p.etapa = b.etapa AND (b.etapa != 'venta' OR b.calentar = p.calentar)))
  AND {_sql_estrategia()}
{"JOIN i ON i.Contacto__c = b.cli" if filtros_sql else ""}
LEFT JOIN abiertos a ON a.cli = b.cli
LEFT JOIN xl ON xl.lista = p.lista AND xl.cli = b.cli
{f"LEFT JOIN `{puntajes}` s ON s.Contacto__c = b.cli AND s.fecha = @hoy" if puntajes else ""}
WHERE NOT (p.tarde AND b.contacto_hoy)
  {"AND NOT EXISTS (SELECT 1 FROM UNNEST([b.cli, " + ", ".join("b." + t for t in ORDEN_TEL) + "]) v JOIN fuera ON fuera.valor = v)" if excluir else ""}
  AND (NOT p.propia OR (NOT b.f_acu_mes AND NOT b.f_pago_mes))
  AND (p.lista = '' OR xl.cli IS NOT NULL)
  AND {"(CASE p.filtro " + " ".join(filtros_sql) + " ELSE TRUE END)" if filtros_sql else "TRUE"}
  AND (p.cel OR p.propia OR p.manual OR a.cli IS NULL OR a.hasta < p.fecha OR (p.etapa = 'pos_manana' AND NOT a.pm_hoy))
  AND IF(p.propia, IF(p.cel, b.cel, b.telefono) IS NOT NULL,
         {elegido} IS NOT NULL AND (NOT p.cel OR STARTS_WITH({elegido}, '3')))
QUALIFY rk <= p.limite"""
        tipos = (("id", "STRING"), ("orden", "INT64"), ("fecha", "DATE"), ("archivo", "STRING"), ("etapa", "STRING"), ("pos", "INT64"),
                 ("calentar", "BOOL"), ("limite", "INT64"), ("tel", "STRING"), ("cel", "BOOL"), ("tarde", "BOOL"),
                 ("estr", "STRING"), ("ents", "STRING"), ("tag", "STRING"), ("pref", "STRING"),
                 ("propia", "BOOL"), ("manual", "BOOL"), ("filtro", "STRING"), ("lista", "STRING"), ("solo", "STRING"))
        valores = [bigquery.StructQueryParameter(None, *[bigquery.ScalarQueryParameter(k, t, d[k]) for k, t in tipos])
                   for d in pedidos]
        params = _params(hoy) + [bigquery.ArrayQueryParameter("pedidos", "STRUCT", valores),
                                 bigquery.ArrayQueryParameter("orden_pred", "STRING", list(ORDEN_PRED)),
                                 bigquery.ArrayQueryParameter("orden_todas", "STRING", list(ORDEN_TODAS)), *filtros_par]
        if listas:
            params.append(bigquery.ArrayQueryParameter("listas", "STRING", listas))
        if puntajes:
            params.append(bigquery.ArrayQueryParameter("etapas_modelo", "STRING", list(ETAPAS_MODELO)))
        df = _correr(client, sql, params).to_dataframe()
    extra = []
    for orden, p in enumerate(props):
        if "nc_manana" in p["etapas"]:
            j = p["etapas"].index("nc_manana")
            solo = set(filter(None, (p.get("solo") or "").split("|")))   # solo los de las etapas de esta tarea
            extra += [{"id": p["id"], "orden": orden, "pos": j, "sms": False, "libre": True, "bloque": "nc_manana", "cli": f["cli"],
                       "operador": f["operador"], "etapa": f["etapa"], **f["tels"], "rk": rk, "tag": PRINCIPAL}
                      for rk, f in enumerate([f for f in nc.get(p["archivo"], []) if not solo or f["etapa"] in solo], 1)]
    if extra and excluir:   # los no contactados de la mañana no pasan por la consulta: se quitan aquí
        fuera = {r["valor"] for r in client.list_rows(excluir, selected_fields=[bigquery.SchemaField("valor", "STRING")])}
        extra = [f for f in extra if not ({f["cli"], *(str(f.get(t) or "") for t in ORDEN_TEL)} & fuera)]
    if extra:
        df = pd.concat([df, pd.DataFrame(extra, columns=cols)], ignore_index=True)
    if df.empty:
        return {}
    # Un cliente va a una sola llamada y a un solo SMS (el SMS puede acompañar a la llamada).
    df = df.sort_values(["orden", "pos", "rk"]).drop_duplicates(["sms", "cli"])
    por_id = {p["id"]: p for p in props}
    cambian = [p for p in props if p["canal"] != "SMS"
               and (p.get("propia") or telefonos.get(p["id"], p.get("tel_def", "recomendado")) in CAMBIO_TEL)]
    ids_cambian = {p["id"] for p in cambian}
    usados_de = telefonos_usados(client, usados_sql, hoy, [p["fecha"] for p in cambian]) if usados_sql and cambian else {}
    salida = {}
    for pid, g in df.groupby("id", sort=False):
        p = por_id[pid]
        opcion = telefonos.get(pid, p.get("tel_def", "recomendado"))
        cupo = (p.get("pruebas") or {}).get("cupo", 0)
        pruebas, principal, sobran, por_estr = {}, [], [], {}
        for r in g.to_dict("records"):
            tels = {c: str(r[c]) for c in ORDEN_TEL if isinstance(r.get(c), str) and r[c]}
            tel, origen, alternos = elegir_telefono(tels, opcion, p["canal"] == "SMS")
            usados = usados_de.get((r["cli"], p["fecha"])) if pid in ids_cambian else None
            if tel and usados and tel in usados:
                # ese número ya tiene una llamada ese día: otro del cliente, si lo hay
                sin_usar = {c: t for c, t in tels.items() if t not in usados}
                for op in ((opcion, "recomendado") if p.get("propia") else (opcion,)):
                    otro, o2, a2 = elegir_telefono(sin_usar, op)
                    if otro:
                        tel, origen, alternos = otro, f"{o2} · cambio: el otro ya se marcó hoy", a2
                        break
            if not tel and p.get("propia"):   # la propia no deja a nadie por fuera por el teléfono pedido
                tel, origen, alternos = elegir_telefono(tels, "recomendado", p["canal"] == "SMS")
            if not tel:
                continue
            tag = r.get("tag") or PRINCIPAL
            fila = [r["cli"], tel, r["operador"], ETAPAS.get(r["etapa"], r["etapa"]),
                    NOMBRES.get(r["bloque"], r["bloque"]), origen, *(alternos + ["", ""])[:2],
                    ";".join(f"{c}={t}" for c, t in tels.items()), tag]
            if r["pos"] == -1:   # prueba: hasta su cupo; lo que sobra queda para completar al final
                (pruebas.setdefault(tag, []) if len(pruebas.get(tag, [])) < cupo else sobran).append(fila)
            else:
                principal.append(fila)
                por_estr.setdefault(r["pos"], []).append(fila)
        if p.get("combinadas"):   # varias estrategias: repartidas parejo a lo largo de la base
            principal = _intercalar([por_estr[k] for k in sorted(por_estr)])
        n_pruebas = sum(len(x) for x in pruebas.values())
        principal = principal[:max(0, p["registros"] - n_pruebas)]
        principal += [f[:-1] + [PRINCIPAL] for f in sobran][:max(0, p["registros"] - n_pruebas - len(principal))]
        filas = _intercalar([principal, *pruebas.values()]) if pruebas else principal
        salida[pid] = pd.DataFrame(filas[:p["registros"]], columns=COLUMNAS)
    return salida


def excel(tarea: dict, filas: list) -> bytes:
    """Excel de una tarea: hoja Base (Contacto__c, Telefono), Detalle y Tarea."""
    df = pd.DataFrame(filas)
    df.columns = COLUMNAS[:df.shape[1]] if not df.empty else []
    df = df.reindex(columns=COLUMNAS).fillna("")
    salida = io.BytesIO()
    with pd.ExcelWriter(salida) as w:
        df[["Contacto__c", "Telefono"]].to_excel(w, sheet_name="Base", index=False)
        df.drop(columns=["Telefonos"]).to_excel(w, sheet_name="Detalle", index=False)
        pd.DataFrame([{"Tarea": tarea["nombre"], "Canal": tarea["canal"],
                       "Franja": {"AM": "Mañana", "PM": "Tarde"}.get(tarea.get("franja"), ""),
                       "Teléfono a marcar": TELEFONOS.get(tarea.get("telefono") or "recomendado", ""),
                       "Estrategia": tarea["estrategia"], "Envío": tarea["fecha_envio"],
                       "Aprobada por": tarea["usuario"], "Registros": len(df)}]).to_excel(w, sheet_name="Tarea", index=False)
    return salida.getvalue()


_MESES_NOMBRE = {"ENE": 1, "FEB": 2, "MAR": 3, "ABR": 4, "MAY": 5, "JUN": 6, "JUL": 7, "AGO": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DIC": 12}


def dia_del_nombre(nombre: str, hoy: date):
    """El día que trae el nombre de una campaña («… - 29 OCT», como lo pone Cargar), o None. Sirve
    para no pegarle a las tareas de hoy una campaña de mañana cargada hoy (28/10/2026: las AM del 29
    quedaron en las tareas del 28 porque el formulario llevaba Día inicio = hoy)."""
    m = re.search(r"\b(\d{1,2})\s*(ENE|FEB|MAR|ABR|MAY|JUN|JUL|AGO|SEP|OCT|NOV|DIC)\b", (nombre or "").upper())
    if not m:
        return None
    mes, dia = _MESES_NOMBRE[m.group(2)], int(m.group(1))
    anio = hoy.year + (1 if mes < hoy.month - 6 else -1 if mes > hoy.month + 6 else 0)
    try:
        return date(anio, mes, dia)
    except ValueError:
        return None


def nombre_tarea(p: dict) -> str:
    if p["tipo"] == "manual":
        return f"{p['archivo']} · {'Mañana' if p['franja'] == 'AM' else 'Tarde'} · {p['estrategia']} · {p['canal']} (manual)"[:200]
    if es_medida(p["tipo"]):
        _, e, franja = partes_medida(p["tipo"])
        etapa = NOMBRE_CALENTAR if e == CALENTAR_MEDIDA else ETAPAS.get(e, e)
        return f"{p['archivo']} · {'Mañana' if franja == 'AM' else 'Tarde'} · {etapa} · {p['canal']} (a la medida)"
    if p["tipo"] == "localizacion":
        return f"{p['archivo']} · {ETAPAS['localizacion']} · IVR mudo (barrido)"
    if p["tipo"] == "localizacion_final":
        return f"{p['archivo']} · {ETAPAS['localizacion']} con un teléfono que contestó · Predictivo"
    reales = [e for e in p["etapas"] if e not in BLOQUES] or p["etapas"]
    etapas = NOMBRES[reales[0]] + (" (completada con la etapa anterior)" if len(reales) > 1 else "")
    if p["tipo"] == "calentar":
        etapas = NOMBRE_CALENTAR
    franja = ""
    if p["tipo"].startswith(("pred", "tarde")):
        franja = "Mañana · " if p["tipo"].startswith("pred") else "Tarde · "
    k = "".join(ch for ch in p["tipo"].split("_")[0] if ch.isdigit())
    numero = f" {k}" if p["tipo"].startswith(("pred", "tarde")) and k != "1" else ""
    return f"{p['archivo']} · {franja}{etapas} · {p['canal']}{numero}"


def descripcion_tarea(t: dict) -> dict:
    """Lo que dice la tarea en el Ciclo, para el correo con los clientes de su campaña:
    titulo = «Mañana · Venta + Sin contacto · Predictivo» (su nombre sin la operación) y
    detalle = «Venta + Sin contacto · Recién localizados → …» (sus etapas y su estrategia)."""
    archivo, nombre = t.get("archivo") or "", t.get("nombre") or ""
    titulo = nombre[len(archivo) + 3:] if nombre.startswith(f"{archivo} · ") else nombre
    etapas = " + ".join(NOMBRES.get(e, e) for e in t.get("etapas") or [] if e)
    return {"titulo": titulo, "detalle": " · ".join(x for x in (etapas, t.get("estrategia")) if x)}


# ─── Carga desde Omnic (botón «Cargar») ──────────────────────────────────────

CODIGO_NOMBRE = {"DIGITAL": "DIGITAL", "RBK": "RBK", "MANTENIMIENTO": "MANTO", "JURIDICO": "JUD", "RECAUDO": "RECAUDO"}
ETIQUETA_NOMBRE = {"calentar": "CALENTAR", "perdidos": "PERD", "localizacion": "MUDO", "localizacion_final": "LOCFINAL", "venta_audio": "VENTA",
                   "sin_contacto_audio": "SINCONT", "sin_contacto_sms": "SINCONT", "perdidos_sms": "PERD",
                   "sin_contacto_doble": "SINCONT", "perdidos_doble": "PERD",
                   "recaudo_doble": "RECORDATORIO", "recaudo_pred": "RECAUDO", "recuperacion_audio": "RECUP",
                   "recuperacion_sms": "RECUP",
                   "recaudo": "RECAUDO", "recuperacion": "RECUP"}
# Predictivo: franja + etapa principal (desde 05/11/2026 hay una tarea por etapa principal en cada franja).
CODIGO_ETAPA = {"venta": "VENTA", "sin_contacto": "SINC", "perdidos": "PERD", "localizacion": "LOC",
                "recaudo": "RECAUDO", "recuperacion": "RECUP"}
PREFIJO_MARCADOR = {"audio": "IVR", "doble_via": "IVR DOBLE VIA", "predictivo": "PREDICTIVO"}   # = estaq_service.PREFIJO_NOMBRE
LARGO_NOMBRE = 45 - len(" - 27 OCT")                              # EstaQ guarda 45; Enviar agrega el día


def _codigo_nombre(archivo: str) -> str:
    """Código de la operación en el nombre, para que aviso_campanas.operacion_por_nombre la
    reconozca (el correo con los clientes va al líder). Externos: SATELITE + operador corto."""
    if archivo in CODIGO_NOMBRE:
        return CODIGO_NOMBRE[archivo]
    corto = re.sub(r"^QNT_", "", archivo).replace("_BPO", "").replace("_TECH", "").replace("_", "")
    return f"SATELITE {corto[:9]}"


def plan_carga(t: dict) -> dict:
    """Cómo cargar una tarea aprobada (dict de ciclo_bq) desde Omnic: pantalla de Enviar, tipo de
    marcado, partes (audio en campañas de hasta AUDIO_CAMPANA), nombre de cada parte (con
    ANALITICA y el código de la operación: entra a la Bitácora y el correo va al líder) y si se
    excluyen los ya cargados hoy (en la tarde NO: sus no contactados ya se cargaron en la mañana)."""
    tipo = t["propuesta_id"].split("|")[-1]
    sms = t["canal"] == "SMS"
    marcado = {"Audio": "audio", "Doble vía": "doble_via"}.get(t["canal"], "predictivo")
    etapa = next((e for e in (t["etapas"] or []) if e in CODIGO_ETAPA), "")
    if es_medida(tipo):   # a la medida: predictivo como el del grupo; lo demás por su etapa
        e = partes_medida(tipo)[1]
        tipo = ("pred" if t["canal"] == "Predictivo" else "calentar" if e == CALENTAR_MEDIDA
                else "recaudo_doble" if t["canal"] == "Doble vía" else e)
        tipo = {"sin_contacto": "sin_contacto_audio", "venta": "venta_audio"}.get(tipo, tipo)
    if tipo.startswith("manual"):   # Nueva tarea: la etiqueta sale de su etapa
        tipo = "pred" if t["canal"] == "Predictivo" else ("calentar" if "Renuente" in (t["estrategia"] or "") else etapa)
    etiqueta = (f"{t['franja']} {CODIGO_ETAPA[etapa]}" if etapa else t["franja"]) if tipo.startswith(("pred", "tarde"))         else ETIQUETA_NOMBRE.get(tipo, tipo.upper())
    tam = {"Audio": AUDIO_CAMPANA, "Doble vía": DOBLE_VIA_MAX}.get(t["canal"], max(1, t["registros"]))
    n = max(1, -(-t["registros"] // tam))
    codigo = _codigo_nombre(t["archivo"])
    # Nombre completo pedido para EstaQ (pedido JSON «nombre_estaq», p. ej. tareas de Terminator;
    # jcdelgadillo 13/11/2026: «resumiste el nombre demasiado»): va tal cual, sin el prefijo
    # PREDICTIVO/IVR, como los nombres que el equipo pone a mano.
    try:
        propio = (json.loads(t.get("pedido") or "{}") or {}).get("nombre_estaq") or ""
    except (ValueError, TypeError, AttributeError):
        propio = ""
    partes = []
    for k in range(1, n + 1):
        sufijo = f" P{k}" if n > 1 else ""
        if propio:
            nombre = f"{propio.upper().strip()}{sufijo}"
        elif sms:
            nombre = f"CICLO {codigo} {etiqueta} ANALITICA{sufijo}"
        else:
            largo = LARGO_NOMBRE - len(PREFIJO_MARCADOR[marcado]) - 1
            nombre = f"{codigo} ANALITICA {etiqueta}{sufijo}"
            if len(nombre) > largo:
                nombre = f"{codigo} ANA {etiqueta}{sufijo}"
            if len(nombre) > largo:
                nombre = f"{codigo[:largo - len(etiqueta + sufijo) - 5].strip()} ANA {etiqueta}{sufijo}"
        desde = (k - 1) * tam
        partes.append({"parte": k, "desde": desde, "hasta": min(t["registros"], desde + tam),
                       "registros": min(t["registros"], desde + tam) - desde, "nombre": nombre,
                       "sin_prefijo": bool(propio)})
    return {"tarea_id": t["id"], "tarea": t["nombre"], "canal": t["canal"], "franja": t["franja"],
            "pantalla": "/config-sms" if sms else "/ivr/campanas", "tipo_marcado": None if sms else marcado,
            "operacion": t["grupo"] if t["grupo"] in GRUPOS else "SATELITES",
            "excluir_ya_cargados": t["franja"] != "PM", "fecha_envio": t["fecha_envio"], "partes": partes}
