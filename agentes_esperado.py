"""
agentes_esperado.py — Cada agente frente a lo que su base daba (Performance › Agentes, alertas).

Piloto de jtortiz (30/10/2026, octubre 1–29, predictivo): las diferencias entre agentes no son
suerte (el índice de una semana se parece al de la siguiente: correlación 0,85–0,91) ni la base
(los mejores tuvieron bases iguales o peores: correlación −0,48), ni la franja ni las pausas
(−0,08): están en lo que pasa con el cliente ya al teléfono y en cómo se registra. Por eso cada
agente se compara con su ESPERADO y no con el mejor en bruto.

Caso = persona × cliente × día con al menos una llamada del predictivo que el marcador le pasó
(SalesForce.Campanas_Marcador, Tipo Predictivo con user_RBK; una fila por Id_Llamada porque la
tabla repite filas). La persona es el nombre normalizado del User_RBK__c (un agente con dos Id
de SalesForce es uno: David Santiago Aguirre recibía con uno y registraba con el otro).

Embudo en tres pasos (más voluntad de pago al lado del paso 2):
  1. conversa  — de los casos, los que tuvieron una llamada de SEG_CONVERSACION s o más.
  2. contacto  — de las conversaciones, las que quedaron con "Cliente contactado" ligado a la
                 llamada: gestión del cliente en MySql.qnt_GestionOportunidad entre 5 min antes
                 y 30 min después de terminar la llamada (así no se le suma un WhatsApp o una
                 llamada manual de otra hora).
     voluntad  — de las conversaciones, las que quedaron con VOLUNTAD DE PAGO (misma ventana).
  3. acuerdo   — de los casos con contacto, los que hicieron acuerdo con esa persona
                 (Acuerdo_Pago__c con las reglas del comité, User_RBK__c de la misma persona)
                 entre ese día y DIAS_ACUERDO días después.
Calidad del registro: contactos de casos cuya llamada más larga duró menos de SEG_CONTACTO_CORTO
s (en octubre el 24 % de los contactos), y conversaciones sin ninguna gestión en la ventana.

Esperado de cada caso = promedio del paso en los casos iguales de LOS DEMÁS agentes (el propio se
resta): operación del cliente (intradía de hoy, contacto.sql_grupo), localización al cierre del
mes anterior al caso (Tablas_Mensuales: la de hoy ya cambió con el contacto del propio agente),
si ese teléfono había tenido contacto del titular antes de la ventana, franja, tercio de saldo e
intentos del registro. Si la celda tiene menos de MIN_CELDA casos de otros, una más gruesa
(operación × localización × teléfono), luego la operación.

Ventanas: pasos 1 y 2 y calidad, las últimas DIAS_CORTA días cerrados; acuerdos, los últimos
DIAS_LARGA (pocos acuerdos por agente: octubre tuvo 144 ligados al predictivo). Un día no tiene
volumen para separar mérito de suerte, así que la ventana NO sigue el filtro de fechas de la
página. Se calcula una vez al día (~3 GB) y se guarda en cache/agentes_esperado/.

Veredicto (evaluar, puro): índice = logrado ÷ esperado; z = (logrado − esperado) / √Σp(1−p).
"Bajo" o "mejor" solo con |z| ≥ Z_SEGURO, el índice a INDICE_BAJO / INDICE_ALTO o más lejos de 1
y la misma dirección en al menos FRACCION_PERIODOS de sus semanas (meses en acuerdos) con volumen.
"""

import json
import logging
import math
import os
import threading
import time
from datetime import date, timedelta

import contacto as ct

P = ct.P
TZ = ct.TZ

DIAS_CORTA = 28
DIAS_LARGA = 91
DIAS_ACUERDO = 7
SEG_CONVERSACION = 60
SEG_CONTACTO_CORTO = 30
MIN_CELDA = 30

Z_SEGURO = 1.96
INDICE_BAJO = 0.8
INDICE_ALTO = 1.2
FRACCION_PERIODOS = 0.6
# Volumen mínimo para juzgar (en todo el periodo y en cada semana/mes que cuenta para la constancia).
MINIMOS = {
    "conversa": {"n": 300, "e": 10, "n_periodo": 75},
    "contacto": {"n": 100, "e": 10, "n_periodo": 25},
    "voluntad": {"n": 100, "e": 10, "n_periodo": 25},
    "acuerdo": {"n": 50, "e": 5, "n_periodo": 15},
}
PASOS = tuple(MINIMOS)
# Calidad del registro.
MIN_CONTACTOS_CORTOS = 20
FRACCION_CONTACTOS_CORTOS = 1 / 3
MIN_CONVERSACIONES_REGISTRO = 50
FRACCION_SIN_REGISTRO = 0.25

CARPETA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache", "agentes_esperado")
VERSION = 1   # subir cuando cambie la consulta: los guardados de otra versión no se usan


def ventanas(hoy: date) -> dict:
    """Días cerrados: hasta ayer."""
    hasta_excl = hoy
    return {"hasta_excl": hasta_excl, "corta": hasta_excl - timedelta(days=DIAS_CORTA),
            "larga": hasta_excl - timedelta(days=DIAS_LARGA)}


def _mes_anterior(d: date) -> date:
    return (d.replace(day=1) - timedelta(days=1)).replace(day=1)


def _sql_persona(col: str) -> str:
    """Igual que agentes.normalizar_nombre: mayúsculas, sin tildes ni espacios dobles."""
    return (f"TRIM(REGEXP_REPLACE(REGEXP_REPLACE(NORMALIZE(UPPER({col}), NFD), r'\\pM', ''), r'\\s+', ' '))")


def sql_resultado(hoy: date) -> str:
    """Una fila por paso × persona × operación × periodo (semana o mes) con n, logrado,
    esperado y varianza; más los pasos de calidad (corto, sin_registro: solo n y logrado)."""
    v = ventanas(hoy)
    d_l, d_c, h = v["larga"].isoformat(), v["corta"].isoformat(), v["hasta_excl"].isoformat()
    h_acu = (v["hasta_excl"] - timedelta(days=DIAS_ACUERDO + 1)).isoformat()
    meses, m = [], v["larga"].replace(day=1)
    while m < v["hasta_excl"]:
        meses.append(m)
        m = (m + timedelta(days=32)).replace(day=1)
    perfil = "\n  UNION ALL\n  ".join(
        f"""SELECT DATE '{m.isoformat()}' AS mes, Contacto__c AS c, ANY_VALUE(localizado_historico) AS loc,
         ANY_VALUE(Saldo_Capital_cliente) AS saldo
  FROM `{P}.Tablas_Mensuales.Campanas_intradia_{_mes_anterior(m):%Y_%m}` GROUP BY 1, 2""" for m in meses)
    return f"""
WITH usu AS (
  SELECT Id, {_sql_persona('IFNULL(Name, Id)')} AS persona
  FROM `{P}.SalesForce.User_RBK__c` WHERE Id IS NOT NULL
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC) = 1
),
llam AS (
  SELECT Id_Llamada, ANY_VALUE(user_RBK) AS id, ANY_VALUE(TRIM(Info1)) AS c, ANY_VALUE(Telefono1) AS tel,
         ANY_VALUE(SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', Fecha_Llamada)) AS t,
         MAX(SAFE_CAST(Tiempo_Hablado AS INT64)) AS seg, MAX(SAFE_CAST(conteo_llamadas AS INT64)) AS intentos
  FROM `{P}.SalesForce.Campanas_Marcador`
  WHERE Fecha >= DATE '{d_l}' AND Fecha < DATE '{h}' AND Tipo = 'Predictivo'
    AND IFNULL(user_RBK, '') != '' AND IFNULL(Id_Llamada, '') != ''
  GROUP BY 1
),
ges AS (
  SELECT ID_ContactoSalesforce AS c, ges_fechaGestion AS tg,
         {ct.sql_contactado('ges_estadoContacto')} AS contacto,
         UPPER(IFNULL(ges_resultadoDetalle, '')) LIKE '%VOLUNTAD DE PAGO%' AS voluntad
  FROM `{P}.MySql.qnt_GestionOportunidad`
  WHERE ges_fechaGestion >= DATETIME '{d_l} 00:00:00' AND ges_fechaGestion < DATETIME_ADD(DATETIME '{h} 00:00:00', INTERVAL 1 HOUR)
    AND IFNULL(ges_userRbk, '') != ''
),
-- Cada llamada con lo que quedó registrado del cliente de 5 min antes a 30 min después de colgar.
llam_ges AS (
  SELECT l.Id_Llamada, ANY_VALUE(l.id) AS id, ANY_VALUE(l.c) AS c, ANY_VALUE(l.tel) AS tel, ANY_VALUE(l.t) AS t,
         ANY_VALUE(l.seg) AS seg, ANY_VALUE(l.intentos) AS intentos,
         LOGICAL_OR(IFNULL(g.contacto, FALSE)) AS contacto, LOGICAL_OR(IFNULL(g.voluntad, FALSE)) AS voluntad,
         COUNT(g.tg) > 0 AS registro
  FROM llam l
  LEFT JOIN ges g ON g.c = l.c
   AND g.tg BETWEEN DATETIME_SUB(l.t, INTERVAL 5 MINUTE) AND DATETIME_ADD(l.t, INTERVAL IFNULL(l.seg, 0) + 1800 SECOND)
  WHERE l.t IS NOT NULL AND IFNULL(l.c, '') != ''
  GROUP BY 1
),
casos AS (
  SELECT u.persona, l.c, DATE(l.t) AS dia, MIN(EXTRACT(HOUR FROM l.t)) AS hora,
         MAX(IFNULL(l.seg, 0)) AS seg_max, MAX(IFNULL(l.intentos, 1)) AS intentos,
         ARRAY_AGG(RIGHT(REGEXP_REPLACE(IFNULL(l.tel, ''), r'\\D', ''), 10) ORDER BY l.t LIMIT 1)[OFFSET(0)] AS tel,
         LOGICAL_OR(IFNULL(l.seg, 0) >= {SEG_CONVERSACION}) AS conversa,
         LOGICAL_OR(l.contacto) AS contacto, LOGICAL_OR(l.voluntad) AS voluntad,
         LOGICAL_OR(IF(IFNULL(l.seg, 0) >= {SEG_CONVERSACION}, l.registro, NULL)) AS registro_conversa
  FROM llam_ges l JOIN usu u ON u.Id = l.id
  WHERE DATE(l.t) >= DATE '{d_l}' AND DATE(l.t) < DATE '{h}'
  GROUP BY 1, 2, 3
),
-- Teléfono con contacto del titular en los 24 meses ANTES de la ventana (sin mirar lo que pasó en ella).
tel_prev AS (
  SELECT DISTINCT ID_ContactoSalesforce AS c, RIGHT(REGEXP_REPLACE(ges_ubicacionContactoName, r'\\D', ''), 10) AS tel
  FROM `{P}.MySql.qnt_GestionOportunidad`
  WHERE ges_fechaGestion < DATETIME '{d_l} 00:00:00'
    AND ges_fechaGestion >= DATETIME_SUB(DATETIME '{d_l} 00:00:00', INTERVAL 730 DAY)
    AND {ct.sql_contactado('ges_estadoContacto')}
),
acu AS (
  SELECT DISTINCT u.persona, a.Contacto__c AS c, DATE(a.Fecha_Acuerdo_de_Pago) AS fecha
  FROM (SELECT * FROM `{P}.SalesForce.Acuerdo_Pago__c` a
        WHERE {ct._sql_acuerdo_valido('a', v['larga'])} AND a.Fecha_Acuerdo_de_Pago < '{h}'
        QUALIFY ROW_NUMBER() OVER (PARTITION BY a.Id, a.Contacto__c ORDER BY a.LastModifiedDate DESC) = 1) a
  JOIN usu u ON u.Id = a.User_RBK__c
),
perfil AS (
  {perfil}
),
oper AS (
  SELECT Contacto__c AS c, {ct.sql_grupo('MAX(Operado_Por__c)')} AS grupo
  FROM `{P}.Campanas.Campanas_intradia` WHERE Contacto__c IS NOT NULL GROUP BY 1
),
base AS (
  SELECT k.*, IFNULL(o.grupo, 'OTROS') AS grupo, IFNULL(p.loc, 'SIN') AS loc,
         tp.c IS NOT NULL AS tel_prev,
         CASE WHEN k.hora < 9 THEN '7-9' WHEN k.hora < 12 THEN '9-12' WHEN k.hora < 14 THEN '12-14'
              WHEN k.hora < 17 THEN '14-17' ELSE '17+' END AS franja,
         NTILE(3) OVER (ORDER BY IFNULL(p.saldo, 0), k.c) AS saldo_t,
         CASE WHEN k.intentos <= 1 THEN '1' WHEN k.intentos <= 3 THEN '2-3' ELSE '4+' END AS int_b,
         EXISTS (SELECT 1 FROM acu a WHERE a.persona = k.persona AND a.c = k.c
                 AND a.fecha BETWEEN k.dia AND DATE_ADD(k.dia, INTERVAL {DIAS_ACUERDO} DAY)) AS acuerdo
  FROM casos k
  LEFT JOIN oper o ON o.c = k.c
  LEFT JOIN perfil p ON p.c = k.c AND p.mes = DATE_TRUNC(k.dia, MONTH)
  LEFT JOIN tel_prev tp ON tp.c = k.c AND tp.tel = k.tel
),
obs AS (
  SELECT 'conversa' AS paso, persona, grupo, CAST(DATE_TRUNC(dia, WEEK(MONDAY)) AS STRING) AS periodo,
         CONCAT(grupo, loc, CAST(tel_prev AS STRING), franja, CAST(saldo_t AS STRING), int_b) AS k1,
         CONCAT(grupo, loc, CAST(tel_prev AS STRING)) AS k2, IF(conversa, 1, 0) AS y
  FROM base WHERE dia >= DATE '{d_c}'
  UNION ALL
  SELECT 'contacto', persona, grupo, CAST(DATE_TRUNC(dia, WEEK(MONDAY)) AS STRING),
         CONCAT(grupo, loc, CAST(tel_prev AS STRING), franja, CAST(saldo_t AS STRING), int_b), CONCAT(grupo, loc, CAST(tel_prev AS STRING)),
         IF(contacto, 1, 0)
  FROM base WHERE dia >= DATE '{d_c}' AND conversa
  UNION ALL
  SELECT 'voluntad', persona, grupo, CAST(DATE_TRUNC(dia, WEEK(MONDAY)) AS STRING),
         CONCAT(grupo, loc, CAST(tel_prev AS STRING), franja, CAST(saldo_t AS STRING), int_b), CONCAT(grupo, loc, CAST(tel_prev AS STRING)),
         IF(voluntad, 1, 0)
  FROM base WHERE dia >= DATE '{d_c}' AND conversa
  UNION ALL
  SELECT 'acuerdo', persona, grupo, CAST(DATE_TRUNC(dia, MONTH) AS STRING),
         CONCAT(grupo, loc, CAST(saldo_t AS STRING)), grupo, IF(acuerdo, 1, 0)
  FROM base WHERE contacto AND dia <= DATE '{h_acu}'
),
-- Esperado: promedio de los DEMÁS agentes en la misma celda; si quedan pocos casos, la gruesa, luego la operación.
esp AS (
  SELECT paso, persona, grupo, periodo, y,
         COALESCE(
           IF(n1 - n1p >= {MIN_CELDA}, (s1 - s1p) / (n1 - n1p), NULL),
           IF(n2 - n2p >= {MIN_CELDA}, (s2 - s2p) / (n2 - n2p), NULL),
           IF(n3 - n3p >= {MIN_CELDA}, (s3 - s3p) / (n3 - n3p), NULL),
           s4 / n4) AS p
  FROM (
    SELECT *,
      SUM(y) OVER (PARTITION BY paso, k1) AS s1, COUNT(*) OVER (PARTITION BY paso, k1) AS n1,
      SUM(y) OVER (PARTITION BY paso, k1, persona) AS s1p, COUNT(*) OVER (PARTITION BY paso, k1, persona) AS n1p,
      SUM(y) OVER (PARTITION BY paso, k2) AS s2, COUNT(*) OVER (PARTITION BY paso, k2) AS n2,
      SUM(y) OVER (PARTITION BY paso, k2, persona) AS s2p, COUNT(*) OVER (PARTITION BY paso, k2, persona) AS n2p,
      SUM(y) OVER (PARTITION BY paso, grupo) AS s3, COUNT(*) OVER (PARTITION BY paso, grupo) AS n3,
      SUM(y) OVER (PARTITION BY paso, grupo, persona) AS s3p, COUNT(*) OVER (PARTITION BY paso, grupo, persona) AS n3p,
      SUM(y) OVER (PARTITION BY paso) AS s4, COUNT(*) OVER (PARTITION BY paso) AS n4
    FROM obs)
)
SELECT paso, persona, grupo, periodo, COUNT(*) AS n, SUM(y) AS o, SUM(p) AS e, SUM(p * (1 - p)) AS v
FROM esp GROUP BY 1, 2, 3, 4
UNION ALL
SELECT 'corto', persona, grupo, '', COUNTIF(contacto), COUNTIF(contacto AND seg_max < {SEG_CONTACTO_CORTO}), NULL, NULL
FROM base WHERE dia >= DATE '{d_c}' GROUP BY 2, 3
UNION ALL
SELECT 'sin_registro', persona, grupo, '', COUNTIF(conversa), COUNTIF(conversa AND NOT IFNULL(registro_conversa, FALSE)), NULL, NULL
FROM base WHERE dia >= DATE '{d_c}' GROUP BY 2, 3"""


# ------------------------------------------------------------------ evaluación (pura)

def _veredicto(paso: str, x: dict) -> str:
    """'bajo', 'mejor', 'normal' o 'sin_volumen'."""
    m = MINIMOS[paso]
    if x["n"] < m["n"] or x["e"] < m["e"]:
        return "sin_volumen"
    con_volumen = [q for q in x["periodos"] if q["n"] >= m["n_periodo"]]
    arriba = sum(1 for q in con_volumen if q["o"] > q["e"])
    abajo = sum(1 for q in con_volumen if q["o"] < q["e"])
    constante = len(con_volumen) >= 2
    necesario = math.ceil(FRACCION_PERIODOS * len(con_volumen))
    if x["z"] is not None and x["z"] <= -Z_SEGURO and x["indice"] <= INDICE_BAJO and constante and abajo >= necesario:
        return "bajo"
    if x["z"] is not None and x["z"] >= Z_SEGURO and x["indice"] >= INDICE_ALTO and constante and arriba >= necesario:
        return "mejor"
    return "normal"


def evaluar(filas: list) -> dict:
    """filas de sql_resultado → {persona: {"grupo", pasos..., "corto", "sin_registro"}}.
    Cada paso: n, o, e, indice, z, periodos [{periodo, n, o, e}], arriba, con_volumen, veredicto.
    El grupo de la persona es la operación donde tiene más casos (paso conversa)."""
    personas = {}
    for r in filas:
        x = personas.setdefault(r["persona"], {"_grupos": {}})
        if r["paso"] in ("corto", "sin_registro"):
            q = x.setdefault(r["paso"], {"n": 0, "o": 0})
            q["n"] += r["n"] or 0
            q["o"] += r["o"] or 0
            continue
        q = x.setdefault(r["paso"], {"n": 0, "o": 0, "e": 0.0, "v": 0.0, "_per": {}})
        for k in ("n", "o", "e", "v"):
            q[k] += r[k] or 0
        per = q["_per"].setdefault(r["periodo"], {"periodo": r["periodo"], "n": 0, "o": 0, "e": 0.0})
        for k in ("n", "o", "e"):
            per[k] += r[k] or 0
        if r["paso"] == "conversa":
            x["_grupos"][r["grupo"]] = x["_grupos"].get(r["grupo"], 0) + r["n"]
    for x in personas.values():
        gs = x.pop("_grupos")
        x["grupo"] = max(gs, key=gs.get) if gs else None
        for paso in PASOS:
            q = x.get(paso)
            if not q:
                continue
            q["periodos"] = sorted(q.pop("_per").values(), key=lambda p: p["periodo"])
            q["indice"] = q["o"] / q["e"] if q["e"] else None
            q["z"] = (q["o"] - q["e"]) / math.sqrt(q["v"]) if q["v"] > 0 else None
            m = MINIMOS[paso]
            cv = [p for p in q["periodos"] if p["n"] >= m["n_periodo"]]
            q["con_volumen"], q["arriba"] = len(cv), sum(1 for p in cv if p["o"] > p["e"])
            q["abajo"] = sum(1 for p in cv if p["o"] < p["e"])
            q["veredicto"] = _veredicto(paso, q)
        for k, minimo, fr in (("corto", MIN_CONTACTOS_CORTOS, FRACCION_CONTACTOS_CORTOS),
                              ("sin_registro", MIN_CONVERSACIONES_REGISTRO, FRACCION_SIN_REGISTRO)):
            q = x.get(k)
            if q:
                q["fraccion"] = q["o"] / q["n"] if q["n"] else None
                q["alerta"] = q["n"] >= minimo and (q["fraccion"] or 0) > fr
    return personas


def _num(v, d=0) -> str:
    s = f"{v:,.{d}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return s


def _veces(x: dict) -> str:
    return f"{x['arriba']} de {x['con_volumen']}" if x["veredicto"] == "mejor" else f"{x['abajo']} de {x['con_volumen']}"


def alertas(x: dict) -> list:
    """Alertas de una persona (nivel, titulo sin el nombre, detalle, que_hacer). Pura."""
    out = []
    corto = x.get("corto") or {}
    sin_reg = x.get("sin_registro") or {}

    def a(nivel, titulo, detalle, que_hacer):
        out.append({"nivel": nivel, "titulo": titulo, "detalle": detalle, "que_hacer": que_hacer})

    q = x.get("conversa")
    if q and q["veredicto"] == "bajo":
        a("crit", "pocas llamadas llegan a conversación",
          f"De {_num(q['n'])} clientes que le pasó el marcador en las últimas 4 semanas, {_num(q['o'])} hablaron "
          f"más de 1 minuto; con clientes como los suyos los demás agentes llegan a {_num(q['e'])} "
          f"({_num(q['indice'] * 100)} % de lo esperado; por debajo en {_veces(q)} semanas).",
          "Escuchar el inicio de sus llamadas: si cuelga rápido, si tarda en saludar o si el cliente corta al oírlo.")
    q = x.get("contacto")
    if q and q["veredicto"] == "bajo":
        vol = x.get("voluntad")
        extra = (f" Voluntad de pago: {_num(vol['o'])} contra {_num(vol['e'])} esperadas." if vol and vol["e"] else "")
        a("crit", "sus conversaciones casi no quedan en contacto",
          f"De {_num(q['n'])} conversaciones de más de 1 minuto en las últimas 4 semanas, {_num(q['o'])} quedaron "
          f"como \"Cliente contactado\"; con clientes como los suyos se esperaban {_num(q['e'])} "
          f"({_num(q['indice'] * 100)} %; por debajo en {_veces(q)} semanas).{extra}",
          "Escuchar conversaciones largas: si habla con el titular y no lo registra, o si no logra que el titular "
          "se identifique.")
    q = x.get("acuerdo")
    if q and q["veredicto"] == "bajo":
        a("crit", "cierra menos acuerdos de lo que su base daba",
          f"De {_num(q['n'])} clientes contactados en los últimos 3 meses, {_num(q['o'])} hicieron acuerdo con este "
          f"agente en {DIAS_ACUERDO} días; con clientes como los suyos se esperaban {_num(q['e'], 1)} "
          f"({_num(q['indice'] * 100)} %).",
          "Repasar el ofrecimiento y el cierre con llamadas de quien cierra más con clientes parecidos.")
    if sin_reg.get("alerta"):
        a("warn", "conversaciones largas sin gestión",
          f"{_num(sin_reg['o'])} de {_num(sin_reg['n'])} conversaciones de más de 1 minuto de las últimas 4 semanas "
          f"no tienen ninguna gestión en SalesForce en los 30 minutos siguientes.",
          "Recordar registrar una gestión por cada conversación: sin ella no se sabe qué pasó con el cliente.")
    if corto.get("alerta"):
        a("warn", "contactos en llamadas muy cortas",
          f"{_num(corto['o'])} de sus {_num(corto['n'])} contactos de las últimas 4 semanas quedaron en llamadas de "
          f"menos de {SEG_CONTACTO_CORTO} segundos.",
          "Escuchar algunas: en menos de 30 segundos casi no alcanza para hablar con el titular.")
    mejores = [(p, x[p]) for p in ("conversa", "contacto", "acuerdo") if x.get(p) and x[p]["veredicto"] == "mejor"]
    if mejores:
        que = {"conversa": "llamadas que llegan a conversación", "contacto": "conversaciones que quedan en contacto",
               "acuerdo": "acuerdos por contacto"}
        partes = [f"{que[p]}: {_num(q['indice'], 1)} veces lo esperado (arriba en {_veces(q)} "
                  f"{'meses' if p == 'acuerdo' else 'semanas'})" for p, q in mejores]
        ojo = (" Ojo: muchos de sus contactos son de llamadas de menos de 30 segundos; confirmar escuchando."
               if corto.get("alerta") else "")
        corto_nombre = {"conversa": "conversación", "contacto": "contacto", "acuerdo": "acuerdos"}
        a("good", "por encima de su base en " + " y ".join(corto_nombre[p] for p, _ in mejores),
          "Con clientes como los de los demás, " + "; ".join(partes) + "." + ojo,
          "Escuchar sus llamadas para confirmar que es habilidad y no forma de registrar, y usarlas de ejemplo.")
    return out


# ------------------------------------------------------------------ cálculo y guardado

_cache = {}
_candado = threading.Lock()
_en_curso = set()


def _archivo(hoy: date) -> str:
    return os.path.join(CARPETA, f"{hoy.isoformat()}.json")


def calcular(client, hoy: date) -> dict:
    t0 = time.time()
    filas = [dict(r) for r in client.query(sql_resultado(hoy)).result()]
    v = ventanas(hoy)
    d = {"version": VERSION, "calculado": time.strftime("%Y-%m-%d %H:%M"), "segundos": round(time.time() - t0),
         "corta": [v["corta"].isoformat(), (v["hasta_excl"] - timedelta(days=1)).isoformat()],
         "larga": [v["larga"].isoformat(), (v["hasta_excl"] - timedelta(days=DIAS_ACUERDO + 1)).isoformat()],
         "filas": filas}
    os.makedirs(CARPETA, exist_ok=True)
    with open(_archivo(hoy), "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, default=float)
    logging.getLogger(__name__).info("Agentes esperado %s: %d filas en %d s", hoy, len(filas), d["segundos"])
    return d


def _leer_archivo(hoy: date):
    try:
        with open(_archivo(hoy), encoding="utf-8") as f:
            d = json.load(f)
        return d if d.get("version") == VERSION else None
    except (OSError, ValueError):
        return None


def _fondo(client, hoy: date):
    try:
        d = calcular(client, hoy)
        with _candado:
            _cache[hoy] = d
    except Exception:
        logging.getLogger(__name__).exception("Agentes esperado: no se pudo calcular %s", hoy)
    finally:
        with _candado:
            _en_curso.discard(hoy)


def obtener(client, hoy: date):
    """Lo de hoy si ya está (memoria o disco); si no, lanza el cálculo por detrás (una vez) y
    devuelve el último día guardado, o None. La página nunca espera los ~3 GB de BigQuery."""
    with _candado:
        if hoy in _cache:
            return _cache[hoy]
    d = _leer_archivo(hoy)
    if d:
        with _candado:
            _cache[hoy] = d
        return d
    with _candado:
        if hoy not in _en_curso:
            _en_curso.add(hoy)
            threading.Thread(target=_fondo, args=(client, hoy), daemon=True).start()
    for i in range(1, 8):
        d = _leer_archivo(hoy - timedelta(days=i))
        if d:
            return {**d, "anterior": True}
    return None


if __name__ == "__main__":
    import sys
    from conexion_bigquery import get_bigquery_client
    hoy_ = date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else date.today()
    res = evaluar(calcular(get_bigquery_client(), hoy_)["filas"])
    for persona, x in sorted(res.items(), key=lambda kv: (kv[1]["grupo"] or "", kv[0])):
        als = alertas(x)
        if als:
            print(f"{x['grupo']:14s} {persona}: " + " | ".join(f"{a['nivel']} {a['titulo']}" for a in als))
