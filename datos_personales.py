"""
Enmascarado de datos personales antes de escribirlos en los registros (logs).

Los logs (execution_log.txt y demás) quedan en texto plano en disco; no deben
llevar nombres, teléfonos, identificaciones, correos ni montos de clientes.
Sin dependencias de Flask/DB/red.
"""

from __future__ import annotations

import re

# Campos del registro Wolkvox que no son datos personales y se muestran tal cual.
CAMPOS_VISIBLES = {
    "age", "gender", "country", "state", "city", "zone",
    "recall_date", "campaign_id", "type_campaign", "campaign_status",
}


def enmascarar_telefono(valor) -> str:
    """'3001234567' → '300****567'. Deja visibles 3 dígitos al inicio y 3 al final."""
    digitos = re.sub(r"\D", "", str(valor or ""))
    if not digitos:
        return ""
    if len(digitos) <= 6:
        return "*" * len(digitos)
    return f"{digitos[:3]}{'*' * (len(digitos) - 6)}{digitos[-3:]}"


def enmascarar_nombre(valor) -> str:
    """'Juan Pérez' → 'J. P.'"""
    partes = str(valor or "").split()
    return " ".join(f"{p[0]}." for p in partes)


def enmascarar_email(valor) -> str:
    """'juan.perez@dominio.com' → 'j***@dominio.com'"""
    texto = str(valor or "").strip()
    if not texto:
        return ""
    usuario, arroba, dominio = texto.partition("@")
    return f"{usuario[:1]}***{arroba}{dominio}"


def _es_campo_telefono(clave: str) -> bool:
    return clave.startswith("tel") or "phone" in clave or "telephone" in clave or "telefono" in clave


def enmascarar_registro(registro: dict) -> dict:
    """
    Copia del registro apta para el log: teléfonos parciales, nombres en
    iniciales, correos parciales y cualquier otro valor no vacío como '***'
    (identificaciones, montos, direcciones, opt1..opt12).
    """
    salida = {}
    for clave, valor in (registro or {}).items():
        c = str(clave).lower()
        if valor in (None, ""):
            salida[clave] = valor
        elif c in CAMPOS_VISIBLES:
            salida[clave] = valor
        elif _es_campo_telefono(c):
            salida[clave] = enmascarar_telefono(valor)
        elif "email" in c or "correo" in c:
            salida[clave] = enmascarar_email(valor)
        elif "name" in c or "nombre" in c or "apellido" in c:
            salida[clave] = enmascarar_nombre(valor)
        else:
            salida[clave] = "***"
    return salida
