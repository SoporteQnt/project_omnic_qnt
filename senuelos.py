"""
Señuelos: personas del equipo que reciben cada envío (SMS por Infobip y Raptor,
llamada del Marcador en EstaQ y email) para verlo u oírlo como el cliente.

Una sola lista en config.json (no en git: son datos personales), de la que
toman todos los canales:

    "senuelos": [
      {"nombre": "Brayan", "telefono": "3001234567", "email": "brayan@qnt.com.co"},
      {"nombre": "Laura",  "telefono": "3109876543", "canales": ["sms", "estaq"]}
    ]

      {"nombre": "Andrea", "telefono": "3009990001", "contacto": "0036e...",
       "canales": ["estaq"], "operaciones": ["RECAUDO", "RBK", "DIGITAL"]}

- telefono → SMS y EstaQ; email → email. Quien no tenga uno, no recibe ese canal.
- canales (opcional): solo esos canales ("sms", "estaq", "email"). Sin la clave = todos.
- operaciones (opcional): solo las campañas de esas operaciones (aplica_operacion).
  SMS y email todavía no dicen la operación: ahí un señuelo con operaciones no va.
- contacto (opcional, EstaQ): su Contacto__c real va en Info 1 en vez de SENUELO,
  así sale como un cliente más (positivos, tipificación).
- Si "senuelos" no está o está vacía, cada canal usa su clave vieja
  (infobip.numeros_control / infobip.senuelos, estaq.senuelos, email.senuelos),
  para que las copias que ya las tienen sigan igual.

Módulo puro: sin Flask, BD ni red. config.json se lee en cada envío o cargue,
así que un cambio vale sin reiniciar la app.
"""
import json
from pathlib import Path

RUTA_CONFIG = Path(__file__).resolve().parent / "config.json"
CANALES = ("sms", "estaq", "email")


def leer_config(ruta=None) -> dict:
    """config.json completo; {} si no existe o no se puede leer."""
    try:
        with open(ruta or RUTA_CONFIG, encoding="utf-8") as fh:
            datos = json.load(fh)
        return datos if isinstance(datos, dict) else {}
    except (OSError, ValueError):
        return {}


def lista_general(config: dict = None) -> list:
    """Los señuelos de la clave general "senuelos" (config completo; None = leer config.json)."""
    if config is None:
        config = leer_config()
    lista = (config or {}).get("senuelos")
    return [s for s in lista if isinstance(s, dict)] if isinstance(lista, list) else []


# Códigos de operación que salen en los nombres de campaña (ivr_validacion.CODIGO_OPERACION).
# "REC" no: también es «recuperados» en los flujos (9-PERD-REC-MUDO).
ALIAS_NOMBRE = {"DIG": "DIGITAL"}


def _lista_mayus(valor) -> list:
    return [str(v).strip().upper() for v in valor if str(v).strip()] if isinstance(valor, list) else []


def operaciones_en_nombre(nombre: str) -> set:
    """Palabras del nombre de la campaña (RBK-PERD-PRED-1 → RBK, PERD, PRED, 1), con DIG = DIGITAL."""
    import re
    palabras = re.split(r"[^A-Z0-9ÑÁÉÍÓÚ]+", str(nombre or "").upper())
    return {ALIAS_NOMBRE.get(p, p) for p in palabras if p}


def aplica_operacion(senuelo: dict, operaciones=(), nombre: str = "") -> bool:
    """
    Un señuelo con "operaciones" (p. ej. ["RECAUDO", "RBK", "DIGITAL"]) solo va a
    las campañas de esas operaciones. Se mira la operación de los clientes de la
    base (informe_marcador.operacion: RBK incluye QNT_RBK_2); si la base no la
    trae, las palabras del nombre de la campaña (RBK2 y DIGITAL1 cuentan como RBK
    y DIGITAL). Sin operación ni nombre no va. Sin la clave = todas las campañas.
    """
    propias = _lista_mayus(senuelo.get("operaciones"))
    if not propias:
        return True
    de_base = {str(o).strip().upper() for o in operaciones or () if str(o).strip()}
    candidatas = de_base or operaciones_en_nombre(nombre)
    return any(c.startswith(p) for c in candidatas for p in propias)


def para_canal(canal: str, config: dict = None, operaciones=(), nombre: str = "") -> list:
    """
    Señuelos generales que reciben ese canal y esa campaña (dicts tal como están
    en config.json). Vacío y sin lista general: el canal usa su clave vieja.
    """
    salida = []
    for s in lista_general(config):
        canales = _lista_mayus(s.get("canales"))
        if canales and canal.upper() not in canales:
            continue
        if aplica_operacion(s, operaciones, nombre):
            salida.append(s)
    return salida


def hay_lista_general(config: dict = None) -> bool:
    """True si config.json trae "senuelos" con al menos uno: entonces manda sobre las claves viejas."""
    return bool(lista_general(config))
