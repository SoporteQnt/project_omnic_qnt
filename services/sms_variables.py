"""
Variables de la plantilla SMS: cómo se encuentra la columna de cada
{{variable}} en la base (consulta o Excel) aunque esté escrita distinto.

Una variable y una columna son la misma si coinciden sin mayúsculas, tildes,
espacios, guiones, puntos ni guiones bajos ({{nombre_cliente}} = «Nombre
Cliente» = «NOMBRE-CLIENTE»), o si una es otro nombre aceptado de la otra
(ALIAS: {{nombre}} = «Nombre Cliente», «Telefono» = Celular). Una columna que
se llama exactamente como la variable gana sobre un alias.

Puro (sin Flask, BigQuery ni pandas) para probarlo con valores sueltos.
"""

import difflib
import re
import unicodedata
from functools import lru_cache

# Variables de carga (issue #37), en el orden de la plataforma de SMS.
VARIABLES_CARGA = (
    "Celular", "Nombre Cliente", "Id Cliente", "Fecha de Pago", "Fecha de Pago 2",
    "Valor a pagar", "Valor a pagar 2", "Valor Oferta Esp", "Valor Oferta Esp 2",
    "Cuotas", "Porcentaje", "Porcentaje 2", "Segmento", "Link", "Link WhatsApp", "Id Campaña",
    "Id Mensaje", "Descripcion Campaña", "Objetivo", "Nombre Banco",
    "Nombre Campaña", "Canal Ley", "Ley Contacto",
)

# Otros nombres aceptados para cada variable (en el Excel y en la plantilla).
ALIAS = {
    "Celular": ("telefono", "telefono_1", "tel1", "movil", "phone", "cel", "numero_celular"),
    "Nombre Cliente": ("name", "nombre", "nombres", "nombre_completo"),
    "Id Cliente": ("contacto__c", "contaco__c", "customer_id", "id_contacto"),
    "Fecha de Pago": ("fecha_pago", "fecha_limite", "fecha_limite_pago"),
    "Fecha de Pago 2": ("fecha_pago_2",),
    "Valor a pagar": ("saldo_total_cliente", "saldo_total"),
    "Valor Oferta Esp": ("valor_oferta", "valor_oferta_especial"),
    "Valor Oferta Esp 2": ("valor_oferta_2", "valor_oferta_especial_2"),
    "Cuotas": ("numero_cuotas", "num_cuotas", "nro_cuotas"),
    "Segmento": ("operado_por__c",),
    "Nombre Banco": ("entidad_principal",),
    "Link WhatsApp": ("link_ws", "whatsapp", "link_de_whatsapp"),
}


@lru_cache(maxsize=8192)
def _clave_texto(texto: str) -> str:
    texto = unicodedata.normalize("NFKD", texto)
    texto = "".join(c for c in texto if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]", "", texto)


def clave(nombre) -> str:
    """Nombre comparable: 'Id_Campaña ' → 'idcampana'; 'Valor Oferta Esp. 2' → 'valorofertaesp2'."""
    return _clave_texto(str(nombre if nombre is not None else ""))


# clave de la variable o de uno de sus alias → nombre de la variable.
_VARIABLE_DE_CLAVE = {}
for _variable in VARIABLES_CARGA:
    for _nombre in (_variable,) + ALIAS.get(_variable, ()):
        _VARIABLE_DE_CLAVE.setdefault(clave(_nombre), _variable)


def variable_de_columna(nombre):
    """Variable de carga que nombra la columna ('telefono' → 'Celular'), o None."""
    return _VARIABLE_DE_CLAVE.get(clave(nombre))


def mapa_columnas(columnas) -> dict:
    """
    {clave: columna} para buscar variables en estas columnas. Primero cada
    columna con su propio nombre; después los alias de las variables de carga
    que no chocan con una columna real ({{nombre}} → «Nombre Cliente»).
    """
    columnas = [c for c in columnas]
    mapa = {}
    for col in columnas:
        mapa.setdefault(clave(col), col)
    # Columna de cada variable de carga: la que se llama como la variable, si no un alias.
    por_variable = {}
    for col in columnas:
        if variable_de_columna(col) and clave(col) == clave(variable_de_columna(col)):
            por_variable.setdefault(variable_de_columna(col), col)
    for col in columnas:
        if variable_de_columna(col):
            por_variable.setdefault(variable_de_columna(col), col)
    for k, variable in _VARIABLE_DE_CLAVE.items():
        if k not in mapa and variable in por_variable:
            mapa[k] = por_variable[variable]
    return mapa


def resolver_variables(columnas, variables) -> dict:
    """{variable de la plantilla: columna de la base} (solo las que se encontraron)."""
    mapa = mapa_columnas(columnas)
    return {v: mapa[clave(v)] for v in variables if clave(v) in mapa}


def columna_de_variable(columnas, variable):
    """Columna de la base para una variable, o None."""
    return resolver_variables(columnas, [variable]).get(variable)


def parecidas(columnas, variable, n: int = 2) -> list:
    """Columnas con nombre parecido a una variable que no se encontró (para sugerirlas)."""
    por_clave = {}
    for col in columnas:
        por_clave.setdefault(clave(col), col)
    cercanas = difflib.get_close_matches(clave(variable), list(por_clave), n=n, cutoff=0.6)
    return [por_clave[k] for k in cercanas]
