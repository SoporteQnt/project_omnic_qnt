"""
agentes.py — Análisis por agente casi en tiempo real (Performance → Agentes).

Fuentes (solo lectura de BigQuery):
  - SalesForce.User_RBK__c: agentes. Guarda historia (varias filas por Id): se
    toma la última por LastModifiedDate. backup_maestras.User_RBK__c es una
    copia de 2021 y no se usa.
  - SalesForce.Gestion_Oportunidad__c: gestiones y contactos por User_RBK__c
    (llegan con ~10 min de atraso).
  - SalesForce.Campanas_Marcador: llamadas que el marcador (EstaQ) pasó a un
    agente (user_RBK), con Tiempo_Hablado en segundos y quién colgó. Solo trae
    agente en Predictivo y Cola; los agentes de marcación manual no tienen
    tiempo hablado. Tarda ~30 min en aparecer.
  - Campanas.Campanas_intradia: operación del cliente (Operado_Por__c), ventas
    (acuerdos: Fecha_Acuerdo_de_Pago__c_1 en el periodo, agente =
    Agente_Call__c_1) y recaudo. Los pagos llegan hasta el día anterior. En un
    mes cerrado (periodo AAAA-MM) se lee su foto de cierre
    Tablas_Mensuales.Campanas_intradia_AAAA_MM.
  - EstaQ "Hora de Conexion y Desconexion" (estaq_agentes.py, días guardados en
    cache/estaq_agentes; aquí no se entra a EstaQ): turno, pausas, hablado,
    chats, tiempo muerto y % de ocupación por usuario EstaQ, cruzado con
    User_RBK__c por nombre (Name, Nombres__c + Apellidos__c y Agente de
    Campanas_Marcador). Hoy solo está descargado septiembre de 2026.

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

PERIODOS = {"hoy": "Hoy", "ayer": "Ayer", "mes": "Mes en curso"}

# Usuarios que no son personas (nombre normalizado): no se evalúan ni se
# comparan, pero su recaudo y sus contactos se muestran aparte.
USUARIOS_AUTOMATICOS = ("PORTAL CLIENTES",)

# Para comparar un indicador contra el mejor, el agente necesita este volumen
# en el periodo: ventas por contacto pide contactos; contactos por hora, horas
# activas. Con pocos contactos 0 ventas es ruido, no mal desempeño.
MINIMOS = {
    "ventas_contacto": ("contactos", {"hoy": 20, "ayer": 20, "mes": 60}),
    "contactos_hora": ("horas", {"hoy": 1, "ayer": 3, "mes": 15}),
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
MIN_TURNO_HORAS = {"hoy": 1, "ayer": 3, "mes": 20}

DIAS_GESTION_RECAUDO = 180
CACHE_SEGUNDOS = 300
CACHE_USUARIOS_SEGUNDOS = 6 * 3600

_cache = {}
_candado = threading.Lock()


# ---------------------------------------------------------------- utilidades

MESES = ("Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto", "Septiembre",
         "Octubre", "Noviembre", "Diciembre")


def es_mes_cerrado(periodo: str) -> bool:
    return bool(re.fullmatch(r"\d{4}-\d{2}", periodo or ""))


def _clase(periodo: str) -> str:
    """hoy / ayer / mes; un mes cerrado se trata como "mes"."""
    return "mes" if es_mes_cerrado(periodo) else periodo


def periodos(hoy: date) -> list:
    """[(clave, texto)]: Hoy, Ayer, Mes en curso y los meses cerrados que
    tienen días de EstaQ guardados."""
    meses = set()
    if os.path.isdir(ea.CARPETA):
        for n in os.listdir(ea.CARPETA):
            m = re.fullmatch(r"(\d{4}-\d{2})-\d{2}\.json", n)
            if m and m.group(1) < hoy.strftime("%Y-%m"):
                meses.add(m.group(1))
    return list(PERIODOS.items()) + [(m, f"{MESES[int(m[5:]) - 1]} {m[:4]}") for m in sorted(meses, reverse=True)]


def periodo_valido(periodo: str, hoy: date) -> str:
    return periodo if periodo in dict(periodos(hoy)) else "hoy"


def rango(periodo: str, hoy: date) -> tuple:
    """(desde, hasta_excl) del periodo."""
    if es_mes_cerrado(periodo):
        a, m = int(periodo[:4]), int(periodo[5:7])
        return date(a, m, 1), date(a + m // 12, m % 12 + 1, 1)
    if periodo == "ayer":
        return hoy - timedelta(days=1), hoy
    if periodo == "mes":
        return hoy.replace(day=1), hoy + timedelta(days=1)
    return hoy, hoy + timedelta(days=1)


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

def tabla_intradia(periodo: str) -> str:
    """Intradía de hoy o, en un mes cerrado, su foto de cierre."""
    if es_mes_cerrado(periodo):
        return f"{P}.Tablas_Mensuales.Campanas_intradia_{periodo.replace('-', '_')}"
    return f"{P}.Campanas.Campanas_intradia"


def sql_usuarios() -> str:
    return f"""
SELECT Id, Name, Satelite__c, EstaActivo__c, CONCAT(IFNULL(Nombres__c, ''), ' ', IFNULL(Apellidos__c, '')) AS nombres
FROM `{P}.SalesForce.User_RBK__c`
WHERE Id IS NOT NULL
QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC) = 1"""


def sql_nombres_marcador(desde: date, hasta_excl: date) -> str:
    """Nombre completo con que el marcador muestra a cada agente (para el cruce con EstaQ)."""
    return f"""
SELECT DISTINCT user_RBK AS id, Agente AS nombre
FROM `{P}.SalesForce.Campanas_Marcador`
WHERE Fecha >= DATE '{desde.isoformat()}' AND Fecha < DATE '{hasta_excl.isoformat()}'
  AND IFNULL(user_RBK, '') != '' AND IFNULL(Agente, '') != ''"""


def _sql_eventos(desde: date, hasta_excl: date, intradia: str) -> str:
    """Gestiones y llamadas del marcador del periodo, una fila por evento."""
    d, h = desde.isoformat(), hasta_excl.isoformat()
    return f"""
eventos AS (
  SELECT 'g' AS f, g.User_RBK__c AS id, g.Contacto__c, DATE(g.Fecha_Gestion__c, '{TZ}') AS dia,
         DATETIME(g.Fecha_Gestion__c, '{TZ}') AS t, {ct.sql_contactado('g.Estado_Contacto__c')} AS contactado,
         CAST(NULL AS INT64) AS seg, CAST(NULL AS STRING) AS cuelgue
  FROM `{P}.SalesForce.Gestion_Oportunidad__c` g
  WHERE g.Fecha_Gestion__c >= TIMESTAMP('{d}', '{TZ}') AND g.Fecha_Gestion__c < TIMESTAMP('{h}', '{TZ}')
    AND g.Fecha_Gestion__c <= CURRENT_TIMESTAMP()
    AND g.User_RBK__c IS NOT NULL
  UNION ALL
  SELECT 'm', m.user_RBK, m.Info1, m.Fecha,
         SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', m.Fecha_Llamada), FALSE,
         SAFE_CAST(m.Tiempo_Hablado AS INT64), m.Cuelgue
  FROM `{P}.SalesForce.Campanas_Marcador` m
  WHERE m.Fecha >= DATE '{d}' AND m.Fecha < DATE '{h}' AND IFNULL(m.user_RBK, '') != ''
),
clientes AS (
  SELECT Contacto__c, ANY_VALUE(Operado_Por__c) AS Operado_Por__c
  FROM `{intradia}` WHERE Contacto__c IS NOT NULL GROUP BY 1
)"""


def sql_metricas(periodo: str, desde: date, hasta_excl: date) -> str:
    """Una fila por agente (Id) × operación del cliente con todas las cifras."""
    d, h = desde.isoformat(), hasta_excl.isoformat()
    intradia = tabla_intradia(periodo)
    if _clase(periodo) == "mes":
        pago = "Recaudo_Mes_Actual"
        filtro_pago = (f"IFNULL(Recaudo_Mes_Actual, 0) > 0 AND SUBSTR(Fecha_Ultimo_Pago, 1, 10) >= '{d}'")
    else:
        pago = "Valor_ultimo_pago"
        filtro_pago = (f"IFNULL(Valor_ultimo_pago, 0) > 0 AND SUBSTR(Fecha_Ultimo_Pago, 1, 10) >= '{d}' "
                       f"AND SUBSTR(Fecha_Ultimo_Pago, 1, 10) < '{h}'")
    return f"""
WITH {_sql_eventos(desde, hasta_excl, intradia)},
ventas AS (
  SELECT Agente_Call__c_1 AS id, Contacto__c, MAX(IFNULL(Vr_Total_Acuerdo__c_1, 0)) AS vr
  FROM `{intradia}`
  WHERE Agente_Call__c_1 IS NOT NULL
    AND SUBSTR(Fecha_Acuerdo_de_Pago__c_1, 1, 10) >= '{d}' AND SUBSTR(Fecha_Acuerdo_de_Pago__c_1, 1, 10) < '{h}'
  GROUP BY 1, 2
),
pagos AS (
  SELECT Contacto__c, MAX({pago}) AS valor, MAX(SAFE.PARSE_DATE('%Y-%m-%d', SUBSTR(Fecha_Ultimo_Pago, 1, 10))) AS fp
  FROM `{intradia}`
  WHERE {filtro_pago}
  GROUP BY 1
),
-- Recaudo: al agente de la última gestión del cliente hasta el día del pago.
recaudo AS (
  SELECT p.Contacto__c, ANY_VALUE(p.valor) AS valor,
         ARRAY_AGG(g.User_RBK__c IGNORE NULLS ORDER BY g.Fecha_Gestion__c DESC LIMIT 1)[SAFE_OFFSET(0)] AS id
  FROM pagos p
  LEFT JOIN `{P}.SalesForce.Gestion_Oportunidad__c` g
    ON g.Contacto__c = p.Contacto__c AND g.User_RBK__c IS NOT NULL
   AND g.Fecha_Gestion__c < TIMESTAMP(DATE_ADD(p.fp, INTERVAL 1 DAY), '{TZ}')
   AND g.Fecha_Gestion__c >= TIMESTAMP(DATE_SUB(p.fp, INTERVAL {DIAS_GESTION_RECAUDO} DAY), '{TZ}')
  GROUP BY 1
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


def sql_jornadas(desde: date, hasta_excl: date, intradia: str) -> str:
    """Primera y última actividad de cada agente por día y fuente (g = gestión,
    m = marcador)."""
    return f"""
WITH {_sql_eventos(desde, hasta_excl, intradia)}
SELECT id, CAST(dia AS STRING) AS dia, f, CAST(MIN(t) AS STRING) AS ini, CAST(MAX(t) AS STRING) AS fin
FROM eventos WHERE t IS NOT NULL
GROUP BY 1, 2, 3"""


def sql_horas(desde: date, hasta_excl: date, intradia: str) -> str:
    """Por operación y hora del día: contactos, atendidas y agentes con actividad."""
    return f"""
WITH {_sql_eventos(desde, hasta_excl, intradia)}
SELECT {ct.sql_grupo('c.Operado_Por__c')} AS g, EXTRACT(HOUR FROM e.t) AS h,
       COUNT(DISTINCT IF(e.f = 'g' AND e.contactado, CONCAT(e.Contacto__c, '|', e.id, '|', CAST(e.dia AS STRING)), NULL)) AS contactos,
       COUNTIF(e.f = 'm') AS atendidas, COUNT(DISTINCT e.id) AS agentes
FROM eventos e
LEFT JOIN clientes c ON c.Contacto__c = e.Contacto__c
WHERE e.t IS NOT NULL AND {ct.sql_permitido('c.Operado_Por__c')}
GROUP BY 1, 2"""


# ------------------------------------------------------------------- lectura

def _filas(client, sql: str) -> list:
    return [dict(r.items()) for r in client.query(sql).result()]


def _guardado(clave, ttl, calcular, refrescar=False):
    with _candado:
        hit = _cache.get(clave)
        if hit and not refrescar and time.time() - hit[0] < ttl:
            return hit[1]
    valor = calcular()
    with _candado:
        _cache[clave] = (time.time(), valor)
    return valor


def usuarios(client, refrescar=False) -> dict:
    """Id → {nombre, satelite, activo, nombres (Nombres__c + Apellidos__c)}."""
    def calcular():
        return {r["Id"]: {"nombre": " ".join(str(r["Name"] or r["Id"]).split()),
                          "satelite": r["Satelite__c"] or "", "activo": bool(r["EstaActivo__c"]),
                          "nombres": " ".join(str(r["nombres"] or "").split())}
                for r in _filas(client, sql_usuarios())}
    return _guardado("usuarios", CACHE_USUARIOS_SEGUNDOS, calcular, refrescar)


def leer(client, periodo: str, hoy: date, refrescar=False) -> dict:
    """Las consultas del periodo (en paralelo), los usuarios y los días de
    EstaQ guardados (estos se leen del disco en cada llamada: no van a BigQuery)."""
    desde, hasta = rango(periodo, hoy)
    intradia = tabla_intradia(periodo)
    # Un mes cerrado no cambia: se guarda 6 h.
    ttl = CACHE_USUARIOS_SEGUNDOS if es_mes_cerrado(periodo) else CACHE_SEGUNDOS

    def calcular():
        with ThreadPoolExecutor(max_workers=5) as ex:
            fu = ex.submit(usuarios, client, refrescar)
            fm = ex.submit(_filas, client, sql_metricas(periodo, desde, hasta))
            fj = ex.submit(_filas, client, sql_jornadas(desde, hasta, intradia))
            fh = ex.submit(_filas, client, sql_horas(desde, hasta, intradia))
            fn = ex.submit(_filas, client, sql_nombres_marcador(desde, hasta))
            return {"usuarios": fu.result(), "metricas": fm.result(), "jornadas": fj.result(), "horas": fh.result(),
                    "nombres_marcador": fn.result()}
    d = dict(_guardado(("periodo", periodo, hoy.isoformat()), ttl, calcular, refrescar))
    d["estaq"] = ea.dias_guardados(desde, hasta)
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


def _hms(seg) -> str:
    seg = int(seg or 0)
    return f"{seg // 3600} h {seg % 3600 // 60:02d} min"


def _pct(v, d=0) -> str:
    return f"{v * 100:.{d}f}%".replace(".", ",") if v is not None else "–"


def hallazgos(lista: list, resumen: list, kpi_estaq, sin_cruce: list, periodo: str) -> dict:
    """Lo mejor del periodo y qué mejorar, con las cifras de la página (nada
    estimado salvo lo que se dice como cálculo)."""
    clase = _clase(periodo)
    personas = [a for a in lista if not a["automatico"]]
    min_turno = MIN_TURNO_HORAS[clase] * 3600
    con_t = [a for a in personas if a["estaq"] and a["estaq"]["turno_seg"] >= min_turno]
    mejor, mejorar = [], []

    def top(xs, clave_):
        xs = [a for a in xs if clave_(a) is not None]
        return max(xs, key=clave_) if xs else None

    a = top([a for a in personas if a["ventas"]], lambda a: (a["ventas"], a["vr"]))
    if a:
        mejor.append({"titulo": f"Más ventas: {a['nombre']}", "agente": a["nombre"],
                      "detalle": f"{a['ventas']} acuerdos por ${a['vr']:,.0f} ({a['grupo']}).".replace(",", ".")})
    a = top([a for a in personas if a["elegible"]["ventas_contacto"]], lambda a: a["ventas_contacto"])
    if a:
        mejor.append({"titulo": f"Mejor cierre: {a['nombre']}", "agente": a["nombre"],
                      "detalle": f"{a['ventas_contacto'] * 100:.1f} ventas por cada 100 clientes contactados "
                                 f"({a['ventas']} de {a['contactos']}, {a['grupo']}).".replace(".", ",", 1),
                      "que_hacer": "Usar sus llamadas como ejemplo de cierre para el resto del equipo."})
    a = top(con_t, lambda a: a["contactos_hora_conectada"])
    if a:
        mejor.append({"titulo": f"Más productivo por hora: {a['nombre']}", "agente": a["nombre"],
                      "detalle": f"{a['contactos_hora_conectada']:.1f} contactos por hora conectada "
                                 f"({a['contactos']} contactos en {_hms(a['estaq']['conectado_seg'])} de turno sin pausas)."
                                 .replace(".", ",", 1)})
    a = top(con_t, lambda a: a["estaq"]["ocupacion"])
    if a:
        e = a["estaq"]
        mejor.append({"titulo": f"Mayor ocupación: {a['nombre']}", "agente": a["nombre"],
                      "detalle": f"{_pct(e['ocupacion'])} del turno hablando o en chat "
                                 f"({_hms(e['hablado_seg'] + e['chat_seg'])} de {_hms(e['turno_seg'])})."})
    a = top([a for a in personas if a["recaudo"]], lambda a: a["recaudo"])
    if a:
        mejor.append({"titulo": f"Más recaudo: {a['nombre']}", "agente": a["nombre"],
                      "detalle": f"${a['recaudo']:,.0f} de {a['pagos']} clientes que pagaron.".replace(",", ".")})
    ops = [o for o in resumen if o.get("estaq") and o["estaq"]["turno_seg"] >= min_turno]
    o = top(ops, lambda o: o["estaq"]["ocupacion"])
    if o and len(ops) > 1:
        mejor.append({"titulo": f"Operación con más ocupación: {o['grupo']}",
                      "detalle": f"{_pct(o['estaq']['ocupacion'])} del turno de sus agentes hablando o en chat."})

    if kpi_estaq and kpi_estaq.get("duracion_turno_seg"):
        k = kpi_estaq
        # Horas que se ganarían si cada agente bajo la mediana de ocupación de su
        # operación llegara a esa mediana (cálculo sobre sus propios turnos).
        ganancia = 0
        for g in {a["grupo"] for a in con_t}:
            xs = sorted(a["estaq"]["ocupacion"] for a in con_t if a["grupo"] == g)
            med = xs[len(xs) // 2] if len(xs) % 2 else (xs[len(xs) // 2 - 1] + xs[len(xs) // 2]) / 2
            ganancia += sum((med - a["estaq"]["ocupacion"]) * a["estaq"]["turno_seg"]
                            for a in con_t if a["grupo"] == g and a["estaq"]["ocupacion"] < med)
        mejorar.append({
            "titulo": f"Tiempo muerto del equipo: {_hms(k['tiempo_muerto_seg'])} ({_pct(k['pct_muerto'])} del turno)",
            "detalle": f"Conectados sin hablar, sin chatear y sin pausa. Si los agentes por debajo de la ocupación "
                       f"mediana de su operación llegaran a esa mediana serían {_hms(ganancia)} más hablando "
                       f"(cálculo con sus propios turnos).",
            "que_hacer": "Empezar por los agentes de la lista de ocupación baja: más campaña o cola asignada."})
    bajos = sorted([a for a in con_t if a["estaq"]["ocupacion"] < ea.OCUPACION_BAJA],
                   key=lambda a: a["estaq"]["ocupacion"])
    if bajos:
        mejorar.append({"titulo": f"{len(bajos)} agentes hablan o chatean menos del {_pct(ea.OCUPACION_BAJA)} del turno",
                        "detalle": "Los más bajos: " + ", ".join(f"{a['nombre']} ({_pct(a['estaq']['ocupacion'])})"
                                                                 for a in bajos[:5]) + ".",
                        "que_hacer": "Revisar si les llegan llamadas (campaña o cola) o si esperan sin marcar."})
    pausas = sorted([a for a in con_t if (a["estaq"]["pct_pausas"] or 0) > ea.PAUSAS_ALTAS],
                    key=lambda a: -a["estaq"]["pct_pausas"])
    if pausas:
        mejorar.append({"titulo": f"{len(pausas)} agentes pasan más del {_pct(ea.PAUSAS_ALTAS)} del turno en pausa",
                        "detalle": "Los más altos: " + ", ".join(f"{a['nombre']} ({_pct(a['estaq']['pct_pausas'])})"
                                                                 for a in pausas[:5]) + ".",
                        "que_hacer": "Revisar los tipos de pausa en EstaQ › Informe de Pausas."})
    minimo = MINIMOS["ventas_contacto"][1][clase]
    sin_venta = sorted([a for a in personas if a["contactos"] >= minimo and not a["ventas"]], key=lambda a: -a["contactos"])
    if sin_venta:
        mejorar.append({"titulo": f"{len(sin_venta)} agentes con {minimo} o más contactos y ninguna venta",
                        "detalle": "Los de más contactos: " + ", ".join(f"{a['nombre']} ({a['contactos']})"
                                                                        for a in sin_venta[:5]) + ".",
                        "que_hacer": "Escuchar sus llamadas contactadas junto con las del mejor cierre de su operación."})
    if sin_cruce:
        horas = sum(x["turno_seg"] for x in sin_cruce)
        mejorar.append({"titulo": f"{len(sin_cruce)} usuarios de EstaQ sin cruzar con SalesForce",
                        "detalle": f"Suman {_hms(horas)} de turno que no se pueden unir a sus gestiones, ventas y recaudo "
                                   f"(ver la tabla \"En EstaQ sin cruzar\").",
                        "que_hacer": "Corregir el nombre del usuario en SalesForce o agregarlo en CRUCES_MANUALES."})
    return {"mejor": mejor, "mejorar": mejorar}


def analizar(datos: dict, periodo: str, ahora: datetime) -> dict:
    """Agentes con sus indicadores, comparación con el mejor de su operación,
    resumen por operación, alertas y curva por hora. No usa BigQuery."""
    usu = datos["usuarios"]
    minimos = {ind: (campo, por[_clase(periodo)]) for ind, (campo, por) in MINIMOS.items()}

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

    # 1b. Tiempos de EstaQ, cruzados por nombre con User_RBK__c. Lo que no cruza
    # (o cruza con alguien sin gestiones ni llamadas) va aparte.
    estaq_ag = ea.por_agente(datos.get("estaq") or {})
    nombres = {}
    for i, u in usu.items():
        nombres.setdefault(i, []).extend([u["nombre"], u.get("nombres", "")])
    for r in datos.get("nombres_marcador") or []:
        nombres.setdefault(r["id"], []).append(r["nombre"])
    con_actividad = {r["id"] for r in datos["metricas"] if r["id"]} | {j["id"] for j in datos["jornadas"] if j["id"]}
    cruce = ea.cruzar(estaq_ag, nombres, con_actividad)
    filas_estaq = ea.filas_por_agente(datos.get("estaq") or {})
    por_clave = {a["clave"]: a for a in lista}
    sin_cruce = []
    for ue, t in sorted(estaq_ag.items()):
        id_ = cruce[ue]["id"]
        a = por_clave.get(clave(id_)) if id_ else None
        if a is None:
            sin_cruce.append({"usuario": ue, "nombre_sf": usu.get(id_, {}).get("nombre", "") if id_ else "",
                              "motivo": cruce[ue]["motivo"] if not id_ else
                              "en SalesForce no tiene gestiones ni llamadas que cuenten en el periodo "
                              "(o solo de operadores excluidos)",
                              **estaq_salida({**t, "usuarios": [ue]}), "dias_estaq": filas_estaq.get(ue, [])})
            continue
        e = a.setdefault("_estaq", {"usuarios": [], **{k: 0 for k in _SUMAS_ESTAQ}, "dias": 0})
        e["usuarios"].append(ue)
        for k in _SUMAS_ESTAQ:
            e[k] += t[k]
        e["dias"] = max(e["dias"], t["dias"])
    for a in lista:
        a["estaq"] = estaq_salida(a.pop("_estaq")) if "_estaq" in a else None
        if a["estaq"]:
            a["estaq"]["dias_estaq"] = sorted((x for u in a["estaq"]["usuarios"] for x in filas_estaq.get(u, [])),
                                              key=lambda x: (x["fecha"], x["agente"]))
        conectado_h = a["estaq"]["conectado_seg"] / 3600 if a["estaq"] else 0
        a["contactos_hora_conectada"] = a["contactos"] / conectado_h if conectado_h >= MIN_HORAS else None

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
    min_turno = MIN_TURNO_HORAS[_clase(periodo)] * 3600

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
            qh = (f"Ver en qué se va el turno: {_pct(e['pct_muerto'])} sin actividad y {_pct(e['pct_pausas'])} en pausa."
                  if e and e["turno_seg"] else "Revisar pausas y tiempos entre llamadas.")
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
    def nueva(g):
        return {"grupo": g, "agentes": 0, "trabajaron": 0, "activos_ahora": 0, **_vacio(), "horas": 0.0,
                "_estaq": {"usuarios": [], **{k: 0 for k in _SUMAS_ESTAQ}, "dias": 0}}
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
        for o in (ops.setdefault(a["grupo"], nueva(a["grupo"])), total):
            o["agentes"] += 1
            o["activos_ahora"] += 1 if a["activo_ahora"] else 0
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

    # 5. Curva por hora (hoy/ayer) por operación.
    horas = {}
    for r in datos["horas"]:
        horas.setdefault(r["g"], {})[int(r["h"])] = {"contactos": r["contactos"], "atendidas": r["atendidas"],
                                                     "agentes": r["agentes"]}

    salida = []
    for a in sorted(lista, key=lambda a: (a["automatico"], a["grupo"], -(a["indice"] or -1), -a["contactos"])):
        salida.append({
            "nombre": a["nombre"], "ids": sorted(a["ids"]), "satelite": a["satelite"], "grupo": a["grupo"],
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
    return {
        "periodo": periodo, "agentes": salida, "operaciones": resumen, "total": total,
        "estaq": {"kpi": kpi_estaq, "sin_cruce": sin_cruce, "dias": sorted(datos.get("estaq") or {}),
                  "dias_con_datos": sorted(f for f, d in (datos.get("estaq") or {}).items() if d["filas"]),
                  "min_turno_horas": MIN_TURNO_HORAS[_clase(periodo)],
                  "umbrales": {"ocupacion_baja": ea.OCUPACION_BAJA, "muerto_alto": ea.MUERTO_ALTO,
                               "pausas_altas": ea.PAUSAS_ALTAS}},
        "hallazgos": hallazgos(lista, resumen, kpi_estaq, sin_cruce, periodo),
        "automaticos": automaticos,
        "frescura": {{"g": "gestiones", "m": "marcador"}[f]: t.strftime("%Y-%m-%d %H:%M") for f, t in fresca.items()}, "sin_asignar": sin_asignar, "medianas_registro": medianas, "alertas": alertas, "horas": horas,
        "reglas": {"minimos": {ind: {"campo": c, "valor": v} for ind, (c, v) in minimos.items()}, "nivel_bueno": NIVEL_BUENO,
                   "nivel_critico": NIVEL_CRITICO, "seg_corta": SEG_LLAMADA_CORTA, "fraccion_cortas": FRACCION_CORTAS,
                   "fraccion_gestiones": FRACCION_GESTIONES,
                   "minutos_inactivo": MINUTOS_INACTIVO},
    }


def datos(client, periodo: str, ahora: datetime, refrescar=False) -> dict:
    periodo = periodo_valido(periodo, ahora.date())
    d = analizar(leer(client, periodo, ahora.date(), refrescar), periodo, ahora)
    d["periodos"] = periodos(ahora.date())
    d["rango"] = [x.isoformat() for x in rango(periodo, ahora.date())]
    return d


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
            "Duracion_Turno": hms("turno_seg"), "Duracion_Pausas": hms("pausas_seg"),
            "Tiempo_Total_Hablado": hms("hablado_seg"), "Tiempo_en_Chats": hms("chat_seg"),
            "Tiempo_Muerto": hms("muerto_seg"), "Ocupacion_%": pct(e.get("ocupacion")),
            "Pausas_%_Turno": pct(e.get("pct_pausas")), "Muerto_%_Turno": pct(e.get("pct_muerto")),
            "Llamadas_Salida_EstaQ": e.get("llamadas_salida"), "Ans_EstaQ": e.get("ans"),
            "Llamadas_Cola_EstaQ": e.get("llamadas_cola"), "Chats_EstaQ": e.get("chats"),
        }

    agentes = [{
        "Agente": a["nombre"], "Empresa (Satelite__c)": a["satelite"], "Operacion_Principal": a["grupo"],
        "Automatico": "SI" if a["automatico"] else "", "Gestiones": a["gestiones"], "Contactos": a["contactos"],
        "Llamadas_Atendidas_Marcador": a["atendidas"], "Minutos_Hablados": num(a["min_hablados"], 1),
        "Horas_Activas": a["horas"], "Ventas": a["ventas"], "Valor_Acuerdos": a["vr"], "Recaudo": a["recaudo"],
        "Clientes_Pagaron": a["pagos"], "Ventas_por_Contacto_%": pct(a["ventas_contacto"]),
        "Contactos_por_Hora": num(a["contactos_hora"]), "Min_Hablados_por_Hora": num(a["min_hora"], 1),
        "Contacto_por_Llamada_%": pct(a["registro"]), "Llamadas_Cortas_Colgadas_%": pct(a["pct_cortas"]),
        "Vs_Mejor_Ventas_Contacto_%": pct(a["vs_mejor"]["ventas_contacto"]),
        "Vs_Mejor_Contactos_Hora_%": pct(a["vs_mejor"]["contactos_hora"]),
        "Indice_vs_Mejor_%": pct(a["indice"]), "Ultima_Actividad": a["ultima"], "Ids_User_RBK": ", ".join(a["ids"]),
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
    e = d.get("estaq") or {}
    if e.get("dias"):
        hojas["EstaQ por dia"] = [{"Agente_SalesForce": a["nombre"], **dict(zip(ea.TITULOS, (f[c] for c in ea.COLUMNAS)))}
                                  for a in d["agentes"] if a.get("estaq") for f in a["estaq"]["dias_estaq"]] + \
                                 [{"Agente_SalesForce": "(sin cruzar)", **dict(zip(ea.TITULOS, (f[c] for c in ea.COLUMNAS)))}
                                  for x in e["sin_cruce"] for f in x["dias_estaq"]]
        hojas["EstaQ sin cruzar"] = [{"Usuario_EstaQ": x["usuario"], "Motivo": x["motivo"],
                                      "Nombre_SalesForce": x["nombre_sf"], **tiempos(x)} for x in e["sin_cruce"]]
    return hojas
