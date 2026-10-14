"""
estrategias.py — Generador de estrategias por canal (pantalla /estrategias).

Flujo de la pantalla:
  1. Tarea (objetivo) y operadores.
  2. Cuartiles de Num_Barridos_mes y de gestiones del mes: se eligen los
     cuartiles donde hacer fuerza.
  3. Estrategias opcionales (ESTRATEGIAS, el banco de estrategias del
     equipo), con su "×" contra el promedio de la tarea en la historia.
  4. Día y franja (AM, almuerzo, PM) con el mapa de contacto por llamada.
  5. Resultado: lo que rinde gestionar esa base (contactos y ventas de una
     pasada de llamadas, ver estimacion) y queries para SMS, MAIL, ROBOT y
     Predictivo / IVR.

Tareas (un cliente cae en una sola). La base es toda la del intradía y el
filtro principal es localizado_historico:
  - VENTA: LOCALIZADO con contacto este mes (sin mejor gestión EQUIVOCADO ni
    RENUENTE) o con voluntad de pago (gestión "En negociación: con voluntad de
    pago") el mes anterior o este mes.
  - CONTACTO: LOCALIZADO sin contacto este mes (último contacto hace 1 a 6 meses).
  - PERDIDOS: PERDIDO (último contacto hace más de 6 meses).
  - LOCALIZACION: NO_LOCALIZADO (nunca contactado).
Venta = Fecha_Acuerdo_de_Pago__c_1 dentro del mes. Se excluyen Altura_mora
= -99, los que ya pagaron este mes (Recaudo_Mes_Actual), los acuerdos de este
mes, los operadores prohibidos y la rebancarización. Las gestiones por
PAGINA WEB, FACEBOOK e INSTAGRAM no cuentan como contacto, voluntad ni otras
prioridades (en abril-2026 una carga web marcó 96 mil clientes).

Historia: los 6 meses cerrados anteriores, vistos el mismo día del mes que
hoy (DIA DE CORTE). Para cada mes: cómo estaba el cliente al corte (foto del
mes anterior + gestiones del mes antes del corte) y qué pasó del corte al
cierre (contacto, acuerdo y acuerdo tras contestar una llamada). Se
agrega por tarea, operador, barridos, gestiones, entidad, meses sin contacto y
una columna por estrategia, y se guarda en cache/ una vez al día (solo lee
BigQuery). localizado_historico equivale a Fecha_Ultimo_contacto: nulo =
NO_LOCALIZADO, más de 6 meses = PERDIDO; en la historia se calcula así.

Los barridos de la historia son los del cierre del mes (no hay foto al corte):
los cuartiles de barridos se comparan cuartil con cuartil. Los de gestiones
sí son al corte.

El mapa día × franja usa solo llamadas (CANALES_VOZ): landing, WhatsApp y
web quedan siempre como "contactado" y a cualquier hora.

Sin Flask: el cliente de BigQuery llega como parámetro.
"""

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

import contacto as ct

P, TZ = ct.P, ct.TZ
CARPETA_CACHE = Path(__file__).resolve().parent / "cache"
VERSION_HISTORIA = 5        # cambiarla obliga a recalcular la historia guardada
MESES_HISTORIA = 6
TOPE = 30                   # barridos y gestiones mayores se agrupan en 30
TOPE_MESES = 13             # meses sin contacto mayores se agrupan en 13
MIN_CLIENTES_TASA = 200     # menos clientes en la historia: se usa una tasa más general
DIAS_VENTA_CONTACTO = 7     # una venta cuenta para el contacto si el acuerdo llega en los 7 días siguientes
MIN_CONTACTOS_TASA = 100    # menos contactos por llamada en la historia: se usa la tasa de la tarea

SEGMENTOS = ("VENTA", "CONTACTO", "PERDIDOS", "LOCALIZACION")
# meta: lo que se busca en la tarea (el "×" de las estrategias y el
# cuartil recomendado se miden con eso).
OBJETIVOS = {
    "todos": {"nombre": "Toda la base", "segmentos": SEGMENTOS, "meta": "ven",
              "detalle": "Todo el intradía, sin importar si está localizado."},
    "venta": {"nombre": "Venta", "segmentos": ("VENTA",), "meta": "ven",
              "detalle": "Localizados con contacto este mes o con voluntad de pago el mes anterior o este mes."},
    "contacto": {"nombre": "Contacto", "segmentos": ("CONTACTO",), "meta": "con",
                 "detalle": "Localizados sin contacto este mes (último contacto hace 1 a 6 meses)."},
    "perdidos": {"nombre": "Perdidos", "segmentos": ("PERDIDOS",), "meta": "con",
                 "detalle": "localizado_historico = PERDIDO: último contacto hace más de 6 meses."},
    "localizacion": {"nombre": "Localización", "segmentos": ("LOCALIZACION",), "meta": "con",
                     "detalle": "localizado_historico = NO_LOCALIZADO: nunca contactados."},
}
NOMBRE_META = {"ven": "venta", "con": "contacto"}
# DAYOFWEEK de BigQuery (1 = domingo). Domingo no se gestiona.
DIAS = {2: "Lunes", 3: "Martes", 4: "Miércoles", 5: "Jueves", 6: "Viernes", 7: "Sábado"}
DIA_RECOMENDADO = {2: "LUNES", 3: "MARTES", 4: "MIERCOLES", 5: "JUEVES", 6: "VIERNES", 7: "SABADO"}
FRANJAS = {"AM": (7, 11), "ALMUERZO": (12, 13), "PM": (14, 18)}
NOMBRE_FRANJA = {"AM": "AM (7 a 11 h)", "ALMUERZO": "Almuerzo (12 a 13 h)", "PM": "PM (14 a 18 h)"}
# Hora_Recomendado del intradía para cada franja.
FRANJA_RECOMENDADA = {"AM": "Franja AM", "ALMUERZO": "Franja Almuerzo", "PM": "Franja PM"}
BUCKETS_GESTIONES = ("0", "1", "2-3", "4-7", "8-15", "16+")
CUARTILES_DE = {"b": "barridos", "g": "gestiones"}

EXPLICACION_OTRAS = ("Otras Prioridades - Negociación", "Otras prioridades")
MESES_OTRAS = 6             # otras prioridades: gestiones de los últimos 6 meses
SIN_VENTA = ("EQUIVOCADO", "RENUENTE")
CANALES_EXCLUIDOS = ("PAGINA WEB", "FACEBOOK", "INSTAGRAM")
CANALES_VOZ = ("MARCADOR AUTOMATICO", "LLAMADA OUTBOUND")
CANALES_INTERACCION = ("LLAMADAS_INBOUND", "I WHATSAPP")
INTENSIDAD_ALTA = 7         # ≈ 4 % de los no localizados; contactan el doble
N_ENTIDADES = 5
CANALES_QUERY = ("sms", "mail", "robot", "predictivo")

# Banco de estrategias. Cada una es una columna k_* (col), un rango de meses
# sin contacto (mc) o la lista de entidades (entidades). Las de un mismo
# grupo se suman (O); las de grupos distintos se cruzan (Y).
ESTRATEGIAS = {
    "otras": {"nombre": "Otras prioridades", "objetivos": ("venta", "todos"), "col": "k_otras",
              "detalle": f"Gestión con explicación «Otras prioridades» en los últimos {MESES_OTRAS} meses."},
    "interacciones": {"nombre": "Interacciones", "objetivos": ("venta", "todos"), "col": "k_inter",
                      "detalle": "Llamó (inbound) o escribió por WhatsApp desde el mes anterior (Interacciones_AAAA)."},
    "entidades": {"nombre": "Entidades con más recaudo", "objetivos": ("venta", "perdidos", "todos"),
                  "entidades": True, "detalle": ""},
    "voluntad": {"nombre": "Voluntad de pago", "objetivos": ("venta", "todos"), "col": "k_vol",
                 "detalle": "Gestión «En negociación: con voluntad de pago» el mes anterior o este mes."},
    "p1": {"nombre": "Nivel P1", "objetivos": ("venta", "todos"), "col": "k_p1", "detalle": "Nivel_p = P1."},
    **{f"m{k}": {"nombre": f"Contacto hace {k} {'mes' if k == 1 else 'meses'} (M-{k})", "objetivos": ("contacto",),
                 "mc": (k, k), "grupo": "meses",
                 "detalle": f"Último contacto en el mes {'anterior' if k == 1 else f'de hace {k} meses'}."}
       for k in range(1, 7)},
    "perdido_reciente": {"nombre": "Perdidos recientes", "objetivos": ("perdidos",), "mc": (7, 7),
                         "grupo": "perdido", "detalle": "Entraron a perdido este mes (último contacto hace 7 meses)."},
    "perdido_3m": {"nombre": "Perdidos de los últimos 3 meses", "objetivos": ("perdidos",), "mc": (7, 9),
                   "grupo": "perdido", "detalle": "Último contacto hace 7 a 9 meses."},
    "voluntad_hist": {"nombre": "Voluntad de pago (alguna vez)", "objetivos": ("perdidos",), "col": "k_vol_hist",
                      "detalle": "Alguna vez tuvo una gestión «En negociación: con voluntad de pago»."},
    "sin_gestion": {"nombre": "Sin gestión este mes", "objetivos": ("localizacion",), "col": "k_sin_gest",
                    "detalle": "Fecha_ultima_gestion antes de este mes: nadie lo ha tocado (ni barridos). "
                               "El × de la historia es de los que pasaron todo el mes anterior sin gestión."},
    "intensidad": {"nombre": f"Intensidad alta (≥ {INTENSIDAD_ALTA})", "objetivos": ("localizacion",),
                   "col": "k_int",
                   "detalle": "La mayor intensidad de Telefono_1 a 3 en la foto del mes anterior "
                              "(hoy llega en 0 en el intradía en vivo)."},
}
COLUMNAS_K = sorted({e["col"] for e in ESTRATEGIAS.values() if "col" in e})


# ─────────────────────────────────────────────────────────────────────────────
# SQL
# ─────────────────────────────────────────────────────────────────────────────

_lista = ct._lista


def _canal(col: str) -> str:
    return f"UPPER(TRIM(IFNULL({col}, '')))"


def _dt(d: date) -> str:
    return f"DATETIME '{d.isoformat()}T00:00:00'"


def _restar_meses(d: date, n: int) -> date:
    mes = ct.mes_de(d)
    for _ in range(n):
        mes = ct.mes_anterior(mes)
    return ct.inicio_mes(mes)


def dia_corte(mes: str, hoy: date) -> date:
    """El mismo día del mes que hoy (o el último día, si el mes es más corto)."""
    return min(ct.inicio_mes(mes) + timedelta(days=hoy.day - 1), ct.fin_mes(mes))


def _sql_gestiones(desde: date, hasta_excl: date) -> str:
    return f"""
    SELECT Contacto__c, Estado_Contacto__c, UPPER(IFNULL(Resultado_Detalle__c, '')) AS detalle,
           {_canal('Canal__c')} AS canal, DATETIME(Fecha_Gestion__c, '{TZ}') AS f
    FROM `{P}.SalesForce.Gestion_Oportunidad__c`
    WHERE {ct._rango_ts('Fecha_Gestion__c', desde, hasta_excl)}
      AND NOT IFNULL(IsDeleted, FALSE)"""


def _contactado(col: str = "Estado_Contacto__c") -> str:
    return f"({ct.sql_contactado(col)} AND canal NOT IN ({_lista(CANALES_EXCLUIDOS)}))"


def _sql_marcas(ini: date, hasta_excl=None) -> str:
    """Por cliente: voluntad de pago reciente (desde el mes anterior) y alguna
    vez, y otras prioridades en los últimos MESES_OTRAS meses."""
    tope = f"\n          AND Fecha_Gestion__c < TIMESTAMP('{hasta_excl.isoformat()}', '{TZ}')" if hasta_excl else ""
    vol = "UPPER(IFNULL(Resultado_Detalle__c, '')) LIKE '%VOLUNTAD DE PAGO%'"
    otras = f"IFNULL(Explicacion__c IN ({_lista(EXPLICACION_OTRAS)}), FALSE)"
    return f"""
    SELECT Contacto__c,
           LOGICAL_OR(vol AND f >= {_dt(_restar_meses(ini, 1))}) AS vol_rec,
           LOGICAL_OR(vol) AS vol_hist,
           LOGICAL_OR(otras AND f >= {_dt(_restar_meses(ini, MESES_OTRAS))}) AS otras
    FROM (
        SELECT Contacto__c, DATETIME(Fecha_Gestion__c, '{TZ}') AS f, {vol} AS vol, {otras} AS otras
        FROM `{P}.SalesForce.Gestion_Oportunidad__c`
        WHERE NOT IFNULL(IsDeleted, FALSE){tope}
          AND {_canal('Canal__c')} NOT IN ({_lista(CANALES_EXCLUIDOS)})
          AND ({vol} OR {otras})
    )
    GROUP BY 1"""


def _sql_interacciones(tablas: list, desde: date, hasta_excl: date) -> str:
    if not tablas:
        return "SELECT CAST(NULL AS STRING) AS Contacto__c LIMIT 0"
    partes = [f"""
    SELECT Contacto__c FROM {t}
    WHERE Fecha_interaccion >= DATE '{desde.isoformat()}' AND Fecha_interaccion < DATE '{hasta_excl.isoformat()}'
      AND Canal_de_interaccion IN ({_lista(CANALES_INTERACCION)}) AND Telefono IS NOT NULL""" for t in tablas]
    return "SELECT DISTINCT Contacto__c FROM (" + "\n    UNION ALL".join(partes) + "\n    )"


def _intensidad(x: str) -> str:
    return (f"GREATEST(IFNULL({x}.intensidad_Telefono_1, 0), IFNULL({x}.intensidad_Telefono_2, 0), "
            f"IFNULL({x}.intensidad_Telefono_3, 0))")


def _meses_sin_contacto(fuc: str, ini: date) -> str:
    """-1 = nunca contactado; 0 = este mes; tope TOPE_MESES."""
    return (f"IF({fuc} IS NULL, -1, LEAST({TOPE_MESES}, GREATEST(0, "
            f"DATE_DIFF(DATE '{ini.isoformat()}', DATE_TRUNC(DATE({fuc}, '{TZ}'), MONTH), MONTH))))")


def _franja_sql(hora: str) -> str:
    casos = " ".join(f"WHEN {hora} BETWEEN {a} AND {b} THEN '{k}'" for k, (a, b) in FRANJAS.items())
    return f"CASE {casos} END"


def sql_historia_mes(mes: str, intradia: str, intradia_ant: str, rebanca, interacciones: list, hoy: date) -> tuple:
    """(sql_clientes, sql_franjas) de un mes cerrado visto al día de corte."""
    ini = ct.inicio_mes(mes)
    sig = ct.fin_mes(mes) + timedelta(days=1)
    corte = dia_corte(mes, hoy)
    mc = f"IF(ga.con, 0, {_meses_sin_contacto('a.Fecha_Ultimo_contacto', ini)})"
    base = f"""
WITH gest AS ({_sql_gestiones(ini, sig)}),
marcas AS ({_sql_marcas(ini, corte)}),
inter AS ({_sql_interacciones(interacciones, _restar_meses(ini, 1), corte)}),
excluir AS ({ct._excluir(rebanca)}),
g_antes AS (
    SELECT Contacto__c, COUNT(*) AS g, LOGICAL_OR({_contactado()}) AS con,
           LOGICAL_OR({_contactado()} AND detalle NOT IN ({_lista(SIN_VENTA)})) AS con_ok
    FROM gest WHERE f < {_dt(corte)} GROUP BY 1
),
g_mes AS (
    SELECT Contacto__c, COUNT(*) AS lin, LOGICAL_OR(f >= {_dt(corte)} AND {_contactado()}) AS con_d,
           MIN(IF(f >= {_dt(corte)} AND canal IN ({_lista(CANALES_VOZ)}) AND {_contactado()}, DATE(f), NULL)) AS f_voz
    FROM gest GROUP BY 1
),
pre AS (
    SELECT s.Contacto__c, s.Operado_Por__c, s.Num_Barridos_mes, s.Fecha_Acuerdo_de_Pago__c_1,
           s.Vr_Total_Acuerdo__c_1, a.Entidad_principal, a.Nivel_p, {_intensidad('a')} AS intensidad,
           IFNULL(DATE(a.Fecha_ultima_gestion) < DATE '{_restar_meses(ini, 1).isoformat()}', TRUE) AS sin_gest,
           {mc} AS mc, IFNULL(ga.g, 0) AS g, IFNULL(ga.con, FALSE) AS con_a, IFNULL(ga.con_ok, FALSE) AS con_ok,
           IFNULL(gm.lin, 0) AS lin, IFNULL(gm.con_d, FALSE) AS con_d, gm.f_voz,
           IFNULL(mk.vol_rec, FALSE) AS vol_rec, IFNULL(mk.vol_hist, FALSE) AS vol_hist,
           IFNULL(mk.otras, FALSE) AS otras, i.Contacto__c IS NOT NULL AS inter
    FROM {intradia} s
    LEFT JOIN {intradia_ant} a ON a.Contacto__c = s.Contacto__c
    LEFT JOIN g_antes ga ON ga.Contacto__c = s.Contacto__c
    LEFT JOIN g_mes gm ON gm.Contacto__c = s.Contacto__c
    LEFT JOIN marcas mk ON mk.Contacto__c = s.Contacto__c
    LEFT JOIN inter i ON i.Contacto__c = s.Contacto__c
    LEFT JOIN excluir e ON e.Contacto__c = s.Contacto__c
    WHERE e.Contacto__c IS NULL AND {ct.sql_permitido('s.Operado_Por__c')}
      AND IFNULL(a.Altura_mora, 0) != -99
      AND NOT IFNULL(DATE(s.Fecha_Acuerdo_de_Pago__c_1) >= DATE '{ini.isoformat()}'
                     AND DATE(s.Fecha_Acuerdo_de_Pago__c_1) < DATE '{corte.isoformat()}', FALSE)
),
seg AS (
    SELECT Contacto__c, IFNULL(Operado_Por__c, '') AS o,
           LEAST(IFNULL(Num_Barridos_mes, 0), {TOPE}) AS b, LEAST(g, {TOPE}) AS g, g AS g_real,
           IFNULL(CAST(Entidad_principal AS STRING), '') AS ent, mc,
           CASE WHEN con_ok THEN 'VENTA'
                WHEN mc BETWEEN 1 AND 6 AND vol_rec THEN 'VENTA'
                WHEN con_a THEN 'CONTACTO'
                WHEN mc = -1 THEN 'LOCALIZACION'
                WHEN mc > 6 THEN 'PERDIDOS'
                ELSE 'CONTACTO' END AS s,
           otras AS k_otras, inter AS k_inter, vol_rec AS k_vol, vol_hist AS k_vol_hist,
           IFNULL(Nivel_p = 'P1', FALSE) AS k_p1, sin_gest AS k_sin_gest, intensidad >= {INTENSIDAD_ALTA} AS k_int,
           lin, con_d, f_voz IS NOT NULL AS con_voz,
           IFNULL(DATE(Fecha_Acuerdo_de_Pago__c_1) BETWEEN f_voz AND DATE_ADD(f_voz, INTERVAL {DIAS_VENTA_CONTACTO} DAY)
                  AND DATE(Fecha_Acuerdo_de_Pago__c_1) >= DATE '{corte.isoformat()}', FALSE) AS ven_voz,
           IFNULL(DATE(Fecha_Acuerdo_de_Pago__c_1) >= DATE '{corte.isoformat()}'
                  AND DATE(Fecha_Acuerdo_de_Pago__c_1) < DATE '{sig.isoformat()}', FALSE) AS venta,
           IFNULL(Vr_Total_Acuerdo__c_1, 0) AS valor
    FROM pre
)"""
    nombres = ", ".join(COLUMNAS_K)
    clientes = base + f"""
SELECT '{mes}' AS m, s, o, b, g, ent, mc, {nombres},
       COUNT(*) AS cli, COUNTIF(lin > 0) AS ges, SUM(lin) AS lin, COUNTIF(con_d) AS con,
       COUNTIF(venta) AS ven, SUM(IF(venta, valor, 0)) AS val,
       COUNTIF(con_voz) AS cvoz, COUNTIF(ven_voz) AS vvoz
FROM seg
GROUP BY m, s, o, b, g, ent, mc, {nombres}
"""
    franjas = base + f"""
SELECT '{mes}' AS m, seg.s, seg.o, EXTRACT(DAYOFWEEK FROM x.f) AS d,
       {_franja_sql('EXTRACT(HOUR FROM x.f)')} AS fr,
       COUNT(*) AS lin, COUNTIF({_contactado('x.Estado_Contacto__c')}) AS con
FROM gest x JOIN seg USING (Contacto__c)
WHERE x.canal IN ({_lista(CANALES_VOZ)})
  AND EXTRACT(DAYOFWEEK FROM x.f) != 1
  AND EXTRACT(HOUR FROM x.f) BETWEEN 7 AND 18
GROUP BY 1, 2, 3, 4, 5
"""
    return clientes, franjas


def sql_vivo_base(hoy: date, rebanca, tabla_ant: str, interacciones: list) -> str:
    """CTE 'seg' del mes en curso: el intradía en vivo con tarea (e_seg),
    operador, barridos, gestiones, entidad, meses sin contacto y estrategias.
    La usan el resumen de la pantalla y los queries de los canales, así los
    dos cuentan lo mismo."""
    ini = ct.inicio_mes(ct.mes_de(hoy))
    loc = "c.localizado_historico"
    return f"""
WITH gest AS ({_sql_gestiones(ini, hoy + timedelta(days=1))}),
g_mes AS (SELECT Contacto__c, COUNT(*) AS g FROM gest GROUP BY 1),
marcas AS ({_sql_marcas(ini)}),
inter AS ({_sql_interacciones(interacciones, _restar_meses(ini, 1), hoy + timedelta(days=1))}),
excluir AS ({ct._excluir(rebanca)}),
anterior AS (SELECT Contacto__c, MAX({_intensidad('x')}) AS intensidad FROM {tabla_ant} x GROUP BY 1),
seg AS (
    SELECT c.*,
           CASE WHEN {loc} = 'LOCALIZADO' AND DATE(c.Fecha_Ultimo_contacto, '{TZ}') >= DATE '{ini.isoformat()}'
                     AND UPPER(IFNULL(c.Resultado_Detalle__c_mejor_gestion_mes, '')) NOT IN ({_lista(SIN_VENTA)})
                     THEN 'VENTA'
                WHEN {loc} = 'LOCALIZADO' AND IFNULL(mk.vol_rec, FALSE) THEN 'VENTA'
                WHEN {loc} = 'LOCALIZADO' THEN 'CONTACTO'
                WHEN {loc} = 'PERDIDO' THEN 'PERDIDOS'
                ELSE 'LOCALIZACION' END AS e_seg,
           IFNULL(c.Operado_Por__c, '') AS e_op,
           LEAST(IFNULL(c.Num_Barridos_mes, 0), {TOPE}) AS e_b,
           LEAST(IFNULL(gm.g, 0), {TOPE}) AS e_g, IFNULL(gm.g, 0) AS Gestiones_Mes,
           IFNULL(CAST(c.Entidad_principal AS STRING), '') AS e_ent,
           {_meses_sin_contacto('c.Fecha_Ultimo_contacto', ini)} AS e_mc,
           IFNULL(mk.otras, FALSE) AS k_otras, i.Contacto__c IS NOT NULL AS k_inter,
           IFNULL(mk.vol_rec, FALSE) AS k_vol, IFNULL(mk.vol_hist, FALSE) AS k_vol_hist,
           IFNULL(c.Nivel_p = 'P1', FALSE) AS k_p1,
           IFNULL(DATE(c.Fecha_ultima_gestion) < DATE '{ini.isoformat()}', TRUE) AS k_sin_gest,
           IFNULL(an.intensidad >= {INTENSIDAD_ALTA}, FALSE) AS k_int
    FROM `{P}.Campanas.Campanas_intradia` c
    LEFT JOIN g_mes gm ON gm.Contacto__c = c.Contacto__c
    LEFT JOIN marcas mk ON mk.Contacto__c = c.Contacto__c
    LEFT JOIN inter i ON i.Contacto__c = c.Contacto__c
    LEFT JOIN anterior an ON an.Contacto__c = c.Contacto__c
    LEFT JOIN excluir e ON e.Contacto__c = c.Contacto__c
    WHERE e.Contacto__c IS NULL AND {ct.sql_permitido('c.Operado_Por__c')}
      AND IFNULL(c.Altura_mora, 0) != -99
      AND IFNULL(c.Recaudo_Mes_Actual, 0) = 0
      AND (c.Fecha_Acuerdo_de_Pago__c_1 IS NULL OR DATE(c.Fecha_Acuerdo_de_Pago__c_1) < DATE '{ini.isoformat()}')
)"""


def sql_vivo(hoy: date, rebanca, tabla_ant: str, interacciones: list) -> str:
    nombres = ", ".join(COLUMNAS_K)
    return sql_vivo_base(hoy, rebanca, tabla_ant, interacciones) + f"""
SELECT e_seg AS s, e_op AS o, e_b AS b, e_g AS g, e_ent AS ent, e_mc AS mc, {nombres},
       COUNT(*) AS cli, SUM(Gestiones_Mes) AS lin
FROM seg
GROUP BY s, o, b, g, ent, mc, {nombres}
"""


# ─────────────────────────────────────────────────────────────────────────────
# Lectura (historia en cache/ una vez al día; mes en curso con caché de 10 min)
# ─────────────────────────────────────────────────────────────────────────────

_candado_historia = threading.Lock()


def meses_historia(hoy: date) -> list:
    mes, salida = ct.mes_de(hoy), []
    for _ in range(MESES_HISTORIA):
        mes = ct.mes_anterior(mes)
        salida.append(mes)
    return sorted(salida)


def _df(client, sql: str) -> pd.DataFrame:
    return client.query(sql).to_dataframe(create_bqstorage_client=False)


def _categorias(df: pd.DataFrame) -> pd.DataFrame:
    for col in ("m", "s", "o", "ent", "fr"):
        if col in df.columns:
            df[col] = df[col].astype("category")
    for col in ("b", "g", "mc", "d"):
        if col in df.columns:
            df[col] = df[col].astype("int16")
    for col in df.columns:
        if col.startswith("k_"):
            df[col] = df[col].astype(bool)
    for col in ("cli", "ges", "lin", "con", "ven", "cvoz", "vvoz"):
        if col in df.columns:
            df[col] = df[col].astype("int64")
    if "val" in df.columns:
        df["val"] = df["val"].astype(float)
    return df


def tablas_interacciones(client, desde: date, hasta: date) -> list:
    """Interacciones_AAAA que cubren el rango y existen."""
    tablas = []
    for anio in range(desde.year, hasta.year + 1):
        t = f"{P}.Tablas_Mensuales.Interacciones_{anio}"
        if ct._existe(client, t):
            tablas.append(f"`{t}`")
    return tablas


def _historia_mes(client, mes: str, hoy: date):
    s, s_ant = mes.replace("-", "_"), ct.mes_anterior(mes).replace("-", "_")
    intradia = f"{P}.Tablas_Mensuales.Campanas_intradia_{s}"
    intradia_ant = f"{P}.Tablas_Mensuales.Campanas_intradia_{s_ant}"
    if not (ct._existe(client, intradia) and ct._existe(client, intradia_ant)):
        return None
    rebanca = f"{P}.Tablas_Mensuales.Intradia_Prog_Rebancarizacion_{s}"
    rebanca = f"`{rebanca}`" if ct._existe(client, rebanca) else None
    ini = ct.inicio_mes(mes)
    inter = tablas_interacciones(client, _restar_meses(ini, 1), ini)
    sql_c, sql_f = sql_historia_mes(mes, f"`{intradia}`", f"`{intradia_ant}`", rebanca, inter, hoy)
    with ThreadPoolExecutor(max_workers=2) as ex:
        fc, ff = ex.submit(_df, client, sql_c), ex.submit(_df, client, sql_f)
        return fc.result(), ff.result()


def _archivos_historia(hoy: date) -> dict:
    base = f"estrategias_historia_v{VERSION_HISTORIA}_{hoy.strftime('%Y_%m_%d')}"
    return {"meta": CARPETA_CACHE / f"{base}.json",
            "clientes": CARPETA_CACHE / f"{base}_clientes.parquet",
            "franjas": CARPETA_CACHE / f"{base}_franjas.parquet"}


_historia_memoria = {}


def historia(client, hoy: date, refrescar=False) -> dict:
    """Historia de los 6 meses cerrados al día de corte de hoy. Se guarda en
    cache/ y se reutiliza todo el día."""
    archivos = _archivos_historia(hoy)
    with _candado_historia:
        clave = archivos["meta"].name
        if not refrescar and clave in _historia_memoria:
            return _historia_memoria[clave]
        if not refrescar and all(a.exists() for a in archivos.values()):
            datos = json.loads(archivos["meta"].read_text(encoding="utf-8"))
            datos["clientes"] = _categorias(pd.read_parquet(archivos["clientes"]))
            datos["franjas"] = _categorias(pd.read_parquet(archivos["franjas"]))
            _historia_memoria.clear()
            _historia_memoria[clave] = datos
            return datos
        meses = meses_historia(hoy)
        with ThreadPoolExecutor(max_workers=6) as ex:
            partes = dict(zip(meses, ex.map(lambda m: _historia_mes(client, m, hoy), meses)))
        usados = [m for m in meses if partes[m] is not None]
        clientes = _categorias(pd.concat([partes[m][0] for m in usados], ignore_index=True))
        franjas = _categorias(pd.concat([partes[m][1] for m in usados], ignore_index=True))
        meta = {"generado": datetime.now().strftime("%d/%m/%Y %H:%M"), "meses": usados, "dia_corte": hoy.day}
        CARPETA_CACHE.mkdir(exist_ok=True)
        for viejo in CARPETA_CACHE.glob("estrategias_historia_*"):
            viejo.unlink(missing_ok=True)
        clientes.to_parquet(archivos["clientes"], index=False)
        franjas.to_parquet(archivos["franjas"], index=False)
        archivos["meta"].write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        datos = {**meta, "clientes": clientes, "franjas": franjas}
        _historia_memoria.clear()
        _historia_memoria[clave] = datos
        return datos


def tabla_anterior(client, hoy: date) -> str:
    """Foto de cierre del mes anterior; si aún no existe, el intradía en vivo."""
    tabla = f"{P}.Tablas_Mensuales.Campanas_intradia_{ct.mes_anterior(ct.mes_de(hoy)).replace('-', '_')}"
    return f"`{tabla}`" if ct._existe(client, tabla) else f"`{P}.Campanas.Campanas_intradia`"


def vivo(client, hoy: date, refrescar=False) -> dict:
    def calcular():
        _, rebanca = ct.tablas_del_mes(client, ct.mes_de(hoy), hoy)
        ant = tabla_anterior(client, hoy)
        inter = tablas_interacciones(client, _restar_meses(ct.inicio_mes(ct.mes_de(hoy)), 1), hoy)
        return {"clientes": _categorias(_df(client, sql_vivo(hoy, rebanca, ant, inter))),
                "tabla_ant": ant, "rebanca": rebanca, "interacciones": inter}
    return ct._guardado(("estrategias_vivo", hoy), ct.TTL_VIVO, calcular, refrescar)


# ─────────────────────────────────────────────────────────────────────────────
# Cálculos (sin BigQuery)
# ─────────────────────────────────────────────────────────────────────────────

def _div(a, b):
    return float(a) / float(b) if b else None


def _filtrar(df: pd.DataFrame, segmentos=None, ops=None) -> pd.DataFrame:
    if segmentos is not None:
        df = df[df["s"].isin(segmentos)]
    if ops:
        df = df[df["o"].isin(ops)]
    return df


def cortes_cuartiles(conteo: dict) -> list:
    """Cortes (q1, q2, q3) a partir de {valor: clientes}."""
    total = sum(conteo.values())
    if not total:
        return []
    cortes, acum, objetivos = [], 0, [total * k / 4 for k in (1, 2, 3)]
    for b in sorted(conteo):
        acum += conteo[b]
        while objetivos and acum >= objetivos[0]:
            cortes.append(b)
            objetivos.pop(0)
    return cortes


def rangos_cuartiles(conteo: dict) -> list:
    """[(cuartil, desde, hasta)] numerados seguidos. Con muchos empates (p. ej.
    media base en 0) se juntan cuartiles: quedan menos y los últimos vacíos."""
    conteo = {b: n for b, n in conteo.items() if n}
    cortes = cortes_cuartiles(conteo)
    if not cortes:
        return []
    lim = [min(conteo) - 1] + cortes + [max(conteo)]
    rangos = [(lim[i] + 1, lim[i + 1]) for i in range(4) if lim[i + 1] >= lim[i] + 1]
    return [(k + 1, d, h) for k, (d, h) in enumerate(rangos)]


def _conteo(df: pd.DataFrame, col: str) -> dict:
    return {int(b): int(n) for b, n in df.groupby(col, observed=True)["cli"].sum().items()}


def _con_cuartil(df: pd.DataFrame, col: str, rangos) -> pd.DataFrame:
    mapa = {b: q for q, d, h in rangos for b in range(d, h + 1)}
    return df.assign(**{f"q{col}": df[col].map(mapa)})


def _sumas(df: pd.DataFrame, campos=("cli", "lin", "con", "ven")) -> dict:
    return {c: (float(df[c].sum()) if c == "val" else int(df[c].sum())) for c in campos if c in df.columns}


def entidades_recaudo(hist: pd.DataFrame, segmentos) -> list:
    """Las N_ENTIDADES entidades con más valor de acuerdos en la historia de la tarea."""
    h = _filtrar(hist, segmentos)
    g = h.groupby("ent", observed=True)["val"].sum().sort_values(ascending=False)
    total = float(g.sum())
    return [{"entidad": str(e), "pct": _div(v, total)} for e, v in g.head(N_ENTIDADES).items() if e and v > 0]


def _estrategias_disponibles(objetivo: str) -> list:
    return [k for k, e in ESTRATEGIAS.items() if objetivo in e["objetivos"]]


def _mascara(df: pd.DataFrame, k: str, ents) -> pd.Series:
    e = ESTRATEGIAS[k]
    if e.get("entidades"):
        return df["ent"].isin(ents)
    if "mc" in e:
        return df["mc"].between(*e["mc"])
    return df[e["col"]]


def _grupos(activas) -> dict:
    grupos = {}
    for k in activas:
        grupos.setdefault(ESTRATEGIAS[k].get("grupo", k), []).append(k)
    return grupos


def _aplicar(df: pd.DataFrame, activas, ents) -> pd.DataFrame:
    """Mismo grupo: O; grupos distintos: Y."""
    if not activas or not len(df):
        return df
    total = pd.Series(True, index=df.index)
    for ks in _grupos(activas).values():
        parte = pd.Series(False, index=df.index)
        for k in ks:
            parte |= _mascara(df, k, ents)
        total &= parte
    return df[total]


def tabla_cuartiles(col: str, V: pd.DataFrame, H: pd.DataFrame, rangos_v, rangos_h, meta: str,
                    n_meses, seleccion) -> list:
    """Siempre 4 filas (Q1–Q4); los cuartiles que no existen quedan vacíos."""
    q = f"q{col}"
    tv, th = _sumas(V, ("cli", "lin")), _sumas(H)
    rv, rh = {k: (d, h) for k, d, h in rangos_v}, {k: (d, h) for k, d, h in rangos_h}
    filas = []
    for k in (1, 2, 3, 4):
        v = _sumas(V[V[q] == k], ("cli", "lin")) if k in rv else {"cli": 0, "lin": 0}
        h = _sumas(H[H[q] == k]) if k in rh else {c: 0 for c in th}
        filas.append({
            "cuartil": k, "vacio": k not in rv,
            "desde": rv.get(k, (None, None))[0], "hasta": rv.get(k, (None, None))[1],
            "h_desde": rh.get(k, (None, None))[0], "h_hasta": rh.get(k, (None, None))[1],
            "clientes": v["cli"], "pct_clientes": _div(v["cli"], tv["cli"]),
            "gestiones": v["lin"], "pct_gestiones": _div(v["lin"], tv["lin"]),
            "h_pct_gestiones": _div(h["lin"], th["lin"]),
            "h_pct_meta": _div(h[meta], th[meta]),
            "h_pct_contacto": _div(h["con"], h["cli"]),
            "h_pct_venta": _div(h["ven"], h["cli"]),
            "seleccionado": k in seleccion,
        })
    # Recomendado: el cuartil donde cada gestión rinde más para la meta (más %
    # de la meta que % de gestiones), sin contar los que casi no se gestionan.
    candidatos = [f for f in filas if not f["vacio"] and (f["h_pct_gestiones"] or 0) >= 0.05 and f["h_pct_meta"]]
    if candidatos:
        mejor = max(candidatos, key=lambda f: f["h_pct_meta"] / f["h_pct_gestiones"])
        mejor["recomendado"] = True
    return filas


def _meses_arriba(con_k: pd.DataFrame, base: pd.DataFrame, meta: str) -> int:
    if not len(con_k):
        return 0
    pm = con_k.groupby("m", observed=True)[["cli", meta]].sum()
    pb = base.groupby("m", observed=True)[["cli", meta]].sum()
    return int(((pm[meta] / pm["cli"]) > (pb[meta] / pb["cli"]).reindex(pm.index)).sum())


def tabla_estrategias(V: pd.DataFrame, H: pd.DataFrame, objetivo: str, activas, ents) -> list:
    """Cada estrategia de la tarea con su × en la meta (historia) y cuántos clientes deja hoy."""
    meta = OBJETIVOS[objetivo]["meta"]
    tot = _sumas(H, ("cli", "con", "ven"))
    tasa = _div(tot[meta], tot["cli"])
    n_meses = H["m"].nunique() if len(H) else 0
    salida = []
    for k in _estrategias_disponibles(objetivo):
        e = ESTRATEGIAS[k]
        con_k = H[_mascara(H, k, ents)] if len(H) else H
        s = _sumas(con_k, ("cli", "con", "ven"))
        hoy = _aplicar(V, list(dict.fromkeys(list(activas) + [k])), ents)
        detalle = e["detalle"]
        if e.get("entidades"):
            detalle = ", ".join(ents) if ents else "Sin acuerdos en la historia de esta tarea."
        salida.append({
            "id": k, "nombre": e["nombre"], "detalle": detalle, "grupo": e.get("grupo"),
            "lift": _div(_div(s[meta], s["cli"]), tasa) if tasa else None,
            "pct_meta": _div(s[meta], s["cli"]), "pct_venta": _div(s["ven"], s["cli"]),
            "pct_contacto": _div(s["con"], s["cli"]),
            "pct_clientes_hist": _div(s["cli"], tot["cli"]),
            "meses_arriba": _meses_arriba(con_k, H, meta), "meses": n_meses,
            "clientes_hoy": int(hoy["cli"].sum()),
            "activa": k in activas,
            "disponible": not e.get("entidades") or bool(ents),
        })
    return salida


def _bucket(g: int) -> str:
    if g == 0:
        return "0"
    if g == 1:
        return "1"
    if g <= 3:
        return "2-3"
    if g <= 7:
        return "4-7"
    if g <= 15:
        return "8-15"
    return "16+"


def tabla_gestiones(V: pd.DataFrame, H: pd.DataFrame, n_meses) -> list:
    """Gestiones registradas en Gestion_Oportunidad__c por tarea: mes en curso y promedio histórico."""
    V = V.assign(lb=V["g"].map(_bucket))
    salida = []
    for s in SEGMENTOS:
        v = V[V["s"] == s]
        tv = _sumas(v, ("cli", "lin"))
        gestionados = int(v.loc[v["g"] > 0, "cli"].sum())
        h = _sumas(H[H["s"] == s], ("cli", "ges", "lin", "con", "ven"))
        salida.append({
            "segmento": s, "clientes": tv["cli"], "gestionados": gestionados,
            "gestiones": tv["lin"], "gestiones_x_cliente": _div(tv["lin"], gestionados),
            "buckets": {b: int(v.loc[v["lb"] == b, "cli"].sum()) for b in BUCKETS_GESTIONES},
            "h_clientes_mes": _div(h["cli"], n_meses), "h_gestiones_mes": _div(h["lin"], n_meses),
            "h_gestiones_x_cliente": _div(h["lin"], h["ges"]),
            "h_pct_contacto": _div(h["con"], h["cli"]), "h_pct_venta": _div(h["ven"], h["cli"]),
            "h_ventas_mes": _div(h["ven"], n_meses),
        })
    return salida


def mapa_franjas(franjas: pd.DataFrame, segmentos, ops) -> dict:
    """{dia: {franja: {lin, con, pct}}}: contacto por llamada (solo llamadas)."""
    f = _filtrar(franjas, segmentos, ops)
    g = f.groupby(["d", "fr"], observed=True)[["lin", "con"]].sum()
    mapa = {}
    for d in DIAS:
        mapa[d] = {}
        for fr in FRANJAS:
            lin, con = (int(g.loc[(d, fr), "lin"]), int(g.loc[(d, fr), "con"])) if (d, fr) in g.index else (0, 0)
            mapa[d][fr] = {"lin": lin, "con": con, "pct": _div(con, lin)}
    return mapa


def mejor_franja(mapa) -> tuple:
    celdas = [(d, fr) for d in mapa for fr in mapa[d] if mapa[d][fr]["lin"] >= 500]
    if not celdas:
        return None
    return max(celdas, key=lambda x: mapa[x[0]][x[1]]["pct"] or 0)


def _factor_franja(franjas: pd.DataFrame, ops, dia, franja) -> dict:
    """{tarea: % de contacto en la celda ÷ % de contacto de la tarea} con las
    llamadas registradas. Solo sirve para comparar celdas: en
    Gestion_Oportunidad__c no queda cada intento (Localización: 1,2 millones
    de barridos al mes y 37 mil gestiones), así que su % no es el de un intento."""
    f = _filtrar(franjas, None, ops)
    celda = f[(f["d"] == dia) & (f["fr"] == franja)].groupby("s", observed=True)[["lin", "con"]].sum()
    tarea = f.groupby("s", observed=True)[["lin", "con"]].sum()
    salida = {}
    for s in SEGMENTOS:
        if s in celda.index and celda.loc[s, "lin"] >= 300 and s in tarea.index and tarea.loc[s, "con"]:
            salida[s] = (celda.loc[s, "con"] / celda.loc[s, "lin"]) / (tarea.loc[s, "con"] / tarea.loc[s, "lin"])
    return salida


def _fraccion_despues_corte(meses, dia_corte: int) -> float:
    """Parte del mes que va del día de corte al cierre (promedio de los meses):
    los barridos de la historia son los del mes completo."""
    partes = []
    for m in meses:
        largo = ct.fin_mes(m).day
        partes.append((largo - min(dia_corte, largo) + 1) / largo)
    return sum(partes) / len(partes) if partes else 1.0


def _tasas(df: pd.DataFrame, f_rest: float) -> tuple:
    """(contactos por llamada por barrido, ventas por contactado) o None si hay pocos contactos."""
    cvoz = float(df["cvoz"].sum())
    if cvoz < MIN_CONTACTOS_TASA:
        return None
    barridos = float((df["b"] * df["cli"]).sum()) * f_rest
    return (cvoz / barridos if barridos else None), float(df["vvoz"].sum()) / cvoz


def estimacion(V: pd.DataFrame, Hf: pd.DataFrame, H: pd.DataFrame, franjas: pd.DataFrame, ops, dia, franja,
               meses, dia_corte: int) -> dict:
    """Lo que rinde gestionar la base elegida: una pasada = un intento de
    llamada (un barrido) a cada cliente, en el día y la franja elegidos.
      contactos = clientes × contactos por llamada por barrido de la historia
        (clientes que contestaron una llamada del corte al cierre ÷ barridos
        de ese tiempo), ajustado por lo bien o mal que contesta la tarea en
        esa celda del mapa (_factor_franja).
      ventas = contactos × ventas por contactado: de los que contestaron una
        llamada, cuántos firmaron acuerdo en los DIAS_VENTA_CONTACTO días
        siguientes.
    Las tasas salen de la historia con los mismos cuartiles y estrategias
    (Hf); si hay pocos contactos, de la tarea (H). No es la proyección al
    cierre: no cuenta lo que esos clientes harían sin gestionarlos."""
    f_rest = _fraccion_despues_corte(meses, dia_corte or 1)
    factor = _factor_franja(franjas, ops, dia, franja)
    contactos = ventas = 0.0
    por_mes = {m: 0.0 for m in meses}
    detalle = []
    # Por tarea y meses sin contacto (pesa mucho: M-1 contesta y vende más que M-6).
    grupos = V.groupby(["s", "mc"], observed=True)["cli"].sum()
    por_tarea = {}
    for (s, mc), n in grupos.items():
        if not n:
            continue
        hf, hs = Hf[Hf["s"] == s], H[H["s"] == s]
        t = (_tasas(hf[hf["mc"] == mc], f_rest) or _tasas(hs[hs["mc"] == mc], f_rest)
             or _tasas(hf, f_rest) or _tasas(hs, f_rest))
        if not t or t[0] is None:
            continue
        c = n * t[0] * factor.get(s, 1.0)
        contactos += c
        ventas += c * t[1]
        for m in meses:
            tm = _tasas(hf[(hf["m"] == m) & (hf["mc"] == mc)], f_rest) or _tasas(hf[hf["m"] == m], f_rest) or t
            por_mes[m] += n * (tm[0] or t[0]) * factor.get(s, 1.0) * tm[1]
        d = por_tarea.setdefault(str(s), {"tarea": str(s), "clientes": 0, "contactos": 0.0, "ventas": 0.0})
        d["clientes"] += n
        d["contactos"] += c
        d["ventas"] += c * t[1]
    for d in por_tarea.values():
        d["p_contacto"] = _div(d["contactos"], d["clientes"])
        d["ventas_por_contacto"] = _div(d["ventas"], d["contactos"])
        detalle.append(d)
    valores = [v for v in por_mes.values() if v]
    return {
        "clientes": int(round(V["cli"].sum())),
        "contactos_pasada": contactos if detalle else None,
        "p_contacto_llamada": _div(contactos, sum(d["clientes"] for d in detalle)),
        "ventas_pasada": ventas if detalle else None,
        "ventas_por_contacto": _div(ventas, contactos),
        "ventas_min": min(valores) if valores else None, "ventas_max": max(valores) if valores else None,
        "dias_venta": DIAS_VENTA_CONTACTO,
        "por_tarea": detalle,
    }


def operadores(vivo_clientes: pd.DataFrame) -> list:
    g = vivo_clientes.groupby("o", observed=True)["cli"].sum()
    return [{"operador": str(o), "clientes": int(n)} for o, n in sorted(g.items()) if o]


def dia_bigquery(fecha: date) -> int:
    """DAYOFWEEK de BigQuery (1 = domingo) de una fecha."""
    return fecha.isoweekday() % 7 + 1


def _meses_orden(mc: pd.Series) -> pd.Series:
    """Meses sin contacto para ordenar: el contacto más reciente primero. Al
    final los nunca contactados (-1) y, en Contacto, los de este mes (0), que
    ahí son los que contestaron con EQUIVOCADO o RENUENTE."""
    return mc.where(mc > 0, 99)


def primeros(V: pd.DataFrame, cantidad, segmentos) -> pd.DataFrame:
    """Los 'cantidad' clientes que toma el query, en su mismo orden: tarea y
    meses sin contacto (en la historia, más reciente = rinde más; M-1 ×1,8
    contra M-6 ×0,4). El grupo que queda a medias se toma en proporción."""
    if not cantidad or V["cli"].sum() <= cantidad:
        return V
    orden = {s: i for i, s in enumerate(segmentos)}
    V = V.assign(_t=V["s"].astype(str).map(orden), _m=_meses_orden(V["mc"]))
    claves = V.groupby(["_t", "_m"], observed=True)["cli"].sum().sort_index()
    partes, falta = [], float(cantidad)
    for (t, m), n in claves.items():
        if falta <= 0:
            break
        g = V[(V["_t"] == t) & (V["_m"] == m)]
        if n > falta:
            g = g.assign(cli=g["cli"] * (falta / n))
        partes.append(g)
        falta -= min(n, falta)
    return pd.concat(partes).drop(columns=["_t", "_m"])


def carga(est: dict, est_carga: dict, cantidad, fecha) -> dict:
    """La base a cargar: lo pedido contra lo disponible y lo que rendirían
    los que se cargan (los primeros del query, ver primeros)."""
    disponibles = est["clientes"]
    cargar = min(cantidad, disponibles) if cantidad else disponibles
    return {
        "fecha": fecha.isoformat() if fecha else None,
        "pedidos": cantidad, "disponibles": disponibles, "cargar": cargar,
        "faltan": max(0, cantidad - disponibles) if cantidad else 0,
        "sobran": max(0, disponibles - cantidad) if cantidad else 0,
        "contactos": est_carga["contactos_pasada"], "ventas": est_carga["ventas_pasada"],
        "ventas_min": est_carga["ventas_min"], "ventas_max": est_carga["ventas_max"],
        "p_contacto": est_carga["p_contacto_llamada"], "ventas_por_contacto": est_carga["ventas_por_contacto"],
    }


_ents_cache = {}


def generar(hist: dict, viv: dict, objetivo: str, ops: list, cuartiles: dict, activas, dia, franja,
            cantidad, hoy: date, ahora: datetime, fecha=None) -> dict:
    """Todo lo que muestra la pantalla para la elección hecha.
    cuartiles = {"b": [..], "g": [..]} (vacío = todos)."""
    segmentos = OBJETIVOS[objetivo]["segmentos"]
    meta = OBJETIVOS[objetivo]["meta"]
    n_meses = len(hist["meses"]) or 1
    clave_ents = (hist.get("generado"), objetivo)
    if clave_ents not in _ents_cache:
        _ents_cache[clave_ents] = entidades_recaudo(hist["clientes"], segmentos)
    ents_info = _ents_cache[clave_ents]
    ents = [e["entidad"] for e in ents_info]
    disponibles = _estrategias_disponibles(objetivo)
    activas = [k for k in activas if k in disponibles and (not ESTRATEGIAS[k].get("entidades") or ents)]

    V = _filtrar(viv["clientes"], segmentos, ops)
    H = _filtrar(hist["clientes"], segmentos, ops)
    rangos, seleccion, elegidos, tablas = {}, {}, {}, {}
    for col in CUARTILES_DE:
        rv, rh = rangos_cuartiles(_conteo(V, col)), rangos_cuartiles(_conteo(H, col))
        V, H = _con_cuartil(V, col, rv), _con_cuartil(H, col, rh)
        validos = {q for q, _, _ in rv}
        elegidos[col] = [q for q in cuartiles.get(col, []) if q in validos]
        seleccion[col] = elegidos[col] or sorted(validos)  # sin marcar = todos
        rangos[col] = (rv, rh)
    # La tabla de cada cuartil se calcula con lo elegido en el otro.
    for col, otro in (("b", "g"), ("g", "b")):
        Vo, Ho = V[V[f"q{otro}"].isin(seleccion[otro])], H[H[f"q{otro}"].isin(seleccion[otro])]
        tablas[col] = tabla_cuartiles(col, Vo, Ho, rangos[col][0], rangos[col][1], meta, n_meses, seleccion[col])

    en_q = lambda df: df[df["qb"].isin(seleccion["b"]) & df["qg"].isin(seleccion["g"])]
    Vq, Hq = en_q(V), en_q(H)
    estr = tabla_estrategias(Vq, Hq, objetivo, activas, ents)
    for e in estr:
        if ESTRATEGIAS[e["id"]].get("entidades"):
            e["entidades"] = ents_info
    Vf, Hf = _aplicar(Vq, activas, ents), _aplicar(Hq, activas, ents)

    mapa = mapa_franjas(hist["franjas"], segmentos, ops)
    mejor = mejor_franja(mapa)
    if dia not in DIAS:
        dia, franja = mejor if mejor else (2, "AM")
    elif franja not in FRANJAS:  # día pedido sin franja: la mejor de ese día
        franja = max(FRANJAS, key=lambda fr: (mapa[dia][fr]["lin"] >= 500, mapa[dia][fr]["pct"] or 0))
    est = estimacion(Vf, Hf, H, hist["franjas"], ops, dia, franja, hist["meses"], hist.get("dia_corte"))
    est_carga = estimacion(primeros(Vf, cantidad, segmentos), Hf, H, hist["franjas"], ops, dia, franja,
                           hist["meses"], hist.get("dia_corte"))
    rangos_sel = {col: [(d, h) for q, d, h in rangos[col][0] if q in seleccion[col]] for col in CUARTILES_DE}
    return {
        "filtros": {"objetivo": objetivo, "operadores": ops, "cuartiles": elegidos, "estrategias": activas,
                    "dia": dia, "franja": franja, "cantidad": cantidad,
                    "fecha": fecha.isoformat() if fecha else None},
        "objetivo": {**OBJETIVOS[objetivo], "meta_nombre": NOMBRE_META[meta]},
        "meses_historia": hist["meses"], "historia_generada": hist.get("generado"),
        "dia_corte": hist.get("dia_corte"),
        "cuartiles": tablas,
        "estrategias": estr,
        "gestiones": tabla_gestiones(_filtrar(viv["clientes"], None, ops), _filtrar(hist["clientes"], None, ops),
                                     n_meses),
        "mapa": {str(d): fila for d, fila in mapa.items()},
        "mejor_franja": {"dia": mejor[0], "franja": mejor[1]} if mejor else None,
        "estimacion": est,
        "carga": carga(est, est_carga, cantidad, fecha),
        "queries": {c: sql_query_canal(c, objetivo, ops, rangos_sel, activas, ents, dia, franja, cantidad, viv, hoy,
                                       ahora, fecha)
                    for c in CANALES_QUERY},
    }


# ─────────────────────────────────────────────────────────────────────────────
# Queries por canal
# ─────────────────────────────────────────────────────────────────────────────

COLUMNAS_TELEFONO = ("Telefono_1", "Telefono_2", "Telefono_3", "Tel_Prioridad_4", "Tel_Prioridad_5")


def _sql_telefonos() -> str:
    """CTEs con los teléfonos de 10 dígitos de cada cliente, sin tutelas ni
    repetidos, en el orden de COLUMNAS_TELEFONO (join: la lista de tutelas
    tiene cientos de miles de teléfonos)."""
    lista = ", ".join(f"CAST(o.{col} AS STRING)" for col in COLUMNAS_TELEFONO)
    return f""",
tutela AS (
    SELECT DISTINCT CAST(Telefono AS STRING) AS Telefono FROM `{P}.Tablas_Reporteria.Telefonos_Tutela`
),
tel_filas AS (
    SELECT o.Contacto__c, t, MIN(k) AS k
    FROM objetivo o
    CROSS JOIN UNNEST([{lista}]) AS t WITH OFFSET k
    LEFT JOIN tutela tu ON tu.Telefono = t
    WHERE REGEXP_CONTAINS(IFNULL(t, ''), r'^[0-9]{{10}}$') AND tu.Telefono IS NULL
    GROUP BY 1, 2
),
telefonos AS (
    SELECT Contacto__c, ARRAY_AGG(t ORDER BY k) AS tels FROM tel_filas GROUP BY 1
),
final AS (
    SELECT o.*, p.tels FROM objetivo o JOIN telefonos p USING (Contacto__c)
)"""


def _sql_rangos(col: str, rangos) -> str:
    partes = []
    for d, h in rangos:
        partes.append(f"{col} >= {int(d)}" if h >= TOPE else f"{col} BETWEEN {int(d)} AND {int(h)}")
    return "(" + " OR ".join(partes) + ")" if partes else "TRUE"


def _sql_estrategias(activas, ents) -> str:
    """Mismo filtro que _aplicar, sobre las columnas de 'seg'."""
    partes = []
    for ks in _grupos(activas).values():
        o = []
        for k in ks:
            e = ESTRATEGIAS[k]
            if e.get("entidades"):
                o.append(f"e_ent IN ({_lista(ents)})")
            elif "mc" in e:
                o.append(f"e_mc BETWEEN {e['mc'][0]} AND {e['mc'][1]}")
            else:
                o.append(e["col"])
        partes.append("(" + " OR ".join(o) + ")")
    return "".join(f"\n      AND {p}" for p in partes)


def sql_query_canal(canal: str, objetivo: str, ops: list, rangos: dict, activas, ents, dia: int, franja: str,
                    cantidad, viv: dict, hoy: date, ahora: datetime, fecha=None) -> str:
    """Query listo para la pantalla del canal (SMS, Email, Cargar a Wolkvox, IVR)."""
    segmentos = OBJETIVOS[objetivo]["segmentos"]
    orden_seg = " ".join(f"WHEN '{s}' THEN {i}" for i, s in enumerate(segmentos))
    filtro_ops = f"\n      AND e_op IN ({_lista(ops)})" if ops else ""
    limite = f"\nLIMIT {int(cantidad)}" if cantidad else ""
    canal_txt = {"sms": "SMS", "mail": "MAIL", "robot": "ROBOT", "predictivo": "PREDICTIVO / IVR"}[canal]
    nombres_estr = [ESTRATEGIAS[k]["nombre"] for k in activas]
    txt_rangos = lambda r: ", ".join(f"{d}-{h}" if d != h else str(d) for d, h in r) or "todos"
    encabezado = (
        f"-- Estrategia {OBJETIVOS[objetivo]['nombre']} · {canal_txt} · generado {ahora.strftime('%d/%m/%Y %H:%M')}\n"
        f"-- Operadores: {', '.join(ops) if ops else 'todos'} · {DIAS.get(dia, '')} "
        f"{fecha.strftime('%d/%m/%Y') + ' ' if fecha else ''}"
        f"{NOMBRE_FRANJA.get(franja, franja)}\n"
        f"-- Barridos: {txt_rangos(rangos['b'])} · gestiones del mes: {txt_rangos(rangos['g'])}\n"
        f"-- Estrategias: {'; '.join(nombres_estr) if nombres_estr else 'ninguna'}\n"
        f"-- Sin operadores prohibidos, rebancarización, Altura_mora -99, recaudo o acuerdo de este mes "
        f"ni teléfonos en tutela.\n"
        f"-- Orden: tarea, contacto más reciente, coincide con el día/franja recomendados, menos barridos, "
        f"mayor saldo."
    )
    base = f"""{encabezado}{sql_vivo_base(hoy, viv['rebanca'], viv['tabla_ant'], viv['interacciones'])},
objetivo AS (
    SELECT seg.* EXCEPT (e_b, e_g, e_ent, e_mc, e_op), e_seg AS Tarea,
        CASE e_seg {orden_seg} END AS Orden_Tarea,
        IF(e_mc <= 0, 99, e_mc) AS Meses_Sin_Contacto,
        UPPER(IFNULL(Dia_Recomendado, '')) LIKE '%{DIA_RECOMENDADO.get(dia, '')}%' AS Coincide_Dia,
        IFNULL(Hora_Recomendado, '') = '{FRANJA_RECOMENDADA.get(franja, '')}' AS Coincide_Franja
    FROM seg
    WHERE e_seg IN ({_lista(segmentos)}){filtro_ops}
      AND {_sql_rangos('e_b', rangos['b'])}
      AND {_sql_rangos('e_g', rangos['g'])}{_sql_estrategias(activas, ents)}
)"""
    orden = ("ORDER BY Orden_Tarea, Meses_Sin_Contacto, Coincide_Dia DESC, Coincide_Franja DESC, "
             "Num_Barridos_mes, Saldo_Capital_cliente DESC")
    if canal != "mail":
        base += _sql_telefonos()
    if canal == "sms":
        cuerpo = f"""
SELECT Contacto__c, Name, celular, Operado_Por__c, Tarea, Meses_Sin_Contacto, Num_Barridos_mes, Gestiones_Mes, Saldo_Capital_cliente
FROM (
    SELECT f.*, (SELECT t FROM UNNEST(f.tels) AS t WITH OFFSET k
                 WHERE STARTS_WITH(t, '3') ORDER BY k LIMIT 1) AS celular
    FROM final f
)
WHERE celular IS NOT NULL
{orden}"""
    elif canal == "mail":
        cuerpo = f"""
SELECT Contacto__c, Name, email, Saldo_Capital_cliente, Mejor_Oferta, Operado_Por__c, Tarea, Meses_Sin_Contacto, Num_Barridos_mes,
       Gestiones_Mes
FROM (
    SELECT o.*, (SELECT LOWER(TRIM(e)) FROM UNNEST([o.email_1, o.email_2, o.email_3]) AS e WITH OFFSET k
                 WHERE REGEXP_CONTAINS(IFNULL(TRIM(e), ''), r'^[^@\\s]+@[^@\\s]+\\.[A-Za-z]{{2,}}$')
                 ORDER BY k LIMIT 1) AS email
    FROM objetivo o
)
WHERE email IS NOT NULL
{orden}"""
    elif canal == "robot":
        cuerpo = f"""
SELECT Contacto__c, tels[SAFE_OFFSET(0)] AS tel1, tels[SAFE_OFFSET(1)] AS Telefono_2,
       tels[SAFE_OFFSET(2)] AS Telefono_3, Name, email_1 AS MailPreferente, Saldo_Capital_cliente,
       Mejor_Oferta AS AcuVrTotalAcuerdo, Operado_Por__c, Tarea, Meses_Sin_Contacto, Num_Barridos_mes, Gestiones_Mes
FROM final
{orden}"""
    else:
        cuerpo = f"""
SELECT Contacto__c, tels[SAFE_OFFSET(0)] AS tel1, tels[SAFE_OFFSET(1)] AS Telefono_2,
       tels[SAFE_OFFSET(2)] AS Telefono_3, Name, Saldo_Capital_cliente, Operado_Por__c,
       Tarea, Meses_Sin_Contacto, Num_Barridos_mes, Gestiones_Mes
FROM final
{orden}"""
    return base + cuerpo + limite
