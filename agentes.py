"""
agentes.py — Análisis por agente casi en tiempo real (Performance → Agentes).

Fuentes (solo lectura de BigQuery):
  - SalesForce.User_RBK__c: agentes. Guarda historia (varias filas por Id): se
    toma la última por LastModifiedDate. backup_maestras.User_RBK__c es una
    copia de 2021 y no se usa.
  - MySql.qnt_GestionOportunidad (copia de SalesForce.Gestion_Oportunidad__c,
    iguales en un día cerrado pero casi en vivo; la de SalesForce llega con
    horas de atraso): gestiones y contactos por ges_userRbk. El recaudo sigue
    buscando la última gestión en Gestion_Oportunidad__c (180 días atrás).
  - SalesForce.Campanas_Marcador: llamadas que el marcador (EstaQ) pasó a un
    agente (user_RBK), con Tiempo_Hablado en segundos y quién colgó. Solo trae
    agente en Predictivo y Cola; los agentes de marcación manual no tienen
    tiempo hablado. Tarda ~30 min en aparecer.
  - Campanas.Campanas_intradia: operación del cliente (Operado_Por__c), ventas
    (acuerdos: Fecha_Acuerdo_de_Pago__c_1 en el periodo, agente =
    Agente_Call__c_1) y recaudo. Los pagos llegan hasta el día anterior. El
    rango Desde–Hasta se parte por mes: un mes cerrado se lee de su foto de
    cierre Tablas_Mensuales.Campanas_intradia_AAAA_MM y el mes actual del
    intradía de hoy (segmentos()).
  - EstaQ "Hora de Conexion y Desconexion" (estaq_agentes.py, días guardados en
    cache/estaq_agentes; aquí no se entra a EstaQ): turno, pausas, hablado,
    chats, tiempo muerto y % de ocupación por usuario EstaQ, cruzado con
    User_RBK__c por nombre (Name, Nombres__c + Apellidos__c y Agente de
    Campanas_Marcador). Se guarda todo 2026 (job estaq_agentes_historia).

Reglas (decididas con el usuario el 2026-10-14):
  - Operación = la del cliente gestionado (Operado_Por__c del intradía,
    agrupado con contacto.sql_grupo). Un agente puede trabajar varias
    operaciones; se evalúa en su operación principal (la de más gestiones +
    llamadas atendidas).
  - Contactos = cliente × día con al menos una gestión "Cliente contactado" del
    agente.
  - Recaudo: el del cliente (Recaudo_Mes_Actual en el mes; Valor_ultimo_pago
    del día en hoy/ayer) se asigna al agente de la última gestión del cliente
    hasta el día del pago (mirando DIAS_GESTION_RECAUDO hacia atrás).
  - Efectividad: dos indicadores, ventas por contacto y contactos por hora
    activa (de la primera a la última actividad de cada día). Cada agente se
    compara con el mejor de su operación: verde desde NIVEL_BUENO del mejor,
    rojo por debajo de NIVEL_CRITICO.

Sin Flask: el cliente de BigQuery llega como parámetro; analizar() no usa
BigQuery (recibe las filas) para poder probarlo.
"""

from collections import Counter
import logging
import os
import re
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

import contacto as ct
import estaq_agentes as ea

P = ct.P
TZ = ct.TZ

# Rango Desde–Hasta: como mucho estos días (las consultas crecen con el rango).
MAX_DIAS = 92

# Usuarios que no son personas (nombre normalizado): no se evalúan ni se
# comparan, pero su recaudo y sus contactos se muestran aparte.
USUARIOS_AUTOMATICOS = ("PORTAL CLIENTES",)

# Para comparar un indicador contra el mejor, el agente necesita este volumen
# en el periodo: ventas por contacto pide contactos; contactos por hora, horas
# activas. Con pocos contactos 0 ventas es ruido, no mal desempeño.
MINIMOS = {
    "ventas_contacto": ("contactos", {"hoy": 20, "ayer": 20, "semana": 40, "mes": 60}),
    "contactos_hora": ("horas", {"hoy": 1, "ayer": 3, "semana": 8, "mes": 15}),
}
MIN_HORAS = 1.0  # por debajo no se calculan tasas por hora
# Semáforo contra el mejor de la operación (fracción del valor del mejor).
NIVEL_BUENO = 0.8
NIVEL_CRITICO = 0.5
# Llamadas del marcador de menos de SEG_LLAMADA_CORTA segundos colgadas por el
# agente: si pasan de FRACCION_CORTAS de sus atendidas, alerta.
SEG_LLAMADA_CORTA = 10
FRACCION_CORTAS = 0.25
# Llamadas del marcador que terminan en contacto: lo normal es 2-8% (la
# mayoría quedan NO CONTESTA en SalesForce). Alerta si el agente queda por
# debajo de NIVEL_CRITICO de la mediana de su operación.
MIN_ATENDIDAS = 50
# Registra menos de esta fracción de gestiones por llamada atendida.
FRACCION_GESTIONES = 0.5
# Hoy: sin actividad en este tiempo (dentro del horario) → alerta. Las
# gestiones llegan con ~10 min de atraso, por eso el margen.
MINUTOS_INACTIVO = 40
HORARIO = (8, 18)  # horas en las que se espera actividad

# Tiempos de EstaQ: para entrar en "lo mejor" y en las alertas de tiempo el
# agente necesita este turno (horas) en el periodo.
MIN_TURNO_HORAS = {"hoy": 1, "ayer": 3, "semana": 10, "mes": 20}

DIAS_GESTION_RECAUDO = 180
CACHE_SEGUNDOS = 300
CACHE_USUARIOS_SEGUNDOS = 6 * 3600

_cache = {}
_candado = threading.Lock()


# ---------------------------------------------------------------- utilidades

def clase_rango(desde: date, hasta_excl: date, hoy: date) -> str:
    """Tipo de rango para los mínimos de volumen: hoy, ayer (un día pasado),
    semana (hasta 10 días) o mes."""
    dias = (hasta_excl - desde).days
    if dias <= 1:
        return "hoy" if desde == hoy else "ayer"
    return "semana" if dias <= 10 else "mes"


def validar_rango(desde: date, hasta: date, hoy: date) -> tuple:
    """(desde, hasta_excl) con hasta ≤ hoy y como mucho MAX_DIAS días."""
    hasta = min(hasta, hoy)
    if desde > hasta:
        raise ValueError("La fecha Desde es posterior a Hasta.")
    if (hasta - desde).days + 1 > MAX_DIAS:
        raise ValueError(f"El rango puede tener como mucho {MAX_DIAS} días.")
    return desde, hasta + timedelta(days=1)


def segmentos(desde: date, hasta_excl: date, hoy: date) -> list:
    """El rango partido por mes: tabla del intradía de ese mes (foto de cierre
    o la de hoy), sus fechas y si cubre el mes entero hasta hoy (entonces el
    recaudo es Recaudo_Mes_Actual; si no, Valor_ultimo_pago del rango)."""
    out, d = [], desde
    while d < hasta_excl:
        primero = d.replace(day=1)
        siguiente = date(primero.year + primero.month // 12, primero.month % 12 + 1, 1)
        h = min(siguiente, hasta_excl)
        actual = (primero.year, primero.month) == (hoy.year, hoy.month)
        tabla = (f"{P}.Campanas.Campanas_intradia" if actual
                 else f"{P}.Tablas_Mensuales.Campanas_intradia_{primero:%Y_%m}")
        out.append({"tabla": tabla, "d": d, "h": h,
                    "mes_completo": d == primero and h == min(siguiente, hoy + timedelta(days=1))})
        d = h
    return out


def normalizar_nombre(nombre) -> str:
    """Mayúsculas, sin tildes ni espacios dobles: une los agentes con dos Id."""
    s = unicodedata.normalize("NFD", str(nombre or "").upper())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return " ".join(s.split())


def _div(a, b):
    return a / b if b else None


def _nivel(fraccion) -> str:
    if fraccion is None:
        return ""
    if fraccion >= NIVEL_BUENO:
        return "good"
    return "warn" if fraccion >= NIVEL_CRITICO else "crit"


# ---------------------------------------------------------------------- SQL

def sql_usuarios() -> str:
    """Última versión de cada Id; "nombres" junta los nombres de TODAS sus
    versiones (para el cruce con EstaQ: Johana Lorena Ordonez se llamó antes
    Johana Lorena Palacios Ordonez y EstaQ la tiene como Lorena.Palacios)."""
    return f"""
WITH historia AS (
  SELECT Id, STRING_AGG(DISTINCT TRIM(n), ' | ') AS nombres
  FROM `{P}.SalesForce.User_RBK__c`,
       UNNEST([Name, CONCAT(IFNULL(Nombres__c, ''), ' ', IFNULL(Apellidos__c, ''))]) AS n
  WHERE Id IS NOT NULL AND TRIM(IFNULL(n, '')) != ''
  GROUP BY Id
)
SELECT u.Id, u.Name, u.Satelite__c, u.EstaActivo__c, h.nombres
FROM `{P}.SalesForce.User_RBK__c` u
LEFT JOIN historia h USING (Id)
WHERE u.Id IS NOT NULL
QUALIFY ROW_NUMBER() OVER (PARTITION BY u.Id ORDER BY u.LastModifiedDate DESC) = 1"""


def sql_nombres_marcador(desde: date, hasta_excl: date) -> str:
    """Nombre completo con que el marcador muestra a cada agente (para el cruce con EstaQ)."""
    return f"""
SELECT DISTINCT user_RBK AS id, Agente AS nombre
FROM `{P}.SalesForce.Campanas_Marcador`
WHERE Fecha >= DATE '{desde.isoformat()}' AND Fecha < DATE '{hasta_excl.isoformat()}'
  AND IFNULL(user_RBK, '') != '' AND IFNULL(Agente, '') != ''"""


def sql_registro_estaq(desde: date, hasta_excl: date) -> str:
    """Nombre completo e Id de SalesForce que EstaQ guarda de cada usuario (sus
    eventos de pausas, llamadas y chats llegan a BigQuery con esos datos): los
    del rango y los de los 90 días anteriores (para cuando el rango aún no
    tiene eventos, como hoy temprano). También las pausas del rango (Capacitación…:
    sirven para separar a quien estuvo en capacitación cualquier día, no solo desde
    que se guardan las fotos en vivo)."""
    d, h = desde.isoformat(), hasta_excl.isoformat()
    antes = (desde - timedelta(days=90)).isoformat()
    return f"""
SELECT agente,
       ARRAY_AGG(DISTINCT IF(fecha_reporte >= '{d}' AND accion = 'pausas', TRIM(Pausa), NULL) IGNORE NULLS) AS pausas,
       ARRAY_AGG(DISTINCT IF(fecha_reporte >= '{d}', TRIM(nombre_agente), NULL) IGNORE NULLS) AS nombres,
       ARRAY_AGG(DISTINCT IF(fecha_reporte >= '{d}', NULLIF(TRIM(user_rbk__c), ''), NULL) IGNORE NULLS) AS ids,
       ARRAY_AGG(DISTINCT TRIM(nombre_agente) IGNORE NULLS) AS nombres_90,
       ARRAY_AGG(DISTINCT NULLIF(TRIM(user_rbk__c), '') IGNORE NULLS) AS ids_90
FROM `{P}.Tablas_Reporteria.Agentes_pausas`
WHERE fecha_reporte >= '{antes}' AND fecha_reporte < '{h}'
  AND IFNULL(agente, '') != ''
GROUP BY 1"""


def _sql_eventos(desde: date, hasta_excl: date, intradia: str, tabla: str = None) -> str:
    """Gestiones y llamadas del marcador del periodo, una fila por evento. tabla: los eventos
    ya leídos una vez (resultado guardado de la consulta de leer, ver eventos_una_vez):
    qnt_GestionOportunidad no tiene partición y cada lectura cuesta ~1,2 GB."""
    eventos = f"SELECT * FROM `{tabla}`" if tabla else _sel_eventos(desde, hasta_excl)
    return f"""
eventos AS ({eventos}),
clientes AS ({_sel_clientes(intradia)})"""


def _sel_eventos(desde: date, hasta_excl: date) -> str:
    d, h = desde.isoformat(), hasta_excl.isoformat()
    return f"""
  -- Gestiones de la copia MySQL de Gestion_Oportunidad__c: mismos datos (26/10/2026: 83 agentes,
  -- 16.159 gestiones y 1.422 contactos iguales agente por agente) pero casi en vivo; la de
  -- SalesForce llega con horas de atraso (27/10 a las 8:30 traía 6 agentes contra 34).
  -- ges_fechaGestion ya está en hora Colombia.
  SELECT 'g' AS f, g.ges_userRbk AS id, g.ID_ContactoSalesforce AS Contacto__c, DATE(g.ges_fechaGestion) AS dia,
         g.ges_fechaGestion AS t, {ct.sql_contactado('g.ges_estadoContacto')} AS contactado,
         CAST(NULL AS INT64) AS seg, CAST(NULL AS STRING) AS cuelgue
  FROM `{P}.MySql.qnt_GestionOportunidad` g
  WHERE g.ges_fechaGestion >= DATETIME '{d} 00:00:00' AND g.ges_fechaGestion < DATETIME '{h} 00:00:00'
    AND g.ges_fechaGestion <= CURRENT_DATETIME('{TZ}')
    AND IFNULL(g.ges_userRbk, '') != ''
  UNION ALL
  -- Campanas_Marcador repite filas enteras de las llamadas con agente (validado 28/10/2026:
  -- 27/10 11.324 filas = 10.861 llamadas, octubre +4 %): sin el DISTINCT las atendidas y los
  -- minutos hablados salían inflados.
  SELECT 'm', m.user_RBK, m.Info1, m.Fecha,
         SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', m.Fecha_Llamada), FALSE,
         SAFE_CAST(m.Tiempo_Hablado AS INT64), m.Cuelgue
  FROM (SELECT DISTINCT * FROM `{P}.SalesForce.Campanas_Marcador`
        WHERE Fecha >= DATE '{d}' AND Fecha < DATE '{h}' AND IFNULL(user_RBK, '') != '') m
"""


def _sel_clientes(intradia: str) -> str:
    return f"""
  -- MAX y no ANY_VALUE: con ANY_VALUE dos lecturas iguales repartían distinto las llamadas
  -- entre operadores (los totales por agente sí daban iguales).
  SELECT Contacto__c, MAX(Operado_Por__c) AS Operado_Por__c
  FROM `{intradia}` WHERE Contacto__c IS NOT NULL GROUP BY 1
"""


def sql_ventas_comite(desde: date, hasta_excl: date) -> str:
    """Ventas por agente con las reglas de los Cierres del comité (contacto.sql_acuerdos_comite):
    Acuerdo_Pago__c válido (vigente / pendiente aprobación / generado / pagado pte pys, sin
    tarjeta de crédito), última versión de cada Id, uno por cliente × día × valor de la cuota 1
    (como el DISTINCT del comité: dos acuerdos del mismo cliente el mismo día con otra cuota
    cuentan dos), solo operadores con meta ese día (operador = intradía de hoy). El agente es el User_RBK__c
    del acuerdo. Antes salían del intradía (Agente_Call__c_1), que guarda solo el ÚLTIMO
    acuerdo del cliente: octubre 2026 daba 1.084 contra 1.129 (20 clientes con dos
    acuerdos; jtortiz 29/10/2026). vr = Vr_Total_Acuerdo__c → id, Contacto__c, vr.

    Casi en vivo (jcdelgadillo 29/10/2026, como Inicio, contacto.sql_filas_acuerdo_comite):
    Salesforce llega en cargas (~35 min a 1 h de atraso); se suman los acuerdos de
    MySql.qnt_AcuerdoPago (minutos) cuyo Id Salesforce aún no tiene, con las mismas reglas y
    el agente ID_UsrRbkSalesforce. Cuando Salesforce los carga salen de la parte de MySql."""
    return f"""
  SELECT v.id, v.Contacto__c, v.vr FROM (
    SELECT User_RBK__c AS id, Contacto__c, f, cuota, MAX(IFNULL(Vr_Total_Acuerdo__c, 0)) AS vr FROM (
      SELECT a.User_RBK__c, a.Contacto__c, a.Vr_Total_Acuerdo__c,
             IF(a.Vr_Cuota_1__c <= 0, a.Vr_Cuota_Mensual__c, a.Vr_Cuota_1__c) AS cuota,
             SUBSTR(CAST(a.Fecha_Acuerdo_de_Pago__c AS STRING), 1, 10) AS f,
             ROW_NUMBER() OVER (PARTITION BY a.Id, a.Contacto__c ORDER BY a.LastModifiedDate DESC) AS rw
      FROM `{P}.SalesForce.Acuerdo_Pago__c` a
      WHERE {ct._sql_acuerdo_valido('a', desde)}
      UNION ALL
      SELECT m.ID_UsrRbkSalesforce, m.ID_ContactoSalesforce, CAST(m.acu_VrTotalAcuerdo AS FLOAT64),
             CAST(IF(m.acu_VrCuota1 <= 0, m.acu_VrCuotaMensual, m.acu_VrCuota1) AS FLOAT64),
             SUBSTR(CAST(m.acu_FechaAcuerdoDePago AS STRING), 1, 10), 1
      FROM `{P}.MySql.qnt_AcuerdoPago` m
      WHERE {ct._sql_acuerdo_valido_mysql('m', desde)}
        AND m.ID_AcuerdoSalesforce NOT IN (SELECT Id FROM `{P}.SalesForce.Acuerdo_Pago__c`
                                           WHERE Fecha_Acuerdo_de_Pago >= '{desde.isoformat()}'))
    WHERE rw = 1 AND f < '{hasta_excl.isoformat()}' AND IFNULL(User_RBK__c, '') != '' AND Contacto__c IS NOT NULL
    GROUP BY 1, 2, 3, 4) v
  LEFT JOIN (SELECT Contacto__c, MAX(Operado_Por__c) AS Operado_Por__c
             FROM `{P}.Campanas.Campanas_intradia` WHERE Contacto__c IS NOT NULL GROUP BY 1) b
    ON b.Contacto__c = v.Contacto__c
  WHERE {ct._sql_con_meta_dia('v.f', 'b.Operado_Por__c')}"""


def sql_metricas(segs: list, desde: date, hasta_excl: date, tabla: str = None) -> str:
    """Una fila por agente (Id) × operación del cliente con todas las cifras.
    Ventas: SalesForce Acuerdo_Pago__c con las reglas del comité (sql_ventas_comite).
    Pagos: del intradía de cada mes del rango (segmentos)."""
    intradia = segs[-1]["tabla"]   # operación del cliente: la del mes más reciente del rango
    pagos = []
    for i, g in enumerate(segs):
        d, h = g["d"].isoformat(), g["h"].isoformat()
        if g["mes_completo"]:
            pago = "Recaudo_Mes_Actual"
            filtro = f"IFNULL(Recaudo_Mes_Actual, 0) > 0 AND SUBSTR(Fecha_Ultimo_Pago, 1, 10) >= '{d}'"
        else:
            pago = "Valor_ultimo_pago"
            filtro = (f"IFNULL(Valor_ultimo_pago, 0) > 0 AND SUBSTR(Fecha_Ultimo_Pago, 1, 10) >= '{d}' "
                      f"AND SUBSTR(Fecha_Ultimo_Pago, 1, 10) < '{h}'")
        pagos.append(f"""
  SELECT {i} AS s, Contacto__c, MAX({pago}) AS valor, MAX(SAFE.PARSE_DATE('%Y-%m-%d', SUBSTR(Fecha_Ultimo_Pago, 1, 10))) AS fp
  FROM `{g['tabla']}`
  WHERE {filtro}
  GROUP BY 1, 2""")
    return f"""
WITH {_sql_eventos(desde, hasta_excl, intradia, tabla)},
ventas AS ({sql_ventas_comite(desde, hasta_excl)}
),
pagos AS ({' UNION ALL '.join(pagos)}
),
-- Recaudo: al agente de la última gestión del cliente hasta el día del pago.
recaudo AS (
  SELECT p.s, p.Contacto__c, ANY_VALUE(p.valor) AS valor,
         ARRAY_AGG(g.User_RBK__c IGNORE NULLS ORDER BY g.Fecha_Gestion__c DESC LIMIT 1)[SAFE_OFFSET(0)] AS id
  FROM pagos p
  LEFT JOIN `{P}.SalesForce.Gestion_Oportunidad__c` g
    ON g.Contacto__c = p.Contacto__c AND g.User_RBK__c IS NOT NULL
   AND g.Fecha_Gestion__c < TIMESTAMP(DATE_ADD(p.fp, INTERVAL 1 DAY), '{TZ}')
   AND g.Fecha_Gestion__c >= TIMESTAMP(DATE_SUB(p.fp, INTERVAL {DIAS_GESTION_RECAUDO} DAY), '{TZ}')
   -- Filtro fijo por la partición: sin él BigQuery leía la tabla entera (1,65 GB por lectura).
   AND g.Fecha_Gestion__c >= TIMESTAMP(DATE_SUB(DATE '{segs[0]['d'].isoformat()}', INTERVAL {DIAS_GESTION_RECAUDO + 1} DAY))
  GROUP BY 1, 2
),
filas AS (
  SELECT id, Contacto__c,
         IF(f = 'g', 1, 0) AS gestiones,
         IF(f = 'g' AND contactado, CONCAT(Contacto__c, '|', CAST(dia AS STRING)), NULL) AS contacto,
         IF(f = 'm', 1, 0) AS atendidas,
         IF(f = 'm', IFNULL(seg, 0), 0) AS seg,
         IF(f = 'm' AND IFNULL(seg, 0) < {SEG_LLAMADA_CORTA} AND cuelgue = 'Agente', 1, 0) AS cortas_agente,
         0 AS ventas, 0.0 AS vr, 0.0 AS recaudo, 0 AS pagos
  FROM eventos
  UNION ALL
  SELECT id, Contacto__c, 0, NULL, 0, 0, 0, 1, vr, 0.0, 0 FROM ventas
  UNION ALL
  SELECT IFNULL(id, ''), Contacto__c, 0, NULL, 0, 0, 0, 0, 0.0, valor, 1 FROM recaudo
)
SELECT f.id, {ct.sql_grupo('c.Operado_Por__c')} AS g, IFNULL(c.Operado_Por__c, '') AS o,
       SUM(gestiones) AS gestiones, COUNT(DISTINCT contacto) AS contactos, SUM(atendidas) AS atendidas,
       SUM(seg) AS seg, SUM(cortas_agente) AS cortas, SUM(ventas) AS ventas, SUM(vr) AS vr,
       SUM(recaudo) AS recaudo, SUM(pagos) AS pagos
FROM filas f
LEFT JOIN clientes c ON c.Contacto__c = f.Contacto__c
WHERE {ct.sql_permitido('c.Operado_Por__c')}
GROUP BY 1, 2, 3"""


def sql_jornadas(desde: date, hasta_excl: date, intradia: str, tabla: str = None) -> str:
    """Primera y última actividad de cada agente por día y fuente (g = gestión,
    m = marcador)."""
    return f"""
WITH {_sql_eventos(desde, hasta_excl, intradia, tabla)}
SELECT id, CAST(dia AS STRING) AS dia, f, CAST(MIN(t) AS STRING) AS ini, CAST(MAX(t) AS STRING) AS fin
FROM eventos WHERE t IS NOT NULL
GROUP BY 1, 2, 3"""


def sql_excluidos(desde: date, hasta_excl: date, intradia: str, tabla: str = None) -> str:
    """Por agente: gestiones y llamadas del rango con clientes de operadores
    excluidos (contacto.sql_permitido) y los operadores más frecuentes. Sirve
    para separar a quien solo trabaja esos operadores (p. ej. MORACERO) de quien
    de verdad no tiene usuario o actividad en SalesForce."""
    return f"""
WITH {_sql_eventos(desde, hasta_excl, intradia, tabla)}
SELECT e.id, COUNTIF(e.f = 'g') AS gestiones, COUNTIF(e.f = 'm') AS llamadas,
       APPROX_TOP_COUNT(IFNULL(c.Operado_Por__c, ''), 3) AS operadores
FROM eventos e
LEFT JOIN clientes c ON c.Contacto__c = e.Contacto__c
WHERE NOT ({ct.sql_permitido('c.Operado_Por__c')})
GROUP BY 1"""


def sql_horas(desde: date, hasta_excl: date, intradia: str, tabla: str = None) -> str:
    """Por operación, hora del día y agente: contactos, atendidas y actividad.
    Cada contacto (agente × cliente × día) cuenta UNA vez, en la hora del primer
    contacto de ese día, así la suma de las horas = los contactos de la tabla
    (28/10/2026: contado en cada hora en que se le habló, la gráfica daba 1.881
    contra 1.533). Va por agente para dejar fuera al automático en Python."""
    return f"""
WITH {_sql_eventos(desde, hasta_excl, intradia, tabla)},
primer_contacto AS (
  SELECT id, Contacto__c, dia, MIN(t) AS t FROM eventos
  WHERE f = 'g' AND contactado AND t IS NOT NULL GROUP BY 1, 2, 3
),
filas AS (
  SELECT id, Contacto__c, t, 1 AS contactos, 0 AS atendidas FROM primer_contacto
  UNION ALL
  SELECT id, Contacto__c, t, 0, IF(f = 'm', 1, 0) FROM eventos WHERE t IS NOT NULL
)
SELECT {ct.sql_grupo('c.Operado_Por__c')} AS g, EXTRACT(HOUR FROM e.t) AS h, e.id,
       SUM(e.contactos) AS contactos, SUM(e.atendidas) AS atendidas
FROM filas e
LEFT JOIN clientes c ON c.Contacto__c = e.Contacto__c
WHERE {ct.sql_permitido('c.Operado_Por__c')}
GROUP BY 1, 2, 3"""


def eventos_una_vez(client, desde: date, hasta_excl: date) -> str:
    """Lee una vez los eventos del rango y devuelve la tabla donde BigQuery guardó el resultado
    (tabla anónima del trabajo, dura 24 h): métricas, jornadas, horas y excluidos la leen en
    paralelo en vez de releer cada una qnt_GestionOportunidad (29/10/2026: Hoy pasó de
    7,7 GB por lectura a ~1,7 GB)."""
    job = client.query(_sel_eventos(desde, hasta_excl))
    job.result()
    t = job.destination
    return f"{t.project}.{t.dataset_id}.{t.table_id}"


# ------------------------------------------------------------------- lectura

def _filas(client, sql: str) -> list:
    return [dict(r.items()) for r in client.query(sql).result()]


def operadores_juntos(operadores) -> list:
    """Las variantes de un mismo operador en uno (MORACERO_CD, MORACERO_CD2, MORACERO_CD3 → MORACERO)."""
    out = []
    for o in operadores:
        o = "MORACERO" if str(o).upper().startswith("MORACERO") else o
        if o not in out:
            out.append(o)
    return out


def fn_registro(filas: list) -> list:
    return [r for r in filas if r.get("agente")]


_en_curso = set()        # claves que se recalculan por detrás
_candados_clave = {}     # una consulta a la vez por clave (dos pedidos a la vez no corren BigQuery dos veces)


def _guardado(clave, ttl, calcular, refrescar=False, vencido_max=0):
    """Valor guardado ttl segundos. vencido_max: si venció hace menos de eso, se
    devuelve lo guardado al instante y se recalcula por detrás, una sola vez
    (28/10/2026: la página de hoy se recarga cada 2 min y cada vez que vencía la
    caché esperaba ~8 s de BigQuery)."""
    with _candado:
        hit = _cache.get(clave)
        edad = time.time() - hit[0] if hit else None
        if hit and not refrescar and edad < ttl:
            return hit[1]
        if hit and not refrescar and edad < ttl + vencido_max:
            if clave not in _en_curso:
                _en_curso.add(clave)
                threading.Thread(target=_recalcular, args=(clave, calcular), daemon=True).start()
            return hit[1]
        candado = _candados_clave.setdefault(clave, threading.Lock())
    with candado:
        with _candado:
            hit = _cache.get(clave)
            if hit and not refrescar and time.time() - hit[0] < ttl:
                return hit[1]   # otro pedido lo acaba de calcular
        valor = calcular()
        with _candado:
            _cache[clave] = (time.time(), valor)
    return valor


def _recalcular(clave, calcular):
    try:
        valor = calcular()
        with _candado:
            _cache[clave] = (time.time(), valor)
    except Exception:
        logging.getLogger(__name__).exception("Agentes: no se pudo actualizar %s por detrás", clave)
    finally:
        with _candado:
            _en_curso.discard(clave)


def usuarios(client, refrescar=False) -> dict:
    """Id → {nombre, satelite, activo, nombres (de todas sus versiones, separados por " | ")}."""
    def calcular():
        return {r["Id"]: {"nombre": " ".join(str(r["Name"] or r["Id"]).split()),
                          "satelite": r["Satelite__c"] or "", "activo": bool(r["EstaActivo__c"]),
                          "nombres": str(r["nombres"] or "")}
                for r in _filas(client, sql_usuarios())}
    return _guardado("usuarios", CACHE_USUARIOS_SEGUNDOS, calcular, refrescar)


def ultimas_gestiones(client, hoy: date, refrescar=False) -> dict:
    """Id → fecha de su última gestión del año (para la tabla "Sin gestión")."""
    def calcular():
        sql = f"""
SELECT ges_userRbk AS id, CAST(MAX(DATE(ges_fechaGestion)) AS STRING) AS ultima
FROM `{P}.MySql.qnt_GestionOportunidad`
WHERE ges_fechaGestion >= DATETIME '{hoy.year}-01-01 00:00:00' AND IFNULL(ges_userRbk, '') != ''
GROUP BY 1"""
        return {r["id"]: r["ultima"] for r in _filas(client, sql)}
    return _guardado(("ultimas", hoy.year), CACHE_USUARIOS_SEGUNDOS, calcular, refrescar)


CACHE_REGISTRO_SEGUNDOS = 3600


def registro_estaq(client, desde: date, hasta_excl: date, hoy: date, refrescar=False) -> dict:
    """Usuario EstaQ → nombres, Ids y pausas que EstaQ guarda (Agentes_pausas, sin partición:
    1,5 GB por lectura). Se guarda 1 h (6 h si el rango ya cerró): los nombres e Ids casi no
    cambian y las pausas de hoy llegan antes por las fotos en vivo."""
    def calcular():
        return {r["agente"]: {"nombres": list(r["nombres"] or []), "ids": list(r["ids"] or []),
                              "nombres_90": list(r["nombres_90"] or []), "ids_90": list(r["ids_90"] or []),
                              "pausas": list(r.get("pausas") or [])}
                for r in fn_registro(_filas(client, sql_registro_estaq(desde, hasta_excl)))}
    ttl = CACHE_USUARIOS_SEGUNDOS if hasta_excl < hoy else CACHE_REGISTRO_SEGUNDOS
    return _guardado(("registro", desde.isoformat(), hasta_excl.isoformat()), ttl, calcular, refrescar,
                     vencido_max=ttl)


def leer(client, desde: date, hasta_excl: date, hoy: date, refrescar=False) -> dict:
    """Las consultas del rango (en paralelo), los usuarios y los días de EstaQ
    guardados (estos se leen del disco en cada llamada: no van a BigQuery)."""
    segs = segmentos(desde, hasta_excl, hoy)
    intradia = segs[-1]["tabla"]
    # Un rango que termina antes de ayer ya no cambia (los pagos llegan hasta ayer): 6 h.
    ttl = CACHE_USUARIOS_SEGUNDOS if hasta_excl < hoy else CACHE_SEGUNDOS

    def calcular():
        with ThreadPoolExecutor(max_workers=8) as ex:
            fu = ex.submit(usuarios, client, refrescar)
            fn = ex.submit(_filas, client, sql_nombres_marcador(desde, hasta_excl))
            fr = ex.submit(registro_estaq, client, desde, hasta_excl, hoy, refrescar)
            tabla = eventos_una_vez(client, desde, hasta_excl)
            fm = ex.submit(_filas, client, sql_metricas(segs, desde, hasta_excl, tabla))
            fj = ex.submit(_filas, client, sql_jornadas(desde, hasta_excl, intradia, tabla))
            fh = ex.submit(_filas, client, sql_horas(desde, hasta_excl, intradia, tabla))
            fx = ex.submit(_filas, client, sql_excluidos(desde, hasta_excl, intradia, tabla))
            return {"leido": time.time(), "usuarios": fu.result(), "metricas": fm.result(), "jornadas": fj.result(),
                    "horas": fh.result(), "nombres_marcador": fn.result(),
                    "excluidos": {r["id"]: {"gestiones": r["gestiones"], "llamadas": r["llamadas"],
                                            "operadores": operadores_juntos(o["value"] for o in r["operadores"] if o["value"])}
                                  for r in fx.result() if r["id"]},
                    "registro_estaq": fr.result()}
    # Vencido hace menos de 30 min: se muestra lo guardado y se actualiza por detrás.
    d = dict(_guardado(("rango", desde.isoformat(), hasta_excl.isoformat(), hoy.isoformat()), ttl, calcular, refrescar,
                       vencido_max=30 * 60))
    d["estaq"] = ea.dias_guardados(desde, hasta_excl)
    d["ultimas_gestiones"] = ultimas_gestiones(client, hoy, refrescar)
    return d


# ------------------------------------------------------------------ análisis

_CIFRAS = ("gestiones", "contactos", "atendidas", "seg", "cortas", "ventas", "vr", "recaudo", "pagos")


def _vacio() -> dict:
    return {k: 0 for k in _CIFRAS}


def _sumar(a: dict, b: dict) -> None:
    for k in _CIFRAS:
        a[k] += b.get(k) or 0


def _tasas(x: dict) -> dict:
    """Indicadores derivados de las cifras (y de las horas, si las tiene)."""
    horas = x.get("horas") or 0
    return {
        "ventas_contacto": _div(x["ventas"], x["contactos"]),
        "contactos_hora": _div(x["contactos"], horas) if horas >= MIN_HORAS else None,
        "min_hablados": x["seg"] / 60,
        "min_hora": _div(x["seg"] / 60, horas) if horas >= MIN_HORAS and x["atendidas"] else None,
        "pct_cortas": _div(x["cortas"], x["atendidas"]),
        "registro": _div(x["contactos"], x["atendidas"]),
    }


def _horas_activas(jornadas: list) -> tuple:
    """(horas sumadas por día, última actividad, última actividad por fuente)
    de un agente (puede tener varias Id)."""
    por_dia, por_fuente = {}, {}
    for j in jornadas:
        ini, fin = datetime.fromisoformat(j["ini"]), datetime.fromisoformat(j["fin"])
        a, b = por_dia.get(j["dia"], (ini, fin))
        por_dia[j["dia"]] = (min(a, ini), max(b, fin))
        por_fuente[j["f"]] = max(por_fuente.get(j["f"], fin), fin)
    horas = sum((b - a).total_seconds() / 3600 for a, b in por_dia.values())
    ultima = max((b for _, b in por_dia.values()), default=None)
    return horas, ultima, por_fuente


def frescura(jornadas: list) -> dict:
    """Último dato que llegó de cada fuente (g = gestiones, m = marcador)."""
    out = {}
    for j in jornadas:
        fin = datetime.fromisoformat(j["fin"])
        out[j["f"]] = max(out.get(j["f"], fin), fin)
    return out


def minutos_sin_actividad(por_fuente: dict, fresca: dict, ahora: datetime):
    """Minutos desde la última actividad del agente, medidos en cada fuente
    contra el último dato de esa fuente (no contra la hora actual: el marcador
    llega ~30 min tarde). Se toma la fuente donde está más reciente."""
    mins = []
    for f, fin in por_fuente.items():
        ref = min(fresca.get(f, ahora), ahora)
        mins.append(max(0, int((ref - fin).total_seconds() // 60)))
    return min(mins) if mins else None


_SUMAS_ESTAQ = tuple(k + "_seg" for k in ea.TIEMPOS) + tuple(k + "_n" for k in ea.CONTEOS) + ("ocupado_seg",)


def estaq_salida(e: dict) -> dict:
    """Tiempos de EstaQ de un agente (o grupo) con nombres cortos para la página."""
    conectado = max(0, e["duracion_turno_seg"] - e["duracion_pausas_seg"])
    t = ea.tasas(e)
    return {
        "usuarios": sorted(e.get("usuarios", [])), "dias": e["dias"],
        "turno_seg": e["duracion_turno_seg"], "pausas_seg": e["duracion_pausas_seg"], "conectado_seg": conectado,
        "hablado_seg": e["hablado_total_seg"], "salida_seg": e["tiempo_salida_seg"], "cola_seg": e["hablado_cola_seg"],
        "chat_seg": e["tiempo_chat_seg"], "muerto_seg": e["tiempo_muerto_seg"], "ocupado_seg": e["ocupado_seg"],
        "llamadas_salida": e["llamadas_salida_n"], "ans": e["ans_n"], "llamadas_cola": e["llamadas_cola_n"],
        "chats": e["chats_n"], "ocupacion": t["ocupacion"], "pct_muerto": t["pct_muerto"],
        "pct_pausas": t["pct_pausas"],
    }


# Grupos de cobro: en ellos se dice a quién más apoyó el asesor (en SAC o TDR casi todo lo que
# gestionan es de otra operación y no es un apoyo).
GRUPOS_COBRO = ("DIGITAL", "EXTERNOS", "RBK", "RECAUDO", "JURIDICO", "MANTENIMIENTO")
APOYO_MIN_PCT = 0.10        # parte de sus gestiones en otra operación para decir "apoyó"
APOYO_MIN_GESTIONES = 5
APOYO_MIN_MINUTOS = 30      # minutos en otra campaña de logueo para decir "apoyó"
NOMBRE_EQUIPO = {"RECAUDO": "RECAUDOS"}


def _operador(o) -> str:
    return str(o or "").strip().upper().replace(" ", "_")


def equipo_por_gestiones(a: dict) -> str:
    """Equipo de un asesor sin campaña que lo diga: su operación por gestiones; en
    Satélites, el operador con más gestiones (QNT_COBRO, VICBRA…)."""
    g = a["grupo"]
    if g == "EXTERNOS":
        ops = [(o, c["gestiones"] + c["atendidas"]) for (gg, o), c in a["ops"].items() if gg == "EXTERNOS"]
        if ops:
            return _operador(max(ops, key=lambda x: x[1])[0])
    return NOMBRE_EQUIPO.get(g, g)


def apoyos(a: dict, minutos: dict, campana) -> list:
    """Dónde más trabajó el asesor fuera de su equipo, sin cambiarlo de operación: clientes
    de otra operación (otro operador en Satélites) con al menos APOYO_MIN_PCT de sus
    gestiones, y otras campañas de logueo con al menos APOYO_MIN_MINUTOS."""
    out = []
    if a["grupo"] in GRUPOS_COBRO:
        tot = sum(c["gestiones"] for c in a["ops"].values())
        otros = Counter()
        for (g, o), c in a["ops"].items():
            if a["grupo"] == "EXTERNOS" and g == "EXTERNOS":
                if _operador(o) != a["equipo"]:
                    otros[_operador(o)] += c["gestiones"]
            elif g != a["grupo"]:
                otros["Satélites" if g == "EXTERNOS" else g] += c["gestiones"]
        for nombre, n in otros.most_common():
            if tot and n >= APOYO_MIN_GESTIONES and n / tot >= APOYO_MIN_PCT:
                out.append({"tipo": "clientes", "a": nombre, "pct": n / tot, "gestiones": n})
    for c, m in (minutos or {}).items():
        if c != campana and m >= APOYO_MIN_MINUTOS:
            out.append({"tipo": "campana", "a": c, "minutos": m})
    return out


GRUPOS_SIN_CARTERA = ("SAC", "TDR")
MIN_GESTIONES_SIN_TURNO = 10   # menos que esto y sin turno en EstaQ: no cuenta como agente
# Equipo de quien quedó en una sección sin campaña que lo diga (lo ubicó una pausa o los votos).
EQUIPO_DE_SECCION = {"SAC": "SERVICIO AL CLIENTE", "TDR": "TDR / RELACIONAMIENTO", "RECAUDO": "RECAUDOS",
                     "VALORO": "VALORO", "MORACERO": "MORACERO", "CAPACITACION": "CAPACITACIÓN",
                     "OTRO_LOGUEO": "OTROS"}


def _nueva_operacion(g: str) -> dict:
    return {"grupo": g, "agentes": 0, "trabajaron": 0, "activos_ahora": 0, "gestionando": 0, "gestionando_sin_estaq": 0,
            "agentes_total": 0, "con_estaq": 0,
            **_vacio(), "horas": 0.0,
            "_estaq": {"usuarios": [], **{k: 0 for k in _SUMAS_ESTAQ}, "dias": 0}}


def _operacion_vacia(g: str) -> dict:
    """Fila de "Por operación" sin agentes en la tabla (ya resumida, como las de analizar)."""
    o = _nueva_operacion(g)
    o.pop("_estaq")
    o.update({"estaq": None, **_tasas(o), "mejor": {}, "alertas_crit": 0, "logueados_sin_gestion": 0})
    return o


def _hms(seg) -> str:
    seg = int(seg or 0)
    return f"{seg // 3600} h {seg % 3600 // 60:02d} min"


def _pct(v, d=0) -> str:
    return f"{v * 100:.{d}f}%".replace(".", ",") if v is not None else "–"


def _miles(v) -> str:
    return f"{v:,.0f}".replace(",", ".")


def _plata(v) -> str:
    return f"${v / 1e6:,.1f} M".replace(",", "#").replace(".", ",").replace("#", ".") if v >= 1e6 else f"${_miles(v)}"


def hallazgos(lista: list, resumen: list, kpi_estaq, sin_cruce: list, periodo: str) -> dict:
    """Lo mejor del periodo y qué mejorar, con las cifras de la página (nada
    estimado salvo lo que se dice como cálculo). Cada uno: que (qué mide),
    nombre (agente u operación), clase (operación), valor (cifra grande),
    detalle y que_hacer."""
    clase = periodo
    personas = [a for a in lista if not a["automatico"]]
    min_turno = MIN_TURNO_HORAS[clase] * 3600
    con_t = [a for a in personas if a["estaq"] and a["estaq"]["turno_seg"] >= min_turno]
    mejor, mejorar = [], []

    def top(xs, clave_):
        xs = [a for a in xs if clave_(a) is not None]
        return max(xs, key=clave_) if xs else None

    def item(que, nombre, valor, detalle, clase_="", que_hacer="", personas=None):
        """personas = [{nombre, valor}] de quienes entran en un punto de "Qué mejorar" (todas, no solo
        las 3 del detalle): con el buscador la página muestra solo las que coinciden."""
        return {"que": que, "nombre": nombre, "clase": clase_, "valor": valor, "detalle": detalle,
                "que_hacer": que_hacer, "agente": nombre, "personas": personas}

    a = top([a for a in personas if a["ventas"]], lambda a: (a["ventas"], a["vr"]))
    if a:
        mejor.append(item("Más ventas", a["nombre"], f"{a['ventas']} acuerdos",
                          f"{_plata(a['vr'])} en acuerdos.", a["grupo"]))
    a = top([a for a in personas if a["elegible"]["ventas_contacto"] and a["ventas"]], lambda a: a["ventas_contacto"])
    if a:
        mejor.append(item("Mejor cierre", a["nombre"], _pct(a["ventas_contacto"], 1),
                          f"{a['ventas']} ventas de {a['contactos']} clientes contactados.", a["grupo"],
                          "Usar sus llamadas como ejemplo de cierre para el resto del equipo."))
    a = top(con_t, lambda a: a["contactos_hora_conectada"])
    if a:
        mejor.append(item("Más contactos por hora", a["nombre"], f"{a['contactos_hora_conectada']:.1f} / h".replace(".", ","),
                          f"{a['contactos']} contactos en {_hms(a['estaq']['conectado_seg'])} conectado (sin pausas).",
                          a["grupo"]))
    a = top(con_t, lambda a: a["estaq"]["ocupacion"])
    if a:
        e = a["estaq"]
        mejor.append(item("Mayor ocupación", a["nombre"], _pct(e["ocupacion"]),
                          f"{_hms(e['hablado_seg'] + e['chat_seg'])} hablando o en chat de {_hms(e['turno_seg'])} de turno.",
                          a["grupo"]))
    a = top([a for a in personas if a["recaudo"]], lambda a: a["recaudo"])
    if a:
        mejor.append(item("Más recaudo", a["nombre"], _plata(a["recaudo"]),
                          f"{a['pagos']} clientes pagaron.", a["grupo"]))
    ops = [o for o in resumen if o.get("estaq") and o["estaq"]["turno_seg"] >= min_turno]
    o = top(ops, lambda o: o["estaq"]["ocupacion"])
    if o and len(ops) > 1:
        mejor.append(item("Operación con más ocupación", o["grupo"], _pct(o["estaq"]["ocupacion"]),
                          "Del turno de sus agentes, hablando o en chat."))

    def corto(nombre):
        """"Sara Dayana Ricaurte Vega" → "Sara Ricaurte" (nombre + primer apellido)."""
        ps = str(nombre).split()
        return " ".join(ps[:1] + ps[2:3] if len(ps) >= 4 else ps[:2]).title()

    def lista(xs, valor):
        return " · ".join(f"{corto(a['nombre'])} {valor(a)}" for a in xs[:3]) + (f" y {len(xs) - 3} más" if len(xs) > 3 else "")

    def quienes(xs, valor):
        return [{"nombre": a["nombre"], "corto": corto(a["nombre"]), "valor": valor(a)} for a in xs]

    if kpi_estaq and kpi_estaq.get("duracion_turno_seg"):
        k = kpi_estaq
        mejorar.append(item("Tiempo sin actividad", "Conectados sin hablar, chatear ni estar en pausa",
                            f"{k['tiempo_muerto_seg'] / 3600:.0f} h".replace(".", ","),
                            f"Es el {_pct(k['pct_muerto'])} del turno de todos los agentes.", "",
                            "Dar más campaña o cola a los de ocupación baja."))
    bajos = sorted([a for a in con_t if a["estaq"]["ocupacion"] < ea.OCUPACION_BAJA],
                   key=lambda a: a["estaq"]["ocupacion"])
    if bajos:
        mejorar.append(item("Ocupación baja", f"Hablan o chatean menos del {_pct(ea.OCUPACION_BAJA)} de su turno",
                            f"{len(bajos)} agente{'' if len(bajos) == 1 else 's'}", lista(bajos, lambda a: _pct(a["estaq"]["ocupacion"])), "",
                            "Revisar si les llegan llamadas o si esperan sin marcar.",
                            quienes(bajos, lambda a: _pct(a["estaq"]["ocupacion"]))))
    pausas = sorted([a for a in con_t if (a["estaq"]["pct_pausas"] or 0) > ea.PAUSAS_ALTAS],
                    key=lambda a: -a["estaq"]["pct_pausas"])
    if pausas:
        mejorar.append(item("Pausas largas", f"Más del {_pct(ea.PAUSAS_ALTAS)} de su turno en pausa", f"{len(pausas)} agente{'' if len(pausas) == 1 else 's'}",
                            lista(pausas, lambda a: _pct(a["estaq"]["pct_pausas"])), "",
                            "Revisar sus pausas en EstaQ (Informe de Pausas).",
                            quienes(pausas, lambda a: _pct(a["estaq"]["pct_pausas"]))))
    minimo = MINIMOS["ventas_contacto"][1][clase]
    sin_venta = sorted([a for a in personas if a["contactos"] >= minimo and not a["ventas"]], key=lambda a: -a["contactos"])
    if sin_venta:
        mejorar.append(item("Contactan y no venden", f"{minimo} o más contactos y ninguna venta", f"{len(sin_venta)} agente{'' if len(sin_venta) == 1 else 's'}",
                            lista(sin_venta, lambda a: f"({a['contactos']})"), "",
                            "Escuchar sus llamadas con las del mejor cierre de su operación.",
                            quienes(sin_venta, lambda a: f"({a['contactos']})")))
    if sin_cruce:
        horas = sum(x["turno_seg"] for x in sin_cruce)
        mejorar.append(item("Sin datos de gestión", "Conectados en EstaQ que no aparecen en SalesForce",
                            f"{len(sin_cruce)} usuario{'' if len(sin_cruce) == 1 else 's'}",
                            f"{horas / 3600:.0f} h de turno que no se pueden medir.", "",
                            "Revisar su nombre en SalesForce (tabla \"En EstaQ sin cruzar\")."))
    return {"mejor": mejor, "mejorar": mejorar}


def conclusiones(total: dict, resumen: list, kpi_estaq, fuera: dict, alertas: list, hall: dict, periodo: str) -> list:
    """Conclusiones de la sección (botón "Conclusión"), solo con las cifras de la
    página. fuera = usuarios de EstaQ que no dejan resultado en SalesForce:
    {"Con operadores excluidos": [...], "Sin gestión": [...], "Sin cruzar": [...]}.
    Cada una: grupo, tipo (bien / mal / info), icono, cifra y etiqueta (el dato
    grande de la tarjeta), texto, que_hacer y, si aplica, partes (barra) o
    cifras (varios números)."""
    out = []

    def c(grupo, tipo, icono, cifra, etiqueta, texto, que_hacer="", **extra):
        out.append({"grupo": grupo, "tipo": tipo, "icono": icono, "cifra": cifra, "etiqueta": etiqueta,
                    "texto": texto, "que_hacer": que_hacer, **extra})

    # Conexión y gestión.
    if kpi_estaq:
        conectados = (kpi_estaq.get("kpi_estaq_dia") or {}).get("agentes") or kpi_estaq["agentes"]
        sin_resultado = [x for xs in fuera.values() for x in xs]
        if sin_resultado:
            llam = sum(x["llamadas_salida"] + x["llamadas_cola"] for x in sin_resultado)
            horas = sum(x["turno_seg"] for x in sin_resultado) / 3600
            c("Conexión", "mal", "fa-plug", _miles(len(sin_resultado)), "conectados sin resultado medible",
              f"De los {conectados} conectados a EstaQ, {len(sin_resultado)} hicieron {_miles(llam)} llamadas en "
              f"{horas:.0f} h de turno que no quedan en ningún resultado de SalesForce ("
              + ", ".join(f"{len(xs)} {k.lower()}" for k, xs in fuera.items() if xs) + ").",
              "Revisar los botones debajo de la tabla Agentes (Valoro, Capacitación, cada operación, "
              "Con operadores excluidos, Sin gestión y Sin cruzar).")
        else:
            c("Conexión", "bien", "fa-plug", _miles(conectados), "conectados a EstaQ",
              f"Todos los conectados tienen gestiones en SalesForce ({total['agentes']} agentes).")
        if kpi_estaq.get("duracion_turno_seg"):
            k = kpi_estaq
            partes = [{"t": "Hablando o en chat", "v": k["ocupacion"] or 0, "c": "hablado"},
                      {"t": "En pausas", "v": k["pct_pausas"] or 0, "c": "pausa"},
                      {"t": "Sin actividad", "v": k["pct_muerto"] or 0, "c": "muerto"}]
            malo = (k["pct_muerto"] or 0) > 0.4
            c("Uso del turno", "mal" if malo else "info", "fa-clock", f"{(k['ocupacion'] or 0) * 10:.1f} h".replace(".", ","),
              "de cada 10 h de turno se habla o se chatea",
              "Por cada 10 horas conectados: " + ", ".join(f"{p['v'] * 10:.1f} h {p['t'].lower()}".replace(".", ",")
                                                           for p in partes) + ".",
              "Dar más campaña o cola a los de ocupación baja." if malo else "", partes=partes)
    # Resultado.
    texto = (f"{_pct(total['ventas_contacto'], 1)} de los contactos terminaron en acuerdo."
             if total["ventas"] else "Aún no hay acuerdos en el intradía para estas fechas (llegan con atraso).")
    c("Resultado", "info", "fa-chart-line", _plata(total["recaudo"]), f"de recaudo de {_miles(total['pagos'])} clientes", texto,
      cifras=[{"v": _miles(total["contactos"]), "t": "contactos"}, {"v": _miles(total["ventas"]), "t": "ventas"},
              {"v": _plata(total["vr"]), "t": "en acuerdos"}])
    # Operaciones: la que más cierra y la de menor ocupación.
    ops = [o for o in resumen if o["contactos"] >= 20]
    if len(ops) > 1:
        mejor = max(ops, key=lambda o: o["ventas_contacto"] or 0)
        if mejor["ventas_contacto"]:
            c("Operaciones", "bien", "fa-medal", _pct(mejor["ventas_contacto"], 1), f"{mejor['grupo']} es la que más cierra",
              f"De cada 100 clientes que contacta {mejor['grupo']}, {mejor['ventas_contacto'] * 100:.0f} terminan en acuerdo.")
    con_ocup = [o for o in resumen if o.get("estaq") and o["estaq"]["turno_seg"] >= 3600]
    if len(con_ocup) > 1:
        baja = min(con_ocup, key=lambda o: o["estaq"]["ocupacion"] or 0)
        c("Operaciones", "mal", "fa-battery-quarter", _pct(baja["estaq"]["ocupacion"]),
          f"{baja['grupo']} tiene la ocupación más baja", "Es el tiempo del turno de sus agentes hablando o en chat.",
          "Revisar si a esa operación le falta campaña o cola.")
    # Alertas.
    crit = [a for a in alertas if a["nivel"] == "crit"]
    if crit:
        por_agente = {}
        for a in crit:
            por_agente[a["agente"]] = por_agente.get(a["agente"], 0) + 1
        quien, n = max(por_agente.items(), key=lambda kv: kv[1])
        c("Alertas", "mal", "fa-bell", _miles(len(crit)), f"alertas críticas en {len(por_agente)} agentes",
          f"Quien más acumula: {quien} ({n}).", "Abrir el botón Alertas y empezar por las críticas.")
    # Lo mejor y lo primero a mejorar.
    if hall.get("mejor"):
        h = hall["mejor"][0]
        c("Lo mejor", "bien", "fa-trophy", h["valor"], h["que"].lower(), f"{h['nombre']}. {h['detalle']}", h.get("que_hacer", ""))
    if hall.get("mejorar"):
        h = hall["mejorar"][0]
        c("Qué mejorar", "mal", "fa-tools", h["valor"], h["que"].lower(), h["detalle"], h.get("que_hacer", ""))
    return out


def analizar(datos: dict, periodo: str, ahora: datetime) -> dict:
    """Agentes con sus indicadores, comparación con el mejor de su operación,
    resumen por operación, alertas y curva por hora. No usa BigQuery."""
    usu = datos["usuarios"]
    minimos = {ind: (campo, por[periodo]) for ind, (campo, por) in MINIMOS.items()}

    def clave(id_):
        u = usu.get(id_)
        return normalizar_nombre(u["nombre"]) if u else (id_ or "")

    # 1. Agentes (unidos por nombre) con sus cifras por operación.
    agentes = {}
    sin_asignar = _vacio()
    for r in datos["metricas"]:
        if not r["id"]:
            _sumar(sin_asignar, r)
            continue
        k = clave(r["id"])
        u = usu.get(r["id"], {})
        a = agentes.setdefault(k, {"clave": k, "nombre": u.get("nombre") or r["id"], "ids": set(),
                                   "satelite": u.get("satelite", ""), "ops": {}, "por_grupo": {}, **_vacio()})
        a["ids"].add(r["id"])
        if not a["satelite"] and u.get("satelite"):
            a["satelite"] = u["satelite"]
        _sumar(a, r)
        _sumar(a["ops"].setdefault((r["g"], r["o"]), _vacio()), r)
        _sumar(a["por_grupo"].setdefault(r["g"], _vacio()), r)

    jornadas = {}
    for j in datos["jornadas"]:
        jornadas.setdefault(clave(j["id"]), []).append(j)

    hoy_en_curso = periodo == "hoy" and HORARIO[0] <= ahora.hour < HORARIO[1]
    ahora_n = ahora.replace(tzinfo=None)
    fresca = frescura(datos["jornadas"])
    lista = []
    for k, a in agentes.items():
        a["automatico"] = k in USUARIOS_AUTOMATICOS
        a["horas"], ultima, por_fuente = _horas_activas(jornadas.get(k, []))
        a["ultima"] = ultima.strftime("%Y-%m-%d %H:%M") if ultima else None
        a["min_sin_actividad"] = minutos_sin_actividad(por_fuente, fresca, ahora_n) if periodo == "hoy" else None
        a["activo_ahora"] = a["min_sin_actividad"] is not None and a["min_sin_actividad"] <= MINUTOS_INACTIVO
        # Operación principal: la de más gestiones + atendidas (desempate: contactos).
        a["grupo"] = max(a["por_grupo"].items(),
                         key=lambda kv: (kv[1]["gestiones"] + kv[1]["atendidas"], kv[1]["contactos"]))[0]
        a.update(_tasas(a))
        a["elegible"] = {ind: not a["automatico"] and a[campo] >= minimo and a[ind] is not None
                         for ind, (campo, minimo) in minimos.items()}
        lista.append(a)

    # 1b. Tiempos de EstaQ, cruzados con User_RBK__c (Id o nombre que guarda
    # EstaQ, validados contra SalesForce; ver ea.cruzar). Lo que no cruza (o
    # cruza con alguien sin gestiones ni llamadas) va aparte.
    estaq_ag = ea.por_agente(datos.get("estaq") or {})
    nombres = {}
    for i, u in usu.items():
        nombres.setdefault(i, []).extend([u["nombre"], *u.get("nombres", "").split(" | ")])
    for r in datos.get("nombres_marcador") or []:
        nombres.setdefault(r["id"], []).append(r["nombre"])
    con_actividad = {r["id"] for r in datos["metricas"] if r["id"]} | {j["id"] for j in datos["jornadas"] if j["id"]}
    cruce = ea.cruzar(estaq_ag, nombres, con_actividad, {i: clave(i) for i in nombres},
                      datos.get("registro_estaq") or {})
    filas_estaq = ea.filas_por_agente(datos.get("estaq") or {})
    por_clave = {a["clave"]: a for a in lista}
    sin_cruce, con_excluidos, sin_gestion = [], [], []
    usuario_agente = {}   # usuario EstaQ → nombre del agente en la tabla (para el En vivo)
    ultimas = datos.get("ultimas_gestiones") or {}
    excluidos = datos.get("excluidos") or {}
    for ue, t in sorted(estaq_ag.items()):
        id_ = cruce[ue]["id"]
        a = por_clave.get(clave(id_)) if id_ else None
        if a is None and id_ and id_ in excluidos:
            # Sí es de SalesForce y trabajó, pero solo con clientes de operadores excluidos.
            x = excluidos[id_]
            con_excluidos.append({"usuario": ue, "id_sf": id_, "nombre_sf": usu.get(id_, {}).get("nombre", ""),
                                  "nombre_estaq": cruce[ue]["nombre_estaq"], "gestiones_excluidas": x["gestiones"],
                                  "llamadas_excluidas": x["llamadas"], "operadores": x["operadores"],
                                  **estaq_salida({**t, "usuarios": [ue]}), "dias_estaq": filas_estaq.get(ue, [])})
            continue
        if a is None and id_:
            # Tiene usuario en SalesForce pero no gestionó en estas fechas.
            u = usu.get(id_, {})
            sin_gestion.append({"usuario": ue, "id_sf": id_, "nombre_sf": u.get("nombre", ""),
                                "nombre_estaq": cruce[ue]["nombre_estaq"], "activo_sf": u.get("activo"),
                                "ultima_gestion": ultimas.get(id_),
                                **estaq_salida({**t, "usuarios": [ue]}), "dias_estaq": filas_estaq.get(ue, [])})
            continue
        if a is None:
            sin_cruce.append({"usuario": ue, "id_sf": "", "nombre_sf": "", "nombre_estaq": cruce[ue]["nombre_estaq"],
                              "motivo": cruce[ue]["motivo"],
                              **estaq_salida({**t, "usuarios": [ue]}), "dias_estaq": filas_estaq.get(ue, [])})
            continue
        usuario_agente[ue] = a["nombre"]
        e = a.setdefault("_estaq", {"usuarios": [], **{k: 0 for k in _SUMAS_ESTAQ}, "dias": 0})
        e["usuarios"].append(ue)
        a.setdefault("_cruces", []).append({"usuario": ue, "metodo": ea.METODOS_CRUCE[cruce[ue]["metodo"]],
                                            "nombre_estaq": cruce[ue]["nombre_estaq"]})
        for k in _SUMAS_ESTAQ:
            e[k] += t[k]
        e["dias"] = max(e["dias"], t["dias"])
    for a in lista:
        a["estaq"] = estaq_salida(a.pop("_estaq")) if "_estaq" in a else None
        if a["estaq"]:
            a["estaq"]["cruces"] = a.pop("_cruces")
            a["estaq"]["dias_estaq"] = sorted((x for u in a["estaq"]["usuarios"] for x in filas_estaq.get(u, [])),
                                              key=lambda x: (x["fecha"], x["agente"]))
        conectado_h = a["estaq"]["conectado_seg"] / 3600 if a["estaq"] else 0
        a["contactos_hora_conectada"] = a["contactos"] / conectado_h if conectado_h >= MIN_HORAS else None

    # 1c. Operación del asesor = la de su campaña de logueo en EstaQ (ea.equipo_de_campana), no la
    # de los clientes que gestionó: así un apoyo no lo cambia de operación (29/10/2026). Sin
    # campaña que la diga (no cruzó con EstaQ, días sin foto, campaña que es un número, o
    # Valoro / MORACERO / formación, que no son operaciones de la tabla) queda la de sus gestiones.
    campanas = datos.get("campanas") or {}
    minutos = datos.get("campanas_minutos") or {}
    for a in lista:
        us = a["estaq"]["usuarios"] if a["estaq"] else []
        eq = next((ea.equipo_de_campana(campanas[u]) for u in us if ea.equipo_de_campana(campanas.get(u))), None)
        a["grupo_gestiones"] = a["grupo"]
        if eq and eq[0] in GRUPOS_COBRO + GRUPOS_SIN_CARTERA:
            a["grupo"], a["equipo"] = eq
        else:
            a["equipo"] = equipo_por_gestiones(a)
        a["apoyos"] = apoyos(a, {c: m for u in us for c, m in minutos.get(u, {}).items()},
                             next((campanas[u] for u in us if campanas.get(u)), None))
        # Sin turno en EstaQ y casi sin gestiones: no es un agente (29/10/2026: los líderes Cristian
        # Sicua y Andrea Amortegui, 2 y 1 gestiones, y un Id sin nombre) → no cuenta en Agentes.
        a["ocasional"] = (not a["automatico"] and not a["estaq"]
                          and a["gestiones"] + a["atendidas"] < MIN_GESTIONES_SIN_TURNO)

    # 2. Mejor de cada operación (entre elegibles) y comparación.
    indicadores = tuple(MINIMOS)
    mejores = {}
    for a in lista:
        for ind in indicadores:
            if not a["elegible"][ind]:
                continue
            v = a[ind]
            m = mejores.setdefault(a["grupo"], {}).get(ind)
            if v is not None and (m is None or v > m["valor"]):
                mejores[a["grupo"]][ind] = {"valor": v, "nombre": a["nombre"]}
    for a in lista:
        a["vs_mejor"], a["nivel"] = {}, {}
        for ind in indicadores:
            m = mejores.get(a["grupo"], {}).get(ind)
            f = _div(a[ind], m["valor"]) if (a["elegible"][ind] and m) else None
            a["vs_mejor"][ind] = f
            a["nivel"][ind] = _nivel(f)
        fs = [f for f in a["vs_mejor"].values() if f is not None]
        a["indice"] = sum(fs) / len(fs) if fs else None
        a["nivel_general"] = _nivel(a["indice"])

    # Mediana de llamadas atendidas que terminan en contacto, por operación.
    medianas = {}
    for g in {a["grupo"] for a in lista}:
        xs = sorted(a["registro"] for a in lista
                    if a["grupo"] == g and not a["automatico"] and a["atendidas"] >= MIN_ATENDIDAS)
        if len(xs) >= 3:
            medianas[g] = xs[len(xs) // 2] if len(xs) % 2 else (xs[len(xs) // 2 - 1] + xs[len(xs) // 2]) / 2

    # 3. Alertas por agente.
    alertas = []

    def alerta(a, nivel, titulo, detalle, que_hacer=""):
        alertas.append({"nivel": nivel, "titulo": f"{a['nombre']}: {titulo}", "detalle": detalle,
                        "que_hacer": que_hacer, "seccion": a["grupo"], "agente": a["nombre"]})

    def num(v, d=1):
        return f"{v:.{d}f}".replace(".", ",")

    # Ocupación de cada operación (agentes con esa operación como principal).
    ocup_op = {}
    for a in lista:
        if a["estaq"] and not a["automatico"]:
            o = ocup_op.setdefault(a["grupo"], [0, 0])
            o[0] += a["estaq"]["ocupado_seg"]
            o[1] += a["estaq"]["turno_seg"]
    ocup_op = {g: x / t for g, (x, t) in ocup_op.items() if t}
    min_turno = MIN_TURNO_HORAS[periodo] * 3600

    for a in lista:
        if a["automatico"]:
            continue
        m = mejores.get(a["grupo"], {})
        e = a["estaq"]
        f = a["vs_mejor"]["ventas_contacto"]
        if f is not None and f < NIVEL_CRITICO:
            mv = m["ventas_contacto"]
            alerta(a, "crit", "cierra pocas ventas",
                   f"De cada 100 clientes que contacta, {num(a['ventas_contacto'] * 100)} terminan en acuerdo; "
                   f"{mv['nombre']} logra {num(mv['valor'] * 100)} en {a['grupo']}.",
                   f"Escuchar llamadas de {mv['nombre']} y repasar con el agente el ofrecimiento y el cierre.")
        f = a["vs_mejor"]["contactos_hora"]
        if f is not None and f < NIVEL_CRITICO:
            mc = m["contactos_hora"]
            reparto_ok = (e and e["turno_seg"] >= min_turno and (e["pct_pausas"] or 0) <= 1
                          and (e["pct_muerto"] or 0) <= 1)
            qh = (f"Ver en qué se va el turno: {_pct(e['pct_muerto'])} sin actividad y {_pct(e['pct_pausas'])} en pausa."
                  if reparto_ok else "Revisar pausas y tiempos entre llamadas.")
            alerta(a, "crit", "contacta pocos clientes por hora",
                   f"{num(a['contactos_hora'])} contactos por hora activa; {mc['nombre']} hace {num(mc['valor'])} "
                   f"en {a['grupo']}.", qh)
        if a["atendidas"] >= MIN_ATENDIDAS and (a["pct_cortas"] or 0) > FRACCION_CORTAS:
            alerta(a, "warn", "cuelga muchas llamadas muy cortas",
                   f"{a['cortas']} de {a['atendidas']} llamadas del marcador duraron menos de {SEG_LLAMADA_CORTA} "
                   f"segundos y las colgó el agente.",
                   "Revisar si cuelga buzones o ruido (está bien) o si corta a clientes (retroalimentar).")
        med = medianas.get(a["grupo"])
        if a["atendidas"] >= MIN_ATENDIDAS and med and a["registro"] < med * NIVEL_CRITICO:
            alerta(a, "crit", "casi no deja clientes como contactados",
                   f"De {a['atendidas']} llamadas atendidas solo {a['contactos']} quedaron como \"Cliente "
                   f"contactado\" ({num(a['registro'] * 100)}%); en {a['grupo']} la mitad de los agentes registra "
                   f"{num(med * 100)}% o más.",
                   "Revisar si marca NO CONTESTA cuando sí habló con el titular.")
        if a["atendidas"] >= MIN_ATENDIDAS and a["gestiones"] < a["atendidas"] * FRACCION_GESTIONES:
            alerta(a, "warn", "no registra todas sus llamadas",
                   f"Atendió {a['atendidas']} llamadas del marcador y dejó {a['gestiones']} gestiones en SalesForce.",
                   "Recordar registrar una gestión por cada llamada atendida.")
        if hoy_en_curso and a["min_sin_actividad"] is not None and a["min_sin_actividad"] > MINUTOS_INACTIVO \
                and a["gestiones"] + a["atendidas"] >= 10:
            alerta(a, "warn", f"sin actividad hace {a['min_sin_actividad']} min",
                   f"Última gestión o llamada a las {a['ultima'][11:]}.",
                   "Confirmar si está en pausa, en capacitación o desconectado.")
        if e and e["turno_seg"] >= min_turno:
            if e["ocupacion"] is not None and e["ocupacion"] < ea.OCUPACION_BAJA:
                po = ocup_op.get(a["grupo"])
                alerta(a, "crit", "pasa poco tiempo hablando o en chat",
                       f"Solo {_pct(e['ocupacion'])} del turno ({_hms(e['hablado_seg'] + e['chat_seg'])} de "
                       f"{_hms(e['turno_seg'])})" + (f"; en {a['grupo']} el promedio es {_pct(po)}." if po else "."),
                       "Revisar si le llegan llamadas (campaña o cola) o si espera sin marcar.")
            if (e["pct_muerto"] or 0) > ea.MUERTO_ALTO:
                alerta(a, "warn", "mucho tiempo conectado sin actividad",
                       f"{_hms(e['muerto_seg'])} de {_hms(e['turno_seg'])} ({_pct(e['pct_muerto'])}) conectado sin "
                       f"hablar, sin chatear y sin pausa.",
                       "Asignarle más campaña o cola, o revisar si deja la extensión abierta sin trabajar.")
            if (e["pct_pausas"] or 0) > ea.PAUSAS_ALTAS:
                alerta(a, "warn", "pausas largas",
                       f"{_hms(e['pausas_seg'])} en pausa ({_pct(e['pct_pausas'])} del turno).",
                       "Revisar los tipos de pausa en EstaQ › Informe de Pausas.")
    for g, m in mejores.items():
        if "ventas_contacto" in m:
            mv = m["ventas_contacto"]
            alertas.append({"nivel": "good", "seccion": g, "agente": mv["nombre"],
                            "titulo": f"{mv['nombre']}: el que más cierra en {g}",
                            "detalle": f"{num(mv['valor'] * 100)} ventas por cada 100 clientes contactados.",
                            "que_hacer": "Usar sus llamadas como ejemplo para el resto de la operación."})

    # 4. Resumen por operación (por la operación del cliente; un agente cuenta
    # en cada operación que trabajó) y total general.
    # Agentes, activos y horas van en la operación principal de cada agente (las
    # horas no se pueden repartir por cliente); "trabajaron" cuenta a todos los
    # que tocaron clientes de la operación. Los automáticos van aparte.
    nueva = _nueva_operacion
    ops, total, automaticos = {}, nueva("TOTAL"), nueva("AUTOMATICOS")
    for a in lista:
        if a["automatico"]:
            _sumar(automaticos, a)
            continue
        for g, cif in a["por_grupo"].items():
            o = ops.setdefault(g, nueva(g))
            _sumar(o, cif)
            if cif["gestiones"] + cif["atendidas"] > 0:
                o["trabajaron"] += 1
        if a["ocasional"]:
            # Sus gestiones quedan en los resultados, pero no es un agente (líderes que gestionan
            # uno o dos clientes, Ids sin nombre): no cuenta en la tarjeta Agentes.
            _sumar(total, a)
            total["ocasionales"] = total.get("ocasionales", 0) + 1
            continue
        for o in (ops.setdefault(a["grupo"], nueva(a["grupo"])), total):
            o["agentes"] += 1
            o["activos_ahora"] += 1 if a["activo_ahora"] else 0
            # "Gestionando" (tarjeta Agentes): con gestiones o llamadas del marcador; quien solo
            # tiene un pago o un acuerdo asignado no cuenta. Los sin turno de EstaQ unido se dicen
            # aparte para que cuadre con "Conectados en EstaQ" (27/10/2026 EXTERNOS: 23 + 4 = 27).
            # Tarjeta Agentes: total = turno de EstaQ unido o gestiones/llamadas (tabla de agentes
            # sin quien solo tiene un pago asignado); a la derecha, los que gestionaron.
            con_actividad = a["gestiones"] + a["atendidas"] > 0
            if con_actividad:
                o["gestionando"] += 1
                o["gestionando_sin_estaq"] += 0 if a["estaq"] else 1
            if con_actividad or a["estaq"]:
                o["agentes_total"] += 1
                o["con_estaq"] += 1 if a["estaq"] else 0
            o["horas"] += a["horas"]
            if a["estaq"]:
                o["_estaq"]["usuarios"].extend(a["estaq"]["usuarios"])
                o["_estaq"]["dias"] = max(o["_estaq"]["dias"], a["estaq"]["dias"])
                for k, k2 in (("duracion_turno_seg", "turno_seg"), ("duracion_pausas_seg", "pausas_seg"),
                              ("hablado_total_seg", "hablado_seg"), ("tiempo_salida_seg", "salida_seg"),
                              ("hablado_cola_seg", "cola_seg"), ("tiempo_chat_seg", "chat_seg"),
                              ("tiempo_muerto_seg", "muerto_seg"), ("ocupado_seg", "ocupado_seg"),
                              ("llamadas_salida_n", "llamadas_salida"), ("ans_n", "ans"),
                              ("llamadas_cola_n", "llamadas_cola"), ("chats_n", "chats")):
                    o["_estaq"][k] += a["estaq"][k2]
        _sumar(total, a)
    resumen = []
    for o in list(ops.values()) + [total]:
        e = o.pop("_estaq")
        o["estaq"] = estaq_salida(e) if e["usuarios"] else None
        if o["estaq"]:
            o["estaq"]["agentes"] = len(e["usuarios"])
    automaticos.pop("_estaq", None)
    for o in list(ops.values()):
        o.update(_tasas(o))
        o["mejor"] = mejores.get(o["grupo"], {})
        o["alertas_crit"] = sum(1 for x in alertas if x["seccion"] == o["grupo"] and x["nivel"] == "crit")
        resumen.append(o)
    resumen.sort(key=lambda o: -(o["contactos"] + o["atendidas"]))
    total.update(_tasas(total))
    automaticos.update(_tasas(automaticos))

    # 5. Curva por hora (hoy/ayer) por operación, sin el usuario automático (como el total);
    # agentes = personas con actividad en esa hora.
    horas, en_hora = {}, {}
    automaticos_ids = {i for a in lista if a["automatico"] for i in a["ids"]}
    for r in datos["horas"]:
        if r["id"] in automaticos_ids:
            continue
        h = horas.setdefault(r["g"], {}).setdefault(int(r["h"]), {"contactos": 0, "atendidas": 0, "agentes": 0})
        h["contactos"] += r["contactos"]
        h["atendidas"] += r["atendidas"]
        en_hora.setdefault((r["g"], int(r["h"])), set()).add(clave(r["id"]))
    for (g, hh), personas in en_hora.items():
        horas[g][hh]["agentes"] = len(personas)

    salida = []
    for a in sorted(lista, key=lambda a: (a["automatico"], a["grupo"], -(a["indice"] or -1), -a["contactos"])):
        salida.append({
            "nombre": a["nombre"], "ids": sorted(a["ids"]), "satelite": a["satelite"], "grupo": a["grupo"],
            "equipo": a["equipo"], "grupo_gestiones": a["grupo_gestiones"], "apoyos": a["apoyos"],
            "ocasional": a["ocasional"],
            "automatico": a["automatico"], "elegible": a["elegible"],
            **{k: a[k] for k in _CIFRAS},
            "horas": round(a["horas"], 2), "ultima": a["ultima"], "min_sin_actividad": a["min_sin_actividad"],
            "activo_ahora": a["activo_ahora"],
            **{k: a[k] for k in ("ventas_contacto", "contactos_hora", "min_hablados", "min_hora", "pct_cortas",
                                 "registro")},
            "vs_mejor": a["vs_mejor"], "nivel": a["nivel"], "indice": a["indice"], "nivel_general": a["nivel_general"],
            "estaq": a["estaq"], "contactos_hora_conectada": a["contactos_hora_conectada"],
            "ops": [{"g": g, "o": o, **c} for (g, o), c in sorted(a["ops"].items(), key=lambda kv: -kv[1]["gestiones"])],
        })
    kpi_estaq = ea.kpis(datos["estaq"]) if datos.get("estaq") else None
    hall = hallazgos(lista, resumen, kpi_estaq, sin_cruce, periodo)
    return {
        "periodo": periodo, "agentes": salida, "operaciones": resumen, "total": total,
        "estaq": {"kpi": kpi_estaq, "sin_cruce": sin_cruce, "con_excluidos": con_excluidos, "sin_gestion": sin_gestion,
                  "usuario_agente": usuario_agente,
                  "operadores_excluidos": list(ct.OPERADORES_PROHIBIDOS),
                  "dias": sorted(datos.get("estaq") or {}),
                  "dias_con_datos": sorted(f for f, d in (datos.get("estaq") or {}).items() if d["filas"]),
                  "min_turno_horas": MIN_TURNO_HORAS[periodo],
                  "umbrales": {"ocupacion_baja": ea.OCUPACION_BAJA, "muerto_alto": ea.MUERTO_ALTO,
                               "pausas_altas": ea.PAUSAS_ALTAS}},
        "hallazgos": hall,
        "conclusiones": conclusiones(total, resumen, kpi_estaq,
                                     {"Con operadores excluidos": con_excluidos, "Sin gestión": sin_gestion,
                                      "Sin cruzar": sin_cruce}, alertas, hall, periodo),
        "automaticos": automaticos,
        "frescura": {{"g": "gestiones", "m": "marcador"}[f]: t.strftime("%Y-%m-%d %H:%M") for f, t in fresca.items()}, "sin_asignar": sin_asignar, "medianas_registro": medianas, "alertas": alertas, "horas": horas,
        "reglas": {"minimos": {ind: {"campo": c, "valor": v} for ind, (c, v) in minimos.items()}, "nivel_bueno": NIVEL_BUENO,
                   "nivel_critico": NIVEL_CRITICO, "seg_corta": SEG_LLAMADA_CORTA, "fraccion_cortas": FRACCION_CORTAS,
                   "fraccion_gestiones": FRACCION_GESTIONES,
                   "minutos_inactivo": MINUTOS_INACTIVO},
    }


def es_valoro(campana) -> bool:
    """Campaña de logueo de los agentes de la cartera de Valoro (no tienen gestiones en QNT):
    VALORO LOGUEOS y PRBKM (Programa de rebancarización, jcdelgadillo 29/10/2026)."""
    return (ea.equipo_de_campana(campana) or ("",))[0] == "VALORO"


def seccion_titulo(seccion) -> str:
    """Título de la tabla donde va un logueado sin gestiones (igual en página y Excel)."""
    return {"VALORO": "De Valoro", "CAPACITACION": "Capacitación", "MORACERO": "MORACERO",
            "EXTERNOS": "Satélites", "OTRO_LOGUEO": "OTROS", "SAC": "Servicio al cliente",
            "TDR": "TDR / Relacionamiento"}.get(seccion, seccion or "")


def nombre_campana(campana):
    """Nombre corto de una campaña de logueo para titular su tabla: SAC LOGUEO → SAC,
    174952 → Campaña 174952. None si no hay campaña."""
    c = str(campana or "").strip()
    if not c:
        return None
    if c.isdigit():
        return f"Campaña {c}"
    limpio = " ".join(w for w in c.replace("_", " ").split() if w.upper() not in ("LOGUEO", "LOGUEOS", "NUEVO"))
    return (limpio or c).upper()


def logueados_sin_gestion(d: dict, campanas: dict, pausas: dict = None, colas: dict = None) -> None:
    """Usuarios de EstaQ fuera de la tabla (sin usuario de SalesForce o sin
    gestiones) con la operación de su campaña de logueo: la de la mayoría de los
    agentes de la tabla logueados en esa campaña (28/10/2026: RBKS LOGUEOS → RBK,
    VICBRA BPO LOGUEO → EXTERNOS…). VALORO LOGUEOS, MORACERO (también los de
    Con operadores excluidos que solo trabajaron MORACERO) y los que están en
    capacitación (campaña FORMACION… o pausa Capacitación) van aparte y no cuentan.
    Así la tarjeta Agentes dice cuántos agentes tiene cada operación y cuántos
    gestionaron. Cada uno lleva "seccion" (VALORO, CAPACITACION, la operación o
    None) para mostrarlo en su propia tabla en vez de Sin gestión / Sin cruzar.
    Días sin foto en vivo (antes del 28/10/2026): la campaña del día guardado más
    cercano (ea.campanas_rango) y las pausas de Agentes_pausas."""
    pausas, colas = pausas or {}, colas or {}
    E = d["estaq"]
    grupo_agente = {a["nombre"]: a["grupo"] for a in d["agentes"] if not a["automatico"]}
    votos = {}
    for u, ag in E["usuario_agente"].items():
        if campanas.get(u) and ag in grupo_agente:
            votos.setdefault(campanas[u], Counter())[grupo_agente[ag]] += 1
    # Solo con mayoría (más de la mitad): un empate (SAC LOGUEO 27/10/2026: 1 de Satélites y 1 de
    # OTROS) no decide la operación.
    grupo_campana = {c: v.most_common(1)[0][0] for c, v in votos.items()
                     if v.most_common(1)[0][1] * 2 > sum(v.values())}
    ops = {o["grupo"]: o for o in d["operaciones"]}

    def grupo_de_campana(c):
        """Operación de una campaña (o pausa): la que dice su nombre (ea.equipo_de_campana:
        RBKS LOGUEOS → RBK, SAC LOGUEO o pausa "break sac" → SAC, TDC LOGUEO → TDR); si el
        nombre no la dice (campañas que son un número), la de la mayoría de los agentes de
        la tabla logueados en ella."""
        if not c:
            return None
        eq = ea.equipo_de_campana(c)
        if eq:
            return eq[0]
        return grupo_campana.get(c)

    for o in d["operaciones"] + [d["total"]]:
        o["logueados_sin_gestion"] = 0
    for k in ("valoro", "moracero", "capacitacion", "sin_operacion"):
        d["total"][k] = 0
    # MORACERO (operador que Performance no cuenta) en una sola tabla: los que solo trabajaron
    # clientes de MORACERO y los logueados en su campaña sin gestiones. Tampoco cuentan.
    for x in E["con_excluidos"]:
        x["campana"] = campanas.get(x["usuario"])
        if x["operadores"] and all(o == "MORACERO" for o in x["operadores"]):
            x["grupo"] = x["seccion"] = "MORACERO"
            d["total"]["moracero"] += 1
    for x in E["sin_cruce"] + E["sin_gestion"]:
        c = campanas.get(x["usuario"])
        x["campana"] = c
        x["pausas"] = pausas.get(x["usuario"], [])
        cs = colas.get(x["usuario"]) or []
        if es_valoro(c) or (cs and all(es_valoro(q["nombre"]) for q in cs)):
            # Campaña VALORO LOGUEOS, o todas sus colas de EstaQ son de Valoro (8101 Ventas_valoro…:
            # Eder.Alarcon, Leidy.Echeverria se loguean en PRBKM pero solo atienden colas de Valoro).
            x["grupo"] = x["seccion"] = "VALORO"
            d["total"]["valoro"] += 1
            continue
        if "MORACERO" in str(c or "").upper():
            x["grupo"] = x["seccion"] = "MORACERO"
            d["total"]["moracero"] += 1
            continue
        if ea.es_capacitacion(c):
            x["grupo"] = x["seccion"] = "CAPACITACION"
            d["total"]["capacitacion"] += 1
            continue
        g = grupo_de_campana(c)
        if g is None and any(ea.es_capacitacion(p) for p in x["pausas"]):
            # Pausa Capacitación sin campaña que diga su operación (con campaña manda la campaña:
            # Juan.Gonzalez, AVALOGIC, tomó una pausa de capacitación el 27/10 y trabajó el día).
            x["grupo"] = x["seccion"] = "CAPACITACION"
            d["total"]["capacitacion"] += 1
            continue
        if g is None and not c:
            # Sin campaña: la operación que digan sus pausas (whatsapp mantenimiento, break sac…).
            g = next((grupo_de_campana(p) for p in x["pausas"] if grupo_de_campana(p)), None)
        d["total"]["logueados_sin_gestion"] += 1
        if x.get("id_sf") and g in GRUPOS_SIN_CARTERA and g not in ops:
            # Servicio al cliente y TDR no tienen clientes propios: su fila aparece aunque nadie
            # de la tabla esté en ella.
            ops[g] = _operacion_vacia(g)
            d["operaciones"].append(ops[g])
        if x.get("id_sf") and g in ops and g != "OTROS":
            x["grupo"] = x["seccion"] = g
            ops[g]["logueados_sin_gestion"] += 1
        else:
            # Sin una operación clara: campaña que no es de una operación (SAC, TDC, PRBKM… o la que
            # votó OTROS), sin campaña guardada, o agente no encontrado en SalesForce (sin usuario o
            # usuario de EstaQ compartido, como Juan.Gonzalez: no se sabe de quién es). Van a la
            # tabla OTROS, que no se suma a la operación OTROS del filtro (jtortiz 28/10/2026).
            x["grupo"], x["seccion"] = None, "OTRO_LOGUEO"
            d["total"]["sin_operacion"] += 1
    for x in E["sin_cruce"] + E["sin_gestion"] + E["con_excluidos"]:
        eq = ea.equipo_de_campana(x.get("campana"))
        s = x.get("seccion")
        x["equipo"] = eq[1] if eq else EQUIPO_DE_SECCION.get(s) or seccion_titulo(s) or None


def a_la_tabla(d: dict) -> None:
    """Quien tiene usuario de SalesForce y está logueado en una campaña de una operación
    (JURIDICO, RBK…) pero aún no tiene gestiones en estas fechas va a la tabla de agentes
    con 0 gestiones ("En EstaQ, sin gestiones aún"; jtortiz 29/10/2026: a primera hora del
    día salían en tablas aparte aunque tienen operación). Sus cifras de la tarjeta Agentes
    ya contaban (logueados_sin_gestion): aquí solo cambia dónde se muestran. Abajo quedan
    De Valoro, MORACERO, Capacitación, OTROS y los que no se pudieron ubicar."""
    E = d["estaq"]
    ops = {o["grupo"] for o in d["operaciones"]}
    quedan, movidos = [], []
    for x in E["sin_gestion"]:
        (movidos if x.get("id_sf") and x.get("seccion") in ops
         and x["seccion"] not in ("VALORO", "MORACERO", "CAPACITACION") else quedan).append(x)
    E["sin_gestion"], E["en_tabla_sin_gestion"] = quedan, [x["usuario"] for x in movidos]
    for x in movidos:
        estaq = {k: v for k, v in x.items() if k not in (
            "id_sf", "nombre_sf", "nombre_estaq", "activo_sf", "ultima_gestion", "campana", "pausas", "grupo", "seccion",
            "campana_logueo", "colas", "equipo")}
        nombre = x.get("nombre_sf") or x["usuario"]
        E["usuario_agente"][x["usuario"]] = nombre
        d["agentes"].append({
            "nombre": nombre, "ids": [x["id_sf"]], "satelite": "", "grupo": x["seccion"], "automatico": False,
            "equipo": x.get("equipo") or x["seccion"], "grupo_gestiones": None, "apoyos": [], "ocasional": False,
            "elegible": {}, **{k: 0 for k in _CIFRAS}, "horas": 0, "ultima": x.get("ultima_gestion"),
            "min_sin_actividad": None, "activo_ahora": False, "sin_gestion_aun": True,
            "ventas_contacto": None, "contactos_hora": None, "min_hablados": 0, "min_hora": None, "pct_cortas": None,
            "registro": None, "vs_mejor": {"contactos_hora": None, "ventas_contacto": None},
            "nivel": {"contactos_hora": "", "ventas_contacto": ""}, "indice": None, "nivel_general": None,
            "estaq": estaq, "contactos_hora_conectada": None, "ops": [],
            "campana_logueo": x.get("campana_logueo"), "colas": x.get("colas") or [],
        })


def texto_conexion(d: dict) -> None:
    """La tarjeta "Conexión" de la Conclusión se arma antes de saber la sección de cada
    usuario (logueados_sin_gestion): aquí se reescribe su detalle con los nombres de las
    tablas que ve la página (De Valoro, MORACERO, Capacitación, OTROS, cada operación,
    Con operadores excluidos, Sin gestión, Sin cruzar)."""
    card = next((x for x in d.get("conclusiones", []) if x["grupo"] == "Conexión" and x["tipo"] == "mal"), None)
    if not card:
        return
    E = d["estaq"]
    cuenta = Counter()
    if E.get("en_tabla_sin_gestion"):
        cuenta["en la tabla, sin gestiones aún"] = len(E["en_tabla_sin_gestion"])
    for k, xs in (("Con operadores excluidos", E["con_excluidos"]), ("Sin gestión", E["sin_gestion"]),
                  ("Sin cruzar", E["sin_cruce"])):
        for x in xs:
            s = x.get("seccion")
            cuenta[seccion_titulo(s) if s in ("VALORO", "MORACERO", "CAPACITACION", "OTRO_LOGUEO")
                   else f"logueados en {seccion_titulo(s)}" if s else k] += 1
    orden = ["De Valoro", "MORACERO", "Capacitación", "OTROS"]
    partes = sorted(cuenta.items(), key=lambda kv: (orden.index(kv[0]) if kv[0] in orden else len(orden), kv[0]))
    card["texto"] = card["texto"].split(" que no quedan en ningún resultado de SalesForce")[0] +         " que no quedan en ningún resultado de SalesForce (" + ", ".join(f"{n} {k}" for k, n in partes) + ")."
    abajo = [k for k, _ in partes if k != "en la tabla, sin gestiones aún"]
    card["que_hacer"] = ("Revisar las tablas debajo de la tabla Agentes: " + ", ".join(abajo) + "." if abajo
                         else "Revisar en la tabla a quienes dicen «En EstaQ, sin gestiones aún».")


def origen_agentes(d: dict, campanas: dict, colas: dict) -> None:
    """A cada persona (agentes de la tabla y usuarios de EstaQ de las tablas de abajo)
    le pone "campana_logueo" (campaña de EstaQ en que se loguea) y "colas": los
    skills (colas) de EstaQ a los que está asignada en Configuración de colas
    de los días del rango (ea.colas_rango), la de más días y mejor prioridad primero."""
    E = d["estaq"]
    usuarios_de = {}
    for u, ag in E["usuario_agente"].items():
        usuarios_de.setdefault(ag, []).append(u)
    for a in d["agentes"]:
        us = usuarios_de.get(a["nombre"], [])
        a["campana_logueo"] = next((campanas[u] for u in us if campanas.get(u)), None)
        a["colas"] = [c for u in us for c in colas.get(u, [])]
    for x in E["sin_cruce"] + E["sin_gestion"] + E["con_excluidos"]:
        x["campana_logueo"] = campanas.get(x["usuario"])
        x["colas"] = colas.get(x["usuario"], [])


def datos(client, desde: date, hasta: date, ahora: datetime, refrescar=False) -> dict:
    """Desde y Hasta incluidos (Hasta ≤ hoy, como mucho MAX_DIAS días)."""
    hoy = ahora.date()
    desde, hasta_excl = validar_rango(desde, hasta, hoy)
    clase = clase_rango(desde, hasta_excl, hoy)
    leidos = leer(client, desde, hasta_excl, hoy, refrescar)
    # Foto en vivo de EstaQ (estado de cada agente ahora; job estaq_agentes_hoy cada 2 min): solo Hoy.
    en_vivo = ea.en_vivo(hoy) if clase == "hoy" else None
    # Campaña de logueo de cada usuario: la última vista (días sin minutos contados), y encima la
    # principal del rango (donde más estuvo en la mañana), que decide su operación.
    campanas = ea.campanas_rango(desde, hasta_excl)
    if en_vivo:
        campanas.update({a["usuario"]: a["campana"] for a in en_vivo["agentes"] if a.get("campana")})
    principal, minutos = ea.campanas_principales(desde, hasta_excl)
    campanas.update(principal)
    d = analizar({**leidos, "campanas": campanas, "campanas_minutos": minutos}, clase, ahora)
    d["desde"], d["hasta"] = desde.isoformat(), (hasta_excl - timedelta(days=1)).isoformat()
    d["en_vivo"] = en_vivo
    pausas = ea.pausas_rango(desde, hasta_excl)
    # Pausas de cualquier día (también antes de que se guardaran las fotos en vivo): eventos de
    # EstaQ en BigQuery (Agentes_pausas, llegan con atraso; las fotos cubren lo de hoy).
    for u, r in (leidos.get("registro_estaq") or {}).items():
        for p in r.get("pausas") or []:
            if p not in pausas.setdefault(u, []):
                pausas[u].append(p)
    if d["en_vivo"]:
        for a in d["en_vivo"]["agentes"]:
            if a.get("pausa") and a["pausa"] not in pausas.setdefault(a["usuario"], []):
                pausas[a["usuario"]].append(a["pausa"])
    # Skills (colas) de EstaQ de cada usuario: los relee el job estaq_agentes_hoy cada 30 min.
    # Skills de los días del rango (foto diaria; un día sin foto no se rellena con otro).
    fotos = ea.colas_rango(desde, hasta_excl)
    colas = fotos["usuarios"]
    logueados_sin_gestion(d, campanas, pausas, colas)
    origen_agentes(d, campanas, colas)
    a_la_tabla(d)
    texto_conexion(d)
    d["equipos"] = tiempos_por_equipo(d)
    d["estaq"]["colas"] = {"dias_con_foto": len(fotos["dias"]), "dias": (hasta_excl - desde).days, "leido": fotos["leido"]}
    # Hora de la lectura de BigQuery (puede ser de hace unos minutos: se actualiza por detrás).
    d["leido_bigquery"] = datetime.fromtimestamp(leidos.get("leido") or time.time()).strftime("%d/%m/%Y %H:%M")
    # Días del rango que EstaQ aún no tiene guardados (se bajan solos, job estaq_agentes_historia).
    d["estaq"]["faltan"] = sum(1 for i in range((hasta_excl - desde).days)
                               if (desde + timedelta(days=i)).isoformat() not in leidos["estaq"])
    return d


ORDEN_EQUIPOS = ("DIGITAL", "DIGITAL INBOUND", "QNT_COBRO", "AVALOGIC", "VICBRA", "ALVIA_TECH", "SATELITE_1",
                 "HELLO_BPO", "GENNIALS_BPO", "RBK", "JURIDICO", "MANTENIMIENTO", "RECAUDOS", "SERVICIO AL CLIENTE",
                 "TDR / RELACIONAMIENTO")
TURNO_LARGO_SEG = 11 * 3600   # turno de más de 11 h: casi siempre una sesión que no se cerró


def orden_efectividad(x: dict) -> tuple:
    """% efectividad (acuerdos ÷ contactos) de menor a mayor: arriba donde concentrarse. Sin
    contactos va primero (no convirtió nada); a igual efectividad, primero el de más contactos
    (más contactos sin cerrar). Lo que no vende (SAC, TDR) al final."""
    if x.get("sin_cierre"):
        return (2, 0, x["equipo"])
    if x.get("cierre") is None:
        return (0, -1, -(x.get("hablado_seg") or 0), x["equipo"])
    return (1, x["cierre"], -x["contactos"], x["equipo"])


def tiempos_por_equipo(d: dict) -> list:
    """Tiempos de EstaQ por equipo como los mira la operación (tabla de seguimiento del
    equipo, oct. 2026): PROMEDIO por asesor y día de Tiempo Total Hablado, Tiempo Muerto,
    pausas, turno y hora de entrada (no la suma ni el % del turno). Equipo = el de la
    campaña de logueo (ea.equipo_de_campana); cuenta a todos los usuarios de EstaQ, también
    los que no gestionaron (Servicio al cliente, Valoro…). Los turnos de más de 11 h
    (sesión sin cerrar) entran, como en la tabla del equipo, y se cuentan aparte."""
    filas = []   # (equipo, grupo, persona, fila de EstaQ del día)
    personas = {}   # persona → {"equipo", "grupo", "agente" (está en la tabla de agentes), "a", "vivo"}
    # Estado ahora en EstaQ (foto en vivo, solo Hoy): para contar los conectados de cada equipo.
    vivo = {x["usuario"]: x for x in (d.get("en_vivo") or {}).get("agentes", []) if x.get("estado") != "offline"}
    for a in d["agentes"]:
        e = a.get("estaq") or {}
        if a["automatico"] or a.get("ocasional"):
            continue
        eq = a.get("equipo") or a["grupo"]
        personas[a["nombre"]] = {"equipo": eq, "grupo": a["grupo"], "agente": True, "a": a,
                                 "vivo": next((vivo[u] for u in e.get("usuarios") or [] if u in vivo), None)}
        for f in e.get("dias_estaq") or []:
            filas.append((eq, a["grupo"], a["nombre"], f))
    E = d["estaq"]
    for x in E["sin_cruce"] + E["sin_gestion"] + E["con_excluidos"]:
        eq = ea.equipo_de_campana(x.get("campana"))
        g = eq[0] if eq else x.get("grupo") or x.get("seccion")
        personas[x["usuario"]] = {"equipo": x.get("equipo") or "OTROS", "grupo": g, "agente": False, "a": None,
                                  "vivo": vivo.get(x["usuario"])}
        for f in x.get("dias_estaq") or []:
            filas.append((x.get("equipo") or "OTROS", g, x["usuario"], f))

    def resumen(nombre, grupo, fs):
        n = len(fs)
        seg = lambda k: [ea.a_segundos(f[k]) for f in fs]
        prom = lambda xs: sum(xs) / len(xs) if xs else None
        turnos = seg("duracion_turno")
        entradas = [ea.a_segundos(f["hora_entrada"]) for f in fs if ea.a_segundos(f["hora_entrada"])]
        return {
            "equipo": nombre, "grupo": grupo, "asesores": len({f["agente"] for f in fs}), "filas": n,
            "hablado_seg": prom(seg("hablado_total")), "muerto_seg": prom(seg("tiempo_muerto")),
            "pausas_seg": prom(seg("duracion_pausas")), "turno_seg": prom(turnos),
            "entrada_seg": prom(entradas),
            "llamadas_salida": prom([ea._entero(f["llamadas_salida"]) for f in fs]),
            "llamadas_cola": prom([ea._entero(f["llamadas_cola"]) for f in fs]),
            "turnos_largos": sum(1 for t in turnos if t > TURNO_LARGO_SEG),
        }

    # Resultado del equipo: Analítica entrega el contacto y el asesor lo convierte en acuerdo y
    # recaudo (jcdelgadillo 29/10/2026), así que la tasa es acuerdos ÷ contactos (% cierre).
    res = {}
    for a in d["agentes"]:
        if a["automatico"] or a.get("ocasional"):
            continue
        r = res.setdefault(a.get("equipo") or a["grupo"], Counter())
        for k in ("contactos", "ventas", "vr", "recaudo", "pagos", "gestiones"):
            r[k] += a.get(k) or 0
        r["horas"] += a.get("horas") or 0

    def resultado(r):
        return {"contactos": r["contactos"], "ventas": r["ventas"], "vr": r["vr"], "recaudo": r["recaudo"],
                "pagos": r["pagos"], "gestiones": r["gestiones"],
                "cierre": r["ventas"] / r["contactos"] if r["contactos"] else None,
                "contactos_hora": r["contactos"] / r["horas"] if r["horas"] >= MIN_HORAS else None}

    grupos = {}
    for eq, g, _u, f in filas:
        grupos.setdefault(eq, {"grupo": g, "filas": []})["filas"].append(f)
    orden = {e: i for i, e in enumerate(ORDEN_EQUIPOS)}
    # Servicio al cliente y TDR no venden (sus "contactos" son de paz y salvo, 29/10/2026: TDR
    # 206): sus tiempos sí van en el promedio, su resultado no entra al % cierre del total.
    sin_cierre = {eq for eq, x in grupos.items() if x["grupo"] in GRUPOS_SIN_CARTERA}
    # Asesores de cada equipo con las mismas cifras (se despliegan al hacer clic en el equipo).
    filas_de = {}
    for eq, _g, p, f in filas:
        filas_de.setdefault(p, []).append(f)
    por_equipo = {}
    for p, info in personas.items():
        a = info["a"] or {}
        r = Counter({k: a.get(k) or 0 for k in ("contactos", "ventas", "vr", "recaudo", "pagos", "gestiones", "horas")})
        v = info["vivo"]
        fila = {**resumen(p, info["grupo"], filas_de.get(p, [])), **resultado(r), "agente": info["agente"],
                "conectado": bool(v), "estado_ahora": (v.get("pausa") or v.get("estado_txt")) if v else None}
        if not filas_de.get(p):
            fila.update(hablado_seg=None, muerto_seg=None, entrada_seg=None, asesores=1)
        if info["grupo"] in GRUPOS_SIN_CARTERA:
            fila.update(cierre=None, sin_cierre=True)
        por_equipo.setdefault(info["equipo"], []).append(fila)
    out = []
    for eq in set(grupos) | set(por_equipo):
        x = grupos.get(eq, {"grupo": next((p["grupo"] for p in por_equipo.get(eq, [])), None), "filas": []})
        r = resultado(res.get(eq, Counter()))
        if eq in sin_cierre or x["grupo"] in GRUPOS_SIN_CARTERA:
            r.update(cierre=None, sin_cierre=True)
        ases = sorted(por_equipo.get(eq, []), key=orden_efectividad)
        fila = {**resumen(eq, x["grupo"], x["filas"]), **r, "agentes": ases,
                "conectados": sum(1 for p in ases if p["conectado"])}
        fila["asesores"] = max(fila["asesores"], len(ases))
        out.append(fila)
    # Del % efectividad más bajo al más alto (jcdelgadillo 29/10/2026: arriba donde concentrarse);
    # al final los que no venden (SAC, TDR) y los que no son de QNT (Valoro, MORACERO…).
    out.sort(key=lambda e: (2 if e["equipo"] not in orden else 1 if e.get("sin_cierre") else 0,
                            *orden_efectividad(e)))
    # Total de la operación de QNT (sin Valoro, MORACERO, capacitación ni los sin operación clara).
    qnt = [f for eq, _g, _u, f in filas if eq in orden]
    if qnt:
        tot = sum((r for eq, r in res.items() if eq in orden and eq not in sin_cierre), Counter())
        out.append({**resumen("TOTAL", None, qnt), **resultado(tot), "total": True,
                    "conectados": sum(e["conectados"] for e in out if e["equipo"] in orden)})
    return out


def texto_colas(colas) -> str:
    """Colas de una persona en una línea (Excel): "9070 PISCINA OLIMPICA 1 (P:0); 9057 InboundQnt (P:0)"."""
    return "; ".join(f"{c['cola']} {c['nombre']} (P:{c['prioridad']})" for c in colas or [])


def hojas_excel(d: dict) -> dict:
    """Hojas del Excel: agentes, agentes × operación del cliente, alertas y,
    si hay días de EstaQ, sus filas día a día y los usuarios sin cruzar."""
    def pct(v):
        return round(v * 100, 1) if v is not None else None

    def num(v, n=2):
        return round(v, n) if v is not None else None

    def tiempos(e):
        """Columnas de EstaQ (tiempos en h:mm:ss como EstaQ)."""
        e = e or {}
        hms = lambda k: ea.a_hms(e[k]) if e else None
        return {
            "EstaQ_Usuario": ", ".join(e.get("usuarios", [])), "EstaQ_Dias": e.get("dias"),
            "EstaQ_Cruce": "; ".join(f"{c['usuario']}: {c['metodo']}" for c in e.get("cruces", [])),
            "Nombre_en_EstaQ": "; ".join(c["nombre_estaq"] for c in e.get("cruces", []) if c["nombre_estaq"])
                               or e.get("nombre_estaq", ""),
            "Duracion_Turno": hms("turno_seg"), "Duracion_Pausas": hms("pausas_seg"),
            "Tiempo_Total_Hablado": hms("hablado_seg"), "Tiempo_en_Chats": hms("chat_seg"),
            "Tiempo_Muerto": hms("muerto_seg"), "Ocupacion_%": pct(e.get("ocupacion")),
            "Pausas_%_Turno": pct(e.get("pct_pausas")), "Muerto_%_Turno": pct(e.get("pct_muerto")),
            "Llamadas_Salida_EstaQ": e.get("llamadas_salida"), "Ans_EstaQ": e.get("ans"),
            "Llamadas_Cola_EstaQ": e.get("llamadas_cola"), "Chats_EstaQ": e.get("chats"),
        }

    agentes = [{
        "Agente": a["nombre"], "Empresa (Satelite__c)": a["satelite"], "Operacion_Principal": a["grupo"],
        "Equipo": a.get("equipo") or "", "Operacion_por_Gestiones": a.get("grupo_gestiones") or "",
        "Apoyo": "; ".join(f"{x['a']} {round(x['pct'] * 100)}%" if x["tipo"] == "clientes" else f"{x['a']} {x['minutos']} min"
                           for x in a.get("apoyos") or []),
        "Campana_Logueo_EstaQ": a.get("campana_logueo") or "", "Skills_EstaQ": texto_colas(a.get("colas")),
        "Automatico": "SI" if a["automatico"] else "", "Gestiones": a["gestiones"], "Contactos": a["contactos"],
        "Llamadas_Atendidas_Marcador": a["atendidas"], "Minutos_Hablados": num(a["min_hablados"], 1),
        "Horas_Activas": a["horas"], "Ventas": a["ventas"], "Valor_Acuerdos": a["vr"], "Recaudo": a["recaudo"],
        "Clientes_Pagaron": a["pagos"], "Ventas_por_Contacto_%": pct(a["ventas_contacto"]),
        "Contactos_por_Hora": num(a["contactos_hora"]), "Min_Hablados_por_Hora": num(a["min_hora"], 1),
        "Contacto_por_Llamada_%": pct(a["registro"]), "Llamadas_Cortas_Colgadas_%": pct(a["pct_cortas"]),
        "Vs_Mejor_Ventas_Contacto_%": pct(a["vs_mejor"]["ventas_contacto"]),
        "Vs_Mejor_Contactos_Hora_%": pct(a["vs_mejor"]["contactos_hora"]),
        "Ultima_Actividad": a["ultima"], "Ids_User_RBK": ", ".join(a["ids"]),
        **tiempos(a.get("estaq")), "Contactos_por_Hora_Conectada": num(a.get("contactos_hora_conectada")),
    } for a in d["agentes"]]
    por_operacion = [{
        "Agente": a["nombre"], "Grupo": o["g"], "Operado_Por__c": o["o"], "Gestiones": o["gestiones"],
        "Contactos": o["contactos"], "Llamadas_Atendidas_Marcador": o["atendidas"],
        "Minutos_Hablados": round(o["seg"] / 60, 1), "Ventas": o["ventas"], "Valor_Acuerdos": o["vr"],
        "Recaudo": o["recaudo"], "Clientes_Pagaron": o["pagos"],
    } for a in d["agentes"] for o in a["ops"]]
    alertas = [{"Nivel": {"crit": "Crítica", "warn": "Atención", "good": "Buena"}.get(x["nivel"], x["nivel"]),
                "Operacion": x["seccion"], "Agente": x["agente"], "Alerta": x["titulo"], "Detalle": x["detalle"],
                "Que_Hacer": x.get("que_hacer", "")}
               for x in d["alertas"]]
    hojas = {"Agentes": agentes, "Agente x operacion": por_operacion, "Alertas": alertas}
    if d.get("equipos"):
        hojas["Tiempos por equipo"] = [{
            "Equipo": "Total QNT" if x.get("total") else x["equipo"], "Asesores": x["asesores"], "Turnos": x["filas"],
            "Tiempo_Hablado_Promedio": ea.a_hms(x["hablado_seg"]), "Tiempo_Muerto_Promedio": ea.a_hms(x["muerto_seg"]),
            "Pausas_Promedio": ea.a_hms(x["pausas_seg"]), "Turno_Promedio": ea.a_hms(x["turno_seg"]),
            "Hora_Logueo_Promedio": ea.a_hms(x["entrada_seg"]) if x["entrada_seg"] else "",
            "Llamadas_Salida_Promedio": num(x["llamadas_salida"], 1), "Llamadas_Cola_Promedio": num(x["llamadas_cola"], 1),
            "Turnos_Mas_de_11h": x["turnos_largos"], "Contactos": x["contactos"],
            "Contactos_por_Hora": num(x["contactos_hora"], 1), "Acuerdos": x["ventas"], "Efectividad_%": pct(x["cierre"]),
            "Valor_Acuerdos": x["vr"], "Recaudo": x["recaudo"],
        } for x in d["equipos"]]
    e = d.get("estaq") or {}
    if e.get("dias"):
        hojas["EstaQ por dia"] = [{"Agente_SalesForce": a["nombre"], **dict(zip(ea.TITULOS, (f[c] for c in ea.COLUMNAS)))}
                                  for a in d["agentes"] if a.get("estaq") for f in a["estaq"]["dias_estaq"]] + \
                                 [{"Agente_SalesForce": "(sin cruzar)", **dict(zip(ea.TITULOS, (f[c] for c in ea.COLUMNAS)))}
                                  for x in e["sin_cruce"] for f in x["dias_estaq"]]
        def donde(x):
            return {"Seccion": seccion_titulo(x.get("seccion")), "Campana_Logueo": x.get("campana") or "",
                    "Skills_EstaQ": texto_colas(x.get("colas")),
                    "Pausas_Vistas": ", ".join(x.get("pausas") or [])}

        hojas["EstaQ sin cruzar"] = [{"Usuario_EstaQ": x["usuario"], **donde(x), "Motivo": x["motivo"],
                                      "Nombre_SalesForce": x["nombre_sf"], **tiempos(x)} for x in e["sin_cruce"]]
        hojas["EstaQ sin gestion"] = [{"Usuario_EstaQ": x["usuario"], **donde(x), "Nombre_SalesForce": x["nombre_sf"],
                                       "Activo_SalesForce": "SI" if x["activo_sf"] else "NO",
                                       "Ultima_Gestion_Anio": x["ultima_gestion"] or "ninguna", **tiempos(x)}
                                      for x in e.get("sin_gestion", [])]
        hojas["EstaQ op. excluidos"] = [{"Usuario_EstaQ": x["usuario"], **donde(x), "Nombre_SalesForce": x["nombre_sf"],
                                         "Gestiones_Excluidas": x["gestiones_excluidas"],
                                         "Llamadas_Excluidas": x["llamadas_excluidas"],
                                         "Operadores": ", ".join(x["operadores"]), **tiempos(x)}
                                        for x in e.get("con_excluidos", [])]
    return hojas
