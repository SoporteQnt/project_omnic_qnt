"""
ivr_validacion.py — Validación de la base antes de cargarla a una campaña IVR (EstaQ).

Propia del IVR (no usa validar_consulta_wolkvox, que es del robot):
  - Lista negra de tutelas: telefono_bloqueado de wolkvox_filtros. Si la lista
    no se pudo cargar, quien llama debe cancelar el cargue (ErrorTutelas).
  - Teléfonos de menos de 10 dígitos (sin el 57) se descartan.
  - Duplicados dentro de la misma consulta (mismo teléfono): queda el primero.
  - Opcional: quienes ya se cargaron hoy al IVR (historial ivr_cargues), por
    Contacto__c o por teléfono.

La base llega de una consulta de BigQuery o de un Excel/CSV (leer_base_archivo).

Sin Flask, BigQuery ni base local: todo llega como parámetro.
"""

import io

from services.estaq_service import COLUMNA_CONTACTO, telefono_estaq
from wolkvox_filtros import telefono_bloqueado

COLUMNAS_TELEFONO = ["tel1", "telefono", "celular", "movil", "phone", "telefono_a_marcar", "telefono_1",
                     "telefono 1"]


def detectar_columna_telefono(columnas):
    """Primera columna de teléfono conocida, sin importar mayúsculas (tel1, Telefono, Celular...)."""
    por_nombre = {c.lower(): c for c in columnas}
    for candidata in COLUMNAS_TELEFONO:
        if candidata in por_nombre:
            return por_nombre[candidata]
    raise ValueError(
        f"No se encontró columna de teléfono ({', '.join(COLUMNAS_TELEFONO)}). "
        f"Columnas de la base: {list(columnas)}"
    )


EXTENSIONES_BASE = (".xlsx", ".xls", ".csv")


def leer_base_archivo(nombre, contenido):
    """
    Lee la base de un Excel (.xlsx/.xls, primera hoja) o CSV (separador , o ;)
    y la devuelve como lista de dicts, como si viniera de la consulta.
    Todo se lee como texto (los teléfonos no quedan como 3001234567.0) y las
    celdas vacías quedan en None. La columna Contacto__c se reconoce sin
    importar mayúsculas.
    """
    import pandas as pd

    nombre_min = (nombre or "").lower()
    if not nombre_min.endswith(EXTENSIONES_BASE):
        raise ValueError(f"Formato no soportado: usa {', '.join(EXTENSIONES_BASE)}.")
    if not contenido:
        raise ValueError("El archivo está vacío.")
    if nombre_min.endswith(".csv"):
        df = None
        for encoding in ("utf-8-sig", "latin-1"):
            try:
                df = pd.read_csv(io.BytesIO(contenido), sep=None, engine="python", dtype=str, encoding=encoding)
                break
            except UnicodeDecodeError:
                continue
    else:
        df = pd.read_excel(io.BytesIO(contenido), dtype=str)
    if df is None or df.empty:
        raise ValueError("El archivo no tiene registros.")

    df.columns = [str(c).strip() for c in df.columns]
    df = df.rename(columns={c: COLUMNA_CONTACTO for c in df.columns if c.lower() == COLUMNA_CONTACTO.lower()})
    if df.columns.duplicated().any():
        raise ValueError(f"El archivo tiene columnas repetidas: {sorted(set(df.columns[df.columns.duplicated()]))}")
    df = df.dropna(how="all")
    if df.empty:
        raise ValueError("El archivo no tiene registros.")
    df = df.apply(lambda col: col.str.strip())
    return df.astype(object).where(df.notna() & (df != ""), None).to_dict("records")


def filtrar_registros_ivr(rows, blacklist, ya_cargados=None, excluir_ya_cargados=True):
    """
    rows: filas de la consulta (dicts).
    blacklist: set de teléfonos de tutelas (cargar_blacklist_tutelas).
    ya_cargados: {"contactos": set, "telefonos": set} de los cargues IVR de hoy.
    Devuelve un dict con los registros a cargar y los conteos.
    """
    if not rows:
        raise ValueError("La base no tiene registros.")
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
