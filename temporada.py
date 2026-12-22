"""Tema de temporada de Omnic (por ahora solo Halloween).

Regla pura, sin Flask: se prueba con fechas y valores sueltos.
config.json `tema_temporada`:
  - "auto" (o sin la clave): Halloween del 24/10 al 01/11.
  - "halloween": siempre encendido.
  - "ninguno": siempre apagado.
Solo cambia los logos (menú, favicon y login); nunca datos ni colores de gráficas.
"""
from datetime import date

HALLOWEEN_DESDE = (10, 24)   # (mes, día), incluido
HALLOWEEN_HASTA = (11, 1)    # incluido


def tema_activo(hoy: date, ajuste=None) -> str:
    """Devuelve 'halloween' o '' según la fecha y el ajuste de config.json."""
    ajuste = (ajuste or "auto").strip().lower()
    if ajuste == "halloween":
        return "halloween"
    if ajuste != "auto":
        return ""
    if HALLOWEEN_DESDE <= (hoy.month, hoy.day) <= HALLOWEEN_HASTA:
        return "halloween"
    return ""
