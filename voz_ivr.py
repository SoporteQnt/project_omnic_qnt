"""
voz_ivr.py — Audios del Marcador (EstaQ) generados con voz a partir de un texto.

En vez de subir un .wav, el audio de la campaña se escribe: texto con
{{variables}} de la base + voz + velocidad. EstaQ reproduce UN audio por
campaña, así que:
  - Sin variables: un audio y una campaña, como siempre.
  - Con variables: la base se parte por el mensaje que le queda a cada cliente
    (agrupar) y cada grupo va en su propia campaña con su audio. Sirve para
    variables de pocos valores (descuento, fecha límite, banco); un mensaje por
    cliente (nombre, monto exacto) daría una campaña por cliente: eso lo hace el
    Robot de Wolkvox (saludos con {OFERTA}/{SALDO}).

Voz de PRUEBA: edge-tts (voces neuronales del lector de Microsoft Edge), gratis
y sin clave, pero no es un servicio oficial y el texto viaja a sus servidores.
Para producción se cambia generar_wav por Google Text-to-Speech o Azure Speech.
El audio sale en formato de telefonía: WAV PCM 16 bits, mono, 8.000 Hz.

Todo es puro salvo generar_wav (red). Las variables se buscan en las columnas
como en SMS y email (services/variables.buscar_columna: sin mayúsculas, tildes,
espacios ni guiones bajos).
"""

import asyncio
import io
import re
import sys
import wave
from collections import OrderedDict

from services.variables import buscar_columna

# Voces de prueba (edge-tts): nombre corto -> etiqueta para la pantalla.
VOCES = {
    "es-CO-SalomeNeural": "Salomé · mujer · Colombia",
    "es-CO-GonzaloNeural": "Gonzalo · hombre · Colombia",
    "es-MX-DaliaNeural": "Dalia · mujer · México",
    "es-MX-JorgeNeural": "Jorge · hombre · México",
    "es-US-PalomaNeural": "Paloma · mujer · EE. UU.",
    "es-US-AlonsoNeural": "Alonso · hombre · EE. UU.",
}
VOZ_POR_DEFECTO = "es-CO-SalomeNeural"
VELOCIDADES = {"lento": "-10%", "normal": "-5%", "rapido": "+5%"}
MAX_CARACTERES = 1000
MAX_GRUPOS = 30          # campañas que puede crear un cargue con variables
FRECUENCIA_TELEFONIA = 8000
_CACHE_MAX = 64
_cache = OrderedDict()   # (texto, voz, velocidad) -> bytes del WAV


class ErrorVoz(ValueError):
    """Texto, voz o variables que no sirven para generar el audio (mensaje para la pantalla)."""


_VARIABLE = re.compile(r"{{\s*([^{}]+?)\s*}}")


def variables(texto: str) -> list:
    """Variables {{...}} del texto, sin repetir, en orden de aparición."""
    vistas = []
    for nombre in _VARIABLE.findall(texto or ""):
        if nombre not in vistas:
            vistas.append(nombre)
    return vistas


def faltantes(texto: str, columnas) -> list:
    """Variables del texto que no tienen columna en la base."""
    columnas = list(columnas or [])
    return [v for v in variables(texto) if buscar_columna(v, columnas) is None]


def _valor(valor) -> str:
    """Texto que se lee: sin '.0' de un número leído como float y sin 'None'/'nan'."""
    if valor is None:
        return ""
    texto = str(valor).strip()
    if texto.lower() in ("none", "nan", "null"):
        return ""
    return re.sub(r"^(-?\d+)\.0+$", r"\1", texto)


def llenar(texto: str, fila: dict) -> str:
    """El texto con los datos de la fila (una variable sin columna queda vacía)."""
    columnas = list(fila.keys())

    def reemplazo(m):
        columna = buscar_columna(m.group(1), columnas)
        return _valor(fila.get(columna)) if columna else ""

    return re.sub(r"\s{2,}", " ", _VARIABLE.sub(reemplazo, texto or "")).strip()


def leer_config(datos: dict) -> dict:
    """
    {"texto", "voz", "velocidad"} validado de lo que manda la pantalla.
    Lanza ErrorVoz si el texto está vacío, es muy largo o la voz no existe.
    """
    datos = datos or {}
    texto = re.sub(r"\s+", " ", str(datos.get("texto") or "")).strip()
    voz = str(datos.get("voz") or VOZ_POR_DEFECTO)
    velocidad = str(datos.get("velocidad") or "normal")
    if not texto:
        raise ErrorVoz("Escribe el texto del audio.")
    if len(texto) > MAX_CARACTERES:
        raise ErrorVoz(f"El texto del audio tiene {len(texto)} caracteres: máximo {MAX_CARACTERES}.")
    if voz not in VOCES:
        raise ErrorVoz(f"Voz no válida: {voz}.")
    if velocidad not in VELOCIDADES:
        raise ErrorVoz(f"Velocidad no válida: {velocidad}.")
    return {"texto": texto, "voz": voz, "velocidad": velocidad}


def agrupar(registros: list, configs: dict) -> list:
    """
    Parte la base por el mensaje que le queda a cada cliente.
    configs: {campo de audio: config de leer_config}. Devuelve
    [{"textos": {campo: texto}, "registros": [...], "etiqueta": "30 · 31 OCT"}]
    del grupo más grande al más pequeño. Lanza ErrorVoz si a una variable le
    falta la columna o si salen más de MAX_GRUPOS mensajes distintos.
    """
    if not registros:
        return []
    columnas = list(registros[0].keys())
    for campo, config in configs.items():
        sin_columna = faltantes(config["texto"], columnas)
        if sin_columna:
            raise ErrorVoz(f"Estas variables del audio no están en la base: {', '.join(sin_columna)}.")
    grupos = OrderedDict()
    for fila in registros:
        textos = {campo: llenar(config["texto"], fila) for campo, config in configs.items()}
        valores = tuple(_valor(fila.get(buscar_columna(v, columnas)))
                        for config in configs.values() for v in variables(config["texto"]))
        clave = tuple(sorted(textos.items()))
        if clave not in grupos:
            grupos[clave] = {"textos": textos, "valores": valores, "registros": []}
        grupos[clave]["registros"].append(fila)
    if len(grupos) > MAX_GRUPOS:
        nombres = sorted({v for c in configs.values() for v in variables(c["texto"])})
        raise ErrorVoz(
            f"Con esas variables ({', '.join(nombres)}) salen {len(grupos)} mensajes distintos: serían "
            f"{len(grupos)} campañas (máximo {MAX_GRUPOS}). Use variables de pocos valores (descuento, fecha "
            "límite, banco); para un mensaje por cliente use el Robot.")
    salida = sorted(grupos.values(), key=lambda g: -len(g["registros"]))
    for g in salida:
        g["etiqueta"] = " · ".join(v for v in g.pop("valores") if v) or "SIN DATO"
    return salida


def nombre_grupo(base: str, etiqueta: str, largo_max: int = 36) -> str:
    """
    Nombre de la campaña de un grupo: el nombre que escribió el usuario más los
    valores de sus variables, recortado para que con " - DD MES" quepa en los 45
    caracteres de EstaQ (si dos quedan iguales, EstaQ agrega " 2", " 3").
    """
    base = re.sub(r"\s+", " ", str(base or "")).strip()
    etiqueta = re.sub(r"[^\w\s.%$-]", " ", str(etiqueta or ""))
    etiqueta = re.sub(r"\s+", " ", etiqueta).strip()
    if not etiqueta:
        return base[:largo_max]
    espacio = largo_max - len(base) - 1
    if espacio < 4:  # el nombre ya llena casi todo: se recorta el nombre
        base = base[:max(0, largo_max - 1 - min(len(etiqueta), 12))].rstrip()
        espacio = largo_max - len(base) - 1
    return f"{base} {etiqueta[:espacio].rstrip()}".strip()


def nombre_archivo(campo: str) -> str:
    return f"{campo}_voz.wav"


def generar_wav(texto: str, voz: str = VOZ_POR_DEFECTO, velocidad: str = "normal") -> bytes:
    """
    WAV de telefonía (PCM 16 bits, mono, 8.000 Hz) del texto con esa voz (edge-tts,
    de prueba). Guarda los últimos audios en memoria: escuchar y cargar no lo
    generan dos veces. Lanza ErrorVoz si faltan las librerías o falla la voz.
    """
    clave = (texto, voz, velocidad)
    if clave in _cache:
        _cache.move_to_end(clave)
        return _cache[clave]
    try:
        import edge_tts
        import miniaudio
    except ImportError as exc:
        # Dice qué módulo falló y en qué Python: el aviso genérico escondía la causa (jtortiz 18/12/2026).
        falta = getattr(exc, "name", None) or str(exc)
        raise ErrorVoz(f"Falta instalar las librerías de voz (no carga «{falta}» en {sys.executable}): "
                       f"\"{sys.executable}\" -m pip install edge-tts miniaudio") from exc

    async def mp3():
        partes = []
        async for trozo in edge_tts.Communicate(texto, voz, rate=VELOCIDADES.get(velocidad, "-5%")).stream():
            if trozo["type"] == "audio":
                partes.append(trozo["data"])
        return b"".join(partes)

    try:
        datos = asyncio.run(mp3())
    except Exception as exc:
        raise ErrorVoz(f"No se pudo generar la voz ({type(exc).__name__}: {exc}). Revise la conexión a internet.") from exc
    if not datos:
        raise ErrorVoz("El servicio de voz no devolvió audio.")
    audio = miniaudio.decode(datos, output_format=miniaudio.SampleFormat.SIGNED16, nchannels=1,
                             sample_rate=FRECUENCIA_TELEFONIA)
    salida = io.BytesIO()
    with wave.open(salida, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(FRECUENCIA_TELEFONIA)
        w.writeframes(audio.samples.tobytes())
    wav = salida.getvalue()
    _cache[clave] = wav
    if len(_cache) > _CACHE_MAX:
        _cache.popitem(last=False)
    return wav
