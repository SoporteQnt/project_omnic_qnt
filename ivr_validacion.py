"""
ivr_validacion.py — Validación de la base antes de cargarla a una campaña IVR (EstaQ).

Propia del IVR (no usa validar_consulta_wolkvox, que es del robot):
  - Lista negra de tutelas: telefono_bloqueado de wolkvox_filtros. Si la lista
    no se pudo cargar, quien llama debe cancelar el cargue (ErrorTutelas).
  - Teléfonos de menos de 10 dígitos (sin el 57) se descartan.
  - Duplicados dentro de la misma consulta (mismo teléfono): queda el primero.
  - Opcional: quienes ya se cargaron hoy al IVR (historial ivr_cargues), por
    Contacto__c o por teléfono, en todas las campañas de hoy o solo en una parte
    (alcance_duplicados: solo Predictivo, solo IVR o unas campañas).

La base llega de una consulta de BigQuery o de uno o varios Excel/CSV (leer_bases_archivos).

Sin Flask, BigQuery ni base local: todo llega como parámetro.
"""

import io
import re

from filtro_cartera import columna_contacto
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


# ─── Contra qué campañas se quitan los ya cargados hoy ─────────────────────
# "general" = cualquier campaña de hoy (como siempre). Los demás miran solo una parte:
# para pasar a un Predictivo los positivos de un audio (bcrodriguez 19/11/2026) esos
# clientes ya están hoy en el audio y con "general" se quitaban todos; con "predictivo"
# solo se quitan los que ya están hoy en un Predictivo.
ALCANCE_GENERAL = "general"
ALCANCE_CAMPANAS = "campanas"
ALCANCES_DUPLICADOS = {
    "general": "todas las campañas de hoy",
    "predictivo": "las campañas Predictivo de hoy",
    "ivr": "las campañas IVR de hoy (Audio, doble y triple vía)",
    ALCANCE_CAMPANAS: "unas campañas",
}
# Tipo de cada alcance en SalesForce.Campanas_Marcador (columna Tipo) y en el historial
# de la app (ivr_cargues.tipo_marcado).
TIPOS_MARCADOR_ALCANCE = {"predictivo": ["Predictivo"], "ivr": ["Audio", "Cola", "ColaOpcion"]}
MARCADOS_APP_ALCANCE = {"predictivo": ["predictivo"], "ivr": ["audio", "doble_via", "triple_via"]}


def alcance_duplicados(modo, campanas=""):
    """
    El alcance como se guarda: 'general', 'predictivo', 'ivr' o 'campanas:178669,178670'
    (IDs de EstaQ, sin repetir). modo también puede venir ya guardado ('campanas:...').
    Lanza ValueError si el modo no existe o si es 'campanas' sin ningún ID.
    """
    modo = str(modo or ALCANCE_GENERAL).strip().lower()
    if modo.startswith(ALCANCE_CAMPANAS + ":"):
        modo, campanas = modo.split(":", 1)
    if modo not in ALCANCES_DUPLICADOS:
        raise ValueError(f"No se reconoce contra qué campañas quitar los ya cargados: {modo}")
    if modo != ALCANCE_CAMPANAS:
        return modo
    ids = list(dict.fromkeys(re.findall(r"\d+", str(campanas or ""))))
    if not ids:
        raise ValueError("Escribe el ID de EstaQ de al menos una campaña para quitar los que ya están en ella hoy.")
    return f"{ALCANCE_CAMPANAS}:" + ",".join(ids)


def partes_alcance(alcance):
    """(modo, [IDs de campaña]) de un alcance guardado. Vacío o dañado = general (quita más, nunca menos)."""
    try:
        alcance = alcance_duplicados(alcance)
    except ValueError:
        return ALCANCE_GENERAL, []
    if alcance.startswith(ALCANCE_CAMPANAS + ":"):
        return ALCANCE_CAMPANAS, alcance.split(":", 1)[1].split(",")
    return alcance, []


def texto_alcance(alcance):
    """'las campañas Predictivo de hoy', 'la campaña 178669 (hoy)'..., para pantallas y el log."""
    modo, ids = partes_alcance(alcance)
    if modo != ALCANCE_CAMPANAS:
        return ALCANCES_DUPLICADOS[modo]
    return (f"la campaña {ids[0]}" if len(ids) == 1 else "las campañas " + ", ".join(ids)) + " (hoy)"


def cargue_en_alcance(alcance, tipo_marcado, campana_id):
    """Si un cargue de hoy del historial de la app cuenta para quitar duplicados con este alcance."""
    modo, ids = partes_alcance(alcance)
    if modo == ALCANCE_GENERAL:
        return True
    if modo == ALCANCE_CAMPANAS:
        return str(campana_id or "").strip() in ids
    return str(tipo_marcado or "").strip().lower() in MARCADOS_APP_ALCANCE[modo]


def filtro_marcador_alcance(alcance):
    """
    Condición extra para leer SalesForce.Campanas_Marcador con este alcance y sus
    parámetros: ("AND Tipo IN UNNEST(@tipos_alcance)", {"tipos_alcance": [...]}).
    General: ("", {}). Los parámetros son listas de texto (ArrayQueryParameter STRING).
    """
    modo, ids = partes_alcance(alcance)
    if modo == ALCANCE_GENERAL:
        return "", {}
    if modo == ALCANCE_CAMPANAS:
        return "AND TRIM(CAST(CodCampanna AS STRING)) IN UNNEST(@campanas_alcance)", {"campanas_alcance": ids}
    return "AND Tipo IN UNNEST(@tipos_alcance)", {"tipos_alcance": TIPOS_MARCADOR_ALCANCE[modo]}


COLUMNAS_OTROS_TELEFONOS = ("tel2", "tel3", "tel4", "telefono2", "telefono3", "telefono4")


def _sin_telefonos_malos(row, telefono_col, blacklist):
    """Los teléfonos 2 a 4 de la fila también se marcan: si alguno está en tutela o lista negra, o no tiene
    10 dígitos, se deja vacío (10/12/2026: los flujos ahora mandan el teléfono 2 y el 3 juntos)."""
    malos = [k for k in row if k != telefono_col and str(k).strip().lower().replace(" ", "").replace("_", "")
             in COLUMNAS_OTROS_TELEFONOS and row.get(k) not in (None, "")
             and (len(telefono_estaq(row.get(k))) < 10 or telefono_bloqueado(row.get(k), blacklist))]
    if not malos:
        return row
    limpia = dict(row)
    for k in malos:
        limpia[k] = None
    return limpia


def filtrar_registros_ivr(rows, blacklist, ya_cargados=None, excluir_ya_cargados=True, cartera=None,
                          acuerdos_mes=None):
    """
    rows: filas de la consulta (dicts).
    blacklist: set de teléfonos de tutelas (cargar_blacklist_tutelas).
    ya_cargados: {"contactos": set, "telefonos": set} de los cargues IVR de hoy.
    cartera: {Contacto__c: motivo} del filtro de cartera (filtro_cartera.cargar_excluidos): etapas
      judiciales cerradas de Mantenimiento/Jurídico, asesor de confirmación, mora -99 y recaudo del mes.
      Siempre se quitan, antes de mirar el teléfono. None = sin filtro (solo pruebas).
    acuerdos_mes: set de Contacto__c con acuerdo firmado este mes (filtro_cartera.acuerdos_mes), solo
      cuando se prende «Excluir con acuerdo este mes»; se quitan después del filtro de cartera.
    Devuelve un dict con los registros a cargar y los conteos.
    """
    if not rows:
        raise ValueError("La base no tiene registros.")
    telefono_col = detectar_columna_telefono(rows[0].keys())
    ya_cargados = ya_cargados or {}
    contactos_hoy = ya_cargados.get("contactos") or set()
    telefonos_hoy = ya_cargados.get("telefonos") or set()

    a_cargar = []
    invalidos = lista_negra = duplicados_consulta = ya_cargados_hoy = acuerdo_mes = 0
    vistos = set()
    cartera = cartera or {}
    acuerdos_mes = acuerdos_mes or set()
    por_motivo = {}
    col_contacto = columna_contacto(rows[0].keys())
    for row in rows:
        cliente = str(row.get(col_contacto) or "").strip() if col_contacto else ""
        motivo = cartera.get(cliente) if cartera and cliente else None
        if motivo:
            por_motivo[motivo] = por_motivo.get(motivo, 0) + 1
            continue
        if cliente and cliente in acuerdos_mes:
            acuerdo_mes += 1
            continue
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
        a_cargar.append(_sin_telefonos_malos(row, telefono_col, blacklist))

    return {
        "rows": rows,
        "telefono_col": telefono_col,
        "registros": a_cargar,
        "total_consulta": len(rows),
        "invalidos": invalidos,
        "lista_negra": lista_negra,
        "duplicados_consulta": duplicados_consulta,
        "ya_cargados_hoy": ya_cargados_hoy,
        "filtro_cartera": sum(por_motivo.values()),
        "filtro_cartera_motivos": por_motivo,
        "filtro_cartera_aplicado": bool(col_contacto),
        "acuerdo_mes": acuerdo_mes,
        "validos": len(rows) - invalidos - lista_negra - sum(por_motivo.values()) - acuerdo_mes,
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
