"""
Horario de contacto para TODAS las cargas y envíos (Wolkvox, EstaQ, SMS y
Email; programaciones simples y recurrentes, cargas manuales, Excel y
AutoCampaign). Sin Flask, base de datos ni red: recibe la fecha/hora (en hora
de Colombia) para poder probarlo.

Máximo legal (Ley 2300 de 2023; decidido con operación el 2026-09-27, aprobado
por jurídico el 2026-09-28; cualquier cambio debe pasar de nuevo por jurídico):
  - Lunes a viernes: de 07:00 a 19:00.
  - Sábado: de 08:00 a 15:00.
  - Domingos y festivos de Colombia: no se carga.
Ajustes de Omnic (Programaciones › Horarios, guardados en BigQuery por
horario_bq.py, bcrodriguez 17/11/2026): por día de la semana y por fecha
puntual; solo ACORTAN el máximo legal (o cierran el día), nunca lo amplían.
La fecha manda sobre el día de la semana.
Fuera de la ventana no se carga nada; una programación que cae antes de que
abra corre al abrir (hora_de_carga_efectiva). Al cerrar la ventana Wolkvox se
detiene y limpia y las campañas de EstaQ cargadas desde Omnic se pausan (job
cierre_horario_contacto en app.py).
"""

from datetime import date, datetime, time

# Máximo legal. weekday(): lunes=0 ... domingo=6
VENTANAS = {
    0: (time(7, 0), time(19, 0)),
    1: (time(7, 0), time(19, 0)),
    2: (time(7, 0), time(19, 0)),
    3: (time(7, 0), time(19, 0)),
    4: (time(7, 0), time(19, 0)),
    5: (time(8, 0), time(15, 0)),
}

_NOMBRES_DIA = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")

# Ajustes de Omnic: semana = {weekday: (inicio, fin) | None (cerrado)};
# fechas = {date: (inicio, fin) | None}. Sin ajuste vale el máximo legal.
_AJUSTES = {"semana": {}, "fechas": {}}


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


def leer_hora(valor):
    """'HH:MM' -> time, o None si no es una hora válida."""
    try:
        h, m = (int(x) for x in str(valor or "").strip()[:5].split(":"))
        return time(h, m)
    except (TypeError, ValueError):
        return None


def fijar_ajustes(semana=None, fechas=None):
    """Reemplaza los ajustes de Omnic (los lee horario_bq.sincronizar cada minuto)."""
    global _AJUSTES
    _AJUSTES = {"semana": dict(semana or {}), "fechas": dict(fechas or {})}


def ajustes() -> dict:
    """Copia de los ajustes vigentes: {"semana": {...}, "fechas": {...}}."""
    actual = _AJUSTES
    return {"semana": dict(actual["semana"]), "fechas": dict(actual["fechas"])}


def ventana_legal(dia: date, festivo=None):
    """(inicio, fin) del máximo legal de ese día, o None (domingo o festivo)."""
    festivo = festivo or es_festivo
    ventana = VENTANAS.get(dia.weekday())
    if ventana is None or festivo(dia):
        return None
    return ventana


def _propia(dia: date, aj: dict):
    """(hay ajuste, ventana del ajuste o None si lo cierra) de ese día; la fecha manda."""
    if dia in aj["fechas"]:
        return True, aj["fechas"][dia]
    if dia.weekday() in aj["semana"]:
        return True, aj["semana"][dia.weekday()]
    return False, None


def ventana_del_dia(dia: date, festivo=None, ajustes_=None):
    """
    (inicio, fin) de la ventana de contacto de ese día, o None si ese día no
    se carga (domingo, festivo o cerrado en Horarios): el máximo legal recortado
    por el ajuste de Omnic. festivo / ajustes_: para probar sin la librería ni
    los ajustes vigentes.
    """
    legal = ventana_legal(dia, festivo)
    if legal is None:
        return None
    hay, propia = _propia(dia, ajustes_ or _AJUSTES)
    if not hay:
        return legal
    if propia is None:
        return None
    inicio, fin = max(propia[0], legal[0]), min(propia[1], legal[1])
    return (inicio, fin) if inicio < fin else None


def motivo_fuera_de_horario(ahora: datetime, festivo=None):
    """
    Motivo para NO cargar en este momento, o None si está dentro de la
    ventana de contacto. ahora: hora de Colombia (con o sin zona).
    """
    dia = ahora.date()
    try:
        legal = ventana_legal(dia, festivo)
        ventana = ventana_del_dia(dia, festivo) if legal else None
    except ErrorFestivos as exc:
        return str(exc)
    if legal is None:
        motivo = "festivo" if dia.weekday() != 6 else "domingo"
        return f"Fuera del horario de contacto: hoy ({dia:%Y-%m-%d}) es {motivo}, no se carga."
    if ventana is None:
        return (f"Fuera del horario de contacto: hoy ({dia:%Y-%m-%d}) está cerrado en "
                f"Programaciones › Horarios, no se carga.")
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
    programada = leer_hora(hora_programada)
    if programada is None:
        return None
    efectiva = max(programada, inicio)
    if efectiva >= fin:
        return None
    return efectiva.strftime("%H:%M")


def hora_final_campana(dia, hora_final: str, festivo=None) -> str:
    """
    HoraFinal de una campaña que arranca ese día (date o 'AAAA-MM-DD'): la pedida,
    pero nunca después del cierre de la ventana de ese día (los IVR iban siempre a
    las 19:00, también el sábado). Sin ventana ese día o con datos no válidos la
    deja igual: la carga la frena motivo_fuera_de_horario.
    """
    try:
        dia = dia if isinstance(dia, date) else date.fromisoformat(str(dia or "")[:10])
        ventana = ventana_del_dia(dia, festivo)
    except (ValueError, ErrorFestivos):
        return hora_final
    pedida = leer_hora(hora_final)
    if ventana is None or pedida is None:
        return hora_final
    return min(pedida, ventana[1]).strftime("%H:%M")


def cierre_del_dia(ahora: datetime, festivo=None):
    """
    Para el cierre (detener Wolkvox y pausar EstaQ): 'HH:MM' del cierre si la
    ventana de hoy ya terminó, 'cerrado' si hoy se cerró en Horarios, o None si
    sigue abierta, aún no abre o hoy no hay horario legal (domingo o festivo).
    """
    dia = ahora.date()
    try:
        if ventana_legal(dia, festivo) is None:
            return None
        ventana = ventana_del_dia(dia, festivo)
    except ErrorFestivos:
        return None
    if ventana is None:
        return "cerrado"
    hora = ahora.time().replace(tzinfo=None)
    return ventana[1].strftime("%H:%M") if hora >= ventana[1] else None


def motivo_ajuste(dia_semana: int, inicio, fin, cerrado: bool = False):
    """Motivo para no aceptar un ajuste de ese día de la semana (0-6), o None si vale."""
    legal = VENTANAS.get(dia_semana)
    if legal is None:
        return "Los domingos no se carga: no hay horario que ajustar."
    if cerrado:
        return None
    if inicio is None or fin is None:
        return "Pon la hora de inicio y la de fin."
    if fin <= inicio:
        return "La hora de fin debe ser después de la de inicio."
    if inicio < legal[0] or fin > legal[1]:
        return (f"El {_NOMBRES_DIA[dia_semana]} solo se puede contactar de {legal[0]:%H:%M} a "
                f"{legal[1]:%H:%M} (Ley 2300 de 2023, aprobado por jurídico): el horario de Omnic "
                f"puede acortarlo, nunca ampliarlo.")
    return None


def semana(ajustes_=None) -> list:
    """Lunes a domingo: [{dia, nombre, legal, propia, cerrado, efectiva}] con horas 'HH:MM' (vacío = no aplica)."""
    aj = ajustes_ or _AJUSTES
    salida = []
    for d in range(7):
        legal = VENTANAS.get(d)
        hay = d in aj["semana"]
        propia = aj["semana"].get(d) if hay else None
        efectiva = legal
        if legal and hay:
            efectiva = None if propia is None else (max(propia[0], legal[0]), min(propia[1], legal[1]))
            if efectiva and efectiva[0] >= efectiva[1]:
                efectiva = None
        texto = lambda v: [v[0].strftime("%H:%M"), v[1].strftime("%H:%M")] if v else None
        salida.append({"dia": d, "nombre": _NOMBRES_DIA[d], "legal": texto(legal), "ajustado": hay,
                       "propia": texto(propia), "cerrado": hay and propia is None, "efectiva": texto(efectiva)})
    return salida
