"""
retencion_contacto.py — Performance › Retención del contacto (bcrodriguez 29/11/2026: «un dashboard
que me permita ver métricas de meses del contacto… si un cliente es contacto, al siguiente mes
deberíamos tener el 100 % y no es así: al anterior mes un 80, al anterior un 70… los clientes del
mes pasado tenerlos todos este mes»; «una ventana que me muestre los clientes contactados, qué está
pasando, dónde están quedando y por qué no los puedo localizar… y descargarlos, tipificaciones,
todo lo que puedas sacar»).

Cohortes: los clientes contactados en un mes (origen) y qué pasó con ellos cada mes siguiente
(destino). Contacto = como el Diario: al menos una gestión «Cliente contactado» de Salesforce
(Gestion_Oportunidad__c, fecha Colombia) en el mes, cliente en el intradía de ese mes, operador
permitido y fuera de rebancarización.

Una fila por cliente del intradía × mes en Temporal.Omnic_Retencion_Contacto (partición mes; los
meses cerrados se guardan una vez con su Tablas_Mensuales.Campanas_intradia_AAAA_MM; el mes en
curso se rehace si tiene más de TTL_MES_ACTUAL). En la copia de prueba no se escribe: solo se lee.

Qué pasó con un cliente del origen en un mes destino (ESTADOS, excluyentes, en este orden):
  contactado    — volvió a tener contacto con el titular ese mes;
  salio         — ya no está en el intradía (salió de la cartera);
  excluido      — sigue, pero en un operador prohibido (paz y salvo, fallecido, insolvencia…) o en
                  rebancarización: no se gestiona;
  tercero       — se gestionó y lo mejor fue un contacto con tercero;
  no_contesta   — se gestionó (llamadas tipificadas) y nunca fue el titular;
  solo_marcado  — el marcador lo barrió (Num_Barridos_mes) pero ninguna llamada llegó a un asesor;
  sin_intento   — nadie lo intentó: ni gestiones ni barridos.
Retención = contactados ÷ los que siguen gestionables (sin salio ni excluido); también ÷ todos.
"""

import io
import threading
import time
from datetime import date, datetime, timedelta

import pandas as pd
import pytz
from google.cloud import bigquery

import contacto as ct

TZ = "America/Bogota"
TABLA_BASE = f"{ct.P}.Temporal.Omnic_Retencion_Contacto"
MESES_HISTORIA = 12          # cohortes que se muestran (más el mes en curso)
MAX_DESTINOS = 6             # meses siguientes en la matriz
TTL_MES_ACTUAL = 3600        # el mes en curso se rehace si su foto tiene más de 1 hora
MAX_DESCARGA = 200_000

ESTADOS = ("contactado", "salio", "excluido", "tercero", "no_contesta", "solo_marcado", "sin_intento")
NOMBRE_ESTADO = {"contactado": "Contactado de nuevo", "salio": "Salió de la cartera",
                 "excluido": "Operador no gestionable", "tercero": "Solo contacto con tercero",
                 "no_contesta": "Gestionado, no contesta el titular", "solo_marcado": "Marcado, nunca llegó al asesor",
                 "sin_intento": "Nadie lo intentó"}
GESTIONABLES = ("contactado", "tercero", "no_contesta", "solo_marcado", "sin_intento")

TRAMOS_SALDO = ((1_000_000, "< 1 M"), (3_000_000, "1–3 M"), (5_000_000, "3–5 M"), (10_000_000, "5–10 M"), (None, "> 10 M"))
TRAMOS_EDAD = ((30, "< 30"), (40, "30–39"), (50, "40–49"), (60, "50–59"), (None, "60 o más"))
TRAMOS_BARRIDOS = ((1, "0 barridos"), (3, "1–2"), (6, "3–5"), (11, "6–10"), (None, "11 o más"))
TRAMOS_GESTIONES = ((1, "0 gestiones"), (2, "1"), (4, "2–3"), (8, "4–7"), (None, "8 o más"))
TRAMOS_DIAS = ((1, "1 día"), (2, "2 días"), (4, "3–4 días"), (None, "5 o más días"))

# Por qué se puede partir el detalle de una celda (clave: (título, expresión SQL sobre o / d)).
DIMENSIONES = {
    "estado": ("Qué pasó", None),
    "grupo": ("Grupo", "COALESCE(d.grupo, o.grupo)"),
    "operador": ("Operador", "COALESCE(d.operador, o.operador)"),
    "tipificacion": ("Última tipificación del mes", "IFNULL(NULLIF(TRIM(d.ult_resultado), ''), 'Sin gestión')"),
    "detalle": ("Resultado detalle", "IFNULL(NULLIF(TRIM(d.ult_detalle), ''), 'Sin gestión')"),
    "canal": ("Canal de la última gestión", "IFNULL(NULLIF(TRIM(d.ult_canal), ''), 'Sin gestión')"),
    "barridos": ("Barridos del marcador", None),
    "gestiones": ("Gestiones en el mes", None),
    "dias_contacto": ("Días con contacto en el origen", None),
    "estado_inicio": ("Cómo empezó el mes", "IFNULL(NULLIF(TRIM(d.estado_inicio), ''), 'Sin dato')"),
    "saldo": ("Saldo capital", None),
    "edad": ("Edad", None),
    "entidad": ("Entidad principal", "IFNULL(NULLIF(TRIM(o.entidad), ''), 'Sin dato')"),
    "acuerdo": ("Acuerdo vigente", "IF(IFNULL(d.acuerdos_vigentes, o.acuerdos_vigentes) > 0, 'Con acuerdo vigente', 'Sin acuerdo vigente')"),
    "pago": ("Pagó en el mes", "IF(d.pago_mes, 'Pagó', 'No pagó')"),
    "acuerdo_mes": ("Hizo acuerdo en el mes", "IF(IFNULL(d.acuerdos_mes, 0) > 0, 'Hizo acuerdo', 'Sin acuerdo nuevo')"),
}


# ─── Reglas puras ───────────────────────────────────────────────────────────────────────────

def tabla() -> str:
    from modo_prueba import es_copia_prueba
    return TABLA_BASE + ("_Prueba" if es_copia_prueba() else "")


def mes_iso(m: str) -> date:
    return date(int(m[:4]), int(m[5:7]), 1)


def meses_ventana(hoy: date, n: int = MESES_HISTORIA) -> list:
    """Los n meses anteriores y el mes en curso, del más viejo al más nuevo ('AAAA-MM')."""
    actual = ct.mes_de(hoy)
    return [ct.mes_menos(actual, k) for k in range(n, -1, -1)]


def _tramo(col: str, tramos) -> str:
    casos = " ".join(f"WHEN {col} < {h} THEN '{t}'" for h, t in tramos if h is not None)
    return f"CASE WHEN {col} IS NULL THEN 'Sin dato' {casos} ELSE '{tramos[-1][1]}' END"


def sql_estado() -> str:
    """Estado del cliente del origen (o) en el destino (d, LEFT JOIN: NULL = no está)."""
    return """CASE
      WHEN d.cliente IS NULL THEN 'salio'
      WHEN d.contactado THEN 'contactado'
      WHEN NOT d.permitido THEN 'excluido'
      WHEN d.terceros > 0 THEN 'tercero'
      WHEN d.gestiones > 0 THEN 'no_contesta'
      WHEN IFNULL(d.barridos, 0) > 0 THEN 'solo_marcado'
      ELSE 'sin_intento' END"""


FALTAN = ("tercero", "no_contesta", "solo_marcado", "sin_intento")


def filtro_estado(estado: str):
    """(SQL, parámetros) para quedarse con un estado o con «faltan» (gestionables sin contacto)."""
    if not estado:
        return "", []
    if estado == "faltan":
        return f" AND {sql_estado()} IN ({', '.join(repr(x) for x in FALTAN)})", []
    if estado not in ESTADOS:
        raise ValueError("Estado inválido.")
    return f" AND {sql_estado()} = @estado", [bigquery.ScalarQueryParameter("estado", "STRING", estado)]


def expresion_dim(dim: str) -> str:
    if dim not in DIMENSIONES:
        raise ValueError(f"Dimensión inválida: {dim}")
    if dim == "estado":
        return sql_estado()
    if dim == "saldo":
        return _tramo("o.saldo", TRAMOS_SALDO)
    if dim == "edad":
        return _tramo("o.edad", TRAMOS_EDAD)
    if dim == "barridos":
        return f"IF(d.cliente IS NULL, 'No está en la cartera', {_tramo('IFNULL(d.barridos, 0)', TRAMOS_BARRIDOS)})"
    if dim == "gestiones":
        return f"IF(d.cliente IS NULL, 'No está en la cartera', {_tramo('IFNULL(d.gestiones, 0)', TRAMOS_GESTIONES)})"
    if dim == "dias_contacto":
        return _tramo("o.dias_contacto", TRAMOS_DIAS)
    return DIMENSIONES[dim][1]


def resumir_matriz(filas: list, meses: list, grupo: str = "") -> list:
    """[{origen, contactados, destinos: [{destino, k, estados{...}, retencion, retencion_total}]}]
    desde las filas (origen, destino, grupo, estado, n) de sql_matriz."""
    por = {}
    for r in filas:
        if grupo and r["grupo"] != grupo:
            continue
        o = por.setdefault(r["origen"], {})
        e = o.setdefault(r["destino"], {k: 0 for k in ESTADOS})
        e[r["estado"]] = e.get(r["estado"], 0) + int(r["n"] or 0)
    out = []
    for m in meses:
        if m not in por:
            continue
        destinos = []
        tot = None
        for k, dm in enumerate(sorted(por[m]), start=1):
            e = por[m][dm]
            n = sum(e.values())
            tot = tot or n
            gest = sum(e[x] for x in GESTIONABLES)
            destinos.append({"destino": dm, "k": k, "estados": e, "clientes": n, "gestionables": gest,
                             "retencion": round(100.0 * e["contactado"] / gest, 1) if gest else None,
                             "retencion_total": round(100.0 * e["contactado"] / n, 1) if n else None})
        out.append({"origen": m, "contactados": tot or 0, "destinos": destinos})
    return out


# ─── SQL ────────────────────────────────────────────────────────────────────────────────────

def sql_mes(mes: str, intradia: str, rebanca, hasta_excl: date, dia_intradia: date = None) -> str:
    """Una fila por cliente del intradía del mes con lo que pasó ese mes. dia_intradia (mes en
    curso): ese día también cuenta como contactado el cliente cuyo Fecha_Ultimo_contacto del
    intradía cae hoy (regla del Diario; el intradía guarda hora Colombia con etiqueta UTC)."""
    d0 = mes_iso(mes)
    hoy_intradia = (f"OR DATE(i.fuc) = DATE '{dia_intradia.isoformat()}'" if dia_intradia else "")
    return f"""
WITH i AS (
  SELECT Contacto__c AS cliente, ANY_VALUE(Operado_Por__c) AS operador,
         ANY_VALUE(SAFE_CAST(Saldo_Capital_cliente AS FLOAT64)) AS saldo,
         ANY_VALUE(SAFE_CAST(Entidad_principal AS STRING)) AS entidad,
         ANY_VALUE(SAFE_CAST(Edad__c AS FLOAT64)) AS edad,
         ANY_VALUE(SAFE_CAST(Genero__c AS STRING)) AS genero,
         ANY_VALUE(SAFE_CAST(Estado_Contacto_Inicio_Mes AS STRING)) AS estado_inicio,
         ANY_VALUE(SAFE_CAST(localizado_historico AS STRING)) AS localizado,
         ANY_VALUE(SAFE_CAST(Num_Barridos_mes AS INT64)) AS barridos,
         ANY_VALUE(SAFE_CAST(Acuerdos_vigentes AS INT64)) AS acuerdos_vigentes,
         ANY_VALUE(SAFE_CAST(Estado_Acuerdo_Pago_1 AS STRING)) AS estado_acuerdo,
         ANY_VALUE(Fecha_Ultimo_contacto) AS fuc,
         ANY_VALUE(SAFE_CAST(Productos_cliente AS INT64)) AS productos
  FROM {intradia} WHERE Contacto__c IS NOT NULL GROUP BY 1
),
rb AS ({ct._excluir(rebanca)}),
g AS (
  SELECT Contacto__c AS cliente, Fecha_Gestion__c AS ts, UPPER(TRIM(Estado_Contacto__c)) AS ec,
         Resultado_Principal__c AS rp, Resultado_Detalle__c AS rd, Canal__c AS canal, User_RBK__c AS u
  FROM `{ct.P}.SalesForce.Gestion_Oportunidad__c`
  WHERE {ct._rango_ts('Fecha_Gestion__c', d0, hasta_excl)} AND Contacto__c IS NOT NULL
),
ga AS (
  SELECT cliente, COUNT(*) AS gestiones,
         COUNTIF(ec IN ({ct._lista(ct.ESTADOS_CONTACTADO)})) AS contactos,
         COUNT(DISTINCT IF(ec IN ({ct._lista(ct.ESTADOS_CONTACTADO)}), DATE(ts, '{TZ}'), NULL)) AS dias_contacto,
         COUNTIF(ec = 'CONTACTO CON TERCERO') AS terceros,
         MAX(IF(ec IN ({ct._lista(ct.ESTADOS_CONTACTADO)}), DATE(ts, '{TZ}'), NULL)) AS ult_contacto,
         ARRAY_AGG(STRUCT(ts, ec, rp, rd, canal, u) ORDER BY ts DESC LIMIT 1)[OFFSET(0)] AS ult
  FROM g GROUP BY 1
),
-- pagos del mes: Registro_Pago__c (última versión de cada pago, sin anulados ni borrados); el
-- intradía no sirve (Recaudo_Mes_Actual viene vacío y Pago_mes_actual casi siempre NO).
pg AS (
  SELECT Contacto__c AS cliente, SUM(Valor_Pago__c) AS recaudo FROM (
    SELECT Contacto__c, SAFE_CAST(SUBSTR(Fecha_Pago__c, 1, 10) AS DATE) AS f, Valor_Pago__c, Estado__c, IsDeleted
    FROM `{ct.P}.SalesForce.Registro_Pago__c`
    QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC, SystemModstamp DESC) = 1)
  WHERE f >= DATE '{d0.isoformat()}' AND f < DATE '{hasta_excl.isoformat()}'
    AND IFNULL(Estado__c, '') != 'ANULADO' AND NOT IFNULL(IsDeleted, FALSE) AND Valor_Pago__c > 0
  GROUP BY 1
),
-- acuerdos hechos en el mes (última versión, sin anulados)
ac AS (
  SELECT Contacto__c AS cliente, COUNT(*) AS acuerdos_mes FROM `{ct.P}.Temporal.Omnic_Acuerdos_Ultima`
  WHERE DATE(Fecha_Acuerdo_de_Pago__c) >= DATE '{d0.isoformat()}' AND DATE(Fecha_Acuerdo_de_Pago__c) < DATE '{hasta_excl.isoformat()}'
    AND NOT STARTS_WITH(UPPER(IFNULL(Estado__c, '')), 'ANULADO') AND NOT IFNULL(IsDeleted, FALSE)
  GROUP BY 1
)
SELECT DATE '{d0.isoformat()}' AS mes, i.cliente, i.operador, {ct.sql_grupo('i.operador')} AS grupo,
       ({ct.sql_permitido('i.operador')} AND rb.Contacto__c IS NULL) AS permitido,
       ((IFNULL(ga.contactos, 0) > 0 {hoy_intradia}) AND {ct.sql_permitido('i.operador')} AND rb.Contacto__c IS NULL) AS contactado,
       i.saldo, i.entidad, i.edad, i.genero, i.estado_inicio, i.localizado, i.barridos, i.acuerdos_vigentes,
       i.estado_acuerdo, pg.recaudo, i.productos, pg.cliente IS NOT NULL AS pago_mes, IFNULL(ac.acuerdos_mes, 0) AS acuerdos_mes,
       IFNULL(ga.gestiones, 0) AS gestiones, IFNULL(ga.contactos, 0) AS contactos,
       IFNULL(ga.dias_contacto, 0) AS dias_contacto, IFNULL(ga.terceros, 0) AS terceros, ga.ult_contacto,
       DATE(ga.ult.ts, '{TZ}') AS ult_fecha, ga.ult.ec AS ult_estado, ga.ult.rp AS ult_resultado,
       ga.ult.rd AS ult_detalle, ga.ult.canal AS ult_canal, us.Name AS ult_agente,
       DATE(i.fuc) AS fecha_ultimo_contacto_hist,
       CURRENT_DATETIME('{TZ}') AS guardado, '{intradia.strip('`')}' AS fuente
FROM i
LEFT JOIN rb ON rb.Contacto__c = i.cliente
LEFT JOIN ga ON ga.cliente = i.cliente
LEFT JOIN pg ON pg.cliente = i.cliente
LEFT JOIN ac ON ac.cliente = i.cliente
-- User_RBK__c repite cada usuario (historial): un nombre por Id o las filas se multiplican
LEFT JOIN (SELECT Id, ANY_VALUE(Name) AS Name FROM `{ct.P}.SalesForce.User_RBK__c` GROUP BY Id) us ON us.Id = ga.ult.u"""


def _filtro_origen(grupo: str, operador: str):
    w, p = [], []
    if grupo:
        w.append("o.grupo = @grupo")
        p.append(bigquery.ScalarQueryParameter("grupo", "STRING", grupo))
    if operador:
        w.append("o.operador = @operador")
        p.append(bigquery.ScalarQueryParameter("operador", "STRING", operador))
    return "".join(" AND " + x for x in w), p


def sql_matriz(extra_where: str = "") -> str:
    """Por origen × destino (hasta MAX_DESTINOS meses después) × grupo del origen × estado."""
    return f"""
WITH o AS (SELECT * FROM `{tabla()}` WHERE contactado AND mes BETWEEN @desde AND @hasta),
meses AS (SELECT DISTINCT mes FROM `{tabla()}` WHERE mes BETWEEN @desde AND @hasta_dest),
od AS (
  SELECT o.*, m.mes AS destino FROM o JOIN meses m
    ON m.mes > o.mes AND m.mes <= DATE_ADD(o.mes, INTERVAL {MAX_DESTINOS} MONTH)
  WHERE TRUE {extra_where}
)
SELECT FORMAT_DATE('%Y-%m', o.mes) AS origen, FORMAT_DATE('%Y-%m', o.destino) AS destino, o.grupo,
       {sql_estado()} AS estado, COUNT(*) AS n
FROM od o LEFT JOIN `{tabla()}` d ON d.mes = o.destino AND d.cliente = o.cliente AND d.mes BETWEEN @desde AND @hasta_dest
GROUP BY 1, 2, 3, 4"""


def sql_celda_dims(dims, extra_where: str) -> str:
    """Una celda origen → destino partida por varias dimensiones a la vez (UNNEST de STRUCT)."""
    partes = ", ".join(f"STRUCT('{x}' AS k, CAST({expresion_dim(x)} AS STRING) AS v)" for x in dims)
    return f"""
SELECT x.k, x.v, {sql_estado()} AS estado, COUNT(*) AS n
FROM (SELECT * FROM `{tabla()}` WHERE mes = @origen) o
LEFT JOIN (SELECT * FROM `{tabla()}` WHERE mes = @destino) d ON d.cliente = o.cliente
CROSS JOIN UNNEST([{partes}]) x
WHERE o.contactado {extra_where}
GROUP BY 1, 2, 3"""


COLUMNAS_DESCARGA = (
    ("cliente", "Contacto__c"), ("estado", "Qué pasó en el destino"), ("grupo_origen", "Grupo (origen)"),
    ("operador_origen", "Operador (origen)"), ("grupo_destino", "Grupo (destino)"), ("operador_destino", "Operador (destino)"),
    ("dias_contacto_origen", "Días con contacto en el origen"), ("ult_contacto_origen", "Último contacto en el origen"),
    ("ult_resultado_origen", "Tipificación del origen (última)"),
    ("gestiones_destino", "Gestiones en el destino"), ("barridos_destino", "Barridos del marcador en el destino"),
    ("terceros_destino", "Contactos con tercero en el destino"), ("ult_fecha_destino", "Última gestión en el destino"),
    ("ult_estado_destino", "Estado de la última gestión"), ("ult_resultado_destino", "Resultado principal"),
    ("ult_detalle_destino", "Resultado detalle"), ("ult_canal_destino", "Canal"), ("ult_agente_destino", "Agente"),
    ("ult_contacto_destino", "Contacto en el destino (fecha)"), ("dias_contacto_destino", "Días con contacto en el destino"),
    ("estado_inicio_destino", "Cómo empezó el mes destino"), ("localizado_destino", "Localizado histórico"),
    ("fecha_ultimo_contacto_hist", "Último contacto (intradía)"),
    ("saldo", "Saldo capital"), ("entidad", "Entidad principal"), ("edad", "Edad"), ("genero", "Género"),
    ("productos", "Productos"), ("acuerdos_vigentes", "Acuerdos vigentes"), ("estado_acuerdo", "Estado del acuerdo"),
    ("acuerdos_mes", "Acuerdos hechos en el destino"), ("pago_mes", "Pagó en el destino"), ("recaudo", "Recaudo del mes destino"),
)


def sql_descarga(extra_where: str) -> str:
    return f"""
SELECT o.cliente, {sql_estado()} AS estado, o.grupo AS grupo_origen, o.operador AS operador_origen,
       d.grupo AS grupo_destino, d.operador AS operador_destino, o.dias_contacto AS dias_contacto_origen,
       o.ult_contacto AS ult_contacto_origen, o.ult_resultado AS ult_resultado_origen,
       d.gestiones AS gestiones_destino, d.barridos AS barridos_destino, d.terceros AS terceros_destino,
       d.ult_fecha AS ult_fecha_destino, d.ult_estado AS ult_estado_destino, d.ult_resultado AS ult_resultado_destino,
       d.ult_detalle AS ult_detalle_destino, d.ult_canal AS ult_canal_destino, d.ult_agente AS ult_agente_destino,
       d.ult_contacto AS ult_contacto_destino, d.dias_contacto AS dias_contacto_destino,
       d.estado_inicio AS estado_inicio_destino, d.localizado AS localizado_destino,
       COALESCE(d.fecha_ultimo_contacto_hist, o.fecha_ultimo_contacto_hist) AS fecha_ultimo_contacto_hist,
       COALESCE(d.saldo, o.saldo) AS saldo, o.entidad, o.edad, o.genero, o.productos,
       COALESCE(d.acuerdos_vigentes, o.acuerdos_vigentes) AS acuerdos_vigentes,
       COALESCE(d.estado_acuerdo, o.estado_acuerdo) AS estado_acuerdo, d.acuerdos_mes, d.pago_mes, d.recaudo
FROM (SELECT * FROM `{tabla()}` WHERE mes = @origen) o
LEFT JOIN (SELECT * FROM `{tabla()}` WHERE mes = @destino) d ON d.cliente = o.cliente
WHERE o.contactado {extra_where}
ORDER BY estado, saldo DESC
LIMIT {MAX_DESCARGA}"""


# ─── Lectura / guardado ─────────────────────────────────────────────────────────────────────

ESQUEMA = [bigquery.SchemaField(n, t) for n, t in (
    ("mes", "DATE"), ("cliente", "STRING"), ("operador", "STRING"), ("grupo", "STRING"), ("permitido", "BOOL"),
    ("contactado", "BOOL"), ("saldo", "FLOAT64"), ("entidad", "STRING"), ("edad", "FLOAT64"), ("genero", "STRING"),
    ("estado_inicio", "STRING"), ("localizado", "STRING"), ("barridos", "INT64"), ("acuerdos_vigentes", "INT64"),
    ("estado_acuerdo", "STRING"), ("recaudo", "FLOAT64"), ("productos", "INT64"), ("pago_mes", "BOOL"), ("acuerdos_mes", "INT64"),
    ("gestiones", "INT64"), ("contactos", "INT64"), ("dias_contacto", "INT64"), ("terceros", "INT64"),
    ("ult_contacto", "DATE"), ("ult_fecha", "DATE"), ("ult_estado", "STRING"), ("ult_resultado", "STRING"),
    ("ult_detalle", "STRING"), ("ult_canal", "STRING"), ("ult_agente", "STRING"),
    ("fecha_ultimo_contacto_hist", "DATE"), ("guardado", "DATETIME"), ("fuente", "STRING"))]


def _ejecutar(client, sql: str, params=None) -> list:
    cfg = bigquery.QueryJobConfig(query_parameters=params or [])
    return [dict(r) for r in client.query(sql, job_config=cfg).result()]


def meses_guardados(client) -> dict:
    """{'AAAA-MM': última modificación (hora Colombia, sin tz)} de las particiones guardadas.
    Lee INFORMATION_SCHEMA.PARTITIONS (metadatos), no la tabla."""
    base = tabla()
    dataset, nombre = base.split(".")[1], base.split(".")[2]
    try:
        filas = _ejecutar(client, f"SELECT partition_id, last_modified_time FROM `{ct.P}.{dataset}.INFORMATION_SCHEMA.PARTITIONS` "
                                  f"WHERE table_name = @t AND partition_id NOT IN ('__NULL__', '__UNPARTITIONED__')",
                          [bigquery.ScalarQueryParameter("t", "STRING", nombre)])
    except Exception as e:
        if "Not found" in str(e):
            return {}
        raise
    tz = pytz.timezone(TZ)
    return {f"{r['partition_id'][:4]}-{r['partition_id'][4:6]}": r["last_modified_time"].astimezone(tz).replace(tzinfo=None)
            for r in filas}


def guardar_mes(client, mes: str, hoy: date) -> None:
    """Calcula y reemplaza la partición de un mes (CREATE la tabla si no existe)."""
    from modo_prueba import es_copia_prueba
    if es_copia_prueba():
        raise RuntimeError("En la copia de prueba no se escribe en BigQuery.")
    intradia, rebanca = ct.tablas_del_mes(client, mes, hoy)
    actual = mes >= ct.mes_de(hoy)
    hasta = hoy + timedelta(days=1) if actual else ct.fin_mes(mes) + timedelta(days=1)
    sql = sql_mes(mes, intradia, rebanca, hasta, dia_intradia=hoy if actual else None)
    d0 = mes_iso(mes)
    cfg = bigquery.QueryJobConfig(
        destination=f"{tabla()}${d0:%Y%m}", write_disposition="WRITE_TRUNCATE",
        create_disposition="CREATE_IF_NEEDED",
        time_partitioning=bigquery.TimePartitioning(type_=bigquery.TimePartitioningType.MONTH, field="mes"),
        clustering_fields=["cliente"])
    client.query(sql, job_config=cfg).result()
    _CACHE.clear()


ESTADO = {"corriendo": False, "faltan": [], "hechos": [], "error": "", "inicio": None}
_CANDADO = threading.Lock()


def pendientes(client, hoy: date) -> list:
    """Meses que hay que (re)hacer: los que faltan, los cerrados que se hicieron con el intradía vivo
    (aún no había Tablas_Mensuales) y el mes en curso si su foto es vieja."""
    guardados = meses_guardados(client)
    actual = ct.mes_de(hoy)
    ahora = datetime.now(pytz.timezone(TZ)).replace(tzinfo=None)
    out = []
    for m in meses_ventana(hoy):
        g = guardados.get(m)
        if not g:
            out.append(m)
        elif m == actual:
            if (ahora - g).total_seconds() > TTL_MES_ACTUAL:
                out.append(m)
        elif g.date() <= ct.fin_mes(m) + timedelta(days=1):
            # guardado cuando el mes aún no cerraba (con el intradía vivo): rehacer con su foto
            # mensual, si ya existe (metadatos)
            if ct._existe(client, f"{ct.P}.Tablas_Mensuales.Campanas_intradia_{m.replace('-', '_')}"):
                out.append(m)
    return out


def actualizar(client, hoy: date, meses=None, en_hilo=True) -> dict:
    """Rehace los meses pendientes (o los pedidos), uno tras otro; nunca dos a la vez."""
    from modo_prueba import es_copia_prueba
    if es_copia_prueba():
        return ESTADO
    if not _CANDADO.acquire(blocking=False):
        return ESTADO
    try:
        lista = list(meses) if meses is not None else pendientes(client, hoy)
    except Exception:
        _CANDADO.release()
        raise
    if not lista:
        _CANDADO.release()
        return ESTADO
    ESTADO.update(corriendo=True, faltan=list(lista), hechos=[], error="",
                  inicio=datetime.now(pytz.timezone(TZ)).strftime("%H:%M"))

    def correr():
        try:
            for m in lista:
                guardar_mes(client, m, hoy)
                ESTADO["hechos"].append(m)
                ESTADO["faltan"].remove(m)
        except Exception as e:
            ESTADO["error"] = str(e)[:300]
        finally:
            ESTADO["corriendo"] = False
            _CANDADO.release()

    if en_hilo:
        threading.Thread(target=correr, daemon=True, name="retencion_contacto").start()
    else:
        correr()
    return ESTADO


_CACHE = {}


def _cache(clave, calcular, ttl=600):
    v = _CACHE.get(clave)
    if v and time.time() - v[0] < ttl:
        return v[1]
    r = calcular()
    _CACHE[clave] = (time.time(), r)
    if len(_CACHE) > 200:
        _CACHE.clear()
    return r


def _params_rango(hoy: date):
    meses = meses_ventana(hoy)
    return meses, [bigquery.ScalarQueryParameter("desde", "DATE", mes_iso(meses[0])),
                   bigquery.ScalarQueryParameter("hasta", "DATE", mes_iso(meses[-1])),
                   bigquery.ScalarQueryParameter("hasta_dest", "DATE", mes_iso(meses[-1]))]


def matriz(client, hoy: date, operador: str = "") -> dict:
    """La matriz de cohortes (todos los grupos; el navegador filtra por grupo) y los operadores."""
    def calcular():
        meses, params = _params_rango(hoy)
        w, p = _filtro_origen("", operador)
        filas = _ejecutar(client, sql_matriz(w), params + p)
        ops = _ejecutar(client, f"SELECT grupo, operador, COUNT(*) AS n FROM `{tabla()}` WHERE contactado AND mes >= @desde "
                                f"GROUP BY 1, 2 ORDER BY n DESC", params[:1])
        return {"meses": meses, "filas": filas, "operadores": ops}
    return _cache(("matriz", hoy, operador), calcular, ttl=TTL_MES_ACTUAL)


def celda(client, origen: str, destino: str, grupo: str = "", operador: str = "", estado: str = "") -> dict:
    """Detalle de una celda: cada dimensión con sus valores × estado."""
    def calcular():
        w, p = _filtro_origen(grupo, operador)
        we, pe = filtro_estado(estado)
        w += we
        p += pe
        p += [bigquery.ScalarQueryParameter("origen", "DATE", mes_iso(origen)),
              bigquery.ScalarQueryParameter("destino", "DATE", mes_iso(destino))]
        filas = _ejecutar(client, sql_celda_dims(list(DIMENSIONES), w), p)
        out = {}
        for r in filas:
            x = out.setdefault(r["k"], {}).setdefault(r["v"], {k: 0 for k in ESTADOS})
            x[r["estado"]] += int(r["n"] or 0)
        return out
    return _cache(("celda", origen, destino, grupo, operador, estado), calcular)


def descarga(client, origen: str, destino: str, grupo: str = "", operador: str = "", estado: str = "") -> bytes:
    """Excel con los clientes de la celda (hoja Clientes) y un resumen por estado y tipificación."""
    w, p = _filtro_origen(grupo, operador)
    we, pe = filtro_estado(estado)
    w += we
    p += pe
    p += [bigquery.ScalarQueryParameter("origen", "DATE", mes_iso(origen)),
          bigquery.ScalarQueryParameter("destino", "DATE", mes_iso(destino))]
    filas = _ejecutar(client, sql_descarga(w), p)
    df = pd.DataFrame(filas, columns=[c for c, _ in COLUMNAS_DESCARGA])
    df["estado"] = df["estado"].map(lambda x: NOMBRE_ESTADO.get(x, x))
    for c in ("pago_mes",):
        df[c] = df[c].map(lambda x: "" if x is None or pd.isna(x) else ("Sí" if x else "No"))
    df.columns = [t for _, t in COLUMNAS_DESCARGA]
    res_estado = df.groupby("Qué pasó en el destino").size().reset_index(name="Clientes").sort_values("Clientes", ascending=False)
    res_tip = (df.assign(**{"Resultado principal": df["Resultado principal"].fillna("Sin gestión")})
               .groupby(["Qué pasó en el destino", "Resultado principal"]).size().reset_index(name="Clientes")
               .sort_values("Clientes", ascending=False))
    bio = io.BytesIO()
    with pd.ExcelWriter(bio, engine="openpyxl") as w_:
        df.to_excel(w_, sheet_name="Clientes", index=False)
        res_estado.to_excel(w_, sheet_name="Por qué pasó", index=False)
        res_tip.to_excel(w_, sheet_name="Por tipificación", index=False)
    return bio.getvalue()


def _cli():
    import argparse
    from conexion_bigquery import get_bigquery_client
    ap = argparse.ArgumentParser(description="Guarda los meses de la retención del contacto.")
    ap.add_argument("--mes", action="append", help="AAAA-MM (varias veces); sin esto, los pendientes")
    a = ap.parse_args()
    hoy = datetime.now(pytz.timezone(TZ)).date()
    c = get_bigquery_client()
    lista = a.mes or pendientes(c, hoy)
    for m in lista:
        t = time.time()
        guardar_mes(c, m, hoy)
        print(f"{m} listo en {time.time() - t:.0f} s")


if __name__ == "__main__":
    _cli()
