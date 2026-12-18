"""
interacciones_temporal.py — mantiene Temporal.Interacciones_2026_Omnic mientras la tabla de IT
Tablas_Mensuales.Interacciones_2026 no se actualiza (jcdelgadillo 09/12/2026).

La de IT (consulta programada «Interacciones_2026», it@qnt.com.co, todos los días 18:00) falla desde el
07/12/2026: lee dos conexiones externas de Cloud SQL caídas desde la caída del 06/12 (Landing en
PostgreSQL, vista Digital.Ingresos_Landing, e inbound en MySQL ivrdatacapture). La copia vive en
consultas/interacciones_2026_omnic.sql: es la misma consulta de IT con estos cambios:
  - sin Landing (no aportaba filas en 2026);
  - inbound en vivo de la conexión MySQL (ivrdatacapture, volvió el 10/12/2026); si falla, se toman las
    llamadas que ya tiene esta tabla (sql_sin_conexion) y el resto se actualiza igual;
  - año fijo 2026 (la original filtra por el año de hoy: en enero perdería 2026).
Todo lo demás es igual a la de IT (mismo dato que daría sin la caída; IVR solo Info3 = 'audio' y
WhatsApp solo la primera conversación, decisión de jcdelgadillo 10/12/2026). Las fuentes siguen igual: si Mensajeria_SMS o Mensajeria.Email no cargan, aquí tampoco hay datos nuevos.

Se rehace entera (~31 GB). Si otra copia de Omnic ya la rehizo hace menos de VIGENCIA_HORAS no se repite.
La copia de prueba no la escribe. Quitar este job cuando IT arregle su programación.

CLI: python interacciones_temporal.py [--seco]
"""

import os
import time
from datetime import datetime, timezone

TABLA = "capable-arbor-209819.Temporal.Interacciones_2026_Omnic"
ARCHIVO_SQL = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "consultas", "interacciones_2026_omnic.sql")
# Horas de Colombia en que se rehace (lunes a sábado) y cuánto dura «al día» para no repetirla.
HORAS = "7,10,13,16,19"
VIGENCIA_HORAS = 2.5


def sql() -> str:
    with open(ARCHIVO_SQL, encoding="utf-8") as f:
        return f.read()


def modificada(client):
    """Hora (UTC) de la última modificación de la tabla; None si no existe. Solo metadatos."""
    try:
        return client.get_table(TABLA).modified
    except Exception:
        return None


def al_dia(client) -> bool:
    """True si la tabla se rehizo hace menos de VIGENCIA_HORAS (por esta u otra copia)."""
    hecha = modificada(client)
    if not hecha:
        return False
    return (datetime.now(timezone.utc) - hecha).total_seconds() < VIGENCIA_HORAS * 3600


def sql_sin_conexion(texto: str) -> str:
    """La misma consulta con el bloque de inbound (conexión MySQL) cambiado por las llamadas que ya
    tiene esta tabla: si la conexión vuelve a caer, inbound queda congelado y el resto se actualiza."""
    a = texto.index("#--INBOUND_INICIO")
    b = texto.index("#--INBOUND_FIN")
    guardadas = (f"SELECT * FROM `{TABLA}` WHERE Canal_de_interaccion = 'LLAMADAS_INBOUND'\n")
    return texto[:a] + guardadas + texto[b:]


def actualizar(client, seco=False) -> dict:
    """Reconstruye la tabla. Devuelve filas, GB leídos, segundos y si inbound salió en vivo."""
    from modo_prueba import es_copia_prueba
    if es_copia_prueba() and not seco:
        raise RuntimeError("Copia de prueba: no se escribe Interacciones_2026_Omnic")
    from google.cloud import bigquery
    inicio = time.time()
    inbound_vivo = True
    texto = sql()
    if seco:
        # El dry run no admite el CREATE OR REPLACE con la tabla nueva: se mide solo el SELECT.
        job = client.query(texto[texto.index("` AS") + 4:], job_config=bigquery.QueryJobConfig(dry_run=True))
        return {"filas": None, "gb": round((job.total_bytes_processed or 0) / 1e9, 1), "segundos": 0}
    try:
        job = client.query(texto)
        job.result()
    except Exception as e:
        if "EXTERNAL_QUERY" not in str(e):
            raise
        inbound_vivo = False
        job = client.query(sql_sin_conexion(texto))
        job.result()
    return {
        "filas": client.get_table(TABLA).num_rows,
        "gb": round((job.total_bytes_processed or 0) / 1e9, 1),
        "segundos": round(time.time() - inicio),
        "inbound_vivo": inbound_vivo,
    }


if __name__ == "__main__":
    import sys
    from conexion_bigquery import get_bigquery_client
    r = actualizar(get_bigquery_client(), seco="--seco" in sys.argv)
    print(r)
