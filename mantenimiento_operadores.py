"""
mantenimiento_operadores.py — rehace cada día Operacion_Analitica.m_mantenimiento_operadores
(jcdelgadillo 09/11/2026).

La tabla la creó Dataform (cuenta anbackup@qnt.com.co) el 05/09/2026 y la corrió a mano el 07/09;
nunca quedó programada, así que estuvo dos meses congelada (158 clientes del 07/09). Campanas_intradia
(it@ cada hora a los :45) la lee para marcar nicho_mes = 'MANTENIMIENTO_OPERADORES', y ella a su vez lee
Campanas_intradia (operador, saldo, altura de mora): dependencia circular, por eso se corre justo
después de un :45 y el intradía de la hora siguiente toma los datos nuevos.

Clientes: acuerdo de los últimos 3 meses en estado pendiente aprobacion / vigente / generado /
pagado pte pys, plazo >= 2, cuota inicial pagada antes de hoy, máximo 1 cuota en mora, operador en la
lista fija. La consulta (copia del SELECT de Dataform con las mismas columnas que tiene la tabla) vive
en consultas/m_mantenimiento_operadores.sql y se reconstruye entera (CREATE OR REPLACE, ~7,5 GB): el
MERGE de Dataform nunca borraba a los clientes que dejan de cumplir.

La copia de prueba no la escribe.

CLI: python mantenimiento_operadores.py [--seco]
"""

import os
import time

TABLA = "capable-arbor-209819.Operacion_Analitica.m_mantenimiento_operadores"
ARCHIVO_SQL = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "consultas", "m_mantenimiento_operadores.sql")


def sql() -> str:
    with open(ARCHIVO_SQL, encoding="utf-8") as f:
        return f.read()


def modificada(client):
    """Hora (UTC) de la última modificación de la tabla; None si no existe. Solo metadatos."""
    try:
        return client.get_table(TABLA).modified
    except Exception:
        return None


def actualizar(client, seco=False) -> dict:
    """Reconstruye la tabla. Devuelve filas, GB leídos y segundos."""
    from modo_prueba import es_copia_prueba
    if es_copia_prueba() and not seco:
        raise RuntimeError("Copia de prueba: no se escribe m_mantenimiento_operadores")
    from google.cloud import bigquery
    inicio = time.time()
    job = client.query(sql(), job_config=bigquery.QueryJobConfig(dry_run=seco))
    if seco:
        return {"filas": None, "gb": round((job.total_bytes_processed or 0) / 1e9, 1), "segundos": 0}
    job.result()
    return {
        "filas": client.get_table(TABLA).num_rows,
        "gb": round((job.total_bytes_processed or 0) / 1e9, 1),
        "segundos": round(time.time() - inicio),
    }


if __name__ == "__main__":
    import sys
    from conexion_bigquery import get_bigquery_client
    r = actualizar(get_bigquery_client(), seco="--seco" in sys.argv)
    print(r)
