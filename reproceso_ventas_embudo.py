#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
reproceso_ventas_embudo.py — recalcula SOLO las ventas de Embudos_Robot_Advanced

Para días viejos (issue #34). A diferencia de un reproceso completo
(bigquery_processor.py), no toca el operador ni las demás columnas: el
reproceso completo toma Operado_Por__c de Campanas_intradia tal como está hoy,
no como estaba ese día.

Por cada día:
  1. Lee los CDR guardados en disco (no consulta Wolkvox).
  2. Marca las ventas con bigquery_processor.marcar_ventas (mismo cálculo que
     el procesador: hora exacta de la venta vs hora exacta de la llamada).
  3. Actualiza en BigQuery Venta_Humano_Identificado y Valor_Acuerdo con un
     MERGE por Fecha_dia + CONN_ID. Las filas de la tabla que no están en el
     CDR del disco (p. ej. de servidores cuyo CDR no se guardó) no se tocan
     (se informan).

Uso:
    python reproceso_ventas_embudo.py 2026-04-01 2026-08-31
    python reproceso_ventas_embudo.py 2026-06-16            (un solo día)
"""

import logging
import os
import sys
from datetime import date, timedelta

import pandas as pd
from google.cloud import bigquery

import bigquery_processor as bp
from modo_prueba import es_copia_prueba

logger = logging.getLogger(__name__)

TABLA_TEMPORAL = f"{bp.PROJECT_ID}.Operacion_Analitica.tmp_reproceso_ventas_embudo"


def calcular_ventas_dia(fecha: str, client) -> pd.DataFrame:
    """Una fila por CONN_ID + servidor con Venta_Humano_Identificado y Valor_Acuerdo.

    El mismo CONN_ID puede existir en dos servidores (son llamadas distintas):
    por eso la llave incluye el servidor.
    """
    # Si Google Drive (G:) se desconecta, leer_cdr_excel diría "no existe la
    # carpeta" y el día pasaría como sin CDR: mejor fallar y poder repetirlo.
    if not os.path.isdir(bp.BASE_DIR_DRIVE):
        raise RuntimeError(f"No se puede leer la carpeta de CDR (¿Drive desconectado?): {bp.BASE_DIR_DRIVE}")

    df_cdr = bp.leer_cdr_excel(fecha)
    if df_cdr.empty:
        return pd.DataFrame()

    # Mismas normalizaciones que procesar_datos / convertir_tipos_bq, para que
    # Contacto__c y CONN_ID coincidan con lo que ya está en la tabla.
    df = pd.DataFrame({
        "Contacto__c": df_cdr["Contacto__c"].astype(str).str.strip(),
        "DATE": pd.to_datetime(df_cdr["DATE"], errors="coerce"),
        "CONN_ID": df_cdr["CONN_ID"].astype(str).str.lstrip("'")
                   .replace({"nan": None, "None": None, "": None}),
        "Fecha_dia": fecha,
        "servidor": df_cdr["servidor"].astype(str),
    })

    df_venta = bp._run_query(client, bp.sql_ventas(fecha))
    if not df_venta.empty:
        df_venta["Contacto__c"] = df_venta["Contacto__c"].astype(str).str.strip()
        df_venta["Fecha_dia"] = df_venta["Fecha_dia"].astype(str).str[:10]

    df = bp.marcar_ventas(df, df_venta)
    df = df[df["CONN_ID"].notna()]

    return (
        df.groupby(["CONN_ID", "servidor"], as_index=False)
        .agg(Venta_Humano_Identificado=("Venta_Humano_Identificado", "max"),
             Valor_Acuerdo=("Valor_Acuerdo", "max"))
    )


def actualizar_ventas_dia(fecha: str, client) -> dict:
    ventas = calcular_ventas_dia(fecha, client)
    if ventas.empty:
        return {"fecha": fecha, "estado": "sin_cdr"}

    job_config = bigquery.LoadJobConfig(
        write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
        schema=[
            bigquery.SchemaField("CONN_ID", "STRING"),
            bigquery.SchemaField("servidor", "STRING"),
            bigquery.SchemaField("Venta_Humano_Identificado", "INTEGER"),
            bigquery.SchemaField("Valor_Acuerdo", "FLOAT"),
        ],
    )
    client.load_table_from_dataframe(ventas, TABLA_TEMPORAL, job_config=job_config).result()

    job = client.query(f"""
        MERGE `{bp.TABLE_EMBUDOS_ROBOT}` T
        USING `{TABLA_TEMPORAL}` S
        -- En abril/mayo la tabla guardó algunos CONN_ID con un apóstrofo
        -- inicial ('ivr....), residuo de Excel.
        -- servidor viene vacío en las filas más viejas de la tabla.
        ON T.Fecha_dia = '{fecha}' AND LTRIM(T.CONN_ID, "'") = S.CONN_ID
           AND (T.servidor IS NULL OR T.servidor = S.servidor)
        WHEN MATCHED THEN UPDATE SET
            Venta_Humano_Identificado = S.Venta_Humano_Identificado,
            Valor_Acuerdo = S.Valor_Acuerdo
    """)
    job.result()

    filas_tabla = next(iter(client.query(f"""
        SELECT COUNT(*) n FROM `{bp.TABLE_EMBUDOS_ROBOT}` WHERE Fecha_dia = '{fecha}'
    """).result())).n

    return {
        "fecha": fecha,
        "estado": "ok",
        "llamadas_cdr": len(ventas),
        "filas_tabla": filas_tabla,
        "actualizadas": job.num_dml_affected_rows or 0,
        "ventas": int(ventas["Venta_Humano_Identificado"].sum()),
        "valor": float(ventas["Valor_Acuerdo"].sum()),
    }


def main(fecha_ini: str, fecha_fin: str) -> int:
    if es_copia_prueba():
        print("🧪 WOLKVOX_COPIA_PRUEBA=1: copia de prueba, no se escribe en BigQuery.")
        return 1

    client = bp._bq_client(bp.obtener_credenciales())
    d = date.fromisoformat(fecha_ini)
    fin = date.fromisoformat(fecha_fin)
    fallas = 0
    try:
        while d <= fin:
            fecha = d.isoformat()
            try:
                r = actualizar_ventas_dia(fecha, client)
                if r["estado"] == "sin_cdr":
                    print(f"{fecha} sin CDR en disco, no se tocó", flush=True)
                else:
                    sin_cdr = r["filas_tabla"] - r["actualizadas"]
                    print(
                        f"{fecha} OK | llamadas con venta {r['ventas']} | valor {r['valor']:,.0f} | "
                        f"filas actualizadas {r['actualizadas']:,} de {r['filas_tabla']:,}"
                        + (f" ({sin_cdr:,} sin CDR, quedan igual)" if sin_cdr else ""),
                        flush=True,
                    )
            except Exception as exc:
                fallas += 1
                print(f"{fecha} FALLO: {exc}", flush=True)
            d += timedelta(days=1)
    finally:
        client.delete_table(TABLA_TEMPORAL, not_found_ok=True)

    print(f"TERMINADO ({fallas} días con falla)", flush=True)
    return 1 if fallas else 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    if len(sys.argv) not in (2, 3):
        print(__doc__)
        sys.exit(2)
    sys.exit(main(sys.argv[1], sys.argv[-1]))
