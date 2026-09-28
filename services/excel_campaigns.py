"""
Servicio para procesar Excel y preparar los registros para Wolkvox.

NO hace validaciones (lista negra, duplicados, etc.).
Solo:
  1. Lee el Excel.
  2. Extrae Contacto__c.
  3. Completa lo que falte desde Campanas_intradia, con la misma regla
     que las consultas (wolkvox_filtros.completar_consulta_wolkvox):
     teléfono, saldo capital o valor oferta del Excel si los trae; si no,
     teléfono, nombre, correo y saldo del intradía y valor oferta vacío.
  4. Devuelve los registros en el formato que espera validar_consulta_wolkvox.

Las validaciones las hace el flujo existente con rows_override.
"""

import logging
import pandas as pd

from wolkvox_filtros import (
    CAMPOS_CONSULTA_WOLKVOX, _columna_de_consulta, completar_consulta_wolkvox,
)

logger = logging.getLogger(__name__)

COLUMNA_EXCEL = "Contacto__c"


# ══════════════════════════════════════════════════════════════════════
# HELPERS
# ══════════════════════════════════════════════════════════════════════

def _aplicar_prefijo(telefono, prefijo: str) -> str:
    """Teléfono con el prefijo elegido (misma regla que Terminator y Programar)."""
    from wolkvox_filtros import aplicar_prefijo_marcacion

    if pd.isna(telefono):
        return ""
    return aplicar_prefijo_marcacion(telefono, prefijo)


# ══════════════════════════════════════════════════════════════════════
# LECTURA DEL EXCEL
# ══════════════════════════════════════════════════════════════════════

def leer_excel(file) -> pd.DataFrame:
    """
    Lee el Excel y valida que tenga la columna Contacto__c (se aceptan los
    mismos nombres que en las consultas, sin importar mayúsculas).
    """
    logger.info("[EXCEL-1] Leyendo archivo...")

    try:
        df = pd.read_excel(file)
    except Exception as exc:
        logger.error(f"[EXCEL-1] Error leyendo Excel: {exc}")
        raise ValueError(f"No se pudo leer el Excel: {exc}")

    logger.info(f"[EXCEL-1] Leído: {len(df)} filas")
    logger.info(f"[EXCEL-2] Columnas: {list(df.columns)}")

    aceptados_id = CAMPOS_CONSULTA_WOLKVOX[COLUMNA_EXCEL][0]
    columna_id = _columna_de_consulta(df.columns, aceptados_id)
    if columna_id is None:
        raise ValueError(
            f"El Excel debe tener una columna '{COLUMNA_EXCEL}'. "
            f"Columnas encontradas: {list(df.columns)}"
        )
    if columna_id != COLUMNA_EXCEL:
        df = df.rename(columns={columna_id: COLUMNA_EXCEL})

    df[COLUMNA_EXCEL] = df[COLUMNA_EXCEL].astype(str).str.strip()
    filas_antes = len(df)
    df = df[df[COLUMNA_EXCEL].notna() & ~df[COLUMNA_EXCEL].isin(["", "nan", "None"])]

    logger.info(
        f"[EXCEL-2] Filas con Contacto__c válido: {len(df)} "
        f"(descartadas: {filas_antes - len(df)})"
    )

    # Un registro por contacto (el primero del Excel), como antes.
    df = df.drop_duplicates(subset=[COLUMNA_EXCEL], keep="first")
    logger.info(f"[EXCEL-3] Contactos únicos: {len(df)}")

    return df


# ══════════════════════════════════════════════════════════════════════
# ORQUESTADOR
# ══════════════════════════════════════════════════════════════════════

def excel_a_registros(file, prefijo: str, bq_client) -> list[dict]:
    """
    Lee el Excel, completa lo que falte desde Campanas_intradia y devuelve
    la lista de registros en el formato que espera
    `validar_consulta_wolkvox(rows_override=...)`.

    NO hace validaciones. Solo prepara los datos.
    """
    logger.info("═" * 60)
    logger.info(f"[EXCEL-0] Procesando Excel (prefijo={prefijo})")
    logger.info("═" * 60)

    # 1. Leer Excel
    df_excel = leer_excel(file)

    if df_excel.empty:
        raise ValueError("El Excel no tiene contactos válidos en 'Contacto__c'.")

    # 2. Completar con la misma regla que las consultas
    try:
        filas, resumen = completar_consulta_wolkvox(df_excel.to_dict("records"), bq_client)
    except Exception as exc:
        logger.error(f"[EXCEL-4] Error BQ: {exc}")
        raise ValueError(f"Error consultando BigQuery: {exc}")

    logger.info(
        f"[EXCEL-4] Columnas del Excel={resumen.get('columnas_consulta', {})} | "
        f"completados desde intradía={resumen.get('completados', {})} | "
        f"no encontrados en intradía={resumen.get('no_encontrados_intradia', 0)}"
    )

    if not any(str(f.get("tel1", "")).strip() for f in filas):
        raise ValueError(
            f"Ninguno de los {len(filas)} contactos del Excel tiene teléfono "
            f"(ni en el Excel ni en Campanas_intradia)."
        )

    # 3. Armar registros en el formato que espera el validador
    registros = []
    for row in filas:
        nombre = str(row.get("Name", "")).strip() or "Sin Nombre"
        correo = str(row.get("MailPreferente", "")).strip()
        registros.append({
            **row,
            # Campos para el validador (prefijo elegido en pantalla)
            "tel1": _aplicar_prefijo(row.get("tel1"), prefijo),
            "customer_id": row["Contacto__c"],
            "customer_name": nombre,
            # Campos para Cargue_Wolkvox
            "Name": nombre,
            "Contaco__c": row["Contacto__c"],
            "MailPreferente": correo,
            "email": correo,
            "Telefono_2": _aplicar_prefijo(row.get("Telefono_2"), prefijo),
            "Telefono_3": _aplicar_prefijo(row.get("Telefono_3"), prefijo),
            # Referencia al prefijo aplicado
            "prefijo": prefijo,
        })

    logger.info(f"[EXCEL-6] {len(registros)} registros listos para validar")
    logger.info("═" * 60)

    return registros
