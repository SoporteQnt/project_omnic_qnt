"""
ivr_programaciones.py — Reglas de las programaciones del IVR (EstaQ).

Como las de Robot (paso 3 "Cuándo cargar"), pero sin hora de terminar: la
campaña de EstaQ termina al cierre del horario de contacto de ese día
(horario_contacto.hora_final_campana; 19:00 entre semana).

  - Una vez ('simple'): fecha y hora de inicio.
  - Todos los días ('recurrente'): desde, hora de inicio y hasta (opcional).
    Cada día que toca se vuelve a correr la consulta, se crea la campaña con
    el nombre de ese día y se cargan los registros. Si esa hora cae antes de
    que abra el horario de contacto corre al abrir (07:00 → 08:00 el sábado,
    desde el 17/11/2026; antes se saltaba el sábado); los días en que ya
    cerró (domingos, festivos, cerrados en Horarios o la hora después del
    cierre) se saltan.

Sin Flask, base de datos ni red: lo de festivos llega como parámetro para
poder probarlo.
"""

from datetime import date, datetime, time, timedelta

from horario_contacto import hora_de_carga_efectiva

TIPOS = ("simple", "recurrente")
MAX_DIAS_BUSQUEDA = 400  # hasta dónde se busca el siguiente día con horario


def leer_hora(valor):
    """'HH:MM' -> time, o None si no es una hora válida."""
    try:
        h, m = (int(x) for x in str(valor or "").strip()[:5].split(":"))
        return time(h, m)
    except (TypeError, ValueError):
        return None


def leer_fecha(valor):
    """'AAAA-MM-DD' -> date, o None."""
    try:
        return date.fromisoformat(str(valor or "").strip()[:10])
    except ValueError:
        return None


def proxima_ejecucion(hora_inicio, fecha_inicio, fecha_fin, desde: datetime, festivo=None):
    """
    Primer datetime (naive, hora Colombia) >= desde en un día entre fecha_inicio
    y fecha_fin (si hay) con horario de contacto, a hora_inicio o, si esa hora
    cae antes de que abra la ventana, a la hora en que abre. None si no queda
    ninguno.
    """
    if leer_hora(hora_inicio) is None:
        return None
    desde = desde.replace(tzinfo=None, second=0, microsecond=0)
    dia = max(desde.date(), leer_fecha(fecha_inicio) or desde.date())
    fin = leer_fecha(fecha_fin)
    for _ in range(MAX_DIAS_BUSQUEDA):
        if fin and dia > fin:
            return None
        efectiva = hora_de_carga_efectiva(dia, hora_inicio, festivo)
        if efectiva:
            candidato = datetime.combine(dia, leer_hora(efectiva))
            if candidato >= desde:
                return candidato
        dia += timedelta(days=1)
    return None


def motivo_recurrente_invalida(hora_inicio, fecha_inicio, fecha_fin, ahora: datetime, festivo=None):
    """Motivo para no aceptar una programación diaria, o None si está bien."""
    hora = leer_hora(hora_inicio)
    if hora is None:
        return "Elige la hora de inicio."
    if fecha_inicio and not leer_fecha(fecha_inicio):
        return "La fecha 'Desde' no es válida."
    if fecha_fin and not leer_fecha(fecha_fin):
        return "La fecha 'Hasta' no es válida."
    ini, fin = leer_fecha(fecha_inicio), leer_fecha(fecha_fin)
    if ini and fin and fin < ini:
        return "La fecha 'Hasta' es anterior a 'Desde'."
    if fin and fin < ahora.date():
        return "La fecha 'Hasta' ya pasó."
    if not (time(7, 0) <= hora < time(19, 0)):
        return "La hora de inicio debe estar entre las 07:00 y las 19:00 (horario de contacto)."
    if proxima_ejecucion(hora_inicio, fecha_inicio, fecha_fin, ahora, festivo) is None:
        return "Entre esas fechas no hay ningún día con horario de contacto a esa hora."
    return None


def aviso_sabados(hora_inicio):
    """Aviso de lo que pasa el sábado con esa hora (el sábado se carga de 08:00 a 15:00)."""
    hora = leer_hora(hora_inicio)
    if hora and hora < time(8, 0):
        return "El sábado el horario de contacto abre a las 08:00: ese día carga a las 08:00."
    if hora and hora >= time(15, 0):
        return "Los sábados no se carga a esa hora (el sábado es de 08:00 a 15:00): se saltan."
    return None


def descripcion(tipo, fecha_programada, hora_inicio, fecha_inicio, fecha_fin) -> str:
    """Texto corto de cuándo corre: 'Una vez 2026-10-17 08:00' / 'Todos los días 08:00 desde … hasta …'."""
    if tipo != "recurrente":
        return f"Una vez {fecha_programada:%Y-%m-%d %H:%M}" if fecha_programada else "Una vez"
    texto = f"Todos los días {hora_inicio}"
    if fecha_inicio:
        texto += f" desde {fecha_inicio}"
    texto += f" hasta {fecha_fin}" if fecha_fin else " (sin fecha final)"
    return texto
