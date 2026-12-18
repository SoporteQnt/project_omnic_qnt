"""
resultados_marcador.py — Resultado de negocio de las campañas del marcador
(contactos, nuevos localizados, acuerdos, clientes con recaudo y recaudo) junto
al total de la empresa leído con las mismas fuentes del Inicio, para que las
cifras cuadren entre Marcador › Tablero, Marcador › En vivo y el Inicio.

Total de la empresa (con "Este mes" da lo mismo que los cuadros del Inicio, que
siguen las reglas del comité, contacto.inicio_comite):
  - contacto: Contactos_Dias_Habiles_2 (Contactos por Fecha_Gestion__c);
  - nuevos localizados: filas de Contacto (contacto.agregado_mes, Nuevo_Localizado);
  - acuerdos y su valor (cuota 1): Acuerdo_Pago__c con las reglas del comité;
  - clientes con recaudo: contacto.sql_clientes_recaudo (cada cliente una vez por
    mes, en la fecha de su primer pago);
  - recaudo: reporteMes (entidades habilitadas) el mes en curso y
    Recaudo_Dias_Habiles_2 los meses cerrados, por Fecha_Pago__c.

Del marcador (parte del total, cliente por cliente y con las mismas fuentes). Cada campaña
se queda con lo que generó (jtortiz 26/11/2026): solo una llamada en la que el cliente habló
con un asesor o interactuó (dm.RESULTADOS_INTERACTUO) genera algo; una gestión de MARCADOR
AUTOMATICO la generó una llamada así de ese día, una de otro canal solo la de los
ACUERDO_OTRO_CANAL_MIN min antes (IVR → cola llega como LLAMADA INBOUND). Lo demás va a
"fuera_marcador" por canal, y marcador + fuera = total de la empresa (en meses cerrados el
recaudo no, ver abajo). Validado contra BigQuery el 26/11/2026 (25/11, 1–25/11 y octubre).
  - contacto: cada fila de Contacto (cliente × día, la última gestión "Cliente
    contactado" del día, la misma de Performance › Diario) va a la última llamada de ese
    día amarrada a una gestión contactada del cliente (CTE par). Contactos = primer
    contacto del mes de cada cliente (Contacto_Mes + Nuevo_Localizado, como
    Contactos_Dias_Habiles); los recontactos van aparte;
  - acuerdo del comité: va a la campaña que lo generó (jtortiz 26/11/2026; antes iba a
    la del último contacto de los 7 días antes y un audio mudo que llamó horas antes se
    quedaba con acuerdos de WhatsApp o inbound). La gestión que lo generó es la última
    "Cliente contactado" entre ACUERDO_GESTION_MIN min antes y 5 min después de crearse;
    la campaña, una llamada con asesor o interacción (dm.RESULTADOS_INTERACTUO): con
    gestión de MARCADOR AUTOMATICO la última del día, de otro canal solo la de los
    ACUERDO_OTRO_CANAL_MIN min antes (IVR → cola). Sin esa llamada va a "fuera_marcador"
    por canal de la gestión; marcador + fuera = total de la empresa;
  - pago de la fecha D: a donde quedó el último acuerdo del cliente entre D − VENTANA_PAGO
    y D (su campaña o fuera, con el canal del acuerdo); sin acuerdo, a la campaña de su
    último contacto del marcador en esa ventana; sin ninguno, fuera (SIN_CONTACTO).
    Clientes con recaudo = primer pago del mes del cliente
    (como el Inicio); recaudo = Valor_Pago_Producto de reporteMes el mes en curso.
    Recaudo_Dias_Habiles_2 no trae el cliente: en meses cerrados el recaudo del
    marcador sale de RegistroPagoProducto (mismos filtros de Recaudo_Dias_Habiles)
    y puede no sumar igual que el total.
Los contactos que se buscan para atribuir empiezan VENTANA_PAGO días antes del
periodo; lo que se cuenta es lo que pasó dentro del periodo. Los filtros del
tablero (tipo, búsqueda, campaña, operación) se aplican a la campaña a la que
quedó atribuido cada resultado y a la operación actual del cliente.

Sin Flask: el cliente de BigQuery llega como parámetro.
"""

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from google.cloud import bigquery

import contacto as ct
import dashboard_marcador as dm

VENTANA_ACUERDO = 7   # ya no se usa para acuerdos (ver ACUERDO_*); se deja en "reglas" por compatibilidad
VENTANA_PAGO = 30
# Acuerdo → la gestión que lo generó → la campaña que la generó (jtortiz 26/11/2026).
ACUERDO_GESTION_MIN = 90     # gestión contactada hasta 90 min antes de crearse el acuerdo (o 5 después)
ACUERDO_OTRO_CANAL_MIN = 30  # gestión de otro canal (inbound/WhatsApp): llamada con asesor hasta 30 min antes
CANAL_MARCADOR = "MARCADOR AUTOMATICO"
SIN_GESTION = "SIN GESTIÓN"
SIN_CONTACTO = "SIN CONTACTO DEL MARCADOR"   # pago sin acuerdo ni contacto del marcador en VENTANA_PAGO días
MAX_DIAS = 92

CAMPOS = ("contactos", "recontactos", "nuevos", "acuerdos", "valor_acuerdos", "clientes_recaudo", "recaudo")

CACHE_HOY = 300       # periodos que incluyen hoy
CACHE_CERRADO = 3600  # periodos ya cerrados (en contacto._guardado)


def _meses(desde: date, hasta: date) -> list:
    salida, m = [], ct.mes_de(desde)
    while m <= ct.mes_de(hasta):
        salida.append(m)
        m = ct.mes_de(ct.fin_mes(m) + timedelta(days=1))
    return salida


def _contactos_sql(client, desde: date, hasta: date, hoy: date) -> str:
    """Filas de Contacto (cliente × día) de los meses que toca el periodo."""
    return "\n    UNION ALL\n    ".join(
        f"SELECT Contacto__c, Fecha_Gestion, Fecha_Gestion_Col, Tipo_Contacto FROM ({ct.sql_filas_mes(client, m, hoy)})"
        for m in _meses(desde, hasta))


def _acuerdos_sql(desde: date, ini: date) -> str:
    """Acuerdos del comité cliente por cliente: las mismas filas que cuenta
    contacto.sql_acuerdos_comite (una por acuerdo; valor = cuota 1; los que
    Salesforce aún no trae, de MySql), con el momento en que se creó. La última
    versión de cada Id se elige desde el 1 de enero, como el Inicio. Los del periodo
    (en_periodo) se cuentan; los de los VENTANA_PAGO días antes solo sirven para saber
    qué acuerdo originó cada pago."""
    def parte(inicio_anio: date, d0: str, d1: str, en: str) -> str:
        return f"""SELECT Contacto__c, SAFE_CAST(Fecha AS DATE) AS fecha, IFNULL(Vr_Cuota_1__c, 0) AS valor, Momento AS creado,
           {en} AS en_periodo
    FROM ({ct.sql_filas_acuerdo_comite(inicio_anio, con_momento=True)})
    WHERE {ct._sql_con_meta_dia('Fecha', 'Operado_Por__c')} AND SAFE_CAST(Fecha AS DATE) BETWEEN {d0} AND {d1}"""
    return (parte(date(desde.year, 1, 1), "@desde", "@hasta", "TRUE") + "\n    UNION ALL\n    "
            + parte(date(ini.year, 1, 1), "@ini", "DATE_SUB(@desde, INTERVAL 1 DAY)", "FALSE"))


def _recaudo_sql(desde: date, hasta: date, hoy: date) -> str:
    """Pagos (cliente, fecha, valor) para el recaudo: reporteMes como el Inicio el
    mes en curso; RegistroPagoProducto los meses cerrados (Recaudo_Dias_Habiles_2,
    la fuente del Inicio para esos meses, no trae el cliente)."""
    ini_mes = ct.inicio_mes(ct.mes_de(hoy))
    partes = []
    if hasta >= ini_mes:
        partes.append(f"""SELECT Contacto__c AS c, SAFE_CAST(Fecha AS DATE) AS fecha, Valor AS v
    FROM ({ct.sql_filas_recaudo_mes()})
    WHERE {ct._sql_con_meta('Operado_Por__c')}
      AND Fecha BETWEEN '{max(desde, ini_mes).isoformat()}' AND '{min(hasta, hoy).isoformat()}'""")
    if desde < ini_mes:
        partes.append(f"""SELECT a.Contacto__c AS c, SAFE_CAST(SUBSTR(a.Fecha_Pago__c, 1, 10) AS DATE) AS fecha,
           IFNULL(a.Valor_Pago_Producto, 0) AS v
    FROM `{ct.P}.Tablas_Reporteria.RegistroPagoProducto` a
    JOIN prod ON prod.Oportunidad_Producto__c = a.Oportunidad_Producto__c
    WHERE (LOWER(a.Canal__c) NOT IN (SELECT LOWER(Canal_Pago) FROM `{ct.P}.Produccion.Canal_Pagos_Excluir_Tableros`)
           OR a.Canal__c IS NULL)
      AND SUBSTR(a.Fecha_Pago__c, 1, 10) BETWEEN '{desde.isoformat()}' AND '{min(hasta, ini_mes - timedelta(days=1)).isoformat()}'""")
    return "\n    UNION ALL\n    ".join(partes)


def sql_marcador(client, desde: date, hasta: date, hoy: date, detalle: bool = False) -> str:
    """Resultados atribuidos por campaña; en detalle, conserva el cliente para Flujos."""
    ini = desde - timedelta(days=VENTANA_PAGO)
    grupo = dm._GRUPO_OPERACION_SQL.replace("Operado_Por__c", "i.Operado_Por__c")
    op_pago, joins_pago = ct.sql_operador_pago("prod.Operado_Por__c", "a.Contacto__c",
                                               "SAFE_CAST(SUBSTR(a.Fecha_Pago__c, 1, 10) AS DATE)")
    base = f"""
WITH camp AS (
  SELECT CodCampanna AS id, ANY_VALUE(Tipo) AS Tipo, TRIM(REGEXP_REPLACE(ANY_VALUE(Nombre), r'\\s+', ' ')) AS Nombre
  FROM `{dm.TABLA_MARCADOR}` WHERE Fecha BETWEEN @ini AND @hasta GROUP BY 1
),
contactos AS (
  SELECT * FROM (
    {_contactos_sql(client, ini, hasta, hoy)})
  WHERE Fecha_Gestion BETWEEN @ini AND @hasta
),
-- Gestiones contactadas con su canal y llamadas del marcador en las que el cliente habló
-- con un asesor o interactuó (dm.RESULTADOS_INTERACTUO: contestó agente, ingresó a cola,
-- marcó 1, pidió WhatsApp; nunca un audio mudo ni una máquina). jtortiz 26/11/2026.
gest AS (
  SELECT DISTINCT g.Contacto__c AS c, DATETIME(g.Fecha_Gestion__c, '{ct.TZ}') AS t,
         IFNULL(NULLIF(UPPER(TRIM(g.Canal__c)), ''), '{SIN_GESTION}') AS canal
  FROM `{ct.P}.SalesForce.Gestion_Oportunidad__c` g
  WHERE {ct.sql_contactado('g.Estado_Contacto__c')}
    AND {ct._rango_ts('g.Fecha_Gestion__c', ini - timedelta(days=1), hasta + timedelta(days=2))}
),
asesor AS (
  SELECT DISTINCT CodCampanna AS id, TRIM(Info1) AS c, SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod) AS t
  FROM `{dm.TABLA_MARCADOR}`
  WHERE Fecha BETWEEN DATE_SUB(@ini, INTERVAL 1 DAY) AND @hasta AND IFNULL(TRIM(Info1), '') != ''
    AND resultado IN UNNEST(@interactuo)
),
-- Una gestión contactada la generó una llamada del marcador si: la gestión es de MARCADOR
-- AUTOMATICO y la llamada fue ese día (FechaMod a veces llega horas después de la llamada:
-- 25/11/2026, gestión 08:53 y "Contesto Agente" 11:14; se prefiere la de antes de la gestión);
-- o la gestión es de otro canal (el IVR que pasa a la cola llega como LLAMADA INBOUND) y la
-- llamada fue en los {ACUERDO_OTRO_CANAL_MIN} min antes (hasta {ct.MARCADOR_TOLERANCIA_MIN} después).
par AS (
  SELECT g.c, g.t AS tg, s.id, s.t, s.t <= DATETIME_ADD(g.t, INTERVAL {ct.MARCADOR_TOLERANCIA_MIN} MINUTE) AS antes
  FROM gest g JOIN asesor s ON s.c = g.c
    AND IF(g.canal = '{CANAL_MARCADOR}', DATE(s.t) = DATE(g.t),
           s.t BETWEEN DATETIME_SUB(g.t, INTERVAL {ACUERDO_OTRO_CANAL_MIN} MINUTE)
                   AND DATETIME_ADD(g.t, INTERVAL {ct.MARCADOR_TOLERANCIA_MIN} MINUTE))
),
-- Cada contacto (cliente × día), a la última llamada de ese día amarrada a una gestión
-- contactada (par). Sin ella: id NULL → "Fuera del marcador" con el canal de la gestión del
-- contacto. Una llamada de otra base que no habló con el cliente no se lleva el contacto.
con_m AS (
  SELECT k.Contacto__c AS c, k.Fecha_Gestion AS dia, k.Fecha_Gestion_Col AS t, k.Tipo_Contacto AS tipo, p.id,
         IF(p.id IS NULL, IFNULL(g.canal, '{SIN_GESTION}'), NULL) AS canal
  FROM contactos k
  LEFT JOIN par p ON p.c = k.Contacto__c AND DATE(p.tg) = k.Fecha_Gestion
  LEFT JOIN gest g ON g.c = k.Contacto__c AND g.t = k.Fecha_Gestion_Col
  QUALIFY ROW_NUMBER() OVER (PARTITION BY k.Contacto__c, k.Fecha_Gestion
                             ORDER BY IF(p.antes, 0, 1), IF(p.antes, p.t, NULL) DESC, p.t, p.id DESC,
                                      IF(g.canal = '{CANAL_MARCADOR}', 0, 1), g.canal) = 1
),
acuerdos AS (
    {_acuerdos_sql(desde, ini)}
),
-- Cada acuerdo, a la campaña que lo generó (jtortiz 26/11/2026), no a la última que llamó:
-- 1) la gestión que lo generó: la última "Cliente contactado" del cliente entre
--    {ACUERDO_GESTION_MIN} min antes y 5 min después de crearse el acuerdo (su canal);
-- 2) la campaña: la última llamada con asesor o interacción amarrada a esa gestión (como par);
-- 3) sin esa llamada: id NULL → "Fuera del marcador" con el canal de la gestión.
-- Que otra base llame después al cliente no le quita el acuerdo a la que lo generó.
acu_g AS (
  SELECT a.*, g.t AS tg, IFNULL(g.canal, '{SIN_GESTION}') AS canal
  FROM (SELECT *, ROW_NUMBER() OVER () AS n FROM acuerdos) a
  LEFT JOIN gest g ON g.c = a.Contacto__c
    AND g.t BETWEEN DATETIME_SUB(a.creado, INTERVAL {ACUERDO_GESTION_MIN} MINUTE) AND DATETIME_ADD(a.creado, INTERVAL 5 MINUTE)
  QUALIFY ROW_NUMBER() OVER (PARTITION BY a.n ORDER BY g.t DESC) = 1
),
acu_m AS (
  SELECT a.Contacto__c AS c, a.fecha, a.valor, a.creado, a.en_periodo, a.canal, s.id
  FROM acu_g a
  LEFT JOIN asesor s ON s.c = a.Contacto__c
    AND IF(a.canal = '{CANAL_MARCADOR}', DATE(s.t) = DATE(IFNULL(a.tg, a.creado)),
           s.t BETWEEN DATETIME_SUB(IFNULL(a.tg, a.creado), INTERVAL {ACUERDO_OTRO_CANAL_MIN} MINUTE)
                   AND DATETIME_ADD(IFNULL(a.tg, a.creado), INTERVAL {ct.MARCADOR_TOLERANCIA_MIN} MINUTE))
  -- primero la última llamada antes de la gestión (con tolerancia); si no, la primera después
  QUALIFY ROW_NUMBER() OVER (PARTITION BY a.n ORDER BY
    IF(s.t <= DATETIME_ADD(IFNULL(a.tg, a.creado), INTERVAL {ct.MARCADOR_TOLERANCIA_MIN} MINUTE), 0, 1),
    IF(s.t <= DATETIME_ADD(IFNULL(a.tg, a.creado), INTERVAL {ct.MARCADOR_TOLERANCIA_MIN} MINUTE), s.t, NULL) DESC,
    s.t, s.id DESC) = 1
),
prod AS (
  SELECT Oportunidad_Producto__c, ANY_VALUE(Operado_Por__c) AS Operado_Por__c
  FROM `{ct.P}.Tablas_Reporteria.reporteMes` WHERE Catalogo_Entidad > 0 GROUP BY 1
),
-- Clientes con recaudo como contacto.sql_clientes_recaudo: primer pago del mes
-- de cada cliente (domingo → lunes), sin operadores prohibidos (operador: ct.sql_operador_pago).
intr AS ({ct.sql_intradia_operador_pago(client, _meses(desde, hasta), hoy)}),
pagos_crudos AS (
  SELECT a.Contacto__c AS c, {op_pago} AS Operado_Por__c,
         SAFE_CAST(SUBSTR(a.Fecha_Pago__c, 1, 10) AS DATE) AS f0
  FROM ({ct.sql_registro_pago_producto(ct.inicio_mes(ct.mes_de(desde)).isoformat())}) a
  JOIN prod ON prod.Oportunidad_Producto__c = a.Oportunidad_Producto__c{joins_pago}
  WHERE (LOWER(a.Canal__c) NOT IN (SELECT LOWER(Canal_Pago) FROM `{ct.P}.Produccion.Canal_Pagos_Excluir_Tableros`)
         OR a.Canal__c IS NULL)
    AND a.Fecha_Pago__c < '{(hasta + timedelta(days=1)).isoformat()}'
),
primeros AS (
  SELECT c, fecha FROM (
    SELECT c, IF(EXTRACT(DAYOFWEEK FROM f0) = 1, DATE_ADD(f0, INTERVAL 1 DAY), f0) AS fecha
    FROM pagos_crudos WHERE f0 IS NOT NULL AND {ct.sql_permitido('Operado_Por__c')})
  QUALIFY ROW_NUMBER() OVER (PARTITION BY c, FORMAT_DATE('%Y-%m', fecha) ORDER BY fecha) = 1
),
valores AS (
  SELECT *, ROW_NUMBER() OVER () AS n FROM (
    {_recaudo_sql(desde, hasta, hoy)})
  WHERE fecha IS NOT NULL
),
-- Cada pago de la fecha D (clientes con recaudo y recaudo; jtortiz 26/11/2026): si el cliente
-- tiene acuerdos entre D − {VENTANA_PAGO} y D, va a donde quedó el último (su campaña, o fuera
-- del marcador con el canal del acuerdo); si no, a la campaña de su último contacto del
-- marcador (con_m con campaña) en esa ventana; si tampoco, fuera ("{SIN_CONTACTO}").
pagos AS (
  SELECT 'c' AS k, ROW_NUMBER() OVER () AS n, c, fecha, 0.0 AS v FROM primeros WHERE fecha BETWEEN @desde AND @hasta
  UNION ALL SELECT 'v', n, c, fecha, CAST(v AS FLOAT64) FROM valores
),
pag_a AS (
  SELECT p.*, a.c IS NOT NULL AS con_acuerdo, a.id AS id_a, a.canal AS canal_a
  FROM pagos p
  LEFT JOIN acu_m a ON a.c = p.c AND a.fecha BETWEEN DATE_SUB(p.fecha, INTERVAL {VENTANA_PAGO} DAY) AND p.fecha
  QUALIFY ROW_NUMBER() OVER (PARTITION BY p.k, p.n ORDER BY a.creado DESC, a.id DESC) = 1
),
pag_m AS (
  SELECT x.k, x.c, x.fecha, x.v, IF(x.con_acuerdo, x.id_a, m.id) AS id,
         IF(x.con_acuerdo, IF(x.id_a IS NULL, x.canal_a, NULL), IF(m.id IS NULL, '{SIN_CONTACTO}', NULL)) AS canal
  FROM pag_a x
  LEFT JOIN con_m m ON NOT x.con_acuerdo AND m.c = x.c AND m.id IS NOT NULL
    AND m.dia BETWEEN DATE_SUB(x.fecha, INTERVAL {VENTANA_PAGO} DAY) AND x.fecha
  QUALIFY ROW_NUMBER() OVER (PARTITION BY x.k, x.n ORDER BY m.t DESC, m.id DESC) = 1
),
eventos AS (
  -- canal solo en lo que no generó ninguna campaña (Fuera del marcador)
  SELECT dia AS Fecha, id, c, IF(tipo != 'Recontacto_Mes', 1, 0) AS contactos, IF(tipo = 'Recontacto_Mes', 1, 0) AS recontactos,
         IF(tipo = 'Nuevo_Localizado', 1, 0) AS nuevos, 0 AS acuerdos, 0.0 AS valor_acuerdos, 0 AS clientes_recaudo, 0.0 AS recaudo,
         canal
  FROM con_m
  UNION ALL SELECT fecha, id, c, 0, 0, 0, 1, CAST(valor AS FLOAT64), 0, 0.0, IF(id IS NULL, canal, NULL) FROM acu_m WHERE en_periodo
  UNION ALL SELECT fecha, id, c, 0, 0, 0, 0, 0.0, IF(k = 'c', 1, 0), v, canal FROM pag_m
),
ev AS (
  SELECT e.*, e.id AS CodCampanna, e.c AS Info1, k.Tipo, k.Nombre
  FROM eventos e LEFT JOIN camp k ON k.id = e.id
)
"""
    if detalle:
        return base + f"""
SELECT ev.Fecha AS fecha, ev.CodCampanna AS campana_id, ev.Info1 AS cliente,
       SUM(ev.contactos) AS contactos, SUM(ev.recontactos) AS recontactos, SUM(ev.nuevos) AS nuevos,
       SUM(ev.acuerdos) AS acuerdos, ROUND(SUM(ev.valor_acuerdos)) AS valor_acuerdos,
       SUM(ev.clientes_recaudo) AS clientes_recaudo, ROUND(SUM(ev.recaudo)) AS recaudo
FROM ev
WHERE {dm._FILTRO} AND ev.CodCampanna IN UNNEST(@campanas_ids)
GROUP BY 1, 2, 3"""
    return base + f"""
SELECT ev.Fecha AS fecha, ev.CodCampanna AS campana_id, ANY_VALUE(ev.Tipo) AS tipo, ANY_VALUE(ev.Nombre) AS nombre,
       IF(i.Contacto__c IS NULL, '{dm.SIN_OPERACION}', {grupo}) AS grupo,
       SUM(contactos) AS contactos, SUM(recontactos) AS recontactos, SUM(nuevos) AS nuevos,
       SUM(acuerdos) AS acuerdos, ROUND(SUM(valor_acuerdos)) AS valor_acuerdos,
       SUM(clientes_recaudo) AS clientes_recaudo, ROUND(SUM(recaudo)) AS recaudo,
       -- cada acuerdo con su valor (En vivo los muestra uno por uno; bcrodriguez 23/11/2026)
       ARRAY_AGG(IF(ev.acuerdos = 1, STRUCT(ev.Info1 AS cliente, CAST(ev.Fecha AS STRING) AS fecha,
                                           ROUND(ev.valor_acuerdos) AS valor, i.Operado_Por__c AS operador), NULL)
                 IGNORE NULLS) AS lista_acuerdos,
       -- cada pago de lo que no generó ninguna campaña (En vivo › «Acuerdos y pagos de otros
       -- canales», jtortiz 27/11/2026); solo fuera del marcador, para no engordar la respuesta
       ARRAY_AGG(IF(ev.recaudo > 0 AND ev.CodCampanna IS NULL,
                    STRUCT(ev.Info1 AS cliente, CAST(ev.Fecha AS STRING) AS fecha,
                           ROUND(ev.recaudo) AS valor, i.Operado_Por__c AS operador), NULL)
                 IGNORE NULLS) AS lista_pagos,
       ev.canal AS canal_fuera
FROM ev
LEFT JOIN (SELECT Contacto__c, ANY_VALUE(Operado_Por__c) AS Operado_Por__c
           FROM `{dm.TABLA_INTRADIA}` GROUP BY Contacto__c) i ON i.Contacto__c = ev.Info1
WHERE {dm._FILTRO}
GROUP BY 1, 2, 5, canal_fuera"""


def eventos_compartidos(client, desde: date, hasta: date, hoy: date, campanas: list) -> list:
    """Eventos de negocio por cliente, solo para campañas compartidas entre flujos."""
    ids = sorted({str(c) for c in campanas if re.fullmatch(r"\d{1,20}", str(c))})
    if not ids:
        return []
    ttl = CACHE_HOY if hasta >= hoy else CACHE_CERRADO

    def calcular():
        params = dm._parametros_filtro(desde, hasta, "", "", "", [], [], False) + [
            bigquery.ScalarQueryParameter("ini", "DATE", desde - timedelta(days=VENTANA_PAGO)),
            bigquery.ArrayQueryParameter("campanas_ids", "STRING", ids),
        ]
        return dm._ejecutar(client, sql_marcador(client, desde, hasta, hoy, detalle=True), params)

    clave = ("resultados_flujos_compartidos", desde.isoformat(), hasta.isoformat(), tuple(ids))
    return ct._guardado(clave, ttl, calcular)


def _comite_anio(client, anio: int, hoy: date) -> dict:
    """{"acuerdos": filas f, g, o, n, valor; "recaudo": filas f, g, o, n} del año:
    las mismas del Inicio (contacto.inicio_comite) para el año en curso."""
    if anio == hoy.year:
        c = ct.inicio_comite(client, hoy)
        return {k: [f for filas in c[k].values() for f in filas] for k in ("acuerdos", "recaudo")}

    def calcular():
        ini, fin = date(anio, 1, 1), date(anio + 1, 1, 1)
        return {"acuerdos": [f for f in ct._filas(client, ct.sql_acuerdos_comite(ini)) if (f["f"] or "")[:4] == str(anio)],
                "recaudo": ct._filas(client, ct.sql_recaudo_meses_cerrados(ini, fin))}
    return ct._guardado(("comite_anio_cerrado", anio), ct.TTL_CERRADO, calcular)


def _clientes_recaudo(client, anio: int, hoy: date) -> list:
    if anio == hoy.year:
        return [f for filas in ct.clientes_recaudo_anio(client, hoy).values() for f in filas]
    return ct._guardado(("clientes_recaudo_anio_completo", anio), ct.TTL_CERRADO,
                        lambda: ct._filas(client, ct.sql_clientes_recaudo(client, date(anio, 1, 1), date(anio + 1, 1, 1), hoy)))


def total_empresa(client, desde: date, hasta: date, hoy: date) -> dict:
    """Totales de la empresa en el periodo con las fuentes del Inicio."""
    d, h = desde.isoformat(), hasta.isoformat()
    meses = _meses(desde, hasta)
    anios = range(desde.year, hasta.year + 1)
    dentro = lambda filas: [f for f in filas if d <= (f.get("f") or "") <= h]
    # El contacto sale de las filas de contacto del Inicio/Diario (Contacto_Mes + Nuevo_Localizado),
    # las mismas del marcador, de «fuera del marcador» y de por_operacion, así marcador + fuera =
    # empresa también en contactos. Antes salía de Contactos_Dias_Habiles_2, que hoy llega atrasada:
    # 27/11/2026 a las 11:48 daba 2 contactos contra 178 (137 del marcador + 41 fuera) y En vivo
    # mostraba la parte del marcador en 6.850 % (bcrodriguez).
    with ThreadPoolExecutor(max_workers=6) as pool:
        f_comite = [pool.submit(_comite_anio, client, a, hoy) for a in anios]
        f_agregado = [pool.submit(ct.agregado_mes, client, m, hoy) for m in meses]
        f_clientes = [pool.submit(_clientes_recaudo, client, a, hoy) for a in anios]
        comite = [x.result() for x in f_comite]
        acuerdos = dentro([f for c in comite for f in c["acuerdos"]])
        recaudo = dentro([f for c in comite for f in c["recaudo"]])
        agregado = dentro([f for x in f_agregado for f in x.result()])
        clientes = dentro([f for x in f_clientes for f in x.result()])
    return {
        "por_operacion": por_operacion(agregado, acuerdos, clientes, recaudo),
        "contactos": int(sum(f["n"] for f in agregado if f["t"] in ("Contacto_Mes", "Nuevo_Localizado"))),
        # Recontactos (el cliente ya tuvo contacto antes en el mes): filas Recontacto_Mes del
        # Inicio, las mismas de las que sale el recontacto del marcador (bcrodriguez 25/11/2026).
        "recontactos": int(sum(f["n"] for f in agregado if f["t"] == "Recontacto_Mes")),
        "nuevos": int(sum(f["n"] for f in agregado if f["t"] == "Nuevo_Localizado")),
        "acuerdos": int(sum(f["n"] for f in acuerdos)),
        "valor_acuerdos": round(sum(f.get("valor") or 0 for f in acuerdos)),
        "clientes_recaudo": int(sum(f["n"] for f in clientes)),
        "recaudo": round(sum(f["n"] or 0 for f in recaudo)),
    }


def por_operacion(agregado: list, acuerdos: list, clientes: list, recaudo: list) -> dict:
    """Total de la empresa por operación de En vivo (informe_marcador.operacion: DIGITAL,
    SATELITES, MANTENIMIENTO, RBK, JURIDICO, RECAUDO, OTROS) por el operador de cada fila del
    Inicio, para que las tarjetas de En vivo se filtren con la pestaña de la operación
    (bcrodriguez 23/11/2026). El contacto sale de las filas de contacto del Inicio
    (Contacto_Mes + Nuevo_Localizado), como total_empresa_operacion: Contactos_Dias_Habiles_2 no
    trae el operador. Pura: se prueba con listas a mano."""
    import informe_marcador as im
    out = {}

    def op(f):
        nombre = im.operacion(f.get("o")) if f.get("o") else "SIN DATOS"
        return out.setdefault(nombre, {c: 0 for c in ("contactos", "recontactos", "nuevos", "acuerdos",
                                                      "valor_acuerdos", "clientes_recaudo", "recaudo")})
    for f in agregado:
        if f.get("t") in ("Contacto_Mes", "Nuevo_Localizado"):
            x = op(f)
            x["contactos"] += int(f.get("n") or 0)
            x["nuevos"] += int(f.get("n") or 0) if f["t"] == "Nuevo_Localizado" else 0
        elif f.get("t") == "Recontacto_Mes":
            op(f)["recontactos"] += int(f.get("n") or 0)
    for f in acuerdos:
        x = op(f)
        x["acuerdos"] += int(f.get("n") or 0)
        x["valor_acuerdos"] += f.get("valor") or 0
    for f in clientes:
        op(f)["clientes_recaudo"] += int(f.get("n") or 0)
    for f in recaudo:
        op(f)["recaudo"] += f.get("n") or 0
    for x in out.values():
        x["valor_acuerdos"], x["recaudo"] = round(x["valor_acuerdos"]), round(x["recaudo"])
    return out


def grupo_operador(operador: str) -> str:
    """Grupo de dashboard_marcador (_GRUPO_OPERACION_SQL) de un operador, en Python."""
    o = (operador or "").strip()
    if o in ("DIGITAL_2", "DIGITAL_MONTOS_BAJOS", "DIGITAL_1", "DIGITAL_ESPECIAL"):
        return "DIGITAL"
    if o in ("QNT_RBK_2", "QNT_RBK_1.2", "QNT_RBK_1.1"):
        return "RBK"
    if o in ("QNT_RECAUDO", "QNT_PERSONA_JURIDICA", "QNT_JUD"):
        return "MONTOS_ALTOS"
    if dm.es_satelite(o):
        return "SATELITES"
    if "MANT" in o.upper():
        return "MANTENIMIENTO"
    return "OTRO"


def total_empresa_operacion(client, desde: date, hasta: date, hoy: date, operacion: str = "") -> dict:
    """Totales de la empresa en el periodo con las fuentes del Inicio, filtrados por operación
    (valor de dashboard_marcador.leer_operacion: G:grupo, O:operador, SIN) por el operador de cada
    fila del Inicio. El contacto (primer contacto del mes) sale siempre de las filas de contacto del
    Inicio (Contacto_Mes + Nuevo_Localizado, las mismas de las que sale lo del marcador): la tabla
    Contactos_Dias_Habiles_2 de la tarjeta del Inicio no trae el operador, incluye los operadores
    prohibidos y hoy llega atrasada (28/10/2026 a las 17 h: 291 contra 491), así que contra ella la
    parte del marcador saldría inflada. Lo demás da igual que total_empresa. También devuelve por día
    y el catálogo de operaciones del periodo para el filtro (grupos con sus operadores y su contacto)."""
    grupos, operadores, sin, operacion = dm.leer_operacion(operacion)
    d, h = desde.isoformat(), hasta.isoformat()
    dentro = lambda filas: [f for f in filas if d <= (f.get("f") or "") <= h]
    with ThreadPoolExecutor(max_workers=6) as pool:
        f_comite = [pool.submit(_comite_anio, client, a, hoy) for a in range(desde.year, hasta.year + 1)]
        f_agregado = [pool.submit(ct.agregado_mes, client, m, hoy) for m in _meses(desde, hasta)]
        f_clientes = [pool.submit(_clientes_recaudo, client, a, hoy) for a in range(desde.year, hasta.year + 1)]

        comite = [x.result() for x in f_comite]
        agregado = dentro([f for x in f_agregado for f in x.result()])
        clientes = dentro([f for x in f_clientes for f in x.result()])
        acuerdos = dentro([f for c in comite for f in c["acuerdos"]])
        recaudo = dentro([f for c in comite for f in c["recaudo"]])

    # Catálogo para el filtro: operadores del periodo por grupo, con su primer contacto del mes.
    por_op = {}
    for f in agregado:
        if f.get("t") in ("Contacto_Mes", "Nuevo_Localizado"):
            por_op[f.get("o") or ""] = por_op.get(f.get("o") or "", 0) + int(f.get("n") or 0)
    catalogo = {}
    for o, n in por_op.items():
        g = grupo_operador(o) if o else dm.SIN_OPERACION
        x = catalogo.setdefault(g, {"grupo": g, "llamadas": 0, "operadores": []})
        x["llamadas"] += n
        if o:
            x["operadores"].append({"operador": o, "llamadas": n})
    orden = dm.GRUPOS_OPERACION + [dm.SIN_OPERACION]
    catalogo = sorted(catalogo.values(), key=lambda x: orden.index(x["grupo"]) if x["grupo"] in orden else 99)
    for x in catalogo:
        x["operadores"].sort(key=lambda y: -y["llamadas"])
    pasa = (lambda f: True) if not operacion else (
        lambda f: ((not f.get("o")) and sin) or (f.get("o") and (f["o"] in operadores or grupo_operador(f["o"]) in grupos)))
    # Por día (las tareas viven en un día): mismas fuentes; el contacto sin filtro, de Contactos_Dias_Habiles_2.
    por_dia = {}
    def dia(f):
        return por_dia.setdefault((f.get("f") or "")[:10], {"fecha": (f.get("f") or "")[:10], **{c: 0 for c in
                                   ("contactos", "nuevos", "acuerdos", "valor_acuerdos", "clientes_recaudo", "recaudo")}})
    for f in agregado:
        if pasa(f) and f.get("t") in ("Contacto_Mes", "Nuevo_Localizado"):
            x = dia(f)
            x["nuevos"] += int(f["n"]) if f["t"] == "Nuevo_Localizado" else 0
            x["contactos"] += int(f["n"])
    for f in acuerdos:
        if pasa(f):
            x = dia(f); x["acuerdos"] += int(f["n"]); x["valor_acuerdos"] += f.get("valor") or 0
    for f in clientes:
        if pasa(f):
            dia(f)["clientes_recaudo"] += int(f["n"])
    for f in recaudo:
        if pasa(f):
            dia(f)["recaudo"] += f["n"] or 0
    por_dia = sorted(({**x, "valor_acuerdos": round(x["valor_acuerdos"]), "recaudo": round(x["recaudo"])}
                      for k, x in por_dia.items() if d <= k <= h), key=lambda x: x["fecha"])
    ag = [f for f in agregado if pasa(f)]
    return {"por_dia": por_dia,
        "contactos": int(sum(f["n"] for f in ag if f["t"] in ("Contacto_Mes", "Nuevo_Localizado"))),
        "nuevos": int(sum(f["n"] for f in ag if f["t"] == "Nuevo_Localizado")),
        "acuerdos": int(sum(f["n"] for f in acuerdos if pasa(f))),
        "valor_acuerdos": round(sum(f.get("valor") or 0 for f in acuerdos if pasa(f))),
        "clientes_recaudo": int(sum(f["n"] for f in clientes if pasa(f))),
        "recaudo": round(sum(f["n"] or 0 for f in recaudo if pasa(f))),
        "catalogo": catalogo, "operacion": operacion,
    }


def _vacio() -> dict:
    return {c: 0 for c in CAMPOS}


def _sumar(destino: dict, fila: dict) -> dict:
    for c in CAMPOS:
        destino[c] += fila.get(c) or 0
    return destino


def armar(filas: list, empresa: dict) -> dict:
    """
    Totales del marcador, por campaña, por día y por grupo de operación, con la
    parte de cada uno sobre el total de la empresa (pura, sin BigQuery). Un
    resultado puede ir a una campaña que llamó antes del periodo (un acuerdo de
    hoy tras un contacto de ayer): cuenta en el total y en su campaña.
    """
    total, por_campana, por_dia, por_grupo = _vacio(), {}, {}, {}
    # Lo que no generó ninguna campaña del marcador (WhatsApp, inbound…), por canal de la gestión
    # (contactos y acuerdos) o del acuerdo que originó el pago. Marcador + fuera = empresa.
    # Cada acuerdo y cada pago de fuera con su canal (En vivo › «Acuerdos y pagos de otros canales»).
    fuera = {**_vacio(), "por_canal": {}, "lista_acuerdos": [], "lista_pagos": []}
    for f in filas:
        cid = str(f.get("campana_id") or "")
        if not cid:
            canal = f.get("canal_fuera") or SIN_GESTION
            _sumar(fuera, f)
            _sumar(fuera["por_canal"].setdefault(canal, {"canal": canal, **_vacio()}), f)
            for lista in ("lista_acuerdos", "lista_pagos"):
                fuera[lista].extend({"cliente": x.get("cliente"), "fecha": x.get("fecha"), "valor": round(x.get("valor") or 0),
                                     "operador": x.get("operador") or "", "canal": canal}
                                    for x in (f.get(lista) or []))
            continue
        _sumar(total, f)
        c = por_campana.setdefault(cid, {"campana_id": cid, "nombre": f.get("nombre"), "tipo": f.get("tipo"),
                                         **_vacio(), "lista_acuerdos": []})
        _sumar(c, f)
        # Cada acuerdo con su valor (cuota 1), el cliente, el día y su operador de hoy.
        c["lista_acuerdos"].extend({"cliente": a.get("cliente"), "fecha": a.get("fecha"),
                                    "valor": round(a.get("valor") or 0), "operador": a.get("operador") or ""}
                                   for a in (f.get("lista_acuerdos") or []))
        _sumar(por_dia.setdefault(f["fecha"], {"fecha": f["fecha"], **_vacio()}), f)
        _sumar(por_grupo.setdefault(f["grupo"], {"grupo": f["grupo"], **_vacio()}), f)
    for c in por_campana.values():
        c["lista_acuerdos"].sort(key=lambda a: (a["fecha"] or "", a["valor"]), reverse=True)   # más reciente y mayor primero
    for x in [total, *por_campana.values(), *por_dia.values(), *por_grupo.values()]:
        x["valor_acuerdos"] = round(x["valor_acuerdos"])
        x["recaudo"] = round(x["recaudo"])
    parte = {c: (round(100.0 * total[c] / empresa[c], 1) if empresa.get(c) else None)
             for c in ("contactos", "recontactos", "nuevos", "acuerdos", "valor_acuerdos", "clientes_recaudo", "recaudo")}
    orden_grupos = dm.GRUPOS_OPERACION + [dm.SIN_OPERACION]
    fuera["valor_acuerdos"], fuera["recaudo"] = round(fuera["valor_acuerdos"]), round(fuera["recaudo"])
    for lista in ("lista_acuerdos", "lista_pagos"):
        fuera[lista].sort(key=lambda a: (a["fecha"] or "", a["valor"]), reverse=True)   # más reciente y mayor primero
    fuera["por_canal"] = sorted(({**x, "valor_acuerdos": round(x["valor_acuerdos"]), "recaudo": round(x["recaudo"])}
                                 for x in fuera["por_canal"].values()),
                                key=lambda x: (-x["acuerdos"], -x["contactos"]))
    return {
        "marcador": total, "empresa": empresa, "parte": parte, "fuera_marcador": fuera,
        "por_campana": por_campana,
        # campaña × día, para comparar un grupo de campañas con la empresa día por día (Ciclo de clientes)
        "por_campana_dia": [{"campana_id": str(f.get("campana_id") or ""), "fecha": f["fecha"], **{c: f.get(c) or 0 for c in CAMPOS}}
                            for f in filas],
        "por_dia": sorted(por_dia.values(), key=lambda x: x["fecha"]),
        "por_grupo": sorted(por_grupo.values(), key=lambda x: orden_grupos.index(x["grupo"]) if x["grupo"] in orden_grupos else 99),
    }


def empresa_con_hoy_en_vivo(filas: list, empresa: dict, incluye_hoy: bool) -> dict:
    """Con hoy en el periodo y sin filtros, el contacto y los nuevos de la empresa son los de las
    mismas filas del marcador (marcador + fuera del marcador). Hoy el marcador cuenta por las
    gestiones (casi en vivo) y agregado_mes por el intradía, que se recarga cada hora: 27/11/2026 a
    las 12:42 la empresa daba 178 contra 238 de marcador + fuera y la parte salía en 109,6 %.
    Los días cerrados dan lo mismo por las dos vías (17–26/11: 3.511 = 3.511). por_operacion sigue
    del intradía (las tarjetas por operación de En vivo). Pura (bcrodriguez)."""
    if not incluye_hoy:
        return empresa
    vivo = {**empresa}
    for c in ("contactos", "nuevos"):
        vivo[c] = int(sum(f.get(c) or 0 for f in filas))
    return vivo


def obtener_resultados(client, desde: date, hasta: date, hoy: date, tipo: str = "", buscar: str = "",
                       campana: str = "", operacion: str = "", refrescar: bool = False) -> dict:
    """Resultado de negocio del marcador y total de la empresa en el periodo.
    refrescar: recalcula aunque haya algo guardado (el correo programado del informe)."""
    if (hasta - desde).days > MAX_DIAS:
        raise ValueError("El rango máximo es de 3 meses.")
    op_grupos, op_operadores, op_sin, operacion = dm.leer_operacion(operacion)
    tipo = tipo if tipo in dm.TIPOS else ""
    buscar = dm.normalizar_busqueda(buscar)
    campana = str(campana or "").strip()
    campana = campana if re.fullmatch(r"\d{1,20}", campana) else ""
    clave = ("resultados", desde.isoformat(), hasta.isoformat(), tipo, buscar, campana, operacion)
    ttl = CACHE_HOY if hasta >= hoy else CACHE_CERRADO

    def calcular():
        params = dm._parametros_filtro(desde, hasta, tipo, buscar, campana, op_grupos, op_operadores, op_sin) + [
            bigquery.ScalarQueryParameter("ini", "DATE", desde - timedelta(days=VENTANA_PAGO))]
        with ThreadPoolExecutor(max_workers=2) as pool:
            f_filas = pool.submit(dm._ejecutar, client, sql_marcador(client, desde, hasta, hoy), params)
            f_empresa = pool.submit(total_empresa, client, desde, hasta, hoy)
            return f_filas.result(), f_empresa.result()
    # contacto._guardado: los pedidos iguales que llegan juntos (En vivo, Tablero y la evaluación del
    # Ciclo piden los mismos días) esperan una sola consulta en vez de correr una cada uno.
    filas, empresa = ct._guardado(clave, ttl, calcular, refrescar)
    datos = armar(filas, empresa_con_hoy_en_vivo(filas, empresa, hasta >= hoy and not (tipo or buscar or campana or operacion)))
    return {"desde": desde.isoformat(), "hasta": hasta.isoformat(), "operacion": operacion, **datos,
            "reglas": {"ventana_acuerdo": VENTANA_ACUERDO, "ventana_pago": VENTANA_PAGO,
                       "tolerancia_min": ct.MARCADOR_TOLERANCIA_MIN}}
