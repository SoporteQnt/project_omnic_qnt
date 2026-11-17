"""
registro_logs.py — Carpeta logs/ con todo lo que pasa en la app, en .txt.

  logs/
    consola/consola_AAAA-MM-DD.txt    lo mismo que sale en la consola (logging, print, tracebacks)
    errores/errores_AAAA-MM-DD.txt    advertencias, errores y excepciones con su traceback
    envios/envios_AAAA-MM-DD.txt      cada envío (Wolkvox, SMS, Email, IVR): hora, quién, campaña,
                                      consulta, clientes, resultado y error si lo hubo
    acciones/acciones_AAAA-MM-DD.txt  cada acción de una persona (todo lo que no es GET y las descargas)
    usuarios/<usuario>/AAAA-MM.txt    los envíos y acciones de cada persona

Cada envío también sale en la consola en una línea (y por eso en consola_*.txt).
Nunca se guardan teléfonos, correos de clientes, claves ni cuerpos de peticiones:
de los clientes solo van las cantidades; la consulta permite volver a sacarlos.
La carpeta está en .gitignore. Los archivos de consola y errores de más de
DIAS_CONSOLA días se borran al arrancar; envíos, acciones y usuarios se guardan siempre.

Sin Flask ni base de datos al importar: se puede usar desde cualquier script.
"""

import logging
import os
import re
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

CARPETA = Path(__file__).resolve().parent / "logs"
DIAS_CONSOLA = 90
FORMATO = "%(asctime)s - %(levelname)s - %(message)s"
FORMATO_FECHA = "%Y-%m-%d %H:%M:%S"
SEPARADOR = "═" * 78
MAX_CONSULTA = 20000  # caracteres de la consulta que se guardan por envío

_candado = threading.RLock()
_instalado = False
logger = logging.getLogger("envios")


# ─────────────────────────────────────────────────────────────────────────────
# Escritura
# ─────────────────────────────────────────────────────────────────────────────

def _ahora():
    try:
        import pytz
        return datetime.now(pytz.timezone("America/Bogota")).replace(tzinfo=None)
    except Exception:
        return datetime.now()


def _ruta(subcarpeta, nombre):
    carpeta = CARPETA / subcarpeta
    carpeta.mkdir(parents=True, exist_ok=True)
    return carpeta / nombre


def _escribir(ruta, texto):
    """Agrega texto al archivo. Nunca rompe a quien llama."""
    try:
        with _candado, open(ruta, "a", encoding="utf-8") as f:
            f.write(texto)
    except Exception:
        pass


def _hoy():
    return _ahora().strftime("%Y-%m-%d")


def _nombre_usuario(usuario):
    """Nombre de carpeta seguro en Windows para un usuario (su correo)."""
    limpio = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(usuario or "").strip().lower())
    return limpio.strip(". ") or "sin_usuario"


def usuario_sesion():
    """Usuario con sesión iniciada en la petición actual, o None (scheduler, scripts)."""
    try:
        from flask import g, has_request_context
        if has_request_context():
            u = g.get("usuario")
            return u.usuario if u is not None else None
    except Exception:
        pass
    return None


# ─────────────────────────────────────────────────────────────────────────────
# Consola → logs/consola (y líneas con ❌ → logs/errores)
# ─────────────────────────────────────────────────────────────────────────────

class _Espejo:
    """Envuelve sys.stdout / sys.stderr: escribe en la consola y en consola_<día>.txt."""

    def __init__(self, original):
        self._original = original
        self._pendiente = ""

    def write(self, texto):
        try:
            n = self._original.write(texto) if self._original else len(texto)
        except Exception:
            n = len(texto)
        try:
            _escribir(_ruta("consola", f"consola_{_hoy()}.txt"), texto)
            self._copiar_errores(texto)
        except Exception:
            pass
        return n

    def _copiar_errores(self, texto):
        # Los print con ❌ no pasan por logging: se copian a errores. Las líneas de
        # logging WARNING/ERROR ya llegan por _ManejadorErrores.
        self._pendiente += texto
        if "\n" not in self._pendiente:
            return
        *lineas, self._pendiente = self._pendiente.split("\n")
        for linea in lineas:
            if "❌" in linea and " - ERROR - " not in linea and " - WARNING - " not in linea \
                    and " - CRITICAL - " not in linea:
                _escribir(_ruta("errores", f"errores_{_hoy()}.txt"), linea + "\n")

    def flush(self):
        try:
            if self._original:
                self._original.flush()
        except Exception:
            pass

    def __getattr__(self, nombre):
        return getattr(self._original, nombre)


class _ManejadorErrores(logging.Handler):
    """WARNING o más grave → errores_<día>.txt, con el traceback si lo hay."""

    def emit(self, record):
        try:
            _escribir(_ruta("errores", f"errores_{_hoy()}.txt"), self.format(record) + "\n")
        except Exception:
            self.handleError(record)


def _excepcion_no_atrapada(tipo, valor, tb, hilo=None):
    import traceback
    donde = f" (hilo {hilo})" if hilo else ""
    texto = "".join(traceback.format_exception(tipo, valor, tb))
    _escribir(_ruta("errores", f"errores_{_hoy()}.txt"),
              f"{_ahora().strftime(FORMATO_FECHA)} - CRITICAL - Excepción no atrapada{donde}:\n{texto}\n")


def _limpiar_viejos():
    limite = (_ahora() - timedelta(days=DIAS_CONSOLA)).strftime("%Y-%m-%d")
    for sub in ("consola", "errores"):
        carpeta = CARPETA / sub
        if not carpeta.exists():
            continue
        for archivo in carpeta.glob(f"{sub}_*.txt"):
            dia = archivo.stem.split("_", 1)[-1]
            if dia < limite:
                try:
                    archivo.unlink()
                except Exception:
                    pass


def instalar():
    """Copia la consola a logs/consola y los errores a logs/errores. Se puede llamar
    varias veces (solo instala una vez). Llamarla antes de crear los StreamHandler de
    logging, para que la consola de logging también pase por el espejo."""
    global _instalado
    with _candado:
        if _instalado:
            return
        _instalado = True
    CARPETA.mkdir(parents=True, exist_ok=True)
    _limpiar_viejos()
    salida, error = sys.stdout, sys.stderr
    sys.stdout = _Espejo(salida)
    sys.stderr = _Espejo(error)
    # StreamHandler creados antes apuntan al stream viejo: se les pone el espejo.
    for log in [logging.getLogger()] + [l for l in logging.Logger.manager.loggerDict.values()
                                        if isinstance(l, logging.Logger)]:
        for h in log.handlers:
            if type(h) is logging.StreamHandler:
                if h.stream is error:
                    h.setStream(sys.stderr)
                elif h.stream is salida:
                    h.setStream(sys.stdout)

    sys_hook_anterior = sys.excepthook

    def hook(tipo, valor, tb):
        _excepcion_no_atrapada(tipo, valor, tb)
        sys_hook_anterior(tipo, valor, tb)
    sys.excepthook = hook

    hilo_hook_anterior = threading.excepthook

    def hook_hilo(args):
        _excepcion_no_atrapada(args.exc_type, args.exc_value, args.exc_traceback,
                               getattr(args.thread, "name", None))
        hilo_hook_anterior(args)
    threading.excepthook = hook_hilo


def manejador_errores():
    """Handler de logging para logs/errores (backend lo agrega a la raíz y a 'execution')."""
    h = _ManejadorErrores(level=logging.WARNING)
    h.setFormatter(logging.Formatter(FORMATO, datefmt=FORMATO_FECHA))
    return h


# ─────────────────────────────────────────────────────────────────────────────
# Envíos y acciones
# ─────────────────────────────────────────────────────────────────────────────

def _miles(n):
    try:
        return f"{int(n):,}".replace(",", ".")
    except (TypeError, ValueError):
        return str(n)


# Turno ('HH:MM', o varios 'HH:MM, HH:MM' en un reenvío) de la programación que corre en
# este hilo: registrar_envio lo pone en cada envío de esa programación («Turno:») y así
# Programaciones › General sabe a qué turno de hoy pertenece, aunque corra tarde.
_hilo = threading.local()


def fijar_turno(turno):
    """Turno que corre en este hilo (None lo quita). Los jobs lo quitan al terminar (los hilos se reusan)."""
    _hilo.turno = turno or None


def turno_actual():
    return getattr(_hilo, "turno", None)


def registrar_envio(canal, estado, *, usuario=None, campana="", consulta="", clientes=None,
                    datos=None, error=None, duracion=None, programacion=None, origen=None):
    """
    Guarda un envío en logs/envios y en la carpeta de la persona, y lo deja en la consola.

    canal: WOLKVOX, SMS, EMAIL o IVR. estado: ENVIADO, PARCIAL, ERROR, BLOQUEADO...
    usuario: quien lo envió; con sesión iniciada manda la sesión. programacion: id si
    lo lanzó el scheduler. clientes: dict etiqueta → cantidad (consultados, enviados...).
    datos: dict etiqueta → valor con el resto del detalle. origen: para un envío que se registra
    desde un hilo en segundo plano (sin sesión) pero lo lanzó alguien desde la pantalla.
    Nunca rompe a quien llama.
    """
    try:
        en_sesion = usuario_sesion()
        quien = en_sesion or (usuario or "").strip() or "sistema"
        if origen:
            pass
        elif programacion is not None and not en_sesion:
            origen = f"programación automática #{programacion}"
        elif en_sesion:
            origen = "desde la pantalla"
        else:
            origen = "proceso automático"
        ahora = _ahora()
        if programacion is not None and turno_actual() and not any((datos or {}).get(k) for k in ("Turno", "Vuelta")):
            datos = {**(datos or {}), "Turno": turno_actual()}
        lineas = [SEPARADOR, f"{ahora.strftime(FORMATO_FECHA)} · {canal} · {estado}",
                  f"Usuario:    {quien} ({origen})"]
        if campana:
            lineas.append(f"Campaña:    {campana}")
        if clientes:
            lineas.append("Clientes:   " + " · ".join(f"{k} {_miles(v)}" for k, v in clientes.items()
                                                      if v not in (None, "")))
        for k, v in (datos or {}).items():
            if v not in (None, "", [], {}):
                lineas.append(f"{(k + ':').ljust(11)} {v}")
        if duracion is not None:
            lineas.append(f"Duración:   {duracion:.1f} s")
        if error:
            lineas.append(f"Error:      {error}")
        if consulta:
            texto = str(consulta).strip()
            if len(texto) > MAX_CONSULTA:
                texto = texto[:MAX_CONSULTA] + f"\n… (consulta cortada, {len(texto)} caracteres)"
            lineas.append("Consulta:")
            lineas.extend("    " + l for l in texto.splitlines())
        bloque = "\n".join(lineas) + "\n\n"
        _escribir(_ruta("envios", f"envios_{ahora:%Y-%m-%d}.txt"), bloque)
        _escribir(_ruta(Path("usuarios") / _nombre_usuario(quien), f"{ahora:%Y-%m}.txt"), bloque)

        resumen_clientes = ", ".join(f"{k} {_miles(v)}" for k, v in (clientes or {}).items() if v not in (None, ""))
        linea = f"📒 [ENVÍO {canal}] {estado} · {quien} · {campana or '(sin nombre)'}" + \
                (f" · {resumen_clientes}" if resumen_clientes else "") + (f" · error: {error}" if error else "")
        # Con error sale como ERROR: así también queda en logs/errores (una línea).
        (logger.error if error else logger.info)(linea)
    except Exception as e:
        try:
            logger.warning(f"No se pudo escribir el log del envío {canal}: {e}")
        except Exception:
            pass


def registrar_accion(*, usuario, perfil="", metodo="", ruta="", canal="", accion="", campana="",
                     registros=None, estado_http=None, resultado=""):
    """Una acción de una persona (lo mismo que RegistroAccion) → logs/acciones y su carpeta."""
    try:
        ahora = _ahora()
        partes = [ahora.strftime(FORMATO_FECHA), usuario or "sin_usuario"]
        if perfil:
            partes.append(perfil)
        if canal:
            partes.append(canal)
        partes.append(accion or f"{metodo} {ruta}")
        if campana:
            partes.append(f"campaña: {campana}")
        if registros not in (None, ""):
            partes.append(f"registros: {_miles(registros)}")
        if estado_http is not None:
            partes.append(f"HTTP {estado_http}")
        if resultado:
            partes.append(str(resultado))
        linea = " | ".join(str(p) for p in partes) + "\n"
        _escribir(_ruta("acciones", f"acciones_{ahora:%Y-%m-%d}.txt"), linea)
        _escribir(_ruta(Path("usuarios") / _nombre_usuario(usuario), f"{ahora:%Y-%m}.txt"), "ACCIÓN  " + linea)
    except Exception:
        pass


def inicio_accion(usuario, metodo, ruta):
    """Una acción empezó (antes de que el servidor la haga): si se corta a mitad de camino
    (la app se cierra, EstaQ no responde) en la consola queda que empezó y nunca terminó."""
    try:
        logger.info(f"▶️ [ACCIÓN] {usuario or 'sin_usuario'} empezó {metodo} {ruta}")
    except Exception:
        pass


def fin_accion(*, usuario, metodo, ruta, accion, estado_http, resultado, segundos=None):
    """Cómo terminó la acción, en la consola: ✅ si salió bien, ❌ con el motivo si no."""
    try:
        malo = (estado_http or 0) >= 400 or str(resultado or "").lower().startswith("error")
        duracion = f" en {segundos:.1f} s" if segundos is not None else ""
        linea = (f"{'❌' if malo else '✅'} [ACCIÓN] {usuario or 'sin_usuario'} · {accion or f'{metodo} {ruta}'} · "
                 f"HTTP {estado_http}{duracion}" + (f" · {resultado}" if resultado else ""))
        (logger.warning if malo else logger.info)(linea)
    except Exception:
        pass


def registrar_aviso_pantalla(*, usuario, pagina, mensaje, tipo):
    """Aviso que la pantalla le mostró a la persona (falta un dato, el servidor respondió con
    error...). Muchas veces la pantalla frena la acción sin llamar al servidor: sin esto no
    quedaba rastro de por qué "le di y no hizo nada"."""
    try:
        ahora = _ahora()
        texto = " ".join(str(mensaje or "").split())[:300]
        pag = str(pagina or "")[:120]
        linea = f"🖥️ [PANTALLA] {usuario or 'sin_usuario'} · {pag} · aviso {tipo}: {texto}"
        (logger.error if tipo in ("danger", "error") else logger.warning)(linea)
        fila = f"{ahora.strftime(FORMATO_FECHA)} | {usuario or 'sin_usuario'} | pantalla {pag} | aviso {tipo} | {texto}\n"
        _escribir(_ruta("acciones", f"acciones_{ahora:%Y-%m-%d}.txt"), fila)
        _escribir(_ruta(Path("usuarios") / _nombre_usuario(usuario), f"{ahora:%Y-%m}.txt"), "AVISO   " + fila)
    except Exception:
        pass


class Cronometro:
    """Mide la duración de un envío: c = Cronometro(); ...; c.segundos()."""

    def __init__(self):
        self._inicio = time.monotonic()

    def segundos(self):
        return time.monotonic() - self._inicio
