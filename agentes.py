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
    Agente_Call__c_1) y recaudo. Los pagos llegan hasta el día anterior.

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

import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

import contacto as ct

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

DIAS_GESTION_RECAUDO = 180
CACHE_SEGUNDOS = 300
CACHE_USUARIOS_SEGUNDOS = 6 * 3600

_cache = {}
_candado = threading.Lock()


# ---------------------------------------------------------------- utilidades

def rango(periodo: str, hoy: date) -> tuple:
    """(desde, hasta_excl) del periodo."""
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

def sql_usuarios() -> str:
    return f"""
SELECT Id, Name, Satelite__c, EstaActivo__c
FROM `{P}.SalesForce.User_RBK__c`
WHERE Id IS NOT NULL
QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC) = 1"""


def _sql_eventos(desde: date, hasta_excl: date) -> str:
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
  FROM `{P}.Campanas.Campanas_intradia` WHERE Contacto__c IS NOT NULL GROUP BY 1
)"""


def sql_metricas(periodo: str, desde: date, hasta_excl: date) -> str:
    """Una fila por agente (Id) × operación del cliente con todas las cifras."""
    d, h = desde.isoformat(), hasta_excl.isoformat()
    if periodo == "mes":
        pago = "Recaudo_Mes_Actual"
        filtro_pago = (f"IFNULL(Recaudo_Mes_Actual, 0) > 0 AND SUBSTR(Fecha_Ultimo_Pago, 1, 10) >= '{d}'")
    else:
        pago = "Valor_ultimo_pago"
        filtro_pago = (f"IFNULL(Valor_ultimo_pago, 0) > 0 AND SUBSTR(Fecha_Ultimo_Pago, 1, 10) >= '{d}' "
                       f"AND SUBSTR(Fecha_Ultimo_Pago, 1, 10) < '{h}'")
    return f"""
WITH {_sql_eventos(desde, hasta_excl)},
ventas AS (
  SELECT Agente_Call__c_1 AS id, Contacto__c, MAX(IFNULL(Vr_Total_Acuerdo__c_1, 0)) AS vr
  FROM `{P}.Campanas.Campanas_intradia`
  WHERE Agente_Call__c_1 IS NOT NULL
    AND SUBSTR(Fecha_Acuerdo_de_Pago__c_1, 1, 10) >= '{d}' AND SUBSTR(Fecha_Acuerdo_de_Pago__c_1, 1, 10) < '{h}'
  GROUP BY 1, 2
),
pagos AS (
  SELECT Contacto__c, MAX({pago}) AS valor, MAX(SAFE.PARSE_DATE('%Y-%m-%d', SUBSTR(Fecha_Ultimo_Pago, 1, 10))) AS fp
  FROM `{P}.Campanas.Campanas_intradia`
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


def sql_jornadas(desde: date, hasta_excl: date) -> str:
    """Primera y última actividad de cada agente por día y fuente (g = gestión,
    m = marcador)."""
    return f"""
WITH {_sql_eventos(desde, hasta_excl)}
SELECT id, CAST(dia AS STRING) AS dia, f, CAST(MIN(t) AS STRING) AS ini, CAST(MAX(t) AS STRING) AS fin
FROM eventos WHERE t IS NOT NULL
GROUP BY 1, 2, 3"""


def sql_horas(desde: date, hasta_excl: date) -> str:
    """Por operación y hora del día: contactos, atendidas y agentes con actividad."""
    return f"""
WITH {_sql_eventos(desde, hasta_excl)}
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
    """Id → {nombre, satelite, activo}."""
    def calcular():
        return {r["Id"]: {"nombre": " ".join(str(r["Name"] or r["Id"]).split()),
                          "satelite": r["Satelite__c"] or "", "activo": bool(r["EstaActivo__c"])}
                for r in _filas(client, sql_usuarios())}
    return _guardado("usuarios", CACHE_USUARIOS_SEGUNDOS, calcular, refrescar)


def leer(client, periodo: str, hoy: date, refrescar=False) -> dict:
    """Las tres consultas del periodo (en paralelo) y los usuarios."""
    desde, hasta = rango(periodo, hoy)

    def calcular():
        with ThreadPoolExecutor(max_workers=4) as ex:
            fu = ex.submit(usuarios, client, refrescar)
            fm = ex.submit(_filas, client, sql_metricas(periodo, desde, hasta))
            fj = ex.submit(_filas, client, sql_jornadas(desde, hasta))
            fh = ex.submit(_filas, client, sql_horas(desde, hasta))
            return {"usuarios": fu.result(), "metricas": fm.result(), "jornadas": fj.result(), "horas": fh.result()}
    return _guardado(("periodo", periodo, hoy.isoformat()), CACHE_SEGUNDOS, calcular, refrescar)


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


def analizar(datos: dict, periodo: str, ahora: datetime) -> dict:
    """Agentes con sus indicadores, comparación con el mejor de su operación,
    resumen por operación, alertas y curva por hora. No usa BigQuery."""
    usu = datos["usuarios"]
    minimos = {ind: (campo, por.get(periodo, por["hoy"])) for ind, (campo, por) in MINIMOS.items()}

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

    def alerta(a, nivel, titulo, detalle):
        alertas.append({"nivel": nivel, "titulo": titulo, "detalle": detalle, "seccion": a["grupo"],
                        "agente": a["nombre"]})

    for a in lista:
        if a["automatico"]:
            continue
        m = mejores.get(a["grupo"], {})
        for ind, txt, fmt in (("ventas_contacto", "ventas por contacto", lambda v: f"{v * 100:.1f}%"),
                              ("contactos_hora", "contactos por hora", lambda v: f"{v:.1f}")):
            f = a["vs_mejor"][ind]
            if f is not None and f < NIVEL_CRITICO:
                alerta(a, "crit", f"{a['nombre']}: {txt} en {f * 100:.0f}% del mejor de {a['grupo']}",
                       f"{fmt(a[ind])} contra {fmt(m[ind]['valor'])} de {m[ind]['nombre']}.")
        if a["atendidas"] >= MIN_ATENDIDAS and (a["pct_cortas"] or 0) > FRACCION_CORTAS:
            alerta(a, "warn", f"{a['nombre']}: {a['pct_cortas'] * 100:.0f}% de llamadas cortas colgadas por el agente",
                   f"{a['cortas']} de {a['atendidas']} llamadas del marcador duraron menos de {SEG_LLAMADA_CORTA} s "
                   f"y las colgó el agente.")
        med = medianas.get(a["grupo"])
        if a["atendidas"] >= MIN_ATENDIDAS and med and a["registro"] < med * NIVEL_CRITICO:
            alerta(a, "crit", f"{a['nombre']}: pocas llamadas atendidas terminan en contacto",
                   f"{a['contactos']} contactos en {a['atendidas']} llamadas del marcador "
                   f"({a['registro'] * 100:.1f}%); la mediana de {a['grupo']} es {med * 100:.1f}%. "
                   f"Revisar si tipifica como NO CONTESTA llamadas con titular.")
        if a["atendidas"] >= MIN_ATENDIDAS and a["gestiones"] < a["atendidas"] * FRACCION_GESTIONES:
            alerta(a, "warn", f"{a['nombre']}: registra menos gestiones que llamadas atendidas",
                   f"{a['gestiones']} gestiones en SalesForce para {a['atendidas']} llamadas del marcador.")
        if hoy_en_curso and a["min_sin_actividad"] is not None and a["min_sin_actividad"] > MINUTOS_INACTIVO \
                and a["gestiones"] + a["atendidas"] >= 10:
            alerta(a, "warn", f"{a['nombre']}: sin actividad hace {a['min_sin_actividad']} min",
                   f"Última gestión o llamada a las {a['ultima'][11:]}.")
    for g, m in mejores.items():
        if "ventas_contacto" in m:
            alertas.append({"nivel": "good", "seccion": g, "agente": m["ventas_contacto"]["nombre"],
                            "titulo": f"{m['ventas_contacto']['nombre']}: mejor de {g} en ventas por contacto "
                                      f"({m['ventas_contacto']['valor'] * 100:.1f}%)",
                            "detalle": "Referencia para comparar al resto de la operación."})

    # 4. Resumen por operación (por la operación del cliente; un agente cuenta
    # en cada operación que trabajó) y total general.
    # Agentes, activos y horas van en la operación principal de cada agente (las
    # horas no se pueden repartir por cliente); "trabajaron" cuenta a todos los
    # que tocaron clientes de la operación. Los automáticos van aparte.
    def nueva(g):
        return {"grupo": g, "agentes": 0, "trabajaron": 0, "activos_ahora": 0, **_vacio(), "horas": 0.0}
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
        _sumar(total, a)
    resumen = []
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
            "ops": [{"g": g, "o": o, **c} for (g, o), c in sorted(a["ops"].items(), key=lambda kv: -kv[1]["gestiones"])],
        })
    return {
        "periodo": periodo, "agentes": salida, "operaciones": resumen, "total": total,
        "automaticos": automaticos,
        "frescura": {{"g": "gestiones", "m": "marcador"}[f]: t.strftime("%Y-%m-%d %H:%M") for f, t in fresca.items()}, "sin_asignar": sin_asignar, "medianas_registro": medianas, "alertas": alertas, "horas": horas,
        "reglas": {"minimos": {ind: {"campo": c, "valor": v} for ind, (c, v) in minimos.items()}, "nivel_bueno": NIVEL_BUENO,
                   "nivel_critico": NIVEL_CRITICO, "seg_corta": SEG_LLAMADA_CORTA, "fraccion_cortas": FRACCION_CORTAS,
                   "fraccion_gestiones": FRACCION_GESTIONES,
                   "minutos_inactivo": MINUTOS_INACTIVO},
    }


def datos(client, periodo: str, ahora: datetime, refrescar=False) -> dict:
    if periodo not in PERIODOS:
        periodo = "hoy"
    return analizar(leer(client, periodo, ahora.date(), refrescar), periodo, ahora)


def hojas_excel(d: dict) -> dict:
    """Hojas del Excel: agentes, agentes × operación del cliente y alertas."""
    def pct(v):
        return round(v * 100, 1) if v is not None else None

    def num(v, n=2):
        return round(v, n) if v is not None else None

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
    } for a in d["agentes"]]
    por_operacion = [{
        "Agente": a["nombre"], "Grupo": o["g"], "Operado_Por__c": o["o"], "Gestiones": o["gestiones"],
        "Contactos": o["contactos"], "Llamadas_Atendidas_Marcador": o["atendidas"],
        "Minutos_Hablados": round(o["seg"] / 60, 1), "Ventas": o["ventas"], "Valor_Acuerdos": o["vr"],
        "Recaudo": o["recaudo"], "Clientes_Pagaron": o["pagos"],
    } for a in d["agentes"] for o in a["ops"]]
    alertas = [{"Nivel": {"crit": "Crítica", "warn": "Atención", "good": "Buena"}.get(x["nivel"], x["nivel"]),
                "Operacion": x["seccion"], "Agente": x["agente"], "Alerta": x["titulo"], "Detalle": x["detalle"]}
               for x in d["alertas"]]
    return {"Agentes": agentes, "Agente x operacion": por_operacion, "Alertas": alertas}
