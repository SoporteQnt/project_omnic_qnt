"""
dashboard_email.py — Dashboard de email para decisiones de negocio.

Lee Mensajeria.Email_Envios_Temporal (la arma email_tabla_bigquery.py): una fila
por envío (aplicativo × campaña × correo) con su entrega, rebote, aperturas,
clics, bajas y quejas, más las respuestas del Excel consolidado de deudores.
Los datos del cliente (operación, segmento, ciudad, acuerdo de pago, último
contacto) salen de Campanas.Campanas_intradia (foto ACTUAL, como el dashboard
del marcador).

Reglas (todas sobre datos reales, nada estimado salvo la proyección):
  - Respuesta: cada persona que respondió se cuenta UNA vez, en el último envío
    que recibió antes de su primera respuesta (el Excel pega la respuesta a todos
    los envíos del mes de esa persona). Si no recibió ningún envío antes de
    responder, no entra en las tasas (se informa aparte).
  - Clasificación de la respuesta = Ultimo_Estado del Excel (CLASES). Positiva =
    quiere acuerdo de pago + consulta comercial (decidido con el negocio el
    2026-10-15).
  - Fechas: el periodo se filtra por fecha de envío y acuerdos, pagos y seguimiento se
    miden desde la fecha de ENTREGA del correo al que se atribuye la respuesta (la de envío
    si rebotó); la fecha de respuesta solo decide a qué envío pertenece la respuesta
    (decidido con el negocio el 2026-10-16: no mezclar fechas de respuesta).
  - Oportunidad = respuesta con un acuerdo de pago registrado desde la entrega del correo
    (Fecha_Acuerdo_de_Pago__c_1 del intradía; el 2026-10-15 coincidió con
    SalesForce.Acuerdo_Pago__c).
  - Horas de envío tal como las entrega la plataforma (sin convertir a hora Colombia).
  - Pago = pago en SalesForce.Registro_Pago__c (sin anulados) desde la entrega del
    correo. En el embudo solo cuenta el pago de una respuesta positiva con
    acuerdo nuevo; los pagos de acuerdos anteriores al correo se muestran aparte
    (todo pago en Salesforce cuelga de un acuerdo: puede ser la cuota de uno viejo).
  - Seguimiento de un lead = contacto con el cliente (Fecha_Ultimo_contacto del
    intradía) desde la entrega del correo.
  - Tasas: respuesta, positiva, apertura, clic y bajas sobre ENTREGADOS; rebotes
    sobre ENVIADOS. El periodo se toma por la fecha de envío.
  - Semáforo: cada tasa se compara con su promedio en toda la tabla (todos los
    meses cargados), no con referencias externas.

No hay en los datos: asunto del correo, tiempo de respuesta del equipo, sector,
cargo ni tamaño de empresa (los clientes son personas). La pantalla lo dice.

Sin Flask ni base local: el cliente de BigQuery llega como parámetro; las
funciones de análisis no usan BigQuery (reciben filas) para poder probarlas.
"""

import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from google.cloud import bigquery

from dashboard_marcador import (_GRUPO_OPERACION_SQL, GRUPOS_OPERACION, SIN_OPERACION, leer_operacion,
                                normalizar_busqueda, _ejecutar, _pct, _num)

PROJECT_ID = "capable-arbor-209819"
TABLA_ENVIOS = f"{PROJECT_ID}.Mensajeria.Email_Envios_Temporal"
TABLA_INTRADIA = f"{PROJECT_ID}.Campanas.Campanas_intradia"
TABLA_PAGOS = f"{PROJECT_ID}.SalesForce.Registro_Pago__c"
SIN_CONTACTO = "NO ENCONTRADO EN BASE CAMPAÑAS"

# Ultimo_Estado del Excel → clase de negocio.
CLASES = {
    "Es la Persona - Quiere Acuerdo / Propuesta de Pago": "Quiere acuerdo de pago",
    "Es la Persona - Consulta Comercial General": "Pide información",
    "Es la Persona - Se Niega a Pagar (Renuente)": "Negativo a pagar",
    "No es la Persona / Correo de Tercero / Ilocalizado": "No es la persona",
    "Es la Persona - Enviado a Servicio al Cliente (SAC / PQR)": "Requiere gestión especial",
    "Es la Persona - Sit. Vulnerabilidad (Desempleo/Incapacidad)": "Requiere gestión especial",
}
CLASE_OTRA = "Otra respuesta"
CLASES_POSITIVAS = ["Quiere acuerdo de pago", "Pide información"]
ORDEN_CLASES = ["Quiere acuerdo de pago", "Pide información", "Negativo a pagar",
                "No es la persona", "Requiere gestión especial", CLASE_OTRA]

# Motivos de baja de la plataforma (report/campaign/unsubscribe, campo reason).
MOTIVOS_BAJA = {
    "OneClickUnsubscribe": "Baja con un clic (sin motivo)", "neverSignUp": "Dice que nunca se inscribió",
    "irrelevant": "El contenido no le interesa", "spam": "Lo considera spam", "tooOften": "Recibe demasiados correos",
    "alreadyUnsubscribed": "Ya se había dado de baja", "other": "Otro motivo",
}

# Palabras del nombre de la campaña que dicen qué tipo de mensaje es (el asunto
# no está en los datos). La primera que aparezca define la tipología.
TIPOLOGIAS = [
    ("EMBARGO", "Embargo"), ("AVISO FINAL", "Aviso final"), ("ALISTAMIENTO", "Alistamiento jurídico"),
    ("NOTIFICACI", "Notificación"), ("ETAPA", "Etapa / Black"), ("BLACK", "Etapa / Black"),
    ("CAIDOS", "Caídos"), ("CAÍDOS", "Caídos"), ("MESES MORAS", "Meses en mora"), ("VOLUNTAD", "Voluntad / indecisos"),
    ("RECAUDO", "Recaudo"), ("REC ", "Recaudo"), ("NO LOC", "No localizados"), ("JUD", "Jurídico"),
    ("MTO", "Mantenimiento"), ("COBRO", "Cobro"), ("LIC", "LIC"),
]
TIPOLOGIA_OTRA = "Otra"

# Volumen mínimo para sacar conclusiones (las respuestas son pocas: ~0,1 % de lo entregado).
MIN_ENTREGADOS_SEGMENTO = 1000
MIN_POSITIVAS_SEGMENTO = 5
FACTOR_NICHO = 2.0            # segmento con tasa positiva ≥ 2× el promedio
MIN_ENTREGADOS_CELDA = 2000   # mapa de calor día × hora
MIN_ENTREGADOS_CAMPANA = 2000
FACTOR_ESCALAR = 1.5          # campaña con tasa positiva ≥ 1,5× el promedio → escalar
FACTOR_REVISAR_REBOTE = 2.0   # rebote duro ≥ 2× el promedio → revisar la base
# Alertas contra el periodo anterior (variación relativa).
ALERTA_SUBE = 0.25
ALERTA_BAJA = 0.25
MIN_ENTREGADOS_ALERTA = 5000
# Semáforo contra el promedio histórico: dentro de ±15 % es "atención".
TOLERANCIA_SEMAFORO = 0.15
MAX_LEADS = 2000
MAX_VALORES_SEGMENTO = 30     # por dimensión, los de más envíos (más los nichos)

CACHE_SEGUNDOS = 300
_cache = {}


# ─── SQL ─────────────────────────────────────────────────────────────────

def _case_clase(columna):
    ramas = " ".join(f"WHEN {columna} = '{e}' THEN '{c}'" for e, c in CLASES.items())
    return f"CASE WHEN {columna} IS NULL THEN NULL {ramas} ELSE '{CLASE_OTRA}' END"


def _case_tipologia(columna):
    ramas = " ".join(f"WHEN STRPOS(UPPER({columna}), '{k}') > 0 THEN '{t}'" for k, t in TIPOLOGIAS)
    return f"CASE {ramas} ELSE '{TIPOLOGIA_OTRA}' END"


_GRUPO_I = _GRUPO_OPERACION_SQL.replace("Operado_Por__c", "i.Operado_Por__c")

# Hora de envío tal como la entrega la plataforma (decidido con el negocio el 2026-10-15: no se
# convierte a hora Colombia aunque algunas respuestas del Excel queden antes de su envío).
_ENVIO_T = "t.Fecha_Envio"

# Respuestas atribuidas (una por persona) y la base filtrada. Parámetros: desde,
# hasta, campana ('aplicativo:id'), buscar, op_grupos, op_operadores, op_sin.
_CTE = f"""
WITH intr AS (
  SELECT Contacto__c, Operado_Por__c, Ciudad, segmento_comercial, Genero__c, Edad__c, Entidad_principal,
         Fecha_Ultimo_contacto, Canal_Ult_Contacto, SAFE_CAST(Fecha_Acuerdo_de_Pago__c_1 AS DATE) AS fecha_acuerdo,
         NombreCompleto, Telefono_1
  FROM `{TABLA_INTRADIA}` WHERE Contacto__c IS NOT NULL
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c) = 1),
resp AS (
  SELECT Correo_Respuesta, MIN(Primer_Fecha_Respuesta) AS fecha_respuesta,
         MAX(IFNULL(Ultima_Fecha_Respuesta, Primer_Fecha_Respuesta)) AS ultima_respuesta, ANY_VALUE(Ultimo_Estado) AS estado,
         ANY_VALUE(Ultima_Subcategoria) AS subcategoria
  FROM `{TABLA_ENVIOS}` WHERE En_Consolidado = 'SI' AND Primer_Fecha_Respuesta IS NOT NULL
  GROUP BY Correo_Respuesta),
atrib AS (
  SELECT r.*, t.Aplicativo, t.Campaign_Id, t.Correo, t.Contacto__c,
         IFNULL(t.Fecha_Entrega, t.Fecha_Envio) AS fecha_entrega
  FROM resp r JOIN `{TABLA_ENVIOS}` t ON t.Correo_Respuesta = r.Correo_Respuesta AND {_ENVIO_T} <= r.fecha_respuesta
  QUALIFY ROW_NUMBER() OVER (PARTITION BY r.Correo_Respuesta ORDER BY t.Fecha_Envio DESC) = 1),
-- Pagos (Salesforce, última versión de cada registro, sin anulados) desde el día de la entrega del correo.
pag AS (
  SELECT * FROM (
    SELECT Contacto__c, SAFE_CAST(SUBSTR(Fecha_Pago__c, 1, 10) AS DATE) AS fecha, Valor_Pago__c AS valor, Estado__c
    FROM `{TABLA_PAGOS}` WHERE Contacto__c IN (SELECT Contacto__c FROM atrib)
    QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC) = 1)
  WHERE IFNULL(Estado__c, '') != 'ANULADO' AND valor > 0),
pagos_resp AS (
  SELECT a.Correo_Respuesta, COUNT(*) AS n_pagos, SUM(p.valor) AS valor_pagado, MIN(p.fecha) AS primer_pago
  FROM atrib a JOIN pag p ON p.Contacto__c = a.Contacto__c AND p.fecha >= DATE(a.fecha_entrega)
  GROUP BY a.Correo_Respuesta),
base AS (
  SELECT t.Aplicativo, t.Campaign_Id, t.Campana_Nombre, t.Correo, t.Contacto__c, {_ENVIO_T} AS Fecha_Envio,
    t.Fecha_Entrega IS NOT NULL AS entregado, t.Abrio, t.Hizo_Clic, t.Num_Clics,
    t.Estado_Envio = 'Rebote duro' AS rebote_duro, t.Estado_Envio = 'Rebote blando' AS rebote_blando,
    t.Se_Dio_De_Baja AS baja, t.Motivo_Baja, t.Queja_Spam AS queja, t.Correo_Valido = 'NO' AS invalido,
    IF(i.Contacto__c IS NULL, '{SIN_OPERACION}', {_GRUPO_I}) AS grupo, IFNULL(i.Operado_Por__c, '') AS operador,
    i.Ciudad, i.segmento_comercial, i.Genero__c, i.Edad__c,
    REGEXP_REPLACE(IFNULL(i.Entidad_principal, ''), r'[0-9]+(P[0-9]+)?$', '') AS entidad,
    i.NombreCompleto, i.Telefono_1, i.Fecha_Ultimo_contacto, i.Canal_Ult_Contacto, i.fecha_acuerdo,
    LOWER(REGEXP_EXTRACT(t.Correo, r'@([^@]+)$')) AS dominio,
    a.Correo_Respuesta IS NOT NULL AS respondio, a.Correo_Respuesta AS correo_respuesta, a.fecha_respuesta,
    a.ultima_respuesta, a.fecha_entrega,
    a.estado, a.subcategoria, {_case_clase('a.estado')} AS clase,
    {_case_clase('a.estado')} IN UNNEST(@positivas) AS positiva,
    a.Correo_Respuesta IS NOT NULL AND i.fecha_acuerdo >= DATE(a.fecha_entrega) AS acuerdo,
    -- pago = pagó desde la entrega del correo; pago_nuevo = además tiene un acuerdo nuevo (desde esa entrega).
    IFNULL(pr.n_pagos, 0) > 0 AS pago,
    IFNULL(pr.n_pagos, 0) > 0 AND i.fecha_acuerdo >= DATE(a.fecha_entrega) AS pago_nuevo,
    IFNULL(pr.valor_pagado, 0) AS valor_pagado, pr.primer_pago,
    {_case_tipologia('t.Campana_Nombre')} AS tipologia
  FROM `{TABLA_ENVIOS}` t
  LEFT JOIN atrib a ON a.Aplicativo = t.Aplicativo AND a.Campaign_Id = t.Campaign_Id AND a.Correo = t.Correo
  LEFT JOIN pagos_resp pr ON pr.Correo_Respuesta = a.Correo_Respuesta
  LEFT JOIN intr i ON i.Contacto__c = t.Contacto__c
  WHERE DATE({_ENVIO_T}) BETWEEN @desde AND @hasta
    AND (@campana = '' OR CONCAT(t.Aplicativo, ':', CAST(t.Campaign_Id AS STRING)) = @campana)
    AND (@buscar = '' OR STRPOS(CAST(t.Campaign_Id AS STRING), @buscar) > 0
         OR STRPOS(REGEXP_REPLACE(NORMALIZE(LOWER(REGEXP_REPLACE(IFNULL(t.Campana_Nombre, ''), r'\\s+', ' ')), NFD),
                                  r'\\pM', ''), @buscar) > 0)
    AND ((IFNULL(ARRAY_LENGTH(@op_grupos), 0) = 0 AND IFNULL(ARRAY_LENGTH(@op_operadores), 0) = 0 AND NOT @op_sin)
         OR (@op_sin AND i.Contacto__c IS NULL)
         OR i.Operado_Por__c IN UNNEST(@op_operadores)
         OR (i.Contacto__c IS NOT NULL AND {_GRUPO_I} IN UNNEST(@op_grupos)))
)"""

_METRICAS = """
  COUNT(*) AS envios, COUNT(DISTINCT Correo) AS personas, COUNTIF(entregado) AS entregados,
  COUNTIF(Abrio) AS abiertos, COUNTIF(Hizo_Clic) AS con_clic, SUM(Num_Clics) AS clics,
  COUNTIF(respondio) AS respuestas, COUNTIF(positiva) AS positivas, COUNTIF(positiva AND acuerdo) AS acuerdos,
  COUNTIF(positiva AND pago_nuevo) AS pagos, SUM(IF(positiva AND pago_nuevo, valor_pagado, 0)) AS valor_pagado,
  COUNTIF(respondio AND pago AND NOT acuerdo) AS pagos_acuerdo_anterior,
  SUM(IF(respondio AND pago AND NOT acuerdo, valor_pagado, 0)) AS valor_acuerdo_anterior,
  COUNTIF(rebote_duro) AS rebote_duro, COUNTIF(rebote_blando) AS rebote_blando,
  COUNTIF(baja) AS bajas, COUNTIF(queja) AS quejas, COUNTIF(invalido) AS invalidos"""

CONSULTAS = {
    "totales": f"""{_CTE}
      SELECT {_METRICAS}, COUNT(DISTINCT CONCAT(Aplicativo, ':', CAST(Campaign_Id AS STRING))) AS campanas,
        CAST(MIN(Fecha_Envio) AS STRING) AS primer_envio, CAST(MAX(Fecha_Envio) AS STRING) AS ultimo_envio
      FROM base""",
    "campanas": f"""{_CTE}
      SELECT CONCAT(Aplicativo, ':', CAST(Campaign_Id AS STRING)) AS clave, Aplicativo AS aplicativo,
        Campaign_Id AS campaign_id, ANY_VALUE(Campana_Nombre) AS nombre, ANY_VALUE(tipologia) AS tipologia,
        CAST(MIN(Fecha_Envio) AS STRING) AS fecha, {_METRICAS}
      FROM base GROUP BY Aplicativo, Campaign_Id""",
    "dias": f"""{_CTE}
      SELECT CAST(DATE(Fecha_Envio) AS STRING) AS dia, {_METRICAS},
        COUNTIF(clase = 'Quiere acuerdo de pago') AS c_acuerdo, COUNTIF(clase = 'Pide información') AS c_info,
        COUNTIF(clase = 'Negativo a pagar') AS c_renuente, COUNTIF(clase = 'No es la persona') AS c_no_persona,
        COUNTIF(clase = 'Requiere gestión especial') AS c_especial
      FROM base GROUP BY dia ORDER BY dia""",
    "clasificacion": f"""{_CTE}
      SELECT clase, IFNULL(subcategoria, '(sin subcategoría)') AS subcategoria, COUNT(*) AS n, COUNTIF(acuerdo) AS acuerdos
      FROM base WHERE respondio GROUP BY clase, subcategoria""",
    "calor": f"""{_CTE}
      SELECT EXTRACT(DAYOFWEEK FROM Fecha_Envio) AS dia, EXTRACT(HOUR FROM Fecha_Envio) AS hora,
        COUNTIF(entregado) AS entregados, COUNTIF(Abrio) AS abiertos, COUNTIF(respondio) AS respuestas,
        COUNTIF(positiva) AS positivas
      FROM base GROUP BY dia, hora""",
    "segmentos": f"""{_CTE}
      SELECT d.dimension, d.valor, {_METRICAS}
      FROM base, UNNEST([
        STRUCT('Grupo de operación' AS dimension, grupo AS valor),
        STRUCT('Operador', IF(operador = '', '(sin operación)', operador)),
        STRUCT('Segmento comercial', IFNULL(CAST(CAST(segmento_comercial AS INT64) AS STRING), '(sin dato)')),
        STRUCT('Entidad', IF(entidad = '', '(sin dato)', entidad)),
        STRUCT('Ciudad', IFNULL(INITCAP(Ciudad), '(sin dato)')),
        STRUCT('Género', IFNULL(Genero__c, '(sin dato)')),
        STRUCT('Edad', CASE WHEN Edad__c IS NULL THEN '(sin dato)' WHEN Edad__c < 30 THEN 'Menos de 30'
                            WHEN Edad__c < 40 THEN '30 a 39' WHEN Edad__c < 50 THEN '40 a 49'
                            WHEN Edad__c < 60 THEN '50 a 59' ELSE '60 o más' END),
        STRUCT('Dominio del correo', IFNULL(dominio, '(sin dato)')),
        STRUCT('Tipología de mensaje', tipologia),
        STRUCT('Aplicativo', Aplicativo)]) AS d
      GROUP BY d.dimension, d.valor""",
    "tiempos": f"""{_CTE}
      SELECT DATETIME_DIFF(fecha_respuesta, Fecha_Envio, MINUTE) AS minutos, positiva FROM base WHERE respondio""",
    "bajas": f"""{_CTE}
      SELECT IFNULL(Motivo_Baja, '(sin motivo)') AS motivo, COUNT(*) AS n FROM base WHERE baja GROUP BY motivo""",
    "leads": f"""{_CTE}
      SELECT correo_respuesta, Correo AS correo_envio, Contacto__c, NombreCompleto AS nombre, Telefono_1 AS telefono,
        operador, grupo, Campana_Nombre AS campana, Aplicativo AS aplicativo, Campaign_Id AS campaign_id,
        CAST(Fecha_Envio AS STRING) AS fecha_envio, CAST(fecha_respuesta AS STRING) AS fecha_respuesta,
        CAST(ultima_respuesta AS STRING) AS ultima_respuesta, CAST(fecha_entrega AS STRING) AS fecha_entrega,
        clase, estado, subcategoria, positiva, CAST(fecha_acuerdo AS STRING) AS fecha_acuerdo,
        CAST(primer_pago AS STRING) AS primer_pago, valor_pagado,
        FORMAT_TIMESTAMP('%Y-%m-%d %H:%M', Fecha_Ultimo_contacto, 'America/Bogota') AS ultimo_contacto,
        Canal_Ult_Contacto AS canal_ultimo_contacto,
        -- Todo desde la entrega del correo (decidido con el negocio el 2026-10-16).
        CASE WHEN pago_nuevo THEN 'Con acuerdo y pago'
             WHEN acuerdo THEN 'Con acuerdo de pago'
             WHEN pago THEN 'Pagó un acuerdo anterior'
             WHEN Fecha_Ultimo_contacto >= TIMESTAMP(fecha_entrega, 'America/Bogota') THEN 'Contactado después'
             ELSE 'Sin seguimiento' END AS seguimiento,
        DATE_DIFF(CURRENT_DATE('America/Bogota'), DATE(fecha_respuesta), DAY) AS dias_desde_respuesta
      FROM base WHERE respondio ORDER BY fecha_respuesta DESC""",
    "operaciones": f"""{_CTE}
      SELECT grupo, operador, COUNT(*) AS envios FROM base GROUP BY grupo, operador""",
    "lista_campanas": f"""{_CTE}
      SELECT CONCAT(Aplicativo, ':', CAST(Campaign_Id AS STRING)) AS clave, Aplicativo AS aplicativo,
        Campaign_Id AS campaign_id, ANY_VALUE(Campana_Nombre) AS nombre, CAST(MIN(Fecha_Envio) AS STRING) AS fecha,
        COUNT(*) AS envios
      FROM base GROUP BY Aplicativo, Campaign_Id ORDER BY fecha DESC""",
}

# Sin filtros: frescura de los datos y promedio histórico del semáforo.
_SQL_FRESCURA = f"""
  SELECT CAST(MAX(Fecha_Envio) AS STRING) AS ultimo_envio, CAST(MIN(Fecha_Envio) AS STRING) AS primer_envio,
    CAST(MAX(Fecha_Carga) AS STRING) AS carga, CAST(MAX(Ultima_Fecha_Respuesta) AS STRING) AS ultima_respuesta
  FROM `{TABLA_ENVIOS}`"""


def _params(desde, hasta, campana="", buscar="", op_grupos=(), op_operadores=(), op_sin=False):
    return [
        bigquery.ScalarQueryParameter("desde", "DATE", desde),
        bigquery.ScalarQueryParameter("hasta", "DATE", hasta),
        bigquery.ScalarQueryParameter("campana", "STRING", campana),
        bigquery.ScalarQueryParameter("buscar", "STRING", buscar),
        bigquery.ArrayQueryParameter("op_grupos", "STRING", list(op_grupos)),
        bigquery.ArrayQueryParameter("op_operadores", "STRING", list(op_operadores)),
        bigquery.ScalarQueryParameter("op_sin", "BOOL", op_sin),
        bigquery.ArrayQueryParameter("positivas", "STRING", CLASES_POSITIVAS),
    ]


# ─── Análisis (sin BigQuery) ─────────────────────────────────────────────

def con_tasas(f) -> dict:
    """Agrega las tasas a una fila de métricas. Rebotes sobre enviados; lo demás sobre entregados."""
    f = dict(f)
    for k in ("envios", "personas", "entregados", "abiertos", "con_clic", "clics", "respuestas", "positivas",
              "acuerdos", "pagos", "valor_pagado", "pagos_acuerdo_anterior", "valor_acuerdo_anterior",
              "rebote_duro", "rebote_blando", "bajas", "quejas", "invalidos"):
        f[k] = int(f.get(k) or 0)
    e = f["entregados"]
    f.update(
        tasa_entrega=_pct(e, f["envios"]), tasa_apertura=_pct(f["abiertos"], e), tasa_clic=_pct(f["con_clic"], e),
        tasa_respuesta=_pct3(f["respuestas"], e), tasa_positiva=_pct3(f["positivas"], e),
        positivas_de_respuestas=_pct(f["positivas"], f["respuestas"]), tasa_acuerdo=_pct(f["acuerdos"], f["positivas"]),
        tasa_pago=_pct(f["pagos"], f["acuerdos"]),
        tasa_rebote_duro=_pct(f["rebote_duro"], f["envios"]), tasa_rebote_blando=_pct(f["rebote_blando"], f["envios"]),
        tasa_baja=_pct3(f["bajas"], e), tasa_queja=_pct3(f["quejas"], e), tasa_invalidos=_pct(f["invalidos"], f["envios"]),
    )
    return f


def _tp(valor) -> str:
    """Tasa para textos: coma decimal, sin ceros de más (0,044 %)."""
    return f"{valor:g}".replace(".", ",") + " %"


def _veces(a, b) -> str:
    return f"{a / b:.1f}".replace(".", ",") + " veces" if b else "—"


def _x(a, b) -> str:
    """Veces en corto para cifras destacadas (1,9×)."""
    return f"{a / b:.1f}".replace(".", ",") + "×" if b else "—"


def _cambio(relativa) -> str:
    return f"{'+' if relativa > 0 else '−'}{_tp(abs(relativa))}"


def _pct3(parte, total):
    """Porcentaje con 3 decimales: las respuestas y bajas son fracciones pequeñas de lo entregado."""
    return round(100.0 * parte / total, 3) if total else 0.0


TASAS = {  # tasa → (nombre, mayor es mejor)
    "tasa_entrega": ("Entrega", True), "tasa_apertura": ("Apertura", True), "tasa_clic": ("Clic", True),
    "tasa_respuesta": ("Respuesta", True), "tasa_positiva": ("Respuesta positiva", True),
    "tasa_acuerdo": ("Acuerdo de pago (de las positivas)", True), "tasa_pago": ("Pago (de los acuerdos)", True),
    "tasa_rebote_duro": ("Rebote duro", False), "tasa_baja": ("Bajas", False), "tasa_queja": ("Quejas de spam", False),
}


def periodo_anterior(desde: date, hasta: date) -> tuple:
    """(desde, hasta, nombre) del periodo con el que se compara. Un mes que empieza el día 1 se compara
    con los mismos días del mes anterior (o el mes completo si el filtro es el mes completo)."""
    from calendar import monthrange
    from dateutil.relativedelta import relativedelta
    dias = (hasta - desde).days + 1
    if dias == 1:
        return desde - timedelta(days=1), desde - timedelta(days=1), "día anterior"
    if desde.day == 1 and (desde.year, desde.month) == (hasta.year, hasta.month):
        inicio = desde - relativedelta(months=1)
        fin_mes = date(inicio.year, inicio.month, monthrange(inicio.year, inicio.month)[1])
        mes_completo = hasta.day == monthrange(hasta.year, hasta.month)[1]
        return inicio, fin_mes if mes_completo else min(hasta - relativedelta(months=1), fin_mes), "mes anterior"
    if (desde.month, desde.day) == (1, 1) and desde.year == hasta.year:
        return desde - relativedelta(years=1), hasta - relativedelta(years=1), "año anterior"
    if dias == 7:
        return desde - timedelta(days=7), desde - timedelta(days=1), "semana anterior"
    return desde - timedelta(days=dias), desde - timedelta(days=1), "periodo anterior"


def variaciones(actual, previo) -> dict:
    """Variación de cada total y tasa contra el periodo anterior (None si no hay datos antes)."""
    if not previo or not previo.get("envios"):
        return {}
    salida = {}
    for k in ("envios", "entregados", "abiertos", "respuestas", "positivas", "acuerdos", "pagos", "valor_pagado",
              "bajas") + tuple(TASAS):
        a, p = actual.get(k) or 0, previo.get(k) or 0
        salida[k] = {"previo": p, "diferencia": round(a - p, 3),
                     "relativa": round(100.0 * (a - p) / p, 1) if p else None}
    return salida


def semaforos(actual, historico) -> dict:
    """bueno / atencion / critico de cada tasa frente a su promedio en toda la tabla."""
    salida = {}
    for k, (nombre, mejor_mayor) in TASAS.items():
        a, h = actual.get(k) or 0, historico.get(k) or 0
        if not h or not actual.get("entregados"):
            salida[k] = {"nivel": "sin_dato", "motivo": "Sin datos para comparar."}
            continue
        rel = (a - h) / h if mejor_mayor else (h - a) / h
        nivel = "bueno" if rel >= TOLERANCIA_SEMAFORO else "critico" if rel <= -TOLERANCIA_SEMAFORO else "atencion"
        salida[k] = {"nivel": nivel, "promedio": h,
                     "motivo": f"{nombre}: {_tp(a)} frente a {_tp(h)} de promedio en todos los meses cargados."}
    return salida


def frase_principal(actual, var, campanas, nombre_previo="periodo anterior") -> dict:
    """Frase automática: cómo se movió la respuesta positiva y qué campaña la explica."""
    top = max(campanas, key=lambda c: (c["positivas"], c["tasa_positiva"]), default=None)
    camp = (f" Campaña con más positivas: {top['nombre']} ({_num(top['positivas'])})."
            if top and top["positivas"] else "")
    v = var.get("tasa_positiva")
    if not actual.get("entregados"):
        return {"nivel": "sin_dato", "texto": "No hay envíos en el periodo."}
    if not v:
        return {"nivel": "sin_dato", "texto": f"Respuesta positiva: {_tp(actual['tasa_positiva'])} "
                f"({_num(actual['positivas'])} personas).{camp}"}
    if v["relativa"] is None:
        return {"nivel": "bueno" if actual["positivas"] else "sin_dato",
                "texto": f"{_num(actual['positivas'])} respuestas positivas; el {nombre_previo} no tuvo ninguna.{camp}"}
    sube = v["relativa"] >= 0
    nivel = "bueno" if v["relativa"] >= 10 else "critico" if v["relativa"] <= -10 else "atencion"
    return {"nivel": nivel, "texto": f"{'Subió' if sube else 'Bajó'} la respuesta positiva: {_tp(v['previo'])} → "
            f"{_tp(actual['tasa_positiva'])} ({'+' if sube else '−'}{_tp(abs(v['relativa']))} vs. {nombre_previo}).{camp}",
            # Partes sueltas para la ventana de recomendaciones (antes → ahora).
            "titulo": f"{'Subió' if sube else 'Bajó'} la respuesta positiva", "sube": sube,
            "antes": _tp(v["previo"]), "ahora": _tp(actual["tasa_positiva"]),
            "cambio": f"{_cambio(v['relativa'])} vs. {nombre_previo}",
            "campana": {"nombre": top["nombre"], "positivas": top["positivas"]} if top and top["positivas"] else None}


def embudo(t) -> dict:
    """Enviado → entregado → abierto → respondido → positiva → acuerdo → pago, con la mayor pérdida."""
    pasos = [("Enviados", t["envios"]), ("Entregados", t["entregados"]), ("Abiertos", t["abiertos"]),
             ("Respondieron", t["respuestas"]), ("Respuesta positiva", t["positivas"]), ("Acuerdo de pago", t["acuerdos"]),
             ("Pago", t["pagos"])]
    salida, peor = [], None
    for i, (nombre, n) in enumerate(pasos):
        previo = pasos[i - 1][1] if i else None
        paso = {"paso": nombre, "n": n, "pct_inicio": _pct3(n, t["envios"]),
                "pct_paso": _pct(n, previo) if previo is not None else 100.0}
        # Abrir no es requisito para responder (el píxel de apertura se bloquea a veces):
        # la pérdida de "Respondieron" se mide contra entregados.
        if nombre == "Respondieron":
            paso["pct_paso"] = _pct3(n, t["entregados"])
            paso["nota"] = "Sobre entregados: se puede responder sin que la apertura quede registrada."
        if previo:
            base_paso = t["entregados"] if nombre == "Respondieron" else previo
            perdida = base_paso - n
            paso["perdidos"] = perdida
            if peor is None or (perdida / base_paso if base_paso else 0) > peor[1]:
                peor = (nombre, perdida / base_paso if base_paso else 0, perdida)
        salida.append(paso)
    return {"pasos": salida, "mayor_perdida": {"paso": peor[0], "pct": round(100 * peor[1], 1), "n": peor[2]} if peor else None}


def clasificacion(filas, t) -> dict:
    """Respuestas por clase (con subcategorías) más rebotes y bajas, con su base."""
    clases = {}
    for f in filas:
        c = clases.setdefault(f["clase"], {"clase": f["clase"], "n": 0, "acuerdos": 0, "subcategorias": []})
        c["n"] += f["n"]
        c["acuerdos"] += f["acuerdos"]
        c["subcategorias"].append({"subcategoria": f["subcategoria"], "n": f["n"]})
    lista = []
    for nombre in ORDEN_CLASES:
        if nombre in clases:
            c = clases[nombre]
            c["subcategorias"].sort(key=lambda s: -s["n"])
            c.update(positiva=nombre in CLASES_POSITIVAS, pct_respuestas=_pct(c["n"], t["respuestas"]),
                     pct_entregados=_pct3(c["n"], t["entregados"]), tasa_acuerdo=_pct(c["acuerdos"], c["n"]))
            lista.append(c)
    return {"respuestas": lista,
            "otros": [{"clase": "Rebote (duro + blando)", "n": t["rebote_duro"] + t["rebote_blando"],
                       "base": "enviados", "pct": _pct(t["rebote_duro"] + t["rebote_blando"], t["envios"])},
                      {"clase": "Se dio de baja", "n": t["bajas"], "base": "entregados", "pct": _pct3(t["bajas"], t["entregados"])},
                      {"clase": "Queja de spam", "n": t["quejas"], "base": "entregados", "pct": _pct3(t["quejas"], t["entregados"])}]}


def tiempos_respuesta(filas) -> dict:
    """Cuánto tarda el cliente en responder (desde el envío atribuido)."""
    validas = [f for f in filas if f.get("minutos") is not None and f["minutos"] >= 0]
    minutos = sorted(int(f["minutos"]) for f in validas)
    min_positivas = [int(f["minutos"]) for f in validas if f.get("positiva")]
    if not minutos:
        return {"n": 0}

    def cuantil(q):
        return minutos[min(len(minutos) - 1, int(q * len(minutos)))]
    tramos = [("Menos de 1 hora", 0, 60), ("1 a 6 horas", 60, 360), ("6 a 24 horas", 360, 1440),
              ("1 a 3 días", 1440, 4320), ("3 a 7 días", 4320, 10080), ("Más de 7 días", 10080, None)]
    dentro = lambda lista, a, b: sum(1 for m in lista if m >= a and (b is None or m < b))
    dist = [{"tramo": n, "n": dentro(minutos, a, b), "positivas": dentro(min_positivas, a, b)} for n, a, b in tramos]
    for d in dist:
        d["pct"] = _pct(d["n"], len(minutos))
    return {"n": len(minutos), "mediana_min": cuantil(0.5), "p25_min": cuantil(0.25), "p75_min": cuantil(0.75),
            "tramos": dist, "primeras_24h": _pct(sum(1 for m in minutos if m < 1440), len(minutos))}


def segmentos(filas, t) -> dict:
    """Tasa positiva por dimensión; marca nichos (≥ FACTOR_NICHO × promedio con volumen suficiente)."""
    promedio = t["tasa_positiva"]
    por_dim = {}
    for f in filas:
        f = con_tasas(f)
        f["confiable"] = f["entregados"] >= MIN_ENTREGADOS_SEGMENTO and f["positivas"] >= MIN_POSITIVAS_SEGMENTO
        f["indice"] = round(f["tasa_positiva"] / promedio, 2) if promedio else None
        f["nicho"] = bool(f["confiable"] and promedio and f["tasa_positiva"] >= FACTOR_NICHO * promedio)
        por_dim.setdefault(f["dimension"], []).append(f)
    nichos = sorted([f for l in por_dim.values() for f in l if f["nicho"] and f["dimension"] != "Aplicativo"],
                    key=lambda x: -x["tasa_positiva"])
    for dim, lista in por_dim.items():
        lista.sort(key=lambda x: -x["envios"])
        recorte = lista[:MAX_VALORES_SEGMENTO] + [f for f in lista[MAX_VALORES_SEGMENTO:] if f["nicho"]]
        recorte.sort(key=lambda x: (x["confiable"], x["tasa_positiva"], x["entregados"]), reverse=True)
        por_dim[dim] = recorte
    return {"promedio": promedio, "dimensiones": por_dim, "nichos": nichos}


DIAS = {1: "Domingo", 2: "Lunes", 3: "Martes", 4: "Miércoles", 5: "Jueves", 6: "Viernes", 7: "Sábado"}


def mapa_calor(filas) -> dict:
    """Día de la semana × hora de envío; una celda sin volumen suficiente queda sin tasa."""
    celdas, mejor = [], None
    for f in filas:
        e = f["entregados"] or 0
        c = {"dia": f["dia"], "dia_txt": DIAS[f["dia"]], "hora": f["hora"], "entregados": e,
             "respuestas": f["respuestas"], "positivas": f["positivas"], "abiertos": f["abiertos"],
             "confiable": e >= MIN_ENTREGADOS_CELDA,
             "tasa_respuesta": _pct3(f["respuestas"], e), "tasa_positiva": _pct3(f["positivas"], e),
             "tasa_apertura": _pct(f["abiertos"], e)}
        celdas.append(c)
        if c["confiable"] and c["positivas"] and (mejor is None or c["tasa_positiva"] > mejor["tasa_positiva"]):
            mejor = c
    return {"celdas": celdas, "mejor": mejor, "min_entregados": MIN_ENTREGADOS_CELDA}


def analizar_campanas(filas, t) -> tuple:
    """Tasas por campaña, recomendación (Escalar / Mantener / Revisar) y resumen por tipología."""
    promedio_pos, promedio_reb = t["tasa_positiva"], t["tasa_rebote_duro"]
    campanas = []
    for f in filas:
        c = con_tasas(f)
        if c["entregados"] < MIN_ENTREGADOS_CAMPANA:
            reco = ("Mantener", f"Volumen bajo ({_num(c['entregados'])} entregados): sin conclusión todavía.")
        elif promedio_reb and c["tasa_rebote_duro"] >= FACTOR_REVISAR_REBOTE * promedio_reb:
            reco = ("Revisar", f"Rebote duro de {_tp(c['tasa_rebote_duro'])}, {_veces(c['tasa_rebote_duro'], promedio_reb)} "
                               f"el promedio: depurar la base antes de reenviar.")
        elif promedio_pos and c["tasa_positiva"] >= FACTOR_ESCALAR * promedio_pos and c["positivas"] >= MIN_POSITIVAS_SEGMENTO:
            reco = ("Escalar", f"Respuesta positiva de {_tp(c['tasa_positiva'])}, {_veces(c['tasa_positiva'], promedio_pos)} "
                               f"el promedio: repetir el mensaje con más base.")
        elif c["positivas"] == 0:
            reco = ("Revisar", "Ninguna respuesta positiva: cambiar el mensaje o la base.")
        else:
            reco = ("Mantener", "En línea con el promedio.")
        c["recomendacion"], c["motivo"] = reco
        campanas.append(c)
    campanas.sort(key=lambda c: c["fecha"] or "", reverse=True)

    tipos = {}
    for c in campanas:
        g = tipos.setdefault(c["tipologia"], {"tipologia": c["tipologia"], "campanas": 0})
        g["campanas"] += 1
        for k in ("envios", "entregados", "abiertos", "con_clic", "respuestas", "positivas", "acuerdos", "pagos",
                  "valor_pagado", "pagos_acuerdo_anterior", "valor_acuerdo_anterior",
                  "rebote_duro", "rebote_blando", "bajas", "quejas", "invalidos", "personas", "clics"):
            g[k] = g.get(k, 0) + c[k]
    tipologias = sorted((con_tasas(g) | {"tipologia": g["tipologia"], "campanas": g["campanas"]} for g in tipos.values()),
                        key=lambda g: -g["tasa_positiva"])
    for g in tipologias:
        g["confiable"] = g["entregados"] >= MIN_ENTREGADOS_SEGMENTO and g["positivas"] >= MIN_POSITIVAS_SEGMENTO
    return campanas, tipologias


def motivos_rechazo(clasif, bajas) -> dict:
    """Ranking de objeciones (subcategorías de respuestas no positivas) y motivos de baja."""
    objeciones = []
    for c in clasif["respuestas"]:
        if not c["positiva"]:
            objeciones += [{"clase": c["clase"], "motivo": s["subcategoria"], "n": s["n"]} for s in c["subcategorias"]]
    objeciones.sort(key=lambda x: -x["n"])
    total_obj = sum(o["n"] for o in objeciones)
    for o in objeciones:
        o["pct"] = _pct(o["n"], total_obj)
    total_bajas = sum(b["n"] for b in bajas)
    motivos = sorted(({"motivo": MOTIVOS_BAJA.get(b["motivo"], b["motivo"]), "codigo": b["motivo"], "n": b["n"],
                       "pct": _pct(b["n"], total_bajas)} for b in bajas), key=lambda x: -x["n"])
    return {"objeciones": objeciones, "bajas": motivos}


def salud_base(segs, t) -> dict:
    """Rebotes, bajas y correos inválidos por grupo, operador y dominio; marca los que doblan el promedio."""
    salida = {}
    for dim in ("Grupo de operación", "Operador", "Dominio del correo"):
        filas = [f for f in segs["dimensiones"].get(dim, []) if f["envios"] >= MIN_ENTREGADOS_SEGMENTO]
        for f in filas:
            f["alerta_rebote"] = bool(t["tasa_rebote_duro"] and f["tasa_rebote_duro"] >= FACTOR_REVISAR_REBOTE * t["tasa_rebote_duro"])
            f["alerta_baja"] = bool(t["tasa_baja"] and f["tasa_baja"] >= FACTOR_REVISAR_REBOTE * t["tasa_baja"])
        salida[dim] = sorted(filas, key=lambda f: -f["tasa_rebote_duro"])
    return salida


def leads_calientes(filas) -> dict:
    """Respuestas positivas y su seguimiento (acuerdo de pago o contacto posterior)."""
    positivos = [f for f in filas if f["positiva"]]
    cuenta = {}
    for f in positivos:
        cuenta[f["seguimiento"]] = cuenta.get(f["seguimiento"], 0) + 1
    sin = [f for f in positivos if f["seguimiento"] == "Sin seguimiento"]
    return {"total": len(positivos), "por_seguimiento": cuenta, "sin_seguimiento": len(sin),
            "lista": positivos[:MAX_LEADS], "respuestas": filas[:MAX_LEADS]}


def alertas(actual, previo, var, nombre_previo="periodo anterior") -> list:
    """Cambios fuertes contra el periodo anterior (solo con volumen suficiente en los dos)."""
    if not previo or (previo.get("entregados") or 0) < MIN_ENTREGADOS_ALERTA or actual["entregados"] < MIN_ENTREGADOS_ALERTA:
        return []
    salida = []
    reglas = [("tasa_rebote_duro", "Subieron los rebotes", True), ("tasa_baja", "Subieron las bajas", True),
              ("tasa_queja", "Subieron las quejas de spam", True), ("tasa_respuesta", "Bajaron las respuestas", False)]
    for k, texto, sube_es_malo in reglas:
        v = var.get(k)
        if not v or v["relativa"] is None:
            continue
        if (sube_es_malo and v["relativa"] >= 100 * ALERTA_SUBE) or (not sube_es_malo and v["relativa"] <= -100 * ALERTA_BAJA):
            salida.append({"nivel": "critico", "tasa": k,
                           "texto": f"{texto}: {_tp(v['previo'])} → {_tp(actual[k])} "
                                    f"({'+' if v['relativa'] > 0 else '−'}{_tp(abs(v['relativa']))} vs. {nombre_previo}).",
                           "titulo": texto, "sube": v["relativa"] > 0, "antes": _tp(v["previo"]), "ahora": _tp(actual[k]),
                           "cambio": f"{_cambio(v['relativa'])} vs. {nombre_previo}"})
    return salida


def recomendaciones(t, segs, calor, campanas, tipologias, leads, salud) -> list:
    """Acciones con reglas simples sobre los datos del filtro, la más accionable primero.
    `texto` es la frase completa; `titulo`, `dato`, `dato_lbl` y `detalle` son sus partes para la ventana."""
    salida = []
    if leads["sin_seguimiento"]:
        salida.append({"tipo": "Llamar positivos", "texto":
                       f"{_num(leads['sin_seguimiento'])} personas respondieron con interés y nadie las ha contactado: "
                       f"asignarlas hoy a un asesor.",
                       "titulo": "Llamar hoy a las personas interesadas", "dato": _num(leads["sin_seguimiento"]),
                       "dato_lbl": "sin contactar",
                       "detalle": "Respondieron con interés y nadie las ha contactado: asignarlas a un asesor."})
    escalar = [c for c in campanas if c["recomendacion"] == "Escalar"]
    if escalar:
        c = max(escalar, key=lambda x: x["tasa_positiva"])
        salida.append({"tipo": "Repetir campaña", "texto":
                       f"Repetir «{c['nombre']}»: tuvo {_veces(c['tasa_positiva'], t['tasa_positiva'])} más respuesta "
                       f"positiva que el promedio ({_num(c['positivas'])} positivas).",
                       "titulo": "Repetir esta campaña", "dato": _x(c["tasa_positiva"], t["tasa_positiva"]),
                       "dato_lbl": "respuesta positiva vs. el promedio",
                       "detalle": f"«{c['nombre']}» · {_num(c['positivas'])} positivas"})
    confiables = [g for g in tipologias if g["confiable"] and g["tipologia"] != TIPOLOGIA_OTRA]
    if confiables and t["tasa_positiva"] and confiables[0]["tasa_positiva"] > t["tasa_positiva"]:
        a = confiables[0]
        salida.append({"tipo": "Tipo de mensaje", "texto":
                       f"Los mensajes de «{a['tipologia']}» funcionan mejor ({_veces(a['tasa_positiva'], t['tasa_positiva'])} "
                       f"el promedio): usar más ese tipo de mensaje.",
                       "titulo": f"Usar más mensajes de «{a['tipologia']}»",
                       "dato": _x(a["tasa_positiva"], t["tasa_positiva"]), "dato_lbl": "respuesta positiva vs. el promedio",
                       "detalle": "Es el tipo de mensaje que mejor funciona."})
    if calor["mejor"]:
        m = calor["mejor"]
        salida.append({"tipo": "Mejor momento", "texto":
                       f"Enviar los {m['dia_txt'].lower()} a las {m['hora']:02d}:00: es la franja con más respuesta positiva.",
                       "titulo": f"Enviar los {m['dia_txt'].lower()} a las {m['hora']:02d}:00",
                       "dato": f"{m['hora']:02d}:00", "dato_lbl": m["dia_txt"].lower(),
                       "detalle": "Es la franja con más respuesta positiva."})
    nichos_para_envios = [n for n in segs["nichos"] if n["dimension"] != "Dominio del correo"]
    for n in nichos_para_envios[:2]:
        salida.append({"tipo": "Más envíos", "texto":
                       f"{n['dimension']} «{n['valor']}» responde {_veces(n['tasa_positiva'], segs['promedio'])} más que el "
                       f"promedio ({_num(n['positivas'])} positivas): enviarle más correos.",
                       "titulo": f"Enviar más correos a «{n['valor']}»",
                       "dato": _x(n["tasa_positiva"], segs["promedio"]), "dato_lbl": "respuesta vs. el promedio",
                       "detalle": f"{n['dimension']} · {_num(n['positivas'])} positivas"})
    rebote = [f for f in salud.get("Grupo de operación", []) if f["alerta_rebote"]]
    for f in rebote[:2]:
        salida.append({"tipo": "Limpiar base", "texto":
                       f"{f['valor']} rebota {_tp(f['tasa_rebote_duro'])} (el doble del promedio): limpiar sus correos "
                       f"antes del próximo envío.",
                       "titulo": f"Limpiar los correos de {f['valor']}", "dato": _tp(f["tasa_rebote_duro"]),
                       "dato_lbl": "de rebote (el doble del promedio)", "detalle": "Hacerlo antes del próximo envío."})
    return salida


def proyeccion(t, campanas) -> dict:
    """Tasas del periodo para estimar el próximo envío (la pantalla multiplica por la cantidad)."""
    tamanos = sorted(c["envios"] for c in campanas if c["envios"])
    return {"envios_sugeridos": tamanos[len(tamanos) // 2] if tamanos else 0,
            "tasa_entrega": t["tasa_entrega"], "tasa_respuesta": t["tasa_respuesta"],
            "tasa_positiva": t["tasa_positiva"], "tasa_acuerdo": t["tasa_acuerdo"], "tasa_pago": t["tasa_pago"],
            "pago_promedio": round(t["valor_pagado"] / t["pagos"]) if t["pagos"] else 0,
            "base": {"entregados": t["entregados"], "positivas": t["positivas"], "acuerdos": t["acuerdos"],
                     "pagos": t["pagos"]}}


def serie_diaria(filas) -> list:
    """Conteos por día de envío (sin tasas: la pantalla agrupa y calcula las tasas del grupo)."""
    campos = ("envios", "entregados", "abiertos", "respuestas", "positivas", "acuerdos", "pagos", "valor_pagado",
              "rebote_duro", "bajas", "c_acuerdo", "c_info", "c_renuente", "c_no_persona", "c_especial")
    return [{"dia": f["dia"], **{k: int(f.get(k) or 0) for k in campos}} for f in filas]


def validar(t, campanas, clasif, leads_info) -> list:
    """Cuadres internos: si algo no suma, se avisa en pantalla."""
    avisos = []
    if sum(c["envios"] for c in campanas) != t["envios"]:
        avisos.append("La suma de envíos por campaña no coincide con el total.")
    if sum(c["n"] for c in clasif["respuestas"]) != t["respuestas"]:
        avisos.append("La suma de respuestas por clasificación no coincide con el total de respuestas.")
    if leads_info["total"] != t["positivas"]:
        avisos.append("La lista de respuestas positivas no coincide con el total de positivas.")
    seg = leads_info["por_seguimiento"]
    if seg.get("Con acuerdo y pago", 0) + seg.get("Con acuerdo de pago", 0) != t["acuerdos"]:
        avisos.append("Los acuerdos de la lista de positivas no coinciden con el total de acuerdos.")
    if seg.get("Con acuerdo y pago", 0) != t["pagos"]:
        avisos.append("Los pagos de la lista de positivas no coinciden con el total de pagos.")
    if t["positivas"] > t["respuestas"] or t["respuestas"] > t["entregados"] + t["rebote_duro"] + t["rebote_blando"]:
        avisos.append("Las respuestas superan a lo enviado: revisar la atribución.")
    return avisos


# ─── Entrada principal ───────────────────────────────────────────────────

def _limpiar_filtros(campana, buscar, operacion):
    campana = str(campana or "").strip()
    campana = campana if re.fullmatch(r"(actual|anterior):\d{1,10}", campana) else ""
    return campana, normalizar_busqueda(buscar), leer_operacion(operacion)


def obtener_dashboard(client, desde: date, hasta: date, campana: str = "", buscar: str = "", operacion: str = "") -> dict:
    campana, buscar, (op_grupos, op_operadores, op_sin, operacion) = _limpiar_filtros(campana, buscar, operacion)
    clave = (desde.isoformat(), hasta.isoformat(), campana, buscar, operacion)
    guardado = _cache.get(clave)
    if guardado and time.time() - guardado[0] < CACHE_SEGUNDOS:
        return guardado[1]

    filtros = (campana, buscar, op_grupos, op_operadores, op_sin)
    params = _params(desde, hasta, *filtros)
    prev_desde, prev_hasta, prev_nombre = periodo_anterior(desde, hasta)
    params_prev = _params(prev_desde, prev_hasta, *filtros)
    params_hist = _params(date(2000, 1, 1), date(2100, 1, 1))
    params_listas = _params(desde, hasta)  # opciones de los filtros: sin campaña, búsqueda ni operación

    with ThreadPoolExecutor(max_workers=len(CONSULTAS) + 3) as pool:
        fut = {n: pool.submit(_ejecutar, client, sql, params)
               for n, sql in CONSULTAS.items() if n not in ("operaciones", "lista_campanas")}
        fut["previo"] = pool.submit(_ejecutar, client, CONSULTAS["totales"], params_prev)
        fut["historico"] = pool.submit(_ejecutar, client, CONSULTAS["totales"], params_hist)
        fut["frescura"] = pool.submit(_ejecutar, client, _SQL_FRESCURA, [])
        fut["operaciones"] = pool.submit(_ejecutar, client, CONSULTAS["operaciones"], params_listas)
        fut["lista_campanas"] = pool.submit(_ejecutar, client, CONSULTAS["lista_campanas"], params_listas)
        d = {n: f.result() for n, f in fut.items()}

    t = con_tasas(d["totales"][0])
    t.update(campanas=d["totales"][0]["campanas"] or 0, primer_envio=d["totales"][0]["primer_envio"],
             ultimo_envio=d["totales"][0]["ultimo_envio"])
    previo = con_tasas(d["previo"][0]) if d["previo"] and d["previo"][0]["envios"] else None
    historico = con_tasas(d["historico"][0])
    var = variaciones(t, previo)
    campanas, tipologias = analizar_campanas(d["campanas"], t)
    clasif = clasificacion(d["clasificacion"], t)
    segs = segmentos(d["segmentos"], t)
    calor = mapa_calor(d["calor"])
    leads = leads_calientes(d["leads"])
    salud = salud_base(segs, t)

    resultado = {
        "desde": desde.isoformat(), "hasta": hasta.isoformat(), "campana": campana, "buscar": buscar,
        "operacion": operacion,
        "periodo_anterior": {"desde": prev_desde.isoformat(), "hasta": prev_hasta.isoformat(), "nombre": prev_nombre},
        "frescura": d["frescura"][0] if d["frescura"] else {},
        "total": t, "previo": previo, "variacion": var, "historico": historico,
        "semaforos": semaforos(t, historico),
        "frase": frase_principal(t, var, campanas, prev_nombre),
        "embudo": embudo(t),
        "clasificacion": clasif,
        "dias": serie_diaria(d["dias"]),
        "tiempos": tiempos_respuesta(d["tiempos"]),
        "segmentos": segs,
        "calor": calor,
        "campanas": campanas,
        "tipologias": tipologias,
        "motivos": motivos_rechazo(clasif, d["bajas"]),
        "salud": salud,
        "leads": leads,
        "alertas": alertas(t, previo, var, prev_nombre),
        "recomendaciones": recomendaciones(t, segs, calor, campanas, tipologias, leads, salud),
        "proyeccion": proyeccion(t, campanas),
        "operaciones": d["operaciones"],
        "grupos_operacion": GRUPOS_OPERACION,
        "lista_campanas": d["lista_campanas"],
        "validacion": validar(t, campanas, clasif, leads),
        "reglas": {"clases_positivas": CLASES_POSITIVAS, "min_entregados_segmento": MIN_ENTREGADOS_SEGMENTO,
                   "min_positivas_segmento": MIN_POSITIVAS_SEGMENTO, "factor_nicho": FACTOR_NICHO,
                   "min_entregados_celda": MIN_ENTREGADOS_CELDA, "factor_escalar": FACTOR_ESCALAR,
                   "factor_revisar_rebote": FACTOR_REVISAR_REBOTE, "tolerancia_semaforo": TOLERANCIA_SEMAFORO},
        "generado": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    _cache[clave] = (time.time(), resultado)
    return resultado


def positivos(client, desde: date, hasta: date, buscar: str = "", operacion: str = "", campana: str = "") -> dict:
    """
    Pestaña Positivos de email: solo la consulta de respuestas (no todo el
    tablero), con las mismas reglas que el tablero y el Excel.
    """
    campana, buscar, (op_grupos, op_operadores, op_sin, operacion) = _limpiar_filtros(campana, buscar, operacion)
    with ThreadPoolExecutor(max_workers=3) as pool:
        f_leads = pool.submit(_ejecutar, client, CONSULTAS["leads"],
                              _params(desde, hasta, campana, buscar, op_grupos, op_operadores, op_sin))
        f_ops = pool.submit(_ejecutar, client, CONSULTAS["operaciones"],
                            _params(desde, hasta, "", "", op_grupos, op_operadores, op_sin))
        f_campanas = pool.submit(_ejecutar, client, CONSULTAS["lista_campanas"],
                                 _params(desde, hasta, "", "", op_grupos, op_operadores, op_sin))
        filas = f_leads.result()
        leads = leads_calientes(filas)
    return {"desde": desde.isoformat(), "hasta": hasta.isoformat(), "buscar": buscar, "operacion": operacion,
            "campana": campana, "leads": leads, "operaciones": f_ops.result(), "campanas": f_campanas.result(),
            "clases_positivas": CLASES_POSITIVAS, "max": MAX_LEADS, **positivos_por_grupo(filas)}


def positivos_por_grupo(filas) -> dict:
    """Conteos de las positivas por grupo de operación y campaña (sobre todas, no solo las que muestra la tabla),
    para las tarjetas y tortas de la pestaña Positivos (misma estructura que Marcador › Positivos)."""
    grupos = {g: {"grupo": g, "total": 0, "sin_seguimiento": 0, "acuerdo": 0, "campanas": {}}
              for g in GRUPOS_OPERACION + [SIN_OPERACION]}
    por_clase, ultima = {c: 0 for c in CLASES_POSITIVAS}, None
    for f in filas:
        if not f["positiva"]:
            continue
        g = grupos.setdefault(f["grupo"], {"grupo": f["grupo"], "total": 0, "sin_seguimiento": 0, "acuerdo": 0, "campanas": {}})
        g["total"] += 1
        g["sin_seguimiento"] += f["seguimiento"] == "Sin seguimiento"
        g["acuerdo"] += f["seguimiento"] in ("Con acuerdo de pago", "Con acuerdo y pago")
        nombre = f.get("campana") or "Campaña sin nombre"
        g["campanas"][nombre] = g["campanas"].get(nombre, 0) + 1
        por_clase[f["clase"]] = por_clase.get(f["clase"], 0) + 1
        if f.get("fecha_respuesta") and (ultima is None or str(f["fecha_respuesta"]) > ultima):
            ultima = str(f["fecha_respuesta"])
    salida = []
    for g in grupos.values():
        campanas = sorted(g.pop("campanas").items(), key=lambda x: -x[1])
        salida.append({**g, "por_campana": [{"campana": c, "total": n} for c, n in campanas]})
    return {"grupos": salida, "sin_operacion": SIN_OPERACION, "por_clase": por_clase,
            "ultima_respuesta": ultima[:16] if ultima else None}


def excel_positivos(client, desde: date, hasta: date, campana: str = "", buscar: str = "", operacion: str = "") -> tuple:
    """Excel (bytes, nombre) con las respuestas del filtro: Resumen, Positivas (leads) y Todas las respuestas."""
    import io
    import pandas as pd

    campana, buscar, (op_grupos, op_operadores, op_sin, operacion) = _limpiar_filtros(campana, buscar, operacion)
    filas = _ejecutar(client, CONSULTAS["leads"], _params(desde, hasta, campana, buscar, op_grupos, op_operadores, op_sin))
    columnas = {
        "correo_respuesta": "Correo que respondió", "correo_envio": "Correo al que se envió", "Contacto__c": "Contacto__c",
        "nombre": "Nombre", "telefono": "Teléfono 1", "operador": "Operador", "grupo": "Grupo de operación",
        "campana": "Campaña", "aplicativo": "Aplicativo", "campaign_id": "ID campaña", "fecha_envio": "Fecha envío",
        "fecha_entrega": "Fecha entrega", "fecha_respuesta": "Fecha primera respuesta",
        "ultima_respuesta": "Fecha última respuesta",
        "dias_desde_respuesta": "Días desde la respuesta",
        "clase": "Clasificación", "estado": "Estado (Excel)", "subcategoria": "Subcategoría",
        "seguimiento": "Seguimiento", "fecha_acuerdo": "Fecha acuerdo de pago",
        "primer_pago": "Primer pago desde la entrega", "valor_pagado": "Valor pagado desde la entrega",
        "ultimo_contacto": "Último contacto",
        "canal_ultimo_contacto": "Canal último contacto",
    }
    df = pd.DataFrame(filas, columns=list(columnas)).rename(columns=columnas)
    df["Grupo de operación"] = df["Grupo de operación"].replace(SIN_OPERACION, "Sin operación")
    positivas = df[df["Clasificación"].isin(CLASES_POSITIVAS)]
    resumen = pd.DataFrame(
        [("Desde", desde.isoformat()), ("Hasta", hasta.isoformat()), ("Operación", operacion or "Todas"),
         ("Campaña / búsqueda", campana or buscar or "—"), ("", ""),
         ("Respuestas (atribuidas a un envío del periodo)", len(df)), ("Respuestas positivas", len(positivas))]
        + [(f"  {k}", int(v)) for k, v in positivas["Seguimiento"].value_counts().items()]
        + [("", ""), ("Positiva", " + ".join(CLASES_POSITIVAS)),
           ("Seguimiento", "Todo desde la fecha de entrega del correo. Con acuerdo y pago: acuerdo nuevo y pago (Salesforce, sin anulados). "
                           "Con acuerdo de pago: acuerdo nuevo sin pago todavía. Pagó un acuerdo anterior: pagó una cuota de un "
                           "acuerdo de antes de responder. Contactado después: "
                           "contacto con el cliente después de la entrega. Acuerdos y contacto: Campanas_intradia (foto actual).")],
        columns=["Dato", "Valor"])
    bio = io.BytesIO()
    with pd.ExcelWriter(bio, engine="openpyxl") as writer:
        resumen.to_excel(writer, sheet_name="Resumen", index=False)
        positivas.sort_values(["Seguimiento", "Fecha primera respuesta"], ascending=[False, False]).to_excel(
            writer, sheet_name="Positivas", index=False)
        df.to_excel(writer, sheet_name="Todas las respuestas", index=False)
        for hoja in writer.sheets.values():
            hoja.freeze_panes = "A2"
            for col in hoja.columns:
                largo = max((len(str(c.value)) for c in col[:200] if c.value is not None), default=8)
                hoja.column_dimensions[col[0].column_letter].width = min(max(largo + 2, 10), 45)
    sufijo = f"_{campana.replace(':', '_')}" if campana else ""
    return bio.getvalue(), f"positivos_email_{desde.isoformat()}_a_{hasta.isoformat()}{sufijo}.xlsx"
