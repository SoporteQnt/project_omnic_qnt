"""
sin_tipificar_correo.py — Correo automático con los clientes «Sin tipificar» (pasaron a asesor en
el marcador y no tienen gestión después de la llamada) por franja horaria (jtortiz 23/11/2026).

  - Franja de la mañana: llamadas de 07:00 a 12:00 → sale el mismo día a las 12:15.
  - Franja de la tarde:  llamadas de 12:00 a 18:00 → sale al día siguiente a las 07:00.
  Las de la mañana salen 15 min después del corte porque la gestión llega a BigQuery
  (qnt_GestionOportunidad) con 5–10 min de atraso: a las 12:00 en punto las últimas llamadas
  saldrían sin tipificar aunque sí lo estén.
  - Solo campañas de la operación MANTENIMIENTO (filtro de operación del Tablero) y va a
    egrivera@qnt.com.co. bitacora.avisos.sin_tipificar de config.json lo cambia:
      {"activo": true, "para": [...], "cc": [...], "operacion": "G:MANTENIMIENTO"}
  - Excel = el mismo de Tipificación › Sin tipificar (tipificacion_marcador.excel_clientes):
    Contacto__c, teléfonos sin tutela ni lista negra, campaña, llamada y agentes. Nunca SQL.
  - Si falla (BigQuery o el correo) se reintenta cada REINTENTO hasta INTENTOS veces; después
    va una alerta solo a Analítica (resumen_lideres.ALERTAS), nunca a la líder.
  - Con bitacora.avisos.enviar_a_lideres = false (prueba) va solo a bitacora.avisos.para.
  - Si el servidor estuvo apagado, una franja pendiente sale hasta VENTANA después de su hora;
    más tarde ya no (no se mandan correos viejos).

Registro: logs/avisos_campanas/sin_tipificar/estado.json ({"AAAA-MM-DD|manana": {...}}).
Sin Flask: el cliente de BigQuery, la configuración y la hora llegan como parámetros.
"""
import json
import logging
import threading
from datetime import date, datetime, time, timedelta
from html import escape
from pathlib import Path

import resumen_lideres as rl

CARPETA = Path(__file__).resolve().parent / "logs" / "avisos_campanas" / "sin_tipificar"
PARA = ["egrivera@qnt.com.co"]
OPERACION = "G:MANTENIMIENTO"
# (clave, nombre, inicio, fin, días después del día de la franja en que sale, hora de salida)
FRANJAS = [
    ("manana", "mañana", time(7), time(12), 0, time(12, 15)),
    ("tarde", "tarde", time(12), time(18), 1, time(7, 0)),
]
VENTANA = timedelta(hours=6)       # después de su hora, la franja aún sale (servidor apagado)
REINTENTO = timedelta(minutes=10)  # cada lectura escanea ~1,6 GB: no se reintenta cada minuto
INTENTOS = 3

_lock = threading.Lock()


# ─── Configuración ───────────────────────────────────────────────────────────

def leer_config(config: dict) -> dict:
    a = ((config or {}).get("bitacora") or {}).get("avisos") or {}
    s = a.get("sin_tipificar") or {}
    limpiar = lambda v: [c.strip() for c in v or [] if str(c).strip()]
    return {"activo": bool(a.get("activo")) and bool(s.get("activo", True)),
            "enviar_a_lideres": bool(a.get("enviar_a_lideres", True)),
            "prueba_para": limpiar(a.get("para")),
            "para": limpiar(s.get("para")) or list(PARA), "cc": limpiar(s.get("cc")),
            "operacion": str(s.get("operacion") if s.get("operacion") is not None else OPERACION),
            "alertas": limpiar((a.get("resumen") or {}).get("alertas")) or list(rl.ALERTAS),
            "firma": rl.FIRMA}


def destinatarios(cfg: dict) -> tuple:
    if not cfg["enviar_a_lideres"]:
        return list(cfg["prueba_para"]), []
    return list(cfg["para"]), list(cfg["cc"])


# ─── Franjas ─────────────────────────────────────────────────────────────────

def franjas_listas(ahora: datetime, estado: dict) -> list:
    """[(clave, dia, franja)] que ya deben salir: pasó su hora (y no VENTANA), no salieron, no
    se dieron por fallidas y, si fallaron, ya pasó REINTENTO desde el último intento."""
    salen = []
    for atras in (0, 1, 2):
        dia = ahora.date() - timedelta(days=atras)
        for f in FRANJAS:
            sale = datetime.combine(dia + timedelta(days=f[4]), f[5])
            if not (sale <= ahora < sale + VENTANA):
                continue
            clave = f"{dia.isoformat()}|{f[0]}"
            e = estado.get(clave) or {}
            if e.get("enviado") or e.get("fallido"):
                continue
            ultimo = e.get("ultimo_intento")
            if ultimo and ahora < datetime.fromisoformat(ultimo) + REINTENTO:
                continue
            salen.append((clave, dia, f))
    return salen


def periodo(dia: date, f) -> str:
    return f"{dia:%d/%m/%Y} de {f[2]:%H:%M} a {f[3]:%H:%M} (franja de la {f[1]})"


# ─── Textos (sin consultas) ──────────────────────────────────────────────────

def _n(v) -> str:
    return f"{int(v or 0):,}".replace(",", ".")


def asunto(dia: date, f, n: int) -> str:
    return f"Analítica · Clientes sin tipificar · {dia:%d/%m/%Y} franja de la {f[1]} ({f[2]:%H:%M}–{f[3]:%H:%M}) · {_n(n)}"


def _intro(dia: date, f, datos: dict) -> str:
    if datos["filas"]:
        return (f"Adjunto los clientes de las campañas de Mantenimiento que pasaron a asesor el {periodo(dia, f)} "
                "y no tienen gestión después de la llamada (Sin tipificar).")
    return (f"En las campañas de Mantenimiento no hubo clientes sin tipificar con teléfono para volver a llamar "
            f"el {periodo(dia, f)}: todos los que pasaron a asesor tienen gestión después de la llamada.")


def _resumen(datos: dict) -> list:
    n, sin_tel = len(datos["filas"]), datos["sin_telefono"]
    lineas = [f"Clientes sin tipificar con teléfono para volver a llamar: {_n(n)}."] if n else []
    if sin_tel:
        lineas.append(f"Otros {_n(sin_tel)} no van en el archivo porque sus teléfonos tienen tutela o están en lista negra.")
    return lineas


def texto(dia: date, f, datos: dict, cfg: dict, para_real: list) -> str:
    saludo = "Buenos días." if f[0] == "tarde" else "Buenas tardes."
    t = [saludo, "", _intro(dia, f, datos)]
    t += [""] + _resumen(datos) if _resumen(datos) else []
    if datos["filas"]:
        t += ["", "El archivo trae la campaña, la hora de la llamada y el agente que la atendió."]
    if not cfg["enviar_a_lideres"]:
        t += ["", f"(Prueba: le llegaría a {', '.join(para_real)})"]
    t += ["", "Quedo atenta a cualquier duda o comentario.", "", "Saludos cordiales,", cfg["firma"]]
    return "\n".join(t)


def html(dia: date, f, datos: dict, cfg: dict, para_real: list) -> str:
    p = "<p style='margin:0 0 12px'>"
    saludo = "Buenos días." if f[0] == "tarde" else "Buenas tardes."
    cuerpo = "".join(f"{p}{escape(l)}</p>" for l in _resumen(datos))
    extra = (f"{p}El archivo trae la campaña, la hora de la llamada y el agente que la atendió.</p>"
             if datos["filas"] else "")
    prueba = (f"{p}<i style='color:#b54708'>Prueba: le llegaría a {escape(', '.join(para_real))}</i></p>"
              if not cfg["enviar_a_lideres"] else "")
    return ("<!doctype html><html><head><meta charset='utf-8'></head>"
            "<body style=\"font-family:'Segoe UI',Roboto,Arial,sans-serif;font-size:14px;color:#101828;line-height:1.5\">"
            f"{p}{saludo}</p>{p}{escape(_intro(dia, f, datos))}</p>"
            f"{cuerpo}{extra}{prueba}{p}Quedo atenta a cualquier duda o comentario.</p>"
            f"<p style='margin:0'>Saludos cordiales,<br>{escape(cfg['firma'])}</p></body></html>")


# ─── Registro ────────────────────────────────────────────────────────────────

def leer_estado() -> dict:
    try:
        return json.loads((CARPETA / "estado.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _anotar(clave: str, **campos) -> None:
    with _lock:
        estado = leer_estado()
        estado.setdefault(clave, {}).update(campos)
        # Solo se guardan los últimos 30 días.
        limite = (date.today() - timedelta(days=30)).isoformat()
        estado = {k: v for k, v in estado.items() if k.split("|")[0] >= limite}
        CARPETA.mkdir(parents=True, exist_ok=True)
        tmp = CARPETA / "estado.json.tmp"
        tmp.write_text(json.dumps(estado, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(CARPETA / "estado.json")


# ─── Envío ───────────────────────────────────────────────────────────────────

def _enviar_franja(client, config: dict, cfg: dict, dia: date, f, ahora: datetime, enviar_fn) -> str:
    import tipificacion_marcador as tm
    alcance = tm.Alcance(operacion=cfg["operacion"])
    inicio, fin = datetime.combine(dia, f[2]), datetime.combine(dia, f[3])
    datos = tm.leer_clientes(client, alcance, dia, dia, "", "", True, franja=(inicio, fin))
    para, cc = destinatarios(cfg)
    if not para:
        raise ValueError("No hay destinatarios para el correo de Sin tipificar")
    adjuntos = []
    if datos["filas"]:
        excel = tm.excel_clientes(datos, alcance, dia, dia, "", "", True, periodo=periodo(dia, f))
        adjuntos.append((f"sin_tipificar_mantenimiento_{dia.isoformat()}_{f[0]}.xlsx", excel))
        CARPETA.mkdir(parents=True, exist_ok=True)
        (CARPETA / adjuntos[0][0]).write_bytes(excel)
    para_real = cfg["para"] + cfg["cc"]
    enviar_fn(config.get("gmail") or {}, para, cc, asunto(dia, f, len(datos["filas"])),
              texto(dia, f, datos, cfg, para_real), html(dia, f, datos, cfg, para_real), adjuntos)
    return f"{len(datos['filas'])} clientes → {', '.join(para + cc)}"


def revisar(client, config: dict, ahora: datetime, enviar_fn=rl.enviar) -> list:
    """Envía las franjas que ya deben salir. Devuelve qué hizo (para el log)."""
    cfg = leer_config(config)
    if not cfg["activo"]:
        return []
    hecho = []
    for clave, dia, f in franjas_listas(ahora, leer_estado()):
        intentos = int((leer_estado().get(clave) or {}).get("intentos") or 0) + 1
        try:
            resultado = _enviar_franja(client, config, cfg, dia, f, ahora, enviar_fn)
            _anotar(clave, enviado=f"{ahora:%Y-%m-%d %H:%M:%S}", intentos=intentos, resultado=resultado)
            hecho.append(f"{periodo(dia, f)}: {resultado}")
        except Exception as exc:
            logging.getLogger(__name__).exception("Correo Sin tipificar %s: intento %s falló", clave, intentos)
            motivo = rl.motivo_seguro(str(exc))
            _anotar(clave, intentos=intentos, ultimo_intento=ahora.isoformat(timespec="seconds"), error=motivo)
            if intentos < INTENTOS:
                hecho.append(f"{periodo(dia, f)}: falló (intento {intentos} de {INTENTOS}, se reintenta): {motivo}")
                continue
            _anotar(clave, fallido=True)
            hecho.append(f"{periodo(dia, f)}: falló {INTENTOS} veces, aviso a Analítica: {motivo}")
            try:
                t = (f"El correo de clientes Sin tipificar del {periodo(dia, f)} no salió después de {INTENTOS} "
                     f"intentos (le llegaría a {', '.join(cfg['para'] + cfg['cc'])}).\n\nMotivo: {motivo}\n\n"
                     "El detalle está en el log de Omnic.")
                enviar_fn(config.get("gmail") or {}, cfg["alertas"], [],
                          f"Omnic · No salió el correo de Sin tipificar · {dia:%d/%m/%Y} {f[1]}", t,
                          f"<p>{escape(t).replace(chr(10), '<br>')}</p>", [])
            except Exception as exc2:
                hecho.append(f"tampoco salió la alerta a Analítica: {rl.motivo_seguro(str(exc2))}")
    return hecho
