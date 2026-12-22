"""
cumplimiento.py — Performance › Cumplimiento: meta de recaudo contra recaudo, por
día y por operación, con las mismas reglas del Looker "Reporte Gerencial" que el
comité revisa cada mañana (página "Estado meta diaria").

Fuentes (Tablas_Reporteria, las arma it@ a las 05:00 y cada hora de 09 a 22 h):
  - resumen_embudo_historico_Total: una fila por día × operador. Meta_Recaudo y
    Meta_Trx salen de las fotos del día; Recaudo y TRX se recalculan cada hora para
    todas las fechas, pero el recaudo solo trae el mes en curso (sale de reporteMes).
  - resumen_embudo_historico: las fotos (cada día queda congelado a las 22 h). Da el
    recaudo de los meses cerrados.
  - Meta_embudo_historica: meta diaria de todo el mes (también los días que faltan).

Reglas del comité:
  - "a la fecha" = del 1 del mes hasta AYER (Looker: "Este mes hasta la fecha
    (excluir hoy)"); hoy va aparte, en curso.
  - % cumplimiento = recaudo / meta, ambos sumados en el mismo periodo.
  - % antier = lo mismo hasta hoy − 2 días (el "% C - Ayer" del Looker).
  - Meta cierre = meta del día de ayer. Meta del mes = Meta_embudo_historica.
  - Bloques como en el Looker: Recaudo externo, Mantenimiento, Digital, Jurídica y
    JUD (por Categoria_Operador), QNT Recaudo, RBK (transacciones) y Otros (lista
    OTROS_LOOKER); lo que no cae en ninguno va aparte en FUERA.

Sin Flask: el cliente de BigQuery llega como parámetro.
"""

import logging
import threading
import time
from datetime import date, timedelta

from google.api_core.exceptions import NotFound

P = "capable-arbor-209819"
TOTAL = f"`{P}.Tablas_Reporteria.resumen_embudo_historico_Total`"
FOTOS = f"`{P}.Tablas_Reporteria.resumen_embudo_historico`"
METAS = f"`{P}.Tablas_Reporteria.Meta_embudo_historica`"
PRIMER_MES = "2026-08"  # desde aquí hay datos en las tablas del comité
TTL = 600

# (id, nombre) en el orden del Looker.
BLOQUES = (
    ("EXTERNO", "Recaudo externo"),
    ("MANTENIMIENTO", "Mantenimiento"),
    ("DIGITAL", "Digital"),
    ("JURIDICA", "Jurídica y JUD"),
    ("RECAUDO", "QNT Recaudo"),
    ("RBK", "RBK"),
    ("OTROS", "Otros operadores"),
    ("FUERA", "Fuera de los bloques del comité"),
)
# Los operadores del filtro "OTROS OPERADORES" del Looker (7 cláusulas, revisado 22/10/2026).
# Los demás que no caen en ningún bloque (PAZ_SALVO, MORACERO_CD…) van en FUERA: el Looker
# no los muestra en ningún bloque, pero sí suman en su total.
OTROS_LOOKER = ("QNT_OPERADOR_ESPECIAL", "OPERACIONES_INTERNO", "VENTAS_TERCEROSJUD", "QNT_INSOLVENCIA",
                "CANAL_DIRECTO_PERSONAS", "QNT_BB5", "CANAL_WHATSAPP_PERSONAS")
_POR_CATEGORIA = {"ORIGINACION_EXTERNA": "EXTERNO", "MANTENIMIENTO": "MANTENIMIENTO",
                  "DIGITAL": "DIGITAL", "SATELITE_JUDICIAL": "JURIDICA"}


def bloque(operador: str, categoria: str) -> str:
    """Bloque del Looker al que va un operador."""
    o = (operador or "").upper()
    if o.startswith("QNT_RBK"):
        return "RBK"
    if "RECAUDO" in o:
        return "RECAUDO"
    if o in OTROS_LOOKER:
        return "OTROS"
    return _POR_CATEGORIA.get((categoria or "").upper(), "FUERA")


# ─────────────────────────────────────────────────────────────────────────────
# SQL
# ─────────────────────────────────────────────────────────────────────────────

def sql_dias(mes: str, en_curso: bool) -> str:
    """Una fila por día × operador del mes: meta y recaudo, meta y TRX.
    El mes en curso lee _Total (recaudo recalculado); los cerrados, las fotos."""
    tabla = TOTAL if en_curso else FOTOS
    return f"""
SELECT Fecha f, IFNULL(Categoria_Operador, '') cat, operado_por__c o,
       SUM(IFNULL(Meta_Recaudo, 0)) meta, SUM(IFNULL(Recaudo, 0)) rec,
       SUM(IFNULL(Meta_Trx, 0)) meta_trx, SUM(IFNULL(TRX, 0)) trx, MAX(Meta_Ticket) meta_ticket
FROM {tabla}
WHERE SUBSTR(Fecha, 1, 7) = '{mes}'
GROUP BY 1, 2, 3"""


def foto_mensual(nombre: str, mes: str) -> str:
    """Foto mensual de una tabla del comité: Tablas_Mensuales.<nombre>_AAAA_MM (it@ la
    toma al cerrar el mes; trae días de meses anteriores, hay que filtrar por el mes)."""
    return f"`{P}.Tablas_Mensuales.{nombre}_{mes.replace('-', '_')}`"


def sql_dias_cerrado(mes: str) -> str:
    """Un mes cerrado (jcdelgadillo 02/12/2026): metas, TRX y categoría de su
    foto mensual de resumen_embudo_historico (la tabla viva quedó solo con el mes abierto
    desde que it@ la rehízo el 09/11/2026: agosto a octubre salían vacíos) y el recaudo de
    la foto mensual del reporte, como el Inicio (las fotos diarias se congelan a las
    22 h y no traen los pagos registrados tarde)."""
    from contacto import sql_filas_recaudo_reporte
    return f"""
WITH t AS (
  SELECT SUBSTR(CAST(Fecha AS STRING), 1, 10) f, UPPER(operado_por__c) u, ANY_VALUE(operado_por__c) o,
         MAX(IFNULL(Categoria_Operador, '')) cat,
         SUM(IFNULL(Meta_Recaudo, 0)) meta, SUM(IFNULL(Meta_Trx, 0)) meta_trx, SUM(IFNULL(TRX, 0)) trx,
         MAX(Meta_Ticket) meta_ticket, SUM(IFNULL(Recaudo, 0)) rec_foto
  FROM {foto_mensual('resumen_embudo_historico', mes)}
  WHERE SUBSTR(CAST(Fecha AS STRING), 1, 7) = '{mes}' GROUP BY 1, 2),
r AS (SELECT f, UPPER(o) u, ANY_VALUE(o) o, SUM(n) rec FROM ({sql_filas_recaudo_reporte(mes)}) GROUP BY 1, 2),
c AS (SELECT u, MAX(cat) cat FROM t GROUP BY 1)
SELECT COALESCE(t.f, r.f) f, COALESCE(t.cat, c.cat, '') cat, COALESCE(t.o, r.o) o,
       IFNULL(t.meta, 0) meta, IFNULL(r.rec, 0) rec, IFNULL(t.meta_trx, 0) meta_trx, IFNULL(t.trx, 0) trx, t.meta_ticket,
       IFNULL(t.rec_foto, 0) rec_foto
FROM t FULL JOIN r ON t.f = r.f AND t.u = r.u
LEFT JOIN c ON c.u = COALESCE(t.u, r.u)"""


def sql_dias_reporte(mes: str) -> str:
    """Como sql_dias del mes en curso, pero con el recaudo de la foto mensual
    (contacto.sql_filas_recaudo_reporte): para el mes que el comité sigue teniendo
    abierto cuando el calendario ya pasó al siguiente. _Total se pausó en ese mes y
    no trae los pagos registrados tarde; el Looker que corre sí (IT, 04/11/2026).
    Metas, TRX y categoría siguen saliendo de _Total."""
    from contacto import sql_filas_recaudo_reporte
    return f"""
WITH t AS (
  SELECT Fecha f, UPPER(operado_por__c) u, ANY_VALUE(operado_por__c) o, MAX(IFNULL(Categoria_Operador, '')) cat,
         SUM(IFNULL(Meta_Recaudo, 0)) meta, SUM(IFNULL(Meta_Trx, 0)) meta_trx, SUM(IFNULL(TRX, 0)) trx,
         MAX(Meta_Ticket) meta_ticket
  FROM {TOTAL} WHERE SUBSTR(Fecha, 1, 7) = '{mes}' GROUP BY 1, 2),
r AS (SELECT f, UPPER(o) u, ANY_VALUE(o) o, SUM(n) rec FROM ({sql_filas_recaudo_reporte(mes)}) GROUP BY 1, 2),
c AS (SELECT u, MAX(cat) cat FROM t GROUP BY 1)
SELECT COALESCE(t.f, r.f) f, COALESCE(t.cat, c.cat, '') cat, COALESCE(t.o, r.o) o,
       IFNULL(t.meta, 0) meta, IFNULL(r.rec, 0) rec, IFNULL(t.meta_trx, 0) meta_trx, IFNULL(t.trx, 0) trx, t.meta_ticket
FROM t FULL JOIN r ON t.f = r.f AND t.u = r.u
LEFT JOIN c ON c.u = COALESCE(t.u, r.u)"""


def sql_metas_mes(mes: str, cerrado=False) -> str:
    """Meta diaria de todo el mes (también los días que faltan) por operador. Un mes
    cerrado, de su foto mensual (Meta_embudo_historica solo trae el mes abierto)."""
    return f"""
SELECT SUBSTR(CAST(Fecha AS STRING), 1, 10) f, Operado_Por__c o, SUM(IFNULL(Meta_diaria, 0)) meta,
       SUM(IFNULL(Trx_diario, 0)) meta_trx
FROM {foto_mensual('Meta_embudo_historica', mes) if cerrado else METAS}
WHERE SUBSTR(CAST(Fecha AS STRING), 1, 7) = '{mes}'
GROUP BY 1, 2"""


# ─────────────────────────────────────────────────────────────────────────────
# Lectura (caché en memoria)
# ─────────────────────────────────────────────────────────────────────────────

_cache = {}
_candado = threading.Lock()


def _filas(client, sql: str) -> list:
    salida = []
    for fila in client.query(sql).result():
        salida.append({k: (float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v)
                       for k, v in fila.items()})
    return salida


def leer(client, mes: str, hoy: date, refrescar=False, en_curso=None) -> dict:
    """en_curso: el mes que el comité tiene abierto (contacto.mes_comite) se lee de
    _Total como el Looker, aunque el calendario ya esté en el mes siguiente; su
    recaudo, de la foto mensual (sql_dias_reporte)."""
    if en_curso is None:
        en_curso = mes == hoy.strftime("%Y-%m")
    clave = (mes, hoy, en_curso)
    with _candado:
        g = _cache.get(clave)
    if g and not refrescar and time.time() - g[0] < TTL:
        return g[1]
    dias, cerrado = None, False
    if en_curso and mes != hoy.strftime("%Y-%m"):
        try:
            dias = _filas(client, sql_dias_reporte(mes))
        except NotFound:
            logging.getLogger(__name__).warning("Sin foto mensual de %s: recaudo desde _Total", mes)
    elif not en_curso:
        try:
            dias, cerrado = _filas(client, sql_dias_cerrado(mes)), True
        except NotFound:
            logging.getLogger(__name__).warning("Sin fotos mensuales de %s: se leen las tablas vivas", mes)
    if cerrado and not any(f["rec"] for f in dias):
        # La foto del reporte de ese mes no trae sus pagos (reporte_2026_09 tiene los de
        # octubre): el recaudo de las fotos diarias del comité. Su último día sigue
        # sumando hasta que llegan las metas del mes siguiente (30/09: $619 M en la foto,
        # $100 M en Recaudo_Dias_Habiles_2; septiembre $1.898 M vs $1.375 M).
        logging.getLogger(__name__).warning("Foto del reporte de %s sin pagos del mes: recaudo de las fotos diarias", mes)
        dias = [{**f, "rec": f.get("rec_foto") or 0} for f in dias]
    if dias is None:
        dias = _filas(client, sql_dias(mes, en_curso))
    datos = {"dias": dias, "metas": _filas(client, sql_metas_mes(mes, cerrado))}
    with _candado:
        _cache[clave] = (time.time(), datos)
    return datos


def recaudo_hoy(client, hoy: date, refrescar=False) -> dict:
    """Recaudo de hoy por operador con la misma fuente del Inicio
    (contacto.inicio_comite: reporteMes + pagos de MySql que aún no trae, casi en
    vivo, con la fecha de aplicación de ML_conjunto_datos.Aplicaciones como la foto del
    Looker) → {OPERADOR en mayúsculas: [operador, valor]}. _Total solo se recalcula
    cada hora, no usa la fecha de aplicación y no se hablaba con el Inicio; solo se
    cambia el recaudo de HOY."""
    from contacto import inicio_comite
    salida = {}
    for f in inicio_comite(client, hoy, refrescar)["recaudo"].get(hoy.strftime("%Y-%m"), []):
        if f["f"] == hoy.isoformat() and f["n"]:
            x = salida.setdefault((f["o"] or "").upper(), [f["o"] or "", 0])
            x[1] += f["n"]
    return salida


def _con_recaudo_hoy(dias: list, rec_hoy: dict, hoy_iso: str, cat: dict) -> list:
    """Filas de sql_dias con el recaudo de hoy reemplazado por el del Inicio; un
    operador que _Total aún no trae hoy entra con meta 0 y su categoría de otros días."""
    salida, puestos = [], set()
    for f in dias:
        if f["f"] == hoy_iso:
            o = (f["o"] or "").upper()
            f = {**f, "rec": rec_hoy[o][1] if o in rec_hoy and o not in puestos else 0}
            puestos.add(o)
        salida.append(f)
    for o, (nombre, n) in rec_hoy.items():
        if o not in puestos:
            salida.append({"f": hoy_iso, "cat": cat.get(o, ""), "o": nombre, "meta": 0, "rec": n,
                           "meta_trx": 0, "trx": 0, "meta_ticket": None})
    return salida


def meses_disponibles(hoy: date) -> list:
    meses, m = [], hoy.strftime("%Y-%m")
    while m >= PRIMER_MES:
        meses.append(m)
        a, n = int(m[:4]), int(m[5:7]) - 1
        m = f"{a - (n == 0)}-{(n or 12):02d}"
    return meses


# ─────────────────────────────────────────────────────────────────────────────
# Cálculo (puro)
# ─────────────────────────────────────────────────────────────────────────────

def _div(a, b):
    return a / b if b else None


def _suma(filas, campo, desde_excl=None, hasta=None):
    return sum(f[campo] or 0 for f in filas
               if (hasta is None or f["f"] <= hasta) and (desde_excl is None or f["f"] > desde_excl))


def _indicadores(filas, metas, corte, antier, hoy_iso, ayer_iso):
    """Indicadores de un conjunto de operadores (filas de sql_dias y sql_metas_mes)."""
    meta_acum = _suma(filas, "meta", hasta=corte)
    rec = _suma(filas, "rec", hasta=corte)
    meta_ant = _suma(filas, "meta", hasta=antier) if antier else 0
    rec_ant = _suma(filas, "rec", hasta=antier) if antier else 0
    # Meta_embudo_historica solo guarda el mes en curso: en los cerrados, la suma de las metas diarias.
    meta_mes = sum(m["meta"] or 0 for m in metas) or _suma(filas, "meta")
    return {
        "meta_mes": meta_mes,
        "meta_acum": meta_acum,
        "recaudo": rec,
        "cumplimiento": rec - meta_acum,
        "pct": _div(rec, meta_acum),
        "pct_antier": _div(rec_ant, meta_ant) if antier else None,
        "meta_ayer": _suma([f for f in filas if f["f"] == ayer_iso], "meta"),
        "rec_ayer": _suma([f for f in filas if f["f"] == ayer_iso], "rec"),
        "meta_hoy": sum(m["meta"] or 0 for m in metas if m["f"] == hoy_iso),
        "rec_hoy": _suma([f for f in filas if f["f"] == hoy_iso], "rec"),
        "falta": max(0, meta_mes - _suma(filas, "rec")),
        "pct_mes": _div(_suma(filas, "rec"), meta_mes),
    }


def calcular(datos: dict, mes: str, hoy: date, rec_hoy: dict | None = None, en_curso=None) -> dict:
    """Todo lo que muestra la página para el mes: total, bloques con sus
    operadores, día a día (total y por bloque) y transacciones de RBK.
    rec_hoy (recaudo_hoy) reemplaza el recaudo de hoy del mes en curso.
    en_curso: el mes abierto del comité (por defecto, el del calendario)."""
    from contacto import dias_habiles, fin_mes
    if en_curso is None:
        en_curso = mes == hoy.strftime("%Y-%m")
    fin = fin_mes(mes)
    ayer = hoy - timedelta(days=1)
    corte_d = min(ayer, fin)
    corte = corte_d.isoformat()
    # "% C - Ayer" del Looker: un día antes del corte (con el mes ya terminado, hasta el penúltimo día).
    antier = (corte_d - timedelta(days=1)).isoformat() if en_curso else None
    hoy_iso, ayer_iso = hoy.isoformat(), ayer.isoformat()

    cat = {}
    for f in datos["dias"]:
        if f["cat"]:
            cat[(f["o"] or "").upper()] = f["cat"]
    filas_dias = datos["dias"]
    if rec_hoy is not None and mes == hoy.strftime("%Y-%m"):
        filas_dias = _con_recaudo_hoy(filas_dias, rec_hoy, hoy_iso, cat)
    dias = [{**f, "b": bloque(f["o"], f["cat"])} for f in filas_dias]
    metas = [{**m, "b": bloque(m["o"], cat.get((m["o"] or "").upper(), ""))} for m in datos["metas"]]

    def ind(pred_d, pred_m):
        return _indicadores([f for f in dias if pred_d(f)], [m for m in metas if pred_m(m)],
                            corte, antier, hoy_iso, ayer_iso)

    total = ind(lambda f: True, lambda m: True)
    restantes = [d for d in dias_habiles(mes) if d >= hoy] if en_curso else []
    total["dias_restantes"] = len(restantes)
    total["necesario_dia"] = _div(total["falta"], len(restantes)) if restantes else None

    bloques = []
    for bid, nombre in BLOQUES:
        b = ind(lambda f: f["b"] == bid, lambda m: m["b"] == bid)
        ops = sorted({f["o"] for f in dias if f["b"] == bid} | {m["o"] for m in metas if m["b"] == bid})
        operadores = []
        for o in ops:
            io = ind(lambda f: f["o"] == o, lambda m: m["o"] == o)
            if io["meta_mes"] or io["meta_acum"] or io["recaudo"] or io["rec_hoy"]:
                operadores.append({"operador": o, **io})
        if b["meta_mes"] or b["recaudo"] or b["rec_hoy"]:
            bloques.append({"id": bid, "nombre": nombre, **b,
                            "operadores": sorted(operadores, key=lambda x: -(x["meta_acum"] or 0))})

    # Día a día: todos los días del mes hasta hoy, con su meta y su recaudo.
    por_dia = {}
    for f in dias:
        if f["f"] > hoy_iso:
            continue
        d = por_dia.setdefault(f["f"], {"fecha": f["f"], "meta": 0, "rec": 0, "b": {}})
        d["meta"] += f["meta"] or 0
        d["rec"] += f["rec"] or 0
        x = d["b"].setdefault(f["b"], [0, 0])
        x[0] += f["meta"] or 0
        x[1] += f["rec"] or 0
    dias_salida = []
    for fecha in sorted(por_dia):
        d = por_dia[fecha]
        if not d["meta"] and not d["rec"]:
            continue
        dias_salida.append({"fecha": fecha, "meta": d["meta"], "rec": d["rec"], "pct": _div(d["rec"], d["meta"]),
                            "hoy": fecha == hoy_iso, "b": d["b"]})

    # Transacciones RBK (meta y TRX a la fecha, ticket = recaudo / TRX).
    trx = []
    for o in sorted({f["o"] for f in dias if f["b"] == "RBK"}):
        fo = [f for f in dias if f["o"] == o]
        meta_t, n = _suma(fo, "meta_trx", hasta=corte), _suma(fo, "trx", hasta=corte)
        meta_ta, na = (_suma(fo, "meta_trx", hasta=antier), _suma(fo, "trx", hasta=antier)) if antier else (0, 0)
        # Ticket como el Looker: (Recaudo)/(TRX) de cada día, agregado con Media (los días sin TRX o sin recaudo no cuentan).
        por_dia = {}
        for f in fo:
            if f["f"] <= corte:
                x = por_dia.setdefault(f["f"], [0, 0])
                x[0] += f["rec"] or 0
                x[1] += f["trx"] or 0
        tickets = [r / t for r, t in por_dia.values() if t and r]
        trx.append({"operador": o, "meta": meta_t, "trx": n, "pct": _div(n, meta_t),
                    "pct_antier": _div(na, meta_ta) if antier else None,
                    "ticket": sum(tickets) / len(tickets) if tickets else None,
                    "meta_ticket": max((f["meta_ticket"] or 0 for f in fo), default=0) or None,
                    "trx_hoy": _suma([f for f in fo if f["f"] == hoy_iso], "trx")})

    return {"mes": mes, "en_curso": en_curso, "con_hoy": mes == hoy.strftime("%Y-%m"),
            "corte": corte, "antier": antier, "hoy": hoy_iso,
            "fin": fin.isoformat(), "total": total, "bloques": bloques, "dias": dias_salida, "trx": trx,
            "bloques_lista": [[b["id"], b["nombre"]] for b in bloques]}
