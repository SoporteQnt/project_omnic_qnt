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

  - Cada N minutos (recurrente con intervalo, programaciones_intervalo.py):
    la primera vuelta del día crea la campaña y las siguientes le suben solo
    los clientes nuevos. Reglas de esas subidas, abajo en «Vueltas que suben a
    la campaña del día».

Sin Flask, base de datos ni red: lo de festivos llega como parámetro para
poder probarlo.
"""

import unicodedata
from datetime import date, datetime, time, timedelta

from horario_contacto import hora_de_carga_efectiva

TIPOS = ("simple", "recurrente")
MAX_DIAS_BUSQUEDA = 400  # hasta dónde se busca el siguiente día con horario
# Crear la campaña en EstaQ toma 1-2 minutos (consulta del listado + formulario + listado):
# con la HoraInicio ya pasada al quedar creada, EstaQ no la marcaba (10/11/2026).
MARGEN_CREAR = timedelta(minutes=2)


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


def hora_inicio_campana(inicio: datetime, ahora: datetime, cierre: time = None) -> str:
    """
    HoraInicio ('HH:MM') de una campaña que se va a crear ya. La programada (inicio)
    si todavía faltan al menos MARGEN_CREAR; si no (Iniciar ahora, reintento, la app
    arrancó tarde, la consulta tardó), ahora + MARGEN_CREAR al minuto siguiente, para
    que la campaña quede creada antes de su hora. Nunca en o después del cierre del
    horario de contacto (cierre): ahí se deja la programada y la carga sigue como antes.
    """
    inicio = inicio.replace(tzinfo=None, second=0, microsecond=0)
    ahora = ahora.replace(tzinfo=None)
    minimo = ahora + MARGEN_CREAR
    if inicio >= minimo:
        return inicio.strftime("%H:%M")
    redondeado = datetime.combine(minimo.date(), time(minimo.hour, minimo.minute))
    if minimo > redondeado:
        redondeado += timedelta(minutes=1)
    if redondeado.date() != inicio.date() or (cierre is not None and redondeado.time() >= cierre):
        return inicio.strftime("%H:%M")
    return redondeado.strftime("%H:%M")


# ── Vueltas que suben a la campaña del día ────────────────────────────────
# EstaQ identifica cada registro de una campaña por su código de cliente (la
# columna 1 del CSV): un registro cuyo código ya está en la campaña NO se suma
# (15/10/2026, campaña 173779: 162 registros + otra subida de 162 con los códigos
# 1-162 → quedó con 162). construir_filas_estaq numera cada subida desde 1, así
# que la segunda vuelta de una recurrente cada N minutos perdía a sus clientes
# nuevos (o pisaba a los de la primera). Las subidas a una campaña que ya tiene
# registros siguen la numeración después de los que tiene.

def numerar_desde(filas, inicio: int):
    """Copia de las filas de EstaQ con el código de cliente (columna 0) consecutivo desde inicio."""
    return [[str(int(inicio) + i)] + list(fila[1:]) for i, fila in enumerate(filas or [])]


def primer_codigo_libre(total_estaq=None, ultimo_local=None) -> int:
    """
    Primer código de cliente de una subida a una campaña que ya existe: después del
    mayor entre el total de registros que muestra EstaQ (cuenta también los que se
    subieron a mano) y el último código que Omnic le subió (por si EstaQ no se pudo leer).
    """
    def entero(valor):
        try:
            return max(int(valor or 0), 0)
        except (TypeError, ValueError):
            return 0
    return max(entero(total_estaq), entero(ultimo_local)) + 1


def _estado_simple(texto) -> str:
    sin_tildes = "".join(c for c in unicodedata.normalize("NFD", str(texto or ""))
                         if unicodedata.category(c) != "Mn")
    return " ".join(sin_tildes.lower().split())


def campana_para_vuelta(campana):
    """
    ¿La vuelta sube sus clientes a la campaña del día o crea otra? campana = la fila
    del listado de EstaQ de ese día (estaq_service.leer_listado_campanas) o None si
    ya no aparece. Devuelve (accion, motivo):
      ("subir", None)    — en ejecución o programada: se suben ahí.
      ("subir", aviso)   — pausada: se suben igual y marcan cuando la reanuden (la
                           pausó una persona; Omnic no la reanuda).
      ("crear", motivo)  — borrada o terminada: lo que se le suba no se marca, así que
                           la vuelta crea otra campaña para el resto del día.
    """
    if campana is None:
        return "crear", "la campaña del día ya no aparece en EstaQ (¿la borraron?)"
    estado = _estado_simple(campana.get("estado"))
    if estado.startswith("terminada"):
        return "crear", f"la campaña del día está «{campana.get('estado')}» en EstaQ"
    if estado.startswith("pausada"):
        return "subir", "la campaña está pausada en EstaQ: los nuevos se marcan cuando la reanuden"
    return "subir", None


def se_puede_reanudar(campana) -> bool:
    """
    ¿La campaña del día terminó solo porque marcó toda su base («Terminada», no «Terminada por
    fecha» ni borrada)? Entonces la vuelta le sube los nuevos y le da «Reanudar» en vez de crear
    otra (jtortiz 15/12/2026: la #182977 terminaba sus 16 nuevos en 20 min y cada vuelta creaba
    «NOMBRE 2», «NOMBRE 3»…; EstaQ ofrece «Reanudar» en una Terminada).
    """
    return campana is not None and _estado_simple(campana.get("estado")) == "terminada"


def reanudada(campana) -> bool:
    """Después de «Reanudar»: ¿EstaQ la muestra marcando (o programada para marcar)?"""
    estado = _estado_simple((campana or {}).get("estado"))
    return estado.startswith("en ejecucion") or estado.startswith("programada")


def aviso_suma(total_antes, total_despues, subidos: int):
    """
    Texto si EstaQ no sumó todos los registros subidos a una campaña que ya tenía
    registros, o None si cuadra (o no se pudo leer el total antes o después).
    """
    if total_antes is None or total_despues is None or not subidos:
        return None
    sumados = int(total_despues) - int(total_antes)
    if sumados >= int(subidos):
        return None
    return (f"EstaQ solo sumó {max(sumados, 0)} de {int(subidos)} registros subidos "
            f"(tenía {int(total_antes)} y quedó con {int(total_despues)}).")


def descripcion(tipo, fecha_programada, hora_inicio, fecha_inicio, fecha_fin) -> str:
    """Texto corto de cuándo corre: 'Una vez 2026-10-17 08:00' / 'Todos los días 08:00 desde … hasta …'."""
    if tipo != "recurrente":
        return f"Una vez {fecha_programada:%Y-%m-%d %H:%M}" if fecha_programada else "Una vez"
    texto = f"Todos los días {hora_inicio}"
    if fecha_inicio:
        texto += f" desde {fecha_inicio}"
    texto += f" hasta {fecha_fin}" if fecha_fin else " (sin fecha final)"
    return texto
