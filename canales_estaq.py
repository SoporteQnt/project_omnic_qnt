"""
canales_estaq.py — Canales usados de EstaQ en vivo, con alerta al llegar al tope
(Marcador › Canales en vivo, /ivr/canales; bcrodriguez 14/12/2026).

Fuente: EstaQ › Extensiones › Canales Usados (canalesActivos.php), solo lectura:
  ?ajax=historical (POST, con csrf_token)  canales simultáneos minuto a minuto del día
                                           [{contexto, maximo, promedio, chartData: [{x, y}]}]
  ?ajax=realtime   (GET)                   canales de este instante por troncal/extensión
                                           (general) y por campaña (campaigns)

Lectura cada minuto (job canales_estaq en app.py, solo con config.json canales_estaq.activo)
o, sin job, al abrir la página (nunca más de una por minuto). Toma SESION_UNICA sin esperar:
si hay una carga a EstaQ en curso, ese minuto se salta (nunca corta una carga).

Alerta: canales ≥ umbral (canales_estaq.umbral, 430 por defecto) en el minuto más reciente o
en el instante → la página suena, muestra el aviso y una notificación del navegador; queda en
el log de actividad (una vez cada 10 min mientras siga arriba).

Sin Flask: se puede probar con un cliente falso.
"""
import re
import threading
import time
from datetime import datetime

UMBRAL_DEFECTO = 430
MIN_SEG = 55              # no leer EstaQ más de una vez por minuto
REPETIR_ALERTA_SEG = 600

_lock = threading.Lock()
_estado = {"leido": 0.0, "datos": None, "error": None, "ultima_alerta": 0.0}
_cliente = {"c": None}


def leer_config(config: dict) -> dict:
    c = (config or {}).get("canales_estaq") or {}
    return {"activo": bool(c.get("activo", False)), "umbral": int(c.get("umbral") or UMBRAL_DEFECTO)}


# ─── Reglas puras ────────────────────────────────────────────────────────────

def por_hora(serie: list) -> list:
    """[{x:'AAAA-MM-DD HH:MM:SS', y}] → [{hora, maximo, promedio, minutos, minuto_max}]."""
    g = {}
    for p in serie:
        g.setdefault(p["x"][11:13], []).append(p)
    out = []
    for h, ps in sorted(g.items()):
        top = max(ps, key=lambda p: p["y"])
        out.append({"hora": f"{h}:00", "maximo": top["y"], "minuto_max": top["x"][11:16],
                    "promedio": round(sum(p["y"] for p in ps) / len(ps), 1), "minutos": len(ps)})
    return out


def armar(historico: list, tiempo_real: dict, umbral: int, ahora: datetime) -> dict:
    rep = (historico or [{}])[0] if historico else {}
    serie = [{"x": p["x"], "y": int(p["y"])} for p in rep.get("chartData") or []]
    general = (tiempo_real or {}).get("general") or []
    instante = sum(int(x.get("total") or 0) for x in general) if tiempo_real else None
    ultimo = serie[-1] if serie else None
    actual = max([v for v in [instante, ultimo and ultimo["y"]] if v is not None], default=None)
    sobre = [p for p in serie if p["y"] >= umbral]
    return {
        "umbral": umbral, "actual": actual, "instante": instante, "ultimo_minuto": ultimo,
        "maximo": rep.get("maximo"), "promedio": rep.get("promedio"), "serie": serie, "por_hora": por_hora(serie),
        "minutos_sobre_umbral": len(sobre), "primer_sobre_umbral": sobre[0]["x"][11:16] if sobre else None,
        "alerta": actual is not None and actual >= umbral,
        "campanas": sorted((tiempo_real or {}).get("campaigns") or [], key=lambda c: -int(c.get("total") or 0)),
        "canales": general, "leido": ahora.strftime("%Y-%m-%d %H:%M:%S"),
    }


# ─── EstaQ ───────────────────────────────────────────────────────────────────

def _leer_estaq(dia: str):
    """(historico, tiempo_real) de canalesActivos.php. Reusa la sesión; si EstaQ la cerró, entra otra vez."""
    from services.estaq_service import EstaqClient, decodificar_pagina
    for intento in (1, 2):
        c = _cliente["c"]
        if c is None:
            c = _cliente["c"] = EstaqClient()
        c._asegurar_login()
        pagina = decodificar_pagina(c.session.get(c._url("canalesActivos.php"), timeout=30).content)
        tok = re.search(r'name="csrf_token" value="([^"]+)"', pagina)
        if not tok:   # nos mandó al login: la sesión venció o se abrió en otro lado
            _cliente["c"] = None
            continue
        h = c.session.post(c._url("canalesActivos.php?ajax=historical"), timeout=60, data={
            "csrf_token": tok.group(1), "FechaInicial": dia, "FechaFinal": dia,
            "tipollamadas": "TODAS", "context": "NO", "Canal": ""})
        rt = c.session.get(c._url("canalesActivos.php?ajax=realtime"), timeout=30)
        try:
            return h.json(), rt.json()
        except ValueError:
            _cliente["c"] = None
    raise RuntimeError("EstaQ no devolvió los canales usados (¿sesión cerrada?)")


def leer(umbral: int, ahora: datetime, forzar: bool = False, leer_fn=_leer_estaq, avisar=None) -> dict:
    """Estado actual (caché de ~1 min). avisar(texto) se llama al cruzar el umbral (cada 10 min)."""
    from services.estaq_service import SESION_UNICA
    with _lock:
        if not forzar and _estado["datos"] and time.time() - _estado["leido"] < MIN_SEG:
            return {**_estado["datos"], "error": _estado["error"]}
        _estado["leido"] = time.time()   # aunque falle: no reintentar en cada petición
    if not SESION_UNICA.acquire(timeout=5):   # carga a EstaQ en curso: no se corta
        with _lock:
            _estado["error"] = "EstaQ ocupado con una carga: se muestra la última lectura"
            return {**(_estado["datos"] or {}), "error": _estado["error"]}
    try:
        historico, tiempo_real = leer_fn(ahora.strftime("%Y-%m-%d"))
        datos = armar(historico, tiempo_real, umbral, ahora)
        error = None
    except Exception as e:
        with _lock:
            _estado["error"] = f"No se pudo leer EstaQ: {e}"
            return {**(_estado["datos"] or {}), "error": _estado["error"]}
    finally:
        SESION_UNICA.release()
    with _lock:
        _estado.update(datos=datos, error=error)
        if datos["alerta"] and time.time() - _estado["ultima_alerta"] >= REPETIR_ALERTA_SEG:
            _estado["ultima_alerta"] = time.time()
            if avisar:
                avisar(f"🚨 Canales EstaQ: {datos['actual']} en uso (tope {umbral})")
    return {**datos, "error": None}
