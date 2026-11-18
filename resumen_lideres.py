"""
resumen_lideres.py — Un correo por líder con las campañas que cargaron las programaciones del
marcador en un mismo turno (jtortiz 18/11/2026).

Antes cada campaña cargada mandaba su propio correo (aviso_campanas.aviso_omnic) y el líder se
sacaba de las palabras del nombre. Ahora, para las programaciones del marcador a su hora:

  - El líder sale del SKILL de la campaña (ColaDestino de la programación), no del nombre:
    SKILLS más bitacora.avisos.resumen.skills de config.json, que reemplaza o agrega skills.
    El primer correo de la lista va en Para y los demás en CC.
  - Un solo correo por líder y turno con la descripción de cada campaña. La MAÑANA (turnos
    hasta las 11:59) es un solo turno: todas se preparan al abrir el horario de contacto
    (06:50 entre semana, _ivr_adelanto en app.py), cada campaña marca desde su propia hora y
    el correo sale a la apertura (07:00) con todas. Después de las 12:00, uno por turno.
    ("Descripción para el correo" de la programación; si está vacía, el nombre de la campaña)
    y un Excel por campaña (Contacto__c y teléfonos, lo mismo que el correo de antes).
  - Sale a la hora del turno (las programaciones se preparan antes, IVR_ANTICIPO) cuando ya
    terminaron todas las del turno de ese líder; si alguna sigue pendiente (p. ej. esperando su
    reintento), sale a los ESPERA_MAX con lo que haya.
  - Lo que no cargó NUNCA va al líder: va en otro correo a Analítica (ALERTAS). Ninguna
    consulta SQL va en los correos ni en los Excel (motivo_seguro corta el error donde empieza SQL).
  - Con bitacora.avisos.enviar_a_lideres = false (prueba) va solo a bitacora.avisos.para y el
    correo dice a quién le habría llegado.

Lo que no entra aquí sigue con el correo de antes (aviso_campanas): cargas desde la pantalla,
Iniciar ahora / Reenviar fuera de su turno, vueltas de "cada N minutos" y skills sin líder.

Registro del día: logs/avisos_campanas/resumen/<día>/estado.json (+ los Excel de ese día).
Sin Flask: la configuración, la hora y quién falta por cargar llegan como parámetros.
"""
import json
import re
import smtplib
import threading
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from html import escape
from pathlib import Path

CARPETA = Path(__file__).resolve().parent / "logs" / "avisos_campanas" / "resumen"
ESPERA_MAX = timedelta(minutes=30)   # después del turno sale con lo que haya

SATELITES = ["ccarreno@qnt.com.co", "amorteguib@qnt.com.co"]
RBK_RECAUDO = ["hgordillo@qnt.com.co", "crsicua@qnt.com.co"]
# skill → etiqueta del correo y correos (el primero en Para, los demás en CC). jtortiz 18/11/2026.
SKILLS = {
    "9028": {"etiqueta": "MAN", "correos": ["egrivera@qnt.com.co"]},          # MANTENIMIENTO APOYO
    "9029": {"etiqueta": "JUD", "correos": ["kjrozo@qnt.com.co"]},            # EXTRAMONTOS JUD
    "9047": {"etiqueta": "COBRO", "correos": SATELITES},
    "9075": {"etiqueta": "AVALOGIC", "correos": SATELITES},
    "9008": {"etiqueta": "SATÉLITES", "correos": SATELITES},                  # satélite general
    "9020": {"etiqueta": "RBK", "correos": RBK_RECAUDO},
    "9021": {"etiqueta": "RECAUDO", "correos": RBK_RECAUDO},
}
FIRMA = "Analítica · QNT"
# Lo que no cargó NO va al líder: va a Analítica (jtortiz 18/11/2026). bitacora.avisos.resumen.alertas lo cambia.
ALERTAS = ["jtortiz@qnt.com.co", "jcdelgadillo@qnt.com.co", "bcrodriguez@qnt.com.co"]

_lock = threading.Lock()


# ─── Configuración ───────────────────────────────────────────────────────────

def leer_config(config: dict) -> dict:
    """bitacora.avisos (activo, para, enviar_a_lideres) + bitacora.avisos.resumen
    (activo, skills {skill: {etiqueta, correos}}, firma)."""
    a = ((config or {}).get("bitacora") or {}).get("avisos") or {}
    r = a.get("resumen") or {}
    skills = {k: dict(v) for k, v in SKILLS.items()}
    for skill, v in (r.get("skills") or {}).items():
        v = v or {}
        skills[str(skill).strip()] = {"etiqueta": str(v.get("etiqueta") or skill).strip(),
                                      "correos": [c.strip() for c in v.get("correos") or [] if str(c).strip()]}
    return {"activo": bool(a.get("activo")) and bool(r.get("activo", True)),
            "enviar_a_lideres": bool(a.get("enviar_a_lideres", True)),
            "para": [c.strip() for c in a.get("para") or [] if str(c).strip()],
            "skills": skills, "firma": str(r.get("firma") or FIRMA),
            "alertas": [c.strip() for c in (r.get("alertas") or ALERTAS) if str(c).strip()]}


def lider_de_skill(cfg: dict, skill) -> dict:
    """{etiqueta, clave, correos} del skill, o None si no tiene líder (sigue el correo de antes)."""
    s = cfg["skills"].get(str(skill or "").strip())
    if not s or not s["correos"]:
        return None
    return {"etiqueta": s["etiqueta"], "clave": s["correos"][0].lower(), "correos": list(s["correos"])}


def destinatarios(cfg: dict, correos: list) -> tuple:
    """(para, cc). En prueba (enviar_a_lideres = false) todo va a bitacora.avisos.para."""
    if not cfg["enviar_a_lideres"]:
        return list(cfg["para"]), []
    return correos[:1], correos[1:]


# ─── Textos ──────────────────────────────────────────────────────────────────

def _minutos(turno: str) -> int:
    h, m = (turno or "00:00").split(":")[:2]
    return int(h) * 60 + int(m)


def franja(turno: str) -> str:
    m = _minutos(turno)
    return "mañana" if m < 12 * 60 else ("tarde" if m < 18 * 60 else "noche")


def saludo(turno: str) -> str:
    return "Buenos días." if _minutos(turno) < 12 * 60 else "Buenas tardes."


def _n(v) -> str:
    return f"{int(v or 0):,}".replace(",", ".")


def asunto(dia: date, turno: str, grupo: dict) -> str:
    etiquetas = []
    for c in grupo["campanas"]:
        if c["etiqueta"] not in etiquetas:
            etiquetas.append(c["etiqueta"])
    return (f"Analítica · Campañas del {dia:%d/%m/%Y} · franja de la {franja(turno)} ({turno})"
            + (f" · {', '.join(etiquetas)}" if etiquetas else ""))


def _ordenar(grupo: dict) -> dict:
    return {**grupo, "campanas": sorted(grupo["campanas"], key=lambda c: (c.get("hora") or "", c["nombre"]))}


def _lineas(grupo: dict) -> list:
    return [f"{c['etiqueta']}: {c['descripcion'] or c['nombre']}" for c in grupo["campanas"]]


def texto(dia: date, turno: str, grupo: dict, cfg: dict) -> str:
    t = [saludo(turno), "", "Espero que tenga un excelente día.", "",
         f"Adjunto la descripción de las campañas correspondientes al día de hoy, {dia:%d/%m/%Y}, "
         f"para la franja de la {franja(turno)}:", ""]
    t += [f"  - {l}" for l in _lineas(grupo)]
    if grupo["campanas"]:
        t += ["", "Campañas cargadas en el marcador:"]
        t += [f"  - {c['nombre']} (EstaQ {c['campana_id']}, marca desde las {c.get('hora') or turno}): "
              f"{_n(c['registros'])} registros" for c in grupo["campanas"]]
    if not cfg["enviar_a_lideres"]:
        t += ["", f"(Prueba: le llegaría a {', '.join(grupo['correos'])})"]
    t += ["", "Quedo atenta a cualquier duda o comentario.", "", "Saludos cordiales,", cfg["firma"]]
    return "\n".join(t)


def html(dia: date, turno: str, grupo: dict, cfg: dict) -> str:
    p = "<p style='margin:0 0 12px'>"
    lis = "".join(f"<li><b>{escape(c['etiqueta'])}:</b> {escape(c['descripcion'] or c['nombre'])}</li>"
                  for c in grupo["campanas"])
    tabla = "".join(f"<tr><td style='padding:4px 12px 4px 0'>{escape(c['nombre'])}</td>"
                    f"<td style='padding:4px 12px 4px 0;color:#667085'>EstaQ {escape(str(c['campana_id']))} · "
                    f"marca desde las {escape(c.get('hora') or turno)}</td>"
                    f"<td style='padding:4px 0;text-align:right'>{_n(c['registros'])} registros</td></tr>"
                    for c in grupo["campanas"])
    prueba = (f"{p}<i style='color:#b54708'>Prueba: le llegaría a {escape(', '.join(grupo['correos']))}</i></p>"
              if not cfg["enviar_a_lideres"] else "")
    return ("<!doctype html><html><head><meta charset='utf-8'></head>"
            "<body style=\"font-family:'Segoe UI',Roboto,Arial,sans-serif;font-size:14px;color:#101828;line-height:1.5\">"
            f"{p}{escape(saludo(turno))}</p>{p}Espero que tenga un excelente día.</p>"
            f"{p}Adjunto la descripción de las campañas correspondientes al día de hoy, <b>{dia:%d/%m/%Y}</b>, "
            f"para la franja de la {escape(franja(turno))}:</p>"
            + (f"<ul style='margin:0 0 12px'>{lis}</ul>" if lis else "")
            + (f"<table style='border-collapse:collapse;font-size:12px;margin:0 0 12px'>{tabla}</table>" if tabla else "")
            + prueba
            + f"{p}Quedo atenta a cualquier duda o comentario.</p>"
            f"<p style='margin:0'>Saludos cordiales,<br>{escape(cfg['firma'])}</p></body></html>")


# ─── Alerta interna: lo que no cargó (nunca al líder) ─────────────────────────

_SQL = re.compile(r"\b(SELECT|WITH|FROM|WHERE|INSERT|UPDATE|DELETE|MERGE|JOIN)\b|`", re.IGNORECASE)


def motivo_seguro(motivo: str) -> str:
    """El motivo sin la consulta: un error de BigQuery puede citar el SQL y ninguna consulta
    va en un correo (jtortiz 18/11/2026). Se corta donde empieza algo que parezca SQL."""
    texto = " ".join(str(motivo or "").split())
    m = _SQL.search(texto)
    if m:
        texto = texto[:m.start()].rstrip(" :;,.-(") + " (error en la consulta; el detalle está en el log de Omnic)"
    return texto[:250] or "sin detalle"


def texto_alerta(dia: date, turno: str, grupo: dict) -> str:
    t = [f"Programaciones del marcador del {dia:%d/%m/%Y} ({turno}) que no cargaron "
         f"(líder: {', '.join(grupo['correos'])}):", ""]
    t += [f"  - {f['etiqueta']}: {f['nombre']} — {motivo_seguro(f['motivo'])}" for f in grupo["fallas"]]
    t += ["", ("Al líder le llegó el correo con " + ", ".join(c["nombre"] for c in grupo["campanas"]) + ".")
          if grupo["campanas"] else "Al líder no le llegó correo: ninguna campaña de este turno cargó.",
          "", "Revísalas en Programaciones › General de Omnic."]
    return "\n".join(t)


def html_alerta(dia: date, turno: str, grupo: dict) -> str:
    lis = "".join(f"<li><b>{escape(f['etiqueta'])}:</b> {escape(f['nombre'])} — "
                  f"<span style='color:#b42318'>{escape(motivo_seguro(f['motivo']))}</span></li>" for f in grupo["fallas"])
    lider = (("Al líder le llegó el correo con " + escape(", ".join(c["nombre"] for c in grupo["campanas"])) + ".")
             if grupo["campanas"] else "<b>Al líder no le llegó correo:</b> ninguna campaña de este turno cargó.")
    return ("<!doctype html><html><head><meta charset='utf-8'></head>"
            "<body style=\"font-family:'Segoe UI',Roboto,Arial,sans-serif;font-size:14px;color:#101828;line-height:1.5\">"
            f"<p>Programaciones del marcador del <b>{dia:%d/%m/%Y}</b> ({escape(turno)}) que no cargaron "
            f"(líder: {escape(', '.join(grupo['correos']))}):</p><ul>{lis}</ul><p>{lider}</p>"
            "<p style='color:#667085'>Revísalas en Programaciones › General de Omnic.</p></body></html>")


# ─── Registro del día ────────────────────────────────────────────────────────

def _carpeta(dia: date) -> Path:
    return CARPETA / f"{dia:%Y-%m-%d}"


def leer(dia: date) -> dict:
    """{"grupos": {"HH:MM|lider": {turno, clave, correos, campanas, fallas, enviado}}}."""
    try:
        return json.loads((_carpeta(dia) / "estado.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"grupos": {}}


def _guardar(dia: date, datos: dict) -> None:
    carpeta = _carpeta(dia)
    carpeta.mkdir(parents=True, exist_ok=True)
    tmp = carpeta / "estado.json.tmp"
    tmp.write_text(json.dumps(datos, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(carpeta / "estado.json")


def _grupo(datos: dict, turno: str, lider: dict, desde: str = None, hasta: str = None) -> dict:
    """turno = hora a la que sale el correo; desde/hasta = horas de las programaciones que junta
    (la mañana: 00:00–11:59; si no, solo las de ese turno)."""
    clave = f"{turno}|{lider['clave']}"
    return datos["grupos"].setdefault(clave, {"turno": turno, "desde": desde or turno, "hasta": hasta or turno,
                                              "clave": lider["clave"], "correos": lider["correos"],
                                              "campanas": [], "fallas": [], "enviado": None})


def ya_enviado(dia: date, turno: str, lider: dict) -> bool:
    """El correo de ese turno y líder ya salió: una carga que llega tarde (p. ej. un reintento
    después de ESPERA_MAX) va con el correo de antes, para no perderla."""
    g = leer(dia)["grupos"].get(f"{turno}|{lider['clave']}")
    return bool(g and g.get("enviado"))


def registrar_carga(dia: date, turno: str, lider: dict, prog_id, nombre: str, campana_id, descripcion: str,
                    registros: int, excel: bytes, hora: str = None, desde: str = None, hasta: str = None) -> None:
    """Una campaña cargada por una programación a su turno: entra al correo de su líder."""
    with _lock:
        datos = leer(dia)
        g = _grupo(datos, turno, lider, desde, hasta)
        archivo = (re.sub(r"[^\w-]+", "_", f"{lider['etiqueta']}_{nombre}").strip("_")[:70] + f"_{campana_id}.xlsx")
        _carpeta(dia).mkdir(parents=True, exist_ok=True)
        (_carpeta(dia) / archivo).write_bytes(excel)
        g["fallas"] = [f for f in g["fallas"] if str(f["prog_id"]) != str(prog_id)]
        g["campanas"] = [c for c in g["campanas"] if str(c["prog_id"]) != str(prog_id)]
        g["campanas"].append({"prog_id": str(prog_id), "nombre": nombre, "campana_id": str(campana_id),
                              "etiqueta": lider["etiqueta"], "descripcion": (descripcion or "").strip(),
                              "registros": int(registros or 0), "archivo": archivo,
                              "hora": hora or turno})
        _guardar(dia, datos)


def registrar_falla(dia: date, turno: str, lider: dict, prog_id, nombre: str, motivo: str,
                    desde: str = None, hasta: str = None) -> None:
    """Una programación del turno que no cargó (ya sin reintento): el correo lo dice."""
    with _lock:
        datos = leer(dia)
        g = _grupo(datos, turno, lider, desde, hasta)
        if any(str(c["prog_id"]) == str(prog_id) for c in g["campanas"]):
            return
        g["fallas"] = [f for f in g["fallas"] if str(f["prog_id"]) != str(prog_id)]
        g["fallas"].append({"prog_id": str(prog_id), "nombre": nombre, "etiqueta": lider["etiqueta"],
                            "motivo": " ".join(str(motivo or "").split())[:300]})
        _guardar(dia, datos)


def listos(datos: dict, dia: date, ahora: datetime, pendientes) -> list:
    """[(clave, faltan)] de los grupos que ya se pueden enviar: no enviados, ya es su turno y no
    queda ninguna programación del turno por terminar, o pasó ESPERA_MAX (faltan = las que no
    alcanzaron). pendientes(desde, hasta, clave) → [(id, nombre)] de las que aún no terminan
    con turno de hoy entre desde y hasta ('HH:MM', ambas incluidas)."""
    salen = []
    for clave, g in datos["grupos"].items():
        if g.get("enviado"):
            continue
        turno = datetime.combine(dia, datetime.strptime(g["turno"], "%H:%M").time())
        if ahora < turno:
            continue
        hechos = {str(c["prog_id"]) for c in g["campanas"]} | {str(f["prog_id"]) for f in g["fallas"]}
        faltan = [(str(i), n) for i, n in pendientes(g.get("desde") or g["turno"], g.get("hasta") or g["turno"], g["clave"]) if str(i) not in hechos]
        if not faltan or ahora >= turno + ESPERA_MAX:
            salen.append((clave, faltan))
    return salen


# ─── Envío ───────────────────────────────────────────────────────────────────

def enviar(gmail: dict, para: list, cc: list, asunto_: str, texto_: str, html_: str, adjuntos: list) -> None:
    """adjuntos = [(nombre, bytes)]."""
    if not gmail.get("usuario") or not gmail.get("clave_app"):
        raise ValueError('Falta la sección "gmail" (usuario y clave_app) en config.json')
    if not para:
        raise ValueError("No hay destinatarios")
    msg = EmailMessage()
    msg["Subject"] = asunto_
    msg["From"] = gmail.get("remitente") or gmail["usuario"]
    msg["To"] = ", ".join(para)
    if cc:
        msg["Cc"] = ", ".join(cc)
    msg.set_content(texto_)
    msg.add_alternative(html_, subtype="html")
    for nombre, contenido in adjuntos:
        msg.add_attachment(contenido, maintype="application",
                           subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet", filename=nombre)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=120) as s:
        s.login(gmail["usuario"], gmail["clave_app"])
        s.send_message(msg)


def revisar(config: dict, dia: date, ahora: datetime, pendientes, enviar_fn=enviar) -> list:
    """Envía los correos listos del día. Devuelve qué envió (para el log). Un correo que falla
    queda sin enviar y se reintenta en la próxima revisión."""
    cfg = leer_config(config)
    hecho = []
    with _lock:
        datos = leer(dia)
        claves = listos(datos, dia, ahora, pendientes)
    for clave, faltan in claves:
        g = _ordenar(dict(datos["grupos"][clave]))
        etiqueta = (g["campanas"] + g["fallas"] + [{"etiqueta": ""}])[0]["etiqueta"]
        g["fallas"] = g["fallas"] + [{"prog_id": i, "nombre": n, "etiqueta": etiqueta,
                                      "motivo": f"no terminó de cargar en {int(ESPERA_MAX.total_seconds() // 60)} minutos"}
                                     for i, n in faltan]
        # 1. Al líder: solo las campañas que cargaron (si ninguna cargó, al líder no le llega nada).
        if g["campanas"] and not g.get("lider"):
            para, cc = destinatarios(cfg, g["correos"])
            if para:
                adjuntos = [(c["archivo"], (_carpeta(dia) / c["archivo"]).read_bytes())
                            for c in g["campanas"] if (_carpeta(dia) / c["archivo"]).is_file()]
                enviar_fn(config.get("gmail") or {}, para, cc, asunto(dia, g["turno"], g),
                          texto(dia, g["turno"], g, cfg), html(dia, g["turno"], g, cfg), adjuntos)
                _anotar(dia, clave, "lider", f"{ahora:%H:%M:%S} → {', '.join(para + cc)}")
                hecho.append(f"{g['turno']} a {', '.join(para + cc)}: {len(g['campanas'])} campaña(s)")
        # 2. Lo que no cargó: alerta a Analítica, sin adjuntos ni consultas.
        if g["fallas"] and not g.get("alerta") and cfg["alertas"]:
            enviar_fn(config.get("gmail") or {}, cfg["alertas"], [],
                      f"Omnic · Programaciones que no cargaron · {dia:%d/%m/%Y} {g['turno']} · {etiqueta}",
                      texto_alerta(dia, g["turno"], g), html_alerta(dia, g["turno"], g), [])
            _anotar(dia, clave, "alerta", f"{ahora:%H:%M:%S} → {', '.join(cfg['alertas'])}")
            hecho.append(f"{g['turno']} alerta de {len(g['fallas'])} sin cargar a {', '.join(cfg['alertas'])}")
        _anotar(dia, clave, "enviado", f"{ahora:%H:%M:%S}")
    return hecho


def _anotar(dia: date, clave: str, campo: str, valor: str) -> None:
    with _lock:
        datos = leer(dia)
        datos["grupos"][clave][campo] = valor
        _guardar(dia, datos)
