"""
ivr_validacion.py — Validación de la base antes de cargarla a una campaña IVR (EstaQ).

Propia del IVR (no usa validar_consulta_wolkvox, que es del robot):
  - Lista negra de tutelas: telefono_bloqueado de wolkvox_filtros. Si la lista
    no se pudo cargar, quien llama debe cancelar el cargue (ErrorTutelas).
  - Teléfonos de menos de 10 dígitos (sin el 57) se descartan.
  - Duplicados dentro de la misma consulta (mismo teléfono): queda el primero.
  - Opcional: quienes ya se cargaron hoy al IVR (historial ivr_cargues), por
    Contacto__c o por teléfono.

Sin Flask, BigQuery ni base local: todo llega como parámetro.
"""

from services.estaq_service import COLUMNA_CONTACTO, telefono_estaq
from wolkvox_filtros import telefono_bloqueado

COLUMNAS_TELEFONO = ["tel1", "telefono", "celular", "movil", "phone", "telefono_a_marcar", "telefono_1"]


def detectar_columna_telefono(columnas):
    """Primera columna de teléfono conocida, sin importar mayúsculas (tel1, Telefono, Celular...)."""
    por_nombre = {c.lower(): c for c in columnas}
    for candidata in COLUMNAS_TELEFONO:
        if candidata in por_nombre:
            return por_nombre[candidata]
    raise ValueError(
        f"No se encontró columna de teléfono ({', '.join(COLUMNAS_TELEFONO)}). "
        f"Columnas de la consulta: {list(columnas)}"
    )


def filtrar_registros_ivr(rows, blacklist, ya_cargados=None, excluir_ya_cargados=True):
    """
    rows: filas de la consulta (dicts).
    blacklist: set de teléfonos de tutelas (cargar_blacklist_tutelas).
    ya_cargados: {"contactos": set, "telefonos": set} de los cargues IVR de hoy.
    Devuelve un dict con los registros a cargar y los conteos.
    """
    if not rows:
        raise ValueError("La consulta no retornó registros.")
    telefono_col = detectar_columna_telefono(rows[0].keys())
    ya_cargados = ya_cargados or {}
    contactos_hoy = ya_cargados.get("contactos") or set()
    telefonos_hoy = ya_cargados.get("telefonos") or set()

    a_cargar = []
    invalidos = lista_negra = duplicados_consulta = ya_cargados_hoy = 0
    vistos = set()
    for row in rows:
        telefono = telefono_estaq(row.get(telefono_col))
        if len(telefono) < 10:
            invalidos += 1
            continue
        if telefono_bloqueado(row.get(telefono_col), blacklist):
            lista_negra += 1
            continue
        if telefono in vistos:
            duplicados_consulta += 1
            continue
        vistos.add(telefono)
        contacto = str(row.get(COLUMNA_CONTACTO) or "").strip()
        if excluir_ya_cargados and ((contacto and contacto in contactos_hoy) or telefono in telefonos_hoy):
            ya_cargados_hoy += 1
            continue
        a_cargar.append(row)

    return {
        "rows": rows,
        "telefono_col": telefono_col,
        "registros": a_cargar,
        "total_consulta": len(rows),
        "invalidos": invalidos,
        "lista_negra": lista_negra,
        "duplicados_consulta": duplicados_consulta,
        "ya_cargados_hoy": ya_cargados_hoy,
        "validos": len(rows) - invalidos - lista_negra,
        "a_enviar": len(a_cargar),
    }
