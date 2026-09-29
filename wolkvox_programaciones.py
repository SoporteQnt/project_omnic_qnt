"""
Reglas de intentos para las programaciones de Wolkvox (ProgramacionCampana).
Sin Flask, base de datos ni red: reciben la programación y la hora actual,
para poder probarlas con objetos falsos.

- Máximo MAX_INTENTOS_POR_DIA intentos por día (el contador se reinicia al
  cambiar el día).
- Entre un intento y el siguiente deben pasar ESPERA_ENTRE_INTENTOS.
- Un fallo deja la programación en 'pendiente' (reintentable) y guarda el
  mensaje en ultimo_error.
- Las fechas se guardan sin zona horaria, en hora de Colombia, como el resto
  de columnas de la tabla en SQLite.
"""

from datetime import timedelta

TIPOS_CAMPANA = ("predictive", "preview")  # opciones de la pantalla Programar
TIPO_CAMPANA_POR_DEFECTO = "predictive"
MAX_INTENTOS_POR_DIA = 2
ESPERA_ENTRE_INTENTOS = timedelta(minutes=10)
LARGO_MAX_ERROR = 1000


def normalizar_tipo_campana(valor):
    """
    Devuelve (tipo, error). Vacío → 'predictive'. Solo se aceptan TIPOS_CAMPANA.
    """
    tipo = str(valor or "").strip().lower() or TIPO_CAMPANA_POR_DEFECTO
    if tipo not in TIPOS_CAMPANA:
        return None, (
            f"Tipo de campaña inválido: '{valor}'. Use uno de: {', '.join(TIPOS_CAMPANA)}."
        )
    return tipo, None


def _sin_zona(dt):
    """Quita la zona horaria (las fechas se comparan en hora local de Colombia)."""
    if dt is not None and dt.tzinfo is not None:
        return dt.replace(tzinfo=None)
    return dt


def intentos_de_hoy(prog, ahora) -> int:
    """Intentos hechos hoy (0 si el último intento fue otro día o nunca)."""
    ultimo = _sin_zona(getattr(prog, "fecha_ultimo_intento", None))
    if ultimo is None or ultimo.date() != _sin_zona(ahora).date():
        return 0
    return int(getattr(prog, "intentos_hoy", 0) or 0)


def motivo_para_no_intentar(prog, ahora):
    """Devuelve por qué no se debe intentar ahora, o None si se puede."""
    ahora = _sin_zona(ahora)
    intentos = intentos_de_hoy(prog, ahora)
    if intentos >= MAX_INTENTOS_POR_DIA:
        return f"máximo de {MAX_INTENTOS_POR_DIA} intentos alcanzado hoy"
    if intentos >= 1:
        siguiente = _sin_zona(prog.fecha_ultimo_intento) + ESPERA_ENTRE_INTENTOS
        if ahora < siguiente:
            faltan = int((siguiente - ahora).total_seconds() // 60) + 1
            return f"esperando entre intentos (faltan {faltan} min)"
    return None


def registrar_intento(prog, ahora) -> None:
    """Suma un intento del día (reinicia el contador si cambió el día)."""
    prog.intentos_hoy = intentos_de_hoy(prog, ahora) + 1
    prog.fecha_ultimo_intento = _sin_zona(ahora)


def registrar_exito(prog, ahora, resultado) -> None:
    prog.fecha_ejecucion = _sin_zona(ahora)
    prog.total_destinatarios = (resultado or {}).get("records_sent", 0)
    prog.ultimo_error = None
    prog.fecha_actualizacion = _sin_zona(ahora)
    if prog.tipo_programacion == "recurrente":
        prog.estado = "enviado"


def registrar_fallo(prog, ahora, mensaje) -> None:
    """Guarda el error y deja la programación reintentable ('pendiente')."""
    texto = str(mensaje or "Error desconocido").strip()
    if len(texto) > LARGO_MAX_ERROR:
        texto = texto[: LARGO_MAX_ERROR - 3] + "..."
    prog.ultimo_error = texto
    prog.estado = "pendiente"
    prog.fecha_actualizacion = _sin_zona(ahora)


def mensaje_de_resultado_fallido(resultado) -> str:
    """
    Resumen de una carga con success=False. Solo usa conteos: no copia el
    texto de respuesta de Wolkvox, que puede traer datos de clientes.
    """
    resultado = resultado or {}
    lotes_con_error = len(resultado.get("errors") or [])
    return (
        f"Carga incompleta: {resultado.get('records_sent', 0)} registros enviados, "
        f"{resultado.get('records_failed', 0)} no enviados, "
        f"{lotes_con_error} lotes con error."
    )


def motivo_horario_invalido_simple(fecha, hora_inicio, hora_fin, ahora):
    """
    Programación simple: hora_fin debe ser posterior a hora_inicio (mismo día)
    y la fecha + hora_fin debe ser posterior al momento actual. Devuelve el
    mensaje de error o None. fecha: datetime del día programado; horas 'HH:MM';
    ahora: datetime en hora de Colombia.
    """
    try:
        hi_h, hi_m = (int(x) for x in str(hora_inicio).split(":"))
        hf_h, hf_m = (int(x) for x in str(hora_fin).split(":"))
        dia = _sin_zona(fecha)
        inicio = dia.replace(hour=hi_h, minute=hi_m, second=0, microsecond=0)
        fin = dia.replace(hour=hf_h, minute=hf_m, second=0, microsecond=0)
    except (TypeError, ValueError, AttributeError):
        return "Formato de hora inválido. Use HH:MM."
    if fin <= inicio:
        return (
            f"La hora de finalización ({hora_fin}) debe ser posterior a la hora de "
            f"inicio ({hora_inicio})."
        )
    ahora = _sin_zona(ahora)
    if fin <= ahora:
        return (
            f"La hora de finalización ({dia:%Y-%m-%d} {hora_fin}) ya pasó: debe ser "
            f"posterior a la hora actual ({ahora:%Y-%m-%d %H:%M})."
        )
    return None


def sincronizar_hora_simple(prog, campos_actualizados):
    """
    Programación simple editada: fecha_programada y hora_inicio deben tener la
    misma hora (el buscador usa una u otra según el caso).
      - Si cambió fecha_programada, hora_inicio toma su hora.
      - Si cambió solo hora_inicio, se ajusta la hora de fecha_programada.
      - Si llegaron las dos con horas distintas, es un error.
    Devuelve el mensaje de error o None. No hace nada con las recurrentes
    (no usan fecha_programada) ni si no hay fecha_programada.
    """
    if getattr(prog, "tipo_programacion", None) != "simple":
        return None
    fecha = _sin_zona(getattr(prog, "fecha_programada", None))
    cambio_fecha = "fecha_programada" in campos_actualizados
    cambio_hora = "hora_inicio" in campos_actualizados

    if cambio_hora:
        try:
            h, m = (int(x) for x in str(prog.hora_inicio).split(":"))
            if not (0 <= h <= 23 and 0 <= m <= 59) or len(str(prog.hora_inicio)) != 5:
                raise ValueError
        except (TypeError, ValueError):
            return "Formato de hora de inicio inválido. Use HH:MM."

    if fecha is None:
        return None

    hora_de_fecha = fecha.strftime("%H:%M")
    if cambio_fecha and cambio_hora and prog.hora_inicio != hora_de_fecha:
        return (
            f"La hora de inicio ({prog.hora_inicio}) no coincide con la hora de la "
            f"fecha programada ({hora_de_fecha}). Envíe solo una de las dos o la misma hora."
        )
    if cambio_fecha:
        prog.hora_inicio = hora_de_fecha
    elif cambio_hora:
        prog.fecha_programada = fecha.replace(hour=h, minute=m, second=0, microsecond=0)
    return None


ESTADO_EN_CURSO = "en_curso"


def estado_para_mostrar(prog) -> str:
    """
    Estado que se muestra en el Historial. No cambia el estado guardado (el
    buscador depende de 'pendiente'):
      - simple en 'pendiente' que ya cargó con éxito (fecha_ejecucion) →
        'en_curso': la campaña está cargada en Wolkvox y aún no se cerró en
        hora_fin (al cerrarse pasa a 'completado', o 'fallido' si no cargó);
      - cualquier otro caso → el estado guardado tal cual.
    """
    estado = getattr(prog, "estado", None)
    if (getattr(prog, "tipo_programacion", None) == "simple" and estado == "pendiente"
            and getattr(prog, "fecha_ejecucion", None)):
        return ESTADO_EN_CURSO
    return estado


def llego_a_cargar(prog) -> bool:
    """
    True si la programación dejó registros en Wolkvox al menos una vez: una
    carga exitosa (fecha_ejecucion) o una carga parcial que envió registros
    (total_destinatarios > 0).
    """
    return bool(getattr(prog, "fecha_ejecucion", None)) or int(getattr(prog, "total_destinatarios", 0) or 0) > 0


def estado_al_cerrar_simple(prog) -> str:
    """Estado de una programación simple al llegar a hora_fin."""
    return "completado" if prog.fecha_ejecucion else "fallido"


def reiniciar_intentos(prog) -> None:
    """Reactivación manual: vuelve a permitir los intentos del día."""
    prog.intentos_hoy = 0
    prog.fecha_ultimo_intento = None


def motivo_para_no_iniciar(prog, ahora):
    """
    Motivo para NO darle play desde Programaciones a la campaña de esta
    programación, o None si se puede. Solo se inicia una campaña que esta
    programación cargó hoy: así no se prende una campaña con registros viejos
    ni una que todavía no se ha cargado. El horario de contacto se revisa
    aparte (horario_contacto.motivo_fuera_de_horario).
    """
    estado = getattr(prog, "estado", None)
    if estado not in ("pendiente", "enviado"):
        return f"La programación no está activa (estado: {estado})."
    ejecucion = getattr(prog, "fecha_ejecucion", None)
    if not ejecucion or _sin_zona(ejecucion).date() != _sin_zona(ahora).date():
        return "Esta programación todavía no ha cargado hoy: no hay nada que iniciar."
    return None


# ── "Al terminar": play automático cuando otra campaña acaba ──────────────

def leer_esperar_campana(servidor, campana, servidor_propio, campana_propia):
    """
    Valida la campaña a esperar del formulario. Devuelve
    (servidor, campaña, error). Campaña vacía → (None, None, None): no espera.
    Sin servidor se usa el de la programación. No puede esperarse a sí misma.
    """
    campana = str(campana or "").strip()
    if not campana:
        return None, None, None
    if not campana.isdigit():
        return None, None, f"El ID de la campaña a esperar debe ser numérico (llegó '{campana}')."
    servidor = str(servidor or "").strip() or str(servidor_propio or "").strip()
    if servidor == str(servidor_propio or "").strip() and campana == str(campana_propia or "").strip():
        return None, None, "La programación no puede esperar a su propia campaña."
    return servidor, campana, None


def _entero(valor):
    try:
        return int(str(valor).replace(".", "").replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def campana_termino(fila):
    """
    (terminó, detalle) según la fila de la campaña en el tablero de Wolkvox
    (real_time.php?api=campaigns). Terminó cuando los llamados (dial) llegan
    al total (records) y hay registros. El status no sirve: una campaña que
    acabó sigue en 'started' (7982 el 29/09: records=dial=12885, started).
    Sin registros no cuenta como terminada: puede que aún no se haya cargado.
    """
    if not fila:
        return False, "no aparece en el tablero de Wolkvox"
    total = _entero(fila.get("records"))
    llamados = _entero(fila.get("dial"))
    detalle = f"llamados={llamados} de {total} (status={fila.get('status', '-')})"
    if not total or llamados is None:
        return False, detalle
    return llamados >= total, detalle


def motivo_para_no_esperar(prog, ahora):
    """
    Motivo para que el escáner NO revise hoy la campaña esperada de esta
    programación, o None si debe revisarla: tiene campaña a esperar, está
    activa, ya cargó hoy (motivo_para_no_iniciar) y hoy no se le dio play
    automático todavía.
    """
    if not str(getattr(prog, "esperar_campana", None) or "").strip():
        return "no espera ninguna campaña"
    motivo = motivo_para_no_iniciar(prog, ahora)
    if motivo:
        return motivo
    ultimo = _sin_zona(getattr(prog, "fecha_inicio_al_terminar", None))
    if ultimo is not None and ultimo.date() == _sin_zona(ahora).date():
        return "ya se le dio play hoy al terminar la otra campaña"
    return None


def buscar_en_tablero(filas, campana):
    """
    Fila de la campaña en el tablero de Wolkvox. El tablero no trae
    campaign_id: el ID va al inicio del nombre ('7982 - LOCALIZACION - ...').
    """
    campana = str(campana or "").strip()
    for fila in filas or []:
        if not isinstance(fila, dict):
            continue
        ident = str(fila.get("campaign_id") or "").strip()
        if not ident:
            ident = str(fila.get("campaign") or "").split(" - ")[0].strip()
        if ident == campana:
            return fila
    return None
