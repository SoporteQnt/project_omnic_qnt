"""
contacto.py — Datos de la sección "Contacto" (Diario, Gráficas, Clientes, Alertas).

Fuentes (solo las de las consultas de negocio que entregó el equipo):
  - SalesForce.Gestion_Oportunidad__c + SalesForce.User_RBK__c: gestiones.
    Fecha_Gestion__c viene en UTC; todo se pasa a hora Colombia (una gestión a
    las 8 p. m. queda en su mismo día, con hora 20).
  - Campanas.Campanas_intradia (mes en curso) o
    Tablas_Mensuales.Campanas_intradia_AAAA_MM (meses cerrados).
  - Tablas_Reporteria.Intradia_Prog_Rebancarizacion (o su copia mensual):
    clientes que se excluyen.
  - Tablas_Reporteria.Recaudo_Dias_Habiles_2, Cierres_Dias_Habiles y
    Contactos_Dias_Habiles: gráficas, día a día por día hábil. También dan
    "cómo iba" cada mes a los mismos días hábiles del cierre.
  - Acuerdos (antes "ventas"): SalesForce.Acuerdo_Pago__c con las reglas del
    comité (sql_acuerdos_comite), los mismos de Inicio pero sin los operadores
    prohibidos (acuerdos_performance).

Tipo de contacto (una fila por contacto × día: la última gestión contactada del día):
  - el primer día del mes en que se contactó al cliente es Nuevo_Localizado
    (si su Fecha_Primer_contacto es de este mes) o Contacto_Mes (si es anterior);
  - los demás días son Recontacto_Mes.
  El contacto del mes y su cruce con otros meses a los mismos días del cierre
  salen de Contactos_Dias_Habiles.

Acuerdos = los del comité (cada acuerdo vigente / pendiente aprobación / generado /
pagado pte PYS cuenta 1 en su fecha, valor = cuota 1). Cierres = pagos. Recaudo =
valor de los pagos (Recaudo_Dias_Habiles_2). Embudo por Estado_Contacto_Inicio_Mes:
contactados → con acuerdo (clientes con al menos un acuerdo del comité en el mes) →
cierres (con acuerdo y pago en el mes: Recaudo_Mes_Actual > 0) → recaudo de
esos pagos. Recaudo_Dias_Habiles_2 no trae el cliente, así que por estado el
recaudo sale del intradía; el total del mes, de Recaudo_Dias_Habiles_2.

Fotos diarias: Temporal.Contacto_Foto_Diaria guarda, al cierre de cada día, las
filas de ese día tal como quedaron. Los días con foto se leen de ahí para que no
se muevan si el cliente cambia de operador o sale del intradía.

Días hábiles: lunes a sábado sin festivos de Colombia. Las comparaciones entre
meses se hacen con los mismos días hábiles que faltan para el cierre.

Sin Flask: el cliente de BigQuery llega como parámetro.
"""

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

import pytz
from google.api_core.exceptions import NotFound

P = "capable-arbor-209819"
TZ = "America/Bogota"
TABLA_FOTO = f"{P}.Temporal.Contacto_Foto_Diaria"

# Operado_Por__c que no cuentan en ninguna vista. PAZ_SALVO y QNT_INSOLVENCIA desde 26/11/2026
# (hesanchez: solo operadores habilitados; nov-2026 PAZ_SALVO traía 2.647 contactos). Escrituras reales:
# MORACERO_CD3 (MORA_CERO_CD3, FALLECIDOS y VENTA_TERCEROSJUD se dejan por si aparecen, hoy sin datos).
OPERADORES_PROHIBIDOS = (
    "GENNIALS_BPO_CD", "GRADUADOS", "MORACERO_CD", "MORACERO_CD2", "MORACERO_CD3", "MORA_CERO_CD3",
    "PAZ_SALVO", "FALLECIDOS", "QNT_FALLECIDOS", "QNT_OPERADOR_ESPECIAL", "VENTAS_TERCEROSJUD", "VENTA_TERCEROSJUD",
    "QNT_INSOLVENCIA",
)
# Únicos Operado_Por__c que se clasifican como EXTERNOS (con las dos escrituras de HELLO BPO), en MAYÚSCULAS
# porque se comparan con UPPER(). QNT_COBRO_2 y CyC (operaciones nuevas de noviembre 2026) desde 06/11/2026;
# AyS (nuevo satélite de diciembre 2026) desde 04/12/2026.
OPERADORES_EXTERNOS = ("QNT_COBRO", "QNT_COBRO_2", "CYC", "AYS", "AVALOGIC", "HELLO BPO", "HELLO_BPO", "VICBRA", "GENNIALS_BPO", "GENNIALS_BPO_2",
                       "ALVIA_TECH", "SATELITE_1")

GRUPOS = ("RBK", "JURIDICO", "RECAUDO", "MANTENIMIENTO", "DIGITAL", "EXTERNOS", "OTROS")
TIPOS = ("Nuevo_Localizado", "Contacto_Mes", "Recontacto_Mes")
ESTADOS_CONTACTADO = ("CLIENTE CONTACTADO", "CLIENTE_CONTACTADO")  # comparados con UPPER(TRIM())
ESTADOS_INICIO = ("LOCALIZADO", "NO_LOCALIZADO", "PERDIDO")
MESES_PARA_PERDERSE = 6  # sin contacto en 6 meses el cliente pasa a PERDIDO

# Umbrales de las alertas (variación contra la referencia).
UMBRAL_CRITICO = -0.15
UMBRAL_ATENCION = -0.05
UMBRAL_BUENO = 0.05

COLUMNAS_FOTO = [
    ("Fecha_Gestion", "DATE"), ("Fecha_Gestion_Col", "DATETIME"), ("Hora", "INT64"),
    ("Contacto__c", "STRING"), ("User_RBK__c", "STRING"), ("Name", "STRING"),
    ("Estado_Contacto__c", "STRING"), ("OPERADOR", "STRING"), ("Operado_Por__c", "STRING"),
    ("Fecha_Primer_contacto", "DATE"), ("Primera_Fecha_Gestion_Mes", "DATE"),
    ("Entidad_principal", "STRING"), ("Saldo_Capital_cliente", "FLOAT64"),
    ("Nivel_t", "STRING"), ("Nivel_p", "STRING"), ("Hora_Recomendado", "STRING"),
    ("Dia_Recomendado", "STRING"), ("Telefono_1", "STRING"), ("Telefono_2", "STRING"),
    ("Num_Barridos_mes", "INT64"), ("Tipo_Contacto", "STRING"),
]
_NOMBRES_FOTO = ", ".join(c for c, _ in COLUMNAS_FOTO)


# ─────────────────────────────────────────────────────────────────────────────
# Fechas y días hábiles
# ─────────────────────────────────────────────────────────────────────────────

def _es_festivo(dia: date) -> bool:
    import holidays
    return dia in holidays.country_holidays("CO", years=[dia.year])


def inicio_mes(mes: str) -> date:
    return date(int(mes[:4]), int(mes[5:7]), 1)


def fin_mes(mes: str) -> date:
    ini = inicio_mes(mes)
    sig = date(ini.year + (ini.month == 12), ini.month % 12 + 1, 1)
    return sig - timedelta(days=1)


def mes_de(dia: date) -> str:
    return dia.strftime("%Y-%m")


def mes_anterior(mes: str) -> str:
    return mes_de(inicio_mes(mes) - timedelta(days=1))


def mes_menos(mes: str, n: int) -> str:
    for _ in range(n):
        mes = mes_anterior(mes)
    return mes


def meses_del_anio(hoy: date) -> list:
    return [f"{hoy.year}-{m:02d}" for m in range(1, hoy.month + 1)]


def dias_habiles(mes: str, festivo=None) -> list:
    """Lunes a sábado que no son festivo de Colombia."""
    festivo = festivo or _es_festivo
    dia, fin, salida = inicio_mes(mes), fin_mes(mes), []
    while dia <= fin:
        if dia.weekday() != 6 and not festivo(dia):
            salida.append(dia)
        dia += timedelta(days=1)
    return salida


def posicion_habil(habiles: list, fecha: date) -> int:
    """Cuántos días hábiles del mes van hasta 'fecha' (incluida)."""
    return sum(1 for d in habiles if d <= fecha)


def fecha_con_mismos_restantes(habiles: list, restantes: int):
    """Día hábil de otro mes al que le faltan 'restantes' días hábiles para cerrar."""
    k = len(habiles) - restantes
    if k < 1:
        return None
    return habiles[min(k, len(habiles)) - 1]


# ─────────────────────────────────────────────────────────────────────────────
# SQL
# ─────────────────────────────────────────────────────────────────────────────

def _lista(valores) -> str:
    return ", ".join("'" + v.replace("'", "\\'") + "'" for v in valores)


def sql_grupo(col: str) -> str:
    u = f"UPPER({col})"
    return f"""CASE
            WHEN {u} LIKE '%RBK%' THEN 'RBK'
            WHEN {u} = 'QNT_JUD' OR {u} LIKE '%JURID%' THEN 'JURIDICO'
            WHEN {u} LIKE '%RECAUDO%' THEN 'RECAUDO'
            WHEN {u} LIKE '%MANTENIMIENTO%' THEN 'MANTENIMIENTO'
            WHEN {u} LIKE '%DIGITAL%' THEN 'DIGITAL'
            WHEN {u} LIKE '%PAZ%' THEN 'OTROS'
            WHEN {u} LIKE '%GRADUAD%' THEN 'OTROS'
            WHEN {u} LIKE '%FALLE%' THEN 'OTROS'
            WHEN {u} LIKE '%CD%' THEN 'OTROS'
            WHEN {u} LIKE '%OPERADOR_ESPEC%' THEN 'OTROS'
            WHEN {u} LIKE '%PERSONA%' THEN 'OTROS'
            WHEN {u} IN ({_lista(OPERADORES_EXTERNOS)}) THEN 'EXTERNOS'
            ELSE 'OTROS'
        END"""


def sql_permitido(col: str) -> str:
    return f"IFNULL({col}, '') NOT IN ({_lista(OPERADORES_PROHIBIDOS)})"


def sql_contactado(col: str) -> str:
    return f"UPPER(TRIM({col})) IN ({_lista(ESTADOS_CONTACTADO)})"


def sql_campanas_unicas(intradia: str) -> str:
    """Una fila por cliente del intradía."""
    return f"""SELECT * EXCEPT(rn) FROM (
        SELECT c.*, ROW_NUMBER() OVER (PARTITION BY c.Contacto__c ORDER BY c.Contacto__c) AS rn
        FROM {intradia} c
    ) WHERE rn = 1"""


def _rango_ts(col: str, desde: date, hasta_excl: date) -> str:
    return (f"{col} >= TIMESTAMP('{desde.isoformat()}', '{TZ}') "
            f"AND {col} < TIMESTAMP('{hasta_excl.isoformat()}', '{TZ}')")


# Fecha_Ultimo_contacto y Fecha_Primer_contacto del intradía son TIMESTAMP que guardan la HORA
# COLOMBIA con etiqueta UTC (verificado 27/11/2026: 9.588 últimos contactos de octubre, 210
# primeros contactos del 20 al 26/11 y los 61 de hoy coinciden al segundo con su gestión de
# Salesforce leídos como hora Colombia; ninguno como UTC). Se leen con DATE(col) / DATETIME(col),
# nunca con DATE(col, 'America/Bogota'), que corre la hora 5 horas atrás. Fecha_Gestion__c de
# Salesforce sí es UTC real (_rango_ts).

def _rango_intradia(col: str, desde: date, hasta_excl: date) -> str:
    return (f"{col} >= TIMESTAMP('{desde.isoformat()}') "
            f"AND {col} < TIMESTAMP('{hasta_excl.isoformat()}')")


def _excluir(rebanca) -> str:
    if rebanca:
        return f"SELECT DISTINCT Contacto__c FROM {rebanca}"
    return "SELECT CAST(NULL AS STRING) AS Contacto__c LIMIT 0"


def _sql_gestiones_dia_intradia(dia: date) -> str:
    """Contactos del día `dia` medidos por el intradía (hesanchez 26/11/2026): los clientes cuyo
    Fecha_Ultimo_contacto (hora Colombia) cae ese día, no las gestiones de Salesforce. La hora, el
    asesor y el estado salen de la gestión contactada de Salesforce de ese día que el intradía
    registró: la más cercana a Fecha_Ultimo_contacto (es la misma al segundo; 27/11/2026 los 61
    de hoy). Si no hay ninguna, el propio intradía. Así el Excel de contactos la encuentre y la
    hora es la del intradía: una gestión posterior que el intradía aún no trae no la corre (antes
    se tomaba la última hasta 5 min después y 3 contactos de las 7:5x quedaban a las 8).
    Usa los CTE campanas_unicas y gestiones_dia de sql_filas."""
    d = dia.isoformat()
    # Fecha_Ultimo_contacto trae la hora Colombia (ver _rango_intradia): se pasa a UTC real para
    # compararla con Fecha_Gestion__c.
    fu = f"TIMESTAMP(DATETIME(c.Fecha_Ultimo_contacto), '{TZ}')"
    return f"""
    SELECT c.Contacto__c, DATE '{d}' AS Fecha_Gestion,
           COALESCE(s.Fecha_Gestion_Col, DATETIME(c.Fecha_Ultimo_contacto)) AS Fecha_Gestion_Col,
           s.User_RBK__c, s.Name,
           COALESCE(s.Estado_Contacto__c, c.Estado_contacto__c_ultima_gestion) AS Estado_Contacto__c,
           1 AS rn
    FROM campanas_unicas c
    LEFT JOIN gestiones_dia s ON s.Contacto__c = c.Contacto__c
    WHERE DATE(c.Fecha_Ultimo_contacto) = DATE '{d}'
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY c.Contacto__c
        ORDER BY ABS(TIMESTAMP_DIFF(s.ts, {fu}, SECOND)), s.ts DESC) = 1"""


def sql_filas(intradia: str, rebanca, desde: date, hasta_excl: date, dia_intradia: date = None) -> str:
    """Una fila por contacto × día (la última gestión contactada del día), con su
    tipo (consulta del equipo, con la fecha en hora Colombia).

    dia_intradia (hoy, en el mes en curso): ese día cuenta los contactos del intradía
    (Fecha_Ultimo_contacto = ese día) MÁS los contactados en Salesforce que el intradía aún no
    trae (un cliente una vez; jcdelgadillo 04/12/2026: lo más actualizado posible); los días
    anteriores siguen con las gestiones. Verificado 26/11/2026: del 17 al 25/11 las dos reglas
    dan los mismos clientes cada día (1 de diferencia en 9 días), pero hoy el intradía va detrás
    de Salesforce hasta que recalcula (411 vs 484 a las 16:00 del 26/11; 232 vs ~520 a las 14:44
    del 04/12). Sin dia_intradia (fotos, meses cerrados, Resultado del marcador), todo por
    gestiones. Cambiar la frescura de estos datos necesita el aprobado de jcdelgadillo."""
    d = desde.isoformat()
    # Sin Fecha_Primer_contacto = NO_LOCALIZADO en el intradía (nunca contactado; verificado
    # 26/11/2026: los 183 mil NO_LOCALIZADO la tienen vacía y ningún otro). El intradía la llena solo
    # al recalcular (8:45, 11:45, 14:45, 17:45): su primer día contactado del mes ya es un nuevo
    # localizado, sin esperar el recálculo (antes contaba como recontacto hasta entonces).
    tipo = f"""CASE
        WHEN Fecha_Primer_contacto >= DATE '{d}' AND Fecha_Gestion = Primera_Fecha_Gestion_Mes THEN 'Nuevo_Localizado'
        WHEN Fecha_Primer_contacto IS NULL AND Fecha_Gestion = Primera_Fecha_Gestion_Mes THEN 'Nuevo_Localizado'
        WHEN Fecha_Primer_contacto < DATE '{d}' AND Fecha_Gestion = Primera_Fecha_Gestion_Mes THEN 'Contacto_Mes'
        ELSE 'Recontacto_Mes'
    END AS Tipo_Contacto"""
    sf_hasta = dia_intradia if dia_intradia else hasta_excl
    if dia_intradia:
        # Ese día: los contactos del intradía, con la hora/asesor de su gestión de Salesforce.
        dia_cte = f"""
gestiones_dia AS (
    SELECT g.Contacto__c, g.Fecha_Gestion__c AS ts, DATETIME(g.Fecha_Gestion__c, '{TZ}') AS Fecha_Gestion_Col,
           g.User_RBK__c, u.Name, g.Estado_Contacto__c
    FROM `{P}.SalesForce.Gestion_Oportunidad__c` g
    LEFT JOIN `{P}.SalesForce.User_RBK__c` u ON u.Id = g.User_RBK__c
    WHERE {sql_contactado('g.Estado_Contacto__c')}
      AND {_rango_ts('g.Fecha_Gestion__c', dia_intradia, dia_intradia + timedelta(days=1))}
),
hoy_intradia AS ({_sql_gestiones_dia_intradia(dia_intradia)}
),
-- Lo más reciente (jcdelgadillo 04/12/2026): los contactados de hoy en Salesforce que el
-- intradía aún no trae (recalcula a las :45 de unas pocas horas; el 04/12 a las 14:44 traía
-- hasta las 10:59: 232 contra ~520). Su última gestión contactada del día.
hoy_sf AS (
    SELECT s.Contacto__c, DATE '{dia_intradia.isoformat()}' AS Fecha_Gestion, s.Fecha_Gestion_Col,
           s.User_RBK__c, s.Name, s.Estado_Contacto__c, 1 AS rn
    FROM gestiones_dia s
    LEFT JOIN hoy_intradia h ON h.Contacto__c = s.Contacto__c
    WHERE h.Contacto__c IS NULL AND s.Contacto__c IS NOT NULL
    QUALIFY ROW_NUMBER() OVER (PARTITION BY s.Contacto__c ORDER BY s.ts DESC, s.User_RBK__c DESC) = 1
),
gestiones AS (
    SELECT * FROM gestiones_sf
    UNION ALL
    SELECT * FROM hoy_intradia
    UNION ALL
    SELECT * FROM hoy_sf
),"""
    else:
        dia_cte = "\ngestiones AS (SELECT * FROM gestiones_sf),"
    return f"""
WITH campanas_unicas AS ({sql_campanas_unicas(intradia)}),
excluir AS ({_excluir(rebanca)}),
gestiones_sf AS (
    SELECT * FROM (
        SELECT
            g.Contacto__c,
            DATE(g.Fecha_Gestion__c, '{TZ}') AS Fecha_Gestion,
            DATETIME(g.Fecha_Gestion__c, '{TZ}') AS Fecha_Gestion_Col,
            g.User_RBK__c,
            u.Name,
            g.Estado_Contacto__c,
            ROW_NUMBER() OVER (
                PARTITION BY g.Contacto__c, DATE(g.Fecha_Gestion__c, '{TZ}')
                ORDER BY g.Fecha_Gestion__c DESC, g.User_RBK__c DESC
            ) AS rn
        FROM `{P}.SalesForce.Gestion_Oportunidad__c` g
        LEFT JOIN `{P}.SalesForce.User_RBK__c` u ON u.Id = g.User_RBK__c
        WHERE {sql_contactado('g.Estado_Contacto__c')}
          AND {_rango_ts('g.Fecha_Gestion__c', desde, sf_hasta)}
    )
    WHERE rn = 1
),{dia_cte}
primera_gestion_mes AS (
    SELECT Contacto__c, MIN(Fecha_Gestion) AS Primera_Fecha_Gestion_Mes
    FROM gestiones GROUP BY Contacto__c
),
base AS (
    SELECT
        g.Fecha_Gestion, g.Fecha_Gestion_Col, EXTRACT(HOUR FROM g.Fecha_Gestion_Col) AS Hora,
        g.Contacto__c, g.User_RBK__c, g.Name, g.Estado_Contacto__c,
        {sql_grupo('c.Operado_Por__c')} AS OPERADOR,
        c.Operado_Por__c,
        DATE(c.Fecha_Primer_contacto) AS Fecha_Primer_contacto,
        p.Primera_Fecha_Gestion_Mes,
        SAFE_CAST(c.Entidad_principal AS STRING) AS Entidad_principal,
        SAFE_CAST(c.Saldo_Capital_cliente AS FLOAT64) AS Saldo_Capital_cliente,
        SAFE_CAST(c.Nivel_t AS STRING) AS Nivel_t,
        SAFE_CAST(c.Nivel_p AS STRING) AS Nivel_p,
        SAFE_CAST(c.Hora_Recomendado AS STRING) AS Hora_Recomendado,
        SAFE_CAST(c.Dia_Recomendado AS STRING) AS Dia_Recomendado,
        SAFE_CAST(c.Telefono_1 AS STRING) AS Telefono_1,
        SAFE_CAST(c.Telefono_2 AS STRING) AS Telefono_2,
        SAFE_CAST(c.Num_Barridos_mes AS INT64) AS Num_Barridos_mes
    FROM gestiones g
    INNER JOIN primera_gestion_mes p ON g.Contacto__c = p.Contacto__c
    INNER JOIN campanas_unicas c ON g.Contacto__c = c.Contacto__c
    LEFT JOIN excluir e ON g.Contacto__c = e.Contacto__c
    WHERE e.Contacto__c IS NULL
      AND {sql_permitido('c.Operado_Por__c')}
)
SELECT
    {_NOMBRES_FOTO.replace('Tipo_Contacto', tipo)}
FROM base
"""


def sql_filas_con_fotos(intradia, rebanca, desde: date, hoy: date, hoy_por_intradia=False) -> str:
    """Mes en curso: días anteriores a hoy desde la foto (si la hay), el resto en vivo
    (hoy, con hoy_por_intradia, por el intradía: ver sql_filas).

    Las fotos tomadas antes del ajuste de la consulta tienen varias filas por
    contacto y día (una por asesor): se deja la última del día y conserva el tipo
    único (Nuevo_Localizado/Contacto_Mes) si alguna de las filas lo tenía."""
    vivo = sql_filas(intradia, rebanca, desde, hoy + timedelta(days=1), hoy if hoy_por_intradia else None)
    return f"""
WITH vivo AS (SELECT * FROM ({vivo})),
foto AS (
    -- El grupo se recalcula: las fotos guardan el de la clasificación vigente al tomarlas.
    SELECT * EXCEPT(rn, tipo_unico) REPLACE(IFNULL(tipo_unico, 'Recontacto_Mes') AS Tipo_Contacto,
                                            {sql_grupo('Operado_Por__c')} AS OPERADOR)
    FROM (
        SELECT {_NOMBRES_FOTO},
            ROW_NUMBER() OVER (PARTITION BY Contacto__c, Fecha_Gestion
                               ORDER BY Fecha_Gestion_Col DESC, User_RBK__c DESC) AS rn,
            MAX(IF(Tipo_Contacto != 'Recontacto_Mes', Tipo_Contacto, NULL))
                OVER (PARTITION BY Contacto__c, Fecha_Gestion) AS tipo_unico
        FROM `{TABLA_FOTO}`
        WHERE Fecha_Gestion BETWEEN DATE '{desde.isoformat()}' AND DATE_SUB(DATE '{hoy.isoformat()}', INTERVAL 1 DAY)
    )
    WHERE rn = 1
),
dias_foto AS (SELECT DISTINCT Fecha_Gestion FROM foto)
SELECT {_NOMBRES_FOTO} FROM foto
UNION ALL
SELECT {_NOMBRES_FOTO} FROM vivo
WHERE Fecha_Gestion NOT IN (SELECT Fecha_Gestion FROM dias_foto)
"""


def sql_agregado(filas_sql: str) -> str:
    return f"""
SELECT CAST(Fecha_Gestion AS STRING) f, Hora h, OPERADOR g, IFNULL(Operado_Por__c, '') o,
       Tipo_Contacto t, COUNT(*) n
FROM ({filas_sql})
GROUP BY 1, 2, 3, 4, 5
"""


COLUMNAS_CONTACTOS = ["Contacto__c", "Operado_Por__c", "Fecha_Gestion__c", "Hora", "Observacion__c",
                      "Resultado_Detalle__c", "Resultado_Principal__c", "User_RBK__c", "Nombre_Agente"]


def sql_contactos_gestion(filas_sql: str, desde: date, hasta_excl: date, grupo="", operador="") -> str:
    """Excel de contactos del Diario: las mismas filas de la tabla (una por contacto ×
    día, la última gestión contactada) de los días desde..hasta_excl, con la
    observación y los resultados de esa gestión en Gestion_Oportunidad__c (mismo
    cliente, hora y asesor). Fecha y hora Colombia; sin los caracteres de control
    que Excel no acepta."""
    filtro = "".join([f" AND f.Fecha_Gestion >= DATE '{desde.isoformat()}' AND f.Fecha_Gestion < DATE '{hasta_excl.isoformat()}'",
                      f" AND f.OPERADOR = {_lista([grupo])}" if grupo else "",
                      f" AND f.Operado_Por__c = {_lista([operador])}" if operador else ""])
    limpio = lambda col: f"REGEXP_REPLACE(g.{col}, r'[\\x00-\\x08\\x0b\\x0c\\x0e-\\x1f]', ' ') AS {col}"
    return f"""
WITH filas AS (SELECT * FROM ({filas_sql})),
gestion AS (
    SELECT Contacto__c, DATETIME(Fecha_Gestion__c, '{TZ}') AS Fecha_Gestion_Col, User_RBK__c,
           Observacion__c, Resultado_Detalle__c, Resultado_Principal__c
    FROM `{P}.SalesForce.Gestion_Oportunidad__c`
    WHERE {sql_contactado('Estado_Contacto__c')}
      AND {_rango_ts('Fecha_Gestion__c', desde, hasta_excl)}
    QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c, Fecha_Gestion__c, User_RBK__c ORDER BY Id DESC) = 1
)
SELECT f.Contacto__c, f.Operado_Por__c, f.Fecha_Gestion AS Fecha_Gestion__c,
       FORMAT_DATETIME('%H:%M:%S', f.Fecha_Gestion_Col) AS Hora,
       {limpio('Observacion__c')}, {limpio('Resultado_Detalle__c')}, {limpio('Resultado_Principal__c')},
       f.User_RBK__c, f.Name AS Nombre_Agente
FROM filas f
LEFT JOIN gestion g
  ON g.Contacto__c = f.Contacto__c AND g.Fecha_Gestion_Col = f.Fecha_Gestion_Col
 AND IFNULL(g.User_RBK__c, '') = IFNULL(f.User_RBK__c, '')
WHERE TRUE{filtro}
ORDER BY f.Fecha_Gestion_Col, f.Operado_Por__c, f.Contacto__c
"""


def sql_clientes(intradia, rebanca, desde: date, hasta_excl: date, dia_intradia: date = None) -> str:
    """Clientes del intradía por estado de localización (consulta del equipo).
    dia_intradia (hoy): los contactados de ese día por el intradía (Fecha_Ultimo_contacto) más
    los de Salesforce que el intradía aún no trae; los días anteriores por gestiones (ver sql_filas)."""
    hoy_intradia = (f"""
    UNION DISTINCT
    SELECT Contacto__c FROM {intradia}
    WHERE DATE(Fecha_Ultimo_contacto) = DATE '{dia_intradia.isoformat()}'""" if dia_intradia else "")
    return f"""
WITH gestiones AS (
    SELECT DISTINCT Contacto__c
    FROM `{P}.SalesForce.Gestion_Oportunidad__c`
    WHERE {sql_contactado('Estado_Contacto__c')}
      AND {_rango_ts('Fecha_Gestion__c', desde, hasta_excl)}{hoy_intradia}
),
excluir AS ({_excluir(rebanca)}),
base AS (
    SELECT c.Contacto__c, c.Operado_Por__c, c.localizado_historico AS Localizado_Historico,
           {sql_grupo('c.Operado_Por__c')} AS OPERADOR
    FROM ({sql_campanas_unicas(intradia)}) c
    LEFT JOIN excluir e ON c.Contacto__c = e.Contacto__c
    WHERE e.Contacto__c IS NULL
      AND {sql_permitido('c.Operado_Por__c')}
)
SELECT
    b.OPERADOR g,
    IFNULL(b.Operado_Por__c, '') o,
    COUNT(DISTINCT b.Contacto__c) total,
    COUNT(DISTINCT IF(b.Localizado_Historico = 'LOCALIZADO', b.Contacto__c, NULL)) loc,
    COUNT(DISTINCT IF(b.Localizado_Historico = 'LOCALIZADO' AND g.Contacto__c IS NOT NULL, b.Contacto__c, NULL)) loc_con,
    COUNT(DISTINCT IF(b.Localizado_Historico = 'LOCALIZADO' AND g.Contacto__c IS NULL, b.Contacto__c, NULL)) loc_sin,
    COUNT(DISTINCT IF(b.Localizado_Historico = 'NO_LOCALIZADO', b.Contacto__c, NULL)) no_loc,
    COUNT(DISTINCT IF(b.Localizado_Historico = 'PERDIDO', b.Contacto__c, NULL)) perdidos
FROM base b
LEFT JOIN gestiones g ON b.Contacto__c = g.Contacto__c
GROUP BY 1, 2
"""


def sql_semana_hora(intradia, rebanca, desde: date, hasta_excl: date) -> str:
    """Gestiones y contactos por día de la semana y hora (Colombia)."""
    return f"""
WITH gestiones AS (
    SELECT * FROM (
        SELECT g.Contacto__c, g.Estado_Contacto__c,
               DATETIME(g.Fecha_Gestion__c, '{TZ}') AS Fecha_Col,
               ROW_NUMBER() OVER (
                   PARTITION BY g.Contacto__c, DATE(g.Fecha_Gestion__c, '{TZ}'), g.User_RBK__c, UPPER(TRIM(g.Estado_Contacto__c))
                   ORDER BY g.Fecha_Gestion__c
               ) AS rn
        FROM `{P}.SalesForce.Gestion_Oportunidad__c` g
        WHERE {_rango_ts('g.Fecha_Gestion__c', desde, hasta_excl)}
    )
    WHERE rn = 1
),
excluir AS ({_excluir(rebanca)})
SELECT
    EXTRACT(DAYOFWEEK FROM g.Fecha_Col) d,
    EXTRACT(HOUR FROM g.Fecha_Col) h,
    {sql_grupo('c.Operado_Por__c')} g,
    IFNULL(c.Operado_Por__c, '') o,
    COUNT(*) ges,
    COUNTIF({sql_contactado('g.Estado_Contacto__c')}) con
FROM gestiones g
INNER JOIN ({sql_campanas_unicas(intradia)}) c ON g.Contacto__c = c.Contacto__c
LEFT JOIN excluir e ON g.Contacto__c = e.Contacto__c
WHERE e.Contacto__c IS NULL
  AND {sql_permitido('c.Operado_Por__c')}
GROUP BY 1, 2, 3, 4
"""


def sql_graficas(anio: int) -> dict:
    desde = f"{anio}-01"
    return {
        "recaudo": f"""
SELECT mes m, dia_igual d, IFNULL(Operado_Por__c, '') o, {sql_grupo('Operado_Por__c')} g,
       ROUND(SUM(Valor_Pagos)) v
FROM `{P}.Tablas_Reporteria.Recaudo_Dias_Habiles_2`
WHERE mes >= '{desde}' AND {sql_permitido('Operado_Por__c')}
GROUP BY 1, 2, 3, 4""",
        "cierres": f"""
SELECT Mes m, Numero_Dia_Habil d, IFNULL(Operado_Por__c, '') o, {sql_grupo('Operado_Por__c')} g,
       SUM(COALESCE(Cierres, 0)) v
FROM `{P}.Tablas_Reporteria.Cierres_Dias_Habiles`
WHERE Mes >= '{desde}' AND {sql_permitido('Operado_Por__c')}
GROUP BY 1, 2, 3, 4""",
        "contactos": f"""
SELECT mes m, Numero_Dia_Habil d, IFNULL(Operado_Por__c, '') o, {sql_grupo('Operado_Por__c')} g,
       SUM(Contactos) v
FROM `{P}.Tablas_Reporteria.Contactos_Dias_Habiles`
WHERE mes >= '{desde}' AND {sql_permitido('Operado_Por__c')}
GROUP BY 1, 2, 3, 4""",
    }


def sql_intradia_operador_pago(client, meses, hoy: date) -> str:
    """Operador de cada cliente en el intradía de cada mes de `meses` y del mes
    anterior a cada uno, sin las filas PAZ_SALVO → mes, Contacto__c, op. Para
    devolverle el operador a un pago cuyo producto hoy está en PAZ_SALVO (ver
    sql_operador_pago)."""
    todos = sorted(set(meses) | {mes_anterior(m) for m in meses})
    partes = []
    for m in todos:
        intradia, _ = tablas_del_mes(client, m, hoy)
        partes.append(f"SELECT '{m}' mes, Contacto__c, ANY_VALUE(Operado_Por__c) op FROM {intradia} "
                      f"WHERE IFNULL(Operado_Por__c, 'PAZ_SALVO') != 'PAZ_SALVO' GROUP BY 2")
    return "\nUNION ALL\n".join(partes)


def sql_operador_pago(op_hoy: str, contacto: str, fecha: str, intr: str = "intr") -> tuple:
    """(expresión, joins) del operador de un pago. reporteMes es la foto de HOY: el
    cliente que terminó de pagar ya está en PAZ_SALVO (prohibido desde 26/11/2026) y
    sus pagos de meses pasados desaparecían (30/11/2026: oct 410 clientes con recaudo
    en vez de 1.154; nov 878 parecía +303 %). Si hoy está en PAZ_SALVO, el operador
    es el del intradía del mes del pago y, si ahí ya era PAZ_SALVO (la foto de
    octubre se tomó el 05/11), el del mes anterior, como en acuerdos.py.
    `intr` = CTE con sql_intradia_operador_pago."""
    joins = f"""
  LEFT JOIN {intr} op_i1 ON op_i1.Contacto__c = {contacto} AND op_i1.mes = FORMAT_DATE('%Y-%m', {fecha})
  LEFT JOIN {intr} op_i0 ON op_i0.Contacto__c = {contacto}
    AND op_i0.mes = FORMAT_DATE('%Y-%m', DATE_SUB(DATE_TRUNC({fecha}, MONTH), INTERVAL 1 MONTH))"""
    expr = f"IF({op_hoy} = 'PAZ_SALVO', COALESCE(op_i1.op, op_i0.op, {op_hoy}), IFNULL({op_hoy}, 'SIN ASIGNACION'))"
    return expr, joins


def sql_clientes_recaudo(client, desde: date, hasta_excl: date, hoy: date) -> str:
    """Clientes (Contacto__c) detrás del recaudo con fecha de pago en [desde,
    hasta_excl): mismos filtros con que se arma Recaudo_Dias_Habiles
    (RegistroPagoProducto, sin los canales de Produccion.Canal_Pagos_Excluir_Tableros,
    solo productos con Catalogo_Entidad > 0 en reporteMes, domingo → lunes) y sin
    operadores prohibidos; los pagos que RegistroPagoProducto aún no trae, de MySql
    (sql_registro_pago_producto). Cada cliente cuenta una vez por mes, en la fecha de
    su primer pago → f, g, o, n. El operador, el de reporteMes salvo PAZ_SALVO
    (sql_operador_pago)."""
    # Se lee desde el día anterior: el pago de un domingo cuenta el lunes (`desde`).
    meses = []
    m = mes_de(desde - timedelta(days=1))
    while inicio_mes(m) < hasta_excl:
        meses.append(m)
        m = mes_de(fin_mes(m) + timedelta(days=1))
    fecha = "SAFE_CAST(SUBSTR(a.Fecha_Pago__c, 1, 10) AS DATE)"
    op, joins = sql_operador_pago("prod.Operado_Por__c", "a.Contacto__c", fecha)
    return f"""
WITH prod AS (
  SELECT Oportunidad_Producto__c, ANY_VALUE(Operado_Por__c) Operado_Por__c
  FROM `{P}.Tablas_Reporteria.reporteMes` WHERE Catalogo_Entidad > 0 GROUP BY 1),
intr AS ({sql_intradia_operador_pago(client, meses, hoy)}),
pagos AS (
  SELECT a.Contacto__c, {op} Operado_Por__c, {fecha} fecha
  FROM ({sql_registro_pago_producto((desde - timedelta(days=1)).isoformat())}) a
  JOIN prod ON prod.Oportunidad_Producto__c = a.Oportunidad_Producto__c{joins}
  WHERE (LOWER(a.Canal__c) NOT IN (SELECT LOWER(Canal_Pago) FROM `{P}.Produccion.Canal_Pagos_Excluir_Tableros`)
         OR a.Canal__c IS NULL)
    AND a.Fecha_Pago__c < '{hasta_excl.isoformat()}'),
habil AS (
  SELECT Contacto__c, Operado_Por__c,
         IF(EXTRACT(DAYOFWEEK FROM fecha) = 1, DATE_ADD(fecha, INTERVAL 1 DAY), fecha) fecha
  FROM pagos WHERE fecha IS NOT NULL AND {sql_permitido('Operado_Por__c')}),
primero AS (
  SELECT ARRAY_AGG(STRUCT(fecha, Operado_Por__c) ORDER BY fecha LIMIT 1)[OFFSET(0)] p
  FROM habil GROUP BY Contacto__c, FORMAT_DATE('%Y-%m', fecha))
SELECT CAST(p.fecha AS STRING) f, {sql_grupo('p.Operado_Por__c')} g, p.Operado_Por__c o, COUNT(*) n
FROM primero WHERE p.fecha >= '{desde.isoformat()}' AND p.fecha < '{hasta_excl.isoformat()}' GROUP BY 1, 2, 3
"""


def clientes_recaudo_anio(client, hoy: date, refrescar=False) -> dict:
    """{mes: filas (f, g, o, n)} de clientes con recaudo del año. Los meses
    cerrados (~0,6 GB, leen los intradías del año) se guardan 6 h; el mes en curso, 3 min."""
    ini_anio, ini_mes = date(hoy.year, 1, 1), inicio_mes(mes_de(hoy))

    def por_mes(desde, hasta_excl):
        salida = {}
        for f in _filas(client, sql_clientes_recaudo(client, desde, hasta_excl, hoy)):
            salida.setdefault(f["f"][:7], []).append(f)
        return salida
    cerrados = (_guardado(("clientes_recaudo_cerrados", mes_de(hoy)), TTL_CERRADO,
                          lambda: por_mes(ini_anio, ini_mes), refrescar)
                if ini_mes > ini_anio else {})
    en_curso = _guardado(("clientes_recaudo", hoy), TTL_INICIO,
                         lambda: por_mes(ini_mes, hoy + timedelta(days=2)), refrescar, VENCIDO_INICIO)
    salida = {m: list(f) for m, f in cerrados.items()}
    for m, filas in en_curso.items():
        salida.setdefault(m, []).extend(filas)
    return salida


def sql_kpis_por_fecha(desde: date, hasta_excl: date) -> dict:
    """Recaudo (Recaudo_Dias_Habiles_2) por fecha calendario → f, g, o, v. Los
    contactos salen de agregado_mes y los acuerdos de acuerdos_performance."""
    d, h = desde.isoformat(), hasta_excl.isoformat()
    return {
        "recaudo": f"""
SELECT SUBSTR(Fecha_Pago__c, 1, 10) f, {sql_grupo('Operado_Por__c')} g, IFNULL(Operado_Por__c, '') o, ROUND(SUM(Valor_Pagos)) v
FROM `{P}.Tablas_Reporteria.Recaudo_Dias_Habiles_2`
WHERE SUBSTR(Fecha_Pago__c, 1, 10) >= '{d}' AND SUBSTR(Fecha_Pago__c, 1, 10) < '{h}' AND {sql_permitido('Operado_Por__c')}
GROUP BY 1, 2, 3""",
    }


def _sql_marcas(desde: date, hasta_excl: date) -> str:
    """Columnas con las marcas del embudo de cada cliente del intradía."""
    d, h = desde.isoformat(), hasta_excl.isoformat()
    contactado = f"({_rango_intradia('c.Fecha_Ultimo_contacto', desde, hasta_excl)})"
    venta = f"(c.Contacto__c IN ({sql_clientes_acuerdo_comite(desde, hasta_excl)}))"
    pagado = "(IFNULL(c.Recaudo_Mes_Actual, 0) > 0)"  # cierre = pago en el mes
    return f"""IFNULL({contactado}, FALSE) AS con,
        IFNULL({contactado} AND {venta}, FALSE) AS ven,
        IFNULL({contactado} AND {venta} AND {pagado}, FALSE) AS cie,
        IFNULL(c.Recaudo_Mes_Actual, 0) AS rec"""


def sql_embudo(intradia, rebanca, desde: date, hasta_excl: date) -> str:
    """Por grupo, operador y Estado_Contacto_Inicio_Mes: clientes, contactados en
    el mes, ventas, cierres (venta con pago), recaudo y próximos a perderse
    (último contacto hace MESES_PARA_PERDERSE meses, en ese mes)."""
    prox = inicio_mes(mes_menos(mes_de(desde), MESES_PARA_PERDERSE))
    prox_fin = fin_mes(mes_de(prox)) + timedelta(days=1)
    return f"""
WITH excluir AS ({_excluir(rebanca)}),
base AS (
    SELECT {sql_grupo('c.Operado_Por__c')} g, IFNULL(c.Operado_Por__c, '') o,
           IFNULL(c.Estado_Contacto_Inicio_Mes, 'SIN_ESTADO') e,
           {_sql_marcas(desde, hasta_excl)},
           IFNULL({_rango_intradia('c.Fecha_Ultimo_contacto', prox, prox_fin)}, FALSE) AS prox
    FROM ({sql_campanas_unicas(intradia)}) c
    LEFT JOIN excluir x ON c.Contacto__c = x.Contacto__c
    WHERE x.Contacto__c IS NULL
      AND {sql_permitido('c.Operado_Por__c')}
)
SELECT g, o, e, COUNT(*) base, COUNTIF(con) con, COUNTIF(ven) ven, COUNTIF(cie) cie,
       ROUND(SUM(IF(con, rec, 0))) rec_con, ROUND(SUM(IF(cie, rec, 0))) rec_cie, COUNTIF(prox) prox
FROM base
GROUP BY 1, 2, 3
"""


def sql_proximos(intradia, rebanca, desde: date) -> str:
    """Clientes próximos a perderse (último contacto hace MESES_PARA_PERDERSE meses)
    con los datos básicos del intradía."""
    prox = inicio_mes(mes_menos(mes_de(desde), MESES_PARA_PERDERSE))
    prox_fin = fin_mes(mes_de(prox)) + timedelta(days=1)
    return f"""
WITH excluir AS ({_excluir(rebanca)})
SELECT c.Contacto__c, c.NombreCompleto, {sql_grupo('c.Operado_Por__c')} AS Grupo, c.Operado_Por__c,
       c.Entidad_principal, c.Saldo_Capital_cliente, c.Saldo_Total_cliente, c.Altura_mora, c.Dias_Mora,
       c.Estado_Contacto_Inicio_Mes, c.localizado_historico,
       DATETIME(c.Fecha_Ultimo_contacto) AS Fecha_Ultimo_contacto, c.Canal_Ult_Contacto,
       DATETIME(c.Fecha_Primer_contacto) AS Fecha_Primer_contacto,
       c.Fecha_ultima_gestion, c.ult_gestion, c.Num_Barridos_mes,
       c.Telefono_1, c.Telefono_2, c.Telefono_3, c.email_1,
       c.Dia_Recomendado, c.Hora_Recomendado, c.Nivel_t, c.Nivel_p,
       c.Mejor_Oferta, c.Mejor_Descuento, c.Mejor_cuota, c.Mejor_Plazo, c.Ciudad
FROM ({sql_campanas_unicas(intradia)}) c
LEFT JOIN excluir x ON c.Contacto__c = x.Contacto__c
WHERE x.Contacto__c IS NULL
  AND {sql_permitido('c.Operado_Por__c')}
  AND {_rango_intradia('c.Fecha_Ultimo_contacto', prox, prox_fin)}
ORDER BY Grupo, c.Operado_Por__c, c.Saldo_Capital_cliente DESC
"""


def sql_crear_foto() -> str:
    columnas = ",\n    ".join(f"{c} {t}" for c, t in COLUMNAS_FOTO)
    return f"""
CREATE TABLE IF NOT EXISTS `{TABLA_FOTO}` (
    {columnas},
    Fecha_Foto TIMESTAMP
)
PARTITION BY Fecha_Gestion"""


def sql_tomar_foto(intradia, rebanca, dia: date) -> str:
    # La foto (23:55 o al arrancar, a veces días después) va por gestiones, no por el intradía:
    # a esa hora el intradía aún no trae lo de la tarde y la foto quedaría corta para siempre. Ya
    # cerrado el día, las gestiones dan los mismos clientes que el intradía (ver sql_filas).
    filas = sql_filas(intradia, rebanca, inicio_mes(mes_de(dia)), dia + timedelta(days=1))
    return f"""
DELETE FROM `{TABLA_FOTO}` WHERE Fecha_Gestion = DATE '{dia.isoformat()}';
INSERT INTO `{TABLA_FOTO}` ({_NOMBRES_FOTO}, Fecha_Foto)
SELECT {_NOMBRES_FOTO}, CURRENT_TIMESTAMP()
FROM ({filas})
WHERE Fecha_Gestion = DATE '{dia.isoformat()}';
"""


# ─────────────────────────────────────────────────────────────────────────────
# Lectura de BigQuery (con caché en memoria)
# ─────────────────────────────────────────────────────────────────────────────

_cache = {}
_candado = threading.Lock()
_en_curso = set()
_candados_clave = {}
TTL_VIVO = 600        # mes en curso y gráficas: 10 minutos
TTL_CERRADO = 6 * 3600  # meses cerrados: cambian poco
TTL_INICIO = 180      # Inicio con las reglas del comité: lo más fresco posible (3 minutos)
VENCIDO_INICIO = 1800  # vencido hace menos de 30 min: se muestra al instante y se recalcula por detrás


def _guardado(clave, ttl, calcular, refrescar=False, vencido_max=0):
    """Valor guardado ttl segundos. vencido_max (como agentes._guardado): si venció
    hace menos de eso, se devuelve lo guardado al instante y se recalcula por
    detrás, una sola vez; los pedidos que llegan juntos sin nada guardado esperan
    un mismo cálculo (29/10/2026: Inicio esperaba ~15 s cada vez que vencía). Desde
    29/10/2026 eso vale para toda clave, también sin vencido_max: dos pedidos juntos
    (la página y el recálculo del Ciclo, dos pestañas) corrían la misma consulta dos
    veces. Con refrescar, lo que otro pedido terminó después de llegar este ya sirve."""
    pedido = time.time()
    with _candado:
        g = _cache.get(clave)
        edad = pedido - g[0] if g else None
        if g and not refrescar and edad < ttl:
            return g[1]
        if g and not refrescar and edad < ttl + vencido_max:
            if clave not in _en_curso:
                _en_curso.add(clave)
                threading.Thread(target=_recalcular, args=(clave, calcular), daemon=True).start()
            return g[1]
        candado = _candados_clave.setdefault(clave, threading.Lock())
    with candado:
        with _candado:
            g = _cache.get(clave)
            if g and ((not refrescar and time.time() - g[0] < ttl) or (refrescar and g[0] >= pedido)):
                return g[1]   # otro pedido lo acaba de calcular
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
        logging.getLogger(__name__).exception("Contacto: no se pudo actualizar %s por detrás", clave)
    finally:
        with _candado:
            _en_curso.discard(clave)


def limpiar_cache():
    with _candado:
        _cache.clear()


def _filas(client, sql: str) -> list:
    """Filas como dicts con números de Python (sin Decimal ni NaN)."""
    salida = []
    for fila in client.query(sql).result():
        d = {}
        for k, v in fila.items():
            if v is None or isinstance(v, (str, int)):
                d[k] = v
            elif isinstance(v, (date, datetime)):
                d[k] = v.isoformat()
            else:
                d[k] = float(v)
        salida.append(d)
    return salida


def _existe(client, tabla: str) -> bool:
    def calcular():
        try:
            client.get_table(tabla)
            return True
        except Exception:
            return False
    return _guardado(("existe", tabla), TTL_CERRADO, calcular)


def tablas_del_mes(client, mes: str, hoy: date) -> tuple:
    """(intradía, rebancarización) del mes: las vivas para el mes en curso,
    las de Tablas_Mensuales para meses cerrados (si aún no existen, las vivas)."""
    vivas = (f"`{P}.Campanas.Campanas_intradia`", f"`{P}.Tablas_Reporteria.Intradia_Prog_Rebancarizacion`")
    if mes >= mes_de(hoy):
        return vivas
    s = mes.replace("-", "_")
    intradia = f"{P}.Tablas_Mensuales.Campanas_intradia_{s}"
    rebanca = f"{P}.Tablas_Mensuales.Intradia_Prog_Rebancarizacion_{s}"
    if not _existe(client, intradia):
        return vivas
    return f"`{intradia}`", (f"`{rebanca}`" if _existe(client, rebanca) else None)


def _foto_existe(client) -> bool:
    return _existe(client, TABLA_FOTO)


def sql_filas_mes(client, mes: str, hoy: date, hoy_por_intradia=False) -> str:
    """hoy_por_intradia: los contactos de hoy por el intradía (Performance e Inicio); sin él
    (Resultado del marcador), por gestiones."""
    intradia, rebanca = tablas_del_mes(client, mes, hoy)
    desde = inicio_mes(mes)
    if mes == mes_de(hoy):
        if _foto_existe(client):
            return sql_filas_con_fotos(intradia, rebanca, desde, hoy, hoy_por_intradia)
        return sql_filas(intradia, rebanca, desde, hoy + timedelta(days=1), hoy if hoy_por_intradia else None)
    return sql_filas(intradia, rebanca, desde, fin_mes(mes) + timedelta(days=1))


# Hora (Colombia) de la carga del intradía con que se calculó cada dato guardado: el rótulo
# de Diario, Gráficas, Cartera y Alertas muestra esa hora, no la de la recarga de la página.
_INTRADIA_USADO = {}


def _hora_tabla(client, tabla: str) -> str:
    """Última modificación de la tabla (metadatos: gratis) en hora Colombia, dd/mm/aaaa HH:MM."""
    t = client.get_table(tabla.strip("`"))
    return t.modified.astimezone(pytz.timezone(TZ)).strftime("%d/%m/%Y %H:%M") if t.modified else ""


def _anotar_intradia(clave, client, mes: str, hoy: date, calcular):
    """calcular() anotando la hora del intradía que lee; se toma antes de la consulta, así el
    rótulo nunca dice una carga más nueva que la de los datos."""
    def envuelto():
        try:
            hora = _hora_tabla(client, tablas_del_mes(client, mes, hoy)[0])
        except Exception as e:
            logging.getLogger(__name__).warning("Contacto: no se pudo leer la hora del intradía (%s)", e)
            hora = ""
        valor = calcular()
        with _candado:
            _INTRADIA_USADO[clave] = hora
        return valor
    return envuelto


def _clave_agregado(mes: str, hoy: date) -> tuple:
    return ("agregado", mes, hoy if mes != mes_de(hoy) else None)


def _clave_clientes(mes: str, hasta: date) -> tuple:
    return ("clientes", mes, hasta)


def hora_intradia(mes: str, hoy: date, de="agregado") -> str:
    """Hora de la carga del intradía con que se calcularon los datos del mes que se muestran
    (de="agregado": Diario, Gráficas, Alertas; "clientes": Cartera); "" si no se sabe."""
    clave = (_clave_clientes(mes, min(hoy, fin_mes(mes))) if de == "clientes" else _clave_agregado(mes, hoy))
    with _candado:
        return _INTRADIA_USADO.get(clave, "")


def agregado_mes(client, mes: str, hoy: date, refrescar=False) -> list:
    """Filas (f, h, g, o, t, n) del mes."""
    vivo = mes == mes_de(hoy)
    clave = _clave_agregado(mes, hoy)
    return _guardado(clave, TTL_VIVO if vivo else TTL_CERRADO,
                     _anotar_intradia(clave, client, mes, hoy,
                                      lambda: _filas(client, sql_agregado(sql_filas_mes(client, mes, hoy, True)))),
                     refrescar and vivo)


def hora_corte(filas, hoy: date, hora: int) -> int:
    """Hora hasta la que se comparan los contactos de hoy (Hoy vs lo que viene, día en curso).
    Desde el 04/12/2026 hoy suma Salesforce (llega cada hora a las :15), así que el corte casi
    siempre es la hora actual; queda para cuando Salesforce también se atrase. Antes los de hoy
    salían solo del intradía, que va detrás de la hora actual hasta que recalcula. Se
    compara hasta la hora del último contacto de hoy que trae, CON esa hora (el intradía la trae
    hasta su corte; 27/11/2026 a las 10:46 traía hasta las 7:59 y sin ella hoy daba 0), no hasta
    la hora actual: si no, hoy salía bajo contra días que sí tienen esas horas. Si el intradía
    ya llega a la hora actual, esa hora va a medias y no entra (como antes con las gestiones).
    Devuelve el tope exclusivo: se cuentan las horas h < hora_corte."""
    horas = [f["h"] for f in filas if f["f"] == hoy.isoformat() and f["h"] is not None]
    if not horas:
        return hora
    ultima = max(horas)
    return hora if ultima >= hora else ultima + 1


def filas_detalle(client, mes: str, hoy: date) -> list:
    """Filas completas (una por contacto × día × asesor) para el Excel."""
    return _filas(client, sql_filas_mes(client, mes, hoy, True) + "\nORDER BY Fecha_Gestion, OPERADOR, Operado_Por__c, Contacto__c")


def contactos_mes(client, mes: str, hoy: date, grupo="", operador="", dia=None) -> list:
    """Contactos de la tabla diaria (uno por cliente × día) con su gestión, para el
    Excel; con dia, solo los de ese día. El tipo de contacto necesita el mes entero,
    así que las filas se arman con todo el mes y se filtra después."""
    desde, hasta = (dia, dia + timedelta(days=1)) if dia else (inicio_mes(mes), _hasta_mes(mes, hoy))
    return _filas(client, sql_contactos_gestion(sql_filas_mes(client, mes, hoy, True), desde, hasta, grupo, operador))


def clientes_mes(client, mes: str, hoy: date, hasta=None, refrescar=False) -> list:
    intradia, rebanca = tablas_del_mes(client, mes, hoy)
    hasta = hasta or min(hoy, fin_mes(mes))
    vivo = mes == mes_de(hoy)
    clave = _clave_clientes(mes, hasta)
    # Hasta hoy en el mes en curso: los contactados de hoy, por el intradía (como Diario).
    dia_intradia = hoy if vivo and hasta == hoy else None
    return _guardado(clave, TTL_VIVO if vivo else TTL_CERRADO,
                     _anotar_intradia(clave, client, mes, hoy,
                                      lambda: _filas(client, sql_clientes(intradia, rebanca, inicio_mes(mes),
                                                                          hasta + timedelta(days=1), dia_intradia))),
                     refrescar and vivo)


def semana_hora_mes(client, mes: str, hoy: date, refrescar=False) -> list:
    intradia, rebanca = tablas_del_mes(client, mes, hoy)
    hasta = min(hoy, fin_mes(mes))
    vivo = mes == mes_de(hoy)
    return _guardado(("semana_hora", mes, hasta), TTL_VIVO if vivo else TTL_CERRADO,
                     lambda: _filas(client, sql_semana_hora(intradia, rebanca, inicio_mes(mes), hasta + timedelta(days=1))),
                     refrescar and vivo)


def series_graficas(client, hoy: date, refrescar=False) -> dict:
    def calcular():
        sqls = sql_graficas(hoy.year)
        with ThreadPoolExecutor(max_workers=3) as ex:
            futuros = {k: ex.submit(_filas, client, s) for k, s in sqls.items()}
            return {k: f.result() for k, f in futuros.items()}
    return _guardado(("graficas", hoy), TTL_VIVO, calcular, refrescar)


def _hasta_mes(mes: str, hoy: date) -> date:
    """Día siguiente al último día con datos del mes (hoy incluido)."""
    return min(hoy, fin_mes(mes)) + timedelta(days=1)


def kpis_por_fecha(client, hoy: date, refrescar=False) -> dict:
    """{kpi: filas (f, g, o, v)} de contactos, ventas y recaudo por fecha, desde
    7 días antes del inicio del mes (para comparar con el mismo día de la semana).
    Contactos = todos los días-cliente contactados (nuevo localizado + contacto
    mes + recontacto mes), como el detalle de operadores."""
    mes = mes_de(hoy)
    desde, hasta = inicio_mes(mes) - timedelta(days=7), hoy + timedelta(days=1)

    def calcular():
        sqls = sql_kpis_por_fecha(desde, hasta)
        return {k: _filas(client, s) for k, s in sqls.items()}
    datos = dict(_guardado(("kpis_fecha", hoy), TTL_VIVO, calcular, refrescar))
    contactos = agregado_mes(client, mes_anterior(mes), hoy) + agregado_mes(client, mes, hoy, refrescar)
    datos["contactos"] = [{"f": f["f"], "g": f["g"], "o": f["o"], "v": f["n"]} for f in contactos if f["f"] >= desde.isoformat()]
    acuerdos = acuerdos_performance(client, hoy, refrescar)
    ventas = [f for m in (mes_anterior(mes), mes) for f in acuerdos.get(m, []) if f["f"] >= desde.isoformat()]
    datos["ventas"] = [{"f": f["f"], "g": f["g"], "o": f["o"], "v": f["n"]} for f in ventas]
    datos["valor_acuerdos"] = [{"f": f["f"], "g": f["g"], "o": f["o"], "v": f.get("valor") or 0} for f in ventas]
    return datos


def embudo_mes(client, mes: str, hoy: date, refrescar=False) -> list:
    """Filas (g, o, e, base, con, ven, cie, rec_con, rec_cie, prox) del mes."""
    intradia, rebanca = tablas_del_mes(client, mes, hoy)
    vivo = mes == mes_de(hoy)
    return _guardado(("embudo", mes, None if vivo else hoy), TTL_VIVO if vivo else TTL_CERRADO,
                     lambda: _filas(client, sql_embudo(intradia, rebanca, inicio_mes(mes), _hasta_mes(mes, hoy))),
                     refrescar and vivo)


def proximos_a_perderse(client, mes: str, hoy: date) -> list:
    intradia, rebanca = tablas_del_mes(client, mes, hoy)
    return _filas(client, sql_proximos(intradia, rebanca, inicio_mes(mes)))


# ─────────────────────────────────────────────────────────────────────────────
# Fotos diarias
# ─────────────────────────────────────────────────────────────────────────────

def asegurar_tabla_foto(client) -> None:
    client.query(sql_crear_foto()).result()
    with _candado:
        _cache.pop(("existe", TABLA_FOTO), None)


def dias_con_foto(client, desde: date, hasta: date) -> set:
    sql = (f"SELECT DISTINCT Fecha_Gestion FROM `{TABLA_FOTO}` "
           f"WHERE Fecha_Gestion BETWEEN DATE '{desde.isoformat()}' AND DATE '{hasta.isoformat()}'")
    return {fila[0] for fila in client.query(sql).result()}


def tomar_foto(client, dia: date, hoy: date) -> None:
    """Guarda (o reemplaza) la foto del día. Usa las tablas vivas: la foto se toma
    mientras el mes del día sigue en curso (o justo al cerrarlo)."""
    intradia, rebanca = tablas_del_mes(client, mes_de(dia), dia)
    client.query(sql_tomar_foto(intradia, rebanca, dia)).result()
    with _candado:
        for clave in [k for k in _cache if k[0] == "agregado" and k[1] == mes_de(dia)]:
            _cache.pop(clave, None)


def completar_fotos(client, hoy: date, incluir_hoy=False) -> list:
    """Toma las fotos que falten desde el inicio del mes (o desde ayer, si ayer
    era del mes anterior) hasta ayer; con incluir_hoy también la de hoy."""
    asegurar_tabla_foto(client)
    ayer = hoy - timedelta(days=1)
    desde = min(inicio_mes(mes_de(hoy)), ayer)
    tomadas = dias_con_foto(client, desde, hoy)
    faltan = []
    dia = desde
    while dia <= ayer:
        if dia not in tomadas:
            faltan.append(dia)
        dia += timedelta(days=1)
    if incluir_hoy:
        faltan.append(hoy)
    for dia in faltan:
        tomar_foto(client, dia, hoy)
    return faltan


# ─────────────────────────────────────────────────────────────────────────────
# Cálculos puros (sin BigQuery)
# ─────────────────────────────────────────────────────────────────────────────

def _filtrar(filas, grupo="", operador=""):
    return [f for f in filas if (not grupo or f.get("g") == grupo) and (not operador or f.get("o") == operador)]


def variacion(actual, referencia):
    if actual is None or not referencia:
        return None
    return actual / referencia - 1


def nivel(var, mayor_es_mejor=True):
    if var is None:
        return "flat"
    v = var if mayor_es_mejor else -var
    if v <= UMBRAL_CRITICO:
        return "crit"
    if v <= UMBRAL_ATENCION:
        return "warn"
    if v >= UMBRAL_BUENO:
        return "good"
    return "flat"


def tabla_por_fecha(datos: dict, mes: str, hoy: date, grupo="", operador="", habiles_de=dias_habiles) -> dict:
    """Contactos, ventas y recaudo de cada fecha del mes contra el día hábil
    anterior, el mismo día de la semana anterior y el promedio de los días
    hábiles cerrados del mes (hoy no entra: va en curso).
    datos: {kpi: filas (f, g, o, v)}."""
    por = {}
    for k, filas in datos.items():
        por[k] = {}
        for f in _filtrar(filas, grupo, operador):
            if f.get("f"):
                d = str(f["f"])[:10]
                por[k][d] = por[k].get(d, 0) + (f.get("v") or 0)
    habiles = {d.isoformat() for d in habiles_de(mes)}
    ini, fin = inicio_mes(mes).isoformat(), min(hoy, fin_mes(mes)).isoformat()
    fechas = sorted({d for v in por.values() for d in v if ini <= d <= fin})
    cerrados = [d for d in fechas if d in habiles and d < hoy.isoformat()]
    promedio = {k: (sum(por[k].get(d, 0) for d in cerrados) / len(cerrados)) if cerrados else None for k in por}
    filas, previo = [], None
    for d in fechas:
        semana = (date.fromisoformat(d) - timedelta(days=7)).isoformat()
        fila = {"fecha": d, "habil": d in habiles, "en_curso": d == hoy.isoformat()}
        for k in por:
            v = por[k].get(d, 0)
            ant = por[k].get(previo, 0) if previo else None
            sem = por[k].get(semana, 0)  # los datos traen desde 7 días antes del mes
            fila[k] = {"v": v, "ant": ant, "sem": sem, "prom": promedio[k],
                       "var_ant": variacion(v, ant), "var_sem": variacion(v, sem), "var_prom": variacion(v, promedio[k])}
        filas.append(fila)
        if d in habiles:
            previo = d
    return {"filas": filas, "promedio": promedio, "dias_promedio": len(cerrados)}


def tabla_diaria(filas) -> list:
    """Fecha, tipos en columnas, total, únicos diarios, únicos acumulados y % recontacto."""
    por_dia = {}
    for f in filas:
        d = por_dia.setdefault(f["f"], {t: 0 for t in TIPOS})
        d[f["t"]] += f["n"]
    salida, acum, habiles = [], 0, {}
    for fecha in sorted(por_dia):
        d = por_dia[fecha]
        mes = fecha[:7]
        if mes not in habiles:
            habiles[mes] = {x.isoformat() for x in dias_habiles(mes)}
        total = sum(d.values())
        unicos = d["Nuevo_Localizado"] + d["Contacto_Mes"]
        acum += unicos
        rec = d["Recontacto_Mes"]
        salida.append({
            "fecha": fecha, "habil": fecha in habiles[mes], **d, "total": total, "unicos": unicos, "unicos_acum": acum,
            "pct_recontacto": (rec / total) if rec and total else None,
        })
    return salida


def acumulado_hasta(historico, m: str, dia: int, grupo="", operador="") -> int:
    """Contactos de Contactos_Dias_Habiles del mes m hasta su día hábil 'dia'."""
    return sum(f["v"] or 0 for f in _filtrar(historico, grupo, operador)
               if f["m"] == m and f["d"] is not None and int(f["d"]) <= dia)


def ultimo_dia_con_dato(historico, m: str) -> int:
    return max((int(f["d"]) for f in historico if f["m"] == m and f["d"] is not None and f["v"]), default=0)


def comparativo(historico, mes: str, hoy: date, grupo="", operador="", habiles_de=dias_habiles) -> dict:
    """Contacto del mes elegido vs mes anterior y vs mejor mes del año con los
    mismos días hábiles antes del cierre, y vs el mejor mes total. Todo sale de
    Contactos_Dias_Habiles (historico: filas m, d, o, g, v). Como la tabla va con
    rezago, el cruce se hace en el último día hábil con dato del mes elegido;
    'restantes' sigue contando desde hoy."""
    ref = min(hoy, fin_mes(mes))
    hab = habiles_de(mes)
    pos = posicion_habil(hab, ref)
    restantes = len(hab) - pos
    dia_dato = min(pos, ultimo_dia_con_dato(historico, mes)) or pos
    restantes_cruce = len(hab) - dia_dato
    actual = acumulado_hasta(historico, mes, dia_dato, grupo, operador)
    meses = {f["m"] for f in historico}

    def punto(m):
        hab_m = habiles_de(m)
        k = len(hab_m) - restantes_cruce
        if m not in meses or k < 1:
            return None, None
        return acumulado_hasta(historico, m, k, grupo, operador), hab_m[k - 1].isoformat()

    ant = mes_anterior(mes)
    v_ant, f_ant = punto(ant)
    otros = sorted(m for m in meses if m != mes and m[:4] == mes[:4] and m < mes_de(hoy))
    mejor_punto = mejor_total = None
    for m in otros:
        v, f = punto(m)
        if v is not None and (mejor_punto is None or v > mejor_punto["valor"]):
            mejor_punto = {"mes": m, "valor": v, "fecha": f}
        tot = acumulado_hasta(historico, m, 99, grupo, operador)
        if mejor_total is None or tot > mejor_total["valor"]:
            mejor_total = {"mes": m, "valor": tot}
    fecha_dato = hab[dia_dato - 1] if 1 <= dia_dato <= len(hab) else ref
    return {
        "actual": actual, "fecha": fecha_dato.isoformat(), "fecha_cierre": hab[-1].isoformat() if hab else None,
        "dias_habiles": len(hab), "dia_habil": pos, "restantes": restantes,
        "dia_dato": dia_dato, "restantes_cruce": restantes_cruce,
        "anterior": {"mes": ant, "valor": v_ant, "fecha": f_ant, "var": variacion(actual, v_ant)},
        "mejor_mismo_punto": mejor_punto and {**mejor_punto, "var": variacion(actual, mejor_punto["valor"])},
        "mejor_total": mejor_total and {**mejor_total, "var": variacion(actual, mejor_total["valor"])},
        "proyeccion": round(actual / dia_dato * len(hab)) if dia_dato else None,
    }


# ── Meta de contacto (la del comité) ─────────────────────────────────────────
# Meta_Contacto de resumen_embudo_historico_Total = Contacto_unique de
# Meta_embudo_historica (validado 26/11/2026: 20.812 hasta el 25/11 en las dos).
# Meta_embudo_historica trae el mes en curso completo (también los días que faltan);
# para los meses cerrados queda _Total (desde 08/2026). Los prohibidos tienen meta 0.

def sql_metas_contacto(mes: str) -> str:
    """Meta de contacto único por día y operador del mes → f, o, g, meta, fuente."""
    filtro_mes = lambda col: f"SUBSTR(CAST({col} AS STRING), 1, 7) = '{mes}'"
    return f"""
SELECT SUBSTR(CAST(Fecha AS STRING), 1, 10) f, IFNULL(Operado_Por__c, '') o, {sql_grupo('Operado_Por__c')} g,
       SUM(IFNULL(Contacto_unique, 0)) meta, SUM(IFNULL(Contacto_Nuevo, 0)) meta_nuevo, 'metas' fuente
FROM `{P}.Tablas_Reporteria.Meta_embudo_historica`
WHERE {filtro_mes('Fecha')} AND {sql_permitido('Operado_Por__c')}
GROUP BY 1, 2, 3
UNION ALL
SELECT SUBSTR(CAST(Fecha AS STRING), 1, 10) f, IFNULL(operado_por__c, '') o, {sql_grupo('operado_por__c')} g,
       SUM(IFNULL(Meta_Contacto, 0)) meta, SUM(IFNULL(Meta_Localizados, 0)) meta_nuevo, 'total' fuente
FROM `{P}.Tablas_Reporteria.resumen_embudo_historico_Total`
WHERE {filtro_mes('Fecha')} AND {sql_permitido('operado_por__c')}
GROUP BY 1, 2, 3"""


def metas_contacto(client, mes: str, hoy: date, refrescar=False) -> list:
    """Filas f, o, g, meta del mes: de Meta_embudo_historica si las trae (mes en curso,
    con los días que faltan), si no de _Total (meses cerrados)."""
    def calcular():
        filas = _filas(client, sql_metas_contacto(mes))
        de_metas = [f for f in filas if f["fuente"] == "metas" and f["meta"]]
        elegidas = de_metas or [f for f in filas if f["fuente"] == "total"]
        return [{"f": f["f"], "o": f["o"], "g": f["g"], "meta": f["meta"] or 0, "meta_nuevo": f["meta_nuevo"] or 0}
                for f in elegidas]
    ttl = TTL_VIVO if mes >= mes_de(hoy) else TTL_CERRADO
    return _guardado(("metas_contacto_v2", mes), ttl, calcular, refrescar)


def cumplimiento_meta(metas, actual, fecha_dato: str, grupo="", operador="", hoy: date = None,
                      clave="meta") -> dict:
    """Contactos del mes contra la meta del comité hasta la misma fecha del dato
    (como % cumplimiento de Cumplimiento: valor / meta acumulada al mismo corte).
    Contactos_Dias_Habiles se arma de madrugada y puede traer unos pocos contactos
    de hoy (26/11/2026: 2 de hoy a las 5 a. m.): la meta llega como mucho hasta ayer,
    como el "a la fecha" del comité; si no, hoy sumaba la meta del día entero."""
    if hoy is not None and fecha_dato >= hoy.isoformat():
        fecha_dato = (hoy - timedelta(days=1)).isoformat()
    filas = _filtrar(metas, grupo, operador)
    meta_acum = sum(f.get(clave) or 0 for f in filas if f["f"] <= fecha_dato)
    meta_mes = sum(f.get(clave) or 0 for f in filas)
    return {
        "meta_acum": meta_acum, "meta_mes": meta_mes, "fecha": fecha_dato,
        "pct": (actual / meta_acum) if meta_acum and actual is not None else None,
        "pct_mes": (actual / meta_mes) if meta_mes and actual is not None else None,
        "dif": (actual - meta_acum) if meta_acum and actual is not None else None,
        "falta_mes": max(0, meta_mes - (actual or 0)) if meta_mes else None,
    }


def sql_nuevos_primer_contacto(intradia: str, mes: str) -> str:
    """Nuevos localizados del mes SOLO por Fecha_Primer_contacto del intradía (hesanchez
    26/11/2026): sin filtro de operadores prohibidos (cuentan PAZ_SALVO y demás), ni de
    rebancarización, ni de pago, ni de gestión contactada del mes → f, o, g, t, n."""
    return f"""
SELECT CAST(DATE(Fecha_Primer_contacto) AS STRING) f, IFNULL(Operado_Por__c, '') o,
       {sql_grupo('Operado_Por__c')} g, 'Nuevo_Localizado' t, COUNT(DISTINCT Contacto__c) n
FROM {intradia}
WHERE FORMAT_DATE('%Y-%m', DATE(Fecha_Primer_contacto)) = '{mes}'
GROUP BY 1, 2, 3"""


def nuevos_primer_contacto(client, mes: str, hoy: date, refrescar=False) -> list:
    """Filas f, o, g, t, n de nuevos localizados por fecha de primer contacto: el intradía
    vivo en el mes en curso, la foto Tablas_Mensuales.Campanas_intradia_AAAA_MM en los
    cerrados (~0,02 GB por mes)."""
    intradia, _ = tablas_del_mes(client, mes, hoy)
    vivo = mes == mes_de(hoy)
    return _guardado(("nuevos_primer_contacto", mes), TTL_VIVO if vivo else TTL_CERRADO,
                     lambda: _filas(client, sql_nuevos_primer_contacto(intradia, mes)), refrescar and vivo)


def nuevos_vs_historico(por_mes: dict, mes: str, hoy: date, metas=None, grupo="", operador="",
                        habiles_de=dias_habiles) -> dict:
    """Nuevos localizados del mes contra el mes anterior y el mejor mes del año, cortados
    con los mismos días hábiles que faltan para el cierre (nuevos_comparados, la regla del
    Inicio), con la fecha de cada corte, la meta del comité (Contacto_Nuevo) y el detalle
    por grupo (todos los operadores). por_mes: {mes: filas de nuevos_primer_contacto sin filtrar}."""
    ref = min(hoy, fin_mes(mes))
    hab = habiles_de(mes)
    restantes = len(hab) - posicion_habil(hab, ref)
    filtrado = {m: _filtrar(f, grupo, operador) for m, f in por_mes.items()}
    r = nuevos_comparados(filtrado, mes, ref, habiles_de)

    def corte(m):
        c = fecha_con_mismos_restantes(habiles_de(m), restantes) if m else None
        return c.isoformat() if c else None

    if r["anterior"]:
        r["anterior"]["fecha"] = corte(r["anterior"]["mes"])
    if r["mejor"]:
        r["mejor"]["fecha"] = corte(r["mejor"]["mes"])
    grupos = []
    for g in GRUPOS:
        x = nuevos_comparados({m: _filtrar(f, g) for m, f in por_mes.items()}, mes, ref, habiles_de)
        if x["actual"] or x["anterior"]["valor"]:
            v_ant = x["anterior"]["valor"]
            grupos.append({"grupo": g, "actual": x["actual"], "anterior": v_ant,
                           "delta": None if v_ant is None else x["actual"] - v_ant, "var": x["anterior"]["var"]})
    # Todos los meses al mismo corte (faltando los mismos días hábiles) y su total del mes.
    meses = []
    for m in sorted(filtrado, reverse=True):
        c = ref if m == mes else fecha_con_mismos_restantes(habiles_de(m), restantes)
        al_corte = nuevos_hasta(filtrado[m], c.isoformat()) if c else None
        total = nuevos_hasta(filtrado[m], fin_mes(m).isoformat())
        meses.append({"mes": m, "corte": c.isoformat() if c else None, "al_corte": al_corte,
                      "total": total, "cerrado": m < mes_de(hoy),
                      "dif": None if m == mes or al_corte is None else r["actual"] - al_corte,
                      "var": None if m == mes else variacion(r["actual"], al_corte)})
    r.update(restantes=restantes, fecha_actual=ref.isoformat(), por_grupo=grupos, meses=meses,
             meta=cumplimiento_meta(metas or [], r["actual"], ref.isoformat(), grupo, operador, hoy, clave="meta_nuevo"))
    return r


# ─────────────────────────────────────────────────────────────────────────────
# Inicio: los 4 cuadros del mes (nuevos localizados, contacto, ventas, recaudo)
# ─────────────────────────────────────────────────────────────────────────────

def comparar_con_meses(actual, puntos: dict, mes: str) -> dict:
    """'actual' contra el mes anterior y contra el mejor mes cerrado del mismo año.
    puntos: {mes: valor de ese mes al mismo punto del mes}."""
    ant = mes_anterior(mes)
    v_ant = puntos.get(ant)
    otros = {m: v for m, v in puntos.items() if m < mes and m[:4] == mes[:4] and v is not None}
    m_mejor = max(otros, key=otros.get) if otros else None
    return {
        "actual": actual,
        "anterior": {"mes": ant, "valor": v_ant, "var": variacion(actual, v_ant)},
        "mejor": m_mejor and {"mes": m_mejor, "valor": otros[m_mejor], "var": variacion(actual, otros[m_mejor])},
    }


def puntos_mismos_restantes(series: dict, restantes: int, mes: str) -> dict:
    """Valor acumulado de cada mes cuando le faltaban 'restantes' días hábiles para el
    cierre, como hoy al mes en curso (eje de serie_grafica: una posición por día hábil).
    Toda comparación del Inicio va así, «faltando los mismos días para el cierre»
    (jcdelgadillo 16/12/2026; antes estos cuadros iban por el mismo día hábil desde el 1,
    que con meses de distinto largo daba otra fecha: 16 dic ↔ 18 nov en vez de 14 nov).
    El mes en curso va con lo que lleva; un mes más corto que lo que falta queda fuera."""
    salida = {}
    for m, s in series.items():
        if not s:
            continue
        if m == mes:
            salida[m] = s[-1]
            continue
        k = len(s) - max(0, restantes)
        if k >= 1:
            salida[m] = s[k - 1]
    return salida


def nuevos_hasta(filas, fecha_iso: str) -> int:
    """Nuevos localizados de las filas de agregado_mes hasta 'fecha_iso' (incluida)."""
    return sum(f["n"] for f in filas if f["t"] == "Nuevo_Localizado" and f["f"] <= fecha_iso)


def nuevos_comparados(por_mes: dict, mes: str, hoy: date, habiles_de=dias_habiles) -> dict:
    """Nuevos localizados del mes contra el mes anterior y el mejor mes del año,
    cada uno cortado con los mismos días hábiles que le faltan hoy al cierre, y lo
    que trajo cada día hábil del mes (un domingo o festivo suma al hábil anterior).
    por_mes: {mes: filas de agregado_mes}."""
    hab = habiles_de(mes)
    restantes = len(hab) - posicion_habil(hab, min(hoy, fin_mes(mes)))
    filas = por_mes.get(mes, [])
    actual = nuevos_hasta(filas, hoy.isoformat())
    puntos, cortes = {}, {}
    for m, filas_m in por_mes.items():
        if m == mes:
            continue
        corte = fecha_con_mismos_restantes(habiles_de(m), restantes)
        if corte:
            puntos[m] = nuevos_hasta(filas_m, corte.isoformat())
            cortes[m] = corte.isoformat()
    por_dia = {}
    for f in filas:
        if f["t"] == "Nuevo_Localizado":
            d = max(1, posicion_habil(hab, date.fromisoformat(f["f"])))
            por_dia[d] = por_dia.get(d, 0) + f["n"]
    # Hasta hoy aunque hoy no lleve nuevos localizados todavía (cuenta 0).
    ultimo = max(max(por_dia, default=0), posicion_habil(hab, min(hoy, fin_mes(mes))))
    comp = comparar_con_meses(actual, puntos, mes)
    for c in (comp["anterior"], comp["mejor"]):
        if c:
            c["fecha"] = cortes.get(c["mes"])
    return {**comp,
            "diario": [por_dia.get(d, 0) for d in range(1, ultimo + 1)],
            "fecha": hab[ultimo - 1].isoformat() if 1 <= ultimo <= len(hab) else None}


# Primeros días hábiles del mes: la curva divide lo que va por la parte que los meses
# anteriores llevaban a esa altura; si es muy pequeña (el recaudo llega al final), cualquier
# variación se multiplica (05/12/2026: $87 M en 4 días → $3.736 M). Hasta este día hábil
# cerrado la proyección se marca poco confiable y se muestra el rango recta–curva.
DIAS_PROYECCION_POCO_CONFIABLE = 5


def proyeccion_cierre(serie_mes: list, dias_cerrados: int, total: int, cierres: dict, mes: str,
                      meta=None, curva=None, recta=None) -> dict:
    """Cómo cerraría el mes por los días hábiles que quedan, todos con el mismo peso
    (sábado = martes, decidido con jcdelgadillo 02/12/2026). curva = proyección de
    serie_grafica (cómo se llenaron los meses cerrados con los mismos días por
    delante): se usa si existe, porque el recaudo se carga al final (31/10: 24 % del
    mes) y la línea recta (lo que va ÷ días cerrados × días del mes) erraba −30 a −70 %.
    Se compara con el cierre real del mes anterior y del mejor mes del año, y con la
    meta del comité (lo que hay que traer por día en los días que quedan).
    serie_mes: acumulado por día hábil del mes; cierres: {mes: total del mes}.
    recta: la línea recta ya calculada (valor de los acuerdos, sin multiplicar los grandes).
    En los primeros DIAS_PROYECCION_POCO_CONFIABLE días hábiles: poco_confiable y rango."""
    d = min(dias_cerrados, len(serie_mes))
    lleva = serie_mes[d - 1] if d >= 1 else 0
    quedan = max(0, total - d)
    ritmo = lleva / d if d >= 1 else None
    if recta is None:
        recta = round(ritmo * total) if ritmo is not None else None
    proy = curva if (curva is not None and d >= 1) else recta
    if quedan == 0:
        proy = serie_mes[-1] if serie_mes else lleva
    poco = bool(quedan and d >= 1 and d <= DIAS_PROYECCION_POCO_CONFIABLE
                and curva is not None and recta is not None and recta != proy)
    ant = mes_anterior(mes)
    v_ant = cierres.get(ant)
    otros = {m: v for m, v in cierres.items() if m < mes and m[:4] == mes[:4] and v}
    m_mejor = max(otros, key=otros.get) if otros else None
    salida = {
        "dias_cerrados": d, "total": total, "quedan": quedan, "lleva": lleva, "ritmo": ritmo, "proyeccion": proy,
        "recta": recta, "esperado_dia": (proy - lleva) / quedan if (quedan and proy is not None) else None,
        "anterior": {"mes": ant, "valor": v_ant, "var": variacion(proy, v_ant)},
        "mejor": m_mejor and {"mes": m_mejor, "valor": otros[m_mejor], "var": variacion(proy, otros[m_mejor])},
        "poco_confiable": poco, "rango": [min(recta, proy), max(recta, proy)] if poco else None,
    }
    if meta:
        salida["meta"] = {"valor": meta, "pct": proy / meta if proy is not None else None,
                          "falta": max(0, meta - lleva),
                          "necesario_dia": max(0, meta - lleva) / quedan if quedan else None}
    return salida


def metas_mes_inicio(client, mes: str, hoy: date, refrescar=False, operacion="") -> dict:
    """Meta del mes del comité por cuadro del Inicio (el mes abierto de Meta_embudo_historica,
    los cerrados de su foto mensual) → {recaudo, acuerdos, contacto, nuevos}, de las
    operaciones de `operacion` (texto de FiltroOperacion; '' = todas)."""
    def leer(tabla):
        return _filas(client, f"""
SELECT UPPER(IFNULL(Operado_Por__c, '')) o, {sql_grupo('Operado_Por__c')} g,
       SUM(IFNULL(Meta_diaria, 0)) recaudo, SUM(IFNULL(Cierre_diario, 0)) acuerdos,
       SUM(IFNULL(Contacto_unique, 0)) contacto, SUM(IFNULL(Contacto_Nuevo, 0)) nuevos
FROM {tabla}
WHERE SUBSTR(CAST(Fecha AS STRING), 1, 7) = '{mes}'
GROUP BY o, g""")

    def calcular():
        # El mes abierto, de la tabla viva; un mes cerrado, de su foto mensual (como Cumplimiento).
        filas = leer(f"`{P}.Tablas_Reporteria.Meta_embudo_historica`")
        if not filas:
            try:
                filas = leer(f"`{P}.Tablas_Mensuales.Meta_embudo_historica_{mes.replace('-', '_')}`")
            except NotFound:
                filas = []
        return filas
    filas = _guardado(("metas_mes_inicio", mes), TTL_VIVO, calcular, refrescar)
    # Operadores en mayúscula en la meta: se compara también el filtro en mayúscula.
    filas = filtrar_operacion(filas, (operacion or "").upper())
    totales = {k: sum(f.get(k) or 0 for f in filas) for k in ("recaudo", "acuerdos", "contacto", "nuevos")}
    return {k: v for k, v in totales.items() if v}


def diario_de_acumulado(acum: list) -> list:
    """Valor de cada día a partir de la serie acumulada (para la minigráfica)."""
    return [v - (acum[i - 1] if i else 0) for i, v in enumerate(acum)]


def a_dia_habil_valor(por_mes: dict, habiles_de=dias_habiles) -> list:
    """Como a_dia_habil, pero sumando el valor de los acuerdos (columna 'valor')."""
    return a_dia_habil({m: [{**f, "n": f.get("valor") or 0} for f in filas] for m, filas in por_mes.items()}, habiles_de)


# ── Inicio con las reglas del comité ────────────────────────────────────────
# El comité revisa cada mañana el Looker "Reporte Gerencial", que lee
# Tablas_Reporteria.resumen_embudo_historico_Total (lo arma it@ cada hora). Aquí se
# repiten sus reglas en vivo y para todo el año (esa tabla empieza en 08/2026 y su
# recaudo solo trae el mes en curso). Sin filtro de operadores prohibidos, como el
# comité, pero solo operadores que tienen meta (Meta_embudo_historica), como _Total.

def _sql_con_meta(col: str) -> str:
    return f"UPPER({col}) IN (SELECT DISTINCT UPPER(Operado_Por__c) FROM `{P}.Tablas_Reporteria.Meta_embudo_historica`)"


def sql_operadores_meta_mes() -> str:
    """Operadores con meta en cada mes → m (AAAA-MM), u (operador en mayúsculas).
    Meta_embudo_historica solo trae el mes abierto: los meses cerrados salen de su foto
    mensual Tablas_Mensuales.Meta_embudo_historica_AAAA_MM (desde 01/2026; ~0 GB).
    Con la lista de hoy, octubre perdía VICBRA, SATELITE_1, HELLO_BPO y ALVIA_TECH, que
    sí tenían meta en octubre ($81 M de recaudo; jcdelgadillo 02/12/2026)."""
    # Desde 01/2026: las fotos de 2025 guardan Fecha con otro tipo y el comodín falla
    # («Cannot read field of type STRING as DATETIME»).
    desde = "26_01"
    return f"""
SELECT DISTINCT SUBSTR(CAST(Fecha AS STRING), 1, 7) m, UPPER(Operado_Por__c) u
FROM `{P}.Tablas_Mensuales.Meta_embudo_historica_20*`
WHERE _TABLE_SUFFIX >= '{desde}' AND LENGTH(_TABLE_SUFFIX) = 5
UNION DISTINCT
SELECT DISTINCT SUBSTR(CAST(Fecha AS STRING), 1, 7) m, UPPER(Operado_Por__c) u
FROM `{P}.Tablas_Reporteria.Meta_embudo_historica`"""


def _sql_con_meta_mes(col_fecha: str, col_op: str) -> str:
    """El operador tenía meta en el mes de col_fecha (texto o fecha AAAA-MM-DD)."""
    return (f"(SUBSTR(CAST({col_fecha} AS STRING), 1, 7), UPPER({col_op})) IN "
            f"(SELECT AS STRUCT m, u FROM ({sql_operadores_meta_mes()}))")


# _Total solo trae un operador desde el día en que tiene meta (p. ej. ALVIA_TECH,
# MORACERO_CD3 y VENTA FREE entraron el 05/10/2026: sus acuerdos del 1 al 3 de octubre
# no suman en el comité). Desde que existe la tabla se cuenta igual, día × operador;
# los días que aún no tiene (hoy antes de su primera corrida) van con los operadores
# de su último día; antes del primer día que trae la tabla, con cualquier meta.
# El primer día se lee de la tabla (antes fija en 2026-08-01): it@ la rehízo el 09/11/2026
# solo con noviembre y los acuerdos de agosto a octubre quedaron en 0 en el Inicio.
def _sql_con_meta_dia(col_fecha: str, col_op: str) -> str:
    tot = f"`{P}.Tablas_Reporteria.resumen_embudo_historico_Total`"
    return f"""(({col_fecha} < (SELECT CAST(MIN(Fecha) AS STRING) FROM {tot}) AND {_sql_con_meta_mes(col_fecha, col_op)})
      OR ({col_fecha} <= (SELECT CAST(MAX(Fecha) AS STRING) FROM {tot})
          AND ({col_fecha}, UPPER({col_op})) IN (SELECT AS STRUCT CAST(Fecha AS STRING), UPPER(operado_por__c) FROM {tot}))
      OR ({col_fecha} > (SELECT CAST(MAX(Fecha) AS STRING) FROM {tot})
          AND UPPER({col_op}) IN (SELECT UPPER(operado_por__c) FROM {tot} WHERE Fecha = (SELECT MAX(Fecha) FROM {tot}))))"""


# Acuerdo válido para el comité (se aplica antes de elegir la última versión de cada Id).
# Filtra por Fecha_Acuerdo_de_Pago (DATE, la partición de la tabla): es el mismo día que
# Fecha_Acuerdo_de_Pago__c en las 48 M filas (29/10/2026) y BigQuery lee solo esas
# particiones (antes 6 GB y ~15 s aunque se pidiera un mes).
def _sql_acuerdo_valido(a: str, desde: date) -> str:
    return f"""(LOWER({a}.Plan_Especial__c) IS NULL OR LOWER({a}.Plan_Especial__c) != 'tarjeta de credito')
      AND LOWER({a}.Estado__c) IN ('vigente', 'pendiente aprobacion', 'generado', 'pagado pte pys')
      AND {a}.Fecha_Acuerdo_de_Pago >= '{desde.isoformat()}'"""


def sql_clientes_acuerdo_comite(desde: date, hasta_excl: date) -> str:
    """Clientes con al menos un acuerdo del comité entre desde y hasta_excl (sin
    mirar el operador: lo pone quien lo usa). Para la marca 'con acuerdo' del embudo."""
    return f"""
SELECT DISTINCT Contacto__c FROM (
  SELECT a.Contacto__c, SUBSTR(CAST(a.Fecha_Acuerdo_de_Pago__c AS STRING), 1, 10) Fecha,
         ROW_NUMBER() OVER (PARTITION BY a.Id, a.Contacto__c ORDER BY a.LastModifiedDate DESC) rw
  FROM `{P}.SalesForce.Acuerdo_Pago__c` a
  WHERE {_sql_acuerdo_valido('a', desde)})
WHERE rw = 1 AND Fecha < '{hasta_excl.isoformat()}' AND Contacto__c IS NOT NULL"""


# Lo mismo sobre MySql.qnt_AcuerdoPago (una fila por acuerdo, estado actual, fechas en hora Colombia).
def _sql_acuerdo_valido_mysql(m: str, desde: date) -> str:
    return f"""(LOWER({m}.acu_PlanEspecial) IS NULL OR LOWER({m}.acu_PlanEspecial) != 'tarjeta de credito')
      AND LOWER({m}.acu_Estado) IN ('vigente', 'pendiente aprobacion', 'generado', 'pagado pte pys')
      AND SUBSTR(CAST({m}.acu_FechaAcuerdoDePago AS STRING), 1, 10) >= '{desde.isoformat()}'"""


def sql_filas_acuerdo_comite(desde: date, con_hora=False, con_momento=False) -> str:
    """Una fila por acuerdo del comité, antes del filtro de meta → Operado_Por__c,
    Contacto__c, Fecha, Vr_Cuota_1__c (cuota 1; Vr_Cuota_Mensual__c si la cuota 1 es 0).

    Salesforce (Acuerdo_Pago__c) llega en cargas de cada hora; MySql.qnt_AcuerdoPago
    trae los acuerdos a los pocos minutos. Se toma Salesforce con las reglas del
    comité y se suman solo los acuerdos de MySql cuyo Id Salesforce aún no tiene:
    cuando llega a Salesforce sale de la parte de MySql y la cifra es la del comité.
    MySql no sirve solo: guarda el estado actual y el comité sigue contando los
    acuerdos que estuvieron vigentes y luego quedaron en ANULADO PROPUESTA EXCEPCION
    (29 del 1 al 28/10/2026; fuera de esos, cada acuerdo coincide). Issue #86.

    con_hora: agrega Hora (hora Colombia en que se creó: CreatedDate de Salesforce,
    acu_FechaAcuerdoDePago de MySql) sin cambiar las filas: las que DISTINCT junta
    quedan con la primera hora (desglose del Inicio).

    con_momento: igual, pero con Momento (DATETIME en hora Colombia en que se creó),
    para amarrar cada acuerdo a la gestión que lo generó (resultados_marcador)."""
    sf_desde = f"Fecha_Acuerdo_de_Pago >= '{desde.isoformat()}'"
    momento_sf = f"DATETIME(SAFE.PARSE_TIMESTAMP('%Y-%m-%d %H:%M:%E*S%z', REPLACE(a.CreatedDate, 'T', ' ')), '{TZ}')"
    if con_momento:
        h_sf, h_my, extra = f", {momento_sf} Momento", ", m.acu_FechaAcuerdoDePago", "MIN(Momento) Momento"
    elif con_hora:
        h_sf, h_my, extra = f", EXTRACT(HOUR FROM {momento_sf}) Hora", ", EXTRACT(HOUR FROM m.acu_FechaAcuerdoDePago)", "MIN(Hora) Hora"
    else:
        h_sf = h_my = extra = ""
    cabeza = (f"SELECT Operado_Por__c, Contacto__c, Fecha, Vr_Cuota_1__c, {extra} FROM (" if extra
              else "SELECT DISTINCT * FROM (")
    pie = ") GROUP BY 1, 2, 3, 4" if extra else ")"
    return f"""
  {cabeza}
    SELECT * EXCEPT(rw) FROM (
      SELECT b.Operado_Por__c, a.Contacto__c, SUBSTR(CAST(a.Fecha_Acuerdo_de_Pago__c AS STRING), 1, 10) Fecha,
             IF(a.Vr_Cuota_1__c <= 0, a.Vr_Cuota_Mensual__c, a.Vr_Cuota_1__c) Vr_Cuota_1__c{h_sf},
             ROW_NUMBER() OVER (PARTITION BY a.Id, a.Contacto__c ORDER BY a.LastModifiedDate DESC) rw
      FROM `{P}.SalesForce.Acuerdo_Pago__c` a
      LEFT JOIN `{P}.Campanas.Campanas_intradia` b ON a.Contacto__c = b.Contacto__c
      WHERE {_sql_acuerdo_valido('a', desde)})
    WHERE rw = 1
    UNION ALL
    SELECT b.Operado_Por__c, m.ID_ContactoSalesforce, SUBSTR(CAST(m.acu_FechaAcuerdoDePago AS STRING), 1, 10),
           CAST(IF(m.acu_VrCuota1 <= 0, m.acu_VrCuotaMensual, m.acu_VrCuota1) AS FLOAT64){h_my}
    FROM `{P}.MySql.qnt_AcuerdoPago` m
    LEFT JOIN `{P}.Campanas.Campanas_intradia` b ON m.ID_ContactoSalesforce = b.Contacto__c
    WHERE {_sql_acuerdo_valido_mysql('m', desde)}
      AND m.ID_AcuerdoSalesforce NOT IN (SELECT Id FROM `{P}.SalesForce.Acuerdo_Pago__c` WHERE {sf_desde}){pie}"""


# Acuerdo grande (cuota 1 ≥ $20 M): unos 8 al mes en 2026, ~10 % del valor (nov 7 por $185 M).
# En el valor de los acuerdos del Inicio no se multiplican con la curva del mes: los del mes
# se suman una vez y los que faltan, por el promedio diario de los meses cerrados
# (jcdelgadillo 05/12/2026: el 03/12 uno de $100 M y uno de $50 M eran el 35 % del mes).
UMBRAL_ACUERDO_GRANDE = 20_000_000


def sql_acuerdos_comite(desde: date) -> str:
    """Acuerdos como los Cierres del comité: Acuerdo_Pago__c por
    Fecha_Acuerdo_de_Pago__c, última versión de cada Id, estados vigente /
    pendiente aprobación / generado / pagado pte pys, sin tarjeta de crédito;
    operador del intradía de hoy, solo los días que ese operador tiene meta
    (_sql_con_meta_dia); los que Salesforce aún no trae, de MySql
    (sql_filas_acuerdo_comite). valor = cuota 1 → f, g, o, n, valor; n_grande y
    valor_grande = los de cuota 1 ≥ UMBRAL_ACUERDO_GRANDE (proyección del Inicio)."""
    return f"""
SELECT Fecha f, {sql_grupo('Operado_Por__c')} g, Operado_Por__c o, COUNT(Contacto__c) n, ROUND(SUM(IFNULL(Vr_Cuota_1__c, 0))) valor,
       COUNTIF(Vr_Cuota_1__c >= {UMBRAL_ACUERDO_GRANDE}) n_grande,
       ROUND(SUM(IF(Vr_Cuota_1__c >= {UMBRAL_ACUERDO_GRANDE}, Vr_Cuota_1__c, 0))) valor_grande
FROM ({sql_filas_acuerdo_comite(desde)})
WHERE {_sql_con_meta_dia('Fecha', 'Operado_Por__c')}
GROUP BY 1, 2, 3"""


def sql_filas_recaudo_mes() -> str:
    """Pagos del mes en curso como el comité, antes del filtro de meta →
    Contacto__c, Operado_Por__c, Fecha, Valor (entidades habilitadas).

    reporteMes (una fila por producto: lo pagado en el mes, con la fecha del último
    pago) va ~1,5 h atrás: incluye los pagos hasta su LastModifiedDate_pago (hora
    Colombia). Se suman los pagos de MySql registrados después de ese corte, solo
    de productos que reporteMes tiene (su cliente, operador y entidad), con la misma
    regla de Tablas_Reporteria.RegistroPagoProducto: el pago se reparte entre los
    productos del acuerdo por su participación, valor aplicado sin GACS ni su IVA,
    sin AMR, programa de rebancarización, acuerdos anulados ni borrados; más los
    pagos sin acuerdo. Validado 29/10/2026: del 1 al 28/10 la réplica da el mismo
    valor y fecha en 3.796 de 3.799 pago × producto. En el siguiente refresco de
    reporteMes el corte avanza y la cifra es la del comité. Issue #87.
    La fecha es la de aplicación cuando el pago está en Aplicaciones (30/10/2026)."""
    hab = "LOWER(entidades_habilitadas) = 'habilitado'"
    mes = "SUBSTR(CAST(DATE_TRUNC(CURRENT_DATE('America/Bogota'), MONTH) AS STRING), 1, 10)"
    corte = f"(SELECT MAX(LastModifiedDate_pago) FROM `{P}.Tablas_Reporteria.reporteMes`)"
    # Fecha de aplicación: el equipo pasa a mano algunos pagos a otro día en
    # ML_conjunto_datos.Aplicaciones (p. ej. pagado el 29/10, registrado el 30/10 → cuenta
    # el 30). Es la regla de la foto diaria del Looker (resumen_embudo_historico). Solo
    # dentro del mismo mes, para que un pago del 31 aplicado el 1 no salga del mes.
    return f"""
  SELECT p.Contacto__c, p.Operado_Por__c,
         IF(SUBSTR(a.Fecha_Aplicacion, 1, 7) = SUBSTR(p.Fecha, 1, 7), a.Fecha_Aplicacion, p.Fecha) Fecha, p.Valor
  FROM (
  SELECT Contacto__c, Operado_Por__c, SUBSTR(CAST(Fecha_Pago__c AS STRING), 1, 10) Fecha, Valor_Pago_Producto Valor
  FROM `{P}.Tablas_Reporteria.reporteMes`
  WHERE {hab} AND Valor_Pago_Producto IS NOT NULL
  UNION ALL
  SELECT rm.Contacto__c, rm.Operado_Por__c, n.Fecha_Pago__c, n.Valor_Pago_Producto
  FROM ({_sql_pagos_mysql(mes, corte)}) n
  JOIN (SELECT Oportunidad_Producto__c, ANY_VALUE(Contacto__c) Contacto__c, ANY_VALUE(Operado_Por__c) Operado_Por__c
        FROM `{P}.Tablas_Reporteria.reporteMes` WHERE {hab} GROUP BY 1) rm ON rm.Oportunidad_Producto__c = n.Oportunidad_Producto__c
  ) p
  LEFT JOIN (SELECT CONTACTO, CAST(Fecha_Recaudo AS STRING) Fecha_Recaudo, CAST(MAX(Fecha_Aplicacion) AS STRING) Fecha_Aplicacion
             FROM `{P}.ML_conjunto_datos.Aplicaciones` GROUP BY 1, 2) a
    ON a.CONTACTO = p.Contacto__c AND a.Fecha_Recaudo = p.Fecha"""


def _sql_pagos_mysql(desde: str, corte: str, con_hora=False) -> str:
    """Réplica en MySql de Tablas_Reporteria.RegistroPagoProducto (la arma it@ cada
    hora desde Salesforce) para los pagos registrados después de `corte` (DATETIME
    hora Colombia) con fecha de pago desde `desde` (expresiones SQL) → Contacto__c,
    Oportunidad_Producto__c, Fecha_Pago__c, Canal__c, Valor_Pago_Producto. El pago
    se reparte entre los productos del acuerdo por su participación, valor aplicado
    sin GACS ni su IVA, sin AMR, programa de rebancarización, acuerdos anulados ni
    borrados; más los pagos sin acuerdo. Las tablas de MySql guardan varias
    versiones de cada fila: se toma la última. con_hora: agrega Hora (hora del pago,
    hora Colombia) al final."""
    # Una fecha sin hora (00:00:00 exacto) queda sin hora, no a la medianoche.
    h_reg = (", IF(TIME(r.reg_fechaRecaudo) = TIME '00:00:00', NULL, EXTRACT(HOUR FROM r.reg_fechaRecaudo)) Hora"
             if con_hora else "")
    h_pag = (", IF(TIME(a.pag_fechaPago) = TIME '00:00:00', NULL, EXTRACT(HOUR FROM a.pag_fechaPago))"
             if con_hora else "")
    return f"""
    SELECT r.ID_ContactoSalesforce Contacto__c, ap.ID_oportunidadProductoSalesforce Oportunidad_Producto__c,
           SUBSTR(CAST(r.reg_fechaRecaudo AS STRING), 1, 10) Fecha_Pago__c, r.reg_canal Canal__c,
           ap.acp_participacionProductoOportunidad / 100 * (IFNULL(r.reg_valorAplicado, r.reg_valorPago)
             - IF(r.reg_valorGacs IS NOT NULL, r.reg_valorGacs + IFNULL(r.reg_valorGacsIva, 0), 0)) Valor_Pago_Producto{h_reg}
    FROM (SELECT * FROM `{P}.MySql.qnt_RegistroPago` WHERE SUBSTR(CAST(reg_fechaRecaudo AS STRING), 1, 10) >= {desde}
          QUALIFY ROW_NUMBER() OVER (PARTITION BY ID_RegistroPago ORDER BY reg_fechaActualiza DESC) = 1) r
    JOIN (SELECT * FROM `{P}.MySql.qnt_AcuerdoProductos`
          QUALIFY ROW_NUMBER() OVER (PARTITION BY ID_AcuerdoProductos ORDER BY acp_FechaActualiza DESC) = 1) ap
      ON ap.ID_AcuerdoPagoSalesforce = r.ID_AcuerdoPagoSalesforce
    WHERE r.reg_fechaRegistro > {corte}
      AND LOWER(IFNULL(r.reg_nombreDeRegistroDePago, '')) NOT LIKE '%programa de rebancarizacion%'
      AND UPPER(IFNULL(r.reg_nombreDeRegistroDePago, '')) NOT LIKE '%AMR%'
      AND LOWER(IFNULL(r.reg_identificadorUnico, '')) NOT LIKE '%programa de rebancarizacion%'
      AND r.ID_AcuerdoPagoSalesforce NOT IN (SELECT ID_AcuerdoSalesforce FROM `{P}.MySql.qnt_AcuerdoPago` WHERE LOWER(acu_Estado) = 'anulado')
      AND r.ID_RegistroPagoSalesforce NOT IN (SELECT Id FROM `{P}.Tablas_Mensuales.Borrados_Registro_Pago__c`)
    UNION ALL
    SELECT a.ID_ContactoSalesforce, b.Oportunidad_Producto__c, SUBSTR(CAST(a.pag_fechaPago AS STRING), 1, 10), a.pag_canalPago,
           CAST(a.pag_valorPagado AS FLOAT64){h_pag}
    FROM (SELECT * FROM `{P}.MySql.qnt_PagosSinAcuerdo` WHERE SUBSTR(CAST(pag_fechaPago AS STRING), 1, 10) >= {desde}
          QUALIFY ROW_NUMBER() OVER (PARTITION BY ID_PagosSinAcuerdo ORDER BY pag_fechaActualiza DESC) = 1) a
    JOIN (SELECT DISTINCT Id, Oportunidad_Producto__c FROM `{P}.Tablas_Reporteria.maestra_producto`) b ON b.Id = a.ID_ProductoContactoSalesforce
    WHERE a.pag_fechaRegistro > {corte}
      AND a.pag_nombreDePagosSinAcuerdo NOT LIKE '%GACS%' AND a.pag_nombreDePagosSinAcuerdo NOT LIKE '%IVA%'
      AND UPPER(IFNULL(a.pag_Estado, '')) NOT LIKE '%ANULADO%'
      AND a.ID_PagosSinAcuSalesforce NOT IN (SELECT Id FROM `{P}.Tablas_Mensuales.Borrados_Registro_Pago__c`)"""


def sql_registro_pago_producto(desde: str) -> str:
    """Tablas_Reporteria.RegistroPagoProducto (se rehace cada hora: 29/10/2026 a
    las 11:00 traía pagos hasta las 09:57) con fecha de pago desde `desde`
    ('AAAA-MM-DD'), más los pagos de MySql registrados después de su último pago
    (_sql_pagos_mysql) → Contacto__c, Oportunidad_Producto__c, Fecha_Pago__c,
    Canal__c, Valor_Pago_Producto. Issue #87."""
    corte = f"""(SELECT DATETIME(SAFE.PARSE_TIMESTAMP('%Y-%m-%d %H:%M:%E*S%z', MAX(LastModifiedDate)), 'America/Bogota')
                 FROM `{P}.Tablas_Reporteria.RegistroPagoProducto`)"""
    return f"""
  SELECT Contacto__c, Oportunidad_Producto__c, Fecha_Pago__c, Canal__c, Valor_Pago_Producto
  FROM `{P}.Tablas_Reporteria.RegistroPagoProducto` WHERE Fecha_Pago__c >= '{desde}'
  UNION ALL
  SELECT * FROM ({_sql_pagos_mysql(f"'{desde}'", corte)})"""


def sql_recaudo_comite_mes() -> str:
    """Recaudo del mes en curso como el comité: reporteMes (entidades
    habilitadas) por Fecha_Pago__c, más los pagos que aún no trae, de MySql
    (sql_filas_recaudo_mes) → f, g, o, n."""
    return f"""
SELECT Fecha f, {sql_grupo('Operado_Por__c')} g, IFNULL(Operado_Por__c, '') o, ROUND(SUM(Valor)) n
FROM ({sql_filas_recaudo_mes()})
WHERE {_sql_con_meta('Operado_Por__c')}
GROUP BY 1, 2, 3"""


def sql_recaudo_meses_cerrados(desde: date, hasta_excl: date) -> str:
    """Recaudo de los meses cerrados (reporteMes solo trae el mes en curso):
    Recaudo_Dias_Habiles_2 por fecha de pago, sin filtro de prohibidos → f, g, o, n."""
    return f"""
SELECT SUBSTR(Fecha_Pago__c, 1, 10) f, {sql_grupo('Operado_Por__c')} g, IFNULL(Operado_Por__c, '') o, ROUND(SUM(Valor_Pagos)) n
FROM `{P}.Tablas_Reporteria.Recaudo_Dias_Habiles_2`
WHERE SUBSTR(Fecha_Pago__c, 1, 10) >= '{desde.isoformat()}' AND SUBSTR(Fecha_Pago__c, 1, 10) < '{hasta_excl.isoformat()}'
GROUP BY 1, 2, 3"""


def mes_abierto(mes_calendario: str, ultimo_con_meta) -> str:
    """Mes que el comité tiene abierto: el del calendario, salvo que todavía no
    tenga metas y el anterior sí (los primeros días del mes, hasta que it@ carga
    las metas, el Looker sigue en el mes anterior)."""
    return mes_anterior(mes_calendario) if ultimo_con_meta == mes_anterior(mes_calendario) else mes_calendario


_mes_comite = {}


def mes_comite(client, hoy: date, refrescar=False) -> str:
    """mes_abierto con el último mes que tiene metas en Meta_embudo_historica
    (tabla pequeña, caché 10 min). Si la consulta falla, el mes del calendario."""
    mes = mes_de(hoy)
    g = _mes_comite.get(hoy)
    if g and not refrescar and time.time() - g[0] < 600:
        return g[1]
    try:
        filas = _filas(client, f"""
SELECT MAX(SUBSTR(CAST(Fecha AS STRING), 1, 7)) m FROM `{P}.Tablas_Reporteria.Meta_embudo_historica`
WHERE Meta_diaria > 0 AND SUBSTR(CAST(Fecha AS STRING), 1, 7) IN ('{mes}', '{mes_anterior(mes)}')""")
    except Exception:
        logging.getLogger(__name__).exception("No se pudo leer el mes del comité")
        return mes
    salida = mes_abierto(mes, (filas or [{}])[0].get("m"))
    _mes_comite[hoy] = (time.time(), salida)
    return salida


def sql_recaudo_total_comite(mes: str) -> str:
    """Recaudo del mes del comité que ya no es el del calendario (reporteMes pasó
    al mes nuevo): el de resumen_embudo_historico_Total, el mismo del Looker → f, g, o, n."""
    return f"""
SELECT Fecha f, {sql_grupo('operado_por__c')} g, IFNULL(operado_por__c, '') o, SUM(Recaudo) n
FROM `{P}.Tablas_Reporteria.resumen_embudo_historico_Total`
WHERE SUBSTR(Fecha, 1, 7) = '{mes}' AND Recaudo IS NOT NULL
GROUP BY 1, 2, 3"""


def tabla_reporte_mes(mes: str) -> str:
    """Foto mensual del reporteMes (Tablas_Mensuales.reporte_AAAA_MM): it@ la sigue
    actualizando después del cierre con los pagos del mes que se registran tarde."""
    return f"`{P}.Tablas_Mensuales.reporte_{mes.replace('-', '_')}`"


def sql_filas_recaudo_reporte(mes: str) -> str:
    """Pagos del mes en su foto mensual, con la regla de sql_filas_recaudo_mes
    (entidades habilitadas, fecha de aplicación dentro del mes) → o, f, n.
    Es la fuente del Looker que corre (pestaña "Reporte Total <mes>", IT 04/11/2026):
    resumen_embudo_historico_Total se pausó y se quedó sin los pagos del 31/10
    registrados en noviembre (04/11/2026: $1.328 M vs $1.387 M)."""
    return f"""
  SELECT p.Operado_Por__c o,
         IF(SUBSTR(a.Fecha_Aplicacion, 1, 7) = SUBSTR(p.Fecha, 1, 7), a.Fecha_Aplicacion, p.Fecha) f, p.Valor n
  FROM (SELECT Contacto__c, Operado_Por__c, SUBSTR(CAST(Fecha_Pago__c AS STRING), 1, 10) Fecha, Valor_Pago_Producto Valor
        FROM {tabla_reporte_mes(mes)}
        WHERE LOWER(entidades_habilitadas) = 'habilitado' AND Valor_Pago_Producto IS NOT NULL
          AND SUBSTR(CAST(Fecha_Pago__c AS STRING), 1, 7) = '{mes}') p
  LEFT JOIN (SELECT CONTACTO, CAST(Fecha_Recaudo AS STRING) Fecha_Recaudo, CAST(MAX(Fecha_Aplicacion) AS STRING) Fecha_Aplicacion
             FROM `{P}.ML_conjunto_datos.Aplicaciones` GROUP BY 1, 2) a
    ON a.CONTACTO = p.Contacto__c AND a.Fecha_Recaudo = p.Fecha
  WHERE {_sql_con_meta_mes('p.Fecha', 'p.Operado_Por__c')}"""


def sql_recaudo_reporte_comite(mes: str) -> str:
    """Recaudo del mes del comité desde su foto mensual → f, g, o, n."""
    return f"""
SELECT f, {sql_grupo('o')} g, IFNULL(o, '') o, ROUND(SUM(n)) n
FROM ({sql_filas_recaudo_reporte(mes)})
GROUP BY 1, 2, 3"""


def recaudo_mes_comite(client, mes: str) -> list:
    """Recaudo del mes que el comité sigue teniendo abierto: la foto mensual; si
    it@ todavía no la creó, resumen_embudo_historico_Total."""
    try:
        return _filas(client, sql_recaudo_reporte_comite(mes))
    except NotFound:
        logging.getLogger(__name__).warning("No existe %s: recaudo de %s desde _Total", tabla_reporte_mes(mes), mes)
        return _filas(client, sql_recaudo_total_comite(mes))


def recaudo_cerrados_foto(client, hoy: date) -> dict:
    """Recaudo de cada mes cerrado del año desde su foto mensual (recaudo_mes_comite,
    ~1 s por mes) → {mes: filas f, g, o, n}. Cada mes en caché 6 h (it@ sigue
    actualizando la foto con los pagos que se registran tarde). Un mes sin foto o
    con error queda fuera (se usa Recaudo_Dias_Habiles_2)."""
    def un_mes(m):
        def calcular():
            try:
                filas = [f for f in recaudo_mes_comite(client, m) if f.get("f") and f["f"][:7] == m]
                if any(f["n"] for f in filas):
                    return filas
                # La foto del reporte no trae los pagos del mes (reporte_2026_09 tiene los de
                # octubre): las fotos diarias del comité de ese mes (30/09: $619 M, el último
                # día sigue sumando hasta que llegan las metas del mes siguiente).
                return _filas(client, f"""
SELECT SUBSTR(CAST(Fecha AS STRING), 1, 10) f, {sql_grupo('operado_por__c')} g, IFNULL(operado_por__c, '') o,
       ROUND(SUM(Recaudo)) n
FROM `{P}.Tablas_Mensuales.resumen_embudo_historico_{m.replace('-', '_')}`
WHERE SUBSTR(CAST(Fecha AS STRING), 1, 7) = '{m}' AND Recaudo IS NOT NULL
GROUP BY 1, 2, 3""")
            except Exception:
                logging.getLogger(__name__).exception("No se pudo leer la foto de recaudo de %s", m)
                return []
        return _guardado(("recaudo_foto", m), TTL_CERRADO, calcular)
    meses = [m for m in meses_del_anio(hoy) if m < mes_de(hoy)]
    with ThreadPoolExecutor(max_workers=4) as ex:
        return dict(zip(meses, ex.map(un_mes, meses)))


def acuerdos_cerrados_foto(client, hoy: date, mes_abierto: str) -> dict:
    """Acuerdos de cada mes cerrado del año desde las fotos diarias del comité
    (Tablas_Mensuales.resumen_embudo_historico_AAAA_MM: Cierres y Vr_Cierres por día ×
    operador) → {mes: filas f, g, o, n, valor}. jcdelgadillo 02/12/2026: con el operador
    del intradía de hoy, los acuerdos de los meses pasados se iban a OTROS (el cliente que
    acuerda pasa luego a Paz y salvo u otro operador; octubre: OTROS 745 vs 56 en la foto,
    DIGITAL 182 vs 500), así que el filtro de operación del Inicio no servía para los
    meses cerrados. La foto guarda el operador de ese día y es la cifra del comité al
    cierre. mes_abierto (el que el comité aún no cierra) y el mes en curso no van.
    Un mes sin foto o con error queda fuera (se usa el cálculo en vivo)."""
    def un_mes(m):
        def calcular():
            try:
                return _filas(client, f"""
SELECT SUBSTR(CAST(Fecha AS STRING), 1, 10) f, {sql_grupo('operado_por__c')} g, IFNULL(operado_por__c, '') o,
       SUM(IFNULL(Cierres, 0)) n, ROUND(SUM(IFNULL(Vr_Cierres, 0))) valor
FROM `{P}.Tablas_Mensuales.resumen_embudo_historico_{m.replace('-', '_')}`
WHERE SUBSTR(CAST(Fecha AS STRING), 1, 7) = '{m}'
GROUP BY 1, 2, 3
HAVING n > 0""")
            except NotFound:
                return []
            except Exception:
                logging.getLogger(__name__).exception("No se pudo leer la foto de acuerdos de %s", m)
                return []
        return _guardado(("acuerdos_foto", m), TTL_CERRADO, calcular)
    meses = [m for m in meses_del_anio(hoy) if m < mes_de(hoy) and m != mes_abierto]
    with ThreadPoolExecutor(max_workers=4) as ex:
        return dict(zip(meses, ex.map(un_mes, meses)))


def sql_contactos_comite(anio: int) -> str:
    """Contacto único del mes como "Primer contacto en el mes" del comité:
    Contactos_Dias_Habiles_2, sin filtro de prohibidos → m, d, o, g, v, f (fecha del día hábil)."""
    return f"""
SELECT Mes m, Numero_Dia_Habil d, IFNULL(Operado_Por__c, '') o, {sql_grupo('Operado_Por__c')} g, SUM(Contactos) v,
       MAX(CAST(Fecha_Gestion__c AS STRING)) f
FROM `{P}.Tablas_Reporteria.Contactos_Dias_Habiles_2`
WHERE Mes >= '{anio}-01'
GROUP BY 1, 2, 3, 4"""


def sql_corte_comite(hoy: date) -> str:
    """Hora (Colombia) de lo último que traen las fuentes del Inicio: el último
    pago registrado en MySql.qnt_RegistroPago y el último acuerdo de hoy modificado
    en MySql.qnt_AcuerdoPago (ambos en hora Colombia; van adelante de reporteMes y
    Acuerdo_Pago__c, ver sql_filas_recaudo_mes y sql_filas_acuerdo_comite) → recaudo, acuerdos.
    Acuerdos con fecha hasta hoy: hay acuerdos con la fecha mal digitada (2027, 2033, 2045,
    actualizados el 06/03/2025) y, mientras hoy no tenía acuerdos, el corte decía «6 mar»
    (jcdelgadillo 05/12/2026). Sin acuerdos hoy queda la hora del último de ayer."""
    return f"""
SELECT (SELECT SUBSTR(CAST(MAX(reg_fechaRegistro) AS STRING), 1, 16) FROM `{P}.MySql.qnt_RegistroPago`
        WHERE SUBSTR(CAST(reg_fechaRecaudo AS STRING), 1, 10) <= '{hoy.isoformat()}') recaudo,
       (SELECT SUBSTR(CAST(MAX(acu_FechaActualiza) AS STRING), 1, 16)
        FROM `{P}.MySql.qnt_AcuerdoPago`
        WHERE SUBSTR(CAST(acu_FechaAcuerdoDePago AS STRING), 1, 10)
              BETWEEN '{(hoy - timedelta(days=7)).isoformat()}' AND '{hoy.isoformat()}') acuerdos"""


def _por_mes(filas) -> dict:
    por_mes = {}
    for f in filas:
        if f.get("f"):
            por_mes.setdefault(f["f"][:7], []).append(f)
    return por_mes


def inicio_comite(client, hoy: date, refrescar=False) -> dict:
    """Datos del Inicio con las reglas del comité, para todo el año:
    acuerdos {mes: filas f, g, o, n, valor}, recaudo {mes: filas f, g, o, n}
    y contactos (filas m, d, o, g, v)."""
    mes = mes_de(hoy)

    def calcular():
        mes_c = mes_comite(client, hoy, refrescar)
        sqls = {
            "acuerdos": sql_acuerdos_comite(date(hoy.year, 1, 1)),
            "recaudo_mes": sql_recaudo_comite_mes(),
            "recaudo_cerrados": sql_recaudo_meses_cerrados(date(hoy.year, 1, 1), inicio_mes(mes)),
            "contactos": sql_contactos_comite(hoy.year),
            "corte": sql_corte_comite(hoy),
        }
        with ThreadPoolExecutor(max_workers=6) as ex:
            futuros = {k: ex.submit(_filas, client, s) for k, s in sqls.items()}
            if mes_c != mes:
                futuros["recaudo_comite"] = ex.submit(recaudo_mes_comite, client, mes_c)
            datos = {k: f.result() for k, f in futuros.items()}
        acuerdos = _por_mes(f for f in datos["acuerdos"] if f["f"] and f["f"][:4] == str(hoy.year) and f["f"] <= hoy.isoformat())
        # Acuerdos grandes de cada mes, de las filas vivas (las fotos de los meses cerrados no
        # los separan): n = cuántos, valor = su cuota 1.
        grandes = {m: [{**f, "n": f.get("n_grande") or 0, "valor": f.get("valor_grande") or 0}
                       for f in filas if f.get("n_grande")] for m, filas in acuerdos.items()}
        # Acuerdos de los meses cerrados desde las fotos del comité, con el operador de ese día
        # (con el de hoy se iban a OTROS; jcdelgadillo 02/12/2026, acuerdos_cerrados_foto).
        for m, filas_foto in acuerdos_cerrados_foto(client, hoy, mes_c).items():
            if filas_foto:
                acuerdos[m] = filas_foto
        recaudo = _por_mes(datos["recaudo_cerrados"])
        # Los meses cerrados desde su foto mensual, la del comité (jcdelgadillo 02/12/2026).
        # Recaudo_Dias_Habiles_2 no recoge los pagos del último día registrados después
        # (31/10/2026: $56 M vs $380 M en la foto; octubre $1.271 M vs la foto).
        for m, filas_foto in recaudo_cerrados_foto(client, hoy).items():
            if filas_foto:
                recaudo[m] = filas_foto
        recaudo[mes] = [f for f in datos["recaudo_mes"] if f["f"] and f["f"][:7] == mes and f["f"] <= hoy.isoformat()]
        # Mes que el comité aún tiene abierto (sin metas del nuevo): su recaudo, el del Looker que corre.
        if mes_c != mes:
            recaudo[mes_c] = datos["recaudo_comite"]
        corte = (datos["corte"] or [{}])[0]
        return {"acuerdos": acuerdos, "acuerdos_grandes": grandes, "recaudo": recaudo, "contactos": datos["contactos"], "mes_comite": mes_c,
                "corte": {"recaudo": corte.get("recaudo"), "acuerdos": corte.get("acuerdos"),
                          "consulta": datetime.now(pytz.timezone(TZ)).strftime("%Y-%m-%d %H:%M")}}
    return _guardado(("inicio_comite", hoy), TTL_INICIO, calcular, refrescar, VENCIDO_INICIO)


# ── Desglose de los cuadros del Inicio (por hora, por día y por operación) ───
# Por día y por operación salen de las mismas filas de los cuadros (inicio_comite,
# clientes_recaudo_anio, agregado_mes): cuadran con el total. La hora no está en
# esas fuentes: acuerdos con la hora en que se crearon (CreatedDate / MySql), recaudo
# y clientes con recaudo con la hora del pago en MySql (réplica de RegistroPagoProducto,
# solo el mes en curso: los productos salen de reporteMes) y contacto / nuevos
# localizados con la hora de la gestión (filas de Contacto, sin operadores prohibidos).

def sql_acuerdos_hora(desde: date, hasta_excl: date) -> str:
    """Acuerdos del comité entre desde y hasta_excl por fecha, hora de creación y
    operador → f, h, g, o, n, valor. Por mes: el filtro de meta por día (_sql_con_meta_dia)
    es lo caro, sobre todo el año gastaba ~2.200 s de slot (un mes ~50 s)."""
    return f"""
SELECT Fecha f, Hora h, {sql_grupo('Operado_Por__c')} g, Operado_Por__c o, COUNT(Contacto__c) n,
       ROUND(SUM(IFNULL(Vr_Cuota_1__c, 0))) valor
FROM ({sql_filas_acuerdo_comite(desde, con_hora=True)})
WHERE Fecha < '{hasta_excl.isoformat()}' AND {_sql_con_meta_dia('Fecha', 'Operado_Por__c')}
GROUP BY 1, 2, 3, 4"""


_MES_EN_CURSO = "SUBSTR(CAST(DATE_TRUNC(CURRENT_DATE('America/Bogota'), MONTH) AS STRING), 1, 10)"
_SIN_CORTE = "DATETIME '2000-01-01 00:00:00'"


def sql_recaudo_hora() -> str:
    """Pagos del mes en curso por fecha, hora del pago y operador, con las reglas del
    recaudo del comité (entidades habilitadas, operadores con meta) → f, h, g, o, n."""
    hab = "LOWER(entidades_habilitadas) = 'habilitado'"
    return f"""
SELECT p.Fecha_Pago__c f, p.Hora h, {sql_grupo('rm.Operado_Por__c')} g, IFNULL(rm.Operado_Por__c, '') o,
       ROUND(SUM(p.Valor_Pago_Producto)) n
FROM ({_sql_pagos_mysql(_MES_EN_CURSO, _SIN_CORTE, con_hora=True)}) p
JOIN (SELECT Oportunidad_Producto__c, ANY_VALUE(Operado_Por__c) Operado_Por__c
      FROM `{P}.Tablas_Reporteria.reporteMes` WHERE {hab} GROUP BY 1) rm USING (Oportunidad_Producto__c)
WHERE {_sql_con_meta('rm.Operado_Por__c')}
GROUP BY 1, 2, 3, 4"""


def sql_clientes_recaudo_hora() -> str:
    """Clientes con recaudo del mes en curso en la fecha y hora de su primer pago,
    con los filtros de sql_clientes_recaudo, sobre los pagos de MySql → f, h, g, o, n."""
    return f"""
WITH prod AS (
  SELECT Oportunidad_Producto__c, ANY_VALUE(Operado_Por__c) Operado_Por__c
  FROM `{P}.Tablas_Reporteria.reporteMes` WHERE Catalogo_Entidad > 0 GROUP BY 1),
pagos AS (
  SELECT a.Contacto__c, IFNULL(prod.Operado_Por__c, 'SIN ASIGNACION') Operado_Por__c,
         SAFE_CAST(a.Fecha_Pago__c AS DATE) fecha, a.Hora
  FROM ({_sql_pagos_mysql(_MES_EN_CURSO, _SIN_CORTE, con_hora=True)}) a
  JOIN prod ON prod.Oportunidad_Producto__c = a.Oportunidad_Producto__c
  WHERE (LOWER(a.Canal__c) NOT IN (SELECT LOWER(Canal_Pago) FROM `{P}.Produccion.Canal_Pagos_Excluir_Tableros`)
         OR a.Canal__c IS NULL)),
habil AS (
  SELECT Contacto__c, Operado_Por__c, Hora,
         IF(EXTRACT(DAYOFWEEK FROM fecha) = 1, DATE_ADD(fecha, INTERVAL 1 DAY), fecha) fecha
  FROM pagos WHERE fecha IS NOT NULL AND {sql_permitido('Operado_Por__c')}),
primero AS (
  SELECT ARRAY_AGG(STRUCT(fecha, Hora, Operado_Por__c) ORDER BY fecha, Hora LIMIT 1)[OFFSET(0)] p
  FROM habil GROUP BY Contacto__c)
SELECT CAST(p.fecha AS STRING) f, p.Hora h, {sql_grupo('p.Operado_Por__c')} g, p.Operado_Por__c o, COUNT(*) n
FROM primero GROUP BY 1, 2, 3, 4"""


def horas_mes(client, mes: str, hoy: date, refrescar=False) -> dict:
    """Filas por hora del desglose del Inicio para un mes: acuerdos (f, h, g, o, n, valor)
    y, solo en el mes en curso, recaudo y clientes con recaudo (f, h, g, o, n; None en
    los meses cerrados: los productos salen de reporteMes, que es el mes de hoy). El mes
    en curso se guarda 3 min y se rehace por detrás hasta 30 min (como Inicio); los
    cerrados, 6 h."""
    vivo = mes == mes_de(hoy)

    def calcular():
        sqls = {"acuerdos": sql_acuerdos_hora(inicio_mes(mes), fin_mes(mes) + timedelta(days=1))}
        if vivo:
            sqls.update(recaudo=sql_recaudo_hora(), clientes=sql_clientes_recaudo_hora())
        with ThreadPoolExecutor(max_workers=3) as ex:
            futuros = {k: ex.submit(_filas, client, s) for k, s in sqls.items()}
            datos = {k: f.result() for k, f in futuros.items()}
        return {"acuerdos": datos["acuerdos"], "recaudo": datos.get("recaudo"), "clientes": datos.get("clientes")}
    if vivo:
        return _guardado(("horas_mes", mes, hoy), TTL_INICIO, calcular, refrescar, VENCIDO_INICIO)
    return _guardado(("horas_mes", mes), TTL_CERRADO, calcular)


def leer_operaciones(texto: str) -> tuple:
    """'G:DIGITAL,O:QNT_COBRO,SIN' → (grupos, operadores, sin_operador)."""
    vals = [v.strip() for v in (texto or "").split(",") if v.strip()]
    return ({v[2:] for v in vals if v.startswith("G:")}, {v[2:] for v in vals if v.startswith("O:")}, "SIN" in vals)


def filtrar_operacion(filas, texto: str) -> list:
    grupos, ops, sin = leer_operaciones(texto)
    if not (grupos or ops or sin):
        return list(filas)
    return [f for f in filas if f.get("g") in grupos or (f.get("o") or "") in ops or (sin and not f.get("o"))]


def catalogo_operaciones(filas, campo="n") -> list:
    """Grupos y operadores de las filas con su total, como lo pinta FiltroOperacion."""
    grupos = {}
    for f in filas:
        g = grupos.setdefault(f.get("g") or "OTROS", {})
        o = f.get("o") or ""
        g[o] = g.get(o, 0) + (f.get(campo) or 0)
    return sorted(({"grupo": g, "llamadas": round(sum(ops.values())),
                    "operadores": sorted(({"operador": o, "llamadas": round(v)} for o, v in ops.items() if o),
                                         key=lambda x: -x["llamadas"])}
                   for g, ops in grupos.items()), key=lambda x: -x["llamadas"])


def desglose(filas_dia, filas_hora, desde: date, hasta: date, operacion="", campo="n") -> dict:
    """Desglose de un cuadro del Inicio entre desde y hasta (incluidos), filtrado por
    operación. filas_dia: f, g, o, <campo>; filas_hora: f, h, g, o, <campo>, o None
    cuando la fuente no trae hora para esas fechas.
    → total, por_dia [{f, v}] (los días hábiles del rango y los que traen dato),
      por_hora {horas, total, promedio, ultimo, dia, dias} y share [{g, v, ops: [{o, v}]}]."""
    d0, d1 = desde.isoformat(), hasta.isoformat()
    en_rango = lambda f: f.get("f") and d0 <= f["f"][:10] <= d1
    dia = [f for f in filtrar_operacion(filas_dia, operacion) if en_rango(f)]
    por_dia = {}
    for f in dia:
        por_dia[f["f"][:10]] = por_dia.get(f["f"][:10], 0) + (f.get(campo) or 0)
    dias, d = [], desde
    while d <= hasta:
        if d.isoformat() in por_dia or (d.weekday() < 6 and not _es_festivo(d)):
            dias.append(d.isoformat())
        d += timedelta(days=1)
    share = {}
    for f in dia:
        g = share.setdefault(f.get("g") or "OTROS", {})
        g[f.get("o") or ""] = g.get(f.get("o") or "", 0) + (f.get(campo) or 0)
    salida = {
        "total": sum(por_dia.values()),
        "por_dia": [{"f": x, "v": por_dia.get(x, 0)} for x in dias],
        "share": sorted(({"g": g, "v": sum(ops.values()),
                          "ops": sorted(({"o": o or "Sin operador", "v": v} for o, v in ops.items()), key=lambda x: -x["v"])}
                         for g, ops in share.items()), key=lambda x: -x["v"]),
        "por_hora": None,
    }
    if filas_hora is None:
        return salida
    con_rango = [f for f in filtrar_operacion(filas_hora, operacion) if en_rango(f)]
    hora = [f for f in con_rango if f.get("h") is not None]
    tot, ult = {}, {}
    ultimo = max((f["f"][:10] for f in hora), default=None)
    for f in hora:
        h, v = int(f["h"]), f.get(campo) or 0
        tot[h] = tot.get(h, 0) + v
        if f["f"][:10] == ultimo:
            ult[h] = ult.get(h, 0) + v
    n_dias = len({f["f"][:10] for f in hora}) or 1
    horas = list(range(min(min(tot, default=7), 7), max(max(tot, default=19), 19) + 1))
    salida["por_hora"] = {"horas": horas, "total": [tot.get(h, 0) for h in horas],
                          "promedio": [tot.get(h, 0) / n_dias for h in horas],
                          "ultimo": [ult.get(h, 0) for h in horas], "dia": ultimo,
                          "dias": len({f["f"][:10] for f in hora}),
                          "sin_hora": sum(f.get(campo) or 0 for f in con_rango if f.get("h") is None)}
    return salida


def acuerdos_performance(client, hoy: date, refrescar=False) -> dict:
    """Acuerdos de Performance: los de Inicio (reglas del comité, todo el año) sin
    los operadores prohibidos, como el resto de Performance → {mes: filas f, g, o, n, valor}."""
    return {m: [f for f in filas if (f["o"] or "") not in OPERADORES_PROHIBIDOS]
            for m, filas in inicio_comite(client, hoy, refrescar)["acuerdos"].items()}


def kpis_mes(filas) -> dict:
    tot = {t: sum(f["n"] for f in filas if f["t"] == t) for t in TIPOS}
    total = sum(tot.values())
    return {**tot, "total": total, "unicos": tot["Nuevo_Localizado"] + tot["Contacto_Mes"],
            "pct_recontacto": (tot["Recontacto_Mes"] / total) if total else None}


def hoy_vs_promedio(filas, hoy: date, hora: int, habiles: list) -> dict | None:
    """Lo que va hoy hasta 'hora' contra el promedio de los días hábiles
    anteriores del mes hasta la misma hora."""
    previos = [d.isoformat() for d in habiles if d < hoy]
    if not previos or hoy not in habiles:
        return None

    def corte(fecha_iso, tipo=None):
        return sum(f["n"] for f in filas if f["f"] == fecha_iso and f["h"] < hora and (tipo is None or f["t"] == tipo))

    salida = {"hora": hora}
    for clave, tipo in (("nuevos", "Nuevo_Localizado"), ("contacto_mes", "Contacto_Mes"),
                        ("recontacto", "Recontacto_Mes"), ("total", None)):
        h = corte(hoy.isoformat(), tipo)
        prom = sum(corte(p, tipo) for p in previos) / len(previos)
        salida[clave] = {"hoy": h, "promedio": prom, "var": variacion(h, prom)}
    return salida


def por_grupo(historico, mes: str, hoy: date) -> list:
    """Contacto de cada grupo vs el mes anterior con los mismos días al cierre."""
    salida = []
    for g in GRUPOS:
        c = comparativo(historico, mes, hoy, grupo=g)
        salida.append({"grupo": g, "actual": c["actual"], "anterior": c["anterior"]["valor"],
                       "delta": c["actual"] - (c["anterior"]["valor"] or 0), "var": c["anterior"]["var"]})
    return salida


def resumen_semana_hora(filas, grupo="", operador="") -> dict:
    filas = _filtrar(filas, grupo, operador)
    celdas, dias, horas = {}, {}, {}
    for f in filas:
        for clave, dic in (((f["d"], f["h"]), celdas), (f["d"], dias), (f["h"], horas)):
            c = dic.setdefault(clave, [0, 0])
            c[0] += f["ges"]
            c[1] += f["con"]
    a_lista = lambda dic, nombre: [{nombre: k, "ges": v[0], "con": v[1], "tasa": v[1] / v[0] if v[0] else None}
                                   for k, v in sorted(dic.items())]
    return {
        "celdas": [{"d": k[0], "h": k[1], "ges": v[0], "con": v[1], "tasa": v[1] / v[0] if v[0] else None}
                   for k, v in sorted(celdas.items())],
        "dias": a_lista(dias, "d"),
        "horas": a_lista(horas, "h"),
    }


def mejor_franja(resumen: dict, minimo_gestiones=200) -> dict | None:
    horas = [h for h in resumen["horas"] if h["ges"] >= minimo_gestiones and h["tasa"] is not None]
    dias = [d for d in resumen["dias"] if d["ges"] >= minimo_gestiones and d["tasa"] is not None]
    if not horas or not dias:
        return None
    return {"hora": max(horas, key=lambda x: x["tasa"]), "dia": max(dias, key=lambda x: x["tasa"]),
            "hora_vol": max(horas, key=lambda x: x["con"])}


# ── Gráficas ────────────────────────────────────────────────────────────────

def _acumulada(diarios: dict, largo: int) -> list:
    salida, acum = [], 0
    for x in range(1, largo + 1):
        acum += diarios.get(x, 0)
        salida.append(acum)
    return salida


def a_dia_habil(por_mes: dict, habiles_de=dias_habiles) -> list:
    """Pasa filas diarias (f, g, o, n) de cada mes a filas de gráfica
    (m, d, o, g, v) con d = día hábil del mes. Un domingo o festivo suma al día
    hábil anterior (al primero si el mes empieza en festivo)."""
    suma = {}
    for m, filas in por_mes.items():
        hab = habiles_de(m)
        for f in filas:
            try:
                dia = date.fromisoformat(f["f"])
            except (TypeError, ValueError):
                continue
            d = max(1, posicion_habil(hab, dia))
            clave = (m, d, f["o"], f["g"])
            suma[clave] = suma.get(clave, 0) + (f["n"] or 0)
    return [{"m": k[0], "d": k[1], "o": k[2], "g": k[3], "v": v} for k, v in sorted(suma.items())]


def dias_y_proyeccion(filas, mes: str, serie: dict, grupo="", operador="", habiles_de=dias_habiles) -> list:
    """Cada día hábil del mes con su fecha real: lo que trajo (hasta el último día
    con dato) y, después, lo que proyecta la curva de la gráfica hasta el cierre."""
    hab = habiles_de(mes)
    por_dia = {}
    for f in _filtrar(filas, grupo, operador):
        if f["m"] == mes and f["d"] is not None:
            por_dia[int(f["d"])] = por_dia.get(int(f["d"]), 0) + (f["v"] or 0)
    dia_act, proy = serie.get("dia_actual") or 0, serie.get("proyeccion") or []
    salida, acum = [], 0
    for i, dia in enumerate(hab, 1):
        if i <= dia_act:
            v = por_dia.get(i, 0)
            acum += v
            salida.append({"d": i, "fecha": dia.isoformat(), "v": v, "acum": acum, "proyectado": False})
        elif i - dia_act < len(proy):
            nuevo_acum = proy[i - dia_act]
            salida.append({"d": i, "fecha": dia.isoformat(), "v": nuevo_acum - acum, "acum": nuevo_acum, "proyectado": True})
            acum = nuevo_acum
    return salida


def por_grupo_tipo(filas, tipo: str) -> list:
    """Cuántos de un tipo de contacto trajo cada grupo (filas ya filtradas)."""
    tot = {}
    for f in filas:
        if f["t"] == tipo:
            tot[f["g"]] = tot.get(f["g"], 0) + f["n"]
    return [{"grupo": g, "n": n} for g, n in sorted(tot.items(), key=lambda x: -x[1]) if n]


def contacto_dia_en_curso(agregados: dict, mes: str, hoy: date, hora: int, mejor=None, grupo="", operador="",
                          habiles_de=dias_habiles) -> dict:
    """Contactos de hoy hasta 'hora' (los tres tipos, el mismo total de "Hoy vs lo
    que viene del mes") contra el día del mes anterior y del mejor mes al que le
    faltaban los mismos días hábiles para el cierre, cortado a la misma hora.
    agregados: {mes: filas (f, h, g, o, t, n)}."""
    hab = habiles_de(mes)
    pos = posicion_habil(hab, hoy)
    restantes = len(hab) - pos

    def total(m, fecha_iso):
        return sum(f["n"] for f in _filtrar(agregados.get(m, []), grupo, operador)
                   if f["f"] == fecha_iso and f["h"] < hora)

    actual = total(mes, hoy.isoformat())

    def punto(m):
        if not m or m not in agregados:
            return None
        hab_m = habiles_de(m)
        k = len(hab_m) - restantes
        if k < 1:
            return None
        v = total(m, hab_m[k - 1].isoformat())
        return {"mes": m, "dia": k, "fecha": hab_m[k - 1].isoformat(), "valor": v, "dif": actual - v,
                "var": variacion(actual, v)}

    return {"dia": pos, "restantes": restantes, "actual": actual, "hora": hora,
            "anterior": punto(mes_anterior(mes)), "mejor": punto(mejor)}


def dia_en_curso(filas, mes_actual: str, largos: dict, mejor=None, grupo="", operador="", dia_actual=None) -> dict:
    """Lo que se lleva en el día del eje en curso contra el día al que le faltaban
    los mismos días para el cierre en el mes anterior y en el mejor mes."""
    por = {}
    for f in _filtrar(filas, grupo, operador):
        if f["d"] is not None:
            clave = (f["m"], int(f["d"]))
            por[clave] = por.get(clave, 0) + (f["v"] or 0)
    if dia_actual is None:
        dias = [int(f["d"]) for f in filas if f["m"] == mes_actual and f["d"] is not None and f["v"]]
        dia_actual = max(dias) if dias else 0
    restantes = largos.get(mes_actual, dia_actual) - dia_actual
    actual = por.get((mes_actual, dia_actual), 0)

    def punto(m):
        if not m or m not in largos:
            return None
        d = largos[m] - restantes
        if d < 1:
            return None
        v = por.get((m, d), 0)
        return {"mes": m, "dia": d, "valor": v, "dif": actual - v, "var": variacion(actual, v)}

    return {"dia": dia_actual, "restantes": restantes, "actual": actual,
            "anterior": punto(mes_anterior(mes_actual)), "mejor": punto(mejor)}


def serie_grafica(filas, mes_actual: str, largos: dict, grupo="", operador="", dia_actual=None) -> dict:
    """Acumulado día a día por mes, mejor mes y proyección del mes en curso.

    largos: {mes: último día del eje}. dia_actual: hasta qué día llega el mes en
    curso (por defecto, el último día con datos de todos los operadores)."""
    filas_f = _filtrar(filas, grupo, operador)
    por_mes = {}
    for f in filas_f:
        if f["d"] is None:
            continue
        por_mes.setdefault(f["m"], {})
        por_mes[f["m"]][int(f["d"])] = por_mes[f["m"]].get(int(f["d"]), 0) + (f["v"] or 0)
    if dia_actual is None:
        dias_act = [int(f["d"]) for f in filas if f["m"] == mes_actual and f["d"] is not None and f["v"]]
        dia_actual = max(dias_act) if dias_act else 0
    meses = sorted(set(largos) | set(por_mes))
    series = {}
    for m in meses:
        largo = dia_actual if m == mes_actual else largos.get(m, max(por_mes.get(m, {0: 0})))
        series[m] = _acumulada(por_mes.get(m, {}), largo)
    cerrados = [m for m in meses if m < mes_actual and series[m] and series[m][-1] > 0]
    mejor = max(cerrados, key=lambda m: series[m][-1]) if cerrados else None

    # Proyección: forma promedio de los meses cerrados según los días que faltan.
    largo_act = largos.get(mes_actual, dia_actual)
    actual = series.get(mes_actual, [])
    proyeccion = None
    if actual and dia_actual:
        v_hoy = actual[-1]

        def parte(m, faltan):
            s = series[m]
            x = len(s) - faltan
            return (s[x - 1] / s[-1]) if 1 <= x <= len(s) else None

        def forma(faltan):
            partes = [p for p in (parte(m, faltan) for m in cerrados) if p]
            return sum(partes) / len(partes) if partes else None

        f_hoy = forma(largo_act - dia_actual)
        total = (v_hoy / f_hoy) if f_hoy else (v_hoy / dia_actual * largo_act)
        proyeccion = []
        for x in range(dia_actual, largo_act + 1):
            fx = forma(largo_act - x)
            proyeccion.append(round(total * fx) if (fx and f_hoy) else round(v_hoy / dia_actual * x))
        proyeccion[0] = v_hoy
        proyeccion[-1] = round(total)

    def valor_en(m, x):
        s = series.get(m) or []
        return s[min(x, len(s)) - 1] if s and x >= 1 else None

    ant = mes_anterior(mes_actual)
    v_act = actual[-1] if actual else 0
    v_ant = valor_en(ant, dia_actual) if ant in series else None
    v_mejor_punto = valor_en(mejor, dia_actual) if mejor else None
    return {
        "series": series, "mejor": mejor, "dia_actual": dia_actual, "largo_actual": largo_act,
        "proyeccion": proyeccion,
        "resumen": {
            "actual": v_act, "anterior": v_ant, "var_anterior": variacion(v_act, v_ant),
            "mejor_mes": mejor, "mejor_mismo_dia": v_mejor_punto, "var_mejor": variacion(v_act, v_mejor_punto),
            "mejor_total": series[mejor][-1] if mejor else None,
            "proyeccion_total": proyeccion[-1] if proyeccion else None,
        },
    }


def tabla_operadores(series_por_kpi: dict, mes_actual: str, grupo="", operador="") -> list:
    """Cada operador: lo que va en contacto, cierres y recaudo vs el mes anterior
    al mismo día del eje de cada gráfica. Marca el que peor va."""
    ant = mes_anterior(mes_actual)
    operadores = {}
    for kpi, (filas, dia) in series_por_kpi.items():
        for f in _filtrar(filas, grupo, operador):
            if f["m"] not in (mes_actual, ant) or f["d"] is None or int(f["d"]) > dia:
                continue
            o = operadores.setdefault(f["o"], {"operador": f["o"], "grupo": f["g"]})
            k = o.setdefault(kpi, {"actual": 0, "anterior": 0})
            k["actual" if f["m"] == mes_actual else "anterior"] += f["v"] or 0
    salida = list(operadores.values())
    caida_total = {kpi: 0 for kpi in series_por_kpi}
    for o in salida:
        vars_ = []
        for kpi in series_por_kpi:
            k = o.setdefault(kpi, {"actual": 0, "anterior": 0})
            k["var"] = variacion(k["actual"], k["anterior"])
            k["dif"] = k["actual"] - k["anterior"]
            if k["dif"] < 0:
                caida_total[kpi] += k["dif"]
            if k["var"] is not None:
                vars_.append(k["var"])
        o["var_promedio"] = sum(vars_) / len(vars_) if vars_ else None
    # Qué parte de la caída de los operadores que bajan explica cada uno.
    for o in salida:
        for kpi in series_por_kpi:
            k = o[kpi]
            k["parte_caida"] = (k["dif"] / caida_total[kpi]) if k["dif"] < 0 and caida_total[kpi] else None
    con_var = [o for o in salida if o["var_promedio"] is not None]
    if con_var:
        min(con_var, key=lambda o: o["var_promedio"])["peor"] = True
    for kpi in series_por_kpi:
        con = [o for o in salida if o[kpi]["var"] is not None and o[kpi]["anterior"] > 0]
        if con:
            min(con, key=lambda o: o[kpi]["var"])[kpi]["peor"] = True
    salida.sort(key=lambda o: (o["grupo"], o["operador"]))
    return salida


# ── Embudo y recuperación de perdidos ───────────────────────────────────────

CAMPOS_EMBUDO = ("base", "con", "ven", "cie", "rec_con", "rec_cie", "prox")


def _sumar(filas) -> dict:
    tot = {c: 0 for c in CAMPOS_EMBUDO}
    for f in filas:
        for c in CAMPOS_EMBUDO:
            tot[c] += f.get(c) or 0
    return tot


def _tasas(t: dict) -> dict:
    return {**t, "p_con": _pct(t["con"], t["base"]), "p_ven": _pct(t["ven"], t["con"]),
            "p_cie": _pct(t["cie"], t["ven"]), "rec_por_con": _pct(t["rec_con"], t["con"]),
            "rec_por_cie": _pct(t["rec_cie"], t["cie"])}


def embudo(filas, grupo="", operador="") -> dict:
    """Embudo por Estado_Contacto_Inicio_Mes (y total): clientes → contactados →
    ventas → cierres → recaudo, con sus tasas."""
    filas = _filtrar(filas, grupo, operador)
    salida = {e: _tasas(_sumar(f for f in filas if f["e"] == e)) for e in ESTADOS_INICIO}
    salida["TOTAL"] = _tasas(_sumar(filas))
    return salida


def perdidos_por_operador(filas, grupo="", operador="") -> list:
    """Por operador: clientes que empezaron el mes en PERDIDO, cuántos van
    contactados, ventas y recaudo de ellos, y clientes próximos a perderse."""
    ops = {}
    for f in _filtrar(filas, grupo, operador):
        o = ops.setdefault(f["o"], {"operador": f["o"], "grupo": f["g"], "clientes": 0, "perdidos": 0,
                                    "con": 0, "ven": 0, "rec_con": 0, "prox": 0})
        o["clientes"] += f["base"]
        o["prox"] += f["prox"]
        if f["e"] == "PERDIDO":
            for c in ("con", "ven", "rec_con"):
                o[c] += f[c]
            o["perdidos"] += f["base"]
    salida = [o for o in ops.values() if o["perdidos"] or o["prox"]]
    for o in salida:
        o["p_con"] = _pct(o["con"], o["perdidos"])
        o["p_prox"] = _pct(o["prox"], o["clientes"])
    salida.sort(key=lambda o: -o["perdidos"])
    return salida


# ── Clientes ────────────────────────────────────────────────────────────────

CAMPOS_CLIENTES = ("total", "loc", "loc_con", "loc_sin", "no_loc", "perdidos")


def clientes_por_grupo(filas) -> list:
    grupos = {}
    for f in filas:
        g = grupos.setdefault(f["g"], {"grupo": f["g"], "operadores": [], **{c: 0 for c in CAMPOS_CLIENTES}})
        g["operadores"].append(f)
        for c in CAMPOS_CLIENTES:
            g[c] += f[c] or 0
    salida = sorted(grupos.values(), key=lambda g: -g["total"])
    for g in salida:
        g["operadores"].sort(key=lambda o: -o["total"])
    return salida


def _pct(a, b):
    return a / b if b else None


# ─────────────────────────────────────────────────────────────────────────────
# Alertas: {nivel, seccion, titulo (corto), detalle}
# ─────────────────────────────────────────────────────────────────────────────

def _f_pct(v, d=1):
    return "–" if v is None else f"{v * 100:+.{d}f}%".replace(".", ",")


def _f_num(v):
    return "–" if v is None else f"{v:,.0f}".replace(",", ".")


def _f_dinero(v, signo=False):
    if v is None:
        return "–"
    s = "-" if v < 0 else ("+" if signo and v > 0 else "")
    a = abs(v)
    if a >= 1e6:
        return f"{s}${a / 1e6:,.1f} M".replace(",", "#").replace(".", ",").replace("#", ".")
    return f"{s}${a:,.0f}".replace(",", ".")


def _f_dif(v, dinero=False):
    """Diferencia con signo: +1.234 / -$12,3 M."""
    if v is None:
        return "–"
    return _f_dinero(v, signo=True) if dinero else ("+" if v > 0 else "") + _f_num(v)


NOMBRES_KPI = {"contactos": "contacto", "cierres": "cierres", "ventas": "acuerdos", "recaudo": "recaudo"}


def _alerta(nivel_, seccion, titulo, detalle):
    return {"nivel": nivel_, "seccion": seccion, "titulo": titulo, "detalle": detalle}


def alertas_diario(comp, grupos, hoy_prom, kpis, kpis_ant) -> list:
    sal = []
    var = comp["anterior"]["var"]
    if var is not None:
        n = nivel(var)
        r = comp["restantes_cruce"]
        punto = f"a {r} días del cierre" if r else "al cierre del mes"
        dif = comp["actual"] - comp["anterior"]["valor"]
        sal.append(_alerta(n if n != "flat" else "good" if var >= 0 else "warn", "Diario",
                           f"Contacto {_f_pct(var)} ({_f_dif(dif)}) vs {comp['anterior']['mes']} {punto}",
                           f"Al día hábil {comp['dia_dato']} ({comp['fecha']}, último dato de Contactos_Dias_Habiles) "
                           f"van {_f_num(comp['actual'])} contactos; el mes anterior, faltando los mismos {r} días "
                           f"hábiles ({comp['anterior']['fecha']}), iba en {_f_num(comp['anterior']['valor'])}."))
    mp = comp.get("mejor_mismo_punto")
    if mp and mp["var"] is not None and mp["var"] < UMBRAL_ATENCION:
        sal.append(_alerta(nivel(mp["var"]), "Diario",
                           f"{_f_pct(mp['var'])} ({_f_dif(comp['actual'] - mp['valor'])}) frente al mejor mes "
                           f"({mp['mes']}) al mismo punto",
                           f"{mp['mes']} llevaba {_f_num(mp['valor'])} contactos faltando los mismos días; "
                           f"este mes van {_f_num(comp['actual'])}."))
    if hoy_prom:
        for clave, nombre in (("nuevos", "nuevo localizado"), ("contacto_mes", "contacto mes"), ("total", "contacto total")):
            d = hoy_prom[clave]
            if d["var"] is not None and d["var"] <= UMBRAL_ATENCION and d["promedio"] >= 5:
                sal.append(_alerta(nivel(d["var"]), "Diario",
                                   f"El {nombre} de hoy va {_f_pct(d['var'])} ({_f_dif(round(d['hoy'] - d['promedio']))}) "
                                   f"vs lo que viene del mes",
                                   f"Hasta las {hoy_prom['hora']}:00 van {_f_num(d['hoy'])}; el promedio de los "
                                   f"días hábiles anteriores del mes a esa hora es {_f_num(d['promedio'])}."))
    caidas = sorted([g for g in grupos if g["delta"] < 0 and g["anterior"]], key=lambda g: g["delta"])
    if caidas and (var or 0) < 0:
        g = caidas[0]
        total_caida = sum(x["delta"] for x in grupos if x["delta"] < 0)
        sal.append(_alerta(nivel(g["var"]), "Diario",
                           f"{g['grupo']} es el grupo que más hace caer el contacto acumulado ({_f_dif(g['delta'])}, "
                           f"{g['delta'] / total_caida * 100:.0f}% de la caída)",
                           f"{g['grupo']} lleva {_f_num(g['actual'])} contactos únicos vs {_f_num(g['anterior'])} del mes "
                           f"anterior al mismo punto ({_f_pct(g['var'])}); explica {_f_num(-g['delta'])} de los "
                           f"{_f_num(-total_caida)} contactos que pierden los grupos que bajan."))
    subidas = sorted([g for g in grupos if g["delta"] > 0 and g["anterior"]], key=lambda g: -g["delta"])
    if subidas:
        g = subidas[0]
        sal.append(_alerta("good", "Diario", f"{g['grupo']} es el grupo que más empuja el contacto "
                                             f"({_f_pct(g['var'])}, {_f_dif(g['delta'])})",
                           f"{g['grupo']} suma {_f_num(g['delta'])} contactos únicos más que el mes anterior al mismo punto."))
    if kpis["pct_recontacto"] is not None and kpis_ant and kpis_ant.get("pct_recontacto"):
        dif = kpis["pct_recontacto"] - kpis_ant["pct_recontacto"]
        if dif >= 0.03:
            sal.append(_alerta("warn", "Diario", f"El recontacto sube {dif * 100:.1f} puntos frente al mes anterior".replace(".", ","),
                               f"El {kpis['pct_recontacto'] * 100:.1f}% de los contactos del mes son recontactos; el mes anterior, "
                               f"al mismo punto, era {kpis_ant['pct_recontacto'] * 100:.1f}%.".replace(".", ",")))
    return sal


def alertas_franjas(actual: dict, anterior: dict) -> list:
    sal = []
    m = mejor_franja(actual)
    if m:
        dias = ["", "domingo", "lunes", "martes", "miércoles", "jueves", "viernes", "sábado"]
        sal.append(_alerta("good", "Diario", f"Mejor franja: {m['hora']['h']}:00 · mejor día: {dias[m['dia']['d']]}",
                           f"A las {m['hora']['h']}:00 se contacta el {m['hora']['tasa'] * 100:.1f}% de lo que se gestiona; "
                           f"el {dias[m['dia']['d']]} el {m['dia']['tasa'] * 100:.1f}%. La hora con más contactos es "
                           f"las {m['hora_vol']['h']}:00 ({_f_num(m['hora_vol']['con'])}).".replace(".", ",", 2)))
    a = mejor_franja(anterior) if anterior else None
    if m and a and a["hora"]["h"] != m["hora"]["h"]:
        sal.append(_alerta("warn", "Diario", f"La mejor hora cambió: {a['hora']['h']}:00 → {m['hora']['h']}:00",
                           "El mes anterior la hora con mejor tasa de contacto era otra; revisar si conviene mover "
                           "la intensidad de marcación."))
    return sal


def alertas_graficas(resumenes: dict, operadores: list, embudo_=None, perdidos=None, mes_prox=None) -> list:
    sal = []
    for kpi, r in resumenes.items():
        dinero = kpi == "recaudo"
        fmt = _f_dinero if dinero else _f_num
        nombre = NOMBRES_KPI[kpi].capitalize()
        v = r["var_anterior"]
        if v is not None:
            n = nivel(v)
            dif = r["actual"] - r["anterior"]
            sal.append(_alerta(n if n != "flat" else "good" if v >= 0 else "warn", "Gráficas",
                               f"{nombre} {_f_pct(v)} ({_f_dif(dif, dinero)}) vs el mes anterior al mismo día",
                               f"Van {fmt(r['actual'])} contra {fmt(r['anterior'])} del mes anterior al mismo día. "
                               f"Proyección del mes: {fmt(r['proyeccion_total'])}"
                               + (f"; el mejor mes ({r['mejor_mes']}) cerró en {fmt(r['mejor_total'])}." if r["mejor_mes"] else ".")))
        if r["proyeccion_total"] and r["mejor_total"] and r["proyeccion_total"] > r["mejor_total"]:
            sal.append(_alerta("good", "Gráficas",
                               f"{nombre} proyecta superar el mejor mes "
                               f"({_f_dif(r['proyeccion_total'] - r['mejor_total'], dinero)})",
                               f"La proyección ({fmt(r['proyeccion_total'])}) supera el cierre de {r['mejor_mes']} "
                               f"({fmt(r['mejor_total'])})."))
    for kpi in ("recaudo", "cierres", "ventas", "contactos"):
        if not operadores or kpi not in operadores[0]:
            continue
        dinero = kpi == "recaudo"
        fmt = _f_dinero if dinero else _f_num
        caidos = sorted([o for o in operadores if o[kpi]["var"] is not None and o[kpi]["anterior"] > 0
                         and o[kpi]["var"] < UMBRAL_ATENCION],
                        key=lambda o: o[kpi]["dif"])[:3]
        if caidos:
            lista = ", ".join(f"{o['operador']} ({_f_pct(o[kpi]['var'])}, {_f_dif(o[kpi]['dif'], dinero)})" for o in caidos)
            caida = sum(o[kpi]["dif"] for o in operadores if o[kpi]["dif"] < 0)
            detalle = "; ".join(
                f"{o['operador']}: {fmt(o[kpi]['actual'])} vs {fmt(o[kpi]['anterior'])}, "
                f"explica el {(o[kpi]['parte_caida'] or 0) * 100:.0f}% de la caída" for o in caidos)
            sal.append(_alerta(nivel(caidos[0][kpi]["var"]), "Gráficas",
                               f"Más caídas en {NOMBRES_KPI[kpi]}: {lista}",
                               f"Contra el mes anterior al mismo día — {detalle}. Los operadores que bajan "
                               f"pierden {_f_dif(caida, dinero)} en total."))
    if embudo_:
        nombres = {"LOCALIZADO": "localizados", "NO_LOCALIZADO": "no localizados", "PERDIDO": "perdidos"}
        for e, (act, ant) in embudo_.items():
            if act["p_con"] is None or not ant or ant.get("p_con") is None:
                continue
            dif = act["p_con"] - ant["p_con"]
            if dif <= -0.03:
                faltan = round(ant["p_con"] * act["base"]) - act["con"]
                sal.append(_alerta("warn", "Gráficas",
                                   f"Contacto de {nombres.get(e, e)} {dif * 100:+.1f} pts vs el cierre del mes "
                                   f"anterior ({_f_num(faltan)} clientes)".replace(".", ",", 1),
                                   f"Va contactado el {act['p_con'] * 100:.1f}% de los que empezaron el mes como "
                                   f"{e}; el mes anterior cerró en {ant['p_con'] * 100:.1f}%. A esa tasa serían "
                                   f"{_f_num(faltan)} contactos más.".replace(".", ",", 2)))
    if perdidos:
        total = sum(o["prox"] for o in perdidos)
        if total:
            top = sorted(perdidos, key=lambda o: -o["prox"])[:3]
            lista = ", ".join(f"{o['operador']} ({_f_num(o['prox'])})" for o in top)
            sal.append(_alerta("crit" if total >= 1000 else "warn", "Gráficas",
                               f"{_f_num(total)} clientes próximos a perderse · más en {lista}",
                               f"Su último contacto fue en {mes_prox}: si no se contactan este mes pasan a PERDIDO. "
                               f"Descárgalos con el botón 'Descargar próximos a perderse'."))
    return sal


def alertas_clientes(grupos: list, grupos_ant: list) -> list:
    sal = []
    ant = {g["grupo"]: g for g in grupos_ant or []}
    con_total = [g for g in grupos if g["total"] >= 500]
    if con_total:
        g = max(con_total, key=lambda x: _pct(x["perdidos"], x["total"]))
        p_perd = _pct(g["perdidos"], g["total"])
        sal.append(_alerta("warn", "Clientes", f"{g['grupo']} es el grupo con más PERDIDOS ({p_perd * 100:.0f}%)",
                           f"{_f_num(g['perdidos'])} de {_f_num(g['total'])} clientes del grupo están en PERDIDO."))
    for g in grupos:
        p_con = _pct(g["loc_con"], g["loc"])
        a = ant.get(g["grupo"])
        p_con_ant = _pct(a["loc_con"], a["loc"]) if a else None
        if p_con is not None and p_con_ant:
            dif = p_con - p_con_ant
            if dif <= -0.03:
                sal.append(_alerta("crit" if dif <= -0.08 else "warn", "Clientes",
                                   f"{g['grupo']}: localizados con contacto {dif * 100:+.1f} pts".replace(".", ","),
                                   f"Va en {p_con * 100:.1f}% de los localizados contactados; el mes anterior, al mismo "
                                   f"punto, iba en {p_con_ant * 100:.1f}%.".replace(".", ",")))
    ops = [o for g in grupos for o in g["operadores"] if o["loc"] >= 300]
    if ops:
        peor = max(ops, key=lambda o: _pct(o["loc_sin"], o["loc"]))
        sal.append(_alerta("warn", "Clientes",
                           f"{peor['o']} tiene el {_pct(peor['loc_sin'], peor['loc']) * 100:.0f}% de localizados sin contacto",
                           f"{_f_num(peor['loc_sin'])} de {_f_num(peor['loc'])} localizados de {peor['o']} no se han "
                           f"contactado este mes: es el operador con más pendientes en proporción."))
    return sal



# ─────────────────────────────────────────────────────────────────────────────
# Seguimiento de tareas (bases cargadas)
# ─────────────────────────────────────────────────────────────────────────────
# Cada tarea es una lista de Contacto__c cargada a una hora. Desde esa hora:
#   gestionados = clientes con alguna gestión en Gestion_Oportunidad__c o con
#                 Fecha_ultima_gestion del intradía posterior (ahí llegan los
#                 "No contactado-wolkvox" del predictivo, cuando se actualiza);
#   efectivos   = clientes con gestión "Cliente contactado";
#   acuerdos    = Fecha_Acuerdo_de_Pago__c_1 desde el día de carga (intradía).
# % contactabilidad = efectivos / registros; % efectividad de gestión =
# efectivos / gestionados. Sin web, Facebook ni Instagram.

SEG_CANALES_EXCLUIDOS = ("PAGINA WEB", "FACEBOOK", "INSTAGRAM")
SEG_MIN_MINUTOS = 20       # antes de esto no se califica la tarea
SEG_MIN_MALA = 30          # minutos para declararla mala
SEG_BUENA = 1.15           # contactabilidad ≥ 115% de la referencia del día
SEG_MALA = 0.85            # contactabilidad < 85% de la referencia del día
SEG_AGOTADA = 0.8          # gestionados / registros: la base ya se recorrió

def sql_seguimiento_gestiones() -> str:
    return f"""
SELECT Contacto__c, DATETIME(Fecha_Gestion__c, '{TZ}') AS f, {sql_contactado('Estado_Contacto__c')} AS c
FROM `{P}.SalesForce.Gestion_Oportunidad__c`
WHERE Fecha_Gestion__c >= TIMESTAMP(@inicio, '{TZ}')
  AND Contacto__c IN UNNEST(@ids)
  AND NOT IFNULL(IsDeleted, FALSE)
  AND UPPER(TRIM(IFNULL(Canal__c, ''))) NOT IN ({_lista(SEG_CANALES_EXCLUIDOS)})
"""


def sql_seguimiento_intradia() -> str:
    return f"""
SELECT Contacto__c, MAX(Fecha_ultima_gestion) AS ult, MAX(DATE(Fecha_Acuerdo_de_Pago__c_1)) AS acuerdo
FROM `{P}.Campanas.Campanas_intradia`
WHERE Contacto__c IN UNNEST(@ids)
GROUP BY 1
"""


def medir_tareas(client, tareas: list, ahora: datetime) -> dict:
    """{id: {registros, gestionados, efectivos, acuerdos, gestiones}} de las
    tareas [{id, desde, hasta, contactos}] (datetimes de Colombia sin zona).
    Dos consultas (gestiones desde la primera carga e intradía) y el cruce
    por tarea aquí: con los Contacto__c en UNNEST tardan segundos."""
    from google.cloud import bigquery
    tareas = [t for t in tareas if t["contactos"]]
    if not tareas:
        return {}
    fin = ahora.replace(tzinfo=None)
    ids = sorted({c for t in tareas for c in t["contactos"]})
    config = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ArrayQueryParameter("ids", "STRING", ids),
        bigquery.ScalarQueryParameter("inicio", "STRING", min(t["desde"] for t in tareas).date().isoformat()),
    ])
    with ThreadPoolExecutor(max_workers=2) as ex:
        fg = ex.submit(lambda: list(client.query(sql_seguimiento_gestiones(), job_config=config).result()))
        fi = ex.submit(lambda: list(client.query(sql_seguimiento_intradia(), job_config=config).result()))
        gestiones, intradia = fg.result(), {f["Contacto__c"]: f for f in fi.result()}
    por_cliente = {}
    for g in gestiones:
        por_cliente.setdefault(g["Contacto__c"], []).append((g["f"], bool(g["c"])))
    salida = {}
    for t in tareas:
        desde, hasta = t["desde"], t["hasta"] or fin
        m = {"registros": 0, "gestionados": 0, "efectivos": 0, "acuerdos": 0, "gestiones": 0}
        for c in dict.fromkeys(t["contactos"]):
            lineas = [x for x in por_cliente.get(c, ()) if desde <= x[0] < hasta]
            i = intradia.get(c)
            barrido = bool(i and i["ult"] and desde <= i["ult"] < hasta)
            m["registros"] += 1
            m["gestiones"] += len(lineas)
            m["gestionados"] += bool(lineas) or barrido
            m["efectivos"] += any(x[1] for x in lineas)
            m["acuerdos"] += bool(i and i["acuerdo"] and i["acuerdo"] >= desde.date())
        salida[t["id"]] = m
    return salida


# Campañas del marcador (EstaQ, SalesForce.Campanas_Marcador) como tareas: no
# hay que cargarlas a mano. Una tarea por CodCampanna con filas en el día;
# clientes = Info1 (Contacto__c); desde = primer FechaInicioMarcacion del día
# (una campaña que viene de días anteriores, desde su primera llamada del día:
# FechaMod); hasta = ahora si es
# hoy, si no la última llamada (FechaMod). Las medidas se cruzan en BigQuery
# (son decenas de miles de clientes, no caben cómodos en un UNNEST).
#
# Un cliente puede estar en varias campañas el mismo día (un audio del
# aplicativo y un predictivo cargado por fuera): cada gestión cuenta solo para
# UNA campaña, la que llamó al cliente por última vez antes de la gestión
# (FechaMod de su fila, con MARCADOR_TOLERANCIA_MIN de margen porque el
# marcador guarda la fila al colgar, después de que el asesor tipifica). Una
# gestión sin llamada antes no es de ninguna campaña. El acuerdo va a la
# campaña de su último contacto efectivo; sin contacto efectivo de una campaña,
# a ninguna.
MARCADOR_TOLERANCIA_MIN = 10

def sql_seguimiento_marcador() -> str:
    return f"""
WITH filas AS (
  SELECT CodCampanna AS id, TRIM(REGEXP_REPLACE(Nombre, r'\\s+', ' ')) AS nombre, Tipo AS tipo, TRIM(Info1) AS c,
         SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaInicioMarcacion) AS ini,
         SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod) AS modif
  FROM `{P}.SalesForce.Campanas_Marcador`
  WHERE Fecha = @dia AND IFNULL(TRIM(Info1), '') != ''
),
camp AS (
  SELECT id, ANY_VALUE(nombre) AS nombre, ANY_VALUE(tipo) AS tipo,
         GREATEST(DATETIME(@dia), IF(MIN(ini) >= DATETIME(@dia), MIN(ini), IFNULL(MIN(modif), MIN(ini)))) AS desde,
         MAX(modif) AS ultima
  FROM filas GROUP BY id
),
camp_v AS (
  SELECT *, IF(@hoy, @ahora, GREATEST(IFNULL(ultima, desde), desde)) AS hasta FROM camp
),
cli AS (SELECT DISTINCT id, c FROM filas),
llamadas AS (
  SELECT id, c, MAX(IFNULL(modif, ini)) AS t FROM filas GROUP BY 1, 2
),
ges AS (
  SELECT Contacto__c AS c, DATETIME(Fecha_Gestion__c, '{TZ}') AS f, {sql_contactado('Estado_Contacto__c')} AS e,
         COUNT(*) AS n
  FROM `{P}.SalesForce.Gestion_Oportunidad__c`
  WHERE Fecha_Gestion__c >= TIMESTAMP(DATETIME(@dia), '{TZ}')
    AND Contacto__c IN (SELECT c FROM cli)
    AND NOT IFNULL(IsDeleted, FALSE)
    AND UPPER(TRIM(IFNULL(Canal__c, ''))) NOT IN ({_lista(SEG_CANALES_EXCLUIDOS)})
  GROUP BY 1, 2, 3
),
-- Cada gestión, a la campaña que llamó al cliente por última vez antes de ella.
asignada AS (
  SELECT l.id, g.c, g.f, g.e, g.n
  FROM ges g
  JOIN llamadas l ON l.c = g.c AND l.t <= DATETIME_ADD(g.f, INTERVAL {MARCADOR_TOLERANCIA_MIN} MINUTE)
  JOIN camp_v v ON v.id = l.id AND g.f >= v.desde AND g.f < v.hasta
  WHERE l.t IS NOT NULL
  QUALIFY ROW_NUMBER() OVER (PARTITION BY g.c, g.f, g.e ORDER BY l.t DESC, l.id DESC) = 1
),
-- El acuerdo, a la campaña del último contacto efectivo del cliente.
acuerdo_de AS (
  SELECT c, ARRAY_AGG(id ORDER BY f DESC LIMIT 1)[OFFSET(0)] AS id FROM asignada WHERE e GROUP BY c
),
intra AS (
  SELECT Contacto__c AS c, MAX(Fecha_ultima_gestion) AS ult, MAX(DATE(Fecha_Acuerdo_de_Pago__c_1)) AS acuerdo,
         ANY_VALUE(Operado_Por__c) AS operador, ANY_VALUE(localizado_historico) AS loc
  FROM `{P}.Campanas.Campanas_intradia`
  WHERE Contacto__c IN (SELECT c FROM cli)
  GROUP BY 1
),
por_cli AS (
  SELECT cli.id, cli.c, IFNULL(SUM(a.n), 0) AS gestiones, IFNULL(LOGICAL_OR(a.e), FALSE) AS efectivo
  FROM cli LEFT JOIN asignada a ON a.id = cli.id AND a.c = cli.c
  GROUP BY 1, 2
)
SELECT v.id, v.nombre, v.tipo, v.desde, v.hasta, v.ultima,
       COUNT(*) AS registros,
       SUM(p.gestiones) AS gestiones,
       COUNTIF(p.gestiones > 0 OR (i.ult >= v.desde AND i.ult < v.hasta)) AS gestionados,
       COUNTIF(p.efectivo) AS efectivos,
       COUNTIF(ad.id = p.id AND i.acuerdo >= DATE(v.desde)) AS acuerdos,
       APPROX_TOP_COUNT(i.operador, 1)[SAFE_OFFSET(0)].value AS operador,
       COUNTIF(i.loc = 'NO_LOCALIZADO') AS no_localizados
FROM por_cli p JOIN camp_v v USING (id)
LEFT JOIN intra i ON i.c = p.c
LEFT JOIN acuerdo_de ad ON ad.c = p.c
GROUP BY 1, 2, 3, 4, 5, 6
ORDER BY v.desde, v.id
"""


def grupo_marcador(tipo, no_localizados, registros) -> str:
    """Grupo de comparación de una campaña del marcador. El predictivo se parte
    en Localización (más de la mitad de sus clientes con localizado_historico =
    NO_LOCALIZADO en el intradía: nunca contactados, su contacto es un nuevo
    localizado) y Contacto (el resto: LOCALIZADO y PERDIDO, y las campañas cuyos
    clientes no están en el intradía). Las dos métricas del área (jcdelgadillo
    26/11/2026): antes Localización era «menos de la mitad LOCALIZADO» y metía
    perdidos y bases mixtas, y el área de Localización veía contactos que no
    eran nuevos localizados."""
    tipo = tipo or "Marcador"
    if tipo != "Predictivo":
        return tipo
    return ("Predictivo · Localización" if registros and no_localizados * 2 > registros
            else "Predictivo · Contacto")


def medir_marcador(client, dia: date, ahora: datetime):
    """Tareas [{id, nombre, operador, objetivo, estrategia, desde, hasta,
    registros, contactos, origen}] y medidas {id: {...}} de las campañas del
    marcador del día, con la misma forma que las tareas cargadas a mano."""
    from google.cloud import bigquery
    ahora = ahora.replace(tzinfo=None, second=0, microsecond=0)
    hoy = dia == ahora.date()
    config = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter("dia", "DATE", dia),
        bigquery.ScalarQueryParameter("hoy", "BOOL", hoy),
        bigquery.ScalarQueryParameter("ahora", "DATETIME", ahora),
    ])
    tareas, medidas = [], {}
    for f in client.query(sql_seguimiento_marcador(), job_config=config).result():
        clave = f"m{f['id']}"
        grupo = grupo_marcador(f["tipo"], f["no_localizados"], f["registros"])
        tareas.append({"id": clave, "nombre": f["nombre"] or f"Campaña {f['id']}", "operador": f["operador"] or "",
                       "objetivo": f["tipo"] or "", "estrategia": f"Marcador · {grupo} · campaña {f['id']}",
                       "desde": f["desde"], "hasta": None if hoy else f["hasta"], "registros": f["registros"],
                       "contactos": [], "origen": "marcador", "grupo": grupo,
                       "campana": f["id"],
                       "ultima": f["ultima"].strftime("%Y-%m-%d %H:%M") if f["ultima"] else ""})
        medidas[clave] = {k: int(f[k] or 0) for k in ("registros", "gestionados", "efectivos", "acuerdos", "gestiones")}
    return tareas, medidas


def veredicto(m: dict, minutos: float, referencia) -> dict:
    """Si la tarea va bien o mal contra la contactabilidad de todas las tareas
    del día (referencia) y qué hacer: cambiarla o cargar más de lo mismo."""
    reg = m.get("registros") or 0
    c = _pct(m.get("efectivos", 0), reg)
    cobertura = _pct(m.get("gestionados", 0), reg) or 0
    r = c / referencia if c is not None and referencia else None
    agotada = cobertura >= SEG_AGOTADA
    if not reg:
        return {"estado": "espera", "titulo": "Sin registros", "accion": "La tarea no tiene clientes."}
    if minutos < SEG_MIN_MINUTOS:
        return {"estado": "espera", "titulo": "Muy pronto",
                "accion": f"Lleva {minutos:.0f} min: espera a los {SEG_MIN_MINUTOS} para calificarla."}
    if r is None:
        return {"estado": "espera", "titulo": "Sin referencia",
                "accion": "Todavía no hay contactos en las tareas del día para comparar."}
    if r >= SEG_BUENA:
        return {"estado": "buena", "titulo": "Buena",
                "accion": ("Ya recorrió la base: carga nuevos contactos de la misma naturaleza." if agotada else
                           "Déjala correr y prepara más contactos de la misma naturaleza.")}
    if r < SEG_MALA:
        if minutos < SEG_MIN_MALA:
            return {"estado": "regular", "titulo": "Va floja",
                    "accion": "Contacta por debajo del día; revísala de nuevo en 10 minutos."}
        return {"estado": "mala", "titulo": "Mala",
                "accion": "Cámbiala: otra estrategia, franja o canal para este operador."}
    return {"estado": "regular", "titulo": "Regular",
            "accion": ("Ya recorrió la base y contacta como el promedio: carga más de la misma naturaleza."
                       if agotada else "Contacta como el promedio del día: mantenla.")}


def seguimiento_tareas(tareas: list, medidas: dict, ahora: datetime) -> dict:
    """Filas de la pantalla con %, minutos y veredicto, y los totales del día.
    La referencia es la contactabilidad de todas las tareas juntas."""
    fin = ahora.replace(tzinfo=None)
    filas, tot = [], {k: 0 for k in ("registros", "gestionados", "efectivos", "acuerdos", "gestiones")}
    for t in tareas:
        m = medidas.get(t["id"]) or {"registros": len(set(t["contactos"])), "gestionados": 0, "efectivos": 0,
                                     "acuerdos": 0, "gestiones": 0}
        for k in tot:
            tot[k] += m.get(k, 0)
        minutos = max(0.0, ((t["hasta"] or fin) - t["desde"]).total_seconds() / 60)
        filas.append({**{k: v for k, v in t.items() if k not in ("contactos", "desde", "hasta")}, **m,
                      "desde": t["desde"].strftime("%Y-%m-%d %H:%M"),
                      "hasta": t["hasta"].strftime("%Y-%m-%d %H:%M") if t["hasta"] else "",
                      "minutos": round(minutos),
                      "contactabilidad": _pct(m["efectivos"], m["registros"]),
                      "efectividad": _pct(m["efectivos"], m["gestionados"]),
                      "cobertura": _pct(m["gestionados"], m["registros"]),
                      "efectivos_hora": m["efectivos"] / (minutos / 60) if minutos >= 1 else None})
    referencia = _pct(tot["efectivos"], tot["registros"])
    # Cada tarea se compara con las de su grupo (tipo de campaña del marcador:
    # un robot de audio no contacta como un predictivo; las cargadas a mano
    # entre ellas).
    grupos = {}
    for f in filas:
        g = grupos.setdefault(f.get("grupo") or "Cargadas", [0, 0])
        g[0] += f["efectivos"]
        g[1] += f["registros"]
    for f in filas:
        f["grupo"] = f.get("grupo") or "Cargadas"
        f["referencia"] = _pct(*grupos[f["grupo"]])
        f["veredicto"] = veredicto(f, f["minutos"], f["referencia"])
    return {"tareas": filas, "totales": {**tot, "contactabilidad": referencia,
                                         "efectividad": _pct(tot["efectivos"], tot["gestionados"]),
                                         "cobertura": _pct(tot["gestionados"], tot["registros"])}}


# ─────────────────────────────────────────────────────────────────────────────
# Cuadro de metas de contacto por operación (cuadro de Mauricio, jcdelgadillo 18/12/2026)
# ─────────────────────────────────────────────────────────────────────────────
# Era la Hoja2 del Excel «CUADRO VENTAS NUEVO MAURICIO»: la meta del mes de cada
# operación es su mejor mes de contacto del año (Contactos_Dias_Habiles sin
# prohibidos, la misma serie del «Comparativo»), el 75 % se reparte entre los días
# hábiles del 3 al 19 y el 25 % entre los del 20 al cierre. «Llevan» = contactos
# únicos de hoy (nuevo localizado + primer contacto del mes, sin recontactos), los
# mismos de la tabla «Contacto día a día». No lee nada nuevo de BigQuery.
CUADRO_GRUPOS = ("JURIDICO", "EXTERNOS", "RECAUDO", "MANTENIMIENTO", "RBK", "DIGITAL")
CUADRO_DESDE_DIA = 3
CUADRO_CORTE_DIA = 19
CUADRO_PCT_TRAMO1 = 0.75


def cuadro_metas_contacto(historico, agg, mes: str, hoy: date, habiles_de=dias_habiles,
                          desde_dia=CUADRO_DESDE_DIA, corte_dia=CUADRO_CORTE_DIA, pct1=CUADRO_PCT_TRAMO1) -> dict:
    """historico: filas (m, d, g, v) de Contactos_Dias_Habiles del año; agg: filas
    (f, g, t, n) del mes (agregado_mes). Solo para el mes en curso; si no, None."""
    if mes != mes_de(hoy):
        return None
    habiles = habiles_de(mes)
    t1 = [d for d in habiles if desde_dia <= d.day <= corte_dia]
    t2 = [d for d in habiles if d.day > corte_dia]
    tramo = 2 if hoy.day > corte_dia else 1
    # Mejor mes de cada grupo entre los meses cerrados del año (si no hay, también el actual).
    por = {}
    for f in historico:
        if f.get("g") in CUADRO_GRUPOS and f.get("m"):
            k = (f["g"], f["m"])
            por[k] = por.get(k, 0) + (f.get("v") or 0)
    cerrados = {m for _, m in por if m < mes}
    hoy_iso = hoy.isoformat()
    llevan = {}
    for f in agg:
        if f.get("f") == hoy_iso and f.get("t") in ("Nuevo_Localizado", "Contacto_Mes"):
            llevan[f.get("g")] = llevan.get(f.get("g"), 0) + (f.get("n") or 0)
    filas = []
    for g in CUADRO_GRUPOS:
        meses = {m: v for (gg, m), v in por.items() if gg == g and (m in cerrados or not cerrados)}
        mejor = max(meses, key=lambda m: (meses[m], m)) if meses else None
        contactos = meses.get(mejor, 0) if mejor else 0
        meta1 = contactos * pct1
        meta2 = contactos - meta1
        d1 = meta1 / len(t1) if t1 else 0
        d2 = meta2 / len(t2) if t2 else 0
        meta_hoy = d2 if tramo == 2 else d1
        n = llevan.get(g, 0)
        filas.append({"grupo": g, "mejor_mes": mejor, "contactos": contactos, "meta_tramo1": meta1,
                      "meta_tramo2": meta2, "diaria_tramo1": d1, "diaria_tramo2": d2,
                      "meta_hoy": meta_hoy, "llevan": n, "faltan": meta_hoy - n,
                      "pct": (n / meta_hoy) if meta_hoy else None})
    tot = {k: sum(f[k] for f in filas) for k in ("contactos", "meta_tramo1", "meta_tramo2", "diaria_tramo1",
                                                  "diaria_tramo2", "meta_hoy", "llevan", "faltan")}
    tot["pct"] = (tot["llevan"] / tot["meta_hoy"]) if tot["meta_hoy"] else None
    return {"filas": filas, "total": tot, "tramo": tramo, "hoy": hoy_iso, "pct_tramo1": pct1,
            "tramo1": {"desde": desde_dia, "hasta": corte_dia, "dias": len(t1)},
            "tramo2": {"desde": corte_dia + 1, "hasta": fin_mes(mes).day, "dias": len(t2)}}
