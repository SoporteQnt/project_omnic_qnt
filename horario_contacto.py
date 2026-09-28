"""
Horario de contacto para TODAS las cargas a Wolkvox (programaciones simples y
recurrentes, cargas manuales, Excel y AutoCampaign). Sin Flask, base de datos
ni red: recibe la fecha/hora (en hora de Colombia) para poder probarlo.

Regla (decidida con operación el 2026-09-27, aprobada por jurídico el
2026-09-28; cualquier cambio debe pasar de nuevo por jurídico):
  - Lunes a viernes: de 07:00 a 19:00.
  - Sábado: de 08:00 a 15:00.
  - Domingos y festivos de Colombia: no se carga.
Fuera de la ventana no se carga nada; al cerrar la ventana las campañas se
detienen y se limpian (job cierre_horario_contacto en backend.py).
"""

from datetime import date, datetime, time

# weekday(): lunes=0 ... domingo=6
VENTANAS = {
    0: (time(7, 0), time(19, 0)),
    1: (time(7, 0), time(19, 0)),
    2: (time(7, 0), time(19, 0)),
    3: (time(7, 0), time(19, 0)),
    4: (time(7, 0), time(19, 0)),
    5: (time(8, 0), time(15, 0)),
}

_NOMBRES_DIA = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")


class ErrorFestivos(RuntimeError):
    """No se pudo consultar el calendario de festivos: no se carga."""


class FueraDeHorario(RuntimeError):
    """Se intentó cargar fuera del horario de contacto: no se toca Wolkvox."""


def es_festivo(dia: date) -> bool:
    """Festivo de Colombia según la librería 'holidays'. Lanza ErrorFestivos si falta."""
    try:
        import holidays
    except ImportError as exc:
        raise ErrorFestivos(
            "No está instalada la librería 'holidays' (pip install holidays): "
            "no se puede saber si hoy es festivo, así que no se carga."
        ) from exc
    return dia in holidays.country_holidays("CO", years=[dia.year])


def ventana_del_dia(dia: date, festivo=None):
    """
    (inicio, fin) de la ventana de contacto de ese día, o None si ese día no
    se carga (domingo o festivo). festivo: función para probar sin la librería.
    """
    festivo = festivo or es_festivo
    ventana = VENTANAS.get(dia.weekday())
    if ventana is None or festivo(dia):
        return None
    return ventana


def motivo_fuera_de_horario(ahora: datetime, festivo=None):
    """
    Motivo para NO cargar en este momento, o None si está dentro de la
    ventana de contacto. ahora: hora de Colombia (con o sin zona).
    """
    dia = ahora.date()
    try:
        ventana = ventana_del_dia(dia, festivo)
    except ErrorFestivos as exc:
        return str(exc)
    if ventana is None:
        motivo = "festivo" if dia.weekday() != 6 else "domingo"
        return f"Fuera del horario de contacto: hoy ({dia:%Y-%m-%d}) es {motivo}, no se carga."
    inicio, fin = ventana
    hora = ahora.time().replace(tzinfo=None)
    if not (inicio <= hora < fin):
        return (
            f"Fuera del horario de contacto: el {_NOMBRES_DIA[dia.weekday()]} se carga de "
            f"{inicio:%H:%M} a {fin:%H:%M} (ahora son las {hora:%H:%M})."
        )
    return None


def hora_de_carga_efectiva(dia: date, hora_programada: str, festivo=None):
    """
    Hora 'HH:MM' a la que debe cargar una programación ese día: la programada,
    pero nunca antes del inicio de la ventana (p. ej. 07:00 → 08:00 el sábado).
    None si ese día no se carga o si la hora programada ya es fin de ventana o
    posterior.
    """
    ventana = ventana_del_dia(dia, festivo)
    if ventana is None:
        return None
    inicio, fin = ventana
    try:
        h, m = (int(x) for x in str(hora_programada).split(":"))
        programada = time(h, m)
    except (TypeError, ValueError):
        return None
    efectiva = max(programada, inicio)
    if efectiva >= fin:
        return None
    return efectiva.strftime("%H:%M")
