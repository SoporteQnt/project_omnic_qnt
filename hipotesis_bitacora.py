"""
hipotesis_bitacora.py — Hipótesis automática de cada campaña para la Bitácora de campañas EstaQ
(jtortiz 14/12/2026: «la hipótesis deberías ponerla tú teniendo en cuenta qué quiero en esa campaña:
si es de RBK, para contacto y se usa la misma consulta de hoy que tuvo 60 contactos, dime el promedio»).

La hipótesis es lo que se espera de la campaña según las veces anteriores que se hizo lo mismo, en los
últimos DIAS_HISTORIA días (hasta ayer). «Lo mismo» se busca en este orden y vale el primero con datos:
  1. la misma consulta (el SQL sin comentarios, espacios ni fechas fijas; solo en el PC que la cargó:
     sale de su historial de Enviar, ivr_cargues);
  2. la misma tarea del Ciclo / Terminator o la misma programación de Omnic;
  3. el mismo nombre sin fecha ni números (PISCINA RBK ANALITICA AM 5 - 14 DIC → PISCINA RBK ANALITICA AM)
     y el mismo tipo (IVR o predictivo);
  4. la misma operación, tipo y etapa (Contactados, Perdidos…), con MIN_CATEGORIA campañas o más.
Se toman las MAX_VECES más recientes. El predictivo se mide por contactos (contactos + recontactos,
las reglas de En vivo y del Tablero); el IVR por positivos (sus contactos quedan en el predictivo al
que los pasa el puente). Lo esperado = la tasa de esas veces × los registros de esta campaña.

Sin Flask: el cliente de BigQuery llega como parámetro.
"""
import hashlib
import re
import threading
import time
from datetime import date, timedelta

import analitica_marcador as am

DIAS_HISTORIA = 30
MAX_VECES = 10
MIN_CATEGORIA = 3
TIPOS_IVR = ("Audio", "Cola", "ColaOpcion")
MESES = ("ENERO|FEBRERO|MARZO|ABRIL|MAYO|JUNIO|JULIO|AGOSTO|SEPTIEMBRE|OCTUBRE|NOVIEMBRE|DICIEMBRE|"
         "ENE|FEB|MAR|ABR|MAY|JUN|JUL|AGO|SEPT|SEP|OCT|NOV|DIC")

_lock = threading.Lock()
_cache = {}   # día → (time.time(), historial)
CACHE_SEG = 6 * 3600   # la historia termina ayer: no cambia en el día


# ─── Reglas puras ────────────────────────────────────────────────────────────

def clave_consulta(sql) -> str:
    """Huella de una consulta: sin comentarios, mayúsculas/espacios ni fechas fijas ('2026-12-14').
    Vacía para las cargas sin consulta propia (Excel, «Ciclo: tarea N»)."""
    s = str(sql or "")
    if not s.strip() or s.strip().lower().startswith("ciclo:"):
        return ""
    s = re.sub(r"--[^\n]*", " ", s)
    s = re.sub(r"/\*.*?\*/", " ", s, flags=re.S)
    s = re.sub(r"'\d{4}-\d{2}-\d{2}(?:[ T][\d:.]+)?'", "'?'", s.lower())
    s = " ".join(s.replace(";", " ").split())
    return hashlib.md5(s.encode("utf-8")).hexdigest()[:12] if s else ""


def nombre_base(nombre) -> str:
    """El nombre sin fecha, meses ni números: lo que se repite de un día a otro."""
    n = am.sin_tildes(nombre).replace("_", " ").replace("-", " ").replace("/", " ")
    n = re.sub(rf"\b({MESES})\b", " ", n)
    n = re.sub(r"\b\d+\b|\d", " ", n)
    return " ".join(n.split())


def es_ivr(tipo) -> bool:
    return str(tipo or "") in TIPOS_IVR or str(tipo or "").lower() in ("audio", "doble_via", "triple_via", "cola", "colaopcion")


def _n(x, dec=0) -> str:
    return f"{x:,.{dec}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _cant(x) -> str:
    """Cantidad esperada: sin decimales desde 10; con uno por debajo (0,4 acuerdos), sin «,0»."""
    t = _n(x, 0 if x >= 10 else 1)
    return t[:-2] if t.endswith(",0") else t


def _pct(x) -> str:
    return _n(x * 100, 1) + " %"


def _dm(f) -> str:
    return f"{f[8:10]}/{f[5:7]}" if f and len(f) >= 10 else ""


def sugerir(historial: list, nueva: dict, recetas: dict = None) -> dict:
    """historial: campañas anteriores [{id, fecha, nombre, tipo, operacion, marcados, positivos, contactos,
    acuerdos}]; nueva: {id, nombre, tipo, operacion, consulta (clave), tarea (clave), registros};
    recetas: {id anterior: {consulta, tarea}}. Devuelve {texto, criterio, n} (texto vacío sin parecidas)."""
    recetas = recetas or {}
    ivr = es_ivr(nueva.get("tipo"))
    previas = [h for h in historial if str(h.get("id")) != str(nueva.get("id")) and es_ivr(h.get("tipo")) == ivr
               and (h.get("marcados") or 0) > 0]
    base = nombre_base(nueva.get("nombre"))
    etapa = am.etapa_por_nombre(nueva.get("nombre"))
    criterios = [
        # Misma consulta y misma etapa: varias campañas leen la misma tabla intermedia con otra base
        # (el 14/12 PISCINA RBK y PERDIDOS RBK tenían el mismo SQL).
        ("la misma consulta", lambda h: nueva.get("consulta") and recetas.get(str(h["id"]), {}).get("consulta") == nueva["consulta"]
         and am.etapa_por_nombre(h.get("nombre")) == etapa, 1),
        ("la misma tarea", lambda h: nueva.get("tarea") and recetas.get(str(h["id"]), {}).get("tarea") == nueva["tarea"], 1),
        ("el mismo nombre", lambda h: len(base) >= 4 and nombre_base(h.get("nombre")) == base, 1),
        (f"campañas {nueva.get('operacion') or ''} · {'IVR' if ivr else 'predictivo'} · {etapa.lower()}",
         lambda h: nueva.get("operacion") and etapa != "Otra" and h.get("operacion") == nueva["operacion"]
         and am.etapa_por_nombre(h.get("nombre")) == etapa, MIN_CATEGORIA),
    ]
    for criterio, cumple, minimo in criterios:
        xs = sorted((h for h in previas if cumple(h)), key=lambda h: h.get("fecha") or "", reverse=True)[:MAX_VECES]
        if len(xs) >= minimo:
            return {"texto": texto(xs, nueva, criterio, ivr), "criterio": criterio, "n": len(xs)}
    return {"texto": "", "criterio": "", "n": 0}


def texto(xs: list, nueva: dict, criterio: str, ivr: bool) -> str:
    k, que = ("positivos", "positivos") if ivr else ("contactos", "contactos")
    marc = sum(h["marcados"] for h in xs)
    tasa = sum(h.get(k) or 0 for h in xs) / marc if marc else 0
    vals = [h.get(k) or 0 for h in xs]
    prom, prom_marc = sum(vals) / len(xs), marc / len(xs)
    acu = sum(h.get("acuerdos") or 0 for h in xs) / len(xs)
    reg = nueva.get("registros") or 0
    esperado = tasa * reg if reg else prom
    acu_esp = (sum(h.get("acuerdos") or 0 for h in xs) / marc * reg) if reg and marc else acu
    fechas = sorted(h.get("fecha") or "" for h in xs)
    if len(xs) == 1:
        antes = (f"La vez anterior con {criterio} ({_dm(fechas[0])}) dio {_n(prom)} {que} y {_cant(acu)} acuerdos "
                 f"sobre {_n(prom_marc)} marcados.")
    else:
        antes = (f"Según {len(xs)} veces con {criterio} ({_dm(fechas[0])}–{_dm(fechas[-1])}): {_n(prom)} {que} en promedio "
                 f"(de {_n(min(vals))} a {_n(max(vals))}) y {_cant(acu)} acuerdos sobre {_n(prom_marc)} marcados.")
    return (f"Se esperan ~{_cant(esperado)} {que} ({_pct(tasa)} de lo marcado) y ~{_cant(acu_esp)} acuerdos"
            f"{f' para {_n(reg)} registros' if reg else ''}. {antes}")


# ─── BigQuery ────────────────────────────────────────────────────────────────

def historial(client, hoy: date) -> list:
    """Campañas de los últimos DIAS_HISTORIA días hasta ayer, con lo que marcaron y generaron (las cifras
    del Tablero: dashboard_marcador y resultados_marcador) y su operación (la de la mayoría de sus clientes)."""
    with _lock:
        g = _cache.get(hoy)
        if g and time.time() - g[0] < CACHE_SEG:
            return g[1]
    import dashboard_marcador as dm
    import resultados_marcador as rm
    desde, hasta = hoy - timedelta(days=DIAS_HISTORIA), hoy - timedelta(days=1)
    dash = dm.obtener_dashboard(client, desde, hasta)
    res = rm.obtener_resultados(client, desde, hasta, hoy).get("por_campana") or {}
    ops = am.operaciones_campanas(client, desde, hasta, hoy)
    salida = []
    for c in dash.get("campanas") or []:
        if c.get("tipo") == "Agente":
            continue
        i = str(c["campana_id"])
        r = res.get(i) or {}
        salida.append({"id": i, "fecha": str(c.get("fecha") or "")[:10], "nombre": c.get("nombre") or "",
                       "tipo": c.get("tipo") or "", "operacion": (ops.get(i) or {}).get("operacion") or "",
                       "marcados": c.get("marcados") or 0, "positivos": c.get("positivos_ivr") or 0,
                       "contactos": (r.get("contactos") or 0) + (r.get("recontactos") or 0),
                       "acuerdos": r.get("acuerdos") or 0})
    with _lock:
        _cache[hoy] = (time.time(), salida)
    return salida


def recetas_cargues(filas) -> dict:
    """{campaña: {consulta, tarea}} del historial de Enviar de este PC (campana_id, consulta_sql,
    programacion_id): la consulta y, si vino de una programación, cuál."""
    out = {}
    for cid, sql, prog in filas:
        if cid:
            x = out.setdefault(str(cid), {"consulta": "", "tarea": ""})
            x["consulta"] = x["consulta"] or clave_consulta(sql)
            x["tarea"] = x["tarea"] or (f"programacion:{prog}" if prog else "")
    return out
