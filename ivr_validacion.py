"""
ivr_validacion.py — Validación de la base antes de cargarla a una campaña IVR (EstaQ).

Propia del IVR (no usa validar_consulta_wolkvox, que es del robot):
  - Lista negra de tutelas: telefono_bloqueado de wolkvox_filtros. Si la lista
    no se pudo cargar, quien llama debe cancelar el cargue (ErrorTutelas).
  - Teléfonos de menos de 10 dígitos (sin el 57) se descartan.
  - Duplicados dentro de la misma consulta (mismo teléfono): queda el primero.
  - Opcional: quienes ya se cargaron hoy al IVR (historial ivr_cargues), por
    Contacto__c o por teléfono.

La base llega de una consulta de BigQuery o de uno o varios Excel/CSV (leer_bases_archivos).

Sin Flask, BigQuery ni base local: todo llega como parámetro.
"""

import io

from services.estaq_service import COLUMNA_CONTACTO, telefono_estaq
from wolkvox_filtros import telefono_bloqueado

COLUMNAS_TELEFONO = ["tel1", "telefono", "teléfono", "celular", "móvil", "movil", "phone", "telefono_a_marcar",
                     "telefono_1", "telefono 1", "teléfono 1"]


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


def leer_bases_archivos(archivos, operaciones=None):
    """
    Junta varios Excel/CSV [(nombre, contenido), ...] en una sola base, en el orden en que
    llegan. Si cada archivo llama distinto la columna de teléfono (tel1, Telefono...), todas
    quedan con el nombre del primero; las columnas que un archivo no trae quedan en None.
    Los teléfonos repetidos entre archivos los quita después filtrar_registros_ivr.
    operaciones: la operación de cada archivo (misma posición), para "Varias campañas por
    operación" con Excel: cada registro la lleva en COLUMNA_OPERACION_ARCHIVO.
    """
    filas, columnas, tel_comun = [], [], None
    for i, (nombre, contenido) in enumerate(archivos):
        try:
            propias = leer_base_archivo(nombre, contenido)
            tel = detectar_columna_telefono(propias[0].keys())
        except ValueError as e:
            raise ValueError(f"{nombre}: {e}") if len(archivos) > 1 else e
        tel_comun = tel_comun or tel
        for f in propias:
            if tel != tel_comun:
                f[tel_comun] = f.pop(tel)
            if operaciones is not None:
                f[COLUMNA_OPERACION_ARCHIVO] = str(operaciones[i] if i < len(operaciones) else "").strip().upper()
            filas.append(f)
        columnas += [c for c in (filas[-1].keys() if filas else []) if c not in columnas]
    return [{c: f.get(c) for c in columnas} for f in filas]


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


# ─── Cargue por operación ────────────────────────────────────────────────
# Una sola consulta con clientes de varias operaciones se parte en una campaña
# por operación, cada una con su skill. La operación sale de Operado_Por__c con
# la misma regla del informe del marcador (informe_marcador.operacion, llega
# como parámetro). Satélites y Otros se parten por operador: cada externo
# (QNT_COBRO, VICBRA, HELLO_BPO...) tiene su propia skill.
COLUMNA_OPERADOR = "Operado_Por__c"
# Con Excel, cada archivo es de una operación (la elige quien carga): va en esta columna
# interna, que no se muestra ni se sube a EstaQ.
COLUMNA_OPERACION_ARCHIVO = "__operacion_archivo"
CODIGO_OPERACION = {"DIGITAL": "DIG", "RBK": "RBK", "RECAUDO": "REC", "JURIDICO": "JUD", "MANTENIMIENTO": "MAN"}
POR_OPERADOR = {"SATELITES", "OTROS"}
ORDEN_OPERACION = ["DIGITAL", "RBK", "JURIDICO", "RECAUDO", "MANTENIMIENTO", "SATELITES", "OTROS"]
MARCA_OPERACION = "{OP}"


def columna_operador(columnas):
    """La columna Operado_Por__c, sin importar mayúsculas; None si no viene."""
    return next((c for c in columnas if str(c).lower() == COLUMNA_OPERADOR.lower()), None)


def separar_por_operacion(registros, operacion_de):
    """
    Grupos de registros para cargar una campaña por operación:
    [{"clave", "etiqueta", "operacion", "registros": [...]}] en el orden de
    ORDEN_OPERACION (y por operador dentro de Satélites/Otros).
      clave: lo que identifica el grupo (la operación, o el operador en Satélites/Otros).
      etiqueta: lo que va en el nombre de la campaña (DIG, RBK, QNT_COBRO...).
    Lanza ValueError si los registros no traen Operado_Por__c.
    """
    if not registros:
        return []
    if COLUMNA_OPERACION_ARCHIVO in registros[0]:   # Excel: la operación que se eligió para cada archivo
        grupos = {}
        for row in registros:
            op = row.get(COLUMNA_OPERACION_ARCHIVO) or ""
            if not op:
                raise ValueError("Elige la operación de cada archivo.")
            grupo = grupos.setdefault(op, {"clave": op, "etiqueta": CODIGO_OPERACION.get(op, op), "operacion": op,
                                          "registros": []})
            grupo["registros"].append(row)
        orden = {o: i for i, o in enumerate(ORDEN_OPERACION)}
        return sorted(grupos.values(), key=lambda g: (orden.get(g["operacion"], len(orden)), g["clave"]))
    col = columna_operador(registros[0].keys())
    if not col:
        raise ValueError(f"Para separar por operación la base debe traer la columna {COLUMNA_OPERADOR}.")
    grupos = {}
    for row in registros:
        operador = str(row.get(col) or "").strip().upper()
        operacion = operacion_de(operador)
        if operacion in POR_OPERADOR:
            clave = etiqueta = operador or "SIN OPERADOR"
        else:
            clave, etiqueta = operacion, CODIGO_OPERACION.get(operacion, operacion)
        grupo = grupos.setdefault(clave, {"clave": clave, "etiqueta": etiqueta, "operacion": operacion, "registros": []})
        grupo["registros"].append(row)
    orden = {o: i for i, o in enumerate(ORDEN_OPERACION)}
    return sorted(grupos.values(), key=lambda g: (orden.get(g["operacion"], len(orden)), g["clave"]))


def nombre_por_operacion(nombre, etiqueta, prefijos=()):
    """
    Nombre de la campaña de un grupo. Si el nombre trae {OP}, ahí va la
    etiqueta; si no, va después del prefijo del tipo (PREDICTIVO, IVR DOBLE
    VIA...) o al comienzo: "PREDICTIVO ANA V-C-L" + JUD -> "PREDICTIVO JUD ANA V-C-L".
    """
    base = " ".join(str(nombre or "").split())
    if MARCA_OPERACION in base.upper():
        i = base.upper().index(MARCA_OPERACION)
        return " ".join((base[:i] + etiqueta + base[i + len(MARCA_OPERACION):]).split())
    for prefijo in sorted(prefijos, key=len, reverse=True):
        if base.upper() == prefijo.upper() or base.upper().startswith(prefijo.upper() + " "):
            return " ".join(f"{base[:len(prefijo)]} {etiqueta} {base[len(prefijo):]}".split())
    return " ".join(f"{etiqueta} {base}".split())
