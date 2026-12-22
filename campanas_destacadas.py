"""
campanas_destacadas.py — Marcador › Destacadas: el archivo de las campañas del marcador, día por
día, para saber qué funcionó y por qué (bcrodriguez 27/11/2026: «guardar las campañas que más
traen contacto, venta…, ver las personas que había, características como saldo, entidades, edad,
género; el mejor tiempo hablado; tipificaciones; comparar varios días»).

Una fila por campaña × día en Temporal.Omnic_Campanas_Destacadas (partición fecha; _Prueba en la
copia de prueba), con:
  - lo que trajo: contactos del mes, recontactos, nuevos, acuerdos (+ valor cuota 1), clientes con
    recaudo y recaudo, con las reglas del Resultado del marcador (resultados_marcador: cada
    resultado a la campaña que lo generó);
  - la marcación: registros (clientes cargados), marcados, al asesor, escuchó / interactuó (reglas
    de positivos IVR de dashboard_marcador), mediana del tiempo hablado de las llamadas al asesor;
  - tiempo hablado por tramo con cuántas de esas llamadas terminaron en contacto con el titular
    (la gestión que el asesor guardó en la llamada, regla de tipificacion_marcador desde el 30/11/2026;
    sin ninguna, la primera del cliente de 5 min antes a 20 min después) y la tipificación
    (titular / tercero / no contactado / sin tipificar);
  - características de la base: saldo capital (promedio, mediana, tramos), entidad principal,
    edad, género, cómo estaba el cliente al empezar el mes (Estado_Contacto_Inicio_Mes: localizado /
    perdido / no localizado al cierre del mes anterior; localizado_historico ya cuenta los contactos
    de este mes y toda campaña con contacto salía 100 % LOCALIZADO, bcrodriguez 27/11/2026) y
    productos, del intradía del momento en que se guarda;
  - el resultado por segmento: por cada valor de edad (tramo y año), saldo, entidad, género,
    localizado al inicio del mes y productos, cuántos clientes, al asesor, titular, tercero y con
    acuerdo (segmentar / segmentos / por_segmento).

Se guarda solo (si config.json campanas_destacadas.activo) a las 19:45 el día en curso y a las
07:15 se rehace el día anterior hábil (llegan gestiones y pagos tarde); desde la página, Admin
puede guardar un rango de días. Guardar un día reemplaza ese día (partición WRITE_TRUNCATE).

Las reglas de abajo (familia, podio, familias, promedio) son puras: se prueban con listas a mano.
"""

import json
import threading
import time
from datetime import date, datetime, timedelta

import pandas as pd
import pytz
from google.cloud import bigquery

import contacto as ct
import dashboard_marcador as dm
import informe_marcador as im
import tipificacion_marcador as tm

TZ = "America/Bogota"
TABLA_BASE = f"{ct.P}.Temporal.Omnic_Campanas_Destacadas"
# Un renglón por cliente × campaña × día con sus características y qué pasó con él, para entrar en
# un grupo (saldo 5–10 M → dentro, qué edad, qué entidad…) y bajar esos clientes para armar bases.
TABLA_CLIENTES_BASE = f"{ct.P}.Temporal.Omnic_Campanas_Destacadas_Clientes"
MIN_REGISTROS_PODIO = 200   # una campaña más chica no compite en el podio por tasa (2 de 10 no es el 20 %)
MAX_DIAS_GUARDAR = 31
MAX_DIAS_LEER = 92

# Familias de estrategia por palabras del nombre (en este orden: la primera que aparezca gana).
FAMILIAS = (
    ("POSITIVO", "Positivos IVR → predictivo"),
    ("CAIDO", "Caídos"),
    ("RECAUDO", "Recaudo"),
    ("TIEMPO HABLADO", "Mejor tiempo hablado"), ("TIE HAB", "Mejor tiempo hablado"),
    ("ROBOT", "Robot"),
    ("DOBLE VIA", "Doble vía"), ("DOBLEVIA", "Doble vía"),
    ("LICUADORA", "Licuadora (oferta)"),
    ("PERD", "Perdidos"),
    ("SIN CONT", "Sin contacto reciente"), ("SINC", "Sin contacto reciente"), ("SIN CON", "Sin contacto reciente"),
    ("NO CONTACTO", "Sin contacto reciente"),
    ("CONTACTAVILIDAD", "Contactabilidad / top"), ("CONTACTABILIDAD", "Contactabilidad / top"), ("TOP", "Contactabilidad / top"),
    ("OTRAS PRIORIDADES", "Otras prioridades"),
    ("ENTIDAD", "Entidades"),
    ("INBOUND", "Inbound"),
    ("LOCALIZ", "Localización"), ("NO LOC", "Localización"), ("BARRIDO", "Localización"),
    ("CONTAC", "Contacto reciente / meses anteriores"), ("CON OCT", "Contacto reciente / meses anteriores"),
    ("BANCO", "Banco antiguo / monoproducto"), ("MONO", "Banco antiguo / monoproducto"),
    ("AUDIO", "Audio"),
)
OTRA_FAMILIA = "Otras"

TRAMOS_HABLADO = ((0, 10, "< 10 s"), (10, 20, "10–19 s"), (20, 30, "20–29 s"), (30, 60, "30–59 s"),
                  (60, 120, "1–2 min"), (120, 300, "2–5 min"), (300, None, "> 5 min"))
TRAMOS_SALDO = ((0, 1_000_000, "< 1 M"), (1_000_000, 3_000_000, "1–3 M"), (3_000_000, 5_000_000, "3–5 M"),
                (5_000_000, 10_000_000, "5–10 M"), (10_000_000, None, "> 10 M"))
TRAMOS_EDAD = ((0, 30, "< 30"), (30, 40, "30–39"), (40, 50, "40–49"), (50, 60, "50–59"), (60, None, "60 o más"))
TRAMOS_PRODUCTOS = ((0, 2, "1 producto"), (2, 3, "2 productos"), (3, None, "3 o más"))
# Resultado por segmento (bcrodriguez 27/11/2026: «de cuáles clientes salieron las tipificaciones,
# qué edad, qué entidad… ¿es más importante la edad 44 o la 32?»): por cada característica y cada
# valor, [clientes, al asesor, titular, tercero, con acuerdo]. Edad exacta de 18 a 99 años.
DIMENSIONES = ("edad", "edad_anio", "saldo", "entidad", "genero", "localizado", "productos")
SEG_CAMPOS = ("clientes", "asesor", "titular", "tercero", "acuerdos", "no_contactado")
# Qué pasó con cada cliente (excluyentes, en este orden): titular, tercero, no contactado, llegó al
# asesor sin tipificar, o nunca llegó al asesor.
RESULTADOS_CLIENTE = ("titular", "tercero", "no_contactado", "sin_tipificar", "sin_llamada")
MAX_DESCARGA = 200_000
TIPIFICACIONES = ("titular", "tercero", "no_contactado", "sin_tipificar")
KPIS = {   # podio: (campo, por tasa sobre registros)
    "contacto": ("efectivos", True),
    "acuerdos": ("acuerdos", False),
    "recaudo": ("recaudo", False),
    "positivos": ("positivos", True),
}
NUMEROS = ("registros", "marcados", "al_agente", "escucho", "interactuo", "contactos", "recontactos", "nuevos",
           "acuerdos", "valor_acuerdos", "clientes_recaudo", "recaudo")


# ─── Reglas puras ───────────────────────────────────────────────────────────────────────────

def familia(nombre: str) -> str:
    """Familia de estrategia de una campaña por su nombre (FAMILIAS, la primera palabra que aparezca)."""
    n = " ".join((nombre or "").upper().split())
    for palabra, fam in FAMILIAS:
        if palabra in n:
            return fam
    return OTRA_FAMILIA


def tasas(f: dict) -> dict:
    """La fila con sus tasas por cada 1.000 registros (efectivos = contactos del mes + recontactos)."""
    r = f.get("registros") or 0
    efectivos = (f.get("contactos") or 0) + (f.get("recontactos") or 0)
    positivos = (f.get("escucho") or 0) + (f.get("interactuo") or 0)
    por_mil = lambda v: round(1000.0 * v / r, 1) if r else None
    return {**f, "efectivos": efectivos, "positivos": positivos,
            "efectivos_x1000": por_mil(efectivos), "acuerdos_x1000": por_mil(f.get("acuerdos") or 0),
            "positivos_x1000": por_mil(positivos), "agente_pct": round(100.0 * (f.get("al_agente") or 0) / r, 1) if r else None,
            "recaudo_x1000": por_mil(f.get("recaudo") or 0)}


def _valor_kpi(f: dict, kpi: str):
    campo, por_tasa = KPIS[kpi]
    if por_tasa:
        if (f.get("registros") or 0) < MIN_REGISTROS_PODIO:
            return None
        return f.get(campo + "_x1000")
    return f.get(campo) or 0


def podio(filas: list) -> list:
    """Por día y operación, la mejor campaña de cada KPI (contacto y positivos por cada 1.000
    registros, con al menos MIN_REGISTROS_PODIO; acuerdos y recaudo por cantidad). Un KPI en 0 no
    tiene ganador. Devuelve [{fecha, operacion, kpi, campana_id, nombre, valor}] del día más nuevo
    primero."""
    out = []
    grupos = {}
    for f in filas:
        grupos.setdefault((f["fecha"], f.get("operacion") or "OTROS"), []).append(f)
    for (dia, op), fs in grupos.items():
        for kpi in KPIS:
            if kpi == "positivos":
                fs_k = [f for f in fs if f.get("tipo") in dm.TIPOS_IVR]
            else:
                fs_k = fs
            candidatos = [(v, f) for f in fs_k if (v := _valor_kpi(f, kpi))]
            if not candidatos:
                continue
            v, f = max(candidatos, key=lambda x: (x[0], x[1].get("efectivos") or 0, x[1].get("registros") or 0))
            out.append({"fecha": dia, "operacion": op, "kpi": kpi, "campana_id": f["campana_id"],
                        "nombre": f.get("nombre"), "valor": v})
    return sorted(out, key=lambda x: (x["fecha"], x["operacion"]), reverse=True)


def sumar(filas: list) -> dict:
    """Suma de los números, los tramos y las características de varias filas (una familia, una
    operación en un día, un grupo de campañas), con sus tasas."""
    total = {k: 0 for k in NUMEROS}
    hablado = {t[2]: {"llamadas": 0, "titular": 0} for t in TRAMOS_HABLADO}
    tip = {k: 0 for k in TIPIFICACIONES}
    car = {"n": 0, "saldo_suma": 0.0, "edad_suma": 0.0, "edad_n": 0, "productos_suma": 0.0,
           "saldo": {}, "edad": {}, "genero": {}, "localizado": {}, "entidad": {}, "resultado": {}}
    for f in filas:
        for k in NUMEROS:
            total[k] += f.get(k) or 0
        for t in f.get("hablado") or []:
            h = hablado.setdefault(t["tramo"], {"llamadas": 0, "titular": 0})
            h["llamadas"] += t.get("llamadas") or 0
            h["titular"] += t.get("titular") or 0
        for k in TIPIFICACIONES:
            tip[k] += (f.get("tipificacion") or {}).get(k) or 0
        c = f.get("caracteristicas") or {}
        for k in ("n", "saldo_suma", "edad_suma", "edad_n", "productos_suma"):
            car[k] += c.get(k) or 0
        for k in ("saldo", "edad", "genero", "localizado", "entidad"):
            for nombre, n in (c.get(k) or {}).items():
                car[k][nombre] = car[k].get(nombre, 0) + n
        sumar_segmentos(car["resultado"], c.get("resultado"))
    resultado = car.pop("resultado")
    return {**tasas(total), "hablado": [{"tramo": k, **v} for k, v in hablado.items()],
            "tipificacion": tip, "caracteristicas": {**resumir_caracteristicas(car), "segmentos": segmentos(resultado)}}


def sin_segmentos(f: dict) -> dict:
    """La fila sin el resultado por segmento crudo (pesa: la página lo pide aparte por campaña)."""
    return {**f, "caracteristicas": {k: v for k, v in (f.get("caracteristicas") or {}).items() if k != "resultado"}}


def resumir_caracteristicas(car: dict) -> dict:
    """Conteos de las características → promedios y repartos en % (entidades: las 6 primeras)."""
    n = car.get("n") or 0
    pct = lambda d: [{"nombre": k, "n": v, "pct": round(100.0 * v / n, 1) if n else 0}
                     for k, v in sorted(d.items(), key=lambda x: -x[1])]
    orden = lambda d, tramos: [x for t in tramos for x in pct(d) if x["nombre"] == t[2]]
    return {**car,
            "saldo_promedio": round(car.get("saldo_suma", 0) / n) if n else None,
            "edad_promedio": round(car.get("edad_suma", 0) / car["edad_n"], 1) if car.get("edad_n") else None,
            "productos_promedio": round(car.get("productos_suma", 0) / n, 2) if n else None,
            "saldo_pct": orden(car.get("saldo") or {}, TRAMOS_SALDO),
            "edad_pct": orden(car.get("edad") or {}, TRAMOS_EDAD),
            "genero_pct": pct(car.get("genero") or {}),
            "localizado_pct": pct(car.get("localizado") or {}),
            "entidad_pct": pct(car.get("entidad") or {})[:6]}


def familias(filas: list) -> list:
    """Cada familia de estrategia en el periodo: campañas, días, totales y tasas, su mejor día y
    el tramo de tiempo hablado desde el cual la mitad de las llamadas al asesor son titular."""
    grupos = {}
    for f in filas:
        grupos.setdefault(f.get("familia") or OTRA_FAMILIA, []).append(f)
    out = []
    for fam, fs in grupos.items():
        s = sumar(fs)
        mejor = max(fs, key=lambda f: (f.get("efectivos_x1000") or 0) if (f.get("registros") or 0) >= MIN_REGISTROS_PODIO else -1)
        out.append({"familia": fam, "campanas": len(fs), "dias": len({f["fecha"] for f in fs}),
                    **{k: s[k] for k in (*NUMEROS, "efectivos", "positivos", "efectivos_x1000", "acuerdos_x1000",
                                         "positivos_x1000", "agente_pct", "recaudo_x1000")},
                    "hablado_titular_desde": tramo_titular(s["hablado"]),
                    "mejor": {"campana_id": mejor["campana_id"], "nombre": mejor.get("nombre"), "fecha": mejor["fecha"],
                              "efectivos_x1000": mejor.get("efectivos_x1000")}})
    return sorted(out, key=lambda x: -(x["efectivos_x1000"] or 0))


def tramo_titular(hablado: list, umbral: float = 50.0, minimo: int = 20):
    """Primer tramo de tiempo hablado (en orden) desde el cual al menos el umbral % de las llamadas
    al asesor terminaron en contacto con el titular (con al menos `minimo` llamadas en el tramo)."""
    for t in hablado:
        if (t.get("llamadas") or 0) >= minimo and 100.0 * (t.get("titular") or 0) / t["llamadas"] >= umbral:
            return t["tramo"]
    return None


def promedio_operacion(filas: list) -> dict:
    """{(fecha, operación): suma de todas sus campañas} para comparar una campaña contra el resto."""
    grupos = {}
    for f in filas:
        grupos.setdefault((f["fecha"], f.get("operacion") or "OTROS"), []).append(f)
    return {f"{d}|{op}": sumar(fs) for (d, op), fs in grupos.items()}


def segmentar(clientes: list, con_acuerdo=()) -> dict:
    """{dimensión: {valor: [clientes, al asesor, titular, tercero, con acuerdo]}} de los clientes de
    una campaña (cada uno un dict con sus valores por dimensión y los flags asesor / titular /
    tercero; con_acuerdo = los Contacto__c con acuerdo de esa campaña). Edad exacta fuera de 18–99
    = «Sin dato»."""
    acu = set(con_acuerdo or ())
    out = {d: {} for d in DIMENSIONES}
    for k in clientes or []:
        ea = k.get("edad_anio")
        valores = {**{d: k.get(d) or "Sin dato" for d in DIMENSIONES},
                   "edad_anio": str(int(ea)) if ea is not None and 18 <= ea <= 99 else "Sin dato"}
        res = resultado_cliente(k)
        fila = (1, int(res != "sin_llamada"), int(res == "titular"), int(res == "tercero"),
                int(k.get("c") in acu), int(res == "no_contactado"))
        for d, v in valores.items():
            x = out[d].setdefault(v, [0] * len(SEG_CAMPOS))
            for j, n in enumerate(fila):
                x[j] += n
    return out


def resultado_cliente(k: dict) -> str:
    """Qué pasó con un cliente en la campaña (RESULTADOS_CLIENTE, el primero que aplique)."""
    if not k.get("asesor"):
        return "sin_llamada"
    for r in ("titular", "tercero", "no_contactado"):
        if k.get(r):
            return r
    return "sin_tipificar"


def sumar_segmentos(destino: dict, otro: dict) -> dict:
    """Suma el resultado por segmento de otra campaña en destino (mismo formato de segmentar)."""
    for d, valores in (otro or {}).items():
        dd = destino.setdefault(d, {})
        for v, nums in valores.items():
            x = dd.setdefault(v, [0] * len(SEG_CAMPOS))
            for j, n in enumerate(nums[:len(SEG_CAMPOS)]):
                x[j] += n or 0
    return destino


def minimo_grupo(clientes: int, minimo: int = 30) -> int:
    """Clientes que necesita un valor para competir por «rinde más». 30 en grupos grandes; al entrar
    en un grupo chico (una campaña › saldo › edad: 134 clientes) ningún valor llegaba a 30 y «rinde
    más» desaparecía (bcrodriguez 28/11/2026: «pico sobre el mejor saldo y no me da nada sobre la
    edad»), así que baja al 3 % del grupo, nunca menos de 10."""
    return max(10, min(minimo, round(0.03 * (clientes or 0))))


def segmentos(resultado: dict, minimo: int = 30) -> dict:
    """Cada dimensión con sus valores: clientes, % de la base, titular por cada 1.000 clientes,
    % de todos los contactos con el titular que salieron de ahí, índice frente al promedio (1,0 =
    igual que todos) y cuál rinde más (entre los de al menos minimo_grupo clientes)."""
    out = {}
    for d, valores in (resultado or {}).items():
        tot = [sum((v[j] if j < len(v) else 0) for v in valores.values()) for j in range(len(SEG_CAMPOS))]
        m = minimo_grupo(tot[0], minimo)
        tasa_tot = tot[2] / tot[0] if tot[0] else 0
        filas = []
        for nombre, v in valores.items():
            x = {c: 0 for c in SEG_CAMPOS}
            x.update(zip(SEG_CAMPOS, v))
            x["nombre"] = nombre
            x["sin_llamada"] = x["clientes"] - x["asesor"]
            x["sin_tipificar"] = max(0, x["asesor"] - x["titular"] - x["tercero"] - x["no_contactado"])
            x["pct_base"] = round(100.0 * x["clientes"] / tot[0], 1) if tot[0] else 0
            x["titular_x1000"] = round(1000.0 * x["titular"] / x["clientes"], 1) if x["clientes"] else 0
            x["pct_titulares"] = round(100.0 * x["titular"] / tot[2], 1) if tot[2] else 0
            x["indice"] = round(x["titular"] / x["clientes"] / tasa_tot, 2) if x["clientes"] and tasa_tot else None
            filas.append(x)
        filas.sort(key=lambda x: _orden_valor(d, x["nombre"], x["clientes"]))
        validos = [x for x in filas if x["clientes"] >= m and x["nombre"] != "Sin dato" and x["titular"]]
        mejor = max(validos, key=lambda x: (x["titular_x1000"], x["clientes"]))["nombre"] if validos else None
        out[d] = {"valores": filas, "mejor": mejor, "clientes": tot[0], "titular": tot[2], "acuerdos": tot[4],
                  "titular_x1000": round(1000.0 * tasa_tot, 1), "minimo": m}
    return out


def _orden_valor(dim: str, nombre: str, clientes: int):
    """Orden de los valores: los tramos en su orden, la edad exacta por número, el resto por
    cantidad de clientes; «Sin dato» al final."""
    if nombre == "Sin dato":
        return (2, 0, "")
    tramos = {"saldo": TRAMOS_SALDO, "edad": TRAMOS_EDAD, "productos": TRAMOS_PRODUCTOS}.get(dim)
    if tramos:
        nombres = [t[2] for t in tramos]
        return (0, nombres.index(nombre) if nombre in nombres else 99, "")
    if dim == "edad_anio":
        return (0, int(nombre) if nombre.isdigit() else 999, "")
    return (1, -clientes, nombre)


def dia_anterior_habil(d: date) -> date:
    """El día anterior con marcación (domingo y festivos no marcan: se salta a sábado o al hábil)."""
    import horario_contacto as hc
    x = d - timedelta(days=1)
    while x.weekday() == 6 or hc.es_festivo(x):
        x -= timedelta(days=1)
    return x


# ─── BigQuery ───────────────────────────────────────────────────────────────────────────────

def tabla() -> str:
    from modo_prueba import es_copia_prueba
    return TABLA_BASE + ("_Prueba" if es_copia_prueba() else "")


def _tramo_sql(col: str, tramos) -> str:
    casos = " ".join(f"WHEN {col} < {hasta} THEN '{nombre}'" for _, hasta, nombre in tramos if hasta is not None)
    return f"CASE WHEN {col} IS NULL THEN NULL {casos} ELSE '{tramos[-1][2]}' END"


def sql_dia() -> str:
    """Por campaña del día @fecha: marcación, tiempo hablado × tipificación y características."""
    interactuo = ", ".join(f"'{x}'" for x in dm.RESULTADOS_INTERACTUO)
    escucho = ", ".join(f"'{x}'" for x in dm.RESULTADOS_ESCUCHO)
    return f"""
WITH m AS (
  SELECT DISTINCT CodCampanna AS camp, TRIM(Info1) AS c, resultado, Tipo AS tipo,
         TRIM(REGEXP_REPLACE(Nombre, r'\\s+', ' ')) AS nombre, SAFE_CAST(Tiempo_Hablado AS INT64) AS th,
         SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod) AS fm
  FROM `{dm.TABLA_MARCADOR}`
  WHERE Fecha = @fecha AND CodCampanna IS NOT NULL AND IFNULL(TRIM(Info1), '') NOT IN ('', 'SENUELO')
),
cam AS (
  SELECT camp, ANY_VALUE(tipo) AS tipo, ANY_VALUE(nombre) AS nombre, COUNT(DISTINCT c) AS registros,
         COUNT(DISTINCT IF(resultado != 'No Marcado', c, NULL)) AS marcados,
         COUNTIF(resultado = 'Predictivo - Contesto Agente') AS al_agente,
         COUNT(DISTINCT IF(resultado IN ({escucho}), c, NULL)) AS escucho,
         COUNT(DISTINCT IF(resultado IN ({interactuo}), c, NULL)) AS interactuo,
         APPROX_QUANTILES(IF(resultado = 'Predictivo - Contesto Agente', th, NULL), 2)[SAFE_OFFSET(1)] AS hablado_mediana
  FROM m GROUP BY camp
),
-- Las llamadas al asesor y hasta dónde una gestión es suya: la regla de Tipificación
-- (tipificacion_marcador.GESTION_DE_LA_LLAMADA, 30/11/2026: de 2 min antes a 3 después de colgar,
-- la de mayor contacto y la última; si no hay, la primera de −5/+20 min). Antes, la primera: un
-- NO CONTESTA guardado un minuto antes del RENUENTE ganaba. Sin mirar qué asesor la guardó:
-- ges_userRbk sube la lectura de 0,86 a 1,26 GB y cambia el nivel de contacto de ~1 llamada por semana.
ag AS (
  SELECT camp, c, th, fm, DATETIME_SUB(fm, INTERVAL {tm.TOLERANCIA_MIN} MINUTE) AS desde_g,
         DATETIME_ADD(COALESCE(IF(ANY_VALUE(colgo) >= fm, ANY_VALUE(colgo), NULL),
                               DATETIME_ADD(fm, INTERVAL IFNULL(th, {tm.SIN_FIN_MIN} * 60) SECOND)),
                      INTERVAL {tm.DESPUES_DE_COLGAR_MIN} MINUTE) AS cerca
  FROM (SELECT DISTINCT CodCampanna AS camp, TRIM(Info1) AS c, SAFE_CAST(Tiempo_Hablado AS INT64) AS th,
               SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod) AS fm,
               SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', Fecha_Llamada) AS colgo
        FROM `{dm.TABLA_MARCADOR}`
        WHERE Fecha = @fecha AND CodCampanna IS NOT NULL AND IFNULL(TRIM(Info1), '') NOT IN ('', 'SENUELO')
          AND resultado = 'Predictivo - Contesto Agente')
  GROUP BY camp, c, th, fm),
g AS (
  SELECT ID_ContactoSalesforce AS c, ges_fechaGestion AS fg, ges_estadoContacto AS ec
  FROM `{ct.P}.MySql.qnt_GestionOportunidad`
  WHERE ges_fechaGestion >= DATETIME(@fecha) AND ges_fechaGestion < DATETIME(DATE_ADD(@fecha, INTERVAL 1 DAY))
    AND ID_ContactoSalesforce IN (SELECT c FROM ag)
),
x AS (
  SELECT ag.camp, ag.c, ag.fm, ag.th,
         ARRAY_AGG(g.ec IGNORE NULLS ORDER BY {tm.orden_gestion("g", "ag", f="fg", usr="", est="ec", t="fm", desde="desde_g")}
                   LIMIT 1)[SAFE_OFFSET(0)] AS ec
  FROM ag LEFT JOIN g ON g.c = ag.c
   AND g.fg BETWEEN DATETIME_SUB(ag.fm, INTERVAL 5 MINUTE) AND DATETIME_ADD(ag.fm, INTERVAL 20 MINUTE)
  GROUP BY 1, 2, 3, 4
),
hab AS (
  SELECT camp, ARRAY_AGG(STRUCT(tramo, llamadas, titular)) AS hablado,
         SUM(t_titular) AS tip_titular, SUM(t_tercero) AS tip_tercero, SUM(t_no) AS tip_no, SUM(t_sin) AS tip_sin
  FROM (SELECT camp, {_tramo_sql('th', TRAMOS_HABLADO)} AS tramo, COUNT(*) AS llamadas,
               COUNTIF(ec = 'CLIENTE CONTACTADO') AS titular,
               COUNTIF(ec = 'CLIENTE CONTACTADO') AS t_titular, COUNTIF(ec = 'CONTACTO CON TERCERO') AS t_tercero,
               COUNTIF(ec = 'NO CONTACTADO') AS t_no, COUNTIF(ec IS NULL) AS t_sin
        FROM x GROUP BY 1, 2)
  GROUP BY camp
),
cli AS (SELECT DISTINCT camp, c FROM m),
i AS (
  SELECT Contacto__c, ANY_VALUE(Operado_Por__c) AS operador, ANY_VALUE(Saldo_Capital_cliente) AS saldo,
         ANY_VALUE(Entidad_principal) AS entidad, ANY_VALUE(Edad__c) AS edad, ANY_VALUE(Genero__c) AS genero,
         ANY_VALUE(Estado_Contacto_Inicio_Mes) AS localizado, ANY_VALUE(Productos_cliente) AS productos
  FROM `{dm.TABLA_INTRADIA}` WHERE Contacto__c IN (SELECT c FROM cli) GROUP BY 1
),
-- cada cliente con lo que pasó en sus llamadas al asesor (titular / tercero según la gestión de cada llamada)
ase AS (
  SELECT camp, c, LOGICAL_OR(ec = 'CLIENTE CONTACTADO') AS tit, LOGICAL_OR(ec = 'CONTACTO CON TERCERO') AS ter,
         LOGICAL_OR(ec = 'NO CONTACTADO') AS noc
  FROM x GROUP BY 1, 2
),
car AS (
  SELECT cli.camp, COUNT(i.Contacto__c) AS n, SUM(IFNULL(i.saldo, 0)) AS saldo_suma,
         SUM(i.edad) AS edad_suma, COUNT(i.edad) AS edad_n, SUM(IFNULL(i.productos, 0)) AS productos_suma,
         APPROX_QUANTILES(i.saldo, 2)[SAFE_OFFSET(1)] AS saldo_mediana,
         ARRAY_AGG(i.operador IGNORE NULLS) AS operadores,
         ARRAY_AGG(STRUCT(cli.c AS c,
                          IFNULL({_tramo_sql('i.saldo', TRAMOS_SALDO)}, 'Sin dato') AS saldo,
                          IFNULL({_tramo_sql('i.edad', TRAMOS_EDAD)}, 'Sin dato') AS edad,
                          SAFE_CAST(FLOOR(i.edad) AS INT64) AS edad_anio,
                          IFNULL(NULLIF(TRIM(i.genero), ''), 'Sin dato') AS genero,
                          IFNULL(NULLIF(TRIM(i.localizado), ''), 'Sin dato') AS localizado,
                          IFNULL(NULLIF(TRIM(i.entidad), ''), 'Sin dato') AS entidad,
                          IFNULL({_tramo_sql('i.productos', TRAMOS_PRODUCTOS)}, 'Sin dato') AS productos,
                          ase.c IS NOT NULL AS asesor, IFNULL(ase.tit, FALSE) AS titular,
                          IFNULL(ase.ter, FALSE) AS tercero, IFNULL(ase.noc, FALSE) AS no_contactado,
                          i.saldo AS saldo_valor)) AS clientes
  FROM cli JOIN i ON i.Contacto__c = cli.c
  LEFT JOIN ase ON ase.camp = cli.camp AND ase.c = cli.c
  GROUP BY 1
)
SELECT cam.*, hab.hablado, hab.tip_titular, hab.tip_tercero, hab.tip_no, hab.tip_sin,
       car.n, car.saldo_suma, car.edad_suma, car.edad_n, car.productos_suma, car.saldo_mediana,
       car.operadores, car.clientes
FROM cam LEFT JOIN hab USING (camp) LEFT JOIN car USING (camp)"""


def _contar(lista) -> dict:
    out = {}
    for x in lista or []:
        out[x] = out.get(x, 0) + 1
    return out


def _mayoria(lista) -> str:
    c = _contar(lista)
    return max(c, key=c.get) if c else ""


def armar_dia(client, fecha: date, hoy: date) -> list:
    """Las filas de un día (una por campaña), listas para guardar."""
    import resultados_marcador as rm
    params = [bigquery.ScalarQueryParameter("fecha", "DATE", fecha)]
    crudo = dm._ejecutar(client, sql_dia(), params)
    negocio = rm.obtener_resultados(client, fecha, fecha, hoy).get("por_campana") or {}
    ahora = datetime.now(pytz.timezone(TZ)).replace(tzinfo=None)
    filas = []
    for r in crudo:
        cid = str(r["camp"])
        nb = negocio.get(cid) or {}
        operadores = r.get("operadores") or []
        clientes = [dict(k) for k in (r.get("clientes") or [])]
        con_acuerdo = {a.get("cliente") for a in nb.get("lista_acuerdos") or []}
        resultado = segmentar(clientes, con_acuerdo)
        conteo = lambda d: {v: n[0] for v, n in resultado[d].items()}
        entidades = conteo("entidad")
        top = dict(sorted(entidades.items(), key=lambda x: -x[1])[:8])
        resto = sum(entidades.values()) - sum(top.values())
        if resto:
            top["Otras"] = resto
        hablado = {h["tramo"]: h for h in (r.get("hablado") or []) if h.get("tramo")}
        filas.append({
            "fecha": fecha.isoformat(), "campana_id": cid, "nombre": r.get("nombre") or nb.get("nombre") or "",
            "tipo": r.get("tipo") or nb.get("tipo") or "", "familia": familia(r.get("nombre")),
            "operacion": im.operacion(_mayoria(operadores)) if operadores else "SIN DATOS",
            "operador": _mayoria(operadores),
            "registros": int(r.get("registros") or 0), "marcados": int(r.get("marcados") or 0),
            # positivos IVR solo en campañas IVR (en un predictivo «Contesto Agente» no es un positivo)
            "al_agente": int(r.get("al_agente") or 0),
            "escucho": int(r.get("escucho") or 0) if r.get("tipo") in dm.TIPOS_IVR else 0,
            "interactuo": int(r.get("interactuo") or 0) if r.get("tipo") in dm.TIPOS_IVR else 0,
            "contactos": int(nb.get("contactos") or 0), "recontactos": int(nb.get("recontactos") or 0),
            "nuevos": int(nb.get("nuevos") or 0), "acuerdos": int(nb.get("acuerdos") or 0),
            "valor_acuerdos": float(nb.get("valor_acuerdos") or 0), "clientes_recaudo": int(nb.get("clientes_recaudo") or 0),
            "recaudo": float(nb.get("recaudo") or 0),
            "hablado_mediana": r.get("hablado_mediana"),
            "hablado": json.dumps([{"tramo": t[2], "llamadas": int((hablado.get(t[2]) or {}).get("llamadas") or 0),
                                    "titular": int((hablado.get(t[2]) or {}).get("titular") or 0)} for t in TRAMOS_HABLADO]),
            "tipificacion": json.dumps({"titular": int(r.get("tip_titular") or 0), "tercero": int(r.get("tip_tercero") or 0),
                                        "no_contactado": int(r.get("tip_no") or 0), "sin_tipificar": int(r.get("tip_sin") or 0)}),
            "caracteristicas": json.dumps({
                "n": int(r.get("n") or 0), "saldo_suma": float(r.get("saldo_suma") or 0),
                "edad_suma": float(r.get("edad_suma") or 0), "edad_n": int(r.get("edad_n") or 0),
                "productos_suma": float(r.get("productos_suma") or 0), "saldo_mediana": r.get("saldo_mediana"),
                "saldo": conteo("saldo"), "edad": conteo("edad"), "genero": conteo("genero"),
                "localizado": conteo("localizado"), "entidad": top, "resultado": resultado}),
            "guardado": ahora,
            "_clientes": [{"cliente": k.get("c"), "saldo_valor": k.get("saldo_valor"),
                           **{d: k.get(d) or "Sin dato" for d in DIMENSIONES if d != "edad_anio"},
                           "edad_anio": int(k["edad_anio"]) if k.get("edad_anio") is not None and 18 <= k["edad_anio"] <= 99 else None,
                           "resultado": resultado_cliente(k), "acuerdo": k.get("c") in con_acuerdo} for k in clientes],
        })
        f = filas[-1]
        for k in f["_clientes"]:
            k.update(fecha=f["fecha"], campana_id=cid, nombre=f["nombre"], tipo=f["tipo"], familia=f["familia"],
                     operacion=f["operacion"])
    return filas


ESQUEMA = [bigquery.SchemaField("fecha", "DATE"), bigquery.SchemaField("campana_id", "STRING"),
           bigquery.SchemaField("nombre", "STRING"), bigquery.SchemaField("tipo", "STRING"),
           bigquery.SchemaField("familia", "STRING"), bigquery.SchemaField("operacion", "STRING"),
           bigquery.SchemaField("operador", "STRING"),
           *[bigquery.SchemaField(k, "FLOAT64" if k in ("valor_acuerdos", "recaudo") else "INT64") for k in NUMEROS],
           bigquery.SchemaField("hablado_mediana", "INT64"), bigquery.SchemaField("hablado", "STRING"),
           bigquery.SchemaField("tipificacion", "STRING"), bigquery.SchemaField("caracteristicas", "STRING"),
           bigquery.SchemaField("guardado", "DATETIME"), bigquery.SchemaField("usuario", "STRING")]


ESQUEMA_CLIENTES = [bigquery.SchemaField(n, t) for n, t in (
    ("fecha", "DATE"), ("campana_id", "STRING"), ("nombre", "STRING"), ("tipo", "STRING"), ("familia", "STRING"),
    ("operacion", "STRING"), ("cliente", "STRING"), ("saldo_valor", "FLOAT64"), ("saldo", "STRING"), ("edad", "STRING"),
    ("edad_anio", "INT64"), ("entidad", "STRING"), ("genero", "STRING"), ("localizado", "STRING"), ("productos", "STRING"),
    ("resultado", "STRING"), ("acuerdo", "BOOL"))]


def tabla_clientes() -> str:
    from modo_prueba import es_copia_prueba
    return TABLA_CLIENTES_BASE + ("_Prueba" if es_copia_prueba() else "")


def guardar_dia(client, fecha: date, hoy: date, usuario: str = "") -> int:
    """Calcula y guarda un día (reemplaza la partición de ese día). Devuelve las campañas guardadas."""
    filas = armar_dia(client, fecha, hoy)
    df = pd.DataFrame(filas, columns=[c.name for c in ESQUEMA if c.name != "usuario"])
    df["usuario"] = usuario or "automático"
    df["fecha"] = pd.to_datetime(df["fecha"]).dt.date
    df["hablado_mediana"] = pd.to_numeric(df["hablado_mediana"], errors="coerce").astype("Int64")
    cfg = bigquery.LoadJobConfig(schema=ESQUEMA, write_disposition="WRITE_TRUNCATE",
                                 time_partitioning=bigquery.TimePartitioning(field="fecha"))
    client.load_table_from_dataframe(df, f"{tabla()}${fecha:%Y%m%d}", job_config=cfg).result()
    dc = pd.DataFrame([k for f in filas for k in f["_clientes"]], columns=[c.name for c in ESQUEMA_CLIENTES])
    dc["fecha"] = pd.to_datetime(dc["fecha"]).dt.date
    dc["edad_anio"] = pd.to_numeric(dc["edad_anio"], errors="coerce").astype("Int64")
    dc["saldo_valor"] = pd.to_numeric(dc["saldo_valor"], errors="coerce")
    dc["acuerdo"] = dc["acuerdo"].astype(bool)
    cfg_c = bigquery.LoadJobConfig(schema=ESQUEMA_CLIENTES, write_disposition="WRITE_TRUNCATE",
                                   time_partitioning=bigquery.TimePartitioning(field="fecha"),
                                   clustering_fields=["operacion", "campana_id"])
    client.load_table_from_dataframe(dc, f"{tabla_clientes()}${fecha:%Y%m%d}", job_config=cfg_c).result()
    _CACHE.clear()
    return len(df)


_CACHE = {}


def leer(client, desde: date, hasta: date) -> list:
    """Las filas guardadas del periodo, con tasas y JSON abiertos (caché 5 min)."""
    clave = (desde, hasta)
    v = _CACHE.get(clave)
    if v and time.time() - v[0] < 300:
        return v[1]
    try:
        job = client.query(f"SELECT * EXCEPT (usuario) FROM `{tabla()}` WHERE fecha BETWEEN @d AND @h",
                           job_config=bigquery.QueryJobConfig(query_parameters=[
                               bigquery.ScalarQueryParameter("d", "DATE", desde), bigquery.ScalarQueryParameter("h", "DATE", hasta)]))
        crudo = [dict(r) for r in job.result()]
    except Exception as e:
        if "Not found" in str(e):
            crudo = []
        else:
            raise
    filas = []
    for r in crudo:
        f = {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in r.items()}
        for k in ("hablado", "tipificacion", "caracteristicas"):
            f[k] = json.loads(f.get(k) or ("[]" if k == "hablado" else "{}"))
        f["caracteristicas"] = resumir_caracteristicas(f["caracteristicas"])
        filas.append(tasas(f))
    filas.sort(key=lambda f: (f["fecha"], f.get("efectivos_x1000") or 0), reverse=True)
    _CACHE[clave] = (time.time(), filas)
    return filas


# ─── Entrar en un grupo (saldo 5–10 M → qué edad, qué entidad…) y bajar sus clientes ─────────

FILTROS_CAMPANA = ("operacion", "tipo", "familia", "fecha", "campana_id")


def _where_clientes(filtros: dict, condiciones: dict):
    """WHERE y parámetros de la tabla de clientes: periodo, filtros de la lista de campañas
    (operación, tipo, estrategia, día, campaña, búsqueda) y las condiciones elegidas
    ({dimensión: valor}, p. ej. {"saldo": "5–10 M", "entidad": "BANCOLOMBIA"})."""
    w = ["fecha BETWEEN @desde AND @hasta"]
    params = [bigquery.ScalarQueryParameter("desde", "DATE", filtros["desde"]),
              bigquery.ScalarQueryParameter("hasta", "DATE", filtros["hasta"])]
    for k in FILTROS_CAMPANA:
        v = filtros.get(k)
        if v:
            col = "CAST(fecha AS STRING)" if k == "fecha" else k
            w.append(f"{col} = @f_{k}")
            params.append(bigquery.ScalarQueryParameter(f"f_{k}", "STRING", str(v)))
    if filtros.get("minimo"):
        # «Tamaño» de la lista (200+, 500+…): sin esto «¿Dónde está el contacto?» contaba también las
        # campañas chicas que la lista escondía y no cuadraba con lo filtrado (bcrodriguez 28/11/2026).
        w.append(f"CONCAT(CAST(fecha AS STRING), '|', campana_id) IN (SELECT CONCAT(CAST(fecha AS STRING), '|', campana_id) "
                 f"FROM `{tabla()}` WHERE fecha BETWEEN @desde AND @hasta AND registros >= @f_minimo)")
        params.append(bigquery.ScalarQueryParameter("f_minimo", "INT64", int(filtros["minimo"])))
    if filtros.get("buscar"):
        w.append("(STRPOS(LOWER(nombre), @f_buscar) > 0 OR STRPOS(campana_id, @f_buscar) > 0)")
        params.append(bigquery.ScalarQueryParameter("f_buscar", "STRING", str(filtros["buscar"]).lower()))
    for j, (d, v) in enumerate(sorted((condiciones or {}).items())):
        if d not in DIMENSIONES:
            raise ValueError(f"Característica inválida: {d}")
        if d == "edad_anio":
            w.append("edad_anio IS NULL" if v == "Sin dato" else f"edad_anio = @c{j}")
            if v != "Sin dato":
                params.append(bigquery.ScalarQueryParameter(f"c{j}", "INT64", int(v)))
        else:
            w.append(f"{d} = @c{j}")
            params.append(bigquery.ScalarQueryParameter(f"c{j}", "STRING", str(v)))
    return " AND ".join(w), params


def sql_segmentos_clientes(where: str) -> str:
    """Por cada dimensión y valor: clientes y lo que pasó con ellos (formato de segmentar)."""
    dims = ", ".join(f"STRUCT('{d}' AS k, {'IFNULL(CAST(edad_anio AS STRING), ' + chr(39) + 'Sin dato' + chr(39) + ')' if d == 'edad_anio' else d} AS v)"
                     for d in DIMENSIONES)
    return f"""
SELECT d.k, d.v, COUNT(*) AS clientes, COUNTIF(resultado != 'sin_llamada') AS asesor,
       COUNTIF(resultado = 'titular') AS titular, COUNTIF(resultado = 'tercero') AS tercero,
       COUNTIF(acuerdo) AS acuerdos, COUNTIF(resultado = 'no_contactado') AS no_contactado,
       COUNT(DISTINCT CONCAT(CAST(fecha AS STRING), campana_id)) AS campanas
FROM `{tabla_clientes()}`, UNNEST([{dims}]) d
WHERE {where}
GROUP BY 1, 2"""


_CACHE_DET = {}


def detalle_clientes(client, filtros: dict, condiciones: dict) -> dict:
    """Los segmentos de los clientes que cumplen las condiciones (caché 5 min)."""
    clave = json.dumps([filtros, condiciones], sort_keys=True, default=str)
    v = _CACHE_DET.get(clave)
    if v and time.time() - v[0] < 300:
        return v[1]
    where, params = _where_clientes(filtros, condiciones)
    try:
        crudo = dm._ejecutar(client, sql_segmentos_clientes(where), params)
    except Exception as e:
        if "Not found" in str(e):
            crudo = []
        else:
            raise
    resultado = {}
    for r in crudo:
        resultado.setdefault(r["k"], {})[r["v"]] = [int(r[c] or 0) for c in SEG_CAMPOS]
    out = {"segmentos": segmentos(resultado), "campanas": max([int(r["campanas"] or 0) for r in crudo] or [0])}
    _CACHE_DET[clave] = (time.time(), out)
    if len(_CACHE_DET) > 300:
        _CACHE_DET.clear()
    return out


def campanas_clientes(client, filtros: dict, condiciones: dict) -> list:
    """En qué campañas estaban los clientes del grupo y qué pasó con ellos, de la que más contactos
    con el titular sacó de ahí a la que menos."""
    where, params = _where_clientes(filtros, condiciones)
    filas = dm._ejecutar(client, f"""
SELECT CAST(fecha AS STRING) AS fecha, campana_id, ANY_VALUE(nombre) AS nombre, ANY_VALUE(tipo) AS tipo,
       ANY_VALUE(familia) AS familia, COUNT(*) AS clientes, COUNTIF(resultado != 'sin_llamada') AS asesor,
       COUNTIF(resultado = 'titular') AS titular, COUNTIF(resultado = 'tercero') AS tercero, COUNTIF(acuerdo) AS acuerdos
FROM `{tabla_clientes()}` WHERE {where}
GROUP BY 1, 2 ORDER BY titular DESC, clientes DESC LIMIT 300""", params)
    for f in filas:
        f["titular_x1000"] = round(1000.0 * f["titular"] / f["clientes"], 1) if f["clientes"] else 0
    return filas


COLUMNAS_DESCARGA = (("cliente", "Contacto__c"), ("fecha", "Día"), ("campana_id", "Id campaña"), ("nombre", "Campaña"),
                     ("operacion", "Operación"), ("familia", "Estrategia"), ("saldo_valor", "Saldo capital"),
                     ("saldo", "Tramo de saldo"), ("edad_anio", "Edad"), ("entidad", "Entidad principal"),
                     ("genero", "Género"), ("localizado", "Localizado al inicio del mes"), ("productos", "Productos"),
                     ("resultado", "Qué pasó"), ("acuerdo", "Acuerdo"))
NOMBRE_RESULTADO = {"titular": "Contacto con el titular", "tercero": "Contacto con tercero",
                    "no_contactado": "No contactado", "sin_tipificar": "Al asesor sin tipificar",
                    "sin_llamada": "No llegó al asesor"}


def clientes_descarga(client, filtros: dict, condiciones: dict, resultado: str = "") -> list:
    """Los clientes (uno por fila de campaña × día) que cumplen las condiciones, para armar una base.
    resultado: solo los que terminaron así (RESULTADOS_CLIENTE)."""
    where, params = _where_clientes(filtros, condiciones)
    if resultado:
        if resultado not in RESULTADOS_CLIENTE:
            raise ValueError("Resultado inválido.")
        where += " AND resultado = @r"
        params.append(bigquery.ScalarQueryParameter("r", "STRING", resultado))
    cols = ", ".join(c for c, _ in COLUMNAS_DESCARGA)
    filas = dm._ejecutar(client, f"SELECT {cols} FROM `{tabla_clientes()}` WHERE {where} "
                                 f"ORDER BY fecha DESC, campana_id, cliente LIMIT {MAX_DESCARGA}", params)
    for f in filas:
        f["resultado"] = NOMBRE_RESULTADO.get(f.get("resultado"), f.get("resultado"))
        f["acuerdo"] = "Sí" if f.get("acuerdo") else "No"
    return filas


# ─── Guardar un rango en segundo plano (botón de Admin) ─────────────────────────────────────

ESTADO = {"corriendo": False, "hechos": [], "faltan": [], "error": "", "inicio": None, "fin": None}
_CANDADO = threading.Lock()


def guardar_rango(client, desde: date, hasta: date, hoy: date, usuario: str) -> dict:
    """Arranca en un hilo el guardado de cada día con marcación del rango (nunca dos a la vez)."""
    if hasta < desde:
        raise ValueError("La fecha final es anterior a la inicial.")
    if (hasta - desde).days + 1 > MAX_DIAS_GUARDAR:
        raise ValueError(f"Máximo {MAX_DIAS_GUARDAR} días por vez.")
    if hasta > hoy:
        raise ValueError("No se puede guardar un día futuro.")
    import horario_contacto as hc
    dias = [desde + timedelta(days=k) for k in range((hasta - desde).days + 1)]
    dias = [d for d in dias if d.weekday() != 6 and not hc.es_festivo(d)]
    with _CANDADO:
        if ESTADO["corriendo"]:
            raise RuntimeError("Ya se están guardando días; espera a que termine.")
        ESTADO.update(corriendo=True, hechos=[], faltan=[d.isoformat() for d in dias], error="",
                      inicio=datetime.now(pytz.timezone(TZ)).strftime("%H:%M"), fin=None)

    def correr():
        try:
            for d in dias:
                n = guardar_dia(client, d, hoy, usuario)
                ESTADO["hechos"].append({"fecha": d.isoformat(), "campanas": n})
                ESTADO["faltan"].remove(d.isoformat())
        except Exception as e:
            ESTADO["error"] = str(e)[:300]
        finally:
            ESTADO.update(corriendo=False, fin=datetime.now(pytz.timezone(TZ)).strftime("%H:%M"))
    threading.Thread(target=correr, daemon=True, name="campanas_destacadas").start()
    return dict(ESTADO)


def _cli():
    import argparse
    ap = argparse.ArgumentParser(description="Guarda días en Temporal.Omnic_Campanas_Destacadas")
    ap.add_argument("--desde", required=True)
    ap.add_argument("--hasta")
    ap.add_argument("--usuario", default="cli")
    a = ap.parse_args()
    from conexion_bigquery import get_bigquery_client
    import horario_contacto as hc
    client = get_bigquery_client()
    hoy = datetime.now(pytz.timezone(TZ)).date()
    d = datetime.strptime(a.desde, "%Y-%m-%d").date()
    h = datetime.strptime(a.hasta, "%Y-%m-%d").date() if a.hasta else d
    while d <= h:
        if d.weekday() != 6 and not hc.es_festivo(d):
            t = time.time()
            print(f"{d}: {guardar_dia(client, d, hoy, a.usuario)} campañas ({time.time() - t:.0f} s)", flush=True)
        d += timedelta(days=1)


if __name__ == "__main__":
    _cli()
