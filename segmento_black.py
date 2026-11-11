"""
segmento_black.py — rehace la foto mensual Operacion_Analitica.m_contactos_black (jcdelgadillo 10/11/2026).

De ahí sale segmento_clasificacion de QNT_Comercial.Intradia_Satelites (it@ la recrea cada hora a los :30
con un LEFT JOIN por Contacto__c): 1. Volundad, 2. Indeciso, 3. Renuentes Black, 4. Perdido black,
5. No localizado black.

La tabla era de Dataform (anbackup@, definitions/06_insumos_datos/definir_segmento_black.sqlx). Corrió
programada del 16 al 18/09/2026 y después solo a mano (07 y 08/10); en noviembre nadie la corrió y el
segmento se quedó con la foto de octubre. Además tenía los cierres de meses anteriores escritos a mano
(2026_09, 2026_08 y otra vez 2026_08). La consulta vive en consultas/m_contactos_black.sql con esos meses
como variables.

Foto mensual (decisión de jcdelgadillo 10/11/2026): se rehace una sola vez por mes, cuando
  - el mes de la foto actual es anterior al mes de referencia (hoy menos 2 días, como en Dataform), y
  - ya existe el cierre Tablas_Mensuales.Campanas_intradia_<mes anterior> (llega hacia el día 5).
Antes de reemplazarla guarda la foto vieja en Operacion_Analitica.m_contactos_black_AAAA_MM (copia de
tabla: no cuesta lectura), para comparar segmentos mes a mes.

Lee Campanas_intradia (it@ cada hora a los :45): se corre a las 06:10, después del de las 5:45, y el
Intradia_Satelites de las 6:30 ya trae el segmento nuevo.

La copia de prueba no la escribe.

CLI: python segmento_black.py [--seco] [--forzar]
"""

import os
import time
from datetime import date, datetime, timedelta

import pytz

P = "capable-arbor-209819"
TABLA = f"{P}.Operacion_Analitica.m_contactos_black"
INTRADIA_SATELITES = f"{P}.QNT_Comercial.Intradia_Satelites"
ARCHIVO_SQL = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "consultas", "m_contactos_black.sql")
COLOMBIA = pytz.timezone("America/Bogota")


# ---------- reglas puras ----------

def mes_referencia(hoy: date) -> date:
    """Mes de la foto: el de hoy menos 2 días (el día 1 y 2 todavía cuentan como el mes anterior)."""
    return (hoy - timedelta(days=2)).replace(day=1)


def mes_menos(mes: date, n: int) -> date:
    a, m = divmod(mes.year * 12 + mes.month - 1 - n, 12)
    return date(a, m + 1, 1)


def sufijo(mes: date) -> str:
    return f"{mes:%Y_%m}"


def anios_interacciones(mes: date) -> list:
    """Años de Tablas_Mensuales.Interacciones_AAAA que toca la ventana (6 meses antes del mes → hoy)."""
    return list(range(mes_menos(mes, 6).year, max(mes.year, date.today().year) + 1))


def armar_sql(mes: date, tablas_interacciones: list) -> str:
    with open(ARCHIVO_SQL, encoding="utf-8") as f:
        plantilla = f.read()
    inter = "\n    UNION ALL\n    ".join(
        f"SELECT Contacto__c, Canal_de_interaccion, Fecha_interaccion FROM `{t}`"
        for t in tablas_interacciones)
    return (plantilla.replace("{mes_1}", sufijo(mes_menos(mes, 1)))
            .replace("{mes_2}", sufijo(mes_menos(mes, 2)))
            .replace("{mes_3}", sufijo(mes_menos(mes, 3)))
            .replace("{interacciones}", inter))


# ---------- BigQuery ----------

def _existe(client, tabla: str) -> bool:
    try:
        client.get_table(tabla)
        return True
    except Exception:
        return False


def mes_foto_actual(client):
    """Mes de la foto guardada (por la fecha de modificación, como la calcula la consulta); None si no hay."""
    try:
        mod = client.get_table(TABLA).modified
    except Exception:
        return None
    return mes_referencia(mod.astimezone(COLOMBIA).date())


def estado(client, hoy: date = None) -> dict:
    """Qué toca hacer hoy. Solo metadatos (no cuesta lectura)."""
    hoy = hoy or datetime.now(COLOMBIA).date()
    mes = mes_referencia(hoy)
    actual = mes_foto_actual(client)
    cierre = f"{P}.Tablas_Mensuales.Campanas_intradia_{sufijo(mes_menos(mes, 1))}"
    hay_cierre = _existe(client, cierre)
    al_dia = actual is not None and actual >= mes
    return {"mes": mes, "mes_actual": actual, "al_dia": al_dia, "hay_cierre": hay_cierre,
            "cierre": cierre, "toca": (not al_dia) and hay_cierre}


def actualizar(client, seco=False, forzar=False, hoy: date = None) -> dict:
    """Rehace la foto si toca (o si forzar). Devuelve qué hizo."""
    from modo_prueba import es_copia_prueba
    if es_copia_prueba() and not seco:
        raise RuntimeError("Copia de prueba: no se escribe m_contactos_black")
    from google.cloud import bigquery
    e = estado(client, hoy)
    if not e["hay_cierre"]:
        return {**e, "hecho": False, "motivo": f"falta el cierre {e['cierre']}"}
    if not (e["toca"] or forzar):
        return {**e, "hecho": False, "motivo": "la foto del mes ya está"}

    mes = e["mes"]
    tablas_inter = [t for t in (f"{P}.Tablas_Mensuales.Interacciones_{a}" for a in anios_interacciones(mes))
                    if _existe(client, t)]
    texto = armar_sql(mes, tablas_inter)
    inicio = time.time()
    if seco:
        job = client.query(texto, job_config=bigquery.QueryJobConfig(dry_run=True))
        return {**e, "hecho": False, "motivo": "seco",
                "gb": round((job.total_bytes_processed or 0) / 1e9, 1)}

    # Guarda la foto anterior con su mes (copia de tabla, gratis); si ya existe no la pisa.
    respaldo = None
    if e["mes_actual"] is not None:
        respaldo = f"{TABLA}_{sufijo(e['mes_actual'])}"
        if not _existe(client, respaldo):
            client.copy_table(TABLA, respaldo).result()

    job = client.query(texto)
    job.result()
    return {**e, "hecho": True, "respaldo": respaldo,
            "filas": client.get_table(TABLA).num_rows,
            "gb": round((job.total_bytes_processed or 0) / 1e9, 1),
            "segundos": round(time.time() - inicio)}


def en_intradia_satelites(client) -> bool:
    """True si Intradia_Satelites ya se recreó después de la última foto (y por tanto la trae)."""
    try:
        return client.get_table(INTRADIA_SATELITES).created > client.get_table(TABLA).modified
    except Exception:
        return False


if __name__ == "__main__":
    import sys
    from conexion_bigquery import get_bigquery_client
    print(actualizar(get_bigquery_client(), seco="--seco" in sys.argv, forzar="--forzar" in sys.argv))
