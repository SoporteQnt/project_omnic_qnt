"""
vigia_programaciones.py — Por qué no corrió un turno de una programación (bcrodriguez 17/11/2026).

El job vigia_programaciones (app.py, cada minuto) mira los turnos de hoy de las
programaciones de ESTE PC (Robot, Marcador, SMS, Email). Un turno que pasó hace más de
historial_programaciones.ESPERA_TURNO sin arrancar ni dejar ejecución queda en
logs/envios como «NO CORRIÓ» con su turno («Turno: 15:02») y el motivo que se pudo
averiguar aquí; así Programaciones › General lo pinta en rojo con el porqué y ofrece
«Reenviar». Si la tarea de la programación no estaba en el scheduler, el vigía la vuelve
a agendar para su próximo turno (el turno perdido no se corre solo: eso es Reenviar).

Sin Flask, base de datos ni red: todo llega como parámetro para poder probarlo.
"""
import re
from datetime import datetime, timedelta

# Más que esto sin latido del vigía = Omnic no estaba funcionando (apagado, suspendido, colgado).
HUECO_MINIMO = timedelta(minutes=3)
# Una tarea con fecha fija cuya próxima corrida pasó hace más de esto: el scheduler no la lanzó.
ATRASO_SCHEDULER = timedelta(minutes=2)
COPIA_PRUEBA = "Copia de prueba (WOLKVOX_COPIA_PRUEBA=1): aquí no se envía ni se carga."

# Cómo nombra cada canal a sus programaciones en los logs (para buscar su error).
_PATRONES = {
    "marcador": r"IVR[^#\n]{{0,20}}#{id}\b",
    "sms": r"SMS[^#\n]{{0,25}}#{id}\b",
    "email": r"[Ee]mail[^#\n]{{0,25}}#{id}\b",
    "robot": r"(?:[Pp]rogramaci[oó]n (?:#)?{id}\b|(?:Simple|Recurrente) #{id}\b)",
}
_LINEA = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})[,.\d]* - [A-Z]+ - (.*)$")


def _hm(dt, dia=None) -> str:
    """'15:02', o '16/11 22:50' si es de otro día que dia."""
    return dt.strftime("%d/%m %H:%M" if dia is not None and dt.date() != dia else "%H:%M")


def anotar_latido(huecos: list, ultimo, ahora: datetime) -> list:
    """Con el latido anterior (o None) y el de ahora: agrega el hueco si pasó más de HUECO_MINIMO."""
    if ultimo is not None and ahora - ultimo > HUECO_MINIMO:
        huecos.append((ultimo, ahora))
    return huecos


def hueco_de(turno: datetime, huecos) -> tuple:
    """(desde, hasta) del hueco sin Omnic que cubre la hora del turno, o None."""
    for desde, hasta in huecos or ():
        if desde <= turno <= hasta:
            return desde, hasta
    return None


def buscar_error(texto: str, canal: str, prog_id, desde: datetime, hasta: datetime) -> str:
    """Último mensaje de logs/errores entre desde y hasta que nombra esa programación, o ''."""
    patron = _PATRONES.get(canal)
    if not patron or not texto:
        return ""
    nombre = re.compile(patron.format(id=re.escape(str(prog_id))))
    hallado = ""
    for linea in texto.splitlines():
        m = _LINEA.match(linea.strip())
        if not m or not nombre.search(m.group(2)):
            continue
        try:
            cuando = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        if desde <= cuando <= hasta and "[ENVÍO" not in m.group(2):
            hallado = " ".join(m.group(2).split())[:300]
    return hallado


def diagnosticar(turno: datetime, ahora: datetime, *, arranque: datetime, huecos=(), job=None,
                 copia_prueba=False, error="", se_puede_rearmar=True, a_medias=False) -> tuple:
    """
    (motivo, rearmar) de un turno que no corrió.
    arranque: cuándo arrancó este Omnic. huecos: [(desde, hasta)] sin latido del vigía
    (el primero puede ser el apagado de antes de arrancar). job: None si su tarea no está
    en el scheduler, o {"proxima": datetime | None, "fecha_fija": bool} (fecha fija = el
    Marcador y los SMS de una vez; los demás se revisan cada minuto). error: lo que dejó
    en logs/errores. a_medias: dice «ejecutando» pero no está corriendo. rearmar: True si
    hay que volver a agendar su tarea.
    """
    hueco = hueco_de(turno, huecos)
    if arranque > turno:
        if hueco:
            return (f"Omnic estaba apagado: dejó de funcionar a las {_hm(hueco[0], turno.date())} y volvió a las "
                    f"{_hm(hueco[1])} (PC apagado o reiniciado, u Omnic cerrado)."), False
        # El apagado de antes de arrancar termina en arranque: si el turno es de antes, el Omnic
        # anterior estaba funcionando y no lo corrió.
        previo = next((h for h in huecos or () if h[1] == arranque), None)
        if previo and turno < previo[0]:
            return (f"No corrió en el Omnic que funcionaba a esa hora (se cerró a las {_hm(previo[0])} y "
                    f"volvió a arrancar a las {_hm(arranque)})" + (f": {error}" if error else " y no dejó error.")), False
        # Sin latido de antes (la primera vez que corre el vigía) no se sabe cuál de las dos fue.
        return (f"No corrió antes de que arrancara este Omnic (a las {_hm(arranque)}): estaba apagado o se "
                "reinició."), False
    if hueco:
        return (f"Omnic no estuvo funcionando de {_hm(hueco[0], turno.date())} a {_hm(hueco[1])} (el PC se "
                "suspendió, se bloqueó o Omnic se colgó): no corrió a su hora."), False
    if copia_prueba:
        return COPIA_PRUEBA, False
    if error:
        return f"Falló antes de enviar: {error}", False
    if a_medias:
        return ("Quedó a medias: dice «ejecutando» pero no está corriendo (la corrida se cortó sin terminar "
                "y no dejó error)."), False
    if job is None:
        if se_puede_rearmar:
            return ("Su tarea no estaba en el scheduler (se perdió): Omnic la volvió a agendar para su "
                    "próximo turno. Este no se corre solo: usa Reenviar."), True
        return "Su tarea no estaba en el scheduler (se perdió) y no dejó error.", False
    proxima = job.get("proxima")
    if proxima is None:
        return "Su tarea está en el scheduler pero en pausa (sin próxima corrida).", False
    if job.get("fecha_fija") and proxima > turno + timedelta(minutes=1):
        return (f"Su tarea estaba agendada para las {_hm(proxima)}"
                + (f" del {proxima:%d/%m}" if proxima.date() != turno.date() else "")
                + f", no para las {_hm(turno)}: se saltó este turno."), False
    if proxima < ahora - ATRASO_SCHEDULER:
        return (f"El scheduler no la lanzó: su tarea quedó atrasada desde las {_hm(proxima)} "
                "(scheduler ocupado o detenido)."), False
    return "No arrancó y no dejó ningún error en el registro.", False
