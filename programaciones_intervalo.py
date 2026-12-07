"""
programaciones_intervalo.py — Recurrentes "cada N minutos" (SMS, Email, Robot e IVR).

Una recurrente normal corre una vez al día a hora_inicio. Con intervalo
(cada_minutos) corre varias veces el mismo día, en "vueltas":

  - Desde hora_inicio, cada cada_minutos, hasta hora_fin (incluida).
  - Sin las vueltas del descanso, incluidos sus extremos: descanso de 12:00
    a 14:00 cada 30 min → 11:30 y después 14:30.
  - Sin las vueltas fuera del horario de contacto (horario_contacto.py):
    domingos y festivos no corre; el sábado solo de 08:00 a 15:00.

Cada vuelta vuelve a correr la consulta y solo envía a los clientes que no
recibieron en una vuelta anterior del mismo día (tabla ClienteEnviadoVuelta,
que guarda un hash del teléfono/correo/ID, nunca el dato). Ej.: a las 9:00 la
consulta trae 2.000 → se envía a 2.000; a las 9:30 trae 2.300 → se envía solo
a los 300 nuevos. No es opcional: con "Confirmo el reenvío" (que deja pasar a
quien recibió otros envíos del día) sin esto un cliente recibiría el mismo
mensaje en cada vuelta. También cubre una falla al revisar SmsLog/EmailLog.

Si la app estuvo apagada no se recuperan vueltas: al volver corre solo la
vuelta en curso (la última que ya empezó, si no han pasado cada_minutos).

Sin Flask, base de datos ni red: los festivos llegan como parámetro para poder
probarlo.
"""

import hashlib
import re
from datetime import date, datetime, time, timedelta

from horario_contacto import ErrorFestivos, ventana_del_dia

# Opciones de la pantalla (minutos). 0 / vacío = una vez al día, como siempre.
INTERVALOS = (30, 60, 120)
HORA_FIN_POR_DEFECTO = "18:00"
DIAS_GUARDAR_ENVIADOS = 7  # ClienteEnviadoVuelta: lo más viejo se borra al arrancar

# «A horas fijas» (jtortiz 07/12/2026: «quiero una a las 9:30 y una a la 1:30 pm sin crear otra
# programación»): cada_minutos = HORAS_FIJAS y las horas en horas_vueltas ("09:30,13:30"). Así todo
# lo que ya mira `cada_minutos` para saber si va por vueltas sigue igual (la primera vuelta del día
# crea la campaña, las demás le suben los clientes nuevos). Hoy solo lo ofrece el Marcador.
HORAS_FIJAS = 1
MAX_HORAS_FIJAS = 12
# Con horas fijas, cuánto después de su hora se puede correr todavía una vuelta (app apagada,
# programación creada justo después): hasta 60 min, sin pasar de la vuelta siguiente.
GRACIA_HORAS_FIJAS = 60


def leer_hora(valor):
    """'HH:MM' -> time, o None si no es una hora válida."""
    texto = str(valor or "").strip()[:5]
    if not re.fullmatch(r"\d{1,2}:\d{2}", texto):
        return None
    h, m = (int(x) for x in texto.split(":"))
    if not (0 <= h <= 23 and 0 <= m <= 59):
        return None
    return time(h, m)


def leer_intervalo(valor):
    """Minutos del intervalo (uno de INTERVALOS), HORAS_FIJAS («horas» o 1) o None (una vez al día)."""
    texto = str(valor or "").strip().lower()
    if texto == "horas":
        return HORAS_FIJAS
    try:
        minutos = int(texto or 0)
    except ValueError:
        return None
    return minutos if minutos in INTERVALOS or minutos == HORAS_FIJAS else None


def leer_horas(valor):
    """Horas fijas 'HH:MM' ordenadas y sin repetir, de "09:30, 13:30" o de una lista. Las que no son hora se ignoran."""
    partes = valor if isinstance(valor, (list, tuple)) else re.split(r"[,;\s]+", str(valor or ""))
    horas = {leer_hora(p) for p in partes}
    return [h.strftime("%H:%M") for h in sorted(h for h in horas if h is not None)]


def es_horas_fijas(prog) -> bool:
    return leer_intervalo(getattr(prog, "cada_minutos", None)) == HORAS_FIJAS


def _gracia(prog, vuelta: str, vueltas) -> int:
    """Minutos después de la hora de la vuelta en que todavía se corre: cada_minutos, o con horas
    fijas GRACIA_HORAS_FIJAS sin llegar a la vuelta siguiente."""
    cada = leer_intervalo(getattr(prog, "cada_minutos", None))
    if cada != HORAS_FIJAS:
        return cada or 0
    siguientes = [_minutos(leer_hora(v)) for v in vueltas if v > vuelta]
    hasta_siguiente = (siguientes[0] - _minutos(leer_hora(vuelta))) if siguientes else GRACIA_HORAS_FIJAS
    return max(1, min(GRACIA_HORAS_FIJAS, hasta_siguiente))


def _minutos(hora: time) -> int:
    return hora.hour * 60 + hora.minute


def _hora(minutos: int) -> time:
    return time(minutos // 60, minutos % 60)


def tiene_intervalo(prog) -> bool:
    """¿La programación corre cada N minutos? (si no, una vez al día)."""
    return leer_intervalo(getattr(prog, "cada_minutos", None)) is not None


def motivo_intervalo_invalido(cada_minutos, hora_inicio, hora_fin, descanso_inicio=None, descanso_fin=None,
                              horas=None):
    """Motivo para no aceptar el intervalo, o None si está bien."""
    cada = leer_intervalo(cada_minutos)
    if cada is None:
        return f"Intervalo inválido: use uno de {', '.join(str(m) for m in INTERVALOS)} minutos."
    if cada == HORAS_FIJAS:
        lista = leer_horas(horas)
        if not lista:
            return "Agrega al menos una hora (HH:MM) en «A horas fijas»."
        if len(lista) > MAX_HORAS_FIJAS:
            return f"Máximo {MAX_HORAS_FIJAS} horas fijas al día."
        return None
    inicio, fin = leer_hora(hora_inicio), leer_hora(hora_fin)
    if inicio is None:
        return "Elige la hora de inicio (HH:MM)."
    if fin is None:
        return "Elige la hora de fin (HH:MM)."
    if fin <= inicio:
        return f"La hora de fin ({hora_fin}) debe ser posterior a la de inicio ({hora_inicio})."
    if bool(str(descanso_inicio or "").strip()) != bool(str(descanso_fin or "").strip()):
        return "El descanso necesita las dos horas (desde y hasta), o ninguna."
    if descanso_inicio:
        d_ini, d_fin = leer_hora(descanso_inicio), leer_hora(descanso_fin)
        if d_ini is None or d_fin is None:
            return "Horas del descanso inválidas (HH:MM)."
        if d_fin <= d_ini:
            return f"El descanso debe terminar ({descanso_fin}) después de empezar ({descanso_inicio})."
    if not vueltas_de_la_jornada(cada, hora_inicio, hora_fin, descanso_inicio, descanso_fin):
        return "Con ese horario y ese descanso no queda ninguna vuelta."
    return None


def vueltas_de_la_jornada(cada_minutos, hora_inicio, hora_fin, descanso_inicio=None, descanso_fin=None, horas=None):
    """
    Horas 'HH:MM' de las vueltas de un día cualquiera (sin el horario de
    contacto): de hora_inicio a hora_fin cada cada_minutos, sin el descanso
    (extremos incluidos). Con horas fijas (HORAS_FIJAS), las de `horas`.
    """
    cada = leer_intervalo(cada_minutos)
    if cada == HORAS_FIJAS:
        return leer_horas(horas)
    inicio, fin = leer_hora(hora_inicio), leer_hora(hora_fin)
    if cada is None or inicio is None or fin is None or fin < inicio:
        return []
    d_ini, d_fin = leer_hora(descanso_inicio), leer_hora(descanso_fin)
    vueltas = []
    for minutos in range(_minutos(inicio), _minutos(fin) + 1, cada):
        hora = _hora(minutos)
        if d_ini and d_fin and d_ini <= hora <= d_fin:
            continue
        vueltas.append(hora.strftime("%H:%M"))
    return vueltas


def vueltas_del_dia(prog, dia: date, festivo=None):
    """
    Vueltas de ese día: las de la jornada que caen dentro del horario de
    contacto ([inicio, fin) de la ventana). [] si ese día no se envía
    (domingo, festivo, o la librería de festivos no está: ErrorFestivos).
    """
    try:
        ventana = ventana_del_dia(dia, festivo)
    except ErrorFestivos:
        return []
    if ventana is None:
        return []
    abre, cierra = ventana
    return [v for v in vueltas_de_la_jornada(
                getattr(prog, "cada_minutos", None), getattr(prog, "hora_inicio", None),
                getattr(prog, "hora_fin", None), getattr(prog, "descanso_inicio", None),
                getattr(prog, "descanso_fin", None), getattr(prog, "horas_vueltas", None))
            if abre <= leer_hora(v) < cierra]


def _sin_zona(dt):
    return dt.replace(tzinfo=None) if dt is not None and dt.tzinfo is not None else dt


def vuelta_pendiente(prog, ahora: datetime, festivo=None):
    """
    'HH:MM' de la vuelta que toca correr ahora, o None. Es la última vuelta de
    hoy que ya empezó, si no han pasado cada_minutos desde su hora, si ahora
    no está en el descanso ni fuera del horario de contacto y si esa vuelta no
    se hizo ya (ultima_vuelta).
    """
    ahora = _sin_zona(ahora)
    cada = leer_intervalo(getattr(prog, "cada_minutos", None))
    if cada is None:
        return None
    d_ini, d_fin = leer_hora(getattr(prog, "descanso_inicio", None)), leer_hora(getattr(prog, "descanso_fin", None))
    if d_ini and d_fin and d_ini <= ahora.time() <= d_fin:
        return None
    try:
        ventana = ventana_del_dia(ahora.date(), festivo)
    except ErrorFestivos:
        return None
    if ventana is None or not (ventana[0] <= ahora.time() < ventana[1]):
        return None
    del_dia = vueltas_del_dia(prog, ahora.date(), festivo)
    ya_empezaron = [v for v in del_dia if datetime.combine(ahora.date(), leer_hora(v)) <= ahora]
    if not ya_empezaron:
        return None
    vuelta = ya_empezaron[-1]
    inicio = datetime.combine(ahora.date(), leer_hora(vuelta))
    if ahora >= inicio + timedelta(minutes=_gracia(prog, vuelta, del_dia)):
        return None  # se pasó: ya viene la siguiente (o terminó la jornada)
    ultima = _sin_zona(getattr(prog, "ultima_vuelta", None))
    if ultima is not None and ultima >= inicio:
        return None  # ya se hizo
    return vuelta


def es_primera_vuelta_del_dia(prog, ahora: datetime) -> bool:
    """True si hoy todavía no se ha hecho ninguna vuelta (Robot limpia la campaña en la primera)."""
    ultima = _sin_zona(getattr(prog, "ultima_vuelta", None))
    return ultima is None or ultima.date() != _sin_zona(ahora).date()


def siguiente_vuelta(prog, desde: datetime, fecha_fin=None, festivo=None, max_dias=400):
    """
    Próxima vuelta (datetime naive, hora Colombia) estrictamente después de
    desde, sin pasar de fecha_fin ('AAAA-MM-DD', opcional). None si no queda.
    Para agendar con DateTrigger (IVR).
    """
    desde = _sin_zona(desde).replace(second=0, microsecond=0)
    fin = None
    if fecha_fin:
        try:
            fin = date.fromisoformat(str(fecha_fin)[:10])
        except ValueError:
            fin = None
    dia = desde.date()
    for _ in range(max_dias):
        if fin and dia > fin:
            return None
        for v in vueltas_del_dia(prog, dia, festivo):
            candidato = datetime.combine(dia, leer_hora(v))
            if candidato > desde:
                return candidato
        dia += timedelta(days=1)
    return None


def empezar_vuelta(prog, vuelta: str, ahora: datetime) -> None:
    """
    Marca la vuelta como hecha ANTES de enviar: si falla o la app se cae a
    mitad, no se repite (la siguiente vuelta vuelve a correr la consulta).
    El primer intento del día reinicia los contadores del día. Un reenvío de
    una vuelta vieja (Programaciones › General) no mueve ultima_vuelta hacia
    atrás: si no, la vuelta en curso, que ya corrió, volvería a correr.
    """
    ahora = _sin_zona(ahora)
    if es_primera_vuelta_del_dia(prog, ahora):
        prog.vueltas_hoy = 0
        prog.enviados_hoy = 0
    nueva = datetime.combine(ahora.date(), leer_hora(vuelta))
    previa = _sin_zona(getattr(prog, "ultima_vuelta", None))
    prog.ultima_vuelta = previa if previa is not None and previa.date() == nueva.date() and previa > nueva else nueva
    prog.vueltas_hoy = (getattr(prog, "vueltas_hoy", 0) or 0) + 1
    prog.resumen_vuelta = f"{vuelta}: en curso"


def terminar_vuelta(prog, vuelta: str, enviados: int = 0, nuevos: int = 0, repetidos: int = 0, error=None) -> None:
    """Resultado de la vuelta en la programación (sale en Programaciones)."""
    if error:
        prog.resumen_vuelta = f"{vuelta}: falló, sigue en la próxima vuelta"
        return
    prog.enviados_hoy = (getattr(prog, "enviados_hoy", 0) or 0) + int(enviados or 0)
    prog.resumen_vuelta = (f"{vuelta}: {int(enviados or 0)} enviados de {int(nuevos or 0)} nuevos en la consulta"
                           + (f" · {int(repetidos)} ya habían recibido hoy" if repetidos else ""))


def resumen_hoy(prog, ahora: datetime) -> str:
    """'Hoy: 5 vueltas · 2.300 enviados · última 10:30: …' o '' si hoy no ha corrido."""
    if es_primera_vuelta_del_dia(prog, ahora):
        return ""
    enviados = f"{int(getattr(prog, 'enviados_hoy', 0) or 0):,}".replace(",", ".")
    return (f"Hoy: {int(getattr(prog, 'vueltas_hoy', 0) or 0)} vueltas · {enviados} enviados · "
            f"última {getattr(prog, 'resumen_vuelta', '') or ''}")


def descripcion(prog) -> str:
    """'Cada 30 min de 08:00 a 18:00 · descanso 12:00–14:00'."""
    cada = leer_intervalo(getattr(prog, "cada_minutos", None))
    if cada is None:
        return ""
    if cada == HORAS_FIJAS:
        horas = leer_horas(getattr(prog, "horas_vueltas", None))
        if not horas:
            return "A horas fijas (sin horas)"
        return "A las " + (horas[0] if len(horas) == 1 else ", ".join(horas[:-1]) + " y " + horas[-1])
    etiqueta = {30: "Cada 30 min", 60: "Cada hora", 120: "Cada 2 horas"}.get(cada, f"Cada {cada} min")
    texto = f"{etiqueta} de {getattr(prog, 'hora_inicio', '') or '?'} a {getattr(prog, 'hora_fin', '') or '?'}"
    if getattr(prog, "descanso_inicio", None) and getattr(prog, "descanso_fin", None):
        texto += f" · descanso {prog.descanso_inicio}–{prog.descanso_fin}"
    return texto


def leer_formulario(datos: dict):
    """
    Campos del intervalo de un formulario/JSON. Devuelve (campos, error):
    campos = {} si es una vez al día (sin cada_minutos), o el dict con
    cada_minutos, hora_fin, descanso_inicio y descanso_fin.
    hora_inicio la lee cada canal (ya existía).
    """
    cada_texto = str(datos.get("cada_minutos") or "").strip()
    if not cada_texto or cada_texto == "0":
        return {}, None
    cada = leer_intervalo(cada_texto)
    if cada == HORAS_FIJAS:
        # A horas fijas: hora_fin = la última (para las pantallas); sin descanso.
        horas = leer_horas(datos.get("horas_vueltas"))
        campos = {"cada_minutos": HORAS_FIJAS, "horas_vueltas": ",".join(horas) or None,
                  "hora_fin": horas[-1] if horas else None, "descanso_inicio": None, "descanso_fin": None}
        return campos, motivo_intervalo_invalido(HORAS_FIJAS, None, None, horas=horas)
    campos = {
        "cada_minutos": cada,
        "hora_fin": str(datos.get("hora_fin") or "").strip()[:5] or HORA_FIN_POR_DEFECTO,
        "descanso_inicio": str(datos.get("descanso_inicio") or "").strip()[:5] or None,
        "descanso_fin": str(datos.get("descanso_fin") or "").strip()[:5] or None,
    }
    error = motivo_intervalo_invalido(cada_texto, datos.get("hora_inicio"), campos["hora_fin"],
                                      campos["descanso_inicio"], campos["descanso_fin"])
    return campos, error


# ── Clientes ya enviados hoy por la programación ──────────────────────────

def clave_cliente(valor) -> str:
    """
    Hash del dato que identifica al cliente (teléfono en sus últimos 10 dígitos,
    correo en minúscula o ID tal cual). '' si no hay dato. Nunca se guarda el dato.
    """
    texto = str(valor or "").strip()
    if not texto or texto.lower() in ("nan", "none", "null"):
        return ""
    if "@" in texto:
        texto = texto.lower()
    else:
        sin_decimal = re.sub(r"\.0+$", "", texto)  # 3001234567.0 (leído como número)
        if re.fullmatch(r"[\d\s+()-]+", sin_decimal) and len(re.sub(r"\D", "", sin_decimal)) >= 10:
            texto = re.sub(r"\D", "", sin_decimal)[-10:]  # teléfono: sin 57 ni espacios
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()


def separar_nuevos(filas, dato_de_fila, ya_enviados):
    """
    (nuevas, claves_nuevas, repetidas). nuevas: filas cuyo cliente no está en
    ya_enviados (set de claves); una fila sin dato pasa (la validación de cada
    canal la quita). repetidas: cuántas filas se quitaron.
    """
    nuevas, claves, repetidas = [], set(), 0
    for fila in filas or []:
        clave = clave_cliente(dato_de_fila(fila))
        if clave and clave in ya_enviados:
            repetidas += 1
            continue
        if clave:
            claves.add(clave)
        nuevas.append(fila)
    return nuevas, claves, repetidas
