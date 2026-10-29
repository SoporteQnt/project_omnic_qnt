"""
inbound.py — canal Inbound (Tablero y Positivos).

Inbound = el cliente llama a la línea. Reglas validadas por jtortiz (19-20/10/2026):
  - Llamadas: QNT_Comercial.inbound_qnt (vista sobre la base del IVR), TODAS las opciones
    del menú y todas las colas (desde 21/10/2026; antes solo skill 9057 opción 1). Una fila
    por llamada (id_llamada único). La vista y Operacion_Analitica.inbound_qnt dan lo mismo.
  - Cada llamada lleva su motivo (la opción: Negociación, Información, Pago, PQRS, Asesor
    directo, Colgó en el menú), su cola (el skill, con nombre), el estado del cliente al
    llamar y su TIPO DE ATENCIÓN, que decide cómo se mide (definido por jtortiz 21/10/2026):
      · Cobro: cliente sin acuerdo que llegó a un agente (cualquier opción) → acuerdos.
      · Seguimiento de acuerdo: con acuerdo vigente o pagado pendiente de paz y salvo.
      · Servicio al cliente: paz y salvo o fuera de cartera (Canal_Directo_Personas) →
        solo atención (los agentes de PQRS casi no registran gestión).
      · Sin agente: Pago (audio de canales de pago), colgó en el menú u otra opción →
        solo conteo.
    Estado del cliente: operador de la llamada PAZ_SALVO / Canal_Directo_Personas; si no,
    sus acuerdos anteriores al día de la llamada (Acuerdo_Pago__c, última versión): PAGADO
    PTE PYS → pagado; VIGENTE o PENDIENTE APROBACION → vigente; si no, sin acuerdo. Ojo:
    Salesforce guarda el estado ACTUAL del acuerdo, no el del día de la llamada (un acuerdo
    vigente al llamar que hoy está pagado cae en "pagado"; los dos van a Seguimiento).
    Tablero, Positivos y Excel muestran Cobro por defecto. Sep-oct 2026: unas 7.100
    llamadas, ~2.600 de cobro (50 % de esos clientes hace acuerdo en 7 días).
  - Contestada: el campo agente trae el nombre del asesor ("no contestada" = nadie
    atendió). Dentro de la opción 1 no aparecen "cliente cuelga" ni "audio
    pregrabado" (la vista los escribe solo sin opción). Tipos de pérdida, por
    cuelgue/horario: fuera de horario, nadie la tomó (Time_out), colgó esperando en
    cola (Abandono) y colgó en el menú (Abandono_flujo).
  - Qué pasó en la llamada: MySql.qnt_GestionOportunidad (misma gestión que
    Gestion_Oportunidad__c, en hora Colombia), la primera gestión del cliente ese
    día desde 5 min antes de la llamada, con CUALQUIER etiqueta (el 94 % viene como
    LLAMADA INBOUND; otras llegan como OUTBOUND, MARCADOR o WhatsApp).
  - No se usa ges_canal = 'LLAMADA INBOUND' ni Canal_Ult_Contacto del intradía para
    contar llamadas: los agentes de la línea etiquetan así también sus llamadas de
    salida (84 % de esos clientes nunca llamaron) y Canal_Ult_Contacto copia esa
    etiqueta (septiembre: 12 % con llamada real ese día).
  - Llamada perdida: o la devolvieron (gestión del cliente después de la llamada y
    ANTES de que él volviera a llamar), o el cliente volvió a llamar primero, o nadie
    lo buscó en 7 días. Antes se contaba como devolución la gestión de la llamada que
    el mismo cliente volvía a hacer (sep-oct 2026: 165 de 345 "devoluciones").
  - Qué hizo llamar al cliente (disparador): el último toque antes de la llamada en
    los 7 días anteriores: SMS entregado (Mensajeria.Mensajeria_SMS, nombre de campaña
    como SMS › Positivos) o IVR contestado (SalesForce.Campanas_Marcador). Email no:
    Mensajeria.Email no tiene sep/oct 2026. Los SMS se cargan al día siguiente, así
    que las llamadas de hoy todavía no tienen su SMS.
  - Resolución en el primer contacto: llamada contestada sin otra llamada del mismo
    cliente en los 7 días siguientes.
  - Operador = el de la llamada (inbound_qnt.operador): el 10 % cambia de operación
    en el mes. Perfil (barridos, localizado, saldo) = intradía del mes de la llamada
    (meses cerrados: Tablas_Mensuales.Campanas_intradia_AAAA_MM).
  - Acuerdo: SalesForce.Acuerdo_Pago__c (última versión de cada Id, sin ANULADO) del
    día de la llamada a 7 días después. Pago: SalesForce.Registro_Pago__c (última
    versión, sin ANULADO, valor > 0), misma ventana. La tabla de acuerdos llega con
    un día de atraso: las llamadas de los últimos 8 días aún no cierran su ventana.
  - Agentes necesarios: Erlang C por día de la semana y hora, con nivel de servicio
    80 % contestado en 20 s; tiempo por llamada = conversación promedio + tiempo
    hasta registrar la gestión (mediana).

Sin Flask ni base local: el cliente de BigQuery llega como parámetro.
"""

import io
import math
import statistics
import threading
import time
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

import pytz
from google.cloud import bigquery

from dashboard_marcador import _GRUPO_OPERACION_SQL, GRUPOS_OPERACION, SIN_OPERACION, _ejecutar, leer_operacion
from positivos_sms import _DESTINO_SQL, _ENVIO_SQL, campana_sql

P = "capable-arbor-209819"
COLOMBIA_TZ = pytz.timezone("America/Bogota")
TABLA_INBOUND = f"{P}.QNT_Comercial.inbound_qnt"
TABLA_GESTION = f"{P}.MySql.qnt_GestionOportunidad"
# Última versión de cada acuerdo, ya elegida (acuerdos_ultima.py, issue #88): antes cada
# consulta leía las 48 M versiones de SalesForce.Acuerdo_Pago__c (6–7 GB).
TABLA_ACUERDOS = f"{P}.Temporal.Omnic_Acuerdos_Ultima"
TABLA_PAGOS = f"{P}.SalesForce.Registro_Pago__c"
TABLA_SMS = f"{P}.Mensajeria.Mensajeria_SMS"
TABLA_MARCADOR = f"{P}.SalesForce.Campanas_Marcador"
SIN_AGENTE = ("no contestada", "cliente cuelga", "audio pregrabado", "canales de pago")  # agente que no es una persona
CONTACTADO = "CLIENTE CONTACTADO"
IVR_CONTESTADO = ("Efectiva Audio 1", "Contestada sin Procesar", "Predictivo - Contesto Agente")
VENTANA_DIAS = 7                      # devolución, acuerdo, pago, disparador y resolución
MIN_ANTES_GESTION = 5                 # la gestión puede quedar registrada unos minutos antes
DIAS_HISTORIAL = 90                   # gestiones antes de la llamada
DIAS_REPITE = 30                      # "ya había llamado": otra llamada en los 30 días anteriores
META_CONTESTADAS = 85                 # % de llamadas contestadas
NIVEL_SERVICIO, SEGUNDOS_SERVICIO = 0.80, 20   # Erlang C: 80 % contestado en 20 s
MIN_VOLUMEN = 20                      # llamadas mínimas para comparar agentes, campañas o días
MAX_DIAS = 92
MAX_PERSONAS = 2000
CACHE_SEGUNDOS = 600
DIAS_SEMANA = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]

PERDIDAS = {  # tipo de llamada perdida → (nombre, qué la arregla)
    "fuera_horario": ("Fuera de horario", "horario de la línea"),
    "time_out": ("Nadie la tomó (time-out)", "agentes disponibles"),
    "cola": ("Colgó esperando en cola", "agentes disponibles"),
    "menu": ("Colgó en el menú", "el menú del IVR"),
    "otra": ("Otra", "revisar"),
}
RECUPERACION = {  # qué pasó con una llamada perdida
    "devuelta": "Le devolvimos la llamada",
    "volvio": "Volvió a llamar antes",
    "sin_buscar": "Nadie lo buscó (7 días)",
}
MOTIVOS = {  # opción del menú → motivo de la llamada
    "1": "Negociación", "2": "Información", "2.1": "Información", "2.2": "Información", "3": "Pago",
    "4": "PQRS", "4.2": "PQRS", "5": "Asesor directo", "": "Colgó en el menú",
}
ORDEN_MOTIVOS = ["Negociación", "Información", "Pago", "PQRS", "Asesor directo", "Colgó en el menú", "Otra opción"]
COLAS = {  # skill → nombre de la cola (los que el área confirmó; los demás salen como "Skill N")
    "9057": "Inbound", "9000": "Digital inbound", "9040": "RBK inbound", "9030": "JUD extra inbound",
    "9004": "Mantenimiento inbound", "9026": "Mantenimiento general", "9041": "Cliente recaudo inbound",
    "9031": "Servicio al cliente", "9064": "Relacionamiento", "9037": "Operaciones",
    "9063": "Inbound programa de rebancarización", "0": "Sin cola",
}
ESTADOS = {  # estado del cliente al llamar (lo calcula la consulta)
    "sin_acuerdo": "Sin acuerdo", "vigente": "Con acuerdo vigente", "pagado": "Pagado, pte. paz y salvo",
    "paz_salvo": "Paz y salvo", "fuera_cartera": "Fuera de cartera",
}
TIPOS = {  # tipo de atención → (nombre, qué es, se mide por acuerdos)
    "cobro": ("Cobro", "Clientes sin acuerdo que llegaron a un agente: se miden por acuerdos y pagos", True),
    "seguimiento": ("Seguimiento de acuerdo", "Clientes con acuerdo vigente o pagado pendiente de paz y salvo", True),
    "servicio": ("Servicio al cliente", "Clientes en paz y salvo o fuera de cartera: solo atención", False),
    "sin_agente": ("Sin agente", "Pago (audio), colgó en el menú u otra opción: solo conteo", False),
}
TIPO_DEFECTO = "cobro"

SEGMENTOS = {  # Positivos: un cliente queda en uno solo (el primero que cumple)
    "acuerdo": ("Con acuerdo", "Hizo acuerdo de pago en los 7 días siguientes a su llamada"),
    "atendido": ("Atendido sin acuerdo", "Lo atendieron pero no hizo acuerdo: seguimiento"),
    "devuelto": ("Devuelto sin acuerdo", "Nadie le contestó, le devolvimos la llamada y no hizo acuerdo"),
    "sin_atender": ("Sin atender", "Nadie le contestó ni lo hemos contactado: devolver ya"),
}

_cache = {}
_cache_lock = threading.Lock()


class FiltroInvalido(ValueError):
    """Fechas fuera de las reglas."""


def hoy() -> date:
    return datetime.now(COLOMBIA_TZ).date()


def validar_fechas(desde: date, hasta: date) -> None:
    if desde > hasta:
        raise FiltroInvalido("La fecha 'desde' es posterior a 'hasta'.")
    if desde > hoy():
        raise FiltroInvalido("La fecha 'desde' está en el futuro.")
    if (hasta - desde).days + 1 > MAX_DIAS:
        raise FiltroInvalido(f"El rango puede tener máximo {MAX_DIAS} días.")


def periodo_anterior(desde: date, hasta: date) -> tuple:
    """Los mismos días del mes anterior (recortados al largo del mes), para comparar. Se probó
    comparar un día o una semana contra hace 4 semanas (mismo día de la semana) y fue peor: los
    pagos se concentran a fin de mes (30/09/2026: 1.050 pagos y $583 M, casi 5 veces un día
    normal), y con el mismo día del mes coinciden los cierres (jtortiz 29/10/2026)."""
    def atras(d):
        mes = d.replace(day=1) - timedelta(days=1)
        return mes.replace(day=min(d.day, mes.day))
    return atras(desde), atras(hasta)


def _adelante(d: date) -> date:
    """El mismo día del mes siguiente (recortado al largo del mes): el día del periodo actual
    que se compara con d del mes anterior."""
    sig = (d.replace(day=28) + timedelta(days=4)).replace(day=1)
    ultimo = ((sig.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)).day
    return sig.replace(day=min(d.day, ultimo))


def igualar_plazo(previas: list) -> list:
    """El mes anterior, con el mismo plazo que ha tenido el periodo actual para cerrar.
    Una llamada de ayer solo ha tenido 1 día para llegar al acuerdo o al pago; su par del mes
    anterior ya tuvo los 7 días completos y por eso la comparación salía en contra (29/10/2026,
    jtortiz: 68 % de los acuerdos y 41 % de los pagos son del mismo día de la llamada, el resto
    llega en los días siguientes). Aquí al par del mes anterior solo se le cuentan el acuerdo y
    el pago que llegaron dentro de esos mismos días. Copia las filas (no toca la caché)."""
    salida, h = [], hoy()
    for f in previas:
        d = date.fromisoformat(f["dia"])
        edad = (h - _adelante(d)).days   # días que ha tenido el día equivalente del periodo actual
        if edad >= VENTANA_DIAS:
            salida.append(f)
            continue
        limite = (d + timedelta(days=max(edad, 0))).isoformat()
        g = dict(f)
        if g.get("acuerdo_dia") and g["acuerdo_dia"] > limite:
            g["acuerdo_dia"] = g["acuerdo_valor"] = g["acuerdo_canal"] = None
        if g.get("pago_dia") and g["pago_dia"] > limite:
            g["pago_dia"] = g["pago_valor"] = None
        salida.append(g)
    return salida


def _meses(desde: date, hasta: date) -> list:
    meses, d = [], desde.replace(day=1)
    while d <= hasta:
        meses.append(d)
        d = (d + timedelta(days=32)).replace(day=1)
    return meses


def _tabla_intradia(mes: date) -> str:
    h = hoy()
    if (mes.year, mes.month) == (h.year, h.month):
        return f"{P}.Campanas.Campanas_intradia"
    return f"{P}.Tablas_Mensuales.Campanas_intradia_{mes:%Y_%m}"


def _sql(desde_q: date, hasta: date) -> str:
    """Una fila por llamada de @desde a @hasta, con su gestión, lo que pasó si se perdió, el disparador
    (solo desde @desde_actual), historial, acuerdo, pago y la foto del cliente en el intradía de su mes."""
    intradia = "\n  UNION ALL\n".join(
        f"  SELECT '{m:%Y-%m}' AS mes, Contacto__c, NombreCompleto, localizado_historico, Num_Barridos_mes, "
        f"Saldo_Capital_cliente, Canal_Ult_Contacto, Fecha_Acuerdo_de_Pago__c_1, Estado_Acuerdo_Pago_1, "
        f"Vr_Total_Acuerdo__c_1 FROM `{_tabla_intradia(m)}`"
        for m in _meses(desde_q, hasta))
    grupo = _GRUPO_OPERACION_SQL.replace("Operado_Por__c", "l.operador")
    ivr = ", ".join(f"'{r}'" for r in IVR_CONTESTADO)
    return f"""
WITH crudas AS (
  SELECT DISTINCT id_llamada, contacto_c, telefono, fecha_llamada, hora_llamada, agente, cuelgue, horario, time_out,
         espera, hablado, operador, encuesta, IFNULL(opcion, '') AS opcion, IFNULL(skill, '') AS skill
  FROM `{TABLA_INBOUND}`
  WHERE fecha_llamada >= CAST(DATE_SUB(@desde, INTERVAL {DIAS_REPITE} DAY) AS STRING)
    AND fecha_llamada <= CAST(DATE_ADD(@hasta, INTERVAL {VENTANA_DIAS} DAY) AS STRING)
    AND IFNULL(contacto_c, '') != ''
),
todas AS (
  SELECT *, SAFE.PARSE_DATE('%Y-%m-%d', fecha_llamada) AS dia,
         DATETIME(SAFE.PARSE_DATE('%Y-%m-%d', fecha_llamada), SAFE.PARSE_TIME('%H:%M:%S', hora_llamada)) AS recibida,
         IFNULL(agente, '') NOT IN ('', {", ".join(repr(a) for a in SIN_AGENTE)}) AS contestada
  FROM crudas
),
l AS (SELECT * FROM todas WHERE dia BETWEEN @desde AND @hasta),
gest AS (
  SELECT ID_ContactoSalesforce AS cli, ges_fechaGestion AS ts, ges_canal AS canal, ges_estadoContacto AS estado,
         ges_resultadoPrincipal AS resultado, ges_accion AS accion, ges_explicacion AS explicacion,
         ges_observacion AS observacion, ges_creadoPor AS gestor
  FROM `{TABLA_GESTION}`
  WHERE ges_fechaGestion >= DATETIME(DATE_SUB(@desde, INTERVAL {DIAS_HISTORIAL} DAY))
    AND ges_fechaGestion < DATETIME(DATE_ADD(@hasta, INTERVAL {VENTANA_DIAS + 1} DAY))
    AND ges_fechaGestion <= CURRENT_DATETIME('America/Bogota')   -- hay gestiones con fecha futura
    AND ID_ContactoSalesforce IN (SELECT contacto_c FROM l)
),
g_llamada AS (   -- qué pasó en la llamada
  SELECT l.id_llamada, ARRAY_AGG(g ORDER BY g.ts LIMIT 1)[OFFSET(0)] AS g
  FROM l JOIN gest g ON g.cli = l.contacto_c AND DATE(g.ts) = l.dia
                    AND g.ts >= DATETIME_SUB(l.recibida, INTERVAL {MIN_ANTES_GESTION} MINUTE)
  GROUP BY l.id_llamada
),
siguiente AS (   -- la próxima llamada del mismo cliente (7 días): resolución y recuperación
  SELECT l.id_llamada, MIN(t.recibida) AS ts,
         ARRAY_AGG(t.contestada ORDER BY t.recibida LIMIT 1)[OFFSET(0)] AS contestada
  FROM l JOIN todas t ON t.contacto_c = l.contacto_c AND t.recibida > l.recibida
                     AND t.recibida <= DATETIME_ADD(l.recibida, INTERVAL {VENTANA_DIAS} DAY)
  GROUP BY l.id_llamada
),
g_despues AS (   -- devolución: gestión después de la llamada y antes de que el cliente volviera a llamar
  SELECT l.id_llamada, MIN(g.ts) AS primera,
         ARRAY_AGG(g.estado = '{CONTACTADO}' ORDER BY g.ts LIMIT 1)[OFFSET(0)] AS contactado
  FROM l LEFT JOIN siguiente s USING (id_llamada)
  JOIN gest g ON g.cli = l.contacto_c AND g.ts > l.recibida
             AND g.ts <= DATETIME_ADD(l.recibida, INTERVAL {VENTANA_DIAS} DAY)
             AND (s.ts IS NULL OR g.ts < DATETIME_SUB(s.ts, INTERVAL {MIN_ANTES_GESTION} MINUTE))
  WHERE NOT l.contestada
  GROUP BY l.id_llamada
),
g_antes AS (     -- historial y último canal de contacto antes de la llamada
  SELECT l.id_llamada, COUNT(*) AS gestiones,
         COUNTIF(g.estado = '{CONTACTADO}') AS contactos,
         ARRAY_AGG(IF(g.estado = '{CONTACTADO}', STRUCT(g.canal, g.ts), NULL) IGNORE NULLS ORDER BY g.ts DESC LIMIT 1) AS ult
  FROM l JOIN gest g ON g.cli = l.contacto_c AND g.ts < DATETIME_SUB(l.recibida, INTERVAL {MIN_ANTES_GESTION} MINUTE)
  GROUP BY l.id_llamada
),
previas AS (     -- llamadas del mismo cliente en los 30 días anteriores
  SELECT l.id_llamada, COUNT(*) AS n
  FROM l JOIN todas t ON t.contacto_c = l.contacto_c AND t.recibida < l.recibida
                     AND t.recibida >= DATETIME_SUB(l.recibida, INTERVAL {DIAS_REPITE} DAY)
  GROUP BY l.id_llamada
),
toques AS (      -- disparador: SMS entregados e IVR contestados antes de las llamadas del periodo actual
  SELECT Contacto__c AS cli, CONCAT('SMS ', IFNULL({_DESTINO_SQL}, 'sin destino')) AS canal,
         {campana_sql(_ENVIO_SQL)} AS campana,
         IFNULL(SAFE.PARSE_DATETIME('%d/%m/%Y %H:%M:%S', Communication_Start_Date), DATETIME(Done_At)) AS ts
  FROM `{TABLA_SMS}`
  WHERE Done_At BETWEEN DATE_SUB(@desde_actual, INTERVAL {VENTANA_DIAS} DAY) AND @hasta AND Status = 'Delivered'
    AND Contacto__c IN (SELECT contacto_c FROM l WHERE dia >= @desde_actual)
  UNION ALL
  SELECT Info1, CONCAT('IVR ', IFNULL(Tipo, '')), CONCAT('Campaña ', IFNULL(CodCampanna, '')),
         SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', SUBSTR(FechaMod, 1, 19))
  FROM `{TABLA_MARCADOR}`
  WHERE Fecha BETWEEN DATE_SUB(@desde_actual, INTERVAL {VENTANA_DIAS} DAY) AND @hasta AND resultado IN ({ivr})
    AND Info1 IN (SELECT contacto_c FROM l WHERE dia >= @desde_actual)
),
disparo AS (
  SELECT l.id_llamada, ARRAY_AGG(STRUCT(t.canal, t.campana, t.ts) ORDER BY t.ts DESC LIMIT 1)[OFFSET(0)] AS t
  FROM l JOIN toques t ON t.cli = l.contacto_c AND t.ts < l.recibida
                      AND t.ts >= DATETIME_SUB(l.recibida, INTERVAL {VENTANA_DIAS} DAY)
  WHERE l.dia >= @desde_actual
  GROUP BY l.id_llamada
),
acu_todos AS (  -- última versión de cada acuerdo de los clientes que llamaron (estado ACTUAL en Salesforce)
  SELECT Contacto__c AS cli, Fecha_Acuerdo_de_Pago AS dia, Vr_Total_Acuerdo__c AS valor, Canal_Acuerdo__c AS canal,
         UPPER(IFNULL(Estado__c, '')) AS estado
  FROM `{TABLA_ACUERDOS}`
  WHERE Contacto__c IN (SELECT contacto_c FROM l)   -- ya es la última versión (acuerdos_ultima.py, mismo desempate)
),
acuerdos AS (   -- y DESPUÉS el filtro de fecha (si se le cambió la fecha, manda la nueva)
  SELECT cli, dia, valor, canal FROM acu_todos
  WHERE dia BETWEEN @desde AND DATE_ADD(@hasta, INTERVAL {VENTANA_DIAS} DAY) AND NOT STARTS_WITH(estado, 'ANULADO')
),
est AS (        -- estado del cliente al llamar: acuerdos de antes del día de la llamada
  SELECT l.id_llamada,
         LOGICAL_OR(a.estado = 'PAGADO PTE PYS') AS pagado,
         LOGICAL_OR(a.estado IN ('VIGENTE', 'PENDIENTE APROBACION')) AS vigente
  FROM l JOIN acu_todos a ON a.cli = l.contacto_c AND a.dia < l.dia
  GROUP BY l.id_llamada
),
a_llamada AS (
  SELECT l.id_llamada, MIN(a.dia) AS dia, SUM(a.valor) AS valor, ARRAY_AGG(a.canal ORDER BY a.dia LIMIT 1)[OFFSET(0)] AS canal
  FROM l JOIN acuerdos a ON a.cli = l.contacto_c AND a.dia BETWEEN l.dia AND DATE_ADD(l.dia, INTERVAL {VENTANA_DIAS} DAY)
  GROUP BY l.id_llamada
),
pagos AS (
  SELECT cli, fecha, valor FROM (
    SELECT Contacto__c AS cli, SAFE_CAST(SUBSTR(Fecha_Pago__c, 1, 10) AS DATE) AS fecha, Valor_Pago__c AS valor,
           Estado__c, IsDeleted
    FROM `{TABLA_PAGOS}`
    WHERE Contacto__c IN (SELECT contacto_c FROM l)
    QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC, SystemModstamp DESC) = 1)   -- última versión, luego la fecha
  WHERE fecha BETWEEN @desde AND DATE_ADD(@hasta, INTERVAL {VENTANA_DIAS} DAY)
    AND IFNULL(Estado__c, '') != 'ANULADO' AND NOT IFNULL(IsDeleted, FALSE) AND valor > 0
),
p_llamada AS (
  SELECT l.id_llamada, MIN(p.fecha) AS dia, SUM(p.valor) AS valor
  FROM l JOIN pagos p ON p.cli = l.contacto_c AND p.fecha BETWEEN l.dia AND DATE_ADD(l.dia, INTERVAL {VENTANA_DIAS} DAY)
  GROUP BY l.id_llamada
),
intra AS (   -- un renglón por cliente y mes: la intradía puede traer un cliente repetido (duplicaba su llamada)
  SELECT * FROM (
{intradia}
  ) QUALIFY ROW_NUMBER() OVER (PARTITION BY mes, Contacto__c ORDER BY Num_Barridos_mes DESC) = 1
)
SELECT
  l.id_llamada, l.contacto_c AS cli, l.telefono, CAST(l.dia AS STRING) AS dia,
  FORMAT_DATETIME('%Y-%m-%d %H:%M', l.recibida) AS recibida, EXTRACT(HOUR FROM l.recibida) AS hora,
  EXTRACT(DAYOFWEEK FROM l.dia) AS dow,
  l.contestada, l.agente, l.cuelgue, IFNULL(l.horario, '') AS horario, IFNULL(l.time_out, '') AS time_out,
  SAFE_CAST(l.espera AS INT64) AS espera, SAFE_CAST(l.hablado AS INT64) AS hablado,
  SAFE_CAST(l.encuesta AS INT64) AS encuesta, IFNULL(l.operador, '') AS operador, {grupo} AS grupo,
  l.opcion, l.skill,
  CASE WHEN l.operador = 'Canal_Directo_Personas' THEN 'fuera_cartera'
       WHEN l.operador = 'PAZ_SALVO' THEN 'paz_salvo'
       WHEN es.pagado THEN 'pagado'
       WHEN es.vigente THEN 'vigente'
       ELSE 'sin_acuerdo' END AS estado_cliente,
  FORMAT_DATETIME('%Y-%m-%d %H:%M', gl.g.ts) AS gestion_ts, DATETIME_DIFF(gl.g.ts, l.recibida, MINUTE) AS min_gestion,
  gl.g.canal AS gestion_etiqueta, gl.g.estado AS gestion_estado, gl.g.resultado, gl.g.accion, gl.g.explicacion,
  gl.g.observacion, gl.g.gestor,
  DATETIME_DIFF(gd.primera, l.recibida, MINUTE) AS min_devolucion, IFNULL(gd.contactado, FALSE) AS contactado_despues,
  FORMAT_DATETIME('%Y-%m-%d %H:%M', gd.primera) AS devolucion_ts,
  DATETIME_DIFF(sg.ts, l.recibida, MINUTE) AS min_siguiente, sg.contestada AS siguiente_contestada,
  dp.t.canal AS disparo_canal, dp.t.campana AS disparo_campana, DATETIME_DIFF(l.recibida, dp.t.ts, HOUR) AS disparo_horas,
  IFNULL(ga.gestiones, 0) AS gestiones_antes, IFNULL(ga.contactos, 0) AS contactos_antes,
  ga.ult[SAFE_OFFSET(0)].canal AS ult_canal_contacto,
  FORMAT_DATETIME('%Y-%m-%d', ga.ult[SAFE_OFFSET(0)].ts) AS ult_fecha_contacto,
  IFNULL(pv.n, 0) AS llamadas_previas,
  CAST(al.dia AS STRING) AS acuerdo_dia, al.valor AS acuerdo_valor, al.canal AS acuerdo_canal,
  IF(SAFE_CAST(SUBSTR(i.Fecha_Acuerdo_de_Pago__c_1, 1, 10) AS DATE) < l.dia, SUBSTR(i.Fecha_Acuerdo_de_Pago__c_1, 1, 10), NULL) AS vigente_fecha,
  i.Estado_Acuerdo_Pago_1 AS vigente_estado, i.Vr_Total_Acuerdo__c_1 AS vigente_valor,
  CAST(pl.dia AS STRING) AS pago_dia, pl.valor AS pago_valor,
  i.NombreCompleto AS nombre, i.localizado_historico AS localizado, i.Num_Barridos_mes AS barridos,
  i.Saldo_Capital_cliente AS saldo, i.Canal_Ult_Contacto AS canal_ult_intradia
FROM l
LEFT JOIN g_llamada gl USING (id_llamada)
LEFT JOIN g_despues gd USING (id_llamada)
LEFT JOIN siguiente sg USING (id_llamada)
LEFT JOIN disparo dp USING (id_llamada)
LEFT JOIN g_antes ga USING (id_llamada)
LEFT JOIN previas pv USING (id_llamada)
LEFT JOIN a_llamada al USING (id_llamada)
LEFT JOIN p_llamada pl USING (id_llamada)
LEFT JOIN est es USING (id_llamada)
LEFT JOIN intra i ON i.Contacto__c = l.contacto_c AND i.mes = FORMAT_DATE('%Y-%m', l.dia)
ORDER BY l.recibida DESC"""


_SQL_FRESCURA = f"""
SELECT (SELECT MAX(CONCAT(fecha_llamada, ' ', SUBSTR(hora_llamada, 1, 5))) FROM `{TABLA_INBOUND}`
        WHERE fecha_llamada >= CAST(DATE_SUB(CURRENT_DATE('America/Bogota'), INTERVAL 7 DAY) AS STRING)) AS ultima_llamada,
       (SELECT FORMAT_DATETIME('%Y-%m-%d %H:%M', MAX(ges_fechaGestion)) FROM `{TABLA_GESTION}`
        WHERE ges_fechaGestion >= DATETIME_SUB(CURRENT_DATETIME('America/Bogota'), INTERVAL 3 DAY)
          AND ges_fechaGestion <= CURRENT_DATETIME('America/Bogota')) AS ultima_gestion"""


SEMANAS_ESPERADO = 5                  # "se espera": promedio del mismo día de la semana en las últimas 5 semanas


def _sql_diario() -> str:
    grupo = _GRUPO_OPERACION_SQL.replace("Operado_Por__c", "IFNULL(operador, '')")
    return f"""
SELECT fecha_llamada AS dia, SAFE_CAST(SUBSTR(hora_llamada, 1, 2) AS INT64) AS hora,
       IFNULL(operador, '') AS operador, {grupo} AS grupo,
       COUNT(DISTINCT id_llamada) AS llamadas,
       COUNT(DISTINCT IF(IFNULL(agente, '') NOT IN ('', {", ".join(repr(a) for a in SIN_AGENTE)}), id_llamada, NULL)) AS contestadas
FROM `{TABLA_INBOUND}`
WHERE fecha_llamada >= CAST(DATE_SUB(CURRENT_DATE('America/Bogota'), INTERVAL {SEMANAS_ESPERADO * 7} DAY) AS STRING)
  AND IFNULL(contacto_c, '') != ''
GROUP BY 1, 2, 3, 4"""   # toda la línea (todos los tipos): el volumen que atienden los agentes


def semana(client, operacion: str = "", refrescar: bool = False) -> dict:
    """Tarjeta del día: promedio por día de la semana (últimas 5 semanas, sin hoy), ayer, hoy y lo que se espera hoy.
    No depende de las fechas del filtro; sí de la operación."""
    filas = filtrar_operacion(_con_cache(("diario",), lambda: _ejecutar(client, _sql_diario(), []), refrescar), operacion)
    h = hoy()
    ahora = datetime.now(COLOMBIA_TZ).hour
    pasados = [f for f in filas if f["dia"] < h.isoformat()]
    dias_por_dow = Counter((h - timedelta(days=i)).isoweekday() for i in range(1, SEMANAS_ESPERADO * 7 + 1))
    por_dow = defaultdict(lambda: [0, 0, 0])   # llamadas, contestadas, llamadas hasta esta hora
    for f in pasados:
        dow = date.fromisoformat(f["dia"]).isoweekday()
        por_dow[dow][0] += f["llamadas"]
        por_dow[dow][1] += f["contestadas"]
        if f["hora"] is not None and f["hora"] <= ahora:
            por_dow[dow][2] += f["llamadas"]

    def total(dia):
        ls = [f for f in filas if f["dia"] == dia.isoformat()]
        n, c = sum(f["llamadas"] for f in ls), sum(f["contestadas"] for f in ls)
        return {"fecha": dia.isoformat(), "dia_semana": DIAS_SEMANA[dia.isoweekday() - 1], "llamadas": n,
                "contestadas": c, "perdidas": n - c, "pct_contestadas": _pct(c, n)}

    dows = [{"dow": d, "dia_semana": DIAS_SEMANA[d - 1],
             "llamadas": round(por_dow[d][0] / (dias_por_dow[d] or 1), 1),
             "perdidas": round((por_dow[d][0] - por_dow[d][1]) / (dias_por_dow[d] or 1), 1),
             "pct_contestadas": _pct(por_dow[d][1], por_dow[d][0])} for d in range(1, 8)]
    esperado = dows[h.isoweekday() - 1]
    return {"dias": dows, "hoy": total(h), "ayer": total(h - timedelta(days=1)), "hora": ahora,
            "esperado_dia": esperado["llamadas"], "esperado_pct": esperado["pct_contestadas"],
            "esperado_perdidas": esperado["perdidas"],
            "esperado_a_esta_hora": round(por_dow[h.isoweekday()][2] / (dias_por_dow[h.isoweekday()] or 1), 1),
            "semanas": SEMANAS_ESPERADO}


def _con_cache(clave, funcion, refrescar=False):
    ahora = time.time()
    with _cache_lock:
        guardado = _cache.get(clave)
        if guardado and not refrescar and ahora - guardado[0] < CACHE_SEGUNDOS:
            return guardado[1]
    valor = funcion()
    with _cache_lock:
        _cache[clave] = (ahora, valor)
        for k in [k for k, (t, _) in _cache.items() if ahora - t > CACHE_SEGUNDOS]:
            _cache.pop(k, None)
    return valor


def llamadas(client, desde: date, hasta: date, refrescar: bool = False) -> dict:
    """Llamadas del periodo y del mismo periodo del mes anterior (una sola consulta), más la frescura."""
    validar_fechas(desde, hasta)
    ant_desde, ant_hasta = periodo_anterior(desde, hasta)

    def correr():
        params = [bigquery.ScalarQueryParameter("desde", "DATE", ant_desde),
                  bigquery.ScalarQueryParameter("hasta", "DATE", hasta),
                  bigquery.ScalarQueryParameter("desde_actual", "DATE", desde)]
        filas = [clasificar(f) for f in _ejecutar(client, _sql(ant_desde, hasta), params)]
        fresca = (_ejecutar(client, _SQL_FRESCURA, []) or [{}])[0]
        return {"filas": filas, **fresca}

    datos = _con_cache((desde.isoformat(), hasta.isoformat()), correr, refrescar)
    d0, h0, a0, ah = desde.isoformat(), hasta.isoformat(), ant_desde.isoformat(), ant_hasta.isoformat()
    return {"actual": [f for f in datos["filas"] if d0 <= f["dia"] <= h0],
            "anterior": [f for f in datos["filas"] if a0 <= f["dia"] <= ah],
            "anterior_desde": a0, "anterior_hasta": ah,
            "ultima_llamada": datos.get("ultima_llamada"), "ultima_gestion": datos.get("ultima_gestion")}


def motivo_de(opcion) -> str:
    return MOTIVOS.get(opcion or "", "Otra opción")


def cola_de(skill) -> str:
    skill = skill or ""
    return f"{skill} · {COLAS[skill]}" if skill in COLAS else f"Skill {skill or 'sin dato'}"


def tipo_atencion(f) -> str:
    """Tipo de atención de una llamada: sin agente (pago, menú u otra), servicio, seguimiento o cobro."""
    if f["motivo"] in ("Pago", "Colgó en el menú", "Otra opción"):
        return "sin_agente"
    if f["estado_cliente"] in ("paz_salvo", "fuera_cartera"):
        return "servicio"
    if f["estado_cliente"] in ("vigente", "pagado"):
        return "seguimiento"
    return "cobro"


def clasificar(f) -> dict:
    f["motivo"] = motivo_de(f.get("opcion"))
    f["cola"] = cola_de(f.get("skill"))
    f["estado_txt"] = ESTADOS.get(f.get("estado_cliente"), "Sin acuerdo")
    f["tipo"] = tipo_atencion(f)
    f["tipo_txt"] = TIPOS[f["tipo"]][0]
    return f


def tipo_valido(tipo: str) -> str:
    """'' → Cobro; 'todos' = todos los tipos; un tipo desconocido es un error."""
    tipo = (tipo or TIPO_DEFECTO).strip()
    if tipo != "todos" and tipo not in TIPOS:
        raise FiltroInvalido("Tipo de atención inválido.")
    return tipo


def filtrar_operacion(filas, operacion: str) -> list:
    """Varias operaciones separadas por coma: G:grupo, O:operador, SIN (leer_operacion)."""
    grupos, operadores, sin, _ = leer_operacion(operacion)
    if not (grupos or operadores or sin):
        return filas
    return [f for f in filas if f["grupo"] in grupos or f["operador"] in operadores
            or (sin and not f["operador"])]


def catalogo_operaciones(filas) -> list:
    """Grupos con sus operadores y llamadas, para el filtro de varias opciones."""
    por = defaultdict(Counter)
    for f in filas:
        if f["operador"]:
            por[f["grupo"]][f["operador"]] += 1
    salida = [{"grupo": g, "llamadas": sum(por[g].values()),
               "operadores": [{"operador": o, "llamadas": n} for o, n in por[g].most_common()]}
              for g in GRUPOS_OPERACION if por.get(g)]
    sin = sum(1 for f in filas if not f["operador"])
    if sin:
        salida.append({"grupo": SIN_OPERACION, "llamadas": sin, "operadores": []})
    return salida


# ─────────────────────────────────────────────────────────────────────────────
# Reglas por llamada
# ─────────────────────────────────────────────────────────────────────────────

def tipo_perdida(f):
    """Por qué se perdió una llamada no contestada (None si la contestaron)."""
    if f["contestada"]:
        return None
    if f["horario"] == "fuera de horario":
        return "fuera_horario"
    if f["cuelgue"] == "Time_out" or f["time_out"] == "SI":
        return "time_out"
    if f["cuelgue"] == "Abandono":
        return "cola"
    if f["cuelgue"] == "Abandono_flujo":
        return "menu"
    return "otra"


def recuperacion(f):
    """Qué pasó con una llamada perdida: la devolvimos, el cliente volvió a llamar antes o nadie lo buscó."""
    if f["contestada"]:
        return None
    if f["min_devolucion"] is not None:
        return "devuelta"
    if f["min_siguiente"] is not None:
        return "volvio"
    return "sin_buscar"


SIN_DISPARADOR = "Sin SMS ni IVR en 7 días"


def _disparador(f):
    return f["disparo_canal"] or SIN_DISPARADOR


def campana_de(f) -> str:
    """Campaña que hizo llamar al cliente (canal · nombre), o SIN_DISPARADOR."""
    return f"{f['disparo_canal']} · {f['disparo_campana']}" if f["disparo_canal"] else SIN_DISPARADOR


def filtrar(filas, operacion: str = "", campana: str = "", tipo: str = "todos") -> list:
    """Filtro de operación (varias, separadas por coma), de campaña que hizo llamar y de tipo de atención."""
    filas = filtrar_operacion(filas, operacion)
    if campana:
        filas = [f for f in filas if campana_de(f) == campana]
    return filas if tipo in ("", "todos") else [f for f in filas if f["tipo"] == tipo]


# ─────────────────────────────────────────────────────────────────────────────
# Cálculos (sobre las filas de llamadas)
# ─────────────────────────────────────────────────────────────────────────────

def _pct(parte, total, dec=1):
    return round(100 * parte / total, dec) if total else 0


def _mediana(valores):
    v = [x for x in valores if x is not None]
    return statistics.median(v) if v else None


def clientes(filas) -> dict:
    """Un registro por cliente: sus llamadas resumidas y su segmento de Positivos."""
    por = defaultdict(list)
    for f in filas:
        por[f["cli"]].append(f)
    salida = {}
    for cli, ls in por.items():
        ls = sorted(ls, key=lambda f: f["recibida"])
        atendido = any(f["contestada"] for f in ls)
        devuelto = any(f["contactado_despues"] for f in ls if not f["contestada"])
        con_acuerdo = next((f for f in ls if f["acuerdo_dia"]), None)
        segmento = ("acuerdo" if con_acuerdo and (atendido or devuelto) else "atendido" if atendido
                    else "devuelto" if devuelto else "sin_atender")
        ult = ls[-1]
        devueltas = [f["min_devolucion"] for f in ls if not f["contestada"] and f["min_devolucion"] is not None]
        salida[cli] = {
            "cli": cli, "nombre": ult["nombre"], "telefono": ult["telefono"], "operador": ult["operador"],
            "grupo": ult["grupo"], "segmento": segmento, "llamadas": len(ls),
            "contestadas": sum(f["contestada"] for f in ls), "primera": ls[0]["recibida"], "ultima": ult["recibida"],
            "agente": next((f["agente"] for f in reversed(ls) if f["contestada"]), ""),
            "resultado": next((f["resultado"] for f in reversed(ls) if f["contestada"] and f["resultado"]), None),
            "explicacion": next((f["explicacion"] for f in reversed(ls) if f["contestada"] and f["resultado"]), None),
            "observacion": next((f["observacion"] for f in reversed(ls) if f["contestada"] and f["resultado"]), None),
            "contactado": any(f["gestion_estado"] == CONTACTADO for f in ls if f["contestada"]),
            "devuelta_min": min(devueltas) if devueltas else None,
            "contactado_despues": devuelto,
            "perdidas": sum(not f["contestada"] for f in ls),
            "devuelta_2h": any(not f["contestada"] and f["min_devolucion"] is not None and f["min_devolucion"] <= 120 for f in ls),
            "recuperacion": next((RECUPERACION[recuperacion(f)] for f in reversed(ls) if not f["contestada"]), None),
            "repite_7d": any(f["contestada"] and f["min_siguiente"] is not None for f in ls),
            "tipos_perdida": sorted({PERDIDAS[tipo_perdida(f)][0] for f in ls if not f["contestada"]}),
            "horas_fuera": [f["recibida"] for f in ls if tipo_perdida(f) == "fuera_horario"],
            "recuperaciones": sorted({RECUPERACION[recuperacion(f)] for f in ls if not f["contestada"]}),
            "resultados": sorted({f["resultado"] for f in ls if f["contestada"] and f["resultado"]}),
            "agentes": sorted({f["agente"] for f in ls if f["contestada"]}),
            "rango_barridos": _rango_barridos(ult["barridos"]),
            "repite": "Ya había llamado" if ls[0]["llamadas_previas"] else "Primera vez (30 días)",
            "disparo_canal": ls[0]["disparo_canal"], "disparo_campana": ls[0]["disparo_campana"],
            "acuerdo_dia": con_acuerdo["acuerdo_dia"] if con_acuerdo else None,
            "acuerdo_valor": con_acuerdo["acuerdo_valor"] if con_acuerdo else None,
            "acuerdo_canal": con_acuerdo["acuerdo_canal"] if con_acuerdo else None,
            "vigente_fecha": ls[0]["vigente_fecha"], "vigente_estado": ls[0]["vigente_estado"] if ls[0]["vigente_fecha"] else None,
            "vigente_valor": ls[0]["vigente_valor"] if ls[0]["vigente_fecha"] else None,
            "pago_dia": next((f["pago_dia"] for f in ls if f["pago_dia"]), None),
            "pago_valor": next((f["pago_valor"] for f in ls if f["pago_dia"]), None),
            "ult_canal_contacto": ls[0]["ult_canal_contacto"], "ult_fecha_contacto": ls[0]["ult_fecha_contacto"],
            "llamadas_previas": ls[0]["llamadas_previas"], "gestiones_antes": ls[0]["gestiones_antes"],
            "localizado": ult["localizado"], "barridos": ult["barridos"], "saldo": ult["saldo"],
            "motivo": ult["motivo"], "cola": ult["cola"], "estado_txt": ult["estado_txt"], "tipo": ult["tipo"],
            "tipo_txt": ult["tipo_txt"],
        }
    return salida


def _cerradas(filas, dias):
    """Llamadas cuya ventana de N días ya pasó (con los datos de hoy)."""
    limite = (hoy() - timedelta(days=dias)).isoformat()
    return [f for f in filas if f["dia"] <= limite]


def kpis(filas) -> dict:
    """Totales del periodo (llamadas y clientes)."""
    cont = [f for f in filas if f["contestada"]]
    cli = clientes(filas)
    n_cli = len(cli)
    con_acuerdo = [c for c in cli.values() if c["segmento"] == "acuerdo"]
    cont_cerradas = _cerradas(cont, VENTANA_DIAS)
    resueltas = sum(1 for f in cont_cerradas if f["min_siguiente"] is None)
    valor_acuerdos = sum(c["acuerdo_valor"] or 0 for c in con_acuerdo)
    valor_pagos = sum(c["pago_valor"] or 0 for c in cli.values() if c["segmento"] == "acuerdo")
    return {
        "llamadas": len(filas), "clientes": n_cli,
        "contestadas": len(cont), "pct_contestadas": _pct(len(cont), len(filas)),
        "no_contestadas": len(filas) - len(cont),
        "espera_mediana": _mediana([f["espera"] for f in cont]),
        "hablado_mediana": _mediana([f["hablado"] for f in cont]),
        "gestionadas": sum(1 for f in cont if f["gestion_ts"]),
        "pct_gestionadas": _pct(sum(1 for f in cont if f["gestion_ts"]), len(cont)),
        "cli_atendidos": sum(c["contestadas"] > 0 for c in cli.values()),
        "cli_contactados": sum(c["contactado"] for c in cli.values()),
        "cli_acuerdo": len(con_acuerdo), "pct_acuerdo": _pct(len(con_acuerdo), n_cli),
        "valor_acuerdos": valor_acuerdos,
        "cli_pago": sum(1 for c in con_acuerdo if c["pago_dia"]), "valor_pagos": valor_pagos,
        "valor_acuerdo_por_atendida": round(valor_acuerdos / len(cont)) if cont else 0,
        "valor_pago_por_atendida": round(valor_pagos / len(cont)) if cont else 0,
        "cli_repiten": sum(c["llamadas"] > 1 or c["llamadas_previas"] > 0 for c in cli.values()),
        "pct_repiten": _pct(sum(c["llamadas"] > 1 or c["llamadas_previas"] > 0 for c in cli.values()), n_cli),
        "resueltas_primer_contacto": resueltas, "base_resolucion": len(cont_cerradas),
        "pct_resolucion": _pct(resueltas, len(cont_cerradas)),
        "con_disparador": sum(1 for f in filas if f["disparo_canal"]),
        "pct_con_disparador": _pct(sum(1 for f in filas if f["disparo_canal"]), len(filas)),
        "encuesta_prom": round(statistics.mean(e), 2) if (e := [f["encuesta"] for f in cont if f["encuesta"]]) else None,
    }


def _variacion(actual, anterior):
    salida = {}
    for k, v in actual.items():
        p = anterior.get(k)
        if isinstance(v, (int, float)) and isinstance(p, (int, float)) and not isinstance(v, bool):
            salida[k] = {"anterior": p, "relativa": round(100 * (v - p) / p, 1) if p else None}
    return salida


def _por(filas, clave_fn, orden=None):
    """Llamadas agrupadas por una clave, con sus indicadores."""
    grupos = defaultdict(list)
    for f in filas:
        grupos[clave_fn(f)].append(f)
    salida = []
    for k, ls in grupos.items():
        cont = [f for f in ls if f["contestada"]]
        cli = clientes(ls)
        con_acuerdo = [c for c in cli.values() if c["segmento"] == "acuerdo"]
        salida.append({
            "clave": k, "llamadas": len(ls), "clientes": len(cli), "contestadas": len(cont),
            "pct_contestadas": _pct(len(cont), len(ls)),
            "hablado_mediana": _mediana([f["hablado"] for f in cont]),
            "pct_gestionadas": _pct(sum(1 for f in cont if f["gestion_ts"]), len(cont)),
            "contactadas": sum(f["gestion_estado"] == CONTACTADO for f in cont),
            "cli_acuerdo": len(con_acuerdo), "pct_acuerdo": _pct(len(con_acuerdo), len(cli)),
            "valor_acuerdos": sum(c["acuerdo_valor"] or 0 for c in con_acuerdo),
            "encuesta_prom": round(statistics.mean(e), 2) if (e := [f["encuesta"] for f in cont if f["encuesta"]]) else None,
        })
    return sorted(salida, key=orden or (lambda x: -x["llamadas"]))


def _atencion_por(filas, clave_fn, orden=None):
    """Indicadores de atención (y acuerdos) por una clave: tipo de atención, motivo o cola."""
    grupos = defaultdict(list)
    for f in filas:
        grupos[clave_fn(f)].append(f)
    salida = []
    for k, ls in grupos.items():
        cont = [f for f in ls if f["contestada"]]
        cerradas = _cerradas(cont, VENTANA_DIAS)
        cli = clientes(ls)
        salida.append({
            "clave": k, "llamadas": len(ls), "clientes": len(cli), "contestadas": len(cont),
            "pct_contestadas": _pct(len(cont), len(ls)), "perdidas": len(ls) - len(cont),
            "espera_mediana": _mediana([f["espera"] for f in cont]),
            "hablado_mediana": _mediana([f["hablado"] for f in cont]),
            "pct_gestionadas": _pct(sum(1 for f in cont if f["gestion_ts"]), len(cont)),
            "pct_vuelven": _pct(sum(1 for f in cerradas if f["min_siguiente"] is not None), len(cerradas)),
            "cli_acuerdo": sum(1 for c in cli.values() if c["segmento"] == "acuerdo"),
            "pct_acuerdo": _pct(sum(1 for c in cli.values() if c["segmento"] == "acuerdo"), len(cli)),
        })
    return sorted(salida, key=orden or (lambda x: -x["llamadas"]))


def _rango_barridos(b):
    if b is None:
        return "Sin dato"
    return "0" if b == 0 else "1-3" if b <= 3 else "4-10" if b <= 10 else "11+"


# ─────────────────────────────────────────────────────────────────────────────
# Agentes necesarios (Erlang C)
# ─────────────────────────────────────────────────────────────────────────────

def erlang_c(trafico: float, agentes: int) -> float:
    """Probabilidad de que una llamada espere (Erlang C), con tráfico en erlangs."""
    if agentes <= trafico:
        return 1.0
    b = 1.0
    for k in range(1, agentes + 1):  # Erlang B iterativo
        b = trafico * b / (k + trafico * b)
    return agentes * b / (agentes - trafico * (1 - b))


def agentes_necesarios(llamadas_hora: float, tmo: float) -> int:
    """Mínimo de agentes para contestar el NIVEL_SERVICIO de las llamadas en SEGUNDOS_SERVICIO."""
    if llamadas_hora <= 0 or not tmo:
        return 0
    trafico = llamadas_hora * tmo / 3600
    n = max(1, math.ceil(trafico))
    while n < 200:
        servicio = 1 - erlang_c(trafico, n) * math.exp(-(n - trafico) * SEGUNDOS_SERVICIO / tmo)
        if servicio >= NIVEL_SERVICIO:
            return n
        n += 1
    return n


def dimensionamiento(filas, desde: date, hasta: date) -> dict:
    """Por día de la semana × hora: llamadas promedio, % perdidas, agentes que contestaron y agentes necesarios."""
    cont = [f for f in filas if f["contestada"]]
    habla = [f["hablado"] for f in cont if f["hablado"]]
    # Tiempo después de colgar hasta registrar la gestión (mediana), como trabajo posterior a la llamada.
    posterior = [max(0, f["min_gestion"] * 60 - (f["espera"] or 0) - f["hablado"])
                 for f in cont if f["min_gestion"] is not None and f["min_gestion"] >= 0 and f["hablado"]]
    posterior = min(_mediana(posterior) or 0, 900)
    tmo = (statistics.mean(habla) if habla else 0) + posterior

    fin = min(hasta, hoy())
    dias_por_dow = Counter((desde + timedelta(days=i)).isoweekday() for i in range((fin - desde).days + 1))
    celdas = defaultdict(list)
    for f in filas:
        celdas[(_dow_iso(f["dow"]), f["hora"])].append(f)
    salida = []
    for (dow, hora), ls in sorted(celdas.items()):
        n_dias = dias_por_dow.get(dow) or 1
        por_dia = defaultdict(set)
        for f in ls:
            if f["contestada"]:
                por_dia[f["dia"]].add(f["agente"])
        promedio = len(ls) / n_dias
        salida.append({
            "dow": dow, "dia_semana": DIAS_SEMANA[dow - 1], "hora": hora, "llamadas": len(ls),
            "promedio": round(promedio, 1),
            "perdidas": sum(1 for f in ls if not f["contestada"]),
            "pct_perdidas": _pct(sum(1 for f in ls if not f["contestada"]), len(ls)),
            "agentes_contestaron": round(sum(len(a) for a in por_dia.values()) / n_dias, 1),
            "agentes_necesarios": agentes_necesarios(promedio, tmo),
        })
    return {"celdas": salida, "tmo": round(tmo), "hablado_prom": round(statistics.mean(habla)) if habla else None,
            "posterior": round(posterior), "nivel": int(NIVEL_SERVICIO * 100), "segundos": SEGUNDOS_SERVICIO}


def _dow_iso(dow_bq):
    """DAYOFWEEK de BigQuery (1 = domingo) → ISO (1 = lunes, 7 = domingo)."""
    return 7 if dow_bq == 1 else dow_bq - 1


# ─────────────────────────────────────────────────────────────────────────────
# Tablero
# ─────────────────────────────────────────────────────────────────────────────

def _perdidas(filas) -> dict:
    nc = [f for f in filas if not f["contestada"]]
    cli = clientes(filas)
    por_tipo = Counter(tipo_perdida(f) for f in nc)
    por_rec = Counter(recuperacion(f) for f in nc)
    devueltas = [f for f in nc if recuperacion(f) == "devuelta"]
    # Conversión: clientes con acuerdo según cómo se recuperó su llamada perdida.
    conv = {}
    for clave in RECUPERACION:
        clis = {f["cli"] for f in nc if recuperacion(f) == clave}
        conv[clave] = {"clientes": len(clis), "con_acuerdo": sum(1 for c in clis if cli[c]["segmento"] == "acuerdo"),
                       "pct_acuerdo": _pct(sum(1 for c in clis if cli[c]["segmento"] == "acuerdo"), len(clis))}
    return {
        "llamadas": len(nc), "clientes": len({f["cli"] for f in nc}),
        "por_tipo": [{"clave": k, "nombre": PERDIDAS[k][0], "arregla": PERDIDAS[k][1], "llamadas": por_tipo[k],
                      "pct": _pct(por_tipo[k], len(nc))} for k in PERDIDAS if por_tipo[k]],
        "por_recuperacion": [{"clave": k, "nombre": v, "llamadas": por_rec[k], "pct": _pct(por_rec[k], len(nc)),
                              **conv[k]} for k, v in RECUPERACION.items()],
        "devueltas_2h": sum(1 for f in devueltas if f["min_devolucion"] <= 120),
        "pct_devueltas_2h": _pct(sum(1 for f in devueltas if f["min_devolucion"] <= 120), len(nc)),
        "devueltas_contactadas": sum(1 for f in devueltas if f["contactado_despues"]),
        "mediana_devolucion_min": _mediana([f["min_devolucion"] for f in devueltas]),
        "sin_buscar_clientes": sum(1 for c in cli.values() if c["segmento"] == "sin_atender"),
        "clientes_nunca_atendidos": sum(1 for c in cli.values() if c["segmento"] in ("devuelto", "sin_atender")),
    }


def _disparadores(filas) -> dict:
    """Qué tocó al cliente antes de llamar: por canal y por campaña (con su conversión y su motivo más común)."""
    por_canal = _por(filas, _disparador)
    campanas = _por(filas, campana_de)
    for c in campanas:
        de = [f for f in filas if campana_de(f) == c["clave"] and f["contestada"] and f["resultado"]]
        c["resultado_top"] = Counter(f["resultado"] for f in de).most_common(1)[0][0] if de else None
        c["canal"], _, c["campana"] = c["clave"].partition(" · ")
    horas = [f["disparo_horas"] for f in filas if f["disparo_horas"] is not None]
    return {"por_canal": por_canal, "por_campana": campanas,
            "pct_24h": _pct(sum(1 for h in horas if h <= 24), len(filas)),
            "mediana_horas": _mediana(horas)}


def _fmt_plata(v):
    return f"$ {round(v or 0):,}".replace(",", ".")


def _fmt_num(v):
    return f"{round(v or 0):,}".replace(",", ".")


def _fmt_pct(v):
    """Porcentaje con coma decimal (formato Colombia)."""
    return f"{v or 0:.1f}".replace(".", ",").replace(",0", "") + " %"


# Grupo de cada recomendación en la Conclusión (mismo orden que el tablero).
GRUPOS_RECOMENDACION = ["Demanda", "Resultado", "Llamadas perdidas"]
GRUPO_RECOMENDACION = {"Demanda": "Demanda", "Qué hace llamar": "Demanda",
                       "Resultado": "Resultado", "Lo que se pierde": "Resultado", "Barridos": "Resultado", "Agentes": "Resultado",
                       "Atención": "Llamadas perdidas", "Día crítico": "Llamadas perdidas", "Faltan agentes": "Llamadas perdidas",
                       "Llamadas perdidas": "Llamadas perdidas"}


def _plata_corta(v):
    """$ 17 millones / $ 526.352."""
    v = v or 0
    if abs(v) >= 1_000_000:
        return f"$ {v / 1_000_000:,.0f} millones".replace(",", ".")
    return _fmt_plata(v)


def _dia_txt(d: date) -> str:
    return f"{DIAS_SEMANA[d.weekday()].lower()} {d:%d/%m}"


def _periodo_txt(desde: date, hasta: date) -> str:
    return f"el {_dia_txt(desde)}" if desde == hasta else f"del {desde:%d/%m} al {hasta:%d/%m}"


def _habiles(desde: date, hasta: date) -> int:
    """Días de lunes a sábado sin festivos (los días en que la línea atiende)."""
    from contacto import _es_festivo
    n, d = 0, desde
    while d <= hasta:
        n += d.weekday() < 6 and not _es_festivo(d)
        d += timedelta(days=1)
    return n


def _texto_demanda(t: dict) -> tuple:
    """Demanda en palabras: cuántos clientes llamaron y, por día hábil, contra los mismos
    días del mes anterior (comparar el total engaña cuando uno de los periodos cae en
    domingo o festivo: un martes contra un domingo daba +4500 %)."""
    k = t["kpis"]
    desde, hasta = date.fromisoformat(t["desde"]), date.fromisoformat(t["hasta"])
    texto = (f"{_periodo_txt(desde, hasta).capitalize()} llamaron {_fmt_num(k['clientes'])} clientes "
             f"({_fmt_num(k['llamadas'])} llamadas).")
    anterior = (t["variacion"].get("llamadas") or {}).get("anterior")
    if anterior is None:
        return texto, ""
    a0, ah = date.fromisoformat(t["anterior_desde"]), date.fromisoformat(t["anterior_hasta"])
    hab, hab_ant = _habiles(desde, hasta), _habiles(a0, ah)
    periodo_ant = _periodo_txt(a0, ah)
    ver_semana = "Para saber si es mucho o poco, mira la tarjeta «Día de la semana»."
    if desde == hasta == date.fromisoformat(t["hoy"]):
        return texto + " El día va en curso, por eso no se compara con el mes anterior.", ver_semana
    if desde == hasta:
        # Un día solo se compara con uno del mismo tipo: entre semana o sábado (medio día).
        clase = lambda d: "no hábil" if not _habiles(d, d) else "sábado" if d.weekday() == 5 else "entre semana"
        if clase(desde) != clase(a0):
            motivo = {"no hábil": "no fue día hábil", "sábado": "solo se atendió medio día",
                      "entre semana": "fue un día completo"}[clase(a0)]
            return (texto + f" No se compara con el mismo día del mes anterior: el {_dia_txt(a0)} {motivo}.",
                    ver_semana)
    if not hab or not hab_ant:
        return (texto + f" No se compara con el mes anterior: {periodo_ant} no tuvo días hábiles.",
                ver_semana if desde == hasta else "")
    por_dia, por_dia_ant = k["llamadas"] / hab, anterior / hab_ant
    if hab > 1:
        texto += f" Son {_fmt_num(por_dia)} llamadas por día hábil."
    if por_dia_ant < 1:
        return texto + f" El mes anterior, {periodo_ant}, casi no hubo llamadas ({_fmt_num(anterior)}).", ""
    cambio = 100 * (por_dia - por_dia_ant) / por_dia_ant
    if abs(cambio) < 5:
        comp = "casi lo mismo que"
    else:
        comp = f"{abs(round(cambio))} % {'más' if cambio > 0 else 'menos'} que"
    return (texto + f" Es {comp} el mes anterior, {periodo_ant}, cuando hubo "
            f"{_fmt_num(por_dia_ant)} llamadas{'' if hab_ant == 1 else ' por día hábil'}."), ""


def conclusiones(t: dict) -> list:
    """Recomendaciones cortas: una idea por hallazgo, con su nivel (bien/atencion/critico/info) y qué hacer."""
    k, var, per, dim = t["kpis"], t["variacion"], t["perdidas"], t["dimensionamiento"]
    p0 = lambda v: f"{round(v or 0)} %"
    salida = []

    def agregar(nivel, tema, texto, accion=""):
        salida.append({"nivel": nivel, "tema": tema, "texto": texto, "accion": accion,
                       "grupo": GRUPO_RECOMENDACION.get(tema, "Resultado")})

    if not k["llamadas"]:
        return salida

    # Demanda y qué hace llamar
    texto, accion = _texto_demanda(t)
    agregar("info", "Demanda", texto, accion)
    campanas = [c for c in t["disparadores"]["por_campana"] if c["llamadas"] >= MIN_VOLUMEN and c["clave"] != SIN_DISPARADOR]
    if campanas:
        mejor = max(campanas, key=lambda c: c["pct_acuerdo"])
        agregar("info", "Qué hace llamar",
                f"El {p0(k['pct_con_disparador'])} llamó después de un SMS o IVR. "
                f"La campaña que más convierte: {mejor['campana']} ({p0(mejor['pct_acuerdo'])} cierra acuerdo).",
                "Repetir esa campaña.")

    # Atención
    pc = k["pct_contestadas"]
    nivel = "bien" if pc >= META_CONTESTADAS else "atencion" if pc >= META_CONTESTADAS - 10 else "critico"
    principal = max(per["por_tipo"], key=lambda x: x["llamadas"], default=None)
    texto = f"Se contestó el {p0(pc)} (meta {META_CONTESTADAS} %)."
    if principal and principal["clave"] in ("time_out", "cola"):
        texto += " La mayoría se pierde porque no hay agente libre."
    elif principal:
        texto += f" La mayoría se pierde por: {principal['nombre'].lower()}."
    agregar(nivel, "Atención", texto, "Sumar agentes en las horas pico." if nivel != "bien" else "")
    dias = [d for d in t["por_dia_semana"] if d["llamadas"] >= MIN_VOLUMEN]
    if dias:
        peor = min(dias, key=lambda d: d["pct_contestadas"])
        if peor["pct_contestadas"] < META_CONTESTADAS:
            agregar("critico" if peor["pct_contestadas"] < 70 else "atencion", "Día crítico",
                    f"El {peor['clave'].lower()} se pierde el {p0(100 - peor['pct_contestadas'])} de las llamadas.",
                    f"Más agentes el {peor['clave'].lower()}.")
    faltan = [c for c in dim["celdas"] if c["agentes_contestaron"] < c["agentes_necesarios"] and c["llamadas"] >= 5
              and c["pct_perdidas"] >= 15]
    if faltan:
        lista = ", ".join(f"{c['dia_semana'].lower()} {c['hora']}:00" for c in sorted(faltan, key=lambda c: -c["perdidas"])[:3])
        agregar("atencion", "Faltan agentes", f"Las horas que más pierden: {lista}.", "Mover turnos a esas horas.")

    if t.get("tipo") == "sin_agente":   # pago, menú u otra opción: nunca pasan a un agente, solo se cuentan
        return [x for x in salida if x["tema"] == "Demanda"]
    if not t.get("mide_acuerdos", True):   # servicio: solo atención
        return [x for x in salida if x["grupo"] != "Resultado" and x["tema"] != "Qué hace llamar"] + (
            [_recomendacion_perdidas(per)] if per["llamadas"] else [])

    # Resultado
    agregar("bien" if k["pct_acuerdo"] >= 30 else "atencion", "Resultado",
            f"{round(k['pct_acuerdo'])} de cada 100 clientes cierran acuerdo. Cada llamada atendida deja "
            f"{_plata_corta(k['valor_acuerdo_por_atendida'])} en acuerdos.")
    sin_atender = per["clientes_nunca_atendidos"]
    if sin_atender and k["cli_atendidos"] and k["valor_pagos"]:
        agregar("atencion", "Lo que se pierde",
                f"{_fmt_num(sin_atender)} clientes nunca fueron atendidos. Atenderlos podría dejar unos "
                f"{_plata_corta(sin_atender * k['valor_pagos'] / k['cli_atendidos'])}, si pagan como los que sí se atendieron.",
                "Atenderlos justifica más agentes.")
    barr = {b["clave"]: b for b in t["por_barridos"]}
    if barr.get("11+", {}).get("clientes", 0) >= MIN_VOLUMEN and barr.get("1-3", {}).get("clientes", 0) >= MIN_VOLUMEN:
        agregar("atencion", "Barridos",
                f"Con 11 o más barridos cierra el {p0(barr['11+']['pct_acuerdo'])}; con 1 a 3, el {p0(barr['1-3']['pct_acuerdo'])}.",
                "Bajar la marcación a los muy barridos.")
    agentes = [a for a in t["por_agente"] if a["llamadas"] >= MIN_VOLUMEN]
    if len(agentes) >= 2:
        mejor, peor = max(agentes, key=lambda a: a["pct_acuerdo"]), min(agentes, key=lambda a: a["pct_acuerdo"])
        if mejor["pct_acuerdo"] - peor["pct_acuerdo"] >= 10:
            agregar("atencion", "Agentes", f"{mejor['clave']} cierra el {p0(mejor['pct_acuerdo'])}; {peor['clave']}, el {p0(peor['pct_acuerdo'])}.",
                    "Replicar lo que hace el que más cierra.")

    # Recuperación
    if per["llamadas"]:
        salida.append(_recomendacion_perdidas(per))
    return salida


def _recomendacion_perdidas(per) -> dict:
    nivel = "bien" if per["pct_devueltas_2h"] >= 50 else "atencion" if per["pct_devueltas_2h"] >= 25 else "critico"
    return {"nivel": nivel, "tema": "Llamadas perdidas", "grupo": "Llamadas perdidas",
            "texto": f"Solo el {round(per['pct_devueltas_2h'] or 0)} % se devuelve en menos de 2 horas; "
                     f"{_fmt_num(per['sin_buscar_clientes'])} clientes siguen sin contactar.",
            "accion": "Devolverles hoy (Positivos › Sin atender)." if per["sin_buscar_clientes"] else ""}


def lista_campanas(filas) -> list:
    """Campañas que hicieron llamar (para el filtro), de más a menos llamadas."""
    return [{"clave": k, "llamadas": n} for k, n in Counter(campana_de(f) for f in filas).most_common()]


def destacados(t: dict) -> dict:
    """Lo mejor y lo peor del periodo: campañas, horas, día, causa de pérdida, agente y perfil (con volumen mínimo)."""
    con_volumen = lambda lista, n=MIN_VOLUMEN: [x for x in lista if x["llamadas"] >= n]
    campanas = [c for c in con_volumen(t["disparadores"]["por_campana"]) if c["clave"] != SIN_DISPARADOR]
    horas = con_volumen(t["por_hora"])
    dias = con_volumen(t["por_dia_semana"])
    agentes = con_volumen(t["por_agente"])
    perfiles = [b for b in t["por_barridos"] if b["clientes"] >= MIN_VOLUMEN and b["clave"] != "Sin dato"]
    tipos = t["perdidas"]["por_tipo"]
    mejor = lambda lista, k: max(lista, key=lambda x: x[k]) if lista else None
    peor = lambda lista, k: min(lista, key=lambda x: x[k]) if lista else None
    return {
        "campana_mas_rentable": mejor(campanas, "pct_acuerdo"), "campana_menos_rentable": peor(campanas, "pct_acuerdo"),
        "campana_mas_llamadas": mejor(campanas, "llamadas"),
        "mejor_hora": mejor(horas, "pct_contestadas"), "peor_hora": peor(horas, "pct_contestadas"),
        "peor_dia": peor(dias, "pct_contestadas"), "mejor_agente": mejor(agentes, "pct_acuerdo"),
        "causa_perdida": max(tipos, key=lambda x: x["llamadas"]) if tipos else None,
        "mejor_perfil": mejor(perfiles, "pct_acuerdo"),
    }


def tablero(client, desde: date, hasta: date, operacion: str = "", campana: str = "", tipo: str = TIPO_DEFECTO,
            refrescar: bool = False) -> dict:
    tipo = tipo_valido(tipo)
    datos = llamadas(client, desde, hasta, refrescar)
    por_operacion = filtrar(datos["actual"], operacion, "", tipo)
    todas_tipos = filtrar(datos["actual"], operacion, campana)   # "Por qué llaman": todos los tipos
    filas = filtrar(datos["actual"], operacion, campana, tipo)
    # El periodo anterior no trae la campaña que hizo llamar (costaría el doble): con campaña no se compara.
    previas = [] if campana else filtrar(datos["anterior"], operacion, "", tipo)
    # Comparación justa: el mes anterior con el mismo plazo para cerrar que ha tenido este periodo.
    previas = igualar_plazo(previas)
    k, k_ant = kpis(filas), kpis(previas)
    # Llamadas cuyo plazo de 7 días aún no termina (la página dice "al mismo plazo" si hay alguna).
    abierta = (hoy() - timedelta(days=VENTANA_DIAS + 1)).isoformat()
    k["llamadas_en_curso"] = sum(1 for f in filas if f["dia"] >= abierta)
    perdidas = _perdidas(filas)
    k["pct_devueltas_2h"], k_ant["pct_devueltas_2h"] = perdidas["pct_devueltas_2h"], _perdidas(previas)["pct_devueltas_2h"]
    cont = [f for f in filas if f["contestada"]]

    embudo = [("Llamaron", k["clientes"]), ("Los atendieron", k["cli_atendidos"]),
              ("Contactados en la gestión", k["cli_contactados"]), ("Acuerdo en 7 días", k["cli_acuerdo"]),
              ("Pago en 7 días", k["cli_pago"])]
    calidad = {
        "contestadas": len(cont),
        "sin_gestion": sum(1 for f in cont if not f["gestion_ts"]),
        "otra_etiqueta": sum(1 for f in cont if f["gestion_ts"] and f["gestion_etiqueta"] != "LLAMADA INBOUND"),
        "otro_gestor": sum(1 for f in cont if f["gestion_ts"] and f["gestor"] and f["gestor"] != f["agente"]),
        "sin_intradia": sum(1 for c in clientes(filas).values() if c["localizado"] is None),
    }
    por_dia_semana = _por(filas, lambda f: DIAS_SEMANA[_dow_iso(f["dow"]) - 1],
                          orden=lambda x: DIAS_SEMANA.index(x["clave"]))
    t = {
        "desde": desde.isoformat(), "hasta": hasta.isoformat(), "operacion": operacion, "campana": campana,
        "tipo": tipo, "mide_acuerdos": tipo == "todos" or TIPOS[tipo][2],
        "tipos": [{"clave": k, "nombre": v[0], "detalle": v[1], "mide_acuerdos": v[2]} for k, v in TIPOS.items()],
        "por_tipo_atencion": _atencion_por(todas_tipos, lambda f: f["tipo"], orden=lambda x: list(TIPOS).index(x["clave"])),
        "por_motivo": _atencion_por(todas_tipos, lambda f: f["motivo"], orden=lambda x: ORDEN_MOTIVOS.index(x["clave"])),
        "por_cola": _atencion_por(todas_tipos, lambda f: f["cola"]),
        "un_dia": desde == hasta,
        "anterior_desde": datos["anterior_desde"], "anterior_hasta": datos["anterior_hasta"],
        "ultima_llamada": datos["ultima_llamada"], "ultima_gestion": datos["ultima_gestion"],
        "hoy": hoy().isoformat(), "ventana_abierta_desde": (hoy() - timedelta(days=VENTANA_DIAS + 1)).isoformat(),
        "meta_contestadas": META_CONTESTADAS, "grupos_recomendacion": GRUPOS_RECOMENDACION,
        "kpis": k, "variacion": _variacion(k, k_ant) if previas else {}, "embudo": embudo,
        "por_dia": _por(filas, lambda f: f["dia"], orden=lambda x: x["clave"]),
        "por_hora": _por(filas, lambda f: f["hora"], orden=lambda x: x["clave"]),
        "por_dia_semana": por_dia_semana,
        "por_agente": _por(cont, lambda f: f["agente"]),
        "por_grupo": _por(filas, lambda f: f["grupo"]),
        "por_operador": _por(filas, lambda f: f["operador"] or "Sin operación"),
        "por_resultado": _por(cont, lambda f: f["resultado"] or "Sin gestión"),
        "por_barridos": _por(filas, lambda f: _rango_barridos(f["barridos"]),
                             orden=lambda x: ["0", "1-3", "4-10", "11+", "Sin dato"].index(x["clave"])),
        "por_localizado": _por(filas, lambda f: f["localizado"] or "Sin dato"),
        "por_repite": _por(filas, lambda f: "Primera vez (30 días)" if not f["llamadas_previas"] else "Ya había llamado"),
        "perdidas": perdidas, "disparadores": _disparadores(filas),
        "dimensionamiento": dimensionamiento(filas, desde, hasta), "calidad": calidad,
        "operaciones": catalogo_operaciones(datos["actual"]), "campanas": lista_campanas(por_operacion),
        "semana": semana(client, operacion, refrescar),
    }
    for x in t["por_tipo_atencion"]:
        x["nombre"], x["detalle"], x["mide_acuerdos"] = TIPOS[x["clave"]]
    t["conclusiones"] = conclusiones(t)
    t["destacados"] = destacados(t)
    return t


def positivos(client, desde: date, hasta: date, operacion: str = "", campana: str = "", tipo: str = TIPO_DEFECTO,
              refrescar: bool = False) -> dict:
    tipo = tipo_valido(tipo)
    datos = llamadas(client, desde, hasta, refrescar)
    filas = filtrar(datos["actual"], operacion, campana, tipo)
    cli = sorted(clientes(filas).values(), key=lambda c: c["ultima"], reverse=True)
    nuevo = lambda g: {"grupo": g, **{s: 0 for s in SEGMENTOS}, "total": 0, "_camp": Counter()}
    grupos = {g: nuevo(g) for g in GRUPOS_OPERACION}
    tabla = {}
    for c in cli:   # ojo: no reusar el nombre "campana" (es el filtro que se devuelve a la página)
        camp_cli = f"{c['disparo_canal']} · {c['disparo_campana']}" if c["disparo_canal"] else SIN_DISPARADOR
        g = grupos.setdefault(c["grupo"], nuevo(c["grupo"]))
        g[c["segmento"]] += 1
        g["total"] += 1
        g["_camp"][camp_cli] += 1
        t = tabla.setdefault((c["grupo"], camp_cli), {"grupo": c["grupo"], "campana": camp_cli, **{s: 0 for s in SEGMENTOS},
                                                     "clientes": 0, "valor_acuerdos": 0})
        t[c["segmento"]] += 1
        t["clientes"] += 1
        t["valor_acuerdos"] += c["acuerdo_valor"] or 0 if c["segmento"] == "acuerdo" else 0
    for g in grupos.values():   # tortas: clientes por campaña que los hizo llamar, en cada operación
        g["por_campana"] = [{"campana": k, "total": n} for k, n in g.pop("_camp").most_common()]
    campanas_tabla = sorted(tabla.values(), key=lambda t: (-t["clientes"], t["campana"]))
    for t in campanas_tabla:
        t["pct_acuerdo"] = _pct(t["acuerdo"], t["clientes"])
    return {
        "campanas_tabla": campanas_tabla,
        "desde": desde.isoformat(), "hasta": hasta.isoformat(), "operacion": operacion, "campana": campana,
        "tipo": tipo, "tipo_txt": "Todos" if tipo == "todos" else TIPOS[tipo][0],
        "ultima_llamada": datos["ultima_llamada"], "ultima_gestion": datos["ultima_gestion"],
        "ventana_abierta_desde": (hoy() - timedelta(days=VENTANA_DIAS + 1)).isoformat(),
        "segmentos": {k: {"nombre": v[0], "detalle": v[1], "clientes": sum(c["segmento"] == k for c in cli)}
                      for k, v in SEGMENTOS.items()},
        "total": len(cli), "total_llamadas": len(filas), "grupos": list(grupos.values()), "sin_operacion": SIN_OPERACION,
        "operaciones": catalogo_operaciones(datos["actual"]),
        "campanas": lista_campanas(filtrar(datos["actual"], operacion, "", tipo)),
        "personas": cli[:MAX_PERSONAS], "total_personas": len(cli), "max": MAX_PERSONAS,
    }


LISTAS = {  # tarjeta del tablero → qué clientes trae su Excel
    "todos": lambda c: True,
    "contestadas": lambda c: c["contestadas"] > 0,
    "perdidas": lambda c: c["perdidas"] > 0,
    "acuerdo": lambda c: c["segmento"] == "acuerdo",
    "pago": lambda c: c["segmento"] == "acuerdo" and bool(c["pago_valor"]),
    "valor": lambda c: c["contestadas"] > 0,
    "repiten": lambda c: c["repite_7d"],
}
CAMPOS_GRUPO = {"campana", "disparo_canal", "resultados", "tipos_perdida", "recuperaciones", "agentes", "rango_barridos",
                "localizado", "repite"}


def filtro_grupo(grupo: str):
    """'campo:valor' → función sobre un cliente (mismas reglas que abrirDetalle en el tablero)."""
    campo, _, valor = (grupo or "").partition(":")
    if campo not in CAMPOS_GRUPO:
        raise FiltroInvalido("Grupo inválido.")
    if campo == "disparo_canal":
        return lambda c: (c["disparo_canal"] or SIN_DISPARADOR) == valor
    if campo == "campana":
        return lambda c: (f"{c['disparo_canal']} · {c['disparo_campana']}" if c["disparo_canal"] else SIN_DISPARADOR) == valor
    if campo == "resultados" and valor == "Sin gestión":
        return lambda c: c["contestadas"] > 0 and not c["resultados"]
    if campo == "localizado":
        return lambda c: (c["localizado"] or "Sin dato") == valor
    if campo in ("resultados", "tipos_perdida", "recuperaciones", "agentes"):
        return lambda c: valor in (c[campo] or [])
    return lambda c: c[campo] == valor


COLUMNAS_CLIENTE = {
    "segmento_txt": "Segmento", "tipo_txt": "Tipo de atención", "estado_txt": "Estado del cliente", "motivo": "Motivo",
    "cola": "Cola", "cli": "Contacto__c", "nombre": "Nombre", "telefono": "Teléfono", "operador": "Operador",
    "grupo": "Grupo de operación", "llamadas": "Llamadas", "contestadas": "Contestadas", "primera": "Primera llamada",
    "ultima": "Última llamada", "agente": "Agente que atendió", "resultado": "Resultado de la gestión",
    "explicacion": "Explicación", "observacion": "Observación", "devuelta_min": "Minutos hasta la devolución",
    "contactado_despues": "Contactado en la devolución", "disparo_canal": "Qué lo hizo llamar (canal)",
    "disparo_campana": "Qué lo hizo llamar (campaña)", "acuerdo_dia": "Fecha del acuerdo",
    "acuerdo_valor": "Valor del acuerdo", "acuerdo_canal": "Canal del acuerdo", "vigente_fecha": "Acuerdo vigente anterior (fecha)",
    "vigente_estado": "Acuerdo vigente anterior (estado)", "pago_dia": "Fecha del pago", "pago_valor": "Valor pagado",
    "ult_canal_contacto": "Último canal de contacto antes de llamar", "ult_fecha_contacto": "Fecha de ese contacto",
    "llamadas_previas": "Llamadas en los 30 días anteriores", "gestiones_antes": "Gestiones en los 90 días anteriores",
    "localizado": "Localizado", "barridos": "Barridos del mes", "saldo": "Saldo capital",
}
COLUMNAS_LLAMADA = {
    "recibida": "Recibida", "id_llamada": "Id llamada", "tipo_txt": "Tipo de atención", "motivo": "Motivo",
    "opcion": "Opción", "cola": "Cola", "estado_txt": "Estado del cliente", "cli": "Contacto__c", "nombre": "Nombre", "telefono": "Teléfono",
    "operador": "Operador (al llamar)", "grupo": "Grupo de operación", "contestada": "Contestada",
    "perdida_txt": "Por qué se perdió", "recuperacion_txt": "Qué pasó después", "agente": "Agente",
    "cuelgue": "Cuelgue", "horario": "Horario", "espera": "Espera (s)", "hablado": "Hablado (s)", "encuesta": "Encuesta",
    "gestion_ts": "Gestión", "min_gestion": "Minutos hasta la gestión", "gestion_etiqueta": "Etiqueta de la gestión",
    "gestion_estado": "Estado de contacto", "resultado": "Resultado", "accion": "Acción", "explicacion": "Explicación",
    "observacion": "Observación", "gestor": "Registró la gestión", "min_devolucion": "Minutos hasta la devolución",
    "contactado_despues": "Contactado en la devolución", "min_siguiente": "Minutos hasta que volvió a llamar",
    "disparo_canal": "Qué lo hizo llamar (canal)", "disparo_campana": "Qué lo hizo llamar (campaña)",
    "disparo_horas": "Horas desde ese toque", "ult_canal_contacto": "Último canal de contacto antes",
    "ult_fecha_contacto": "Fecha de ese contacto", "canal_ult_intradia": "Canal_Ult_Contacto (intradía)",
    "llamadas_previas": "Llamadas 30 días antes", "gestiones_antes": "Gestiones 90 días antes",
    "contactos_antes": "Contactos 90 días antes", "acuerdo_dia": "Acuerdo (fecha)", "acuerdo_valor": "Acuerdo (valor)",
    "pago_dia": "Pago (fecha)", "pago_valor": "Pago (valor)", "localizado": "Localizado", "barridos": "Barridos del mes",
    "saldo": "Saldo capital",
}


def excel(client, desde: date, hasta: date, operacion: str = "", campana: str = "", tipo: str = TIPO_DEFECTO,
          segmento: str = "", lista: str = "", grupo: str = "") -> tuple:
    """(bytes, nombre): Clientes (con su segmento), Llamadas (detalle) y Reglas."""
    import pandas as pd

    tipo = tipo_valido(tipo)
    datos = llamadas(client, desde, hasta)
    filas = filtrar(datos["actual"], operacion, campana, tipo)
    if lista and lista not in LISTAS:
        raise FiltroInvalido("Lista inválida.")
    en_lista = LISTAS.get(lista) or LISTAS["todos"]
    en_grupo = filtro_grupo(grupo) if grupo else LISTAS["todos"]
    cli = [c for c in clientes(filas).values()
           if (not segmento or c["segmento"] == segmento) and en_lista(c) and en_grupo(c)]
    ids = {c["cli"] for c in cli}
    df_cli = pd.DataFrame([{**c, "segmento_txt": SEGMENTOS[c["segmento"]][0]} for c in cli],
                          columns=list(COLUMNAS_CLIENTE)).rename(columns=COLUMNAS_CLIENTE)
    det = [{**f, "perdida_txt": PERDIDAS[tipo_perdida(f)][0] if tipo_perdida(f) else "",
            "recuperacion_txt": RECUPERACION.get(recuperacion(f), "")} for f in filas if f["cli"] in ids]
    df_ll = pd.DataFrame(det, columns=list(COLUMNAS_LLAMADA)).rename(columns=COLUMNAS_LLAMADA)
    reglas = pd.DataFrame([
        ("Llamadas desde", desde.isoformat()), ("Llamadas hasta", hasta.isoformat()),
        ("Operación", operacion or "Todas"), ("Campaña que hizo llamar", campana or "Todas"),
        ("Tipo de atención", "Todos" if tipo == "todos" else TIPOS[tipo][0]),
        ("Tarjeta", lista or "—"), ("Grupo", grupo or "—"), ("Segmento", SEGMENTOS[segmento][0] if segmento else "Todos"),
        ("Datos de llamadas hasta", datos["ultima_llamada"] or "—"), ("Gestiones hasta", datos["ultima_gestion"] or "—"),
        ("", ""),
        ("Llamadas", "QNT_Comercial.inbound_qnt, todas las opciones del menú y todas las colas."),
        ("Tipo de atención", "Cobro = sin acuerdo con agente; Seguimiento = acuerdo vigente o pagado pte. paz y salvo; "
                             "Servicio = paz y salvo o fuera de cartera; Sin agente = pago, colgó en el menú u otra."),
        ("Estado del cliente", "Estado ACTUAL de sus acuerdos en Salesforce (no el del día de la llamada)."),
        ("Contestada", "Un agente atendió (agente distinto de 'no contestada')."),
        ("Gestión", "Primera gestión del cliente ese día desde 5 min antes de la llamada, con cualquier etiqueta "
                    "(MySql.qnt_GestionOportunidad)."),
        ("Devolución", "Gestión del cliente después de una llamada perdida y antes de que él volviera a llamar (7 días)."),
        ("Qué lo hizo llamar", "Último SMS entregado o IVR contestado en los 7 días anteriores a la llamada."),
        ("Último canal de contacto", "Etiqueta de la última gestión contactada antes de la llamada (90 días)."),
        ("Operador", "El de la llamada; perfil (localizado, barridos, saldo) del intradía del mes."),
        ("Acuerdo / pago", "Acuerdo_Pago__c / Registro_Pago__c (sin anulados) del día de la llamada a 7 días después."),
    ] + [(v[0], v[1]) for v in SEGMENTOS.values()], columns=["Dato", "Valor"])
    bio = io.BytesIO()
    with pd.ExcelWriter(bio, engine="openpyxl") as w:
        df_cli.to_excel(w, sheet_name="Clientes", index=False)
        df_ll.to_excel(w, sheet_name="Llamadas", index=False)
        reglas.to_excel(w, sheet_name="Reglas", index=False)
    sufijo = f"_{tipo}" + (f"_{segmento}" if segmento else f"_{lista}" if lista and lista != "todos" else "")
    if grupo:
        sufijo += "_" + "".join(ch if ch.isalnum() else "_" for ch in grupo.partition(":")[2].lower())[:40]
    if operacion:
        sufijo += "_" + operacion.replace("G:", "").replace("O:", "").replace(",", "-").lower()[:60]
    return bio.getvalue(), f"inbound_{desde:%Y%m%d}_{hasta:%Y%m%d}{sufijo}.xlsx"
