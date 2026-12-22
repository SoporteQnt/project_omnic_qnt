"""
historial_programaciones.py — Historial de las programaciones de todos los canales
(Programaciones › General, bcrodriguez 17/11/2026). Sin Flask ni base de datos.

Cada ejecución sale de logs/envios (registro_logs.registrar_envio): un bloque por
envío con canal, estado, quién, campaña, clientes, error, duración y consulta. Los
que lanzó el scheduler dicen «programación automática #<id>»: con eso se juntan con
su programación (canal + id). Las de antes del 20/10/2026 no están (la carpeta
empezó ese día) y cada copia de Omnic ve solo sus propios envíos.

Para las diarias, los días sin ejecución se explican con el horario de contacto
(domingo, festivo, cerrado en Horarios, hora después del cierre) o quedan como
«No corrió» (Omnic apagado, programación pausada o detenida).

Hoy, cada programación tiene sus turnos (turnos_del_dia): la hora de una diaria o de
una de una vez, o cada vuelta de una «cada N minutos», con lo que pasó en cada uno.
«SIN CLIENTES» (desde el 17/11/2026) = corrió pero no había a quién enviar o cargar
(consulta vacía, todos ya recibieron hoy, lista negra): antes esas vueltas no dejaban
rastro.
"""
import re
from datetime import date, datetime, timedelta
from pathlib import Path

import horario_contacto as hc

# Canal de registro_logs → canal de la página (como en el menú).
CANALES = {"WOLKVOX": "robot", "IVR": "marcador", "SMS": "sms", "EMAIL": "email"}
ESTADOS = {"ENVIADO": "corrio", "PARCIAL": "parcial", "SIN CLIENTES": "sin_clientes", "ERROR": "fallo",
           "NO CORRIÓ": "no_corrio"}
# Del mejor al peor: el resultado de un día o de un turno con varias ejecuciones (reintentos).
ORDEN_RESULTADOS = ("corrio", "parcial", "sin_clientes", "fallo", "no_corrio")
# Una ejecución cuenta para un turno desde 10 minutos antes de su hora (el Marcador carga 5 antes),
# salvo que diga su turno («Turno:» o «Vuelta:» en logs/envios): entonces va a ese.
ANTES_DEL_TURNO = timedelta(minutes=10)
# Un turno que ya pasó sin ejecución y sin arrancar queda «atrasado» esto; después es «no corrió»
# y el vigía (vigia_programaciones.py) escribe por qué. Los SMS diarios se revisan cada 10 min.
ESPERA_TURNO = timedelta(minutes=12)
# Del más importante al menos: el total de una ejecución es la primera de estas cantidades.
TOTALES = ("enviados", "registros", "cargados", "a enviar", "preparados", "filas", "consultados")
# Desde este día una programación del Marcador que cae antes de que abra el sábado corre a
# las 08:00; antes se saltaba el sábado (ivr_programaciones.proxima_ejecucion).
SABADO_AL_ABRIR_DESDE = date(2026, 11, 18)

_CABECERA = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) · (\S+) · (.+)$")
_ETIQUETA = re.compile(r"^([^\s:][^:]{0,24}):(?:\s+(.*))?$")
_PROGRAMACION = re.compile(r"programación automática #(\S+)")


def _numero(texto):
    try:
        return int(str(texto).replace(".", "").replace(",", ""))
    except ValueError:
        return None


def leer_bloque(texto: str):
    """Un bloque de logs/envios → dict, o None si no tiene cabecera."""
    lineas = [l for l in texto.splitlines() if l.strip()]
    if not lineas:
        return None
    m = _CABECERA.match(lineas[0].strip())
    if not m:
        return None
    b = {"fecha": datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S"), "canal_log": m.group(2),
         "canal": CANALES.get(m.group(2), m.group(2).lower()), "estado": m.group(3).strip(),
         "usuario": "", "origen": "", "programacion": None, "campana": "", "clientes": {},
         "datos": {}, "duracion": None, "error": "", "consulta": ""}
    b["resultado"] = ESTADOS.get(b["estado"], b["estado"].lower())
    en_consulta, ultima = False, None
    for linea in lineas[1:]:
        if en_consulta:
            b["consulta"] += ("\n" if b["consulta"] else "") + linea[4:]
            continue
        m = _ETIQUETA.match(linea)
        if not m:
            if ultima:   # valor de varias líneas (p. ej. una plantilla)
                b["datos"][ultima] = f"{b['datos'].get(ultima, '')}\n{linea}"
            continue
        etiqueta, valor = m.group(1).strip(), (m.group(2) or "").strip()
        ultima = None
        if etiqueta == "Usuario":
            u = re.match(r"^(.*?) \((.*)\)$", valor)
            b["usuario"], b["origen"] = (u.group(1), u.group(2)) if u else (valor, "")
            p = _PROGRAMACION.search(b["origen"])
            b["programacion"] = p.group(1) if p else None
        elif etiqueta == "Campaña":
            b["campana"] = valor
        elif etiqueta == "Clientes":
            for parte in valor.split(" · "):
                k, _, v = parte.rpartition(" ")
                if k:
                    b["clientes"][k] = _numero(v)
        elif etiqueta == "Duración":
            try:
                b["duracion"] = float(valor.split()[0])
            except (ValueError, IndexError):
                pass
        elif etiqueta == "Error":
            b["error"] = valor
        elif etiqueta == "Consulta" and not valor:
            en_consulta = True
        else:
            b["datos"][etiqueta] = valor
            ultima = etiqueta
    b["total"] = total_de(b["clientes"])
    return b


def leer_texto(texto: str) -> list:
    """Todos los bloques de un archivo de logs/envios."""
    from registro_logs import SEPARADOR
    return [b for b in (leer_bloque(t) for t in texto.split(SEPARADOR)) if b]


def leer_carpeta(carpeta, desde: date = None) -> list:
    """Bloques de logs/envios/envios_AAAA-MM-DD.txt desde ese día (todos si None), en orden."""
    salida = []
    for ruta in sorted(Path(carpeta).glob("envios_*.txt")):
        try:
            dia = date.fromisoformat(ruta.stem[7:17])
        except ValueError:
            continue
        if desde and dia < desde:
            continue
        salida.extend(leer_texto(ruta.read_text(encoding="utf-8", errors="replace")))
    return salida


def total_de(clientes: dict):
    for k in TOTALES:
        if clientes.get(k) is not None:
            return clientes[k]
    return None


def por_programacion(bloques) -> dict:
    """{(canal, id): [bloques]} solo de los que lanzó una programación, el más reciente primero."""
    salida = {}
    for b in bloques:
        if b["programacion"] is not None:
            salida.setdefault((b["canal"], str(b["programacion"])), []).append(b)
    for lista in salida.values():
        lista.sort(key=lambda b: b["fecha"], reverse=True)
    return salida


def _resultado_del_dia(ejecuciones) -> str:
    resultados = {e["resultado"] for e in ejecuciones}
    for r in ORDEN_RESULTADOS:
        if r in resultados:
            return r
    return sorted(resultados)[0]


def _motivo_de(e) -> str:
    """Por qué una ejecución quedó como quedó, en una línea."""
    if e["resultado"] == "sin_clientes":
        return e["datos"].get("Motivo") or "No había a quién enviar."
    return e["error"] or e["campana"] or ""


def turnos_de_bloque(e) -> set:
    """'HH:MM' de los turnos que dice el bloque («Turno: 15:02, 15:32» o «Vuelta: 15:02»), o vacío."""
    texto = (e.get("datos") or {}).get("Turno") or (e.get("datos") or {}).get("Vuelta") or ""
    return {h.strip()[:5] for h in str(texto).split(",") if hc.leer_hora(h.strip()[:5])}


def turnos_del_dia(dia: date, horas, ejecuciones: list, ahora: datetime = None, hechas=None, corriendo=None) -> list:
    """
    Turnos de ese día de una programación. horas: 'HH:MM' que le tocaban (ya con el
    horario de contacto); ejecuciones: sus bloques (de cualquier día, el más reciente
    primero, como los da por_programacion). Una ejecución que dice su turno (Turno /
    Vuelta, p. ej. un reenvío) va a ese turno; si no, al último que ya empezó (desde
    ANTES_DEL_TURNO antes de su hora); las de antes del primero salen como turno extra
    con su propia hora (p. ej. Iniciar ahora).
    hechas: (vueltas que la programación empezó ese día, 'HH:MM' de la última) =
    (vueltas_hoy, ultima_vuelta). Si alcanzan para todos los turnos hasta esa última, los
    que no tienen bloque corrieron sin clientes nuevos (antes del 17/11/2026 esas vueltas
    no dejaban rastro).
    corriendo: datetime (o True) si la programación está corriendo ahora: su último turno
    ya empezado y sin bloque sale «corriendo» (el bloque se escribe al terminar).
    → [{hora, estado, motivo, total, ejecuciones: [índices en ejecuciones], extra}] por hora.
    estado: corrio | parcial | sin_clientes | fallo | no_corrio | pendiente | atrasado | corriendo.
    """
    horas = sorted({h for h in horas if hc.leer_hora(h)})
    inicios = [datetime.combine(dia, hc.leer_hora(h)) for h in horas]
    turnos = [{"hora": h, "estado": "", "motivo": "", "total": None, "ejecuciones": [], "extra": False} for h in horas]
    extras = []
    del_dia = sorted((i for i, e in enumerate(ejecuciones) if e["fecha"].date() == dia), key=lambda i: ejecuciones[i]["fecha"])
    for i in del_dia:
        fecha = ejecuciones[i]["fecha"]
        dichos = [k for k, h in enumerate(horas) if h in turnos_de_bloque(ejecuciones[i])]
        if dichos:
            for k in dichos:
                turnos[k]["ejecuciones"].append(i)
            continue
        j = max((k for k, ini in enumerate(inicios) if ini - ANTES_DEL_TURNO <= fecha), default=None)
        if j is None:
            extras.append({"hora": fecha.strftime("%H:%M"), "estado": "", "motivo": "", "total": None,
                           "ejecuciones": [i], "extra": True})
        else:
            turnos[j]["ejecuciones"].append(i)
    n_hechas, ultima_hecha = hechas or (None, None)
    hasta_ultima = [h for h in horas if ultima_hecha and h <= ultima_hecha]
    todas_hechas = bool(n_hechas and hasta_ultima and n_hechas >= len(hasta_ultima))
    # El que está corriendo ahora: el último turno que ya empezó y no tiene bloque.
    en_curso = None
    if corriendo and ahora is not None:
        empezados = [k for k, ini in enumerate(inicios) if ini - ANTES_DEL_TURNO <= ahora and not turnos[k]["ejecuciones"]]
        en_curso = empezados[-1] if empezados else None
    for k, (t, ini) in enumerate(zip(turnos, inicios)):
        if t["ejecuciones"]:
            continue
        if k == en_curso:
            desde = f" desde las {corriendo:%H:%M}" if isinstance(corriendo, datetime) else ""
            t["estado"], t["motivo"] = "corriendo", f"Está corriendo{desde}: el resultado sale cuando termine."
        elif ahora is None or ini > ahora:
            t["estado"], t["motivo"] = "pendiente", f"Hoy a las {t['hora']}."
        elif todas_hechas and t["hora"] <= ultima_hecha:
            t["estado"], t["motivo"] = "sin_clientes", "Corrió sin clientes nuevos (no se envió nada)."
        elif ahora - ini < ESPERA_TURNO:
            minutos = int((ahora - ini).total_seconds() // 60)
            t["estado"], t["motivo"] = "atrasado", (f"Le tocaba a las {t['hora']} y no ha arrancado"
                                                    + (f" (lleva {minutos} min)" if minutos else "") + ".")
        else:
            t["estado"], t["motivo"] = "no_corrio", (f"Le tocaba a las {t['hora']} y no hay ejecución: Omnic apagado "
                                                     "a esa hora, programación pausada o detenida, o la corrió otra copia de Omnic.")
    for t in turnos + extras:
        if not t["ejecuciones"]:
            continue
        ejes = [ejecuciones[i] for i in t["ejecuciones"]]
        t["estado"] = _resultado_del_dia(ejes)
        mejor = [e for e in ejes if e["resultado"] == t["estado"]][-1]   # la última con ese resultado
        t["total"] = mejor["total"]
        t["motivo"] = _motivo_de(mejor) + (f" ({len(ejes)} intentos)" if len(ejes) > 1 else "")
        if t["extra"]:
            t["motivo"] = "Fuera de su hora (p. ej. Iniciar ahora). " + t["motivo"]
    return sorted(turnos + extras, key=lambda t: t["hora"])


def motivo_sin_ejecucion(dia: date, hora_inicio: str, canal: str = "", ahora: datetime = None, festivo=None):
    """
    (estado, motivo) de un día de una diaria en que no hay ejecución:
    no_tocaba (domingo, festivo, cerrado en Horarios, hora fuera de la ventana),
    pendiente (hoy, aún no es la hora) o no_corrio.
    """
    try:
        legal = hc.ventana_legal(dia, festivo)
        if legal is None:
            return "no_tocaba", "Domingo: no se carga." if dia.weekday() == 6 else "Festivo: no se carga."
        ventana = hc.ventana_del_dia(dia, festivo)
        if ventana is None:
            return "no_tocaba", "Ese día estaba cerrado en Programaciones › Horarios."
        efectiva = hc.hora_de_carga_efectiva(dia, hora_inicio, festivo)
    except hc.ErrorFestivos as exc:
        return "no_corrio", str(exc)
    if efectiva is None:
        return "no_tocaba", f"A las {hora_inicio} ya había cerrado el horario de contacto ({ventana[1]:%H:%M})."
    hora = hc.leer_hora(hora_inicio)
    if canal == "marcador" and dia.weekday() == 5 and dia < SABADO_AL_ABRIR_DESDE and hora and hora < legal[0]:
        return "no_tocaba", (f"Sábado antes de las {legal[0]:%H:%M}: hasta el 17/11/2026 el Marcador se saltaba "
                             f"ese día (ahora corre al abrir).")
    if ahora and dia == ahora.date() and ahora.strftime("%H:%M") < efectiva:
        return "pendiente", f"Hoy a las {efectiva}."
    if ahora and dia == ahora.date():
        return "no_corrio", f"Le tocaba a las {efectiva} y todavía no hay ejecución (puede estar corriendo o en reintento)."
    return "no_corrio", ("Le tocaba a las " + efectiva + " y no hay ejecución: Omnic apagado a esa hora, "
                         "programación pausada o detenida, o la corrió otra copia de Omnic.")


def dias_recurrente(hora_inicio: str, desde: date, hasta: date, ejecuciones: list, canal: str = "",
                    ahora: datetime = None, festivo=None, max_dias: int = 60) -> list:
    """
    Un renglón por día de desde a hasta (incluidos; como mucho los últimos max_dias),
    el más reciente primero: {dia, estado, motivo, ejecuciones: [índices en ejecuciones]}.
    estado: corrio | parcial | fallo | no_corrio | no_tocaba | pendiente.
    """
    if not desde or not hasta or hasta < desde:
        return []
    desde = max(desde, hasta - timedelta(days=max_dias - 1))
    por_dia = {}
    for i, e in enumerate(ejecuciones):
        por_dia.setdefault(e["fecha"].date(), []).append(i)
    salida, dia = [], hasta
    while dia >= desde:
        idx = por_dia.get(dia, [])
        if idx:
            estado = _resultado_del_dia([ejecuciones[i] for i in idx])
            n = len(idx)
            motivo = f"{n} ejecuciones ese día." if n > 1 else ""
        else:
            estado, motivo = motivo_sin_ejecucion(dia, hora_inicio, canal, ahora, festivo)
        salida.append({"dia": dia.isoformat(), "estado": estado, "motivo": motivo, "ejecuciones": idx})
        dia -= timedelta(days=1)
    return salida
